from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from typing import Any, Callable, Dict, List, Optional

from pymongo import ReturnDocument

from app.db.mongo import DEFAULT_BUSINESS_ID, get_collection, utc_now
from app.services.agreement import (
    create_agreement,
    create_contractor_queue_entry,
    get_agreement,
    get_current_version,
    mark_contractor_queue_responded,
    record_negotiation_event as persist_negotiation_event,
    update_agreement_terms as persist_agreement_terms,
)
from app.services.contract_runtime import (
    build_contract_link,
    ensure_signing_session,
    refresh_contract_context,
)
from app.services.change_orders import create_change_order
from app.services.agent.learning import get_tool_policy_stats, record_event, record_tool_outcome, update_learning_profile
from app.services.agent.commercial_intelligence import interpret_negotiation_with_llm, select_offer_with_llm
from app.services.agent.deal_state import infer_deal_snapshot
from app.services.agent.message_intelligence import (
    content_tokens,
    extract_budget_signal,
    extract_change_request,
    extract_money_amount,
    extract_scope_signal,
    extract_timeline_phrase,
    is_non_commercial_update_message,
    is_weak_scope_signal,
    merge_term_updates,
    normalize_text_artifacts,
    sanitize_prompt_fragment,
    sanitize_prompt_list,
    summarize_term_changes,
)
from app.services.agent.responder import compose_contextual_message
from app.services.agent.session import append_session_note
from app.services.agent.types import ToolObservation
from app.services.evidence_graph import record_evidence_entry, sync_agreement_evidence_summary
from app.services.intelligence.automation import _queue_automation_event
from app.services.vendor import get_business_profile, send_whatsapp_message


ToolHandler = Callable[[Dict[str, Any], Dict[str, Any], Dict[str, Any], str], ToolObservation]
logger = logging.getLogger(__name__)


