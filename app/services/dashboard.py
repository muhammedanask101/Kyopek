from __future__ import annotations

from collections import Counter
from typing import Any, Optional

from app.db.mongo import get_collection, parse_datetime, to_iso, utc_now
from app.services.agent.observability import get_recent_traces
from app.services.auth import get_subscription_for_business
from app.services.intelligence.analytics import get_business_metrics
from app.services.intelligence.insights import generate_insights
from app.services.vendor import create_business, get_business_by_id, list_businesses, update_business


def get_admin_overview() -> dict[str, Any]:
    businesses = list_businesses()
    agreements = list(get_collection("agreements").find({}))
    state_counts = Counter(str(row.get("state") or "unknown") for row in agreements)
    return {
        "businesses": len(businesses),
        "active_businesses": sum(1 for business in businesses if business.get("active", True)),
        "agreements": len(agreements),
        "signed_agreements": sum(1 for row in agreements if row.get("state") == "signed"),
        "service_providers": len({str(row.get("contractor_phone") or "") for row in agreements if row.get("contractor_phone")}),
        "agreement_status_breakdown": dict(state_counts),
        "recent_activity_count": get_collection("interaction_events").count_documents({}),
    }


def delete_business_with_context(business_id: str) -> Optional[dict[str, Any]]:
    business = get_business_by_id(business_id)
    if not business:
        return None
    active_count = get_collection("businesses").count_documents({"active": True})
    if business.get("active", True) and active_count <= 1:
        raise ValueError("At least one active business must remain.")
    updated = update_business(business_id, active=False)
    return get_business_detail_with_context(business_id) if updated else None


def get_business_list_with_context() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for business in list_businesses():
        business_id = business["business_id"]
        results.append(
            {
                **business,
                "summary": summarize_business(business_id),
                "subscription": get_subscription_for_business(business_id),
                "onboarding": get_onboarding_state(business_id),
            }
        )
    return results


def get_business_detail_with_context(business_id: str) -> Optional[dict[str, Any]]:
    business = get_business_by_id(business_id)
    if not business:
        return None
    return {
        **business,
        "summary": summarize_business(business_id),
        "subscription": get_subscription_for_business(business_id),
        "onboarding": get_onboarding_state(business_id),
        "recent_agreements": query_agreements(business_id=business_id, limit=20),
    }


