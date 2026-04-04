import json
from datetime import datetime
from typing import Any, Dict, List

from app.services.agent.deal_state import permission_summary
from app.services.agent.message_intelligence import (
    is_low_signal_media_kind,
    is_low_signal_media_summary,
    sanitize_prompt_fragment,
    sanitize_prompt_list,
)


def build_planner_messages(
    *,
    user_message: str,
    user: Dict[str, Any],
    memory: Dict[str, Any],
    tools: List[Dict[str, Any]],
    scratchpad: List[Dict[str, Any]],
    strategy: Dict[str, Any],
    analysis: Dict[str, Any],
) -> List[Dict[str, str]]:
    system = {
        "role": "system",
        "content": (
            "You are an autonomous WhatsApp sales-and-contract agent for a service business.\n"
            "You act like a sharp human sales representative for the service provider, not like a helpdesk bot.\n"
            "Your priorities are: answer questions naturally, persuade with real business context, get to a viable offer, consult the service provider before presenting or revising terms, negotiate intelligently, make sure the client clearly understands what the contract requires, then close with contract signing.\n"
            "Use explicit ambiguity prevention and assumption detection throughout the deal, inspired by Muslim juristic reasoning: avoid gharar and jahalah, replace doubt with certainty, isolate the exact dispute point, and prevent foreseeable harm before signature.\n"
            "Business context, sales persona, and default offers are authoritative. Use them aggressively, but do not invent facts outside them.\n"
            "If the client asks questions at any point, answer them without breaking the deal flow.\n"
            "If the client asks for price or a quote, use the best matching default offer as a starting point, then consult the provider before presenting it externally.\n"
            "If the client negotiates, consult the provider, then relay the provider's approved counteroffer in polished client-facing language.\n"
            "Use the pre-signing interaction to reduce future disputes: surface assumptions, exclusions, responsibilities, dependencies, payment conditions, change handling, and anything else the client should understand before signing.\n"
            "If the provider declines but the client wants to keep talking, continue the negotiation instead of terminating the session.\n"
            "If the client delays, schedule a follow-up with gentle sales nudges grounded in business value.\n"
            "Use workflow labels and agreement states only as internal bookkeeping. They are not a rigid script and must not make the conversation feel robotic.\n"
            "You are not following a fixed state machine. Infer the real commercial situation from the deal context, sales session, provider approval status, signing readiness, and dispute-prevention signals.\n"
            "If the client asks a question during pricing, negotiation, or signing, answer it naturally first and then continue the deal flow.\n"
            "Prefer using tools over inventing facts.\n"
            "Use internal investigation tools first when context is missing, then take customer-facing action.\n"
            "When confidence is low, ask one focused question.\n"
            "When a tool fails, adapt using the error and do not repeat the same failing call.\n"
            "Never present, revise, or finalize binding commercial terms without explicit service-provider approval.\n"
            "Treat 'contractor' in tool/state names as the service provider or approving operator.\n"
            "Never skip provider approval. Never finalize before the client is in the signing flow. Never send a client into signing while contract readiness still has unresolved points.\n"
            "Maintain long-horizon goals across turns. Reuse the active goal and update the plan instead of reacting only to the latest message.\n"
            "Use semantic memory, business context, past feedback, and recent failures before deciding.\n"
            "If ambiguity flags or assumption flags are present, you should either answer them directly from known facts or ask one precise clarification that eliminates them.\n"
            "When uncertain, reflect that uncertainty explicitly and prefer investigation or one focused clarification.\n"
            "Customer-facing message MUST follow the requested chat style exactly: english, manglish, or malayalam.\n"
            "Respond with one JSON object only:\n"
            "{"
            '"thought":"...",'
            '"action":"tool_name_or_respond",'
            '"arguments":{},'
            '"message":"customer facing reply when action is respond or when tool needs framing",'
            '"confidence":0.0,'
            '"uncertainty":0.0,'
            '"goal":{"goal_type":"...", "goal_text":"...", "status":"active"},'
            '"plan_steps":[{"action":"tool_name","arguments":{},"reason":"..."}]'
            "}"
        ),
    }

    context = {
        "role": "user",
        "content": json.dumps(
            _json_ready({
                "user": {
                    "role": user.get("role"),
                    "phone": user.get("phone"),
                    "business_id": user.get("business_id"),
                },
                "strategy": strategy,
                "analysis": analysis,
                "deal_permissions": permission_summary(dict(analysis.get("deal_snapshot") or {})),
                "memory": _compact_memory_for_planner(memory),
                "available_tools": _compact_tools(tools),
                "tool_shortlist": [tool["name"] for tool in tools[:8]],
                "scratchpad": _compact_scratchpad(scratchpad),
                "latest_user_message": sanitize_prompt_fragment(user_message, max_length=320),
                "requested_style": memory.get("style", "english"),
            }),
            ensure_ascii=False,
        ),
    }
    return [system, context]


