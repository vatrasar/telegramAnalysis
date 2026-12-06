"""Thread message chunking, JIT embedding, and context-window snippet extraction."""

import sys
import sqlite3
from typing import List, Dict, Any, Optional, Tuple

from common.config import load_config
from .client import (
    DEFAULT_LOCAL_MODEL,
    DEFAULT_OPENROUTER_ENDPOINT,
    is_local_ml_available,
    serialize_vector,
    deserialize_vector,
    dot_product,
    fetch_openrouter_embeddings,
)

DEFAULT_CHUNK_SIZE: int = 5
DEFAULT_CONTEXT_WINDOW: int = 5
SHORT_THREAD_THRESHOLD: int = 15


def init_chunk_vector_table(conn: sqlite3.Connection) -> None:
    """Initialize table for 5-message thread chunk vector embeddings."""
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS thread_chunk_embeddings (
        chunk_id TEXT PRIMARY KEY,
        thread_id TEXT NOT NULL,
        chat_id TEXT NOT NULL,
        chunk_index INTEGER NOT NULL,
        start_msg_id INTEGER NOT NULL,
        end_msg_id INTEGER NOT NULL,
        start_msg_idx INTEGER NOT NULL,
        end_msg_idx INTEGER NOT NULL,
        chunk_text TEXT NOT NULL,
        content_hash TEXT,
        embedding BLOB NOT NULL
    );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chunk_emb_thread ON thread_chunk_embeddings(thread_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chunk_emb_chat ON thread_chunk_embeddings(chat_id);")
    conn.commit()


def get_thread_messages(conn: sqlite3.Connection, thread_id: str) -> List[Dict[str, Any]]:
    """Fetch chronological messages for a single thread."""
    cur = conn.cursor()
    cur.execute("""
        SELECT id, chat_id, date, timestamp, sender, text
        FROM messages
        WHERE thread_id = ?
        ORDER BY timestamp ASC, id ASC
    """, (thread_id,))
    rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "chat_id": r[1],
            "date": r[2],
            "timestamp": r[3],
            "sender": r[4],
            "text": r[5] or ""
        }
        for r in rows
    ]


def chunk_thread_messages(
    messages: List[Dict[str, Any]],
    chunk_size: int = DEFAULT_CHUNK_SIZE
) -> List[Dict[str, Any]]:
    """Partition chronological messages into discrete packets (chunks) of N messages."""
    chunks = []
    if not messages:
        return chunks

    for idx, i in enumerate(range(0, len(messages), chunk_size)):
        slice_msgs = messages[i : i + chunk_size]
        chunk_lines = [
            f"[{m['sender']}]: {m['text']}"
            for m in slice_msgs
            if m.get("text") and m["text"].strip()
        ]
        # In case all messages in slice were media or empty text
        chunk_text = "\n".join(chunk_lines) if chunk_lines else f"[{slice_msgs[0]['sender']}]: <media/action>"
        chunks.append({
            "chunk_index": idx,
            "start_msg_idx": i,
            "end_msg_idx": i + len(slice_msgs) - 1,
            "start_msg_id": slice_msgs[0]["id"],
            "end_msg_id": slice_msgs[-1]["id"],
            "chunk_text": chunk_text,
            "msg_count": len(slice_msgs)
        })
    return chunks


