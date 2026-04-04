from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List

from app.db.mongo import DEFAULT_BUSINESS_ID, get_collection, utc_now
from app.services.agent.message_intelligence import is_low_signal_media_kind, is_low_signal_media_summary
from app.services.agent.learning import get_learning_profile, recent_events, tokenize
from app.services.agent.prompts import summarize_memory_payload
from app.services.agent.session import get_sales_session, persist_sales_session, summarize_sales_session
from app.services.agent.semantic_memory import remember, retrieve, summarize_for_prompt
from app.services.intelligence.analytics import get_business_metrics
from app.services.intelligence.customer_profile import get_customer_profile
from app.services.intelligence.insights import generate_insights
from app.services.multimodal import list_client_media_assets
from app.services.requirements_intelligence import build_client_requirements_intelligence
from app.services.state import append_history, get_conversation_state, get_recent_history, update_last_language
from app.services.vendor import get_business_profile


DEFAULT_STATE = {
    "phone": "",
    "businessId": DEFAULT_BUSINESS_ID,
    "role": "customer",
    "pendingAction": None,
    "lastLanguage": "english",
    "lastMessage": "",
    "workflow": {"name": "", "stage": "", "required_slots": [], "filled_slots": {}, "next_question": ""},
    "agreement_context": {"agreement_id": "", "client_phone": "", "contractor_phone": "", "phase": "discovery", "state": "discovery", "terms": {}, "updated_at": None, "contract_context": {}},
    "customer_summary": "",
    "intent_history": [],
    "uncertainty": {"score": 0.0, "reason": ""},
    "last_agreement_id": "",
    "last_contractor_phone": "",
    "goal_tracking": {"goal_type": "", "goal_text": "", "status": "idle", "current_plan": [], "completed_steps": [], "progress_score": 0.0, "last_updated_at": None},
    "feedback": {"sentiment": "neutral", "score": 0.0},
    "sales_session": {},
    "last_reflection": {},
    "last_tool_gap": {},
    "tool_failures": {},
    "memory_version": 4,
    "runtime_state": {
        "workflow": {"name": "", "stage": "", "required_slots": [], "filled_slots": {}, "next_question": ""},
        "agreement_context": {"agreement_id": "", "client_phone": "", "contractor_phone": "", "phase": "discovery", "state": "discovery", "terms": {}, "updated_at": None, "contract_context": {}},
        "goal": {"goal_type": "", "goal_text": "", "status": "idle", "current_plan": [], "completed_steps": [], "progress_score": 0.0, "last_updated_at": None},
        "pending_actions": [],
    },
}


def get_state(phone: str, business_id: str = DEFAULT_BUSINESS_ID) -> Dict[str, Any]:
    raw = get_conversation_state(phone, business_id)
    state = dict(DEFAULT_STATE)
    state.update(raw)
    state["phone"] = phone
    state["businessId"] = business_id
    state["workflow"] = dict(state.get("workflow") or DEFAULT_STATE["workflow"])
    state["agreement_context"] = dict(state.get("agreement_context") or DEFAULT_STATE["agreement_context"])
    state["goal_tracking"] = dict(state.get("goal_tracking") or DEFAULT_STATE["goal_tracking"])
    state["sales_session"] = summarize_sales_session(get_sales_session(phone, business_id))
    state["runtime_state"] = {
        "workflow": dict(state.get("workflow") or {}),
        "agreement_context": dict(state.get("agreement_context") or {}),
        "goal": dict(state.get("goal_tracking") or {}),
        "pending_actions": list(state.get("runtime_state", {}).get("pending_actions") or []),
        "sales_session": dict(state.get("sales_session") or {}),
    }
    return state


def get_history(phone: str, business_id: str = DEFAULT_BUSINESS_ID) -> List[Dict[str, str]]:
    return get_recent_history(phone, business_id, limit=14)


def get_summary(phone: str, business_id: str = DEFAULT_BUSINESS_ID) -> Dict[str, Any]:
    document = get_collection("conversation_summaries").find_one({"business_id": business_id, "phone": phone})
    if document:
        return document
    return {"business_id": business_id, "phone": phone, "summary": "", "top_intents": [], "salient_entities": {}, "preferences": [], "last_updated_at": None}


