from __future__ import annotations

import argparse
import json
import os
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from pymongo import MongoClient

from app.core.settings import load_env_file
from simlab.live_common import http_json, load_runtime, tail_jsonl
from simlab.live_scenarios import LiveScenario, get_live_scenarios
from simlab.live_system import start_session, stop_session


REPORTS_DIR = Path("simlab") / "reports" / "live"
ROOT_RESULTS = Path("test_results_v3.txt")


class LiveScenarioEnvironment:
    def __init__(self, runtime: dict[str, Any], *, mongodb_uri: str) -> None:
        self.runtime = runtime
        self.mongodb_uri = mongodb_uri
        self.session_label = str(runtime["session_label"])
        self.session_dir = Path(runtime["session_dir"])
        self.interfaces_dir = Path(runtime["interfaces_dir"])
        self.mock_base_url = str(runtime["mock_base_url"]).rstrip("/")
        self.app_base_url = str(runtime["app_base_url"]).rstrip("/")
        self.business_id = str(runtime["business_id"])
        self.customer_phone = str(runtime["customer_phone"])
        self.provider_phone = str(runtime["provider_phone"])
        self.db = MongoClient(mongodb_uri, serverSelectionTimeoutMS=5000)[str(runtime["mongodb_db_name"])]
        self.steps: list[dict[str, Any]] = []
        self.assertions: list[dict[str, Any]] = []
        self._provider_token = ""

    def record_step(self, action: str, ok: bool, detail: str, data: Any | None = None) -> None:
        self.steps.append({"at": datetime.now(timezone.utc).isoformat(), "action": action, "ok": bool(ok), "detail": detail, "data": data})

    def expect(self, name: str, condition: bool, detail: str) -> None:
        self.assertions.append({"name": name, "passed": bool(condition), "detail": detail})
        self.record_step(f"assert:{name}", bool(condition), detail)

    def wait_for(self, predicate: Callable[[], bool], description: str, *, timeout_seconds: int = 45, interval_seconds: float = 1.5) -> None:
        import time

        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if predicate():
                self.record_step("wait_for", True, description)
                return
            time.sleep(interval_seconds)
        self.expect(f"wait_for:{description}", False, f"Timed out waiting for {description}.")
        raise AssertionError(description)

    def send_client_text(self, text: str) -> dict[str, Any]:
        result = self._mock_request("/simlab/inbound/client", {"text": text})
        self.record_step("client_text", result["status_code"] == 200, text, result)
        return result

    def send_provider_text(self, text: str) -> dict[str, Any]:
        result = self._mock_request("/simlab/inbound/provider", {"text": text})
        self.record_step("provider_text", result["status_code"] == 200, text, result)
        return result

    def send_client_voice(self, transcript: str) -> dict[str, Any]:
        payload = {"message_type": "audio", "transcript": transcript, "text": transcript, "mime_type": "audio/ogg", "filename": "voice-note.ogg"}
        result = self._mock_request("/simlab/inbound/client", payload)
        self.record_step("client_voice", result["status_code"] == 200, transcript, result)
        return result

    def send_client_media(self, message_type: str, asset_name: str, *, caption: str = "") -> dict[str, Any]:
        asset_path = Path("simlab") / "assets" / asset_name
        import base64

        payload = {
            "message_type": message_type,
            "caption": caption,
            "filename": asset_path.name,
            "mime_type": _guess_media_type(message_type, asset_path),
            "media_content_b64": base64.b64encode(asset_path.read_bytes()).decode("utf-8"),
        }
        result = self._mock_request("/simlab/inbound/client", payload)
        self.record_step("client_media", result["status_code"] == 200, f"{message_type}:{asset_name}", result)
        return result

    def send_client_location(self, latitude: float, longitude: float, name: str, address: str) -> dict[str, Any]:
        payload = {"message_type": "location", "location": {"latitude": latitude, "longitude": longitude, "name": name, "address": address}}
        result = self._mock_request("/simlab/inbound/client", payload)
        self.record_step("client_location", result["status_code"] == 200, f"{name} {address}", result)
        return result

    def send_client_contacts(self, contacts: list[dict[str, Any]]) -> dict[str, Any]:
        result = self._mock_request("/simlab/inbound/client", {"message_type": "contacts", "contacts": contacts})
        self.record_step("client_contacts", result["status_code"] == 200, "contacts shared", result)
        return result

    def send_client_reaction(self, emoji: str, message_id: str) -> dict[str, Any]:
        result = self._mock_request("/simlab/inbound/client", {"message_type": "reaction", "reaction": {"emoji": emoji, "message_id": message_id}})
        self.record_step("client_reaction", result["status_code"] == 200, emoji, result)
        return result

    def provider_reviews(self) -> list[dict[str, Any]]:
        result = self._app_request("/api/business/provider-reviews")
        rows = list((result.get("body") or {}).get("data") or [])
        self.record_step("provider_reviews", result["status_code"] == 200, f"{len(rows)} review rows", result)
        return rows

    def provider_brief(self) -> dict[str, Any]:
        result = self._app_request(f"/api/business/clients/{self.customer_phone}/brief")
        self.record_step("provider_brief", result["status_code"] == 200, "workspace brief fetched", result)
        return dict(result.get("body") or {})

    def provider_decision(self, agreement_id: str, decision: str, *, message: str = "", terms: dict[str, Any] | None = None) -> dict[str, Any]:
        result = self._app_request(
            f"/api/business/agreements/{agreement_id}/provider-decision",
            method="POST",
            payload={"decision": decision, "message": message, "terms": terms},
        )
        self.record_step("provider_decision", result["status_code"] == 200, f"{decision} on {agreement_id}", result)
        return result

    def provider_change_order_decision(self, change_order_id: str, decision: str, *, message: str = "", terms: dict[str, Any] | None = None) -> dict[str, Any]:
        result = self._app_request(
            f"/api/business/change-orders/{change_order_id}/decision",
            method="POST",
            payload={"decision": decision, "message": message, "terms": terms},
        )
        self.record_step("provider_change_order_decision", result["status_code"] == 200, f"{decision} on {change_order_id}", result)
        return result

    def fetch_contract(self) -> dict[str, Any]:
        agreement = self.latest_agreement()
        token = self._link_token(str(((agreement.get("signing") or {}).get("contract_link") or "")))
        agreement_id = str(agreement.get("agreement_id") or "")
        status_code, body = http_json(f"{self.mock_base_url}/public/contract/{agreement_id}?token={token}", method="GET")
        result = {"status_code": status_code, "body": body}  # type: ignore[dict-item]
        self.record_step("fetch_contract", status_code == 200, agreement_id, result)
        return dict(body or {})

    def sign_contract(self) -> dict[str, Any]:
        agreement = self.latest_agreement()
        token = self._link_token(str(((agreement.get("signing") or {}).get("contract_link") or "")))
        agreement_id = str(agreement.get("agreement_id") or "")
        status_code, body = http_json(
            f"{self.mock_base_url}/public/contract/{agreement_id}/sign",
            method="POST",
            payload={
                "token": token,
                "signer_name": "SimLab Client",
                "signature_data_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ycukAAAAASUVORK5CYII=",
            },
        )
        result = {"status_code": status_code, "body": body}
        self.record_step("sign_contract", status_code == 200, agreement_id, result)
        return dict(body or {})

    def fetch_change_order(self) -> dict[str, Any]:
        change_order = self.latest_change_order()
        token = self._link_token(str(change_order.get("contract_link") or ""))
        change_order_id = str(change_order.get("change_order_id") or "")
        status_code, body = http_json(f"{self.mock_base_url}/public/change-order/{change_order_id}?token={token}", method="GET")
        result = {"status_code": status_code, "body": body}
        self.record_step("fetch_change_order", status_code == 200, change_order_id, result)
        return dict(body or {})

    def sign_change_order(self) -> dict[str, Any]:
        change_order = self.latest_change_order()
        token = self._link_token(str(change_order.get("contract_link") or ""))
        change_order_id = str(change_order.get("change_order_id") or "")
        status_code, body = http_json(
            f"{self.mock_base_url}/public/change-order/{change_order_id}/sign",
            method="POST",
            payload={
                "token": token,
                "signer_name": "SimLab Client",
                "signature_data_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ycukAAAAASUVORK5CYII=",
            },
        )
        result = {"status_code": status_code, "body": body}
        self.record_step("sign_change_order", status_code == 200, change_order_id, result)
        return dict(body or {})

    def latest_agreement(self) -> dict[str, Any]:
        row = self.db["agreements"].find_one({"business_id": self.business_id, "client_phone": self.customer_phone}, sort=[("updated_at", -1)])
        return dict(row or {})

    def latest_change_order(self) -> dict[str, Any]:
        agreement = self.latest_agreement()
        row = self.db["change_orders"].find_one({"business_id": self.business_id, "agreement_id": str(agreement.get("agreement_id") or "")}, sort=[("updated_at", -1)])
        return dict(row or {})

    def media_asset_count(self) -> int:
        return int(self.db["media_assets"].count_documents({"business_id": self.business_id, "phone": self.customer_phone}))

    def automation_count(self) -> int:
        return int(self.db["automation_log"].count_documents({"business_id": self.business_id, "phone": self.customer_phone}))

    def age_latest_agreement(self, *, minutes: int) -> None:
        agreement = self.latest_agreement()
        aged = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        self.db["agreements"].update_one({"_id": agreement["_id"]}, {"$set": {"updated_at": aged}})
        self.record_step("age_latest_agreement", True, f"Aged latest agreement by {minutes} minutes.")

    def run_automation_cycle(self) -> None:
        from app.services.intelligence.automation import detect_automation_events, process_automation_events, process_automation_feedback

        previous = {key: os.environ.get(key, "") for key in (
            "MONGODB_DB_NAME",
            "MONGODB_URI",
            "OPENAI_API_KEY",
            "OPENAI_API_URL",
            "OPENAI_AUDIO_API_URL",
            "GEMINI_API_KEY",
            "LLM_PROVIDER_PRIORITY",
            "META_WHATSAPP_ACCESS_TOKEN",
            "META_WHATSAPP_PHONE_NUMBER_ID",
            "META_GRAPH_API_VERSION",
            "META_GRAPH_API_BASE_URL",
            "SIMLAB_MOCK_PUBLIC_BASE_URL",
            "PUBLIC_CONTRACT_BASE_URL",
        )}
        os.environ["MONGODB_DB_NAME"] = str(self.runtime["mongodb_db_name"])
        os.environ["MONGODB_URI"] = self.mongodb_uri
        os.environ["OPENAI_API_KEY"] = "simlab-openai"
        os.environ["OPENAI_API_URL"] = f"{self.mock_base_url}/v1/chat/completions"
        os.environ["OPENAI_AUDIO_API_URL"] = f"{self.mock_base_url}/v1/audio/transcriptions"
        os.environ["GEMINI_API_KEY"] = ""
        os.environ["LLM_PROVIDER_PRIORITY"] = "openai"
        os.environ["META_WHATSAPP_ACCESS_TOKEN"] = "simlab-meta-token"
        os.environ["META_WHATSAPP_PHONE_NUMBER_ID"] = "simlab-phone-id"
        os.environ["META_GRAPH_API_VERSION"] = "v19.0"
        os.environ["META_GRAPH_API_BASE_URL"] = f"{self.mock_base_url}/meta"
        os.environ["SIMLAB_MOCK_PUBLIC_BASE_URL"] = self.mock_base_url
        os.environ["PUBLIC_CONTRACT_BASE_URL"] = f"{self.mock_base_url}/public"
        try:
            detect_automation_events()
            process_automation_events()
            process_automation_feedback()
        finally:
            for key, value in previous.items():
                os.environ[key] = value
        self.record_step("automation_cycle", True, "Ran automation detection and processing.")

    def collect_report(self, scenario: LiveScenario, *, passed: bool, error: str = "") -> dict[str, Any]:
        agreement = self.latest_agreement()
        change_order = self.latest_change_order()
        assertion_summary = {
            "total": len(self.assertions),
            "passed": sum(1 for row in self.assertions if row.get("passed")),
            "failed": sum(1 for row in self.assertions if not row.get("passed")),
        }
        return {
            "scenario": scenario.name,
            "description": scenario.description,
            "session_label": self.session_label,
            "passed": passed and assertion_summary["failed"] == 0,
            "error": error,
            "assertion_summary": assertion_summary,
            "assertions": list(self.assertions),
            "steps": list(self.steps),
            "agreement": _serialize_doc(agreement),
            "change_order": _serialize_doc(change_order),
            "artifacts": {
                "session_dir": str(self.session_dir),
                "interfaces_dir": str(self.interfaces_dir),
                "app_log": str(self.session_dir / "app.out"),
                "mock_log": str(self.session_dir / "mock.out"),
            },
            "coverage": {
                "openai_chat_calls": len(tail_jsonl(self.interfaces_dir / "openai_chat.jsonl", limit=500)),
                "customer_events": len(tail_jsonl(self.interfaces_dir / "customer_whatsapp.jsonl", limit=500)),
                "provider_workspace_events": len(tail_jsonl(self.interfaces_dir / "provider_workspace.jsonl", limit=500)),
                "media_assets": self.media_asset_count(),
                "automation_events": self.automation_count(),
            },
        }

    def _mock_request(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        status_code, body = http_json(f"{self.mock_base_url}{path}", method="POST", payload=payload)
        return {"status_code": status_code, "body": body}

    def _app_request(self, path: str, *, method: str = "GET", payload: dict[str, Any] | None = None) -> dict[str, Any]:
        token = self._login_token()
        status_code, body = http_json(f"{self.app_base_url}{path}", method=method, payload=payload, headers={"Authorization": f"Bearer {token}"})
        self._append_provider_workspace_event({"at": datetime.now(timezone.utc).isoformat(), "method": method, "path": path, "status_code": status_code, "payload": payload, "body": body})
        return {"status_code": status_code, "body": body}

    def _login_token(self) -> str:
        if self._provider_token:
            return self._provider_token
        status_code, body = http_json(
            f"{self.app_base_url}/api/auth/login",
            method="POST",
            payload={"email": self.runtime["admin_email"], "password": self.runtime["admin_password"]},
        )
        if status_code != 200:
            raise RuntimeError(f"Provider login failed: {status_code} {body}")
        self._provider_token = str(((body or {}).get("data") or {}).get("access_token") or "")
        return self._provider_token

    def _link_token(self, link: str) -> str:
        query = parse_qs(urlparse(link).query)
        return str((query.get("token") or [""])[0])

    def _append_provider_workspace_event(self, payload: dict[str, Any]) -> None:
        target = self.interfaces_dir / "provider_workspace.jsonl"
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, default=_json_default))
            handle.write("\n")


