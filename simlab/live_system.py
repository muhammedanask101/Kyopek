from __future__ import annotations

import argparse
import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from app.core.settings import load_env_file
from simlab.codex_mocks import SessionInterfaceStore
from simlab.live_common import find_free_port, http_text, load_runtime, save_runtime


def main(argv: list[str] | None = None) -> int:
    load_env_file()
    parser = argparse.ArgumentParser(description="Run SimLab as a live-system plug around the real app.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    start = subparsers.add_parser("start", help="Start the real app and SimLab mock endpoints.")
    start.add_argument("--session-label", default="live_system", help="Live session label.")
    start.add_argument("--mongodb-uri", default=os.getenv("MONGODB_URI", ""), help="Real MongoDB URI.")
    start.add_argument("--mongodb-db-name", default="", help="Database name to use for the live session.")
    start.add_argument("--app-port", type=int, default=0, help="Port for the real FastAPI app.")
    start.add_argument("--mock-port", type=int, default=0, help="Port for the SimLab mock API.")
    start.add_argument("--customer-phone", default="whatsapp:+919100000001")
    start.add_argument("--provider-phone", default="whatsapp:+919200000001")
    start.add_argument("--business-phone", default="whatsapp:+919300000001")
    start.add_argument("--admin-email", default="simlab.admin@example.com")
    start.add_argument("--admin-password", default="SimLabPass123!")
    start.add_argument("--strict-llm-mock", action="store_true")

    status = subparsers.add_parser("status", help="Show session status.")
    status.add_argument("--session-label", default="live_system")

    stop = subparsers.add_parser("stop", help="Stop the live session.")
    stop.add_argument("--session-label", default="live_system")

    args = parser.parse_args(argv)
    if args.command == "start":
        return start_session(args)
    if args.command == "status":
        return status_session(args.session_label)
    if args.command == "stop":
        return stop_session(args.session_label)
    return 1


def start_session(args: argparse.Namespace) -> int:
    mongodb_uri = str(args.mongodb_uri or "").strip()
    if not mongodb_uri:
        raise SystemExit("MONGODB_URI is required for live-system SimLab.")
    session_label = str(args.session_label).strip() or "live_system"
    session_dir = Path("simlab") / "live" / session_label
    session_dir.mkdir(parents=True, exist_ok=True)
    interfaces_dir = session_dir / "interfaces"
    app_port = int(args.app_port or find_free_port())
    mock_port = int(args.mock_port or find_free_port())
    business_id = "biz_default"
    db_name = str(args.mongodb_db_name or f"simlab_live_{session_label}").strip()
    app_base_url = f"http://127.0.0.1:{app_port}"
    mock_base_url = f"http://127.0.0.1:{mock_port}"

    env = {
        **os.environ,
        "ENV": "dev",
        "DEBUG_MODE": "0",
        "MONGODB_URI": mongodb_uri,
        "MONGODB_DB_NAME": db_name,
        "OPENAI_API_KEY": "simlab-openai",
        "OPENAI_API_URL": f"{mock_base_url}/v1/chat/completions",
        "OPENAI_AUDIO_API_URL": f"{mock_base_url}/v1/audio/transcriptions",
        "GEMINI_API_KEY": "",
        "LLM_PROVIDER_PRIORITY": "openai",
        "META_WHATSAPP_ACCESS_TOKEN": "simlab-meta-token",
        "META_WHATSAPP_PHONE_NUMBER_ID": "simlab-phone-id",
        "META_GRAPH_API_VERSION": "v19.0",
        "META_GRAPH_API_BASE_URL": f"{mock_base_url}/meta",
        "META_WHATSAPP_VERIFY_TOKEN": "simlab-verify",
        "META_APP_SECRET": "",
        "DEFAULT_BUSINESS_NAME": "SimLab Live Services",
        "DEFAULT_BUSINESS_WHATSAPP_NUMBER": str(args.business_phone),
        "VENDOR_PHONE": str(args.provider_phone),
        "PUBLIC_CONTRACT_BASE_URL": f"{mock_base_url}/public",
        "SIMLAB_MOCK_PUBLIC_BASE_URL": mock_base_url,
        "MANAGER_EMAIL": "",
        "MANAGER_PASSWORD": "",
        "SUPERADMIN_EMAIL": "",
        "SUPERADMIN_PASSWORD": "",
        "SIMLAB_SESSION_DIR": str(interfaces_dir.resolve()),
        "SIMLAB_APP_BASE_URL": app_base_url,
        "SIMLAB_CUSTOMER_PHONE": str(args.customer_phone),
        "SIMLAB_PROVIDER_PHONE": str(args.provider_phone),
        "SIMLAB_BUSINESS_PHONE": str(args.business_phone),
        "SIMLAB_STRICT_LLM_MOCK": "1" if args.strict_llm_mock else "0",
    }

    SessionInterfaceStore(
        session_dir=interfaces_dir,
        customer_phone=str(args.customer_phone),
        provider_phone=str(args.provider_phone),
        business_phone=str(args.business_phone),
    )
    _bootstrap_database(env, admin_email=str(args.admin_email), admin_password=str(args.admin_password))

    mock_out = (session_dir / "mock.out").open("w", encoding="utf-8")
    mock_err = (session_dir / "mock.err").open("w", encoding="utf-8")
    app_out = (session_dir / "app.out").open("w", encoding="utf-8")
    app_err = (session_dir / "app.err").open("w", encoding="utf-8")

    mock_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "simlab.mock_api:create_app", "--factory", "--host", "127.0.0.1", "--port", str(mock_port)],
        cwd=str(Path.cwd()),
        env=env,
        stdout=mock_out,
        stderr=mock_err,
    )
    app_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(app_port)],
        cwd=str(Path.cwd()),
        env=env,
        stdout=app_out,
        stderr=app_err,
    )

    runtime = {
        "session_label": session_label,
        "session_dir": str(session_dir.resolve()),
        "interfaces_dir": str(interfaces_dir.resolve()),
        "app_base_url": app_base_url,
        "mock_base_url": mock_base_url,
        "mongodb_db_name": db_name,
        "business_id": business_id,
        "customer_phone": str(args.customer_phone),
        "provider_phone": str(args.provider_phone),
        "business_phone": str(args.business_phone),
        "admin_email": str(args.admin_email),
        "admin_password": str(args.admin_password),
        "strict_llm_mock": bool(args.strict_llm_mock),
        "app_pid": app_proc.pid,
        "mock_pid": mock_proc.pid,
        "logs": {
            "app_out": str((session_dir / "app.out").resolve()),
            "app_err": str((session_dir / "app.err").resolve()),
            "mock_out": str((session_dir / "mock.out").resolve()),
            "mock_err": str((session_dir / "mock.err").resolve()),
        },
    }
    save_runtime(session_label, runtime)
    _wait_for_health(f"{mock_base_url}/health", "SimLab mock API")
    _wait_for_health(f"{app_base_url}/health", "real app")
    print(f"Live SimLab session started: {session_label}")
    print(f"App: {app_base_url}")
    print(f"Mock API: {mock_base_url}")
    print(f"Client CLI: python -m simlab.client_cli --session-label {session_label}")
    print(f"Provider CLI: python -m simlab.provider_cli --session-label {session_label}")
    return 0


