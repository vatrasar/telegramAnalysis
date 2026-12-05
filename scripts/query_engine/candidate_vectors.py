"""Language-agnostic vector similarity, complete-linkage synonym grouping, and seed-and-pull packing."""

import math
import urllib.error
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from common.config import get_api_key, load_config
from vector_engine.client import (
    DEFAULT_LOCAL_MODEL,
    DEFAULT_OPENROUTER_ENDPOINT,
    fetch_openrouter_embeddings,
    is_local_ml_available,
)


def format_candidate_embedding_text(cand: Dict[str, Any]) -> str:
    """Format candidate mention + extracted roles for multilingual embedding."""
    mention = str(cand.get("mention", "")).strip()
    roles = [str(r).strip() for r in cand.get("roles", []) if str(r).strip()][:3]
    if roles:
        return f"{mention} ({', '.join(roles)})"
    return mention


def build_cosine_similarity_matrix(vectors: List[List[float]]) -> List[List[float]]:
    """Compute symmetric NxN cosine similarity matrix from dense vectors."""
    n = len(vectors)
    norms = [math.sqrt(sum(x * x for x in vec)) for vec in vectors]
    sim: List[List[float]] = [[0.0] * n for _ in range(n)]
    for i in range(n):
        sim[i][i] = 1.0
        ni = norms[i]
        vi = vectors[i]
        for j in range(i + 1, n):
            nj = norms[j]
            if ni > 0.0 and nj > 0.0:
                score = sum(a * b for a, b in zip(vi, vectors[j])) / (ni * nj)
            else:
                score = 0.0
            sim[i][j] = score
            sim[j][i] = score
    return sim


def compute_candidate_similarity_matrix(
    candidates: List[Dict[str, Any]],
    precomputed_vectors: Optional[List[List[float]]] = None,
    batch_size: int = 50,
) -> Tuple[Optional[List[List[float]]], Optional[str]]:
    """Compute cosine similarity matrix for candidates via configured embeddings provider.

    Returns (similarity_matrix, fallback_reason). Never swallows errors silently.
    """
    n = len(candidates)
    if n <= 1:
        return ([[1.0]] if n == 1 else []), None

    if precomputed_vectors is not None:
        if len(precomputed_vectors) != n:
            raise ValueError(
                f"precomputed_vectors length ({len(precomputed_vectors)}) != candidates length ({n})"
            )
        return build_cosine_similarity_matrix(precomputed_vectors), None

    texts = [format_candidate_embedding_text(c) for c in candidates]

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

            model_name = str(cfg.get("model", DEFAULT_LOCAL_MODEL))
            st_model = SentenceTransformer(model_name)
            encoded = st_model.encode(texts, normalize_embeddings=True)
            vectors = [vec.tolist() for vec in encoded]
            return build_cosine_similarity_matrix(vectors), None
        except (ImportError, RuntimeError, ValueError, OSError) as exc:
            return None, f"Local embedding encoding failed ({exc})"

    api_key = get_api_key(cfg)
    if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key:
        return None, "OpenRouter API key missing or placeholder in config/embeddings_config.json"

    model_name = str(cfg.get("model", "qwen/qwen3-embedding-8b"))
    endpoint = str(cfg.get("endpoint", DEFAULT_OPENROUTER_ENDPOINT))

    try:
        vectors: List[List[float]] = []
        for start in range(0, len(texts), max(1, batch_size)):
            batch = texts[start : start + batch_size]
            batch_vecs = fetch_openrouter_embeddings(
                texts=batch,
                model=model_name,
                api_key=api_key,
                endpoint=endpoint,
                max_retries=3,
            )
            vectors.extend(batch_vecs)
        if len(vectors) != n:
            return None, f"Embedding API returned {len(vectors)} vectors for {n} candidates"
        return build_cosine_similarity_matrix(vectors), None
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        return None, f"OpenRouter embeddings request failed ({exc})"


def complete_linkage_synonym_groups(
    sim: List[List[float]],
    threshold: float = 0.85,
) -> List[List[int]]:
    """Agglomerative complete-linkage grouping to prevent single-linkage snowballing.

    Two groups merge only when every cross-group pair has cosine similarity >= threshold.
    """
    n = len(sim)
    if n == 0:
        return []
    groups: List[List[int]] = [[i] for i in range(n)]

    while len(groups) > 1:
        best_sim = -1.0
        best_pair: Optional[Tuple[int, int]] = None
        m = len(groups)
        for a in range(m):
            ga = groups[a]
            for b in range(a + 1, m):
                gb = groups[b]
                min_s = min(sim[i][j] for i in ga for j in gb)
                if min_s > best_sim:
                    best_sim = min_s
                    best_pair = (a, b)
        if best_pair is None or best_sim < threshold:
            break
        a, b = best_pair
        groups[a] = groups[a] + groups[b]
        groups.pop(b)

    return groups


def pack_seed_and_pull(
    groups: List[List[int]],
    candidates: List[Dict[str, Any]],
    sim: Optional[List[List[float]]] = None,
    max_slots: int = 15,
    max_threads: int = 50,
    category_fn: Optional[Callable[[str, List[str]], str]] = None,
) -> List[List[List[int]]]:
    """Pack synonym groups into investigator clusters via seed-and-pull affinity.

    Each synonym group counts as 1 slot toward max_slots.
    Respects both max_slots and max_threads (unique thread budget per cluster).
    """
    if not groups:
        return []

    eff_slots = max(1, max_slots)
    eff_threads = max(1, max_threads)

    remaining: List[Tuple[List[int], Set[str], str]] = []
    for g in groups:
        tids = {
            t["thread_id"]
            for idx in g
            for t in candidates[idx].get("threads", [])
            if "thread_id" in t
        }
        cat = ""
        if category_fn is not None:
            names = " ".join(candidates[idx]["mention"] for idx in g)
            roles = [r for idx in g for r in candidates[idx].get("roles", [])]
            cat = category_fn(names, roles)
        remaining.append((g, tids, cat))

    bins: List[List[List[int]]] = []

    while remaining:
        # Pick seed: largest unique thread count, tie-break by group size then mention count
        remaining.sort(
            key=lambda item: (
                len(item[1]),
                len(item[0]),
                sum(candidates[idx].get("count", 0) for idx in item[0]),
            ),
            reverse=True,
        )
        seed_g, seed_tids, seed_cat = remaining.pop(0)
        bg: List[List[int]] = [seed_g]
        btids: Set[str] = set(seed_tids)

        while len(bg) < eff_slots and remaining:
            bin_members = [idx for grp in bg for idx in grp]
            best_pos = -1
            best_score = -1.0

            for pos, (g, tids, cat) in enumerate(remaining):
                if len(btids | tids) > eff_threads:
                    continue
                overlap = len(btids & tids)
                if sim is not None:
                    max_s_bin = max(sim[i][j] for i in g for j in bin_members)
                    avg_s_seed = sum(sim[i][j] for i in g for j in seed_g) / (len(g) * len(seed_g))
                    score = (2.5 * max_s_bin) + (2.0 * avg_s_seed) + (0.4 * overlap)
                else:
                    cat_bonus = 1.0 if (seed_cat and cat == seed_cat) else 0.0
                    score = (2.0 * overlap) + cat_bonus

                if score > best_score:
                    best_score = score
                    best_pos = pos

            if best_pos < 0:
                break
            g, tids, _ = remaining.pop(best_pos)
            bg.append(g)
            btids |= tids

        bins.append(bg)

    return bins
