from __future__ import annotations

import hashlib
import json
from base64 import b64decode
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from simlab.fake_external import FakeLLMService, FakeMetaProvider


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append_jsonl(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, default=str) + "\n")


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return dict(json.loads(path.read_text(encoding="utf-8")))
    except Exception:
        return {}


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


@dataclass
class SessionInterfaceStore:
    session_dir: Path
    customer_phone: str
    provider_phone: str
    business_phone: str

    def __post_init__(self) -> None:
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self._write_manifest()

    @property
    def manifest_path(self) -> Path:
        return self.session_dir / "manifest.json"

    @property
    def customer_log_path(self) -> Path:
        return self.session_dir / "customer_whatsapp.jsonl"

    @property
    def provider_whatsapp_log_path(self) -> Path:
        return self.session_dir / "provider_whatsapp.jsonl"

    @property
    def provider_workspace_log_path(self) -> Path:
        return self.session_dir / "provider_workspace.jsonl"

    @property
    def openai_chat_log_path(self) -> Path:
        return self.session_dir / "openai_chat.jsonl"

    @property
    def openai_planner_log_path(self) -> Path:
        return self.session_dir / "openai_planner.jsonl"

    @property
    def response_plan_path(self) -> Path:
        return self.session_dir / "openai_response_plan.json"

    @property
    def media_dir(self) -> Path:
        return self.session_dir / "media"

    @property
    def media_index_path(self) -> Path:
        return self.session_dir / "media_index.json"

    def paths_manifest(self) -> dict[str, str]:
        return {
            "session_dir": str(self.session_dir),
            "customer_whatsapp_log": str(self.customer_log_path),
            "provider_whatsapp_log": str(self.provider_whatsapp_log_path),
            "provider_workspace_log": str(self.provider_workspace_log_path),
            "openai_chat_log": str(self.openai_chat_log_path),
            "openai_planner_log": str(self.openai_planner_log_path),
            "openai_response_plan": str(self.response_plan_path),
            "media_dir": str(self.media_dir),
            "media_index": str(self.media_index_path),
        }

    def _write_manifest(self) -> None:
        manifest = {
            "generated_at": _now_iso(),
            "customer_phone": self.customer_phone,
            "provider_phone": self.provider_phone,
            "business_phone": self.business_phone,
            "paths": self.paths_manifest(),
            "notes": {
                "customer_interface": "Customer-side mock WhatsApp conversation log.",
                "provider_whatsapp_interface": "Provider-side WhatsApp notifications sent by the system.",
                "provider_workspace_interface": "Provider workspace decisions and queue-style events.",
                "openai_chat_interface": "OpenAI-style chat requests and responses emitted by SimLab.",
                "openai_response_plan": "Optional operator-authored response overrides. Keys: chat, planner.",
                "media_interface": "Session-scoped Meta-style media registry used by the live mock API.",
            },
        }
        self.manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    def log_customer_event(self, *, direction: str, phone: str, text: str, metadata: dict[str, Any] | None = None) -> None:
        _append_jsonl(
            self.customer_log_path,
            {
                "at": _now_iso(),
                "direction": direction,
                "phone": phone,
                "business_phone": self.business_phone,
                "text": text,
                "metadata": dict(metadata or {}),
            },
        )

    def log_provider_whatsapp_event(self, *, direction: str, phone: str, text: str, metadata: dict[str, Any] | None = None) -> None:
        _append_jsonl(
            self.provider_whatsapp_log_path,
            {
                "at": _now_iso(),
                "direction": direction,
                "phone": phone,
                "business_phone": self.business_phone,
                "text": text,
                "metadata": dict(metadata or {}),
            },
        )

    def log_provider_workspace_event(self, *, action: str, detail: str, payload: dict[str, Any] | None = None) -> None:
        _append_jsonl(
            self.provider_workspace_log_path,
            {
                "at": _now_iso(),
                "action": action,
                "detail": detail,
                "payload": dict(payload or {}),
            },
        )

    def next_planned_response(self, kind: str) -> Any:
        plan = _read_json(self.response_plan_path)
        queue = list(plan.get(kind) or [])
        if not queue:
            return None
        next_item = queue.pop(0)
        plan[kind] = queue
        self.response_plan_path.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        return next_item

    def register_media(
        self,
        *,
        media_id: str,
        mime_type: str,
        filename: str,
        content: bytes,
        caption: str = "",
        transcript: str = "",
        label: str = "",
        source_phone: str = "",
    ) -> dict[str, Any]:
        self.media_dir.mkdir(parents=True, exist_ok=True)
        safe_name = filename.strip() or f"{media_id}.bin"
        target = self.media_dir / f"{media_id}_{safe_name}"
        target.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        index = _read_json(self.media_index_path)
        index[media_id] = {
            "media_id": media_id,
            "mime_type": mime_type.strip() or "application/octet-stream",
            "filename": safe_name,
            "path": str(target),
            "sha256": digest,
            "size": len(content),
            "caption": caption,
            "transcript": transcript,
            "label": label,
            "source_phone": source_phone,
            "created_at": _now_iso(),
        }
        _write_json(self.media_index_path, index)
        return dict(index[media_id])

    def register_media_from_base64(
        self,
        *,
        media_id: str,
        mime_type: str,
        filename: str,
        content_b64: str,
        caption: str = "",
        transcript: str = "",
        label: str = "",
        source_phone: str = "",
    ) -> dict[str, Any]:
        return self.register_media(
            media_id=media_id,
            mime_type=mime_type,
            filename=filename,
            content=b64decode(content_b64.encode("utf-8")),
            caption=caption,
            transcript=transcript,
            label=label,
            source_phone=source_phone,
        )

    def get_media(self, media_id: str) -> dict[str, Any]:
        return dict((_read_json(self.media_index_path) or {}).get(media_id) or {})


