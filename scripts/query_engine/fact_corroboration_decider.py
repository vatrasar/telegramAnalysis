"""System-1 Fact Corroboration & Hybrid Vector+Anchor Deduplication Decider.

Evaluates newly discovered facts against ALL existing facts in SQLite for a chat
without an arbitrary oldest-30 blind spot:
1. Priority 1 (Deterministic, Cross-Sphere): facts sharing the same `thread_id`
   or any quote `msg_id` in `fact_quotes`.
2. Priority 2 (Full-Archive Semantic, Cross-Sphere): top-K most similar facts
   across all `fact_embeddings` for the chat (lazily backfilling any missing
   embeddings in one batch).
3. Final Judge: single OpenRouter Decisions API (`choice` + `noul`) call over
   the merged candidate shortlist (<= 25 options).
"""

import json
import sqlite3
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from common.config import get_api_key, load_config
from vector_engine.client import (
    DEFAULT_LOCAL_MODEL,
    DEFAULT_OPENROUTER_ENDPOINT,
    deserialize_vector,
    dot_product,
    fetch_openrouter_embeddings,
    is_local_ml_available,
    serialize_vector,
)
from vector_engine.indexer import init_fact_vector_table

EmbedFn = Callable[[List[str]], List[List[float]]]
MAX_DECIDER_CANDIDATES = 25
DEFAULT_VECTOR_TOP_K = 15
SAME_CATEGORY_NOUL_THRESHOLD = 0.75
CROSS_CATEGORY_NOUL_THRESHOLD = 0.85


def _is_decision_model(model_name: str) -> bool:
    """Check if model supports native OpenRouter Decisions API."""
    m = model_name.lower()
    return "decider" in m or "systemone" in m or "jev" in m


