from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any, Dict, List

from pymongo import ReturnDocument

from app.db.mongo import generate_id, get_collection, parse_datetime, to_iso, utc_now
from app.services.llm import call_llm, detect_language_style, safe_parse_json


PROJECT_CATEGORIES = {
    "interiors": "Interiors",
    "renovation": "Renovation",
    "new_build": "New Build",
    "commercial": "Commercial Fit-Out",
}

STYLE_SIGNALS = {
    "minimal": {
        "palette": ["Warm white", "Sage ash", "Graphite", "Oak veneer"],
        "materials": ["Oak veneer joinery", "Microcement accents", "Fluted glass", "Matte black hardware"],
        "moves": ["Reduce clutter lines", "Use concealed storage", "Push daylight deeper into the room"],
    },
    "luxury": {
        "palette": ["Ivory", "Walnut", "Champagne bronze", "Travertine"],
        "materials": ["Travertine slabs", "Walnut veneer", "Bronze trims", "Boucle upholstery"],
        "moves": ["Create a focal hospitality zone", "Use layered lighting", "Add tactile premium surfaces"],
    },
    "modern": {
        "palette": ["Soft greige", "Charcoal", "Muted olive", "Brushed steel"],
        "materials": ["Quartz surfaces", "Powder-coated metal", "Engineered wood", "Structured fabrics"],
        "moves": ["Use strong clean lines", "Balance open space with feature walls", "Keep circulation visually clear"],
    },
    "earthy": {
        "palette": ["Terracotta", "Sand", "Olive", "Natural teak"],
        "materials": ["Terracotta tile", "Natural teak", "Textured limewash", "Cane details"],
        "moves": ["Warm the shell with organic textures", "Use grounded low-sheen finishes", "Layer natural materials"],
    },
    "industrial": {
        "palette": ["Concrete grey", "Smoked black", "Rust", "Warm timber"],
        "materials": ["Concrete finish", "Blackened steel", "Exposed conduit detailing", "Reclaimed timber"],
        "moves": ["Celebrate structure", "Use bold contrast", "Keep fixtures expressive and functional"],
    },
}

CATEGORY_DEFAULTS = {
    "interiors": {
        "deliverables": ["Room concepts", "Furniture and storage strategy", "Lighting intent", "Material palette"],
        "exclusions": ["Structural changes requiring engineer sign-off", "MEP redesign outside listed spaces"],
        "dependencies": ["Accurate room measurements", "Client approval on final materials", "Site photos from all major viewpoints"],
    },
    "renovation": {
        "deliverables": ["Renovation concept", "Layout improvements", "Material replacement notes", "Execution sequencing brief"],
        "exclusions": ["Hidden-condition rectification beyond visible scope", "Statutory approvals not listed in package"],
        "dependencies": ["Existing drawings or measured survey", "Condition photos and videos", "Building access constraints"],
    },
    "new_build": {
        "deliverables": ["Spatial concept", "Dimensioned layout direction", "Facade and massing intent", "Specification brief"],
        "exclusions": ["Stamped permit drawings", "Final structural calculations", "Authority submissions"],
        "dependencies": ["Plot dimensions and setbacks", "Municipal rules supplied by client team", "Survey accuracy"],
    },
    "commercial": {
        "deliverables": ["Brand-spatial concept", "Customer flow plan", "Back-of-house zoning", "Material and fit-out brief"],
        "exclusions": ["Landlord approvals", "Specialist kitchen/MEP engineering unless stated", "Licensing compliance filings"],
        "dependencies": ["Brand brief", "Operational requirements", "Site measurement validation"],
    },
}

CURATED_CONTRACTORS = [
    {
        "contractor_id": "contractor_studio_north",
        "name": "Northline Build Studio",
        "city": "Bengaluru",
        "specialties": ["interiors", "renovation", "commercial"],
        "service_radius_km": 35,
        "profile_summary": "Execution partner for premium interiors, office refreshes, and renovation-heavy apartment work.",
    },
    {
        "contractor_id": "contractor_structure_west",
        "name": "Structure West Projects",
        "city": "Mumbai",
        "specialties": ["new_build", "renovation", "commercial"],
        "service_radius_km": 45,
        "profile_summary": "Ground-up residential and commercial execution partner with strong site-coordination discipline.",
    },
    {
        "contractor_id": "contractor_earthworks",
        "name": "Earthworks Habitat",
        "city": "Pune",
        "specialties": ["interiors", "new_build", "renovation"],
        "service_radius_km": 50,
        "profile_summary": "Residential execution network tuned for warm contemporary homes and phased family renovations.",
    },
]


_V2_READY = False


