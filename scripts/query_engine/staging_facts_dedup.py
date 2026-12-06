"""2-tier (anchor + vector/lexical fallback) duplicate detection and formatting for staging_facts."""

import re
import urllib.error
from typing import Any, Dict, List, Optional, Set, Tuple

from common.config import get_api_key, load_config
from vector_engine.client import (
    DEFAULT_LOCAL_MODEL,
    DEFAULT_OPENROUTER_ENDPOINT,
    fetch_openrouter_embeddings,
    is_local_ml_available,
)
from .candidate_vectors import build_cosine_similarity_matrix


def compute_text_similarity_matrix(
    texts: List[str],
    precomputed_vectors: Optional[List[List[float]]] = None,
) -> Tuple[Optional[List[List[float]]], Optional[str]]:
    """Compute NxN cosine similarity matrix via configured embeddings provider."""
    n = len(texts)
    if n <= 1:
        return ([[1.0]] if n == 1 else []), None

    if precomputed_vectors is not None:
        if len(precomputed_vectors) != n:
            return None, f"precomputed_vectors count ({len(precomputed_vectors)}) != texts count ({n})"
        return build_cosine_similarity_matrix(precomputed_vectors), None

    try:
        cfg = load_config()
    except (FileNotFoundError, ValueError, OSError) as exc:
        return None, f"Embedding config unavailable ({exc})"

    provider = str(cfg.get("provider", "openrouter")).strip().lower()
    if provider == "local":
        if not is_local_ml_available():
            return None, "Local provider configured but sentence-transformers is not installed"
        try:
            from sentence_transformers import SentenceTransformer

            st_model = SentenceTransformer(str(cfg.get("model", DEFAULT_LOCAL_MODEL)))
            encoded = st_model.encode(texts, normalize_embeddings=True)
            return build_cosine_similarity_matrix([v.tolist() for v in encoded]), None
        except (ImportError, RuntimeError, ValueError, OSError) as exc:
            return None, f"Local embedding encoding failed ({exc})"

    api_key = get_api_key(cfg)
    if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key:
        return None, "OpenRouter API key missing or placeholder in config/embeddings_config.json"

    model_name = str(cfg.get("model", "qwen/qwen3-embedding-8b"))
    endpoint = str(cfg.get("endpoint", DEFAULT_OPENROUTER_ENDPOINT))
    try:
        vectors: List[List[float]] = []
        for start in range(0, n, 50):
            vectors.extend(
                fetch_openrouter_embeddings(
                    texts=texts[start : start + 50],
                    model=model_name,
                    api_key=api_key,
                    endpoint=endpoint,
                    max_retries=2,
                )
            )
        if len(vectors) != n:
            return None, f"Embedding API returned {len(vectors)} vectors for {n} staged facts"
        return build_cosine_similarity_matrix(vectors), None
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        return None, f"OpenRouter embeddings request failed ({exc})"


def _lexical_jaccard(a: str, b: str) -> float:
    ta = {w for w in re.findall(r"[a-zA-Z0-9_]+", a.lower()) if len(w) > 2}
    tb = {w for w in re.findall(r"[a-zA-Z0-9_]+", b.lower()) if len(w) > 2}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / float(len(ta | tb))


