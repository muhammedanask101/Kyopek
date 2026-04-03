from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from app.services.llm import call_llm, safe_user_facing_text


LOW_SIGNAL_REPLIES = {
    "",
    "Please tell me a bit more so I can help properly.",
    "Please share the missing agreement details.",
    "Tell me what you need help with: products, an order, or support.",
}


def compose_agent_reply(
    *,
    user_message: str,
    user: Dict[str, Any],
    state: Dict[str, Any],
    memory_payload: Dict[str, Any],
    analysis: Dict[str, Any],
    strategy: Dict[str, Any],
    style: str,
    fallback: str,
    decision: Optional[Dict[str, Any]] = None,
    observation: Optional[Dict[str, Any]] = None,
) -> str:
    business = dict(memory_payload.get("business") or {})
    sales_session = dict(state.get("sales_session") or {})
    compact_payload = {
        "audience_role": str(user.get("role") or "customer"),
        "requested_style": style,
        "latest_user_message": user_message,
        "analysis": {
            "intent": analysis.get("intent"),
            "asks_question": analysis.get("asks_question"),
            "asks_pricing": analysis.get("asks_pricing"),
            "counter_offer": analysis.get("counter_offer"),
            "probable_yes": analysis.get("probable_yes"),
            "delay_signal": analysis.get("delay_signal"),
            "message_features": analysis.get("message_features", {}),
            "deal_snapshot": analysis.get("deal_snapshot", {}),
            "extracted_terms": analysis.get("extracted_terms", {}),
        },
        "business": {
            "name": business.get("name"),
            "description": business.get("description"),
            "business_logic": business.get("business_logic"),
            "sales_persona": business.get("sales_persona"),
            "policies": business.get("policies"),
            "contract_terms_url": business.get("contract_terms_url"),
        },
        "sales_session": {
            "current_focus": sales_session.get("current_focus"),
            "lead": sales_session.get("lead", {}),
            "active_offer": sales_session.get("active_offer", {}),
            "provider_consultation": sales_session.get("provider_consultation", {}),
            "negotiation": sales_session.get("negotiation", {}),
            "signing": sales_session.get("signing", {}),
        },
        "dispute_prevention": {
            "ambiguity_flags": (((state.get("agreement_context") or {}).get("contract_context") or {}).get("ambiguity_prevention") or {}).get("flags", []),
            "ambiguity_questions": (((state.get("agreement_context") or {}).get("contract_context") or {}).get("ambiguity_prevention") or {}).get("questions", []),
            "assumption_flags": (((state.get("agreement_context") or {}).get("contract_context") or {}).get("assumption_detection") or {}).get("flags", []),
            "assumption_questions": (((state.get("agreement_context") or {}).get("contract_context") or {}).get("assumption_detection") or {}).get("questions", []),
            "obligations": (((state.get("agreement_context") or {}).get("contract_context") or {}).get("assumption_detection") or {}).get("obligations", {}),
            "pending_items": (((state.get("agreement_context") or {}).get("contract_context") or {}).get("readiness") or {}).get("pending_items", []),
            "followup_policy": (((state.get("agreement_context") or {}).get("contract_context") or {}).get("engagement_policy") or {}),
        },
        "history": list(memory_payload.get("history") or [])[-6:],
        "summary": memory_payload.get("summary", {}),
        "client_intelligence": memory_payload.get("client_intelligence", {}),
        "media_assets": memory_payload.get("media_assets", []),
        "decision": decision or {},
        "observation": observation or {},
    }
    system_message = (
        "You are the live WhatsApp sales representative for a service business.\n"
        "Sound human, commercially sharp, warm, and specific.\n"
        "You are the face of the service provider and should reduce manual work for them.\n"
        "You are allowed to steer the deal proactively, handle objections, negotiate intelligently, and ask for the close when the terms are ready.\n"
        "Use the business logic and sales persona as the voice of the business.\n"
        "Answer questions naturally without losing the deal flow.\n"
        "Use pre-signing replies to reduce future disputes by making the contract meaning clear in plain language.\n"
        "Use explicit ambiguity prevention and assumption detection. If a term could be misunderstood, define it or ask one precise clarification.\n"
        "Reason with the discipline of Muslim jurists and philosophers: avoid gharar and jahalah, replace doubt with certainty, isolate the exact dispute point, and block foreseeable harm before signature.\n"
        "If an offer is being presented, make it sound confident and easy to understand.\n"
        "If a negotiation is active, sound calm, articulate, and commercially smart.\n"
        "If the audience is the service provider, be concise, operational, and clear.\n"
        "Do not mention internal tools, workflows, system states, JSON, or automation.\n"
        "Stay faithful to the provided facts. Do not invent policy, pricing, or commitments.\n"
        "When signing is close, prefer clarity over pressure and make unresolved points explicit.\n"
        "When the offer is strong and the client is leaning in, close confidently with a specific next step instead of staying passive.\n"
        "Keep the reply WhatsApp-friendly and under 140 words unless extra detail is necessary.\n"
        "Return only the message text."
    )
    try:
        raw = call_llm(
            [
                {"role": "system", "content": system_message},
                {"role": "user", "content": json.dumps(compact_payload, ensure_ascii=False)},
            ],
            temperature=0.35,
            tier=strategy.get("llm_tier", "balanced"),
        )
    except Exception:
        return fallback.strip()
    reply = safe_user_facing_text(raw)
    return reply if reply not in LOW_SIGNAL_REPLIES else fallback.strip()


def compose_contextual_message(
    *,
    audience: str,
    purpose: str,
    business: Dict[str, Any],
    payload: Dict[str, Any],
    fallback: str,
    style: str = "english",
) -> str:
    compact_payload = {
        "audience": audience,
        "purpose": purpose,
        "style": style,
        "business": {
            "name": business.get("name"),
            "description": business.get("description"),
            "business_logic": business.get("business_logic"),
            "sales_persona": business.get("sales_persona"),
            "policies": business.get("policies"),
            "contract_terms_url": business.get("contract_terms_url"),
        },
        "payload": payload,
    }
    system_message = (
        "Write a WhatsApp-ready message for a service business conversation.\n"
        "If the audience is a client, sound like a polished human sales operator.\n"
        "If the audience is the provider, sound concise and operational.\n"
        "Make ambiguity, exclusions, assumptions, responsibilities, and dependencies explicit when they matter.\n"
        "Use the business persona and context, but stay faithful to the supplied facts.\n"
        "Keep it natural and persuasive without sounding scripted.\n"
        "Return only the message text."
    )
    try:
        raw = call_llm(
            [
                {"role": "system", "content": system_message},
                {"role": "user", "content": json.dumps(compact_payload, ensure_ascii=False)},
            ],
            temperature=0.35,
            tier="balanced",
        )
    except Exception:
        return fallback.strip()
    reply = safe_user_facing_text(raw)
    return reply if reply not in LOW_SIGNAL_REPLIES else fallback.strip()
