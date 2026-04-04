from __future__ import annotations

import json
from typing import Any, Dict, List

from app.services.agent.deal_state import infer_deal_snapshot, permission_summary
from app.services.agent.message_intelligence import extract_change_request, extract_contract_terms
from app.services.agent.prompts import build_planner_messages
from app.services.agent.tools import rank_tools
from app.services.agent.types import PlannerDecision, ToolObservation
from app.services.llm import call_agent_llm


SENSITIVE_ACTIONS = {
    "create_agreement_draft",
    "send_to_contractor_for_approval",
    "update_agreement_terms",
    "record_negotiation_event",
    "confirm_agreement",
    "finalize_contract",
    "create_change_order",
}


def _safe_log_line(text: str) -> None:
    print(str(text).encode("ascii", errors="backslashreplace").decode("ascii"))


def _log_planner(event: str, **details: Any) -> None:
    normalized = " ".join(f"{key}={repr(value)}" for key, value in details.items())
    _safe_log_line(f"[agent.planner] {event} {normalized}".rstrip())


def choose_next_action(
    *,
    user_message: str,
    user: Dict[str, Any],
    state: Dict[str, Any],
    memory_payload: Dict[str, Any],
    analysis: Dict[str, Any],
    strategy: Dict[str, Any],
    learning_profile: Dict[str, Any],
    scratchpad: List[ToolObservation],
    max_steps: int,
) -> PlannerDecision:
    focus = _current_focus(state, analysis)
    routed = route_by_phase(focus, user_message, state, analysis)
    if routed:
        return routed
    tool_ranking = rank_tools(
        user=user,
        state=state,
        analysis=analysis,
        strategy=strategy,
        learning_profile=learning_profile,
        scratchpad=scratchpad,
    )
    deterministic = deterministic_phase_action(focus, user_message, state, analysis, user=user)
    if _can_skip_llm(analysis) and deterministic:
        return deterministic
    messages = build_planner_messages(
        user_message=user_message,
        user=user,
        memory=memory_payload,
        tools=tool_ranking[:8],
        scratchpad=[_observation_to_prompt(row) for row in scratchpad[-max_steps:]],
        strategy=strategy,
        analysis=analysis,
    )
    try:
        payload = call_agent_llm(messages, tier=strategy.get("llm_tier", "balanced"))
    except Exception:
        return deterministic or PlannerDecision(action="respond", message=_state_prompt(focus), confidence=0.45)
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return deterministic or PlannerDecision(action="respond", message=_state_prompt(focus), confidence=0.45)
    decision = _payload_to_decision(payload, analysis)
    if _should_run_second_pass(decision, analysis, state):
        try:
            second_payload = call_agent_llm(messages, tier=strategy.get("llm_tier", "balanced"), second_pass=True)
            second_decision = _payload_to_decision(second_payload, analysis)
            if second_decision.action:
                second_decision.metadata["second_pass_used"] = True
                decision = second_decision
        except Exception as exc:
            _log_planner("second_pass_failed", action=decision.action, error=str(exc))
    return _enforce_guardrails(decision, focus, state, analysis, user)


def _payload_to_decision(payload: Dict[str, Any], analysis: Dict[str, Any]) -> PlannerDecision:
    return PlannerDecision(
        action=str(payload.get("action") or "respond").strip() or "respond",
        arguments=dict(payload.get("arguments") or {}),
        message=str(payload.get("message") or "").strip(),
        rationale=str(payload.get("thought") or "").strip(),
        confidence=float(payload.get("confidence") or 0.45),
        plan_steps=list(payload.get("plan_steps") or []),
        goal=dict(payload.get("goal") or {}),
        uncertainty=float(payload.get("uncertainty") or analysis.get("uncertainty") or 0.0),
        metadata={"provider": payload.get("provider"), "model": payload.get("model")},
    )


def _should_run_second_pass(decision: PlannerDecision, analysis: Dict[str, Any], state: Dict[str, Any]) -> bool:
    if decision.action not in SENSITIVE_ACTIONS:
        return False
    if decision.confidence < 0.7 or decision.uncertainty > 0.32:
        return True
    snapshot = dict(analysis.get("deal_snapshot") or infer_deal_snapshot(state))
    if decision.action in {"confirm_agreement", "finalize_contract"} and snapshot.get("clarity_pending_count"):
        return True
    return False


