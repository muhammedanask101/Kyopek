from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any, Dict, List

from app.db.mongo import get_collection, utc_now
from app.services.intelligence.customer_profile import get_segment_snapshot


def get_business_metrics(business_id: str) -> Dict[str, Any]:
    agreements = list(get_collection("agreements").find({"business_id": business_id}))
    customers = list(get_collection("customer_profiles").find({"business_id": business_id}))
    runs = list(get_collection("automation_runs").find({"business_id": business_id}).sort("created_at", -1).limit(200))
    leads = max(
        len({str(row.get("client_phone") or "") for row in agreements if row.get("client_phone")}),
        get_collection("conversation_state").count_documents({"business_id": business_id, "role": "customer"}),
        1,
    )

    total_agreements = len(agreements)
    total_value = sum(_agreement_value(row) for row in agreements)
    avg_agreement_value = total_value / total_agreements if total_agreements else 0.0
    repeat_customers = _repeat_customer_rate(agreements)
    automation_success_rate = _automation_success_rate(runs)
    value_per_customer = total_value / max(len(customers), 1) if customers else 0.0
    agreement_conversion_rate = sum(1 for row in agreements if row.get("state") in {"agreed", "confirmation_pending", "signed"}) / max(leads, 1)
    negotiated = [row for row in agreements if int(row.get("negotiation_rounds") or 0) > 0]
    negotiation_success_rate = sum(1 for row in negotiated if row.get("state") in {"agreed", "confirmation_pending", "signed"}) / max(len(negotiated), 1)

    performance = {
        "agreement_conversion_rate": round(agreement_conversion_rate, 4),
        "negotiation_success_rate": round(negotiation_success_rate, 4),
        "avg_agreement_value": round(avg_agreement_value, 2),
        "repeat_customer_rate": round(repeat_customers, 4),
        "value_per_customer": round(value_per_customer, 2),
        "automation_success_rate": round(automation_success_rate, 4),
    }
    _store_performance_snapshot(business_id, performance)

    return {
        "total_agreements": total_agreements,
        "total_value": round(total_value, 2),
        "avg_agreement_value": round(avg_agreement_value, 2),
        "total_customers": len(customers),
        "segment_snapshot": get_segment_snapshot(business_id),
        "performance": performance | _performance_metrics(business_id),
    }


def get_scope_distribution(business_id: str, *, time_window_days: int | None = None) -> List[Dict[str, Any]]:
    query: Dict[str, Any] = {"business_id": business_id}
    if time_window_days is not None:
        query["created_at"] = {"$gte": utc_now() - timedelta(days=max(1, int(time_window_days)))}
    agreements = list(get_collection("agreements").find(query))
    versions = {
        str(row.get("agreement_id") or ""): row
        for row in get_collection("agreement_versions").find({"agreement_id": {"$in": [row.get("agreement_id") for row in agreements if row.get("agreement_id")]}}).sort("version_number", -1)
    }
    counts = Counter()
    for agreement in agreements:
        scope = str((versions.get(str(agreement.get("agreement_id") or ""), {}).get("terms") or {}).get("scope_of_work") or "").strip()
        if scope:
            counts[scope[:80]] += 1
    return [{"scope": scope, "count": count} for scope, count in counts.most_common(8)]


def _performance_metrics(business_id: str) -> Dict[str, Any]:
    rows = list(get_collection("performance_metrics").find({"business_id": business_id}).sort("created_at", -1).limit(1000))
    aggregated = Counter()
    latest: Dict[str, float] = {}
    for row in rows:
        metric_name = str(row.get("metric") or "")
        aggregated[metric_name] += float(row.get("amount", 0.0))
        latest.setdefault(metric_name, float(row.get("amount", 0.0)))
    agent_runs = max(float(aggregated.get("agent_runs", 0.0)), 1.0)
    return {
        "agent_runs": int(aggregated.get("agent_runs", 0.0)),
        "goals_completed": int(aggregated.get("goal_completed", 0.0)),
        "agreement_completion_rate": round(float(aggregated.get("agreement_completion", 0.0)) / agent_runs, 4),
        "avg_uncertainty": round(float(aggregated.get("agent_uncertainty", 0.0)) / agent_runs, 4),
        "latest": {
            key: round(value, 4)
            for key, value in latest.items()
            if key in {"agreement_conversion_rate", "negotiation_success_rate", "avg_agreement_value", "repeat_customer_rate", "value_per_customer", "automation_success_rate"}
        },
    }


def _repeat_customer_rate(agreements: List[Dict[str, Any]]) -> float:
    counts = Counter(str(row.get("client_phone") or "") for row in agreements if row.get("client_phone"))
    if not counts:
        return 0.0
    repeat = sum(1 for _, count in counts.items() if count > 1)
    return repeat / max(len(counts), 1)


def _automation_success_rate(runs: List[Dict[str, Any]]) -> float:
    if not runs:
        return 0.0
    successes = sum(1 for row in runs if row.get("converted"))
    return successes / max(len(runs), 1)


def _store_performance_snapshot(business_id: str, metrics: Dict[str, float]) -> None:
    cutoff = utc_now() - timedelta(minutes=15)
    existing = get_collection("performance_metrics").find_one(
        {
            "business_id": business_id,
            "metric": "agreement_conversion_rate",
            "created_at": {"$gte": cutoff},
        }
    )
    if existing:
        return
    now = utc_now()
    for metric, amount in metrics.items():
        get_collection("performance_metrics").insert_one(
            {
                "business_id": business_id,
                "metric": metric,
                "amount": float(amount),
                "dimensions": {"kind": "snapshot"},
                "created_at": now,
            }
        )


def _agreement_value(agreement: Dict[str, Any]) -> float:
    version = get_collection("agreement_versions").find_one({"agreement_id": agreement.get("agreement_id")}, sort=[("version_number", -1)]) or {}
    return float((version.get("terms") or {}).get("price", 0.0))
