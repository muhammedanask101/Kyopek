from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from app.db.mongo import DEFAULT_BUSINESS_ID, get_collection, parse_datetime, to_iso, utc_now
from app.services.agent.message_intelligence import is_low_signal_media_kind, is_low_signal_media_summary, is_non_commercial_update_message, sanitize_prompt_fragment
from app.services.agent.memory import get_state, persist_state
from app.services.agreement import get_current_version
from app.services.agent.tools import execute_tool
from app.services.change_orders import approve_change_order, list_change_orders, reject_change_order
from app.services.evidence_graph import build_agreement_evidence_graph
from app.services.multimodal import list_client_media_assets
from app.services.requirements_intelligence import build_client_requirements_intelligence
from app.services.state import append_history
from app.services.vendor import get_business_profile, send_whatsapp_message


def get_workspace_summary(business_id: str) -> dict[str, Any]:
    clients = list_workspace_clients(business_id, limit=400)
    return {
        "clients_total": len(clients),
        "manual_override_total": sum(1 for row in clients if row.get("manual_override", {}).get("active")),
        "pending_provider_reviews": get_collection("agreements").count_documents({"business_id": business_id, "state": "pending_contractor"}),
        "pending_change_orders": get_collection("change_orders").count_documents({"business_id": business_id, "status": "pending_provider"}),
        "active_conversations": sum(1 for row in clients if row.get("last_message_at")),
        "signed_agreements": get_collection("agreements").count_documents({"business_id": business_id, "state": "signed"}),
    }


def list_workspace_clients(business_id: str, *, search: str = "", limit: int = 200) -> list[dict[str, Any]]:
    phones = set(get_collection("conversation_state").distinct("phone", {"business_id": business_id}))
    phones.update(get_collection("agreements").distinct("client_phone", {"business_id": business_id}))
    phones.update(get_collection("chat_history").distinct("phone", {"business_id": business_id}))
    needle = str(search or "").strip().lower()
    rows: list[dict[str, Any]] = []
    for phone in phones:
        normalized_phone = str(phone or "").strip()
        if not normalized_phone:
            continue
        state = get_collection("conversation_state").find_one({"business_id": business_id, "phone": normalized_phone}) or {}
        latest_message = get_collection("chat_history").find_one({"business_id": business_id, "phone": normalized_phone}, sort=[("created_at", -1)]) or {}
        latest_agreement = get_collection("agreements").find_one({"business_id": business_id, "client_phone": normalized_phone}, sort=[("updated_at", -1)]) or {}
        row = {
            "phone": normalized_phone,
            "last_message": str(latest_message.get("content") or ""),
            "last_message_role": str(latest_message.get("role") or ""),
            "last_message_at": to_iso(parse_datetime(latest_message.get("created_at"))),
            "last_inbound_at": to_iso(parse_datetime(state.get("last_inbound_at"))),
            "last_user_interaction_at": to_iso(parse_datetime(state.get("last_user_interaction_at"))),
            "last_language": str(state.get("last_language") or "english"),
            "workflow_stage": str((state.get("workflow") or {}).get("stage") or ""),
            "current_focus": str((state.get("sales_session") or {}).get("current_focus") or ""),
            "agreement": {
                "agreement_id": str(latest_agreement.get("agreement_id") or ""),
                "state": str(latest_agreement.get("state") or ""),
                "current_version": int(latest_agreement.get("current_version") or 0),
                "updated_at": to_iso(parse_datetime(latest_agreement.get("updated_at"))),
            },
            "evidence_summary": dict(latest_agreement.get("evidence_summary") or {}),
            "manual_override": _serialize_manual_override(state.get("manual_override") or {}),
        }
        haystack = " ".join(
            [
                row["phone"],
                row["last_message"],
                row["workflow_stage"],
                row["current_focus"],
                row["agreement"]["agreement_id"],
                row["agreement"]["state"],
            ]
        ).lower()
        if needle and needle not in haystack:
            continue
        rows.append(row)
    rows.sort(key=lambda item: item.get("last_message_at") or item.get("agreement", {}).get("updated_at") or "", reverse=True)
    return rows[: max(1, min(int(limit or 200), 500))]


