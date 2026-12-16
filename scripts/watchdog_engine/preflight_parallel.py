"""Shared parallel Phase 1 Gate, SQLite preflight cache, and Phase 2A Extract+Verify+Retry workers."""

import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from .clients import extract_noul_prob
from .escalations import queue_watchdog_escalation
from .schema import connect_wal, log_progress
from .system4_retry import call_system4_retry
from .verification import (
    build_retry_state,
    extract_participant_norms,
    parse_process_a_extraction,
    verify_process_a_extraction,
)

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


def _safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def clear_preflight_cache(conn: sqlite3.Connection, chat_id: str) -> None:
    """Clear persisted Phase 1/2A preflight cache for chat_id (used on force=True)."""
    conn.execute("DELETE FROM watchdog_preflight_cache WHERE chat_id = ?;", (chat_id,))


def load_preflight_cache(conn: sqlite3.Connection, chat_id: str) -> Dict[str, Dict[str, Any]]:
    """Load persisted Phase 1 Gate & Phase 2A verified local extractions keyed by thread_id."""
    out: Dict[str, Dict[str, Any]] = {}
    rows = conn.execute(
        "SELECT thread_id, gate_json, extract_a_json, verified_a_json, verified_a_status "
        "FROM watchdog_preflight_cache WHERE chat_id = ?;",
        (chat_id,),
    ).fetchall()
    for tid, g_raw, ex_raw, ver_raw, v_status in rows:
        out[str(tid)] = {
            "gate": _safe_json_loads(g_raw, None),
            "extract_a": _safe_json_loads(ex_raw, None),
            "verified_a": _safe_json_loads(ver_raw, None),
            "verified_a_status": str(v_status or ""),
        }
    return out


def save_gate_cache_batch(
    conn: sqlite3.Connection,
    chat_id: str,
    gate_map: Dict[str, Dict[str, float]],
    now_iso: str,
) -> None:
    """Persist Phase 1 Gate scores into watchdog_preflight_cache in one batch."""
    if not gate_map:
        return
    rows = [
        (chat_id, tid, json.dumps(scores, ensure_ascii=False), now_iso)
        for tid, scores in gate_map.items()
    ]
    conn.executemany(
        "INSERT INTO watchdog_preflight_cache (chat_id, thread_id, gate_json, updated_at) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(chat_id, thread_id) DO UPDATE SET "
        "gate_json = excluded.gate_json, updated_at = excluded.updated_at;",
        rows,
    )


def save_verified_a_cache(
    conn: sqlite3.Connection,
    chat_id: str,
    tid: str,
    extract_raw: Optional[Dict[str, Any]],
    verified_people: List[Dict[str, Any]],
    status: str,
    now_iso: str,
) -> None:
    """Persist a thread's local Phase 2A extraction + verification outcome."""
    conn.execute(
        "INSERT INTO watchdog_preflight_cache "
        "(chat_id, thread_id, extract_a_json, verified_a_json, verified_a_status, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(chat_id, thread_id) DO UPDATE SET "
        "extract_a_json = COALESCE(NULLIF(excluded.extract_a_json, ''), watchdog_preflight_cache.extract_a_json), "
        "verified_a_json = excluded.verified_a_json, "
        "verified_a_status = excluded.verified_a_status, "
        "updated_at = excluded.updated_at;",
        (
            chat_id,
            tid,
            json.dumps(extract_raw, ensure_ascii=False) if extract_raw is not None else "",
            json.dumps(verified_people, ensure_ascii=False),
            status,
            now_iso,
        ),
    )


