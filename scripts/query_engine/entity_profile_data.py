"""Data access helpers for System-1 third-party entity full-archive scanning."""

import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from .interlocutor_dyad import get_primary_interlocutor


def _extract_negative_boundaries(
    notes: Optional[str],
    associated_descriptors: Optional[str] = None,
) -> List[str]:
    """Extract 'NOT <Other>' and 'Boundaries: ...' disambiguation rules from entity metadata."""
    seen: List[str] = []
    seen_lower: set[str] = set()
    for text in (associated_descriptors, notes):
        if not text:
            continue
        for match in re.findall(r"NOT\s+[^;(]+", text):
            cleaned = match.strip(" ;.")
            if cleaned and cleaned.lower() not in seen_lower:
                seen.append(cleaned)
                seen_lower.add(cleaned.lower())
        for match in re.findall(r"Boundaries:\s*([^;\n]+)", text, flags=re.IGNORECASE):
            cleaned = match.strip(" ;.")
            if cleaned and cleaned.lower() not in seen_lower:
                seen.append(cleaned)
                seen_lower.add(cleaned.lower())
    return seen


def _extract_entity_context(
    associated_descriptors: Optional[str],
    notes: Optional[str] = None,
    max_chars: int = 300,
) -> str:
    """Extract clean identifying context from entity descriptors/notes (excluding anchors/boundaries)."""
    for raw in (associated_descriptors, notes):
        if not raw:
            continue
        cleaned = re.sub(r"Anchors:\s*[^;]+;?", "", raw, flags=re.IGNORECASE)
        cleaned = re.sub(r"Aliases:\s*[^;]+;?", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"Boundaries:\s*.*$", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bContext:\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = " ".join(cleaned.split()).strip(" ;.")
        if cleaned:
            return cleaned[:max_chars]
    return ""


def _load_entity_anchor_threads(
    conn: sqlite3.Connection,
    chat_id: str,
    associated_descriptors: Optional[str],
    notes: Optional[str] = None,
    first_msg_id: Optional[int] = None,
) -> List[str]:
    """Resolve chronological thread IDs for registered message anchors of an entity."""
    msg_ids: List[int] = []
    if first_msg_id is not None:
        try:
            msg_ids.append(int(first_msg_id))
        except (TypeError, ValueError):
            pass

    for text in (associated_descriptors, notes):
        if not text:
            continue
        pre_bounds = re.split(r"Boundaries:", text, flags=re.IGNORECASE)[0]
        found = [int(x) for x in re.findall(r"#(\d+)", pre_bounds)]
        if found:
            msg_ids.extend(found)
            break

    unique_ids = list(dict.fromkeys(msg_ids))
    if not unique_ids:
        return []

    placeholders = ",".join("?" for _ in unique_ids)
    cur = conn.cursor()
    try:
        cur.execute(
            f"""
            SELECT DISTINCT m.thread_id
            FROM messages m
            LEFT JOIN threads t ON t.chat_id = m.chat_id AND t.thread_id = m.thread_id
            WHERE m.chat_id = ? AND m.id IN ({placeholders}) AND m.thread_id IS NOT NULL
            ORDER BY COALESCE(t.start_date, m.date) ASC;
            """,
            [chat_id] + unique_ids,
        )
        return [r[0] for r in cur.fetchall() if r[0]]
    except sqlite3.OperationalError:
        return []


def _build_interlocutor_boundary(
    conn: sqlite3.Connection,
    chat_id: str,
    role: str,
    existing_boundaries: List[str],
) -> Optional[str]:
    """Build automatic negative boundary against the primary chat interlocutor for non-interlocutor entities."""
    if "interlocutor" in (role or "").lower():
        return None
    try:
        interlocutor = get_primary_interlocutor(conn, chat_id)
    except sqlite3.OperationalError:
        return None
    if not interlocutor:
        return None
    low_inter = interlocutor.lower()
    if any(low_inter in b.lower() for b in existing_boundaries):
        return None
    return f"Distinct from primary chat interlocutor ({interlocutor})"


def _load_entity_profile_context(
    conn: sqlite3.Connection,
    chat_id: str,
    entity_name: str,
) -> Dict[str, Any]:
    """Load full disambiguation context (role, boundaries, context summary, anchor threads) for an entity."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT verified_role, associated_descriptors, notes, first_msg_id
        FROM chat_entities
        WHERE chat_id = ? AND lower(name_or_alias) = lower(?)
        LIMIT 1;
        """,
        (chat_id, entity_name.strip()),
    )
    row = cur.fetchone()
    if not row:
        return {"role": "", "boundaries": [], "context": "", "anchor_thread_ids": []}

    role = (row[0] or "").strip()
    desc = row[1]
    notes = row[2]
    first_msg_id = row[3]
    boundaries = _extract_negative_boundaries(notes, desc)
    inter_bound = _build_interlocutor_boundary(conn, chat_id, role, boundaries)
    if inter_bound:
        boundaries.append(inter_bound)

    return {
        "role": role,
        "boundaries": boundaries,
        "context": _extract_entity_context(desc, notes),
        "anchor_thread_ids": _load_entity_anchor_threads(conn, chat_id, desc, notes, first_msg_id),
    }


def _load_entity_metadata(
    conn: sqlite3.Connection,
    chat_id: str,
    entity_name: str,
) -> Tuple[str, List[str]]:
    """Fetch verified role and negative disambiguation boundaries for an entity."""
    ctx = _load_entity_profile_context(conn, chat_id, entity_name)
    return ctx["role"], ctx["boundaries"]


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
