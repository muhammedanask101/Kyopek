from __future__ import annotations

import argparse
import base64
import json
import shlex
from pathlib import Path

from simlab.live_common import http_json, load_runtime, tail_jsonl


HELP_TEXT = """Commands
  help
  exit
  status
  tail
  llm
  send <message>
  send-voice <transcript>
  send-media <image|audio|document|video|sticker> <path> [caption]
  reviews
  clients
  conversation <phone>
  decision <agreement_id> <approve|counter|reject> [message] [terms_json]
  change-order-decision <change_order_id> <approve|counter|reject> [message] [terms_json]
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Provider-side live CLI for a running SimLab live session.")
    parser.add_argument("--session-label", default="live_system")
    args = parser.parse_args(argv)
    runtime = load_runtime(args.session_label)
    interfaces_dir = Path(runtime["interfaces_dir"])
    print(f"Provider CLI connected to {runtime['app_base_url']}")
    print(HELP_TEXT)
    while True:
        try:
            raw = input("provider> ").strip()
        except EOFError:
            break
        if not raw:
            continue
        if raw in {"exit", "quit"}:
            break
        if raw == "help":
            print(HELP_TEXT)
            continue
        try:
            _handle_command(runtime, interfaces_dir, raw)
        except Exception as exc:
            print(f"ERROR: {exc}")
    return 0


def _handle_command(runtime: dict, interfaces_dir: Path, raw: str) -> None:
    if raw == "status":
        status_code, body = http_json(f"{runtime['app_base_url']}/health")
        print(json.dumps({"app_status": status_code, "app_body": body, "session_dir": runtime["session_dir"]}, indent=2))
        return
    if raw == "tail":
        _print_rows(tail_jsonl(interfaces_dir / "provider_workspace.jsonl"))
        _print_rows(tail_jsonl(interfaces_dir / "provider_whatsapp.jsonl"))
        return
    if raw == "llm":
        _print_rows(tail_jsonl(interfaces_dir / "openai_chat.jsonl"))
        _print_rows(tail_jsonl(interfaces_dir / "openai_planner.jsonl"))
        return
    if raw.startswith("send "):
        text = raw[len("send ") :].strip()
        status_code, body = http_json(f"{runtime['mock_base_url']}/simlab/inbound/provider", method="POST", payload={"text": text})
        print(json.dumps({"status_code": status_code, "body": body}, indent=2))
        return
    if raw.startswith("send-voice "):
        transcript = raw[len("send-voice ") :].strip()
        status_code, body = http_json(
            f"{runtime['mock_base_url']}/simlab/inbound/provider",
            method="POST",
            payload={"message_type": "audio", "transcript": transcript, "text": transcript, "mime_type": "audio/ogg", "filename": "provider-note.ogg"},
        )
        print(json.dumps({"status_code": status_code, "body": body}, indent=2))
        return
    if raw.startswith("send-media "):
        parts = raw.split(maxsplit=3)
        if len(parts) < 3:
            raise ValueError("send-media requires a type and file path.")
        message_type = parts[1].strip().lower()
        media_path = Path(parts[2]).expanduser()
        caption = parts[3].strip() if len(parts) > 3 else ""
        if not media_path.exists():
            raise ValueError(f"File not found: {media_path}")
        payload = {
            "message_type": message_type,
            "caption": caption,
            "filename": media_path.name,
            "mime_type": _guess_media_type(message_type, media_path),
            "media_content_b64": base64.b64encode(media_path.read_bytes()).decode("utf-8"),
        }
        status_code, body = http_json(f"{runtime['mock_base_url']}/simlab/inbound/provider", method="POST", payload=payload)
        print(json.dumps({"status_code": status_code, "body": body}, indent=2))
        return
    token = _login_access_token(runtime)
    if raw == "reviews":
        status_code, body = http_json(
            f"{runtime['app_base_url']}/api/business/provider-reviews",
            headers={"Authorization": f"Bearer {token}"},
        )
        print(json.dumps({"status_code": status_code, "body": body}, indent=2, default=str))
        return
    if raw == "clients":
        status_code, body = http_json(
            f"{runtime['app_base_url']}/api/business/clients",
            headers={"Authorization": f"Bearer {token}"},
        )
        print(json.dumps({"status_code": status_code, "body": body}, indent=2, default=str))
        return
    if raw.startswith("conversation "):
        phone = raw[len("conversation ") :].strip()
        status_code, body = http_json(
            f"{runtime['app_base_url']}/api/business/clients/{phone}",
            headers={"Authorization": f"Bearer {token}"},
        )
        print(json.dumps({"status_code": status_code, "body": body}, indent=2, default=str))
        return
    if raw.startswith("decision "):
        _decision_request(runtime, token, raw, change_order=False)
        return
    if raw.startswith("change-order-decision "):
        _decision_request(runtime, token, raw, change_order=True)
        return
    raise ValueError("Unknown command. Use `help`.")


def _decision_request(runtime: dict, token: str, raw: str, *, change_order: bool) -> None:
    prefix = "change-order-decision " if change_order else "decision "
    parts = shlex.split(raw[len(prefix) :].strip())
    if len(parts) < 2:
        raise ValueError("Decision command requires id and decision.")
    entity_id = parts[0]
    decision = parts[1]
    message = parts[2] if len(parts) > 2 else ""
    terms = {}
    if len(parts) > 3 and parts[3].strip():
        terms = dict(json.loads(parts[3]))
    path = (
        f"{runtime['app_base_url']}/api/business/change-orders/{entity_id}/decision"
        if change_order
        else f"{runtime['app_base_url']}/api/business/agreements/{entity_id}/provider-decision"
    )
    status_code, body = http_json(
        path,
        method="POST",
        payload={"decision": decision, "message": message, "terms": terms or None},
        headers={"Authorization": f"Bearer {token}"},
    )
    print(json.dumps({"status_code": status_code, "body": body}, indent=2, default=str))


def _login_access_token(runtime: dict) -> str:
    status_code, body = http_json(
        f"{runtime['app_base_url']}/api/auth/login",
        method="POST",
        payload={"email": runtime["admin_email"], "password": runtime["admin_password"]},
    )
    if status_code != 200:
        raise RuntimeError(f"Login failed: {status_code} {body}")
    data = dict((body or {}).get("data") or {})
    token = str(data.get("access_token") or "")
    if not token:
        raise RuntimeError("Login succeeded but no access token was returned.")
    return token


def _print_rows(rows: list[dict]) -> None:
    if not rows:
        print("(empty)")
        return
    for row in rows:
        print(json.dumps(row, ensure_ascii=True, default=str))


def _guess_media_type(message_type: str, path: Path) -> str:
    suffix = path.suffix.lower()
    if message_type == "image":
        return "image/svg+xml" if suffix == ".svg" else "image/png"
    if message_type == "audio":
        return "audio/ogg"
    if message_type == "video":
        return "video/mp4"
    if message_type == "sticker":
        return "image/webp"
    if message_type == "document":
        return "application/pdf" if suffix == ".pdf" else "text/plain"
    return "application/octet-stream"


if __name__ == "__main__":
    raise SystemExit(main())