TOOL_REGISTRY: Dict[str, Dict[str, Any]] = {
    "inspect_customer_context": {"description": "Inspect client history and active agreement context.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": True, "base_score": 0.78},
    "inspect_business_context": {"description": "Inspect business logic, sales persona, offers, and communication constraints.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": True, "base_score": 0.7},
    "inspect_memory_context": {"description": "Retrieve semantic memory for the live sales negotiation.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": True, "base_score": 0.66},
    "create_agreement_draft": {"description": "Create or refresh a draft deal from the current service offer.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.95},
    "send_to_contractor_for_approval": {"description": "Consult the service provider and request approval for the draft offer.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.93},
    "contractor_approve": {"description": "Record explicit service-provider approval and optionally present the offer to the client.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.97},
    "update_agreement_terms": {"description": "Revise agreement terms and keep version diffs.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.94},
    "record_negotiation_event": {"description": "Record a negotiation turn and relay it between client and provider.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.91},
    "confirm_agreement": {"description": "Move an agreed deal into confirmation pending and send the contract signing link.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.96},
    "finalize_contract": {"description": "Finalize a confirmed contract into signed state.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.96},
    "create_change_order": {"description": "Create a post-sign change order that goes through provider approval and signature.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.9},
    "schedule_followup": {"description": "Schedule a reminder using the automation system.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.84},
    "respond": {"description": "Reply directly when no tool is required.", "roles": {"customer", "service_provider", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.1},
}

_OFFER_DOMAIN_KEYWORDS: Dict[str, tuple[str, ...]] = {
    "plumbing": ("plumb", "leak", "sink", "pipe", "joint", "fitting", "tap", "drain", "toilet"),
    "painting": ("paint", "painting", "wall", "walls", "room", "rooms", "coat", "emulsion"),
    "cleaning": ("clean", "cleaning", "bathroom", "bathrooms", "bedroom", "bedrooms", "apartment", "housekeeping"),
    "waterproofing": ("waterproof", "waterproofing", "terrace", "roof", "coating", "damp", "crack", "seepage"),
}


def available_tools(user_role: str) -> List[Dict[str, Any]]:
    return [{"name": name, "description": meta["description"], "internal": meta["internal"], "domains": sorted(meta["domains"])} for name, meta in TOOL_REGISTRY.items() if user_role in meta["roles"]]


def rank_tools(*, user: Dict[str, Any], state: Dict[str, Any], analysis: Dict[str, Any], strategy: Dict[str, Any], learning_profile: Dict[str, Any], scratchpad: Optional[List[ToolObservation]] = None) -> List[Dict[str, Any]]:
    role = user.get("role", "customer")
    snapshot = dict(analysis.get("deal_snapshot") or infer_deal_snapshot(state))
    recent_failures = {row.tool for row in (scratchpad or []) if not row.ok}
    global_tool_stats = get_tool_policy_stats(user.get("business_id", DEFAULT_BUSINESS_ID))
    ranked: List[Dict[str, Any]] = []
    for name, meta in TOOL_REGISTRY.items():
        if role not in meta["roles"]:
            continue
        score = float(meta.get("base_score", 0.5))
        if meta["internal"] and not scratchpad:
            score += 0.08
        if name in recent_failures:
            score -= 0.35
        stats = global_tool_stats.get(name, {})
        attempts = float(stats.get("attempts", 0))
        if attempts:
            score += (float(stats.get("successes", 0.0)) / attempts) * 0.08
        if not snapshot.get("has_active_deal") and name in {"inspect_customer_context", "inspect_business_context", "create_agreement_draft"}:
            score += 0.26
        if snapshot.get("has_active_deal") and not snapshot.get("provider_approved") and name == "send_to_contractor_for_approval":
            score += 0.35
        if snapshot.get("provider_consultation_pending") and name == "contractor_approve":
            score += 0.36
        if snapshot.get("provider_approved") and snapshot.get("clarity_pending_count") and name in {"record_negotiation_event", "update_agreement_terms"}:
            score += 0.24
        if snapshot.get("negotiation_active") and name in {"record_negotiation_event", "update_agreement_terms"}:
            score += 0.32
        if snapshot.get("can_prepare_contract") and name == "confirm_agreement":
            score += 0.34
        if snapshot.get("signing_in_flight") and name == "finalize_contract":
            score += 0.34
        if snapshot.get("signed") and name == "create_change_order":
            score += 0.32
        if snapshot.get("can_follow_up") and name == "schedule_followup":
            score += 0.2
        if analysis.get("asks_question") and name in {"inspect_business_context", "inspect_memory_context"}:
            score += 0.12
        if analysis.get("counter_offer") and name in {"record_negotiation_event", "update_agreement_terms"}:
            score += 0.16
        if analysis.get("asks_terms_clarification") and name == "record_negotiation_event":
            score += 0.14
        ranked.append({"name": name, "description": meta["description"], "internal": meta["internal"], "score": round(score, 4)})
    ranked.sort(key=lambda item: item["score"], reverse=True)
    return ranked


def is_useful_tool_observation(observation: ToolObservation) -> bool:
    if not observation.ok:
        return False
    if observation.internal:
        return True
    return bool(str(observation.message or "").strip() or observation.data)


def execute_tool(action: str, args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str, memory: Optional[Dict[str, Any]] = None) -> ToolObservation:
    handlers: Dict[str, ToolHandler] = {
        "inspect_customer_context": _tool_inspect_customer_context,
        "inspect_business_context": _tool_inspect_business_context,
        "inspect_memory_context": _tool_inspect_memory_context,
        "create_agreement_draft": _tool_create_agreement_draft,
        "send_to_contractor_for_approval": _tool_send_to_contractor_for_approval,
        "contractor_approve": _tool_contractor_approve,
        "update_agreement_terms": _tool_update_agreement_terms,
        "record_negotiation_event": _tool_record_negotiation_event,
        "confirm_agreement": _tool_confirm_agreement,
        "finalize_contract": _tool_finalize_contract,
        "create_change_order": _tool_create_change_order,
        "schedule_followup": _tool_schedule_followup,
    }
    handler = handlers.get(action)
    if handler is None:
        return ToolObservation(tool=action, ok=False, message="", error=f"Unknown tool: {action}")
    try:
        observation = handler(args, state, user, style)
    except ValueError as exc:
        return ToolObservation(tool=action, ok=False, message="", error=str(exc))
    if action != "respond":
        update_learning_profile(
            user["phone"],
            user.get("business_id", DEFAULT_BUSINESS_ID),
            message=str(args.get("raw_message") or args.get("message") or ""),
            inferred_intent=action,
            tool_name=action,
            tool_ok=observation.ok,
            products=[],
            vendor_status=str(observation.data.get("state") or ""),
        )
        record_tool_outcome(user.get("business_id", DEFAULT_BUSINESS_ID), tool_name=action, ok=observation.ok, reward=1.0 if observation.ok else -0.7)
    return observation


def _tool_inspect_customer_context(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    agreements = list(get_collection("agreements").find({"business_id": user.get("business_id", DEFAULT_BUSINESS_ID), "client_phone": user["phone"]}).sort("updated_at", -1).limit(3))
    return ToolObservation(tool="inspect_customer_context", ok=True, message="client_context_loaded", data={"recent_agreements": agreements}, internal=True)


def _tool_inspect_business_context(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business = get_business_profile(user.get("business_id", DEFAULT_BUSINESS_ID))
    return ToolObservation(tool="inspect_business_context", ok=True, message="business_context_loaded", data={"business": business}, internal=True)


def _tool_inspect_memory_context(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    memories = list(get_collection("semantic_memory").find({"business_id": user.get("business_id", DEFAULT_BUSINESS_ID), "phone": user["phone"]}).sort("created_at", -1).limit(5))
    return ToolObservation(tool="inspect_memory_context", ok=True, message="memory_context_loaded", data={"memories": memories}, internal=True)


def _tool_create_agreement_draft(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business = get_business_profile(user.get("business_id", DEFAULT_BUSINESS_ID))
    terms = dict(args.get("terms") or {})
    default_offer = _select_default_offer(business, args, state)
    if default_offer:
        terms = _merge_terms_with_offer(terms, default_offer)
    terms = _deterministic_term_enrichment(
        terms,
        business=business,
        sales_session=dict(state.get("sales_session") or {}),
        raw_message=str(args.get("raw_message") or terms.get("scope_of_work") or ""),
    )
    provider_phone = str(args.get("contractor_phone") or state.get("last_contractor_phone") or business.get("service_provider_phone") or business.get("vendor_phone") or "").strip()
    result = create_agreement(
        business_id=user.get("business_id", DEFAULT_BUSINESS_ID),
        client_phone=str(args.get("client_phone") or user["phone"]),
        contractor_phone=provider_phone,
        terms=terms,
        created_by=str(args.get("created_by") or "agent"),
        metadata={"idempotency_key": _idempotency_key("draft", args), "default_offer": default_offer or {}},
    )
    agreement = _apply_agreement_state(result["agreement"]["agreement_id"], "draft_created", user.get("business_id", DEFAULT_BUSINESS_ID))
    version = result["version"]
    contract_context = refresh_contract_context(
        agreement["agreement_id"],
        business_id=user.get("business_id", DEFAULT_BUSINESS_ID),
        business=business,
        agreement=agreement,
        version=version,
    )
    record_evidence_entry(
        business_id=user.get("business_id", DEFAULT_BUSINESS_ID),
        agreement_id=agreement["agreement_id"],
        phone=str(agreement.get("client_phone") or ""),
        entry_type="draft_created",
        role=str(args.get("created_by") or "agent"),
        title=f"Agreement draft {agreement['agreement_id']}",
        content=str(version["terms"].get("scope_of_work") or ""),
        metadata={"terms": version["terms"], "default_offer": default_offer or {}},
    )
    return ToolObservation(
        tool="create_agreement_draft",
        ok=True,
        message="draft_offer_ready_internal",
        data={
            "agreement_id": agreement["agreement_id"],
            "state": agreement["state"],
            "version": version["version_number"],
            "terms": version["terms"],
            "default_offer": default_offer or {},
            "contract_context": contract_context,
            "customer_visible": False,
        },
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "draft_created", "required_slots": ["scope", "price", "timeline", "contractor_phone"], "filled_slots": {"scope": True, "price": True, "timeline": True, "contractor_phone": bool(agreement["contractor_phone"])}, "next_question": ""},
            "agreement_context": {
                "agreement_id": agreement["agreement_id"],
                "client_phone": agreement["client_phone"],
                "contractor_phone": agreement["contractor_phone"],
                "phase": "draft_created",
                "terms": version["terms"],
                "updated_at": utc_now().isoformat(),
                "state": agreement["state"],
                "contract_context": contract_context,
            },
            "last_agreement_id": agreement["agreement_id"],
            "last_contractor_phone": agreement["contractor_phone"],
            "sales_session": {
                "provider_phone": agreement["contractor_phone"],
                "active_agreement_id": agreement["agreement_id"],
                "active_offer": {
                    "offer_id": str((default_offer or {}).get("offer_id") or ""),
                    "title": str((default_offer or {}).get("title") or "Custom offer"),
                    "source": "default_offer" if default_offer else "custom",
                    "selection_reason": str((default_offer or {}).get("match_reason") or ""),
                    "terms": version["terms"],
                    "provider_approved": False,
                    "presented_to_client": False,
                    "client_status": "drafted",
                    "updated_at": utc_now().isoformat(),
                },
                "provider_consultation": {
                    "status": "idle",
                    "reason": "",
                    "awaiting_since": None,
                    "last_request": "",
                },
                "lead": {
                    "summary": str(args.get("raw_message") or version["terms"].get("scope_of_work") or ""),
                    "service_needed": str(version["terms"].get("scope_of_work") or ""),
                    "budget_signal": str(version["terms"].get("price") or ""),
                    "timeline_signal": str(version["terms"].get("timeline") or ""),
                    "qualification_notes": append_session_note(
                        list((state.get("sales_session") or {}).get("lead", {}).get("qualification_notes") or []),
                        str((default_offer or {}).get("match_reason") or "Prepared a draft offer from the lead context."),
                    ),
                },
                "contract_review": _contract_review_snapshot(contract_context),
                "current_focus": "prepare_offer",
            },
        },
    )


def _tool_send_to_contractor_for_approval(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    business = get_business_profile(business_id)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="send_to_contractor_for_approval", ok=False, message="", error="Agreement not found.")
    version = get_current_version(agreement_id) or {}
    contract_context = dict(agreement.get("contract_context") or {})
    if not contract_context:
        contract_context = refresh_contract_context(
            agreement_id,
            business_id=business_id,
            business=business,
            agreement=agreement,
            version=version,
        )
    queue_entry = create_contractor_queue_entry(agreement_id=agreement_id, contractor_phone=agreement["contractor_phone"], business_id=business_id)
    updated = _apply_agreement_state(agreement_id, "pending_contractor", business_id)
    review_payload = {
        "agreement_id": agreement_id,
        "expires_at": queue_entry.get("expires_at"),
        "provider_review_summary": _provider_review_summary(business, agreement_id, agreement, version, contract_context=contract_context),
    }
    record_event("contractor_queue_created", business_id=business_id, phone=user["phone"], payload=review_payload)
    get_collection("interaction_events").insert_one(
        {
            "business_id": business_id,
            "phone": str(agreement.get("client_phone") or ""),
            "kind": "provider_frontend_review_requested",
            "payload": review_payload,
            "created_at": utc_now(),
        }
    )
    return ToolObservation(
        tool="send_to_contractor_for_approval",
        ok=True,
        message="I’m sending this for provider review in the workspace now. I’ll send the confirmed option as soon as it’s approved there.",
        data={"agreement_id": agreement_id, "state": updated["state"], "queue_status": queue_entry.get("status"), "review_requested": True, "customer_visible": True},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "pending_contractor", "required_slots": [], "filled_slots": {}, "next_question": "Waiting for contractor response."},
            "agreement_context": {"phase": "pending_contractor", "state": updated["state"]},
            "sales_session": {
                "provider_phone": agreement["contractor_phone"],
                "provider_consultation": {
                    "status": "awaiting",
                    "reason": str(args.get("raw_message") or "provider_offer_review"),
                    "awaiting_since": utc_now().isoformat(),
                    "last_request": _provider_review_summary(business, agreement_id, agreement, version),
                },
                "active_agreement_id": agreement_id,
                "current_focus": "consult_provider",
            },
        },
    )


def _tool_contractor_approve(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    business = get_business_profile(business_id)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="contractor_approve", ok=False, message="", error="Agreement not found.")
    raw_message = str(args.get("raw_message") or args.get("message") or "approved")
    version = get_current_version(agreement_id) or {}
    current_terms = dict(version.get("terms") or {})
    should_apply_approval_terms = bool(args.get("terms")) or any(
        token in raw_message.lower()
        for token in {"rs", "₹", "inr", "day", "days", "week", "month", "exclude", "included", "include", "advance", "payment", "warranty", "access"}
    )
    if should_apply_approval_terms:
        approval_terms = _merge_term_updates(
            current_terms,
            _normalize_structured_changes(
                dict(args.get("terms") or {}),
                message=raw_message,
                current_terms=current_terms,
                business=business,
                sales_session=dict(state.get("sales_session") or {}),
                memory=dict(args.get("memory") or {}),
                sender="service_provider",
            ),
        )
        approval_terms = _deterministic_term_enrichment(
            approval_terms,
            business=business,
            sales_session=dict(state.get("sales_session") or {}),
            raw_message=raw_message,
        )
        if approval_terms != current_terms:
            updated_terms = persist_agreement_terms(
                agreement_id=agreement_id,
                terms=approval_terms,
                created_by="service_provider",
                business_id=business_id,
                metadata={"idempotency_key": _idempotency_key("contractor_approve_terms", {"agreement_id": agreement_id, "raw_message": raw_message})},
            )
            version = updated_terms["version"]
    mark_contractor_queue_responded(agreement_id, str(agreement.get("contractor_phone") or ""))
    updated = _apply_agreement_state(agreement_id, "contractor_approved", business_id, metadata={"updated_at": utc_now()})
    contract_context = refresh_contract_context(
        agreement_id,
        business_id=business_id,
        business=business,
        agreement=updated,
        version=version,
    )
    customer_message = _client_offer_message(business, agreement_id, version, contract_context=contract_context)
    send_whatsapp_message(
        str(agreement.get("client_phone") or ""),
        customer_message,
        from_number=business.get("whatsapp_number"),
        business_id=business_id,
        notification_type="customer_offer",
        metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("customer_offer", {"agreement_id": agreement_id, "version": version.get("version_number")})},
    )
    record_event("contractor_approved", business_id=business_id, phone=str(agreement.get("contractor_phone") or ""), payload={"agreement_id": agreement_id})
    return ToolObservation(
        tool="contractor_approve",
        ok=True,
        message="Approved. I've presented the current offer to the client and will handle questions or negotiation from here.",
        data={"agreement_id": agreement_id, "state": updated["state"], "client_message": customer_message, "contract_context": contract_context, "customer_visible": True},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "contractor_approved", "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"phase": "contractor_approved", "state": updated["state"], "contract_context": contract_context},
            "sales_session": {
                "provider_consultation": {
                    "status": "responded",
                    "last_response": raw_message,
                },
                "active_offer": {
                    "provider_approved": True,
                    "presented_to_client": True,
                    "client_status": "presented",
                    "presented_at": utc_now().isoformat(),
                    "updated_at": utc_now().isoformat(),
                },
                "contract_review": _contract_review_snapshot(contract_context),
                "current_focus": "negotiate",
            },
        },
    )


def _tool_update_agreement_terms(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    business = get_business_profile(business_id)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="update_agreement_terms", ok=False, message="", error="Agreement not found.")
    current_version = get_current_version(agreement_id) or {}
    current_terms = dict(current_version.get("terms") or {})
    requested_terms = merge_term_updates(current_terms, dict(args.get("terms") or {}))
    stabilized_terms = _deterministic_term_enrichment(
        requested_terms,
        business=business,
        sales_session=dict(state.get("sales_session") or {}),
        raw_message=str(args.get("raw_message") or ""),
    )
    updated = persist_agreement_terms(agreement_id=agreement_id, terms=stabilized_terms, created_by=str(args.get("created_by") or "agent"), business_id=business_id, metadata={"idempotency_key": _idempotency_key("update_terms", args)})
    active_state = "negotiation"
    agreement_after_state = _apply_agreement_state(agreement_id, active_state, business_id)
    contract_context = refresh_contract_context(
        agreement_id,
        business_id=business_id,
        agreement=agreement_after_state,
        version=updated["version"],
    )
    record_evidence_entry(
        business_id=business_id,
        agreement_id=agreement_id,
        phone=str(agreement_after_state.get("client_phone") or ""),
        entry_type="agreement_version",
        role=str(args.get("created_by") or "agent"),
        title=f"Agreement version {updated['version']['version_number']}",
        content=str(updated["version"]["metadata"]["diff"] or ""),
        metadata={"diff": updated["version"]["metadata"]["diff"], "terms": updated["version"]["terms"]},
    )
    return ToolObservation(
        tool="update_agreement_terms",
        ok=True,
        message=f"Agreement updated to version {updated['version']['version_number']}.",
        data={
            "agreement_id": agreement_id,
            "version": updated["version"]["version_number"],
            "terms": updated["version"]["terms"],
            "state": active_state,
            "diff": updated["version"]["metadata"]["diff"],
            "contract_context": contract_context,
            "customer_visible": True,
        },
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": active_state, "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {
                "agreement_id": agreement_id,
                "phase": active_state,
                "terms": updated["version"]["terms"],
                "updated_at": utc_now().isoformat(),
                "state": active_state,
                "contract_context": contract_context,
            },
            "sales_session": {
                "active_offer": {
                    "terms": updated["version"]["terms"],
                    "provider_approved": str(args.get("created_by") or "agent") in {"service_provider", "vendor"},
                    "updated_at": utc_now().isoformat(),
                },
                "signing": _reset_signing_session_patch(),
                "contract_review": _contract_review_snapshot(contract_context),
                "current_focus": "negotiate",
            },
        },
    )


def _tool_record_negotiation_event(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    business = get_business_profile(business_id)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="record_negotiation_event", ok=False, message="", error="Agreement not found.")
    sender = str(args.get("sender") or "agent")
    if int(agreement.get("negotiation_rounds") or 0) >= int(args.get("max_rounds") or 6):
        return ToolObservation(tool="record_negotiation_event", ok=False, message="", error="Negotiation round limit reached.")
    current_version = get_current_version(agreement_id) or {}
    current_terms = dict(current_version.get("terms") or {})
    normalized_changes = _normalize_structured_changes(
        dict(args.get("structured_changes") or {}),
        message=str(args.get("message") or ""),
        current_terms=current_terms,
        business=business,
        sales_session=dict(state.get("sales_session") or {}),
        memory=dict(args.get("memory") or {}),
        sender=sender,
    )
    event = persist_negotiation_event(
        agreement_id=agreement_id,
        business_id=business_id,
        message=str(args.get("message") or ""),
        structured_changes=normalized_changes,
        sender=sender,
    )
    record_evidence_entry(
        business_id=business_id,
        agreement_id=agreement_id,
        phone=str(agreement.get("client_phone") or ""),
        entry_type="negotiation_event",
        role=sender,
        title=f"Negotiation event {event['event_id']}",
        content=str(args.get("message") or ""),
        metadata={"structured_changes": normalized_changes},
        claims=[_format_change_summary(normalized_changes) or str(args.get("message") or "")],
    )
    active_state = "negotiation"
    _apply_agreement_state(agreement_id, active_state, business_id)
    contractor_phone = str(agreement.get("contractor_phone") or "")
    client_phone = str(agreement.get("client_phone") or "")
    relay_message = ""
    observation_message = "Negotiation event recorded."
    offer_terms = current_terms
    offer_version = int(current_version.get("version_number") or 0)
    provider_decision = ""
    contract_context: Dict[str, Any] = dict((agreement.get("contract_context") or {}))
    if contractor_phone and sender in {"client", "agent"}:
        relay_message = _provider_negotiation_message(agreement_id, event)
        send_whatsapp_message(
            contractor_phone,
            relay_message,
            from_number=business.get("whatsapp_number"),
            business_id=business_id,
            notification_type="negotiation_update",
            metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("negotiation_forward", {"agreement_id": agreement_id, "event_id": event["event_id"]})},
        )
        observation_message = "I’ve shared that with the service provider and I’ll come back with their approved response."
    elif client_phone and sender in {"service_provider", "vendor"}:
        provider_decision = _classify_provider_decision(
            str(args.get("message") or ""),
            normalized_changes,
            current_terms=current_terms,
            business=business,
            sales_session=dict(state.get("sales_session") or {}),
            memory=dict(args.get("memory") or {}),
        )
        revised_terms = _merge_term_updates(current_terms, normalized_changes)
        revised_terms = _deterministic_term_enrichment(
            revised_terms,
            business=business,
            sales_session=dict(state.get("sales_session") or {}),
            raw_message=str(args.get("message") or ""),
        )
        if revised_terms != current_terms:
            updated = persist_agreement_terms(
                agreement_id=agreement_id,
                terms=revised_terms,
                created_by="service_provider",
                business_id=business_id,
                metadata={"idempotency_key": _idempotency_key("provider_counter_terms", {"agreement_id": agreement_id, "event_id": event["event_id"]})},
            )
            offer_terms = dict(updated["version"]["terms"] or {})
            offer_version = int(updated["version"]["version_number"] or offer_version)
        live_version = get_current_version(agreement_id) or current_version
        contract_context = refresh_contract_context(
            agreement_id,
            business_id=business_id,
            business=business,
            agreement=get_agreement(agreement_id, business_id=business_id) or agreement,
            version=live_version,
        )
        relay_message = _client_counter_offer_message(
            business,
            agreement_id,
            event,
            terms=offer_terms,
            decision=provider_decision,
            contract_context=contract_context,
        )
        send_whatsapp_message(
            client_phone,
            relay_message,
            from_number=business.get("whatsapp_number"),
            business_id=business_id,
            notification_type="negotiation_update",
            metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("client_counter_offer", {"agreement_id": agreement_id, "event_id": event["event_id"]})},
        )
        observation_message = "I’ve sent the provider’s position to the client in a clear sales-ready format."
    if not contract_context:
        live_version = get_current_version(agreement_id) or current_version
        contract_context = refresh_contract_context(
            agreement_id,
            business_id=business_id,
            business=business,
            agreement=get_agreement(agreement_id, business_id=business_id) or agreement,
            version=live_version,
        )
    sales_patch = {
        "current_focus": "consult_provider" if sender in {"client", "agent"} else "negotiate",
        "negotiation": {
            "rounds": int((state.get("sales_session") or {}).get("negotiation", {}).get("rounds") or 0) + 1,
            "history": list((state.get("sales_session") or {}).get("negotiation", {}).get("history") or []) + [{
                "sender": sender,
                "message": str(args.get("message") or ""),
                "structured_changes": normalized_changes,
                "at": utc_now().isoformat(),
            }],
            "awaiting_party": "provider" if sender in {"client", "agent"} else "client",
            "latest_client_position": str(args.get("message") or "") if sender in {"client", "agent"} else str((state.get("sales_session") or {}).get("negotiation", {}).get("latest_client_position") or ""),
            "latest_provider_position": str(args.get("message") or "") if sender in {"service_provider", "vendor"} else str((state.get("sales_session") or {}).get("negotiation", {}).get("latest_provider_position") or ""),
            "last_counter_offer": normalized_changes,
        },
        "provider_consultation": {
            "status": "awaiting" if sender in {"client", "agent"} else "responded",
            "reason": "negotiation",
            "awaiting_since": utc_now().isoformat() if sender in {"client", "agent"} else None,
            "last_response": str(args.get("message") or "") if sender in {"service_provider", "vendor"} else str((state.get("sales_session") or {}).get("provider_consultation", {}).get("last_response") or ""),
        },
        "active_offer": {
            "terms": offer_terms,
            "client_status": "rejected" if provider_decision == "reject" else "negotiating",
            "provider_approved": sender in {"service_provider", "vendor"} and provider_decision != "reject",
            "presented_to_client": sender in {"service_provider", "vendor"},
            "version_number": offer_version,
            "updated_at": utc_now().isoformat(),
        },
        "lead": {
            "objections": append_session_note(list((state.get("sales_session") or {}).get("lead", {}).get("objections") or []), str(args.get("message") or "")),
        },
        "contract_review": _contract_review_snapshot(contract_context),
    }
    if offer_terms != current_terms:
        sales_patch["signing"] = _reset_signing_session_patch()
    return ToolObservation(
        tool="record_negotiation_event",
        ok=True,
        message=observation_message,
        data={
            "agreement_id": agreement_id,
            "event_id": event["event_id"],
            "structured_changes": event["structured_changes"],
            "sender": event["sender"],
            "state": active_state,
            "relay_message": relay_message,
            "provider_decision": provider_decision,
            "terms": offer_terms,
            "contract_context": contract_context,
            "customer_visible": True,
        },
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": active_state, "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"phase": active_state, "updated_at": utc_now().isoformat(), "state": active_state, "contract_context": contract_context},
            "sales_session": sales_patch,
        },
    )


def _tool_confirm_agreement(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    business = get_business_profile(business_id)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="confirm_agreement", ok=False, message="", error="Agreement not found.")
    state_snapshot = infer_deal_snapshot(state)
    provider_approved = bool(((state.get("sales_session") or {}).get("active_offer") or {}).get("provider_approved")) or str(agreement.get("state") or "") in {"contractor_approved", "negotiation", "agreed", "confirmation_pending", "signed"}
    if str(agreement.get("state") or "") in {"expired", "discovery", "draft_created", "pending_contractor"} and not provider_approved:
        return ToolObservation(tool="confirm_agreement", ok=False, message="", error="Agreement is not allowed to move into confirmation yet.")
    version = get_current_version(agreement_id) or {}
    current_terms = dict(version.get("terms") or {})
    stabilized_terms = _deterministic_term_enrichment(
        current_terms,
        business=business,
        sales_session=dict(state.get("sales_session") or {}),
        raw_message=str(args.get("raw_message") or args.get("confirmation_text") or ""),
    )
    if stabilized_terms != current_terms:
        updated_terms = persist_agreement_terms(
            agreement_id=agreement_id,
            terms=stabilized_terms,
            created_by="agent",
            business_id=business_id,
            metadata={"idempotency_key": _idempotency_key("confirm_terms", {"agreement_id": agreement_id, "raw_message": str(args.get("raw_message") or "")})},
        )
        version = updated_terms["version"]
        agreement = get_agreement(agreement_id, business_id=business_id) or agreement
    contract_context = refresh_contract_context(
        agreement_id,
        business_id=business_id,
        business=business,
        agreement=agreement,
        version=version,
    )
    readiness = dict(contract_context.get("readiness") or {})
    if not readiness.get("ready"):
        current_state = str(agreement.get("state") or "negotiation")
        get_collection("interaction_events").insert_one(
            {
                "business_id": business_id,
                "phone": str(agreement.get("client_phone") or user["phone"]),
                "kind": "contract_clarification_requested",
                "payload": {
                    "agreement_id": agreement_id,
                    "pending_items": list(readiness.get("pending_items") or []),
                    "ambiguity_flags": list((contract_context.get("ambiguity_prevention") or {}).get("flags") or []),
                    "assumption_flags": list((contract_context.get("assumption_detection") or {}).get("flags") or []),
                },
                "created_at": utc_now(),
            }
        )
        return ToolObservation(
            tool="confirm_agreement",
            ok=True,
            message=_contract_readiness_message(contract_context),
            data={
                "agreement_id": agreement_id,
                "state": current_state,
                "ready_for_signing": False,
                "contract_context": contract_context,
                "customer_visible": True,
            },
            state_patch={
                "workflow": {"name": "agreement_lifecycle", "stage": current_state, "required_slots": [], "filled_slots": {}, "next_question": ""},
                "agreement_context": {"phase": current_state, "updated_at": utc_now().isoformat(), "state": current_state, "contract_context": contract_context},
                "sales_session": {
                    "contract_review": _contract_review_snapshot(contract_context),
                    "current_focus": "clarify" if state_snapshot.get("clarity_pending_count") else "negotiate",
                    "status": "active",
                },
            },
        )
    signing = ensure_signing_session(agreement_id, business_id=business_id)
    contract_link = str(signing.get("contract_link") or "")
    updated = _apply_agreement_state(
        agreement_id,
        "confirmation_pending",
        business_id,
        metadata={
            "last_confirmation": {
                "mode": "proof",
                "message_id": str(args.get("message_id") or ""),
                "timestamp": str(args.get("timestamp") or utc_now().isoformat()),
                "text": str(args.get("confirmation_text") or "YES"),
                "readiness_score": readiness.get("score"),
            }
        },
    )
    send_whatsapp_message(
        str(agreement.get("client_phone") or user["phone"]),
        _signing_message(business, agreement_id, contract_link, contract_context=contract_context),
        from_number=business.get("whatsapp_number"),
        business_id=business_id,
        notification_type="contract_signing",
        metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("contract_signing", {"agreement_id": agreement_id, "state": updated.get("state")})},
    )
    record_evidence_entry(
        business_id=business_id,
        agreement_id=agreement_id,
        phone=str(agreement.get("client_phone") or user["phone"]),
        entry_type="contract_review_opened",
        role="agent",
        title="Contract review and signing opened",
        content=f"Contract link opened for agreement {agreement_id}.",
        metadata={"contract_link": contract_link},
    )
    return ToolObservation(
        tool="confirm_agreement",
        ok=True,
        message="The client accepted. I opened the contract review window and digital signature step on the final reviewed version.",
        data={
            "agreement_id": agreement_id,
            "state": updated["state"],
            "confirmation": updated.get("last_confirmation", {}),
            "contract_link": contract_link,
            "contract_context": contract_context,
            "customer_visible": True,
        },
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "confirmation_pending", "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"phase": "confirmation_pending", "updated_at": utc_now().isoformat(), "state": updated["state"], "contract_context": contract_context},
            "sales_session": {
                "active_offer": {"client_status": "accepted", "updated_at": utc_now().isoformat()},
                "signing": {
                    "contract_terms_url": contract_link,
                    "contract_sent_at": utc_now().isoformat(),
                    "prepared_for_version": int(signing.get("prepared_for_version") or version.get("version_number") or 0),
                },
                "contract_review": _contract_review_snapshot(contract_context),
                "current_focus": "signing",
                "status": "active",
            },
        },
    )


def _tool_finalize_contract(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    business = get_business_profile(business_id)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="finalize_contract", ok=False, message="", error="Agreement not found.")
    signing = dict(agreement.get("signing") or {})
    signed_at = signing.get("signed_at")
    if str(agreement.get("state") or "") != "signed" and not signed_at and not bool(args.get("otp_verified", False)):
        return ToolObservation(tool="finalize_contract", ok=False, message="", error="The contract still needs a verified digital signature.")
    link = str(signing.get("contract_link") or _contract_link(business, agreement_id, agreement))
    finalized_at = signed_at or utc_now()
    updated = _apply_agreement_state(
        agreement_id,
        "signed",
        business_id,
        metadata={
            "contract_link": link,
            "last_confirmation": {
                "mode": "contract",
                "message_id": str(args.get("message_id") or ""),
                "timestamp": str(args.get("timestamp") or utc_now().isoformat()),
                "otp_verified": bool(args.get("otp_verified", False)),
                "signed_at": finalized_at.isoformat() if hasattr(finalized_at, "isoformat") else str(finalized_at),
            },
        },
    )
    send_whatsapp_message(
        str(agreement.get("client_phone") or user["phone"]),
        f"Perfect. Your agreement is confirmed and signed. Contract reference: {agreement_id}.",
        from_number=business.get("whatsapp_number"),
        business_id=business_id,
        notification_type="contract_signed",
        metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("contract_signed", {"agreement_id": agreement_id})},
    )
    record_evidence_entry(
        business_id=business_id,
        agreement_id=agreement_id,
        phone=str(agreement.get("client_phone") or user["phone"]),
        entry_type="contract_signed",
        role="client",
        title=f"Signed agreement {agreement_id}",
        content=f"Agreement {agreement_id} was finalized and signed.",
        metadata={"signed_at": finalized_at.isoformat() if hasattr(finalized_at, "isoformat") else str(finalized_at), "contract_link": link},
    )
    sync_agreement_evidence_summary(agreement_id, business_id=business_id)
    return ToolObservation(
        tool="finalize_contract",
        ok=True,
        message="Contract finalized and signed.",
        data={"agreement_id": agreement_id, "state": updated["state"], "contract_link": link, "signed_at": finalized_at.isoformat() if hasattr(finalized_at, "isoformat") else str(finalized_at), "customer_visible": True},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "signed", "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"phase": "signed", "updated_at": utc_now().isoformat(), "state": updated["state"]},
            "sales_session": {
                "signing": {"contract_terms_url": link, "signed_at": finalized_at.isoformat() if hasattr(finalized_at, "isoformat") else str(finalized_at)},
                "active_offer": {"client_status": "signed", "updated_at": utc_now().isoformat()},
                "status": "won",
                "current_focus": "signed",
            },
        },
    )


