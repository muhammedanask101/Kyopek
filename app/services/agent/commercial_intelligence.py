from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

from app.services.llm import call_llm, safe_parse_json


def select_offer_with_llm(
    *,
    business: Dict[str, Any],
    offers: List[Dict[str, Any]],
    user_message: str,
    current_terms: Dict[str, Any],
    sales_session: Dict[str, Any],
    memory: Dict[str, Any],
) -> Dict[str, Any]:
    if not offers:
        return {}
    prompt = {
        "task": "Pick the best default offer for this lead. Choose the closest commercial starting point, not the cheapest by default.",
        "business": {
            "name": business.get("name"),
            "description": business.get("description"),
            "business_logic": business.get("business_logic"),
            "sales_persona": business.get("sales_persona"),
        },
        "lead": {
            "user_message": user_message,
            "current_terms": current_terms,
            "session_lead": dict((sales_session or {}).get("lead") or {}),
            "recent_history": list(memory.get("history") or [])[-4:],
        },
        "offers": [
            {
                "offer_id": row.get("offer_id"),
                "title": row.get("title"),
                "summary": row.get("summary"),
                "scope_of_work": row.get("scope_of_work"),
                "price": row.get("price"),
                "timeline": row.get("timeline"),
                "conditions": row.get("conditions", []),
            }
            for row in offers
        ],
        "output_schema": {
            "offer_id": "string",
            "reason": "short explanation",
            "confidence": "0_to_1",
        },
    }
    parsed = _call_json(
        system_message=(
            "You are a commercial matching engine for a service-sales agent. "
            "Choose the best starting offer for this lead from the provided default offers. "
            "Return JSON only."
        ),
        prompt_payload=prompt,
        tier="smart",
    )
    if not parsed:
        return {}
    selected_id = str(parsed.get("offer_id") or "").strip()
    if not selected_id:
        return {}
    for offer in offers:
        if str(offer.get("offer_id") or "") == selected_id:
            return dict(offer) | {
                "match_reason": str(parsed.get("reason") or "").strip(),
                "match_score": float(parsed.get("confidence") or 0.0),
                "selection_mode": "llm",
            }
    return {}


def interpret_negotiation_with_llm(
    *,
    sender: str,
    message: str,
    current_terms: Dict[str, Any],
    business: Dict[str, Any],
    sales_session: Dict[str, Any],
    memory: Dict[str, Any],
) -> Dict[str, Any]:
    prompt = {
        "task": "Interpret this commercial negotiation message in a service-sales deal.",
        "sender": sender,
        "message": message,
        "current_terms": current_terms,
        "business": {
            "name": business.get("name"),
            "business_logic": business.get("business_logic"),
            "sales_persona": business.get("sales_persona"),
            "policies": business.get("policies"),
        },
        "session": {
            "lead": dict((sales_session or {}).get("lead") or {}),
            "negotiation": dict((sales_session or {}).get("negotiation") or {}),
            "recent_history": list(memory.get("history") or [])[-5:],
        },
        "rules": [
            "Do not invent commercial terms that are not implied by the message.",
            "If a price, timeline, scope, or conditions are stated clearly, extract them.",
            "If the provider is approving the current offer unchanged, classify as approve.",
            "If the provider is declining but willing to continue, classify as reject and preserve the discussion.",
            "If the provider or client is proposing revised terms, classify as counter.",
        ],
        "output_schema": {
            "decision": "approve|counter|reject|clarify",
            "price": "number_or_null",
            "timeline": "string_or_empty",
            "scope_of_work": "string_or_empty",
            "conditions": ["string"],
            "notes": "string",
            "confidence": "0_to_1",
        },
    }
    parsed = _call_json(
        system_message=(
            "You are a commercial negotiation parser for a service business agent. "
            "Extract structured commercial meaning from the message. Return JSON only."
        ),
        prompt_payload=prompt,
        tier="smart",
    )
    if not parsed:
        return {}
    normalized: Dict[str, Any] = {
        "decision": str(parsed.get("decision") or "").strip().lower(),
        "notes": str(parsed.get("notes") or message).strip(),
    }
    try:
        if parsed.get("price") not in (None, ""):
            normalized["price"] = float(parsed.get("price"))
    except (TypeError, ValueError):
        pass
    timeline = str(parsed.get("timeline") or "").strip()
    if timeline:
        normalized["timeline"] = timeline
    scope = str(parsed.get("scope_of_work") or "").strip()
    if scope:
        normalized["scope_of_work"] = scope
    conditions = parsed.get("conditions") or []
    if isinstance(conditions, list):
        normalized["conditions"] = [str(item).strip() for item in conditions if str(item).strip()]
    try:
        normalized["confidence"] = float(parsed.get("confidence") or 0.0)
    except (TypeError, ValueError):
        normalized["confidence"] = 0.0
    return normalized


def _call_json(*, system_message: str, prompt_payload: Dict[str, Any], tier: str) -> Dict[str, Any]:
    try:
        raw = call_llm(
            [
                {"role": "system", "content": system_message},
                {"role": "user", "content": json.dumps(prompt_payload, ensure_ascii=False)},
            ],
            json_mode=True,
            temperature=0.1,
            tier=tier,
        )
    except Exception:
        return {}
    parsed = safe_parse_json(raw)
    return parsed if isinstance(parsed, dict) else {}
