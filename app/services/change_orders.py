from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional

from app.core.settings import get_settings
from app.db.mongo import DEFAULT_BUSINESS_ID, generate_id, get_collection, to_iso, utc_now
from app.services.agreement import get_agreement, get_current_version, update_agreement_terms
from app.services.contract_runtime import refresh_contract_context
from app.services.evidence_graph import record_evidence_entry, sync_agreement_evidence_summary


def create_change_order(
    *,
    agreement_id: str,
    business_id: str,
    requested_by: str,
    requester_phone: str,
    message: str,
    proposed_changes: Dict[str, Any],
    evidence_refs: Optional[List[str]] = None,
) -> Dict[str, Any]:
    agreement = get_agreement(agreement_id, business_id=business_id)
    if not agreement:
        raise ValueError("Agreement not found.")
    if str(agreement.get("state") or "") != "signed":
        raise ValueError("Change orders can only be created after the agreement is signed.")
    current_version = get_current_version(agreement_id) or {}
    current_terms = dict(current_version.get("terms") or {})
    proposed_terms = _merge_terms(current_terms, proposed_changes)
    document = {
        "change_order_id": generate_id("chg"),
        "agreement_id": agreement_id,
        "business_id": business_id or DEFAULT_BUSINESS_ID,
        "requested_by": str(requested_by or "").strip() or "client",
        "requester_phone": str(requester_phone or "").strip(),
        "message": str(message or "").strip(),
        "status": "pending_provider",
        "current_terms_snapshot": current_terms,
        "proposed_changes": dict(proposed_changes or {}),
        "proposed_terms": proposed_terms,
        "provider_message": "",
        "token": "",
        "contract_link": "",
        "signature": {},
        "evidence_refs": [str(item).strip() for item in list(evidence_refs or []) if str(item).strip()][:20],
        "created_at": utc_now(),
        "updated_at": utc_now(),
    }
    get_collection("change_orders").insert_one(document)
    record_evidence_entry(
        business_id=business_id,
        agreement_id=agreement_id,
        phone=str(agreement.get("client_phone") or requester_phone or ""),
        entry_type="change_order_request",
        role=str(requested_by or "client"),
        title=f"Change order request {document['change_order_id']}",
        content=document["message"],
        metadata={"proposed_changes": document["proposed_changes"]},
        source_refs=document["evidence_refs"],
    )
    return document


def list_change_orders(*, business_id: str, agreement_id: str = "", status: str = "") -> List[Dict[str, Any]]:
    query: Dict[str, Any] = {"business_id": business_id}
    if agreement_id:
        query["agreement_id"] = agreement_id
    if status:
        query["status"] = status
    return list(get_collection("change_orders").find(query).sort("updated_at", -1).limit(200))


