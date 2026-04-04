from __future__ import annotations

import base64
from typing import Any, Dict, List, Optional

from app.db.mongo import DEFAULT_BUSINESS_ID, generate_id, get_collection, utc_now
from app.services.evidence_graph import record_evidence_entry
from app.services.llm import call_llm, detect_language_style, safe_parse_json
from app.services.llm.openai_client import call_openai_audio_transcription, call_openai_multimodal_chat
from app.services.messaging.provider import get_messaging_provider


def ingest_multimodal_message(
    *,
    business_id: str,
    phone: str,
    incoming: Dict[str, Any],
    role: str = "customer",
) -> Dict[str, Any]:
    raw_text = str(incoming.get("message") or "").strip()
    attachments = [dict(item or {}) for item in list(incoming.get("attachments") or [])]
    if not attachments:
        return {
            "normalized_text": raw_text,
            "style": detect_language_style(raw_text),
            "attachments": [],
            "requirements": {},
            "risk_signals": [],
            "service_provider_cautions": [],
            "media_ids": [],
        }

    analyzed: List[Dict[str, Any]] = []
    media_ids: List[str] = []
    for attachment in attachments:
        asset = _store_media_asset(business_id=business_id, phone=phone, incoming=incoming, attachment=attachment, role=role)
        media_ids.append(str(asset.get("asset_id") or ""))
        analyzed.append(asset)
    extraction = _extract_multimodal_requirements(raw_text=raw_text, assets=analyzed)
    normalized_text = str(extraction.get("normalized_text") or "").strip() or _fallback_normalized_text(raw_text, analyzed)
    claims = [str(item).strip() for item in list(extraction.get("evidence_claims") or []) if str(item).strip()]
    record_evidence_entry(
        business_id=business_id,
        agreement_id=str(extraction.get("agreement_id") or ""),
        phone=phone,
        entry_type="client_message" if role == "customer" else "provider_message",
        role=role,
        title="Multimodal inbound message",
        content=normalized_text,
        metadata={"source": "whatsapp", "media_asset_ids": media_ids, "raw_message_type": incoming.get("type")},
        claims=claims,
        source_refs=media_ids,
    )
    return {
        "normalized_text": normalized_text,
        "style": detect_language_style(" ".join([raw_text, normalized_text])),
        "attachments": analyzed,
        "requirements": dict(extraction.get("requirements") or {}),
        "risk_signals": [str(item).strip() for item in list(extraction.get("risk_signals") or []) if str(item).strip()][:8],
        "service_provider_cautions": [str(item).strip() for item in list(extraction.get("service_provider_cautions") or []) if str(item).strip()][:8],
        "media_ids": media_ids,
    }


def list_client_media_assets(business_id: str, phone: str, *, limit: int = 40) -> List[Dict[str, Any]]:
    rows = list(get_collection("media_assets").find({"business_id": business_id, "phone": phone}).sort("created_at", -1).limit(max(1, min(int(limit or 40), 200))))
    return [
        {
            "asset_id": str(row.get("asset_id") or ""),
            "kind": str(row.get("kind") or ""),
            "label": str(row.get("label") or ""),
            "caption": str(row.get("caption") or ""),
            "analysis_summary": str((row.get("analysis") or {}).get("summary") or ""),
            "requirements": dict((row.get("analysis") or {}).get("requirements") or {}),
            "created_at": row.get("created_at").isoformat() if hasattr(row.get("created_at"), "isoformat") else str(row.get("created_at") or ""),
        }
        for row in rows
    ]


