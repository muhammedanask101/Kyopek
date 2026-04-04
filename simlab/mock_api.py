from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.responses import Response

from simlab.codex_mocks import CodexLLMService, SessionInterfaceStore
from simlab.live_common import http_json, make_meta_webhook_payload, message_id


class InboundMessagePayload(BaseModel):
    text: str = ""
    message_type: str = "text"
    caption: str = ""
    filename: str = ""
    mime_type: str = ""
    media_content_b64: str = ""
    transcript: str = ""
    profile_name: str = "SimLab User"
    location: dict[str, Any] | None = None
    contacts: list[dict[str, Any]] = []
    reaction: dict[str, Any] | None = None


class ContractSignPayload(BaseModel):
    token: str
    signer_name: str
    signature_data_url: str


def create_app() -> FastAPI:
    session_dir = Path(os.environ["SIMLAB_SESSION_DIR"]).resolve()
    app_base_url = str(os.environ["SIMLAB_APP_BASE_URL"]).rstrip("/")
    customer_phone = str(os.environ["SIMLAB_CUSTOMER_PHONE"])
    provider_phone = str(os.environ["SIMLAB_PROVIDER_PHONE"])
    business_phone = str(os.environ["SIMLAB_BUSINESS_PHONE"])
    strict_llm_mock = str(os.environ.get("SIMLAB_STRICT_LLM_MOCK", "")).strip().lower() in {"1", "true", "yes", "on"}

    store = SessionInterfaceStore(
        session_dir=session_dir,
        customer_phone=customer_phone,
        provider_phone=provider_phone,
        business_phone=business_phone,
    )
    llm = CodexLLMService(interface_store=store, strict=strict_llm_mock)

    api = FastAPI(title="SimLab Mock API", version="1.0.0")

    @api.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "session_dir": str(session_dir),
            "app_base_url": app_base_url,
            "strict_llm_mock": strict_llm_mock,
        }

    @api.post("/v1/chat/completions")
    def openai_chat_completions(payload: dict[str, Any]) -> dict[str, Any]:
        messages = list(payload.get("messages") or [])
        model = str(payload.get("model") or "simlab-openai")
        json_mode = bool(((payload.get("response_format") or {}).get("type") or "") == "json_object")
        tools = list(payload.get("tools") or [])
        if tools:
            planner_payload = llm.call_agent_llm(messages, tier=_infer_tier(model))
            return {
                "id": f"chatcmpl_{message_id('simlab')}",
                "object": "chat.completion",
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_simlab_plan",
                                    "type": "function",
                                    "function": {
                                        "name": "plan_agent_step",
                                        "arguments": json.dumps(planner_payload),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
            }
        content = llm.call_llm(
            messages,
            json_mode=json_mode,
            temperature=float(payload.get("temperature") or 0.2),
            tier=_infer_tier(model),
        )
        return {
            "id": f"chatcmpl_{message_id('simlab')}",
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
        }

    @api.post("/v1/audio/transcriptions")
    async def openai_audio_transcriptions(request: Request) -> dict[str, Any]:
        body = await request.body()
        transcript = _extract_transcript_from_multipart(body)
        return {"text": transcript or "SimLab audio transcription placeholder."}

    @api.get("/meta/{version}/{media_id}")
    def meta_media_metadata(version: str, media_id: str) -> dict[str, Any]:
        media = store.get_media(media_id)
        if not media:
            raise HTTPException(status_code=404, detail="Unknown mock media id.")
        return {
            "id": media_id,
            "url": f"{mock_public_base()}/meta/media/{media_id}",
            "mime_type": str(media.get("mime_type") or "application/octet-stream"),
            "sha256": str(media.get("sha256") or ""),
            "file_size": int(media.get("size") or 0),
        }

    @api.get("/meta/media/{media_id}")
    def meta_media_download(media_id: str) -> Response:
        media = store.get_media(media_id)
        if not media:
            raise HTTPException(status_code=404, detail="Unknown mock media id.")
        path = Path(str(media.get("path") or ""))
        if not path.exists():
            raise HTTPException(status_code=404, detail="Mock media file missing.")
        return Response(content=path.read_bytes(), media_type=str(media.get("mime_type") or "application/octet-stream"))

    @api.post("/meta/{version}/{phone_number_id}/messages")
    def meta_send_message(version: str, phone_number_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        to_digits = str(payload.get("to") or "").strip()
        text = str(((payload.get("text") or {}).get("body") or "")).strip()
        normalized_to = f"whatsapp:+{to_digits.lstrip('+')}" if to_digits else ""
        metadata = {
            "version": version,
            "phone_number_id": phone_number_id,
            "message_id": message_id("wamid.mock"),
        }
        if normalized_to == customer_phone:
            store.log_customer_event(direction="outbound", phone=normalized_to, text=text, metadata=metadata)
        elif normalized_to == provider_phone:
            store.log_provider_whatsapp_event(direction="outbound", phone=normalized_to, text=text, metadata=metadata)
        else:
            store.log_provider_workspace_event(action="outbound_meta_message", detail=text, payload={"to": normalized_to, **metadata})
        return {"messages": [{"id": metadata["message_id"]}], "contacts": [{"wa_id": to_digits.lstrip("+")}]}

    @api.post("/simlab/inbound/client")
    def inbound_client(payload: InboundMessagePayload) -> dict[str, Any]:
        store.log_customer_event(direction="inbound", phone=customer_phone, text=payload.text or payload.caption, metadata={"message_type": payload.message_type})
        status_code, body = http_json(
            f"{app_base_url}/webhook/whatsapp",
            method="POST",
            payload=make_meta_webhook_payload(
                from_phone=customer_phone,
                to_phone=business_phone,
                text=payload.text,
                message_id=message_id("wamid.client"),
                message_type=str(payload.message_type or "text"),
                profile_name=str(payload.profile_name or "SimLab Customer"),
                attachment=_build_attachment_payload(store, payload, source_phone=customer_phone),
            ),
        )
        if status_code >= 400:
            raise HTTPException(status_code=status_code, detail=str(body))
        return {"success": True, "app_status": status_code}

    @api.post("/simlab/inbound/provider")
    def inbound_provider(payload: InboundMessagePayload) -> dict[str, Any]:
        store.log_provider_whatsapp_event(direction="inbound", phone=provider_phone, text=payload.text or payload.caption, metadata={"message_type": payload.message_type})
        status_code, body = http_json(
            f"{app_base_url}/webhook/whatsapp",
            method="POST",
            payload=make_meta_webhook_payload(
                from_phone=provider_phone,
                to_phone=business_phone,
                text=payload.text,
                message_id=message_id("wamid.provider"),
                message_type=str(payload.message_type or "text"),
                profile_name=str(payload.profile_name or "SimLab Provider"),
                attachment=_build_attachment_payload(store, payload, source_phone=provider_phone),
            ),
        )
        if status_code >= 400:
            raise HTTPException(status_code=status_code, detail=str(body))
        return {"success": True, "app_status": status_code}

    @api.get("/public/contract/{agreement_id}")
    def public_contract(agreement_id: str, token: str = "") -> JSONResponse:
        status_code, body = http_json(f"{app_base_url}/api/contracts/{agreement_id}?token={token}", method="GET")
        return JSONResponse(status_code=status_code, content=body)

    @api.post("/public/contract/{agreement_id}/sign")
    def sign_public_contract(agreement_id: str, payload: ContractSignPayload) -> JSONResponse:
        status_code, body = http_json(
            f"{app_base_url}/api/contracts/{agreement_id}/sign",
            method="POST",
            payload=payload.model_dump(),
        )
        return JSONResponse(status_code=status_code, content=body)

    @api.get("/public/change-order/{change_order_id}")
    def public_change_order(change_order_id: str, token: str = "") -> JSONResponse:
        status_code, body = http_json(f"{app_base_url}/api/contracts/change-orders/{change_order_id}?token={token}", method="GET")
        return JSONResponse(status_code=status_code, content=body)

    @api.post("/public/change-order/{change_order_id}/sign")
    def sign_public_change_order(change_order_id: str, payload: ContractSignPayload) -> JSONResponse:
        status_code, body = http_json(
            f"{app_base_url}/api/contracts/change-orders/{change_order_id}/sign",
            method="POST",
            payload=payload.model_dump(),
        )
        return JSONResponse(status_code=status_code, content=body)

    return api


def _build_attachment_payload(store: SessionInterfaceStore, payload: InboundMessagePayload, *, source_phone: str) -> dict[str, Any]:
    message_type = str(payload.message_type or "text").strip().lower() or "text"
    if message_type == "text":
        return {}
    if message_type in {"image", "audio", "video", "document", "sticker"}:
        media_id = f"mid_{uuid4().hex[:12]}"
        mime_type = str(payload.mime_type or _default_mime_type(message_type)).strip()
        filename = str(payload.filename or f"{message_type}_{media_id}.{_default_extension(message_type)}").strip()
        content = _resolve_media_bytes(payload, message_type=message_type)
        store.register_media(
            media_id=media_id,
            mime_type=mime_type,
            filename=filename,
            content=content,
            caption=str(payload.caption or payload.text or ""),
            transcript=str(payload.transcript or ""),
            label=f"{message_type.title()} received",
            source_phone=source_phone,
        )
        return {
            "media_id": media_id,
            "mime_type": mime_type,
            "caption": str(payload.caption or payload.text or ""),
            "filename": filename,
            "voice": bool(message_type == "audio"),
        }
    if message_type == "location":
        return dict(payload.location or {})
    if message_type == "contacts":
        return {"contacts": list(payload.contacts or [])}
    if message_type == "reaction":
        return dict(payload.reaction or {})
    return {}


def _resolve_media_bytes(payload: InboundMessagePayload, *, message_type: str) -> bytes:
    if str(payload.media_content_b64 or "").strip():
        from base64 import b64decode

        return b64decode(str(payload.media_content_b64).encode("utf-8"))
    if message_type == "audio":
        transcript = str(payload.transcript or payload.text or payload.caption or "SimLab voice note").strip()
        return f"SIMLAB_TRANSCRIPT::{transcript}".encode("utf-8")
    body = str(payload.text or payload.caption or f"SimLab {message_type} payload").strip()
    return body.encode("utf-8")


def _default_extension(message_type: str) -> str:
    return {
        "image": "svg",
        "audio": "ogg",
        "video": "mp4",
        "document": "txt",
        "sticker": "webp",
    }.get(message_type, "bin")


def _default_mime_type(message_type: str) -> str:
    return {
        "image": "image/svg+xml",
        "audio": "audio/ogg",
        "video": "video/mp4",
        "document": "text/plain",
        "sticker": "image/webp",
    }.get(message_type, "application/octet-stream")


def _extract_transcript_from_multipart(body: bytes) -> str:
    text = body.decode("utf-8", errors="ignore")
    match = re.search(r"SIMLAB_TRANSCRIPT::([^\r\n]+)", text)
    if match:
        return match.group(1).strip()
    return ""


def mock_public_base() -> str:
    return str(os.environ.get("SIMLAB_MOCK_PUBLIC_BASE_URL") or os.environ.get("SIMLAB_APP_BASE_URL", "")).replace("/webhook/whatsapp", "").rstrip("/") or "http://127.0.0.1"


def _infer_tier(model: str) -> str:
    lowered = str(model or "").lower()
    if any(token in lowered for token in {"pro", "strong", "smart"}):
        return "strong"
    if any(token in lowered for token in {"mini", "cheap", "flash"}):
        return "cheap"
    return "balanced"
