from __future__ import annotations

import re
from typing import Any, Dict

from app.services.agent.deal_state import deal_phase, infer_deal_snapshot
from app.services.agent.learning import learned_token_weights, tokenize


INTENT_PRIORS = {
    "general": {"hi", "hello", "hey"},
    "discovery": {"need", "want", "service", "job", "work", "project", "repair", "install", "contract", "price", "pricing", "quote", "cost"},
    "pending_contractor": {"approval", "approve", "waiting", "confirming", "checking"},
    "negotiation": {"price", "budget", "timeline", "scope", "change", "revise", "discount", "milestone", "counter", "offer", "negotiate"},
    "agreed": {"agreed", "accepted", "approved", "deal"},
    "confirmation_pending": {"confirm", "yes", "otp", "sign", "signed", "contract"},
    "followup": {"later", "tomorrow", "delay", "not now", "will confirm"},
    "post_agreement": {"start", "progress", "complete", "done", "update"},
}


def analyze_message(message: str, *, user: Dict[str, Any], state: Dict[str, Any], learning_profile: Dict[str, Any]) -> Dict[str, Any]:
    lowered = str(message or "").lower().strip()
    tokens = tokenize(lowered)
    scores = {intent: 0.0 for intent in INTENT_PRIORS}
    learned = learned_token_weights(learning_profile)
    for intent, priors in INTENT_PRIORS.items():
        for token in tokens:
            if token in priors:
                scores[intent] += 0.35
            scores[intent] += learned.get(token, 0.0) * 0.2

    deal_snapshot = infer_deal_snapshot(state)
    sales_session = dict(state.get("sales_session") or {})
    session_focus = str(deal_snapshot.get("focus") or sales_session.get("current_focus") or "")
    workflow_state = deal_phase(deal_snapshot)
    scores[workflow_state] = scores.get(workflow_state, 0.0) + 0.22
    if session_focus in {"consult_provider", "signing", "negotiate", "prepare_offer", "clarify"}:
        if session_focus == "consult_provider":
            scores["pending_contractor"] += 0.24
        elif session_focus == "signing":
            scores["confirmation_pending"] += 0.24
        else:
            scores["negotiation"] += 0.18
    if any(word in lowered for word in {"later", "tomorrow", "will confirm", "think about", "get back to you", "check with"}):
        scores["followup"] += 0.8
    if any(word in lowered for word in {"approved", "approve", "looks good", "send this", "proceed with this"}):
        scores["pending_contractor"] += 0.65
    if any(word in lowered for word in {"price", "pricing", "quote", "cost", "timeline", "scope", "change", "instead", "counter", "discount"}):
        scores["negotiation"] += 0.75
    if _looks_like_yes(lowered):
        if workflow_state == "agreed":
            scores["agreed"] += 0.7
        elif workflow_state == "confirmation_pending":
            scores["confirmation_pending"] += 0.8
    if any(word in lowered for word in {"what", "how", "why", "can you", "do you", "question", "tell me", "explain"}):
        scores["general"] += 0.45
        scores["discovery"] += 0.25

    price_signal = any(word in lowered for word in {"price", "pricing", "quote", "quotation", "cost", "charges", "rate", "package", "estimate"})
    change_signal = any(word in lowered for word in {"change", "revise", "adjust", "counter", "discount", "lower", "higher", "instead", "include", "exclude", "remove", "add"})
    delay_signal = any(word in lowered for word in {"later", "tomorrow", "next week", "think about", "get back to you", "check with", "let me think"})
    acceptance_signal = _looks_like_yes(lowered) or any(word in lowered for word in {"works for me", "sounds good", "let's do it", "lets do it", "go ahead"})
    hard_reject = any(phrase in lowered for phrase in {"not interested", "leave it", "forget it", "drop it", "no thanks"})
    amount_signal = bool(re.search(r"(?:â‚¹|rs\.?|inr)?\s*\d[\d,]*(?:\.\d+)?\s*(?:k|lakh|lakhs)?", lowered))
    question_signal = "?" in lowered or any(word in lowered for word in {"what", "how", "why", "can you", "do you", "tell me", "explain"})
    objection_signal = any(word in lowered for word in {"expensive", "too much", "not sure", "concern", "worry", "unclear", "confused"})
    clarification_signal = any(word in lowered for word in {"included", "exclude", "exclusion", "responsible", "responsibility", "payment", "deposit", "advance", "warranty", "guarantee", "support", "materials", "access", "approval", "validity"})
    service_signal = any(word in lowered for word in {"need", "want", "service", "project", "repair", "install", "clean", "paint", "work", "job"})

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    intent, confidence_raw = ordered[0]
    runner_up = ordered[1][1] if len(ordered) > 1 else 0.0
    confidence = max(0.2, min(0.95, 0.3 + confidence_raw * 0.45 + max(0.0, confidence_raw - runner_up) * 0.6))
    uncertainty = max(0.08, min(1.0, 0.92 - confidence))
    phase = _phase_for_intent(intent, workflow_state)
    return {
        "intent": intent,
        "category": "agreement",
        "confidence": round(confidence, 3),
        "uncertainty": round(uncertainty, 3),
        "tokens": tokens,
        "signals": ordered,
        "complexity": "multi_step" if len(tokens) > 10 or workflow_state not in {"discovery", "post_agreement"} or clarification_signal else "normal",
        "needs_llm": uncertainty >= 0.32 or clarification_signal or objection_signal,
        "explicit_cancel": any(phrase in lowered for phrase in {"cancel", "stop", "never mind"}),
        "phase": phase,
        "probable_yes": acceptance_signal,
        "probable_followup": intent == "followup" or delay_signal,
        "asks_question": question_signal,
        "asks_pricing": price_signal,
        "asks_terms_clarification": clarification_signal,
        "counter_offer": change_signal or objection_signal or (amount_signal and deal_snapshot.get("has_active_deal")),
        "wants_signature": any(word in lowered for word in {"sign", "agreement link", "contract link", "terms link", "send contract"}),
        "revives_conversation": any(word in lowered for word in {"wait", "let's talk", "lets talk", "discuss", "still interested"}),
        "buying_signal": acceptance_signal or price_signal or any(word in lowered for word in {"book", "start", "proceed", "go ahead"}),
        "delay_signal": delay_signal,
        "hard_reject": hard_reject,
        "objection_signal": objection_signal,
        "service_signal": service_signal,
        "transactional_intent": price_signal or change_signal or clarification_signal or acceptance_signal or delay_signal or any(word in lowered for word in {"sign", "contract", "approve"}),
        "mentioned_budget": _extract_budget_signal(lowered),
        "provider_message": str(user.get("role") or "") in {"service_provider", "vendor"},
        "session_focus": session_focus or workflow_state,
        "consultation_pending": bool(deal_snapshot.get("provider_consultation_pending")),
        "provider_approved_offer": bool(deal_snapshot.get("provider_approved")),
        "client_offer_presented": bool(deal_snapshot.get("client_offer_presented")),
        "deal_snapshot": deal_snapshot,
        "clarity_pending_count": int(deal_snapshot.get("clarity_pending_count") or 0),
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
        "closing_priority": "high" if not snapshot.get("signed") else "none",
        "clarity_priority": "high" if snapshot.get("clarity_pending_count") else "normal",
        "persuasion_priority": "high" if analysis.get("buying_signal") or analysis.get("objection_signal") else "normal",
    }


