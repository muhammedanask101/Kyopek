from __future__ import annotations

import json
import mimetypes
import urllib.error
import urllib.request
from typing import Any, Dict, List

from app.core.settings import get_settings
from app.services.resilience import get_resilient_caller


def call_openai_chat(messages: List[Dict[str, str]], *, json_mode: bool, temperature: float, tier: str) -> dict[str, Any]:
    settings = get_settings()
    model = settings.openai_models.get("strong" if tier in {"smart", "strong"} else tier, settings.openai_models["balanced"])
    payload: Dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    request = urllib.request.Request(
        settings.openai_api_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {settings.openai_api_key}", "Content-Type": "application/json"},
        method="POST",
    )

    def _request() -> dict[str, Any]:
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"OpenAI request failed: {exc.code} {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"OpenAI request failed: {exc.reason}") from exc
        return {
            "provider": "openai",
            "model": model,
            "content": data["choices"][0]["message"]["content"].strip(),
        }

    return get_resilient_caller("openai-chat", max_retries=2).call(_request)


def call_openai_multimodal_chat(messages: List[Dict[str, Any]], *, json_mode: bool, temperature: float, tier: str) -> dict[str, Any]:
    settings = get_settings()
    model = settings.openai_models.get("strong" if tier in {"smart", "strong"} else tier, settings.openai_models["balanced"])
    payload: Dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    request = urllib.request.Request(
        settings.openai_api_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {settings.openai_api_key}", "Content-Type": "application/json"},
        method="POST",
    )

    def _request() -> dict[str, Any]:
        try:
            with urllib.request.urlopen(request, timeout=35) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"OpenAI multimodal request failed: {exc.code} {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"OpenAI multimodal request failed: {exc.reason}") from exc
        return {
            "provider": "openai",
            "model": model,
            "content": data["choices"][0]["message"]["content"].strip(),
        }

    return get_resilient_caller("openai-multimodal-chat", max_retries=2).call(_request)


def call_openai_audio_transcription(*, filename: str, content_type: str, data: bytes, prompt: str = "", language: str = "") -> dict[str, Any]:
    settings = get_settings()
    boundary = "----WhappersAudioBoundary7d9f"
    safe_filename = filename or f"audio{mimetypes.guess_extension(content_type or '') or '.bin'}"
    fields: list[bytes] = []

    def _add_field(name: str, value: str) -> None:
        fields.append(f"--{boundary}\r\n".encode("utf-8"))
        fields.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        fields.append(value.encode("utf-8"))
        fields.append(b"\r\n")

    _add_field("model", settings.openai_audio_model)
    if prompt.strip():
        _add_field("prompt", prompt.strip())
    if language.strip():
        _add_field("language", language.strip())

    fields.append(f"--{boundary}\r\n".encode("utf-8"))
    fields.append(
        (
            f'Content-Disposition: form-data; name="file"; filename="{safe_filename}"\r\n'
            f"Content-Type: {content_type or 'application/octet-stream'}\r\n\r\n"
        ).encode("utf-8")
    )
    fields.append(data)
    fields.append(b"\r\n")
    fields.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(fields)

    request = urllib.request.Request(
        settings.openai_audio_api_url,
        data=body,
        headers={"Authorization": f"Bearer {settings.openai_api_key}", "Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )

    def _request() -> dict[str, Any]:
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"OpenAI transcription failed: {exc.code} {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"OpenAI transcription failed: {exc.reason}") from exc
        return {
            "provider": "openai",
            "model": settings.openai_audio_model,
            "text": str(payload.get("text") or "").strip(),
            "raw": payload,
        }

    return get_resilient_caller("openai-audio-transcription", max_retries=1).call(_request)


def call_openai_planner_tool(messages: List[Dict[str, str]], *, tier: str) -> dict[str, Any]:
    settings = get_settings()
    model = settings.openai_models.get("strong" if tier in {"smart", "strong"} else tier, settings.openai_models["balanced"])
    tool_schema = {
        "type": "function",
        "function": {
            "name": "plan_agent_step",
            "description": "Choose the next deterministic tool call or direct response for the commerce agent.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "thought": {"type": "string"},
                    "action": {"type": "string"},
                    "message": {"type": "string"},
                    "confidence": {"type": "number"},
                    "uncertainty": {"type": "number"},
                    "arguments": {"type": "object"},
                    "plan_steps": {"type": "array", "items": {"type": "object"}},
                    "goal": {"type": "object"},
                },
                "required": ["action", "arguments", "message", "confidence", "uncertainty"],
            },
        },
    }
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.1,
        "tools": [tool_schema],
        "tool_choice": {"type": "function", "function": {"name": "plan_agent_step"}},
    }
    request = urllib.request.Request(
        settings.openai_api_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {settings.openai_api_key}", "Content-Type": "application/json"},
        method="POST",
    )

    def _request() -> dict[str, Any]:
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"OpenAI planner tool failed: {exc.code} {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"OpenAI planner tool failed: {exc.reason}") from exc
        message = data["choices"][0]["message"]
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            raise RuntimeError("Planner returned no tool call.")
        arguments = json.loads(tool_calls[0]["function"]["arguments"])
        arguments["provider"] = "openai"
        arguments["model"] = model
        return arguments

    return get_resilient_caller("openai-planner", max_retries=2).call(_request)
