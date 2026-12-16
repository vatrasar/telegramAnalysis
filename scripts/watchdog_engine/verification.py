"""System-1 post-extraction verification, msg_id grounding, and retry feedback for Watchdog v2."""

import json
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from .clients import extract_noul_prob
from .schema import normalize_label

_TOKEN_RE = re.compile(r"[0-9a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}")

BARE_PRONOUNS: Set[str] = {
    "he", "she", "him", "her", "his", "they", "them", "their", "it",
    "i", "me", "my", "you", "your", "we", "us", "our",
    "on", "ona", "ono", "oni", "one", "go", "jego", "jej", "ich", "ja", "ty", "wy",
}
_EMPTY_DESC_TOKENS: Set[str] = {"none", "n/a", "na", "null", "nil", "-", "unspecified", "unknown", ""}
NON_THIRD_PARTY_ROLE_TERMS: Tuple[str, ...] = (
    "historical figure",
    "legendary",
    "fictional",
    "mythological",
    "deity",
    "prophet",
    "celebrity",
    "politician",
)

PERSON_ACCEPT = 0.80
NEW_ATTR_ACCEPT = 0.50
UPD_ATTR_ACCEPT = 0.55
IDENT_ACCEPT = 0.45
AUTO_DROP_THRESHOLD = 0.35
MISSED_PERSON_THRESHOLD = 0.60
MISSED_ATTR_THRESHOLD = 0.60
MISSED_IDENT_THRESHOLD = 0.70


def split_flat_descriptors(raw: Any) -> List[str]:
    """Split semicolon/newline-separated descriptors or flatten list items, dropping empty tokens."""
    if raw is None:
        return []
    parts: List[str] = []
    if isinstance(raw, list):
        for item in raw:
            parts.extend(re.split(r"[;\n]+", str(item or "")))
    else:
        parts.extend(re.split(r"[;\n]+", str(raw)))
    out: List[str] = []
    seen: Set[str] = set()
    for p in parts:
        cleaned = p.strip()
        low = cleaned.lower()
        if not cleaned or low in _EMPTY_DESC_TOKENS or low in seen:
            continue
        seen.add(low)
        out.append(cleaned)
    return out


def extract_participant_norms(participants_csv: str) -> Set[str]:
    """Return normalized full participant names and exact first-name tokens (len >= 3)."""
    norms: Set[str] = set()
    for raw in str(participants_csv or "").split(","):
        nk = normalize_label(raw)
        if not nk:
            continue
        norms.add(nk)
        tokens = nk.split()
        if len(tokens) > 1 and len(tokens[0]) >= 3:
            norms.add(tokens[0])
    return norms


def is_chat_participant(name: str, role: str, participant_norms: Set[str]) -> bool:
    """Return True if name/role refers to a primary chat participant or bare pronoun."""
    nk = normalize_label(name)
    if not nk or nk in participant_norms or nk in BARE_PRONOUNS:
        return True
    rlow = str(role or "").lower()
    return any(tok in rlow for tok in ("chat participant", "primary interlocutor", "chat subject"))


def is_historical_or_fictional(name: str, role: str) -> bool:
    """Return True if name/role denotes a historical, fictional, mythological, or celebrity figure."""
    combined = f"{name} {role}".lower()
    return any(term in combined for term in NON_THIRD_PARTY_ROLE_TERMS)


