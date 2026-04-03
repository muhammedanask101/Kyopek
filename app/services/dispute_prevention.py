from __future__ import annotations

import re
from typing import Any, Dict, List

from app.services.llm import call_llm, safe_parse_json


JURISTIC_LENSES = [
    {
        "code": "avoid_gharar",
        "label": "Avoid ambiguity and hidden uncertainty",
        "inspiration": "Classical juristic concern with gharar and jahalah",
        "operational_use": "Flag undefined scope, vague timelines, unstated price basis, and missing exclusions.",
    },
    {
        "code": "la_darar",
        "label": "Prevent future harm before it materializes",
        "inspiration": "The legal maxim la darar wa la dirar",
        "operational_use": "Surface foreseeable dispute triggers, dependencies, and asymmetrical expectations before signing.",
    },
    {
        "code": "yaqin_over_shakk",
        "label": "Replace doubt with explicit certainty",
        "inspiration": "The legal maxim al-yaqin la yazulu bil-shakk",
        "operational_use": "Turn assumptions and informal understandings into explicit written clauses or questions.",
    },
    {
        "code": "maqasid_and_consequences",
        "label": "Judge terms by consequences and preservation of interests",
        "inspiration": "Al-Shatibi's maqasid-oriented reasoning",
        "operational_use": "Check whether the contract preserves clarity, fairness, deliverability, and future operability.",
    },
    {
        "code": "precise_disagreement_point",
        "label": "Isolate the exact point of disagreement",
        "inspiration": "Ibn Rushd's disciplined comparative reasoning",
        "operational_use": "Separate the true point of contention from noise so negotiation updates stay minimal and precise.",
    },
    {
        "code": "defined_terms_and_intention",
        "label": "Define terms and intentions precisely",
        "inspiration": "Al-Ghazali's concern for defined meanings and intentions",
        "operational_use": "Ask what each side means by open-ended words such as urgent, complete, premium, included, or support.",
    },
    {
        "code": "custom_must_be_named",
        "label": "Do not rely on custom if it matters but is unstated",
        "inspiration": "Juristic treatment of urf and Al-Qarafi's distinction between explicit terms and assumed custom",
        "operational_use": "If the deal depends on business custom, name it explicitly before signature.",
    },
]


def analyze_dispute_prevention(
    *,
    agreement: Dict[str, Any],
    business: Dict[str, Any],
    terms: Dict[str, Any],
    amendments: List[Dict[str, Any]],
    sections: List[Dict[str, Any]],
    negotiation_events: List[Dict[str, Any]],
) -> Dict[str, Any]:
    payload = {
        "agreement": {
            "agreement_id": agreement.get("agreement_id"),
            "state": agreement.get("state"),
            "current_version": agreement.get("current_version"),
            "negotiation_rounds": agreement.get("negotiation_rounds"),
        },
        "business": {
            "name": business.get("name"),
            "description": business.get("description"),
            "business_logic": business.get("business_logic"),
            "policies": business.get("policies"),
            "support_details": business.get("support_details"),
            "delivery_info": business.get("delivery_info"),
            "default_offers": business.get("default_offers", []),
        },
        "terms": terms,
        "amendments": amendments,
        "sections": sections,
        "recent_negotiation_events": [
            {
                "sender": row.get("sender"),
                "message": row.get("message"),
                "structured_changes": row.get("structured_changes", {}),
            }
            for row in negotiation_events[:8]
        ],
        "juristic_lenses": JURISTIC_LENSES,
    }
    system = (
        "You are a dispute-prevention analyst for a service-contract AI agent.\n"
        "Reason with the discipline of Muslim jurists and philosophers as design inspiration, not as decorative citation.\n"
        "Use these lenses: avoidance of gharar and jahalah; la darar wa la dirar; al-yaqin la yazulu bil-shakk; "
        "Al-Ghazali on defined meanings and intentions; Ibn Rushd on isolating the exact dispute point; "
        "Al-Shatibi on consequences and preservation of welfare; Al-Qarafi on stated terms versus assumed custom.\n"
        "Your job is to reduce future disputes before signature.\n"
        "Identify ambiguity, hidden assumptions, unclear responsibilities, dependencies, exclusions, undefined custom, consent requirements, and follow-up policy signals.\n"
        "Return one JSON object with keys: ready, score, summary, headline, explanation, key_points, explained_items, pending_items, risk_flags, next_questions, "
        "ambiguity_flags, ambiguity_questions, assumption_flags, assumption_questions, clarified_obligations, consent_checklist, policy_signals, followup_policy."
    )
    try:
        raw = call_llm(
            [{"role": "system", "content": system}, {"role": "user", "content": str(payload)}],
            json_mode=True,
            temperature=0.12,
            tier="balanced",
        )
        parsed = safe_parse_json(raw)
        if isinstance(parsed, dict) and any(
            key in parsed for key in {"ambiguity_flags", "assumption_flags", "pending_items", "followup_policy", "ready"}
        ):
            return _normalize_analysis(parsed, business=business, terms=terms)
    except Exception:
        pass
    return _fallback_analysis(business=business, terms=terms, amendments=amendments, negotiation_events=negotiation_events)