def status_session(session_label: str) -> int:
    runtime = load_runtime(session_label)
    app_status, app_body = http_text(f"{runtime['app_base_url']}/health")
    mock_status, mock_body = http_text(f"{runtime['mock_base_url']}/health")
    print(f"Session: {session_label}")
    print(f"App: {app_status} {app_body.strip()}")
    print(f"Mock: {mock_status} {mock_body.strip()}")
    print(f"Session dir: {runtime['session_dir']}")
    return 0


def stop_session(session_label: str) -> int:
    runtime = load_runtime(session_label)
    for key in ("app_pid", "mock_pid"):
        pid = int(runtime.get(key) or 0)
        if pid:
            _terminate_process(pid)
    print(f"Stopped live SimLab session: {session_label}")
    return 0


def _wait_for_health(url: str, name: str, timeout_seconds: int = 25) -> None:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        status_code, _ = http_text(url, timeout=3)
        if status_code == 200:
            return
        time.sleep(1)
    raise RuntimeError(f"{name} did not become healthy at {url}.")


def _terminate_process(pid: int) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False, capture_output=True)
        else:
            os.kill(pid, signal.SIGTERM)
    except Exception:
        pass


def _bootstrap_database(env: dict[str, str], *, admin_email: str, admin_password: str) -> None:
    previous = dict(os.environ)
    try:
        os.environ.update(env)
        from app.core.settings import get_settings
        import app.db.mongo as mongo_mod

        mongo_mod._MONGO_CLIENT = None
        mongo_mod._SEEDED = False
        get_settings.cache_clear()
        database = mongo_mod.get_mongo_client()[str(env["MONGODB_DB_NAME"])]
        _reset_live_database(database)

        from app.db.mongo import DEFAULT_BUSINESS_ID, generate_id, get_collection, utc_now
        from app.services.auth import ROLE_BUSINESS_ADMIN, hash_password, seed_auth_entities
        from app.services.vendor import get_business_by_id, update_business

        seed_auth_entities()
        update_business(
            DEFAULT_BUSINESS_ID,
            name="SimLab Live Services",
            whatsapp_number=env["SIMLAB_BUSINESS_PHONE"],
            vendor_phone=env["SIMLAB_PROVIDER_PHONE"],
            contact_phone=env["SIMLAB_PROVIDER_PHONE"],
            business_type="service",
            support_details="SimLab live system support channel.",
            policies="Changes after signature require a formal change order.",
            business_logic="Move deals safely to close over WhatsApp.",
            sales_persona="Clear and consultative.",
            default_offers=[
                {
                    "offer_id": "paint_standard",
                    "title": "Standard wall painting",
                    "summary": "Interior wall painting with basic prep and two coats.",
                    "scope_of_work": "Interior wall painting for rooms with basic prep and two coats.",
                    "price": 18500,
                    "timeline": "3 days",
                    "conditions": ["50% advance and balance on completion", "Client provides site access"],
                    "payment_terms": ["50% advance and balance on completion"],
                    "client_responsibilities": ["Provide site access during working hours"],
                    "exclusions": ["Ceiling repair and electrical work"],
                    "deliverables": ["Basic prep and two paint coats on the agreed room walls"],
                    "active": True,
                },
                {
                    "offer_id": "plumbing_repair",
                    "title": "Plumbing repair visit",
                    "summary": "Leak inspection, pipe-joint replacement, and testing.",
                    "scope_of_work": "Inspect plumbing issue, replace damaged joint or fitting, and test for leaks.",
                    "price": 4500,
                    "timeline": "1 day",
                    "conditions": ["Parts outside normal fittings are extra", "Client provides water shutoff access"],
                    "payment_terms": ["50% advance on arrival and balance after leak test"],
                    "client_responsibilities": ["Provide water shutoff access"],
                    "exclusions": ["Tile work and civil finishing"],
                    "deliverables": ["Leak test after the joint or fitting replacement"],
                    "active": True,
                },
                {
                    "offer_id": "waterproofing_site",
                    "title": "Terrace waterproofing",
                    "summary": "Crack filling and waterproof coating for small terrace jobs.",
                    "scope_of_work": "Surface prep, crack filling, and waterproof coating application.",
                    "price": 24000,
                    "timeline": "4 days",
                    "conditions": ["Weather-dependent schedule", "Client clears movable items from the work area"],
                    "payment_terms": ["50% advance and balance on completion"],
                    "client_responsibilities": ["Clear movable items and provide terrace access"],
                    "exclusions": ["Structural slab repair and parapet masonry work"],
                    "deliverables": ["Surface prep, crack filling, and waterproof coating on the agreed terrace area"],
                    "active": True,
                },
            ],
            active=True,
            messaging_rate_limit_per_minute=120,
            automation_cooldown_minutes=5,
            automation_max_messages_per_day=6,
        )
        business = get_business_by_id(DEFAULT_BUSINESS_ID)
        if not business:
            raise RuntimeError("Failed to bootstrap default business.")
        users = get_collection("users")
        now = utc_now()
        existing = users.find_one({"email": admin_email.strip().lower()})
        document = {
            "email": admin_email.strip().lower(),
            "name": "SimLab Operator",
            "role": ROLE_BUSINESS_ADMIN,
            "business_id": DEFAULT_BUSINESS_ID,
            "active": True,
            "password_hash": hash_password(admin_password),
            "updated_at": now,
        }
        if existing:
            users.update_one({"_id": existing["_id"]}, {"$set": document})
        else:
            users.insert_one({"user_id": generate_id("user"), "created_at": now, **document})
        get_collection("subscriptions").update_one(
            {"business_id": DEFAULT_BUSINESS_ID},
            {
                "$set": {
                    "business_id": DEFAULT_BUSINESS_ID,
                    "plan": "enterprise",
                    "status": "active",
                    "current_period_end": now,
                    "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )
        get_collection("onboarding_states").update_one(
            {"business_id": DEFAULT_BUSINESS_ID},
            {
                "$set": {
                    "business_id": DEFAULT_BUSINESS_ID,
                    "step": "live",
                    "completed_steps": ["signup", "business_info", "whatsapp_number"],
                    "is_complete": True,
                    "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )
    finally:
        os.environ.clear()
        os.environ.update(previous)


def _reset_live_database(database: Any) -> None:
    for name in database.list_collection_names():
        if str(name).startswith("system."):
            continue
        database[name].delete_many({})


if __name__ == "__main__":
    raise SystemExit(main())
