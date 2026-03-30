from __future__ import annotations

import re
from typing import Any, Dict


def parse_user_input(message: str) -> Dict[str, Any]:
    raw = str(message or "").strip()
    lowered = raw.lower()
    intent = "general"
    if any(phrase in lowered for phrase in {"later", "will confirm", "tomorrow", "not now"}):
        intent = "followup"
    elif any(phrase in lowered for phrase in {"agree", "yes", "confirm", "approved", "looks good"}):
        intent = "agreement_confirmation"
    elif any(phrase in lowered for phrase in {"budget", "price", "timeline", "scope", "change", "can you do"}):
        intent = "negotiation"
    return {
        "intent": intent,
        "terms_detected": {
            "price": _extract_price(raw),
            "timeline": _extract_timeline(raw),
        },
    }


def _extract_price(message: str) -> float | None:
    match = re.search(r"(?:rs|inr|₹)\s*([0-9]+(?:\.[0-9]+)?)", message.lower())
    if not match:
        return None
    return float(match.group(1))


def _extract_timeline(message: str) -> str:
    match = re.search(r"\b(\d+\s+(?:day|days|week|weeks|month|months))\b", message.lower())
    return match.group(1) if match else ""