def main(argv: list[str] | None = None) -> int:
    load_env_file()
    parser = argparse.ArgumentParser(description="Run elaborate live SimLab scenarios against the real app with external-only mocks.")
    parser.add_argument("scenarios", nargs="*", help="Optional scenario names to run.")
    parser.add_argument("--session-prefix", default="simlab_live")
    parser.add_argument("--mongodb-db-name", default=_default_live_db_name())
    args = parser.parse_args(argv)
    mongodb_uri = str(os.getenv("MONGODB_URI") or "").strip()
    if not mongodb_uri:
        raise SystemExit("MONGODB_URI is required.")
    scenarios = get_live_scenarios(list(args.scenarios))
    if not scenarios:
        raise SystemExit("No matching live scenarios.")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    summary_rows: list[dict[str, Any]] = []
    text_lines = ["SimLab Live Test Results v3", f"Generated at: {datetime.now(timezone.utc).isoformat()}", ""]

    for index, scenario in enumerate(scenarios, start=1):
        session_label = f"{args.session_prefix}_{stamp}_{scenario.name}"
        namespace = SimpleNamespace(
            session_label=session_label,
            mongodb_uri=mongodb_uri,
            mongodb_db_name=str(args.mongodb_db_name),
            app_port=0,
            mock_port=0,
            customer_phone="whatsapp:+919100000001",
            provider_phone="whatsapp:+919200000001",
            business_phone="whatsapp:+919300000001",
            admin_email="simlab.admin@example.com",
            admin_password="SimLabPass123!",
            strict_llm_mock=False,
        )
        start_session(namespace)
        runtime = load_runtime(session_label)
        env = LiveScenarioEnvironment(runtime, mongodb_uri=mongodb_uri)
        passed = False
        error = ""
        try:
            scenario.run(env)
            passed = all(row.get("passed") for row in env.assertions)
        except Exception as exc:
            error = f"{exc}\n{traceback.format_exc()}"
            env.record_step("scenario_exception", False, str(exc))
        finally:
            report = env.collect_report(scenario, passed=passed, error=error)
            report_path = REPORTS_DIR / f"{session_label}.json"
            report_path.write_text(json.dumps(report, indent=2, default=_json_default), encoding="utf-8")
            stop_session(session_label)
        summary_rows.append({"scenario": scenario.name, "passed": report["passed"], "report_path": str(report_path), "assertions": report["assertion_summary"], "coverage": report["coverage"]})
        text_lines.extend(
            [
                f"{index}. {scenario.name}: {'PASS' if report['passed'] else 'FAIL'}",
                f"   Description: {scenario.description}",
                f"   Assertions: {report['assertion_summary']['passed']}/{report['assertion_summary']['total']}",
                f"   Media assets: {report['coverage']['media_assets']}, OpenAI calls: {report['coverage']['openai_chat_calls']}, Automation events: {report['coverage']['automation_events']}",
                f"   Report: {report_path}",
                "",
            ]
        )

    latest_summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "passed": sum(1 for row in summary_rows if row.get("passed")),
        "failed": sum(1 for row in summary_rows if not row.get("passed")),
        "scenarios": summary_rows,
    }
    (REPORTS_DIR / "latest_summary.json").write_text(json.dumps(latest_summary, indent=2, default=_json_default), encoding="utf-8")
    ROOT_RESULTS.write_text("\n".join(text_lines), encoding="utf-8")
    return 0 if latest_summary["failed"] == 0 else 2


