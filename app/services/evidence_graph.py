from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.db.mongo import DEFAULT_BUSINESS_ID, generate_id, get_collection, utc_now
from app.services.agreement import get_agreement, get_current_version
from app.services.llm import call_llm, safe_parse_json


def record_evidence_entry(
    *,
    business_id: str,
    agreement_id: str = "",
    phone: str = "",
    entry_type: str,
    role: str = "",
    title: str = "",
    content: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    claims: Optional[List[str]] = None,
    source_refs: Optional[List[str]] = None,
) -> Dict[str, Any]:
    document = {
        "entry_id": generate_id("evid"),
        "business_id": business_id or DEFAULT_BUSINESS_ID,
        "agreement_id": str(agreement_id or "").strip(),
        "phone": str(phone or "").strip(),
        "entry_type": str(entry_type or "").strip() or "note",
        "role": str(role or "").strip(),
        "title": str(title or "").strip(),
        "content": str(content or "").strip(),
        "claims": [str(item).strip() for item in list(claims or []) if str(item).strip()][:12],
        "source_refs": [str(item).strip() for item in list(source_refs or []) if str(item).strip()][:20],
        "metadata": dict(metadata or {}),
        "created_at": utc_now(),
    }
    get_collection("evidence_entries").insert_one(document)
    return document


def build_agreement_evidence_graph(agreement_id: str, *, business_id: str = DEFAULT_BUSINESS_ID) -> Dict[str, Any]:
    agreement = get_agreement(agreement_id, business_id=business_id) or {}
    version = get_current_version(agreement_id) or {}
    entries = list(get_collection("evidence_entries").find({"business_id": business_id, "agreement_id": agreement_id}).sort("created_at", 1))
    negotiation_events = list(get_collection("negotiation_events").find({"agreement_id": agreement_id}).sort("timestamp", 1))
    change_orders = list(get_collection("change_orders").find({"business_id": business_id, "agreement_id": agreement_id}).sort("created_at", 1))
    terms = dict(version.get("terms") or {})

    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    for entry in entries:
        node_id = str(entry.get("entry_id") or "")
        nodes.append(
            {
                "id": node_id,
                "type": str(entry.get("entry_type") or ""),
                "title": str(entry.get("title") or entry.get("entry_type") or "").strip(),
                "role": str(entry.get("role") or "").strip(),
                "created_at": entry.get("created_at").isoformat() if hasattr(entry.get("created_at"), "isoformat") else str(entry.get("created_at") or ""),
            }
        )
        for ref in list(entry.get("source_refs") or []):
            edges.append({"from": node_id, "to": str(ref), "type": "derived_from"})

    promise_review = _analyze_unsigned_promises(terms=terms, evidence_entries=entries, negotiation_events=negotiation_events)
    return {
        "agreement_id": agreement_id,
        "state": str(agreement.get("state") or ""),
        "nodes": nodes[:200],
        "edges": edges[:400],
        "summary": {
            "evidence_entries": len(entries),
            "negotiation_events": len(negotiation_events),
            "change_orders": len(change_orders),
            "unsigned_promise_count": len(list(promise_review.get("unsigned_promises") or [])),
        },
        "unsigned_promises": list(promise_review.get("unsigned_promises") or []),
        "caution_flags": list(promise_review.get("caution_flags") or []),
    }


def sync_agreement_evidence_summary(agreement_id: str, *, business_id: str = DEFAULT_BUSINESS_ID) -> Dict[str, Any]:
    graph = build_agreement_evidence_graph(agreement_id, business_id=business_id)
    summary = {
        "entries": int(((graph.get("summary") or {}).get("evidence_entries") or 0)),
        "unsigned_promise_count": int(((graph.get("summary") or {}).get("unsigned_promise_count") or 0)),
        "caution_flags": list(graph.get("caution_flags") or [])[:6],
        "unsigned_promises": list(graph.get("unsigned_promises") or [])[:6],
        "updated_at": utc_now(),
    }
    get_collection("agreements").update_one(
        {"business_id": business_id, "agreement_id": agreement_id},
        {"$set": {"evidence_summary": summary, "updated_at": utc_now()}},
    )
    return summary


def _analyze_unsigned_promises(*, terms: Dict[str, Any], evidence_entries: List[Dict[str, Any]], negotiation_events: List[Dict[str, Any]]) -> Dict[str, Any]:
    claims: List[str] = []
    for entry in evidence_entries:
        claims.extend(str(item).strip() for item in list(entry.get("claims") or []) if str(item).strip())
        if entry.get("entry_type") in {"assistant_message", "provider_message"} and str(entry.get("content") or "").strip():
            claims.append(str(entry.get("content") or "").strip())
    claims.extend(str(row.get("message") or "").strip() for row in negotiation_events if str(row.get("message") or "").strip())
    claims = [item for item in claims if item][:16]
    if not claims:
        return {"unsigned_promises": [], "caution_flags": []}

    prompt_payload = {"claims": claims, "final_terms": terms}
    system = (
        "Review the evidence claims against the final signed service terms.\n"
        "Return JSON with keys unsigned_promises and caution_flags.\n"
        "Only flag a claim as unsigned_promises if it sounds like a commitment or expectation that is not clearly represented in the final terms."
    )
    try:
        raw = call_llm(
            [{"role": "system", "content": system}, {"role": "user", "content": str(prompt_payload)}],
            json_mode=True,
            temperature=0.12,
            tier="balanced",
        )
        parsed = safe_parse_json(raw)
        if isinstance(parsed, dict):
            return {
                "unsigned_promises": [str(item).strip() for item in list(parsed.get("unsigned_promises") or []) if str(item).strip()][:8],
                "caution_flags": [str(item).strip() for item in list(parsed.get("caution_flags") or []) if str(item).strip()][:8],
            }
    except Exception:
        pass

    final_text = " ".join(str(value or "").lower() for value in terms.values())
    unsigned_promises: List[str] = []
    caution_flags: List[str] = []
    for claim in claims:
        lowered = claim.lower()
        if any(token in lowered for token in {"warranty", "guarantee", "included", "free", "support", "same day", "unlimited", "complete"}):
            if not any(token in final_text for token in {"warranty", "guarantee", "included", "support", "same day"}):
                unsigned_promises.append(claim[:220])
    if unsigned_promises:
        caution_flags.append("Some promises or expectations in the conversation may not be fully captured in the final written terms.")
    return {"unsigned_promises": unsigned_promises[:8], "caution_flags": caution_flags[:8]}