def ensure_v2_collections() -> None:
    global _V2_READY
    if _V2_READY:
        return
    get_collection("v2_projects").create_index("project_id", unique=True)
    get_collection("v2_projects").create_index("status")
    get_collection("v2_projects").create_index([("reviewer_status", 1), ("updated_at", -1)])
    get_collection("v2_projects").create_index([("client_approval.status", 1), ("updated_at", -1)])
    get_collection("v2_project_messages").create_index([("project_id", 1), ("created_at", 1)])
    get_collection("v2_project_assets").create_index([("project_id", 1), ("created_at", 1)])
    get_collection("v2_contract_offers").create_index("offer_id", unique=True)
    get_collection("v2_contract_offers").create_index([("project_id", 1), ("updated_at", -1)])
    get_collection("v2_contract_offers").create_index([("state", 1), ("updated_at", -1)])
    get_collection("v2_contractors").create_index("contractor_id", unique=True)
    now = utc_now()
    for contractor in CURATED_CONTRACTORS:
        get_collection("v2_contractors").update_one(
            {"contractor_id": contractor["contractor_id"]},
            {"$set": {**contractor, "active": True, "updated_at": now}, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )
    _V2_READY = True


def create_project(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_v2_collections()
    now = utc_now()
    category = _normalize_category(payload.get("category"))
    title = str(payload.get("title") or "").strip() or f"{PROJECT_CATEGORIES[category]} Project"
    access_token = secrets.token_urlsafe(18)
    style_notes = str(payload.get("style_notes") or "").strip()
    project = {
        "project_id": generate_id("proj"),
        "title": title,
        "category": category,
        "location": str(payload.get("location") or "India").strip(),
        "description": str(payload.get("description") or "").strip(),
        "status": "drafting",
        "reviewer_status": "draft",
        "handoff_status": "not_ready",
        "client_approval": {"status": "pending", "approved_at": None, "signer_name": ""},
        "site_context": {
            "property_type": str(payload.get("property_type") or "").strip(),
            "area_sqft": str(payload.get("area_sqft") or "").strip(),
            "room_count": str(payload.get("room_count") or "").strip(),
            "spaces": _clean_lines(payload.get("spaces")),
        },
        "budget": {
            "target_inr": str(payload.get("budget_inr") or "").strip(),
            "timeline": str(payload.get("timeline") or "").strip(),
        },
        "taste_profile": {
            "style_notes": style_notes,
            "mood_keywords": _derive_style_keywords([title, style_notes, str(payload.get("description") or "")]),
            "language_style": detect_language_style(" ".join(part for part in [title, style_notes] if part).strip()),
        },
        "design_brief": {},
        "design_artifacts": [],
        "construction_package": {},
        "latest_offer_id": "",
        "access_token_hash": _hash_token(access_token),
        "created_at": now,
        "updated_at": now,
    }
    get_collection("v2_projects").insert_one(project)
    workspace = get_public_project_workspace(project["project_id"], access_token)
    workspace["access_token"] = access_token
    return workspace


def get_public_project_workspace(project_id: str, access_token: str) -> Dict[str, Any]:
    project = _require_project_access(project_id, access_token)
    return _serialize_project_workspace(project)


def add_project_message(project_id: str, access_token: str, content: str, *, author: str = "client") -> Dict[str, Any]:
    project = _require_project_access(project_id, access_token)
    text = str(content or "").strip()
    if not text:
        raise ValueError("Message content is required.")
    now = utc_now()
    get_collection("v2_project_messages").insert_one(
        {"message_id": generate_id("msg"), "project_id": project_id, "author": str(author or "client").strip() or "client", "content": text, "created_at": now}
    )
    keywords = _derive_style_keywords([text])
    merged_keywords = _merge_unique(list((project.get("taste_profile") or {}).get("mood_keywords") or []), keywords)
    get_collection("v2_projects").update_one(
        {"project_id": project_id},
        {"$set": {"updated_at": now, "taste_profile.mood_keywords": merged_keywords[:6], "taste_profile.language_style": detect_language_style(" ".join([text, str((project.get("taste_profile") or {}).get("style_notes") or "")]))}},
    )
    return _serialize_project_workspace(_get_project(project_id))


def add_project_asset(project_id: str, access_token: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    _require_project_access(project_id, access_token)
    kind = str(payload.get("kind") or "reference").strip().lower() or "reference"
    title = str(payload.get("title") or kind.title()).strip()
    notes = str(payload.get("notes") or "").strip()
    if not title and not notes:
        raise ValueError("Asset title or notes are required.")
    now = utc_now()
    get_collection("v2_project_assets").insert_one(
        {"asset_id": generate_id("asset"), "project_id": project_id, "kind": kind, "title": title, "url": str(payload.get("url") or "").strip(), "notes": notes, "created_at": now}
    )
    get_collection("v2_projects").update_one({"project_id": project_id}, {"$set": {"updated_at": now}})
    return _serialize_project_workspace(_get_project(project_id))


def generate_project_outputs(project_id: str, access_token: str, *, mode: str = "design") -> Dict[str, Any]:
    project = _require_project_access(project_id, access_token)
    messages = _list_project_messages(project_id)
    assets = _list_project_assets(project_id)
    generated = _build_project_outputs(project=project, messages=messages, assets=assets, mode=mode)
    updated = get_collection("v2_projects").find_one_and_update(
        {"project_id": project_id},
        {
            "$set": {
                "design_brief": generated["design_brief"],
                "design_artifacts": generated["design_artifacts"],
                "construction_package": generated["construction_package"],
                "status": "drafting" if str(project.get("reviewer_status") or "") == "changes_requested" else str(project.get("status") or "drafting"),
                "updated_at": utc_now(),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    return _serialize_project_workspace(updated or _get_project(project_id))


def submit_project_for_review(project_id: str, access_token: str) -> Dict[str, Any]:
    project = _require_project_access(project_id, access_token)
    if not project.get("construction_package"):
        generate_project_outputs(project_id, access_token)
    updated = get_collection("v2_projects").find_one_and_update(
        {"project_id": project_id},
        {"$set": {"status": "in_review", "reviewer_status": "pending", "handoff_status": "review_required", "updated_at": utc_now()}},
        return_document=ReturnDocument.AFTER,
    )
    return _serialize_project_workspace(updated or _get_project(project_id))


def record_client_move_forward(project_id: str, access_token: str, *, approved: bool, signer_name: str = "") -> Dict[str, Any]:
    project = _require_project_access(project_id, access_token)
    if approved and str(project.get("reviewer_status") or "") != "approved":
        raise ValueError("A reviewer must approve the construction package before client approval.")
    state = "approved" if approved else "declined"
    updated = get_collection("v2_projects").find_one_and_update(
        {"project_id": project_id},
        {
            "$set": {
                "client_approval.status": state,
                "client_approval.approved_at": utc_now() if approved else None,
                "client_approval.signer_name": str(signer_name or "").strip(),
                "status": "client_approved" if approved else "approved_for_client",
                "handoff_status": "ready_for_contractor" if approved else "awaiting_client",
                "updated_at": utc_now(),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    return _serialize_project_workspace(updated or _get_project(project_id))


def list_reviewer_projects(*, reviewer_status: str = "", limit: int = 40) -> List[Dict[str, Any]]:
    ensure_v2_collections()
    query: Dict[str, Any] = {}
    if reviewer_status.strip():
        query["reviewer_status"] = reviewer_status.strip()
    rows = list(get_collection("v2_projects").find(query).sort("updated_at", -1).limit(max(1, min(int(limit or 40), 100))))
    return [_serialize_reviewer_row(row) for row in rows]


def get_reviewer_project_detail(project_id: str) -> Dict[str, Any]:
    ensure_v2_collections()
    project = _get_project(project_id)
    if not project:
        raise ValueError("Project not found.")
    workspace = _serialize_project_workspace(project)
    workspace["contractor_matches"] = list_contractors(category=str(project.get("category") or ""))
    return workspace


def reviewer_decision(project_id: str, *, decision: str, reviewer_email: str, notes: str = "") -> Dict[str, Any]:
    ensure_v2_collections()
    project = _get_project(project_id)
    if not project:
        raise ValueError("Project not found.")
    normalized = str(decision or "").strip().lower()
    if normalized not in {"approve", "changes_requested"}:
        raise ValueError("Unsupported reviewer decision.")
    status = "approved" if normalized == "approve" else "changes_requested"
    lifecycle = "approved_for_client" if normalized == "approve" else "needs_revision"
    updated = get_collection("v2_projects").find_one_and_update(
        {"project_id": project_id},
        {
            "$set": {
                "reviewer_status": status,
                "status": lifecycle,
                "handoff_status": "awaiting_client" if normalized == "approve" else "revision_required",
                "construction_package.reviewer_decision": {
                    "decision": normalized,
                    "reviewed_by": str(reviewer_email or "").strip(),
                    "notes": str(notes or "").strip(),
                    "reviewed_at": utc_now(),
                },
                "updated_at": utc_now(),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    return _serialize_project_workspace(updated or _get_project(project_id))


def list_contractors(*, category: str = "") -> List[Dict[str, Any]]:
    ensure_v2_collections()
    rows = list(get_collection("v2_contractors").find({"active": True}).sort("name", 1))
    normalized_category = _normalize_category(category) if str(category or "").strip() else ""
    filtered = []
    for row in rows:
        specialties = list(row.get("specialties") or [])
        if normalized_category and normalized_category not in specialties:
            continue
        filtered.append(
            {
                "contractor_id": str(row.get("contractor_id") or ""),
                "name": str(row.get("name") or ""),
                "city": str(row.get("city") or ""),
                "specialties": specialties,
                "profile_summary": str(row.get("profile_summary") or ""),
            }
        )
    return filtered


def create_contract_offer(project_id: str, *, contractor_id: str, actor_email: str) -> Dict[str, Any]:
    ensure_v2_collections()
    project = _get_project(project_id)
    if not project:
        raise ValueError("Project not found.")
    if str(project.get("reviewer_status") or "") != "approved":
        raise ValueError("Reviewer approval is required before contractor outreach.")
    if str(((project.get("client_approval") or {}).get("status") or "")) != "approved":
        raise ValueError("Client approval is required before contractor outreach.")
    contractor = get_collection("v2_contractors").find_one({"contractor_id": contractor_id, "active": True})
    if not contractor:
        raise ValueError("Contractor not found.")
    package = dict(project.get("construction_package") or {})
    if not package:
        raise ValueError("Construction package is missing.")
    contractor_token = secrets.token_urlsafe(18)
    offer = {
        "offer_id": generate_id("offer"),
        "project_id": project_id,
        "contractor_id": contractor_id,
        "contractor_token_hash": _hash_token(contractor_token),
        "state": "drafted",
        "client_signature": {"signed_at": None, "signer_name": ""},
        "contractor_response": {"decision": "", "responded_at": None, "notes": "", "contractor_name": ""},
        "created_by": str(actor_email or "").strip(),
        "summary": _build_contract_offer_summary(project, contractor, package),
        "terms": _build_contract_offer_terms(project, contractor, package),
        "created_at": utc_now(),
        "updated_at": utc_now(),
    }
    get_collection("v2_contract_offers").insert_one(offer)
    get_collection("v2_projects").update_one(
        {"project_id": project_id},
        {"$set": {"latest_offer_id": offer["offer_id"], "status": "offer_prepared", "handoff_status": "offer_prepared", "updated_at": utc_now()}},
    )
    payload = _serialize_contract_offer(offer)
    payload["contractor_token"] = contractor_token
    return payload


def client_sign_contract_offer(offer_id: str, *, project_access_token: str, signer_name: str) -> Dict[str, Any]:
    ensure_v2_collections()
    offer = _get_offer(offer_id)
    if not offer:
        raise ValueError("Contract offer not found.")
    _require_project_access(str(offer.get("project_id") or ""), project_access_token)
    if str(offer.get("state") or "") not in {"drafted", "client_signed_pending"}:
        raise ValueError("Offer is not available for client signature.")
    updated = get_collection("v2_contract_offers").find_one_and_update(
        {"offer_id": offer_id},
        {
            "$set": {
                "state": "awaiting_contractor",
                "client_signature.signed_at": utc_now(),
                "client_signature.signer_name": str(signer_name or "").strip(),
                "updated_at": utc_now(),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    get_collection("v2_projects").update_one(
        {"project_id": str(offer.get("project_id") or "")},
        {"$set": {"status": "awaiting_contractor", "handoff_status": "awaiting_contractor", "updated_at": utc_now()}},
    )
    return _serialize_contract_offer(updated or _get_offer(offer_id))


def get_public_contract_offer(offer_id: str, *, contractor_token: str) -> Dict[str, Any]:
    offer = _get_offer(offer_id)
    if not offer:
        raise ValueError("Contract offer not found.")
    _require_token_match(str(offer.get("contractor_token_hash") or ""), contractor_token)
    project = _get_project(str(offer.get("project_id") or "")) or {}
    contractor = get_collection("v2_contractors").find_one({"contractor_id": str(offer.get("contractor_id") or "")}) or {}
    return {
        "offer": _serialize_contract_offer(offer),
        "project": {
            "project_id": str(project.get("project_id") or ""),
            "title": str(project.get("title") or ""),
            "category": str(project.get("category") or ""),
            "category_label": PROJECT_CATEGORIES.get(str(project.get("category") or ""), "Project"),
            "location": str(project.get("location") or ""),
            "description": str(project.get("description") or ""),
        },
        "contractor": {
            "contractor_id": str(contractor.get("contractor_id") or ""),
            "name": str(contractor.get("name") or ""),
            "city": str(contractor.get("city") or ""),
            "specialties": list(contractor.get("specialties") or []),
            "profile_summary": str(contractor.get("profile_summary") or ""),
        },
    }


def contractor_decision(offer_id: str, *, contractor_token: str, decision: str, contractor_name: str = "", notes: str = "") -> Dict[str, Any]:
    offer = _get_offer(offer_id)
    if not offer:
        raise ValueError("Contract offer not found.")
    _require_token_match(str(offer.get("contractor_token_hash") or ""), contractor_token)
    return _apply_contractor_decision(offer, decision=decision, contractor_name=contractor_name, notes=notes)


def reviewer_force_contractor_decision(offer_id: str, *, decision: str, actor_email: str, notes: str = "") -> Dict[str, Any]:
    offer = _get_offer(offer_id)
    if not offer:
        raise ValueError("Contract offer not found.")
    contractor_name = str((get_collection("v2_contractors").find_one({"contractor_id": str(offer.get("contractor_id") or "")}) or {}).get("name") or actor_email)
    return _apply_contractor_decision(offer, decision=decision, contractor_name=contractor_name, notes=notes)


def _apply_contractor_decision(offer: Dict[str, Any], *, decision: str, contractor_name: str, notes: str) -> Dict[str, Any]:
    normalized = str(decision or "").strip().lower()
    if normalized not in {"accept", "counter"}:
        raise ValueError("Unsupported contractor decision.")
    next_state = "accepted" if normalized == "accept" else "countered"
    updated = get_collection("v2_contract_offers").find_one_and_update(
        {"offer_id": str(offer.get("offer_id") or "")},
        {
            "$set": {
                "state": next_state,
                "contractor_response.decision": normalized,
                "contractor_response.responded_at": utc_now(),
                "contractor_response.notes": str(notes or "").strip(),
                "contractor_response.contractor_name": str(contractor_name or "").strip(),
                "updated_at": utc_now(),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    project_state = "matched" if normalized == "accept" else "contractor_countered"
    get_collection("v2_projects").update_one(
        {"project_id": str(offer.get("project_id") or "")},
        {"$set": {"status": project_state, "handoff_status": project_state, "updated_at": utc_now()}},
    )
    return _serialize_contract_offer(updated or _get_offer(str(offer.get("offer_id") or "")))


def _build_project_outputs(*, project: Dict[str, Any], messages: List[Dict[str, Any]], assets: List[Dict[str, Any]], mode: str) -> Dict[str, Any]:
    facts = _collect_project_facts(project=project, messages=messages, assets=assets)
    llm_payload = _generate_with_llm(facts)
    style_key = facts["style_keywords"][0] if facts["style_keywords"] else "modern"
    style_profile = STYLE_SIGNALS.get(style_key, STYLE_SIGNALS["modern"])
    defaults = CATEGORY_DEFAULTS[facts["category"]]
    design_brief = {
        "headline": str(llm_payload.get("headline") or f"{PROJECT_CATEGORIES[facts['category']]} plan for {project.get('title') or 'the project'}").strip(),
        "summary": str(llm_payload.get("summary") or _default_brief_summary(facts)).strip(),
        "style_keywords": facts["style_keywords"],
        "project_story": str(llm_payload.get("project_story") or _default_project_story(facts, style_key)).strip(),
        "priority_spaces": facts["spaces"],
    }
    design_artifacts = [
        {
            "artifact_id": generate_id("artifact"),
            "type": "moodboard",
            "title": "Moodboard Direction",
            "body": f"Palette: {', '.join(style_profile['palette'])}. Materials: {', '.join(style_profile['materials'])}.",
        },
        {"artifact_id": generate_id("artifact"), "type": "render_prompt", "title": "Hero Visualization Prompt", "body": _build_render_prompt(facts, style_profile)},
        {
            "artifact_id": generate_id("artifact"),
            "type": "layout_moves",
            "title": "Spatial Moves",
            "items": _merge_unique(list(llm_payload.get("layout_moves") or []), style_profile["moves"])[:5],
        },
    ]
    checklist = _build_reviewer_checklist(facts)
    construction_package = {
        "package_version": 1,
        "prepared_for_review": mode == "package" or str(project.get("reviewer_status") or "") in {"pending", "approved"},
        "design_direction": {
            "headline": design_brief["headline"],
            "summary": design_brief["summary"],
            "palette": _merge_unique(list(llm_payload.get("palette") or []), style_profile["palette"])[:6],
            "materials": _merge_unique(list(llm_payload.get("materials") or []), style_profile["materials"])[:6],
        },
        "deliverables": defaults["deliverables"],
        "layout_guidance": _merge_unique(list(llm_payload.get("layout_guidance") or []), style_profile["moves"])[:6],
        "render_prompts": [artifact["body"] for artifact in design_artifacts if artifact["type"] == "render_prompt"],
        "execution_scope": _build_execution_scope(facts),
        "measurement_needs": checklist["pending_items"] or ["Site dimensions should be validated before execution pricing."],
        "assumptions": _build_assumptions(facts),
        "dependencies": defaults["dependencies"],
        "exclusions": defaults["exclusions"],
        "contractor_brief": _build_contractor_brief(facts),
        "client_protection_clauses": [
            "Only the reviewed package, explicit inclusions, exclusions, and latest approved revisions are binding.",
            "Unknown site conditions, structural issues, and hidden service lines require a documented change order before work expands.",
            "Materials, finishes, room-wise quantities, and execution assumptions should be confirmed against site measurements before procurement.",
            "Any contractor counterproposal must preserve clarity on scope, timeline, payment stages, and exclusions before acceptance.",
        ],
        "reviewer_checklist": checklist,
    }
    return {"design_brief": design_brief, "design_artifacts": design_artifacts, "construction_package": construction_package}


def _generate_with_llm(facts: Dict[str, Any]) -> Dict[str, Any]:
    system = (
        "You are an architecture and home-design planning agent.\n"
        "Return JSON with keys headline, summary, project_story, palette, materials, layout_moves, layout_guidance.\n"
        "Be concrete, tasteful, and execution-aware."
    )
    try:
        raw = call_llm([{"role": "system", "content": system}, {"role": "user", "content": str(facts)}], json_mode=True, temperature=0.2, tier="balanced")
        parsed = safe_parse_json(raw)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return {}


def _collect_project_facts(*, project: Dict[str, Any], messages: List[Dict[str, Any]], assets: List[Dict[str, Any]]) -> Dict[str, Any]:
    text_blobs = [
        str(project.get("title") or ""),
        str(project.get("description") or ""),
        str(((project.get("taste_profile") or {}).get("style_notes") or "")),
        " ".join(str(row.get("content") or "") for row in messages[-8:]),
        " ".join(str(row.get("notes") or row.get("title") or "") for row in assets[-6:]),
    ]
    spaces = _clean_lines(((project.get("site_context") or {}).get("spaces") or []))
    if not spaces:
        spaces = _derive_spaces_from_text(" ".join(text_blobs), category=str(project.get("category") or "interiors"))
    budget = dict(project.get("budget") or {})
    return {
        "project_id": str(project.get("project_id") or ""),
        "title": str(project.get("title") or ""),
        "category": _normalize_category(project.get("category")),
        "location": str(project.get("location") or ""),
        "description": str(project.get("description") or ""),
        "style_keywords": _derive_style_keywords(text_blobs),
        "spaces": spaces,
        "budget_inr": str(budget.get("target_inr") or "").strip(),
        "timeline": str(budget.get("timeline") or "").strip(),
        "property_type": str((project.get("site_context") or {}).get("property_type") or "").strip(),
        "area_sqft": str((project.get("site_context") or {}).get("area_sqft") or "").strip(),
        "room_count": str((project.get("site_context") or {}).get("room_count") or "").strip(),
        "asset_count": len(assets),
        "message_count": len(messages),
    }


def _build_reviewer_checklist(facts: Dict[str, Any]) -> Dict[str, Any]:
    pending = []
    if not facts["spaces"]:
        pending.append("List the main rooms or zones the package should cover.")
    if not facts["budget_inr"]:
        pending.append("Confirm the target budget range in INR.")
    if not facts["timeline"]:
        pending.append("Confirm the desired execution timeline.")
    if not facts["area_sqft"] and facts["category"] in {"new_build", "commercial", "renovation"}:
        pending.append("Capture the site area or measured footprint before contractor pricing.")
    if facts["asset_count"] < 1:
        pending.append("Add site photos, sketches, PDFs, or reference captures.")
    return {"ready": not pending, "pending_items": pending, "score": round(max(0.35, 1 - (len(pending) * 0.14)), 2)}


def _build_execution_scope(facts: Dict[str, Any]) -> List[str]:
    scope = [
        f"Translate the approved {PROJECT_CATEGORIES[facts['category']].lower()} direction into a buildable room-by-room scope.",
        "Validate all critical site dimensions before procurement or execution commitments.",
    ]
    for space in facts["spaces"][:5]:
        scope.append(f"Develop the execution brief for {space}.")
    return scope


def _build_assumptions(facts: Dict[str, Any]) -> List[str]:
    assumptions = [
        "All concept outputs remain subject to measured-site validation.",
        "Execution pricing must reflect contractor site verification before procurement starts.",
    ]
    if facts["budget_inr"]:
        assumptions.append(f"Current package direction is aligned to a target budget of approximately INR {facts['budget_inr']}.")
    if facts["timeline"]:
        assumptions.append(f"Target completion intent is {facts['timeline']}, subject to contractor sequencing and approvals.")
    return assumptions


def _build_contractor_brief(facts: Dict[str, Any]) -> List[str]:
    brief = [
        f"Project type: {PROJECT_CATEGORIES[facts['category']]}",
        f"Location: {facts['location'] or 'India'}",
        f"Priority spaces: {', '.join(facts['spaces']) if facts['spaces'] else 'To be finalized'}",
    ]
    if facts["budget_inr"]:
        brief.append(f"Indicative budget intent: INR {facts['budget_inr']}")
    if facts["timeline"]:
        brief.append(f"Desired timeline: {facts['timeline']}")
    return brief


def _build_render_prompt(facts: Dict[str, Any], style_profile: Dict[str, List[str]]) -> str:
    spaces = ", ".join(facts["spaces"][:3]) if facts["spaces"] else "the primary living zones"
    return (
        f"Create a high-detail architectural interior visualization for {spaces} in {facts['location'] or 'India'}, "
        f"with a {', '.join(facts['style_keywords'][:3] or ['modern'])} direction, palette of {', '.join(style_profile['palette'][:4])}, "
        f"and materials including {', '.join(style_profile['materials'][:4])}. Focus on buildable details, lighting, joinery intent, and human-scaled realism."
    )


def _build_contract_offer_summary(project: Dict[str, Any], contractor: Dict[str, Any], package: Dict[str, Any]) -> str:
    return (
        f"{contractor.get('name', 'Selected contractor')} is being invited to execute the reviewed "
        f"{PROJECT_CATEGORIES[_normalize_category(project.get('category'))].lower()} package for {project.get('title') or 'this project'}."
    )


def _build_contract_offer_terms(project: Dict[str, Any], contractor: Dict[str, Any], package: Dict[str, Any]) -> Dict[str, Any]:
    budget = dict(project.get("budget") or {})
    return {
        "relationship": "client_contractor",
        "project_title": str(project.get("title") or ""),
        "contractor_name": str(contractor.get("name") or ""),
        "scope_summary": list(package.get("execution_scope") or []),
        "deliverables": list(package.get("deliverables") or []),
        "assumptions": list(package.get("assumptions") or []),
        "dependencies": list(package.get("dependencies") or []),
        "exclusions": list(package.get("exclusions") or []),
        "target_budget_inr": str(budget.get("target_inr") or "").strip(),
        "target_timeline": str(budget.get("timeline") or "").strip(),
        "client_protection_clauses": list(package.get("client_protection_clauses") or []),
    }


def _serialize_project_workspace(project: Dict[str, Any]) -> Dict[str, Any]:
    project_id = str(project.get("project_id") or "")
    offers = [_serialize_contract_offer(row) for row in get_collection("v2_contract_offers").find({"project_id": project_id}).sort("updated_at", -1)]
    return {
        "project": {
            "project_id": project_id,
            "title": str(project.get("title") or ""),
            "category": str(project.get("category") or ""),
            "category_label": PROJECT_CATEGORIES.get(str(project.get("category") or ""), "Project"),
            "location": str(project.get("location") or ""),
            "description": str(project.get("description") or ""),
            "status": str(project.get("status") or ""),
            "reviewer_status": str(project.get("reviewer_status") or ""),
            "handoff_status": str(project.get("handoff_status") or ""),
            "client_approval": {
                "status": str(((project.get("client_approval") or {}).get("status") or "")),
                "approved_at": to_iso(parse_datetime((project.get("client_approval") or {}).get("approved_at"))),
                "signer_name": str(((project.get("client_approval") or {}).get("signer_name") or "")),
            },
            "site_context": dict(project.get("site_context") or {}),
            "budget": dict(project.get("budget") or {}),
            "taste_profile": dict(project.get("taste_profile") or {}),
            "latest_offer_id": str(project.get("latest_offer_id") or ""),
            "created_at": to_iso(parse_datetime(project.get("created_at"))),
            "updated_at": to_iso(parse_datetime(project.get("updated_at"))),
        },
        "messages": [
            {"message_id": str(row.get("message_id") or ""), "author": str(row.get("author") or ""), "content": str(row.get("content") or ""), "created_at": to_iso(parse_datetime(row.get("created_at")))}
            for row in _list_project_messages(project_id)
        ],
        "assets": [
            {"asset_id": str(row.get("asset_id") or ""), "kind": str(row.get("kind") or ""), "title": str(row.get("title") or ""), "url": str(row.get("url") or ""), "notes": str(row.get("notes") or ""), "created_at": to_iso(parse_datetime(row.get("created_at")))}
            for row in _list_project_assets(project_id)
        ],
        "design_brief": dict(project.get("design_brief") or {}),
        "design_artifacts": list(project.get("design_artifacts") or []),
        "construction_package": dict(project.get("construction_package") or {}),
        "contract_offers": offers,
        "contractor_matches": list_contractors(category=str(project.get("category") or ""))[:3],
    }


def _serialize_reviewer_row(project: Dict[str, Any]) -> Dict[str, Any]:
    package = dict(project.get("construction_package") or {})
    checklist = dict(package.get("reviewer_checklist") or {})
    return {
        "project_id": str(project.get("project_id") or ""),
        "title": str(project.get("title") or ""),
        "category": str(project.get("category") or ""),
        "location": str(project.get("location") or ""),
        "status": str(project.get("status") or ""),
        "reviewer_status": str(project.get("reviewer_status") or ""),
        "handoff_status": str(project.get("handoff_status") or ""),
        "client_approval_status": str(((project.get("client_approval") or {}).get("status") or "")),
        "checklist_ready": bool(checklist.get("ready")),
        "checklist_score": float(checklist.get("score") or 0.0),
        "pending_items": list(checklist.get("pending_items") or []),
        "updated_at": to_iso(parse_datetime(project.get("updated_at"))),
    }


def _serialize_contract_offer(offer: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "offer_id": str(offer.get("offer_id") or ""),
        "project_id": str(offer.get("project_id") or ""),
        "contractor_id": str(offer.get("contractor_id") or ""),
        "state": str(offer.get("state") or ""),
        "summary": str(offer.get("summary") or ""),
        "terms": dict(offer.get("terms") or {}),
        "client_signature": {
            "signed_at": to_iso(parse_datetime((offer.get("client_signature") or {}).get("signed_at"))),
            "signer_name": str(((offer.get("client_signature") or {}).get("signer_name") or "")),
        },
        "contractor_response": {
            "decision": str(((offer.get("contractor_response") or {}).get("decision") or "")),
            "responded_at": to_iso(parse_datetime((offer.get("contractor_response") or {}).get("responded_at"))),
            "notes": str(((offer.get("contractor_response") or {}).get("notes") or "")),
            "contractor_name": str(((offer.get("contractor_response") or {}).get("contractor_name") or "")),
        },
        "created_at": to_iso(parse_datetime(offer.get("created_at"))),
        "updated_at": to_iso(parse_datetime(offer.get("updated_at"))),
    }


def _get_project(project_id: str) -> Dict[str, Any] | None:
    ensure_v2_collections()
    row = get_collection("v2_projects").find_one({"project_id": str(project_id or "").strip()})
    return dict(row) if row else None


def _get_offer(offer_id: str) -> Dict[str, Any] | None:
    ensure_v2_collections()
    row = get_collection("v2_contract_offers").find_one({"offer_id": str(offer_id or "").strip()})
    return dict(row) if row else None


def _list_project_messages(project_id: str) -> List[Dict[str, Any]]:
    return list(get_collection("v2_project_messages").find({"project_id": project_id}).sort("created_at", 1))


def _list_project_assets(project_id: str) -> List[Dict[str, Any]]:
    return list(get_collection("v2_project_assets").find({"project_id": project_id}).sort("created_at", 1))


def _require_project_access(project_id: str, access_token: str) -> Dict[str, Any]:
    project = _get_project(project_id)
    if not project:
        raise ValueError("Project not found.")
    _require_token_match(str(project.get("access_token_hash") or ""), access_token)
    return project


def _require_token_match(expected_hash: str, access_token: str) -> None:
    supplied = str(access_token or "").strip()
    if not supplied:
        raise ValueError("Access token is required.")
    if not hmac.compare_digest(str(expected_hash or ""), _hash_token(supplied)):
        raise ValueError("Invalid project access token.")


def _hash_token(value: str) -> str:
    return hashlib.sha256(str(value or "").strip().encode("utf-8")).hexdigest()


def _normalize_category(value: Any) -> str:
    normalized = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if normalized not in PROJECT_CATEGORIES:
        return "interiors"
    return normalized


def _derive_style_keywords(texts: List[str]) -> List[str]:
    corpus = " ".join(str(text or "").lower() for text in texts if str(text or "").strip())
    matches = []
    for keyword in STYLE_SIGNALS:
        if keyword in corpus:
            matches.append(keyword)
    if "contemporary" in corpus and "modern" not in matches:
        matches.append("modern")
    if "warm" in corpus and "earthy" not in matches:
        matches.append("earthy")
    if not matches:
        matches = ["modern", "minimal"]
    return matches[:4]


def _derive_spaces_from_text(text: str, *, category: str) -> List[str]:
    normalized = str(text or "").lower()
    candidates = []
    for room in ["living room", "bedroom", "kitchen", "bathroom", "foyer", "terrace", "office", "reception", "meeting room", "facade"]:
        if room in normalized:
            candidates.append(room.title())
    if candidates:
        return candidates[:6]
    if category == "commercial":
        return ["Customer zone", "Back-of-house", "Storefront"]
    if category == "new_build":
        return ["Ground floor", "Upper floor", "Facade"]
    return ["Living room", "Primary bedroom", "Kitchen"]


def _default_brief_summary(facts: Dict[str, Any]) -> str:
    spaces = ", ".join(facts["spaces"][:3]) if facts["spaces"] else "the primary spaces"
    return (
        f"Develop a buildable {PROJECT_CATEGORIES[facts['category']].lower()} direction for {spaces} in {facts['location'] or 'India'}, "
        f"balancing the requested aesthetic with execution clarity, measurable scope, and contractor-ready documentation."
    )


def _default_project_story(facts: Dict[str, Any], style_key: str) -> str:
    return (
        f"The design should feel {style_key}, calm, and intentional while staying practical for real execution. "
        f"Every major decision should connect the visual vibe to material choices, layout behavior, and handoff readiness."
    )


def _clean_lines(value: Any) -> List[str]:
    if isinstance(value, list):
        source = value
    elif isinstance(value, str):
        source = [part.strip() for part in value.split(",")]
    else:
        source = []
    cleaned: List[str] = []
    for item in source:
        text = str(item or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned[:8]


def _merge_unique(left: List[str], right: List[str]) -> List[str]:
    merged: List[str] = []
    for item in list(left or []) + list(right or []):
        text = str(item or "").strip()
        if text and text not in merged:
            merged.append(text)
    return merged