def _store_media_asset(*, business_id: str, phone: str, incoming: Dict[str, Any], attachment: Dict[str, Any], role: str) -> Dict[str, Any]:
    kind = str(attachment.get("kind") or "media").strip() or "media"
    download = _attempt_media_download(attachment)
    analysis = _analyze_attachment(kind=kind, attachment=attachment, download=download)
    document = {
        "asset_id": generate_id("media"),
        "business_id": business_id or DEFAULT_BUSINESS_ID,
        "phone": phone,
        "role": role,
        "provider": "meta",
        "message_id": str(incoming.get("message_id") or "").strip(),
        "kind": kind,
        "mime_type": str(attachment.get("mime_type") or download.get("content_type") or "").strip(),
        "caption": str(attachment.get("caption") or "").strip(),
        "filename": str(attachment.get("filename") or "").strip(),
        "label": str(attachment.get("label") or f"{kind.title()} received").strip(),
        "metadata": {
            key: value
            for key, value in attachment.items()
            if key not in {"kind", "caption", "filename", "label"}
        },
        "analysis": analysis,
        "created_at": utc_now(),
    }
    media_id = str(attachment.get("media_id") or document["asset_id"]).strip()
    document["media_id"] = media_id
    persisted = dict(document)
    persisted.pop("asset_id", None)
    persisted.pop("created_at", None)
    get_collection("media_assets").update_one(
        {"provider": "meta", "media_id": media_id},
        {"$set": persisted, "$setOnInsert": {"asset_id": document["asset_id"], "created_at": document["created_at"]}},
        upsert=True,
    )
    record_evidence_entry(
        business_id=business_id,
        phone=phone,
        entry_type="media_asset",
        role=role,
        title=document["label"],
        content=str((analysis.get("summary") or attachment.get("caption") or document["label"])).strip(),
        metadata={"asset_id": document["asset_id"], "kind": kind, "mime_type": document["mime_type"]},
        claims=[str(item).strip() for item in list(analysis.get("evidence_claims") or []) if str(item).strip()],
    )
    return document


def _attempt_media_download(attachment: Dict[str, Any]) -> Dict[str, Any]:
    media_id = str(attachment.get("media_id") or "").strip()
    if not media_id:
        return {}
    provider = get_messaging_provider()
    if not hasattr(provider, "download_media"):
        return {}
    try:
        return dict(provider.download_media(media_id) or {})
    except Exception:
        return {}


def _analyze_attachment(*, kind: str, attachment: Dict[str, Any], download: Dict[str, Any]) -> Dict[str, Any]:
    if kind == "audio" and download.get("data"):
        transcript = _transcribe_audio(attachment=attachment, download=download)
        extraction = _extract_multimodal_requirements(raw_text=transcript, assets=[{"kind": kind, "caption": attachment.get("caption", ""), "transcript": transcript, "label": attachment.get("label", "")}])
        return {
            "summary": str(extraction.get("summary") or transcript or "Voice note received."),
            "transcript": transcript,
            "requirements": dict(extraction.get("requirements") or {}),
            "risk_signals": list(extraction.get("risk_signals") or [])[:6],
            "evidence_claims": list(extraction.get("evidence_claims") or [])[:6],
        }
    if kind == "image" and download.get("data"):
        vision = _analyze_image(attachment=attachment, download=download)
        return vision
    if kind in {"document", "video", "sticker", "location", "contact", "contacts", "reaction"}:
        extraction = _extract_multimodal_requirements(raw_text=str(attachment.get("caption") or ""), assets=[attachment])
        summary = str(extraction.get("summary") or attachment.get("label") or f"{kind.title()} received.").strip()
        return {
            "summary": summary,
            "requirements": dict(extraction.get("requirements") or {}),
            "risk_signals": list(extraction.get("risk_signals") or [])[:6],
            "evidence_claims": list(extraction.get("evidence_claims") or [])[:6],
        }
    return {"summary": str(attachment.get("caption") or attachment.get("label") or f"{kind.title()} received.").strip(), "requirements": {}, "risk_signals": [], "evidence_claims": []}


def _transcribe_audio(*, attachment: Dict[str, Any], download: Dict[str, Any]) -> str:
    try:
        payload = call_openai_audio_transcription(
            filename=str(attachment.get("filename") or "voice-note.ogg"),
            content_type=str(download.get("content_type") or attachment.get("mime_type") or "audio/ogg"),
            data=bytes(download.get("data") or b""),
            prompt="Transcribe the client's service request faithfully. Preserve Malayalam, Manglish, and English wording naturally.",
        )
        return str(payload.get("text") or "").strip()
    except Exception:
        return ""


