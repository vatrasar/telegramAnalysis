"""Canonical thread identifier resolver with resilient fallback logic.

Ensures tools like query_chat.py seamlessly resolve thread identifiers even if
callers omit the chat prefix (e.g. passing 't213157' instead of 'c_1027532109_t213157')
or pass numeric anchors.
"""

import sqlite3
from typing import Optional, Union


def resolve_canonical_thread_id(
    db_or_cur: Union[sqlite3.Connection, sqlite3.Cursor],
    identifier: str,
    chat_id: Optional[str] = None
) -> Optional[str]:
    """Resolve a user or agent provided thread identifier into canonical thread_id.

    Resolution strategy:
    1. Exact match in threads.thread_id.
    2. If chat_id provided:
       a. Check f"{chat_id}_{identifier}"
       b. Check f"{chat_id}_t{identifier}" (if identifier is numeric)
       c. Check f"{chat_id}_{identifier[1:]}" (if starts with 't' and already formatted)
    3. Check by LIKE suffix: "%_{identifier}" filtered by chat_id.
    4. If identifier is an integer, try looking up thread_id via messages.id.
    """
    if not identifier:
        return None

    cur = db_or_cur if isinstance(db_or_cur, sqlite3.Cursor) else db_or_cur.cursor()
    clean_id = str(identifier).strip()

    # 1. Exact match (scoped to chat_id if provided)
    if chat_id:
        cur.execute("SELECT thread_id FROM threads WHERE thread_id = ? AND chat_id = ? LIMIT 1;", (clean_id, chat_id))
    else:
        cur.execute("SELECT thread_id FROM threads WHERE thread_id = ? LIMIT 1;", (clean_id,))
    row = cur.fetchone()
    if row:
        return row[0]

    # 2. Try prefixing with chat_id
    if chat_id:
        clean_chat = str(chat_id).strip()
        candidates = [
            f"{clean_chat}_{clean_id}",
            f"{clean_chat}_t{clean_id}",
        ]
        if clean_id.startswith("t") and len(clean_id) > 1:
            candidates.append(f"{clean_chat}_{clean_id}")
            candidates.append(f"{clean_chat}_{clean_id[1:]}")

        for cand in candidates:
            cur.execute("SELECT thread_id FROM threads WHERE thread_id = ? AND chat_id = ? LIMIT 1;", (cand, clean_chat))
            r = cur.fetchone()
            if r:
                return r[0]

        # 3. Try suffix match if unique within chat
        cur.execute(
            "SELECT thread_id FROM threads WHERE chat_id = ? AND (thread_id LIKE ? OR thread_id LIKE ?) LIMIT 2;",
            (clean_chat, f"%_{clean_id}", f"%_{clean_id}_%")
        )
        s_rows = cur.fetchall()
        if len(s_rows) == 1:
            return s_rows[0][0]

    # 4. Message ID lookup fallback
    try:
        msg_id = int(clean_id)
        sql = "SELECT thread_id FROM messages WHERE id = ?"
        params = [msg_id]
        if chat_id:
            sql += " AND chat_id = ?"
            params.append(chat_id)
        cur.execute(sql, params)
        m_row = cur.fetchone()
        if m_row:
            return m_row[0]
    except ValueError:
        pass

    return None
