"""Process A: Cached parallel Phase-1/2A Extract+Verify+Retry + Chronological Stream A with speculative lookahead."""

import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .clients import call_decisions_api, call_extraction_schema
from .escalations import queue_watchdog_escalation
from .online_merge import clean_sender_possessive, order_thread_people_universally
from .online_merge_fast import (
    SpeculativeMergePrefetcher,
    run_post_stream_recheck_parallel,
    run_post_stream_sys3_polish,
)
from .online_merge_runner import (
    OnlineMergeState,
    _record_suspected_links,
    finalize_online_merges,
    hydrate_known_people_vectors,
    load_online_merge_state,
    preembed_phase2a_extractions,
    resolve_thread_people_online,
)
from .people_store import (
    format_known_people_block,
    load_initial_known_people,
    persist_thread_a_results,
)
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
from .schema import (
    connect_wal,
    ensure_watchdog_v2_tables,
    load_thread_messages,
    load_thread_with_chain_context,
    log_progress,
    merge_unique_str_list,
    normalize_label,
)
from .system4_retry import call_system4_retry, load_system4_model
from .verification import (
    build_retry_state,
    extract_participant_norms,
    parse_process_a_extraction,
    resolve_evidence_msg_id,
    verify_process_a_extraction,
)

# Backward-compatible aliases for tests importing these helpers from process_a_people
_load_initial_known_people = load_initial_known_people
_format_known_people_block = format_known_people_block

PROCESS_A_SYSTEM_PROMPT = (
    "Extract all third-party human individuals mentioned in this dialogue, along with their role, "
    "semicolon-separated durable biographical/relational/behavioral traits (`descriptors`), and integer [#msg_id].\n"
    "Rules:\n"
    "1. STRICTLY EXCLUDE the chat participants themselves (message senders), bare pronouns, "
    "historical/legendary/fictional figures, celebrities/politicians, medications, apps, companies, "
    "one-off anonymous transactional bystanders (waiter, courier), and passive adjectives.\n"
    "2. OWNER ANCHORING: For ANY relational/role-based person without a proper name "
    "(ex, parent, sibling, friend, colleague, boss, doctor, suitor, etc.), ALWAYS attach the owner "
    "from the message sender prefix or context (e.g. '<Sender>'s ex', '<Sender>'s mom', '<Sender>'s colleague'), "
    "NEVER bare 'ex' or 'mom'.\n"
    "3. ATTRIBUTES: Extract ONLY durable/meaningful facts actually stated. FORBID ephemeral messenger states "
    "(typing, hasn't replied, made a status), meta-comments (mentioned by, talked with, detected correctly), "
    "and NEVER turn hypotheticals/speculation ('could be', 'might') into stated facts.\n"
    "4. CONTEXT ISOLATION: `MULTI-PART CHAIN CONTEXT` is disambiguation background ONLY — NEVER extract new people or attributes from it unless stated in `THREAD DIALOGUE`.\n"
    'If none are mentioned, return {"mentioned_people": []}.\n'
    'Respond ONLY as JSON: {"mentioned_people": [{"name": "...", "role": "...", "descriptors": "...", "msg_id": 123}]}.'
)

