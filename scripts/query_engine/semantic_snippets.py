"""Batch semantic thread snippet resolution and ASCII output formatting."""

import sys
from typing import List, Dict, Any, Optional
import sqlite3

from common.config import load_config
from vector_engine.client import (
    DEFAULT_LOCAL_MODEL,
    DEFAULT_OPENROUTER_ENDPOINT,
    is_local_ml_available,
    fetch_openrouter_embeddings,
)
from vector_engine.chunks import resolve_thread_snippets_batch
from .thread_resolver import resolve_canonical_thread_id

SPHERE_CANONICAL_CONCEPTS: Dict[str, str] = {
    "A": "social matrix friendship peers loyalty inner circle personal creed boundaries helping altruism",
    "B": "professional career work ethic ambitions studying diligence finances money employment business",
    "C": "worldview politics technology socio-economic philosophy taxation religion ethics moral philosophy",
    "D": "family roots parental imprints mother father siblings domestic environment childhood chores order chaos",
    "E": "romantic attachment courtship dating relational patterns emotional intimacy breakups partner",
    "F": "health somatics stress trauma sleep leisure sports travel vacations animals",
}


def get_concept_vector(
    concept: str,
    config: Optional[Dict[str, Any]] = None
) -> Optional[List[float]]:
    """Embed a single concept text using configured OpenRouter or local embedding model."""
    if config is None:
        config = load_config()

    provider = config.get("provider", "openrouter").lower()
    try:
        if provider in ("openrouter", "api", "openai"):
            api_key = config.get("api_key", "")
            if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key:
                return None
            model = config.get("model", "openai/text-embedding-3-small")
            endpoint = config.get("endpoint", DEFAULT_OPENROUTER_ENDPOINT)
            vecs = fetch_openrouter_embeddings([concept], model, api_key, endpoint)
            return vecs[0] if vecs else None
        elif provider == "local" and is_local_ml_available():
            from sentence_transformers import SentenceTransformer
            model_name = config.get("model", DEFAULT_LOCAL_MODEL)
            model = SentenceTransformer(model_name)
            return model.encode([concept], normalize_embeddings=True).tolist()[0]
    except Exception as exc:
        print(f"[!] Warning: Failed to embed concept '{concept}': {exc}", file=sys.stderr)
        return None
    return None


def run_semantic_thread_snippets(
    db_path: str,
    thread_ids: List[str],
    semantic_queries: Optional[List[str]] = None,
    sphere: Optional[str] = None,
    chat_id: Optional[str] = None,
    window: int = 5,
    min_score: Optional[float] = None,
    config: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Resolve focused semantic snippets across multiple threads in a single batched embedding pass."""
    if not thread_ids:
        return {"error": "no_threads_specified", "threads": {}}

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    canonical_tids = []
    for tid in thread_ids:
        res = resolve_canonical_thread_id(cur, tid, chat_id)
        if res:
            canonical_tids.append(res)
    conn.close()

    if not canonical_tids:
        return {"error": "no_valid_threads_found", "threads": {}}

    # Determine concept query text
    concept_str = ""
    if semantic_queries:
        concept_str = " ".join(semantic_queries).strip()
    elif sphere:
        s_key = sphere.upper().strip()
        concept_str = SPHERE_CANONICAL_CONCEPTS.get(s_key, f"life sphere {sphere}")

    if not concept_str:
        concept_str = "conversational salience and emotional interaction"

    query_vec = get_concept_vector(concept_str, config)
    if not query_vec:
        return {"error": "failed_to_generate_query_vector", "threads": {}}

    effective_chat_id = chat_id or "default"
    results = resolve_thread_snippets_batch(
        db_path=db_path,
        thread_ids=canonical_tids,
        chat_id=effective_chat_id,
        query_vec=query_vec,
        config=config,
        min_score=min_score,
        context_window=window
    )

    total_full_msgs = sum(r.get("total_messages", 0) for r in results.values())
    total_snip_msgs = sum(r.get("msg_count", 0) for r in results.values())
    reduction_pct = int(round((1.0 - (total_snip_msgs / total_full_msgs)) * 100)) if total_full_msgs > 0 else 0

    return {
        "concept": concept_str,
        "sphere": sphere,
        "total_threads": len(results),
        "total_full_messages": total_full_msgs,
        "total_snippet_messages": total_snip_msgs,
        "token_reduction_pct": reduction_pct,
        "threads": results
    }


def print_semantic_thread_snippets(data: Dict[str, Any]) -> None:
    """Print ASCII formatting for batch semantic snippets with clear token reduction stats."""
    err = data.get("error")
    if err:
        print(f"\n[!] Semantic snippets error: {err}")
        return

    concept = data.get("concept", "")
    threads = data.get("threads", {})
    tot_full = data.get("total_full_messages", 0)
    tot_snip = data.get("total_snippet_messages", 0)
    reduc = data.get("token_reduction_pct", 0)

    print("\n" + "=" * 80)
    print(f"🎯 BATCH SEMANTIC SNIPPETS: '{concept}'")
    print(f"   Evaluated Threads: {len(threads)} | Total Messages: {tot_full} -> Snippet Messages: {tot_snip} ({reduc}% token reduction)")
    print("=" * 80)

    for idx, (tid, res) in enumerate(threads.items(), 1):
        tot_msgs = res.get("total_messages", 0)
        snip_msgs = res.get("msg_count", 0)
        is_full = res.get("is_full_thread", False)
        reason = res.get("reason", "unknown")
        score = res.get("score", 0.0)
        s_id = res.get("start_msg_id")
        e_id = res.get("end_msg_id")

        if is_full:
            full_note = "(<= 15 msgs, full thread displayed)" if reason == "short_thread" else "(full thread displayed)"
            print(f"\n[{idx}] Thread: {tid} | {tot_msgs} msgs {full_note}")
        else:
            pct_saved = int(round((1.0 - (snip_msgs / tot_msgs)) * 100)) if tot_msgs > 0 else 0
            rng = f"#{s_id} - #{e_id}" if s_id and e_id else "focused"
            print(f"\n[{idx}] Thread: {tid} | Total: {tot_msgs} msgs")
            print(f"    📍 Matched Snippet [{rng}] ({snip_msgs} msgs | Relevance Score: {score} | {pct_saved}% token reduction):")

        print("    " + "-" * 60)
        formatted = res.get("formatted_snippet", "")
        if formatted:
            for line in formatted.split("\n"):
                print(f"    {line}")
        else:
            print("    <empty snippet>")
        print("    " + "-" * 60)

    print("=" * 80 + "\n")
