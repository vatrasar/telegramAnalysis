#!/usr/bin/env python3
"""Deterministic Pre-Reduce, Chapter Ranking & Global Cluster TOC Utilities.

Groups near-duplicate facts within a chapter using `fact_embeddings` cosine
similarity (with explicit lexical Jaccard fallback when vectors are absent),
ranks groups per chapter blueprint (`INDEX_SINGLE_PASS` for `<=350` groups),
and builds a lossless Top-K + Global Cluster TOC (`TARGETED_INDEX_WITH_TOC`)
for massive chats without spawning lossy `fact-reducer` subagents.
"""

import json
import math
import os
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from vector_engine.client import deserialize_vector, dot_product
from query_engine.fact_router_decider import (
    CHAPTER_KEY_TO_TARGET_AGENT,
    parse_sphere_tags,
    parse_target_agents,
)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_TIMELINE_CUES = ("born", "childhood", "school", "university", "graduat", "moved", "married", "divorce", "surgery", "diagnosed")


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


def _extract_vector(fact: Dict[str, Any]) -> Optional[List[float]]:
    """Extract embedding vector from either deserialized `vector` or raw `embedding`."""
    vec = fact.get("vector")
    if isinstance(vec, (list, tuple)) and vec:
        return [float(x) for x in vec]
    blob = fact.get("embedding")
    if isinstance(blob, (list, tuple)) and blob:
        return [float(x) for x in blob]
    if blob:
        try:
            parsed = deserialize_vector(blob)
            return parsed if parsed else None
        except Exception:
            return None
    return None


