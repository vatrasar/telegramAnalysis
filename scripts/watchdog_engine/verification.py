"""System-1 post-extraction verification, msg_id grounding, and retry feedback for Watchdog v2."""

import json
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

from .clients import extract_noul_prob
from .schema import normalize_label

_TOKEN_RE = re.compile(r"[0-9a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}")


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
    """Verify Process-A extraction output against dialogue via one batched System-1 call."""
    failures: List[str] = []
    questions: Dict[str, Dict[str, str]] = {}
    q_meta: List[Dict[str, Any]] = []

    new_keys = {normalize_label(str(p.get("name") or "")) for p in parsed_new}
    valid_targets = known_keys | new_keys

    for idx, p in enumerate(parsed_new):
        pname = str(p.get("name") or "").strip()
        prole = str(p.get("role") or "").strip()
        qkey = f"verify_person_{idx}"
        questions[qkey] = {
            "type": "noul",
            "instructions": (
                f"Is '{pname}' (role: '{prole or 'unspecified'}') genuinely mentioned in the THREAD DIALOGUE "
                "as a third-party human individual (NOT one of the two chat participants, a celebrity, or hallucinated)?"
            ),
        }
        q_meta.append({"key": qkey, "threshold": 0.50, "fail_below": True, "label": f"new_person:{pname}"})

        for a_idx, attr in enumerate(p.get("attributes") or []):
            astr = str(attr or "").strip()
            if not astr:
                continue
            aqkey = f"verify_new_attr_{idx}_{a_idx}"
            questions[aqkey] = {
                "type": "noul",
                "instructions": (
                    f"In the THREAD DIALOGUE, is the attribute/descriptor '{astr}' genuinely and accurately "
                    f"assigned to '{pname}' (not hallucinated or belonging to someone else)?"
                ),
            }
            q_meta.append({"key": aqkey, "threshold": 0.50, "fail_below": True, "label": f"new_attr:{pname}={astr}"})

    for u_idx, upd in enumerate(parsed_upd):
        tname = str(upd.get("target_name") or "").strip()
        t_nk = normalize_label(tname)
        if not t_nk or t_nk not in valid_targets:
            failures.append(f"unmatched_target:{tname}")
            continue
        for a_idx, attr in enumerate(upd.get("new_attributes") or []):
            astr = str(attr or "").strip()
            if not astr:
                continue
            uqkey = f"verify_upd_attr_{u_idx}_{a_idx}"
            questions[uqkey] = {
                "type": "noul",
                "instructions": (
                    f"In the THREAD DIALOGUE, is the new attribute/descriptor '{astr}' unambiguously assigned "
                    f"specifically to the known person '{tname}' (not hallucinated and not belonging to another person)?"
                ),
            }
            q_meta.append({"key": uqkey, "threshold": 0.55, "fail_below": True, "label": f"upd_attr:{tname}={astr}"})

    if not parsed_new and p_new >= 0.65:
        questions["missed_new_person"] = {
            "type": "noul",
            "instructions": (
                "Extraction returned NO new people, yet an earlier check flagged a new third-party person. "
                "Does this dialogue definitely introduce a new third-party human missing from KNOWN PEOPLE SO FAR?"
            ),
        }
        q_meta.append({"key": "missed_new_person", "threshold": 0.60, "fail_below": False, "label": "missed_new_person"})

    if not parsed_upd and p_attr >= 0.70:
        questions["missed_attr_update"] = {
            "type": "noul",
            "instructions": (
                "Extraction returned NO attribute updates, yet an earlier check flagged a new attribute for a known person. "
                "Does this dialogue definitely assign a new descriptor/attribute to someone in KNOWN PEOPLE SO FAR?"
            ),
        }
        q_meta.append({"key": "missed_attr_update", "threshold": 0.60, "fail_below": False, "label": "missed_attr_update"})

    scores: Dict[str, float] = {}
    if questions:
        answers = decider(state, questions, api_key, triage_model, title="Watchdog Process-A Verify")
        for meta in q_meta:
            qkey = meta["key"]
            prob = round(extract_noul_prob(answers.get(qkey)), 4)
            scores[qkey] = prob
            if meta["fail_below"] and prob < meta["threshold"]:
                failures.append(f"{meta['label']}(P={prob:.2f})")
            elif not meta["fail_below"] and prob >= meta["threshold"]:
                failures.append(f"{meta['label']}(P={prob:.2f})")

    return {"passed": len(failures) == 0, "failures": failures, "scores": scores}


def verify_process_b_extraction(
    context: str,
    prob_trigger: float,
    identifiers: List[Dict[str, Any]],
    api_key: str,
    triage_model: str,
    decider: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    """Verify Process-B standalone identifiers against dialogue via one batched System-1 call."""
    failures: List[str] = []
    questions: Dict[str, Dict[str, str]] = {}
    q_meta: List[Dict[str, Any]] = []

    for idx, ident in enumerate(identifiers):
        label = str(ident.get("label") or "").strip()
        if not label:
            continue
        qkey = f"verify_ident_{idx}"
        questions[qkey] = {
            "type": "noul",
            "instructions": (
                f"In this THREAD DIALOGUE, is '{label}' actually used as a standalone identifier/title/shorthand "
                "to refer to a third-party human (and NOT a hallucination, chat participant, or purely passive adjective)?"
            ),
        }
        q_meta.append({"key": qkey, "threshold": 0.50, "fail_below": True, "label": f"identifier:{label}"})

    if not identifiers and prob_trigger >= 0.65:
        questions["missed_identifier"] = {
            "type": "noul",
            "instructions": (
                "Extraction returned NO standalone identifiers, yet an earlier check flagged one. "
                "Does this dialogue definitely contain a standalone label/title/shorthand identifying a third-party human?"
            ),
        }
        q_meta.append({"key": "missed_identifier", "threshold": 0.60, "fail_below": False, "label": "missed_identifier"})

    scores: Dict[str, float] = {}
    if questions:
        answers = decider(context, questions, api_key, triage_model, title="Watchdog Process-B Verify")
        for meta in q_meta:
            qkey = meta["key"]
            prob = round(extract_noul_prob(answers.get(qkey)), 4)
            scores[qkey] = prob
            if meta["fail_below"] and prob < meta["threshold"]:
                failures.append(f"{meta['label']}(P={prob:.2f})")
            elif not meta["fail_below"] and prob >= meta["threshold"]:
                failures.append(f"{meta['label']}(P={prob:.2f})")

    return {"passed": len(failures) == 0, "failures": failures, "scores": scores}


def build_retry_state(
    base_state: str,
    attempt1_output: Dict[str, Any],
    failure_reasons: List[str],
) -> str:
    """Append targeted System-1 verification feedback for second-chance extraction."""
    feedback = (
        "RETRY FEEDBACK (ATTEMPT 2 OF 2 — FIX PREVIOUS ERRORS):\n"
        f"System-1 verification rejected Attempt 1 for: {', '.join(failure_reasons)}.\n"
        f"Attempt 1 JSON was: {json.dumps(attempt1_output, ensure_ascii=False)[:1200]}\n"
        "Strict rules for Attempt 2:\n"
        "- Extract ONLY items explicitly grounded in the [#msg_id] lines of THREAD DIALOGUE.\n"
        "- Drop any hallucinated person, attribute, or passive adjective.\n"
        "- For attribute_updates, `target_name` MUST match an exact name in KNOWN PEOPLE SO FAR.\n"
        "- Provide exact integer `msg_id` from `[#ID | ...]` (or 0 if uncertain)."
    )
    return f"{base_state}\n\n{feedback}"
