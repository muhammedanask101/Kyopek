from __future__ import annotations

from typing import Any, Dict, List

from app.db.mongo import DEFAULT_BUSINESS_ID, get_collection
from app.services.agent.message_intelligence import is_low_signal_media_kind, is_low_signal_media_summary, is_non_commercial_update_message, sanitize_prompt_fragment
from app.services.llm import call_llm, safe_parse_json


def build_client_requirements_intelligence(phone: str, *, business_id: str = DEFAULT_BUSINESS_ID, state: Dict[str, Any] | None = None) -> Dict[str, Any]:
    conversation_state = dict(state or get_collection("conversation_state").find_one({"business_id": business_id, "phone": phone}) or {})
    history = list(get_collection("chat_history").find({"business_id": business_id, "phone": phone}).sort("created_at", -1).limit(24))
    history.reverse()
    media = list(get_collection("media_assets").find({"business_id": business_id, "phone": phone}).sort("created_at", -1).limit(12))
    agreements = list(get_collection("agreements").find({"business_id": business_id, "client_phone": phone}).sort("updated_at", -1).limit(6))
    payload = {
        "phone": phone,
        "workflow": dict(conversation_state.get("workflow") or {}),
        "agreement_context": dict(conversation_state.get("agreement_context") or {}),
        "sales_session": dict(conversation_state.get("sales_session") or {}),
        "history": [{"role": row.get("role"), "content": row.get("content")} for row in history[-16:]],
        "media": [
            {
                "kind": row.get("kind"),
                "caption": row.get("caption"),
                "summary": (row.get("analysis") or {}).get("summary"),
                "requirements": (row.get("analysis") or {}).get("requirements", {}),
            }
            for row in media[:8]
            if not is_low_signal_media_kind(row.get("kind"))
            and not is_low_signal_media_summary((row.get("analysis") or {}).get("summary") or row.get("caption") or "", kind=row.get("kind"))
            and not is_non_commercial_update_message((row.get("analysis") or {}).get("summary") or row.get("caption") or "")
        ],
        "agreements": [
            {
                "agreement_id": row.get("agreement_id"),
                "state": row.get("state"),
                "contract_summary": (row.get("contract_context") or {}).get("summary", ""),
                "risk_flags": ((row.get("contract_context") or {}).get("readiness") or {}).get("risk_flags", []),
            }
            for row in agreements[:4]
        ],
    }
    system = (
        "You are generating provider-facing client intelligence for a service deal workspace.\n"
        "Return one JSON object with keys requirements, client_profile, service_provider_cautions, learned_advantages.\n"
        "Be concise, practical, and oriented toward reducing mistakes, overselling, and dispute risk."
    )
    try:
        raw = call_llm(
            [{"role": "system", "content": system}, {"role": "user", "content": str(payload)}],
            json_mode=True,
            temperature=0.12,
            tier="balanced",
        )
        parsed = safe_parse_json(raw)
        if isinstance(parsed, dict):
            return _normalize_intelligence(parsed)
    except Exception:
        pass
    return _fallback_intelligence(conversation_state=conversation_state, history=history, media=media)


def _normalize_intelligence(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "requirements": dict(payload.get("requirements") or {}),
        "client_profile": dict(payload.get("client_profile") or {}),
        "service_provider_cautions": [str(item).strip() for item in list(payload.get("service_provider_cautions") or []) if str(item).strip()][:8],
        "learned_advantages": [str(item).strip() for item in list(payload.get("learned_advantages") or []) if str(item).strip()][:8],
    }


def _fallback_intelligence(*, conversation_state: Dict[str, Any], history: List[Dict[str, Any]], media: List[Dict[str, Any]]) -> Dict[str, Any]:
    sales_session = dict(conversation_state.get("sales_session") or {})
    lead = dict(sales_session.get("lead") or {})
    contract_context = dict((conversation_state.get("agreement_context") or {}).get("contract_context") or {})
    return {
        "requirements": {
            "service_needed": str(lead.get("service_needed") or ""),
            "budget_signal": str(lead.get("budget_signal") or ""),
            "timeline_signal": str(lead.get("timeline_signal") or ""),
            "scope_notes": [str(item).strip() for item in list(lead.get("qualification_notes") or []) if str(item).strip()][:6],
            "media_context": [
                sanitize_prompt_fragment((row.get("analysis") or {}).get("summary") or row.get("caption") or "", max_length=180)
                for row in media[:6]
                if not is_low_signal_media_kind(row.get("kind"))
                and not is_low_signal_media_summary((row.get("analysis") or {}).get("summary") or row.get("caption") or "", kind=row.get("kind"))
                and not is_non_commercial_update_message((row.get("analysis") or {}).get("summary") or row.get("caption") or "")
                and sanitize_prompt_fragment((row.get("analysis") or {}).get("summary") or row.get("caption") or "", max_length=180)
            ][:4],
        },
        "client_profile": {
            "language_style": str(conversation_state.get("last_language") or "english"),
            "negotiation_style": "active" if int((sales_session.get("negotiation") or {}).get("rounds") or 0) > 0 else "early-stage",
            "responsiveness": "engaged" if history else "unknown",
        },
        "service_provider_cautions": [str(item).strip() for item in list(((contract_context.get("readiness") or {}).get("risk_flags") or []))[:6] if str(item).strip()],
        "learned_advantages": [str(item).strip() for item in list(lead.get("qualification_notes") or [])[:4] if str(item).strip()],
    }
