"""Staging facts IPC for entity-shard-auditor -> entity-deep-profiler with 2-tier dedup."""

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from .facts_engine import normalize_quote_entries, record_discovered_fact
from .inspected_threads import mark_thread_inspected
from .staging_facts_dedup import (
    detect_staged_duplicate_groups,
    print_pending_staged_facts_report,
)


def ensure_staging_facts_table(conn: sqlite3.Connection) -> None:
    """Create staging_facts table and indexes if they do not exist."""
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS staging_facts (
            staging_id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT NOT NULL,
            batch_key TEXT NOT NULL,
            shard_id INTEGER DEFAULT 0,
            entity_name TEXT NOT NULL,
            module TEXT DEFAULT 'B_relational',
            category TEXT NOT NULL,
            thread_id TEXT,
            anchor_msg_id INTEGER,
            fact_summary TEXT NOT NULL,
            verbatim_quote TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            resolution_note TEXT DEFAULT '',
            promoted_fact_id INTEGER,
            created_at TEXT NOT NULL
        );
        """
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_staging_facts_batch "
        "ON staging_facts(chat_id, batch_key, status);"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_staging_facts_entity "
        "ON staging_facts(chat_id, entity_name, status);"
    )
    conn.commit()


def _parse_json_payload(raw: Union[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    if isinstance(raw, list):
        return raw
    text = str(raw).strip()
    if not text:
        return []
    if os.path.isfile(text):
        with open(text, "r", encoding="utf-8") as fh:
            text = fh.read().strip()
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("Expected a JSON array of objects.")
    return data


def stage_facts_batch(
    conn: sqlite3.Connection,
    chat_id: str,
    batch_key: str,
    items_json_or_list: Union[str, List[Dict[str, Any]]],
    shard_id: int = 0,
    discovered_by: str = "entity-shard-auditor",
) -> Dict[str, Any]:
    """Stage shard-extracted facts into staging_facts and mark threads inspected."""
    ensure_staging_facts_table(conn)
    if not batch_key or not str(batch_key).strip():
        return {"status": "error", "error": "--batch-key is required for --stage-facts-batch."}

    try:
        items = _parse_json_payload(items_json_or_list)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        return {"status": "error", "error": f"Invalid JSON payload: {exc}"}

    cur = conn.cursor()
    now_iso = datetime.now(timezone.utc).isoformat()
    staged_ids: List[int] = []
    skipped_dups = 0
    errors: List[str] = []
    threads_to_mark: Dict[str, List[str]] = {}

    for idx, item in enumerate(items, 1):
        if not isinstance(item, dict):
            errors.append(f"Item #{idx}: expected object.")
            continue
        ent = str(item.get("entity_name") or item.get("entity") or "").strip()
        summary = str(item.get("fact_summary") or item.get("summary") or "").strip()
        quote = str(item.get("verbatim_quote") or item.get("quote") or "").strip()
        cat = str(item.get("category") or "").strip()
        module = str(item.get("module") or "B_relational").strip() or "B_relational"
        tid = str(item.get("thread_id") or item.get("fact_thread") or "").strip() or None

        if not ent or not summary or not quote or not cat:
            errors.append(
                f"Item #{idx}: missing required field (entity_name, category, fact_summary, verbatim_quote)."
            )
            continue

        norm_q = normalize_quote_entries(
            None,
            fallback_quote=quote,
            default_anchor=item.get("anchor_msg_id"),
        )
        anchor_id = norm_q[0]["msg_id"] if norm_q and norm_q[0]["msg_id"] > 0 else item.get("anchor_msg_id")

        dup_row = cur.execute(
            """
            SELECT staging_id FROM staging_facts
            WHERE chat_id = ? AND batch_key = ?
              AND lower(entity_name) = lower(?)
              AND COALESCE(anchor_msg_id, -1) = COALESCE(?, -1)
              AND fact_summary = ?;
            """,
            (chat_id, batch_key.strip(), ent, anchor_id, summary),
        ).fetchone()
        if dup_row:
            skipped_dups += 1
            continue

        cur.execute(
            """
            INSERT INTO staging_facts (
                chat_id, batch_key, shard_id, entity_name, module, category,
                thread_id, anchor_msg_id, fact_summary, verbatim_quote, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?);
            """,
            (
                chat_id,
                batch_key.strip(),
                int(shard_id or item.get("shard_id") or 0),
                ent,
                module,
                cat,
                tid,
                anchor_id,
                summary,
                quote,
                now_iso,
            ),
        )
        staged_ids.append(cur.lastrowid)
        if tid:
            threads_to_mark.setdefault(tid, []).append(f"[{ent}] {summary}")

    conn.commit()
    for tid, notes in threads_to_mark.items():
        try:
            mark_thread_inspected(
                conn,
                chat_id,
                tid,
                discovered_by,
                "entity-deep-profiler",
                "; ".join(notes[:4]),
                coverage="partial",
            )
        except Exception as exc:
            errors.append(f"mark_thread_inspected({tid}) warning: {exc}")

    return {
        "status": "staged",
        "batch_key": batch_key.strip(),
        "shard_id": int(shard_id or 0),
        "staged_count": len(staged_ids),
        "skipped_duplicates": skipped_dups,
        "staging_ids": staged_ids,
        "errors": errors,
    }


def get_pending_staged_facts(
    conn: sqlite3.Connection,
    chat_id: str,
    batch_key: Optional[str] = None,
    entity_name: Optional[str] = None,
    similarity_threshold: float = 0.82,
    use_vectors: bool = True,
    precomputed_vectors: Optional[List[List[float]]] = None,
) -> Dict[str, Any]:
    """Fetch pending staged facts grouped by entity with 2-tier duplicate detection."""
    ensure_staging_facts_table(conn)
    sql = (
        "SELECT staging_id, batch_key, shard_id, entity_name, module, category, "
        "thread_id, anchor_msg_id, fact_summary, verbatim_quote, created_at "
        "FROM staging_facts WHERE chat_id = ? AND status = 'pending'"
    )
    params: List[Any] = [chat_id]
    if batch_key:
        sql += " AND batch_key = ?"
        params.append(batch_key.strip())
    if entity_name:
        sql += " AND lower(entity_name) = lower(?)"
        params.append(entity_name.strip())
    sql += " ORDER BY entity_name ASC, shard_id ASC, staging_id ASC;"

    rows = conn.execute(sql, params).fetchall()
    items = [
        {
            "staging_id": r[0],
            "batch_key": r[1],
            "shard_id": r[2],
            "entity_name": r[3],
            "module": r[4],
            "category": r[5],
            "thread_id": r[6],
            "anchor_msg_id": r[7],
            "fact_summary": r[8],
            "verbatim_quote": r[9],
            "created_at": r[10],
        }
        for r in rows
    ]

    dedup_mode, dedup_warning, entities_map, duplicate_groups = detect_staged_duplicate_groups(
        items,
        similarity_threshold=similarity_threshold,
        use_vectors=use_vectors,
        precomputed_vectors=precomputed_vectors,
    )

    return {
        "chat_id": chat_id,
        "batch_key": batch_key,
        "total_pending": len(items),
        "dedup_mode": dedup_mode,
        "dedup_warning": dedup_warning,
        "entities": entities_map,
        "duplicate_groups": duplicate_groups,
    }


def resolve_staged_facts_batch(
    conn: sqlite3.Connection,
    chat_id: str,
    decisions_json_or_list: Union[str, List[Dict[str, Any]]],
    subject: str = "",
    discovered_by: str = "entity-deep-profiler",
    corroborate_with_system1: bool = True,
) -> Dict[str, Any]:
    """Promote, merge, or reject staged facts into discovered_facts + fact_quotes."""
    ensure_staging_facts_table(conn)
    try:
        decisions = _parse_json_payload(decisions_json_or_list)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        return {"status": "error", "error": f"Invalid JSON payload: {exc}"}

    cur = conn.cursor()
    promoted = 0
    merged = 0
    rejected = 0
    created_fact_ids: List[int] = []
    errors: List[str] = []

    def _fetch_row(sid: int) -> Optional[Tuple[Any, ...]]:
        return cur.execute(
            "SELECT staging_id, entity_name, category, thread_id, anchor_msg_id, "
            "fact_summary, verbatim_quote, status FROM staging_facts "
            "WHERE staging_id = ? AND chat_id = ?;",
            (sid, chat_id),
        ).fetchone()

    for idx, dec in enumerate(decisions, 1):
        if not isinstance(dec, dict):
            errors.append(f"Decision #{idx}: expected object.")
            continue
        action = str(dec.get("action") or "").strip().lower()

        if action == "promote":
            sid = dec.get("staging_id")
            if sid is None:
                errors.append(f"Decision #{idx}: promote requires staging_id.")
                continue
            row = _fetch_row(int(sid))
            if not row:
                errors.append(f"Decision #{idx}: staging_id {sid} not found.")
                continue
            if row[7] != "pending":
                errors.append(f"Decision #{idx}: staging_id {sid} already {row[7]}.")
                continue
            summary = str(dec.get("fact_summary") or row[5]).strip()
            cat = str(dec.get("category") or row[2]).strip()
            res = record_discovered_fact(
                conn=conn,
                chat_id=chat_id,
                fact_summary=summary,
                verbatim_quote=row[6],
                category=cat,
                sphere_id=dec.get("sphere_id"),
                thread_id=row[3],
                anchor_msg_id=row[4],
                target_agent="entity-deep-profiler",
                discovered_by=discovered_by,
                subject=subject,
                corroborate_with_system1=corroborate_with_system1,
                force=bool(dec.get("force", False)),
            )
            if res.get("status") == "error":
                errors.append(f"Decision #{idx} (staging_id={sid}): {res.get('message') or res.get('error')}")
                continue
            fid = res.get("fact_id")
            cur.execute(
                "UPDATE staging_facts SET status = 'promoted', promoted_fact_id = ? WHERE staging_id = ?;",
                (fid, int(sid)),
            )
            conn.commit()
            promoted += 1
            if fid:
                created_fact_ids.append(fid)

        elif action == "merge":
            sids = [int(x) for x in (dec.get("staging_ids") or [])]
            if len(sids) < 2:
                errors.append(f"Decision #{idx}: merge requires >= 2 staging_ids.")
                continue
            rows = [_fetch_row(sid) for sid in sids]
            valid_rows = [r for r in rows if r and r[7] == "pending"]
            if len(valid_rows) < 2:
                errors.append(f"Decision #{idx}: fewer than 2 pending staging_ids in {sids}.")
                continue

            seen_q: Set[Tuple[Optional[int], str]] = set()
            quotes_payload: List[Dict[str, Any]] = []
            for r in valid_rows:
                qk = (r[4], r[6].strip())
                if qk not in seen_q:
                    seen_q.add(qk)
                    quotes_payload.append({
                        "msg_id": r[4] or 0,
                        "quote": r[6].strip(),
                        "role": "core_evidence",
                    })
            summary = str(dec.get("fact_summary") or valid_rows[0][5]).strip()
            cat = str(dec.get("category") or valid_rows[0][2]).strip()
            res = record_discovered_fact(
                conn=conn,
                chat_id=chat_id,
                fact_summary=summary,
                quotes=quotes_payload,
                category=cat,
                sphere_id=dec.get("sphere_id"),
                thread_id=valid_rows[0][3],
                anchor_msg_id=valid_rows[0][4],
                target_agent="entity-deep-profiler",
                discovered_by=discovered_by,
                subject=subject,
                corroborate_with_system1=corroborate_with_system1,
                force=bool(dec.get("force", False)),
            )
            if res.get("status") == "error":
                errors.append(f"Decision #{idx} (staging_ids={sids}): {res.get('message') or res.get('error')}")
                continue
            fid = res.get("fact_id")
            for r in valid_rows:
                cur.execute(
                    "UPDATE staging_facts SET status = 'merged', promoted_fact_id = ?, resolution_note = ? WHERE staging_id = ?;",
                    (fid, f"Merged {sids}", r[0]),
                )
            conn.commit()
            merged += 1
            if fid:
                created_fact_ids.append(fid)

        elif action == "reject":
            sid = dec.get("staging_id")
            if sid is None:
                errors.append(f"Decision #{idx}: reject requires staging_id.")
                continue
            row = _fetch_row(int(sid))
            if not row:
                errors.append(f"Decision #{idx}: staging_id {sid} not found.")
                continue
            if row[7] != "pending":
                errors.append(f"Decision #{idx}: staging_id {sid} already {row[7]}.")
                continue
            reason = str(dec.get("reason") or "rejected as duplicate/noise").strip()
            cur.execute(
                "UPDATE staging_facts SET status = 'rejected', resolution_note = ? WHERE staging_id = ?;",
                (reason, int(sid)),
            )
            conn.commit()
            rejected += 1
        else:
            errors.append(f"Decision #{idx}: unsupported action '{action}'.")

    return {
        "status": "resolved_staged_facts",
        "promoted": promoted,
        "merged": merged,
        "rejected": rejected,
        "created_fact_ids": created_fact_ids,
        "errors": errors,
    }
