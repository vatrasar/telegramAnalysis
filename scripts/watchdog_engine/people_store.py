"""SQLite persistence helpers for Process A extracted people and attribute evidence."""

import json
import sqlite3
from typing import List, Optional

from .schema import load_json_list, merge_unique_str_list, normalize_label


def upsert_extracted_person(
    conn: sqlite3.Connection,
    chat_id: str,
    name: str,
    role: str,
    attributes: List[str],
    thread_id: str,
    first_msg_id: Optional[int],
    now_iso: str,
    system1_prob: Optional[float] = None,
) -> None:
    """Insert or update a person row in `watchdog_extracted_people`."""
    nk = normalize_label(name)
    if not nk:
        return
    cur = conn.cursor()
    cur.execute(
        "SELECT person_id, role, attributes_json, seen_threads_json, system1_prob FROM watchdog_extracted_people "
        "WHERE chat_id = ? AND norm_key = ? LIMIT 1;",
        (chat_id, nk),
    )
    row = cur.fetchone()
    if row:
        pid, old_role, old_attrs_raw, old_threads_raw, old_prob = row
        merged_attrs = merge_unique_str_list(load_json_list(old_attrs_raw), attributes)
        merged_threads = merge_unique_str_list(load_json_list(old_threads_raw), [thread_id])
        final_role = old_role if (old_role and len(old_role) >= len(role)) else (role or old_role)
        final_prob = old_prob if old_prob is not None else system1_prob
        if old_prob is not None and system1_prob is not None:
            final_prob = max(float(old_prob), float(system1_prob))
        cur.execute(
            "UPDATE watchdog_extracted_people SET role = ?, attributes_json = ?, seen_threads_json = ?, "
            "system1_prob = ?, updated_at = ? WHERE person_id = ?;",
            (
                final_role,
                json.dumps(merged_attrs, ensure_ascii=False),
                json.dumps(merged_threads, ensure_ascii=False),
                final_prob,
                now_iso,
                pid,
            ),
        )
    else:
        cur.execute(
            "INSERT INTO watchdog_extracted_people "
            "(chat_id, name_or_alias, norm_key, role, attributes_json, first_thread_id, seen_threads_json, "
            "first_msg_id, status, system1_prob, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'raw', ?, ?, ?);",
            (
                chat_id,
                name.strip(),
                nk,
                (role or "").strip(),
                json.dumps(merge_unique_str_list([], attributes), ensure_ascii=False),
                thread_id,
                json.dumps([thread_id], ensure_ascii=False),
                first_msg_id,
                system1_prob,
                now_iso,
                now_iso,
            ),
        )


def record_attr_evidence(
    conn: sqlite3.Connection,
    chat_id: str,
    person_nk: str,
    attr: str,
    thread_id: str,
    msg_id: Optional[int],
    now_iso: str,
    system1_prob: Optional[float] = None,
) -> None:
    """Record or update thread-level attribute evidence in `watchdog_attribute_evidence`."""
    anorm = normalize_label(attr)
    if not person_nk or not anorm:
        return
    conn.execute(
        "INSERT INTO watchdog_attribute_evidence "
        "(chat_id, person_norm_key, attribute_text, attribute_norm, thread_id, msg_id, "
        "source_stage, audit_status, system1_prob, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'process_a', 'pending', ?, ?, ?) "
        "ON CONFLICT(chat_id, person_norm_key, attribute_norm, thread_id) DO UPDATE SET "
        "msg_id = COALESCE(excluded.msg_id, watchdog_attribute_evidence.msg_id), "
        "system1_prob = COALESCE(excluded.system1_prob, watchdog_attribute_evidence.system1_prob), "
        "updated_at = excluded.updated_at;",
        (chat_id, person_nk, attr.strip(), anorm, thread_id, msg_id, system1_prob, now_iso, now_iso),
    )