def get_workspace_conversation(business_id: str, phone: str, *, limit: int = 120) -> dict[str, Any]:
    normalized_phone = str(phone or "").strip()
    if not normalized_phone:
        raise ValueError("Phone is required.")
    state = get_collection("conversation_state").find_one({"business_id": business_id, "phone": normalized_phone}) or {}
    history = list(
        get_collection("chat_history")
        .find({"business_id": business_id, "phone": normalized_phone})
        .sort("created_at", -1)
        .limit(max(1, min(int(limit or 120), 300)))
    )
    history.reverse()
    agreements = list(
        get_collection("agreements")
        .find({"business_id": business_id, "client_phone": normalized_phone})
        .sort("updated_at", -1)
        .limit(12)
    )
    client_intelligence = build_client_requirements_intelligence(normalized_phone, business_id=business_id, state=state)
    media_assets = list_client_media_assets(business_id, normalized_phone, limit=12)
    change_orders = list_change_orders(business_id=business_id, agreement_id=str((agreements[0] if agreements else {}).get("agreement_id") or "")) if agreements else []
    provider_brief = get_workspace_client_brief(business_id, normalized_phone, state=state, agreements=agreements, client_intelligence=client_intelligence, media_assets=media_assets, change_orders=change_orders)
    return {
        "client": next(iter(list_workspace_clients(business_id, search=normalized_phone, limit=1)), {"phone": normalized_phone, "manual_override": _serialize_manual_override(state.get("manual_override") or {})}),
        "messages": [
            {
                "role": str(row.get("role") or ""),
                "content": str(row.get("content") or ""),
                "created_at": to_iso(parse_datetime(row.get("created_at"))),
            }
            for row in history
        ],
        "state": {
            "workflow": state.get("workflow", {}),
            "agreement_context": state.get("agreement_context", {}),
            "sales_session": state.get("sales_session", {}),
            "last_language": str(state.get("last_language") or "english"),
            "manual_override": _serialize_manual_override(state.get("manual_override") or {}),
        },
        "agreements": [
            {
                "agreement_id": str(row.get("agreement_id") or ""),
                "state": str(row.get("state") or ""),
                "current_version": int(row.get("current_version") or 0),
                "updated_at": to_iso(parse_datetime(row.get("updated_at"))),
                "contract_ready": bool(((row.get("contract_context") or {}).get("readiness") or {}).get("ready")),
                "contract_summary": str((row.get("contract_context") or {}).get("summary") or ""),
                "contract_link": str((row.get("signing") or {}).get("contract_link") or ""),
                "evidence_summary": dict(row.get("evidence_summary") or {}),
                "evidence_graph": build_agreement_evidence_graph(str(row.get("agreement_id") or ""), business_id=business_id),
            }
            for row in agreements
        ],
        "client_intelligence": client_intelligence,
        "provider_brief": provider_brief,
        "media_assets": media_assets,
        "change_orders": [
            {
                "change_order_id": str(row.get("change_order_id") or ""),
                "status": str(row.get("status") or ""),
                "message": str(row.get("message") or ""),
                "provider_message": str(row.get("provider_message") or ""),
                "contract_link": str(row.get("contract_link") or ""),
                "updated_at": to_iso(parse_datetime(row.get("updated_at"))),
            }
            for row in change_orders
        ],
    }