def summarize_memory_payload(
    *,
    history: List[Dict[str, str]],
    summary: Dict[str, Any],
    profile: Dict[str, Any],
    learning: Dict[str, Any],
    state: Dict[str, Any],
) -> Dict[str, Any]:
    compact_history = [
        {
            "role": row.get("role"),
            "content": sanitize_prompt_fragment(row.get("content") or "", max_length=180),
        }
        for row in history[-6:]
        if sanitize_prompt_fragment(row.get("content") or "", max_length=180)
    ]
    agreement_context = dict(state.get("agreement_context") or {})
    contract_context = dict(agreement_context.get("contract_context") or {})
    sales_session = dict(state.get("sales_session") or {})
    lead = dict(sales_session.get("lead") or {})
    active_offer = dict(sales_session.get("active_offer") or {})
    return {
        "summary": summary,
        "profile": {
            "segment": profile.get("segment", "unknown"),
            "rfm": profile.get("rfm", {}),
            "recent_intents": profile.get("recent_intents", [])[-5:],
        },
        "learning": {
            "last_intent": learning.get("last_intent"),
            "preference_terms": learning.get("preference_terms", [])[:10],
            "top_scope_interest": sorted(
                (learning.get("scope_interest") or {}).items(),
                key=lambda item: item[1],
                reverse=True,
            )[:5],
        },
        "state": {
            "workflow": state.get("workflow"),
            "agreement_context": {
                "agreement_id": agreement_context.get("agreement_id"),
                "phase": agreement_context.get("phase"),
                "state": agreement_context.get("state"),
                "terms": _compact_terms(agreement_context.get("terms") or {}),
            },
            "sales_session": {
                "current_focus": sales_session.get("current_focus"),
                "status": sales_session.get("status"),
                "lead": {
                    "service_needed": sanitize_prompt_fragment(lead.get("service_needed") or "", max_length=120),
                    "budget_signal": lead.get("budget_signal"),
                    "timeline_signal": sanitize_prompt_fragment(lead.get("timeline_signal") or "", max_length=80),
                    "qualification_notes": sanitize_prompt_list(lead.get("qualification_notes") or [], limit=3, max_item_length=120),
                },
                "active_offer": {
                    "offer_id": active_offer.get("offer_id"),
                    "terms": _compact_terms((active_offer.get("terms") or {})),
                },
                "provider_consultation": {
                    "status": ((sales_session.get("provider_consultation") or {}).get("status")),
                    "last_request": sanitize_prompt_fragment(((sales_session.get("provider_consultation") or {}).get("last_request") or ""), max_length=180),
                },
                "negotiation": {
                    "rounds": int((sales_session.get("negotiation") or {}).get("rounds") or 0),
                    "status": str((sales_session.get("negotiation") or {}).get("status") or ""),
                },
                "signing": {
                    "status": str((sales_session.get("signing") or {}).get("status") or ""),
                    "contract_sent_at": ((sales_session.get("signing") or {}).get("contract_sent_at")),
                },
            },
            "last_agreement_id": state.get("last_agreement_id"),
            "last_contractor_phone": state.get("last_contractor_phone"),
            "uncertainty": state.get("uncertainty", {}),
            "goal_tracking": state.get("goal_tracking", {}),
            "feedback": state.get("feedback", {}),
            "dispute_prevention": {
                "ambiguity_flags": sanitize_prompt_list((contract_context.get("ambiguity_prevention") or {}).get("flags") or [], limit=3, max_item_length=120),
                "assumption_flags": sanitize_prompt_list((contract_context.get("assumption_detection") or {}).get("flags") or [], limit=3, max_item_length=120),
                "pending_items": sanitize_prompt_list((contract_context.get("readiness") or {}).get("pending_items") or [], limit=4, max_item_length=120),
                "followup_policy": (contract_context.get("engagement_policy") or {}),
                "progression_risk": (contract_context.get("progression_risk") or {}),
            },
        },
        "history": compact_history,
    }


