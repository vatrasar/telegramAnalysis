"""Mid-pipeline suspected duplicate entity flagging and resolution repointing on merge."""

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from query_engine.entities import ensure_entities_tables

from .schema import connect_wal, ensure_watchdog_v2_tables


def _lookup_entity(cur: sqlite3.Cursor, chat_id: str, query: str) -> Optional[Tuple[str, str]]:
    q = (query or "").strip()
    if not q:
        return None
    cur.execute(
        "SELECT entity_id, name_or_alias FROM chat_entities "
        "WHERE chat_id = ? AND (LOWER(entity_id) = LOWER(?) OR LOWER(name_or_alias) = LOWER(?)) LIMIT 1;",
        (chat_id, q, q),
    )
    row = cur.fetchone()
    return (row[0], row[1]) if row else None


def flag_duplicate_entity(
    db_path: str,
    chat_id: str,
    entity_a: str,
    entity_b: str,
    reason: str,
    thread_id: str = "",
    flagged_by: str = "",
) -> Dict[str, Any]:
    """Flag two registered entities in chat_entities as suspected duplicates for reconciler review."""
    conn = connect_wal(db_path)
    try:
        ensure_entities_tables(conn)
        ensure_watchdog_v2_tables(conn)
        cur = conn.cursor()
        ent_a = _lookup_entity(cur, chat_id, entity_a)
        if not ent_a:
            return {"error": f"Entity '{entity_a}' not found in chat_entities for chat '{chat_id}'."}
        ent_b = _lookup_entity(cur, chat_id, entity_b)
        if not ent_b:
            return {"error": f"Entity '{entity_b}' not found in chat_entities for chat '{chat_id}'."}
        if ent_a[0] == ent_b[0]:
            return {"error": f"Cannot flag entity '{ent_a[1]}' as a duplicate of itself."}

        name_1, name_2 = sorted([ent_a[1], ent_b[1]], key=lambda s: s.lower())
        now_iso = datetime.now(timezone.utc).isoformat()
        clean_reason = (reason or "Suspected duplicate discovered during thread inspection").strip()
        cur.execute(
            "INSERT INTO entity_duplicate_flags "
            "(chat_id, entity_a, entity_b, reason, thread_id, flagged_by, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?) "
            "ON CONFLICT(chat_id, entity_a, entity_b) DO UPDATE SET "
            "reason = CASE WHEN entity_duplicate_flags.status = 'pending' THEN excluded.reason ELSE entity_duplicate_flags.reason END, "
            "thread_id = CASE WHEN entity_duplicate_flags.status = 'pending' AND excluded.thread_id != '' THEN excluded.thread_id ELSE entity_duplicate_flags.thread_id END;",
            (chat_id, name_1, name_2, clean_reason, (thread_id or "").strip(), (flagged_by or "").strip(), now_iso),
        )
        conn.commit()
        return {
            "status": "flagged",
            "chat_id": chat_id,
            "entity_a": name_1,
            "entity_b": name_2,
            "reason": clean_reason,
            "thread_id": (thread_id or "").strip(),
        }
    finally:
        conn.close()


def get_pending_duplicate_flags(db_path: str, chat_id: str) -> List[Dict[str, Any]]:
    """Return all pending duplicate flags enriched with both entities' registry cards."""
    conn = connect_wal(db_path)
    try:
        ensure_entities_tables(conn)
        ensure_watchdog_v2_tables(conn)
        cur = conn.cursor()
        cur.execute(
            "SELECT flag_id, entity_a, entity_b, reason, thread_id, flagged_by, created_at "
            "FROM entity_duplicate_flags WHERE chat_id = ? AND status = 'pending' ORDER BY flag_id ASC;",
            (chat_id,),
        )
        rows = cur.fetchall()
        cur.execute(
            "SELECT entity_id, name_or_alias, verified_role, associated_descriptors, notes "
            "FROM chat_entities WHERE chat_id = ?;",
            (chat_id,),
        )
        by_name = {
            r[1].lower(): {"entity_id": r[0], "name": r[1], "role": r[2] or "", "desc": r[3] or "", "notes": r[4] or ""}
            for r in cur.fetchall()
        }
        out: List[Dict[str, Any]] = []
        for fid, ea, eb, rsn, tid, fby, cat in rows:
            out.append({
                "flag_id": fid,
                "entity_a": ea,
                "entity_b": eb,
                "entity_a_info": by_name.get(ea.lower(), {"name": ea}),
                "entity_b_info": by_name.get(eb.lower(), {"name": eb}),
                "reason": rsn,
                "thread_id": tid or "",
                "flagged_by": fby or "",
                "created_at": cat,
            })
        return out
    finally:
        conn.close()


def mark_duplicate_flag_resolved(
    conn: sqlite3.Connection,
    chat_id: str,
    name_a: str,
    name_b: str,
    status: str,
    now_iso: str,
) -> int:
    """Mark any pending duplicate flag between name_a and name_b as merged or distinct."""
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='entity_duplicate_flags';")
    if not cur.fetchone():
        return 0
    cur.execute(
        "UPDATE entity_duplicate_flags SET status = ?, resolved_at = ? "
        "WHERE chat_id = ? AND status = 'pending' AND ("
        "(LOWER(entity_a) = LOWER(?) AND LOWER(entity_b) = LOWER(?)) OR "
        "(LOWER(entity_a) = LOWER(?) AND LOWER(entity_b) = LOWER(?)));",
        (status, now_iso, chat_id, name_a, name_b, name_b, name_a),
    )
    return cur.rowcount


