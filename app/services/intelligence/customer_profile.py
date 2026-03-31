from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List

from app.db.mongo import get_collection, utc_now
from app.services.agent.ranking import recency_decay


def get_customer_profile(phone: str, business_id: str) -> Dict[str, Any]:
    profile = get_collection("customer_profiles").find_one({"phone": phone, "business_id": business_id})
    if profile:
        return profile
    return _empty_profile(phone, business_id)


def update_customer_profile(phone: str, business_id: str, agreement: Dict[str, Any]) -> None:
    historical = list(get_collection("agreements").find({"business_id": business_id, "client_phone": phone}).sort("created_at", -1).limit(60))
    preview_agreements = historical + [_preview_agreement(agreement)]
    profile = _build_profile(phone, business_id, preview_agreements)
    get_collection("customer_profiles").update_one({"phone": phone, "business_id": business_id}, {"$set": profile}, upsert=True)


def refresh_customer_profile(phone: str, business_id: str) -> Dict[str, Any]:
    agreements = list(get_collection("agreements").find({"business_id": business_id, "client_phone": phone}).sort("created_at", -1).limit(80))
    profile = _build_profile(phone, business_id, agreements)
    get_collection("customer_profiles").update_one({"phone": phone, "business_id": business_id}, {"$set": profile}, upsert=True)
    return profile


def update_last_active(phone: str, business_id: str) -> None:
    get_collection("customer_profiles").update_one(
        {"phone": phone, "business_id": business_id},
        {"$set": {"last_active_at": utc_now(), "updated_at": utc_now()}},
        upsert=True,
    )


def get_segment_snapshot(business_id: str) -> Dict[str, Any]:
    rows = list(get_collection("customer_profiles").find({"business_id": business_id}))
    segment_counts = Counter(row.get("segment", "unknown") for row in rows)
    top_value = sorted(rows, key=lambda row: float(row.get("total_value", 0.0)), reverse=True)[:10]
    return {
        "segment_counts": dict(segment_counts),
        "top_customers": [{"phone": row.get("phone"), "segment": row.get("segment"), "total_value": float(row.get("total_value", 0.0))} for row in top_value],
    }


