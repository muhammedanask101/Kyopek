from __future__ import annotations

from typing import Any, Dict

from app.services.agent.deal_state import deal_phase, infer_deal_snapshot
from app.services.agent.learning import learned_token_weights, tokenize
from app.services.agent.message_intelligence import (
    detect_message_features,
    extract_budget_signal,
    extract_change_request,
    extract_contract_terms,
    normalize_text_artifacts,
)


def analyze_message(message: str, *, user: Dict[str, Any], state: Dict[str, Any], learning_profile: Dict[str, Any]) -> Dict[str, Any]:
    normalized = normalize_text_artifacts(message)
    lowered = normalized.lower()
    tokens = tokenize(lowered)
    features = detect_message_features(normalized)
    deal_snapshot = infer_deal_snapshot(state)
    sales_session = dict(state.get("sales_session") or {})
    session_focus = str(deal_snapshot.get("focus") or sales_session.get("current_focus") or "")
    workflow_state = deal_phase(deal_snapshot)
    learned = learned_token_weights(learning_profile)
    learned_bias = sum(learned.get(token, 0.0) for token in tokens[:12])

    scores = {
        "general": 0.18,
        "discovery": 0.2,
        "pending_contractor": 0.14,
        "negotiation": 0.18,
        "agreed": 0.12,
        "confirmation_pending": 0.12,
        "followup": 0.12,
        "post_agreement": 0.08,
    }
    scores[workflow_state] = scores.get(workflow_state, 0.0) + 0.18

    if not deal_snapshot.get("has_active_deal"):
        scores["discovery"] += 0.38
    if features["service_signal"]:
        scores["discovery"] += 0.34
    if features["question_signal"] and not features["pricing_signal"] and not features["change_signal"]:
        scores["general"] += 0.4
        scores["discovery"] += 0.16
    if features["pricing_signal"] or features["change_signal"] or features["objection_signal"] or features["clarification_signal"]:
        scores["negotiation"] += 0.42
    if deal_snapshot.get("provider_consultation_pending"):
        scores["pending_contractor"] += 0.36
    if features["provider_approval_signal"] and str(user.get("role") or "") in {"service_provider", "vendor"}:
        scores["pending_contractor"] += 0.48
    if deal_snapshot.get("provider_approved"):
        scores["agreed"] += 0.14
    if features["yes_signal"] and deal_snapshot.get("can_prepare_contract"):
        scores["agreed"] += 0.36
    if deal_snapshot.get("signing_in_flight") or features["signature_signal"]:
        scores["confirmation_pending"] += 0.42
    if features["delay_signal"]:
        scores["followup"] += 0.58
    if deal_snapshot.get("signed"):
        scores["post_agreement"] += 0.7
    if session_focus in {"consult_provider", "signing", "negotiate", "prepare_offer", "clarify"}:
        if session_focus == "consult_provider":
            scores["pending_contractor"] += 0.18
        elif session_focus == "signing":
            scores["confirmation_pending"] += 0.2
        elif session_focus == "prepare_offer":
            scores["discovery"] += 0.1
        else:
            scores["negotiation"] += 0.16

    if learned_bias:
        scores["negotiation"] += learned_bias * 0.12
        scores["discovery"] += learned_bias * 0.08

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    intent, confidence_raw = ordered[0]
    runner_up = ordered[1][1] if len(ordered) > 1 else 0.0
    ambiguity_load = sum(
        int(flag)
        for flag in (
            features["question_signal"],
            features["pricing_signal"],
            features["change_signal"],
            features["clarification_signal"],
            features["objection_signal"],
            features["delay_signal"],
            features["signature_signal"],
        )
    )
    confidence = max(0.22, min(0.96, 0.34 + confidence_raw * 0.42 + max(0.0, confidence_raw - runner_up) * 0.52 - (0.04 if features["mixed_intent"] else 0.0)))
    uncertainty = max(0.07, min(1.0, 0.96 - confidence + (0.07 if ambiguity_load >= 3 else 0.0)))
    phase = _phase_for_intent(intent, workflow_state)

    current_terms = dict((sales_session.get("active_offer") or {}).get("terms") or (state.get("agreement_context") or {}).get("terms") or {})
    extracted_terms = extract_contract_terms(normalized, existing=current_terms)
    structured_changes = extract_change_request(normalized, existing=current_terms if deal_snapshot.get("has_active_deal") else {})

    return {
        "intent": intent,
        "category": "agreement",
        "confidence": round(confidence, 3),
        "uncertainty": round(uncertainty, 3),
        "tokens": tokens,
        "signals": ordered,
        "complexity": "multi_step" if features["mixed_intent"] or ambiguity_load >= 3 or deal_snapshot.get("clarity_pending_count") else "normal",
        "needs_llm": uncertainty >= 0.28 or features["clarification_signal"] or features["objection_signal"] or features["mixed_intent"],
        "explicit_cancel": features["hard_reject"],
        "phase": phase,
        "probable_yes": features["yes_signal"],
        "probable_followup": intent == "followup" or features["delay_signal"],
        "asks_question": features["question_signal"],
        "asks_pricing": features["pricing_signal"],
        "asks_terms_clarification": features["clarification_signal"],
        "counter_offer": features["change_signal"] or features["objection_signal"] or bool(features["amount"] and deal_snapshot.get("has_active_deal")),
        "wants_signature": features["signature_signal"],
        "revives_conversation": any(word in lowered for word in {"wait", "let's talk", "lets talk", "discuss", "still interested", "continue"}),
        "buying_signal": features["buying_signal"] or features["pricing_signal"] or features["yes_signal"],
        "delay_signal": features["delay_signal"],
        "hard_reject": features["hard_reject"],
        "objection_signal": features["objection_signal"],
        "service_signal": features["service_signal"],
        "transactional_intent": any(
            (
                features["pricing_signal"],
                features["change_signal"],
                features["clarification_signal"],
                features["yes_signal"],
                features["delay_signal"],
                features["signature_signal"],
            )
        ),
        "mentioned_budget": extract_budget_signal(normalized),
        "provider_message": str(user.get("role") or "") in {"service_provider", "vendor"},
        "session_focus": session_focus or workflow_state,
        "consultation_pending": bool(deal_snapshot.get("provider_consultation_pending")),
        "provider_approved_offer": bool(deal_snapshot.get("provider_approved")),
        "client_offer_presented": bool(deal_snapshot.get("client_offer_presented")),
        "deal_snapshot": deal_snapshot,
        "clarity_pending_count": int(deal_snapshot.get("clarity_pending_count") or 0),
        "message_features": features,
        "extracted_terms": extracted_terms,
        "structured_changes": structured_changes,
    }


