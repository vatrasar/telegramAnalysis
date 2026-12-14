"""Shared parallel Phase 1 System-1 Gate and Phase 2A Process-A extraction preflight."""

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, Iterable, List, Set, Tuple

from .clients import extract_noul_prob
from .schema import log_progress
from .verification import extract_participant_norms

GATE_THRESHOLD = 0.50

PHASE1_GATE_QUESTIONS: Dict[str, Dict[str, str]] = {
    "has_person_or_attr": {
        "type": "noul",
        "instructions": (
            "Does this dialogue mention any third-party human individual (acquaintance, relative, friend, "
            "romantic figure, boss, doctor, etc. — NOT the two chat participants, celebrities, or one-off "
            "service bystanders) or assign descriptive traits/roles/nationalities/professions to one?"
        ),
    },
    "has_standalone_identifier": {
        "type": "noul",
        "instructions": (
            "Does this dialogue use a standalone label, title, relational shorthand, or nickname "
            "(e.g. 'US guy', 'my ex', 'doctor', 'his mom') to refer to a third-party human?"
        ),
    },
}


def load_chat_global_participant_norms(
    conn: sqlite3.Connection,
    chat_id: str,
    thread_rows: Iterable[Tuple[Any, ...]],
) -> Set[str]:
    """Union participant name norms across all chat threads and registered participant entities."""
    norms: Set[str] = set()
    for row in thread_rows:
        if row:
            norms |= extract_participant_norms(str(row[-1] or ""))
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='chat_entities';")
    if cur.fetchone()[0] > 0:
        cur.execute("PRAGMA table_info(chat_entities);")
        ce_cols = {c[1] for c in cur.fetchall()}
        if "social_circle" in ce_cols:
            for (pn,) in cur.execute(
                "SELECT name_or_alias FROM chat_entities WHERE chat_id = ? AND social_circle = 'participant';",
                (chat_id,),
            ).fetchall():
                norms |= extract_participant_norms(str(pn or ""))
    return norms


def run_phase1_async_gate(
    thread_contexts: List[Dict[str, Any]],
    api_key: str,
    triage_model: str,
    decider: Callable[..., Dict[str, Any]],
    concurrency: int = 12,
) -> Tuple[Dict[str, Dict[str, float]], float]:
    """Run shared 2-question System-1 Gate concurrently across threads."""
    t0 = time.perf_counter()
    if not thread_contexts:
        return {}, 0.0

    gate_map: Dict[str, Dict[str, float]] = {}
    workers = max(1, int(concurrency))

    def _gate_one(item: Dict[str, Any]) -> Tuple[str, Dict[str, float]]:
        ans = decider(
            item["context"],
            PHASE1_GATE_QUESTIONS,
            api_key,
            triage_model,
            title="Watchdog Phase-1 Gate",
        )
        p_person = extract_noul_prob(ans.get("has_person_or_attr"))
        if p_person == 0.0 and "has_person_or_attr" not in ans and "has_new_person" in ans:
            p_person = max(
                extract_noul_prob(ans.get("has_new_person")),
                extract_noul_prob(ans.get("has_new_attribute_for_known")),
            )
        p_ident = extract_noul_prob(ans.get("has_standalone_identifier"))
        return item["thread_id"], {
            "p_person": p_person,
            "p_ident": p_ident,
            "p_max": max(p_person, p_ident),
        }

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_gate_one, it) for it in thread_contexts]
        for fut in as_completed(futs):
            tid, scores = fut.result()
            gate_map[tid] = scores

    elapsed = time.perf_counter() - t0
    a_hits = sum(1 for v in gate_map.values() if v["p_person"] >= GATE_THRESHOLD)
    b_hits = sum(1 for v in gate_map.values() if v["p_ident"] >= GATE_THRESHOLD)
    log_progress(
        f"[Watchdog Gate] {len(thread_contexts)} -> {a_hits} A-hits, {b_hits} B-hits "
        f"in {elapsed:.2f}s (c={workers})"
    )
    return gate_map, elapsed


def run_phase2a_parallel_extract(
    hit_contexts: List[Dict[str, Any]],
    api_key: str,
    extraction_model: str,
    extractor: Callable[..., Dict[str, Any]],
    system_prompt: str,
    schema: Dict[str, Any],
    concurrency: int = 10,
) -> Tuple[Dict[str, Dict[str, Any]], float]:
    """Run parallel Process-A schema extraction across Gate-hit threads."""
    t0 = time.perf_counter()
    if not hit_contexts:
        return {}, 0.0

    raw_map: Dict[str, Dict[str, Any]] = {}
    workers = max(1, int(concurrency))

    def _extract_one(item: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        res = extractor(
            item["context"],
            system_prompt,
            schema,
            "watchdog_process_a_people",
            api_key,
            extraction_model,
        )
        return item["thread_id"], (res if isinstance(res, dict) else {})

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_extract_one, it) for it in hit_contexts]
        done = 0
        total = len(hit_contexts)
        for fut in as_completed(futs):
            tid, res = fut.result()
            raw_map[tid] = res
            done += 1
            if done % 25 == 0 or done == total:
                log_progress(
                    f"[Watchdog Phase 2A] {done}/{total} extracted ({time.perf_counter() - t0:.1f}s)"
                )

    elapsed = time.perf_counter() - t0
    return raw_map, elapsed