def repoint_on_registered_merge(
    conn: sqlite3.Connection,
    chat_id: str,
    src_id: str,
    src_name: str,
    tgt_id: str,
    tgt_name: str,
    now_iso: str,
) -> Dict[str, int]:
    """Repoint thread_identifier_resolutions, chat_descriptors, and entity_duplicate_flags on entity merge."""
    cur = conn.cursor()
    resolutions_repointed = 0
    resolutions_collapsed = 0
    descriptors_updated = 0

    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='thread_identifier_resolutions';")
    if cur.fetchone():
        cur.execute(
            "UPDATE thread_identifier_resolutions SET resolved_entity_id = ?, updated_at = ? "
            "WHERE chat_id = ? AND resolved_entity_id = ?;",
            (tgt_id, now_iso, chat_id, src_id),
        )
        resolutions_repointed += cur.rowcount

        cur.execute(
            "SELECT resolution_id, candidate_entity_ids_json, status FROM thread_identifier_resolutions "
            "WHERE chat_id = ? AND candidate_entity_ids_json LIKE ?;",
            (chat_id, f"%{src_id}%"),
        )
        for rid, cand_raw, st in cur.fetchall():
            try:
                cands = json.loads(cand_raw) if cand_raw else []
            except Exception:
                cands = []
            if src_id not in cands:
                continue
            deduped: List[str] = []
            for c in cands:
                mapped = tgt_id if c == src_id else c
                if mapped not in deduped:
                    deduped.append(mapped)
            if len(deduped) == 1 and st in ("needs_system2", "unresolved_ambiguous"):
                cur.execute(
                    "UPDATE thread_identifier_resolutions SET candidate_entity_ids_json = ?, "
                    "status = 'resolved', resolved_entity_id = ?, confidence = 1.0, resolved_by = 'merge_collapse', "
                    "notes = 'Auto-resolved: competing candidates merged into same person', updated_at = ? "
                    "WHERE resolution_id = ?;",
                    (json.dumps(deduped, ensure_ascii=False), tgt_id, now_iso, rid),
                )
                resolutions_collapsed += 1
            else:
                cur.execute(
                    "UPDATE thread_identifier_resolutions SET candidate_entity_ids_json = ?, updated_at = ? "
                    "WHERE resolution_id = ?;",
                    (json.dumps(deduped, ensure_ascii=False), now_iso, rid),
                )
                resolutions_repointed += 1

    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='chat_descriptors';")
    if cur.fetchone():
        cur.execute(
            "SELECT descriptor, mapped_entity_ids FROM chat_descriptors "
            "WHERE chat_id = ? AND mapped_entity_ids LIKE ?;",
            (chat_id, f"%{src_id}%"),
        )
        for desc, mapped_csv in cur.fetchall():
            parts = [x.strip() for x in str(mapped_csv or "").split(",") if x.strip()]
            if src_id not in parts:
                continue
            deduped_d: List[str] = []
            for p in parts:
                m = tgt_id if p == src_id else p
                if m not in deduped_d:
                    deduped_d.append(m)
            new_csv = ",".join(sorted(deduped_d))
            if len(deduped_d) == 1:
                cur.execute(
                    "UPDATE chat_descriptors SET mapped_entity_ids = ?, estimated_count = 1, "
                    "cardinality = 'SINGLETON_K1', audited_at = ? WHERE chat_id = ? AND descriptor = ?;",
                    (new_csv, now_iso, chat_id, desc),
                )
            else:
                cur.execute(
                    "UPDATE chat_descriptors SET mapped_entity_ids = ?, estimated_count = ?, audited_at = ? "
                    "WHERE chat_id = ? AND descriptor = ?;",
                    (new_csv, len(deduped_d), now_iso, chat_id, desc),
                )
            descriptors_updated += 1

    flags_closed = mark_duplicate_flag_resolved(conn, chat_id, src_name, tgt_name, "merged", now_iso)
    flags_closed += mark_duplicate_flag_resolved(conn, chat_id, src_id, tgt_id, "merged", now_iso)
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='entity_duplicate_flags';")
    if cur.fetchone():
        cur.execute(
            "SELECT flag_id, entity_a, entity_b FROM entity_duplicate_flags "
            "WHERE chat_id = ? AND status = 'pending' AND (LOWER(entity_a) = LOWER(?) OR LOWER(entity_b) = LOWER(?));",
            (chat_id, src_name, src_name),
        )
        for fid, ea, eb in cur.fetchall():
            other = eb if ea.lower() == src_name.lower() else ea
            if other.lower() == tgt_name.lower():
                continue
            na, nb = sorted([tgt_name, other], key=lambda s: s.lower())
            cur.execute(
                "SELECT 1 FROM entity_duplicate_flags WHERE chat_id = ? AND LOWER(entity_a) = LOWER(?) AND LOWER(entity_b) = LOWER(?);",
                (chat_id, na, nb),
            )
            if cur.fetchone():
                cur.execute("DELETE FROM entity_duplicate_flags WHERE flag_id = ?;", (fid,))
            else:
                cur.execute("UPDATE entity_duplicate_flags SET entity_a = ?, entity_b = ? WHERE flag_id = ?;", (na, nb, fid))

    return {
        "resolutions_repointed": resolutions_repointed,
        "resolutions_collapsed": resolutions_collapsed,
        "descriptors_updated": descriptors_updated,
        "flags_closed": flags_closed,
    }
