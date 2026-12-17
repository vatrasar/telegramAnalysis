"""Concurrent Process A + B runner, SQLite-cached parallel preflight, System-1 noise filter, and staging prep."""

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set

from query_engine.entities import ensure_entities_tables, merge_source_labels
from query_engine.staging_entities import ensure_staging_tables, stage_entity

from .clients import (
    call_decisions_api, call_extraction_schema, extract_noul_prob,
    load_normalization_model, load_watchdog_fast_model, load_watchdog_models,
)
from .escalations import get_pending_escalations
from .identifier_normalizer import normalize_watchdog_outputs
from .online_merge import token_bag
from .preflight_parallel import (
    GATE_THRESHOLD,
    clear_preflight_cache,
    load_chat_global_participant_norms,
    load_preflight_cache,
    run_phase1_async_gate,
    run_phase2a_parallel_extract,
    run_phase2a_parallel_extract_and_verify,
    save_gate_cache_batch,
)
from .process_a_people import PROCESS_A_SCHEMA, PROCESS_A_SYSTEM_PROMPT, run_process_a_chronological
from .process_b_identifiers import run_process_b_identifiers
from .schema import (
    connect_wal,
    ensure_watchdog_v2_tables,
    load_json_list,
    load_thread_messages,
    load_thread_with_chain_context,
    log_progress,
    normalize_label,
)
from .system4_retry import load_system4_model
from .verification import extract_participant_norms


