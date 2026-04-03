from __future__ import annotations

from typing import Any, Dict

from app.services.agent.session import infer_focus, normalize_sales_session


APPROVED_OR_LATER_STATES = {"contractor_approved", "negotiation", "agreed", "confirmation_pending", "signed"}
NEGOTIATION_OR_LATER_STATES = {"negotiation", "agreed", "confirmation_pending", "signed"}
PRE_SIGN_STATES = {"draft_created", "pending_contractor", "contractor_approved", "negotiation", "agreed", "confirmation_pending"}


def infer_deal_snapshot(state: Dict[str, Any]) -> Dict[str, Any]:
    agreement_context = dict(state.get("agreement_context") or {})
    contract_context = dict(agreement_context.get("contract_context") or {})
    sales_session = normalize_sales_session(state.get("sales_session") or {})
    readiness = dict(contract_context.get("readiness") or {})
    ambiguity = dict(contract_context.get("ambiguity_prevention") or {})
    assumptions = dict(contract_context.get("assumption_detection") or {})
    active_offer = dict(sales_session.get("active_offer") or {})
    provider_consultation = dict(sales_session.get("provider_consultation") or {})
    negotiation = dict(sales_session.get("negotiation") or {})
    signing = dict(sales_session.get("signing") or {})

    agreement_state = str(agreement_context.get("state") or "").strip()
    active_agreement_id = str(state.get("last_agreement_id") or sales_session.get("active_agreement_id") or agreement_context.get("agreement_id") or "").strip()
    provider_approved = bool(active_offer.get("provider_approved")) or agreement_state in APPROVED_OR_LATER_STATES
    client_offer_presented = bool(active_offer.get("presented_to_client")) or agreement_state in NEGOTIATION_OR_LATER_STATES
    signing_in_flight = bool(signing.get("contract_sent_at")) or agreement_state == "confirmation_pending"
    signed = bool(signing.get("signed_at")) or agreement_state == "signed" or str(sales_session.get("status") or "") == "won"
    clarity_pending = _dedupe_count(
        list(readiness.get("pending_items") or [])
        + list(ambiguity.get("flags") or [])
        + list(assumptions.get("flags") or [])
    )
    contract_ready = bool(readiness.get("ready")) and clarity_pending == 0
    provider_consultation_pending = str(provider_consultation.get("status") or "") == "awaiting" or str(negotiation.get("awaiting_party") or "") == "provider"
    negotiation_active = bool(negotiation.get("rounds")) or agreement_state in {"negotiation", "agreed"}
    has_terms = bool(active_offer.get("terms") or agreement_context.get("terms"))
    needs_provider_approval = bool(active_agreement_id and has_terms and not provider_approved and not signed)
    can_prepare_contract = bool(active_agreement_id and provider_approved and client_offer_presented and not signed)
    can_close = bool(can_prepare_contract and contract_ready)
    can_follow_up = bool(active_agreement_id and not signed)
    can_change_order = bool(active_agreement_id and signed)
    focus = infer_focus(sales_session)
    if not active_agreement_id and has_terms:
        focus = "prepare_offer"
    if clarity_pending and not signed and not signing_in_flight:
        focus = "clarify"

    return {
        "agreement_id": active_agreement_id,
        "agreement_state": agreement_state or ("signed" if signed else ""),
        "focus": focus,
        "has_active_deal": bool(active_agreement_id),
        "has_terms": has_terms,
        "provider_approved": provider_approved,
        "client_offer_presented": client_offer_presented,
        "provider_consultation_pending": provider_consultation_pending,
        "negotiation_active": negotiation_active,
        "signing_in_flight": signing_in_flight,
        "signed": signed,
        "contract_ready": contract_ready,
        "clarity_pending_count": clarity_pending,
        "needs_provider_approval": needs_provider_approval,
        "can_prepare_contract": can_prepare_contract,
        "can_close": can_close,
        "can_follow_up": can_follow_up,
        "can_change_order": can_change_order,
        "has_recent_delay_signal": bool((sales_session.get("lead") or {}).get("delay_signals")),
        "pre_sign": agreement_state in PRE_SIGN_STATES or (bool(active_agreement_id) and not signed),
    }


def deal_phase(snapshot: Dict[str, Any]) -> str:
    if snapshot.get("signed"):
        return "post_agreement"
    if snapshot.get("signing_in_flight"):
        return "confirmation_pending"
    if snapshot.get("provider_consultation_pending"):
        return "pending_contractor"
    if snapshot.get("provider_approved") and snapshot.get("clarity_pending_count"):
        return "negotiation"
    if snapshot.get("provider_approved"):
        return "contractor_approved"
    if snapshot.get("has_active_deal"):
        return "draft_created"
    return "discovery"


def permission_summary(snapshot: Dict[str, Any]) -> Dict[str, bool]:
    return {
        "create_draft": not snapshot.get("signed"),
        "send_for_provider_approval": snapshot.get("has_active_deal") and not snapshot.get("provider_approved") and not snapshot.get("signed"),
        "record_negotiation": snapshot.get("has_active_deal") and not snapshot.get("signed"),
        "confirm_agreement": snapshot.get("can_prepare_contract"),
        "finalize_contract": snapshot.get("signing_in_flight") or snapshot.get("signed"),
        "create_change_order": snapshot.get("can_change_order"),
        "schedule_followup": snapshot.get("can_follow_up"),
    }


def _dedupe_count(items: list[Any]) -> int:
    seen: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.append(text)
    return len(seen)
