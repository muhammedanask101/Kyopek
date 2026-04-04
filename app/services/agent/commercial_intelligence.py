from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

from app.services.agent.message_intelligence import detect_message_features, is_weak_scope_signal, sanitize_prompt_fragment, sanitize_prompt_list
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
            "description": sanitize_prompt_fragment(business.get("description") or "", max_length=180),
            "business_logic": sanitize_prompt_fragment(business.get("business_logic") or "", max_length=200),
            "sales_persona": sanitize_prompt_fragment(business.get("sales_persona") or "", max_length=140),
        },
        "lead": {
            "user_message": sanitize_prompt_fragment(user_message, max_length=220),
            "current_terms": _compact_terms(current_terms),
            "session_lead": dict((sales_session or {}).get("lead") or {}),
            "recent_history": _history_snippets(memory, limit=3),
        },
        "offers": [
            {
                "offer_id": row.get("offer_id"),
                "title": sanitize_prompt_fragment(row.get("title") or "", max_length=80),
                "summary": sanitize_prompt_fragment(row.get("summary") or "", max_length=120),
                "scope_of_work": sanitize_prompt_fragment(row.get("scope_of_work") or "", max_length=140),
                "price": row.get("price"),
                "timeline": sanitize_prompt_fragment(row.get("timeline") or "", max_length=80),
                "conditions": sanitize_prompt_list(row.get("conditions", []), limit=3, max_item_length=80),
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
        tier="balanced",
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
        "message": sanitize_prompt_fragment(message, max_length=260),
        "current_terms": _compact_terms(current_terms),
        "business": {
            "name": business.get("name"),
            "business_logic": sanitize_prompt_fragment(business.get("business_logic") or "", max_length=180),
            "sales_persona": sanitize_prompt_fragment(business.get("sales_persona") or "", max_length=140),
            "policies": _compact_policies(business.get("policies") or {}),
        },
        "session": {
            "lead": _compact_terms(dict((sales_session or {}).get("lead") or {})),
            "negotiation": {
                "rounds": int(((sales_session or {}).get("negotiation") or {}).get("rounds") or 0),
                "status": str((((sales_session or {}).get("negotiation") or {}).get("status") or "")),
            },
            "recent_history": _history_snippets(memory, limit=3),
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
        tier=_negotiation_tier(message),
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
    if scope and not is_weak_scope_signal(scope):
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


def _history_snippets(memory: Dict[str, Any], *, limit: int) -> List[Dict[str, Any]]:
    snippets: List[Dict[str, Any]] = []
    for row in list(memory.get("history") or [])[-limit:]:
        content = sanitize_prompt_fragment(row.get("content") or "", max_length=140)
        if not content:
            continue
        snippets.append({"role": row.get("role"), "content": content})
    return snippets


def _compact_terms(terms: Dict[str, Any] | Any) -> Dict[str, Any]:
    if not terms or not isinstance(terms, dict):
        return {}
    compact: Dict[str, Any] = {}
    for key in ("scope_of_work", "timeline", "service_needed", "timeline_signal", "budget_signal"):
        value = sanitize_prompt_fragment(terms.get(key) or "", max_length=120)
        if value:
            compact[key] = value
    if terms.get("price") not in (None, ""):
        compact["price"] = terms.get("price")
    for key in ("conditions", "qualification_notes"):
        values = sanitize_prompt_list(terms.get(key) or [], limit=3, max_item_length=80)
        if values:
            compact[key] = values
    return compact


def _compact_policies(policies: Dict[str, Any] | Any) -> Dict[str, Any]:
    if not isinstance(policies, dict):
        text = sanitize_prompt_fragment(policies, max_length=120)
        return {"summary": text} if text else {}
    compact: Dict[str, Any] = {}
    for key, value in list((policies or {}).items())[:5]:
        if isinstance(value, list):
            compact[str(key)] = sanitize_prompt_list(value, limit=3, max_item_length=80)
        elif isinstance(value, dict):
            compact[str(key)] = {
                str(inner_key): sanitize_prompt_fragment(inner_value, max_length=80)
                for inner_key, inner_value in list(value.items())[:3]
            }
        else:
            compact[str(key)] = sanitize_prompt_fragment(value, max_length=100)
    return compact


def _negotiation_tier(message: str) -> str:
    features = detect_message_features(message)
    if features.get("mixed_intent") or features.get("clarification_signal") or features.get("question_signal"):
        return "smart"
    return "balanced"
