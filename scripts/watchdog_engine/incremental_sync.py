"""Incremental Watchdog v2 synchronization helpers across re-ingestion, staging, and entity resolution."""

import json
import sqlite3
from typing import Any, Dict, List, Set

from query_engine.entities import merge_source_labels

from .schema import load_json_list, merge_unique_str_list, normalize_label


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?;",
        (table_name,),
    ).fetchone()
    return bool(row and row[0] > 0)


def _table_columns(conn: sqlite3.Connection, table_name: str) -> Set[str]:
    return {col[1] for col in conn.execute(f"PRAGMA table_info({table_name});").fetchall()}


def invalidate_stale_watchdog_progress(conn: sqlite3.Connection, chat_id: str) -> Dict[str, int]:
    """Invalidate Watchdog progress and preflight cache for deleted or content-changed threads."""
    progress_invalidated = 0
    preflight_invalidated = 0
    changed_tids: Set[str] = set()

    if _table_exists(conn, "watchdog_scan_progress"):
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM watchdog_scan_progress "
            "WHERE chat_id = ? AND thread_id NOT IN (SELECT thread_id FROM threads WHERE chat_id = ?);",
            (chat_id, chat_id),
        )
        progress_invalidated += cur.rowcount or 0

        if "content_hash" in _table_columns(conn, "watchdog_scan_progress"):
            stale_rows = cur.execute(
                "SELECT wsp.thread_id FROM watchdog_scan_progress wsp "
                "JOIN threads t ON wsp.thread_id = t.thread_id AND wsp.chat_id = t.chat_id "
                "WHERE wsp.chat_id = ? AND (wsp.content_hash IS NULL OR wsp.content_hash = '' OR wsp.content_hash != t.content_hash);",
                (chat_id,),
            ).fetchall()
            changed_tids = {r[0] for r in stale_rows if r[0]}
            if changed_tids:
                ph = ",".join("?" for _ in changed_tids)
                cur.execute(
                    f"DELETE FROM watchdog_scan_progress WHERE chat_id = ? AND thread_id IN ({ph});",
                    [chat_id, *changed_tids],
                )
                progress_invalidated += cur.rowcount or 0

    if _table_exists(conn, "watchdog_preflight_cache"):
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM watchdog_preflight_cache "
            "WHERE chat_id = ? AND thread_id NOT IN (SELECT thread_id FROM threads WHERE chat_id = ?);",
            (chat_id, chat_id),
        )
        preflight_invalidated += cur.rowcount or 0
        if changed_tids:
            ph = ",".join("?" for _ in changed_tids)
            cur.execute(
                f"DELETE FROM watchdog_preflight_cache WHERE chat_id = ? AND thread_id IN ({ph});",
                [chat_id, *changed_tids],
            )
            preflight_invalidated += cur.rowcount or 0

    return {
        "progress_invalidated": progress_invalidated,
        "preflight_invalidated": preflight_invalidated,
    }


def build_chat_entity_alias_map(conn: sqlite3.Connection, chat_id: str) -> Dict[str, str]:
    """Map normalized aliases of non-rejected chat_entities to their canonical norm_key."""
    alias_map: Dict[str, str] = {}
    if not _table_exists(conn, "chat_entities"):
        return alias_map
    cols = _table_columns(conn, "chat_entities")
    aliases_sel = "COALESCE(aliases_json, '[]')" if "aliases_json" in cols else "'[]'"
    conf_clause = " AND LOWER(COALESCE(confidence, '')) != 'rejected'" if "confidence" in cols else ""
    rows = conn.execute(
        f"SELECT name_or_alias, {aliases_sel} FROM chat_entities WHERE chat_id = ?{conf_clause};",
        (chat_id,),
    ).fetchall()
    for name, aliases_raw in rows:
        canon_nk = normalize_label(name)
        if not canon_nk:
            continue
        alias_map[canon_nk] = canon_nk
        for alias in load_json_list(aliases_raw):
            ank = normalize_label(alias)
            if ank and ank not in alias_map:
                alias_map[ank] = canon_nk
    return alias_map