def ensure_threads_chunks_batch_embedded(
    db_path: str,
    thread_ids: List[str],
    chat_id: str,
    config: Optional[Dict[str, Any]] = None
) -> Dict[str, List[Dict[str, Any]]]:
    """Retrieve or JIT-embed 5-message chunks for multiple threads in a single batch API call.

    Guarantees that all missing chunks across all requested threads are embedded together
    in ONE network request instead of separate sequential requests per thread.
    """
    if not thread_ids:
        return {}

    conn = sqlite3.connect(db_path)
    init_chunk_vector_table(conn)
    cur = conn.cursor()

    result_map: Dict[str, List[Dict[str, Any]]] = {tid: [] for tid in thread_ids}
    missing_threads = []

    # 1. Fetch any already cached chunk embeddings
    placeholders = ",".join("?" for _ in thread_ids)
    cur.execute(f"""
        SELECT chunk_id, thread_id, chunk_index, start_msg_id, end_msg_id,
               start_msg_idx, end_msg_idx, chunk_text, content_hash, embedding
        FROM thread_chunk_embeddings
        WHERE thread_id IN ({placeholders})
        ORDER BY thread_id ASC, chunk_index ASC
    """, thread_ids)
    rows = cur.fetchall()

    for r in rows:
        cid, tid, c_idx, s_id, e_id, s_idx, e_idx, c_txt, c_hash, emb_blob = r
        if tid in result_map:
            result_map[tid].append({
                "chunk_id": cid,
                "thread_id": tid,
                "chunk_index": c_idx,
                "start_msg_id": s_id,
                "end_msg_id": e_id,
                "start_msg_idx": s_idx,
                "end_msg_idx": e_idx,
                "chunk_text": c_txt,
                "content_hash": c_hash,
                "vector": deserialize_vector(emb_blob)
            })

    for tid in thread_ids:
        if not result_map[tid]:
            missing_threads.append(tid)

    if not missing_threads:
        conn.close()
        return result_map

    # 2. Build chunks for all missing threads
    chunks_to_embed = []  # List of (tid, chunk_dict)
    for tid in missing_threads:
        msgs = get_thread_messages(conn, tid)
        if not msgs:
            continue
        c_list = chunk_thread_messages(msgs, chunk_size=DEFAULT_CHUNK_SIZE)
        for c in c_list:
            chunks_to_embed.append((tid, c))

    if not chunks_to_embed:
        conn.close()
        return result_map

    # 3. Batch embed ALL chunks across missing threads in ONE API call
    if config is None:
        config = load_config()

    provider = config.get("provider", "openrouter").lower()
    texts_to_embed = [c["chunk_text"] for _, c in chunks_to_embed]

    chunk_vecs = []
    try:
        if provider in ("openrouter", "api", "openai"):
            api_key = config.get("api_key", "")
            if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key:
                conn.close()
                return result_map
            model = config.get("model", "openai/text-embedding-3-small")
            endpoint = config.get("endpoint", DEFAULT_OPENROUTER_ENDPOINT)
            chunk_vecs = fetch_openrouter_embeddings(texts_to_embed, model, api_key, endpoint)
        elif provider == "local" and is_local_ml_available():
            from sentence_transformers import SentenceTransformer
            model_name = config.get("model", DEFAULT_LOCAL_MODEL)
            model = SentenceTransformer(model_name)
            chunk_vecs = model.encode(texts_to_embed, normalize_embeddings=True).tolist()
        else:
            conn.close()
            return result_map
    except Exception as exc:
        print(f"[!] Warning: Batch JIT chunk embedding failed: {exc}", file=sys.stderr)
        conn.close()
        return result_map

    # 4. Insert into SQLite and populate result_map
    del_placeholders = ",".join("?" for _ in missing_threads)
    cur.execute(f"DELETE FROM thread_chunk_embeddings WHERE thread_id IN ({del_placeholders})", missing_threads)
    for (tid, c), vec in zip(chunks_to_embed, chunk_vecs):
        cid = f"{tid}_c{c['chunk_index']}"
        blob = serialize_vector(vec)
        cur.execute("""
            INSERT OR REPLACE INTO thread_chunk_embeddings
            (chunk_id, thread_id, chat_id, chunk_index, start_msg_id, end_msg_id,
             start_msg_idx, end_msg_idx, chunk_text, content_hash, embedding)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            cid, tid, chat_id, c["chunk_index"],
            c["start_msg_id"], c["end_msg_id"],
            c["start_msg_idx"], c["end_msg_idx"],
            c["chunk_text"], None, blob
        ))
        c_copy = dict(c)
        c_copy["chunk_id"] = cid
        c_copy["thread_id"] = tid
        c_copy["vector"] = vec
        result_map[tid].append(c_copy)

    conn.commit()
    conn.close()
    return result_map


def ensure_thread_chunks_embedded(
    db_path: str,
    thread_id: str,
    chat_id: str,
    content_hash: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """Retrieve or JIT-embed 5-message chunks for a specific thread."""
    res = ensure_threads_chunks_batch_embedded(db_path, [thread_id], chat_id, config)
    return res.get(thread_id, [])


def merge_cluster_windows(
    windows: List[Tuple[int, int]],
    merge_gap: int = 1
) -> List[Tuple[int, int]]:
    """Merge overlapping or adjacent message index windows into continuous clusters."""
    if not windows:
        return []
    sorted_wins = sorted(windows, key=lambda w: w[0])
    merged = [sorted_wins[0]]
    for cur_start, cur_end in sorted_wins[1:]:
        prev_start, prev_end = merged[-1]
        if cur_start <= prev_end + merge_gap:
            # Overlapping or adjacent: merge
            merged[-1] = (prev_start, max(prev_end, cur_end))
        else:
            merged.append((cur_start, cur_end))
    return merged


def format_snippet_messages(messages: List[Dict[str, Any]]) -> str:
    """Format a contiguous list of messages into an inspection snippet."""
    lines = []
    for m in messages:
        raw_date = str(m.get("date", ""))
        date_str = raw_date[:16].replace("T", " ") if len(raw_date) >= 16 else raw_date
        txt = m["text"].strip() if m.get("text") else "<empty>"
        lines.append(f"[#{m['id']} | {date_str}] {m['sender']}: {txt}")
    return "\n".join(lines)


def resolve_thread_snippet_with_chunks(
    db_path: str,
    thread_id: str,
    messages: List[Dict[str, Any]],
    chunks: List[Dict[str, Any]],
    query_vec: List[float],
    min_score: Optional[float] = None,
    context_window: int = DEFAULT_CONTEXT_WINDOW
) -> Dict[str, Any]:
    """Score chunks, identify semantic clusters, and extract focused snippets for a single thread."""
    total_msgs = len(messages)
    if total_msgs == 0:
        return {
            "thread_id": thread_id,
            "is_full_thread": True,
            "reason": "empty_thread",
            "score": 0.0,
            "start_msg_id": None,
            "end_msg_id": None,
            "msg_count": 0,
            "total_messages": 0,
            "formatted_snippet": "",
            "cluster_count": 0,
        }

    if total_msgs <= SHORT_THREAD_THRESHOLD:
        return {
            "thread_id": thread_id,
            "is_full_thread": True,
            "reason": "short_thread",
            "score": 0.0,
            "start_msg_id": messages[0]["id"],
            "end_msg_id": messages[-1]["id"],
            "msg_count": total_msgs,
            "total_messages": total_msgs,
            "formatted_snippet": format_snippet_messages(messages),
            "cluster_count": 1,
        }

    if not chunks:
        return {
            "thread_id": thread_id,
            "is_full_thread": True,
            "reason": "no_chunk_embeddings",
            "score": 0.0,
            "start_msg_id": messages[0]["id"],
            "end_msg_id": messages[-1]["id"],
            "msg_count": total_msgs,
            "total_messages": total_msgs,
            "formatted_snippet": format_snippet_messages(messages),
            "cluster_count": 0,
        }

    scored_chunks = []
    for c in chunks:
        c_vec = c.get("vector")
        if c_vec:
            sim = dot_product(query_vec, c_vec)
            scored_chunks.append({"chunk": c, "score": float(sim)})

    if not scored_chunks:
        return {
            "thread_id": thread_id,
            "is_full_thread": True,
            "reason": "vector_calculation_error",
            "score": 0.0,
            "start_msg_id": messages[0]["id"],
            "end_msg_id": messages[-1]["id"],
            "msg_count": total_msgs,
            "total_messages": total_msgs,
            "formatted_snippet": format_snippet_messages(messages),
            "cluster_count": 0,
        }

    threshold = min_score if min_score is not None else 0.50
    matched = [sc for sc in scored_chunks if sc["score"] >= threshold]

    if not matched:
        best_sc = max(scored_chunks, key=lambda x: x["score"])
        if best_sc["score"] >= 0.30:
            matched = [best_sc]
        else:
            c = best_sc["chunk"]
            w_start = max(0, c["start_msg_idx"] - 2)
            w_end = min(total_msgs - 1, c["end_msg_idx"] + 2)
            low_msgs = messages[w_start : w_end + 1]
            return {
                "thread_id": thread_id,
                "is_full_thread": False,
                "reason": "low_similarity",
                "score": round(best_sc["score"], 4),
                "start_msg_id": low_msgs[0]["id"],
                "end_msg_id": low_msgs[-1]["id"],
                "msg_count": len(low_msgs),
                "total_messages": total_msgs,
                "formatted_snippet": f"[!] Low semantic match (best chunk score: {round(best_sc['score'], 3)} < 0.30). Closest snippet:\n" + format_snippet_messages(low_msgs),
                "cluster_count": 0,
            }

    windows = []
    for sc in matched:
        c = sc["chunk"]
        w_start = max(0, c["start_msg_idx"] - context_window)
        w_end = min(total_msgs - 1, c["end_msg_idx"] + context_window)
        windows.append((w_start, w_end))

    merged_clusters = merge_cluster_windows(windows, merge_gap=2)
    top_chunk_score = max(sc["score"] for sc in matched)

    total_snip_msgs = sum(c_end - c_start + 1 for c_start, c_end in merged_clusters)
    if total_snip_msgs >= int(total_msgs * 0.75):
        return {
            "thread_id": thread_id,
            "is_full_thread": True,
            "reason": "cluster_covers_full_thread",
            "score": round(top_chunk_score, 4),
            "start_msg_id": messages[0]["id"],
            "end_msg_id": messages[-1]["id"],
            "msg_count": total_msgs,
            "total_messages": total_msgs,
            "formatted_snippet": format_snippet_messages(messages),
            "cluster_count": len(merged_clusters),
        }

    cluster_lines = []
    for idx, (c_start, c_end) in enumerate(merged_clusters):
        c_msgs = messages[c_start : c_end + 1]
        if idx > 0:
            omitted = c_start - merged_clusters[idx - 1][1] - 1
            if omitted > 0:
                cluster_lines.append(f"   ... [{omitted} messages omitted] ...")
        cluster_lines.append(format_snippet_messages(c_msgs))

    return {
        "thread_id": thread_id,
        "is_full_thread": False,
        "reason": "single_cluster" if len(merged_clusters) == 1 else "multi_cluster_snippets",
        "score": round(top_chunk_score, 4),
        "start_msg_id": messages[merged_clusters[0][0]]["id"],
        "end_msg_id": messages[merged_clusters[-1][1]]["id"],
        "msg_count": total_snip_msgs,
        "total_messages": total_msgs,
        "formatted_snippet": "\n".join(cluster_lines),
        "cluster_count": len(merged_clusters),
    }


def resolve_thread_snippet(
    db_path: str,
    thread_id: str,
    chat_id: str,
    query_vec: List[float],
    content_hash: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    min_score: Optional[float] = None,
    context_window: int = DEFAULT_CONTEXT_WINDOW
) -> Dict[str, Any]:
    """Identify whether a query matches a localized cluster or spans across the thread."""
    conn = sqlite3.connect(db_path)
    messages = get_thread_messages(conn, thread_id)
    conn.close()

    chunks = ensure_thread_chunks_embedded(db_path, thread_id, chat_id, content_hash, config)
    return resolve_thread_snippet_with_chunks(
        db_path=db_path,
        thread_id=thread_id,
        messages=messages,
        chunks=chunks,
        query_vec=query_vec,
        min_score=min_score,
        context_window=context_window
    )


def resolve_thread_snippets_batch(
    db_path: str,
    thread_ids: List[str],
    chat_id: str,
    query_vec: List[float],
    config: Optional[Dict[str, Any]] = None,
    min_score: Optional[float] = None,
    context_window: int = DEFAULT_CONTEXT_WINDOW
) -> Dict[str, Dict[str, Any]]:
    """Batch-resolve focused snippets across multiple threads against a semantic concept in 1 API call."""
    if not thread_ids:
        return {}

    conn = sqlite3.connect(db_path)
    messages_map = {tid: get_thread_messages(conn, tid) for tid in thread_ids}
    conn.close()

    chunks_map = ensure_threads_chunks_batch_embedded(db_path, thread_ids, chat_id, config)

    results = {}
    for tid in thread_ids:
        msgs = messages_map.get(tid, [])
        chunks = chunks_map.get(tid, [])
        results[tid] = resolve_thread_snippet_with_chunks(
            db_path=db_path,
            thread_id=tid,
            messages=msgs,
            chunks=chunks,
            query_vec=query_vec,
            min_score=min_score,
            context_window=context_window
        )
    return results