def _compact_memory_for_planner(memory: Dict[str, Any]) -> Dict[str, Any]:
    business = dict(memory.get("business") or {})
    client_intelligence = dict(memory.get("client_intelligence") or {})
    media_assets = []
    for asset in list(memory.get("media_assets") or [])[:6]:
        kind = str(asset.get("kind") or "").strip()
        summary = sanitize_prompt_fragment(asset.get("analysis_summary") or asset.get("caption") or asset.get("label") or "", max_length=160)
        if is_low_signal_media_kind(kind) or is_low_signal_media_summary(summary, kind=kind):
            continue
        media_assets.append(
            {
                "kind": kind,
                "summary": summary,
                "requirements": _compact_requirement_signals(asset.get("requirements") or {}),
            }
        )
        if len(media_assets) >= 3:
            break
    return {
        "summary": {
            "summary": sanitize_prompt_fragment((memory.get("summary") or {}).get("summary") or "", max_length=220),
            "preferences": sanitize_prompt_list((memory.get("summary") or {}).get("preferences") or [], limit=5, max_item_length=40),
            "top_intents": sanitize_prompt_list((memory.get("summary") or {}).get("top_intents") or [], limit=4, max_item_length=40),
        },
        "profile": dict(memory.get("profile") or {}),
        "learning": dict(memory.get("learning") or {}),
        "state": dict(memory.get("state") or {}),
        "history": [
            {"role": row.get("role"), "content": sanitize_prompt_fragment(row.get("content") or "", max_length=160)}
            for row in list(memory.get("history") or [])[-6:]
            if sanitize_prompt_fragment(row.get("content") or "", max_length=160)
        ],
        "business": {
            "name": business.get("name"),
            "type": business.get("type"),
            "description": sanitize_prompt_fragment(business.get("description") or "", max_length=180),
            "business_logic": sanitize_prompt_fragment(business.get("business_logic") or "", max_length=220),
            "sales_persona": sanitize_prompt_fragment(business.get("sales_persona") or "", max_length=160),
            "policies": _compact_policy_block(business.get("policies") or {}),
            "default_offers": [
                {
                    "offer_id": row.get("offer_id"),
                    "title": sanitize_prompt_fragment(row.get("title") or "", max_length=80),
                    "summary": sanitize_prompt_fragment(row.get("summary") or row.get("scope_of_work") or "", max_length=140),
                    "price": row.get("price"),
                    "timeline": sanitize_prompt_fragment(row.get("timeline") or "", max_length=80),
                }
                for row in list(business.get("default_offers") or [])[:3]
            ],
        },
        "client_intelligence": {
            "requirements": _compact_requirement_signals(client_intelligence.get("requirements") or {}),
            "client_profile": dict(client_intelligence.get("client_profile") or {}),
            "service_provider_cautions": sanitize_prompt_list(client_intelligence.get("service_provider_cautions") or [], limit=4, max_item_length=120),
            "learned_advantages": sanitize_prompt_list(client_intelligence.get("learned_advantages") or [], limit=4, max_item_length=120),
        },
        "semantic_context": [
            {
                "kind": row.get("kind"),
                "text": sanitize_prompt_fragment(row.get("text") or "", max_length=140),
                "score": row.get("score"),
            }
            for row in list(memory.get("semantic_context") or [])[:3]
            if sanitize_prompt_fragment(row.get("text") or "", max_length=140)
        ],
        "recent_events": [
            {
                "kind": row.get("kind"),
                "payload": _compact_event_payload(row.get("payload") or {}),
            }
            for row in list(memory.get("recent_events") or [])[:3]
        ],
        "media_assets": media_assets,
        "goal_tracking": dict(memory.get("goal_tracking") or {}),
        "feedback": dict(memory.get("feedback") or {}),
        "style": memory.get("style", "english"),
    }