def parse_process_a_extraction(
    res: Dict[str, Any],
    known: Dict[str, Dict[str, Any]],
    participant_norms: Set[str],
    split_known: bool = True,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse pure-extraction `mentioned_people` (or legacy `new_people`/`attribute_updates`) and diff vs known."""
    if isinstance(res.get("mentioned_people"), list):
        consolidated: Dict[str, Dict[str, Any]] = {}
        order: List[str] = []
        for item in res["mentioned_people"]:
            if not isinstance(item, dict):
                continue
            name = re.sub(r"\s+\.\s*['’]s\b", "'s", str(item.get("name") or "").strip()).strip()
            role = str(item.get("role") or "").strip()
            if not name or is_chat_participant(name, role, participant_norms) or is_historical_or_fictional(name, role):
                continue
            nk = normalize_label(name)
            if not nk:
                continue
            raw_desc = item.get("descriptors") if "descriptors" in item else item.get("attributes")
            descs = split_flat_descriptors(raw_desc)
            try:
                mid = int(item.get("msg_id") or 0)
            except (TypeError, ValueError):
                mid = 0
            if nk not in consolidated:
                consolidated[nk] = {"name": name, "role": role, "attributes": descs, "msg_id": mid}
                order.append(nk)
            else:
                ent = consolidated[nk]
                if len(role) > len(ent["role"]):
                    ent["role"] = role
                if ent["msg_id"] <= 0 and mid > 0:
                    ent["msg_id"] = mid
                existing_low = {a.lower() for a in ent["attributes"]}
                for d in descs:
                    if d.lower() not in existing_low:
                        existing_low.add(d.lower())
                        ent["attributes"].append(d)

        parsed_new: List[Dict[str, Any]] = []
        parsed_upd: List[Dict[str, Any]] = []
        for nk in order:
            ent = consolidated[nk]
            if split_known and nk in known:
                known_attrs = {normalize_label(a) for a in (known[nk].get("attributes") or [])}
                new_descs = [d for d in ent["attributes"] if normalize_label(d) not in known_attrs]
                if new_descs:
                    parsed_upd.append({
                        "target_name": known[nk]["name"],
                        "new_attributes": new_descs,
                        "msg_id": ent["msg_id"],
                    })
            else:
                parsed_new.append(ent)
        return parsed_new, parsed_upd

    # Backward-compatible fallback for legacy `new_people` / `attribute_updates`
    parsed_new = []
    for p in res.get("new_people") or []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        pname = str(p["name"]).strip()
        prole = str(p.get("role") or "").strip()
        if is_chat_participant(pname, prole, participant_norms) or is_historical_or_fictional(pname, prole):
            continue
        raw_desc = p.get("attributes") if "attributes" in p else p.get("descriptors")
        parsed_new.append({
            "name": pname,
            "role": prole,
            "attributes": split_flat_descriptors(raw_desc),
            "msg_id": p.get("msg_id") or 0,
        })
    parsed_upd = []
    for u in res.get("attribute_updates") or []:
        if not isinstance(u, dict) or not u.get("target_name"):
            continue
        raw_desc = u.get("new_attributes") if "new_attributes" in u else u.get("descriptors")
        parsed_upd.append({
            "target_name": str(u["target_name"]).strip(),
            "new_attributes": split_flat_descriptors(raw_desc),
            "msg_id": u.get("msg_id") or 0,
        })
    return parsed_new, parsed_upd


def resolve_evidence_msg_id(
    thread_msgs: List[Dict[str, Any]],
    claimed_msg_id: Any,
    search_terms: Iterable[str],
    fallback_msg_id: Optional[int] = None,
) -> Optional[int]:
    """Verify claimed msg_id belongs to thread_msgs or deterministically locate matching message id."""
    valid_ids = {int(m["id"]) for m in thread_msgs if m.get("id") is not None}
    try:
        cid = int(claimed_msg_id) if claimed_msg_id is not None else 0
    except (TypeError, ValueError):
        cid = 0
    if cid > 0 and cid in valid_ids:
        return cid

    terms = [str(t or "").strip().lower() for t in search_terms if str(t or "").strip()]
    if thread_msgs and terms:
        for term in terms:
            if len(term) < 2:
                continue
            for m in thread_msgs:
                if term in str(m.get("text") or "").lower():
                    return int(m["id"])

        tokens: List[str] = []
        for term in terms:
            tokens.extend(t.lower() for t in _TOKEN_RE.findall(term))
        for tok in tokens:
            for m in thread_msgs:
                if tok in str(m.get("text") or "").lower():
                    return int(m["id"])

    if thread_msgs:
        return int(thread_msgs[0]["id"])
    return int(fallback_msg_id) if fallback_msg_id is not None else None


def verify_process_a_extraction(
    state: str,
    p_new: float,
    p_attr: float,
    parsed_new: List[Dict[str, Any]],
    parsed_upd: List[Dict[str, Any]],
    known_keys: Set[str],
    api_key: str,
    triage_model: str,
    decider: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    """Verify Process-A extraction with 3-zone auto-prune (<0.35 drop, gray Retry #2, >=accept keep)."""
    questions: Dict[str, Dict[str, str]] = {}
    dropped: List[str] = []
    gray_failures: List[str] = []
    hard_failures: List[str] = []
    retry_hints: List[str] = []

    new_keys = {normalize_label(str(p.get("name") or "")) for p in parsed_new}
    valid_targets = known_keys | new_keys

    for idx, p in enumerate(parsed_new):
        pname = str(p.get("name") or "").strip()
        prole = str(p.get("role") or "").strip()
        questions[f"verify_person_{idx}"] = {
            "type": "noul",
            "instructions": (
                f"In THREAD DIALOGUE, is '{pname}' (role: '{prole or 'unspecified'}') "
                "a genuinely mentioned third-party human individual "
                "(unnamed descriptive or relational third parties such as a participant's relative, colleague, ex, "
                "or someone described by city/profession count as YES; answer NO only for chat participants, "
                "historical/fictional figures, celebrities, or hallucinations)?"
            ),
        }
        if prole and prole.lower() not in ("unspecified", "unknown", "person", "?"):
            questions[f"verify_role_{idx}"] = {
                "type": "noul",
                "instructions": (
                    f"In THREAD DIALOGUE, is the role '{prole}' accurately supported for '{pname}' "
                    "and attributed to the right chat participant's circle (NOT swapped to another participant "
                    "and NOT guessed if unstated)?"
                ),
            }
        for a_idx, attr in enumerate(p.get("attributes") or []):
            astr = str(attr or "").strip()
            if not astr:
                continue
            questions[f"verify_new_attr_{idx}_{a_idx}"] = {
                "type": "noul",
                "instructions": (
                    f"In THREAD DIALOGUE, is '{astr}' a genuine, durable/meaningful biographical, relational, "
                    f"or behavioral fact actually stated about '{pname}' (NOT an ephemeral chat status like "
                    "'typing'/'replied', NOT a meta-comment like 'mentioned by', NOT hypothetical speculation "
                    "treated as fact, and NOT belonging to someone else)?"
                ),
            }

    valid_upds: List[tuple] = []
    for u_idx, upd in enumerate(parsed_upd):
        tname = str(upd.get("target_name") or "").strip()
        t_nk = normalize_label(tname)
        if not t_nk or t_nk not in valid_targets:
            dropped.append(f"unmatched_target:{tname}")
            continue
        valid_upds.append((u_idx, upd))
        for a_idx, attr in enumerate(upd.get("new_attributes") or []):
            astr = str(attr or "").strip()
            if not astr:
                continue
            questions[f"verify_upd_attr_{u_idx}_{a_idx}"] = {
                "type": "noul",
                "instructions": (
                    f"In THREAD DIALOGUE, is '{astr}' a genuine, durable/meaningful biographical, relational, "
                    f"or behavioral fact actually stated about known person '{tname}' (NOT an ephemeral chat "
                    "status, NOT a meta-comment, NOT hypothetical speculation, and NOT belonging to someone else)?"
                ),
            }

    if not parsed_new and p_new >= 0.65:
        has_known_block = "KNOWN PEOPLE SO FAR:" in state
        questions["missed_new_person"] = {
            "type": "noul",
            "instructions": (
                "Extraction returned NO people, yet an earlier check flagged a third-party person. "
                + (
                    "Does this dialogue definitely introduce a new third-party human missing from KNOWN PEOPLE SO FAR?"
                    if has_known_block
                    else "Does this dialogue definitely mention a third-party human individual (NOT the chat participants, celebrities, or one-off service bystanders)?"
                )
            ),
        }

    if not parsed_upd and p_attr >= 0.70:
        questions["missed_attr_update"] = {
            "type": "noul",
            "instructions": (
                "Extraction returned NO attribute updates, yet an earlier check flagged a new attribute for a known person. "
                "Does this dialogue definitely assign a new descriptor/attribute to someone in KNOWN PEOPLE SO FAR?"
            ),
        }

    scores: Dict[str, float] = {}
    if questions:
        answers = decider(state, questions, api_key, triage_model, title="Watchdog Process-A Verify")
        for qkey in questions:
            scores[qkey] = round(extract_noul_prob(answers.get(qkey)), 4)

    kept_new: List[Dict[str, Any]] = []
    bad_roles: List[Dict[str, Any]] = []
    for idx, p in enumerate(parsed_new):
        pname = str(p.get("name") or "").strip()
        prole = str(p.get("role") or "").strip()
        pprob = scores.get(f"verify_person_{idx}", 0.0)
        if pprob < AUTO_DROP_THRESHOLD:
            dropped.append(f"new_person:{pname}(P={pprob:.2f})")
            retry_hints.append(f"EXCLUDE or RESOLVE person '{pname}'")
            continue
        if pprob < PERSON_ACCEPT:
            gray_failures.append(f"new_person:{pname}(P={pprob:.2f})")
            retry_hints.append(
                f"VERIFY/RESOLVE person '{pname}' (keep only if clearly a distinct third-party human in this dialogue, or omit if ambiguous)"
            )
            continue
        kept_attrs: List[str] = []
        attr_probs: Dict[str, float] = {}
        for a_idx, attr in enumerate(p.get("attributes") or []):
            astr = str(attr or "").strip()
            if not astr:
                continue
            aprob = scores.get(f"verify_new_attr_{idx}_{a_idx}", 0.0)
            if aprob >= NEW_ATTR_ACCEPT:
                kept_attrs.append(astr)
                attr_probs[astr] = aprob
            else:
                dropped.append(f"new_attr:{pname}={astr}(P={aprob:.2f})")
        rprob = scores.get(f"verify_role_{idx}")
        if prole and rprob is not None and rprob < 0.45:
            bad_roles.append({"name": pname, "bad_role": prole, "prob": rprob})
        kept_new.append({**p, "attributes": kept_attrs, "system1_prob": pprob, "attr_probs": attr_probs})

    kept_upd: List[Dict[str, Any]] = []
    for u_idx, upd in valid_upds:
        tname = str(upd.get("target_name") or "").strip()
        kept_uattrs: List[str] = []
        uattr_probs: Dict[str, float] = {}
        for a_idx, attr in enumerate(upd.get("new_attributes") or []):
            astr = str(attr or "").strip()
            if not astr:
                continue
            uprob = scores.get(f"verify_upd_attr_{u_idx}_{a_idx}", 0.0)
            if uprob >= UPD_ATTR_ACCEPT:
                kept_uattrs.append(astr)
                uattr_probs[astr] = uprob
            else:
                dropped.append(f"upd_attr:{tname}={astr}(P={uprob:.2f})")
        if kept_uattrs:
            kept_upd.append({**upd, "new_attributes": kept_uattrs, "attr_probs": uattr_probs})

    if not parsed_new and p_new >= 0.65:
        mprob = scores.get("missed_new_person", 0.0)
        if mprob >= MISSED_PERSON_THRESHOLD:
            hard_failures.append(f"missed_new_person(P={mprob:.2f})")
            retry_hints.append("EXTRACT any third-party human individual mentioned in this dialogue")
    if not parsed_upd and p_attr >= 0.70:
        maprob = scores.get("missed_attr_update", 0.0)
        if maprob >= MISSED_ATTR_THRESHOLD:
            hard_failures.append(f"missed_attr_update(P={maprob:.2f})")
            retry_hints.append("EXTRACT durable traits/descriptors stated about third-party people in this dialogue")

    if parsed_new and not kept_new and not gray_failures and p_new >= 0.65:
        hard_failures.append("all_new_people_dropped_high_trigger")
        retry_hints.append("RE-EXTRACT valid third-party human individuals with exact names/roles from dialogue")
    if parsed_upd and not kept_upd and not kept_new and not gray_failures and p_attr >= 0.70:
        hard_failures.append("all_attr_updates_dropped_high_trigger")
        retry_hints.append("RE-EXTRACT durable attributes accurately grounded in dialogue")

    failures = [*gray_failures, *hard_failures]
    return {
        "passed": len(failures) == 0,
        "failures": failures,
        "dropped": dropped,
        "retry_hints": retry_hints,
        "kept_new": kept_new,
        "kept_upd": kept_upd,
        "bad_roles": bad_roles,
        "scores": scores,
    }


def verify_process_b_extraction(
    context: str,
    prob_trigger: float,
    identifiers: List[Dict[str, Any]],
    api_key: str,
    triage_model: str,
    decider: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    """Verify Process-B identifiers with 3-zone auto-prune (<0.35 drop, 0.35..0.45 gray, >=0.45 keep)."""
    questions: Dict[str, Dict[str, str]] = {}
    dropped: List[str] = []
    gray_failures: List[str] = []
    hard_failures: List[str] = []

    indexed_idents: List[tuple] = []
    for idx, ident in enumerate(identifiers):
        label = str(ident.get("label") or "").strip()
        if not label:
            continue
        indexed_idents.append((idx, ident, label))
        questions[f"verify_ident_{idx}"] = {
            "type": "noul",
            "instructions": (
                f"In this THREAD DIALOGUE, is '{label}' actually used as a standalone identifier/title/shorthand "
                "to refer to a third-party human (and NOT a hallucination, chat participant, or purely passive adjective)?"
            ),
        }

    if not indexed_idents and prob_trigger >= 0.65:
        questions["missed_identifier"] = {
            "type": "noul",
            "instructions": (
                "Extraction returned NO standalone identifiers, yet an earlier check flagged one. "
                "Does this dialogue definitely contain a standalone label/title/shorthand identifying a third-party human?"
            ),
        }

    scores: Dict[str, float] = {}
    if questions:
        answers = decider(context, questions, api_key, triage_model, title="Watchdog Process-B Verify")
        for qkey in questions:
            scores[qkey] = round(extract_noul_prob(answers.get(qkey)), 4)

    kept_identifiers: List[Dict[str, Any]] = []
    for idx, ident, label in indexed_idents:
        prob = scores.get(f"verify_ident_{idx}", 0.0)
        if prob >= IDENT_ACCEPT:
            kept_identifiers.append({**ident, "system1_prob": prob})
        elif prob < AUTO_DROP_THRESHOLD:
            dropped.append(f"identifier:{label}(P={prob:.2f})")
        else:
            gray_failures.append(f"identifier:{label}(P={prob:.2f})")

    if not indexed_idents and prob_trigger >= 0.65:
        mprob = scores.get("missed_identifier", 0.0)
        if mprob >= MISSED_IDENT_THRESHOLD:
            hard_failures.append(f"missed_identifier(P={mprob:.2f})")
    if indexed_idents and not kept_identifiers and not gray_failures and prob_trigger >= 0.70:
        hard_failures.append("all_identifiers_dropped_high_trigger")

    failures = [*gray_failures, *hard_failures]
    return {
        "passed": len(failures) == 0,
        "failures": failures,
        "dropped": dropped,
        "kept_identifiers": kept_identifiers,
        "scores": scores,
    }


def build_retry_state(
    base_state: str,
    attempt1_output: Optional[Dict[str, Any]] = None,
    failure_reasons: Optional[List[str]] = None,
    *,
    clean_hints: Optional[List[str]] = None,
) -> str:
    """Build clean System-4 retry prompt or legacy feedback block for second-chance extraction."""
    if clean_hints:
        hints_block = "\n- ".join(clean_hints)
        return f"RETRY FEEDBACK:\n- {hints_block}\n\n{base_state}"
    reasons = failure_reasons or []
    feedback = (
        "RETRY FEEDBACK (ATTEMPT 2 OF 2 — FIX PREVIOUS ERRORS):\n"
        f"System-1 verification rejected Attempt 1 for: {', '.join(reasons)}.\n"
        f"Attempt 1 JSON was: {json.dumps(attempt1_output or {}, ensure_ascii=False)[:1200]}\n"
        "Strict rules for Attempt 2:\n"
        "- Extract ONLY third-party human individuals explicitly grounded in [#msg_id] lines of THREAD DIALOGUE.\n"
        "- Exclude chat participants, bare pronouns (he/she/her), celebrities, or hallucinated traits.\n"
        "- Provide semicolon-separated `descriptors` (empty string if none) and exact integer `msg_id` (or 0 if uncertain)."
    )
    return f"{base_state}\n\n{feedback}"
