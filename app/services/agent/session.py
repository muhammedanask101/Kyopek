from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List

from app.db.mongo import DEFAULT_BUSINESS_ID, generate_id, get_collection, utc_now


DEFAULT_SALES_SESSION: Dict[str, Any] = {
    "session_id": "",
    "business_id": DEFAULT_BUSINESS_ID,
    "client_phone": "",
    "provider_phone": "",
    "status": "active",
    "current_focus": "qualify",
    "lead": {
        "summary": "",
        "service_needed": "",
        "budget_signal": "",
        "timeline_signal": "",
        "qualification_notes": [],
        "questions": [],
        "objections": [],
        "delay_signals": [],
    },
    "active_agreement_id": "",
    "active_offer": {
        "offer_id": "",
        "title": "",
        "source": "custom",
        "terms": {},
        "provider_approved": False,
        "presented_to_client": False,
        "client_status": "",
        "presented_at": None,
        "updated_at": None,
    },
    "provider_consultation": {
        "status": "idle",
        "reason": "",
        "awaiting_since": None,
        "last_request": "",
        "last_response": "",
    },
    "negotiation": {
        "rounds": 0,
        "history": [],
        "awaiting_party": "",
        "latest_client_position": "",
        "latest_provider_position": "",
        "last_counter_offer": {},
    },
    "contract_review": {
        "ready_for_signing": False,
        "score": 0.0,
        "pending_items": [],
        "next_questions": [],
        "headline": "",
        "summary": "",
    },
    "signing": {
        "contract_terms_url": "",
        "contract_sent_at": None,
        "prepared_for_version": 0,
        "signed_at": None,
    },
    "reminders": {
        "count": 0,
        "last_sent_at": None,
    },
    "meta": {
        "revived_after_cancel": False,
        "last_user_role": "",
        "last_user_message": "",
        "last_agent_reply": "",
    },
    "created_at": None,
    "updated_at": None,
}


def get_sales_session(phone: str, business_id: str = DEFAULT_BUSINESS_ID) -> Dict[str, Any]:
    document = get_collection("sales_sessions").find_one({"business_id": business_id, "client_phone": phone})
    session = normalize_sales_session(document)
    if not session["session_id"]:
        session["session_id"] = generate_id("sess")
        session["business_id"] = business_id
        session["client_phone"] = phone
    session["current_focus"] = infer_focus(session)
    return session


def persist_sales_session(session: Dict[str, Any]) -> Dict[str, Any]:
    normalized = normalize_sales_session(session)
    now = utc_now()
    if not normalized["session_id"]:
        normalized["session_id"] = generate_id("sess")
    normalized["current_focus"] = infer_focus(normalized)
    normalized["updated_at"] = now
    normalized.setdefault("created_at", now)
    persisted = dict(normalized)
    persisted.pop("created_at", None)
    get_collection("sales_sessions").update_one(
        {"business_id": normalized["business_id"], "client_phone": normalized["client_phone"]},
        {"$set": persisted, "$setOnInsert": {"created_at": normalized["created_at"]}},
        upsert=True,
    )
    return normalized


def normalize_sales_session(document: Dict[str, Any] | None) -> Dict[str, Any]:
    session = deepcopy(DEFAULT_SALES_SESSION)
    raw = dict(document or {})
    for key, value in raw.items():
        if key not in session or not isinstance(session[key], dict):
            session[key] = value
    for key in {"lead", "active_offer", "provider_consultation", "negotiation", "contract_review", "signing", "reminders", "meta"}:
        if isinstance(raw.get(key), dict):
            session[key].update(raw[key])
    if not session.get("business_id"):
        session["business_id"] = DEFAULT_BUSINESS_ID
    if not isinstance(session["negotiation"].get("history"), list):
        session["negotiation"]["history"] = []
    return session


def apply_sales_session_patch(session: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    merged = normalize_sales_session(session)
    _deep_merge(merged, patch or {})
    merged["current_focus"] = infer_focus(merged)
    return merged


def infer_focus(session: Dict[str, Any]) -> str:
    normalized = normalize_sales_session(session)
    if normalized["signing"].get("signed_at") or normalized.get("status") == "won":
        return "signed"
    if normalized["signing"].get("contract_sent_at"):
        return "signing"
    if normalized["contract_review"].get("pending_items"):
        return "clarify"
    if normalized["provider_consultation"].get("status") == "awaiting" or normalized["negotiation"].get("awaiting_party") == "provider":
        return "consult_provider"
    if normalized["active_offer"].get("provider_approved") and normalized["active_offer"].get("presented_to_client"):
        return "negotiate"
    if normalized["active_offer"].get("terms"):
        return "prepare_offer"
    if normalized["lead"].get("delay_signals"):
        return "followup"
    return "qualify"


def summarize_sales_session(session: Dict[str, Any]) -> Dict[str, Any]:
    normalized = normalize_sales_session(session)
    return {
        "session_id": normalized.get("session_id"),
        "status": normalized.get("status"),
        "current_focus": normalized.get("current_focus"),
        "lead": {
            "summary": normalized["lead"].get("summary"),
            "service_needed": normalized["lead"].get("service_needed"),
            "budget_signal": normalized["lead"].get("budget_signal"),
            "timeline_signal": normalized["lead"].get("timeline_signal"),
            "questions": list(normalized["lead"].get("questions") or [])[-5:],
            "objections": list(normalized["lead"].get("objections") or [])[-5:],
        },
        "active_agreement_id": normalized.get("active_agreement_id"),
        "active_offer": {
            "title": normalized["active_offer"].get("title"),
            "provider_approved": normalized["active_offer"].get("provider_approved"),
            "presented_to_client": normalized["active_offer"].get("presented_to_client"),
            "client_status": normalized["active_offer"].get("client_status"),
            "terms": normalized["active_offer"].get("terms", {}),
        },
        "provider_consultation": {
            "status": normalized["provider_consultation"].get("status"),
            "reason": normalized["provider_consultation"].get("reason"),
            "awaiting_since": normalized["provider_consultation"].get("awaiting_since"),
        },
        "negotiation": {
            "rounds": int(normalized["negotiation"].get("rounds") or 0),
            "awaiting_party": normalized["negotiation"].get("awaiting_party"),
            "latest_client_position": normalized["negotiation"].get("latest_client_position"),
            "latest_provider_position": normalized["negotiation"].get("latest_provider_position"),
        },
        "contract_review": normalized.get("contract_review", {}),
        "signing": normalized.get("signing", {}),
    }


def append_session_note(existing: List[str], note: str) -> List[str]:
    normalized = [str(item).strip() for item in existing if str(item).strip()]
    if note.strip() and note.strip() not in normalized:
        normalized.append(note.strip())
    return normalized[-12:]


def _deep_merge(base: Dict[str, Any], patch: Dict[str, Any]) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
