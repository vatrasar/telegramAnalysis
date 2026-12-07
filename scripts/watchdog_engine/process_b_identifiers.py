"""Process B: Parallel System-1 + Extraction scanner for standalone person identifiers."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from .clients import call_decisions_api, call_extraction_schema, extract_noul_prob
from .schema import (
    connect_wal,
    ensure_watchdog_v2_tables,
    load_json_list,
    load_thread_with_chain_context,
    log_progress,
    merge_unique_str_list,
    normalize_label,
)

PROCESS_B_SYSTEM_PROMPT = (
    "Extract ONLY standalone labels, titles, professions, relational nicknames, or demographic/geographic shorthands "
    "that speakers actually USE IN THIS THREAD AS AN IDENTIFIER to refer to a third-party human instead of (or as) their name "
    "(e.g. 'US guy', 'Indian guy', 'szef', 'boss', 'lekarz', 'doctor', 'ex', 'his mom').\n"
    "CRITICAL EXCLUSION: Do NOT extract passive adjectives that merely describe someone who is already identified "
    "by a different label in the thread (e.g. if a thread says 'Hilal's mom, she is Indian', extract 'Hilal's mom' if used as identifier, NOT 'Indian').\n"
    "Also do NOT extract proper given names unless paired with a title/descriptor, and do NOT extract the two chat participants.\n"
    "Respond strictly matching the JSON schema."
)

PROCESS_B_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "standalone_identifiers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "kind": {
                        "type": "string",
                        "enum": ["descriptor", "title", "relational", "other"],
                    },
                },
                "required": ["label", "kind"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["standalone_identifiers"],
    "additionalProperties": False,
}


def _scan_single_thread_b(
    tid: str,
    context: str,
    api_key: str,
    triage_model: str,
    extraction_model: str,
    decider: Callable[..., Dict[str, Any]],
    extractor: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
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
    extracted: List[Dict[str, str]] = []
    called_extract = False
    if prob >= 0.50:
        called_extract = True
        res = extractor(
            context,
            PROCESS_B_SYSTEM_PROMPT,
            PROCESS_B_SCHEMA,
            "watchdog_process_b_identifiers",
            api_key,
            extraction_model,
        )
        for item in res.get("standalone_identifiers") or []:
            if isinstance(item, dict) and str(item.get("label") or "").strip():
                raw_kind = item.get("kind")
                kind_str = (
                    raw_kind.strip().lower()
                    if isinstance(raw_kind, str) and raw_kind.strip().lower() in ("descriptor", "title", "relational", "other")
                    else "descriptor"
                )
                extracted.append({
                    "label": str(item["label"]).strip(),
                    "kind": kind_str,
                })
    return {"thread_id": tid, "called_extract": called_extract, "identifiers": extracted}


def run_process_b_identifiers(
    db_path: str,
    chat_id: str,
    api_key: str,
    triage_model: str,
    extraction_model: str,
    force: bool = False,
    concurrency: int = 4,
    db_lock: Optional[threading.Lock] = None,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    extract_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run parallel Process B across 100% of threads to catalog standalone identifiers."""
    decider = decisions_fn or call_decisions_api
    extractor = extract_fn or call_extraction_schema
    lock = db_lock or threading.Lock()

    with lock:
        conn = connect_wal(db_path)
        ensure_watchdog_v2_tables(conn)
        cur = conn.cursor()
        cur.execute(
            "SELECT thread_id FROM threads WHERE chat_id = ? "
            "ORDER BY start_timestamp ASC, start_date ASC, thread_id ASC;",
            (chat_id,),
        )
        all_tids = [r[0] for r in cur.fetchall()]
        done_tids = set()
        if not force:
            cur.execute(
                "SELECT thread_id FROM watchdog_scan_progress WHERE chat_id = ? AND process_b_done = 1;",
                (chat_id,),
            )
            done_tids = {r[0] for r in cur.fetchall()}
        work_items = [
            (tid, load_thread_with_chain_context(conn, tid))
            for tid in all_tids
            if tid not in done_tids
        ]
        conn.close()

    scanned = 0
    extraction_calls = 0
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
                api_key,
                triage_model,
                extraction_model,
                decider,
                extractor,
            ): tid
            for tid, ctx in work_items
        }
        for fut in as_completed(futs):
            out = fut.result()
            tid = out["thread_id"]
            if out["called_extract"]:
                extraction_calls += 1
            now_iso = datetime.now(timezone.utc).isoformat()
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
                            "(chat_id, identifier_norm, display_label, kind, thread_ids_json, mention_count, updated_at) "
                            "VALUES (?, ?, ?, ?, ?, 1, ?);",
                            (
                                chat_id,
                                inorm,
                                ident["label"],
                                ident["kind"],
                                json.dumps([tid], ensure_ascii=False),
                                now_iso,
                            ),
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
            if out["identifiers"]:
                labels_prev = ", ".join(i["label"] for i in out["identifiers"])[:80]
                log_progress(f"[Watchdog B {scanned}/{total_todo}] {tid} -> identifiers=[{labels_prev}]")
            elif scanned % 25 == 0 or scanned == total_todo:
                log_progress(
                    f"[Watchdog B {scanned}/{total_todo}] scanned={scanned}/{total_todo} | "
                    f"extract_calls={extraction_calls} | unique_identifiers={len(unique_norms_seen)}"
                )

    log_progress(
        f"[Watchdog B] Done: scanned={scanned}, extract_calls={extraction_calls}, "
        f"unique_identifiers={len(unique_norms_seen)}"
    )
    return {
        "threads_scanned": scanned,
        "threads_skipped_cached": len(done_tids),
        "extraction_calls": extraction_calls,
        "identifiers_touched": len(unique_norms_seen),
    }