def _tool_create_change_order(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    business = get_business_profile(business_id)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="create_change_order", ok=False, message="", error="Agreement not found.")
    proposed_changes = _normalize_structured_changes(
        dict(args.get("structured_changes") or {}),
        message=str(args.get("message") or args.get("raw_message") or ""),
        current_terms=dict((get_current_version(agreement_id) or {}).get("terms") or {}),
        business=business,
        sales_session=dict(state.get("sales_session") or {}),
        memory=dict(args.get("memory") or {}),
        sender=str(args.get("sender") or "client"),
    )
    change_order = create_change_order(
        agreement_id=agreement_id,
        business_id=business_id,
        requested_by=str(args.get("sender") or "client"),
        requester_phone=str(user.get("phone") or agreement.get("client_phone") or ""),
        message=str(args.get("message") or args.get("raw_message") or ""),
        proposed_changes=proposed_changes,
        evidence_refs=list(args.get("evidence_refs") or []),
    )
    provider_summary = (
        f"Signed agreement change request {change_order['change_order_id']} for {agreement_id}\n"
        f"Client: {agreement.get('client_phone', '')}\n"
        f"Requested update: {_format_change_summary(proposed_changes) or change_order['message']}\n"
        "Review this in the workspace and approve or reject it before it becomes binding."
    )
    get_collection("interaction_events").insert_one(
        {
            "business_id": business_id,
            "phone": str(agreement.get("client_phone") or ""),
            "kind": "change_order_provider_review_requested",
            "payload": {"agreement_id": agreement_id, "change_order_id": change_order["change_order_id"], "provider_review_summary": provider_summary},
            "created_at": utc_now(),
        }
    )
    return ToolObservation(
        tool="create_change_order",
        ok=True,
        message="I captured that as a formal change request. I’m sending it for provider approval before anything changes in the signed agreement.",
        data={"agreement_id": agreement_id, "change_order_id": change_order["change_order_id"], "state": agreement.get("state"), "customer_visible": True},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "signed", "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"phase": "signed", "updated_at": utc_now().isoformat(), "state": str(agreement.get("state") or "signed")},
            "sales_session": {
                "current_focus": "consult_provider",
                "provider_consultation": {
                    "status": "awaiting",
                    "reason": "change_order",
                    "awaiting_since": utc_now().isoformat(),
                    "last_request": provider_summary,
                },
            },
        },
    )


