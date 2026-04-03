from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any, Dict, Optional

from pymongo import ReturnDocument

from app.db.mongo import DEFAULT_BUSINESS_ID, generate_id, get_collection, utc_now
from app.models.agreement import AgreementRecord, AgreementTerms


ACTIVE_STATES = {"discovery", "draft_created", "pending_contractor", "contractor_approved", "negotiation", "agreed", "confirmation_pending"}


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
            "state": {"$in": list(ACTIVE_STATES)},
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
        "state": "discovery",
        "current_version": 0,
        "created_at": now,
        "updated_at": now,
        "negotiation_rounds": 0,
        "last_confirmation": {},
        "metadata": metadata or {},
    }
    get_collection("agreements").insert_one(agreement_doc)
    created = _append_version(
        agreement_id=agreement_id,
        business_id=business_id,
        version_number=1,
        terms=normalized_terms,
        created_by=created_by,
        metadata=(metadata or {}) | {"diff": generate_diff({}, normalized_terms)},
    )
    agreement = get_collection("agreements").find_one_and_update(
        {"agreement_id": agreement_id, "business_id": business_id},
        {"$set": {"current_version": 1, "updated_at": now}},
        return_document=ReturnDocument.AFTER,
    )
    return {"agreement": agreement or agreement_doc, "version": created, "created": True}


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
    previous_terms = dict((current_version or {}).get("terms") or {})
    version_doc = _append_version(
        agreement_id=agreement_id,
        business_id=business_id,
        version_number=next_version,
        terms=normalized_terms,
        created_by=created_by,
        metadata=(metadata or {}) | {"diff": generate_diff(previous_terms, normalized_terms)},
    )
    now = utc_now()
    updated_agreement = get_collection("agreements").find_one_and_update(
        {"agreement_id": agreement_id, "business_id": business_id},
        {"$set": {"current_version": next_version, "updated_at": now}},
        return_document=ReturnDocument.AFTER,
    )
    get_collection("interaction_events").insert_one(
        {
            "business_id": business_id,
            "phone": str((updated_agreement or agreement).get("client_phone") or ""),
            "kind": "negotiation_change",
            "payload": {"agreement_id": agreement_id, "version": next_version, "diff": version_doc.get("metadata", {}).get("diff", {})},
            "created_at": now,
        }
    )
    return {"agreement": updated_agreement or agreement, "version": version_doc, "updated": True}


def set_workflow_state(
    agreement_id: str,
    *,
    next_state: str,
    business_id: str = DEFAULT_BUSINESS_ID,
    metadata: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        raise ValueError("Agreement not found")
    now = utc_now()
    current_state = str(agreement.get("state") or "discovery")
    updated = get_collection("agreements").find_one_and_update(
        {"agreement_id": agreement_id, "business_id": business_id},
        {"$set": {"state": next_state, "updated_at": now, **(metadata or {})}},
        return_document=ReturnDocument.AFTER,
    )
    get_collection("interaction_events").insert_one(
        {
            "business_id": business_id,
            "phone": str((updated or agreement).get("client_phone") or ""),
            "kind": "agreement_state_update",
            "payload": {
                "agreement_id": agreement_id,
                "from_state": current_state,
                "to_state": next_state,
                "metadata": metadata or {},
                "context": dict(context or {}),
            },
            "created_at": now,
        }
    )
    return updated or agreement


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
    if sender in {"client", "contractor", "service_provider", "vendor"}:
        get_collection("agreements").update_one(
            {"agreement_id": agreement_id, "business_id": business_id},
            {"$inc": {"negotiation_rounds": 1}, "$set": {"updated_at": utc_now()}},
        )
    return event


def create_contractor_queue_entry(
    *,
    agreement_id: str,
    contractor_phone: str,
    business_id: str = DEFAULT_BUSINESS_ID,
    expires_in_minutes: int = 120,
) -> Dict[str, Any]:
    now = utc_now()
    expires_at = now + timedelta(minutes=max(5, int(expires_in_minutes)))
    get_collection("contractor_queue").update_one(
        {"agreement_id": agreement_id, "contractor_phone": contractor_phone},
        {
            "$set": {
                "business_id": business_id,
                "agreement_id": agreement_id,
                "contractor_phone": contractor_phone,
                "status": "pending",
                "created_at": now,
                "expires_at": expires_at,
                "updated_at": now,
            }
        },
        upsert=True,
    )
    return get_collection("contractor_queue").find_one({"agreement_id": agreement_id, "contractor_phone": contractor_phone}) or {}


def mark_contractor_queue_responded(agreement_id: str, contractor_phone: str) -> Dict[str, Any] | None:
    return get_collection("contractor_queue").find_one_and_update(
        {"agreement_id": agreement_id, "contractor_phone": contractor_phone},
        {"$set": {"status": "responded", "updated_at": utc_now()}},
        return_document=ReturnDocument.AFTER,
    )


def expire_contractor_queue(agreement_id: str, contractor_phone: str) -> Dict[str, Any] | None:
    return get_collection("contractor_queue").find_one_and_update(
        {"agreement_id": agreement_id, "contractor_phone": contractor_phone},
        {"$set": {"status": "expired", "updated_at": utc_now()}},
        return_document=ReturnDocument.AFTER,
    )


def serialize_agreement(document: Dict[str, Any]) -> AgreementRecord:
    return AgreementRecord(
        agreement_id=document["agreement_id"],
        business_id=document.get("business_id", DEFAULT_BUSINESS_ID),
        client_phone=document["client_phone"],
        contractor_phone=document["contractor_phone"],
        status=document["state"],
        current_version=int(document.get("current_version") or 1),
        created_at=document["created_at"].isoformat() if hasattr(document.get("created_at"), "isoformat") else str(document.get("created_at")),
        updated_at=document["updated_at"].isoformat() if hasattr(document.get("updated_at"), "isoformat") else str(document.get("updated_at")),
        negotiation_rounds=int(document.get("negotiation_rounds") or 0),
        last_confirmation=dict(document.get("last_confirmation") or {}),
        metadata=dict(document.get("metadata") or {}),
    )


def generate_diff(old_terms: Dict[str, Any], new_terms: Dict[str, Any]) -> Dict[str, Any]:
    diff: Dict[str, Any] = {}
    all_keys = sorted(set(old_terms.keys()) | set(new_terms.keys()))
    for key in all_keys:
        old_value = old_terms.get(key)
        new_value = new_terms.get(key)
        if old_value != new_value:
            diff[key] = {"from": old_value, "to": new_value}
    return diff


def _append_version(
    *,
    agreement_id: str,
    business_id: str,
    version_number: int,
    terms: Dict[str, Any],
    created_by: str,
    metadata: Dict[str, Any],
) -> Dict[str, Any]:
    now = utc_now()
    version_doc = {
        "version_id": generate_id("agrv"),
        "agreement_id": agreement_id,
        "business_id": business_id,
        "version_number": version_number,
        "terms": terms,
        "created_by": created_by,
        "created_at": now,
        "change_hash": _terms_hash(terms),
        "metadata": metadata,
    }
    get_collection("agreement_versions").insert_one(version_doc)
    return version_doc


def _terms_hash(terms: Dict[str, Any]) -> str:
    return hashlib.sha256(repr(sorted(terms.items())).encode("utf-8")).hexdigest()
