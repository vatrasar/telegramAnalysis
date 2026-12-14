"""Process B: Parallel System-1 + Extraction scanner for standalone person identifiers."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set

from .clients import call_decisions_api, call_extraction_schema, extract_noul_prob
from .escalations import queue_watchdog_escalation
from .preflight_parallel import GATE_THRESHOLD, load_chat_global_participant_norms
from .schema import (
    connect_wal,
    ensure_watchdog_v2_tables,
    load_json_list,
    load_thread_messages,
    load_thread_with_chain_context,
    log_progress,
    merge_unique_str_list,
    normalize_label,
)
from .verification import (
    BARE_PRONOUNS,
    build_retry_state,
    extract_participant_norms,
    resolve_evidence_msg_id,
    verify_process_b_extraction,
)

PROCESS_B_SYSTEM_PROMPT = (
    "Extract ONLY standalone labels, titles, professions, relational nicknames, or demographic/geographic shorthands "
    "that speakers actually USE IN THIS THREAD AS AN IDENTIFIER to refer to a third-party human instead of (or as) their name "
    "(e.g. 'US guy', 'Indian guy', 'szef', 'boss', 'lekarz', 'doctor', 'ex', 'his mom').\n"
    "Include the exact integer `msg_id` from `[#ID | ...]` where it is used (or 0 if unsure).\n"
    "CRITICAL EXCLUSION: Do NOT extract passive adjectives that merely describe someone who is already identified "
    "by a different label in the thread (e.g. if a thread says 'Hilal's mom, she is Indian', extract 'Hilal's mom' if used as identifier, NOT 'Indian').\n"
    "Also do NOT extract proper given names unless paired with a title/descriptor, and do NOT extract the two chat participants.\n"
    'If none are used, return {"standalone_identifiers": []}.\n'
    'Respond ONLY as JSON: {"standalone_identifiers": [{"label": "...", "kind": "descriptor|title|relational|other", "msg_id": 123}]}.'
)

PROCESS_B_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "standalone_identifiers": {
            "type": "array",
            "description": "Standalone labels, titles, professions, or demographic/relational shorthands used as identifiers for third-party humans (exclude chat participants and bare pronouns).",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string", "description": "Exact identifier phrase used in dialogue (e.g. US guy, boss, szef, Indian guy, his mom)"},
                    "kind": {
                        "type": "string",
                        "description": "Identifier category: descriptor, title, relational, or other",
                        "enum": ["descriptor", "title", "relational", "other"],
                    },
                    "msg_id": {"type": "integer", "description": "Integer message ID from [#ID] where the identifier is used (or 0 if unsure)"},
                },
                "required": ["label", "kind", "msg_id"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["standalone_identifiers"],
    "additionalProperties": False,
}


def _parse_b_identifiers(res: Dict[str, Any], participant_norms: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
    extracted: List[Dict[str, Any]] = []
    p_norms = participant_norms or set()
    for item in res.get("standalone_identifiers") or []:
        if isinstance(item, dict) and str(item.get("label") or "").strip():
            label = str(item["label"]).strip()
            lnorm = normalize_label(label)
            if not lnorm or lnorm in BARE_PRONOUNS or lnorm in p_norms:
                continue
            raw_kind = item.get("kind")
            kind_str = (
                raw_kind.strip().lower()
                if isinstance(raw_kind, str) and raw_kind.strip().lower() in ("descriptor", "title", "relational", "other")
                else "descriptor"
            )
            extracted.append({
                "label": label,
                "kind": kind_str,
                "msg_id": item.get("msg_id"),
            })
    return extracted


def _scan_single_thread_b(
    tid: str,
    context: str,
    thread_msgs: List[Dict[str, Any]],
    participant_norms: Set[str],
    api_key: str,
    triage_model: str,
    extraction_model: str,
    decider: Callable[..., Dict[str, Any]],
    extractor: Callable[..., Dict[str, Any]],
    pause_on_escalation: bool = False,
    stop_event: Optional[threading.Event] = None,
    prefetched_prob: Optional[float] = None,
) -> Dict[str, Any]:
    if stop_event is not None and stop_event.is_set():
        return {"thread_id": tid, "skipped_due_to_stop": True, "called_extract": 0, "identifiers": []}

    if prefetched_prob is not None:
        prob = float(prefetched_prob)
    else:
        questions = {
            "has_standalone_identifier": {
                "type": "noul",
                "instructions": (
                    "In this dialogue, is any third-party human referred to using a standalone descriptive label, "
                    "title, profession, nationality/demographic shorthand, or relational nickname as their identifier "
                    "(e.g. 'US guy', 'boss', 'szef', 'doctor', 'Indian guy', 'my ex') rather than solely by a unique proper name? "
                    "Ignore passive adjectives describing someone already identified by another phrase."
                ),
            }
        }
        answers = decider(context, questions, api_key, triage_model, title="Watchdog Process-B")
        prob = extract_noul_prob(answers.get("has_standalone_identifier"))
    extracted: List[Dict[str, Any]] = []
    extract_calls = 0
    retries = 0
    dropped_items: List[str] = []

    if prob >= GATE_THRESHOLD:
        extract_calls += 1
        res1 = extractor(
            context, PROCESS_B_SYSTEM_PROMPT, PROCESS_B_SCHEMA, "watchdog_process_b_identifiers", api_key, extraction_model
        )
        extracted = _parse_b_identifiers(res1, participant_norms)
        v1 = verify_process_b_extraction(context, prob, extracted, api_key, triage_model, decider)
        if v1["passed"]:
            extracted = v1["kept_identifiers"]
            dropped_items = v1["dropped"]
        else:
            retries += 1
            extract_calls += 1
            retry_ctx = build_retry_state(context, res1, [*v1["failures"], *v1["dropped"]])
            res2 = extractor(
                retry_ctx, PROCESS_B_SYSTEM_PROMPT, PROCESS_B_SCHEMA, "watchdog_process_b_identifiers", api_key, extraction_model
            )
            extracted = _parse_b_identifiers(res2, participant_norms)
            v2 = verify_process_b_extraction(context, prob, extracted, api_key, triage_model, decider)
            if v2["passed"]:
                extracted = v2["kept_identifiers"]
                dropped_items = v2["dropped"]
            else:
                if pause_on_escalation and stop_event is not None:
                    stop_event.set()
                return {
                    "thread_id": tid,
                    "called_extract": extract_calls,
                    "retries": retries,
                    "escalated": True,
                    "trigger_prob": round(prob, 4),
                    "attempt1": res1,
                    "attempt2": res2,
                    "failures": [*v2["failures"], *v2["dropped"]],
                    "identifiers": [],
                }

    for ident in extracted:
        ident["msg_id"] = resolve_evidence_msg_id(thread_msgs, ident.get("msg_id"), [ident["label"]])

    return {
        "thread_id": tid,
        "called_extract": extract_calls,
        "retries": retries,
        "escalated": False,
        "dropped": dropped_items,
        "identifiers": extracted,
    }


def run_process_b_identifiers(
    db_path: str,
    chat_id: str,
    api_key: str,
    triage_model: str,
    extraction_model: str,
    force: bool = False,
    concurrency: int = 6,
    pause_on_escalation: bool = False,
    stop_event: Optional[threading.Event] = None,
    db_lock: Optional[threading.Lock] = None,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    extract_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    prefetched_gate: Optional[Dict[str, Dict[str, float]]] = None,
    prefetched_work_items: Optional[List[tuple]] = None,
) -> Dict[str, Any]:
    """Run parallel Process B across 100% of threads (LPT ordered) with System-1 verification & escalation."""
    t0 = time.perf_counter()
    decider = decisions_fn or call_decisions_api
    extractor = extract_fn or call_extraction_schema
    lock = db_lock or threading.Lock()

    if prefetched_work_items is not None:
        work_items = list(prefetched_work_items)
        done_tids: Set[str] = set()
    else:
        with lock:
            conn = connect_wal(db_path)
            ensure_watchdog_v2_tables(conn)
            cur = conn.cursor()
            cur.execute(
                "SELECT thread_id, participants FROM threads WHERE chat_id = ? "
                "ORDER BY start_timestamp ASC, start_date ASC, thread_id ASC;",
                (chat_id,),
            )
            all_tids = cur.fetchall()
            global_part_norms = load_chat_global_participant_norms(conn, chat_id, all_tids)
            done_tids = set()
            if not force:
                cur.execute(
                    "SELECT thread_id FROM watchdog_scan_progress WHERE chat_id = ? AND process_b_done = 1;",
                    (chat_id,),
                )
                done_tids = {r[0] for r in cur.fetchall()}
            work_items = [
                (
                    tid,
                    load_thread_with_chain_context(conn, tid),
                    load_thread_messages(conn, chat_id, tid),
                    extract_participant_norms(str(parts or "")) | global_part_norms,
                )
                for tid, parts in all_tids
                if tid not in done_tids
            ]
            conn.close()

    # LPT scheduling: longest threads first to eliminate tail-latency stalls
    work_items.sort(key=lambda w: len(str(w[1] or "")), reverse=True)

    scanned = 0
    extraction_calls = 0
    retries_triggered = 0
    auto_pruned_total = 0
    escalations_queued = 0
    paused_for_escalation = False
    unique_norms_seen = set()
    total_todo = len(work_items)
    log_progress(
        f"[Watchdog B] Starting parallel identifier scan: {total_todo} thread(s) "
        f"({len(done_tids)} cached, concurrency={max(1, int(concurrency))})..."
    )

    with ThreadPoolExecutor(max_workers=max(1, int(concurrency))) as pool:
        futs = {
            pool.submit(
                _scan_single_thread_b,
                tid,
                ctx,
                tmsgs,
                p_norms,
                api_key,
                triage_model,
                extraction_model,
                decider,
                extractor,
                pause_on_escalation,
                stop_event,
                (prefetched_gate[tid]["p_ident"] if prefetched_gate and tid in prefetched_gate else None),
            ): tid
            for tid, ctx, tmsgs, p_norms in work_items
        }
        for fut in as_completed(futs):
            out = fut.result()
            if out.get("skipped_due_to_stop"):
                paused_for_escalation = True
                continue
            tid = out["thread_id"]
            extraction_calls += int(out.get("called_extract") or 0)
            retries_triggered += int(out.get("retries") or 0)
            now_iso = datetime.now(timezone.utc).isoformat()

            if out.get("escalated"):
                escalations_queued += 1
                with lock:
                    wconn = connect_wal(db_path)
                    esc_id = queue_watchdog_escalation(
                        wconn,
                        chat_id,
                        "B",
                        tid,
                        {"has_standalone_identifier": out.get("trigger_prob", 0.0)},
                        "",
                        out.get("attempt1") or {},
                        out.get("attempt2") or {},
                        out.get("failures") or [],
                    )
                    wconn.commit()
                    wconn.close()
                log_progress(f"[Watchdog B] ESCALATION #{esc_id} queued on {tid}: {out.get('failures')}")
                if pause_on_escalation:
                    paused_for_escalation = True
                scanned += 1
                continue

            with lock:
                wconn = connect_wal(db_path)
                wcur = wconn.cursor()
                for ident in out["identifiers"]:
                    inorm = normalize_label(ident["label"])
                    if not inorm or len(inorm) < 2:
                        continue
                    unique_norms_seen.add(inorm)
                    wcur.execute(
                        "SELECT display_label, thread_ids_json, mention_count FROM watchdog_identifiers "
                        "WHERE chat_id = ? AND identifier_norm = ?;",
                        (chat_id, inorm),
                    )
                    existing = wcur.fetchone()
                    if existing:
                        tids = merge_unique_str_list(load_json_list(existing[1]), [tid])
                        cnt = int(existing[2] or 0) + 1
                        wcur.execute(
                            "UPDATE watchdog_identifiers SET thread_ids_json = ?, mention_count = ?, updated_at = ? "
                            "WHERE chat_id = ? AND identifier_norm = ?;",
                            (json.dumps(tids, ensure_ascii=False), cnt, now_iso, chat_id, inorm),
                        )
                    else:
                        wcur.execute(
                            "INSERT INTO watchdog_identifiers "
                            "(chat_id, identifier_norm, display_label, kind, thread_ids_json, mention_count, audit_status, updated_at) "
                            "VALUES (?, ?, ?, ?, ?, 1, 'pending', ?);",
                            (
                                chat_id,
                                inorm,
                                ident["label"],
                                ident["kind"],
                                json.dumps([tid], ensure_ascii=False),
                                now_iso,
                            ),
                        )
                    wcur.execute(
                        "INSERT INTO watchdog_identifier_evidence "
                        "(chat_id, identifier_norm, display_label, thread_id, msg_id, source_stage, audit_status, system1_prob, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, 'process_b', 'pending', ?, ?, ?) "
                        "ON CONFLICT(chat_id, identifier_norm, thread_id) DO UPDATE SET "
                        "msg_id = COALESCE(excluded.msg_id, watchdog_identifier_evidence.msg_id), "
                        "system1_prob = COALESCE(excluded.system1_prob, watchdog_identifier_evidence.system1_prob), "
                        "updated_at = excluded.updated_at;",
                        (chat_id, inorm, ident["label"], tid, ident.get("msg_id"), ident.get("system1_prob"), now_iso, now_iso),
                    )
                wconn.execute(
                    "INSERT INTO watchdog_scan_progress (chat_id, thread_id, process_a_done, process_b_done, updated_at) "
                    "VALUES (?, ?, 0, 1, ?) "
                    "ON CONFLICT(chat_id, thread_id) DO UPDATE SET process_b_done = 1, updated_at = excluded.updated_at;",
                    (chat_id, tid, now_iso),
                )
                wconn.commit()
                wconn.close()
            scanned += 1
            dropped = out.get("dropped") or []
            if dropped:
                auto_pruned_total += len(dropped)
                log_progress(f"[Watchdog B {scanned}/{total_todo}] {tid} auto-pruned: {', '.join(dropped[:6])}")
            if out["identifiers"]:
                labels_prev = ", ".join(i["label"] for i in out["identifiers"])[:80]
                log_progress(f"[Watchdog B {scanned}/{total_todo}] {tid} -> identifiers=[{labels_prev}]")
            elif scanned % 25 == 0 or scanned == total_todo:
                log_progress(
                    f"[Watchdog B {scanned}/{total_todo}] scanned={scanned}/{total_todo} | "
                    f"extract_calls={extraction_calls} | unique_identifiers={len(unique_norms_seen)}"
                )

    elapsed_s = time.perf_counter() - t0
    log_progress(
        f"[Watchdog B] {'Paused for escalation' if paused_for_escalation else 'Done'}: "
        f"scanned={scanned}, extract_calls={extraction_calls}, retries={retries_triggered}, "
        f"escalations={escalations_queued}, unique_identifiers={len(unique_norms_seen)} ({elapsed_s:.2f}s)"
    )
    return {
        "threads_scanned": scanned,
        "threads_skipped_cached": len(done_tids),
        "extraction_calls": extraction_calls,
        "retries_triggered": retries_triggered,
        "auto_pruned": auto_pruned_total,
        "escalations_queued": escalations_queued,
        "paused_for_escalation": paused_for_escalation,
        "identifiers_touched": len(unique_norms_seen),
        "elapsed_s": round(elapsed_s, 3),
    }
