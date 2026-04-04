from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping, Sequence


_TEXT_REPLACEMENTS = {
    "Ã¢â€šÂ¹": "₹",
    "â‚¹": "₹",
    "â€™": "'",
    "â€œ": '"',
    "â€": '"',
    "â€“": "-",
    "â€”": "-",
    "Â ": " ",
}

_MONEY_RE = re.compile(r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lakhs)?", re.IGNORECASE)
_TIMELINE_RE = re.compile(r"(\d+\s*(?:to|-)?\s*\d*\s*(?:days|day|weeks|week|months|month))", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_MONEY_STRICT_RE = re.compile(r"(?:â‚¹|rs\.?|inr)\s*(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lakhs)?", re.IGNORECASE)
_MONEY_CONTEXT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lakhs)?\s*(?:budget|price|cost|charges|rate|quote|quotation|estimate)", re.IGNORECASE)
_TIMELINE_EXTENDED_RE = re.compile(r"(\d+\s*(?:to|-)?\s*\d*\s*(?:days|day|weeks|week|months|month|divasam|azhcha|masam))", re.IGNORECASE)

QUESTION_WORDS = {"what", "how", "why", "when", "which", "can you", "do you", "tell me", "explain"}
SERVICE_WORDS = {
    "service",
    "project",
    "job",
    "repair",
    "install",
    "installation",
    "clean",
    "cleaning",
    "paint",
    "painting",
    "renovation",
    "maintenance",
    "design",
    "waterproof",
    "fix",
}
SCOPE_HINT_WORDS = SERVICE_WORDS | {
    "wall",
    "walls",
    "room",
    "rooms",
    "kitchen",
    "sink",
    "leak",
    "pipe",
    "joint",
    "plumbing",
    "terrace",
    "waterproofing",
    "coating",
    "crack",
    "filling",
    "grill",
    "apartment",
    "bathroom",
    "floor",
    "ceiling",
    "damp",
    "treatment",
    "replace",
    "replacement",
    "labour",
}
WEAK_SCOPE_PHRASES = {
    "included",
    "include",
    "excluded",
    "exclude",
    "approved",
    "approve",
    "yes",
    "ok",
    "okay",
    "works",
    "looks good",
    "go ahead",
    "contract",
    "send contract",
    "send the contract",
    "contract ayakku",
    "please send the contract",
    "location shared",
    "reaction received",
    "contact shared",
    "contacts shared",
    "client shared a location pin",
    "client shared contact details",
    "client reacted to a previous message",
    "old service note",
    "previous estimate note",
    "estimate note",
    "service history note",
    "site scope note",
    "scope note",
}
PRICING_WORDS = {"price", "pricing", "quote", "quotation", "cost", "charges", "rate", "package", "estimate", "budget"}
CHANGE_WORDS = {"change", "revise", "adjust", "counter", "discount", "lower", "higher", "instead", "include", "exclude", "remove", "add"}
FOLLOWUP_WORDS = {"later", "tomorrow", "next week", "not now", "get back", "think about", "check with", "circle back"}
OBJECTION_WORDS = {"expensive", "too much", "high", "not sure", "concern", "worry", "unclear", "confused"}
CLARITY_WORDS = {
    "included",
    "include",
    "exclude",
    "exclusion",
    "responsible",
    "responsibility",
    "payment",
    "deposit",
    "advance",
    "warranty",
    "guarantee",
    "support",
    "materials",
    "access",
    "approval",
    "validity",
    "cancel",
    "reschedule",
    "deliverable",
    "handover",
}
BUYING_WORDS = {"book", "start", "proceed", "go ahead", "let's do it", "lets do it", "works for me", "sounds good"}
SIGNING_WORDS = {"sign", "signed", "signature", "otp", "contract link", "agreement link", "terms link", "send contract", "send the contract", "contract ayakku", "ayakku"}
APPROVAL_WORDS = {"approved", "approve", "go ahead", "looks good", "works", "yes"}
REJECTION_WORDS = {"not interested", "leave it", "forget it", "drop it", "no thanks", "cancel", "stop", "never mind"}