def get_workspace_client_brief(
    business_id: str,
    phone: str,
    *,
    state: Optional[Dict[str, Any]] = None,
    agreements: Optional[List[Dict[str, Any]]] = None,
    client_intelligence: Optional[Dict[str, Any]] = None,
    media_assets: Optional[List[Dict[str, Any]]] = None,
    change_orders: Optional[List[Dict[str, Any]]] = None,
) -> dict[str, Any]:
    normalized_phone = str(phone or "").strip()
    if not normalized_phone:
        raise ValueError("Phone is required.")
    state_doc = dict(state or get_collection("conversation_state").find_one({"business_id": business_id, "phone": normalized_phone}) or {})
    agreement_rows = list(agreements or get_collection("agreements").find({"business_id": business_id, "client_phone": normalized_phone}).sort("updated_at", -1).limit(12))
    intelligence = dict(client_intelligence or build_client_requirements_intelligence(normalized_phone, business_id=business_id, state=state_doc) or {})
    media_rows = list(media_assets or list_client_media_assets(business_id, normalized_phone, limit=12))
    active_change_orders = list(change_orders or (list_change_orders(business_id=business_id, agreement_id=str((agreement_rows[0] if agreement_rows else {}).get("agreement_id") or "")) if agreement_rows else []))

    latest_agreement = dict(agreement_rows[0] or {}) if agreement_rows else {}
    agreement_id = str(latest_agreement.get("agreement_id") or "").strip()
    latest_version = get_current_version(agreement_id) if agreement_id else {}
    latest_version = dict(latest_version or {})
    terms = dict(latest_version.get("terms") or {})
    contract_context = dict(latest_agreement.get("contract_context") or {})
    readiness = dict(contract_context.get("readiness") or {})
    ambiguity = dict(contract_context.get("ambiguity_prevention") or {})
    assumptions = dict(contract_context.get("assumption_detection") or {})
    obligations = dict(assumptions.get("obligations") or {})
    progression_risk = dict(contract_context.get("progression_risk") or {})
    evidence_graph = build_agreement_evidence_graph(agreement_id, business_id=business_id) if agreement_id else {}
    evidence_summary = dict(latest_agreement.get("evidence_summary") or {})
    client_profile = dict(intelligence.get("client_profile") or {})
    requirements = _merge_brief_requirements(dict(intelligence.get("requirements") or {}), media_rows, terms)

    caution_flags = _dedupe_lines(
        list(intelligence.get("service_provider_cautions") or [])
        + list(evidence_summary.get("caution_flags") or [])
        + list(evidence_graph.get("caution_flags") or [])
        + list(readiness.get("risk_flags") or [])
        + list(progression_risk.get("caution_flags") or [])
    )
    media_summaries = [
        {
            "label": str(row.get("label") or row.get("kind") or "Media").strip(),
            "kind": str(row.get("kind") or "").strip(),
            "summary": str(row.get("analysis_summary") or row.get("caption") or "").strip(),
        }
        for row in media_rows[:8]
        if str(row.get("analysis_summary") or row.get("caption") or row.get("label") or "").strip()
        and not is_non_commercial_update_message(str(row.get("analysis_summary") or row.get("caption") or "").strip())
    ]
    change_order_rows = [
        {
            "change_order_id": str(row.get("change_order_id") or "").strip(),
            "status": str(row.get("status") or "").strip(),
            "message": str(row.get("message") or "").strip(),
            "updated_at": to_iso(parse_datetime(row.get("updated_at"))),
        }
        for row in active_change_orders[:8]
    ]

    return {
        "generated_at": utc_now().isoformat(),
        "client": {
            "phone": normalized_phone,
            "language_style": str(state_doc.get("last_language") or client_profile.get("language_style") or "english"),
            "workflow_stage": str((state_doc.get("workflow") or {}).get("stage") or latest_agreement.get("state") or ""),
            "current_focus": str((state_doc.get("sales_session") or {}).get("current_focus") or ""),
            "responsiveness": str(client_profile.get("responsiveness") or "unknown"),
            "negotiation_style": str(client_profile.get("negotiation_style") or "unknown"),
        },
        "agreement": {
            "agreement_id": agreement_id,
            "state": str(latest_agreement.get("state") or ""),
            "current_version": int(latest_agreement.get("current_version") or 0),
            "updated_at": to_iso(parse_datetime(latest_agreement.get("updated_at"))),
            "contract_link": str((latest_agreement.get("signing") or {}).get("contract_link") or ""),
        },
        "requirements": requirements,
        "terms": terms,
        "contract_sections": list(contract_context.get("sections") or []),
        "amendments": list(contract_context.get("amendments") or []),
        "clarity": {
            "headline": str((contract_context.get("client_brief") or {}).get("headline") or contract_context.get("headline") or "").strip(),
            "summary": str(contract_context.get("summary") or "").strip(),
            "ready_for_signing": bool(readiness.get("ready")),
            "score": float(readiness.get("score") or 0.0),
            "pending_items": list(readiness.get("pending_items") or []),
            "next_questions": list(readiness.get("next_questions") or []),
            "ambiguity_flags": list(ambiguity.get("flags") or []),
            "ambiguity_questions": list(ambiguity.get("questions") or []),
            "assumption_flags": list(assumptions.get("flags") or []),
            "assumption_questions": list(assumptions.get("questions") or []),
            "responsibilities": {
                "service_provider": list(obligations.get("service_provider") or []),
                "client": list(obligations.get("client") or []),
                "shared_dependencies": list(obligations.get("shared_dependencies") or []),
                "exclusions": list(obligations.get("exclusions") or []),
            },
            "consent_checklist": list(contract_context.get("consent_checklist") or []),
            "policy_signals": list(contract_context.get("policy_signals") or []),
            "progression_risk": progression_risk,
        },
        "evidence": {
            "summary": {
                "entries": int(evidence_summary.get("entries") or 0),
                "unsigned_promise_count": int(evidence_summary.get("unsigned_promise_count") or 0),
                "change_order_count": len(change_order_rows),
                "media_count": len(media_summaries),
            },
            "unsigned_promises": list(evidence_summary.get("unsigned_promises") or []),
            "caution_flags": list(evidence_summary.get("caution_flags") or []),
            "graph_summary": dict(evidence_graph.get("summary") or {}),
            "media_summaries": media_summaries,
        },
        "guidance": {
            "service_provider_cautions": caution_flags,
            "learned_advantages": list(intelligence.get("learned_advantages") or []),
            "client_profile": client_profile,
        },
        "change_orders": change_order_rows,
    }


