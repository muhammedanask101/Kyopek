from __future__ import annotations

import json
from typing import Any, Dict, List

from app.services.agent.prompts import build_planner_messages
from app.services.agent.tools import rank_tools
from app.services.agent.types import PlannerDecision, ToolObservation
from app.services.llm import call_agent_llm


def _log_planner(event: str, **details: Any) -> None:
    normalized = " ".join(f"{key}={repr(value)}" for key, value in details.items())
    print(f"[agent.planner] {event} {normalized}".rstrip())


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
    phase = analysis.get("phase") or (state.get("workflow") or {}).get("stage") or "discovery"
    routed = route_by_phase(phase, user_message, state, analysis)
    if routed:
        return routed

    tool_ranking = rank_tools(user=user, state=state, analysis=analysis, strategy=strategy, learning_profile=learning_profile, scratchpad=scratchpad)
    if analysis.get("uncertainty", 0.0) < 0.4:
        fallback = deterministic_phase_action(phase, user_message, state, analysis)
        if fallback:
            return fallback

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
        return deterministic_phase_action(phase, user_message, state, analysis) or PlannerDecision(action="respond", message="Please share the missing agreement details.", confidence=0.4)

    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return deterministic_phase_action(phase, user_message, state, analysis) or PlannerDecision(action="respond", message="Please share the missing agreement details.", confidence=0.4)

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
    return _enforce_agreement_guardrails(decision, phase, user_message, state, analysis)


def should_interrupt_workflow(current_workflow: Dict[str, Any], intent: str, message: str) -> bool:
    if not current_workflow or not current_workflow.get("name"):
        return False
    if intent in {"support", "followup"}:
        return False
    if "new contract" in str(message or "").lower():
        return True
    return False


def route_by_phase(phase: str, message: str, state: Dict[str, Any], analysis: Dict[str, Any]) -> PlannerDecision | None:
    lowered = str(message or "").strip().lower()
    if analysis.get("probable_followup"):
        return PlannerDecision(action="schedule_followup", arguments={"agreement_id": state.get("last_agreement_id"), "reason": "client_requested_later", "raw_message": message}, rationale="followup_route", confidence=0.88)
    if phase == "agreement_confirmation" and analysis.get("probable_yes"):
        return PlannerDecision(action="confirm_agreement", arguments={"agreement_id": state.get("last_agreement_id"), "mode": "proof", "confirmation_text": "YES", "raw_message": message}, rationale="proof_confirmation_route", confidence=0.92)
    if phase == "contractor_approval" and "send" in lowered:
        return PlannerDecision(action="send_to_contractor_for_approval", arguments={"agreement_id": state.get("last_agreement_id"), "raw_message": message}, rationale="contractor_send_route", confidence=0.85)
    return None


def fallback_by_intent(intent: str) -> str:
    mapping = {
        "discovery": "create_agreement_draft",
        "contractor_approval": "send_to_contractor_for_approval",
        "negotiation": "record_negotiation_event",
        "agreement_confirmation": "confirm_agreement",
        "followup": "schedule_followup",
        "post_agreement": "respond",
    }
    return mapping.get(intent, "respond")


def decide_action_without_llm(intent: str, workflow: Dict[str, Any], message: str, *, state: Dict[str, Any], analysis: Dict[str, Any]) -> PlannerDecision:
    phase = analysis.get("phase") or workflow.get("stage") or "discovery"
    return deterministic_phase_action(phase, message, state, analysis) or PlannerDecision(action="respond", message="Please share the missing agreement details.", confidence=0.4)


