import json
from datetime import datetime
from typing import Any, Dict, List

from app.services.agent.deal_state import permission_summary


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
                "memory": memory,
                "available_tools": tools,
                "tool_shortlist": [tool["name"] for tool in tools[:8]],
                "scratchpad": scratchpad,
                "latest_user_message": user_message,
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
    compact_history = history[-8:]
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
            "agreement_context": state.get("agreement_context", {}),
            "sales_session": state.get("sales_session", {}),
            "last_agreement_id": state.get("last_agreement_id"),
            "last_contractor_phone": state.get("last_contractor_phone"),
            "uncertainty": state.get("uncertainty", {}),
            "goal_tracking": state.get("goal_tracking", {}),
            "feedback": state.get("feedback", {}),
            "dispute_prevention": {
                "ambiguity_flags": ((state.get("agreement_context") or {}).get("contract_context") or {}).get("ambiguity_prevention", {}).get("flags", []),
                "assumption_flags": ((state.get("agreement_context") or {}).get("contract_context") or {}).get("assumption_detection", {}).get("flags", []),
                "pending_items": ((state.get("agreement_context") or {}).get("contract_context") or {}).get("readiness", {}).get("pending_items", []),
                "followup_policy": ((state.get("agreement_context") or {}).get("contract_context") or {}).get("engagement_policy", {}),
                "progression_risk": ((state.get("agreement_context") or {}).get("contract_context") or {}).get("progression_risk", {}),
            },
        },
        "history": compact_history,
    }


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