def export_workspace_client_brief(business_id: str, phone: str) -> dict[str, str]:
    brief = get_workspace_client_brief(business_id, phone)
    filename = _brief_filename(phone)
    return {
        "filename": filename,
        "content": _render_workspace_client_brief_markdown(brief),
    }


def set_manual_override(
    business_id: str,
    phone: str,
    *,
    active: bool,
    actor_email: str,
    note: str = "",
) -> dict[str, Any]:
    normalized_phone = str(phone or "").strip()
    if not normalized_phone:
        raise ValueError("Phone is required.")
    override = {
        "active": bool(active),
        "updated_at": utc_now(),
        "updated_by": str(actor_email or "").strip(),
        "note": str(note or "").strip(),
    }
    get_collection("conversation_state").update_one(
        {"business_id": business_id, "phone": normalized_phone},
        {"$set": {"business_id": business_id, "phone": normalized_phone, "manual_override": override, "updated_at": utc_now()}},
        upsert=True,
    )
    get_collection("interaction_events").insert_one(
        {
            "business_id": business_id,
            "phone": normalized_phone,
            "kind": "manual_override_update",
            "payload": {"active": bool(active), "updated_by": str(actor_email or "").strip(), "note": str(note or "").strip()},
            "created_at": utc_now(),
        }
    )
    return _serialize_manual_override(override)


def send_manual_message(
    business_id: str,
    phone: str,
    *,
    body: str,
    actor_email: str,
    keep_override: bool = True,
) -> dict[str, Any]:
    normalized_phone = str(phone or "").strip()
    message = str(body or "").strip()
    if not normalized_phone:
        raise ValueError("Phone is required.")
    if not message:
        raise ValueError("Message body is required.")
    business = get_business_profile(business_id)
    if keep_override:
        set_manual_override(business_id, normalized_phone, active=True, actor_email=actor_email, note="Operator takeover is active.")
    result = send_whatsapp_message(
        normalized_phone,
        message,
        from_number=business.get("whatsapp_number"),
        business_id=business_id,
        notification_type="manual_workspace_message",
        metadata={"actor_email": str(actor_email or "").strip()},
    )
    append_history(normalized_phone, "assistant", message, business_id)
    get_collection("interaction_events").insert_one(
        {
            "business_id": business_id,
            "phone": normalized_phone,
            "kind": "manual_workspace_message",
            "payload": {"message": message, "actor_email": str(actor_email or "").strip(), "delivery": result},
            "created_at": utc_now(),
        }
    )
    return {
        "phone": normalized_phone,
        "message": message,
        "delivery": result,
        "manual_override": _serialize_manual_override((get_collection("conversation_state").find_one({"business_id": business_id, "phone": normalized_phone}) or {}).get("manual_override") or {}),
    }


