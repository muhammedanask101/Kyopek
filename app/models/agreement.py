from __future__ import annotations

from typing import Any, Dict, List, Literal

from pydantic import BaseModel, Field


AgreementStatus = Literal[
    "discovery",
    "draft_created",
    "pending_contractor",
    "contractor_approved",
    "negotiation",
    "agreed",
    "confirmation_pending",
    "signed",
    "expired",
]


class AgreementTerms(BaseModel):
    scope_of_work: str = Field(..., min_length=1)
    price: float = Field(..., ge=0)
    timeline: str = Field(..., min_length=1)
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


class AgreementRecord(BaseModel):
    agreement_id: str
    business_id: str
    client_phone: str
    contractor_phone: str
    status: AgreementStatus
    current_version: int
    created_at: str
    updated_at: str
    negotiation_rounds: int = 0
    last_confirmation: Dict[str, Any] = Field(default_factory=dict)
    metadata: Dict[str, Any] = Field(default_factory=dict)
