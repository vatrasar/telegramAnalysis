"""Message and thread search operations (FTS5 full-text and vector semantic)."""

import sqlite3
from typing import List, Dict, Any, Optional, Tuple

from .formatters import format_message_text

try:
    from vector_indexer import search_semantic, search_semantic_batch
except ImportError:
    search_semantic = None
    search_semantic_batch = None

_FTS_BINARY_OPS = {"OR", "AND", "NOT"}


def _build_fts5_query(query: str) -> Tuple[str, str]:
    """Parse user search query into a safe FTS5 MATCH expression and a LIKE fallback string.

    Supports uppercase boolean operators (OR, AND, NOT) and trailing prefix wildcards (term*).
    Adjacent terms without an explicit operator default to AND.
    """
    cleaned_chars = [c if (c.isalnum() or c.isspace() or c in ("*", "_")) else " " for c in query]
    raw_tokens = "".join(cleaned_chars).strip().split()
    if not raw_tokens:
        return "", ""

    expr_parts: List[str] = []
    like_terms: List[str] = []
    expect_term = True

    for tok in raw_tokens:
        if tok in _FTS_BINARY_OPS:
            if not expect_term and expr_parts:
                expr_parts.append(tok)
                expect_term = True
            continue

        is_prefix = tok.endswith("*")
        stem = tok.rstrip("*")
        if not stem:
            continue

        fts_term = f'"{stem}"*' if is_prefix else f'"{stem}"'
        like_terms.append(stem)

        if not expect_term:
            expr_parts.append("AND")
        expr_parts.append(fts_term)
        expect_term = False

    while expr_parts and expr_parts[-1] in _FTS_BINARY_OPS:
        expr_parts.pop()

    if not expr_parts:
        return "", ""

    return " ".join(expr_parts), " ".join(like_terms)