def list_provider_reviews(business_id: str) -> list[dict[str, Any]]:
    agreements = list(get_collection("agreements").find({"business_id": business_id, "state": {"$in": ["pending_contractor", "negotiation"]}}).sort("updated_at", -1).limit(200))
    rows: list[dict[str, Any]] = []
    for row in agreements:
        agreement_id = str(row.get("agreement_id") or "")
        state = dict(get_collection("conversation_state").find_one({"business_id": business_id, "phone": str(row.get("client_phone") or "")}) or {})
        latest_version = get_collection("agreement_versions").find_one({"agreement_id": agreement_id}, sort=[("version_number", -1)]) or {}
        sales_session = dict(state.get("sales_session") or {})
        awaiting_party = str((sales_session.get("negotiation") or {}).get("awaiting_party") or "")
        if row.get("state") == "negotiation" and awaiting_party and awaiting_party != "provider":
            continue
        rows.append(
            {
                "review_type": "agreement",
                "agreement_id": agreement_id,
                "client_phone": str(row.get("client_phone") or ""),
                "service_provider_phone": str(row.get("provider_phone") or row.get("contractor_phone") or ""),
                "contractor_phone": str(row.get("contractor_phone") or ""),
                "state": str(row.get("state") or ""),
                "updated_at": to_iso(parse_datetime(row.get("updated_at"))),
                "negotiation_rounds": int(row.get("negotiation_rounds") or 0),
                "terms": dict(latest_version.get("terms") or {}),
                "contract_summary": str((row.get("contract_context") or {}).get("summary") or ""),
                "pending_items": list((((row.get("contract_context") or {}).get("readiness") or {}).get("pending_items") or [])),
                "latest_client_position": str((sales_session.get("negotiation") or {}).get("latest_client_position") or ""),
                "latest_provider_position": str((sales_session.get("negotiation") or {}).get("latest_provider_position") or ""),
                "client_intelligence": build_client_requirements_intelligence(str(row.get("client_phone") or ""), business_id=business_id, state=state),
            }
        )
    for change_order in list_change_orders(business_id=business_id, status="pending_provider"):
        agreement = get_collection("agreements").find_one({"business_id": business_id, "agreement_id": str(change_order.get("agreement_id") or "")}) or {}
        rows.append(
            {
                "review_type": "change_order",
                "agreement_id": str(change_order.get("agreement_id") or ""),
                "change_order_id": str(change_order.get("change_order_id") or ""),
                "client_phone": str(agreement.get("client_phone") or change_order.get("requester_phone") or ""),
                "service_provider_phone": str(agreement.get("provider_phone") or agreement.get("contractor_phone") or ""),
                "contractor_phone": str(agreement.get("contractor_phone") or ""),
                "state": str(change_order.get("status") or ""),
                "updated_at": to_iso(parse_datetime(change_order.get("updated_at"))),
                "negotiation_rounds": 0,
                "terms": dict(change_order.get("proposed_terms") or {}),
                "contract_summary": str(change_order.get("message") or ""),
                "pending_items": ["Signed agreements require a formal change-order approval and signature before terms change."],
                "latest_client_position": str(change_order.get("message") or ""),
                "latest_provider_position": str(change_order.get("provider_message") or ""),
                "client_intelligence": build_client_requirements_intelligence(str(agreement.get("client_phone") or change_order.get("requester_phone") or ""), business_id=business_id),
            }
        )
    return rows


