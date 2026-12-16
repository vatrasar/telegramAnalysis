"""Transitive uncertainty-link propagation (`possible_same_as`) for Watchdog v2."""

import heapq
from typing import Any, Dict, List, Optional, Set, Tuple

from vector_engine import dot_product

from .schema import normalize_label

MERGE_SAFEGUARD_GRAY = 0.65
TRANSITIVE_MIN_PROB = 0.78
MAX_TRANSITIVE_HOPS = 2
HUB_DEGREE_GUARD = 4
MIN_BRIDGE_PROFILE_SIM = 0.55

def is_hard_cooccurring(kp_a: Dict[str, Any], kp_b: Dict[str, Any]) -> bool:
    """Return True if two entities co-occurred in >=2 threads or in a single thread without sharing a name/alias."""
    sa = set(kp_a.get("seen_threads") or [])
    sb = set(kp_b.get("seen_threads") or [])
    overlap = sa & sb
    if not overlap:
        return False
    if len(overlap) >= 2:
        return True
    la = {normalize_label(kp_a.get("name", "")), *(normalize_label(a) for a in (kp_a.get("aliases") or []))}
    lb = {normalize_label(kp_b.get("name", "")), *(normalize_label(a) for a in (kp_b.get("aliases") or []))}
    la.discard("")
    lb.discard("")
    if (la & lb) and len(sa) >= 2 and len(sb) >= 2:
        return False
    return True


def should_accept_merge(
    pname: str,
    cand_kp: Dict[str, Any],
    s_prob: float,
    p_prob: float,
    tid: str,
    accept_threshold: float = 0.85,
    extra_stopwords: Optional[Set[str]] = None,
    prole: str = "",
    pattrs: Optional[List[str]] = None,
) -> bool:
    """Accept Stream-A merge when non-co-occurring and strict same >= accept_threshold."""
    if tid and tid in (cand_kp.get("seen_threads") or []):
        return False
    return s_prob >= accept_threshold


def _allows_transitive_bridge(
    u: str,
    cur: str,
    nxt: str,
    known_people: Dict[str, Dict[str, Any]],
    direct_edges: Dict[str, Dict[str, Dict[str, Any]]],
    min_bridge_sim: float,
) -> bool:
    """Block 2-hop bridging through busy/generic hubs when endpoints have dissimilar profile vectors."""
    if cur == u:
        return True
    u_vec = known_people.get(u, {}).get("profile_vec")
    n_vec = known_people.get(nxt, {}).get("profile_vec")
    if not u_vec or not n_vec:
        return True
    sim = dot_product(u_vec, n_vec)
    if len(direct_edges.get(cur) or {}) >= HUB_DEGREE_GUARD:
        return sim >= min_bridge_sim
    return sim >= (min_bridge_sim - 0.12)


def propagate_transitive_links(
    known_people: Dict[str, Dict[str, Any]],
    min_path_prob: float = MERGE_SAFEGUARD_GRAY,
    min_transitive_prob: float = TRANSITIVE_MIN_PROB,
    max_hops: int = MAX_TRANSITIVE_HOPS,
    min_bridge_sim: float = MIN_BRIDGE_PROFILE_SIM,
) -> int:
    """Resolve aliases and propagate bounded-hop, non-co-occurring transitive possible_same_as links."""
    alias_to_key: Dict[str, str] = {}
    for k, kp in known_people.items():
        alias_to_key[k] = k
        nk = normalize_label(kp.get("name", ""))
        if nk:
            alias_to_key[nk] = k
        for al in kp.get("aliases") or []:
            na = normalize_label(al)
            if na and na not in alias_to_key:
                alias_to_key[na] = k

    direct_edges: Dict[str, Dict[str, Dict[str, Any]]] = {k: {} for k in known_people}
    for u, kp in known_people.items():
        for link in kp.get("possible_same_as") or []:
            if link.get("transitive"):
                continue
            v = alias_to_key.get(normalize_label(link.get("name", "")), "")
            if not v or v == u or v not in known_people:
                continue
            if is_hard_cooccurring(known_people[u], known_people[v]):
                continue
            prob = float(link.get("safeguard_prob") or link.get("choice_prob") or 0.0)
            if prob < min_path_prob:
                continue
            tid = str(link.get("thread_id") or "")
            for a, b in ((u, v), (v, u)):
                prev = direct_edges[a].get(b)
                if prev is None or prob > prev["safeguard_prob"]:
                    direct_edges[a][b] = {
                        "name": known_people[b]["name"],
                        "safeguard_prob": round(prob, 4),
                        "choice_prob": round(float(link.get("choice_prob") or prob), 4),
                        "thread_id": tid,
                        "transitive": False,
                    }

    added_transitive = 0
    hop_limit = max(1, int(max_hops))
    for u in known_people:
        best: Dict[str, Tuple[float, str]] = {u: (1.0, "")}
        heap: List[Tuple[float, int, str]] = [(-1.0, 0, u)]
        while heap:
            neg_p, hops, cur = heapq.heappop(heap)
            cur_p = -neg_p
            if cur_p < best.get(cur, (0.0, ""))[0] - 1e-12:
                continue
            if hops >= hop_limit:
                continue
            for nxt, edge in direct_edges[cur].items():
                if edge["safeguard_prob"] < min_transitive_prob:
                    continue
                if is_hard_cooccurring(known_people[u], known_people[nxt]):
                    continue
                if not _allows_transitive_bridge(u, cur, nxt, known_people, direct_edges, min_bridge_sim):
                    continue
                nxt_p = cur_p * edge["safeguard_prob"]
                if nxt_p >= min_transitive_prob and nxt_p > best.get(nxt, (0.0, ""))[0] + 1e-12:
                    via = known_people[cur]["name"] if cur != u else ""
                    best[nxt] = (nxt_p, via)
                    heapq.heappush(heap, (-nxt_p, hops + 1, nxt))

        final_links: List[Dict[str, Any]] = list(direct_edges[u].values())
        for v, (path_p, via) in best.items():
            if v == u or v in direct_edges[u]:
                continue
            added_transitive += 1
            final_links.append({
                "name": known_people[v]["name"],
                "safeguard_prob": round(path_p, 4),
                "choice_prob": round(path_p, 4),
                "thread_id": f"transitive via {via}" if via else "transitive",
                "transitive": True,
                "via": via,
            })
        final_links.sort(key=lambda x: (not x.get("transitive", False), x["safeguard_prob"]), reverse=True)
        known_people[u]["possible_same_as"] = final_links

    return added_transitive