def _cosine_sim(a: List[float], b: List[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot_product(a, b) / (na * nb)


def pre_reduce_facts(
    facts: List[Dict[str, Any]],
    similarity_threshold: float = 0.78,
    lexical_threshold: float = 0.55,
    same_anchor_threshold: float = 0.72,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Group near-duplicate facts into weighted evidence groups.

    Uses `fact_embeddings` cosine similarity when available (supporting both
    deserialized `vector` lists and raw `embedding` blobs); falls back to
    token Jaccard similarity with an explicit disclosure notice when vectors
    are missing. Also deduplicates same-`anchor_msg_id` facts at a relaxed
    threshold so cross-sphere duplicates collapse cleanly.
    """
    if not facts:
        return [], None

    vecs: Dict[int, List[float]] = {}
    for f in facts:
        parsed = _extract_vector(f)
        if parsed is not None:
            vecs[int(f["fact_id"])] = parsed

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

    tokens_map = {int(f["fact_id"]): _tokenize_summary(f) for f in facts}
    clusters: List[List[Dict[str, Any]]] = []
    cluster_rep_ids: List[int] = []
    cluster_anchors: List[Set[int]] = []

    for f in facts:
        fid = int(f["fact_id"])
        vf = vecs.get(fid)
        raw_anchor = f.get("anchor_msg_id")
        anchor_id = int(raw_anchor) if raw_anchor is not None else None
        placed = False
        best_idx = -1
        best_sim = -1.0

        for idx, rep_id in enumerate(cluster_rep_ids):
            same_anchor = anchor_id is not None and anchor_id in cluster_anchors[idx]
            vr = vecs.get(rep_id)
            if vf is not None and vr is not None:
                sim = dot_product(vf, vr)
                thresh = same_anchor_threshold if same_anchor else similarity_threshold
                if sim >= thresh and sim > best_sim:
                    best_sim = sim
                    best_idx = idx
                    placed = True
            else:
                sim = _jaccard_sim(tokens_map[fid], tokens_map[rep_id])
                thresh = 0.35 if same_anchor else lexical_threshold
                if sim >= thresh and sim > best_sim:
                    best_sim = sim
                    best_idx = idx
                    placed = True

        if placed and best_idx >= 0:
            clusters[best_idx].append(f)
            if anchor_id is not None:
                cluster_anchors[best_idx].add(anchor_id)
        else:
            clusters.append([f])
            cluster_rep_ids.append(fid)
            cluster_anchors.append({anchor_id} if anchor_id is not None else set())

    groups: List[Dict[str, Any]] = []
    for idx, c_facts in enumerate(clusters, 1):
        med = _pick_medoid(c_facts, vecs)
        med_id = int(med["fact_id"])
        fids = sorted(int(f["fact_id"]) for f in c_facts)
        anchors = sorted({int(f["anchor_msg_id"]) for f in c_facts if f.get("anchor_msg_id") is not None})
        threads = {str(f.get("thread_id") or "") for f in c_facts if f.get("thread_id")}
        spheres = sorted({s for f in c_facts for s in parse_sphere_tags(f.get("sphere_id"))})
        target_agents = sorted({t for f in c_facts for t in parse_target_agents(f.get("target_agent"))})
        dates = sorted(d for d in (_extract_date(f) for f in c_facts) if d)
        date_span = f"{dates[0][:7]}..{dates[-1][:7]}" if len(dates) >= 2 and dates[0][:7] != dates[-1][:7] else (dates[0][:7] if dates else "")
        groups.append(
            {
                "group_id": f"G#{idx:02d}",
                "evidence_weight": len(c_facts),
                "thread_count": max(1, len(threads)) if threads else 0,
                "medoid_fact_id": med_id,
                "medoid_vector": vecs.get(med_id),
                "anchor_msg_ids": anchors,
                "all_fact_ids": fids,
                "date_span": date_span,
                "spheres": spheres,
                "target_agents": target_agents,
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


def _score_group_for_subsection(
    group: Dict[str, Any],
    default_spheres: List[str],
    keywords: List[str],
    chapter_key: str,
) -> float:
    score = 0.5 * min(int(group.get("evidence_weight", 1)), 5)
    grp_spheres = set(group.get("spheres") or [])
    if grp_spheres & set(default_spheres):
        score += 2.5
    chapter_target = CHAPTER_KEY_TO_TARGET_AGENT.get(chapter_key)
    if chapter_target and chapter_target in set(group.get("target_agents") or []):
        score += 3.0
    text = f"{group.get('category', '')} {group.get('representative_summary', '')}".lower()
    for kw in keywords:
        if kw.lower() in text:
            score += 1.2
    if chapter_key == "02_a_timeline":
        if group.get("date_span") or _YEAR_RE.search(text) or any(cue in text for cue in _TIMELINE_CUES):
            score += 3.0
    return score


def rank_groups_for_chapter(
    groups: List[Dict[str, Any]],
    blueprint_subsections: List[Tuple[str, str, List[str], List[str]]],
    chapter_key: str,
    top_k: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Rank fact groups by chapter blueprint relevance and optionally partition Top-K.

    When `top_k` is None or `len(groups) <= top_k`, returns all groups sorted by
    relevance (chronologically for `02_a_timeline` after relevance tie-breaking).
    When `len(groups) > top_k`, performs round-robin per-subsection balanced
    selection so every subsection receives a guaranteed quota before filling any
    remaining slots by global score.
    """
    if not groups:
        return [], []

    subs = blueprint_subsections or [("default", chapter_key, [], [])]
    best_scores: Dict[int, float] = {}
    sub_rankings: List[List[Dict[str, Any]]] = []

    for _, _, spheres, kws in subs:
        scored = [
            (_score_group_for_subsection(g, spheres, kws, chapter_key), g)
            for g in groups
        ]
        for s, g in scored:
            gid = int(g["medoid_fact_id"])
            if gid not in best_scores or s > best_scores[gid]:
                best_scores[gid] = s
        scored.sort(key=lambda item: (-item[0], -item[1]["evidence_weight"], item[1]["medoid_fact_id"]))
        sub_rankings.append([item[1] for item in scored])

    def _global_sort_key(g: Dict[str, Any]) -> Tuple[Any, ...]:
        sc = best_scores.get(int(g["medoid_fact_id"]), 0.0)
        if chapter_key == "02_a_timeline":
            ds = g.get("date_span") or ""
            return (0 if ds else 1, ds or "9999", -sc, -g["evidence_weight"], g["medoid_fact_id"])
        return (-sc, -g["evidence_weight"], g["medoid_fact_id"])

    if top_k is None or len(groups) <= top_k:
        return sorted(groups, key=_global_sort_key), []

    selected: List[Dict[str, Any]] = []
    selected_ids: Set[int] = set()
    cursors = [0] * len(sub_rankings)

    while len(selected) < top_k:
        progressed = False
        for s_idx, ranked in enumerate(sub_rankings):
            while cursors[s_idx] < len(ranked):
                cand = ranked[cursors[s_idx]]
                cursors[s_idx] += 1
                cid = int(cand["medoid_fact_id"])
                if cid not in selected_ids:
                    selected.append(cand)
                    selected_ids.add(cid)
                    progressed = True
                    break
            if len(selected) >= top_k:
                break
        if not progressed:
            break

    if len(selected) < top_k:
        for cand in sorted(groups, key=_global_sort_key):
            cid = int(cand["medoid_fact_id"])
            if cid not in selected_ids:
                selected.append(cand)
                selected_ids.add(cid)
            if len(selected) >= top_k:
                break

    if chapter_key == "02_a_timeline":
        selected.sort(key=_global_sort_key)

    remaining = [g for g in groups if int(g["medoid_fact_id"]) not in selected_ids]
    return selected, remaining


def _centroid(vecs: List[List[float]]) -> Optional[List[float]]:
    if not vecs:
        return None
    dim = len(vecs[0])
    acc = [0.0] * dim
    for v in vecs:
        for i, val in enumerate(v):
            acc[i] += val
    n = float(len(vecs))
    return [x / n for x in acc]


def build_global_cluster_toc(
    remaining_groups: List[Dict[str, Any]],
    max_clusters: int = 35,
    initial_threshold: float = 0.68,
) -> List[Dict[str, Any]]:
    """Deterministically cluster remaining groups into <= `max_clusters` TOC entries."""
    if not remaining_groups:
        return []

    clusters: List[List[Dict[str, Any]]] = []
    cluster_vecs: List[Optional[List[float]]] = []
    tokens_map = {int(g["medoid_fact_id"]): set(_TOKEN_RE.findall(f"{g.get('category', '')} {g.get('representative_summary', '')}".lower())) for g in remaining_groups}

    for g in remaining_groups:
        vg = g.get("medoid_vector")
        best_idx = -1
        best_sim = -1.0
        for idx, c_vec in enumerate(cluster_vecs):
            if vg is not None and c_vec is not None:
                sim = _cosine_sim(vg, c_vec)
                if sim >= initial_threshold and sim > best_sim:
                    best_sim = sim
                    best_idx = idx
            else:
                rep_g = clusters[idx][0]
                sim = _jaccard_sim(tokens_map[int(g["medoid_fact_id"])], tokens_map[int(rep_g["medoid_fact_id"])])
                if sim >= 0.35 and sim > best_sim:
                    best_sim = sim
                    best_idx = idx
        if best_idx >= 0:
            clusters[best_idx].append(g)
            vecs_in = [x["medoid_vector"] for x in clusters[best_idx] if x.get("medoid_vector") is not None]
            cluster_vecs[best_idx] = _centroid(vecs_in)
        else:
            clusters.append([g])
            cluster_vecs.append(vg)

    while len(clusters) > max(1, max_clusters):
        best_pair = (0, 1)
        best_sim = -2.0
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                vi, vj = cluster_vecs[i], cluster_vecs[j]
                if vi is not None and vj is not None:
                    sim = _cosine_sim(vi, vj)
                else:
                    si = {s for g in clusters[i] for s in g.get("spheres", [])}
                    sj = {s for g in clusters[j] for s in g.get("spheres", [])}
                    ti = tokens_map[int(clusters[i][0]["medoid_fact_id"])]
                    tj = tokens_map[int(clusters[j][0]["medoid_fact_id"])]
                    sim = (0.3 if (si & sj) else 0.0) + _jaccard_sim(ti, tj)
                if sim > best_sim:
                    best_sim = sim
                    best_pair = (i, j)
        a, b = best_pair
        clusters[a].extend(clusters[b])
        vecs_in = [x["medoid_vector"] for x in clusters[a] if x.get("medoid_vector") is not None]
        cluster_vecs[a] = _centroid(vecs_in)
        clusters.pop(b)
        cluster_vecs.pop(b)

    toc: List[Dict[str, Any]] = []
    for c_groups in clusters:
        c_groups_sorted = sorted(c_groups, key=lambda g: (-g["evidence_weight"], g["medoid_fact_id"]))
        rep = c_groups_sorted[0]
        fids = sorted({fid for g in c_groups for fid in g["all_fact_ids"]})
        threads = sum(int(g.get("thread_count", 0)) for g in c_groups)
        spheres = sorted({s for g in c_groups for s in g.get("spheres", [])})
        raw_dates = [d for g in c_groups for d in (g.get("date_span") or "").split("..") if d]
        raw_dates.sort()
        date_span = f"{raw_dates[0]}..{raw_dates[-1]}" if len(raw_dates) >= 2 and raw_dates[0] != raw_dates[-1] else (raw_dates[0] if raw_dates else "")
        toc.append(
            {
                "cluster_id": "",
                "group_count": len(c_groups),
                "fact_count": len(fids),
                "thread_count": threads,
                "date_span": date_span,
                "spheres": spheres,
                "representative_summary": rep["representative_summary"],
                "all_fact_ids": fids,
            }
        )

    toc.sort(key=lambda c: (-c["fact_count"], c["all_fact_ids"][0] if c["all_fact_ids"] else 0))
    for idx, c in enumerate(toc, 1):
        c["cluster_id"] = f"C#{idx:02d}"
    return toc


def format_global_cluster_toc(clusters: List[Dict[str, Any]]) -> str:
    """Render compact 1-line-per-cluster Global TOC for remaining facts."""
    lines: List[str] = []
    for c in clusters:
        fids_str = ",".join(str(x) for x in c["all_fact_ids"])
        meta = [c["cluster_id"], f"{c['fact_count']} faktów"]
        if c.get("thread_count"):
            meta.append(f"{c['thread_count']}w")
        if c.get("date_span"):
            meta.append(c["date_span"])
        if c.get("spheres"):
            meta.append("".join(c["spheres"]))
        meta.append(f"F#{fids_str}")
        lines.append(f"[{' | '.join(meta)}] {c['representative_summary']}")
    return "\n".join(lines)


def build_reduce_batches(groups: List[Dict[str, Any]], batch_size: int = 40) -> List[List[Dict[str, Any]]]:
    """Partition groups into balanced batches (kept for backwards compatibility)."""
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