def apply_provider_decision(
    business_id: str,
    agreement_id: str,
    *,
    decision: str,
    actor_email: str,
    message: str = "",
    terms: Optional[Dict[str, Any]] = None,
) -> dict[str, Any]:
    normalized_decision = str(decision or "").strip().lower()
    if normalized_decision not in {"approve", "counter", "reject"}:
        raise ValueError("Unsupported provider decision.")
    agreement = get_collection("agreements").find_one({"business_id": business_id, "agreement_id": agreement_id})
    if not agreement:
        raise ValueError("Agreement not found.")
    business = get_business_profile(business_id)
    pseudo_user = {
        "phone": str(agreement.get("provider_phone") or agreement.get("contractor_phone") or business.get("service_provider_phone") or business.get("vendor_phone") or ""),
        "role": "service_provider",
        "business_id": business_id,
    }
    state = get_collection("conversation_state").find_one({"business_id": business_id, "phone": str(agreement.get("client_phone") or "")}) or {}
    if normalized_decision == "approve":
        observation = execute_tool("contractor_approve", {"agreement_id": agreement_id, "raw_message": message or "Approved from workspace."}, state=state, user=pseudo_user, style="english", memory={})
    else:
        payload_changes = dict(terms or {})
        if message:
            payload_changes.setdefault("notes", message)
        if normalized_decision == "reject":
            payload_changes["decision"] = "reject"
        observation = execute_tool(
            "record_negotiation_event",
            {
                "agreement_id": agreement_id,
                "message": message or ("Countered from workspace." if normalized_decision == "counter" else "Rejected from workspace."),
                "structured_changes": payload_changes,
                "sender": "service_provider",
                "raw_message": message or "",
            },
            state=state,
            user=pseudo_user,
            style="english",
            memory={},
        )
    if not observation.ok:
        raise ValueError(observation.error or "Provider decision failed.")
    _apply_workspace_state_patch(
        business_id=business_id,
        phone=str(agreement.get("client_phone") or ""),
        patch=dict(observation.state_patch or {}),
    )
    get_collection("interaction_events").insert_one(
        {
            "business_id": business_id,
            "phone": str(agreement.get("client_phone") or ""),
            "kind": "workspace_provider_decision",
            "payload": {"agreement_id": agreement_id, "decision": normalized_decision, "actor_email": str(actor_email or "").strip(), "message": message, "terms": terms or {}},
            "created_at": utc_now(),
        }
    )
    return {
        "agreement_id": agreement_id,
        "decision": normalized_decision,
        "message": observation.message,
        "data": observation.data,
    }


def _apply_workspace_state_patch(*, business_id: str, phone: str, patch: dict[str, Any]) -> None:
    normalized_phone = str(phone or "").strip()
    if not normalized_phone or not patch:
        return
    state = get_state(normalized_phone, business_id)
    _merge_workspace_state_patch(state, patch)
    persist_state(normalized_phone, business_id, state, "customer")


def _merge_workspace_state_patch(state: dict[str, Any], patch: dict[str, Any]) -> None:
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(state.get(key), dict):
            merged = dict(state.get(key) or {})
            _merge_workspace_state_patch(merged, value)
            state[key] = merged
        else:
            state[key] = value


