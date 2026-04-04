from __future__ import annotations

import base64
from typing import Any, Dict, List, Optional

from app.db.mongo import DEFAULT_BUSINESS_ID, generate_id, get_collection, utc_now
from app.services.agent.message_intelligence import (
    is_non_commercial_update_message,
    is_low_signal_media_kind,
    is_low_signal_media_summary,
    normalize_text_artifacts,
    sanitize_prompt_fragment,
    sanitize_prompt_list,
)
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
            "actionable": bool(raw_text.strip()),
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
    actionable = _is_actionable_multimodal_update(
        raw_text=raw_text,
        normalized_text=normalized_text,
        assets=analyzed,
        requirements=dict(extraction.get("requirements") or {}),
    )
    if not actionable:
        normalized_text = ""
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
        "actionable": actionable,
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
    if is_low_signal_media_kind(kind):
        return _deterministic_attachment_analysis(kind=kind, attachment=attachment)
    if kind in {"document", "video", "sticker"}:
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
    data = bytes(download.get("data") or b"")
    if data.startswith(b"SIMLAB_TRANSCRIPT::"):
        return data.split(b"SIMLAB_TRANSCRIPT::", 1)[1].decode("utf-8", errors="ignore").strip()
    try:
        payload = call_openai_audio_transcription(
            filename=str(attachment.get("filename") or "voice-note.ogg"),
            content_type=str(download.get("content_type") or attachment.get("mime_type") or "audio/ogg"),
            data=data,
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
    cleaned_raw_text = sanitize_prompt_fragment(raw_text, max_length=600)
    payload_assets: List[Dict[str, Any]] = []
    fallback_descriptions: List[str] = []
    for item in assets[:6]:
        kind = str(item.get("kind") or "").strip()
        summary = sanitize_prompt_fragment((item.get("analysis") or {}).get("summary") or item.get("summary") or "", max_length=220)
        caption = sanitize_prompt_fragment(item.get("caption") or "", max_length=220)
        transcript = sanitize_prompt_fragment(item.get("transcript") or "", max_length=280)
        label = sanitize_prompt_fragment(item.get("label") or "", max_length=120)
        descriptor = summary or transcript or caption or label
        if descriptor:
            fallback_descriptions.append(descriptor)
        if is_low_signal_media_kind(kind) or is_low_signal_media_summary(descriptor, kind=kind):
            continue
        payload_assets.append(
            {
                "kind": kind,
                "caption": caption,
                "label": label,
                "transcript": transcript,
                "summary": summary,
                "metadata": dict(item.get("metadata") or {}),
            }
        )
    if not cleaned_raw_text and not payload_assets:
        normalized = ". ".join(sanitize_prompt_list(fallback_descriptions, limit=3, max_item_length=180)).strip()
        return {
            "summary": normalized or "Low-signal WhatsApp activity received.",
            "normalized_text": normalized or "Client shared non-commercial WhatsApp activity.",
            "requirements": {},
            "risk_signals": [],
            "service_provider_cautions": [],
            "evidence_claims": [],
        }
    payload = {
        "raw_text": cleaned_raw_text,
        "language_style": detect_language_style(" ".join(part for part in [cleaned_raw_text, " ".join(item.get("caption") or item.get("label") or "" for item in payload_assets)] if part)),
        "assets": payload_assets,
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
            tier="cheap",
        )
        parsed = safe_parse_json(raw)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    summary_parts = sanitize_prompt_list([cleaned_raw_text, *fallback_descriptions], limit=4, max_item_length=220)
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
        if is_low_signal_media_kind(kind) or is_low_signal_media_summary(summary, kind=kind):
            continue
        lines.append(f"{kind.title()}: {summary or 'shared by the client.'}")
    return "\n".join(line for line in lines if line).strip()


def _is_actionable_multimodal_update(
    *,
    raw_text: str,
    normalized_text: str,
    assets: List[Dict[str, Any]],
    requirements: Dict[str, Any],
) -> bool:
    if _is_actionable_raw_text(raw_text=raw_text, assets=assets, requirements=requirements):
        return True
    if requirements:
        return True
    normalized = sanitize_prompt_fragment(normalized_text, max_length=240)
    if not normalized:
        return False
    for asset in assets:
        kind = str(asset.get("kind") or "").strip().lower()
        summary = sanitize_prompt_fragment((asset.get("analysis") or {}).get("summary") or asset.get("caption") or asset.get("label") or "", max_length=220)
        if is_low_signal_media_kind(kind) or is_low_signal_media_summary(summary, kind=kind):
            continue
        if kind == "audio" and str((asset.get("analysis") or {}).get("transcript") or "").strip():
            return True
        if kind in {"image", "video"} and summary:
            return True
    return False


def _is_actionable_raw_text(*, raw_text: str, assets: List[Dict[str, Any]], requirements: Dict[str, Any]) -> bool:
    normalized_raw = sanitize_prompt_fragment(raw_text, max_length=240)
    if not normalized_raw:
        return False
    if requirements:
        return True
    if _is_placeholder_attachment_text(normalized_raw, assets):
        return False
    return True


def _is_placeholder_attachment_text(raw_text: str, assets: List[Dict[str, Any]]) -> bool:
    normalized_raw = normalize_text_artifacts(raw_text).lower().strip()
    if not normalized_raw:
        return True
    if is_non_commercial_update_message(normalized_raw):
        return True
    descriptors: set[str] = set()
    generic_labels = {
        "audio received",
        "document received",
        "image received",
        "sticker received",
        "video received",
    }
    for asset in assets:
        analysis = dict(asset.get("analysis") or {})
        for candidate in (
            asset.get("label"),
            asset.get("caption"),
            analysis.get("summary"),
            analysis.get("transcript"),
            asset.get("transcript"),
        ):
            normalized = normalize_text_artifacts(candidate).lower().strip()
            if normalized:
                descriptors.add(normalized)
    if normalized_raw in generic_labels:
        return True
    if normalized_raw in descriptors and (normalized_raw.endswith(" received") or is_non_commercial_update_message(normalized_raw)):
        return True
    return False


def _deterministic_attachment_analysis(*, kind: str, attachment: Dict[str, Any]) -> Dict[str, Any]:
    if kind == "reaction":
        summary = "Client reacted to a previous message."
    elif kind == "location":
        summary = "Client shared a location pin."
    elif kind in {"contact", "contacts"}:
        summary = "Client shared contact details."
    else:
        summary = str(attachment.get("label") or f"{kind.title()} received.").strip()
    return {
        "summary": summary,
        "requirements": {},
        "risk_signals": [],
        "evidence_claims": [],
    }