def sync_watchdog_updates_to_chat_entities(
    conn: sqlite3.Connection,
    chat_id: str,
    now_iso: str,
) -> Dict[str, int]:
    """Propagate newly discovered Watchdog attributes onto already-registered chat_entities."""
    if not _table_exists(conn, "chat_entities") or not _table_exists(conn, "watchdog_extracted_people"):
        return {"entities_enriched": 0, "rows_synced": 0}

    ce_cols = _table_columns(conn, "chat_entities")
    wp_cols = _table_columns(conn, "watchdog_extracted_people")
    if "source_labels" not in ce_cols:
        return {"entities_enriched": 0, "rows_synced": 0}

    conf_clause = " AND LOWER(COALESCE(confidence, '')) != 'rejected'" if "confidence" in ce_cols else ""
    aliases_sel = "COALESCE(aliases_json, '[]')" if "aliases_json" in ce_cols else "'[]'"
    ce_rows = conn.execute(
        f"SELECT entity_id, name_or_alias, COALESCE(source_labels, ''), {aliases_sel} "
        f"FROM chat_entities WHERE chat_id = ?{conf_clause};",
        (chat_id,),
    ).fetchall()
    if not ce_rows:
        return {"entities_enriched": 0, "rows_synced": 0}

    by_norm: Dict[str, tuple[str, str]] = {}
    for eid, name, src_labels, aliases_raw in ce_rows:
        nk = normalize_label(name)
        if nk:
            by_norm[nk] = (eid, src_labels or "")
        for alias in load_json_list(aliases_raw):
            ank = normalize_label(alias)
            if ank and ank not in by_norm:
                by_norm[ank] = (eid, src_labels or "")

    needs_sync_clause = "AND COALESCE(needs_sync, 0) = 1 " if "needs_sync" in wp_cols else ""
    wp_rows = conn.execute(
        f"SELECT person_id, norm_key, name_or_alias, attributes_json "
        f"FROM watchdog_extracted_people "
        f"WHERE chat_id = ? AND status IN ('already_known', 'staged') {needs_sync_clause};",
        (chat_id,),
    ).fetchall()

    enriched = 0
    synced_ids: List[int] = []
    for pid, nk, name, attrs_raw in wp_rows:
        key = nk or normalize_label(name)
        if key not in by_norm:
            continue
        synced_ids.append(pid)
        eid, cur_labels = by_norm[key]
        attrs = load_json_list(attrs_raw)
        if not attrs:
            continue
        merged_labels = merge_source_labels(cur_labels, attrs)
        if merged_labels != cur_labels:
            conn.execute(
                "UPDATE chat_entities SET source_labels = ?, updated_at = ? WHERE entity_id = ? AND chat_id = ?;",
                (merged_labels, now_iso, eid, chat_id),
            )
            by_norm[key] = (eid, merged_labels)
            enriched += 1

    if synced_ids and "needs_sync" in wp_cols:
        ph = ",".join("?" for _ in synced_ids)
        conn.execute(
            f"UPDATE watchdog_extracted_people SET needs_sync = 0, updated_at = ? WHERE person_id IN ({ph});",
            [now_iso, *synced_ids],
        )

    return {"entities_enriched": enriched, "rows_synced": len(synced_ids)}