def _default_live_db_name() -> str:
    configured = str(os.getenv("SIMLAB_LIVE_DB_NAME") or "").strip()
    if configured:
        return configured
    live_root = Path("simlab") / "live"
    runtime_files = sorted(live_root.glob("*/runtime.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    for runtime_path in runtime_files:
        try:
            payload = json.loads(runtime_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        db_name = str(payload.get("mongodb_db_name") or "").strip()
        if db_name.startswith("simlab_live_"):
            return db_name
    for runtime_path in runtime_files:
        try:
            payload = json.loads(runtime_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        db_name = str(payload.get("mongodb_db_name") or "").strip()
        if db_name:
            return db_name
    return "simlab_live_shared"


def _serialize_doc(document: dict[str, Any]) -> dict[str, Any]:
    return {key: _json_default(value) for key, value in dict(document or {}).items() if key != "_id"}


def _json_default(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _guess_media_type(message_type: str, path: Path) -> str:
    suffix = path.suffix.lower()
    if message_type == "image":
        return "image/svg+xml" if suffix == ".svg" else "image/png"
    if message_type == "audio":
        return "audio/ogg"
    if message_type == "video":
        return "video/mp4"
    if message_type == "document":
        return "application/pdf" if suffix == ".pdf" else "text/plain"
    if message_type == "sticker":
        return "image/webp"
    return "application/octet-stream"


if __name__ == "__main__":
    raise SystemExit(main())
