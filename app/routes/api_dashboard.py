from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from app.api.contracts import success_response
from app.services.auth import (
    ROLE_BUSINESS_ADMIN,
    ROLE_SUPERADMIN,
    ensure_business_scope,
    get_current_api_user,
    require_feature_access,
    require_roles,
)
from app.services.dashboard import (
    create_business_with_subscription,
    delete_business_with_context,
    get_activity_logs,
    get_admin_overview,
    get_business_analytics,
    get_business_detail_with_context,
    get_business_list_with_context,
    get_business_settings,
    get_global_analytics,
    get_onboarding_state,
    get_usage_summary,
    list_service_provider_activity,
    query_agreements,
    update_business_settings,
    update_business_with_context,
    update_onboarding_state,
)
from app.services.workspace import (
    apply_change_order_decision,
    apply_provider_decision,
    export_workspace_client_brief,
    get_workspace_client_brief,
    get_workspace_conversation,
    get_workspace_summary,
    list_provider_reviews,
    list_workspace_clients,
    send_manual_message,
    set_manual_override,
)


router = APIRouter(prefix="/api", tags=["dashboard-api"])


class BusinessPayload(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = ""
    slug: str = ""
    whatsapp_number: str = ""
    service_provider_phone: str = ""
    vendor_phone: str = ""
    business_type: str = "service"
    description: str = ""
    address: str = ""
    hours: str = ""
    contact_phone: str = ""
    support_details: str = ""
    policies: str = ""
    delivery_info: str = ""
    business_logic: str = ""
    sales_persona: str = ""
    contract_terms_url: str = ""
    default_offers: list[dict] = []
    active: Optional[bool] = None
    plan: str = "basic"
    subscription_status: str = "trialing"
    messaging_rate_limit_per_minute: Optional[int] = None
    automation_cooldown_minutes: Optional[int] = None
    automation_max_messages_per_day: Optional[int] = None


class SettingsPayload(BaseModel):
    model_config = {"extra": "forbid"}
    name: Optional[str] = None
    business_type: Optional[str] = None
    description: Optional[str] = None
    address: Optional[str] = None
    hours: Optional[str] = None
    contact_phone: Optional[str] = None
    service_provider_phone: Optional[str] = None
    vendor_phone: Optional[str] = None
    support_details: Optional[str] = None
    policies: Optional[str] = None
    delivery_info: Optional[str] = None
    business_logic: Optional[str] = None
    sales_persona: Optional[str] = None
    contract_terms_url: Optional[str] = None
    default_offers: Optional[list[dict]] = None
    broadcast_groups: Optional[list[str]] = None
    messaging_rate_limit_per_minute: Optional[int] = None
    automation_cooldown_minutes: Optional[int] = None
    automation_max_messages_per_day: Optional[int] = None


class OnboardingStepPayload(BaseModel):
    model_config = {"extra": "forbid"}
    step: str
    mark_complete: bool = False


class ManualOverridePayload(BaseModel):
    model_config = {"extra": "forbid"}
    active: bool
    note: str = ""


class ManualMessagePayload(BaseModel):
    model_config = {"extra": "forbid"}
    body: str
    keep_override: bool = True


class ProviderDecisionPayload(BaseModel):
    model_config = {"extra": "forbid"}
    decision: str
    message: str = ""
    terms: Optional[dict] = None


@router.get("/admin/overview")
def admin_overview(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    return success_response(get_admin_overview())


@router.get("/admin/businesses")
def admin_businesses(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    return success_response(get_business_list_with_context())


@router.get("/admin/businesses/{business_id}")
def admin_business_detail(business_id: str, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    business = get_business_detail_with_context(business_id)
    if not business:
        raise HTTPException(status_code=404, detail="Business not found.")
    return success_response(business)


@router.post("/admin/businesses")
def admin_create_business(payload: BusinessPayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    try:
        return success_response(create_business_with_subscription(payload.model_dump()))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/admin/businesses/{business_id}")
def admin_update_business(business_id: str, payload: BusinessPayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    try:
        business = update_business_with_context(business_id, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not business:
        raise HTTPException(status_code=404, detail="Business not found.")
    return success_response(business)


@router.delete("/admin/businesses/{business_id}")
def admin_delete_business(business_id: str, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    try:
        business = delete_business_with_context(business_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not business:
        raise HTTPException(status_code=404, detail="Business not found.")
    return success_response({"deleted": True, "business_id": business_id})


@router.get("/admin/agreements")
def admin_agreements(
    business_id: str = Query(default=""),
    state: str = Query(default=""),
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    user: dict = Depends(get_current_api_user),
) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    return success_response(query_agreements(business_id=business_id, state=state, date_from=date_from, date_to=date_to))


@router.get("/admin/analytics")
def admin_global_analytics(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    return success_response(get_global_analytics())


@router.get("/admin/analytics/{business_id}")
def admin_business_analytics(business_id: str, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    return success_response(get_business_analytics(business_id))


@router.get("/admin/vendors")
def admin_vendors(business_id: str = Query(default=""), user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    return success_response(list_service_provider_activity(business_id))


@router.get("/admin/service-providers")
def admin_service_providers(business_id: str = Query(default=""), user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    return success_response(list_service_provider_activity(business_id))


@router.get("/admin/activity")
def admin_activity(
    business_id: str = Query(default=""),
    phone: str = Query(default=""),
    user: dict = Depends(get_current_api_user),
) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    if not business_id:
        raise HTTPException(status_code=400, detail="business_id is required.")
    return success_response(get_activity_logs(business_id, phone=phone))


@router.get("/admin/usage")
def admin_usage(business_id: str = Query(default=""), user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_SUPERADMIN)
    return success_response(get_usage_summary(business_id))


@router.get("/business/me")
def business_me(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    business = get_business_detail_with_context(business_id)
    if not business:
        raise HTTPException(status_code=404, detail="Business not found.")
    return success_response(business)


@router.get("/business/agreements")
def business_agreements(
    state: str = Query(default=""),
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    user: dict = Depends(get_current_api_user),
) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    return success_response(query_agreements(business_id=business_id, state=state, date_from=date_from, date_to=date_to))


@router.get("/business/performance")
def business_performance(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    require_feature_access(user, "performance")
    return success_response(get_business_analytics(business_id))


@router.get("/business/settings")
def business_settings(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    return success_response(get_business_settings(business_id))


@router.get("/business/workspace/summary")
def business_workspace_summary(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    return success_response(get_workspace_summary(business_id))


@router.get("/business/clients")
def business_clients(
    search: str = Query(default=""),
    user: dict = Depends(get_current_api_user),
) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    return success_response(list_workspace_clients(business_id, search=search))


@router.get("/business/clients/{phone}")
def business_client_conversation(phone: str, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    try:
        payload = get_workspace_conversation(business_id, phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(payload)


@router.get("/business/clients/{phone}/brief")
def business_client_brief(phone: str, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    try:
        payload = get_workspace_client_brief(business_id, phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(payload)


@router.get("/business/clients/{phone}/brief/download")
def business_client_brief_download(phone: str, user: dict = Depends(get_current_api_user)) -> Response:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    try:
        payload = export_workspace_client_brief(business_id, phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response = Response(content=str(payload.get("content") or ""), media_type="text/markdown", status_code=200)
    response.headers["Content-Disposition"] = f'attachment; filename="{str(payload.get("filename") or "provider-brief.md")}"'
    return response


@router.post("/business/clients/{phone}/override")
def business_client_override(phone: str, payload: ManualOverridePayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    try:
        result = set_manual_override(business_id, phone, active=payload.active, actor_email=str(user.get("email") or ""), note=payload.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.post("/business/clients/{phone}/messages")
def business_client_send_message(phone: str, payload: ManualMessagePayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    try:
        result = send_manual_message(business_id, phone, body=payload.body, actor_email=str(user.get("email") or ""), keep_override=payload.keep_override)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.get("/business/provider-reviews")
def business_provider_reviews(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    return success_response(list_provider_reviews(business_id))


@router.post("/business/agreements/{agreement_id}/provider-decision")
def business_provider_decision(agreement_id: str, payload: ProviderDecisionPayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    try:
        result = apply_provider_decision(
            business_id,
            agreement_id,
            decision=payload.decision,
            actor_email=str(user.get("email") or ""),
            message=payload.message,
            terms=payload.terms,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.post("/business/change-orders/{change_order_id}/decision")
def business_change_order_decision(change_order_id: str, payload: ProviderDecisionPayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    try:
        result = apply_change_order_decision(
            business_id,
            change_order_id,
            decision=payload.decision,
            actor_email=str(user.get("email") or ""),
            message=payload.message,
            terms=payload.terms,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(result)


@router.put("/business/settings")
def business_update_settings(payload: SettingsPayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    try:
        updated = update_business_settings(business_id, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Business not found.")
    return success_response(updated)


@router.get("/business/vendors")
def business_vendors(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    require_feature_access(user, "contractors")
    business_id = ensure_business_scope(user, user.get("business_id"))
    return success_response(list_service_provider_activity(business_id))


@router.get("/business/service-providers")
def business_service_providers(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    require_feature_access(user, "contractors")
    business_id = ensure_business_scope(user, user.get("business_id"))
    return success_response(list_service_provider_activity(business_id))


@router.get("/onboarding/status")
def onboarding_status(user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    return success_response(get_onboarding_state(business_id))


@router.post("/onboarding/step")
def onboarding_step(payload: OnboardingStepPayload, user: dict = Depends(get_current_api_user)) -> dict:
    require_roles(user, ROLE_BUSINESS_ADMIN, ROLE_SUPERADMIN)
    business_id = ensure_business_scope(user, user.get("business_id"))
    return success_response(update_onboarding_state(business_id, step=payload.step, mark_complete=payload.mark_complete))
