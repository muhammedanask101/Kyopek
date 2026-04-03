import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.database import Database


_MONGO_CLIENT: Optional[MongoClient] = None
_SEEDED = False
DEFAULT_BUSINESS_ID = "biz_default"


def get_mongo_client() -> MongoClient:
    global _MONGO_CLIENT
    if _MONGO_CLIENT is None:
        uri = os.getenv("MONGODB_URI", "").strip()
        if not uri:
            raise RuntimeError("MONGODB_URI is not configured.")
        _MONGO_CLIENT = MongoClient(uri, serverSelectionTimeoutMS=5000)
    return _MONGO_CLIENT


def get_mongo_database() -> Database:
    db_name = os.getenv("MONGODB_DB_NAME", "").strip() or "whatsapp_agent"
    database = get_mongo_client()[db_name]
    ensure_seed_data(database)
    return database


def get_collection(name: str) -> Collection:
    return get_mongo_database()[name]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat()


def parse_datetime(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def generate_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.strip().lower())
    cleaned = cleaned.strip("-")
    return cleaned or "business"


def ensure_seed_data(database: Database) -> None:
    global _SEEDED
    if _SEEDED:
        return

    now = utc_now()
    businesses = database["businesses"]
    default_phone = os.getenv("VENDOR_PHONE", "").strip()
    default_whatsapp = os.getenv("DEFAULT_BUSINESS_WHATSAPP_NUMBER", "").strip() or default_phone
    default_name = os.getenv("DEFAULT_BUSINESS_NAME", "").strip() or "Local Shop"

    businesses.update_one(
        {"business_id": DEFAULT_BUSINESS_ID},
        {
            "$setOnInsert": {
                "business_id": DEFAULT_BUSINESS_ID,
                "slug": slugify(default_name),
                "name": default_name,
                "business_type": "retail",
                "description": "Friendly neighborhood business on WhatsApp.",
                "address": "",
                "hours": "",
                "contact_phone": default_phone,
                "service_provider_phone": default_phone,
                "vendor_phone": default_phone,
                "whatsapp_number": default_whatsapp,
                "support_details": "Message us here on WhatsApp for help.",
                "policies": "",
                "delivery_info": "",
                "broadcast_groups": [],
                "active": True,
                "created_at": now,
                "updated_at": now,
            }
        },
        upsert=True,
    )

    businesses.create_index("business_id", unique=True)
    businesses.create_index("slug", unique=True)
    businesses.create_index("service_provider_phone", unique=True, sparse=True)
    businesses.create_index("vendor_phone", unique=True, sparse=True)
    businesses.create_index("whatsapp_number", unique=True, sparse=True)

    _drop_legacy_indexes(database)

    database["agreements"].create_index([("business_id", 1), ("agreement_id", 1)], unique=True)
    database["agreements"].create_index([("business_id", 1), ("client_phone", 1), ("updated_at", -1)])
    database["agreements"].create_index([("business_id", 1), ("contractor_phone", 1), ("updated_at", -1)])
    database["agreements"].create_index([("business_id", 1), ("state", 1), ("updated_at", -1)])
    database["agreement_versions"].create_index([("agreement_id", 1), ("version_number", 1)], unique=True)
    database["negotiation_events"].create_index([("agreement_id", 1), ("timestamp", -1)])
    database["negotiation_events"].create_index("event_hash", unique=True)
    database["contractor_queue"].create_index([("agreement_id", 1), ("contractor_phone", 1)], unique=True)
    database["contractor_queue"].create_index([("business_id", 1), ("status", 1), ("expires_at", 1)])
    database["conversation_state"].create_index([("business_id", 1), ("phone", 1)], unique=True)
    database["sales_sessions"].create_index([("business_id", 1), ("client_phone", 1)], unique=True)
    database["sales_sessions"].create_index([("business_id", 1), ("status", 1), ("updated_at", -1)])
    database["chat_history"].create_index([("business_id", 1), ("phone", 1), ("created_at", -1)])
    database["conversation_summaries"].create_index([("business_id", 1), ("phone", 1)], unique=True)
    database["customer_learning"].create_index([("business_id", 1), ("phone", 1)], unique=True)
    database["semantic_memory"].create_index([("business_id", 1), ("phone", 1), ("created_at", -1)])
    database["agent_traces"].create_index([("business_id", 1), ("phone", 1), ("created_at", -1)])
    database["performance_metrics"].create_index([("business_id", 1), ("metric", 1), ("created_at", -1)])
    database["tool_policy_stats"].create_index([("business_id", 1), ("tool", 1)], unique=True)
    database["interaction_events"].create_index([("business_id", 1), ("phone", 1), ("created_at", -1)])
    database["interaction_events"].create_index([("business_id", 1), ("kind", 1), ("created_at", -1)])
    database["automation_events"].create_index("event_key", unique=True)
    database["automation_events"].create_index([("business_id", 1), ("status", 1), ("scheduled_at", 1)])
    database["automation_log"].create_index([("business_id", 1), ("phone", 1), ("created_at", -1)])
    database["automation_runs"].create_index([("business_id", 1), ("created_at", -1)])
    database["evidence_entries"].create_index([("business_id", 1), ("agreement_id", 1), ("created_at", -1)])
    database["evidence_entries"].create_index([("business_id", 1), ("phone", 1), ("created_at", -1)])
    database["media_assets"].create_index([("business_id", 1), ("phone", 1), ("created_at", -1)])
    database["media_assets"].create_index([("provider", 1), ("media_id", 1)], unique=True, sparse=True)
    database["change_orders"].create_index([("business_id", 1), ("agreement_id", 1), ("created_at", -1)])
    database["change_orders"].create_index([("business_id", 1), ("status", 1), ("updated_at", -1)])
    database["change_orders"].create_index("change_order_id", unique=True)
    database["change_orders"].create_index([("token", 1)], sparse=True)
    database["message_dispatch"].create_index("idempotency_key", unique=True)
    database["message_dispatch"].create_index([("business_id", 1), ("message_id", 1)])
    database["message_dispatch"].create_index([("business_id", 1), ("status", 1), ("next_attempt_at", 1)])
    database["webhook_dedupe"].create_index("key", unique=True)
    database["webhook_dedupe"].create_index("created_at", expireAfterSeconds=60 * 60)
    database["vendor_notification_queue"].create_index([("business_id", 1), ("target_phone", 1), ("notification_type", 1)], sparse=True)
    database["promotions"].create_index([("business_id", 1), ("promotion_id", 1)], unique=True)
    database["events"].create_index([("business_id", 1), ("event_id", 1)], unique=True)
    database["customer_profiles"].create_index([("business_id", 1), ("phone", 1)], unique=True)
    database["manager_users"].create_index("email", unique=True)
    _SEEDED = True


def _drop_legacy_indexes(database: Database) -> None:
    _drop_index_if_exists(database["conversation_state"], "phone_1")
    _drop_index_if_exists(database["vendor_notification_queue"], "order_id_1")
    _drop_index_if_exists(database["promotions"], "promotion_id_1")
    _drop_index_if_exists(database["events"], "event_id_1")
    _drop_index_if_exists(database["support_tickets"], "ticket_id_1")


def _drop_index_if_exists(collection: Collection, index_name: str) -> None:
    try:
        existing = collection.index_information()
        if index_name in existing:
            collection.drop_index(index_name)
    except Exception:
        pass
