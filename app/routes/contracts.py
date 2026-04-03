from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.api.contracts import success_response
from app.db.mongo import get_collection, utc_now
from app.services.change_orders import get_public_change_order, sign_change_order
from app.services.agreement import set_workflow_state
from app.services.contract_runtime import capture_signature, get_public_contract, refresh_contract_context
from app.services.evidence_graph import sync_agreement_evidence_summary
from app.services.vendor import get_business_profile, send_whatsapp_message


router = APIRouter(prefix="/api/contracts", tags=["contract-signing"])


class ContractSignaturePayload(BaseModel):
    model_config = {"extra": "forbid"}
    token: str
    signer_name: str
    signature_data_url: str


class ChangeOrderSignaturePayload(BaseModel):
    model_config = {"extra": "forbid"}
    token: str
    signer_name: str
    signature_data_url: str


@router.get("/{agreement_id}")
def contract_detail(agreement_id: str, token: str = Query(default="")) -> dict[str, Any]:
    agreement = get_collection("agreements").find_one({"agreement_id": agreement_id})
    if not agreement:
        raise HTTPException(status_code=404, detail="Agreement not found.")
    if not token.strip():
        raise HTTPException(status_code=400, detail="Contract token is required.")
    business_id = str(agreement.get("business_id") or "")
    try:
        payload = get_public_contract(agreement_id, token.strip(), business_id=business_id)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return success_response(payload)