def apply_change_order_decision(
    business_id: str,
    change_order_id: str,
    *,
    decision: str,
    actor_email: str,
    message: str = "",
    terms: Optional[Dict[str, Any]] = None,
) -> dict[str, Any]:
    normalized_decision = str(decision or "").strip().lower()
    if normalized_decision == "approve":
        result = approve_change_order(change_order_id=change_order_id, business_id=business_id, provider_message=message, approved_terms=terms)
    elif normalized_decision == "reject":
        result = reject_change_order(change_order_id=change_order_id, business_id=business_id, provider_message=message)
    else:
        raise ValueError("Unsupported change-order decision.")
    get_collection("interaction_events").insert_one(
        {
            "business_id": business_id,
            "phone": str((get_collection("agreements").find_one({"business_id": business_id, "agreement_id": str(result.get("agreement_id") or "")}) or {}).get("client_phone") or ""),
            "kind": "workspace_change_order_decision",
            "payload": {"change_order_id": change_order_id, "decision": normalized_decision, "actor_email": actor_email, "message": message},
            "created_at": utc_now(),
        }
    )
    agreement = get_collection("agreements").find_one({"business_id": business_id, "agreement_id": str(result.get("agreement_id") or "")}) or {}
    business = get_business_profile(business_id)
    client_phone = str(agreement.get("client_phone") or result.get("requester_phone") or "")
    if client_phone:
        if normalized_decision == "approve":
            send_whatsapp_message(
                client_phone,
                f"Your requested change has been approved. Please review and sign the change order here: {result.get('contract_link', '')}",
                from_number=business.get("whatsapp_number"),
                business_id=business_id,
                notification_type="change_order_signing",
                metadata={"change_order_id": change_order_id, "agreement_id": result.get("agreement_id")},
            )
        else:
            send_whatsapp_message(
                client_phone,
                f"I checked the requested contract change with the service provider. They can’t approve it as requested right now. Note: {message or 'Please reply if you want to discuss an alternative.'}",
                from_number=business.get("whatsapp_number"),
                business_id=business_id,
                notification_type="change_order_rejected",
                metadata={"change_order_id": change_order_id, "agreement_id": result.get("agreement_id")},
            )
    return result


def _serialize_manual_override(value: Dict[str, Any]) -> dict[str, Any]:
    return {
        "active": bool(value.get("active")),
        "updated_at": to_iso(parse_datetime(value.get("updated_at"))),
        "updated_by": str(value.get("updated_by") or ""),
        "note": str(value.get("note") or ""),
    }