def _tool_schedule_followup(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="schedule_followup", ok=False, message="", error="Agreement not found.")
    contract_context = dict(agreement.get("contract_context") or {})
    payload = {
        "agreement_id": agreement_id,
        "state": agreement.get("state"),
        "reason": str(args.get("reason") or "client_delayed"),
        "contractor_phone": agreement.get("contractor_phone"),
        "contract_summary": str(contract_context.get("summary") or ""),
        "pending_items": list(((contract_context.get("readiness") or {}).get("pending_items") or [])),
        "followup_policy": dict(contract_context.get("engagement_policy") or {}),
    }
    _queue_automation_event(business_id, str(agreement.get("client_phone") or user["phone"]), "client_delayed", payload, score=0.8)
    return ToolObservation(
        tool="schedule_followup",
        ok=True,
        message="Follow-up scheduled.",
        data={"agreement_id": agreement_id, "state": agreement.get("state"), "customer_visible": True},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": str(agreement.get("state") or ""), "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"phase": "followup", "state": agreement.get("state")},
            "sales_session": {
                "current_focus": "followup",
                "lead": {
                    "delay_signals": append_session_note(list((state.get("sales_session") or {}).get("lead", {}).get("delay_signals") or []), str(args.get("raw_message") or args.get("reason") or "followup")),
                },
                "reminders": {
                    "count": int((state.get("sales_session") or {}).get("reminders", {}).get("count") or 0) + 1,
                    "last_sent_at": utc_now().isoformat(),
                },
            },
        },
    )


