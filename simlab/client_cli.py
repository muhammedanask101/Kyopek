from __future__ import annotations

import argparse
import base64
import json
import re
from pathlib import Path

from simlab.live_common import http_json, load_runtime, tail_jsonl


DEFAULT_SIGNATURE_DATA_URL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ycukAAAAASUVORK5CYII="


HELP_TEXT = """Commands
  help
  exit
  status
  send <message>
  send-voice <transcript>
  send-media <image|audio|document|video|sticker> <path> [caption]
  send-location <lat> <lng> [name] [address]
  tail
  llm
  links
  contract <agreement_id> <token>
  sign-contract <agreement_id> <token> [signer_name]
  change-order <change_order_id> <token>
  sign-change-order <change_order_id> <token> [signer_name]
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Client-side live CLI for a running SimLab live session.")
    parser.add_argument("--session-label", default="live_system")
    args = parser.parse_args(argv)
    runtime = load_runtime(args.session_label)
    interfaces_dir = Path(runtime["interfaces_dir"])
    print(f"Client CLI connected to {runtime['mock_base_url']}")
    print(HELP_TEXT)
    while True:
        try:
            raw = input("client> ").strip()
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
        print(json.dumps({"app_status": status_code, "app_body": body, "mock_base_url": runtime["mock_base_url"]}, indent=2))
        return
    if raw.startswith("send "):
        text = raw[len("send ") :].strip()
        status_code, body = http_json(f"{runtime['mock_base_url']}/simlab/inbound/client", method="POST", payload={"text": text})
        print(json.dumps({"status_code": status_code, "body": body}, indent=2))
        return
    if raw.startswith("send-voice "):
        transcript = raw[len("send-voice ") :].strip()
        status_code, body = http_json(
            f"{runtime['mock_base_url']}/simlab/inbound/client",
            method="POST",
            payload={"message_type": "audio", "transcript": transcript, "text": transcript, "mime_type": "audio/ogg", "filename": "voice-note.ogg"},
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
        status_code, body = http_json(f"{runtime['mock_base_url']}/simlab/inbound/client", method="POST", payload=payload)
        print(json.dumps({"status_code": status_code, "body": body}, indent=2))
        return
    if raw.startswith("send-location "):
        parts = raw.split(maxsplit=4)
        if len(parts) < 3:
            raise ValueError("send-location requires latitude and longitude.")
        payload = {
            "message_type": "location",
            "location": {
                "latitude": float(parts[1]),
                "longitude": float(parts[2]),
                "name": parts[3] if len(parts) > 3 else "Shared location",
                "address": parts[4] if len(parts) > 4 else "",
            },
        }
        status_code, body = http_json(f"{runtime['mock_base_url']}/simlab/inbound/client", method="POST", payload=payload)
        print(json.dumps({"status_code": status_code, "body": body}, indent=2))
        return
    if raw == "tail":
        _print_rows(tail_jsonl(interfaces_dir / "customer_whatsapp.jsonl"))
        return
    if raw == "llm":
        _print_rows(tail_jsonl(interfaces_dir / "openai_chat.jsonl"))
        _print_rows(tail_jsonl(interfaces_dir / "openai_planner.jsonl"))
        return
    if raw == "links":
        rows = tail_jsonl(interfaces_dir / "customer_whatsapp.jsonl", limit=80)
        links: list[str] = []
        for row in rows:
            text = str(row.get("text") or "")
            links.extend(re.findall(r"https?://\S+", text))
        print(json.dumps({"links": links}, indent=2))
        return
    if raw.startswith("contract "):
        _, agreement_id, token = raw.split(maxsplit=2)
        status_code, body = http_json(f"{runtime['mock_base_url']}/public/contract/{agreement_id}?token={token}", method="GET")
        print(json.dumps({"status_code": status_code, "body": body}, indent=2, default=str))
        return
    if raw.startswith("sign-contract "):
        parts = raw.split(maxsplit=3)
        if len(parts) < 3:
            raise ValueError("sign-contract requires agreement_id and token.")
        signer_name = parts[3] if len(parts) > 3 else "SimLab Client"
        status_code, body = http_json(
            f"{runtime['mock_base_url']}/public/contract/{parts[1]}/sign",
            method="POST",
            payload={
                "token": parts[2],
                "signer_name": signer_name,
                "signature_data_url": DEFAULT_SIGNATURE_DATA_URL,
            },
        )
        print(json.dumps({"status_code": status_code, "body": body}, indent=2, default=str))
        return
    if raw.startswith("change-order "):
        _, change_order_id, token = raw.split(maxsplit=2)
        status_code, body = http_json(f"{runtime['mock_base_url']}/public/change-order/{change_order_id}?token={token}", method="GET")
        print(json.dumps({"status_code": status_code, "body": body}, indent=2, default=str))
        return
    if raw.startswith("sign-change-order "):
        parts = raw.split(maxsplit=3)
        if len(parts) < 3:
            raise ValueError("sign-change-order requires change_order_id and token.")
        signer_name = parts[3] if len(parts) > 3 else "SimLab Client"
        status_code, body = http_json(
            f"{runtime['mock_base_url']}/public/change-order/{parts[1]}/sign",
            method="POST",
            payload={
                "token": parts[2],
                "signer_name": signer_name,
                "signature_data_url": DEFAULT_SIGNATURE_DATA_URL,
            },
        )
        print(json.dumps({"status_code": status_code, "body": body}, indent=2, default=str))
        return
    raise ValueError("Unknown command. Use `help`.")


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