def select_cost_tier(analysis: Dict[str, Any], state: Dict[str, Any], user: Dict[str, Any]) -> str:
    if cheap_action_allowed(analysis, user, state):
        return "cheap"
    if analysis.get("complexity") == "multi_step":
        return "smart"
    return "balanced"


def cheap_action_allowed(analysis: Dict[str, Any], user: Dict[str, Any], state: Dict[str, Any]) -> bool:
    if (state.get("goal_tracking") or {}).get("current_plan"):
        return False
    if analysis.get("intent") == "followup" and analysis.get("uncertainty", 1.0) <= 0.2:
        return True
    if analysis.get("phase") == "pending_contractor" and not analysis.get("asks_question"):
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


def _looks_like_yes(lowered: str) -> bool:
    return lowered in {"yes", "ok", "okay", "agree", "approved", "confirm", "confirmed", "signed", "done"}


def _extract_budget_signal(lowered: str) -> float | None:
    match = re.search(r"(?:â‚¹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lakhs)?", lowered)
    if not match:
        return None
    amount = float(match.group(1).replace(",", ""))
    suffix = str(match.group(2) or "").lower()
    if suffix == "k":
        amount *= 1000.0
    elif suffix in {"lakh", "lakhs"}:
        amount *= 100000.0
    return amount
