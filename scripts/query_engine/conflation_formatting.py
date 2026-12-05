"""Formatting and classification helpers for System-1 anti-conflation evaluation."""

import re
from typing import Any, Dict, List

from .conflation_signals import extract_dates

ANONYMOUS_ARCHETYPE_TOKENS = {
    "suitor", "weirdo", "stalker", "acquaintance", "stranger", "harasser",
    "guy", "dude", "person", "contact", "prospect", "lover",
    "adorator", "nieznajomy", "nieznajoma", "zalotnik",
}

HONORIFIC_TOKENS = {"dr", "mr", "mrs", "ms", "prof", "pan", "pani"}

DESCRIPTIVE_ROLE_TOKENS = {
    "ex", "friend", "friends", "partner", "boyfriend", "girlfriend",
    "colleague", "coworker", "boss", "manager", "doctor", "therapist",
    "psychiatrist", "psychologist", "solicitor", "lawyer", "son",
    "daughter", "mother", "father", "mom", "dad", "sister", "brother",
    "cousin", "uncle", "aunt", "roommate", "flatmate", "neighbor",
    "neighbour", "kolega", "koleżanka", "znajomy", "znajoma", "były",
    "była", "szef", "szefowa", "lekarz", "siostra", "brat", "matka",
    "ojciec",
}

DESCRIPTIVE_MODIFIER_TOKENS = {
    "german", "french", "indian", "british", "english", "polish",
    "american", "canadian", "spanish", "indonesian", "russian",
    "ukrainian", "italian", "chinese", "japanese", "iranian", "turkish",
    "first", "second", "third", "newest", "new", "old", "older",
    "younger", "former", "past", "current", "previous", "toxic",
    "aggressive", "manipulative", "persistent", "online", "local",
    "distant", "university", "college", "school", "high", "work",
    "office", "foot", "fetish", "choking", "fridge", "threat",
    "diplomat", "mental", "hospital", "unsolicited", "photo", "boy",
    "girl", "man", "woman", "male", "female", "love", "romantic",
    "married", "single", "us", "uk", "eu",
}

_NUMERIC_OR_DATE_RE = re.compile(
    r"^(?:\d+[a-z]*|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\d*)$"
)
_POSSESSIVE_PREFIX_RE = re.compile(
    r"^[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]+(?:'s|’s|_s)[_\s\-]+(.+)$"
)
_ANCHOR_HEADER_RE = re.compile(
    r"Anchors:\s*(?:\[#\d+[^\]]*\]\s*,?\s*)+;?\s*",
    re.IGNORECASE,
)
_INLINE_ANCHOR_RE = re.compile(r"\[#\d+(?:\s*\|\s*[^\]]+)?\]")
_PAREN_ANCHOR_RE = re.compile(r"\(#\d+(?:\s*,\s*#\d+)*\)")
_CONTEXT_PREFIX_RE = re.compile(r"(?:\bContext:\s*)+", re.IGNORECASE)


def _tokenize_name(text: str) -> List[str]:
    """Split an entity name into lowercase alphanumeric tokens."""
    cleaned = re.sub(r"['’]s\b", "", text.lower())
    return [t for t in re.split(r"[\s_\-/().]+", cleaned) if t]


def is_anonymous_descriptive_entity(name: str, role: str = "") -> bool:
    """Return True when an entity lacks a proper name and relies on descriptive/archetype labels."""
    _ = role  # Reserved for future role-based heuristics; signature kept explicit.
    raw_name = (name or "").strip()
    if not raw_name:
        return True

    tokens = _tokenize_name(raw_name)
    if not tokens:
        return True

    starts_with_honorific = len(tokens) >= 2 and tokens[0] in HONORIFIC_TOKENS
    if any(tok in ANONYMOUS_ARCHETYPE_TOKENS for tok in tokens) and not starts_with_honorific:
        return True

    poss_match = _POSSESSIVE_PREFIX_RE.match(raw_name)
    if poss_match:
        rem_tokens = _tokenize_name(poss_match.group(1))
        allowed = (
            DESCRIPTIVE_ROLE_TOKENS
            | DESCRIPTIVE_MODIFIER_TOKENS
            | ANONYMOUS_ARCHETYPE_TOKENS
        )
        if rem_tokens and any(t in DESCRIPTIVE_ROLE_TOKENS for t in rem_tokens):
            if all(t in allowed or _NUMERIC_OR_DATE_RE.match(t) for t in rem_tokens):
                return True

    return False


def _clean_context_text(text: str) -> str:
    """Strip anchor headers, inline #ID tokens, and repeated Context prefixes."""
    if not text:
        return ""
    cleaned = _ANCHOR_HEADER_RE.sub("", text)
    cleaned = _INLINE_ANCHOR_RE.sub("", cleaned)
    cleaned = _PAREN_ANCHOR_RE.sub("", cleaned)
    cleaned = _CONTEXT_PREFIX_RE.sub("", cleaned)
    cleaned = re.sub(r"\s*;\s*(?:;\s*)+", "; ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;:])", r"\1", cleaned)
    return cleaned.strip(" ;,")


def format_entity_context_for_system1(
    entity: Dict[str, Any],
    max_desc_chars: int = 700,
    max_notes_chars: int = 400,
) -> str:
    """Format clean date range, anchor-free descriptors, and distinct notes for System-1."""
    raw_desc = str(
        entity.get("associated_descriptors") or entity.get("descriptors") or ""
    ).strip()
    raw_notes = str(entity.get("notes") or "").strip()

    dates = extract_dates(f"{raw_desc} {raw_notes}")
    dates_part = ""
    if dates:
        dates_part = f"Dates: {dates[0]}" if dates[0] == dates[-1] else f"Dates: {dates[0]}..{dates[-1]}"

    clean_desc = _clean_context_text(raw_desc)[:max_desc_chars].strip()
    clean_notes = _clean_context_text(raw_notes)

    notes_part = ""
    if clean_notes and clean_notes not in clean_desc:
        notes_part = f"Notes: {clean_notes[:max_notes_chars].strip()}"

    parts = [p for p in (dates_part, clean_desc, notes_part) if p]
    return " | ".join(parts)