def get_search_messages(
    db_path: str,
    query: str,
    limit: int = 15,
    chat_id: Optional[str] = None,
    sender: Optional[str] = None,
    with_context: int = 0,
    sphere: Optional[str] = None,
    thread_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Search individual messages using FTS5 with optional sender/sphere/thread filters."""
    fts_query, clean_q = _build_fts5_query(query)
    if not fts_query:
        return []

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    # Resolve scoped thread IDs if sphere or thread_id filter is requested
    scoped_threads: Optional[List[str]] = None
    if thread_id:
        if isinstance(thread_id, str):
            scoped_threads = [thread_id.strip()]
        elif isinstance(thread_id, (list, tuple, set)):
            scoped_threads = [str(t).strip() for t in thread_id if str(t).strip()]
    elif sphere and chat_id:
        from .sharding import find_sphere_threads
        s_letter = sphere.strip().upper()
        if s_letter.startswith("SPHERE"):
            s_letter = s_letter.replace("SPHERE", "").strip(" _-:")
        if len(s_letter) > 1:
            s_letter = s_letter[0]
        sp_rows = find_sphere_threads(conn, chat_id, s_letter)
        scoped_threads = [r["thread_id"] for r in sp_rows if r.get("thread_id")]
        if not scoped_threads:
            # Sphere has zero associated threads in database -> return empty immediately
            conn.close()
            return []

    try:
        sql = """
        SELECT mf.message_id, mf.chat_id, coalesce(c.chat_name, mf.chat_id) as chat_name,
               mf.date, mf.sender, mf.thread_id, mf.text
        FROM messages_fts mf
        LEFT JOIN chats c ON mf.chat_id = c.chat_id
        WHERE messages_fts MATCH ?
        """
        p: List[Any] = [fts_query]
        if chat_id:
            sql += " AND mf.chat_id = ? "
            p.append(chat_id)
        if sender:
            sql += " AND mf.sender LIKE ? "
            p.append(f"%{sender}%")
        if scoped_threads is not None:
            ph = ",".join("?" for _ in scoped_threads)
            sql += f" AND mf.thread_id IN ({ph}) "
            p.extend(scoped_threads)
        sql += " ORDER BY rank LIMIT ?; "
        p.append(limit)

        cur.execute(sql, p)
        rows = cur.fetchall()
    except sqlite3.OperationalError:
        sql = """
        SELECT m.id, m.chat_id, coalesce(c.chat_name, m.chat_id), m.date, m.sender, m.thread_id, m.text
        FROM messages m
        LEFT JOIN chats c ON m.chat_id = c.chat_id
        WHERE m.text LIKE ?
        """
        p = [f"%{clean_q}%"]
        if chat_id:
            sql += " AND m.chat_id = ? "
            p.append(chat_id)
        if sender:
            sql += " AND m.sender LIKE ? "
            p.append(f"%{sender}%")
        if scoped_threads is not None:
            ph = ",".join("?" for _ in scoped_threads)
            sql += f" AND m.thread_id IN ({ph}) "
            p.extend(scoped_threads)
        sql += " ORDER BY m.date DESC LIMIT ?; "
        p.append(limit)
        cur.execute(sql, p)
        rows = cur.fetchall()

    conn.close()
    results = [
        {
            "message_id": r[0],
            "chat_id": r[1],
            "chat_name": r[2],
            "date": r[3],
            "sender": r[4],
            "thread_id": r[5],
            "text": r[6]
        }
        for r in rows
    ]

    if with_context > 0 and results:
        from .inspector_context import get_chronological_around
        for item in results:
            ctx_data = get_chronological_around(db_path, item["message_id"], window=with_context, chat_id=item["chat_id"])
            if ctx_data and ctx_data.get("messages"):
                item["context_messages"] = ctx_data["messages"]

    return results


def print_search_messages(query: str, rows: List[Dict[str, Any]], sphere: Optional[str] = None, limit: Optional[int] = None) -> None:
    """Print ASCII search results for individual messages."""
    print("\n" + "=" * 70)
    scope_str = f" [Sphere: {sphere}]" if sphere else ""
    limit_note = " — limit reached, pass higher -n for more" if limit and len(rows) >= limit else ""
    print(f"🔍 MESSAGE SEARCH: '{query}'{scope_str} ({len(rows)} matches{limit_note})")
    print("=" * 70)
    if not rows:
        if sphere:
            print(f"   No matching messages found within assigned Sphere {sphere} threads.")
        else:
            print("   No matching messages found.")
        return

    for r in rows:
        c_label = f" | Chat: {r.get('chat_name', r.get('chat_id'))}" if r.get("chat_name") else ""
        fmt_text = format_message_text(r['text'], r.get('message_id'))
        print(f"\n[#{r['message_id']} | {r['date'][:16].replace('T', ' ')}{c_label}] {r['sender']} (Thread: {r['thread_id']}):")

        ctx_msgs = r.get("context_messages")
        if ctx_msgs:
            print("   --- Surrounding Context ---")
            for cm in ctx_msgs:
                c_text = format_message_text(cm['text'], cm.get('id'))
                date_str = cm['date'][:16].replace('T', ' ')
                if cm.get("is_target"):
                    print(f"   👉 [#{cm['id']} | {date_str}] {cm['sender']}: {c_text}  [MATCH]")
                else:
                    print(f"      [#{cm['id']} | {date_str}] {cm['sender']}: {c_text}")
            print("   " + "-" * 50)
        else:
            print(f"   {fmt_text}")


def get_search_threads_fts(
    db_path: str,
    query: str,
    limit: int = 5,
    chat_id: Optional[str] = None,
    sphere: Optional[str] = None,
    thread_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Search complete threads using FTS5 with optional sphere/thread scoping."""
    fts_query, clean_q = _build_fts5_query(query)
    if not fts_query:
        return []

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    scoped_threads: Optional[List[str]] = None
    if thread_id:
        if isinstance(thread_id, str):
            scoped_threads = [thread_id.strip()]
        elif isinstance(thread_id, (list, tuple, set)):
            scoped_threads = [str(t).strip() for t in thread_id if str(t).strip()]
    elif sphere and chat_id:
        from .sharding import find_sphere_threads
        s_letter = sphere.strip().upper()
        if s_letter.startswith("SPHERE"):
            s_letter = s_letter.replace("SPHERE", "").strip(" _-:")
        if len(s_letter) > 1:
            s_letter = s_letter[0]
        sp_rows = find_sphere_threads(conn, chat_id, s_letter)
        scoped_threads = [r["thread_id"] for r in sp_rows if r.get("thread_id")]
        if not scoped_threads:
            conn.close()
            return []

    try:
        sql = """
        SELECT tf.thread_id, tf.chat_id, coalesce(c.chat_name, tf.chat_id) as chat_name,
               tf.start_date, tf.participants, tf.dialogue_text
        FROM threads_fts tf
        LEFT JOIN chats c ON tf.chat_id = c.chat_id
        WHERE threads_fts MATCH ?
        """
        p: List[Any] = [fts_query]
        if chat_id:
            sql += " AND tf.chat_id = ? "
            p.append(chat_id)
        if scoped_threads is not None:
            ph = ",".join("?" for _ in scoped_threads)
            sql += f" AND tf.thread_id IN ({ph}) "
            p.extend(scoped_threads)
        sql += " ORDER BY rank LIMIT ?; "
        p.append(limit)
        cur.execute(sql, p)
        rows = cur.fetchall()
    except Exception:
        sql = """
        SELECT t.thread_id, t.chat_id, coalesce(c.chat_name, t.chat_id), t.start_date, t.participants, t.dialogue_text
        FROM threads t
        LEFT JOIN chats c ON t.chat_id = c.chat_id
        WHERE t.dialogue_text LIKE ?
        """
        p = [f"%{clean_q}%"]
        if chat_id:
            sql += " AND t.chat_id = ? "
            p.append(chat_id)
        if scoped_threads is not None:
            ph = ",".join("?" for _ in scoped_threads)
            sql += f" AND t.thread_id IN ({ph}) "
            p.extend(scoped_threads)
        sql += " ORDER BY t.start_date DESC LIMIT ?; "
        p.append(limit)
        cur.execute(sql, p)
        rows = cur.fetchall()

    conn.close()
    return [
        {
            "thread_id": r[0],
            "chat_id": r[1],
            "chat_name": r[2],
            "start_date": r[3],
            "participants": r[4],
            "dialogue_text": r[5]
        }
        for r in rows
    ]


def print_search_threads_fts(query: str, rows: List[Dict[str, Any]], sphere: Optional[str] = None, limit: Optional[int] = None) -> None:
    """Print ASCII search results for full dialogue threads."""
    print("\n" + "=" * 70)
    scope_str = f" [Sphere: {sphere}]" if sphere else ""
    limit_note = " — limit reached, pass higher -n for more" if limit and len(rows) >= limit else ""
    print(f"🔍 THREAD SEARCH (FTS5): '{query}'{scope_str} ({len(rows)} matches{limit_note})")
    print("=" * 70)
    if not rows:
        if sphere:
            print(f"   No matching threads found within assigned Sphere {sphere} threads.")
        else:
            print("   No matching threads found.")
        return

    for i, r in enumerate(rows, 1):
        c_label = f" | Chat: {r.get('chat_name', r.get('chat_id'))}" if r.get("chat_name") else ""
        print(f"\n[{i}] Thread: {r['thread_id']}{c_label} | Date: {r['start_date'][:10]} | Parts: {r['participants']}")
        lines = r["dialogue_text"].split("\n")
        preview = "\n".join(lines[:6])
        if len(lines) > 6:
            preview += f"\n   ... ({len(lines) - 6} more messages in thread)"
        print(preview)
        print("-" * 50)


def get_semantic_batch_results(
    db_path: str,
    concepts: List[str],
    top_k: int = 5,
    chat_id: Optional[str] = None,
    participant_filter: Optional[str] = None,
    min_score: Optional[float] = None,
    sphere_filter: Optional[str] = None,
    threads_filter: Optional[List[str]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Execute batch semantic search over multiple psychological concepts."""
    if search_semantic_batch is not None:
        return search_semantic_batch(
            db_path,
            concepts,
            top_k=top_k,
            chat_filter=chat_id,
            participant_filter=participant_filter,
            min_score=min_score,
            sphere_filter=sphere_filter,
            threads_filter=threads_filter,
        )
    elif search_semantic is not None:
        return {
            c: search_semantic(
                db_path,
                c,
                top_k=top_k,
                chat_filter=chat_id,
                participant_filter=participant_filter,
                min_score=min_score,
                sphere_filter=sphere_filter,
                threads_filter=threads_filter,
            )
            for c in concepts
        }
    else:
        print("[!] vector_indexer module not available for semantic queries.")
        return {c: [] for c in concepts}


def print_semantic_results(concept: str, results: List[Dict[str, Any]]) -> None:
    """Print ASCII view of vector semantic search results."""
    print("\n" + "=" * 70)
    print(f"🧠 SEMANTIC CONCEPT MATCHES: '{concept}'")
    print("=" * 70)
    if not results:
        print("No semantic matches found.")
        return

    for i, res in enumerate(results, 1):
        c_label = f" | Chat: {res.get('chat_name', res.get('chat_id'))}" if res.get("chat_name") else ""
        conf_tag = " [LOW CONFIDENCE - below threshold]" if res.get("low_confidence") else ""
        print(f"\n[{i}] Thread: {res['thread_id']}{c_label} | Date: {res['start_date'][:10]} | Relevance Score: {res['score']}{conf_tag}")
        print(f"Participants: {res['participants']}")
        snippet = res.get("snippet")
        if snippet and not snippet.get("is_full_thread") and snippet.get("formatted_snippet"):
            msg_range = f"#{snippet['start_msg_id']}-#{snippet['end_msg_id']} ({snippet['msg_count']} of {snippet['total_messages']} msgs)"
            print(f"   📍 Matched Snippet [{msg_range} | Chunk Score: {snippet.get('score', res['score'])}]:")
            print("   " + "-" * 50)
            for line in snippet["formatted_snippet"].split("\n"):
                print(f"   {line}")
            print("   " + "-" * 50)
            print(f"   (Use --thread {res['thread_id']} if you ever need the full raw thread)")
        else:
            if snippet and snippet.get("reason") == "multi_cluster_fallback":
                print(f"   ℹ️ Multiple topic clusters detected across thread ({snippet.get('total_messages', 0)} msgs). Showing thread:")
            lines = res["dialogue_text"].split("\n")
            preview = "\n".join(lines[:12])
            if len(lines) > 12:
                preview += f"\n   ... ({len(lines) - 12} more messages in thread. Use --thread {res['thread_id']} for complete log)"
            print(preview)
        print("-" * 50)