def route_by_phase(phase: str, message: str, state: Dict[str, Any], analysis: Dict[str, Any]) -> PlannerDecision | None:
    snapshot = dict(analysis.get("deal_snapshot") or infer_deal_snapshot(state))
    permissions = permission_summary(snapshot)
    sales_session = dict(state.get("sales_session") or {})
    structured_changes = dict(analysis.get("structured_changes") or {})
    agreement_id = str(snapshot.get("agreement_id") or state.get("last_agreement_id") or sales_session.get("active_agreement_id") or "")
    if _prefer_conversational_answer(analysis, state):
        return None
    lowered = str(message or "").strip().lower()
    consultation = dict(sales_session.get("provider_consultation") or {})
    signing = dict(sales_session.get("signing") or {})
    contract_review = dict(sales_session.get("contract_review") or {})
    progression_risk = _progression_risk(state)

    if phase == "confirmation_pending" and agreement_id and any(token in lowered for token in {"signed", "otp", "done", "confirmed"}):
        return PlannerDecision(action="finalize_contract", arguments={"agreement_id": agreement_id, "otp_verified": True, "raw_message": message}, rationale="legacy_confirmation_pending_finalize_route", confidence=0.92)
    if phase == "agreed" and agreement_id and analysis.get("probable_yes"):
        return PlannerDecision(action="confirm_agreement", arguments={"agreement_id": agreement_id, "confirmation_text": "YES", "raw_message": message}, rationale="legacy_agreed_confirmation_route", confidence=0.91)
    if phase == "pending_contractor" and agreement_id and any(token in lowered for token in {"approved", "approve", "yes contractor"}):
        return PlannerDecision(action="contractor_approve", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="legacy_pending_contractor_approval_route", confidence=0.91)

    if analysis.get("provider_message") and agreement_id and consultation.get("status") == "awaiting":
        if any(token in lowered for token in {"approved", "approve", "yes", "looks good", "go ahead"}) and not analysis.get("counter_offer"):
            return PlannerDecision(action="contractor_approve", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="provider_approved_active_consultation", confidence=0.92)
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": structured_changes, "sender": "service_provider", "raw_message": message}, rationale="provider_counter_or_revision", confidence=0.88)

    if agreement_id and permissions["finalize_contract"] and any(token in lowered for token in {"signed", "otp", "done", "confirmed", "completed"}):
        return PlannerDecision(action="finalize_contract", arguments={"agreement_id": agreement_id, "otp_verified": True, "raw_message": message}, rationale="signing_complete_route", confidence=0.9)

    if agreement_id and permissions["confirm_agreement"] and analysis.get("probable_yes") and not signing.get("contract_sent_at"):
        return PlannerDecision(action="confirm_agreement", arguments={"agreement_id": agreement_id, "confirmation_text": "YES", "raw_message": message}, rationale="client_acceptance_route", confidence=0.9)

    if agreement_id and snapshot.get("clarity_pending_count") and analysis.get("asks_question") and not analysis.get("transactional_intent"):
        return None

    if agreement_id and snapshot.get("clarity_pending_count") and not analysis.get("probable_yes") and not analysis.get("provider_message") and (analysis.get("asks_terms_clarification") or analysis.get("transactional_intent")):
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": structured_changes, "sender": "client", "raw_message": message}, rationale="capture_pre_signing_clarification", confidence=0.82)

    if agreement_id and progression_risk.get("mode") == "ask" and not analysis.get("provider_message") and not analysis.get("asks_question"):
        return PlannerDecision(action="respond", message=_risk_clarification_message(progression_risk, contract_review), rationale="progression_risk_requires_clarification", confidence=0.83)

    if agreement_id and analysis.get("counter_offer"):
        if snapshot.get("signed"):
            return PlannerDecision(action="create_change_order", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": structured_changes, "sender": "client", "raw_message": message}, rationale="post_sign_change_order_route", confidence=0.86)
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": structured_changes, "sender": "client", "raw_message": message}, rationale="client_counter_offer_route", confidence=0.88)

    if agreement_id and analysis.get("probable_followup") and not analysis.get("revives_conversation"):
        return PlannerDecision(action="schedule_followup", arguments={"agreement_id": agreement_id, "reason": "client_delayed", "raw_message": message}, rationale="delay_followup_route", confidence=0.82)

    return None


def decide_action_without_llm(intent: str, workflow: Dict[str, Any], message: str, *, state: Dict[str, Any], analysis: Dict[str, Any]) -> PlannerDecision:
    focus = _current_focus(state, analysis) or analysis.get("phase") or workflow.get("stage") or "qualify"
    return deterministic_phase_action(focus, message, state, analysis, user={"phone": state.get("phone", ""), "role": "customer"}) or PlannerDecision(action="respond", message=_state_prompt(focus), confidence=0.45)


def deterministic_phase_action(phase: str, message: str, state: Dict[str, Any], analysis: Dict[str, Any], *, user: Dict[str, Any]) -> PlannerDecision | None:
    sales_session = dict(state.get("sales_session") or {})
    if _prefer_conversational_answer(analysis, state):
        return None
    snapshot = dict(analysis.get("deal_snapshot") or infer_deal_snapshot(state))
    permissions = permission_summary(snapshot)
    agreement_id = str(snapshot.get("agreement_id") or state.get("last_agreement_id") or sales_session.get("active_agreement_id") or state.get("agreement_context", {}).get("agreement_id") or "")
    provider_phone = sales_session.get("provider_phone") or state.get("last_contractor_phone") or state.get("agreement_context", {}).get("contractor_phone")
    current_terms = dict((sales_session.get("active_offer") or {}).get("terms") or state.get("agreement_context", {}).get("terms") or {})
    extracted_terms = dict(analysis.get("extracted_terms") or extract_contract_terms(message, existing=current_terms))
    structured_changes = dict(analysis.get("structured_changes") or extract_change_request(message, existing=current_terms))
    consultation = dict(sales_session.get("provider_consultation") or {})
    signing = dict(sales_session.get("signing") or {})
    contract_review = dict(sales_session.get("contract_review") or {})
    progression_risk = _progression_risk(state)

    if analysis.get("provider_message") and agreement_id and consultation.get("status") == "awaiting":
        if analysis.get("counter_offer") or any(token in str(message or "").lower() for token in {"change", "revise", "counter", "discount", "instead"}):
            return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": structured_changes, "sender": "service_provider", "raw_message": message}, rationale="provider_revision_after_consultation", confidence=0.88)
        return PlannerDecision(action="contractor_approve", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="provider_approval_after_consultation", confidence=0.91)

    if agreement_id and permissions["finalize_contract"] and any(token in str(message or "").lower() for token in {"signed", "done", "confirmed", "completed"}):
        return PlannerDecision(action="finalize_contract", arguments={"agreement_id": agreement_id, "otp_verified": True, "raw_message": message}, rationale="finalize_after_signing_confirmation", confidence=0.86)

    if agreement_id and permissions["confirm_agreement"] and analysis.get("probable_yes") and not signing.get("contract_sent_at"):
        return PlannerDecision(action="confirm_agreement", arguments={"agreement_id": agreement_id, "confirmation_text": "YES", "raw_message": message}, rationale="client_accepts_offer", confidence=0.85)

    if agreement_id and snapshot.get("clarity_pending_count") and analysis.get("asks_question") and not analysis.get("transactional_intent"):
        return None

    if agreement_id and snapshot.get("clarity_pending_count") and not analysis.get("probable_yes") and (analysis.get("asks_terms_clarification") or analysis.get("transactional_intent")):
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": structured_changes, "sender": "client", "raw_message": message}, rationale="capture_contract_clarification", confidence=0.81)

    if agreement_id and progression_risk.get("mode") == "ask" and not analysis.get("provider_message") and not analysis.get("asks_question"):
        return PlannerDecision(action="respond", message=_risk_clarification_message(progression_risk, contract_review), rationale="risk_engine_blocks_progression", confidence=0.81)

    if agreement_id and analysis.get("counter_offer"):
        if snapshot.get("signed"):
            return PlannerDecision(action="create_change_order", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": structured_changes, "sender": "client", "raw_message": message}, rationale="post_sign_change_order", confidence=0.84)
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": structured_changes, "sender": "client", "raw_message": message}, rationale="client_counter_offer", confidence=0.86)

    if not agreement_id and (analysis.get("asks_pricing") or analysis.get("counter_offer") or analysis.get("buying_signal") or _has_service_signal(message, analysis)):
        return PlannerDecision(
            action="create_agreement_draft",
            arguments={
                "client_phone": user.get("phone", ""),
                "contractor_phone": provider_phone,
                "terms": extracted_terms,
                "created_by": "agent",
                "raw_message": message,
            },
            rationale="draft_offer_from_lead_context",
            confidence=0.8,
        )

    if agreement_id and permissions["send_for_provider_approval"] and (analysis.get("asks_pricing") or analysis.get("counter_offer") or analysis.get("buying_signal")):
        return PlannerDecision(action="send_to_contractor_for_approval", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="consult_provider_before_presenting", confidence=0.83)

    if agreement_id and analysis.get("probable_followup") and not analysis.get("revives_conversation"):
        return PlannerDecision(action="schedule_followup", arguments={"agreement_id": agreement_id, "reason": "client_delayed", "raw_message": message}, rationale="followup_after_delay", confidence=0.8)

    if agreement_id and phase == "followup":
        return PlannerDecision(action="schedule_followup", arguments={"agreement_id": agreement_id, "reason": "client_delayed", "raw_message": message}, rationale="explicit_followup_phase", confidence=0.8)

    return None


def _enforce_guardrails(decision: PlannerDecision, phase: str, state: Dict[str, Any], analysis: Dict[str, Any], user: Dict[str, Any]) -> PlannerDecision:
    if decision.action == "respond":
        return decision
    snapshot = dict(analysis.get("deal_snapshot") or infer_deal_snapshot(state))
    permissions = permission_summary(snapshot)
    agreement_id = str(snapshot.get("agreement_id") or state.get("last_agreement_id") or (state.get("sales_session") or {}).get("active_agreement_id") or "")
    provider_phone = (state.get("sales_session") or {}).get("provider_phone") or state.get("last_contractor_phone")
    if decision.action in {"send_to_contractor_for_approval", "contractor_approve", "update_agreement_terms", "record_negotiation_event", "confirm_agreement", "finalize_contract", "create_change_order", "schedule_followup"} and not agreement_id:
        fallback = deterministic_phase_action(phase, str(decision.arguments.get("raw_message") or ""), state, analysis, user=user)
        return fallback or PlannerDecision(action="respond", message="I need an active deal context before I can do that.", confidence=0.55)
    if decision.action == "create_change_order" and not permissions["create_change_order"]:
        return PlannerDecision(action="respond", message="I can only treat this as a formal change request after the agreement is signed.", confidence=0.72)
    if decision.action == "confirm_agreement" and not permissions["confirm_agreement"]:
        if snapshot.get("clarity_pending_count"):
            return PlannerDecision(action="respond", message=_risk_clarification_message(_progression_risk(state), dict(((state.get("sales_session") or {}).get("contract_review") or {}))), confidence=0.74, rationale="confirmation_blocked_by_clarity")
        return PlannerDecision(action="respond", message="I still need the provider-approved terms clearly aligned before I can move this into contract signing.", confidence=0.72, rationale="confirmation_blocked_by_approval")
    if decision.action == "finalize_contract" and not permissions["finalize_contract"]:
        return PlannerDecision(action="respond", message="I need the contract review and signature step completed before I can finalize this agreement.", confidence=0.72, rationale="finalize_blocked_by_signing")
    if decision.action == "send_to_contractor_for_approval" and not permissions["send_for_provider_approval"] and snapshot.get("provider_approved"):
        return PlannerDecision(action="respond", message="The latest terms already have provider approval. Tell me the exact client concern or next step you want me to address.", confidence=0.68, rationale="approval_already_present")
    if decision.action == "create_agreement_draft":
        decision.arguments = {
            **decision.arguments,
            "client_phone": str(decision.arguments.get("client_phone") or user.get("phone") or ""),
            "contractor_phone": str(decision.arguments.get("contractor_phone") or provider_phone or ""),
            "terms": dict(
                decision.arguments.get("terms")
                or analysis.get("extracted_terms")
                or extract_contract_terms(
                    str(decision.arguments.get("raw_message") or ""),
                    existing=dict((state.get("sales_session") or {}).get("active_offer", {}).get("terms") or {}),
                )
            ),
            "created_by": str(decision.arguments.get("created_by") or "agent"),
        }
    if decision.action == "record_negotiation_event":
        decision.arguments = {
            **decision.arguments,
            "agreement_id": str(decision.arguments.get("agreement_id") or agreement_id or ""),
            "sender": str(decision.arguments.get("sender") or ("service_provider" if analysis.get("provider_message") else "client")),
            "structured_changes": dict(
                decision.arguments.get("structured_changes")
                or analysis.get("structured_changes")
                or extract_change_request(str(decision.arguments.get("message") or decision.arguments.get("raw_message") or ""))
            ),
        }
    if decision.action in {"confirm_agreement", "finalize_contract", "send_to_contractor_for_approval", "contractor_approve", "create_change_order", "schedule_followup"}:
        decision.arguments = {**decision.arguments, "agreement_id": str(decision.arguments.get("agreement_id") or agreement_id or "")}
    return decision


def _current_focus(state: Dict[str, Any], analysis: Dict[str, Any]) -> str:
    snapshot = dict(analysis.get("deal_snapshot") or infer_deal_snapshot(state))
    sales_session = dict(state.get("sales_session") or {})
    return str(analysis.get("session_focus") or analysis.get("phase") or snapshot.get("focus") or sales_session.get("current_focus") or (state.get("workflow") or {}).get("stage") or "qualify")


def _has_service_signal(message: str, analysis: Dict[str, Any]) -> bool:
    return bool(analysis.get("service_signal") or (analysis.get("message_features") or {}).get("scope_hint"))


def _prefer_conversational_answer(analysis: Dict[str, Any], state: Dict[str, Any] | None = None) -> bool:
    return bool(analysis.get("asks_question") and not analysis.get("provider_message") and not analysis.get("transactional_intent") and not analysis.get("wants_signature"))


def _can_skip_llm(analysis: Dict[str, Any]) -> bool:
    if _prefer_conversational_answer(analysis):
        return False
    if analysis.get("provider_message"):
        return False
    if analysis.get("counter_offer") or analysis.get("asks_pricing") or analysis.get("wants_signature") or analysis.get("asks_terms_clarification"):
        return False
    if analysis.get("uncertainty", 0.0) > 0.14:
        return False
    return bool(analysis.get("probable_yes") or analysis.get("probable_followup"))


def _state_prompt(phase: str) -> str:
    mapping = {
        "qualify": "Tell me what service you need, what outcome you want, and any timing or budget signal you already have.",
        "prepare_offer": "I have enough context to shape an offer and check it with the service provider.",
        "consult_provider": "I'm checking the terms with the service provider before I present anything final.",
        "negotiate": "I can keep the negotiation moving. Tell me the exact concern or change you want addressed.",
        "signing": "The agreement is ready for signing. Once it's signed, I'll confirm it here.",
        "followup": "I can keep this warm and follow up without losing the context.",
        "signed": "The agreement is already signed. I can still answer any questions about it.",
        "discovery": "Tell me what service you need, your rough scope and timing, or ask any question and I'll guide you from there.",
        "pending_contractor": "I'm waiting on the service provider's approval and will update you as soon as I have it.",
        "confirmation_pending": "The contract link is out. Once signed, I can confirm the agreement.",
    }
    return mapping.get(phase, "Tell me the next thing you want to resolve and I'll take it from there.")


def _progression_risk(state: Dict[str, Any]) -> Dict[str, Any]:
    return dict((((state.get("agreement_context") or {}).get("contract_context") or {}).get("progression_risk") or {}))


def _risk_clarification_message(risk: Dict[str, Any], contract_review: Dict[str, Any]) -> str:
    questions = [str(item).strip() for item in list(risk.get("top_questions") or []) if str(item).strip()]
    if not questions:
        questions = [str(item).strip() for item in list(contract_review.get("next_questions") or []) if str(item).strip()]
    if questions:
        return f"Before I move this forward, I need to clarify one point clearly: {questions[0]}"
    gaps = [str(item).strip() for item in list(risk.get("evidence_gaps") or []) if str(item).strip()]
    if gaps:
        return f"Before I lock this in, I need to make one point explicit in writing: {gaps[0]}"
    return "Before I move this forward, I need one quick clarification so the agreement stays clear and dispute-free."


def _observation_to_prompt(observation: ToolObservation) -> Dict[str, Any]:
    return {
        "tool": observation.tool,
        "ok": observation.ok,
        "message": observation.message,
        "error": observation.error,
        "data": observation.data,
        "internal": observation.internal,
    }
