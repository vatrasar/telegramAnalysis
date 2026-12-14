"""Concurrent Process A + B runner, System-1 noise filter, and staging_entities prep."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from query_engine.entities import ensure_entities_tables, merge_source_labels
from query_engine.staging_entities import ensure_staging_tables, stage_entity

from .clients import (
    call_decisions_api,
    call_extraction_schema,
    extract_noul_prob,
    load_normalization_model,
    load_watchdog_models,
)
from .escalations import get_pending_escalations
from .identifier_normalizer import normalize_watchdog_outputs
from .preflight_parallel import GATE_THRESHOLD, run_phase1_async_gate, run_phase2a_parallel_extract
from .process_a_people import PROCESS_A_SCHEMA, PROCESS_A_SYSTEM_PROMPT, run_process_a_chronological
from .process_b_identifiers import run_process_b_identifiers
from .schema import connect_wal, ensure_watchdog_v2_tables, load_json_list, load_thread_with_chain_context, log_progress, normalize_label


def _screen_candidate_system1(
    row: Dict[str, Any],
    api_key: str,
    model: str,
    decider: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    attrs_str = ", ".join(row["attributes"])
    state = (
        f"CANDIDATE PERSON:\n"
        f"- Name/Label: {row['name']}\n"
        f"- Role: {row['role'] or 'unspecified'}\n"
        f"- Attributes: {attrs_str or 'none'}\n"
        f"- Seen in {len(row['seen_threads'])} thread(s)"
    )
    questions = {
        "is_valid_relational_person": {
            "type": "noul",
            "instructions": (
                "Is this candidate a real personal, familial, romantic, social, medical, or professional "
                "acquaintance/contact of the chat participants? Answer NO for celebrities, politicians, "
                "fictional characters, apps, medications, organizations, or one-off anonymous transactional "
                "bystanders (waiter, courier, uber driver)."
            ),
        }
    }
    ans = decider(state, questions, api_key, model, title="Watchdog Candidate Filter")
    prob = extract_noul_prob(ans.get("is_valid_relational_person"))
    return {**row, "keep": prob >= 0.45, "prob": round(prob, 3)}


def prepare_staging_from_watchdog(
    db_path: str,
    chat_id: str,
    api_key: str,
    triage_model: str,
    concurrency: int = 4,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Filter noise via System 1 and stage remaining raw Process A people into staging_entities."""
    decider = decisions_fn or call_decisions_api
    conn = connect_wal(db_path)
    ensure_entities_tables(conn)
    ensure_staging_tables(conn)
    ensure_watchdog_v2_tables(conn)
    cur = conn.cursor()

    cur.execute(
        "SELECT LOWER(name_or_alias) FROM chat_entities "
        "WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected';",
        (chat_id,),
    )
    existing_entities = {normalize_label(r[0]) for r in cur.fetchall() if r[0]}

    cur.execute(
        "SELECT LOWER(proposed_name) FROM staging_entities WHERE chat_id = ? AND status = 'pending';",
        (chat_id,),
    )
    pending_staging = {normalize_label(r[0]) for r in cur.fetchall() if r[0]}

    cur.execute(
        "SELECT person_id, name_or_alias, norm_key, role, attributes_json, first_thread_id, seen_threads_json "
        "FROM watchdog_extracted_people WHERE chat_id = ? AND status = 'raw' "
        "AND COALESCE(audit_status, 'pending') != 'rejected';",
        (chat_id,),
    )
    raw_rows = cur.fetchall()
    conn.close()

    to_screen: List[Dict[str, Any]] = []
    already_known_ids: List[int] = []
    for pid, name, nk, role, attrs_raw, first_tid, seen_raw in raw_rows:
        norm_k = nk or normalize_label(name)
        if norm_k in existing_entities or norm_k in pending_staging:
            already_known_ids.append(pid)
            continue
        to_screen.append({
            "person_id": pid,
            "name": name,
            "norm_key": norm_k,
            "role": role or "",
            "attributes": load_json_list(attrs_raw),
            "first_thread_id": first_tid or "",
            "seen_threads": load_json_list(seen_raw),
        })

    screened: List[Dict[str, Any]] = []
    if to_screen:
        with ThreadPoolExecutor(max_workers=max(1, int(concurrency))) as pool:
            futs = [pool.submit(_screen_candidate_system1, item, api_key, triage_model, decider) for item in to_screen]
            for fut in as_completed(futs):
                screened.append(fut.result())

    now_iso = datetime.now(timezone.utc).isoformat()
    wconn = connect_wal(db_path)
    if already_known_ids:
        ph = ",".join("?" for _ in already_known_ids)
        wconn.execute(
            f"UPDATE watchdog_extracted_people SET status = 'already_known', updated_at = ? "
            f"WHERE person_id IN ({ph});",
            [now_iso, *already_known_ids],
        )
    wconn.commit()
    wconn.close()

    staged_count = 0
    filtered_noise = 0
    for item in screened:
        if not item["keep"]:
            filtered_noise += 1
            wc = connect_wal(db_path)
            wc.execute(
                "UPDATE watchdog_extracted_people SET status = 'filtered_noise', updated_at = ? WHERE person_id = ?;",
                (now_iso, item["person_id"]),
            )
            wc.commit()
            wc.close()
            continue

        attrs = item["attributes"]
        labels_csv = merge_source_labels("", attrs)
        tids_preview = ", ".join(item["seen_threads"][:8])
        desc_parts = []
        if attrs:
            desc_parts.append(f"Attributes: {', '.join(attrs)}")
        if tids_preview:
            desc_parts.append(f"Threads: {tids_preview}")
        desc = "; ".join(desc_parts) or "Extracted by Watchdog v2"

        stage_entity(
            db_path=db_path,
            chat_id=chat_id,
            name=item["name"],
            role=item["role"] or None,
            desc=desc,
            thread_id=item["first_thread_id"] or (item["seen_threads"][0] if item["seen_threads"] else None),
            proposed_by="watchdog-v2",
            source_labels=labels_csv or None,
        )
        wc = connect_wal(db_path)
        wc.execute(
            "UPDATE watchdog_extracted_people SET status = 'staged', updated_at = ? WHERE person_id = ?;",
            (now_iso, item["person_id"]),
        )
        wc.commit()
        wc.close()
        staged_count += 1

    log_progress(
        f"[Watchdog Stage] Screened {len(to_screen)} candidate(s) (skipped {len(already_known_ids)} known): "
        f"staged={staged_count}, filtered_noise={filtered_noise}"
    )
    return {
        "raw_candidates": len(raw_rows),
        "already_known_skipped": len(already_known_ids),
        "filtered_noise": filtered_noise,
        "staged_for_reconciler": staged_count,
    }