LOW_SIGNAL_MEDIA_KINDS = {"reaction", "location", "contact", "contacts"}
LOW_SIGNAL_MEDIA_PHRASES = {
    "reaction received",
    "thumbs up",
    "liked a message",
    "location shared",
    "live location shared",
    "contact shared",
    "contact card shared",
    "shared a contact",
}

LIST_FIELDS = {
    "materials",
    "conditions",
    "deliverables",
    "exclusions",
    "client_responsibilities",
    "provider_responsibilities",
    "assumptions",
    "payment_terms",
    "cancellation_terms",
}
TEXT_FIELDS = {"scope_of_work", "timeline", "warranty", "availability_window", "validity_window"}
NUMERIC_FIELDS = {"price"}


def normalize_text_artifacts(value: Any) -> str:
    text = str(value or "")
    for source, target in _TEXT_REPLACEMENTS.items():
        text = text.replace(source, target)
    return re.sub(r"\s+", " ", text).strip()


def is_low_signal_media_kind(kind: Any) -> bool:
    return normalize_text_artifacts(kind).lower() in LOW_SIGNAL_MEDIA_KINDS


def is_low_signal_media_summary(text: Any, *, kind: Any = "") -> bool:
    if is_low_signal_media_kind(kind):
        return True
    normalized = normalize_text_artifacts(text).lower()
    if not normalized:
        return True
    if normalized in LOW_SIGNAL_MEDIA_PHRASES:
        return True
    return any(normalized.startswith(prefix) for prefix in LOW_SIGNAL_MEDIA_PHRASES)


def sanitize_prompt_fragment(value: Any, *, max_length: int = 320) -> str:
    text = normalize_text_artifacts(value)
    if not text:
        return ""
    parts = [chunk.strip(" -•") for chunk in re.split(r"(?:\r?\n+|(?<=[.!?])\s+)", text) if chunk.strip(" -•")]
    unique_parts: List[str] = []
    seen: set[str] = set()
    for part in parts:
        normalized = re.sub(r"\W+", " ", part.lower()).strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        unique_parts.append(part)
    compact = " ".join(unique_parts) if unique_parts else text
    words = compact.split()
    if len(words) >= 12:
        midpoint = len(words) // 2
        first_half = " ".join(words[:midpoint]).lower().strip()
        second_half = " ".join(words[midpoint: midpoint * 2]).lower().strip()
        if first_half and first_half == second_half:
            compact = " ".join(words[:midpoint])
    return compact[:max_length].strip()


def sanitize_prompt_list(values: Sequence[Any], *, limit: int = 6, max_item_length: int = 240) -> List[str]:
    cleaned: List[str] = []
    seen: set[str] = set()
    for value in values:
        fragment = sanitize_prompt_fragment(value, max_length=max_item_length)
        if not fragment:
            continue
        normalized = re.sub(r"\W+", " ", fragment.lower()).strip()
        if normalized in seen:
            continue
        seen.add(normalized)
        cleaned.append(fragment)
        if len(cleaned) >= limit:
            break
    return cleaned


def content_tokens(text: str, *, stop_words: Iterable[str] | None = None) -> set[str]:
    ignored = {str(token).lower() for token in (stop_words or set())}
    return {
        token
        for token in _TOKEN_RE.findall(normalize_text_artifacts(text).lower())
        if len(token) > 2 and token not in ignored
    }


def extract_money_amount(text: str) -> float | None:
    normalized = normalize_text_artifacts(text)
    match = _MONEY_STRICT_RE.search(normalized)
    if not match:
        match = _MONEY_CONTEXT_RE.search(normalized)
    if not match:
        match = _MONEY_RE.search(normalized)
    if not match:
        return None
    amount = float(match.group(1).replace(",", ""))
    suffix = str(match.group(2) or "").lower()
    if suffix == "k":
        amount *= 1000.0
    elif suffix in {"lakh", "lakhs"}:
        amount *= 100000.0
    return amount


def extract_budget_signal(text: str) -> float | None:
    return extract_money_amount(text)


def extract_timeline_phrase(text: str) -> str:
    lowered = normalize_text_artifacts(text).lower()
    match = _TIMELINE_EXTENDED_RE.search(lowered) or _TIMELINE_RE.search(lowered)
    if match:
        return match.group(1).strip()
    for token in ("same day", "next day", "next week", "asap", "urgent", "innu thanne"):
        if token in lowered:
            return token
    return ""