def _call_decisions_api(
    state: str,
    questions: Dict[str, Any],
    api_key: str,
    model: str,
    max_retries: int = 3,
) -> Dict[str, Any]:
    """Execute decision schema query via OpenRouter Decisions API."""
    url = "https://openrouter.ai/api/alpha/decisions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "System-1 Fact Corroboration Decider",
    }
    payload = {"model": model, "state": state, "questions": questions}
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=35) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("answers", {})
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(2.0 ** attempt)
                continue
            raise RuntimeError(f"OpenRouter Decisions API HTTP {e.code}: {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.5 ** attempt)
                continue
            raise e
    return {}


def _embed_texts(
    texts: List[str],
    api_key: Optional[str] = None,
    embed_fn: Optional[EmbedFn] = None,
) -> Optional[List[List[float]]]:
    """Embed a batch of fact texts using configured provider or injected embed_fn."""
    if not texts:
        return []
    if embed_fn is not None:
        return embed_fn(texts)

    config = load_config()
    provider = config.get("provider", "openrouter").lower()
    if provider == "local":
        if not is_local_ml_available():
            return None
        from sentence_transformers import SentenceTransformer
        model_name = config.get("model") or DEFAULT_LOCAL_MODEL
        model = SentenceTransformer(model_name)
        return model.encode(texts, show_progress_bar=False).tolist()

    resolved_key = api_key or get_api_key() or config.get("api_key")
    if not resolved_key or "YOUR_OPENROUTER_API_KEY" in resolved_key:
        return None
    emb_model = config.get("model") or "qwen/qwen3-embedding-8b"
    endpoint = config.get("endpoint") or DEFAULT_OPENROUTER_ENDPOINT
    return fetch_openrouter_embeddings(texts, emb_model, resolved_key, endpoint, max_retries=3)


def _format_fact_embed_text(category: str, sphere_id: Optional[str], summary: str) -> str:
    return f"[{category or 'general'} | Sphere {sphere_id or 'General'}] {summary.strip()}"


def upsert_fact_embedding(
    conn: sqlite3.Connection,
    fact_id: int,
    chat_id: str,
    category: str,
    sphere_id: Optional[str],
    fact_summary: str,
    verbatim_quote: str = "",
    subject: str = "",
    embedding: Optional[List[float]] = None,
    api_key: Optional[str] = None,
    embed_fn: Optional[EmbedFn] = None,
) -> bool:
    """Persist a single fact's vector embedding into `fact_embeddings`."""
    init_fact_vector_table(conn)
    vec = embedding
    if vec is None:
        try:
            vecs = _embed_texts(
                [_format_fact_embed_text(category, sphere_id, fact_summary)],
                api_key=api_key,
                embed_fn=embed_fn,
            )
            vec = vecs[0] if vecs else None
        except Exception:
            return False
    if not vec:
        return False

    conn.execute(
        """
        INSERT OR REPLACE INTO fact_embeddings
        (fact_id, chat_id, category, sphere_id, fact_summary, verbatim_quote, embedding, subject)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            fact_id, chat_id, category, sphere_id, fact_summary.strip(),
            (verbatim_quote or "").strip(), serialize_vector(vec), (subject or "").strip(),
        ),
    )
    conn.commit()
    return True


def _backfill_missing_fact_embeddings(
    conn: sqlite3.Connection,
    chat_id: str,
    api_key: Optional[str] = None,
    embed_fn: Optional[EmbedFn] = None,
) -> None:
    """Lazily embed any discovered_facts for `chat_id` missing from `fact_embeddings`."""
    init_fact_vector_table(conn)
    cur = conn.cursor()
    cur.execute(
        """
        SELECT f.fact_id, f.category, f.sphere_id, f.fact_summary, coalesce(f.verbatim_quote, ''), coalesce(f.subject, '')
        FROM discovered_facts f
        LEFT JOIN fact_embeddings fe ON f.fact_id = fe.fact_id
        WHERE f.chat_id = ? AND fe.fact_id IS NULL
        ORDER BY f.fact_id ASC;
        """,
        (chat_id,),
    )
    missing = cur.fetchall()
    if not missing:
        return
    texts = [_format_fact_embed_text(r[1], r[2], r[3]) for r in missing]
    vecs = _embed_texts(texts, api_key=api_key, embed_fn=embed_fn)
    if not vecs or len(vecs) != len(missing):
        return
    for row, vec in zip(missing, vecs):
        cur.execute(
            """
            INSERT OR REPLACE INTO fact_embeddings
            (fact_id, chat_id, category, sphere_id, fact_summary, verbatim_quote, embedding, subject)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (row[0], chat_id, row[1], row[2], row[3], row[4], serialize_vector(vec), row[5]),
        )
    conn.commit()


def _target_agents_compatible(cand_ta: str, existing_ta: Optional[str]) -> bool:
    """Return True unless both target_agent values are non-empty and differ."""
    if not cand_ta:
        return True
    ex_ta = (existing_ta or "").strip().lower()
    return not ex_ta or ex_ta == cand_ta


def _collect_candidate_facts(
    conn: sqlite3.Connection,
    chat_id: str,
    candidate_summary: str,
    category: str,
    sphere_id: Optional[str] = None,
    candidate_quotes: Optional[List[Dict[str, Any]]] = None,
    subject: Optional[str] = None,
    thread_id: Optional[str] = None,
    target_agent: Optional[str] = None,
    vector_top_k: int = DEFAULT_VECTOR_TOP_K,
    max_candidates: int = MAX_DECIDER_CANDIDATES,
    api_key: Optional[str] = None,
    embed_fn: Optional[EmbedFn] = None,
) -> Tuple[List[Tuple[int, str, str, Optional[str], str, str]], Optional[List[float]]]:
    """Retrieve deduplication candidates: Priority 1 (thread/msg overlap) + Priority 2 (full-archive vectors)."""
    cur = conn.cursor()
    subj_val = (subject or "").strip()
    ta_val = (target_agent or "").strip().lower()
    subj_clause = " AND (lower(coalesce(f.subject, '')) = lower(?) OR f.subject = '' OR f.subject IS NULL)" if subj_val else ""
    subj_params: List[Any] = [subj_val] if subj_val else []

    candidates: List[Tuple[int, str, str, Optional[str], str, str]] = []
    seen_ids: Set[int] = set()

    # Priority 1: Cross-sphere exact thread_id or quote msg_id overlap
    msg_ids = sorted({
        int(q.get("msg_id") or q.get("anchor_msg_id") or 0)
        for q in (candidate_quotes or [])
        if int(q.get("msg_id") or q.get("anchor_msg_id") or 0) > 0
    })
    overlap_clauses: List[str] = []
    overlap_params: List[Any] = []
    if thread_id:
        overlap_clauses.append("f.thread_id = ?")
        overlap_params.append(thread_id)
    if msg_ids:
        ph = ",".join("?" for _ in msg_ids)
        overlap_clauses.append(
            f"f.fact_id IN (SELECT fact_id FROM fact_quotes WHERE chat_id = ? AND msg_id IN ({ph}))"
        )
        overlap_params.extend([chat_id] + msg_ids)
        overlap_clauses.append(f"f.anchor_msg_id IN ({ph})")
        overlap_params.extend(msg_ids)

    if overlap_clauses:
        sql_p1 = (
            "SELECT f.fact_id, f.fact_summary, f.category, f.sphere_id, coalesce(f.subject, ''), coalesce(f.target_agent, '') "
            "FROM discovered_facts f WHERE f.chat_id = ? AND (" + " OR ".join(overlap_clauses) + ")"
            + subj_clause + " ORDER BY f.fact_id DESC;"
        )
        cur.execute(sql_p1, [chat_id] + overlap_params + subj_params)
        for row in cur.fetchall():
            if len(candidates) >= max_candidates:
                break
            if row[0] not in seen_ids and _target_agents_compatible(ta_val, row[5]):
                seen_ids.add(row[0])
                candidates.append(row)

    # Priority 2: Full-archive vector similarity across ALL facts for this chat
    cand_vec: Optional[List[float]] = None
    try:
        _backfill_missing_fact_embeddings(conn, chat_id, api_key=api_key, embed_fn=embed_fn)
        vecs = _embed_texts(
            [_format_fact_embed_text(category, sphere_id, candidate_summary)],
            api_key=api_key,
            embed_fn=embed_fn,
        )
        cand_vec = vecs[0] if vecs else None
    except Exception:
        cand_vec = None

    if cand_vec is not None and len(candidates) < max_candidates:
        sql_vec = (
            "SELECT fe.fact_id, fe.fact_summary, fe.category, fe.sphere_id, coalesce(fe.subject, ''), "
            "coalesce(f.target_agent, ''), fe.embedding "
            "FROM fact_embeddings fe LEFT JOIN discovered_facts f ON fe.fact_id = f.fact_id "
            "WHERE fe.chat_id = ? AND fe.embedding IS NOT NULL"
        )
        vec_params: List[Any] = [chat_id]
        if subj_val:
            sql_vec += " AND (lower(coalesce(fe.subject, '')) = lower(?) OR fe.subject = '' OR fe.subject IS NULL)"
            vec_params.append(subj_val)
        cur.execute(sql_vec, vec_params)
        scored: List[Tuple[float, Tuple[int, str, str, Optional[str], str, str]]] = []
        for f_id, f_sum, f_cat, f_sph, f_subj, f_ta, blob in cur.fetchall():
            if f_id in seen_ids or not blob or not _target_agents_compatible(ta_val, f_ta):
                continue
            sim = dot_product(cand_vec, deserialize_vector(blob))
            scored.append((sim, (f_id, f_sum, f_cat, f_sph, f_subj, f_ta)))
        scored.sort(key=lambda x: x[0], reverse=True)
        slots = min(vector_top_k, max_candidates - len(candidates))
        for _, row in scored[:slots]:
            seen_ids.add(row[0])
            candidates.append(row)
    elif cand_vec is None and len(candidates) < max_candidates:
        # Offline fallback (no embedding provider available): newest domain facts
        sql_fb = (
            "SELECT f.fact_id, f.fact_summary, f.category, f.sphere_id, coalesce(f.subject, ''), coalesce(f.target_agent, '') "
            "FROM discovered_facts f WHERE f.chat_id = ?"
        )
        fb_params: List[Any] = [chat_id]
        if sphere_id:
            sql_fb += " AND (upper(f.sphere_id) = upper(?) OR f.category = ?)"
            fb_params.extend([sphere_id, category])
        else:
            sql_fb += " AND f.category = ?"
            fb_params.append(category)
        sql_fb += subj_clause + " ORDER BY f.fact_id DESC;"
        cur.execute(sql_fb, fb_params + subj_params)
        for row in cur.fetchall():
            if row[0] not in seen_ids and len(candidates) < max_candidates and _target_agents_compatible(ta_val, row[5]):
                seen_ids.add(row[0])
                candidates.append(row)

    return candidates, cand_vec


def match_or_deduplicate_fact(
    conn: sqlite3.Connection,
    chat_id: str,
    candidate_summary: str,
    category: str,
    sphere_id: Optional[str] = None,
    candidate_quotes: Optional[List[Dict[str, Any]]] = None,
    subject: Optional[str] = None,
    thread_id: Optional[str] = None,
    target_agent: Optional[str] = None,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    embed_fn: Optional[EmbedFn] = None,
    decider_fn: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
    return_embedding: bool = False,
) -> Any:
    """Evaluate candidate fact against thread/quote overlaps + full-archive vector top-K.

    Returns `(verdict, matched_fact_id, rationale)` or, when `return_embedding=True`,
    `(verdict, matched_fact_id, rationale, candidate_embedding)`.
    """
    ta_val = (target_agent or "").strip().lower()
    existing_facts, cand_vec = _collect_candidate_facts(
        conn=conn,
        chat_id=chat_id,
        candidate_summary=candidate_summary,
        category=category,
        sphere_id=sphere_id,
        candidate_quotes=candidate_quotes,
        subject=subject,
        thread_id=thread_id,
        target_agent=target_agent,
        api_key=api_key,
        embed_fn=embed_fn,
    )

    def _ret(v: str, mid: Optional[int], rat: str) -> Any:
        return (v, mid, rat, cand_vec) if return_embedding else (v, mid, rat)

    if not existing_facts:
        return _ret("new_fact", None, "no_prior_facts_in_chat")

    config = load_config()
    resolved_key = api_key or get_api_key() or config.get("api_key")
    if decider_fn is None and not resolved_key:
        return _ret("new_fact", None, "missing_api_key_fallback_to_new")

    resolved_model = (
        model
        or config.get("triage_model")
        or config.get("decider_model")
        or config.get("system1_model")
        or "perplexity/pplx-decider-v1.3"
    )
    if decider_fn is None and not resolved_model:
        return _ret("new_fact", None, "missing_decider_model_fallback_to_new")

    criteria: Dict[str, str] = {
        "none_new": "Entirely new, unmapped psychological fact, milestone, or distinct behavioral pattern."
    }
    state_lines = [
        "NEW CANDIDATE FACT PROPOSAL:",
        f"- Summary: {candidate_summary.strip()}",
        f"- Category: {category} | Sphere: {sphere_id or 'General'} | Target: {target_agent or 'N/A'} | Thread: {thread_id or 'N/A'}",
    ]
    if candidate_quotes:
        state_lines.append("- Evidence Quotes:")
        for q in candidate_quotes[:3]:
            q_text = q.get("quote") or q.get("verbatim_quote") or ""
            q_id = q.get("msg_id") or q.get("anchor_msg_id") or ""
            state_lines.append(f"  * [#{q_id}] {q_text[:180]}")

    state_lines.append("\nEXISTING CANDIDATE FACTS (THREAD OVERLAP + TOP VECTOR MATCHES ACROSS ARCHIVE):")
    cand_meta: Dict[int, Tuple[str, str]] = {}
    for f_id, f_sum, f_cat, f_sph, _, f_ta in existing_facts:
        opt_key = f"fact_{f_id}"
        cand_meta[f_id] = (f_cat or "", f_ta or "")
        criteria[opt_key] = f"Fact #{f_id} [{f_cat}/{f_sph or 'Gen'}]: {f_sum.strip()[:130]}"
        state_lines.append(f"- [{opt_key}] ({f_cat}, Sphere {f_sph or 'General'}, Target {f_ta or 'N/A'}): {f_sum.strip()[:200]}")

    questions = {
        "matched_fact": {
            "type": "choice",
            "instructions": (
                "Evaluate whether the new candidate fact asserts the EXACT same underlying analytical claim, "
                "biographical milestone, or behavioral pattern as one of the existing facts (meaning it should merely "
                "corroborate it with new quotes). Do NOT merge if a different Category frames a distinct analytical "
                "dimension (e.g. relational_dynamics vs attachment_style) even when sharing overlapping statistics, dates, or quotes."
            ),
            "criteria": criteria,
        },
        "is_exact_corroboration": {
            "type": "noul",
            "instructions": (
                "Is the candidate proposal a direct substantive repetition of the selected existing fact—NOT a distinct "
                "analytical angle or different category—such that attaching quotes preserves epistemic accuracy without losing a distinct insight?"
            ),
        },
    }

    try:
        state_str = "\n".join(state_lines)
        answers = (
            decider_fn(state_str, questions)
            if decider_fn is not None
            else _call_decisions_api(state_str, questions, resolved_key, resolved_model)
        )
    except Exception as e:
        return _ret("new_fact", None, f"decider_error_safe_insert_new: {str(e)[:80]}")

    choice_val = answers.get("matched_fact", {}).get("choice", "none_new")
    noul_prob = float(answers.get("is_exact_corroboration", {}).get("noul", 0.0))

    if choice_val != "none_new" and choice_val.startswith("fact_"):
        try:
            matched_id = int(choice_val.replace("fact_", ""))
            m_cat, m_ta = cand_meta.get(matched_id, ("", ""))
            if not _target_agents_compatible(ta_val, m_ta):
                return _ret("new_fact", None, f"target_agent_mismatch_preserved_new (cand={ta_val}, existing={m_ta})")
            same_cat = (m_cat or "").strip().lower() == (category or "").strip().lower()
            req_threshold = SAME_CATEGORY_NOUL_THRESHOLD if same_cat else CROSS_CATEGORY_NOUL_THRESHOLD
            if noul_prob >= req_threshold:
                return _ret("corroborates_existing", matched_id, f"System-1 matched Fact #{matched_id} (p_corroboration={noul_prob:.3f}, threshold={req_threshold:.2f})")
            return _ret("new_fact", None, f"System-1 rejected merge below threshold (choice={choice_val}, p_corroboration={noul_prob:.3f}, threshold={req_threshold:.2f})")
        except ValueError:
            pass

    return _ret("new_fact", None, f"System-1 classified as novel distinct fact (choice={choice_val}, p_corroboration={noul_prob:.3f})")
