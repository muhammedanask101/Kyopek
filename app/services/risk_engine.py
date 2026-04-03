from __future__ import annotations

from typing import Any, Dict

from app.services.llm import call_llm, safe_parse_json


def evaluate_progression_risk(
    *,
    stage: str,
    agreement_context: Dict[str, Any],
    latest_message: str = "",
    requirements: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    contract_context = dict((agreement_context or {}).get("contract_context") or {})
    payload = {
        "stage": str(stage or ""),
        "latest_message": str(latest_message or "").strip(),
        "readiness": dict(contract_context.get("readiness") or {}),
        "ambiguity": dict(contract_context.get("ambiguity_prevention") or {}),
        "assumptions": dict(contract_context.get("assumption_detection") or {}),
        "requirements": dict(requirements or {}),
    }
    system = (
        "You are a progression risk engine for a dispute-preventive service sales agent.\n"
        "Decide whether the agent should ask, infer, or move_forward.\n"
        "Return JSON with keys mode, score, rationale, top_questions, evidence_gaps, caution_flags."
    )
    try:
        raw = call_llm(
            [{"role": "system", "content": system}, {"role": "user", "content": str(payload)}],
            json_mode=True,
            temperature=0.12,
            tier="balanced",
        )
        parsed = safe_parse_json(raw)
        if isinstance(parsed, dict):
            return _normalize_risk(parsed)
    except Exception:
        pass
    return _fallback_risk(payload)


def _normalize_risk(payload: Dict[str, Any]) -> Dict[str, Any]:
    mode = str(payload.get("mode") or "ask").strip().lower()
    if mode not in {"ask", "infer", "move_forward"}:
        mode = "ask"
    return {
        "mode": mode,
        "score": round(float(payload.get("score") or 0.0), 3),
        "rationale": str(payload.get("rationale") or "").strip(),
        "top_questions": [str(item).strip() for item in list(payload.get("top_questions") or []) if str(item).strip()][:4],
        "evidence_gaps": [str(item).strip() for item in list(payload.get("evidence_gaps") or []) if str(item).strip()][:6],
        "caution_flags": [str(item).strip() for item in list(payload.get("caution_flags") or []) if str(item).strip()][:6],
    }


def _fallback_risk(payload: Dict[str, Any]) -> Dict[str, Any]:
    readiness = dict(payload.get("readiness") or {})
    ambiguity = dict(payload.get("ambiguity") or {})
    assumptions = dict(payload.get("assumptions") or {})
    pending = list(readiness.get("pending_items") or [])
    ambiguity_flags = list(ambiguity.get("flags") or [])
    assumption_flags = list(assumptions.get("flags") or [])
    if pending or ambiguity_flags or assumption_flags:
        return {
            "mode": "ask",
            "score": 0.82,
            "rationale": "Unresolved ambiguity or assumptions still affect the contract meaning.",
            "top_questions": [str(item).strip() for item in list(readiness.get("next_questions") or [])[:2] if str(item).strip()],
            "evidence_gaps": [str(item).strip() for item in (pending[:2] + ambiguity_flags[:1] + assumption_flags[:1]) if str(item).strip()],
            "caution_flags": ["Do not move to signing until the blocking points are turned into explicit written terms."],
        }
    return {
        "mode": "move_forward",
        "score": 0.24,
        "rationale": "The current agreement context appears clear enough to continue without another blocking clarification.",
        "top_questions": [],
        "evidence_gaps": [],
        "caution_flags": [],
    }