def _screen_candidate_system1(
    row: Dict[str, Any],
    api_key: str,
    model: str,
    decider: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    attrs_str = ", ".join(row["attributes"])
    quotes = row.get("quotes") or []
    peers = row.get("homonym_peers") or []
    extra_lines = []
    if quotes:
        extra_lines.append(f"- Quotes: {' || '.join(quotes[:2])}")
    if peers:
        extra_lines.append(f"- Homonym collision with other chat entities: {', '.join(peers[:3])}")
    extra_block = ("\n" + "\n".join(extra_lines)) if extra_lines else ""
    state = (
        f"CANDIDATE PERSON:\n"
        f"- Name/Label: {row['name']}\n"
        f"- Role: {row['role'] or 'unspecified'}\n"
        f"- Attributes: {attrs_str or 'none'}\n"
        f"- Seen in {len(row['seen_threads'])} thread(s){extra_block}"
    )
    questions = {
        "is_valid_relational_person": {
            "type": "noul",
            "instructions": (
                "Is this candidate a real non-celebrity human individual (personal, familial, romantic, social, "
                "medical, or professional acquaintance/contact, OR a specific local person/distinct homonym "
                "needed for chat disambiguation)? Answer NO ONLY for global celebrities, politicians, "
                "historical/fictional characters, apps, medications, organizations, or anonymous one-off "
                "transactional bystanders (waiter, courier, uber driver)."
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

    from .incremental_sync import build_chat_entity_alias_map, sync_watchdog_updates_to_chat_entities
    alias_map = build_chat_entity_alias_map(conn, chat_id)
    cur.execute(
        "SELECT LOWER(name_or_alias) FROM chat_entities "
        "WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected';",
        (chat_id,),
    )
    existing_entities = {normalize_label(r[0]) for r in cur.fetchall() if r[0]} | set(alias_map.keys())

    cur.execute(
        "SELECT LOWER(proposed_name) FROM staging_entities WHERE chat_id = ? AND status = 'pending';",
        (chat_id,),
    )
    pending_staging = {normalize_label(r[0]) for r in cur.fetchall() if r[0]}

    cur.execute(
        "SELECT person_id, name_or_alias, norm_key, role, attributes_json, first_thread_id, first_msg_id, seen_threads_json, quotes_json, "
        "COALESCE(possible_same_as_json, '[]') "
        "FROM watchdog_extracted_people WHERE chat_id = ? AND status = 'raw' "
        "AND COALESCE(audit_status, 'pending') != 'rejected';",
        (chat_id,),
    )
    raw_rows = cur.fetchall()
    conn.close()

    token_owners: Dict[str, Set[str]] = {}
    for ename in existing_entities:
        for tok in token_bag(ename):
            if len(tok) >= 3:
                token_owners.setdefault(tok, set()).add(ename)
    for _, name, _, _, _, _, _, _, _, _ in raw_rows:
        for tok in token_bag(str(name or "")):
            if len(tok) >= 3:
                token_owners.setdefault(tok, set()).add(str(name or ""))

    to_screen: List[Dict[str, Any]] = []
    already_known_ids: List[int] = []
    for pid, name, nk, role, attrs_raw, first_tid, first_mid, seen_raw, quotes_raw, links_raw in raw_rows:
        norm_k = nk or normalize_label(name)
        if norm_k in existing_entities or norm_k in pending_staging:
            already_known_ids.append(pid)
            continue
        quotes_full = load_json_list(quotes_raw)[:5]
        anchor_ids: List[int] = []
        if first_mid is not None:
            try:
                anchor_ids.append(int(first_mid))
            except (TypeError, ValueError):
                pass
        for q_entry in quotes_full:
            for m_str in re.findall(r"#(\d+)\b", str(q_entry)):
                m_int = int(m_str)
                if m_int not in anchor_ids:
                    anchor_ids.append(m_int)
        peers = sorted({
            owner
            for tok in token_bag(str(name or ""))
            if len(tok) >= 3
            for owner in token_owners.get(tok, ())
            if normalize_label(owner) != norm_k
        })
        to_screen.append({
            "person_id": pid,
            "name": name,
            "norm_key": norm_k,
            "role": role or "",
            "attributes": load_json_list(attrs_raw),
            "first_thread_id": first_tid or "",
            "anchors": ", ".join(f"#{mid}" for mid in anchor_ids[:5]) if anchor_ids else None,
            "seen_threads": load_json_list(seen_raw),
            "quotes": load_json_list(quotes_raw)[:2],
            "quotes_full": quotes_full,
            "possible_same_as_json": links_raw or "[]",
            "homonym_peers": peers,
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
            f"UPDATE watchdog_extracted_people SET status = 'already_known', needs_sync = 1, updated_at = ? "
            f"WHERE person_id IN ({ph});",
            [now_iso, *already_known_ids],
        )
    sync_res = sync_watchdog_updates_to_chat_entities(wconn, chat_id, now_iso)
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
            possible_same_as_json=item["possible_same_as_json"],
            quotes_json=json.dumps(item["quotes_full"], ensure_ascii=False),
            seen_threads_json=json.dumps(item["seen_threads"], ensure_ascii=False),
            anchors=item.get("anchors"),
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
        "raw_candidates": len(raw_rows), "already_known_skipped": len(already_known_ids),
        "entities_enriched": sync_res["entities_enriched"],
        "filtered_noise": filtered_noise, "staged_for_reconciler": staged_count,
    }


def run_watchdog_scan_v2(
    db_path: str,
    chat_id: str,
    force: bool = False,
    concurrency: int = 16,
    pause_on_escalation: bool = False,
    defer_staging: bool = False,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    extract_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    normalize_fn: Optional[Callable[[List[str], str, str, str], Dict[str, str]]] = None,
    online_merge: Optional[bool] = None,
    retry_fn: Optional[Callable[[str, str, str], Dict[str, Any]]] = None,
    embed_fn: Optional[Callable[..., List[List[float]]]] = None,
    sys3_fn: Optional[Callable[..., str]] = None,
) -> Dict[str, Any]:
    """Run SQLite-cached Phase-1 Gate, concurrent (Phase-2A Extract+Verify+Retry || Process B), Stream A, and normalization."""
    t_total0 = time.perf_counter()
    api_key, triage_model, extraction_model = load_watchdog_models()
    triage_fast_model = load_watchdog_fast_model(triage_model)
    if normalize_fn is None:
        _, norm_model = load_normalization_model()
    else:
        norm_model = "injected-normalizer"
    use_online = (decisions_fn is None and extract_fn is None) if online_merge is None else bool(online_merge)
    use_sys4 = retry_fn is not None or extract_fn is None
    sys4_model = load_system4_model() if (use_online and retry_fn is None and extract_fn is None) else ""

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

    # Load all pending thread contexts, messages, and persisted preflight cache ONCE
    with db_lock:
        conn = connect_wal(db_path)
        ensure_watchdog_v2_tables(conn)
        if force:
            clear_preflight_cache(conn, chat_id)
            conn.commit()
        cached_pf = load_preflight_cache(conn, chat_id) if use_online else {}
        cur = conn.cursor()
        t_cols = {c[1] for c in cur.execute("PRAGMA table_info(threads);").fetchall()}
        chash_sel = "COALESCE(content_hash, '')" if "content_hash" in t_cols else "''"
        cur.execute(
            f"SELECT thread_id, anchor_message_id, start_date, participants, {chash_sel} FROM threads "
            "WHERE chat_id = ? ORDER BY start_timestamp ASC, start_date ASC, thread_id ASC;",
            (chat_id,),
        )
        all_threads = cur.fetchall()
        global_part_norms = load_chat_global_participant_norms(conn, chat_id, [r[:4] for r in all_threads])
        done_a: Set[str] = set()
        done_b: Set[str] = set()
        if not force:
            thash_by_tid = {r[0]: str(r[4] or "") for r in all_threads}
            for tid, pa, pb, whash in cur.execute(
                "SELECT thread_id, process_a_done, process_b_done, COALESCE(content_hash, '') FROM watchdog_scan_progress WHERE chat_id = ?;",
                (chat_id,),
            ).fetchall():
                if pa and (whash == "" or whash == thash_by_tid.get(tid, "")):
                    done_a.add(tid)
                if pb:
                    done_b.add(tid)

        gate_items: List[Dict[str, Any]] = []
        a_contexts: List[Dict[str, Any]] = []
        b_work_items: List[tuple] = []
        for tid, anchor_id, start_date, participants, chash in all_threads:
            need_a = tid not in done_a
            need_b = tid not in done_b
            if not (need_a or need_b):
                continue
            ctx = load_thread_with_chain_context(conn, tid)
            tmsgs = load_thread_messages(conn, chat_id, tid)
            pnorms = extract_participant_norms(str(participants or "")) | global_part_norms
            gate_items.append({"thread_id": tid, "context": ctx})
            if need_a:
                a_contexts.append({
                    "thread_id": tid, "anchor_id": anchor_id, "start_date": str(start_date or ""),
                    "content_hash": str(chash or ""), "participant_norms": pnorms, "context": ctx, "messages": tmsgs,
                })
            if need_b:
                b_work_items.append((tid, ctx, tmsgs, pnorms))
        conn.close()

    cached_gate = {
        tid: ent["gate"] for tid, ent in cached_pf.items() if isinstance(ent.get("gate"), dict)
    }
    gate_map, phase1_gate_s = run_phase1_async_gate(
        gate_items, api_key, triage_fast_model, decider,
        concurrency=max(16, int(concurrency)), cached_gate=cached_gate,
    )
    if use_online and gate_map:
        with db_lock:
            wconn = connect_wal(db_path)
            save_gate_cache_batch(wconn, chat_id, gate_map, datetime.now(timezone.utc).isoformat())
            wconn.commit()
            wconn.close()

    a_hit_contexts = [
        it for it in a_contexts if float((gate_map.get(it["thread_id"]) or {}).get("p_person", 0.0)) >= GATE_THRESHOLD
    ]

    if use_online:
        # Run stateless Phase 2A (Extract+Verify+Sys4 Retry); Process B removed in favor of Process A + Wave Consolidation
        p2a_res = run_phase2a_parallel_extract_and_verify(
            db_path, chat_id, a_hit_contexts, gate_map, api_key, triage_fast_model, extraction_model,
            decider, extractor, PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA,
            use_sys4=use_sys4, sys4_model=sys4_model, retry_fn=retry_fn,
            concurrency=max(1, int(concurrency)), db_lock=db_lock, cached_preflight=cached_pf,
        )
        res_b: Dict[str, Any] = {"threads_scanned": 0, "identifiers_touched": 0, "elapsed_s": 0.0, "disabled": True}

        phase2a_extract_s = float(p2a_res["elapsed_s"])
        pending_esc = get_pending_escalations(db_path, chat_id)
        if pending_esc and pause_on_escalation:
            timings = {
                "phase1_gate_s": round(phase1_gate_s, 3),
                "phase2a_extract_verify_s": round(phase2a_extract_verify_s := phase2a_extract_s, 3),
                "stream_a_s": 0.0,
                "process_b_s": 0.0,
                "total_s": round(time.perf_counter() - t_total0, 3),
            }
            log_progress(
                f"[Watchdog Timings] gate={timings['phase1_gate_s']}s, p2a_ver={timings['phase2a_extract_verify_s']}s, "
                f"paused_before_stream_a (pending_esc={len(pending_esc)}), total={timings['total_s']}s"
            )
            return {
                "status": "ESCALATION_REQUIRED",
                "chat_id": chat_id,
                "pending_escalations": pending_esc,
                "process_a": {
                    "threads_scanned": 0,
                    "threads_skipped_cached": len(done_a),
                    "extraction_calls": p2a_res["extraction_calls"],
                    "retries_triggered": p2a_res["retries_triggered"],
                    "escalations_queued": p2a_res["escalations_queued"],
                    "paused_for_escalation": True,
                },
                "process_b": res_b,
                "timings": timings,
            }

        res_a = run_process_a_chronological(
            db_path, chat_id, api_key, triage_model, extraction_model,
            force=force, pause_on_escalation=False, db_lock=db_lock,
            decisions_fn=decisions_fn, extract_fn=extract_fn, retry_fn=retry_fn,
            online_merge=True, embed_fn=embed_fn, sys3_fn=sys3_fn, concurrency=concurrency,
            prefetched_gate=gate_map, prefetched_verified_map=p2a_res["verified_map"],
            prefetched_thread_contexts=a_contexts, prefetched_global_pnorms=global_part_norms,
            prefetched_done_count=len(done_a), prefetched_stats=p2a_res,
        )
    else:
        proc_a_raw, phase2a_extract_s = run_phase2a_parallel_extract(
            a_hit_contexts, api_key, extraction_model, extractor,
            PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA, concurrency=max(1, int(concurrency)),
        )
        stop_event_a = threading.Event() if pause_on_escalation else None
        res_a = run_process_a_chronological(
            db_path, chat_id, api_key, triage_model, extraction_model,
            force=force, pause_on_escalation=pause_on_escalation, stop_event=stop_event_a, db_lock=db_lock,
            decisions_fn=decisions_fn, extract_fn=extract_fn, online_merge=False,
            concurrency=concurrency, prefetched_gate=gate_map, prefetched_extractions=proc_a_raw,
            prefetched_thread_contexts=a_contexts, prefetched_global_pnorms=global_part_norms,
            prefetched_done_count=len(done_a),
        )
        res_b = {"threads_scanned": 0, "identifiers_touched": 0, "elapsed_s": 0.0, "disabled": True}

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
        triage_model=triage_fast_model,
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
