from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.contracts import success_response
from app.services.auth import ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN, get_current_api_user, require_roles
from app.services.v2_projects import (
    add_project_asset,
    add_project_message,
    client_sign_contract_offer,
    contractor_decision,
    create_contract_offer,
    create_project,
    generate_project_outputs,
    get_public_contract_offer,
    get_public_project_workspace,
    get_reviewer_project_detail,
    list_contractors,
    list_reviewer_projects,
    record_client_move_forward,
    reviewer_decision,
    reviewer_force_contractor_decision,
    submit_project_for_review,
)


router = APIRouter(prefix="/api/v2", tags=["v2-platform"])


class CreateProjectPayload(BaseModel):
    model_config = {"extra": "forbid"}
    title: str = ""
    category: str = "interiors"
    property_type: str = ""
    location: str = "India"
    budget_inr: str = ""
    timeline: str = ""
    style_notes: str = ""
    spaces: list[str] = []
    room_count: str = ""
    area_sqft: str = ""
    description: str = ""


class ProjectMessagePayload(BaseModel):
    model_config = {"extra": "forbid"}
    token: str
    content: str
    author: str = "client"


class ProjectAssetPayload(BaseModel):
    model_config = {"extra": "forbid"}
    token: str
    kind: str = "reference"
    title: str = ""
    url: str = ""
    notes: str = ""


class ProjectTokenPayload(BaseModel):
    model_config = {"extra": "forbid"}
    token: str


class GeneratePayload(BaseModel):
    model_config = {"extra": "forbid"}
    token: str
    mode: str = "design"


class ClientApprovalPayload(BaseModel):
    model_config = {"extra": "forbid"}
    token: str
    approved: bool = True
    signer_name: str = ""


class ReviewerDecisionPayload(BaseModel):
    model_config = {"extra": "forbid"}
    decision: str
    notes: str = ""


class ContractOfferPayload(BaseModel):
    model_config = {"extra": "forbid"}
    contractor_id: str


class ClientSignOfferPayload(BaseModel):
    model_config = {"extra": "forbid"}
    project_token: str
    signer_name: str


class ContractorDecisionPayload(BaseModel):
    model_config = {"extra": "forbid"}
    contractor_token: str
    decision: str
    contractor_name: str = ""
    notes: str = ""


class ReviewerContractorDecisionPayload(BaseModel):
    model_config = {"extra": "forbid"}
    decision: str
    notes: str = ""


@router.post("/projects")
def public_create_project(payload: CreateProjectPayload) -> dict:
    return success_response(create_project(payload.model_dump()))


@router.get("/projects/{project_id}")
def public_project_detail(project_id: str, token: str = Query(default="")) -> dict:
    try:
        return success_response(get_public_project_workspace(project_id, token))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/messages")
def public_project_message(project_id: str, payload: ProjectMessagePayload) -> dict:
    try:
        result = add_project_message(project_id, payload.token, payload.content, author=payload.author)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.post("/projects/{project_id}/assets")
def public_project_asset(project_id: str, payload: ProjectAssetPayload) -> dict:
    try:
        result = add_project_asset(project_id, payload.token, payload.model_dump(exclude={"token"}))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.post("/projects/{project_id}/generate")
def public_project_generate(project_id: str, payload: GeneratePayload) -> dict:
    try:
        result = generate_project_outputs(project_id, payload.token, mode=payload.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.post("/projects/{project_id}/review/submit")
def public_project_submit_for_review(project_id: str, payload: ProjectTokenPayload) -> dict:
    try:
        result = submit_project_for_review(project_id, payload.token)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.post("/projects/{project_id}/client-approval")
def public_client_approval(project_id: str, payload: ClientApprovalPayload) -> dict:
    try:
        result = record_client_move_forward(project_id, payload.token, approved=payload.approved, signer_name=payload.signer_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.get("/contractors")
def public_contractors(category: str = Query(default="")) -> dict:
    return success_response(list_contractors(category=category))


@router.post("/contract-offers/{offer_id}/client-sign")
def public_client_sign_offer(offer_id: str, payload: ClientSignOfferPayload) -> dict:
    try:
        result = client_sign_contract_offer(offer_id, project_access_token=payload.project_token, signer_name=payload.signer_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.get("/contract-offers/{offer_id}")
def public_contract_offer_detail(offer_id: str, token: str = Query(default="")) -> dict:
    try:
        result = get_public_contract_offer(offer_id, contractor_token=token)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.post("/contract-offers/{offer_id}/contractor-decision")
def public_contractor_decision(offer_id: str, payload: ContractorDecisionPayload) -> dict:
    try:
        result = contractor_decision(
            offer_id,
            contractor_token=payload.contractor_token,
            decision=payload.decision,
            contractor_name=payload.contractor_name,
            notes=payload.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.get("/reviewer/projects")
def reviewer_projects(
    reviewer_status: str = Query(default=""),
    user: dict = Depends(get_current_api_user),
) -> dict:
    require_roles(user, ROLE_SUPERADMIN, ROLE_BUSINESS_ADMIN)
    return success_response(list_reviewer_projects(reviewer_status=reviewer_status))


@router.get("/reviewer/projects/{project_id}")
def reviewer_project_detail(project_id: str, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN, ROLE_BUSINESS_ADMIN)
    try:
        result = get_reviewer_project_detail(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(result)


@router.post("/reviewer/projects/{project_id}/decision")
def reviewer_project_decision(project_id: str, payload: ReviewerDecisionPayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN, ROLE_BUSINESS_ADMIN)
    try:
        result = reviewer_decision(project_id, decision=payload.decision, reviewer_email=str(user.get("email") or ""), notes=payload.notes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.post("/reviewer/projects/{project_id}/contract-offers")
def reviewer_create_offer(project_id: str, payload: ContractOfferPayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN, ROLE_BUSINESS_ADMIN)
    try:
        result = create_contract_offer(project_id, contractor_id=payload.contractor_id, actor_email=str(user.get("email") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.post("/reviewer/contract-offers/{offer_id}/decision")
def reviewer_contract_offer_decision(offer_id: str, payload: ReviewerContractorDecisionPayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN, ROLE_BUSINESS_ADMIN)
    try:
        result = reviewer_force_contractor_decision(offer_id, decision=payload.decision, actor_email=str(user.get("email") or ""), notes=payload.notes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)
