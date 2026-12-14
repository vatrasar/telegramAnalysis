"""Transitive uncertainty-link propagation (`possible_same_as`) for Watchdog v2."""

import heapq
from typing import Any, Dict, List, Tuple

from .schema import normalize_label

MERGE_SAFEGUARD_GRAY = 0.65
TRANSITIVE_MIN_PROB = 0.70


def propagate_transitive_links(
    known_people: Dict[str, Dict[str, Any]],
    min_path_prob: float = MERGE_SAFEGUARD_GRAY,
    min_transitive_prob: float = TRANSITIVE_MIN_PROB,
) -> int:
    """Resolve aliases and propagate transitive possible_same_as links using max-product path confidence."""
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
    for u in known_people:
        best: Dict[str, Tuple[float, str]] = {u: (1.0, "")}
        heap: List[Tuple[float, str]] = [(-1.0, u)]
        while heap:
            neg_p, cur = heapq.heappop(heap)
            cur_p = -neg_p
            if cur_p < best.get(cur, (0.0, ""))[0] - 1e-12:
                continue
            for nxt, edge in direct_edges[cur].items():
                if edge["safeguard_prob"] < min_transitive_prob:
                    continue
                nxt_p = cur_p * edge["safeguard_prob"]
                if nxt_p >= min_transitive_prob and nxt_p > best.get(nxt, (0.0, ""))[0] + 1e-12:
                    via = known_people[cur]["name"] if cur != u else ""
                    best[nxt] = (nxt_p, via)
                    heapq.heappush(heap, (-nxt_p, nxt))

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
