"""Shared reply-parent resolution and formatting helpers for context windows and snippets."""

import sqlite3
from typing import List, Dict, Any, Optional, Set

from .formatters import format_message_text


def fetch_missing_reply_parents(
    conn: sqlite3.Connection,
    chat_id: Optional[str],
    messages: List[Dict[str, Any]],
    max_depth: int = 2,
) -> List[Dict[str, Any]]:
    """Fetch reply-to parent messages referenced by `messages` that are absent from `messages`.

    Walks up to `max_depth` reply hops within the same `chat_id` (when provided) so
    context windows and snippets include causal antecedents without requiring extra CLI calls.
    """
    if not messages or max_depth <= 0:
        return []

    present_ids: Set[int] = {
        int(m["id"]) for m in messages if m.get("id") is not None
    }
    referenced_by_map: Dict[int, Set[int]] = {}
    pending_ids: Set[int] = set()

    for m in messages:
        mid = m.get("id")
        parent_id = m.get("reply_to_id")
        if mid is None or parent_id is None:
            continue
        p_int = int(parent_id)
        if p_int not in present_ids:
            pending_ids.add(p_int)
            referenced_by_map.setdefault(p_int, set()).add(int(mid))

    if not pending_ids:
        return []

    cur = conn.cursor()
    visited: Set[int] = set(present_ids)
    fetched_by_id: Dict[int, Dict[str, Any]] = {}

    for _ in range(max_depth):
        batch = sorted(pid for pid in pending_ids if pid not in visited)
        if not batch:
            break
        pending_ids.clear()

        placeholders = ",".join("?" for _ in batch)
        sql = f"""
        SELECT id, date, sender, reply_to_id, thread_id, text
        FROM messages
        WHERE id IN ({placeholders})
        """
        params: List[Any] = list(batch)
        if chat_id:
            sql += " AND chat_id = ?"
            params.append(chat_id)

        cur.execute(sql, params)
        rows = cur.fetchall()
        visited.update(batch)

        for r in rows:
            pid = int(r[0])
            next_parent = r[3]
            fetched_by_id[pid] = {
                "id": pid,
                "date": r[1] or "",
                "sender": r[2] or "Unknown",
                "reply_to_id": next_parent,
                "thread_id": r[4],
                "text": r[5] or "",
            }
            if next_parent is not None:
                np_int = int(next_parent)
                if np_int not in visited:
                    pending_ids.add(np_int)
                    referenced_by_map.setdefault(np_int, set()).add(pid)

    result: List[Dict[str, Any]] = []
    for pid in sorted(fetched_by_id.keys()):
        item = fetched_by_id[pid]
        item["referenced_by"] = sorted(referenced_by_map.get(pid, set()))
        result.append(item)
    return result


def resolve_in_memory_reply_parents(
    all_messages: List[Dict[str, Any]],
    selected_messages: List[Dict[str, Any]],
    max_depth: int = 2,
) -> List[Dict[str, Any]]:
    """Resolve missing reply-to parents from an in-memory message list (no DB connection)."""
    if not all_messages or not selected_messages or max_depth <= 0:
        return []

    by_id: Dict[int, Dict[str, Any]] = {
        int(m["id"]): m for m in all_messages if m.get("id") is not None
    }
    present_ids: Set[int] = {
        int(m["id"]) for m in selected_messages if m.get("id") is not None
    }
    referenced_by_map: Dict[int, Set[int]] = {}
    pending_ids: Set[int] = set()

    for m in selected_messages:
        mid = m.get("id")
        parent_id = m.get("reply_to_id")
        if mid is None or parent_id is None:
            continue
        p_int = int(parent_id)
        if p_int not in present_ids:
            pending_ids.add(p_int)
            referenced_by_map.setdefault(p_int, set()).add(int(mid))

    visited: Set[int] = set(present_ids)
    fetched_by_id: Dict[int, Dict[str, Any]] = {}

    for _ in range(max_depth):
        batch = sorted(pid for pid in pending_ids if pid not in visited)
        if not batch:
            break
        pending_ids.clear()
        visited.update(batch)

        for pid in batch:
            row = by_id.get(pid)
            if not row:
                continue
            next_parent = row.get("reply_to_id")
            fetched_by_id[pid] = {
                "id": pid,
                "date": row.get("date") or "",
                "sender": row.get("sender") or "Unknown",
                "reply_to_id": next_parent,
                "thread_id": row.get("thread_id"),
                "text": row.get("text") or "",
            }
            if next_parent is not None:
                np_int = int(next_parent)
                if np_int not in visited:
                    pending_ids.add(np_int)
                    referenced_by_map.setdefault(np_int, set()).add(pid)

    result: List[Dict[str, Any]] = []
    for pid in sorted(fetched_by_id.keys()):
        item = fetched_by_id[pid]
        item["referenced_by"] = sorted(referenced_by_map.get(pid, set()))
        result.append(item)
    return result


def format_missing_reply_parents_block(
    parents: List[Dict[str, Any]],
    indent: str = "   ",
) -> str:
    """Format auto-attached parent messages as an ASCII header block."""
    if not parents:
        return ""

    lines: List[str] = [
        f"{indent}⬆️  REFERENCED PARENT MESSAGES (outside current window — auto-attached):"
    ]
    for p in parents:
        raw_date = str(p.get("date") or "")
        dt_str = raw_date[:16].replace("T", " ") if len(raw_date) >= 16 else raw_date
        thread_tag = f" (Thread: {p['thread_id']})" if p.get("thread_id") else ""
        reply_prefix = f"[Reply to #{p['reply_to_id']}] " if p.get("reply_to_id") else ""
        fmt_text = format_message_text(p.get("text"), p.get("id"))
        ref_by = p.get("referenced_by") or []
        ref_tag = (
            f"  [← replied to by {', '.join(f'#{rid}' for rid in ref_by)}]"
            if ref_by
            else ""
        )
        lines.append(
            f"{indent}[#{p['id']} | {dt_str}{thread_tag}] {p.get('sender', 'Unknown')}: "
            f"{reply_prefix}{fmt_text}{ref_tag}"
        )
    lines.append(f"{indent}{'-' * 60}")
    return "\n".join(lines)
