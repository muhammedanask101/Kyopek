from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from app.services.agent.prompts import build_planner_messages
from app.services.agent.tools import rank_tools
from app.services.agent.types import PlannerDecision, ToolObservation
from app.services.llm import call_agent_llm


def _log_planner(event: str, **details: Any) -> None:
    normalized = " ".join(f"{key}={repr(value)}" for key, value in details.items())
    print(f"[agent.planner] {event} {normalized}".rstrip())


def choose_next_action(*, user_message: str, user: Dict[str, Any], state: Dict[str, Any], memory_payload: Dict[str, Any], analysis: Dict[str, Any], strategy: Dict[str, Any], learning_profile: Dict[str, Any], scratchpad: List[ToolObservation], max_steps: int) -> PlannerDecision:
    focus = _current_focus(state, analysis)
    routed = route_by_phase(focus, user_message, state, analysis)
    if routed:
        return routed
    tool_ranking = rank_tools(user=user, state=state, analysis=analysis, strategy=strategy, learning_profile=learning_profile, scratchpad=scratchpad)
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
    decision = PlannerDecision(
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
    return _enforce_guardrails(decision, focus, state, analysis, user)


def should_interrupt_workflow(current_workflow: Dict[str, Any], intent: str, message: str) -> bool:
    return bool(current_workflow.get("name")) and "new agreement" in str(message or "").lower()


def route_by_phase(phase: str, message: str, state: Dict[str, Any], analysis: Dict[str, Any]) -> PlannerDecision | None:
    sales_session = dict(state.get("sales_session") or {})
    agreement_id = state.get("last_agreement_id") or sales_session.get("active_agreement_id")
    if _prefer_conversational_answer(analysis, state):
        return None
    lowered = str(message or "").strip().lower()
    consultation = dict(sales_session.get("provider_consultation") or {})
    signing = dict(sales_session.get("signing") or {})
    active_offer = dict(sales_session.get("active_offer") or {})
    contract_review = dict(sales_session.get("contract_review") or {})
    progression_risk = _progression_risk(state)

    if phase == "pending_contractor" and agreement_id and any(token in lowered for token in {"approved", "approve", "yes contractor"}):
        return PlannerDecision(action="contractor_approve", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="legacy_pending_contractor_approval_route", confidence=0.91)
    if phase == "agreed" and agreement_id and analysis.get("probable_yes"):
        return PlannerDecision(action="confirm_agreement", arguments={"agreement_id": agreement_id, "confirmation_text": "YES", "raw_message": message}, rationale="legacy_agreed_confirmation_route", confidence=0.91)
    if phase == "confirmation_pending" and agreement_id and any(token in lowered for token in {"signed", "otp", "done", "confirmed"}):
        return PlannerDecision(action="finalize_contract", arguments={"agreement_id": agreement_id, "otp_verified": True, "raw_message": message}, rationale="legacy_confirmation_pending_finalize_route", confidence=0.92)

    if analysis.get("provider_message") and agreement_id and consultation.get("status") == "awaiting":
        if any(token in lowered for token in {"approved", "approve", "yes", "looks good", "go ahead"}) and not analysis.get("counter_offer"):
            return PlannerDecision(action="contractor_approve", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="provider_approved_active_consultation", confidence=0.92)
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": _extract_change_request(message), "sender": "service_provider", "raw_message": message}, rationale="provider_counter_or_revision", confidence=0.88)

    if agreement_id and signing.get("contract_sent_at") and any(token in lowered for token in {"signed", "done", "confirmed", "completed"}):
        return PlannerDecision(action="finalize_contract", arguments={"agreement_id": agreement_id, "otp_verified": True, "raw_message": message}, rationale="signing_complete_route", confidence=0.9)

    if agreement_id and active_offer.get("provider_approved") and analysis.get("probable_yes") and not signing.get("contract_sent_at"):
        return PlannerDecision(action="confirm_agreement", arguments={"agreement_id": agreement_id, "confirmation_text": "YES", "raw_message": message}, rationale="client_acceptance_route", confidence=0.9)

    if agreement_id and progression_risk.get("mode") == "ask" and not analysis.get("provider_message") and not analysis.get("asks_question"):
        return PlannerDecision(
            action="respond",
            message=_risk_clarification_message(progression_risk, contract_review),
            rationale="progression_risk_requires_clarification",
            confidence=0.83,
        )

    if agreement_id and contract_review.get("pending_items") and not contract_review.get("ready_for_signing") and analysis.get("asks_question") and not analysis.get("transactional_intent"):
        return None

    if agreement_id and contract_review.get("pending_items") and not contract_review.get("ready_for_signing") and not analysis.get("probable_yes"):
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": _extract_change_request(message), "sender": "client", "raw_message": message}, rationale="capture_pre_signing_clarification", confidence=0.82)

    if agreement_id and analysis.get("counter_offer"):
        if phase in {"signed", "post_agreement"}:
            return PlannerDecision(action="create_change_order", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": _extract_change_request(message), "sender": "client", "raw_message": message}, rationale="post_sign_change_order_route", confidence=0.86)
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": _extract_change_request(message), "sender": "client", "raw_message": message}, rationale="client_counter_offer_route", confidence=0.88)

    if agreement_id and analysis.get("probable_followup") and not analysis.get("revives_conversation"):
        return PlannerDecision(action="schedule_followup", arguments={"agreement_id": agreement_id, "reason": "client_delayed", "raw_message": message}, rationale="delay_followup_route", confidence=0.82)

    return None


def fallback_by_intent(intent: str) -> str:
    mapping = {
        "discovery": "create_agreement_draft",
        "pending_contractor": "send_to_contractor_for_approval",
        "negotiation": "record_negotiation_event",
        "agreed": "confirm_agreement",
        "confirmation_pending": "finalize_contract",
        "followup": "schedule_followup",
        "post_agreement": "respond",
    }
    return mapping.get(intent, "respond")


def decide_action_without_llm(intent: str, workflow: Dict[str, Any], message: str, *, state: Dict[str, Any], analysis: Dict[str, Any]) -> PlannerDecision:
    focus = _current_focus(state, analysis) or analysis.get("phase") or workflow.get("stage") or "qualify"
    return deterministic_phase_action(focus, message, state, analysis, user={"phone": state.get("phone", ""), "role": "customer"}) or PlannerDecision(action="respond", message=_state_prompt(focus), confidence=0.45)


def deterministic_phase_action(phase: str, message: str, state: Dict[str, Any], analysis: Dict[str, Any], *, user: Dict[str, Any]) -> PlannerDecision | None:
    sales_session = dict(state.get("sales_session") or {})
    if _prefer_conversational_answer(analysis, state):
        return None
    agreement_id = state.get("last_agreement_id") or sales_session.get("active_agreement_id") or state.get("agreement_context", {}).get("agreement_id")
    provider_phone = sales_session.get("provider_phone") or state.get("last_contractor_phone") or state.get("agreement_context", {}).get("contractor_phone")
    current_terms = dict((sales_session.get("active_offer") or {}).get("terms") or state.get("agreement_context", {}).get("terms") or {})
    extracted_terms = _extract_terms(message, existing=current_terms)
    consultation = dict(sales_session.get("provider_consultation") or {})
    active_offer = dict(sales_session.get("active_offer") or {})
    signing = dict(sales_session.get("signing") or {})
    contract_review = dict(sales_session.get("contract_review") or {})
    progression_risk = _progression_risk(state)

    if analysis.get("provider_message") and agreement_id and consultation.get("status") == "awaiting":
        if analysis.get("counter_offer") or any(token in str(message or "").lower() for token in {"change", "revise", "counter", "discount", "instead"}):
            return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": _extract_change_request(message), "sender": "service_provider", "raw_message": message}, rationale="provider_revision_after_consultation", confidence=0.88)
        return PlannerDecision(action="contractor_approve", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="provider_approval_after_consultation", confidence=0.91)

    if agreement_id and signing.get("contract_sent_at") and any(token in str(message or "").lower() for token in {"signed", "done", "confirmed", "completed"}):
        return PlannerDecision(action="finalize_contract", arguments={"agreement_id": agreement_id, "otp_verified": True, "raw_message": message}, rationale="finalize_after_signing_confirmation", confidence=0.86)

    if agreement_id and analysis.get("probable_yes") and active_offer.get("provider_approved") and not signing.get("contract_sent_at"):
        return PlannerDecision(action="confirm_agreement", arguments={"agreement_id": agreement_id, "confirmation_text": "YES", "raw_message": message}, rationale="client_accepts_offer", confidence=0.85)

    if agreement_id and progression_risk.get("mode") == "ask" and not analysis.get("provider_message") and not analysis.get("asks_question"):
        return PlannerDecision(
            action="respond",
            message=_risk_clarification_message(progression_risk, contract_review),
            rationale="risk_engine_blocks_progression",
            confidence=0.81,
        )

    if agreement_id and contract_review.get("pending_items") and not contract_review.get("ready_for_signing") and analysis.get("asks_question") and not analysis.get("transactional_intent"):
        return None

    if agreement_id and contract_review.get("pending_items") and not contract_review.get("ready_for_signing") and not analysis.get("probable_yes"):
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": _extract_change_request(message), "sender": "client", "raw_message": message}, rationale="capture_contract_clarification", confidence=0.81)

    if agreement_id and analysis.get("counter_offer"):
        if phase in {"signed", "post_agreement"}:
            return PlannerDecision(action="create_change_order", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": _extract_change_request(message), "sender": "client", "raw_message": message}, rationale="post_sign_change_order", confidence=0.84)
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": _extract_change_request(message), "sender": "client", "raw_message": message}, rationale="client_counter_offer", confidence=0.86)

    if agreement_id and analysis.get("asks_pricing") and consultation.get("status") != "awaiting" and not active_offer.get("provider_approved"):
        return PlannerDecision(action="send_to_contractor_for_approval", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="needs_provider_signoff_before_quote", confidence=0.84)

    if not agreement_id and (analysis.get("asks_pricing") or analysis.get("counter_offer") or analysis.get("buying_signal") or _has_service_signal(message)):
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

    if agreement_id and consultation.get("status") == "idle" and active_offer.get("terms") and not active_offer.get("provider_approved") and (analysis.get("asks_pricing") or analysis.get("counter_offer") or analysis.get("buying_signal")):
        return PlannerDecision(action="send_to_contractor_for_approval", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="consult_provider_before_presenting", confidence=0.83)

    if agreement_id and analysis.get("probable_followup") and not analysis.get("revives_conversation"):
        return PlannerDecision(action="schedule_followup", arguments={"agreement_id": agreement_id, "reason": "client_delayed", "raw_message": message}, rationale="followup_after_delay", confidence=0.8)

    if agreement_id and phase == "followup":
        return PlannerDecision(action="schedule_followup", arguments={"agreement_id": agreement_id, "reason": "client_delayed", "raw_message": message}, rationale="explicit_followup_phase", confidence=0.8)

    return None


def _enforce_guardrails(decision: PlannerDecision, phase: str, state: Dict[str, Any], analysis: Dict[str, Any], user: Dict[str, Any]) -> PlannerDecision:
    if decision.action == "respond":
        return decision
    agreement_id = state.get("last_agreement_id") or (state.get("sales_session") or {}).get("active_agreement_id")
    provider_phone = (state.get("sales_session") or {}).get("provider_phone") or state.get("last_contractor_phone")
    if decision.action in {"send_to_contractor_for_approval", "contractor_approve", "update_agreement_terms", "record_negotiation_event", "confirm_agreement", "finalize_contract", "create_change_order", "schedule_followup"} and not agreement_id:
        fallback = deterministic_phase_action(phase, str(decision.arguments.get("raw_message") or ""), state, analysis, user=user)
        return fallback or PlannerDecision(action="respond", message="I need an active deal context before I can do that.", confidence=0.55)
    if decision.action == "create_agreement_draft":
        decision.arguments = {
            **decision.arguments,
            "client_phone": str(decision.arguments.get("client_phone") or user.get("phone") or ""),
            "contractor_phone": str(decision.arguments.get("contractor_phone") or provider_phone or ""),
            "terms": dict(decision.arguments.get("terms") or _extract_terms(str(decision.arguments.get("raw_message") or ""), existing=dict((state.get("sales_session") or {}).get("active_offer", {}).get("terms") or {}))),
            "created_by": str(decision.arguments.get("created_by") or "agent"),
        }
    if decision.action == "record_negotiation_event":
        decision.arguments = {
            **decision.arguments,
            "agreement_id": str(decision.arguments.get("agreement_id") or agreement_id or ""),
            "sender": str(decision.arguments.get("sender") or ("service_provider" if analysis.get("provider_message") else "client")),
            "structured_changes": dict(decision.arguments.get("structured_changes") or _extract_change_request(str(decision.arguments.get("message") or decision.arguments.get("raw_message") or ""))),
        }
    if decision.action in {"confirm_agreement", "finalize_contract", "send_to_contractor_for_approval", "contractor_approve", "create_change_order", "schedule_followup"}:
        decision.arguments = {**decision.arguments, "agreement_id": str(decision.arguments.get("agreement_id") or agreement_id or "")}
    return decision


def _extract_terms(message: str, existing: Dict[str, Any]) -> Dict[str, Any]:
    text = str(message or "")
    price = _extract_money_amount_normalized(text)
    timeline = _extract_timeline_phrase(text)
    scope = _extract_scope_signal(text) or str(existing.get("scope_of_work") or text).strip()
    return {
        "scope_of_work": scope or "Service details to confirm",
        "price": float(price if price is not None else existing.get("price") or 0.0),
        "timeline": timeline or str(existing.get("timeline") or "To be confirmed"),
        "milestones": list(existing.get("milestones") or []),
        "materials": list(existing.get("materials") or []),
        "conditions": list(existing.get("conditions") or []),
    }


def _extract_change_request(message: str) -> Dict[str, Any]:
    lowered = str(message or "").lower()
    changes: Dict[str, Any] = {"notes": message}
    amount = _extract_money_amount_normalized(message)
    timeline = _extract_timeline_phrase(message)
    scope = _extract_scope_signal(message)
    if amount is not None:
        changes["price"] = amount
    if timeline:
        changes["timeline"] = timeline
    if scope:
        changes["scope_of_work"] = scope
    if any(token in lowered for token in {"advance", "payment", "warranty", "materials", "visit", "revisions"}):
        changes["conditions"] = [message]
    if len(changes) == 1:
        changes["conditions"] = [message]
    return changes


def _current_focus(state: Dict[str, Any], analysis: Dict[str, Any]) -> str:
    sales_session = dict(state.get("sales_session") or {})
    return str(analysis.get("session_focus") or sales_session.get("current_focus") or analysis.get("phase") or (state.get("workflow") or {}).get("stage") or "qualify")


def _has_service_signal(message: str) -> bool:
    lowered = str(message or "").lower()
    return any(token in lowered for token in {"service", "project", "job", "need", "want", "repair", "install", "design", "quote", "pricing", "cost", "cleaning", "paint", "renovation", "maintenance", "consultation"})


def _prefer_conversational_answer(analysis: Dict[str, Any], state: Dict[str, Any] | None = None) -> bool:
    return bool(
        analysis.get("asks_question")
        and not analysis.get("provider_message")
        and not analysis.get("transactional_intent")
        and not analysis.get("wants_signature")
    )


def _can_skip_llm(analysis: Dict[str, Any]) -> bool:
    if _prefer_conversational_answer(analysis):
        return False
    if analysis.get("provider_message"):
        return False
    if analysis.get("counter_offer") or analysis.get("asks_pricing") or analysis.get("wants_signature"):
        return False
    if analysis.get("uncertainty", 0.0) > 0.22:
        return False
    return bool(analysis.get("probable_yes") or analysis.get("probable_followup"))


def _extract_money_amount(message: str) -> float | None:
    match = re.search(r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lakhs)?", str(message or "").lower())
    if not match:
        return None
    amount = float(match.group(1).replace(",", ""))
    suffix = str(match.group(2) or "").lower()
    if suffix == "k":
        amount *= 1000.0
    elif suffix in {"lakh", "lakhs"}:
        amount *= 100000.0
    return amount


def _extract_timeline_phrase(message: str) -> str:
    lowered = str(message or "").lower()
    match = re.search(r"(\d+\s*(?:to|-)?\s*\d*\s*(?:days|day|weeks|week|months|month))", lowered)
    if match:
        return match.group(1).strip()
    for token in {"same day", "next day", "next week", "asap", "urgent"}:
        if token in lowered:
            return token
    return ""


def _extract_scope_signal(message: str) -> str:
    text = str(message or "").strip()
    lowered = text.lower()
    for marker in ("need", "want", "for", "scope", "include", "remove", "add"):
        if marker in lowered:
            index = lowered.find(marker)
            candidate = text[index:]
            return candidate[:220].strip(" .,:;-")
    return text[:220].strip(" .,:;-") if len(text.split()) <= 20 and any(char.isalpha() for char in text) else ""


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


def _extract_money_amount_normalized(message: str) -> float | None:
    normalized = str(message or "").replace("â‚¹", "₹")
    match = re.search(r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lakhs)?", normalized.lower())
    if not match:
        return _extract_money_amount(message)
    amount = float(match.group(1).replace(",", ""))
    suffix = str(match.group(2) or "").lower()
    if suffix == "k":
        amount *= 1000.0
    elif suffix in {"lakh", "lakhs"}:
        amount *= 100000.0
    return amount


def _observation_to_prompt(observation: ToolObservation) -> Dict[str, Any]:
    return {"tool": observation.tool, "ok": observation.ok, "message": observation.message, "error": observation.error, "data": observation.data, "internal": observation.internal}
