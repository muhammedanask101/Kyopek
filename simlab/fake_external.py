from __future__ import annotations

import ast
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_load(content: str) -> Any:
    text = str(content or "").strip()
    if not text:
        return {}
    for loader in (json.loads, ast.literal_eval):
        try:
            return loader(text)
        except Exception:
            continue
    return {}


def _style_text(style: str, english: str, manglish: str, malayalam: str) -> str:
    normalized = str(style or "").strip().lower()
    if normalized == "malayalam":
        return malayalam
    if normalized == "manglish":
        return manglish
    return english


def _dedupe_strings(items: Iterable[str]) -> list[str]:
    unique: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in unique:
            unique.append(text)
    return unique


@dataclass
class FakeMetaProvider:
    parser: Any
    outbound_messages: list[dict[str, Any]] = field(default_factory=list)

    provider_name: str = "meta-sim"

    def send_text(self, to: str, text: str, from_number: str = "") -> Dict[str, Any]:
        message = {
            "success": True,
            "provider": self.provider_name,
            "to": to,
            "from": from_number,
            "message_id": f"wamid.sim.{len(self.outbound_messages) + 1}",
            "text": text,
            "created_at": _now_iso(),
        }
        self.outbound_messages.append(message)
        return dict(message)

    def parse_incoming(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.parser.parse_incoming(payload)

    async def validate_webhook(self, request: Any) -> str | None:
        if getattr(request, "method", "").upper() == "GET":
            return str(getattr(request, "query_params", {}).get("hub.challenge", "sim-challenge"))
        return None


@dataclass
class FakeLLMService:
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    planner_calls: list[dict[str, Any]] = field(default_factory=list)

    def call_llm(self, messages: List[Dict[str, str]], *, json_mode: bool = False, temperature: float = 0.2, tier: str = "balanced") -> str:
        system = str((messages[0] or {}).get("content") if messages else "")
        user = str((messages[-1] or {}).get("content") if messages else "")
        self.llm_calls.append({"system": system[:180], "tier": tier, "json_mode": json_mode, "user_preview": user[:220]})

        if "dispute-prevention analyst" in system:
            payload = _safe_load(user)
            return json.dumps(self._dispute_prevention_response(payload))
        if "progression risk engine" in system:
            payload = _safe_load(user)
            return json.dumps(self._progression_risk_response(payload))
        if "commercial matching engine" in system:
            payload = _safe_load(user)
            return json.dumps(self._offer_selection_response(payload))
        if "commercial negotiation parser" in system:
            payload = _safe_load(user)
            return json.dumps(self._negotiation_parse_response(payload))
        if "generate outbound WhatsApp automation messages" in system:
            payload = _safe_load(user)
            return self._automation_message(payload)
        if "Write a WhatsApp-ready message" in system:
            payload = _safe_load(user)
            return self._contextual_message(payload)
        if "multimodal service-deal intake analyst" in system:
            payload = _safe_load(user)
            return json.dumps(self._multimodal_requirements_response(payload))
        if "Analyze the client image for a service-business deal intake" in system:
            payload = _safe_load(user)
            return json.dumps(self._image_analysis_response(payload))
        if "live WhatsApp sales representative" in system:
            payload = _safe_load(user)
            return self._agent_reply(payload)
        if json_mode:
            return json.dumps({"message": "Please tell me a bit more so I can help properly."})
        return "Please tell me a bit more so I can help properly."

    def call_agent_llm(self, messages: List[Dict[str, str]], *, tier: str = "balanced", second_pass: bool = False) -> Dict[str, Any]:
        payload = _safe_load(str((messages[-1] or {}).get("content") if messages else ""))
        self.planner_calls.append({"tier": tier, "second_pass": second_pass, "user_preview": str(payload.get("latest_user_message") or "")[:180]})
        analysis = dict(payload.get("analysis") or {})
        permissions = dict(payload.get("deal_permissions") or {})
        latest = str(payload.get("latest_user_message") or "")
        latest_lower = latest.lower()
        snapshot = dict(analysis.get("deal_snapshot") or {})
        agreement_id = str(snapshot.get("agreement_id") or _nested_value(payload, "memory.state.agreement_context.agreement_id") or "").strip()
        current_terms = dict(_nested_value(payload, "memory.state.agreement_context.terms") or _nested_value(payload, "memory.state.sales_session.active_offer.terms") or {})
        extracted_terms = dict(analysis.get("extracted_terms") or {})
        structured_changes = dict(analysis.get("structured_changes") or {})
        action = "respond"
        arguments: Dict[str, Any] = {}
        message = ""
        wants_provider_review = any(
            phrase in latest_lower
            for phrase in {
                "send to the service provider",
                "send to service provider",
                "provider approval",
                "service provider approval",
                "send it to the provider",
                "get provider approval",
                "review with the provider",
                "contractor approval",
            }
        )
        merged_terms = _merge_terms(current_terms, extracted_terms, structured_changes)
        has_term_updates = bool(_meaningful_terms(extracted_terms) or _meaningful_terms(structured_changes))

        if analysis.get("asks_question") and not analysis.get("transactional_intent"):
            action = "respond"
            message = self._question_reply(latest, payload)
        elif agreement_id and has_term_updates and permissions.get("record_negotiation") and not analysis.get("provider_message") and not analysis.get("counter_offer"):
            action = "update_agreement_terms"
            arguments = {"agreement_id": agreement_id, "terms": merged_terms, "raw_message": latest}
        elif agreement_id and wants_provider_review and permissions.get("send_for_provider_approval"):
            action = "send_to_contractor_for_approval"
            arguments = {"agreement_id": agreement_id, "raw_message": latest}
        elif analysis.get("provider_message") and analysis.get("counter_offer"):
            action = "record_negotiation_event"
            arguments = {"message": latest, "structured_changes": structured_changes, "sender": "service_provider"}
        elif analysis.get("counter_offer") and permissions.get("record_negotiation"):
            action = "record_negotiation_event"
            arguments = {"message": latest, "structured_changes": structured_changes, "sender": "client"}
        elif analysis.get("probable_yes") and permissions.get("confirm_agreement"):
            action = "confirm_agreement"
            arguments = {"agreement_id": agreement_id, "confirmation_text": "YES", "raw_message": latest}
        elif analysis.get("wants_signature") and permissions.get("confirm_agreement"):
            action = "confirm_agreement"
            arguments = {"agreement_id": agreement_id, "confirmation_text": "YES", "raw_message": latest}
        elif analysis.get("probable_yes") and permissions.get("finalize_contract"):
            action = "finalize_contract"
            arguments = {"agreement_id": agreement_id, "otp_verified": True, "raw_message": latest}
        elif not snapshot.get("has_active_deal") and (analysis.get("asks_pricing") or analysis.get("service_signal") or extracted_terms.get("scope_of_work")):
            action = "create_agreement_draft"
            arguments = {"client_phone": str(_nested_value(payload, "user.phone") or ""), "terms": extracted_terms, "raw_message": latest, "created_by": "agent"}
        elif permissions.get("send_for_provider_approval") and (analysis.get("asks_pricing") or analysis.get("buying_signal")):
            action = "send_to_contractor_for_approval"
            arguments = {"agreement_id": agreement_id, "raw_message": latest}
        else:
            action = "respond"
            message = self._agent_reply(payload)

        return {
            "thought": "simulated_planner",
            "action": action,
            "arguments": arguments,
            "message": message,
            "confidence": 0.78 if action != "respond" else 0.66,
            "uncertainty": 0.22 if action != "respond" else 0.34,
            "plan_steps": [],
            "goal": {"goal_type": "deal_progression", "goal_text": "Move the deal safely toward conversion.", "status": "active"},
            "provider": "sim-llm",
            "model": "sim-planner",
        }

    def _dispute_prevention_response(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        terms = dict(payload.get("terms") or {})
        pending: list[str] = []
        ambiguity: list[str] = []
        assumptions: list[str] = []
        questions: list[str] = []
        if len(str(terms.get("scope_of_work") or "").split()) < 4:
            ambiguity.append("Scope is still too short to avoid disagreement.")
            questions.append("What exact work is included and excluded?")
        if not terms.get("timeline") or str(terms.get("timeline")).lower() in {"soon", "asap", "to be confirmed"}:
            ambiguity.append("Timeline is vague.")
            questions.append("What completion window should the contract state?")
        if not float(terms.get("price") or 0.0):
            pending.append("Price is not fixed yet.")
            questions.append("What final price should govern the contract?")
        if not list(terms.get("payment_terms") or []):
            assumptions.append("Payment timing is still implicit.")
        if not list(terms.get("exclusions") or []):
            assumptions.append("Exclusions are not explicit yet.")
        if not list(terms.get("client_responsibilities") or []):
            assumptions.append("Client responsibilities are not explicit yet.")
        readiness = not (pending or ambiguity or assumptions)
        score = 0.92 if readiness else max(0.45, 0.8 - 0.08 * (len(pending) + len(ambiguity) + len(assumptions)))
        return {
            "ready": readiness,
            "score": round(score, 3),
            "summary": "Simulated dispute-prevention review completed.",
            "headline": "Clarify the commercial meaning before signature.",
            "explanation": "This simulated review highlights unresolved ambiguity and assumptions that could create disputes later.",
            "key_points": [
                f"Scope: {str(terms.get('scope_of_work') or 'Needs clarification').strip()}",
                f"Price: Rs {float(terms.get('price') or 0.0):.2f}",
                f"Timeline: {str(terms.get('timeline') or 'Needs clarification').strip()}",
            ],
            "explained_items": ["The latest approved version should be treated as binding."],
            "pending_items": pending + ambiguity + assumptions,
            "risk_flags": ambiguity + assumptions,
            "next_questions": questions,
            "ambiguity_flags": ambiguity,
            "ambiguity_questions": questions[:2],
            "assumption_flags": assumptions,
            "assumption_questions": questions[2:],
            "clarified_obligations": {
                "service_provider": list(terms.get("provider_responsibilities") or []) or ["Deliver only the explicit scope."],
                "client": list(terms.get("client_responsibilities") or []) or ["Provide approvals and access required by the final terms."],
                "shared_dependencies": list(terms.get("assumptions") or []) or ["Dependencies affecting price or timeline should be explicit."],
                "exclusions": list(terms.get("exclusions") or []) or ["Anything not stated should be treated as excluded until approved."],
            },
            "consent_checklist": [
                "Provider approved the latest terms.",
                "Client had a chance to review assumptions and exclusions.",
                "The latest version captures all agreed changes.",
            ],
            "policy_signals": [],
            "followup_policy": {
                "followup_allowed": True,
                "validity_window": str(terms.get("validity_window") or ""),
                "guidance": "Follow up clearly and reconfirm any time-sensitive term before signature.",
                "nudge_style": "consultative and specific",
            },
        }

    def _progression_risk_response(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        readiness = dict(payload.get("readiness") or {})
        ambiguity = dict(payload.get("ambiguity") or {})
        assumptions = dict(payload.get("assumptions") or {})
        blockers = list(readiness.get("pending_items") or []) + list(ambiguity.get("flags") or []) + list(assumptions.get("flags") or [])
        if blockers:
            return {
                "mode": "ask",
                "score": 0.81,
                "rationale": "There are still unresolved blockers before safe progression.",
                "top_questions": list(readiness.get("next_questions") or [])[:2],
                "evidence_gaps": blockers[:3],
                "caution_flags": ["Do not move forward until blockers are explicit in writing."],
            }
        return {
            "mode": "move_forward",
            "score": 0.24,
            "rationale": "The deal appears clear enough to continue.",
            "top_questions": [],
            "evidence_gaps": [],
            "caution_flags": [],
        }

    def _offer_selection_response(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        lead = dict(payload.get("lead") or {})
        offers = list(payload.get("offers") or [])
        user_message = str(lead.get("user_message") or "").lower()
        best = ""
        best_score = -1
        for offer in offers:
            text = " ".join(str(offer.get(key) or "").lower() for key in ("title", "summary", "scope_of_work"))
            score = sum(1 for token in text.split() if token in user_message)
            if score > best_score:
                best_score = score
                best = str(offer.get("offer_id") or "")
        if not best and offers:
            best = str((offers[0] or {}).get("offer_id") or "")
        return {"offer_id": best, "reason": "Best semantic overlap in the simulated offer matcher.", "confidence": 0.84}

    def _negotiation_parse_response(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        message = str(payload.get("message") or "")
        lowered = message.lower()
        decision = "clarify"
        if any(token in lowered for token in {"approved", "approve", "go ahead", "looks good"}):
            decision = "approve"
        elif any(token in lowered for token in {"can't", "cannot", "not possible", "reject"}):
            decision = "reject"
        elif any(token in lowered for token in {"rs", "₹", "price", "days", "week", "counter", "instead", "advance"}):
            decision = "counter"
        return {
            "decision": decision,
            "price": _extract_amount(message),
            "timeline": _extract_timeline(message),
            "scope_of_work": "",
            "conditions": [message.strip()] if any(token in lowered for token in {"advance", "payment", "materials", "warranty"}) else [],
            "notes": message.strip(),
            "confidence": 0.79,
        }

    def _automation_message(self, payload: Dict[str, Any]) -> str:
        trigger = str(payload.get("trigger") or "followup").replace("_", " ")
        agreement_id = str(payload.get("agreement_id") or "").strip()
        if agreement_id:
            return f"Quick follow-up on {agreement_id}: I can help you move this forward when you're ready."
        return f"Quick follow-up: I can help you move this {trigger} forward when you're ready."

    def _contextual_message(self, payload: Dict[str, Any]) -> str:
        body = dict(payload.get("payload") or {})
        purpose = str(payload.get("purpose") or "")
        if purpose == "signing":
            return f"You're all set to review and sign here: {body.get('contract_link', '')}".strip()
        if purpose == "provider_negotiation":
            return f"Client update for {body.get('agreement_id', '')}: {body.get('message', '')}".strip()
        if purpose == "client_counter_offer":
            terms = dict(body.get("terms") or {})
            return (
                f"Updated offer for {body.get('agreement_id', '')}: "
                f"Rs {float(terms.get('price') or 0.0):.2f}, "
                f"{terms.get('timeline', '')}. "
                "Reply YES to proceed or tell me what should change."
            ).strip()
        return "Simulated contextual message."

    def _multimodal_requirements_response(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_text = str(payload.get("raw_text") or "").strip()
        assets = list(payload.get("assets") or [])
        combined_parts = [raw_text] if raw_text else []
        requirements: Dict[str, Any] = {}
        risk_signals: list[str] = []
        cautions: list[str] = []
        claims: list[str] = []
        for asset in assets:
            kind = str(asset.get("kind") or "").strip()
            caption = str(asset.get("caption") or asset.get("summary") or asset.get("label") or "").strip()
            transcript = str(asset.get("transcript") or "").strip()
            if caption:
                combined_parts.append(caption)
                claims.append(caption)
            if transcript:
                combined_parts.append(transcript)
                claims.append(transcript)
            merged = " ".join(part for part in (caption, transcript) if part).lower()
            if any(token in merged for token in {"damp", "leak", "crack", "damage", "mould"}):
                risk_signals.append("The client media indicates a possible site-condition risk.")
            if kind in {"image", "video"}:
                cautions.append("Media helps with context, but scope and exclusions should still be confirmed in writing.")
            if kind == "document":
                cautions.append("Document details should be checked before treating them as final commercial scope.")
        combined = " ".join(part for part in combined_parts if part).strip()
        lowered = combined.lower()
        if "advance" in lowered:
            requirements["payment_signal"] = "advance mentioned"
        if any(token in lowered for token in {"3 day", "4 day", "same day", "urgent"}):
            requirements["timeline_signal"] = combined
        return {
            "summary": combined or "Client shared mixed WhatsApp inputs.",
            "normalized_text": combined or "Client shared mixed WhatsApp inputs.",
            "requirements": requirements,
            "risk_signals": _dedupe_strings(risk_signals)[:6],
            "service_provider_cautions": _dedupe_strings(cautions)[:6],
            "evidence_claims": _dedupe_strings(claims)[:8],
        }

    def _image_analysis_response(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        prompt_text = json.dumps(payload, ensure_ascii=False)
        lowered = prompt_text.lower()
        summary = "Client shared an image related to the work site."
        if "damp" in lowered or "leak" in lowered:
            summary = "The image appears related to dampness or leakage at the site."
        elif "paint" in lowered:
            summary = "The image appears related to wall painting scope or wall condition."
        return {
            "summary": summary,
            "requirements": {},
            "risk_signals": ["Image assumptions should be confirmed in writing before pricing."],
            "evidence_claims": [summary],
        }

    def _agent_reply(self, payload: Dict[str, Any]) -> str:
        analysis = dict(payload.get("analysis") or {})
        session = dict(payload.get("sales_session") or {})
        offer = dict(session.get("active_offer") or {})
        terms = dict(analysis.get("extracted_terms") or offer.get("terms") or {})
        latest = str(payload.get("latest_user_message") or "")
        style = str(payload.get("requested_style") or "english")
        if analysis.get("asks_question"):
            if terms.get("warranty"):
                return _style_text(
                    style,
                    f"The warranty on this is {terms.get('warranty')}. If you want, I can also walk you through the rest of the offer.",
                    f"Ithinte warranty {terms.get('warranty')} aanu. Vere termsum njan clear aayi explain cheyyam.",
                    f"ഇതിനുള്ള വാർണ്ടി {terms.get('warranty')} ആണ്. വേണമെങ്കിൽ ബാക്കി terms ഉം ഞാൻ വ്യക്തമായി പറയാം.",
                )
            return _style_text(
                style,
                "Here is the clear version: I will keep the terms explicit so nothing gets misunderstood before you commit.",
                "Clear aayi parayam: commit cheyyunnathinu munpu ella termsum explicit aayi veikkam.",
                "വ്യക്തമായി പറയാം: നിങ്ങൾ commit ചെയ്യുന്നതിന് മുമ്പ് എല്ലാ terms ഉം explicit ആയി വെക്കും.",
            )
        if offer.get("provider_approved") and offer.get("presented_to_client") and terms.get("price"):
            return _style_text(
                style,
                f"The current approved offer is Rs {float(terms.get('price') or 0.0):.2f} with a timeline of {terms.get('timeline')}. If this works, I can move you to contract review.",
                f"Ippo approved offer Rs {float(terms.get('price') or 0.0):.2f} aanu, timeline {terms.get('timeline')}. Ith ok aanenkil contract reviewilekku kondupokam.",
                f"ഇപ്പോൾ approved offer Rs {float(terms.get('price') or 0.0):.2f} ആണ്, timeline {terms.get('timeline')}. ഇത് ഒക്കെയെങ്കിൽ contract review ലേക്ക് കൊണ്ടുപോകാം.",
            )
        if terms.get("price"):
            return _style_text(
                style,
                f"I can prepare this around Rs {float(terms.get('price') or 0.0):.2f} with a timeline of {terms.get('timeline')}. I'll confirm the final terms before you commit.",
                f"Ith Rs {float(terms.get('price') or 0.0):.2f} rangeil, {terms.get('timeline')} timelineil prepare cheyyam. Commit cheyyunnathinu munpu final terms njan confirm cheyyam.",
                f"ഇത് Rs {float(terms.get('price') or 0.0):.2f} നിരക്കിൽ, {terms.get('timeline')} timeline ൽ തയ്യാറാക്കാം. നിങ്ങൾ commit ചെയ്യുന്നതിന് മുമ്പ് final terms ഞാൻ confirm ചെയ്യും.",
            )
        if latest:
            return _style_text(
                style,
                f"I've got the context on \"{latest[:80]}\". I'll keep the deal moving and make the terms explicit before anything closes.",
                f"\"{latest[:80]}\" enna context kitti. Deal move cheythu terms clear aayi close cheyyam.",
                f"\"{latest[:80]}\" എന്ന context കിട്ടി. Deal മുന്നോട്ട് കൊണ്ടുപോയി close ചെയ്യുന്നതിന് മുമ്പ് terms വ്യക്തമായി വെക്കാം.",
            )
        return _style_text(
            style,
            "I can take this forward and keep the terms clear before anything gets finalized.",
            "Ithu njan forward cheythu final aakunnathinu munpu terms clear aayi veikkam.",
            "ഇത് ഞാൻ മുന്നോട്ട് കൊണ്ടുപോയി finalize ചെയ്യുന്നതിന് മുമ്പ് terms വ്യക്തമായി വെക്കാം.",
        )

    def _question_reply(self, latest: str, payload: Dict[str, Any]) -> str:
        terms = dict((payload.get("analysis") or {}).get("extracted_terms") or {})
        style = str(payload.get("requested_style") or "english")
        if "warranty" in latest.lower() and terms.get("warranty"):
            return _style_text(
                style,
                f"The warranty is {terms.get('warranty')}.",
                f"Warranty {terms.get('warranty')} aanu.",
                f"വാർണ്ടി {terms.get('warranty')} ആണ്.",
            )
        return _style_text(
            style,
            "I'll answer that clearly and then keep the deal moving without leaving any ambiguity.",
            "Ath clear aayi answer cheythittu ambiguity illathe deal move cheyyam.",
            "അതിന് വ്യക്തമായ മറുപടി നൽകി ambiguity ഇല്ലാതെ deal മുന്നോട്ട് കൊണ്ടുപോകാം.",
        )


def _meaningful_terms(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        key: value
        for key, value in dict(payload or {}).items()
        if key not in {"decision", "confidence", "notes"} and value not in ("", None, [], {})
    }


def _merge_terms(*term_sets: Dict[str, Any]) -> Dict[str, Any]:
    merged: Dict[str, Any] = {}
    for term_set in term_sets:
        for key, value in dict(term_set or {}).items():
            if value in ("", None, [], {}):
                continue
            merged[key] = value
    return merged


def _nested_value(payload: Dict[str, Any], dotted_key: str) -> Any:
    current: Any = payload
    for part in str(dotted_key).split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _extract_amount(text: str) -> float | None:
    tokens = str(text).replace(",", "").split()
    for index, token in enumerate(tokens):
        lowered = token.lower().strip(".:")
        if lowered in {"rs", "₹", "inr"} and index + 1 < len(tokens):
            raw = tokens[index + 1].strip(".:")
            if raw.replace(".", "", 1).isdigit():
                return float(raw)
    for index, token in enumerate(tokens):
        raw = token.lower().replace("rs", "").replace("₹", "").strip(".:")
        if raw.replace(".", "", 1).isdigit():
            previous = tokens[index - 1].lower().strip(".:") if index > 0 else ""
            following = tokens[index + 1].lower().strip(".:") if index + 1 < len(tokens) else ""
            if previous in {"price", "budget", "quote", "cost", "charges", "rate"} or following in {"price", "budget", "quote", "cost", "charges", "rate"}:
                try:
                    return float(raw)
                except ValueError:
                    continue
    return None


def _extract_timeline(text: str) -> str:
    tokens = str(text).lower().split()
    for index, token in enumerate(tokens[:-1]):
        raw = token.strip(".:")
        if raw.isdigit() and tokens[index + 1].startswith(("day", "week", "month", "divasam", "azhcha", "masam")):
            return f"{raw} {tokens[index + 1].strip('.:')}"
    return ""