def run_watchdog_scan_v2(
    db_path: str,
    chat_id: str,
    force: bool = False,
    concurrency: int = 10,
    pause_on_escalation: bool = False,
    defer_staging: bool = False,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    extract_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    normalize_fn: Optional[Callable[[List[str], str, str, str], Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Run shared Phase-1/2A preflight, concurrent Process A + B, normalization, and staging."""
    t_total0 = time.perf_counter()
    api_key, triage_model, extraction_model = load_watchdog_models()
    if normalize_fn is None:
        _, norm_model = load_normalization_model()
    else:
        norm_model = "injected-normalizer"

    if pause_on_escalation:
        existing_esc = get_pending_escalations(db_path, chat_id)
        if existing_esc:
            return {
                "status": "ESCALATION_REQUIRED",
                "chat_id": chat_id,
                "pending_escalations": existing_esc,
                "process_a": {"threads_scanned": 0, "paused_for_escalation": True},
                "process_b": {"threads_scanned": 0, "paused_for_escalation": True},
            }

    decider = decisions_fn or call_decisions_api
    extractor = extract_fn or call_extraction_schema
    db_lock = threading.Lock()

    # Load union of threads needing Process A or Process B for shared single-pass Phase 1 Gate
    with db_lock:
        conn = connect_wal(db_path)
        ensure_watchdog_v2_tables(conn)
        cur = conn.cursor()
        cur.execute(
            "SELECT thread_id FROM threads WHERE chat_id = ? "
            "ORDER BY start_timestamp ASC, start_date ASC, thread_id ASC;",
            (chat_id,),
        )
        ordered_tids = [r[0] for r in cur.fetchall()]
        done_a: set = set()
        done_b: set = set()
        if not force:
            for tid, pa, pb in cur.execute(
                "SELECT thread_id, process_a_done, process_b_done FROM watchdog_scan_progress WHERE chat_id = ?;",
                (chat_id,),
            ).fetchall():
                if pa:
                    done_a.add(tid)
                if pb:
                    done_b.add(tid)
        gate_items: List[Dict[str, Any]] = []
        need_a_tids: set = set()
        for tid in ordered_tids:
            need_a = tid not in done_a
            need_b = tid not in done_b
            if need_a:
                need_a_tids.add(tid)
            if need_a or need_b:
                gate_items.append({"thread_id": tid, "context": load_thread_with_chain_context(conn, tid)})
        conn.close()

    gate_map, phase1_gate_s = run_phase1_async_gate(
        gate_items, api_key, triage_model, decider, concurrency=max(12, int(concurrency))
    )
    a_hit_items = [
        it for it in gate_items
        if it["thread_id"] in need_a_tids
        and float((gate_map.get(it["thread_id"]) or {}).get("p_person", 0.0)) >= GATE_THRESHOLD
    ]
    proc_a_raw, phase2a_extract_s = run_phase2a_parallel_extract(
        a_hit_items,
        api_key,
        extraction_model,
        extractor,
        PROCESS_A_SYSTEM_PROMPT,
        PROCESS_A_SCHEMA,
        concurrency=max(1, int(concurrency)),
    )

    stop_event_a = threading.Event() if pause_on_escalation else None
    with ThreadPoolExecutor(max_workers=2) as pair_pool:
        fut_a = pair_pool.submit(
            run_process_a_chronological,
            db_path,
            chat_id,
            api_key,
            triage_model,
            extraction_model,
            force=force,
            pause_on_escalation=pause_on_escalation,
            stop_event=stop_event_a,
            db_lock=db_lock,
            decisions_fn=decisions_fn,
            extract_fn=extract_fn,
            concurrency=concurrency,
            prefetched_gate=gate_map,
            prefetched_extractions=proc_a_raw,
        )
        fut_b = pair_pool.submit(
            run_process_b_identifiers,
            db_path,
            chat_id,
            api_key,
            triage_model,
            extraction_model,
            force=force,
            concurrency=max(6, min(int(concurrency), 10)),
            pause_on_escalation=False,
            stop_event=None,
            db_lock=db_lock,
            decisions_fn=decisions_fn,
            extract_fn=extract_fn,
            prefetched_gate=gate_map,
        )
        res_a = fut_a.result()
        res_b = fut_b.result()

    timings = {
        "phase1_gate_s": round(phase1_gate_s, 3),
        "phase2a_extract_s": round(phase2a_extract_s, 3),
        "stream_a_s": float(res_a.get("stream_a_s") or 0.0),
        "process_b_s": float(res_b.get("elapsed_s") or 0.0),
    }

    pending_esc = get_pending_escalations(db_path, chat_id)
    if pending_esc and pause_on_escalation:
        timings["total_s"] = round(time.perf_counter() - t_total0, 3)
        log_progress(
            f"[Watchdog Timings] gate={timings['phase1_gate_s']}s, p2a={timings['phase2a_extract_s']}s, "
            f"stream_a={timings['stream_a_s']}s, proc_b={timings['process_b_s']}s, total={timings['total_s']}s"
        )
        return {
            "status": "ESCALATION_REQUIRED",
            "chat_id": chat_id,
            "pending_escalations": pending_esc,
            "process_a": res_a,
            "process_b": res_b,
            "timings": timings,
        }

    t_norm0 = time.perf_counter()
    norm_res = normalize_watchdog_outputs(
        db_path=db_path,
        chat_id=chat_id,
        api_key=api_key,
        normalization_model=norm_model,
        normalize_fn=normalize_fn,
    )
    timings["norm_s"] = round(time.perf_counter() - t_norm0, 3)
    timings["total_s"] = round(time.perf_counter() - t_total0, 3)
    log_progress(
        f"[Watchdog Timings] gate={timings['phase1_gate_s']}s, p2a={timings['phase2a_extract_s']}s, "
        f"stream_a={timings['stream_a_s']}s, proc_b={timings['process_b_s']}s, "
        f"norm={timings['norm_s']}s, total={timings['total_s']}s"
    )
    if defer_staging:
        return {
            "status": "READY_FOR_AUDIT",
            "chat_id": chat_id,
            "pending_escalations": pending_esc,
            "process_a": res_a,
            "process_b": res_b,
            "normalization": norm_res,
            "timings": timings,
        }

    stage_res = prepare_staging_from_watchdog(
        db_path=db_path,
        chat_id=chat_id,
        api_key=api_key,
        triage_model=triage_model,
        concurrency=concurrency,
        decisions_fn=decisions_fn,
    )
    timings["total_s"] = round(time.perf_counter() - t_total0, 3)
    return {
        "status": "COMPLETED",
        "chat_id": chat_id,
        "pending_escalations": pending_esc,
        "process_a": res_a,
        "process_b": res_b,
        "normalization": norm_res,
        "staging": stage_res,
        "timings": timings,
    }
