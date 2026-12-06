"""Semantic search algorithms with FTS5 BM25 fallback."""

import sys
import sqlite3
from typing import List, Dict, Any, Optional

from common.config import load_config
from common.scope import is_all_chats_token
from .client import (
    DEFAULT_LOCAL_MODEL,
    DEFAULT_OPENROUTER_ENDPOINT,
    is_local_ml_available,
    deserialize_vector,
    dot_product,
    fetch_openrouter_embeddings,
)
from .indexer import index_threads, index_facts
from .chunks import resolve_thread_snippet, DEFAULT_CONTEXT_WINDOW
from query_engine.fact_router_decider import sql_sphere_match_clause, sql_sphere_match_param


DEFAULT_MIN_SCORE: float = 0.55
SOFT_FALLBACK_FLOOR: float = 0.45


def _fts5_fallback_search(
    cur: sqlite3.Cursor,
    queries: List[str],
    top_k: int = 5,
    chat_filter: Optional[str] = None,
    participant_filter: Optional[str] = None
) -> Dict[str, List[Dict[str, Any]]]:
    """Execute BM25 search over threads_fts as a fallback when vector embeddings are unavailable."""
    results_map: Dict[str, List[Dict[str, Any]]] = {}
    for query in queries:
        clean_q = "".join(c if c.isalnum() or c.isspace() else " " for c in query).strip()
        words = clean_q.split()
        if not words:
            results_map[query] = []
            continue
        terms = []
        for w in words:
            terms.append(f'"{w}"')
            if len(w) >= 5:
                stem = w[:-2] if w.endswith(('ść', 'ch', 'em', 'om', 'ów', 'mi')) else (w[:-1] if w.endswith(('a', 'e', 'y', 'i', 'o', 'u', 'ę', 'ą')) else w)
                if len(stem) >= 3:
                    terms.append(f'"{stem}"*')
        match_query = " OR ".join(terms)
        try:
            sql = """
            SELECT tf.thread_id, tf.chat_id, coalesce(c.chat_name, tf.chat_id) as chat_name,
                   tf.start_date, tf.participants, tf.dialogue_text, bm25(threads_fts) as rank
            FROM threads_fts tf
            LEFT JOIN chats c ON tf.chat_id = c.chat_id
            WHERE threads_fts MATCH ?
            """
            p = [match_query]
            if chat_filter:
                sql += " AND (tf.chat_id = ? OR c.chat_name = ? OR c.chat_name LIKE ?) "
                p.extend([chat_filter, chat_filter, f"%{chat_filter}%"])
            if participant_filter and str(participant_filter).strip():
                sql += " AND lower(tf.participants) LIKE ? "
                p.append(f"%{str(participant_filter).strip().lower()}%")
            sql += " ORDER BY rank ASC LIMIT ?; "
            p.append(top_k)

            cur.execute(sql, p)
            q_res = []
            for r in cur.fetchall():
                q_res.append({
                    "thread_id": r[0],
                    "chat_id": r[1],
                    "chat_name": r[2],
                    "start_date": r[3],
                    "participants": r[4],
                    "dialogue_text": r[5],
                    "score": round(-float(r[6]), 3)
                })
            results_map[query] = q_res
        except Exception:
            results_map[query] = []
    return results_map