def propagate_entity_resolution_to_watchdog(
    conn: sqlite3.Connection,
    chat_id: str,
    proposed_name: str,
    target_name: str,
    now_iso: str,
) -> int:
    """Sync canonical name and alias from staging approve/merge back to chat_entities and Watchdog tables."""
    old_nk = normalize_label(proposed_name)
    new_nk = normalize_label(target_name)
    if not old_nk or not new_nk:
        return 0

    if old_nk != new_nk and _table_exists(conn, "chat_entities") and "aliases_json" in _table_columns(conn, "chat_entities"):
        row = conn.execute(
            "SELECT entity_id, COALESCE(aliases_json, '[]') FROM chat_entities "
            "WHERE chat_id = ? AND LOWER(name_or_alias) = LOWER(?) LIMIT 1;",
            (chat_id, target_name.strip()),
        ).fetchone()
        if row:
            eid, aliases_raw = row
            merged_aliases = merge_unique_str_list(load_json_list(aliases_raw), [proposed_name.strip()])
            conn.execute(
                "UPDATE chat_entities SET aliases_json = ?, updated_at = ? WHERE entity_id = ? AND chat_id = ?;",
                (json.dumps(merged_aliases, ensure_ascii=False), now_iso, eid, chat_id),
            )

    if not _table_exists(conn, "watchdog_extracted_people"):
        return 0

    cur = conn.cursor()
    if old_nk == new_nk:
        cur.execute(
            "UPDATE watchdog_extracted_people SET status = 'already_known', updated_at = ? "
            "WHERE chat_id = ? AND norm_key = ?;",
            (now_iso, chat_id, new_nk),
        )
        return cur.rowcount or 0

    old_row = cur.execute(
        "SELECT person_id, role, attributes_json, seen_threads_json, aliases_json, possible_same_as_json, quotes_json "
        "FROM watchdog_extracted_people WHERE chat_id = ? AND norm_key = ? LIMIT 1;",
        (chat_id, old_nk),
    ).fetchone()
    if not old_row:
        return 0

    old_pid, old_role, old_attrs_r, old_threads_r, old_aliases_r, old_links_r, old_quotes_r = old_row
    target_row = cur.execute(
        "SELECT person_id, role, attributes_json, seen_threads_json, aliases_json, possible_same_as_json, quotes_json "
        "FROM watchdog_extracted_people WHERE chat_id = ? AND norm_key = ? LIMIT 1;",
        (chat_id, new_nk),
    ).fetchone()

    if target_row:
        t_pid, t_role, t_attrs_r, t_threads_r, t_aliases_r, t_links_r, t_quotes_r = target_row
        m_attrs = merge_unique_str_list(load_json_list(t_attrs_r), load_json_list(old_attrs_r))
        m_threads = merge_unique_str_list(load_json_list(t_threads_r), load_json_list(old_threads_r))
        m_aliases = merge_unique_str_list(load_json_list(t_aliases_r), [proposed_name.strip(), *load_json_list(old_aliases_r)])
        m_quotes = merge_unique_str_list(load_json_list(t_quotes_r), load_json_list(old_quotes_r))[:3]
        final_role = t_role or old_role or ""
        cur.execute(
            "UPDATE watchdog_extracted_people "
            "SET role = ?, attributes_json = ?, seen_threads_json = ?, aliases_json = ?, quotes_json = ?, "
            "status = 'already_known', updated_at = ? WHERE person_id = ?;",
            (
                final_role,
                json.dumps(m_attrs, ensure_ascii=False),
                json.dumps(m_threads, ensure_ascii=False),
                json.dumps(m_aliases, ensure_ascii=False),
                json.dumps(m_quotes, ensure_ascii=False),
                now_iso,
                t_pid,
            ),
        )
        cur.execute("DELETE FROM watchdog_extracted_people WHERE person_id = ?;", (old_pid,))
    else:
        m_aliases = merge_unique_str_list(load_json_list(old_aliases_r), [proposed_name.strip()])
        cur.execute(
            "UPDATE watchdog_extracted_people "
            "SET name_or_alias = ?, norm_key = ?, aliases_json = ?, status = 'already_known', updated_at = ? "
            "WHERE person_id = ?;",
            (target_name.strip(), new_nk, json.dumps(m_aliases, ensure_ascii=False), now_iso, old_pid),
        )

    if _table_exists(conn, "watchdog_attribute_evidence"):
        cur.execute(
            "UPDATE OR IGNORE watchdog_attribute_evidence SET person_norm_key = ?, updated_at = ? "
            "WHERE chat_id = ? AND person_norm_key = ?;",
            (new_nk, now_iso, chat_id, old_nk),
        )
        cur.execute(
            "DELETE FROM watchdog_attribute_evidence WHERE chat_id = ? AND person_norm_key = ?;",
            (chat_id, old_nk),
        )

    return 1