def _normalize_analysis(payload: Dict[str, Any], *, business: Dict[str, Any], terms: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(payload or {})
    normalized["score"] = round(float(normalized.get("score") or 0.0), 3)
    normalized["ready"] = bool(normalized.get("ready"))
    for key in (
        "key_points",
        "explained_items",
        "pending_items",
        "risk_flags",
        "next_questions",
        "ambiguity_flags",
        "ambiguity_questions",
        "assumption_flags",
        "assumption_questions",
        "consent_checklist",
        "policy_signals",
    ):
        normalized[key] = _clean_lines(normalized.get(key))
    obligations = normalized.get("clarified_obligations")
    if not isinstance(obligations, dict):
        obligations = {}
    normalized["clarified_obligations"] = {
        "service_provider": _clean_lines(obligations.get("service_provider")),
        "client": _clean_lines(obligations.get("client")),
        "shared_dependencies": _clean_lines(obligations.get("shared_dependencies")),
        "exclusions": _clean_lines(obligations.get("exclusions")),
    }
    followup = normalized.get("followup_policy")
    if not isinstance(followup, dict):
        followup = {}
    normalized["followup_policy"] = _normalize_followup_policy(followup, business=business, terms=terms)
    if normalized["pending_items"] or normalized["ambiguity_flags"] or normalized["assumption_flags"]:
        normalized["ready"] = False
        if normalized["score"] >= 0.8:
            normalized["score"] = 0.69
    if normalized["score"] <= 0:
        normalized["score"] = 0.9 if normalized["ready"] else 0.56
    return normalized


def _fallback_analysis(
    *,
    business: Dict[str, Any],
    terms: Dict[str, Any],
    amendments: List[Dict[str, Any]],
    negotiation_events: List[Dict[str, Any]],
) -> Dict[str, Any]:
    ambiguity_flags: List[str] = []
    assumption_flags: List[str] = []
    pending_items: List[str] = []
    questions: List[str] = []
    scope = str(terms.get("scope_of_work") or "").strip()
    scope_lower = scope.lower()
    timeline = str(terms.get("timeline") or "").strip().lower()
    conditions = [str(item).strip() for item in list(terms.get("conditions") or []) if str(item).strip()]
    deliverables = [str(item).strip() for item in list(terms.get("deliverables") or []) if str(item).strip()]
    exclusions = [str(item).strip() for item in list(terms.get("exclusions") or []) if str(item).strip()]
    client_responsibilities = [str(item).strip() for item in list(terms.get("client_responsibilities") or []) if str(item).strip()]
    provider_responsibilities = [str(item).strip() for item in list(terms.get("provider_responsibilities") or []) if str(item).strip()]
    assumptions = [str(item).strip() for item in list(terms.get("assumptions") or []) if str(item).strip()]
    payment_terms = [str(item).strip() for item in list(terms.get("payment_terms") or []) if str(item).strip()]
    cancellation_terms = [str(item).strip() for item in list(terms.get("cancellation_terms") or []) if str(item).strip()]
    warranty = str(terms.get("warranty") or "").strip()
    availability_window = str(terms.get("availability_window") or "").strip()
    validity_window = str(terms.get("validity_window") or "").strip()
    conditions_text = " ".join(conditions).lower()
    inferred_client_responsibilities = list(client_responsibilities)
    if not inferred_client_responsibilities:
        inferred_client_responsibilities = [
            item for item in conditions
            if any(token in item.lower() for token in {"client provides", "customer provides", "site access", "approval", "access"})
        ][:4]
    inferred_availability = availability_window or next(
        (
            item for item in conditions
            if any(token in item.lower() for token in {"between", "9am", "10am", "morning", "evening"})
        ),
        "",
    )
    material_sensitive = any(token in scope_lower or token in conditions_text for token in {"paint", "material", "materials", "parts", "fixture", "install", "installation", "repair", "replacement"})
    if not scope or len(scope.split()) < 4:
        ambiguity_flags.append("The scope still reads too briefly to prevent later disagreement about what is included.")
        questions.append("What exact work is included, and what is explicitly outside the scope?")
    if any(token in scope.lower() for token in {"etc", "as needed", "complete", "full", "standard", "support"}):
        ambiguity_flags.append("The scope contains broad terms that need a precise meaning before signing.")
    if not timeline or timeline in {"soon", "asap", "urgent", "to be confirmed"}:
        ambiguity_flags.append("The timeline is still vague and can create conflicting expectations.")
        questions.append("What concrete completion window should the contract state?")
    if float(terms.get("price") or 0.0) <= 0:
        pending_items.append("The final payable price is not fixed yet.")
        questions.append("What exact total price should govern the signed contract?")
    if not conditions:
        assumption_flags.append("Payment conditions, access requirements, revisions, or other operating assumptions are still mostly implicit.")
        questions.append("What payment timing, site access, approvals, or client-side dependencies must happen for delivery?")
    if not payment_terms and any(token in (conditions_text + " " + str(business.get("policies") or "").lower()) for token in {"deposit", "advance", "milestone", "upfront"}):
        assumption_flags.append("Payment timing and trigger conditions are not stated clearly enough yet.")
        questions.append("What exact payment schedule, deposit requirement, or milestone trigger should the contract state?")
    if not deliverables and (len(scope.split()) < 8 or any(token in scope_lower for token in {"repair", "installation", "install", "renovation", "support", "complete", "full"})):
        ambiguity_flags.append("The contract does not yet state the concrete deliverables or completion standard.")
        questions.append("What exact deliverable, completion standard, or acceptance outcome should the client expect?")
    if not exclusions and not any(token in conditions_text for token in {"included", "labour included", "paint and labour included"}) and (any(token in scope_lower for token in {"complete", "full", "all", "support", "maintenance", "renovation"}) or material_sensitive):
        assumption_flags.append("No explicit exclusions are listed, which can create later disputes about extras or implied work.")
        questions.append("What work, materials, visits, revisions, or support are explicitly excluded unless separately approved?")
    if not inferred_client_responsibilities and any(token in (scope_lower + " " + conditions_text) for token in {"access", "site", "approval", "materials by client", "client provides", "customer provides"}):
        assumption_flags.append("Client-side responsibilities such as access, approvals, utilities, or preparation are not explicit.")
    if not provider_responsibilities and len(scope.split()) < 6:
        ambiguity_flags.append("Provider responsibilities are not explicit enough to measure completion against them.")
    if not assumptions and any(token in conditions_text for token in {"subject to", "depends on", "if site", "if wall", "if access"}):
        assumption_flags.append("Operational assumptions should be named explicitly instead of remaining implicit in the conversation.")
    if not inferred_availability and any(token in (scope_lower + " " + conditions_text) for token in {"access", "working hours", "between", "morning", "evening"}):
        assumption_flags.append("Working hours, availability windows, or access windows are not explicit.")
    if not warranty and any(token in scope_lower for token in {"repair", "install", "installation", "paint", "waterproof", "service", "maintenance"}):
        questions.append("If any warranty, revisit window, or support period matters, what exactly is it?")
    if not validity_window and str(business.get("policies") or "").strip():
        assumption_flags.append("If the offer is time-sensitive, its validity or reconfirmation window should be stated explicitly.")
    if not cancellation_terms and any(token in conditions_text for token in {"deposit", "advance", "booking"}):
        assumption_flags.append("Cancellation or rescheduling consequences for prepaid work are not explicit.")
    material_responsibility_stated = any(
        token in conditions_text
        for token in {
            "material",
            "materials",
            "included",
            "extra",
            "client provides",
            "customer provides",
            "provider provides",
            "paint included",
            "parts included",
        }
    )
    if material_sensitive and not list(terms.get("materials") or []) and not material_responsibility_stated:
        assumption_flags.append("It is not explicit who supplies materials, tools, access, or third-party inputs.")
    if not amendments and negotiation_events:
        assumption_flags.append("Recent negotiation exists, so both sides should confirm that the latest version fully captures what was agreed verbally.")
    if str(business.get("policies") or "").strip() and "quote valid" not in str(business.get("policies") or "").lower():
        assumption_flags.append("Business policy exists, but quote validity or reopen rules may still need to be stated explicitly if they matter.")
    pending_items.extend(flag for flag in ambiguity_flags if flag not in pending_items)
    pending_items.extend(flag for flag in assumption_flags if flag not in pending_items)
    ready = not pending_items
    return {
        "ready": ready,
        "score": 0.9 if ready else 0.55,
        "summary": _default_summary(terms),
        "headline": "Resolve ambiguity and hidden assumptions before signature.",
        "explanation": (
            "This contract should only move to signature once both parties share the same understanding of scope, timing, payment, dependencies, and exclusions."
        ),
        "key_points": [
            f"Scope: {scope or 'Needs clarification'}",
            f"Price: Rs {float(terms.get('price') or 0.0):.2f}",
            f"Timeline: {str(terms.get('timeline') or 'Needs clarification').strip()}",
        ][:3],
        "explained_items": [
            "The latest version should be the only binding version.",
            "Any new promise or exception should be turned into an explicit amendment.",
        ],
        "pending_items": pending_items[:8],
        "risk_flags": (ambiguity_flags + assumption_flags)[:8],
        "next_questions": questions[:6],
        "ambiguity_flags": ambiguity_flags[:6],
        "ambiguity_questions": [question for question in questions if "scope" in question.lower() or "completion" in question.lower()][:4],
        "assumption_flags": assumption_flags[:6],
        "assumption_questions": [question for question in questions if question not in {q for q in questions if "scope" in q.lower() or "completion" in q.lower()}][:4],
        "clarified_obligations": {
            "service_provider": provider_responsibilities[:6] or ["Deliver only the scope stated in the latest approved contract version."],
            "client": inferred_client_responsibilities[:6] or ["Provide timely approvals, information, access, and payments required by the final terms."],
            "shared_dependencies": assumptions[:6] or ["Any dependency that affects price, timeline, or responsibility should be stated explicitly."],
            "exclusions": exclusions[:6] or ["Anything not stated in scope or amendments should be treated as excluded until mutually approved."],
        },
        "consent_checklist": [
            "The service provider approved the latest commercial terms.",
            "The client had a chance to ask about assumptions, exclusions, and responsibilities.",
            "The signed version contains every agreed amendment.",
        ],
        "policy_signals": _policy_signals_from_text(str(business.get("policies") or "") + "\n" + str(business.get("business_logic") or "")),
        "followup_policy": _normalize_followup_policy({}, business=business, terms=terms),
    }


def _normalize_followup_policy(policy: Dict[str, Any], *, business: Dict[str, Any], terms: Dict[str, Any]) -> Dict[str, Any]:
    text = " ".join(
        [
            str(business.get("policies") or ""),
            str(business.get("business_logic") or ""),
            str(policy.get("notes") or ""),
        ]
    ).lower()
    followup_allowed = bool(policy.get("followup_allowed"))
    if "do not hold" in text or "no hold" in text or "must reconfirm" in text:
        followup_allowed = False
    elif any(token in text for token in {"follow up", "keep warm", "quote valid", "hold", "revisit", "later"}):
        followup_allowed = True
    validity = str(policy.get("validity_window") or "").strip()
    if not validity:
        validity_match = re.search(r"(\d+\s*(?:day|days|week|weeks|month|months))", text)
        validity = validity_match.group(1) if validity_match else ""
    return {
        "followup_allowed": followup_allowed,
        "validity_window": validity,
        "guidance": str(policy.get("guidance") or "").strip()
        or (
            "You may keep the deal warm with reminders and nudges, but reconfirm any time-sensitive term before final signature."
            if followup_allowed
            else "If the client comes back later, reconfirm pricing, timeline, and availability before treating the earlier draft as current."
        ),
        "nudge_style": str(policy.get("nudge_style") or "").strip() or "clear, consultative, low-pressure, and specific about what remains unresolved",
    }


def _policy_signals_from_text(text: str) -> List[str]:
    lowered = str(text or "").lower()
    signals: List[str] = []
    if any(token in lowered for token in {"quote valid", "valid for", "expires"}):
        signals.append("The business policy appears to treat offers as time-bounded and may require reconfirmation after delay.")
    if any(token in lowered for token in {"advance", "deposit", "upfront"}):
        signals.append("The business policy appears to include a payment-before-work assumption that should be explicit in the contract.")
    if any(token in lowered for token in {"materials by client", "client provides material", "material extra"}):
        signals.append("Material responsibility appears policy-sensitive and should be stated explicitly.")
    return signals[:6]


def _default_summary(terms: Dict[str, Any]) -> str:
    deliverables = [str(item).strip() for item in list(terms.get("deliverables") or []) if str(item).strip()]
    deliverable_text = f" Deliverables: {', '.join(deliverables[:2])}." if deliverables else ""
    return (
        f"The current draft covers {str(terms.get('scope_of_work') or 'the requested service').strip()}, "
        f"priced at Rs {float(terms.get('price') or 0.0):.2f}, with a timeline of {str(terms.get('timeline') or 'the agreed timeline').strip()}."
        f"{deliverable_text}"
    )


def _clean_lines(value: Any) -> List[str]:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = value
    else:
        items = []
    cleaned: List[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned[:8]
