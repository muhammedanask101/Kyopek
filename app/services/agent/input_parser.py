from __future__ import annotations

from typing import Any, Dict

from app.services.agent.message_intelligence import (
    detect_message_features,
    extract_budget_signal,
    extract_timeline_phrase,
    normalize_text_artifacts,
)


def parse_user_input(message: str) -> Dict[str, Any]:
    normalized = normalize_text_artifacts(message)
    features = detect_message_features(normalized)
    intent = "general"
    if features["delay_signal"]:
        intent = "followup"
    elif features["yes_signal"] or features["signature_signal"]:
        intent = "agreement_confirmation"
    elif features["pricing_signal"] or features["change_signal"] or features["clarification_signal"] or features["objection_signal"]:
        intent = "negotiation"
    return {
        "intent": intent,
        "terms_detected": {
            "price": extract_budget_signal(normalized),
            "timeline": extract_timeline_phrase(normalized),
        },
        "signals": {
            "question": features["question_signal"],
            "pricing": features["pricing_signal"],
            "change": features["change_signal"],
            "clarification": features["clarification_signal"],
        },
    }
