"""Windowed context retrieval, causal quote chains, and chronological boundary audits."""

import re
import json
import sqlite3
from typing import List, Dict, Any, Optional, Tuple

from .formatters import format_message_text
from .thread_resolver import resolve_canonical_thread_id
from .snippets import get_thread_snippets, print_thread_snippets
from .reply_context import fetch_missing_reply_parents, format_missing_reply_parents_block


def get_quote_chain(db_path: str, msg_id: int, chat_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Trace and extract the exact causal quote chain for a message within its chat stream."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    sql = """
    SELECT m.id, m.chat_id, coalesce(c.chat_name, m.chat_id), m.date, m.sender,
           m.reply_to_id, m.parent_id, m.link_type, m.text
    FROM messages m
    LEFT JOIN chats c ON m.chat_id = c.chat_id
    WHERE m.id = ?
    """
    p: List[Any] = [msg_id]
    if chat_id:
        sql += " AND m.chat_id = ? "
        p.append(chat_id)

    cur.execute(sql, p)
    rows = cur.fetchall()
    if not rows:
        conn.close()
        return None

    target = rows[0]
    c_id = target[1]
    chat_name = target[2]

    # Upstream ancestors in the same chat
    ancestors = []
    curr_parent = target[6] or target[5]
    visited = {msg_id}

    while curr_parent and curr_parent not in visited:
        visited.add(curr_parent)
        cur.execute("""
        SELECT id, date, sender, reply_to_id, parent_id, link_type, text
        FROM messages WHERE chat_id = ? AND id = ?;
        """, (c_id, curr_parent))
        p_row = cur.fetchone()
        if not p_row:
            break
        ancestors.append(p_row)
        curr_parent = p_row[4] or p_row[3]

    ancestors.reverse()

    # Downstream direct replies in the same chat
    cur.execute("""
    SELECT id, date, sender, reply_to_id, parent_id, link_type, text 
    FROM messages 
    WHERE chat_id = ? AND (parent_id = ? OR reply_to_id = ?)
    ORDER BY date ASC
    LIMIT 10;
    """, (c_id, msg_id, msg_id))
    children = cur.fetchall()
    conn.close()

    return {
        "chat_id": c_id,
        "chat_name": chat_name,
        "target_message": {
            "id": target[0],
            "date": target[3],
            "sender": target[4],
            "reply_to_id": target[5],
            "parent_id": target[6],
            "link_type": target[7],
            "text": target[8]
        },
        "ancestors": [
            {
                "id": a[0], "date": a[1], "sender": a[2],
                "reply_to_id": a[3], "parent_id": a[4], "link_type": a[5], "text": a[6]
            }
            for a in ancestors
        ],
        "replies": [
            {
                "id": c[0], "date": c[1], "sender": c[2],
                "reply_to_id": c[3], "parent_id": c[4], "link_type": c[5], "text": c[6]
            }
            for c in children
        ]
    }


def print_quote_chain(c: Dict[str, Any]) -> None:
    """Print ASCII causal quote chain."""
    print("\n" + "=" * 70)
    c_label = f" [Chat: {c.get('chat_name', c.get('chat_id'))}]" if c.get("chat_name") else ""
    print(f"🔗 CAUSAL QUOTE CHAIN FOR MESSAGE #{c['target_message']['id']}{c_label}")
    print("=" * 70)

    if c["ancestors"]:
        print("⬆️  UPSTREAM CONTEXT (What triggered this):")
        for a in c["ancestors"]:
            fmt_a = format_message_text(a['text'], a['id'])
            print(f"   [#{a['id']} | {a['date'][:16].replace('T', ' ')}] {a['sender']}: {fmt_a}")
        print("   " + "-" * 50)

    t = c["target_message"]
    fmt_t = format_message_text(t['text'], t['id'])
    print(f"🎯 TARGET MESSAGE [#{t['id']} | {t['date'][:16].replace('T', ' ')}] {t['sender']}:")
    print(f"   {fmt_t}")

    if c["replies"]:
        print("   " + "-" * 50)
        print("⬇️  DOWNSTREAM REACTIONS (Direct answers to target):")
        for r in c["replies"]:
            fmt_r = format_message_text(r['text'], r['id'])
            print(f"   [#{r['id']} | {r['date'][:16].replace('T', ' ')}] {r['sender']}: {fmt_r}")
    print("=" * 70)


def get_chronological_around(
    db_path: str,
    msg_id: int,
    window: int = 5,
    chat_id: Optional[str] = None,
    in_thread: bool = False,
) -> Optional[Dict[str, Any]]:
    """Retrieve messages surrounding msg_id by timestamp/id, optionally scoped to its thread,

    and auto-attach any missing reply-to parent messages referenced by the window.
    """
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()

        sql = """
        SELECT m.id, m.chat_id, coalesce(c.chat_name, m.chat_id), m.date, m.timestamp,
               m.sender, m.reply_to_id, m.thread_id, m.text
        FROM messages m
        LEFT JOIN chats c ON m.chat_id = c.chat_id
        WHERE m.id = ?
        """
        p: List[Any] = [msg_id]
        if chat_id:
            sql += " AND m.chat_id = ?"
            p.append(chat_id)

        cur.execute(sql, p)
        row = cur.fetchone()
        if not row:
            return None

        t_id, c_id, chat_name, t_date, t_ts, t_sender, t_reply, t_thread, t_text = row

        fallback_notice: Optional[str] = None
        if in_thread and t_thread:
            effective_in_thread = True
            thread_clause = " AND thread_id = ?"
            thread_params: Tuple[Any, ...] = (t_thread,)
        elif in_thread and not t_thread:
            effective_in_thread = False
            fallback_notice = "Target message has no thread_id; falling back to chronological chat window."
            thread_clause = ""
            thread_params = ()
        else:
            effective_in_thread = False
            thread_clause = ""
            thread_params = ()

        # Fetch preceding messages in the same chat (or same thread when effective_in_thread)
        cur.execute(f"""
        SELECT id, date, timestamp, sender, reply_to_id, thread_id, text
        FROM messages
        WHERE chat_id = ?{thread_clause} AND (timestamp < ? OR (timestamp = ? AND id < ?))
        ORDER BY timestamp DESC, id DESC
        LIMIT ?;
        """, (c_id, *thread_params, t_ts, t_ts, t_id, window))
        before_rows = cur.fetchall()
        before_rows.reverse()

        # Fetch subsequent messages in the same chat (or same thread when effective_in_thread)
        cur.execute(f"""
        SELECT id, date, timestamp, sender, reply_to_id, thread_id, text
        FROM messages
        WHERE chat_id = ?{thread_clause} AND (timestamp > ? OR (timestamp = ? AND id > ?))
        ORDER BY timestamp ASC, id ASC
        LIMIT ?;
        """, (c_id, *thread_params, t_ts, t_ts, t_id, window))
        after_rows = cur.fetchall()

        def format_m(r, is_target=False):
            return {
                "id": r[0],
                "date": r[1],
                "timestamp": r[2],
                "sender": r[3],
                "reply_to_id": r[4],
                "thread_id": r[5],
                "text": r[6],
                "is_target": is_target
            }

        all_messages = (
            [format_m(r) for r in before_rows] +
            [format_m((t_id, t_date, t_ts, t_sender, t_reply, t_thread, t_text), is_target=True)] +
            [format_m(r) for r in after_rows]
        )
        referenced_parents = fetch_missing_reply_parents(conn, c_id, all_messages)
    finally:
        conn.close()

    res: Dict[str, Any] = {
        "chat_id": c_id,
        "chat_name": chat_name,
        "target_id": msg_id,
        "target_thread_id": t_thread,
        "in_thread": effective_in_thread,
        "window": window,
        "preceding_count": len(before_rows),
        "subsequent_count": len(after_rows),
        "referenced_parents": referenced_parents,
        "messages": all_messages,
    }
    if fallback_notice:
        res["in_thread_fallback_notice"] = fallback_notice
    return res


def print_chronological_around(c: Dict[str, Any]) -> None:
    """Print ASCII view of chronological or thread-scoped audit window."""
    print("\n" + "=" * 70)
    c_label = f" [Chat: {c.get('chat_name', c.get('chat_id'))}]" if c.get("chat_name") else ""
    if c.get("in_thread"):
        print(f"🧵 THREAD-SCOPED AUDIT WINDOW: Message #{c['target_id']} (Thread: {c.get('target_thread_id')}){c_label} (±{c['window']} msgs)")
    else:
        print(f"⏱️  CHRONOLOGICAL AUDIT WINDOW: Message #{c['target_id']}{c_label} (±{c['window']} msgs)")
    if c.get("in_thread_fallback_notice"):
        print(f"   [!] Notice: {c['in_thread_fallback_notice']}")
    print("=" * 70)
    if c.get("referenced_parents"):
        print(format_missing_reply_parents_block(c["referenced_parents"]))
    for m in c["messages"]:
        is_target = m.get("is_target", False)
        prefix = f"[Reply to #{m['reply_to_id']}] " if m.get("reply_to_id") else ""
        thread_tag = f" (Thread: {m['thread_id']})" if m.get("thread_id") else ""
        dt_str = m['date'][:16].replace('T', ' ')
        fmt_text = format_message_text(m['text'], m['id'])
        if is_target:
            print("-" * 70)
            print(f"👉 [#{m['id']} | {dt_str}{thread_tag}] {m['sender']}: {prefix}{fmt_text}  [AUDITED TARGET]")
            print("-" * 70)
        else:
            print(f"   [#{m['id']} | {dt_str}{thread_tag}] {m['sender']}: {prefix}{fmt_text}")
    print("=" * 70)
    distinct_threads = {m.get("thread_id") for m in c["messages"] if m.get("thread_id")}
    if not c.get("in_thread") and len(distinct_threads) > 1:
        tid_hint = c.get("target_thread_id") or "<thread_id>"
        print(
            f"💡 Tip: Multiple threads interleaved here. Use --around {c['target_id']} -n {c['window']} --in-thread "
            f"for thread-only context, or -t {tid_hint} for the full thread."
        )
    if c.get("referenced_parents"):
        print(
            f"💡 Tip: Missing reply parent(s) auto-attached above. For the full vertical reply tree, run: "
            f"python3 .agents/scripts/query_chat.py -C {c.get('chat_id')} -c {c['target_id']}"
        )
