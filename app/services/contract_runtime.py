from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional

from pymongo import ReturnDocument

from app.core.settings import get_settings
from app.db.mongo import DEFAULT_BUSINESS_ID, get_collection, to_iso, utc_now
from app.services.agreement import get_agreement, get_current_version
from app.services.dispute_prevention import JURISTIC_LENSES, analyze_dispute_prevention
from app.services.risk_engine import evaluate_progression_risk
from app.services.vendor import get_business_profile


DEFAULT_CONTRACT_TEMPLATE_VERSION = "default_v1"


def refresh_contract_context(
    agreement_id: str,
    *,
    business_id: str = DEFAULT_BUSINESS_ID,
    business: Optional[Dict[str, Any]] = None,
    agreement: Optional[Dict[str, Any]] = None,
    version: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    agreement_doc = agreement or get_agreement(agreement_id, business_id=business_id)
    if not agreement_doc:
        raise ValueError("Agreement not found.")
    version_doc = version or get_current_version(agreement_id) or {}
    business_doc = business or get_business_profile(business_id)
    versions = list(get_collection("agreement_versions").find({"agreement_id": agreement_id}).sort("version_number", 1))
    events = list(get_collection("negotiation_events").find({"agreement_id": agreement_id}).sort("timestamp", -1).limit(8))
    contract_context = build_contract_context(
        agreement=agreement_doc,
        version=version_doc,
        business=business_doc,
        versions=versions,
        negotiation_events=events,
    )
    updated = get_collection("agreements").find_one_and_update(
        {"agreement_id": agreement_id, "business_id": business_id},
        {"$set": {"contract_context": contract_context, "updated_at": utc_now()}},
        return_document=ReturnDocument.AFTER,
    )
    return dict((updated or agreement_doc).get("contract_context") or contract_context)


def build_contract_context(
    *,
    agreement: Dict[str, Any],
    version: Dict[str, Any],
    business: Dict[str, Any],
    versions: List[Dict[str, Any]],
    negotiation_events: List[Dict[str, Any]],
) -> Dict[str, Any]:
    terms = dict(version.get("terms") or {})
    amendments = _build_amendments(versions)
    sections = _build_sections(agreement=agreement, business=business, terms=terms, amendments=amendments)
    analysis = analyze_dispute_prevention(
        agreement=agreement,
        business=business,
        terms=terms,
        amendments=amendments,
        sections=sections,
        negotiation_events=negotiation_events,
    )
    now_iso = utc_now().isoformat()
    readiness = {
        "ready": bool(analysis.get("ready")),
        "score": round(float(analysis.get("score", 0.0) or 0.0), 3),
        "pending_items": _clean_lines(analysis.get("pending_items")),
        "explained_items": _clean_lines(analysis.get("explained_items")),
        "risk_flags": _clean_lines(analysis.get("risk_flags")),
        "next_questions": _clean_lines(analysis.get("next_questions")),
        "last_reviewed_at": now_iso,
    }
    if readiness["score"] <= 0:
        readiness["score"] = 0.88 if readiness["ready"] else 0.52
    if not readiness["pending_items"] and readiness["score"] >= 0.72:
        readiness["ready"] = True
    if readiness["pending_items"]:
        readiness["ready"] = False
    summary = str(analysis.get("summary") or "").strip() or _default_summary(terms)
    headline = str(analysis.get("headline") or "").strip() or "Review the service, commercial terms, responsibilities, and change control before signing."
    explanation = str(analysis.get("explanation") or "").strip() or _default_explanation(terms, readiness)
    key_points = _clean_lines(analysis.get("key_points")) or _default_key_points(terms, readiness, amendments)
    progression_risk = evaluate_progression_risk(
        stage=str(agreement.get("state") or ""),
        agreement_context={"contract_context": {"readiness": readiness, "ambiguity_prevention": {"flags": _clean_lines(analysis.get("ambiguity_flags")), "questions": _clean_lines(analysis.get("ambiguity_questions"))}, "assumption_detection": {"flags": _clean_lines(analysis.get("assumption_flags")), "questions": _clean_lines(analysis.get("assumption_questions"))}}},
        requirements=terms,
    )
    return {
        "template_version": DEFAULT_CONTRACT_TEMPLATE_VERSION,
        "agreement_id": agreement.get("agreement_id"),
        "version_number": int(version.get("version_number") or agreement.get("current_version") or 0),
        "generated_at": now_iso,
        "summary": summary,
        "headline": headline,
        "juristic_lenses": JURISTIC_LENSES,
        "sections": sections,
        "amendments": amendments,
        "client_brief": {
            "headline": headline,
            "explanation": explanation,
            "key_points": key_points,
        },
        "ambiguity_prevention": {
            "flags": _clean_lines(analysis.get("ambiguity_flags")),
            "questions": _clean_lines(analysis.get("ambiguity_questions")),
        },
        "assumption_detection": {
            "flags": _clean_lines(analysis.get("assumption_flags")),
            "questions": _clean_lines(analysis.get("assumption_questions")),
            "obligations": dict(analysis.get("clarified_obligations") or {}),
        },
        "consent_checklist": _clean_lines(analysis.get("consent_checklist")),
        "engagement_policy": dict(analysis.get("followup_policy") or {}),
        "policy_signals": _clean_lines(analysis.get("policy_signals")),
        "progression_risk": progression_risk,
        "readiness": readiness,
    }


def ensure_signing_session(
    agreement_id: str,
    *,
    business_id: str = DEFAULT_BUSINESS_ID,
    base_url: str = "",
) -> Dict[str, Any]:
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        raise ValueError("Agreement not found.")
    current_version = int(agreement.get("current_version") or 0)
    existing = dict(agreement.get("signing") or {})
    token = str(existing.get("token") or "").strip()
    if not token or int(existing.get("prepared_for_version") or 0) != current_version or existing.get("signed_at"):
        token = secrets.token_urlsafe(24)
    contract_link = build_contract_link(agreement_id=agreement_id, token=token, base_url=base_url)
    signing = {
        **existing,
        "token": token,
        "contract_link": contract_link,
        "prepared_for_version": current_version,
        "prepared_at": existing.get("prepared_at") or utc_now(),
        "signed_at": existing.get("signed_at"),
        "signer_name": existing.get("signer_name", ""),
        "signature_data_url": existing.get("signature_data_url", ""),
        "signer_phone": existing.get("signer_phone", ""),
        "signed_version": int(existing.get("signed_version") or 0),
    }
    updated = get_collection("agreements").find_one_and_update(
        {"agreement_id": agreement_id, "business_id": business_id},
        {"$set": {"signing": signing, "updated_at": utc_now()}},
        return_document=ReturnDocument.AFTER,
    )
    return dict((updated or agreement).get("signing") or signing)


def build_contract_link(*, agreement_id: str, token: str, base_url: str = "") -> str:
    resolved_base = str(base_url or get_settings().public_contract_base_url).strip().rstrip("/")
    return f"{resolved_base}/contract/{agreement_id}?token={token}"


def get_public_contract(agreement_id: str, token: str, *, business_id: str = DEFAULT_BUSINESS_ID) -> Dict[str, Any]:
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        raise ValueError("Agreement not found.")
    signing = dict(agreement.get("signing") or {})
    if str(signing.get("token") or "") != str(token or "").strip():
        raise ValueError("Invalid contract token.")
    contract_context = dict(agreement.get("contract_context") or {})
    if not contract_context:
        contract_context = refresh_contract_context(agreement_id, business_id=business_id, agreement=agreement)
        agreement = get_agreement(agreement_id, business_id=business_id) or agreement
        signing = dict(agreement.get("signing") or signing)
    business = get_business_profile(business_id)
    return {
        "agreement_id": agreement_id,
        "business_id": business_id,
        "business_name": business.get("name", "Service business"),
        "state": agreement.get("state"),
        "client_phone": _mask_phone(str(agreement.get("client_phone") or "")),
        "service_provider_phone": _mask_phone(str(agreement.get("provider_phone") or agreement.get("contractor_phone") or "")),
        "contractor_phone": _mask_phone(str(agreement.get("contractor_phone") or "")),
        "current_version": int(agreement.get("current_version") or 0),
        "contract_context": contract_context,
        "signing": {
            "contract_link": signing.get("contract_link", ""),
            "prepared_for_version": int(signing.get("prepared_for_version") or 0),
            "prepared_at": to_iso(signing.get("prepared_at")) if signing.get("prepared_at") else None,
            "signed_at": to_iso(signing.get("signed_at")) if signing.get("signed_at") else None,
            "signer_name": signing.get("signer_name", ""),
            "signed_version": int(signing.get("signed_version") or 0),
        },
    }


def capture_signature(
    agreement_id: str,
    *,
    business_id: str = DEFAULT_BUSINESS_ID,
    token: str,
    signer_name: str,
    signature_data_url: str,
    signer_phone: str = "",
) -> Dict[str, Any]:
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        raise ValueError("Agreement not found.")
    signing = dict(agreement.get("signing") or {})
    if str(signing.get("token") or "") != str(token or "").strip():
        raise ValueError("Invalid contract token.")
    name = str(signer_name or "").strip()
    signature = str(signature_data_url or "").strip()
    if len(name) < 2:
        raise ValueError("Signer name is required.")
    if not signature.startswith("data:image/"):
        raise ValueError("A digital signature is required.")
    updated_signing = {
        **signing,
        "signer_name": name,
        "signature_data_url": signature,
        "signer_phone": str(signer_phone or agreement.get("client_phone") or "").strip(),
        "signed_at": utc_now(),
        "signed_version": int(agreement.get("current_version") or 0),
    }
    updated = get_collection("agreements").find_one_and_update(
        {"agreement_id": agreement_id, "business_id": business_id},
        {"$set": {"signing": updated_signing, "updated_at": utc_now()}},
        return_document=ReturnDocument.AFTER,
    )
    return dict((updated or agreement).get("signing") or updated_signing)


def _build_sections(*, agreement: Dict[str, Any], business: Dict[str, Any], terms: Dict[str, Any], amendments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    conditions = [str(item).strip() for item in list(terms.get("conditions") or []) if str(item).strip()]
    materials = [str(item).strip() for item in list(terms.get("materials") or []) if str(item).strip()]
    milestones = [row for row in list(terms.get("milestones") or []) if isinstance(row, dict)]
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
    sections: List[Dict[str, Any]] = [
        {
            "title": "Agreement Summary",
            "type": "summary",
            "body": (
                f"{business.get('name', 'The service provider')} will deliver "
                f"{str(terms.get('scope_of_work') or 'the agreed service').strip()} for Rs {float(terms.get('price') or 0.0):.2f} "
                f"within {str(terms.get('timeline') or 'the agreed timeline').strip()}."
            ),
        },
        {
            "title": "Scope Of Work",
            "type": "clauses",
            "items": [
                f"Service to be delivered: {str(terms.get('scope_of_work') or 'Not specified').strip()}",
                "Any work outside this stated scope requires a mutually approved update before it becomes binding.",
            ] + ([f"Deliverable or completion standard: {item}" for item in deliverables] if deliverables else []),
        },
        {
            "title": "Price And Commercial Terms",
            "type": "clauses",
            "items": [
                f"Final agreed price: Rs {float(terms.get('price') or 0.0):.2f}",
                "The signed version controls the commercial commitment between both parties.",
            ]
            + ([f"Specific commercial condition: {item}" for item in conditions] if conditions else [])
            + ([f"Payment term: {item}" for item in payment_terms] if payment_terms else [])
            + ([f"Offer validity: {validity_window}"] if validity_window else []),
        },
        {
            "title": "Timeline And Delivery",
            "type": "clauses",
            "items": [
                f"Target timeline: {str(terms.get('timeline') or 'Not specified').strip()}",
                "Delays caused by missing approvals, access, or changes should be captured as an agreed update.",
            ] + ([f"Working or access window: {availability_window}"] if availability_window else []),
        },
    ]
    if materials:
        sections.append(
            {
                "title": "Materials And Inputs",
                "type": "clauses",
                "items": [f"Material or input: {item}" for item in materials],
            }
        )
    if milestones:
        sections.append(
            {
                "title": "Milestones",
                "type": "clauses",
                "items": [f"{str(row.get('title') or 'Milestone').strip()}: {str(row.get('detail') or row.get('amount') or '').strip()}".strip(": ") for row in milestones],
            }
        )
    if provider_responsibilities or client_responsibilities or assumptions:
        sections.append(
            {
                "title": "Responsibilities And Dependencies",
                "type": "clauses",
                "items": ([f"Service provider responsibility: {item}" for item in provider_responsibilities] if provider_responsibilities else [])
                + ([f"Client responsibility: {item}" for item in client_responsibilities] if client_responsibilities else [])
                + ([f"Shared dependency or assumption: {item}" for item in assumptions] if assumptions else []),
            }
        )
    if exclusions:
        sections.append(
            {
                "title": "Explicit Exclusions",
                "type": "clauses",
                "items": [f"Excluded unless separately approved: {item}" for item in exclusions],
            }
        )
    if warranty or cancellation_terms:
        sections.append(
            {
                "title": "Warranty And Change Risk",
                "type": "clauses",
                "items": ([f"Warranty or support commitment: {warranty}"] if warranty else [])
                + ([f"Cancellation or rescheduling term: {item}" for item in cancellation_terms] if cancellation_terms else []),
            }
        )
    sections.append(
        {
            "title": "Change Control And Dispute Prevention",
            "type": "clauses",
            "items": [
                "The default contract stays in force unless both parties agree to a simple addition or update in the latest version.",
                "Only the latest approved contract version and recorded amendments should be treated as binding.",
                "Questions, assumptions, exclusions, and client responsibilities should be clarified before signature to avoid later disputes.",
            ],
        }
    )
    if amendments:
        sections.append(
            {
                "title": "Negotiated Amendments",
                "type": "clauses",
                "items": [str(item.get("summary") or "").strip() for item in amendments if str(item.get("summary") or "").strip()],
            }
        )
    if str(business.get("policies") or "").strip():
        sections.append(
            {
                "title": "Business Policies",
                "type": "text",
                "body": str(business.get("policies") or "").strip(),
            }
        )
    return sections


def _build_amendments(versions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not versions:
        return []
    initial_terms = dict((versions[0] or {}).get("terms") or {})
    current_terms = dict((versions[-1] or {}).get("terms") or {})
    amendments: List[Dict[str, Any]] = []
    for key in sorted(set(initial_terms.keys()) | set(current_terms.keys())):
        before = initial_terms.get(key)
        after = current_terms.get(key)
        if before == after:
            continue
        amendments.append(
            {
                "field": key,
                "from": before,
                "to": after,
                "summary": f"{key.replace('_', ' ').title()} updated from {_stringify_value(before)} to {_stringify_value(after)}.",
            }
        )
    return amendments


def _default_summary(terms: Dict[str, Any]) -> str:
    return (
        f"The current agreement covers {str(terms.get('scope_of_work') or 'the requested service').strip()}, "
        f"priced at Rs {float(terms.get('price') or 0.0):.2f}, with a target timeline of {str(terms.get('timeline') or 'the agreed timeline').strip()}."
    )


def _default_explanation(terms: Dict[str, Any], readiness: Dict[str, Any]) -> str:
    pending = _clean_lines(readiness.get("pending_items"))
    if pending:
        return "Before signing, the remaining open points should be clarified so the client knows exactly what is included, expected, and excluded."
    return (
        f"Before signing, the client should confirm the exact scope, the Rs {float(terms.get('price') or 0.0):.2f} commitment, "
        f"the timeline of {str(terms.get('timeline') or 'the agreed timeline').strip()}, and any listed conditions or dependencies."
    )


def _default_key_points(terms: Dict[str, Any], readiness: Dict[str, Any], amendments: List[Dict[str, Any]]) -> List[str]:
    key_points = [
        f"Service scope: {str(terms.get('scope_of_work') or 'Not specified').strip()}",
        f"Final price: Rs {float(terms.get('price') or 0.0):.2f}",
        f"Target timeline: {str(terms.get('timeline') or 'Not specified').strip()}",
    ]
    for item in list(terms.get("conditions") or [])[:3]:
        if str(item).strip():
            key_points.append(f"Condition: {str(item).strip()}")
    if amendments:
        key_points.append(f"The contract includes {len(amendments)} negotiated amendment(s) in the latest version.")
    pending = _clean_lines(readiness.get("pending_items"))
    if pending:
        key_points.extend(pending[:2])
    return key_points[:6]


def _mask_phone(value: str) -> str:
    normalized = str(value or "").strip()
    if len(normalized) <= 4:
        return normalized
    return f"{normalized[:4]}...{normalized[-3:]}"


def _stringify_value(value: Any) -> str:
    if value in (None, "", []):
        return "blank"
    if isinstance(value, float):
        return f"Rs {value:.2f}"
    return str(value)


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
