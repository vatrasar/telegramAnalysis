#!/usr/bin/env python3
"""Deterministic Pre-Reduce & Pattern Card Utilities for Stage 6 Drafting.

Groups near-duplicate facts within a chapter using `fact_embeddings` cosine
similarity (with explicit lexical Jaccard fallback when vectors are absent),
computes evidence weights and thread counts, formats compact 1-line group
indices for `INDEX_SINGLE_PASS` (<=80 groups), and builds balanced batches
for `TREE_REDUCE` (>80 groups) via `fact-reducer` Pattern Cards.
"""

import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from vector_engine.client import deserialize_vector, dot_product

_TOKEN_RE = re.compile(r"[a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}")


def _tokenize_summary(fact: Dict[str, Any]) -> Set[str]:
    raw = f"{fact.get('category', '')} {fact.get('fact_summary', '')}".lower()
    return set(_TOKEN_RE.findall(raw))


def _jaccard_sim(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def _extract_date(fact: Dict[str, Any]) -> str:
    quote = str(fact.get("verbatim_quote") or "")
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", quote)
    if m:
        return m.group(1)
    created = str(fact.get("created_at") or "")
    m2 = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", created)
    return m2.group(1) if m2 else ""


def _pick_medoid(cluster_facts: List[Dict[str, Any]], vecs: Dict[int, List[float]]) -> Dict[str, Any]:
    if len(cluster_facts) == 1:
        return cluster_facts[0]
    with_vecs = [f for f in cluster_facts if f["fact_id"] in vecs]
    if len(with_vecs) >= 2:
        best_f = with_vecs[0]
        best_score = -1.0
        for f in with_vecs:
            vf = vecs[f["fact_id"]]
            score = sum(dot_product(vf, vecs[g["fact_id"]]) for g in with_vecs if g["fact_id"] != f["fact_id"])
            if score > best_score:
                best_score = score
                best_f = f
        return best_f
    # Fallback: pick fact with longest informative summary
    return max(cluster_facts, key=lambda f: len(str(f.get("fact_summary") or "")))


def pre_reduce_facts(
    facts: List[Dict[str, Any]],
    similarity_threshold: float = 0.82,
    lexical_threshold: float = 0.55,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Group near-duplicate facts into weighted evidence groups.

    Uses `fact_embeddings` cosine similarity when available; falls back to
    token Jaccard similarity with an explicit disclosure notice when vectors
    are missing.
    """
    if not facts:
        return [], None

    vecs: Dict[int, List[float]] = {}
    for f in facts:
        blob = f.get("embedding")
        if blob:
            try:
                vecs[f["fact_id"]] = deserialize_vector(blob)
            except Exception:
                continue

    fallback_notice: Optional[str] = None
    missing_vecs = len(facts) - len(vecs)
    if missing_vecs > 0:
        if len(vecs) == 0:
            fallback_notice = (
                f"[FALLBACK] Missing fact_embeddings for all {len(facts)} fact(s); "
                f"pre-reduce fell back to token Jaccard similarity (threshold={lexical_threshold:.2f})."
            )
        else:
            fallback_notice = (
                f"[FALLBACK] Missing fact_embeddings for {missing_vecs}/{len(facts)} fact(s); "
                f"pairs without vectors used token Jaccard similarity (threshold={lexical_threshold:.2f})."
            )
        print(fallback_notice, file=sys.stderr)

    tokens_map = {f["fact_id"]: _tokenize_summary(f) for f in facts}
    # Greedy centroid clustering preserving insertion order of first-seen anchor
    clusters: List[List[Dict[str, Any]]] = []
    cluster_rep_ids: List[int] = []

    for f in facts:
        fid = f["fact_id"]
        vf = vecs.get(fid)
        placed = False
        best_idx = -1
        best_sim = -1.0

        for idx, rep_id in enumerate(cluster_rep_ids):
            vr = vecs.get(rep_id)
            if vf is not None and vr is not None:
                sim = dot_product(vf, vr)
                if sim >= similarity_threshold and sim > best_sim:
                    best_sim = sim
                    best_idx = idx
                    placed = True
            else:
                sim = _jaccard_sim(tokens_map[fid], tokens_map[rep_id])
                if sim >= lexical_threshold and sim > best_sim:
                    best_sim = sim
                    best_idx = idx
                    placed = True

        if placed and best_idx >= 0:
            clusters[best_idx].append(f)
        else:
            clusters.append([f])
            cluster_rep_ids.append(fid)

    groups: List[Dict[str, Any]] = []
    for idx, c_facts in enumerate(clusters, 1):
        med = _pick_medoid(c_facts, vecs)
        fids = sorted(int(f["fact_id"]) for f in c_facts)
        threads = {str(f.get("thread_id") or "") for f in c_facts if f.get("thread_id")}
        spheres = sorted({str(f.get("sphere_id") or "").upper() for f in c_facts if f.get("sphere_id")})
        dates = sorted(d for d in (_extract_date(f) for f in c_facts) if d)
        date_span = f"{dates[0][:7]}..{dates[-1][:7]}" if len(dates) >= 2 and dates[0][:7] != dates[-1][:7] else (dates[0][:7] if dates else "")
        groups.append(
            {
                "group_id": f"G#{idx:02d}",
                "evidence_weight": len(c_facts),
                "thread_count": max(1, len(threads)) if threads else 0,
                "medoid_fact_id": int(med["fact_id"]),
                "all_fact_ids": fids,
                "date_span": date_span,
                "spheres": spheres,
                "category": med.get("category") or "",
                "representative_summary": str(med.get("fact_summary") or "").strip(),
            }
        )

    # Sort descending by evidence_weight, then ascending by medoid_fact_id
    groups.sort(key=lambda g: (-g["evidence_weight"], g["medoid_fact_id"]))
    for idx, g in enumerate(groups, 1):
        g["group_id"] = f"G#{idx:02d}"
    return groups, fallback_notice


def format_compact_group_index(groups: List[Dict[str, Any]]) -> str:
    """Render a compact 1-line-per-group index (~1-3k tokens for <=80 groups)."""
    lines: List[str] = []
    for g in groups:
        fids_str = ",".join(str(x) for x in g["all_fact_ids"])
        meta_parts = [g["group_id"], f"waga:{g['evidence_weight']}"]
        if g.get("thread_count"):
            meta_parts.append(f"{g['thread_count']}w")
        if g.get("date_span"):
            meta_parts.append(g["date_span"])
        if g.get("spheres"):
            meta_parts.append("".join(g["spheres"]))
        meta_parts.append(f"F#{fids_str}")
        lines.append(f"[{' | '.join(meta_parts)}] {g['representative_summary']}")
    return "\n".join(lines)


def build_reduce_batches(groups: List[Dict[str, Any]], batch_size: int = 40) -> List[List[Dict[str, Any]]]:
    """Partition groups into balanced batches of ~35-45 groups for Tree Reduce."""
    if not groups:
        return []
    if len(groups) <= batch_size:
        return [groups]
    num_batches = max(2, (len(groups) + batch_size - 1) // batch_size)
    base, rem = divmod(len(groups), num_batches)
    batches: List[List[Dict[str, Any]]] = []
    pos = 0
    for i in range(num_batches):
        size = base + (1 if i < rem else 0)
        batches.append(groups[pos : pos + size])
        pos += size
    return batches


def save_pattern_cards(path: str, cards: List[Dict[str, Any]]) -> str:
    """Persist Pattern Cards list to JSON on disk."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cards, f, indent=2, ensure_ascii=False)
    return path


def load_pattern_cards(path: str) -> List[Dict[str, Any]]:
    """Load Pattern Cards list from JSON file."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and "cards" in data:
        return list(data["cards"])
    if isinstance(data, list):
        return data
    raise ValueError(f"Invalid pattern cards JSON structure in '{path}'.")