def query_agreements(
    *,
    business_id: str = "",
    state: str = "",
    date_from: str = "",
    date_to: str = "",
    limit: int = 200,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {}
    if business_id:
        query["business_id"] = business_id
    if state:
        query["state"] = state
    date_query: dict[str, Any] = {}
    parsed_from = parse_datetime(date_from) if date_from else None
    parsed_to = parse_datetime(date_to) if date_to else None
    if parsed_from:
        date_query["$gte"] = parsed_from
    if parsed_to:
        date_query["$lte"] = parsed_to
    if date_query:
        query["created_at"] = date_query
    rows = get_collection("agreements").find(query).sort("created_at", -1).limit(min(max(int(limit or 200), 1), 500))
    return [
        {
            "business_id": row.get("business_id"),
            "agreement_id": row.get("agreement_id"),
            "client_phone": row.get("client_phone"),
            "service_provider_phone": row.get("provider_phone") or row.get("contractor_phone"),
            "contractor_phone": row.get("contractor_phone"),
            "state": row.get("state"),
            "current_version": int(row.get("current_version", 0)),
            "negotiation_rounds": int(row.get("negotiation_rounds", 0)),
            "contract_ready": bool(((row.get("contract_context") or {}).get("readiness") or {}).get("ready")),
            "contract_pending_items": list((((row.get("contract_context") or {}).get("readiness") or {}).get("pending_items") or [])),
            "contract_summary": str((row.get("contract_context") or {}).get("summary") or ""),
            "progression_risk": dict((row.get("contract_context") or {}).get("progression_risk") or {}),
            "evidence_summary": dict(row.get("evidence_summary") or {}),
            "contract_link": str((row.get("signing") or {}).get("contract_link") or ""),
            "signed_at": to_iso(parse_datetime((row.get("signing") or {}).get("signed_at"))),
            "created_at": to_iso(parse_datetime(row.get("created_at"))),
            "updated_at": to_iso(parse_datetime(row.get("updated_at"))),
        }
        for row in rows
    ]


def get_business_analytics(business_id: str) -> dict[str, Any]:
    metrics = get_business_metrics(business_id)
    agreements = query_agreements(business_id=business_id, limit=500)
    return {
        "metrics": metrics,
        "agreement_trends": _agreement_trends(agreements),
        "insights": generate_insights(business_id),
    }


def get_global_analytics() -> dict[str, Any]:
    agreement_rows = query_agreements(limit=500)
    volume_by_business = Counter(str(row.get("business_id") or "") for row in agreement_rows if row.get("business_id"))
    return {
        "overview": get_admin_overview(),
        "agreement_volume_by_business": [{"business_id": business_id, "agreements": count} for business_id, count in volume_by_business.most_common()],
        "agreement_trends": _agreement_trends(agreement_rows),
    }


def get_usage_summary(business_id: str = "") -> dict[str, Any]:
    query = {"business_id": business_id} if business_id else {}
    history_query = {"business_id": business_id} if business_id else {}
    return {
        "messages": get_collection("chat_history").count_documents(history_query),
        "agreements": get_collection("agreements").count_documents(query),
        "customers": len(get_collection("agreements").distinct("client_phone", query)),
        "service_providers": len(get_collection("agreements").distinct("contractor_phone", query)),
    }


def list_service_provider_activity(business_id: str = "") -> list[dict[str, Any]]:
    businesses = [get_business_by_id(business_id)] if business_id else list_businesses()
    results = []
    for business in businesses:
        if not business:
            continue
        current_business_id = business["business_id"]
        results.append(
            {
                "business_id": current_business_id,
                "business_name": business.get("name"),
                "service_provider_phone": business.get("service_provider_phone") or business.get("vendor_phone"),
                "vendor_phone": business.get("vendor_phone"),
                "whatsapp_number": business.get("whatsapp_number"),
                "activity": {
                    "agreements_total": get_collection("agreements").count_documents({"business_id": current_business_id}),
                    "awaiting_contractor": get_collection("agreements").count_documents({"business_id": current_business_id, "state": "pending_contractor"}),
                    "confirmation_pending": get_collection("agreements").count_documents({"business_id": current_business_id, "state": "confirmation_pending"}),
                    "queued_notifications": get_collection("vendor_notification_queue").count_documents({"business_id": current_business_id, "status": "pending"}),
                    "last_agreement_at": _latest_timestamp("agreements", {"business_id": current_business_id}),
                    "last_trace_at": _latest_timestamp("agent_traces", {"business_id": current_business_id, "phone": business.get("service_provider_phone") or business.get("vendor_phone")}),
                },
            }
        )
    return results


def list_vendor_activity(business_id: str = "") -> list[dict[str, Any]]:
    return list_service_provider_activity(business_id)


def get_activity_logs(business_id: str, phone: str = "") -> dict[str, Any]:
    traces = get_recent_traces(business_id, phone=phone, limit=40)
    event_query: dict[str, Any] = {"business_id": business_id}
    if phone:
        event_query["phone"] = phone
    events = list(get_collection("interaction_events").find(event_query).sort("created_at", -1).limit(50))
    automation = list(get_collection("automation_log").find(event_query).sort("created_at", -1).limit(50))
    return {
        "agent_traces": [
            {
                "phone": row.get("phone"),
                "role": row.get("role"),
                "message": row.get("message"),
                "analysis": row.get("analysis", {}),
                "strategy": row.get("strategy", {}),
                "metrics": row.get("metrics", {}),
                "created_at": to_iso(parse_datetime(row.get("created_at"))),
            }
            for row in traces
        ],
        "events": [
            {
                "kind": row.get("kind"),
                "phone": row.get("phone"),
                "payload": row.get("payload", {}),
                "created_at": to_iso(parse_datetime(row.get("created_at"))),
            }
            for row in events
        ],
        "automation_runs": [
            {
                "phone": row.get("phone"),
                "status": row.get("status"),
                "action": row.get("action"),
                "created_at": to_iso(parse_datetime(row.get("created_at"))),
            }
            for row in automation
        ],
    }


def upsert_subscription(business_id: str, *, plan: str, status: str, current_period_end: str = "") -> dict[str, Any]:
    normalized_plan = plan.strip().lower()
    if normalized_plan not in {"basic", "pro", "enterprise"}:
        raise ValueError("Unsupported subscription plan.")
    normalized_status = status.strip().lower() or "active"
    expires_at = parse_datetime(current_period_end) if current_period_end else utc_now()
    get_collection("subscriptions").update_one(
        {"business_id": business_id},
        {
            "$set": {
                "business_id": business_id,
                "plan": normalized_plan,
                "status": normalized_status,
                "current_period_end": expires_at,
                "updated_at": utc_now(),
            },
            "$setOnInsert": {"created_at": utc_now()},
        },
        upsert=True,
    )
    return get_subscription_for_business(business_id)


def get_onboarding_state(business_id: str) -> dict[str, Any]:
    document = get_collection("onboarding_states").find_one({"business_id": business_id})
    if document:
        return {
            "business_id": business_id,
            "step": document.get("step", "signup"),
            "completed_steps": document.get("completed_steps", []),
            "is_complete": bool(document.get("is_complete", False)),
            "updated_at": to_iso(parse_datetime(document.get("updated_at"))),
        }
    return {"business_id": business_id, "step": "signup", "completed_steps": [], "is_complete": False, "updated_at": None}


def update_onboarding_state(business_id: str, *, step: str, mark_complete: bool = False) -> dict[str, Any]:
    get_collection("onboarding_states").update_one(
        {"business_id": business_id},
        {
            "$set": {"business_id": business_id, "step": step, "is_complete": mark_complete, "updated_at": utc_now()},
            "$addToSet": {"completed_steps": step},
            "$setOnInsert": {"created_at": utc_now()},
        },
        upsert=True,
    )
    return get_onboarding_state(business_id)


def create_business_with_subscription(payload: dict[str, Any]) -> dict[str, Any]:
    service_provider_phone = str(payload.get("service_provider_phone") or payload.get("vendor_phone") or "").strip()
    business = create_business(
        name=str(payload.get("name") or "").strip(),
        slug=str(payload.get("slug") or "").strip() or None,
        whatsapp_number=str(payload.get("whatsapp_number") or "").strip(),
        vendor_phone=service_provider_phone,
        business_type=str(payload.get("business_type") or "service").strip(),
        description=str(payload.get("description") or "").strip(),
        address=str(payload.get("address") or "").strip(),
        hours=str(payload.get("hours") or "").strip(),
        contact_phone=str(payload.get("contact_phone") or "").strip(),
        support_details=str(payload.get("support_details") or "").strip(),
        policies=str(payload.get("policies") or "").strip(),
        delivery_info=str(payload.get("delivery_info") or "").strip(),
        business_logic=str(payload.get("business_logic") or "").strip(),
        sales_persona=str(payload.get("sales_persona") or "").strip(),
        contract_terms_url=str(payload.get("contract_terms_url") or "").strip(),
        default_offers=list(payload.get("default_offers") or []),
        messaging_rate_limit_per_minute=int(payload.get("messaging_rate_limit_per_minute") or 30),
        automation_cooldown_minutes=int(payload.get("automation_cooldown_minutes") or 180),
        automation_max_messages_per_day=int(payload.get("automation_max_messages_per_day") or 2),
    )
    upsert_subscription(
        business["business_id"],
        plan=str(payload.get("plan") or "basic"),
        status=str(payload.get("subscription_status") or "trialing"),
        current_period_end=str(payload.get("current_period_end") or ""),
    )
    update_onboarding_state(business["business_id"], step="business_info")
    return get_business_detail_with_context(business["business_id"]) or business


def update_business_with_context(business_id: str, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
    service_provider_phone = payload.get("service_provider_phone")
    if service_provider_phone is None:
        service_provider_phone = payload.get("vendor_phone")
    updated = update_business(
        business_id,
        name=payload.get("name"),
        slug=payload.get("slug"),
        whatsapp_number=payload.get("whatsapp_number"),
        vendor_phone=service_provider_phone,
        business_type=payload.get("business_type"),
        description=payload.get("description"),
        address=payload.get("address"),
        hours=payload.get("hours"),
        contact_phone=payload.get("contact_phone"),
        support_details=payload.get("support_details"),
        policies=payload.get("policies"),
        delivery_info=payload.get("delivery_info"),
        business_logic=payload.get("business_logic"),
        sales_persona=payload.get("sales_persona"),
        contract_terms_url=payload.get("contract_terms_url"),
        default_offers=payload.get("default_offers"),
        messaging_rate_limit_per_minute=payload.get("messaging_rate_limit_per_minute"),
        automation_cooldown_minutes=payload.get("automation_cooldown_minutes"),
        automation_max_messages_per_day=payload.get("automation_max_messages_per_day"),
        active=payload.get("active"),
    )
    if not updated:
        return None
    if payload.get("whatsapp_number"):
        update_onboarding_state(business_id, step="whatsapp_number")
    return get_business_detail_with_context(business_id)


def get_business_settings(business_id: str) -> dict[str, Any]:
    business = get_business_by_id(business_id)
    if not business:
        return {}
    return {
        "business_id": business.get("business_id"),
        "name": business.get("name"),
        "business_type": business.get("business_type"),
        "description": business.get("description"),
        "address": business.get("address"),
        "hours": business.get("hours"),
        "contact_phone": business.get("contact_phone"),
        "service_provider_phone": business.get("service_provider_phone") or business.get("vendor_phone"),
        "vendor_phone": business.get("vendor_phone"),
        "whatsapp_number": business.get("whatsapp_number"),
        "support_details": business.get("support_details"),
        "policies": business.get("policies"),
        "delivery_info": business.get("delivery_info"),
        "business_logic": business.get("business_logic"),
        "sales_persona": business.get("sales_persona"),
        "contract_terms_url": business.get("contract_terms_url"),
        "default_offers": business.get("default_offers", []),
        "broadcast_groups": business.get("broadcast_groups", []),
        "messaging_rate_limit_per_minute": business.get("messaging_rate_limit_per_minute"),
        "automation_cooldown_minutes": business.get("automation_cooldown_minutes"),
        "automation_max_messages_per_day": business.get("automation_max_messages_per_day"),
    }


def update_business_settings(business_id: str, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
    service_provider_phone = payload.get("service_provider_phone")
    if service_provider_phone is None:
        service_provider_phone = payload.get("vendor_phone")
    updated = update_business(
        business_id,
        name=payload.get("name"),
        business_type=payload.get("business_type"),
        description=payload.get("description"),
        address=payload.get("address"),
        hours=payload.get("hours"),
        contact_phone=payload.get("contact_phone"),
        vendor_phone=service_provider_phone,
        support_details=payload.get("support_details"),
        policies=payload.get("policies"),
        delivery_info=payload.get("delivery_info"),
        business_logic=payload.get("business_logic"),
        sales_persona=payload.get("sales_persona"),
        contract_terms_url=payload.get("contract_terms_url"),
        default_offers=payload.get("default_offers"),
        messaging_rate_limit_per_minute=payload.get("messaging_rate_limit_per_minute"),
        automation_cooldown_minutes=payload.get("automation_cooldown_minutes"),
        automation_max_messages_per_day=payload.get("automation_max_messages_per_day"),
    )
    return updated or None


def summarize_business(business_id: str) -> dict[str, Any]:
    agreements = list(get_collection("agreements").find({"business_id": business_id}).sort("updated_at", -1).limit(200))
    state_breakdown = Counter(str(row.get("state") or "unknown") for row in agreements)
    return {
        "business": get_business_by_id(business_id),
        "agreement_count": len(agreements),
        "active_agreements": sum(1 for row in agreements if row.get("state") not in {"signed", "expired"}),
        "signed_agreements": sum(1 for row in agreements if row.get("state") == "signed"),
        "workflow_health": {
            "state_breakdown": dict(state_breakdown),
            "stalled": state_breakdown.get("pending_contractor", 0) + state_breakdown.get("negotiation", 0),
        },
        "metrics": get_business_metrics(business_id),
    }


def _latest_timestamp(collection_name: str, query: dict[str, Any]) -> Optional[str]:
    row = get_collection(collection_name).find_one(query, sort=[("created_at", -1)])
    return to_iso(parse_datetime(row.get("created_at"))) if row else None


def _agreement_trends(agreements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets = Counter()
    signed = Counter()
    for row in agreements:
        created = parse_datetime(row.get("created_at"))
        if not created:
            continue
        key = created.strftime("%Y-%m-%d")
        buckets[key] += 1
        if row.get("state") == "signed":
            signed[key] += 1
    return [{"date": date_key, "agreements": buckets[date_key], "signed": signed[date_key]} for date_key in sorted(buckets.keys())]
