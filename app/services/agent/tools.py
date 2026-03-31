from __future__ import annotations

import hashlib
import logging
import re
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
from app.services.agent.learning import get_tool_policy_stats, record_event, record_tool_outcome, update_learning_profile
from app.services.agent.commercial_intelligence import interpret_negotiation_with_llm, select_offer_with_llm
from app.services.agent.responder import compose_contextual_message
from app.services.agent.session import append_session_note
from app.services.agent.types import ToolObservation
from app.services.intelligence.automation import _queue_automation_event
from app.services.vendor import get_business_profile, send_whatsapp_message


ToolHandler = Callable[[Dict[str, Any], Dict[str, Any], Dict[str, Any], str], ToolObservation]
logger = logging.getLogger(__name__)


TOOL_REGISTRY: Dict[str, Dict[str, Any]] = {
    "inspect_customer_context": {"description": "Inspect client history and active agreement context.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": True, "base_score": 0.78},
    "inspect_business_context": {"description": "Inspect business logic, sales persona, offers, and communication constraints.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": True, "base_score": 0.7},
    "inspect_memory_context": {"description": "Retrieve semantic memory for the live sales negotiation.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": True, "base_score": 0.66},
    "create_agreement_draft": {"description": "Create or refresh a draft deal from the current service offer.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.95},
    "send_to_contractor_for_approval": {"description": "Consult the service provider and request approval for the draft offer.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.93},
    "contractor_approve": {"description": "Record explicit service-provider approval and optionally present the offer to the client.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.97},
    "update_agreement_terms": {"description": "Revise agreement terms and keep version diffs.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.94},
    "record_negotiation_event": {"description": "Record a negotiation turn and relay it between client and provider.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.91},
    "confirm_agreement": {"description": "Move an agreed deal into confirmation pending and send the contract signing link.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.96},
    "finalize_contract": {"description": "Finalize a confirmed contract into signed state.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.96},
    "schedule_followup": {"description": "Schedule a reminder using the automation system.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.84},
    "respond": {"description": "Reply directly when no tool is required.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.1},
}


def available_tools(user_role: str) -> List[Dict[str, Any]]:
    return [{"name": name, "description": meta["description"], "internal": meta["internal"], "domains": sorted(meta["domains"])} for name, meta in TOOL_REGISTRY.items() if user_role in meta["roles"]]


def rank_tools(*, user: Dict[str, Any], state: Dict[str, Any], analysis: Dict[str, Any], strategy: Dict[str, Any], learning_profile: Dict[str, Any], scratchpad: Optional[List[ToolObservation]] = None) -> List[Dict[str, Any]]:
    role = user.get("role", "customer")
    phase = analysis.get("phase", (state.get("workflow") or {}).get("stage", "discovery"))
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
        if phase == "discovery" and name in {"inspect_customer_context", "inspect_business_context", "create_agreement_draft"}:
            score += 0.26
        if phase == "draft_created" and name == "send_to_contractor_for_approval":
            score += 0.35
        if phase == "pending_contractor" and name == "contractor_approve":
            score += 0.36
        if phase == "contractor_approved" and name in {"record_negotiation_event", "update_agreement_terms"}:
            score += 0.24
        if phase == "negotiation" and name in {"record_negotiation_event", "update_agreement_terms"}:
            score += 0.32
        if phase == "agreed" and name == "confirm_agreement":
            score += 0.34
        if phase == "confirmation_pending" and name == "finalize_contract":
            score += 0.34
        if phase in {"pending_contractor", "negotiation", "agreed", "confirmation_pending"} and name == "schedule_followup":
            score += 0.2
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
    provider_phone = str(args.get("contractor_phone") or state.get("last_contractor_phone") or business.get("vendor_phone") or "").strip()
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
    return ToolObservation(
        tool="create_agreement_draft",
        ok=True,
        message="draft_offer_ready_internal",
        data={"agreement_id": agreement["agreement_id"], "state": agreement["state"], "version": version["version_number"], "terms": version["terms"], "default_offer": default_offer or {}, "customer_visible": False},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "draft_created", "required_slots": ["scope", "price", "timeline", "contractor_phone"], "filled_slots": {"scope": True, "price": True, "timeline": True, "contractor_phone": bool(agreement["contractor_phone"])}, "next_question": ""},
            "agreement_context": {"agreement_id": agreement["agreement_id"], "client_phone": agreement["client_phone"], "contractor_phone": agreement["contractor_phone"], "phase": "draft_created", "terms": version["terms"], "updated_at": utc_now().isoformat(), "state": agreement["state"]},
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
    send_result = send_whatsapp_message(
        agreement["contractor_phone"],
        _provider_review_summary(business, agreement_id, agreement, version),
        from_number=business.get("whatsapp_number"),
        business_id=business_id,
        notification_type="contractor_approval",
        metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("contractor_approval", {"agreement_id": agreement_id, "version": version.get("version_number")})},
    )
    queue_entry = create_contractor_queue_entry(agreement_id=agreement_id, contractor_phone=agreement["contractor_phone"], business_id=business_id)
    updated = _apply_agreement_state(agreement_id, "pending_contractor", business_id)
    record_event("contractor_queue_created", business_id=business_id, phone=user["phone"], payload={"agreement_id": agreement_id, "expires_at": queue_entry.get("expires_at")})
    return ToolObservation(
        tool="send_to_contractor_for_approval",
        ok=True,
        message="I’m checking the best approved offer with the service provider now. I’ll send the confirmed option as soon as they reply.",
        data={"agreement_id": agreement_id, "state": updated["state"], "queue_status": queue_entry.get("status"), "message_result": send_result, "customer_visible": True},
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
    mark_contractor_queue_responded(agreement_id, str(agreement.get("contractor_phone") or ""))
    updated = _apply_agreement_state(agreement_id, "contractor_approved", business_id, metadata={"updated_at": utc_now()})
    version = get_current_version(agreement_id) or {}
    customer_message = _client_offer_message(business, agreement_id, version)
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
        data={"agreement_id": agreement_id, "state": updated["state"], "client_message": customer_message, "customer_visible": True},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "contractor_approved", "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"phase": "contractor_approved", "state": updated["state"]},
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
                "current_focus": "negotiate",
            },
        },
    )


def _tool_update_agreement_terms(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="update_agreement_terms", ok=False, message="", error="Agreement not found.")
    updated = persist_agreement_terms(agreement_id=agreement_id, terms=dict(args.get("terms") or {}), created_by=str(args.get("created_by") or "agent"), business_id=business_id, metadata={"idempotency_key": _idempotency_key("update_terms", args)})
    active_state = "negotiation"
    _apply_agreement_state(agreement_id, active_state, business_id)
    return ToolObservation(
        tool="update_agreement_terms",
        ok=True,
        message=f"Agreement updated to version {updated['version']['version_number']}.",
        data={"agreement_id": agreement_id, "version": updated["version"]["version_number"], "terms": updated["version"]["terms"], "state": active_state, "diff": updated["version"]["metadata"]["diff"], "customer_visible": True},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": active_state, "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"agreement_id": agreement_id, "phase": active_state, "terms": updated["version"]["terms"], "updated_at": utc_now().isoformat(), "state": active_state},
            "sales_session": {
                "active_offer": {
                    "terms": updated["version"]["terms"],
                    "provider_approved": str(args.get("created_by") or "agent") == "vendor",
                    "updated_at": utc_now().isoformat(),
                },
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
    active_state = "negotiation"
    _apply_agreement_state(agreement_id, active_state, business_id)
    contractor_phone = str(agreement.get("contractor_phone") or "")
    client_phone = str(agreement.get("client_phone") or "")
    relay_message = ""
    observation_message = "Negotiation event recorded."
    offer_terms = current_terms
    offer_version = int(current_version.get("version_number") or 0)
    provider_decision = ""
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
    elif client_phone and sender == "vendor":
        provider_decision = _classify_provider_decision(
            str(args.get("message") or ""),
            normalized_changes,
            current_terms=current_terms,
            business=business,
            sales_session=dict(state.get("sales_session") or {}),
            memory=dict(args.get("memory") or {}),
        )
        revised_terms = _merge_term_updates(current_terms, normalized_changes)
        if revised_terms != current_terms:
            updated = persist_agreement_terms(
                agreement_id=agreement_id,
                terms=revised_terms,
                created_by="vendor",
                business_id=business_id,
                metadata={"idempotency_key": _idempotency_key("provider_counter_terms", {"agreement_id": agreement_id, "event_id": event["event_id"]})},
            )
            offer_terms = dict(updated["version"]["terms"] or {})
            offer_version = int(updated["version"]["version_number"] or offer_version)
        relay_message = _client_counter_offer_message(
            business,
            agreement_id,
            event,
            terms=offer_terms,
            decision=provider_decision,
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
            "latest_provider_position": str(args.get("message") or "") if sender == "vendor" else str((state.get("sales_session") or {}).get("negotiation", {}).get("latest_provider_position") or ""),
            "last_counter_offer": normalized_changes,
        },
        "provider_consultation": {
            "status": "awaiting" if sender in {"client", "agent"} else "responded",
            "reason": "negotiation",
            "awaiting_since": utc_now().isoformat() if sender in {"client", "agent"} else None,
            "last_response": str(args.get("message") or "") if sender == "vendor" else str((state.get("sales_session") or {}).get("provider_consultation", {}).get("last_response") or ""),
        },
        "active_offer": {
            "terms": offer_terms,
            "client_status": "rejected" if provider_decision == "reject" else "negotiating",
            "provider_approved": sender == "vendor" and provider_decision != "reject",
            "presented_to_client": sender == "vendor",
            "version_number": offer_version,
            "updated_at": utc_now().isoformat(),
        },
        "lead": {
            "objections": append_session_note(list((state.get("sales_session") or {}).get("lead", {}).get("objections") or []), str(args.get("message") or "")),
        },
    }
    return ToolObservation(
        tool="record_negotiation_event",
        ok=True,
        message=observation_message,
        data={"agreement_id": agreement_id, "event_id": event["event_id"], "structured_changes": event["structured_changes"], "sender": event["sender"], "state": active_state, "relay_message": relay_message, "provider_decision": provider_decision, "terms": offer_terms, "customer_visible": True},
        state_patch={"workflow": {"name": "agreement_lifecycle", "stage": active_state, "required_slots": [], "filled_slots": {}, "next_question": ""}, "agreement_context": {"phase": active_state, "updated_at": utc_now().isoformat(), "state": active_state}, "sales_session": sales_patch},
    )


def _tool_confirm_agreement(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    business = get_business_profile(business_id)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="confirm_agreement", ok=False, message="", error="Agreement not found.")
    allowed_states = {"contractor_approved", "negotiation", "agreed", "confirmation_pending"}
    if str(agreement.get("state") or "") not in allowed_states:
        return ToolObservation(tool="confirm_agreement", ok=False, message="", error="Agreement is not allowed to move into confirmation yet.")
    updated = _apply_agreement_state(agreement_id, "confirmation_pending", business_id, metadata={"last_confirmation": {"mode": "proof", "message_id": str(args.get("message_id") or ""), "timestamp": str(args.get("timestamp") or utc_now().isoformat()), "text": str(args.get("confirmation_text") or "YES")}})
    contract_link = _contract_link(business, agreement_id, agreement)
    send_whatsapp_message(
        str(agreement.get("client_phone") or user["phone"]),
        _signing_message(business, agreement_id, contract_link),
        from_number=business.get("whatsapp_number"),
        business_id=business_id,
        notification_type="contract_signing",
        metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("contract_signing", {"agreement_id": agreement_id, "state": updated.get("state")})},
    )
    return ToolObservation(
        tool="confirm_agreement",
        ok=True,
        message="The client accepted. I’ve sent the contract link and signature step so we can close it cleanly.",
        data={"agreement_id": agreement_id, "state": updated["state"], "confirmation": updated.get("last_confirmation", {}), "contract_link": contract_link, "customer_visible": True},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "confirmation_pending", "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"phase": "confirmation_pending", "updated_at": utc_now().isoformat(), "state": updated["state"]},
            "sales_session": {
                "active_offer": {"client_status": "accepted", "updated_at": utc_now().isoformat()},
                "signing": {"contract_terms_url": contract_link, "contract_sent_at": utc_now().isoformat()},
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
    link = _contract_link(business, agreement_id, agreement)
    updated = _apply_agreement_state(agreement_id, "signed", business_id, metadata={"contract_link": link, "last_confirmation": {"mode": "contract", "message_id": str(args.get("message_id") or ""), "timestamp": str(args.get("timestamp") or utc_now().isoformat()), "otp_verified": bool(args.get("otp_verified", True))}})
    send_whatsapp_message(
        str(agreement.get("client_phone") or user["phone"]),
        f"Perfect. Your agreement is confirmed and signed. Contract reference: {agreement_id}.",
        from_number=business.get("whatsapp_number"),
        business_id=business_id,
        notification_type="contract_signed",
        metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("contract_signed", {"agreement_id": agreement_id})},
    )
    return ToolObservation(
        tool="finalize_contract",
        ok=True,
        message="Contract finalized and signed.",
        data={"agreement_id": agreement_id, "state": updated["state"], "contract_link": link, "customer_visible": True},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "signed", "required_slots": [], "filled_slots": {}, "next_question": ""},
            "agreement_context": {"phase": "signed", "updated_at": utc_now().isoformat(), "state": updated["state"]},
            "sales_session": {
                "signing": {"contract_terms_url": link, "signed_at": utc_now().isoformat()},
                "active_offer": {"client_status": "signed", "updated_at": utc_now().isoformat()},
                "status": "won",
                "current_focus": "signed",
            },
        },
    )


def _tool_schedule_followup(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="schedule_followup", ok=False, message="", error="Agreement not found.")
    payload = {"agreement_id": agreement_id, "state": agreement.get("state"), "reason": str(args.get("reason") or "client_delayed"), "contractor_phone": agreement.get("contractor_phone")}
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


def _provider_review_summary(business: Dict[str, Any], agreement_id: str, agreement: Dict[str, Any], version: Dict[str, Any]) -> str:
    terms = dict(version.get("terms") or {})
    fallback = (
        f"Client deal review {agreement_id}\n"
        f"Business: {business.get('name', 'Service business')}\n"
        f"Client: {agreement.get('client_phone', '')}\n"
        f"Scope: {terms.get('scope_of_work', '')}\n"
        f"Price: Rs {float(terms.get('price', 0.0)):.2f}\n"
        f"Timeline: {terms.get('timeline', '')}\n"
        f"Conditions: {', '.join(terms.get('conditions') or []) or 'None listed'}\n"
        "Reply APPROVED, REJECTED, or send revisions/counter terms for the client."
    )
    return compose_contextual_message(
        audience="provider",
        purpose="provider_review",
        business=business,
        payload={"agreement_id": agreement_id, "client_phone": agreement.get("client_phone", ""), "terms": terms},
        fallback=fallback,
    )


def _client_offer_message(business: Dict[str, Any], agreement_id: str, version: Dict[str, Any]) -> str:
    terms = dict(version.get("terms") or {})
    conditions = terms.get("conditions") or []
    lines = [
        f"Here’s the approved offer from {business.get('name', 'our team')}:",
        f"Scope: {terms.get('scope_of_work', '')}",
        f"Price: Rs {float(terms.get('price', 0.0)):.2f}",
        f"Timeline: {terms.get('timeline', '')}",
    ]
    if conditions:
        lines.append(f"Conditions: {', '.join(str(item) for item in conditions)}")
    lines.append("If you want to go ahead, reply YES and I’ll send the contract link. If you want changes, tell me exactly what you want adjusted.")
    fallback = "\n".join(lines)
    return compose_contextual_message(
        audience="client",
        purpose="present_offer",
        business=business,
        payload={"agreement_id": agreement_id, "terms": terms},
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


def _client_counter_offer_message(business: Dict[str, Any], agreement_id: str, event: Dict[str, Any], *, terms: Dict[str, Any], decision: str) -> str:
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
        lines.append("If this works for you, reply YES and I’ll send the contract link. If not, tell me what you want adjusted and I’ll take it back for review.")
        fallback = "\n".join(lines)
    return compose_contextual_message(
        audience="client",
        purpose="client_counter_offer",
        business=business,
        payload={"agreement_id": agreement_id, "decision": decision, "terms": terms, "event": event},
        fallback=fallback,
    )


def _contract_link(business: Dict[str, Any], agreement_id: str, agreement: Dict[str, Any]) -> str:
    custom = str(business.get("contract_terms_url") or "").strip()
    if custom:
        separator = "&" if "?" in custom else "?"
        return f"{custom}{separator}agreement_id={agreement_id}"
    token = hashlib.sha256(f"{agreement_id}:{agreement.get('current_version', 0)}".encode("utf-8")).hexdigest()[:16]
    return f"https://contracts.local/agreements/{agreement_id}?token={token}"


def _signing_message(business: Dict[str, Any], agreement_id: str, contract_link: str) -> str:
    fallback = (
        f"Great, we’re aligned on the offer.\n"
        f"Please review the contract terms and sign here: {contract_link}\n"
        f"Once you’ve signed, reply SIGNED for reference {agreement_id} and I’ll confirm everything."
    )
    return compose_contextual_message(
        audience="client",
        purpose="signing",
        business=business,
        payload={"agreement_id": agreement_id, "contract_link": contract_link},
        fallback=fallback,
    )


def _select_default_offer(business: Dict[str, Any], args: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    explicit = str(args.get("offer_id") or "").strip()
    offers = [row for row in list(business.get("default_offers") or []) if row.get("active", True)]
    if explicit:
        for offer in offers:
            if str(offer.get("offer_id") or "") == explicit:
                return dict(offer) | {"match_score": 1.0, "match_reason": "Selected explicitly by offer ID."}
    if not offers:
        return {}
    llm_selected = select_offer_with_llm(
        business=business,
        offers=offers,
        user_message=str(args.get("raw_message") or ""),
        current_terms=dict(args.get("terms") or {}),
        sales_session=dict(state.get("sales_session") or {}),
        memory=dict(args.get("memory") or {}),
    )
    if llm_selected:
        return llm_selected

    query_parts = [
        str(args.get("raw_message") or ""),
        str((args.get("terms") or {}).get("scope_of_work") or ""),
        str((args.get("terms") or {}).get("timeline") or ""),
    ]
    query = " ".join(part for part in query_parts if part).strip()
    budget = _extract_money_amount(query)
    desired_timeline = _extract_timeline_phrase(query)
    query_tokens = _content_tokens(query)

    best_offer: Dict[str, Any] = {}
    best_score = -1.0
    best_reason = "No strong semantic match. Using the closest active default offer."
    for offer in offers:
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
        if score > best_score:
            best_score = score
            best_offer = dict(offer)
            best_reason = ", ".join(reasons) if reasons else best_reason
    return best_offer | {"match_score": round(best_score, 3), "match_reason": best_reason, "selection_mode": "heuristic"}


def _merge_terms_with_offer(terms: Dict[str, Any], offer: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(terms or {})
    merged.setdefault("scope_of_work", str(offer.get("scope_of_work") or offer.get("summary") or ""))
    merged.setdefault("price", float(offer.get("price") or 0.0))
    merged.setdefault("timeline", str(offer.get("timeline") or ""))
    merged.setdefault("conditions", list(offer.get("conditions") or []))
    merged.setdefault("milestones", [])
    merged.setdefault("materials", [])
    return merged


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
    normalized = dict(changes or {})
    if llm_interpretation:
        normalized.update({key: value for key, value in llm_interpretation.items() if key not in {"decision", "confidence"} and value not in ("", None, [])})
    amount = _extract_money_amount(str(normalized.get("price") or "") or message)
    timeline = str(normalized.get("timeline") or _extract_timeline_phrase(message) or "").strip()
    scope = str(normalized.get("scope_of_work") or _extract_scope_signal(message) or "").strip()
    if amount is not None:
        normalized["price"] = amount
    if timeline:
        normalized["timeline"] = timeline
    if scope:
        normalized["scope_of_work"] = scope
    if "conditions" in normalized and isinstance(normalized["conditions"], str):
        normalized["conditions"] = [line.strip() for line in str(normalized["conditions"]).splitlines() if line.strip()]
    if not normalized.get("conditions") and any(token in str(message or "").lower() for token in {"advance", "payment", "warranty", "materials", "visit", "revision"}):
        normalized["conditions"] = [str(message or "").strip()]
    normalized["notes"] = str(normalized.get("notes") or message or "").strip()
    for key in ("price", "timeline", "scope_of_work"):
        if normalized.get(key) == current_terms.get(key):
            normalized.pop(key, None)
    if llm_interpretation.get("decision"):
        normalized["decision"] = str(llm_interpretation.get("decision") or "").strip().lower()
    if llm_interpretation.get("confidence") not in (None, ""):
        normalized["confidence"] = float(llm_interpretation.get("confidence") or 0.0)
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
        sender="vendor",
        message=message,
        current_terms=current_terms,
        business=business,
        sales_session=sales_session,
        memory=memory,
    )
    if str(llm_interpretation.get("decision") or "").strip().lower() in {"approve", "counter", "reject", "clarify"}:
        return str(llm_interpretation.get("decision") or "").strip().lower()
    lowered = str(message or "").lower()
    revised_terms = _merge_term_updates(current_terms, changes)
    has_revision = revised_terms != current_terms
    if any(token in lowered for token in {"reject", "decline", "can't", "cannot", "not possible", "unable"}):
        return "reject"
    if has_revision or any(token in lowered for token in {"counter", "instead", "can do", "revise", "adjust"}):
        return "counter"
    if any(token in lowered for token in {"approved", "approve", "looks good", "go ahead", "works", "yes"}):
        return "approve"
    return "counter" if changes else "clarify"


def _merge_term_updates(current_terms: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(current_terms or {})
    if changes.get("scope_of_work"):
        merged["scope_of_work"] = str(changes.get("scope_of_work") or "").strip()
    if changes.get("price") not in (None, ""):
        merged["price"] = float(changes.get("price") or 0.0)
    if changes.get("timeline"):
        merged["timeline"] = str(changes.get("timeline") or "").strip()
    if changes.get("conditions"):
        merged["conditions"] = [str(item).strip() for item in list(changes.get("conditions") or []) if str(item).strip()]
    merged.setdefault("milestones", list(current_terms.get("milestones") or []))
    merged.setdefault("materials", list(current_terms.get("materials") or []))
    return merged


def _format_change_summary(changes: Dict[str, Any]) -> str:
    parts: List[str] = []
    if changes.get("scope_of_work"):
        parts.append(f"scope -> {changes['scope_of_work']}")
    if changes.get("price") not in (None, ""):
        parts.append(f"price -> Rs {float(changes['price']):.2f}")
    if changes.get("timeline"):
        parts.append(f"timeline -> {changes['timeline']}")
    if changes.get("conditions"):
        parts.append(f"conditions -> {', '.join(str(item) for item in list(changes.get('conditions') or []))}")
    if changes.get("notes") and not parts:
        parts.append(str(changes.get("notes") or ""))
    return "; ".join(part for part in parts if part)


def _content_tokens(text: str) -> set[str]:
    stop_words = {"the", "and", "for", "with", "that", "this", "from", "your", "need", "want", "quote", "price", "service"}
    return {token for token in re.findall(r"[a-z0-9]+", str(text or "").lower()) if len(token) > 2 and token not in stop_words}


def _extract_money_amount(text: str) -> float | None:
    match = re.search(r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lakhs)?", str(text or "").lower())
    if not match:
        return None
    amount = float(match.group(1).replace(",", ""))
    suffix = str(match.group(2) or "").lower()
    if suffix == "k":
        amount *= 1000.0
    elif suffix in {"lakh", "lakhs"}:
        amount *= 100000.0
    return amount


def _extract_timeline_phrase(text: str) -> str:
    lowered = str(text or "").lower()
    match = re.search(r"(\d+\s*(?:to|-)?\s*\d*\s*(?:days|day|weeks|week|months|month))", lowered)
    if match:
        return match.group(1).strip()
    for token in ("same day", "next day", "next week", "asap", "urgent"):
        if token in lowered:
            return token
    return ""


def _extract_scope_signal(text: str) -> str:
    raw = str(text or "").strip()
    lowered = raw.lower()
    for marker in ("need", "want", "include", "remove", "add", "instead", "for"):
        if marker in lowered:
            return raw[lowered.find(marker):][:220].strip(" .,:;-")
    return raw[:220].strip(" .,:;-") if len(raw.split()) <= 24 and any(char.isalpha() for char in raw) else ""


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