@router.post("/{agreement_id}/sign")
def sign_contract(agreement_id: str, payload: ContractSignaturePayload) -> dict[str, Any]:
    agreement = get_collection("agreements").find_one({"agreement_id": agreement_id})
    if not agreement:
        raise HTTPException(status_code=404, detail="Agreement not found.")
    state = str(agreement.get("state") or "")
    if state not in {"confirmation_pending", "signed"}:
        raise HTTPException(status_code=400, detail="Agreement is not ready for digital signing.")
    business_id = str(agreement.get("business_id") or "")
    contract_context = dict(agreement.get("contract_context") or {})
    if not contract_context:
        contract_context = refresh_contract_context(agreement_id, business_id=business_id, agreement=agreement)
    readiness = dict(contract_context.get("readiness") or {})
    if not readiness.get("ready"):
        raise HTTPException(status_code=400, detail="Contract still has unresolved items and cannot be signed yet.")
    try:
        signing = capture_signature(
            agreement_id,
            business_id=business_id,
            token=payload.token,
            signer_name=payload.signer_name,
            signature_data_url=payload.signature_data_url,
            signer_phone=str(agreement.get("client_phone") or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    updated = set_workflow_state(
        agreement_id,
        next_state="signed",
        business_id=business_id,
        metadata={
            "contract_link": str(signing.get("contract_link") or ""),
            "last_confirmation": {
                "mode": "digital_signature",
                "timestamp": utc_now().isoformat(),
                "signer_name": str(signing.get("signer_name") or ""),
                "signed_at": signing.get("signed_at").isoformat() if hasattr(signing.get("signed_at"), "isoformat") else str(signing.get("signed_at") or ""),
            },
        },
        context={"source": "public_contract_window"},
    )
    _sync_runtime_signing_state(agreement=updated)
    business = get_business_profile(business_id)
    send_whatsapp_message(
        str(updated.get("client_phone") or ""),
        f"Your contract has been digitally signed and confirmed. Reference: {agreement_id}.",
        from_number=business.get("whatsapp_number"),
        business_id=business_id,
        notification_type="contract_signed",
        metadata={"agreement_id": agreement_id},
    )
    sync_agreement_evidence_summary(agreement_id, business_id=business_id)
    return success_response(
        {
            "agreement_id": agreement_id,
            "state": updated.get("state"),
            "signed_at": signing.get("signed_at").isoformat() if hasattr(signing.get("signed_at"), "isoformat") else str(signing.get("signed_at") or ""),
            "signer_name": signing.get("signer_name", ""),
        }
    )


@router.get("/change-orders/{change_order_id}")
def change_order_detail(change_order_id: str, token: str = Query(default="")) -> dict[str, Any]:
    row = get_collection("change_orders").find_one({"change_order_id": change_order_id})
    if not row:
        raise HTTPException(status_code=404, detail="Change order not found.")
    if not token.strip():
        raise HTTPException(status_code=400, detail="Change-order token is required.")
    business_id = str(row.get("business_id") or "")
    try:
        payload = get_public_change_order(change_order_id, token.strip(), business_id=business_id)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return success_response(payload)


@router.post("/change-orders/{change_order_id}/sign")
def sign_public_change_order(change_order_id: str, payload: ChangeOrderSignaturePayload) -> dict[str, Any]:
    row = get_collection("change_orders").find_one({"change_order_id": change_order_id})
    if not row:
        raise HTTPException(status_code=404, detail="Change order not found.")
    business_id = str(row.get("business_id") or "")
    try:
        signed = sign_change_order(
            change_order_id=change_order_id,
            business_id=business_id,
            token=payload.token,
            signer_name=payload.signer_name,
            signature_data_url=payload.signature_data_url,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    business = get_business_profile(business_id)
    send_whatsapp_message(
        str((get_collection("agreements").find_one({"business_id": business_id, "agreement_id": str(signed.get("agreement_id") or "")}) or {}).get("client_phone") or ""),
        f"Your approved change order has been digitally signed and applied. Reference: {change_order_id}.",
        from_number=business.get("whatsapp_number"),
        business_id=business_id,
        notification_type="change_order_signed",
        metadata={"change_order_id": change_order_id, "agreement_id": signed.get("agreement_id")},
    )
    return success_response(
        {
            "change_order_id": change_order_id,
            "agreement_id": signed.get("agreement_id"),
            "status": signed.get("status"),
            "signed_at": signed.get("signature", {}).get("signed_at").isoformat() if hasattr(signed.get("signature", {}).get("signed_at"), "isoformat") else str(signed.get("signature", {}).get("signed_at") or ""),
            "signer_name": signed.get("signature", {}).get("signer_name", ""),
        }
    )


def _sync_runtime_signing_state(*, agreement: dict[str, Any]) -> None:
    business_id = str(agreement.get("business_id") or "")
    client_phone = str(agreement.get("client_phone") or "")
    signing = dict(agreement.get("signing") or {})
    contract_context = dict(agreement.get("contract_context") or {})
    signed_at = signing.get("signed_at")
    if not business_id or not client_phone:
        return
    get_collection("sales_sessions").update_one(
        {"business_id": business_id, "client_phone": client_phone},
        {
            "$set": {
                "status": "won",
                "current_focus": "signed",
                "signing.contract_terms_url": str(signing.get("contract_link") or ""),
                "signing.signed_at": signed_at,
                "active_offer.client_status": "signed",
                "contract_review.ready_for_signing": True,
                "contract_review.summary": str(contract_context.get("summary") or ""),
                "contract_review.headline": str((contract_context.get("client_brief") or {}).get("headline") or ""),
                "updated_at": utc_now(),
            }
        },
        upsert=False,
    )
    get_collection("conversation_state").update_one(
        {"business_id": business_id, "phone": client_phone},
        {
            "$set": {
                "workflow.stage": "signed",
                "agreement_context.state": "signed",
                "agreement_context.phase": "signed",
                "agreement_context.contract_context": contract_context,
                "sales_session.status": "won",
                "sales_session.current_focus": "signed",
                "sales_session.signing.signed_at": signed_at,
                "sales_session.signing.contract_terms_url": str(signing.get("contract_link") or ""),
                "sales_session.active_offer.client_status": "signed",
                "updated_at": utc_now(),
            }
        },
        upsert=False,
    )