def _merge_brief_requirements(requirements: Dict[str, Any], media_assets: List[Dict[str, Any]], terms: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(requirements or {})
    media_context = [
        str(item).strip()
        for item in list(merged.get("media_context") or [])
        if str(item).strip() and not is_non_commercial_update_message(str(item).strip())
    ]
    for asset in media_assets:
        kind = str(asset.get("kind") or "").strip()
        summary = sanitize_prompt_fragment(asset.get("analysis_summary") or asset.get("caption") or "", max_length=180)
        if is_low_signal_media_kind(kind) or is_low_signal_media_summary(summary, kind=kind):
            continue
        if is_non_commercial_update_message(summary):
            continue
        if summary and summary not in media_context:
            media_context.append(summary)
    if media_context:
        merged["media_context"] = media_context[:8]
    if terms.get("scope_of_work") and not merged.get("service_needed"):
        merged["service_needed"] = str(terms.get("scope_of_work") or "").strip()
    if terms.get("timeline") and not merged.get("timeline_signal"):
        merged["timeline_signal"] = str(terms.get("timeline") or "").strip()
    if terms.get("price") and not merged.get("budget_signal"):
        merged["budget_signal"] = f"Rs {float(terms.get('price') or 0.0):.2f}"
    return merged


def _render_workspace_client_brief_markdown(brief: Dict[str, Any]) -> str:
    client = dict(brief.get("client") or {})
    agreement = dict(brief.get("agreement") or {})
    clarity = dict(brief.get("clarity") or {})
    guidance = dict(brief.get("guidance") or {})
    evidence = dict(brief.get("evidence") or {})
    lines = [
        f"# Provider Brief: {client.get('phone', 'Client')}",
        "",
        f"- Generated at: {brief.get('generated_at', '')}",
        f"- Agreement: {agreement.get('agreement_id', 'No active agreement')}",
        f"- State: {agreement.get('state', 'unknown')}",
        f"- Version: {agreement.get('current_version', 0)}",
        f"- Language style: {client.get('language_style', 'english')}",
        f"- Workflow stage: {client.get('workflow_stage', 'unknown')}",
        f"- Current focus: {client.get('current_focus', 'unknown')}",
        "",
        "## Requirements",
    ]
    lines.extend(_markdown_kv_items(dict(brief.get("requirements") or {})))
    lines.extend(
        [
            "",
            "## Current Deal Terms",
        ]
    )
    lines.extend(_markdown_kv_items(dict(brief.get("terms") or {})))
    lines.extend(
        [
            "",
            "## Clarity And Dispute Prevention",
            f"- Contract ready for signing: {'Yes' if clarity.get('ready_for_signing') else 'No'}",
            f"- Readiness score: {float(clarity.get('score') or 0.0):.2f}",
        ]
    )
    if str(clarity.get("headline") or "").strip():
        lines.append(f"- Headline: {str(clarity.get('headline') or '').strip()}")
    if str(clarity.get("summary") or "").strip():
        lines.append(f"- Summary: {str(clarity.get('summary') or '').strip()}")
    lines.extend(_markdown_list_block("Pending items", list(clarity.get("pending_items") or [])))
    lines.extend(_markdown_list_block("Ambiguity flags", list(clarity.get("ambiguity_flags") or [])))
    lines.extend(_markdown_list_block("Assumption flags", list(clarity.get("assumption_flags") or [])))
    lines.extend(_markdown_list_block("Service provider responsibilities", list(((clarity.get("responsibilities") or {}).get("service_provider") or []))))
    lines.extend(_markdown_list_block("Client responsibilities", list(((clarity.get("responsibilities") or {}).get("client") or []))))
    lines.extend(_markdown_list_block("Shared dependencies", list(((clarity.get("responsibilities") or {}).get("shared_dependencies") or []))))
    lines.extend(_markdown_list_block("Exclusions", list(((clarity.get("responsibilities") or {}).get("exclusions") or []))))
    lines.extend(
        [
            "",
            "## Provider Guidance",
        ]
    )
    lines.extend(_markdown_list_block("Cautions", list(guidance.get("service_provider_cautions") or [])))
    lines.extend(_markdown_list_block("Helpful client signals", list(guidance.get("learned_advantages") or [])))
    lines.extend(_markdown_kv_items(dict(guidance.get("client_profile") or {})))
    lines.extend(
        [
            "",
            "## Evidence",
        ]
    )
    lines.extend(_markdown_kv_items(dict(evidence.get("summary") or {})))
    lines.extend(_markdown_list_block("Unsigned promises", list(evidence.get("unsigned_promises") or [])))
    lines.extend(_markdown_list_block("Evidence caution flags", list(evidence.get("caution_flags") or [])))
    lines.extend(_markdown_list_block("Media summaries", [str(item.get("summary") or item.get("label") or "").strip() for item in list(evidence.get("media_summaries") or [])]))
    lines.extend(
        [
            "",
            "## Change Orders",
        ]
    )
    change_orders = list(brief.get("change_orders") or [])
    if not change_orders:
        lines.append("- None")
    else:
        for row in change_orders:
            lines.append(f"- {row.get('change_order_id', '')} | {row.get('status', '')} | {row.get('message', '')}".strip())
    return "\n".join(line for line in lines if line is not None).replace("â€¢", "|").replace("â€™", "'")


def _markdown_kv_items(payload: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    for key, value in payload.items():
        label = key.replace("_", " ").title()
        if isinstance(value, list):
            cleaned = [str(item).strip() for item in value if str(item).strip()]
            if cleaned:
                lines.append(f"- {label}: {', '.join(cleaned)}")
        elif isinstance(value, dict):
            nested = ", ".join(f"{nested_key}: {nested_value}" for nested_key, nested_value in value.items() if str(nested_value).strip())
            if nested:
                lines.append(f"- {label}: {nested}")
        else:
            text = str(value or "").strip()
            if text:
                lines.append(f"- {label}: {text}")
    if not lines:
        lines.append("- None recorded yet")
    return lines


def _markdown_list_block(title: str, items: List[str]) -> List[str]:
    cleaned = [str(item).strip() for item in items if str(item).strip()]
    lines = ["", f"### {title}"]
    if not cleaned:
        lines.append("- None")
        return lines
    lines.extend(f"- {item}" for item in cleaned[:10])
    return lines


def _brief_filename(phone: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", str(phone or "").strip()).strip("-") or "client"
    return f"provider-brief-{slug}.md"


def _dedupe_lines(items: List[str]) -> List[str]:
    cleaned: List[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned[:12]