def extract_scope_signal(text: str) -> str:
    raw = normalize_text_artifacts(text)
    if not raw:
        return ""
    candidates: List[str] = []
    for chunk in re.split(r"[.!?\n]+", raw):
        candidate = chunk.strip(" .,:;-")
        if not candidate:
            continue
        candidates.append(candidate)
        lowered = candidate.lower()
        for marker in ("need ", "want ", "scope ", "repair ", "install ", "replace ", "paint ", "clean ", "fix ", "waterproof "):
            index = lowered.find(marker)
            if index >= 0:
                sliced = candidate[index:].strip(" .,:;-")
                if sliced and sliced != candidate:
                    candidates.append(sliced)
    valid = [candidate for candidate in candidates if not is_weak_scope_signal(candidate)]
    if valid:
        return max(valid, key=_scope_signal_score)[:220].strip(" .,:;-")
    fallback = raw[:220].strip(" .,:;-")
    return fallback if fallback and not is_weak_scope_signal(fallback) else ""


def is_weak_scope_signal(text: Any) -> bool:
    normalized = normalize_text_artifacts(text).lower().strip(" .,:;-")
    if not normalized:
        return True
    tokens = _TOKEN_RE.findall(normalized)
    if not tokens:
        return True
    if normalized in WEAK_SCOPE_PHRASES:
        return True
    if re.fullmatch(r"(yes|ok|okay|approved?|agree|works?|contract|send( the)? contract|contract ayakku)", normalized):
        return True
    if normalized.startswith(("approved", "approve", "yes", "ok", "okay", "please send", "send the contract", "contract ayakku")):
        return True
    if len(tokens) <= 2:
        return True
    if len(tokens) <= 5 and any(token in {"include", "included", "exclude", "excluded", "approve", "approved"} for token in tokens):
        return True
    if all(token in CLARITY_WORDS | APPROVAL_WORDS | {"contract", "send", "please", "ayakku", "ok", "okay", "yes"} for token in tokens):
        return True
    if len(tokens) < 4:
        return True
    return False


def detect_message_features(message: str) -> Dict[str, Any]:
    normalized = normalize_text_artifacts(message)
    lowered = normalized.lower()
    scope_hint = extract_scope_signal(normalized)
    question_signal = "?" in normalized or any(token in lowered for token in QUESTION_WORDS)
    pricing_signal = any(token in lowered for token in PRICING_WORDS)
    change_signal = any(token in lowered for token in CHANGE_WORDS)
    delay_signal = any(token in lowered for token in FOLLOWUP_WORDS)
    objection_signal = any(token in lowered for token in OBJECTION_WORDS)
    clarification_signal = any(token in lowered for token in CLARITY_WORDS)
    service_signal = any(token in lowered for token in SERVICE_WORDS | {"need", "want", "quote", "pricing", "project", "job", "service"}) or bool(scope_hint and any(marker in lowered for marker in {"need", "want", "for", "include", "repair", "install", "clean", "paint"}))
    buying_signal = any(token in lowered for token in BUYING_WORDS)
    signature_signal = any(token in lowered for token in SIGNING_WORDS)
    provider_approval_signal = any(token in lowered for token in APPROVAL_WORDS)
    hard_reject = any(token in lowered for token in REJECTION_WORDS)
    amount = extract_money_amount(normalized)
    timeline = extract_timeline_phrase(normalized)
    yes_signal = _looks_like_yes(lowered) or any(token in lowered for token in {"go ahead", "works for me", "let's do it", "lets do it", "book it", "book this", "proceed"})
    mixed_intent = sum(
        int(flag)
        for flag in (
            pricing_signal,
            change_signal,
            delay_signal,
            question_signal,
            signature_signal,
            objection_signal,
            clarification_signal,
        )
    ) >= 3
    return {
        "normalized_text": normalized,
        "question_signal": question_signal,
        "pricing_signal": pricing_signal,
        "change_signal": change_signal,
        "delay_signal": delay_signal,
        "objection_signal": objection_signal,
        "clarification_signal": clarification_signal,
        "service_signal": service_signal,
        "buying_signal": buying_signal,
        "signature_signal": signature_signal,
        "provider_approval_signal": provider_approval_signal,
        "hard_reject": hard_reject,
        "amount": amount,
        "timeline": timeline,
        "scope_hint": scope_hint,
        "yes_signal": yes_signal,
        "mixed_intent": mixed_intent,
        "token_count": len(_TOKEN_RE.findall(lowered)),
    }