def run_phase1_async_gate(
    thread_contexts: List[Dict[str, Any]],
    api_key: str,
    triage_model: str,
    decider: Callable[..., Dict[str, Any]],
    concurrency: int = 12,
    cached_gate: Optional[Dict[str, Dict[str, float]]] = None,
) -> Tuple[Dict[str, Dict[str, float]], float]:
    """Run shared 2-question System-1 Gate concurrently across uncached threads (LPT ordered)."""
    t0 = time.perf_counter()
    gate_map: Dict[str, Dict[str, float]] = dict(cached_gate or {})
    todo = [it for it in thread_contexts if it["thread_id"] not in gate_map]
    if not todo:
        return gate_map, 0.0

    # LPT scheduling: longest threads first to minimize tail latency
    todo.sort(key=lambda it: len(str(it.get("context") or "")), reverse=True)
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
        futs = [pool.submit(_gate_one, it) for it in todo]
        for fut in as_completed(futs):
            tid, scores = fut.result()
            gate_map[tid] = scores

    elapsed = time.perf_counter() - t0
    a_hits = sum(1 for v in gate_map.values() if v["p_person"] >= GATE_THRESHOLD)
    b_hits = sum(1 for v in gate_map.values() if v["p_ident"] >= GATE_THRESHOLD)
    log_progress(
        f"[Watchdog Gate] {len(todo)} new (+{len(gate_map) - len(todo)} cached) -> "
        f"{a_hits} A-hits, {b_hits} B-hits in {elapsed:.2f}s (c={workers})"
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
    """Run parallel Process-A schema extraction across Gate-hit threads (LPT ordered)."""
    t0 = time.perf_counter()
    if not hit_contexts:
        return {}, 0.0

    ordered_hits = sorted(hit_contexts, key=lambda it: len(str(it.get("context") or "")), reverse=True)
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
        futs = [pool.submit(_extract_one, it) for it in ordered_hits]
        done = 0
        total = len(ordered_hits)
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


def run_phase2a_parallel_extract_and_verify(
    db_path: str,
    chat_id: str,
    hit_contexts: List[Dict[str, Any]],
    gate_map: Dict[str, Dict[str, float]],
    api_key: str,
    triage_model: str,
    extraction_model: str,
    decider: Callable[..., Dict[str, Any]],
    extractor: Callable[..., Dict[str, Any]],
    system_prompt: str,
    schema: Dict[str, Any],
    *,
    use_sys4: bool = True,
    sys4_model: str = "",
    retry_fn: Optional[Callable[[str, str, str], Dict[str, Any]]] = None,
    concurrency: int = 10,
    db_lock: Optional[threading.Lock] = None,
    cached_preflight: Optional[Dict[str, Dict[str, Any]]] = None,
    prefetched_extractions: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run stateless per-thread (Extract -> Verify v1 -> [Sys4 Retry #2 -> Verify v2]) in parallel & cache to SQLite."""
    t0 = time.perf_counter()
    lock = db_lock or threading.Lock()
    cache = cached_preflight or {}
    pre_ext = prefetched_extractions or {}

    verified_map: Dict[str, List[Dict[str, Any]]] = {}
    escalated_tids: List[str] = []
    todo_items: List[Dict[str, Any]] = []
    cached_hits = 0

    for item in hit_contexts:
        tid = item["thread_id"]
        c_ent = cache.get(tid) or {}
        c_stat = str(c_ent.get("verified_a_status") or "")
        if c_stat in ("ready", "resolved_s2") and isinstance(c_ent.get("verified_a"), list):
            verified_map[tid] = c_ent["verified_a"]
            cached_hits += 1
        elif c_stat == "escalated":
            escalated_tids.append(tid)
            cached_hits += 1
        else:
            todo_items.append(item)

    if not todo_items:
        return {
            "verified_map": verified_map,
            "escalated_tids": escalated_tids,
            "extraction_calls": 0,
            "retries_triggered": 0,
            "auto_pruned": 0,
            "escalations_queued": 0,
            "cached_hits": cached_hits,
            "elapsed_s": 0.0,
        }

    # LPT scheduling: process longest dialogues first so tail latency does not stall the pool
    todo_items.sort(key=lambda it: len(str(it.get("context") or "")), reverse=True)
    workers = max(1, int(concurrency))
    _ROLE_SCHEMA = {
        "type": "object", "required": ["corrected_roles"], "additionalProperties": False,
        "properties": {"corrected_roles": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "role": {"type": "string"}}, "required": ["name", "role"], "additionalProperties": False}}},
    }
    _ROLE_SYS = "Correct ONLY the flagged roles based strictly on THREAD DIALOGUE. Assign the accurate role (with the right chat participant's circle) or '' if unstated/ambiguous."

    def _repair_bad_roles(item: Dict[str, Any], kept_new: List[Dict[str, Any]], bad_roles: List[Dict[str, Any]]) -> int:
        if not bad_roles or not kept_new:
            return 0
        lines = "\n".join(f"- '{b['name']}': previous role '{b['bad_role']}' was flagged as inaccurate/misattributed (P={b['prob']:.2f})." for b in bad_roles)
        rep = extractor(f"FLAGGED ROLES TO CORRECT:\n{lines}\n\nTHREAD DIALOGUE:\n{item['context']}", _ROLE_SYS, _ROLE_SCHEMA, "watchdog_role_repair", api_key, extraction_model)
        cmap = {str(r.get("name") or "").strip().lower(): str(r.get("role") or "").strip() for r in ((rep or {}).get("corrected_roles") or []) if isinstance(r, dict)}
        bmap = {str(b["name"]).strip().lower(): str(b["bad_role"]).strip().lower() for b in bad_roles}
        for p in kept_new:
            nk = str(p.get("name") or "").strip().lower()
            if nk in bmap:
                nr = cmap.get(nk, "")
                p["role"] = "" if nr.lower() == bmap[nk] else nr
        return 1

    def _process_one(item: Dict[str, Any]) -> Dict[str, Any]:
        tid = item["thread_id"]
        p_new = float((gate_map.get(tid) or {}).get("p_person", 0.0))
        pnorms = item["participant_norms"]
        c_ent = cache.get(tid) or {}
        res1 = pre_ext.get(tid)
        if res1 is None and isinstance(c_ent.get("extract_a"), dict):
            res1 = c_ent["extract_a"]
        ext_calls = 0
        if res1 is None:
            ext_calls += 1
            res1 = extractor(
                item["context"], system_prompt, schema, "watchdog_process_a_people", api_key, extraction_model
            )
            if not isinstance(res1, dict):
                res1 = {}

        parsed_new, _ = parse_process_a_extraction(res1, {}, pnorms, split_known=False)
        verify_state = f"THREAD DIALOGUE:\n{item['context']}"
        retries = 0
        pruned = 0

        if not parsed_new and p_new < 0.65:
            return {
                "thread_id": tid,
                "status": "ready",
                "extract_a": res1,
                "verified": [],
                "ext_calls": ext_calls,
                "retries": 0,
                "pruned": 0,
            }

        v1 = verify_process_a_extraction(
            verify_state, p_new, 0.0, parsed_new, [], set(), api_key, triage_model, decider
        )
        if v1["passed"]:
            if v1.get("bad_roles"):
                ext_calls += _repair_bad_roles(item, v1["kept_new"], v1["bad_roles"])
            pruned += len(v1["dropped"])
            return {
                "thread_id": tid,
                "status": "ready",
                "extract_a": res1,
                "verified": v1["kept_new"],
                "ext_calls": ext_calls,
                "retries": 0,
                "pruned": pruned,
                "dropped_preview": v1["dropped"][:6],
            }

        # Strict per-thread sequence: System 4 Retry #2 executes ONLY after System 1 v1 rejects
        retries += 1
        ext_calls += 1
        clean_hints = v1.get("retry_hints") or None
        retry_ctx = (
            build_retry_state(item["context"], clean_hints=clean_hints)
            if (use_sys4 and clean_hints)
            else build_retry_state(item["context"], res1, [*v1["failures"], *v1["dropped"]])
        )
        if retry_fn is not None:
            res2 = retry_fn(retry_ctx, api_key, sys4_model)
        elif use_sys4:
            res2 = call_system4_retry(retry_ctx, api_key, sys4_model)
        else:
            res2 = extractor(
                retry_ctx, system_prompt, schema, "watchdog_process_a_people", api_key, extraction_model
            )
        if not isinstance(res2, dict):
            res2 = {}
        parsed_new2, _ = parse_process_a_extraction(res2, {}, pnorms, split_known=False)
        v2 = verify_process_a_extraction(
            verify_state, p_new, 0.0, parsed_new2, [], set(), api_key, triage_model, decider
        )
        if v2["passed"]:
            if v2.get("bad_roles"):
                ext_calls += _repair_bad_roles(item, v2["kept_new"], v2["bad_roles"])
            pruned += len(v2["dropped"])
            return {
                "thread_id": tid,
                "status": "ready",
                "extract_a": res1,
                "verified": v2["kept_new"],
                "ext_calls": ext_calls,
                "retries": retries,
                "pruned": pruned,
                "dropped_preview": v2["dropped"][:6],
            }

        fail_notes = [*v2["failures"], *v2["dropped"]]
        return {
            "thread_id": tid,
            "status": "escalated",
            "extract_a": res1,
            "attempt2": res2,
            "verified": [],
            "p_new": p_new,
            "fail_notes": fail_notes,
            "ext_calls": ext_calls,
            "retries": retries,
            "pruned": pruned,
        }

    total_ext_calls = 0
    total_retries = 0
    total_pruned = 0
    esc_queued = 0
    done = 0
    total = len(todo_items)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_process_one, it) for it in todo_items]
        for fut in as_completed(futs):
            out = fut.result()
            tid = out["thread_id"]
            total_ext_calls += int(out["ext_calls"])
            total_retries += int(out["retries"])
            total_pruned += int(out["pruned"])
            now_iso = datetime.now(timezone.utc).isoformat()

            with lock:
                wconn = connect_wal(db_path)
                save_verified_a_cache(
                    wconn, chat_id, tid, out.get("extract_a"), out.get("verified") or [], out["status"], now_iso
                )
                if out["status"] == "escalated":
                    esc_id = queue_watchdog_escalation(
                        wconn,
                        chat_id,
                        "A",
                        tid,
                        {"has_person_or_attr": round(float(out.get("p_new") or 0.0), 4)},
                        "",
                        out.get("extract_a") or {},
                        out.get("attempt2") or {},
                        out.get("fail_notes") or [],
                    )
                    esc_queued += 1
                    escalated_tids.append(tid)
                    log_progress(f"[Watchdog 2A] ESCALATION #{esc_id} queued on {tid}: {out.get('fail_notes')}")
                else:
                    verified_map[tid] = out.get("verified") or []
                wconn.commit()
                wconn.close()

            done += 1
            if done % 20 == 0 or done == total:
                log_progress(
                    f"[Watchdog Phase 2A Extract+Verify] {done}/{total} done "
                    f"(retries={total_retries}, esc={esc_queued}, {time.perf_counter() - t0:.1f}s)"
                )

    elapsed = time.perf_counter() - t0
    return {
        "verified_map": verified_map,
        "escalated_tids": escalated_tids,
        "extraction_calls": total_ext_calls,
        "retries_triggered": total_retries,
        "auto_pruned": total_pruned,
        "escalations_queued": esc_queued,
        "cached_hits": cached_hits,
        "elapsed_s": round(elapsed, 3),
    }