def build_memory_bundle(phone: str, business_id: str, state: Dict[str, Any], style: str) -> Dict[str, Any]:
    history = get_history(phone, business_id)
    summary = get_summary(phone, business_id)
    profile = get_customer_profile(phone, business_id)
    learning = get_learning_profile(phone, business_id)
    events = recent_events(business_id, phone=phone, limit=6)
    business = get_business_profile(business_id)
    semantic_rows = retrieve(phone, business_id, query=_semantic_query(state, summary, learning), limit=4)
    automation_rows = list(get_collection("automation_log").find({"business_id": business_id, "phone": phone}).sort("created_at", -1).limit(3))
    client_intelligence = build_client_requirements_intelligence(phone, business_id=business_id, state=state)
    media_assets = [
        asset
        for asset in list_client_media_assets(business_id, phone, limit=6)
        if not is_low_signal_media_kind(asset.get("kind"))
        and not is_low_signal_media_summary(asset.get("analysis_summary") or asset.get("caption") or asset.get("label") or "", kind=asset.get("kind"))
    ][:4]
    return summarize_memory_payload(history=history[-8:], summary=summary, profile=profile, learning=learning, state=state) | {
        "recent_events": [_serialize_event(row) for row in events],
        "business": {
            "name": business.get("name"),
            "type": business.get("business_type"),
            "description": business.get("description"),
            "business_logic": business.get("business_logic"),
            "sales_persona": business.get("sales_persona"),
            "policies": business.get("policies"),
            "contract_terms_url": business.get("contract_terms_url"),
            "default_offers": business.get("default_offers", []),
        },
        "semantic_context": summarize_for_prompt(semantic_rows),
        "automation": {"recent_messages": [_serialize_event(row) for row in automation_rows]},
        "business_insights": generate_insights(business_id)[:3],
        "performance_metrics": get_business_metrics(business_id).get("performance", {}),
        "client_intelligence": client_intelligence,
        "media_assets": media_assets,
        "goal_tracking": state.get("goal_tracking", {}),
        "feedback": state.get("feedback", {}),
        "sales_session": summarize_sales_session(state.get("sales_session") or {}),
        "style": style,
    }


def save_turn(phone: str, user_msg: str, bot_msg: str, business_id: str = DEFAULT_BUSINESS_ID) -> None:
    append_history(phone, "user", user_msg, business_id)
    append_history(phone, "assistant", bot_msg, business_id)
    refresh_summary(phone, business_id)


def update_language(user: Dict[str, Any], message: str, business_id: str) -> str:
    from app.services.llm import detect_language_style

    style = detect_language_style(message)
    update_last_language(user["phone"], user["role"], style, message, business_id=business_id)
    return style


def persist_state(phone: str, business_id: str, state: Dict[str, Any], role: str) -> None:
    runtime_state = {
        "workflow": dict(state.get("workflow") or {}),
        "agreement_context": dict(state.get("agreement_context") or {}),
        "goal": dict(state.get("goal_tracking") or {}),
        "pending_actions": list((state.get("runtime_state") or {}).get("pending_actions") or []),
        "sales_session": dict(state.get("sales_session") or {}),
    }
    sanitized = {
        "business_id": business_id,
        "phone": phone,
        "role": role,
        "pending_action": state.get("pendingAction"),
        "last_language": state.get("lastLanguage", "english"),
        "last_message": state.get("lastMessage", ""),
        "workflow": state.get("workflow", {}),
        "agreement_context": state.get("agreement_context", {}),
        "customer_summary": state.get("customer_summary", ""),
        "intent_history": state.get("intent_history", [])[-20:],
        "uncertainty": state.get("uncertainty", {}),
        "last_agreement_id": state.get("last_agreement_id", ""),
        "last_contractor_phone": state.get("last_contractor_phone", ""),
        "goal_tracking": state.get("goal_tracking", {}),
        "feedback": state.get("feedback", {}),
        "sales_session": state.get("sales_session", {}),
        "last_reflection": state.get("last_reflection", {}),
        "last_tool_gap": state.get("last_tool_gap", {}),
        "tool_failures": state.get("tool_failures", {}),
        "runtime_state": runtime_state,
        "memory_version": 4,
        "updated_at": utc_now(),
    }
    get_collection("conversation_state").update_one({"business_id": business_id, "phone": phone}, {"$set": sanitized}, upsert=True)
    sales_session = dict(state.get("sales_session") or {})
    if sales_session:
        sales_session.setdefault("business_id", business_id)
        sales_session.setdefault("client_phone", phone)
        persist_sales_session(sales_session)


def note_intent(phone: str, business_id: str, state: Dict[str, Any], intent: str, confidence: float) -> None:
    state["intent_history"] = list(state.get("intent_history", [])) + [{"intent": intent, "confidence": round(confidence, 3), "at": utc_now().isoformat()}]