PROCESS_A_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "mentioned_people": {
            "type": "array",
            "description": "Unique third-party human individuals mentioned in THREAD DIALOGUE (one entry per distinct person; exclude the two chat participants).",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Person name or owner-anchored relational label (e.g. <Sender>'s mom, Alex, third sister, US guy)"},
                    "role": {"type": "string", "description": "Concise relationship/role (e.g. mother, friend, sibling, colleague)"},
                    "descriptors": {
                        "type": "string",
                        "description": "Semicolon-separated durable adjectives, titles, nationality, profession, age, location, or traits explicitly stated about this person (or empty string if none)",
                    },
                    "msg_id": {"type": "integer", "description": "First integer message ID from [#ID] where this person or trait is mentioned (or 0 if unsure)"},
                },
                "required": ["name", "role", "descriptors", "msg_id"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["mentioned_people"],
    "additionalProperties": False,
}


def run_process_a_chronological(
    db_path: str,
    chat_id: str,
    api_key: str,
    triage_model: str,
    extraction_model: str,
    force: bool = False,
    pause_on_escalation: bool = False,
    stop_event: Optional[threading.Event] = None,
    db_lock: Optional[threading.Lock] = None,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    extract_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    retry_fn: Optional[Callable[[str, str, str], Dict[str, Any]]] = None,
    online_merge: Optional[bool] = None,
    embed_fn: Optional[Callable[..., List[List[float]]]] = None,
    sys3_fn: Optional[Callable[..., str]] = None,
    concurrency: int = 10,
    prefetched_gate: Optional[Dict[str, Dict[str, float]]] = None,
    prefetched_extractions: Optional[Dict[str, Dict[str, Any]]] = None,
    prefetched_verified_map: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    prefetched_thread_contexts: Optional[List[Dict[str, Any]]] = None,
    prefetched_global_pnorms: Optional[Set[str]] = None,
    prefetched_done_count: int = 0,
    prefetched_stats: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run cached parallel Phase-1/2A Extract+Verify+Retry + uninterrupted chronological Stream A."""
    decider = decisions_fn or call_decisions_api
    extractor = extract_fn or call_extraction_schema
    use_sys4 = retry_fn is not None or extract_fn is None
    sys4_model = load_system4_model() if (retry_fn is None and extract_fn is None) else ""
    use_online = (decisions_fn is None and extract_fn is None) if online_merge is None else bool(online_merge)
    lock = db_lock or threading.Lock()
    om_state: Optional[OnlineMergeState] = None

    with lock:
        conn = connect_wal(db_path)
        ensure_watchdog_v2_tables(conn)
        if force and prefetched_verified_map is None:
            clear_preflight_cache(conn, chat_id)
            conn.commit()
        known = load_initial_known_people(conn, chat_id)
        if use_online:
            om_state = load_online_merge_state(conn, chat_id)
            om_state.known_people = known
            hydrate_known_people_vectors(om_state, api_key, embed_fn=embed_fn)
        cached_pf = load_preflight_cache(conn, chat_id) if (use_online and prefetched_verified_map is None) else {}
        if prefetched_thread_contexts is not None and prefetched_global_pnorms is not None:
            thread_contexts = list(prefetched_thread_contexts)
            global_part_norms = set(prefetched_global_pnorms)
            done_tids_count = int(prefetched_done_count)
        else:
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
            done_tids: Set[str] = set()
            if not force:
                if "content_hash" in t_cols:
                    cur.execute(
                        "SELECT wsp.thread_id FROM watchdog_scan_progress wsp "
                        "JOIN threads t ON wsp.thread_id = t.thread_id AND wsp.chat_id = t.chat_id "
                        "WHERE wsp.chat_id = ? AND wsp.process_a_done = 1 "
                        "AND (wsp.content_hash = '' OR wsp.content_hash = COALESCE(t.content_hash, ''));",
                        (chat_id,),
                    )
                else:
                    cur.execute("SELECT thread_id FROM watchdog_scan_progress WHERE chat_id = ? AND process_a_done = 1;", (chat_id,))
                done_tids = {r[0] for r in cur.fetchall()}
            done_tids_count = len(done_tids)
            thread_contexts = []
            for tid, anchor_id, start_date, participants, chash in all_threads:
                if tid in done_tids:
                    continue
                thread_contexts.append({
                    "thread_id": tid,
                    "anchor_id": anchor_id,
                    "start_date": str(start_date or ""),
                    "content_hash": str(chash or ""),
                    "participant_norms": extract_participant_norms(str(participants or "")) | global_part_norms,
                    "context": load_thread_with_chain_context(conn, tid),
                    "messages": load_thread_messages(conn, chat_id, tid),
                })
        conn.close()

    total_todo = len(thread_contexts)
    gate_s = 0.0
    extract_s = 0.0
    if prefetched_gate is not None:
        gate_map = prefetched_gate
    else:
        cached_gate = {
            tid: ent["gate"] for tid, ent in cached_pf.items() if isinstance(ent.get("gate"), dict)
        }
        gate_map, gate_s = run_phase1_async_gate(
            thread_contexts, api_key, triage_model, decider,
            concurrency=max(12, int(concurrency)), cached_gate=cached_gate,
        )
        if use_online and gate_map:
            with lock:
                wconn = connect_wal(db_path)
                save_gate_cache_batch(wconn, chat_id, gate_map, datetime.now(timezone.utc).isoformat())
                wconn.commit()
                wconn.close()

    hit_contexts = [
        it for it in thread_contexts if float((gate_map.get(it["thread_id"]) or {}).get("p_person", 0.0)) >= GATE_THRESHOLD
    ]

    extracted_calls = 0
    retries_triggered = 0
    auto_pruned_count = 0
    escalations_queued = 0
    verified_map: Optional[Dict[str, List[Dict[str, Any]]]] = None
    raw_extractions: Dict[str, Dict[str, Any]] = {}

    if use_online:
        if prefetched_verified_map is not None:
            verified_map = prefetched_verified_map
            pstats = prefetched_stats or {}
            extracted_calls = int(pstats.get("extraction_calls") or 0)
            retries_triggered = int(pstats.get("retries_triggered") or 0)
            auto_pruned_count = int(pstats.get("auto_pruned") or 0)
            escalations_queued = int(pstats.get("escalations_queued") or 0)
            extract_s = float(pstats.get("elapsed_s") or 0.0)
        else:
            p2a = run_phase2a_parallel_extract_and_verify(
                db_path, chat_id, hit_contexts, gate_map, api_key, triage_model, extraction_model,
                decider, extractor, PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA,
                use_sys4=use_sys4, sys4_model=sys4_model, retry_fn=retry_fn,
                concurrency=max(1, int(concurrency)), db_lock=lock,
                cached_preflight=cached_pf, prefetched_extractions=prefetched_extractions,
            )
            verified_map = p2a["verified_map"]
            extracted_calls = int(p2a["extraction_calls"])
            retries_triggered = int(p2a["retries_triggered"])
            auto_pruned_count = int(p2a["auto_pruned"])
            escalations_queued = int(p2a["escalations_queued"])
            extract_s = float(p2a["elapsed_s"])
            if pause_on_escalation and p2a["escalated_tids"]:
                if stop_event is not None:
                    stop_event.set()
                return {
                    "threads_scanned": 0, "threads_skipped_cached": done_tids_count,
                    "extraction_calls": extracted_calls, "retries_triggered": retries_triggered,
                    "auto_pruned": auto_pruned_count, "escalations_queued": escalations_queued,
                    "paused_for_escalation": True, "new_people_discovered": 0, "attribute_updates": 0,
                    "known_people_total": len(known), "phase1_gate_s": round(gate_s, 3),
                    "phase2a_extract_s": round(extract_s, 3), "stream_a_s": 0.0,
                }
        if om_state is not None and verified_map:
            preembed_phase2a_extractions(om_state, verified_map, global_part_norms, api_key, embed_fn=embed_fn)
    else:
        if prefetched_extractions is not None:
            raw_extractions = prefetched_extractions
            extracted_calls = sum(1 for it in hit_contexts if it["thread_id"] in raw_extractions)
        else:
            raw_extractions, extract_s = run_phase2a_parallel_extract(
                hit_contexts, api_key, extraction_model, extractor,
                PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA, concurrency=max(1, int(concurrency)),
            )
            extracted_calls = len(hit_contexts)

    t_stream0 = time.perf_counter()
    scanned = 0
    new_people_count = 0
    attr_updates_count = 0
    paused_for_escalation = False
    log_progress(
        f"[Watchdog A] Starting chronological Stream A: {total_todo} thread(s) ({len(hit_contexts)} hits, {done_tids_count} cached)..."
    )

    skipped_batch: List[Tuple[str, str]] = []

    def _flush_skipped(conn_w: Any, ts_iso: str) -> None:
        if not skipped_batch:
            return
        conn_w.executemany(
            "INSERT INTO watchdog_scan_progress (chat_id, thread_id, process_a_done, process_b_done, content_hash, updated_at) "
            "VALUES (?, ?, 1, 0, ?, ?) ON CONFLICT(chat_id, thread_id) DO UPDATE SET "
            "process_a_done = 1, content_hash = excluded.content_hash, updated_at = excluded.updated_at;",
            [(chat_id, stid, schash, ts_iso) for stid, schash in skipped_batch],
        )
        skipped_batch.clear()

    # Prepare deterministic lookahead queue for online Stream A
    prefetcher: Optional[SpeculativeMergePrefetcher] = None
    upcoming_hit_list: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []
    upcoming_pos: Dict[str, int] = {}
    if use_online and om_state is not None and verified_map is not None:
        for it in thread_contexts:
            vt = verified_map.get(it["thread_id"])
            if vt:
                upcoming_pos[it["thread_id"]] = len(upcoming_hit_list)
                upcoming_hit_list.append((it, vt))
        prefetcher = SpeculativeMergePrefetcher(
            om_state, api_key, triage_model, decider_fn=decider,
            max_workers=min(4, max(1, int(concurrency))), window=3,
        )

    try:
        for idx, item in enumerate(thread_contexts, 1):
            if stop_event is not None and stop_event.is_set():
                paused_for_escalation = True
                break
            tid = item["thread_id"]
            tmsgs = item["messages"]
            gscores = gate_map.get(tid) or {}
            p_new = float(gscores.get("p_person", 0.0))
            now_iso = datetime.now(timezone.utc).isoformat()

            if p_new < GATE_THRESHOLD:
                skipped_batch.append((tid, str(item.get("content_hash") or "")))
                scanned += 1
                if idx % 25 == 0 or idx == total_todo:
                    with lock:
                        wconn = connect_wal(db_path)
                        _flush_skipped(wconn, now_iso)
                        wconn.commit()
                        wconn.close()
                    log_progress(
                        f"[Watchdog A {idx}/{total_todo}] scanned={scanned}/{total_todo} | "
                        f"extract_calls={extracted_calls} | known={len(known)}"
                    )
                continue

            parsed_new: List[Dict[str, Any]] = []
            parsed_upd: List[Dict[str, Any]] = []
            escalated_this_thread = False

            if use_online and verified_map is not None:
                if tid not in verified_map:
                    # Unresolved escalated thread when pause_on_escalation=False: skip without marking done
                    scanned += 1
                    continue
                parsed_new = verified_map[tid]
                if prefetcher is not None and tid in upcoming_pos:
                    pos = upcoming_pos[tid]
                    prefetcher.prefetch_upcoming(upcoming_hit_list[pos + 1 : pos + 1 + prefetcher.window])
            else:
                res1 = raw_extractions.get(tid)
                if res1 is None:
                    extracted_calls += 1
                    res1 = extractor(
                        item["context"], PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA,
                        "watchdog_process_a_people", api_key, extraction_model,
                    )
                known_block = format_known_people_block(known)
                verify_state = f"KNOWN PEOPLE SO FAR:\n{known_block}\n\n{item['context']}"
                parsed_new, parsed_upd = parse_process_a_extraction(
                    res1, known, item["participant_norms"], split_known=True
                )
                if parsed_new or parsed_upd or p_new >= 0.65:
                    v1 = verify_process_a_extraction(
                        verify_state, p_new, 0.0, parsed_new, parsed_upd, set(known.keys()), api_key, triage_model, decider
                    )
                    if v1["passed"]:
                        parsed_new, parsed_upd = v1["kept_new"], v1["kept_upd"]
                        auto_pruned_count += len(v1["dropped"])
                    else:
                        retries_triggered += 1
                        extracted_calls += 1
                        retry_ctx = build_retry_state(item["context"], res1, [*v1["failures"], *v1["dropped"]])
                        res2 = (
                            retry_fn(retry_ctx, api_key, sys4_model)
                            if retry_fn is not None
                            else extractor(
                                retry_ctx, PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA,
                                "watchdog_process_a_people", api_key, extraction_model,
                            )
                        )
                        parsed_new, parsed_upd = parse_process_a_extraction(
                            res2, known, item["participant_norms"], split_known=True
                        )
                        v2 = verify_process_a_extraction(
                            verify_state, p_new, 0.0, parsed_new, parsed_upd, set(known.keys()), api_key, triage_model, decider
                        )
                        if v2["passed"]:
                            parsed_new, parsed_upd = v2["kept_new"], v2["kept_upd"]
                            auto_pruned_count += len(v2["dropped"])
                        else:
                            escalated_this_thread = True
                            escalations_queued += 1
                            fail_notes = [*v2["failures"], *v2["dropped"]]
                            with lock:
                                wconn = connect_wal(db_path)
                                _flush_skipped(wconn, now_iso)
                                queue_watchdog_escalation(
                                    wconn, chat_id, "A", tid, {"has_person_or_attr": round(p_new, 4)},
                                    known_block, res1, res2, fail_notes,
                                )
                                wconn.commit()
                                wconn.close()
                            if pause_on_escalation:
                                paused_for_escalation = True
                                if stop_event is not None:
                                    stop_event.set()
                                break

            if escalated_this_thread:
                scanned += 1
                continue

            if use_online and om_state is not None and parsed_new:
                ordered_new = resolve_thread_people_online(
                    om_state, item, parsed_new, api_key, triage_model,
                    decider_fn=decider, embed_fn=embed_fn, sys3_fn=sys3_fn, prefetcher=prefetcher,
                    defer_sys3=True, async_embeds=True,
                )
            else:
                ordered_new = order_thread_people_universally(parsed_new, item["participant_norms"])

            with lock:
                wconn = connect_wal(db_path)
                _flush_skipped(wconn, now_iso)
                d_new, d_upd = persist_thread_a_results(
                    wconn, chat_id, tid, item["anchor_id"], tmsgs, ordered_new, parsed_upd,
                    known, now_iso, clean_sender_possessive, resolve_evidence_msg_id,
                    content_hash=str(item.get("content_hash") or ""),
                )
                new_people_count += d_new
                attr_updates_count += d_upd
                wconn.commit()
                wconn.close()
            scanned += 1
            if ordered_new or parsed_upd:
                names_prev = ", ".join(
                    [*(str(p.get("name") or "") for p in ordered_new), *(str(u.get("target_name") or "") for u in parsed_upd)]
                )[:80]
                log_progress(
                    f"[Watchdog A {idx}/{total_todo}] {tid} | p_gate={p_new:.2f} "
                    f"-> +{len(ordered_new)} mentions, +{len(parsed_upd)} attrs ({names_prev}) | known={len(known)}"
                )
            elif idx % 25 == 0 or idx == total_todo:
                log_progress(
                    f"[Watchdog A {idx}/{total_todo}] scanned={scanned}/{total_todo} | "
                    f"extract_calls={extracted_calls} | known={len(known)}"
                )
    finally:
        if prefetcher is not None:
            if prefetcher.submitted > 0:
                log_progress(
                    f"[Watchdog A] Speculative lookahead: hits={prefetcher.hits}, "
                    f"misses={prefetcher.misses}, submitted={prefetcher.submitted}"
                )
            prefetcher.close()

    if skipped_batch:
        with lock:
            wconn = connect_wal(db_path)
            _flush_skipped(wconn, datetime.now(timezone.utc).isoformat())
            wconn.commit()
            wconn.close()

    if use_online and om_state is not None:
        om_state.drain_bg_profile_embeds()
        renames = run_post_stream_sys3_polish(
            om_state, global_part_norms, api_key, embed_fn=embed_fn, sys3_fn=sys3_fn, concurrency=max(15, int(concurrency))
        )
        run_post_stream_recheck_parallel(
            om_state, global_part_norms, api_key, triage_model,
            decider_fn=decider, record_links_fn=_record_suspected_links, concurrency=max(12, int(concurrency)),
        )
        with lock:
            wconn = connect_wal(db_path)
            finalize_online_merges(wconn, chat_id, om_state, datetime.now(timezone.utc).isoformat(), renames=renames, api_key=api_key, triage_model=triage_model, decider_fn=decider)
            wconn.commit()
            wconn.close()

    stream_a_s = time.perf_counter() - t_stream0
    log_progress(
        f"[Watchdog A] {'Paused for escalation' if paused_for_escalation else 'Done'}: "
        f"scanned={scanned}, extract_calls={extracted_calls}, retries={retries_triggered}, "
        f"escalations={escalations_queued}, new_people={new_people_count}, attr_updates={attr_updates_count}, "
        f"known_total={len(known)} | stream_a={stream_a_s:.2f}s"
    )
    return {
        "threads_scanned": scanned, "threads_skipped_cached": done_tids_count,
        "extraction_calls": extracted_calls, "retries_triggered": retries_triggered,
        "auto_pruned": auto_pruned_count, "escalations_queued": escalations_queued,
        "paused_for_escalation": paused_for_escalation, "new_people_discovered": new_people_count,
        "attribute_updates": attr_updates_count, "known_people_total": len(known),
        "phase1_gate_s": round(gate_s, 3), "phase2a_extract_s": round(extract_s, 3), "stream_a_s": round(stream_a_s, 3),
    }