def vendor_status_candidates(message: str, business_id: str, learning_profile: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    return []


def _provider_review_summary(
    business: Dict[str, Any],
    agreement_id: str,
    agreement: Dict[str, Any],
    version: Dict[str, Any],
    *,
    contract_context: Optional[Dict[str, Any]] = None,
) -> str:
    terms = dict(version.get("terms") or {})
    contract_context = dict(contract_context or {})
    readiness = dict(contract_context.get("readiness") or {})
    ambiguity = dict(contract_context.get("ambiguity_prevention") or {})
    assumptions = dict(contract_context.get("assumption_detection") or {})
    scope = sanitize_prompt_fragment(terms.get("scope_of_work") or "", max_length=180) or "Scope to confirm"
    timeline = sanitize_prompt_fragment(terms.get("timeline") or "", max_length=80) or "Timeline to confirm"
    exclusions = sanitize_prompt_list(terms.get("exclusions") or [], limit=3, max_item_length=100)
    conditions = sanitize_prompt_list(terms.get("conditions") or [], limit=4, max_item_length=100)
    risk_flags = sanitize_prompt_list(
        [
            *list(readiness.get("pending_items") or []),
            *list(ambiguity.get("flags") or []),
            *list(assumptions.get("flags") or []),
        ],
        limit=3,
        max_item_length=120,
    )
    fallback = (
        f"Provider approval needed for {agreement_id}\n"
        f"Client: {agreement.get('client_phone', '')}\n"
        f"Scope: {scope}\n"
        f"Price: Rs {float(terms.get('price', 0.0)):.2f}\n"
        f"Timeline: {timeline}\n"
        f"Conditions: {', '.join(conditions) or 'None listed'}\n"
        f"Exclusions: {', '.join(exclusions) or 'None listed'}\n"
        f"Top risk flags: {', '.join(risk_flags) or 'None flagged'}\n"
        "Reply APPROVED, REJECTED, or send revised scope / price / timeline / exclusions."
    )
    return compose_contextual_message(
        audience="provider",
        purpose="provider_review",
        business=business,
        payload={
            "agreement_id": agreement_id,
            "client_phone": agreement.get("client_phone", ""),
            "review": {
                "scope": scope,
                "price": float(terms.get("price", 0.0)),
                "timeline": timeline,
                "conditions": conditions,
                "exclusions": exclusions,
                "risk_flags": risk_flags,
            },
        },
        fallback=fallback,
    )


def _client_offer_message(business: Dict[str, Any], agreement_id: str, version: Dict[str, Any], *, contract_context: Optional[Dict[str, Any]] = None) -> str:
    terms = dict(version.get("terms") or {})
    conditions = terms.get("conditions") or []
    contract_context = dict(contract_context or {})
    brief = dict(contract_context.get("client_brief") or {})
    ambiguity = dict(contract_context.get("ambiguity_prevention") or {})
    assumptions = dict(contract_context.get("assumption_detection") or {})
    key_points = list(brief.get("key_points") or [])[:3]
    lines = [
        f"Here’s the approved offer from {business.get('name', 'our team')}:",
        f"Scope: {terms.get('scope_of_work', '')}",
        f"Price: Rs {float(terms.get('price', 0.0)):.2f}",
        f"Timeline: {terms.get('timeline', '')}",
    ]
    if conditions:
        lines.append(f"Conditions: {', '.join(str(item) for item in conditions)}")
    if key_points:
        lines.append("Please review these points before signing:")
        lines.extend(f"- {item}" for item in key_points)
    clarity_flags = [str(item).strip() for item in list(ambiguity.get("flags") or [])[:1] if str(item).strip()]
    clarity_flags.extend(str(item).strip() for item in list(assumptions.get("flags") or [])[:1] if str(item).strip())
    if clarity_flags:
        lines.append("To avoid assumptions later, please check these now:")
        lines.extend(f"- {item}" for item in clarity_flags[:2])
    review_questions = [str(item).strip() for item in list(ambiguity.get("questions") or [])[:1] if str(item).strip()]
    review_questions.extend(str(item).strip() for item in list(assumptions.get("questions") or [])[:1] if str(item).strip())
    if review_questions:
        lines.append(f"Question to confirm now: {review_questions[0]}")
    lines.append("If this matches what you expect, reply YES and I’ll open the contract window for review and digital signature. If anything is unclear, ask now or tell me what should change.")
    fallback = "\n".join(lines)
    return compose_contextual_message(
        audience="client",
        purpose="present_offer",
        business=business,
        payload={"agreement_id": agreement_id, "terms": terms, "contract_context": contract_context},
        fallback=fallback,
    )


def _provider_negotiation_message(agreement_id: str, event: Dict[str, Any]) -> str:
    changes = dict(event.get("structured_changes") or {})
    fallback = (
        f"Client negotiation update for {agreement_id}:\n"
        f"Message: {event.get('message', '')}\n"
        f"Requested changes: {_format_change_summary(changes) or event.get('message', '')}\n"
        "Reply with APPROVED to keep current terms, or send the revised terms/counteroffer you want me to present."
    )
    return compose_contextual_message(
        audience="provider",
        purpose="provider_negotiation",
        business={},
        payload={"agreement_id": agreement_id, "message": event.get("message", ""), "changes": changes},
        fallback=fallback,
    )


def _client_counter_offer_message(
    business: Dict[str, Any],
    agreement_id: str,
    event: Dict[str, Any],
    *,
    terms: Dict[str, Any],
    decision: str,
    contract_context: Optional[Dict[str, Any]] = None,
) -> str:
    contract_context = dict(contract_context or {})
    brief = dict(contract_context.get("client_brief") or {})
    ambiguity = dict(contract_context.get("ambiguity_prevention") or {})
    assumptions = dict(contract_context.get("assumption_detection") or {})
    fallback: str
    if decision == "reject":
        fallback = (
            f"I checked that with {business.get('name', 'the service provider')}.\n"
            f"They can’t approve that exact request as it stands for offer {agreement_id}, but they’re still open to working toward something that fits.\n"
            f"Their note: {event.get('message', '')}\n"
            "If you want, tell me your best workable range or priority and I’ll keep the discussion moving."
        )
    else:
        lines = [
            f"I checked that with {business.get('name', 'the service provider')}.",
            f"Here’s the approved {'counteroffer' if decision == 'counter' else 'response'} on offer {agreement_id}:",
            f"Scope: {terms.get('scope_of_work', '')}",
            f"Price: Rs {float(terms.get('price', 0.0)):.2f}",
            f"Timeline: {terms.get('timeline', '')}",
        ]
        conditions = list(terms.get("conditions") or [])
        if conditions:
            lines.append(f"Conditions: {', '.join(str(item) for item in conditions)}")
        if event.get("message"):
            lines.append(f"Note: {event.get('message', '')}")
        for item in list(brief.get("key_points") or [])[:2]:
            lines.append(f"Review point: {item}")
        review_flags = [str(item).strip() for item in list(ambiguity.get("flags") or [])[:1] if str(item).strip()]
        review_flags.extend(str(item).strip() for item in list(assumptions.get("flags") or [])[:1] if str(item).strip())
        if review_flags:
            lines.append("Before you say yes, please clear these points:")
            lines.extend(f"- {item}" for item in review_flags[:2])
        review_questions = [str(item).strip() for item in list(ambiguity.get("questions") or [])[:1] if str(item).strip()]
        review_questions.extend(str(item).strip() for item in list(assumptions.get("questions") or [])[:1] if str(item).strip())
        if review_questions:
            lines.append(f"Question to settle now: {review_questions[0]}")
        lines.append("If this works for you, reply YES and I’ll open the contract window for review and digital signature. If not, tell me what you want adjusted and I’ll take it back for review.")
        fallback = "\n".join(lines)
    return compose_contextual_message(
        audience="client",
        purpose="client_counter_offer",
        business=business,
        payload={"agreement_id": agreement_id, "decision": decision, "terms": terms, "event": event, "contract_context": contract_context},
        fallback=fallback,
    )


def _contract_link(business: Dict[str, Any], agreement_id: str, agreement: Dict[str, Any]) -> str:
    signing = dict(agreement.get("signing") or {})
    token = str(signing.get("token") or "").strip()
    if token:
        return build_contract_link(agreement_id=agreement_id, token=token)
    fallback_token = hashlib.sha256(f"{agreement_id}:{agreement.get('current_version', 0)}".encode("utf-8")).hexdigest()[:16]
    return build_contract_link(agreement_id=agreement_id, token=fallback_token)


def _signing_message(
    business: Dict[str, Any],
    agreement_id: str,
    contract_link: str,
    *,
    contract_context: Optional[Dict[str, Any]] = None,
) -> str:
    contract_context = dict(contract_context or {})
    headline = str(((contract_context.get("client_brief") or {}).get("headline") or "")).strip()
    obligations = dict((contract_context.get("assumption_detection") or {}).get("obligations") or {})
    fallback = (
        f"Great, we’re aligned on the offer.\n"
        f"{headline or 'Please review the final contract carefully before signing.'}\n"
        f"Open the contract window here: {contract_link}\n"
        f"Review the listed terms, amendments, responsibilities, and exclusions, then add your digital signature there for reference {agreement_id}."
    )
    if obligations:
        fallback += (
            f"\nPay special attention to the service provider duties, client duties, and shared dependencies shown in the contract window."
        )
    return compose_contextual_message(
        audience="client",
        purpose="signing",
        business=business,
        payload={"agreement_id": agreement_id, "contract_link": contract_link, "contract_context": contract_context},
        fallback=fallback,
    )


def _contract_review_snapshot(contract_context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    context = dict(contract_context or {})
    readiness = dict(context.get("readiness") or {})
    brief = dict(context.get("client_brief") or {})
    ambiguity = dict(context.get("ambiguity_prevention") or {})
    assumptions = dict(context.get("assumption_detection") or {})
    return {
        "ready_for_signing": bool(readiness.get("ready")),
        "score": float(readiness.get("score") or 0.0),
        "pending_items": list(readiness.get("pending_items") or []),
        "next_questions": list(readiness.get("next_questions") or []),
        "risk_flags": list(readiness.get("risk_flags") or []),
        "ambiguity_flags": list(ambiguity.get("flags") or []),
        "ambiguity_questions": list(ambiguity.get("questions") or []),
        "assumption_flags": list(assumptions.get("flags") or []),
        "assumption_questions": list(assumptions.get("questions") or []),
        "consent_checklist": list(context.get("consent_checklist") or []),
        "policy_signals": list(context.get("policy_signals") or []),
        "headline": str(brief.get("headline") or context.get("headline") or "").strip(),
        "summary": str(context.get("summary") or "").strip(),
    }


def _contract_readiness_message(contract_context: Dict[str, Any]) -> str:
    snapshot = _contract_review_snapshot(contract_context)
    pending_items = [str(item).strip() for item in list(snapshot.get("pending_items") or []) if str(item).strip()]
    next_questions = [str(item).strip() for item in list(snapshot.get("next_questions") or []) if str(item).strip()]
    ambiguity_flags = [str(item).strip() for item in list(snapshot.get("ambiguity_flags") or []) if str(item).strip()]
    assumption_flags = [str(item).strip() for item in list(snapshot.get("assumption_flags") or []) if str(item).strip()]
    lines = [
        "Before I open the signing window, I want to make sure the contract is fully clear so there’s no room for dispute later.",
    ]
    if snapshot.get("headline"):
        lines.append(str(snapshot.get("headline")))
    if pending_items:
        lines.append("Please confirm these points first:")
        lines.extend(f"- {item}" for item in pending_items[:3])
    if ambiguity_flags:
        lines.append("Ambiguity I still need to remove:")
        lines.extend(f"- {item}" for item in ambiguity_flags[:2])
    if assumption_flags:
        lines.append("Assumptions I still need to turn into explicit terms:")
        lines.extend(f"- {item}" for item in assumption_flags[:2])
    if next_questions:
        lines.append(f"First question: {next_questions[0]}")
    else:
        lines.append("Tell me what part of the scope, price, timeline, responsibility, or condition you want clarified first.")
    return "\n".join(lines).replace("â€™", "'")


def _select_default_offer(business: Dict[str, Any], args: Dict[str, Any], state: Dict[str, Any], *, allow_llm: bool = True) -> Dict[str, Any]:
    explicit = str(args.get("offer_id") or "").strip()
    offers = [row for row in list(business.get("default_offers") or []) if row.get("active", True)]
    if explicit:
        for offer in offers:
            if str(offer.get("offer_id") or "") == explicit:
                return dict(offer) | {"match_score": 1.0, "match_reason": "Selected explicitly by offer ID."}
    if not offers:
        return {}
    query_parts = [
        str(args.get("raw_message") or ""),
        str((args.get("terms") or {}).get("scope_of_work") or ""),
        str((args.get("terms") or {}).get("timeline") or ""),
    ]
    query = " ".join(part for part in query_parts if part).strip()
    heuristic_best = _score_default_offers(offers, query)
    if allow_llm:
        llm_selected = select_offer_with_llm(
            business=business,
            offers=offers,
            user_message=str(args.get("raw_message") or ""),
            current_terms=dict(args.get("terms") or {}),
            sales_session=dict(state.get("sales_session") or {}),
            memory=dict(args.get("memory") or {}),
        )
        if llm_selected:
            llm_scored = _score_single_offer(dict(llm_selected), query)
            if (
                heuristic_best
                and heuristic_best["strong_domain_signal"]
                and not llm_scored["strong_domain_signal"]
                and llm_scored["score"] + 0.15 < heuristic_best["score"]
            ):
                return heuristic_best["offer"] | {
                    "match_score": round(heuristic_best["score"], 3),
                    "match_reason": f"{heuristic_best['reason']}. Overrode a weaker LLM offer pick with the stronger deterministic service match.",
                    "selection_mode": "heuristic_override",
                }
            return dict(llm_selected) | {
                "match_score": round(max(float(llm_selected.get("match_score") or 0.0), llm_scored["score"]), 3),
                "match_reason": str(llm_selected.get("match_reason") or llm_scored["reason"] or "Selected by LLM offer matcher."),
            }
    if heuristic_best:
        return heuristic_best["offer"] | {
            "match_score": round(heuristic_best["score"], 3),
            "match_reason": heuristic_best["reason"],
            "selection_mode": "heuristic",
        }
    return {}


def _score_default_offers(offers: List[Dict[str, Any]], query: str) -> Dict[str, Any]:
    best_offer: Dict[str, Any] = {}
    best_score = -1.0
    best_reason = "No strong semantic match. Using the closest active default offer."
    strong_domain_signal = False
    for offer in offers:
        scored = _score_single_offer(offer, query)
        if scored["score"] > best_score:
            best_score = scored["score"]
            best_offer = dict(offer)
            best_reason = str(scored["reason"] or best_reason)
            strong_domain_signal = bool(scored["strong_domain_signal"])
    if not best_offer:
        return {}
    return {"offer": best_offer, "score": best_score, "reason": best_reason, "strong_domain_signal": strong_domain_signal}


def _score_single_offer(offer: Dict[str, Any], query: str) -> Dict[str, Any]:
    budget = extract_budget_signal(query)
    desired_timeline = _extract_timeline_phrase(query)
    query_tokens = _content_tokens(query)
    offer_text = " ".join(
        str(offer.get(key) or "")
        for key in ("title", "summary", "scope_of_work", "timeline")
    )
    offer_tokens = _content_tokens(offer_text)
    overlap = len(query_tokens & offer_tokens)
    score = 0.2 + overlap * 0.18
    reasons: List[str] = []
    if overlap:
        reasons.append("scope keywords overlapped strongly")
    domain_signal = _domain_alignment_score(query, offer_text)
    domain_score = float(domain_signal["score"])
    domain_reasons = list(domain_signal["reasons"])
    score += domain_score
    reasons.extend(domain_reasons)
    offer_price = float(offer.get("price") or 0.0)
    if budget and offer_price > 0:
        ratio = offer_price / max(budget, 1.0)
        if 0.8 <= ratio <= 1.15:
            score += 0.4
            reasons.append("price sat near the client's budget signal")
        elif ratio <= 1.35:
            score += 0.18
            reasons.append("price stayed close enough to the budget signal")
        else:
            score -= 0.15
    if desired_timeline:
        offer_timeline = str(offer.get("timeline") or "").lower()
        if desired_timeline in offer_timeline or offer_timeline in desired_timeline:
            score += 0.22
            reasons.append("timeline matched the urgency signal")
    reason = ", ".join(reasons) if reasons else "No strong semantic match. Using the closest active default offer."
    return {"score": score, "reason": reason, "strong_domain_signal": bool(domain_signal["strong_query_signal"])}


def _domain_alignment_score(query: str, offer_text: str) -> Dict[str, Any]:
    lowered_query = normalize_text_artifacts(query).lower()
    lowered_offer = normalize_text_artifacts(offer_text).lower()
    matched_categories: List[str] = []
    score = 0.0
    strong_query_signal = False
    for label, keywords in _OFFER_DOMAIN_KEYWORDS.items():
        query_hits = sum(1 for keyword in keywords if keyword in lowered_query)
        offer_hits = sum(1 for keyword in keywords if keyword in lowered_offer)
        if query_hits and offer_hits:
            matched_categories.append(label)
            score += 0.42 + min(query_hits, offer_hits) * 0.08
            if query_hits >= 2 or label in lowered_query:
                strong_query_signal = True
    reasons = [f"service category aligned on {label}" for label in matched_categories[:2]]
    return {"score": score, "reasons": reasons, "strong_query_signal": strong_query_signal}


def _merge_terms_with_offer(terms: Dict[str, Any], offer: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(terms or {})
    offer_scope = str(offer.get("scope_of_work") or offer.get("summary") or "")
    if (
        _is_blank_term_value(merged.get("scope_of_work"))
        or is_weak_scope_signal(merged.get("scope_of_work"))
        or _should_prefer_offer_scope(str(merged.get("scope_of_work") or ""), offer_scope)
    ):
        merged["scope_of_work"] = str(offer.get("scope_of_work") or offer.get("summary") or "")
    if _is_blank_term_value(merged.get("price")):
        merged["price"] = float(offer.get("price") or 0.0)
    if _is_blank_term_value(merged.get("timeline")):
        merged["timeline"] = str(offer.get("timeline") or "")
    for key in (
        "conditions",
        "milestones",
        "materials",
        "deliverables",
        "exclusions",
        "client_responsibilities",
        "provider_responsibilities",
        "assumptions",
        "payment_terms",
        "cancellation_terms",
    ):
        if _is_blank_term_value(merged.get(key)):
            merged[key] = list(offer.get(key) or [])
    for key in ("warranty", "availability_window", "validity_window"):
        if _is_blank_term_value(merged.get(key)):
            merged[key] = str(offer.get(key) or "")
    return merged


def _is_blank_term_value(value: Any) -> bool:
    if value in (None, "", [], {}):
        return True
    if isinstance(value, (int, float)):
        return float(value) == 0.0
    return False


def _normalize_structured_changes(
    changes: Dict[str, Any],
    *,
    message: str,
    current_terms: Dict[str, Any],
    business: Dict[str, Any],
    sales_session: Dict[str, Any],
    memory: Dict[str, Any],
    sender: str,
) -> Dict[str, Any]:
    llm_interpretation = interpret_negotiation_with_llm(
        sender=sender,
        message=message,
        current_terms=current_terms,
        business=business,
        sales_session=sales_session,
        memory=memory,
    )
    normalized = dict(extract_change_request(message, existing=current_terms))
    normalized.update(dict(changes or {}))
    if llm_interpretation:
        normalized.update({key: value for key, value in llm_interpretation.items() if key not in {"decision", "confidence"} and value not in ("", None, [])})
    amount = extract_money_amount(str(normalized.get("price") or "") or message)
    timeline = str(normalized.get("timeline") or extract_timeline_phrase(message) or "").strip()
    scope = str(normalized.get("scope_of_work") or extract_scope_signal(message) or "").strip()
    if amount is not None and amount != current_terms.get("price"):
        normalized["price"] = amount
    if timeline and timeline != str(current_terms.get("timeline") or "").strip():
        normalized["timeline"] = timeline
    current_scope = str(current_terms.get("scope_of_work") or "").strip()
    if scope and not is_weak_scope_signal(scope) and (not current_scope or is_weak_scope_signal(current_scope) or _explicit_scope_update(message)) and scope != current_scope:
        normalized["scope_of_work"] = scope
    elif is_weak_scope_signal(scope):
        normalized.pop("scope_of_work", None)
    if "conditions" in normalized and isinstance(normalized["conditions"], str):
        normalized["conditions"] = [line.strip() for line in str(normalized["conditions"]).splitlines() if line.strip()]
    if not normalized.get("conditions"):
        condition_phrases = _extract_condition_phrases(message)
        if condition_phrases:
            normalized["conditions"] = condition_phrases
    normalized["notes"] = normalize_text_artifacts(normalized.get("notes") or message or "")
    for key in ("price", "timeline", "scope_of_work", "warranty", "availability_window", "validity_window"):
        if normalized.get(key) == current_terms.get(key):
            normalized.pop(key, None)
    if llm_interpretation.get("decision"):
        normalized["decision"] = str(llm_interpretation.get("decision") or "").strip().lower()
    if llm_interpretation.get("confidence") not in (None, ""):
        normalized["confidence"] = float(llm_interpretation.get("confidence") or 0.0)
    normalized = _prune_low_signal_term_changes(normalized, current_terms=current_terms)
    if not normalized.get("conditions"):
        condition_phrases = _extract_condition_phrases(message)
        if condition_phrases:
            normalized["conditions"] = condition_phrases
    return normalized


def _classify_provider_decision(
    message: str,
    changes: Dict[str, Any],
    *,
    current_terms: Dict[str, Any],
    business: Dict[str, Any],
    sales_session: Dict[str, Any],
    memory: Dict[str, Any],
) -> str:
    explicit = str(changes.get("decision") or "").strip().lower()
    if explicit in {"approve", "counter", "reject", "clarify"}:
        return explicit
    llm_interpretation = interpret_negotiation_with_llm(
        sender="service_provider",
        message=message,
        current_terms=current_terms,
        business=business,
        sales_session=sales_session,
        memory=memory,
    )
    if str(llm_interpretation.get("decision") or "").strip().lower() in {"approve", "counter", "reject", "clarify"}:
        return str(llm_interpretation.get("decision") or "").strip().lower()
    lowered = str(message or "").lower()
    revised_terms = merge_term_updates(current_terms, changes)
    has_revision = revised_terms != current_terms
    if any(token in lowered for token in {"reject", "decline", "can't", "cannot", "not possible", "unable"}):
        return "reject"
    if has_revision or any(token in lowered for token in {"counter", "instead", "can do", "revise", "adjust"}):
        return "counter"
    if any(token in lowered for token in {"approved", "approve", "looks good", "go ahead", "works", "yes"}):
        return "approve"
    return "counter" if changes else "clarify"


def _merge_term_updates(current_terms: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    merged = merge_term_updates(current_terms, changes)
    merged.setdefault("milestones", list(current_terms.get("milestones") or []))
    return _sanitize_term_payload(merged)


def _deterministic_term_enrichment(
    terms: Dict[str, Any],
    *,
    business: Dict[str, Any],
    sales_session: Dict[str, Any],
    raw_message: str = "",
) -> Dict[str, Any]:
    enriched = dict(terms or {})
    active_offer = _resolve_offer_for_enrichment(business, sales_session, enriched, raw_message=raw_message)
    if active_offer:
        enriched = _merge_terms_with_offer(enriched, active_offer)

    scope = str(enriched.get("scope_of_work") or "").strip()
    scope_lower = scope.lower()
    if not scope or is_weak_scope_signal(scope):
        return enriched

    price = float(enriched.get("price") or 0.0)
    message_lower = normalize_text_artifacts(raw_message).lower()
    conditions_text = " ".join(_term_list(enriched.get("conditions"))).lower()
    payment_terms = _term_list(enriched.get("payment_terms"))
    exclusions = _term_list(enriched.get("exclusions"))
    client_responsibilities = _term_list(enriched.get("client_responsibilities"))
    provider_responsibilities = _term_list(enriched.get("provider_responsibilities"))
    deliverables = _term_list(enriched.get("deliverables"))
    materials = _term_list(enriched.get("materials"))

    if not payment_terms:
        if any(token in (message_lower + " " + conditions_text) for token in {"advance", "deposit", "balance", "completion", "payment"}):
            if "completion" in message_lower or "completion" in conditions_text:
                payment_terms = ["50% advance and balance on completion"]
            elif "arrival" in message_lower:
                payment_terms = ["Payment due on arrival"]
        elif active_offer:
            payment_terms = _term_list(active_offer.get("payment_terms"))
        if not payment_terms and scope:
            payment_terms = ["50% advance and balance on completion"] if _material_heavy_scope(scope_lower) or price >= 15000 else ["Pay on completion"]

    if not exclusions:
        if active_offer:
            exclusions = _term_list(active_offer.get("exclusions"))
        if not exclusions:
            exclusions = ["Any work not explicitly listed in this scope is excluded unless separately approved."]

    if not client_responsibilities:
        if active_offer:
            client_responsibilities = _term_list(active_offer.get("client_responsibilities"))
        if not client_responsibilities:
            client_responsibilities = ["Provide site access during the agreed service window."]
            if any(token in scope_lower for token in {"paint", "painting", "waterproof", "waterproofing", "terrace", "room", "interior", "coating"}):
                client_responsibilities.append("Clear movable items from the work area before work starts.")

    if not provider_responsibilities:
        if active_offer:
            provider_responsibilities = _term_list(active_offer.get("provider_responsibilities"))
        if not provider_responsibilities:
            provider_responsibilities = ["Complete only the explicit scope in the latest approved version."]

    if not deliverables:
        if active_offer:
            deliverables = _term_list(active_offer.get("deliverables"))
        if not deliverables:
            deliverables = [scope]

    if not materials and _material_heavy_scope(scope_lower):
        if active_offer:
            materials = _term_list(active_offer.get("materials"))
        if not materials:
            materials = ["Provider supplies the standard tools and materials needed for the stated scope unless noted otherwise."]

    enriched["payment_terms"] = payment_terms
    enriched["exclusions"] = exclusions
    enriched["client_responsibilities"] = client_responsibilities
    enriched["provider_responsibilities"] = provider_responsibilities
    enriched["deliverables"] = deliverables
    enriched["materials"] = materials
    return _sanitize_term_payload(enriched)


def _resolve_offer_for_enrichment(
    business: Dict[str, Any],
    sales_session: Dict[str, Any],
    terms: Dict[str, Any],
    *,
    raw_message: str,
) -> Dict[str, Any]:
    active_offer = dict((sales_session.get("active_offer") or {}))
    offer_id = str(active_offer.get("offer_id") or "").strip()
    if offer_id:
        for offer in list(business.get("default_offers") or []):
            if str(offer.get("offer_id") or "") == offer_id:
                return dict(offer)
    active_terms = dict(active_offer.get("terms") or {})
    if active_terms:
        return active_terms
    return _select_default_offer(
        business,
        {"raw_message": raw_message or str(terms.get("scope_of_work") or ""), "terms": terms},
        {"sales_session": sales_session},
        allow_llm=False,
    )


def _term_list(value: Any) -> List[str]:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = value
    else:
        items = list(value or []) if isinstance(value, tuple) else []
    cleaned: List[str] = []
    for item in items:
        text = normalize_text_artifacts(item)
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned[:8]


def _material_heavy_scope(scope_lower: str) -> bool:
    return any(
        token in scope_lower
        for token in {"paint", "painting", "waterproof", "waterproofing", "coating", "terrace", "room", "repair", "replace", "installation", "install"}
    )


def _explicit_scope_update(message: str) -> bool:
    lowered = normalize_text_artifacts(message).lower()
    return any(
        token in lowered
        for token in {
            "scope",
            "include",
            "included",
            "remove",
            "add",
            "instead",
            "also",
            "plus",
            "change to",
            "replace with",
            "not include",
        }
    )


def _format_change_summary(changes: Dict[str, Any]) -> str:
    return summarize_term_changes(changes)


def _should_prefer_offer_scope(current_scope: str, offer_scope: str) -> bool:
    current = normalize_text_artifacts(current_scope)
    offer = normalize_text_artifacts(offer_scope)
    if not current or not offer:
        return False
    if is_weak_scope_signal(current):
        return True
    current_tokens = _content_tokens(current)
    offer_tokens = _content_tokens(offer)
    if len(current_tokens) <= 5 and len(offer_tokens) >= len(current_tokens) + 2:
        return True
    if any(token in current.lower() for token in {"budget", "quote", "price", "cost", "urgent", "asap", "ivide", "here"}) and len(offer_tokens) >= 4:
        return True
    return False


def _prune_low_signal_term_changes(changes: Dict[str, Any], *, current_terms: Dict[str, Any]) -> Dict[str, Any]:
    pruned = dict(changes or {})
    scope = str(pruned.get("scope_of_work") or "").strip()
    current_scope = str(current_terms.get("scope_of_work") or "").strip()
    if scope and is_weak_scope_signal(scope) and current_scope and not is_weak_scope_signal(current_scope):
        pruned.pop("scope_of_work", None)
    return _sanitize_term_payload(pruned)


def _sanitize_term_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    cleaned = dict(payload or {})
    for key in (
        "conditions",
        "materials",
        "deliverables",
        "client_responsibilities",
        "provider_responsibilities",
        "assumptions",
    ):
        if key not in cleaned:
            continue
        values = _clean_term_list_items(key, cleaned.get(key))
        if values:
            cleaned[key] = values
        else:
            cleaned.pop(key, None)
    return cleaned


def _clean_term_list_items(key: str, value: Any) -> List[str]:
    cleaned: List[str] = []
    for item in _term_list(value):
        normalized = normalize_text_artifacts(item).lower()
        if not normalized:
            continue
        if is_non_commercial_update_message(normalized):
            continue
        if key == "conditions":
            if normalized in {"approved", "approve", "approval", "approved."}:
                continue
            if not _looks_like_operating_condition(normalized):
                continue
        if item not in cleaned:
            cleaned.append(item)
    return cleaned[:8]


def _extract_condition_phrases(message: str) -> List[str]:
    phrases: List[str] = []
    for chunk in normalize_text_artifacts(message).replace("\n", ". ").split("."):
        candidate = chunk.strip(" ,;-")
        if not candidate:
            continue
        if _looks_like_operating_condition(candidate.lower()) and candidate not in phrases:
            phrases.append(candidate)
    return phrases[:4]


def _looks_like_operating_condition(text: str) -> bool:
    normalized = normalize_text_artifacts(text).lower()
    return any(
        token in normalized
        for token in {
            "advance",
            "payment",
            "balance",
            "completion",
            "arrival",
            "access",
            "warranty",
            "guarantee",
            "support",
            "materials",
            "material",
            "revision",
            "revisit",
            "weather",
            "schedule",
            "included",
            "include",
            "excluded",
            "exclude",
            "extra",
        }
    )


def _reset_signing_session_patch() -> Dict[str, Any]:
    return {
        "contract_terms_url": "",
        "contract_sent_at": None,
        "prepared_for_version": 0,
        "signed_at": None,
    }


def _content_tokens(text: str) -> set[str]:
    stop_words = {"the", "and", "for", "with", "that", "this", "from", "your", "need", "want", "quote", "price", "service"}
    return content_tokens(text, stop_words=stop_words)


def _extract_money_amount(text: str) -> float | None:
    return extract_money_amount(text)


def _extract_timeline_phrase(text: str) -> str:
    return extract_timeline_phrase(text)


def _extract_scope_signal(text: str) -> str:
    return extract_scope_signal(text)


def _apply_agreement_state(agreement_id: str, next_state: str, business_id: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    updated = get_collection("agreements").find_one_and_update(
        {"agreement_id": agreement_id, "business_id": business_id},
        {"$set": {"state": next_state, "updated_at": utc_now(), **(metadata or {})}},
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        raise ValueError("Agreement not found.")
    get_collection("interaction_events").insert_one(
        {
            "business_id": business_id,
            "phone": str(updated.get("client_phone") or ""),
            "kind": "session_state_update",
            "payload": {"agreement_id": agreement_id, "state": next_state, "metadata": metadata or {}},
            "created_at": utc_now(),
        }
    )
    return updated


def _idempotency_key(prefix: str, payload: Dict[str, Any]) -> str:
    return hashlib.sha256(f"{prefix}:{repr(sorted(payload.items()))}".encode("utf-8")).hexdigest()