def refresh_summary(phone: str, business_id: str) -> None:
    history = get_history(phone, business_id)
    messages = [item["content"] for item in history if item.get("content")]
    if not messages:
        return
    token_counter = Counter()
    for message in messages[-10:]:
        token_counter.update(tokenize(message))
    top_tokens = [token for token, _ in token_counter.most_common(8)]
    summary = " | ".join(messages[-4:])[:600]
    get_collection("conversation_summaries").update_one(
        {"business_id": business_id, "phone": phone},
        {"$set": {"summary": summary, "preferences": top_tokens[:5], "top_intents": _recent_user_topics(history), "salient_entities": {"keywords": top_tokens}, "last_updated_at": utc_now()}},
        upsert=True,
    )


def update_goal_tracking(
    state: Dict[str, Any],
    *,
    intent: str,
    user_message: str,
    decision: Dict[str, Any] | None = None,
    observation: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    tracking = dict(DEFAULT_STATE["goal_tracking"])
    tracking.update(state.get("goal_tracking") or {})
    if not tracking.get("goal_text") or tracking.get("status") in {"completed", "cancelled"}:
        tracking["goal_type"] = intent
        tracking["goal_text"] = _goal_text(intent, user_message)
        tracking["status"] = "active"
    if decision and decision.get("goal"):
        tracking.update({key: value for key, value in decision["goal"].items() if value not in ("", None, [])})
    if decision and decision.get("plan_steps"):
        tracking["current_plan"] = decision["plan_steps"][:8]
    if observation and observation.get("ok"):
        completed = list(tracking.get("completed_steps") or [])
        action = str(observation.get("tool") or "")
        if action and action not in completed:
            completed.append(action)
        tracking["completed_steps"] = completed[-10:]
        tracking["current_plan"] = [step for step in list(tracking.get("current_plan") or []) if str(step.get("action") or "") != action]
        total = len(tracking["completed_steps"]) + len(tracking["current_plan"])
        tracking["progress_score"] = round(len(tracking["completed_steps"]) / total, 4) if total else 1.0
    if state.get("last_agreement_id") and (state.get("workflow") or {}).get("stage") in {"agreed", "confirmation_pending", "signed"}:
        tracking["status"] = "active"
    if observation and observation.get("tool") == "finalize_contract" and observation.get("ok"):
        tracking["status"] = "completed"
    tracking["last_updated_at"] = utc_now().isoformat()
    return tracking


def store_turn_memories(phone: str, business_id: str, *, user_message: str, bot_reply: str, state: Dict[str, Any], intent: str) -> None:
    remember(phone, business_id, kind="user_turn", text=user_message, metadata={"intent": intent})
    remember(phone, business_id, kind="assistant_turn", text=bot_reply, metadata={"intent": intent})
    if state.get("last_agreement_id"):
        remember(phone, business_id, kind="agreement", text=f"Agreement {state.get('last_agreement_id')}", metadata={"intent": intent})
    goal_text = str((state.get("goal_tracking") or {}).get("goal_text") or "").strip()
    if goal_text:
        remember(phone, business_id, kind="goal", text=goal_text, metadata={"status": (state.get("goal_tracking") or {}).get("status", "")})


def _recent_user_topics(history: List[Dict[str, str]]) -> List[str]:
    tokens = []
    for row in history[-8:]:
        if row.get("role") != "user":
            continue
        tokens.extend(tokenize(row.get("content", "")))
    counter = Counter(tokens)
    return [token for token, _ in counter.most_common(6)]


def _serialize_event(document: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "kind": document.get("kind"),
        "payload": document.get("payload", {}),
        "created_at": document.get("created_at").isoformat() if hasattr(document.get("created_at"), "isoformat") else document.get("created_at"),
    }


def _semantic_query(state: Dict[str, Any], summary: Dict[str, Any], learning: Dict[str, Any]) -> str:
    parts = [
        str((state.get("goal_tracking") or {}).get("goal_text") or ""),
        str(summary.get("summary") or ""),
        " ".join(summary.get("preferences", [])[:5]),
        " ".join(learning.get("preference_terms", [])[:6]),
    ]
    return " ".join(part for part in parts if part).strip()


def _goal_text(intent: str, user_message: str) -> str:
    templates = {
        "general": "Understand the service request before drafting terms.",
        "discovery": "Answer questions, qualify the lead, and move toward a viable offer.",
        "draft_created": "Prepare the best initial offer for provider review.",
        "pending_contractor": "Wait for explicit service-provider approval before presenting terms.",
        "contractor_approved": "The provider approved the current offer. Present it clearly and handle objections.",
        "negotiation": "Revise terms safely until both sides align.",
        "agreed": "Convert the aligned deal into a clear dispute-resistant contract before signing.",
        "confirmation_pending": "Get the reviewed contract digitally signed and confirmed.",
        "followup": "Nudge the lead without losing momentum or context.",
        "post_agreement": "Support post-agreement communication.",
    }
    return templates.get(intent, user_message[:200] or "Assist the conversation effectively.")