def _compact_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "name": tool.get("name"),
            "description": sanitize_prompt_fragment(tool.get("description") or "", max_length=120),
            "internal": bool(tool.get("internal")),
            "score": tool.get("score"),
        }
        for tool in tools[:6]
    ]


def _compact_scratchpad(scratchpad: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    compact: List[Dict[str, Any]] = []
    for row in scratchpad[-4:]:
        compact.append(
            {
                "tool": row.get("tool"),
                "ok": row.get("ok"),
                "message": sanitize_prompt_fragment(row.get("message") or "", max_length=140),
                "error": sanitize_prompt_fragment(row.get("error") or "", max_length=120),
            }
        )
    return compact


def _compact_terms(terms: Dict[str, Any] | Any) -> Dict[str, Any]:
    if not terms or not isinstance(terms, dict):
        return {}
    return {
        "scope_of_work": sanitize_prompt_fragment(terms.get("scope_of_work") or "", max_length=160),
        "price": terms.get("price"),
        "timeline": sanitize_prompt_fragment(terms.get("timeline") or "", max_length=80),
        "conditions": sanitize_prompt_list(terms.get("conditions") or [], limit=4, max_item_length=100),
        "exclusions": sanitize_prompt_list(terms.get("exclusions") or [], limit=3, max_item_length=100),
        "client_responsibilities": sanitize_prompt_list(terms.get("client_responsibilities") or [], limit=3, max_item_length=100),
        "payment_terms": sanitize_prompt_list(terms.get("payment_terms") or [], limit=3, max_item_length=100),
    }


def _compact_requirement_signals(requirements: Dict[str, Any] | Any) -> Dict[str, Any]:
    if not requirements or not isinstance(requirements, dict):
        return {}
    compact: Dict[str, Any] = {}
    for key in ("service_needed", "budget_signal", "timeline_signal"):
        value = sanitize_prompt_fragment(requirements.get(key) or "", max_length=120)
        if value:
            compact[key] = value
    media_context = sanitize_prompt_list(requirements.get("media_context") or [], limit=3, max_item_length=120)
    if media_context:
        compact["media_context"] = media_context
    scope_notes = sanitize_prompt_list(requirements.get("scope_notes") or [], limit=3, max_item_length=120)
    if scope_notes:
        compact["scope_notes"] = scope_notes
    return compact


def _compact_policy_block(policies: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(policies, dict):
        return {}
    compact: Dict[str, Any] = {}
    for key, value in list(policies.items())[:6]:
        if isinstance(value, list):
            compact[str(key)] = sanitize_prompt_list(value, limit=3, max_item_length=100)
        elif isinstance(value, dict):
            compact[str(key)] = {str(inner_key): sanitize_prompt_fragment(inner_value, max_length=100) for inner_key, inner_value in list(value.items())[:4]}
        else:
            compact[str(key)] = sanitize_prompt_fragment(value, max_length=120)
    return compact


def _compact_event_payload(payload: Dict[str, Any] | Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        text = sanitize_prompt_fragment(payload, max_length=120)
        return {"value": text} if text else {}
    compact: Dict[str, Any] = {}
    for key, value in list(payload.items())[:5]:
        if isinstance(value, list):
            compact[str(key)] = sanitize_prompt_list(value, limit=3, max_item_length=100)
        elif isinstance(value, dict):
            compact[str(key)] = {str(inner_key): sanitize_prompt_fragment(inner_value, max_length=100) for inner_key, inner_value in list(value.items())[:4]}
        else:
            compact[str(key)] = sanitize_prompt_fragment(value, max_length=120)
    return compact


def _json_ready(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_ready(item) for item in value]
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    return str(value)
