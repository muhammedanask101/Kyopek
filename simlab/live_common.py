from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from app.services.messaging.utils import normalize_phone, to_meta_recipient


LIVE_ROOT = Path("simlab") / "live"


def runtime_path(session_label: str) -> Path:
    return LIVE_ROOT / session_label / "runtime.json"


def load_runtime(session_label: str) -> dict[str, Any]:
    path = runtime_path(session_label)
    if not path.exists():
        raise FileNotFoundError(f"No live SimLab session found for {session_label!r}.")
    return json.loads(path.read_text(encoding="utf-8"))


def save_runtime(session_label: str, payload: dict[str, Any]) -> Path:
    path = runtime_path(session_label)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
) -> tuple[int, Any]:
    encoded = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=encoded,
        method=method.upper(),
        headers={"Content-Type": "application/json", **dict(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="ignore")
            return int(getattr(response, "status", 200)), _parse_json_body(body)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        return int(exc.code), _parse_json_body(body)
    except urllib.error.URLError as exc:
        return 0, {"error": str(exc.reason)}


def http_text(url: str, *, timeout: int = 10) -> tuple[int, str]:
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(getattr(response, "status", 200)), response.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="ignore")
    except urllib.error.URLError as exc:
        return 0, str(exc.reason)


def make_meta_webhook_payload(
    *,
    from_phone: str,
    to_phone: str,
    text: str,
    message_id: str,
    message_type: str = "text",
    profile_name: str = "SimLab User",
    attachment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_from = to_meta_recipient(from_phone)
    normalized_to = to_meta_recipient(to_phone)
    message_payload = {"from": normalized_from, "id": message_id, "type": message_type}
    attachment_payload = dict(attachment or {})
    if message_type == "text":
        message_payload["text"] = {"body": text}
    elif message_type in {"image", "audio", "video", "document", "sticker"}:
        message_payload[message_type] = {
            "id": str(attachment_payload.get("media_id") or ""),
            "mime_type": str(attachment_payload.get("mime_type") or ""),
            "caption": str(attachment_payload.get("caption") or text or ""),
            "filename": str(attachment_payload.get("filename") or ""),
            "voice": bool(attachment_payload.get("voice", False)),
        }
    elif message_type == "location":
        message_payload["location"] = {
            "latitude": attachment_payload.get("latitude"),
            "longitude": attachment_payload.get("longitude"),
            "name": str(attachment_payload.get("name") or ""),
            "address": str(attachment_payload.get("address") or ""),
        }
    elif message_type == "contacts":
        message_payload["contacts"] = list(attachment_payload.get("contacts") or [])
    elif message_type == "reaction":
        message_payload["reaction"] = {
            "message_id": str(attachment_payload.get("message_id") or ""),
            "emoji": str(attachment_payload.get("emoji") or ""),
        }
    else:
        message_payload[message_type] = dict(attachment_payload)
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "simlab-live-entry",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": normalized_to,
                                "phone_number_id": "simlab-live-phone-id",
                            },
                            "contacts": [{"wa_id": normalized_from, "profile": {"name": profile_name}}],
                            "messages": [message_payload],
                        },
                    }
                ],
            }
        ],
    }


def message_id(prefix: str = "wamid.live") -> str:
    from uuid import uuid4

    return f"{prefix}.{uuid4().hex[:12]}"


def tail_jsonl(path: Path, *, limit: int = 12) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            rows.append(json.loads(line))
        except Exception:
            rows.append({"raw": line})
    return rows


def encode_query(params: dict[str, Any]) -> str:
    clean = {key: value for key, value in params.items() if value not in ("", None)}
    return urllib.parse.urlencode(clean)


def normalize_session_phone(number: str) -> str:
    return normalize_phone(number)


def _parse_json_body(body: str) -> Any:
    text = str(body or "").strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except Exception:
        return {"raw": text}