def approve_change_order(
    *,
    change_order_id: str,
    business_id: str,
    provider_message: str,
    approved_terms: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    change_order = get_collection("change_orders").find_one({"business_id": business_id, "change_order_id": change_order_id})
    if not change_order:
        raise ValueError("Change order not found.")
    token = secrets.token_urlsafe(24)
    link = _build_change_order_link(change_order_id=change_order_id, token=token)
    final_terms = _merge_terms(dict(change_order.get("current_terms_snapshot") or {}), approved_terms or dict(change_order.get("proposed_changes") or {}))
    updated = {
        **change_order,
        "status": "pending_client_signature",
        "approved_terms": final_terms,
        "provider_message": str(provider_message or "").strip(),
        "token": token,
        "contract_link": link,
        "updated_at": utc_now(),
    }
    get_collection("change_orders").update_one(
        {"business_id": business_id, "change_order_id": change_order_id},
        {"$set": {"status": updated["status"], "approved_terms": final_terms, "provider_message": updated["provider_message"], "token": token, "contract_link": link, "updated_at": updated["updated_at"]}},
    )
    return updated


def reject_change_order(*, change_order_id: str, business_id: str, provider_message: str) -> Dict[str, Any]:
    change_order = get_collection("change_orders").find_one({"business_id": business_id, "change_order_id": change_order_id})
    if not change_order:
        raise ValueError("Change order not found.")
    get_collection("change_orders").update_one(
        {"business_id": business_id, "change_order_id": change_order_id},
        {"$set": {"status": "rejected", "provider_message": str(provider_message or "").strip(), "updated_at": utc_now()}},
    )
    return get_collection("change_orders").find_one({"business_id": business_id, "change_order_id": change_order_id}) or {}


def get_public_change_order(change_order_id: str, token: str, *, business_id: str = DEFAULT_BUSINESS_ID) -> Dict[str, Any]:
    row = get_collection("change_orders").find_one({"business_id": business_id, "change_order_id": change_order_id})
    if not row:
        raise ValueError("Change order not found.")
    if str(row.get("token") or "") != str(token or "").strip():
        raise ValueError("Invalid change-order token.")
    return {
        "change_order_id": change_order_id,
        "agreement_id": str(row.get("agreement_id") or ""),
        "status": str(row.get("status") or ""),
        "message": str(row.get("message") or ""),
        "provider_message": str(row.get("provider_message") or ""),
        "current_terms": dict(row.get("current_terms_snapshot") or {}),
        "approved_terms": dict(row.get("approved_terms") or row.get("proposed_terms") or {}),
        "contract_link": str(row.get("contract_link") or ""),
        "signature": {
            "signed_at": to_iso(row.get("signature", {}).get("signed_at")) if row.get("signature") else None,
            "signer_name": str((row.get("signature") or {}).get("signer_name") or ""),
        },
    }


def sign_change_order(
    *,
    change_order_id: str,
    business_id: str,
    token: str,
    signer_name: str,
    signature_data_url: str,
) -> Dict[str, Any]:
    row = get_collection("change_orders").find_one({"business_id": business_id, "change_order_id": change_order_id})
    if not row:
        raise ValueError("Change order not found.")
    if str(row.get("token") or "") != str(token or "").strip():
        raise ValueError("Invalid change-order token.")
    if str(row.get("status") or "") != "pending_client_signature":
        raise ValueError("Change order is not ready for signature.")
    if len(str(signer_name or "").strip()) < 2:
        raise ValueError("Signer name is required.")
    if not str(signature_data_url or "").startswith("data:image/"):
        raise ValueError("A digital signature is required.")

    signature = {
        "signer_name": str(signer_name or "").strip(),
        "signature_data_url": str(signature_data_url or "").strip(),
        "signed_at": utc_now(),
    }
    final_terms = dict(row.get("approved_terms") or row.get("proposed_terms") or {})
    agreement_id = str(row.get("agreement_id") or "")
    update_agreement_terms(
        agreement_id=agreement_id,
        terms=final_terms,
        created_by="change_order",
        business_id=business_id,
        metadata={"change_order_id": change_order_id},
    )
    agreement = get_agreement(agreement_id, business_id=business_id) or {}
    refresh_contract_context(agreement_id, business_id=business_id, agreement=agreement)
    get_collection("change_orders").update_one(
        {"business_id": business_id, "change_order_id": change_order_id},
        {"$set": {"status": "signed", "signature": signature, "updated_at": utc_now()}},
    )
    record_evidence_entry(
        business_id=business_id,
        agreement_id=agreement_id,
        phone=str(agreement.get("client_phone") or ""),
        entry_type="change_order_signed",
        role="client",
        title=f"Change order signed {change_order_id}",
        content=str(row.get("message") or "").strip() or "Signed change order applied.",
        metadata={"change_order_id": change_order_id},
    )
    sync_agreement_evidence_summary(agreement_id, business_id=business_id)
    return get_collection("change_orders").find_one({"business_id": business_id, "change_order_id": change_order_id}) or {}


def _merge_terms(current_terms: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(current_terms or {})
    for key, value in dict(changes or {}).items():
        if value in ("", None, []):
            continue
        merged[key] = value
    return merged


def _build_change_order_link(*, change_order_id: str, token: str) -> str:
    base = get_settings().public_contract_base_url
    return f"{base}/change-order/{change_order_id}?token={token}"
