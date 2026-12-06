"""Deterministic participant identity helpers (Telegram personal-chat id mapping)."""

import re
import sqlite3
from typing import Optional

_PERSONAL_CHAT_ID_RE = re.compile(r"c_(\d+)")


def subject_sender_from_chat_id(conn: sqlite3.Connection, chat_id: str) -> Optional[str]:
    """Personal Telegram exports: chat_id 'c_<N>' corresponds to sender_id 'user<N>' (the chat partner/subject)."""
    m = _PERSONAL_CHAT_ID_RE.fullmatch((chat_id or "").strip())
    if not m:
        return None
    cur = conn.cursor()
    cur.execute(
        """SELECT trim(sender), COUNT(*) AS cnt FROM messages
           WHERE chat_id = ? AND sender_id = ? AND sender IS NOT NULL AND trim(sender) != ''
           GROUP BY trim(sender) ORDER BY cnt DESC LIMIT 1;""",
        (chat_id, f"user{m.group(1)}"),
    )
    row = cur.fetchone()
    return row[0] if row and row[0] else None