def extract_clause_fragment(text: str, keywords: Iterable[str]) -> str:
    normalized = normalize_text_artifacts(text)
    if not normalized:
        return ""
    lowered_keywords = [str(item).lower() for item in keywords]
    for chunk in re.split(r"[.!?\n]+", normalized):
        candidate = chunk.strip()
        lowered = candidate.lower()
        if candidate and any(keyword in lowered for keyword in lowered_keywords):
            return candidate[:200]
    return ""


def extract_contract_terms(message: str, *, existing: Mapping[str, Any] | None = None) -> Dict[str, Any]:
    current = dict(existing or {})
    text = normalize_text_artifacts(message)
    lowered = text.lower()
    if current and _is_non_commercial_update_message(text):
        preserved = dict(current)
        preserved.setdefault("scope_of_work", str(current.get("scope_of_work") or "").strip() or "Service details to confirm")
        preserved.setdefault("price", float(current.get("price") or 0.0))
        preserved.setdefault("timeline", str(current.get("timeline") or "To be confirmed"))
        for key in LIST_FIELDS:
            preserved[key] = _normalized_list(preserved.get(key))
        return preserved
    current_scope = str(current.get("scope_of_work") or "").strip()
    extracted_scope = extract_scope_signal(text)
    scope = extracted_scope or current_scope or text.strip()
    if is_weak_scope_signal(scope):
        scope = current_scope or ""
    price = extract_money_amount(text)
    timeline = extract_timeline_phrase(text)

    materials = _normalized_list(current.get("materials"))
    conditions = _normalized_list(current.get("conditions"))
    deliverables = _normalized_list(current.get("deliverables"))
    exclusions = _normalized_list(current.get("exclusions"))
    client_responsibilities = _normalized_list(current.get("client_responsibilities"))
    provider_responsibilities = _normalized_list(current.get("provider_responsibilities"))
    assumptions = _normalized_list(current.get("assumptions"))
    payment_terms = _normalized_list(current.get("payment_terms"))
    cancellation_terms = _normalized_list(current.get("cancellation_terms"))

    generic_note = _conditionish_note(text)
    payment_note = extract_clause_fragment(text, {"deposit", "advance", "payment", "milestone", "due", "balance", "completion", "pay on completion", "on arrival"})
    exclusion_note = extract_clause_fragment(text, {"exclude", "excluded", "not include", "not included", "outside scope", "extra", "without", "venda"})
    client_note = extract_clause_fragment(text, {"client provides", "customer provides", "site access", "approval", "site ready", "access", "clear movable", "clear the area", "provide terrace"})
    provider_note = extract_clause_fragment(text, {"we will", "our team", "labour included", "provider will", "we provide", "repair visit", "coating", "treatment"})
    deliverable_note = extract_clause_fragment(text, {"deliver", "completion", "finish", "handover", "coat", "visit"})
    assumption_note = extract_clause_fragment(text, {"assume", "subject to", "depends on", "if site", "if wall", "if access"})
    warranty_note = extract_clause_fragment(text, {"warranty", "guarantee", "support", "revisit"})
    material_note = extract_clause_fragment(text, {"material", "materials", "paint", "parts", "tools"})
    availability_note = extract_clause_fragment(text, {"between", "morning", "evening", "working hours", "9am", "10am", "11am"})
    validity_note = extract_clause_fragment(text, {"valid", "validity", "quote valid", "offer valid"})
    cancellation_note = extract_clause_fragment(text, {"cancel", "cancellation", "reschedule", "booking"})

    if payment_note:
        payment_terms = append_unique(payment_terms, payment_note)
    if exclusion_note:
        exclusions = append_unique(exclusions, exclusion_note)
    if client_note:
        client_responsibilities = append_unique(client_responsibilities, client_note)
    if provider_note:
        provider_responsibilities = append_unique(provider_responsibilities, provider_note)
    if deliverable_note:
        deliverables = append_unique(deliverables, deliverable_note)
    if assumption_note:
        assumptions = append_unique(assumptions, assumption_note)
    if material_note:
        materials = append_unique(materials, material_note)
    if cancellation_note:
        cancellation_terms = append_unique(cancellation_terms, cancellation_note)
    if generic_note and any(token in lowered for token in {"included", "subject to", "revision", "visit", "availability"}):
        conditions = append_unique(conditions, generic_note)

    warranty = str(current.get("warranty") or "")
    if warranty_note:
        warranty = warranty or warranty_note

    availability_window = str(current.get("availability_window") or "")
    if availability_note and not availability_window:
        availability_window = availability_note

    validity_window = str(current.get("validity_window") or "")
    validity_match = re.search(r"(\d+\s*(?:day|days|week|weeks|month|months))\s*(?:valid|validity)", lowered)
    if validity_match and not validity_window:
        validity_window = validity_match.group(1)
    elif validity_note and not validity_window:
        validity_window = validity_note

    return {
        "scope_of_work": scope or "Service details to confirm",
        "price": float(price if price is not None else current.get("price") or 0.0),
        "timeline": timeline or str(current.get("timeline") or "To be confirmed"),
        "milestones": list(current.get("milestones") or []),
        "materials": materials,
        "conditions": conditions,
        "deliverables": deliverables,
        "exclusions": exclusions,
        "client_responsibilities": client_responsibilities,
        "provider_responsibilities": provider_responsibilities,
        "assumptions": assumptions,
        "payment_terms": payment_terms,
        "cancellation_terms": cancellation_terms,
        "warranty": warranty,
        "availability_window": availability_window,
        "validity_window": validity_window,
    }