def _build_profile(phone: str, business_id: str, agreements: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    agreement_list = list(agreements)
    versions = _latest_versions(agreement_list)
    total_agreements = len(agreement_list)
    total_value = sum(_agreement_value(row, versions) for row in agreement_list)
    avg_agreement_value = total_value / total_agreements if total_agreements else 0.0
    common_scopes = _common_scopes(agreement_list, versions)
    condition_affinity = _condition_affinity(agreement_list, versions)
    rfm = _rfm(agreement_list, total_value)
    segment = _segment_from_rfm(rfm)
    cohorts = _cohorts(agreement_list)
    recent_intents = _recent_intents(phone, business_id)
    last_agreement_at = agreement_list[0].get("created_at") if agreement_list else None
    return {
        "phone": phone,
        "business_id": business_id,
        "total_agreements": total_agreements,
        "total_value": round(total_value, 2),
        "avg_agreement_value": round(avg_agreement_value, 2),
        "common_scopes": common_scopes,
        "condition_affinity": condition_affinity,
        "rfm": rfm,
        "segment": segment,
        "cohorts": cohorts,
        "recent_intents": recent_intents,
        "last_agreement_at": last_agreement_at or None,
        "last_active_at": utc_now(),
        "updated_at": utc_now(),
    }


def _empty_profile(phone: str, business_id: str) -> Dict[str, Any]:
    return {
        "phone": phone,
        "business_id": business_id,
        "total_agreements": 0,
        "total_value": 0.0,
        "avg_agreement_value": 0.0,
        "common_scopes": [],
        "condition_affinity": {},
        "rfm": {"recency": 0.0, "frequency": 0.0, "monetary": 0.0},
        "segment": "new",
        "cohorts": {"lifecycle": "new"},
        "recent_intents": [],
        "last_agreement_at": None,
        "last_active_at": utc_now(),
        "updated_at": utc_now(),
    }


def _common_scopes(agreements: List[Dict[str, Any]], versions: Dict[str, Dict[str, Any]]) -> List[str]:
    counts = Counter()
    for agreement in agreements:
        scope = str((versions.get(str(agreement.get("agreement_id") or ""), {}).get("terms") or {}).get("scope_of_work") or "").strip()
        if scope:
            counts[scope[:80]] += 1
    return [scope for scope, _ in counts.most_common(6)]


def _condition_affinity(agreements: List[Dict[str, Any]], versions: Dict[str, Dict[str, Any]]) -> Dict[str, float]:
    counts = Counter()
    total = 0
    for agreement in agreements:
        conditions = list((versions.get(str(agreement.get("agreement_id") or ""), {}).get("terms") or {}).get("conditions") or [])
        for condition in conditions:
            normalized = str(condition or "").strip()
            if not normalized:
                continue
            counts[normalized[:80]] += 1
            total += 1
    if total == 0:
        return {}
    return {condition: round(count / total, 4) for condition, count in counts.items()}


def _rfm(agreements: List[Dict[str, Any]], total_value: float) -> Dict[str, float]:
    if not agreements:
        return {"recency": 0.0, "frequency": 0.0, "monetary": 0.0}
    recency = recency_decay(agreements[0].get("created_at"), half_life_days=21.0)
    frequency = min(1.0, len(agreements) / 10.0)
    monetary = min(1.0, total_value / 50000.0)
    return {"recency": round(recency, 4), "frequency": round(frequency, 4), "monetary": round(monetary, 4)}


def _segment_from_rfm(rfm: Dict[str, float]) -> str:
    score = rfm["recency"] * 0.4 + rfm["frequency"] * 0.3 + rfm["monetary"] * 0.3
    if score >= 0.72:
        return "vip"
    if score >= 0.46:
        return "repeat"
    if score >= 0.2:
        return "at_risk"
    return "new"


def _cohorts(agreements: List[Dict[str, Any]]) -> Dict[str, str]:
    if not agreements:
        return {"lifecycle": "new"}
    created = agreements[-1].get("created_at")
    first_agreement = _safe_datetime(created)
    if not first_agreement:
        return {"lifecycle": "active"}
    now = datetime.now(timezone.utc)
    age_days = (now - first_agreement).days
    if age_days <= 30:
        lifecycle = "onboarding"
    elif age_days <= 120:
        lifecycle = "growing"
    else:
        lifecycle = "mature"
    return {"lifecycle": lifecycle}


def _recent_intents(phone: str, business_id: str) -> List[str]:
    events = list(get_collection("interaction_events").find({"business_id": business_id, "phone": phone, "kind": "agent_reply"}).sort("created_at", -1).limit(8))
    intents = [str(event.get("payload", {}).get("intent") or "") for event in events]
    return [intent for intent in intents if intent]


def _preview_agreement(agreement: Dict[str, Any]) -> Dict[str, Any]:
    preview = dict(agreement)
    preview.setdefault("created_at", utc_now())
    return preview


def _latest_versions(agreements: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    agreement_ids = [str(row.get("agreement_id") or "") for row in agreements if row.get("agreement_id")]
    if not agreement_ids:
        return {}
    versions = get_collection("agreement_versions").find({"agreement_id": {"$in": agreement_ids}}).sort("version_number", -1)
    latest: Dict[str, Dict[str, Any]] = {}
    for version in versions:
        agreement_id = str(version.get("agreement_id") or "")
        latest.setdefault(agreement_id, version)
    return latest


def _agreement_value(agreement: Dict[str, Any], versions: Dict[str, Dict[str, Any]]) -> float:
    version = versions.get(str(agreement.get("agreement_id") or ""), {})
    return float((version.get("terms") or {}).get("price", 0.0))


def _safe_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None
