"""Grounding helpers for resolving authoritative message senders and timestamps from chat.db."""

import re
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple

from common.scope import is_all_chats_token


_ANCHOR_DATE_RE = re.compile(r"\[([^\]|#]*?)#(\d+)\s*\|\s*(\d{4}-\d{2}-\d{2})([^\]]*)\]")


def normalize_anchor_dates(
    conn: sqlite3.Connection,
    chat_id: Optional[str],
    text: Optional[str],
) -> Tuple[Optional[str], List[str]]:
    """Verify [#ID | YYYY-MM-DD] anchor dates against messages table and auto-correct mismatches."""
    if not text:
        return text, []
    corrections: List[str] = []

    def _replace(match: re.Match) -> str:
        prefix, msg_id_str, claimed_date, suffix = match.groups()
        meta = lookup_message_metadata(conn, chat_id, int(msg_id_str))
        if meta:
            db_date = (meta.get("timestamp") or "")[:10]
            if len(db_date) == 10 and db_date != claimed_date:
                corrections.append(
                    f"Auto-corrected anchor #{msg_id_str} date from {claimed_date} to {db_date} (from messages table)"
                )
                return f"[{prefix}#{msg_id_str} | {db_date}{suffix}]"
        return match.group(0)

    updated = _ANCHOR_DATE_RE.sub(_replace, text)
    return updated, corrections


def lookup_message_metadata(
    conn: sqlite3.Connection,
    chat_id: Optional[str],
    msg_id: int,
) -> Optional[Dict[str, str]]:
    """Look up authoritative sender, date, and thread_id for a message ID in chat.db."""
    if not msg_id or msg_id <= 0:
        return None
    cur = conn.cursor()
    try:
        if chat_id and not is_all_chats_token(chat_id):
            cur.execute(
                "SELECT sender, date, thread_id FROM messages WHERE chat_id = ? AND id = ? LIMIT 1;",
                (chat_id, int(msg_id)),
            )
        else:
            cur.execute(
                "SELECT sender, date, thread_id FROM messages WHERE id = ? LIMIT 1;",
                (int(msg_id),),
            )
        row = cur.fetchone()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
    return {
        "sender": (row[0] or "").strip(),
        "timestamp": (row[1] or "")[:10],
        "thread_id": row[2] or "",
    }


def enrich_quotes_from_db(
    conn: sqlite3.Connection,
    chat_id: Optional[str],
    quotes: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Populate/override quote sender and timestamp from messages table when msg_id exists."""
    for q in quotes:
        m_id = q.get("msg_id")
        if not m_id:
            continue
        meta = lookup_message_metadata(conn, chat_id, int(m_id))
        if not meta:
            continue
        if meta["sender"]:
            q["sender"] = meta["sender"]
        if not q.get("timestamp") and meta["timestamp"]:
            q["timestamp"] = meta["timestamp"]
        if not q.get("thread_id") and meta["thread_id"]:
            q["thread_id"] = meta["thread_id"]
    return quotes


def backfill_quotes_metadata(
    conn: sqlite3.Connection,
    chat_id: Optional[str],
    quotes: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Backfill missing sender/timestamp on exported quotes from messages table."""
    for q in quotes:
        if q.get("sender") and q.get("timestamp"):
            continue
        m_id = q.get("msg_id")
        if not m_id:
            continue
        meta = lookup_message_metadata(conn, chat_id, int(m_id))
        if not meta:
            continue
        if not q.get("sender") and meta["sender"]:
            q["sender"] = meta["sender"]
        if not q.get("timestamp") and meta["timestamp"]:
            q["timestamp"] = meta["timestamp"]
    return quotes


def format_quote_anchor(
    q: Dict[str, Any],
    chat_lbl: Optional[str] = None,
    multi_chat: bool = False,
) -> str:
    """Format quote anchor with date and authoritative Sender label when available."""
    m_id = q.get("msg_id", 0)
    parts: List[str] = [f"{chat_lbl} #{m_id}" if multi_chat and chat_lbl else f"#{m_id}"]
    ts = (q.get("timestamp") or "").strip()
    if ts:
        parts.append(ts[:10])
    sender = (q.get("sender") or "").strip()
    if sender:
        parts.append(f"Sender: {sender}")
    return "[" + " | ".join(parts) + "]"


def check_subject_sender_mismatch(
    subject: Optional[str],
    quotes: List[Dict[str, Any]],
) -> List[str]:
    """Return CLI warnings when a core_evidence quote's DB sender differs from the fact's subject."""
    subj = (subject or "").strip()
    if not subj or "dyad" in subj.lower():
        return []

    subj_low = subj.lower()
    warnings: List[str] = []
    for q in quotes:
        role = (q.get("evidence_role") or "core_evidence").strip().lower()
        if role != "core_evidence":
            continue
        sender = (q.get("sender") or "").strip()
        if not sender:
            continue
        snd_low = sender.lower()
        if subj_low not in snd_low and snd_low not in subj_low:
            warnings.append(
                f"Quote [#{q.get('msg_id')}] has role 'core_evidence' for subject '{subj}', "
                f"but actual sender in chat.db is '{sender}'. If this is the interlocutor's "
                "statement, use --quote-role trigger/reaction/context or verify attribution."
            )
    return warnings


DEFAULT_QUOTE_DISPLAY_CHARS = 400
_LEADING_ANCHOR_RE = re.compile(r"^\s*\[#?\d+(?:\s*\|\s*[^\]]*)?\]\s*")


def strip_leading_quote_anchor(text: str) -> str:
    """Strip a duplicated leading [#ID | ...] prefix from a verbatim quote if present."""
    raw = (text or "").strip()
    if not raw:
        return ""
    stripped = _LEADING_ANCHOR_RE.sub("", raw, count=1).strip()
    return stripped or raw


def format_discovered_quote_line(
    q: Dict[str, Any],
    seen_quotes: Set[Tuple[int, str]],
    max_chars: int = DEFAULT_QUOTE_DISPLAY_CHARS,
) -> str:
    """Format a discovered-fact quote line with anchor dedup, 400-char limit, and repeat collapse."""
    role_tag = f"[{q['evidence_role']}] " if q.get("evidence_role") else ""
    anchor = format_quote_anchor(q)
    cleaned = strip_leading_quote_anchor(q.get("verbatim_quote") or "")
    msg_id = int(q.get("msg_id") or 0)
    if msg_id > 0:
        key = (msg_id, cleaned)
        if key in seen_quotes:
            return f"    ↳ {role_tag}{anchor} (same quote as above — see #{msg_id})"
        seen_quotes.add(key)
    if len(cleaned) > max_chars:
        suffix = f"... [truncated; full: -m {msg_id}]" if msg_id > 0 else "... [truncated]"
        display_text = f"{cleaned[:max_chars].rstrip()}{suffix}"
    else:
        display_text = cleaned
    return f"    ↳ {role_tag}{anchor} {display_text}"
