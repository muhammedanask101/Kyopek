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


def validate_action(action: str, args: Dict[str, Any]) -> Tuple[bool, str]:
    if not action:
        return False, "Missing action"
    if action == "respond":
        return True, ""
    if action in {
        "inspect_customer_context",
        "inspect_support_context",
        "inspect_business_context",
        "inspect_memory_context",
    }:
        return True, ""
    if action == "create_agreement_draft":
        payload = AgreementDraftPayload(**args)
        if not payload.client_phone or not payload.contractor_phone:
            return False, "create_agreement_draft requires client_phone and contractor_phone"
        if not payload.terms.scope_of_work or not payload.terms.timeline:
            return False, "create_agreement_draft requires scope_of_work and timeline"
        return True, ""
    if action == "send_to_contractor_for_approval":
        if not str(args.get("agreement_id") or "").strip():
            return False, "send_to_contractor_for_approval.agreement_id is required"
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
        if payload.sender not in {"client", "contractor", "agent"}:
            return False, "record_negotiation_event.sender is invalid"
        return True, ""
    if action == "confirm_agreement":
        if not str(args.get("agreement_id") or "").strip():
            return False, "confirm_agreement.agreement_id is required"
        if str(args.get("mode") or "proof").strip() not in {"proof", "contract"}:
            return False, "confirm_agreement.mode is invalid"
        return True, ""
    if action == "generate_contract_link":
        if not str(args.get("agreement_id") or "").strip():
            return False, "generate_contract_link.agreement_id is required"
        return True, ""
    if action == "schedule_followup":
        if not str(args.get("agreement_id") or "").strip():
            return False, "schedule_followup.agreement_id is required"
        return True, ""
    return False, f"Unknown action: {action}"