def _analyze_image(*, attachment: Dict[str, Any], download: Dict[str, Any]) -> Dict[str, Any]:
    data = bytes(download.get("data") or b"")
    content_type = str(download.get("content_type") or attachment.get("mime_type") or "image/jpeg")
    data_uri = f"data:{content_type};base64,{base64.b64encode(data).decode('utf-8')}"
    prompt = {
        "caption": str(attachment.get("caption") or ""),
        "goal": "Identify likely service-relevant facts, visible risks, and what still cannot be safely inferred from the image alone.",
    }
    try:
        raw = call_openai_multimodal_chat(
            [
                {
                    "role": "system",
                    "content": "Analyze the client image for a service-business deal intake. Return one JSON object with keys summary, requirements, risk_signals, evidence_claims.",
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": str(prompt)},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                },
            ],
            json_mode=True,
            temperature=0.15,
            tier="balanced",
        )
        parsed = safe_parse_json(raw.get("content", ""))
        if isinstance(parsed, dict):
            return {
                "summary": str(parsed.get("summary") or "").strip(),
                "requirements": dict(parsed.get("requirements") or {}),
                "risk_signals": [str(item).strip() for item in list(parsed.get("risk_signals") or []) if str(item).strip()][:6],
                "evidence_claims": [str(item).strip() for item in list(parsed.get("evidence_claims") or []) if str(item).strip()][:6],
            }
    except Exception:
        pass
    extraction = _extract_multimodal_requirements(raw_text=str(attachment.get("caption") or ""), assets=[attachment])
    return {
        "summary": str(extraction.get("summary") or "Client shared an image related to the service request.").strip(),
        "requirements": dict(extraction.get("requirements") or {}),
        "risk_signals": list(extraction.get("risk_signals") or [])[:6],
        "evidence_claims": list(extraction.get("evidence_claims") or [])[:6],
    }


def _extract_multimodal_requirements(*, raw_text: str, assets: List[Dict[str, Any]]) -> Dict[str, Any]:
    payload = {
        "raw_text": str(raw_text or "").strip(),
        "language_style": detect_language_style(str(raw_text or "") + " " + " ".join(str(item.get("caption") or item.get("label") or "") for item in assets)),
        "assets": [
            {
                "kind": str(item.get("kind") or ""),
                "caption": str(item.get("caption") or ""),
                "label": str(item.get("label") or ""),
                "transcript": str(item.get("transcript") or ""),
                "summary": str((item.get("analysis") or {}).get("summary") or item.get("summary") or ""),
                "metadata": dict(item.get("metadata") or {}),
            }
            for item in assets[:6]
        ],
    }
    system = (
        "You are a multimodal service-deal intake analyst.\n"
        "Extract client requirements, risk signals, and evidence claims from mixed WhatsApp inputs.\n"
        "Support Malayalam, Manglish, and English naturally.\n"
        "Return JSON with keys summary, normalized_text, requirements, risk_signals, service_provider_cautions, evidence_claims."
    )
    try:
        raw = call_llm(
            [{"role": "system", "content": system}, {"role": "user", "content": str(payload)}],
            json_mode=True,
            temperature=0.15,
            tier="balanced",
        )
        parsed = safe_parse_json(raw)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    summary_parts = [str(raw_text or "").strip()]
    for item in assets:
        descriptor = str((item.get("analysis") or {}).get("summary") or item.get("summary") or item.get("caption") or item.get("label") or "").strip()
        if descriptor:
            summary_parts.append(descriptor)
    normalized = ". ".join(part for part in summary_parts if part).strip()
    return {
        "summary": normalized or "Client shared media related to the service request.",
        "normalized_text": normalized or "Client shared media related to the service request.",
        "requirements": {},
        "risk_signals": ["Some service facts still depend on media interpretation and should be confirmed in writing."],
        "service_provider_cautions": ["Confirm what is visible versus what is only assumed from the media before pricing or committing scope."],
        "evidence_claims": [normalized] if normalized else [],
    }


def _fallback_normalized_text(raw_text: str, assets: List[Dict[str, Any]]) -> str:
    lines = [str(raw_text or "").strip()]
    for asset in assets:
        kind = str(asset.get("kind") or "media").replace("_", " ")
        summary = str((asset.get("analysis") or {}).get("summary") or asset.get("caption") or asset.get("label") or "").strip()
        lines.append(f"{kind.title()}: {summary or 'shared by the client.'}")
    return "\n".join(line for line in lines if line).strip()