def extract_change_request(message: str, *, existing: Mapping[str, Any] | None = None) -> Dict[str, Any]:
    current = dict(existing or {})
    extracted = extract_contract_terms(message, existing=current)
    changes: Dict[str, Any] = {"notes": normalize_text_artifacts(message)}
    for key in NUMERIC_FIELDS:
        value = extracted.get(key)
        if value not in (None, "") and value != current.get(key):
            changes[key] = value
    for key in TEXT_FIELDS:
        value = str(extracted.get(key) or "").strip()
        if value and value != str(current.get(key) or "").strip():
            if key == "scope_of_work" and (not _scope_change_likely(message) or is_weak_scope_signal(value)):
                continue
            changes[key] = value
    for key in LIST_FIELDS:
        value = _normalized_list(extracted.get(key))
        current_value = _normalized_list(current.get(key))
        if value and value != current_value:
            changes[key] = value
    if len(changes) == 1:
        note = _conditionish_note(message)
        if note:
            changes["conditions"] = [note]
    return changes


def merge_term_updates(current_terms: Mapping[str, Any], changes: Mapping[str, Any]) -> Dict[str, Any]:
    merged = dict(current_terms or {})
    merged.setdefault("milestones", list(current_terms.get("milestones") or []))
    for key in NUMERIC_FIELDS:
        if changes.get(key) not in (None, ""):
            merged[key] = float(changes.get(key) or 0.0)
    for key in TEXT_FIELDS:
        value = str(changes.get(key) or "").strip()
        if not value:
            continue
        if key == "scope_of_work" and is_weak_scope_signal(value):
            continue
        merged[key] = value
    for key in LIST_FIELDS:
        if key in changes and _normalized_list(changes.get(key)):
            merged[key] = _normalized_list(changes.get(key))
        elif key not in merged:
            merged[key] = []
    return merged


