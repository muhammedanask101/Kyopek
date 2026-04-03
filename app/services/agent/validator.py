from __future__ import annotations

from typing import Any, Dict, List, Tuple

from pydantic import BaseModel, Field


class AgreementTermsPayload(BaseModel):
    scope_of_work: str = Field(default="")
    price: float = Field(default=0, ge=0)
    timeline: str = Field(default="")
    milestones: List[Dict[str, Any]] = Field(default_factory=list)
    materials: List[str] = Field(default_factory=list)
    conditions: List[str] = Field(default_factory=list)
    deliverables: List[str] = Field(default_factory=list)
    exclusions: List[str] = Field(default_factory=list)
    client_responsibilities: List[str] = Field(default_factory=list)
    provider_responsibilities: List[str] = Field(default_factory=list)
    assumptions: List[str] = Field(default_factory=list)
    payment_terms: List[str] = Field(default_factory=list)
    cancellation_terms: List[str] = Field(default_factory=list)
    warranty: str = Field(default="")
    availability_window: str = Field(default="")
    validity_window: str = Field(default="")


class AgreementDraftPayload(BaseModel):
    client_phone: str = Field(default="")
    contractor_phone: str = Field(default="")
    terms: AgreementTermsPayload = Field(default_factory=AgreementTermsPayload)


class AgreementUpdatePayload(BaseModel):
    agreement_id: str = Field(default="")
    terms: AgreementTermsPayload = Field(default_factory=AgreementTermsPayload)


class NegotiationEventPayload(BaseModel):
    agreement_id: str = Field(default="")
    message: str = Field(default="")
    structured_changes: Dict[str, Any] = Field(default_factory=dict)
    sender: str = Field(default="")


class ChangeOrderPayload(BaseModel):
    agreement_id: str = Field(default="")
    message: str = Field(default="")
    structured_changes: Dict[str, Any] = Field(default_factory=dict)
    sender: str = Field(default="")


def validate_action(action: str, args: Dict[str, Any]) -> Tuple[bool, str]:
    if not action:
        return False, "Missing action"
    if action == "respond":
        return True, ""
    if action in {
        "inspect_customer_context",
        "inspect_business_context",
        "inspect_memory_context",
    }:
        return True, ""
    if action == "create_agreement_draft":
        payload = AgreementDraftPayload(**args)
        if not payload.client_phone:
            return False, "create_agreement_draft requires client_phone"
        if not payload.terms.scope_of_work or not payload.terms.timeline:
            return False, "create_agreement_draft requires scope_of_work and timeline"
        return True, ""
    if action == "send_to_contractor_for_approval":
        if not str(args.get("agreement_id") or "").strip():
            return False, "send_to_contractor_for_approval.agreement_id is required"
        return True, ""
    if action == "contractor_approve":
        if not str(args.get("agreement_id") or "").strip():
            return False, "contractor_approve.agreement_id is required"
        return True, ""
    if action == "update_agreement_terms":
        payload = AgreementUpdatePayload(**args)
        if not payload.agreement_id:
            return False, "update_agreement_terms.agreement_id is required"
        if not payload.terms.scope_of_work or not payload.terms.timeline:
            return False, "update_agreement_terms requires scope_of_work and timeline"
        return True, ""
    if action == "record_negotiation_event":
        payload = NegotiationEventPayload(**args)
        if not payload.agreement_id or not payload.message:
            return False, "record_negotiation_event requires agreement_id and message"
        if payload.sender not in {"client", "contractor", "service_provider", "vendor", "agent"}:
            return False, "record_negotiation_event.sender is invalid"
        return True, ""
    if action == "confirm_agreement":
        if not str(args.get("agreement_id") or "").strip():
            return False, "confirm_agreement.agreement_id is required"
        return True, ""
    if action == "finalize_contract":
        if not str(args.get("agreement_id") or "").strip():
            return False, "finalize_contract.agreement_id is required"
        return True, ""
    if action == "schedule_followup":
        if not str(args.get("agreement_id") or "").strip():
            return False, "schedule_followup.agreement_id is required"
        return True, ""
    if action == "create_change_order":
        payload = ChangeOrderPayload(**args)
        if not payload.agreement_id or not payload.message:
            return False, "create_change_order requires agreement_id and message"
        if payload.sender and payload.sender not in {"client", "contractor", "service_provider", "vendor", "agent"}:
            return False, "create_change_order.sender is invalid"
        return True, ""
    return False, f"Unknown action: {action}"