def search_semantic_batch(
    db_path: str,
    queries: List[str],
    top_k: int = 5,
    chat_filter: Optional[str] = None,
    participant_filter: Optional[str] = None,
    min_score: Optional[float] = None,
    sphere_filter: Optional[str] = None,
    threads_filter: Optional[List[str]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Search conversation threads by multiple semantic concepts in a single batch pass."""
    if not queries:
        return {}

    config = load_config()
    effective_min_score = min_score if min_score is not None else float(config.get("min_semantic_score", DEFAULT_MIN_SCORE))
    provider = config.get("provider", "openrouter").lower()

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_embeddings'")
    if cur.fetchone()[0] == 0:
        table_exists = False
    else:
        cur.execute("SELECT count(*) FROM thread_embeddings")
        table_exists = cur.fetchone()[0] > 0

    has_openrouter = provider in ("openrouter", "api", "openai") and config.get("api_key") and "YOUR_OPENROUTER_API_KEY" not in config.get("api_key", "")
    has_local = provider == "local" and is_local_ml_available()

    if not table_exists:
        if has_openrouter or has_local:
            print("[*] Vectors not yet indexed. Generating embeddings now...")
            conn.close()
            index_threads(db_path, chat_filter=chat_filter)
            conn = sqlite3.connect(db_path)
            cur = conn.cursor()
        else:
            print(f"\n[!] WARNING: Database '{db_path}' contains NO vector embeddings!", file=sys.stderr)
            print("    Embedding configuration in config/embeddings_config.json is missing or placeholder.", file=sys.stderr)
            print("    Falling back to lexical FTS5 (BM25) search. Real semantic embeddings were NOT used.", file=sys.stderr)
            print("    To fix: Complete setup ('python3 .agents/scripts/setup_config.py') and run vector indexing ('python3 .agents/scripts/vector_indexer.py --db <db> --index').\n", file=sys.stderr)
            res = _fts5_fallback_search(cur, queries, top_k, chat_filter, participant_filter)
            conn.close()
            return res

    # Generate query embeddings in batch
    if provider in ("openrouter", "api", "openai"):
        api_key = config.get("api_key", "")
        if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key:
            print(f"\n[!] WARNING: Valid OpenRouter API key not configured in config/embeddings_config.json.", file=sys.stderr)
            print("    Falling back to lexical FTS5 (BM25) search. Real semantic embeddings were NOT used.\n", file=sys.stderr)
            res = _fts5_fallback_search(cur, queries, top_k, chat_filter, participant_filter)
            conn.close()
            return res
        model = config.get("model", "openai/text-embedding-3-small")
        endpoint = config.get("endpoint", DEFAULT_OPENROUTER_ENDPOINT)
        query_vecs = fetch_openrouter_embeddings(queries, model, api_key, endpoint)
    else:
        if not is_local_ml_available():
            print(f"\n[!] WARNING: Local sentence-transformers is not available.", file=sys.stderr)
            print("    Falling back to lexical FTS5 (BM25) search.\n", file=sys.stderr)
            res = _fts5_fallback_search(cur, queries, top_k, chat_filter, participant_filter)
            conn.close()
            return res
        from sentence_transformers import SentenceTransformer
        model_name = config.get("model", DEFAULT_LOCAL_MODEL)
        model = SentenceTransformer(model_name)
        query_vecs = model.encode(queries, normalize_embeddings=True).tolist()

    cur.execute("PRAGMA table_info(thread_embeddings);")
    cols = {c[1] for c in cur.fetchall()}
    has_hash = "content_hash" in cols
    hash_col = ", te.content_hash" if has_hash else ", NULL as content_hash"

    # Read stored thread vectors
    sql = f"""
    SELECT te.thread_id, te.chat_id, coalesce(c.chat_name, te.chat_id) as chat_name,
           te.start_date, te.participants, te.dialogue_text, te.embedding{hash_col}
    FROM thread_embeddings te
    LEFT JOIN chats c ON te.chat_id = c.chat_id
    WHERE 1=1
    """
    params = []
    if chat_filter:
        sql += " AND (te.chat_id = ? OR c.chat_name = ? OR c.chat_name LIKE ?) "
        params.extend([chat_filter, chat_filter, f"%{chat_filter}%"])
    if participant_filter and str(participant_filter).strip():
        sql += " AND lower(te.participants) LIKE ? "
        params.append(f"%{str(participant_filter).strip().lower()}%")

    if sphere_filter:
        from query_engine.sharding import find_sphere_threads
        s_threads = find_sphere_threads(conn, chat_filter or "", sphere_filter)
        s_tids = {t["thread_id"] for t in s_threads}
        if threads_filter:
            s_tids = s_tids.intersection(set(threads_filter))
        if not s_tids:
            conn.close()
            return {q: [] for q in queries}
        placeholders = ",".join("?" for _ in s_tids)
        sql += f" AND te.thread_id IN ({placeholders}) "
        params.extend(list(s_tids))
    elif threads_filter:
        placeholders = ",".join("?" for _ in threads_filter)
        sql += f" AND te.thread_id IN ({placeholders}) "
        params.extend(list(threads_filter))

    cur.execute(sql, params)
    thread_rows = []
    for r in cur.fetchall():
        thread_rows.append((r[0], r[1], r[2], r[3], r[4], r[5], deserialize_vector(r[6]), r[7]))

    # Load any already-cached chunk embeddings so single-sentence hits in long threads are not drowned out
    chunk_vecs_by_thread: Dict[str, List[List[float]]] = {}
    if thread_rows:
        cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_chunk_embeddings'")
        if cur.fetchone()[0] > 0:
            t_ids = [row[0] for row in thread_rows]
            for i in range(0, len(t_ids), 500):
                batch_ids = t_ids[i : i + 500]
                ph = ",".join("?" for _ in batch_ids)
                cur.execute(
                    f"SELECT thread_id, embedding FROM thread_chunk_embeddings WHERE thread_id IN ({ph})",
                    batch_ids,
                )
                for tid, emb_blob in cur.fetchall():
                    chunk_vecs_by_thread.setdefault(tid, []).append(deserialize_vector(emb_blob))

    conn.close()

    results_map: Dict[str, List[Dict[str, Any]]] = {}
    for q_text, q_vec in zip(queries, query_vecs):
        scored = []
        soft_candidates = []
        for t_id, c_id, c_name, s_date, parts, text, emb, c_hash in thread_rows:
            sim = dot_product(q_vec, emb)
            c_vecs = chunk_vecs_by_thread.get(t_id)
            if c_vecs:
                best_chunk_sim = max(dot_product(q_vec, cv) for cv in c_vecs)
                if best_chunk_sim > sim:
                    sim = best_chunk_sim

            entry = {
                "thread_id": t_id,
                "chat_id": c_id,
                "chat_name": c_name,
                "start_date": s_date,
                "participants": parts,
                "dialogue_text": text,
                "content_hash": c_hash,
                "score": round(float(sim), 4),
            }
            if effective_min_score is None or sim >= effective_min_score:
                scored.append(entry)
            elif sim >= SOFT_FALLBACK_FLOOR:
                soft_entry = dict(entry)
                soft_entry["low_confidence"] = True
                soft_candidates.append(soft_entry)

        if scored:
            scored.sort(key=lambda x: x["score"], reverse=True)
            top_threads = scored[:top_k]
        else:
            soft_candidates.sort(key=lambda x: x["score"], reverse=True)
            top_threads = soft_candidates[:top_k]

        # Extract focused snippets on-demand for top matching threads
        for item in top_threads:
            try:
                snip = resolve_thread_snippet(
                    db_path=db_path,
                    thread_id=item["thread_id"],
                    chat_id=item["chat_id"],
                    query_vec=q_vec,
                    content_hash=item.get("content_hash"),
                    config=config,
                    min_score=effective_min_score,
                    context_window=DEFAULT_CONTEXT_WINDOW
                )
                item["snippet"] = snip
            except Exception:
                item["snippet"] = None

        results_map[q_text] = top_threads

    return results_map


def search_semantic(
    db_path: str,
    query: str,
    top_k: int = 5,
    chat_filter: Optional[str] = None,
    participant_filter: Optional[str] = None,
    min_score: Optional[float] = None,
    sphere_filter: Optional[str] = None,
    threads_filter: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Search conversation threads by a single semantic concept."""
    res = search_semantic_batch(
        db_path,
        [query],
        top_k=top_k,
        chat_filter=chat_filter,
        participant_filter=participant_filter,
        min_score=min_score,
        sphere_filter=sphere_filter,
        threads_filter=threads_filter,
    )
    return res.get(query, [])


def search_semantic_facts(
    db_path: str,
    query: str,
    top_k: int = 5,
    chat_filter: Optional[str] = None,
    sphere_filter: Optional[str] = None,
    subject_filter: Optional[str] = None,
    min_score: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Search discovered facts semantically using vector similarity or keyword fallback."""
    effective_chat = None if (not chat_filter or is_all_chats_token(chat_filter)) else chat_filter
    config = load_config()
    provider = config.get("provider", "openrouter").lower()
    effective_min_score = min_score if min_score is not None else float(config.get("min_semantic_score", DEFAULT_MIN_SCORE))
    api_key = config.get("api_key", "")
    has_openrouter = (
        provider in ("openrouter", "api", "openai")
        and bool(api_key)
        and "YOUR_OPENROUTER_API_KEY" not in api_key
    )
    has_local = provider == "local" and is_local_ml_available()

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='fact_embeddings';")
    if cur.fetchone()[0] == 0:
        from .indexer import init_fact_vector_table
        init_fact_vector_table(conn)

    # Auto-index any discovered_facts missing from fact_embeddings when a provider is available.
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='discovered_facts';")
    if cur.fetchone()[0] > 0 and (has_openrouter or has_local):
        missing_sql = (
            "SELECT count(*) FROM discovered_facts f "
            "LEFT JOIN fact_embeddings fe ON f.fact_id = fe.fact_id "
            "WHERE fe.fact_id IS NULL"
        )
        missing_params: List[Any] = []
        if effective_chat:
            missing_sql += " AND f.chat_id = ?"
            missing_params.append(effective_chat)
        cur.execute(missing_sql, missing_params)
        missing_count = int(cur.fetchone()[0])
        if missing_count > 0:
            conn.close()
            try:
                index_facts(db_path, chat_filter=effective_chat)
            except (RuntimeError, ValueError, OSError) as exc:
                print(
                    f"[!] Warning: Auto-indexing {missing_count} missing fact(s) failed ({exc}).",
                    file=sys.stderr,
                )
            conn = sqlite3.connect(db_path)
            cur = conn.cursor()

    query_vec = None
    if has_openrouter:
        try:
            model = config.get("model", "openai/text-embedding-3-small")
            endpoint = config.get("endpoint", DEFAULT_OPENROUTER_ENDPOINT)
            q_embs = fetch_openrouter_embeddings([query], model, api_key, endpoint)
            if q_embs:
                query_vec = q_embs[0]
        except (RuntimeError, ValueError, OSError) as exc:
            print(
                f"[!] Warning: Semantic fact embedding failed ({exc}). Falling back to keyword LIKE search.",
                file=sys.stderr,
            )
    elif has_local:
        try:
            from sentence_transformers import SentenceTransformer
            model = SentenceTransformer(config.get("model", DEFAULT_LOCAL_MODEL))
            query_vec = model.encode([query], normalize_embeddings=True).tolist()[0]
        except (RuntimeError, ValueError, OSError) as exc:
            print(
                f"[!] Warning: Local semantic fact embedding failed ({exc}). Falling back to keyword LIKE search.",
                file=sys.stderr,
            )

    if query_vec is None:
        sql = """
        SELECT f.fact_id, f.chat_id, f.category, f.sphere_id, f.fact_summary, f.verbatim_quote, f.thread_id, f.anchor_msg_id, coalesce(f.subject, '')
        FROM discovered_facts f
        WHERE (lower(f.fact_summary) LIKE ? OR lower(f.verbatim_quote) LIKE ?)
        """
        params: List[Any] = [f"%{query.lower()}%", f"%{query.lower()}%"]
        if effective_chat:
            sql += " AND f.chat_id = ? "
            params.append(effective_chat)
        if subject_filter and str(subject_filter).strip():
            sql += " AND (lower(f.subject) = lower(?) OR f.subject = '' OR f.subject IS NULL) "
            params.append(str(subject_filter).strip())
        if sphere_filter:
            sql += f" AND {sql_sphere_match_clause('f.sphere_id')} "
            params.append(sql_sphere_match_param(sphere_filter))
        sql += " LIMIT ? "
        params.append(top_k)
        cur.execute(sql, params)
        res = [
            {"fact_id": r[0], "chat_id": r[1], "category": r[2], "sphere_id": r[3], "fact_summary": r[4], "verbatim_quote": r[5], "thread_id": r[6], "anchor_msg_id": r[7], "subject": r[8], "score": 1.0}
            for r in cur.fetchall()
        ]
        conn.close()
        return res

    sql = """
    SELECT fe.fact_id, fe.chat_id, fe.category, fe.sphere_id, fe.fact_summary, fe.verbatim_quote,
           f.thread_id, f.anchor_msg_id, fe.embedding, coalesce(fe.subject, '')
    FROM fact_embeddings fe
    LEFT JOIN discovered_facts f ON fe.fact_id = f.fact_id
    WHERE 1=1
    """
    f_params: List[Any] = []
    if effective_chat:
        sql += " AND fe.chat_id = ? "
        f_params.append(effective_chat)
    if subject_filter and str(subject_filter).strip():
        sql += " AND (lower(fe.subject) = lower(?) OR fe.subject = '' OR fe.subject IS NULL) "
        f_params.append(str(subject_filter).strip())
    if sphere_filter:
        sql += f" AND {sql_sphere_match_clause('fe.sphere_id')} "
        f_params.append(sql_sphere_match_param(sphere_filter))

    cur.execute(sql, f_params)
    scored = []
    for r in cur.fetchall():
        emb = deserialize_vector(r[8])
        sim = dot_product(query_vec, emb)
        if effective_min_score is not None and sim < effective_min_score:
            continue
        scored.append({
            "fact_id": r[0],
            "chat_id": r[1],
            "category": r[2],
            "sphere_id": r[3],
            "fact_summary": r[4],
            "verbatim_quote": r[5],
            "thread_id": r[6],
            "anchor_msg_id": r[7],
            "subject": r[9],
            "score": round(float(sim), 4)
        })
    conn.close()
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_k]