def summarize_term_changes(changes: Mapping[str, Any]) -> str:
    parts: List[str] = []
    if changes.get("scope_of_work"):
        parts.append(f"scope -> {changes['scope_of_work']}")
    if changes.get("price") not in (None, ""):
        parts.append(f"price -> Rs {float(changes['price']):.2f}")
    if changes.get("timeline"):
        parts.append(f"timeline -> {changes['timeline']}")
    if changes.get("payment_terms"):
        parts.append(f"payment -> {', '.join(_normalized_list(changes.get('payment_terms')))}")
    if changes.get("exclusions"):
        parts.append(f"exclusions -> {', '.join(_normalized_list(changes.get('exclusions')))}")
    if changes.get("client_responsibilities"):
        parts.append(f"client responsibilities -> {', '.join(_normalized_list(changes.get('client_responsibilities')))}")
    if changes.get("deliverables"):
        parts.append(f"deliverables -> {', '.join(_normalized_list(changes.get('deliverables')))}")
    if changes.get("conditions"):
        parts.append(f"conditions -> {', '.join(_normalized_list(changes.get('conditions')))}")
    if changes.get("warranty"):
        parts.append(f"warranty -> {str(changes.get('warranty') or '').strip()}")
    if changes.get("notes") and not parts:
        parts.append(str(changes.get("notes") or "").strip())
    return "; ".join(part for part in parts if part)


def append_unique(items: Sequence[str], value: str, *, limit: int = 8) -> List[str]:
    cleaned = _normalized_list(items)
    candidate = normalize_text_artifacts(value)
    if candidate and candidate not in cleaned:
        cleaned.append(candidate)
    return cleaned[:limit]


def _normalized_list(value: Any) -> List[str]:
    if isinstance(value, str):
        raw_items = [value]
    elif isinstance(value, Mapping):
        raw_items = []
    elif isinstance(value, Sequence):
        raw_items = list(value)
    else:
        raw_items = []
    cleaned: List[str] = []
    for item in raw_items:
        text = normalize_text_artifacts(item)
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned[:8]


def _looks_like_yes(lowered: str) -> bool:
    stripped = lowered.strip()
    if stripped in {"yes", "ok", "okay", "agree", "approved", "confirm", "confirmed", "signed", "done"}:
        return True
    return bool(re.match(r"^(yes|ok|okay|agree|approved|confirm|confirmed)\b", stripped))


def _conditionish_note(message: str) -> str:
    text = normalize_text_artifacts(message)
    if not text:
        return ""
    for splitter in (".", "?", "!", "\n"):
        if splitter in text:
            text = text.split(splitter)[0].strip()
            break
    return text[:200]


def _scope_change_likely(message: str) -> bool:
    lowered = normalize_text_artifacts(message).lower()
    return any(
        token in lowered
        for token in {
            "scope",
            "include",
            "included",
            "remove",
            "add",
            "instead",
            "also",
            "plus",
            "change to",
            "replace with",
            "not include",
        }
    )


def _scope_signal_score(candidate: str) -> int:
    lowered = normalize_text_artifacts(candidate).lower()
    tokens = _TOKEN_RE.findall(lowered)
    score = min(len(tokens), 12)
    score += sum(3 for token in tokens if token in SCOPE_HINT_WORDS)
    if any(token in {"include", "included", "exclude", "excluded", "approve", "approved"} for token in tokens):
        score -= 3
    if re.search(r"(?:â‚¹|rs\.?|inr)\s*\d", lowered):
        score -= 1
    if _TIMELINE_EXTENDED_RE.search(lowered):
        score -= 1
    return score


def _is_non_commercial_update_message(text: str) -> bool:
    normalized = normalize_text_artifacts(text).lower().strip(" .,:;-")
    if not normalized:
        return True
    if normalized in WEAK_SCOPE_PHRASES:
        return True
    if any(
        phrase in normalized
        for phrase in (
            "location shared",
            "reaction received",
            "contact shared",
            "contacts shared",
            "old service note",
            "previous estimate note",
            "service history note",
            "site scope note",
            "estimate note",
            "scope note",
        )
    ):
        return True
    tokens = _TOKEN_RE.findall(normalized)
    if not tokens:
        return True
    if len(tokens) <= 5 and all(token in {"old", "service", "note", "previous", "estimate", "site", "scope", "history", "shared", "location", "reaction", "contact", "contacts"} for token in tokens):
        return True
    return False


def is_non_commercial_update_message(text: str) -> bool:
    return _is_non_commercial_update_message(text)