def detect_staged_duplicate_groups(
    items: List[Dict[str, Any]],
    similarity_threshold: float = 0.82,
    use_vectors: bool = True,
    precomputed_vectors: Optional[List[List[float]]] = None,
) -> Tuple[str, Optional[str], Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """Group pending staged facts by entity and detect anchor/semantic/lexical duplicates."""
    dedup_warning: Optional[str] = None
    dedup_mode = "anchor+vector"
    sim_matrix: Optional[List[List[float]]] = None

    if len(items) > 1:
        if not use_vectors and precomputed_vectors is None:
            dedup_mode = "anchor+lexical_fallback"
            dedup_warning = "Vector deduplication disabled via --no-vector-dedup; using lexical Jaccard fallback (>= 0.55)."
        else:
            sim_matrix, err = compute_text_similarity_matrix(
                [it["fact_summary"] for it in items],
                precomputed_vectors=precomputed_vectors,
            )
            if sim_matrix is None:
                dedup_mode = "anchor+lexical_fallback"
                dedup_warning = (
                    f"Vector similarity unavailable ({err}); fell back to deterministic anchor + lexical Jaccard (>= 0.55)."
                )

    entities_map: Dict[str, List[Dict[str, Any]]] = {}
    idx_by_sid: Dict[int, int] = {}
    for idx, it in enumerate(items):
        idx_by_sid[it["staging_id"]] = idx
        entities_map.setdefault(it["entity_name"], []).append(it)

    duplicate_groups: List[Dict[str, Any]] = []
    for ent, ent_items in entities_map.items():
        m = len(ent_items)
        if m < 2:
            continue
        adj: Dict[int, Set[int]] = {i: set() for i in range(m)}
        reasons: Dict[Tuple[int, int], str] = {}

        for i in range(m):
            for j in range(i + 1, m):
                a, b = ent_items[i], ent_items[j]
                if a["anchor_msg_id"] and b["anchor_msg_id"] and a["anchor_msg_id"] == b["anchor_msg_id"]:
                    adj[i].add(j)
                    adj[j].add(i)
                    reasons[(i, j)] = f"HARD_ANCHOR_DUPLICATE (#{a['anchor_msg_id']})"
                    continue
                if sim_matrix is not None:
                    sc = sim_matrix[idx_by_sid[a["staging_id"]]][idx_by_sid[b["staging_id"]]]
                    if sc >= similarity_threshold:
                        adj[i].add(j)
                        adj[j].add(i)
                        reasons[(i, j)] = f"SEMANTIC_DUPLICATE (cos={sc:.2f})"
                else:
                    jac = _lexical_jaccard(a["fact_summary"], b["fact_summary"])
                    if jac >= 0.55:
                        adj[i].add(j)
                        adj[j].add(i)
                        reasons[(i, j)] = f"LEXICAL_DUPLICATE (jaccard={jac:.2f})"

        visited: Set[int] = set()
        for i in range(m):
            if i in visited or not adj[i]:
                continue
            stack = [i]
            comp: List[int] = []
            while stack:
                cur_i = stack.pop()
                if cur_i in visited:
                    continue
                visited.add(cur_i)
                comp.append(cur_i)
                stack.extend(adj[cur_i] - visited)
            comp.sort()
            comp_reasons = sorted({
                reasons[(min(u, v), max(u, v))]
                for u in comp
                for v in comp
                if u < v and (u, v) in reasons
            })
            duplicate_groups.append({
                "entity_name": ent,
                "staging_ids": [ent_items[u]["staging_id"] for u in comp],
                "reasons": comp_reasons,
            })

    return dedup_mode, dedup_warning, entities_map, duplicate_groups


def print_pending_staged_facts_report(data: Dict[str, Any]) -> None:
    """Print compact per-entity staged facts and detected duplicate clusters."""
    print("\n" + "=" * 95)
    print(
        f"🧾 PENDING STAGED FACTS [Chat: {data['chat_id']} | Batch: {data.get('batch_key') or 'ALL'} | "
        f"Pending: {data['total_pending']} | Dedup: {data['dedup_mode']}]"
    )
    print("=" * 95)
    if data.get("dedup_warning"):
        print(f"⚠️  NOTICE: {data['dedup_warning']}")
        print("-" * 95)
    if data.get("duplicate_groups"):
        print("🔍 DETECTED OVERLAP / DUPLICATE CLUSTERS (candidates for `merge` or `reject`):")
        for g in data["duplicate_groups"]:
            print(f"  • {g['entity_name']}: staging_ids={g['staging_ids']} | {'; '.join(g['reasons'])}")
        print("-" * 95)
    for ent, rows in data.get("entities", {}).items():
        print(f"👤 {ent} ({len(rows)} staged):")
        for r in rows:
            print(
                f"  [{r['staging_id']}] shard={r['shard_id']} | {r['module']} | {r['category']} | "
                f"tid={r['thread_id']} | #{r['anchor_msg_id']}\n"
                f"      Summary: {r['fact_summary']}\n"
                f"      Quote:   {r['verbatim_quote']}"
            )
    if data["total_pending"] == 0:
        print("  (No pending staged facts.)")
    print("=" * 95 + "\n")
