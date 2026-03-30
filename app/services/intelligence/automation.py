from __future__ import annotations

import asyncio
import hashlib
from datetime import timedelta
from typing import Any, Dict

from app.db.mongo import get_collection, utc_now
from app.services.agent.learning import record_event
from app.services.agent.metrics import record_metric
from app.services.llm import call_llm
from app.services.vendor import get_business_profile, list_businesses, retry_failed_notifications, send_whatsapp_message_async


AUTOMATION_ACTIONS = {
    "agreement_followup": "follow-up message",
    "customer_inactive": "follow-up message",
}


class AutomationScheduler:
    def __init__(self, *, interval_seconds: int = 120) -> None:
        self.interval_seconds = max(15, int(interval_seconds))
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._stopping = asyncio.Event()

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stopping.clear()
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stopping.set()
        if self._task:
            await self._task

    async def run_once(self) -> None:
        async with self._lock:
            await asyncio.to_thread(detect_automation_events)
            await asyncio.to_thread(process_automation_events)
            await asyncio.to_thread(process_automation_feedback)
            await asyncio.to_thread(process_notification_retries)

    async def _run_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                await self.run_once()
            except Exception as exc:
                print("[automation] cycle_failed", repr(exc))
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=self.interval_seconds)
            except asyncio.TimeoutError:
                continue


def detect_automation_events() -> None:
    for business in list_businesses():
        business_id = str((business or {}).get("business_id") or "")
        if not business_id:
            continue
        _detect_customer_inactive(business_id)
        _detect_pending_agreement_followups(business_id)


def process_automation_events() -> None:
    now = utc_now()
    rows = list(get_collection("automation_events").find({"status": "pending", "scheduled_at": {"$lte": now}}).sort("score", -1).limit(50))
    for row in rows:
        business_id = str(row.get("business_id") or "")
        phone = str(row.get("phone") or "")
        trigger = str(row.get("trigger") or "")
        if not business_id or not phone:
            continue
        if _automation_blocked(business_id, phone):
            get_collection("automation_events").update_one({"_id": row["_id"]}, {"$set": {"status": "suppressed", "updated_at": utc_now()}})
            continue
        message = _generate_automation_message(row)
        if not message:
            get_collection("automation_events").update_one({"_id": row["_id"]}, {"$set": {"status": "failed", "updated_at": utc_now(), "last_error": "generation_failed"}})
            continue
        profile = get_business_profile(business_id)
        result = asyncio.run(
            send_whatsapp_message_async(
                phone,
                message,
                from_number=profile.get("whatsapp_number"),
                business_id=business_id,
                notification_type=f"automation_{trigger}",
                metadata={"automation_key": str(row.get("event_key") or ""), "trigger": trigger},
            )
        )
        status = "sent" if result.get("success") else ("template_required" if result.get("template_required") else "failed")
        get_collection("automation_events").update_one({"_id": row["_id"]}, {"$set": {"status": status, "message": message, "sent_result": result, "updated_at": utc_now()}})
        get_collection("automation_log").insert_one({"business_id": business_id, "phone": phone, "message": message, "kind": trigger, "created_at": utc_now()})
        record_event(trigger, business_id=business_id, phone=phone, payload={"message": message, "score": row.get("score", 0.0)})
        record_metric(business_id, metric="automation_sent", dimensions={"kind": trigger, "phone": phone, "status": status})


def process_automation_feedback() -> None:
    one_day_ago = utc_now() - timedelta(hours=24)
    rows = list(get_collection("automation_events").find({"status": "sent", "updated_at": {"$gte": one_day_ago}}))
    for row in rows:
        business_id = str(row.get("business_id") or "")
        phone = str(row.get("phone") or "")
        trigger = str(row.get("trigger") or "")
        if not business_id:
            continue
        converted = get_collection("agreements").count_documents(
            {
                "business_id": business_id,
                "client_phone": phone,
                "status": {"$in": ["agreed", "contract_sent", "signed"]},
                "updated_at": {"$gte": row.get("updated_at")},
            },
            limit=1,
        ) > 0
        get_collection("automation_runs").update_one(
            {"business_id": business_id, "source_event_id": row.get("_id")},
            {
                "$set": {"business_id": business_id, "phone": phone, "kind": trigger, "converted": converted, "updated_at": utc_now()},
                "$setOnInsert": {"created_at": utc_now(), "payload": row.get("payload", {}), "score": row.get("score", 0.0)},
            },
            upsert=True,
        )
        record_metric(business_id, metric="automation_conversion", amount=1.0 if converted else 0.0, dimensions={"kind": trigger, "phone": phone})