@dataclass
class CodexMetaProvider(FakeMetaProvider):
    interface_store: SessionInterfaceStore | None = None
    customer_phone: str = ""
    provider_phone: str = ""

    def send_text(self, to: str, text: str, from_number: str = "") -> Dict[str, Any]:
        result = super().send_text(to=to, text=text, from_number=from_number)
        if not self.interface_store:
            return result
        metadata = {"message_id": result.get("message_id", ""), "provider": result.get("provider", "")}
        if str(to) == str(self.customer_phone):
            self.interface_store.log_customer_event(direction="outbound", phone=to, text=text, metadata=metadata)
        elif str(to) == str(self.provider_phone):
            self.interface_store.log_provider_whatsapp_event(direction="outbound", phone=to, text=text, metadata=metadata)
        else:
            self.interface_store.log_provider_workspace_event(
                action="outbound_message",
                detail=text,
                payload={"to": to, "from": from_number, **metadata},
            )
        return result

    def download_media(self, media_id: str) -> Dict[str, Any]:
        if not self.interface_store:
            return {}
        media = self.interface_store.get_media(media_id)
        if not media:
            return {}
        path = Path(str(media.get("path") or ""))
        if not path.exists():
            return {}
        return {
            "media_id": media_id,
            "content_type": str(media.get("mime_type") or "application/octet-stream"),
            "data": path.read_bytes(),
            "metadata": media,
        }


@dataclass
class CodexLLMService(FakeLLMService):
    interface_store: SessionInterfaceStore | None = None
    strict: bool = False
    chat_request_count: int = 0
    planner_request_count: int = 0

    def call_llm(self, messages: list[dict[str, str]], *, json_mode: bool = False, temperature: float = 0.2, tier: str = "balanced") -> str:
        self.chat_request_count += 1
        request_id = f"chat_{self.chat_request_count}"
        if self.interface_store:
            _append_jsonl(
                self.interface_store.openai_chat_log_path,
                {
                    "at": _now_iso(),
                    "request_id": request_id,
                    "phase": "request",
                    "provider": "codex-openai-mock",
                    "json_mode": json_mode,
                    "temperature": temperature,
                    "tier": tier,
                    "messages": messages,
                },
            )
            planned = self.interface_store.next_planned_response("chat")
            if planned is not None:
                response_text = str(planned)
                _append_jsonl(
                    self.interface_store.openai_chat_log_path,
                    {
                        "at": _now_iso(),
                        "request_id": request_id,
                        "phase": "response",
                        "provider": "codex-openai-mock",
                        "response_source": "operator_plan",
                        "content": response_text,
                    },
                )
                return response_text
        if self.strict:
            raise RuntimeError("Codex LLM mock is in strict mode and no planned chat response was available.")
        response_text = super().call_llm(messages, json_mode=json_mode, temperature=temperature, tier=tier)
        if self.interface_store:
            _append_jsonl(
                self.interface_store.openai_chat_log_path,
                {
                    "at": _now_iso(),
                    "request_id": request_id,
                    "phase": "response",
                    "provider": "codex-openai-mock",
                    "response_source": "deterministic_fallback",
                    "content": response_text,
                },
            )
        return response_text

    def call_agent_llm(self, messages: list[dict[str, str]], *, tier: str = "balanced", second_pass: bool = False) -> Dict[str, Any]:
        self.planner_request_count += 1
        request_id = f"planner_{self.planner_request_count}"
        if self.interface_store:
            _append_jsonl(
                self.interface_store.openai_planner_log_path,
                {
                    "at": _now_iso(),
                    "request_id": request_id,
                    "phase": "request",
                    "provider": "codex-openai-mock",
                    "tier": tier,
                    "second_pass": second_pass,
                    "messages": messages,
                },
            )
            planned = self.interface_store.next_planned_response("planner")
            if isinstance(planned, dict):
                payload = dict(planned)
                payload.setdefault("provider", "codex-openai-mock")
                payload.setdefault("model", "operator_plan")
                _append_jsonl(
                    self.interface_store.openai_planner_log_path,
                    {
                        "at": _now_iso(),
                        "request_id": request_id,
                        "phase": "response",
                        "provider": "codex-openai-mock",
                        "response_source": "operator_plan",
                        "payload": payload,
                    },
                )
                return payload
        if self.strict:
            raise RuntimeError("Codex LLM mock is in strict mode and no planned planner response was available.")
        payload = super().call_agent_llm(messages, tier=tier, second_pass=second_pass)
        if self.interface_store:
            _append_jsonl(
                self.interface_store.openai_planner_log_path,
                {
                    "at": _now_iso(),
                    "request_id": request_id,
                    "phase": "response",
                    "provider": "codex-openai-mock",
                    "response_source": "deterministic_fallback",
                    "payload": payload,
                },
            )
        return payload
