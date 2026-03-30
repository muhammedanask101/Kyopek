from __future__ import annotations

import hashlib
import logging
from typing import Any, Callable, Dict, List, Optional

from app.db.mongo import DEFAULT_BUSINESS_ID, get_collection, utc_now
from app.services.agreement import (
    create_agreement,
    get_agreement,
    get_current_version,
    record_negotiation_event as persist_negotiation_event,
    transition_agreement_status,
    update_agreement_terms as persist_agreement_terms,
)
from app.services.agent.learning import get_tool_policy_stats, record_event, record_tool_outcome, update_learning_profile
from app.services.agent.types import ToolObservation
from app.services.intelligence.automation import _queue_automation_event
from app.services.vendor import send_whatsapp_message, send_whatsapp_message_async


ToolHandler = Callable[[Dict[str, Any], Dict[str, Any], Dict[str, Any], str], ToolObservation]
logger = logging.getLogger(__name__)


TOOL_REGISTRY: Dict[str, Dict[str, Any]] = {
    "inspect_customer_context": {"description": "Inspect client history and active agreement context.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": True, "base_score": 0.78},
    "inspect_support_context": {"description": "Inspect open support issues that may block agreement flow.", "roles": {"customer", "vendor"}, "domains": {"support"}, "internal": True, "base_score": 0.72},
    "inspect_business_context": {"description": "Inspect business profile and communication constraints.", "roles": {"customer", "vendor"}, "domains": {"agreement", "support"}, "internal": True, "base_score": 0.64},
    "inspect_memory_context": {"description": "Retrieve semantic memory for current negotiation.", "roles": {"customer", "vendor"}, "domains": {"agreement", "support"}, "internal": True, "base_score": 0.66},
    "create_agreement_draft": {"description": "Create or refresh an agreement draft with structured terms.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.95},
    "send_to_contractor_for_approval": {"description": "Send the current draft to the contractor for approval.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.92},
    "update_agreement_terms": {"description": "Revise agreement terms while preserving version history.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.94},
    "record_negotiation_event": {"description": "Record a negotiation turn and structured change request.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.91},
    "confirm_agreement": {"description": "Capture proof-mode or contract-mode confirmation.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.97},
    "generate_contract_link": {"description": "Generate a contract link for external signing.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.88},
    "schedule_followup": {"description": "Schedule a reminder using the automation system.", "roles": {"customer", "vendor"}, "domains": {"agreement"}, "internal": False, "base_score": 0.84},
    "respond": {"description": "Reply directly when no tool is required.", "roles": {"customer", "vendor"}, "domains": {"agreement", "support"}, "internal": False, "base_score": 0.1},
}


def available_tools(user_role: str) -> List[Dict[str, Any]]:
    return [
        {"name": name, "description": meta["description"], "internal": meta["internal"], "domains": sorted(meta["domains"])}
        for name, meta in TOOL_REGISTRY.items()
        if user_role in meta["roles"]
    ]


def rank_tools(*, user: Dict[str, Any], state: Dict[str, Any], analysis: Dict[str, Any], strategy: Dict[str, Any], learning_profile: Dict[str, Any], scratchpad: Optional[List[ToolObservation]] = None) -> List[Dict[str, Any]]:
    role = user.get("role", "customer")
    domain = strategy.get("mode", "agreement")
    phase = analysis.get("phase", (state.get("workflow") or {}).get("stage", "discovery"))
    recent_failures = {row.tool for row in (scratchpad or []) if not row.ok}
    global_tool_stats = get_tool_policy_stats(user.get("business_id", DEFAULT_BUSINESS_ID))
    ranked: List[Dict[str, Any]] = []
    for name, meta in TOOL_REGISTRY.items():
        if role not in meta["roles"]:
            continue
        score = float(meta.get("base_score", 0.5))
        if domain in meta["domains"]:
            score += 0.2
        if meta["internal"] and not scratchpad:
            score += 0.08
        if name in recent_failures:
            score -= 0.35
        stats = global_tool_stats.get(name, {})
        attempts = float(stats.get("attempts", 0))
        if attempts:
            score += (float(stats.get("successes", 0.0)) / attempts) * 0.08
        if phase == "discovery" and name in {"inspect_customer_context", "inspect_business_context", "create_agreement_draft"}:
            score += 0.25
        if phase == "contractor_approval" and name in {"send_to_contractor_for_approval", "inspect_memory_context"}:
            score += 0.3
        if phase == "negotiation" and name in {"record_negotiation_event", "update_agreement_terms", "inspect_memory_context"}:
            score += 0.32
        if phase == "agreement_confirmation" and name in {"confirm_agreement", "generate_contract_link"}:
            score += 0.34
        if phase == "followup" and name == "schedule_followup":
            score += 0.36
        if phase == "post_agreement" and name == "respond":
            score += 0.12
        if analysis.get("probable_yes") and name == "confirm_agreement":
            score += 0.35
        if analysis.get("probable_followup") and name == "schedule_followup":
            score += 0.42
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
        "inspect_support_context": _tool_inspect_support_context,
        "inspect_business_context": _tool_inspect_business_context,
        "inspect_memory_context": _tool_inspect_memory_context,
        "create_agreement_draft": _tool_create_agreement_draft,
        "send_to_contractor_for_approval": _tool_send_to_contractor_for_approval,
        "update_agreement_terms": _tool_update_agreement_terms,
        "record_negotiation_event": _tool_record_negotiation_event,
        "confirm_agreement": _tool_confirm_agreement,
        "generate_contract_link": _tool_generate_contract_link,
        "schedule_followup": _tool_schedule_followup,
    }
    handler = handlers.get(action)
    if handler is None:
        return ToolObservation(tool=action, ok=False, message="", error=f"Unknown tool: {action}")
    observation = handler(args, state, user, style)
    if action != "respond":
        update_learning_profile(
            user["phone"],
            user.get("business_id", DEFAULT_BUSINESS_ID),
            message=str(args.get("raw_message") or args.get("message") or ""),
            inferred_intent=action,
            tool_name=action,
            tool_ok=observation.ok,
            products=[],
            vendor_status=str(observation.data.get("status") or ""),
        )
        record_tool_outcome(user.get("business_id", DEFAULT_BUSINESS_ID), tool_name=action, ok=observation.ok, reward=1.0 if observation.ok else -0.7)
    return observation


def _tool_inspect_customer_context(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    agreements = list(get_collection("agreements").find({"business_id": user.get("business_id", DEFAULT_BUSINESS_ID), "client_phone": user["phone"]}).sort("updated_at", -1).limit(3))
    return ToolObservation(tool="inspect_customer_context", ok=True, message="client_context_loaded", data={"recent_agreements": agreements}, internal=True)


def _tool_inspect_support_context(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    tickets = list(get_collection("support_tickets").find({"business_id": user.get("business_id", DEFAULT_BUSINESS_ID), "customer_phone": user["phone"], "status": {"$ne": "resolved"}}).limit(3))
    return ToolObservation(tool="inspect_support_context", ok=True, message="support_context_loaded", data={"open_tickets": tickets}, internal=True)


def _tool_inspect_business_context(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business = get_collection("businesses").find_one({"business_id": user.get("business_id", DEFAULT_BUSINESS_ID)}) or {}
    return ToolObservation(tool="inspect_business_context", ok=True, message="business_context_loaded", data={"business": business}, internal=True)


def _tool_inspect_memory_context(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    memories = list(get_collection("semantic_memory").find({"business_id": user.get("business_id", DEFAULT_BUSINESS_ID), "phone": user["phone"]}).sort("created_at", -1).limit(5))
    return ToolObservation(tool="inspect_memory_context", ok=True, message="memory_context_loaded", data={"memories": memories}, internal=True)


def _tool_create_agreement_draft(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    result = create_agreement(
        business_id=business_id,
        client_phone=str(args.get("client_phone") or user["phone"]),
        contractor_phone=str(args.get("contractor_phone") or state.get("last_contractor_phone") or "").strip(),
        terms=dict(args.get("terms") or {}),
        created_by=str(args.get("created_by") or "agent"),
        metadata={"idempotency_key": _idempotency_key("draft", args)},
    )
    agreement = result["agreement"]
    version = result["version"]
    record_event("agreement_draft_created", business_id=business_id, phone=user["phone"], payload={"agreement_id": agreement["agreement_id"], "version": version["version_number"]})
    message = f"Draft ready for {agreement['contractor_phone']}. Scope: {version['terms']['scope_of_work']}. Price: Rs {float(version['terms']['price']):.2f}. Timeline: {version['terms']['timeline']}."
    return ToolObservation(
        tool="create_agreement_draft",
        ok=True,
        message=message,
        data={"agreement_id": agreement["agreement_id"], "status": agreement["status"], "version": version["version_number"], "terms": version["terms"]},
        state_patch={
            "workflow": {"name": "agreement_lifecycle", "stage": "contractor_approval", "required_slots": ["scope", "price", "timeline", "contractor_phone"], "filled_slots": {"scope": True, "price": True, "timeline": True, "contractor_phone": bool(agreement["contractor_phone"])}, "next_question": ""},
            "agreement_context": {"agreement_id": agreement["agreement_id"], "client_phone": agreement["client_phone"], "contractor_phone": agreement["contractor_phone"], "phase": "contractor_approval", "terms": version["terms"], "updated_at": utc_now().isoformat()},
            "last_agreement_id": agreement["agreement_id"],
            "last_contractor_phone": agreement["contractor_phone"],
        },
    )


def _tool_send_to_contractor_for_approval(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="send_to_contractor_for_approval", ok=False, message="", error="Agreement not found.")
    version = get_current_version(agreement_id) or {}
    if agreement.get("status") == "pending_contractor":
        return ToolObservation(tool="send_to_contractor_for_approval", ok=True, message="Draft already pending contractor approval.", data={"agreement_id": agreement_id, "status": "pending_contractor"})
    body = _contractor_summary(agreement_id, version)
    send_result = send_whatsapp_message(
        agreement["contractor_phone"],
        body,
        from_number=(get_collection("businesses").find_one({"business_id": business_id}) or {}).get("whatsapp_number"),
        business_id=business_id,
        notification_type="contractor_approval",
        metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("contractor_approval", {"agreement_id": agreement_id, "version": version.get("version_number")})},
    )
    updated = transition_agreement_status(agreement_id, status="pending_contractor", business_id=business_id)
    record_event("agreement_sent_to_contractor", business_id=business_id, phone=user["phone"], payload={"agreement_id": agreement_id, "success": send_result.get("success")})
    return ToolObservation(
        tool="send_to_contractor_for_approval",
        ok=True,
        message="Draft sent to contractor for approval.",
        data={"agreement_id": agreement_id, "status": (updated or agreement).get("status"), "message_result": send_result},
        state_patch={"workflow": {"name": "agreement_lifecycle", "stage": "pending_contractor", "required_slots": [], "filled_slots": {}, "next_question": "Waiting for contractor response."}, "agreement_context": {"phase": "contractor_approval"}},
    )


def _tool_update_agreement_terms(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    updated = persist_agreement_terms(agreement_id=agreement_id, terms=dict(args.get("terms") or {}), created_by=str(args.get("created_by") or "agent"), business_id=business_id, metadata={"idempotency_key": _idempotency_key("update_terms", args)})
    current_agreement = transition_agreement_status(agreement_id, status="negotiation", business_id=business_id) or updated["agreement"]
    record_event("agreement_terms_updated", business_id=business_id, phone=user["phone"], payload={"agreement_id": agreement_id, "version": updated["version"]["version_number"]})
    return ToolObservation(
        tool="update_agreement_terms",
        ok=True,
        message=f"Agreement updated to version {updated['version']['version_number']}.",
        data={"agreement_id": agreement_id, "version": updated["version"]["version_number"], "terms": updated["version"]["terms"], "status": current_agreement["status"]},
        state_patch={"workflow": {"name": "agreement_lifecycle", "stage": "negotiation", "required_slots": [], "filled_slots": {}, "next_question": ""}, "agreement_context": {"agreement_id": agreement_id, "phase": "negotiation", "terms": updated["version"]["terms"], "updated_at": utc_now().isoformat()}},
    )


def _tool_record_negotiation_event(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="record_negotiation_event", ok=False, message="", error="Agreement not found.")
    if int(agreement.get("negotiation_rounds") or 0) >= int(args.get("max_rounds") or 6):
        return ToolObservation(tool="record_negotiation_event", ok=False, message="", error="Negotiation round limit reached.")
    event = persist_negotiation_event(
        agreement_id=agreement_id,
        business_id=business_id,
        message=str(args.get("message") or ""),
        structured_changes=dict(args.get("structured_changes") or {}),
        sender=str(args.get("sender") or "agent"),
    )
    transition_agreement_status(agreement_id, status="negotiation", business_id=business_id)
    contractor_phone = str(agreement.get("contractor_phone") or "")
    if contractor_phone and str(args.get("sender") or "") in {"client", "agent"}:
        send_whatsapp_message(
            contractor_phone,
            f"Negotiation update for {agreement_id}: {event['message']}",
            from_number=(get_collection("businesses").find_one({"business_id": business_id}) or {}).get("whatsapp_number"),
            business_id=business_id,
            notification_type="negotiation_update",
            metadata={"agreement_id": agreement_id, "idempotency_key": _idempotency_key("negotiation_forward", {"agreement_id": agreement_id, "event_id": event["event_id"]})},
        )
    record_event("negotiation_recorded", business_id=business_id, phone=user["phone"], payload={"agreement_id": agreement_id, "sender": event["sender"]})
    return ToolObservation(
        tool="record_negotiation_event",
        ok=True,
        message="Negotiation event recorded.",
        data={"agreement_id": agreement_id, "event_id": event["event_id"], "structured_changes": event["structured_changes"], "sender": event["sender"]},
        state_patch={"workflow": {"name": "agreement_lifecycle", "stage": "negotiation", "required_slots": [], "filled_slots": {}, "next_question": ""}, "agreement_context": {"phase": "negotiation", "updated_at": utc_now().isoformat()}},
    )


def _tool_confirm_agreement(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="confirm_agreement", ok=False, message="", error="Agreement not found.")
    mode = str(args.get("mode") or "proof")
    current_status = str(agreement.get("status") or "")
    if current_status not in {"agreed", "contract_sent", "signed", "negotiation", "pending_contractor"}:
        return ToolObservation(tool="confirm_agreement", ok=False, message="", error="Agreement is not ready for confirmation.")
    message_id = str(args.get("message_id") or "")
    timestamp = str(args.get("timestamp") or utc_now().isoformat())
    if mode == "contract":
        updated = transition_agreement_status(agreement_id, status="signed", business_id=business_id, extra_fields={"last_confirmation": {"mode": mode, "message_id": message_id, "timestamp": timestamp}})
        response_message = "Contract confirmation recorded."
    else:
        updated = transition_agreement_status(agreement_id, status="agreed", business_id=business_id, extra_fields={"last_confirmation": {"mode": mode, "message_id": message_id, "timestamp": timestamp, "text": str(args.get("confirmation_text") or "YES")}})
        response_message = "Agreement confirmation recorded."
    record_event("agreement_confirmed", business_id=business_id, phone=user["phone"], payload={"agreement_id": agreement_id, "mode": mode})
    return ToolObservation(
        tool="confirm_agreement",
        ok=True,
        message=response_message,
        data={"agreement_id": agreement_id, "status": (updated or agreement).get("status"), "confirmation": (updated or agreement).get("last_confirmation", {})},
        state_patch={"workflow": {"name": "agreement_lifecycle", "stage": "post_agreement", "required_slots": [], "filled_slots": {}, "next_question": ""}, "agreement_context": {"phase": "post_agreement", "updated_at": utc_now().isoformat()}},
    )


def _tool_generate_contract_link(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="generate_contract_link", ok=False, message="", error="Agreement not found.")
    version = get_current_version(agreement_id) or {}
    token = hashlib.sha256(f"{agreement_id}:{version.get('version_number', 0)}".encode("utf-8")).hexdigest()[:16]
    link = f"https://contracts.local/agreements/{agreement_id}?token={token}"
    updated = transition_agreement_status(agreement_id, status="contract_sent", business_id=business_id, extra_fields={"contract_link": link})
    return ToolObservation(
        tool="generate_contract_link",
        ok=True,
        message=f"Contract link generated: {link}",
        data={"agreement_id": agreement_id, "status": (updated or agreement).get("status"), "contract_link": link},
        state_patch={"workflow": {"name": "agreement_lifecycle", "stage": "agreement_confirmation", "required_slots": [], "filled_slots": {}, "next_question": ""}, "agreement_context": {"phase": "agreement_confirmation"}},
    )


def _tool_schedule_followup(args: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any], style: str) -> ToolObservation:
    business_id = user.get("business_id", DEFAULT_BUSINESS_ID)
    agreement_id = str(args.get("agreement_id") or state.get("last_agreement_id") or "").strip()
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return ToolObservation(tool="schedule_followup", ok=False, message="", error="Agreement not found.")
    payload = {"agreement_id": agreement_id, "status": agreement.get("status"), "reason": str(args.get("reason") or "client_requested_later")}
    _queue_automation_event(business_id, str(agreement.get("client_phone") or user["phone"]), "agreement_followup", payload, score=0.8)
    record_event("agreement_followup_scheduled", business_id=business_id, phone=user["phone"], payload=payload)
    return ToolObservation(
        tool="schedule_followup",
        ok=True,
        message="Follow-up scheduled.",
        data={"agreement_id": agreement_id, "status": agreement.get("status")},
        state_patch={"workflow": {"name": "agreement_lifecycle", "stage": "followup", "required_slots": [], "filled_slots": {}, "next_question": ""}, "agreement_context": {"phase": "followup"}},
    )


def vendor_status_candidates(message: str, business_id: str, learning_profile: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    return []


def _contractor_summary(agreement_id: str, version: Dict[str, Any]) -> str:
    terms = dict(version.get("terms") or {})
    return (
        f"Agreement draft {agreement_id}\n"
        f"Scope: {terms.get('scope_of_work', '')}\n"
        f"Price: Rs {float(terms.get('price', 0.0)):.2f}\n"
        f"Timeline: {terms.get('timeline', '')}\n"
        "Reply APPROVED, REJECTED, or send revisions."
    )


def _idempotency_key(prefix: str, payload: Dict[str, Any]) -> str:
    return hashlib.sha256(f"{prefix}:{repr(sorted(payload.items()))}".encode("utf-8")).hexdigest()