def process_notification_retries() -> None:
    for business in list_businesses():
        business_id = str((business or {}).get("business_id") or "")
        if not business_id:
            continue
        retried = retry_failed_notifications(business_id)
        if retried:
            record_metric(business_id, metric="automation_retry_success", amount=float(retried), dimensions={"kind": "vendor_notification"})


def _detect_customer_inactive(business_id: str) -> None:
    cutoff = utc_now() - timedelta(days=5)
    rows = list(get_collection("customer_profiles").find({"business_id": business_id, "last_active_at": {"$lte": cutoff}}))
    for row in rows:
        score = 0.45 + min(float((row.get("rfm") or {}).get("frequency_score", 0.0)), 1.0) * 0.25
        _queue_automation_event(business_id, str(row.get("phone") or ""), "customer_inactive", {"segment": row.get("segment", "unknown")}, score=score)


def _detect_pending_agreement_followups(business_id: str) -> None:
    cutoff = utc_now() - timedelta(hours=6)
    rows = list(get_collection("agreements").find({"business_id": business_id, "status": {"$in": ["draft", "pending_contractor", "negotiation", "agreed"]}, "updated_at": {"$lte": cutoff}}))
    for row in rows:
        _queue_automation_event(
            business_id,
            str(row.get("client_phone") or ""),
            "agreement_followup",
            {"agreement_id": row.get("agreement_id"), "status": row.get("status")},
            score=0.72,
        )


def _queue_automation_event(business_id: str, phone: str, trigger: str, payload: Dict[str, Any], *, score: float) -> None:
    normalized_phone = str(phone or "").strip()
    if not business_id or not normalized_phone:
        return
    payload_key = hashlib.sha256(str(sorted(payload.items())).encode("utf-8")).hexdigest()[:16]
    event_key = f"{business_id}:{trigger}:{normalized_phone}:{payload_key}"
    get_collection("automation_events").update_one(
        {"event_key": event_key},
        {
            "$setOnInsert": {
                "business_id": business_id,
                "phone": normalized_phone,
                "trigger": trigger,
                "action": AUTOMATION_ACTIONS.get(trigger, "follow-up message"),
                "payload": payload,
                "score": round(max(0.0, min(score, 1.0)), 3),
                "scheduled_at": utc_now(),
                "status": "pending",
                "created_at": utc_now(),
                "updated_at": utc_now(),
                "event_key": event_key,
            }
        },
        upsert=True,
    )


def _generate_automation_message(event: Dict[str, Any]) -> str:
    business_id = str(event.get("business_id") or "")
    trigger = str(event.get("trigger") or "")
    payload = dict(event.get("payload") or {})
    profile = get_business_profile(business_id)
    prompt_payload = {
        "business_name": profile.get("name", "the business"),
        "trigger": trigger,
        "action": event.get("action"),
        "payload": payload,
        "instructions": "Write a concise WhatsApp agreement follow-up message. Be helpful, professional, and natural. Do not mention internal systems.",
    }
    try:
        message = call_llm(
            [
                {"role": "system", "content": "You generate outbound WhatsApp automation messages for agreement workflows. Keep it under 320 characters and tailored to the trigger and customer context."},
                {"role": "user", "content": str(prompt_payload)},
            ],
            tier="balanced",
        ).strip()
    except Exception:
        message = ""
    return message[:320]


def _automation_blocked(business_id: str, phone: str) -> bool:
    profile = get_collection("businesses").find_one({"business_id": business_id}) or {}
    cooldown_minutes = int(profile.get("automation_cooldown_minutes") or 180)
    max_messages = int(profile.get("automation_max_messages_per_day") or 2)
    cutoff = utc_now() - timedelta(minutes=max(1, cooldown_minutes))
    daily_cutoff = utc_now() - timedelta(hours=24)
    recent = get_collection("automation_log").count_documents({"business_id": business_id, "phone": phone, "created_at": {"$gte": cutoff}})
    daily = get_collection("automation_log").count_documents({"business_id": business_id, "phone": phone, "created_at": {"$gte": daily_cutoff}})
    return recent > 0 or daily >= max_messages
