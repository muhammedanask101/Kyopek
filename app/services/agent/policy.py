from __future__ import annotations

import re
from typing import Any, Dict, List

from app.services.agent.learning import learned_token_weights, tokenize


INTENT_PRIORS = {
    "general": {"hi", "hello", "hey"},
    "discovery": {"need", "want", "service", "job", "work", "project", "repair", "install", "contract"},
    "contractor_approval": {"contractor", "check", "approve", "approval", "send"},
    "negotiation": {"price", "budget", "timeline", "scope", "change", "revise", "discount", "milestone"},
    "agreement_confirmation": {"agree", "agreed", "yes", "confirm", "approved", "sign"},
    "followup": {"later", "tomorrow", "after", "will", "confirm"},
    "post_agreement": {"update", "progress", "start", "done", "complete"},
    "support": {"issue", "problem", "wrong", "help"},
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

    workflow = state.get("workflow") or {}
    if _looks_like_yes(lowered):
        scores["agreement_confirmation"] += 0.9
    if any(word in lowered for word in {"later", "tomorrow", "next week", "will confirm"}):
        scores["followup"] += 0.8
    if any(word in lowered for word in {"price", "budget", "timeline", "scope", "change", "instead", "reduce"}):
        scores["negotiation"] += 0.75
    if any(word in lowered for word in {"contractor", "ask contractor", "check with contractor"}):
        scores["contractor_approval"] += 0.75
    if any(word in lowered for word in {"agreement", "contract", "draft", "quote"}):
        scores["discovery"] += 0.35

    phase = str(workflow.get("stage") or "discovery")
    if phase == "pending_contractor":
        scores["contractor_approval"] += 0.5
    if phase == "negotiation":
        scores["negotiation"] += 0.5
    if phase == "agreement_confirmation":
        scores["agreement_confirmation"] += 0.6
    if phase == "followup":
        scores["followup"] += 0.6
    if phase == "post_agreement":
        scores["post_agreement"] += 0.6

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    intent, confidence = ordered[0]
    runner_up = ordered[1][1] if len(ordered) > 1 else 0.0
    confidence = max(0.2, min(0.95, 0.3 + confidence * 0.45 + max(0.0, confidence - runner_up) * 0.6))
    uncertainty = max(0.08, min(1.0, 0.9 - confidence + max(0.0, runner_up * 0.12)))
    phase_from_intent = _phase_for_intent(intent, phase)
    return {
        "intent": intent,
        "category": "agreement" if intent != "support" else "support",
        "confidence": round(confidence, 3),
        "uncertainty": round(uncertainty, 3),
        "tokens": tokens,
        "signals": ordered,
        "complexity": "multi_step" if len(tokens) > 10 or phase != "discovery" else "normal",
        "needs_llm": uncertainty >= 0.45,
        "explicit_cancel": any(phrase in lowered for phrase in {"cancel", "stop", "never mind"}),
        "phase": phase_from_intent,
        "probable_yes": _looks_like_yes(lowered),
        "probable_followup": intent == "followup",
        "probable_negotiation": intent == "negotiation",
    }


def build_strategy(*, user: Dict[str, Any], profile: Dict[str, Any], analysis: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    phase = analysis.get("phase") or (state.get("workflow") or {}).get("stage") or "discovery"
    return {
        "mode": analysis.get("category", "agreement"),
        "goal": "reach_safe_agreement",
        "priority": "high" if profile.get("segment") == "vip" else "normal",
        "response_style": "direct",
        "planning_horizon": 3,
        "goal_persistence": bool((state.get("goal_tracking") or {}).get("goal_text")),
        "feedback_bias": (state.get("feedback") or {}).get("sentiment", "neutral"),
        "phase": phase,
        "contractor_must_approve": True,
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
    if analysis.get("intent") in {"general", "followup"} and analysis.get("uncertainty", 1.0) <= 0.35:
        return True
    if analysis.get("intent") == "agreement_confirmation" and analysis.get("probable_yes"):
        return True
    return False


def _phase_for_intent(intent: str, current_phase: str) -> str:
    mapping = {
        "general": current_phase or "discovery",
        "discovery": "discovery",
        "contractor_approval": "contractor_approval",
        "negotiation": "negotiation",
        "agreement_confirmation": "agreement_confirmation",
        "followup": "followup",
        "post_agreement": "post_agreement",
        "support": current_phase or "discovery",
    }
    return mapping.get(intent, current_phase or "discovery")


def _looks_like_yes(lowered: str) -> bool:
    return bool(re.fullmatch(r"(yes|ok|okay|agree|approved|confirm|confirmed)", lowered))
