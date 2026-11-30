"""Data access helpers for System-1 third-party entity full-archive scanning."""

import re
import sqlite3
from typing import Any, List, Optional, Tuple


def _extract_negative_boundaries(notes: Optional[str]) -> List[str]:
    """Extract 'NOT <Other>' disambiguation boundaries from entity notes."""
    if not notes:
        return []
    return [b.strip() for b in re.findall(r"NOT\s+[^;(]+", notes) if b.strip()]


def _load_entity_metadata(
    conn: sqlite3.Connection,
    chat_id: str,
    entity_name: str,
) -> Tuple[str, List[str]]:
    """Fetch verified role and negative disambiguation boundaries for an entity."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT verified_role, notes
        FROM chat_entities
        WHERE chat_id = ? AND lower(name_or_alias) = lower(?)
        LIMIT 1;
        """,
        (chat_id, entity_name.strip()),
    )
    row = cur.fetchone()
    if not row:
        return "", []
    role = (row[0] or "").strip()
    boundaries = _extract_negative_boundaries(row[1])
    return role, boundaries


def _load_thread_transcripts(
    conn: sqlite3.Connection,
    chat_id: str,
    thread_ids: Optional[List[str]] = None,
) -> List[Tuple[str, List[Tuple[Any, ...]]]]:
    """Preload chronological thread transcripts on the main thread (SQLite thread-safe)."""
    cur = conn.cursor()
    if thread_ids is None:
        cur.execute(
            """
            SELECT thread_id FROM threads
            WHERE chat_id = ?
            ORDER BY start_date ASC;
            """,
            (chat_id,),
        )
        tids = [r[0] for r in cur.fetchall()]
    else:
        unique_tids = list(dict.fromkeys(thread_ids))
        if not unique_tids:
            return []
        placeholders = ",".join("?" for _ in unique_tids)
        cur.execute(
            f"""
            SELECT thread_id FROM threads
            WHERE chat_id = ? AND thread_id IN ({placeholders})
            ORDER BY start_date ASC;
            """,
            [chat_id] + unique_tids,
        )
        tids = [r[0] for r in cur.fetchall()]

    transcripts: List[Tuple[str, List[Tuple[Any, ...]]]] = []
    for tid in tids:
        cur.execute(
            """
            SELECT id, date, sender, text FROM messages
            WHERE chat_id = ? AND thread_id = ?
            ORDER BY date ASC LIMIT 80;
            """,
            (chat_id, tid),
        )
        rows = cur.fetchall()
        if rows:
            transcripts.append((tid, rows))
    return transcripts


def _format_transcript(rows: List[Tuple[Any, ...]], max_chars: int = 24000) -> str:
    """Format thread message rows into a compact transcript string."""
    lines = [f"[#{r[0]} | {r[1]} | {r[2]}]: {r[3][:250]}" for r in rows if r[3]]
    return "\n".join(lines)[:max_chars]