def deterministic_phase_action(phase: str, message: str, state: Dict[str, Any], analysis: Dict[str, Any]) -> PlannerDecision | None:
    agreement_id = state.get("last_agreement_id") or state.get("agreement_context", {}).get("agreement_id")
    contractor_phone = state.get("last_contractor_phone") or state.get("agreement_context", {}).get("contractor_phone")
    terms = dict(state.get("agreement_context", {}).get("terms") or {})
    extracted_terms = _extract_terms(message, existing=terms)
    if phase == "discovery":
        if contractor_phone and extracted_terms.get("scope_of_work") and extracted_terms.get("timeline"):
            return PlannerDecision(action="create_agreement_draft", arguments={"client_phone": state.get("phone", ""), "contractor_phone": contractor_phone, "terms": extracted_terms, "created_by": "agent", "raw_message": message}, rationale="discovery_to_draft", confidence=0.84)
        return PlannerDecision(action="respond", message="Please share the contractor phone, scope of work, price, and timeline.", rationale="missing_discovery_terms", confidence=0.6)
    if phase == "contractor_approval":
        return PlannerDecision(action="send_to_contractor_for_approval", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="need_contractor_approval", confidence=0.83)
    if phase == "negotiation":
        return PlannerDecision(action="record_negotiation_event", arguments={"agreement_id": agreement_id, "message": message, "structured_changes": _extract_change_request(message), "sender": "client", "raw_message": message}, rationale="record_negotiation", confidence=0.82)
    if phase == "agreement_confirmation":
        return PlannerDecision(action="generate_contract_link", arguments={"agreement_id": agreement_id, "raw_message": message}, rationale="contract_mode_fallback", confidence=0.74)
    if phase == "followup":
        return PlannerDecision(action="schedule_followup", arguments={"agreement_id": agreement_id, "reason": "followup_phase", "raw_message": message}, rationale="followup_phase", confidence=0.8)
    return None


def _enforce_agreement_guardrails(decision: PlannerDecision, phase: str, user_message: str, state: Dict[str, Any], analysis: Dict[str, Any]) -> PlannerDecision:
    if decision.action == "confirm_agreement" and phase not in {"agreement_confirmation", "post_agreement"}:
        return deterministic_phase_action(phase, user_message, state, analysis) or decision
    if decision.action in {"confirm_agreement", "generate_contract_link"} and not state.get("last_agreement_id"):
        return PlannerDecision(action="respond", message="I need an agreement draft in place before confirmation.", rationale="missing_agreement_id", confidence=0.7)
    if decision.action == "send_to_contractor_for_approval" and not state.get("last_agreement_id"):
        return PlannerDecision(action="respond", message="I need the draft terms and contractor phone before I can send it for approval.", rationale="missing_draft", confidence=0.7)
    return decision


def _extract_terms(message: str, existing: Dict[str, Any]) -> Dict[str, Any]:
    text = str(message or "")
    price_match = next((part for part in text.replace(",", " ").split() if part.isdigit()), "")
    price = float(price_match) if price_match else float(existing.get("price") or 0)
    timeline = existing.get("timeline") or ""
    for token in ["day", "days", "week", "weeks", "month", "months"]:
        if token in text.lower():
            timeline = text
            break
    scope = existing.get("scope_of_work") or text
    return {
        "scope_of_work": scope.strip(),
        "price": price,
        "timeline": str(timeline).strip() or "To be confirmed",
        "milestones": list(existing.get("milestones") or []),
        "materials": list(existing.get("materials") or []),
        "conditions": list(existing.get("conditions") or []),
    }


def _extract_change_request(message: str) -> Dict[str, Any]:
    lowered = str(message or "").lower()
    changes: Dict[str, Any] = {}
    if "price" in lowered or "budget" in lowered:
        changes["price"] = message
    if "timeline" in lowered or "day" in lowered or "week" in lowered:
        changes["timeline"] = message
    if "scope" in lowered or "include" in lowered or "remove" in lowered:
        changes["scope_of_work"] = message
    if not changes:
        changes["conditions"] = [message]
    return changes


def _observation_to_prompt(observation: ToolObservation) -> Dict[str, Any]:
    return {"tool": observation.tool, "ok": observation.ok, "message": observation.message, "error": observation.error, "data": observation.data, "internal": observation.internal}