def build_strategy(*, user: Dict[str, Any], profile: Dict[str, Any], analysis: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    snapshot = dict(analysis.get("deal_snapshot") or infer_deal_snapshot(state))
    phase = analysis.get("phase") or deal_phase(snapshot)
    return {
        "mode": analysis.get("category", "agreement"),
        "goal": "reach_safe_deal_execution",
        "autonomy_mode": "free",
        "priority": "high" if profile.get("segment") == "vip" else "normal",
        "response_style": "direct",
        "planning_horizon": 5,
        "goal_persistence": bool((state.get("goal_tracking") or {}).get("goal_text")),
        "feedback_bias": (state.get("feedback") or {}).get("sentiment", "neutral"),
        "phase": phase,
        "session_focus": snapshot.get("focus", (state.get("sales_session") or {}).get("current_focus", phase)),
        "provider_must_approve": True,
        "contractor_must_approve": True,
        "sales_persona": profile.get("sales_persona", ""),
        "closing_priority": "high" if snapshot.get("can_close") else ("medium" if not snapshot.get("signed") else "none"),
        "clarity_priority": "high" if snapshot.get("clarity_pending_count") else "normal",
        "persuasion_priority": "high" if analysis.get("buying_signal") or analysis.get("objection_signal") else "normal",
    }


def select_cost_tier(analysis: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any]) -> str:
    if cheap_action_allowed(analysis, user, state):
        return "cheap"
    if analysis.get("complexity") == "multi_step" or analysis.get("needs_llm"):
        return "smart"
    return "balanced"


def cheap_action_allowed(analysis: Dict[str, Any], user: Dict[str, Any], state: Dict[str, Any]) -> bool:
    if (state.get("goal_tracking") or {}).get("current_plan"):
        return False
    if analysis.get("provider_message"):
        return False
    if analysis.get("intent") == "followup" and analysis.get("uncertainty", 1.0) <= 0.18:
        return True
    if analysis.get("phase") == "pending_contractor" and not analysis.get("asks_question") and not analysis.get("counter_offer"):
        return True
    return False


def _phase_for_intent(intent: str, workflow_state: str) -> str:
    if workflow_state in {"draft_created", "pending_contractor", "contractor_approved", "negotiation", "agreed", "confirmation_pending", "signed", "expired", "post_agreement"}:
        if intent == "followup":
            return "followup"
        if workflow_state in {"signed", "post_agreement"}:
            return "post_agreement"
        return workflow_state
    return "discovery"
