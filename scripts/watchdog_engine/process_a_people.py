"""Process A: Parallel Phase-1/2A preflight + Chronological Stream A with System-4 Retry & online merge."""

import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set

from .clients import call_decisions_api, call_extraction_schema
from .escalations import queue_watchdog_escalation
from .online_merge import clean_sender_possessive, order_thread_people_universally
from .online_merge_runner import (
    OnlineMergeState,
    finalize_online_merges,
    hydrate_known_people_vectors,
    load_online_merge_state,
    preembed_phase2a_extractions,
    resolve_thread_people_online,
)
from .people_store import (
    format_known_people_block,
    load_initial_known_people,
    record_attr_evidence,
    upsert_extracted_person,
)
from .preflight_parallel import (
    GATE_THRESHOLD,
    load_chat_global_participant_norms,
    run_phase1_async_gate,
    run_phase2a_parallel_extract,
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
    'If none are mentioned, return {"mentioned_people": []}.\n'
    "Respond strictly matching the JSON schema."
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
) -> Dict[str, Any]:
    """Run parallel Phase-1/2A preflight + chronological Stream A with System-1 verification & online merge."""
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
        known = load_initial_known_people(conn, chat_id)
        if use_online:
            om_state = load_online_merge_state(conn, chat_id)
            om_state.known_people = known
            hydrate_known_people_vectors(om_state, api_key, embed_fn=embed_fn)
        cur = conn.cursor()
        cur.execute(
            "SELECT thread_id, anchor_message_id, start_date, participants FROM threads WHERE chat_id = ? "
            "ORDER BY start_timestamp ASC, start_date ASC, thread_id ASC;",
            (chat_id,),
        )
        all_threads = cur.fetchall()
        global_part_norms = load_chat_global_participant_norms(conn, chat_id, all_threads)
        done_tids: Set[str] = set()
        if not force:
            cur.execute(
                "SELECT thread_id FROM watchdog_scan_progress WHERE chat_id = ? AND process_a_done = 1;",
                (chat_id,),
            )
            done_tids = {r[0] for r in cur.fetchall()}
        thread_contexts: List[Dict[str, Any]] = []
        for tid, anchor_id, start_date, participants in all_threads:
            if tid in done_tids:
                continue
            thread_contexts.append({
                "thread_id": tid,
                "anchor_id": anchor_id,
                "start_date": str(start_date or ""),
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
        gate_map, gate_s = run_phase1_async_gate(
            thread_contexts, api_key, triage_model, decider, concurrency=max(12, int(concurrency))
        )

    hit_contexts = [
        it for it in thread_contexts if float((gate_map.get(it["thread_id"]) or {}).get("p_person", 0.0)) >= GATE_THRESHOLD
    ]
    if prefetched_extractions is not None:
        raw_extractions = prefetched_extractions
    else:
        raw_extractions, extract_s = run_phase2a_parallel_extract(
            hit_contexts,
            api_key,
            extraction_model,
            extractor,
            PROCESS_A_SYSTEM_PROMPT,
            PROCESS_A_SCHEMA,
            concurrency=max(1, int(concurrency)),
        )

    if use_online and om_state is not None and raw_extractions:
        preembed_phase2a_extractions(om_state, raw_extractions, global_part_norms, api_key, embed_fn=embed_fn)

    t_stream0 = time.perf_counter()
    scanned = 0
    extracted_calls = len(hit_contexts) if prefetched_extractions is None else sum(
        1 for it in hit_contexts if it["thread_id"] in raw_extractions
    )
    new_people_count = 0
    attr_updates_count = 0
    retries_triggered = 0
    auto_pruned_count = 0
    escalations_queued = 0
    paused_for_escalation = False
    log_progress(
        f"[Watchdog A] Starting chronological Stream A: {total_todo} thread(s) ({len(hit_contexts)} hits, {len(done_tids)} cached)..."
    )

    skipped_batch: List[str] = []

    def _flush_skipped(conn_w: Any, ts_iso: str) -> None:
        if not skipped_batch:
            return
        conn_w.executemany(
            "INSERT INTO watchdog_scan_progress (chat_id, thread_id, process_a_done, process_b_done, updated_at) "
            "VALUES (?, ?, 1, 0, ?) "
            "ON CONFLICT(chat_id, thread_id) DO UPDATE SET process_a_done = 1, updated_at = excluded.updated_at;",
            [(chat_id, stid, ts_iso) for stid in skipped_batch],
        )
        skipped_batch.clear()

    for idx, item in enumerate(thread_contexts, 1):
        if stop_event is not None and stop_event.is_set():
            paused_for_escalation = True
            break
        tid = item["thread_id"]
        tmsgs = item["messages"]
        gscores = gate_map.get(tid) or {}
        p_new = float(gscores.get("p_person", 0.0))
        p_attr = 0.0
        now_iso = datetime.now(timezone.utc).isoformat()

        if p_new < GATE_THRESHOLD:
            skipped_batch.append(tid)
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

        res1 = raw_extractions.get(tid)
        if res1 is None:
            extracted_calls += 1
            res1 = extractor(
                item["context"], PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA, "watchdog_process_a_people", api_key, extraction_model
            )

        known_block = format_known_people_block(known)
        verify_state = f"THREAD DIALOGUE:\n{item['context']}" if use_online else f"KNOWN PEOPLE SO FAR:\n{known_block}\n\n{item['context']}"
        parsed_new, parsed_upd = parse_process_a_extraction(
            res1, known, item["participant_norms"], split_known=(not use_online)
        )
        escalated_this_thread = False

        if parsed_new or parsed_upd or p_new >= 0.65:
            v1 = verify_process_a_extraction(
                verify_state, p_new, p_attr, parsed_new, parsed_upd, set(known.keys()), api_key, triage_model, decider
            )
            if v1["passed"]:
                parsed_new = v1["kept_new"]
                parsed_upd = v1["kept_upd"]
                if v1["dropped"]:
                    auto_pruned_count += len(v1["dropped"])
                    log_progress(f"[Watchdog A {idx}/{total_todo}] {tid} auto-pruned: {', '.join(v1['dropped'][:6])}")
            else:
                retries_triggered += 1
                extracted_calls += 1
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
                        retry_ctx, PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA, "watchdog_process_a_people", api_key, extraction_model
                    )
                parsed_new, parsed_upd = parse_process_a_extraction(
                    res2, known, item["participant_norms"], split_known=(not use_online)
                )
                v2 = verify_process_a_extraction(
                    verify_state, p_new, p_attr, parsed_new, parsed_upd, set(known.keys()), api_key, triage_model, decider
                )
                if v2["passed"]:
                    parsed_new = v2["kept_new"]
                    parsed_upd = v2["kept_upd"]
                    if v2["dropped"]:
                        auto_pruned_count += len(v2["dropped"])
                        log_progress(f"[Watchdog A {idx}/{total_todo}] {tid} auto-pruned (retry): {', '.join(v2['dropped'][:6])}")
                else:
                    escalated_this_thread = True
                    escalations_queued += 1
                    fail_notes = [*v2["failures"], *v2["dropped"]]
                    with lock:
                        wconn = connect_wal(db_path)
                        _flush_skipped(wconn, now_iso)
                        esc_id = queue_watchdog_escalation(
                            wconn,
                            chat_id,
                            "A",
                            tid,
                            {"has_person_or_attr": round(p_new, 4)},
                            known_block,
                            res1,
                            res2,
                            fail_notes,
                        )
                        wconn.commit()
                        wconn.close()
                    log_progress(
                        f"[Watchdog A {idx}/{total_todo}] ESCALATION #{esc_id} queued on {tid}: {fail_notes}"
                    )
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
                om_state, item, parsed_new, api_key, triage_model, decider_fn=decider, embed_fn=embed_fn, sys3_fn=sys3_fn
            )
        else:
            ordered_new = order_thread_people_universally(parsed_new, item["participant_norms"])

        with lock:
            wconn = connect_wal(db_path)
            _flush_skipped(wconn, now_iso)
            for p in ordered_new:
                pname = clean_sender_possessive(str(p.get("name") or "").strip())
                prole = str(p.get("role") or "").strip()
                pattrs = [str(a).strip() for a in (p.get("attributes") or []) if str(a).strip()]
                nk = p.get("norm_key") or normalize_label(pname)
                old_nk = p.get("old_norm_key")
                if not nk:
                    continue
                if old_nk and old_nk != nk:
                    wconn.execute(
                        "UPDATE watchdog_extracted_people SET name_or_alias = ?, norm_key = ? WHERE chat_id = ? AND norm_key = ?;",
                        (pname, nk, chat_id, old_nk),
                    )
                    wconn.execute(
                        "UPDATE OR IGNORE watchdog_attribute_evidence SET person_norm_key = ? WHERE chat_id = ? AND person_norm_key = ?;",
                        (nk, chat_id, old_nk),
                    )
                pmid = resolve_evidence_msg_id(tmsgs, p.get("msg_id"), [pname, *pattrs], fallback_msg_id=item["anchor_id"])
                attr_probs = p.get("attr_probs") or {}
                upsert_extracted_person(
                    wconn, chat_id, pname, prole, pattrs, tid, pmid, now_iso,
                    system1_prob=p.get("system1_prob"),
                )
                for attr in pattrs:
                    amid = resolve_evidence_msg_id(tmsgs, p.get("msg_id"), [attr, pname], fallback_msg_id=pmid)
                    record_attr_evidence(
                        wconn, chat_id, nk, attr, tid, amid, now_iso,
                        system1_prob=attr_probs.get(attr),
                    )
                is_new_person = bool(p["_is_new"]) if "_is_new" in p else (nk not in known)
                if is_new_person:
                    new_people_count += 1
                elif p.get("_enriched"):
                    attr_updates_count += 1
                if nk not in known:
                    known[nk] = {"name": pname, "role": prole, "attributes": pattrs, "desc": ""}
                else:
                    known[nk]["attributes"] = merge_unique_str_list(known[nk]["attributes"], pattrs)

            for u in parsed_upd:
                tname = str(u.get("target_name") or "").strip()
                nattrs = [str(a).strip() for a in (u.get("new_attributes") or []) if str(a).strip()]
                nk = normalize_label(tname)
                if not nk or not nattrs or nk not in known:
                    continue
                known[nk]["attributes"] = merge_unique_str_list(known[nk]["attributes"], nattrs)
                attr_updates_count += 1
                uattr_probs = u.get("attr_probs") or {}
                upsert_extracted_person(wconn, chat_id, known[nk]["name"], "", nattrs, tid, item["anchor_id"], now_iso)
                for attr in nattrs:
                    amid = resolve_evidence_msg_id(tmsgs, u.get("msg_id"), [attr, tname], fallback_msg_id=item["anchor_id"])
                    record_attr_evidence(
                        wconn, chat_id, nk, attr, tid, amid, now_iso,
                        system1_prob=uattr_probs.get(attr),
                    )

            wconn.execute(
                "INSERT INTO watchdog_scan_progress (chat_id, thread_id, process_a_done, process_b_done, updated_at) "
                "VALUES (?, ?, 1, 0, ?) "
                "ON CONFLICT(chat_id, thread_id) DO UPDATE SET process_a_done = 1, updated_at = excluded.updated_at;",
                (chat_id, tid, now_iso),
            )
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

    if skipped_batch:
        with lock:
            wconn = connect_wal(db_path)
            _flush_skipped(wconn, datetime.now(timezone.utc).isoformat())
            wconn.commit()
            wconn.close()

    if use_online and om_state is not None:
        with lock:
            wconn = connect_wal(db_path)
            finalize_online_merges(wconn, chat_id, om_state, datetime.now(timezone.utc).isoformat())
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
        "threads_scanned": scanned,
        "threads_skipped_cached": len(done_tids),
        "extraction_calls": extracted_calls,
        "retries_triggered": retries_triggered,
        "auto_pruned": auto_pruned_count,
        "escalations_queued": escalations_queued,
        "paused_for_escalation": paused_for_escalation,
        "new_people_discovered": new_people_count,
        "attribute_updates": attr_updates_count,
        "known_people_total": len(known),
        "phase1_gate_s": round(gate_s, 3),
        "phase2a_extract_s": round(extract_s, 3),
        "stream_a_s": round(stream_a_s, 3),
    }
