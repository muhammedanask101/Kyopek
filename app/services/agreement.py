from __future__ import annotations

import hashlib
from typing import Any, Dict, Optional

from pymongo import ReturnDocument

from app.db.mongo import DEFAULT_BUSINESS_ID, generate_id, get_collection, utc_now
from app.models.agreement import AgreementRecord, AgreementTerms


VALID_TRANSITIONS = {
    "draft": {"draft", "pending_contractor", "expired"},
    "pending_contractor": {"pending_contractor", "negotiation", "agreed", "expired"},
    "negotiation": {"negotiation", "pending_contractor", "agreed", "expired"},
    "agreed": {"agreed", "contract_sent", "signed", "expired"},
    "contract_sent": {"contract_sent", "signed", "expired"},
    "signed": {"signed"},
    "expired": {"expired"},
}


def create_agreement(
    *,
    business_id: str,
    client_phone: str,
    contractor_phone: str,
    terms: Dict[str, Any],
    created_by: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    now = utc_now()
    normalized_terms = AgreementTerms(**terms).model_dump()
    existing = get_collection("agreements").find_one(
        {
            "business_id": business_id,
            "client_phone": client_phone,
            "contractor_phone": contractor_phone,
            "status": {"$in": ["draft", "pending_contractor", "negotiation", "agreed", "contract_sent"]},
        },
        sort=[("updated_at", -1)],
    )
    if existing:
        version = get_current_version(str(existing.get("agreement_id") or ""))
        if version and version.get("terms") == normalized_terms:
            return {"agreement": existing, "version": version, "created": False}
        return update_agreement_terms(
            agreement_id=str(existing.get("agreement_id") or ""),
            terms=normalized_terms,
            created_by=created_by,
            business_id=business_id,
            metadata=metadata,
        ) | {"created": False}

    agreement_id = generate_id("agr")
    agreement_doc = {
        "agreement_id": agreement_id,
        "business_id": business_id or DEFAULT_BUSINESS_ID,
        "client_phone": client_phone,
        "contractor_phone": contractor_phone,
        "status": "draft",
        "current_version": 1,
        "created_at": now,
        "updated_at": now,
        "negotiation_rounds": 0,
        "last_confirmation": {},
        "metadata": metadata or {},
    }
    version_doc = {
        "version_id": generate_id("agrv"),
        "agreement_id": agreement_id,
        "business_id": business_id or DEFAULT_BUSINESS_ID,
        "version_number": 1,
        "terms": normalized_terms,
        "created_by": created_by,
        "created_at": now,
        "change_hash": _terms_hash(normalized_terms),
        "metadata": metadata or {},
    }
    get_collection("agreements").insert_one(agreement_doc)
    get_collection("agreement_versions").insert_one(version_doc)
    return {"agreement": agreement_doc, "version": version_doc, "created": True}


def get_agreement(agreement_id: str, business_id: str = DEFAULT_BUSINESS_ID) -> Optional[Dict[str, Any]]:
    return get_collection("agreements").find_one({"agreement_id": agreement_id, "business_id": business_id})


def get_current_version(agreement_id: str) -> Optional[Dict[str, Any]]:
    return get_collection("agreement_versions").find_one({"agreement_id": agreement_id}, sort=[("version_number", -1)])


def update_agreement_terms(
    *,
    agreement_id: str,
    terms: Dict[str, Any],
    created_by: str,
    business_id: str = DEFAULT_BUSINESS_ID,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        raise ValueError("Agreement not found")
    normalized_terms = AgreementTerms(**terms).model_dump()
    current_version = get_current_version(agreement_id)
    if current_version and current_version.get("terms") == normalized_terms:
        return {"agreement": agreement, "version": current_version, "updated": False}

    next_version = int(agreement.get("current_version") or 0) + 1
    now = utc_now()
    version_doc = {
        "version_id": generate_id("agrv"),
        "agreement_id": agreement_id,
        "business_id": business_id,
        "version_number": next_version,
        "terms": normalized_terms,
        "created_by": created_by,
        "created_at": now,
        "change_hash": _terms_hash(normalized_terms),
        "metadata": metadata or {},
    }
    get_collection("agreement_versions").insert_one(version_doc)
    updated_agreement = get_collection("agreements").find_one_and_update(
        {"agreement_id": agreement_id, "business_id": business_id},
        {"$set": {"current_version": next_version, "updated_at": now}},
        return_document=ReturnDocument.AFTER,
    )
    return {"agreement": updated_agreement, "version": version_doc, "updated": True}


def transition_agreement_status(
    agreement_id: str,
    *,
    status: str,
    business_id: str = DEFAULT_BUSINESS_ID,
    extra_fields: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        return None
    current_status = str(agreement.get("status") or "draft")
    if status not in VALID_TRANSITIONS.get(current_status, {current_status}):
        return None
    update_fields = {"status": status, "updated_at": utc_now()}
    if extra_fields:
        update_fields.update(extra_fields)
    return get_collection("agreements").find_one_and_update(
        {"agreement_id": agreement_id, "business_id": business_id},
        {"$set": update_fields},
        return_document=ReturnDocument.AFTER,
    )


def record_negotiation_event(
    *,
    agreement_id: str,
    business_id: str,
    message: str,
    structured_changes: Dict[str, Any],
    sender: str,
) -> Dict[str, Any]:
    normalized_message = str(message or "").strip()
    payload_hash = hashlib.sha256(
        f"{agreement_id}:{sender}:{normalized_message}:{repr(sorted(structured_changes.items()))}".encode("utf-8")
    ).hexdigest()
    existing = get_collection("negotiation_events").find_one({"event_hash": payload_hash})
    if existing:
        return existing
    event = {
        "event_id": generate_id("negot"),
        "agreement_id": agreement_id,
        "business_id": business_id,
        "message": normalized_message,
        "structured_changes": structured_changes,
        "sender": sender,
        "timestamp": utc_now(),
        "event_hash": payload_hash,
    }
    get_collection("negotiation_events").insert_one(event)
    if sender in {"client", "contractor"}:
        get_collection("agreements").update_one(
            {"agreement_id": agreement_id, "business_id": business_id},
            {"$inc": {"negotiation_rounds": 1}, "$set": {"updated_at": utc_now()}},
        )
    return event


def serialize_agreement(document: Dict[str, Any]) -> AgreementRecord:
    return AgreementRecord(
        agreement_id=document["agreement_id"],
        business_id=document.get("business_id", DEFAULT_BUSINESS_ID),
        client_phone=document["client_phone"],
        contractor_phone=document["contractor_phone"],
        status=document["status"],
        current_version=int(document.get("current_version") or 1),
        created_at=document["created_at"].isoformat() if hasattr(document.get("created_at"), "isoformat") else str(document.get("created_at")),
        updated_at=document["updated_at"].isoformat() if hasattr(document.get("updated_at"), "isoformat") else str(document.get("updated_at")),
        negotiation_rounds=int(document.get("negotiation_rounds") or 0),
        last_confirmation=dict(document.get("last_confirmation") or {}),
        metadata=dict(document.get("metadata") or {}),
    )


def _terms_hash(terms: Dict[str, Any]) -> str:
    return hashlib.sha256(repr(sorted(terms.items())).encode("utf-8")).hexdigest()
