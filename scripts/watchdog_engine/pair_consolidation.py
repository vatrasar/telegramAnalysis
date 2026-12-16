"""Post-stream 1-on-1 atomic System-1 pair consolidation (merge, link, or veto) for Watchdog v2."""

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .clients import call_decisions_api, extract_noul_prob
from .online_merge import build_bounded_candidate_dossier, find_merge_shortlist
from .people_store import merge_recheck_pair
from .schema import log_progress, normalize_label
from .transitive_links import is_hard_cooccurring

CONTRA_VETO_FLOOR = 0.38
PAIR_MERGE_SAME_ACCEPT = 0.80
PAIR_MERGE_COMBO_SAME = 0.65
PAIR_MERGE_COMBO_OVERLAP = 0.80
PAIR_LINK_SAME_FLOOR = 0.55
PAIR_LINK_OVERLAP_FLOOR = 0.72


def evaluate_pair_atomic_noul(
    kp_a: Dict[str, Any],
    kp_b: Dict[str, Any],
    thread_vecs: Dict[str, List[float]],
    thread_summaries: Dict[str, str],
    thread_meta: Optional[Dict[str, Tuple[int, str]]],
    api_key: str,
    triage_model: str,
    decider_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Tuple[float, float, float]:
    """Compare two full bounded dossiers 1-on-1 using 3 short, orthogonal atomic noul questions."""
    seen_a = kp_a.get("seen_threads") or []
    seen_b = kp_b.get("seen_threads") or []
    ref_tid_a = seen_b[-1] if seen_b else (seen_a[-1] if seen_a else "")
    ref_tid_b = seen_a[-1] if seen_a else (seen_b[-1] if seen_b else "")

    dossier_a = build_bounded_candidate_dossier(
        "ENTITY_A", kp_a, ref_tid_a, thread_vecs, thread_summaries, thread_meta=thread_meta
    )
    dossier_b = build_bounded_candidate_dossier(
        "ENTITY_B", kp_b, ref_tid_b, thread_vecs, thread_summaries, thread_meta=thread_meta
    )
    shared_tids = sorted(set(seen_a) & set(seen_b))
    co_note = (
        f"\n\nCO-OCCURRENCE NOTE: Both appeared in thread(s) {shared_tids[:3]}. "
        "Check carefully whether they are two distinct people contrasted in that thread (contradiction) "
        "or duplicate mentions of the same person."
        if shared_tids
        else ""
    )
    state_str = f"{dossier_a}\n\n{dossier_b}{co_note}"
    qs = {
        "same_person": {
            "type": "noul",
            "instructions": (
                f"Are ENTITY_A ('{kp_a['name']}') and ENTITY_B ('{kp_b['name']}') "
                "the exact same real-world individual?"
            ),
        },
        "has_contradiction": {
            "type": "noul",
            "instructions": (
                "Is there ANY concrete biographical or relational contradiction between ENTITY_A and ENTITY_B "
                "(e.g. different real name, different city/country/nationality, profession, marital status, "
                "different participant's circle, or explicitly contrasted as two distinct people)?"
            ),
        },
        "specific_overlap": {
            "type": "noul",
            "instructions": (
                "Do ENTITY_A and ENTITY_B share at least one specific identifying clue "
                "(proper name, nickname/initials, or concrete biographical event/trait — generic role/relationship "
                "labels like colleague, crush, friend, or ex alone are NOT specific clues)?"
            ),
        },
    }
    decider = decider_fn or call_decisions_api
    ans = decider(state_str, qs, api_key, triage_model, title="1-on-1 Atomic Entity Audit")
    return (
        extract_noul_prob(ans.get("same_person")),
        extract_noul_prob(ans.get("has_contradiction")),
        extract_noul_prob(ans.get("specific_overlap")),
    )


def _remove_direct_link(kp: Dict[str, Any], target_norm: str) -> None:
    links = kp.get("possible_same_as") or []
    if links:
        kp["possible_same_as"] = [
            lnk for lnk in links if normalize_label(str(lnk.get("name") or "")) != target_norm
        ]


def _upsert_direct_link(kp: Dict[str, Any], target_name: str, prob: float, tid: str) -> None:
    tnk = normalize_label(target_name)
    links = kp.setdefault("possible_same_as", [])
    for lnk in links:
        if normalize_label(str(lnk.get("name") or "")) == tnk:
            if prob > float(lnk.get("safeguard_prob") or 0.0):
                lnk["safeguard_prob"] = round(prob, 4)
            return
    links.append({
        "name": target_name,
        "safeguard_prob": round(prob, 4),
        "choice_prob": round(prob, 4),
        "thread_id": tid,
    })


def collect_consolidation_pairs(
    state: Any,
    global_pnorms: Set[str],
) -> List[Tuple[str, str]]:
    """Collect unique non-co-occurring pairs from existing possible_same_as links and _recheck_needed entities."""
    known = state.known_people
    alias_to_key: Dict[str, str] = {}
    for k, kp in known.items():
        alias_to_key[k] = k
        nk = normalize_label(kp.get("name", ""))
        if nk:
            alias_to_key[nk] = k
        for al in kp.get("aliases") or []:
            na = normalize_label(al)
            if na and na not in alias_to_key:
                alias_to_key[na] = k

    pairs: Set[Tuple[str, str]] = set()

    for u, kp in known.items():
        for lnk in kp.get("possible_same_as") or []:
            if lnk.get("transitive"):
                continue
            v = alias_to_key.get(normalize_label(str(lnk.get("name") or "")), "")
            if v and v != u and v in known and not is_hard_cooccurring(known[u], known[v]):
                pairs.add((u, v) if u < v else (v, u))

    for nk, kp in sorted(known.items()):
        recheck_flag = bool(kp.pop("_recheck_needed", None))
        recheck_item = kp.pop("_last_item", None)
        if not recheck_flag and not kp.get("aliases"):
            continue
        seen = kp.get("seen_threads") or []
        tid = str((recheck_item or {}).get("thread_id") or (seen[-1] if seen else ""))
        sl = find_merge_shortlist(
            tid, kp["name"], kp.get("role", ""), kp.get("attributes") or [], known, state.thread_vecs,
            cur_person_vec=kp.get("profile_vec"), extra_stopwords=global_pnorms,
            thread_meta=state.thread_meta, limit=5 if recheck_flag else 2,
            thread_sim_cache=getattr(state, "thread_sim_cache", None),
            prenormalized=bool(getattr(state, "prenormalized", False)),
        )
        for cand_k, _, _ in sl:
            if cand_k != nk and cand_k in known and not is_hard_cooccurring(known[nk], known[cand_k]):
                pairs.add((nk, cand_k) if nk < cand_k else (cand_k, nk))

    # Also pair non-co-occurring entities that share an exact name/alias key or high profile-vector similarity
    from vector_engine import dot_product

    keys_list = sorted(known.keys())
    prenorm = bool(getattr(state, "prenormalized", False))
    for i, u in enumerate(keys_list):
        u_labels = {normalize_label(known[u].get("name", "")), *(normalize_label(a) for a in (known[u].get("aliases") or []))}
        u_labels.discard("")
        u_vec = known[u].get("profile_vec")
        vec_hits: List[Tuple[float, str]] = []
        for j in range(i + 1, len(keys_list)):
            v = keys_list[j]
            if is_hard_cooccurring(known[u], known[v]):
                continue
            v_labels = {normalize_label(known[v].get("name", "")), *(normalize_label(a) for a in (known[v].get("aliases") or []))}
            v_labels.discard("")
            if u_labels & v_labels:
                pairs.add((u, v))
                continue
            v_vec = known[v].get("profile_vec")
            if u_vec and v_vec:
                sim = dot_product(u_vec, v_vec, prenormalized=prenorm)
                if sim >= 0.72:
                    vec_hits.append((sim, v))
        vec_hits.sort(reverse=True)
        for _, v in vec_hits[:3]:
            pairs.add((u, v))

    return sorted(pairs)


def run_post_stream_consolidation(
    state: Any,
    api_key: str,
    triage_model: str,
    decider_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    concurrency: int = 8,
    global_pnorms: Optional[Set[str]] = None,
    accept_threshold: float = PAIR_MERGE_SAME_ACCEPT,
) -> int:
    """Run parallel 1-on-1 atomic audits on candidate pairs: veto contradictions, merge matches, update links."""
    pairs = collect_consolidation_pairs(state, global_pnorms or set())
    if not pairs:
        return 0
    t0 = time.perf_counter()
    known = state.known_people

    def _snapshot(kp: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "name": kp.get("name", ""),
            "role": kp.get("role", ""),
            "desc": kp.get("desc", ""),
            "aliases": list(kp.get("aliases") or []),
            "attributes": list(kp.get("attributes") or []),
            "quotes": list(kp.get("quotes") or []),
            "seen_threads": list(kp.get("seen_threads") or []),
            "first_thread_id": kp.get("first_thread_id", ""),
        }

    work = [(u, v, _snapshot(known[u]), _snapshot(known[v])) for u, v in pairs]
    results: Dict[Tuple[str, str], Tuple[float, float, float]] = {}
    workers = min(max(1, int(concurrency)), len(work))
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {
                pool.submit(
                    evaluate_pair_atomic_noul,
                    ka, kb, state.thread_vecs, state.thread_summaries, state.thread_meta,
                    api_key, triage_model, decider_fn,
                ): (u, v)
                for u, v, ka, kb in work
            }
            for fut in as_completed(futs):
                results[futs[fut]] = fut.result()
    else:
        for u, v, ka, kb in work:
            results[(u, v)] = evaluate_pair_atomic_noul(
                ka, kb, state.thread_vecs, state.thread_summaries, state.thread_meta,
                api_key, triage_model, decider_fn,
            )

    redirect: Dict[str, str] = {}
    merges_out: List[Tuple[str, str, str]] = []
    vetoes = 0

    def _resolve(k: str) -> str:
        cur = redirect.get(k, k)
        while cur in redirect and redirect[cur] != cur:
            cur = redirect[cur]
        return cur

    for u, v in pairs:
        same_p, contra_p, overlap_p = results[(u, v)]
        ru, rv = _resolve(u), _resolve(v)
        if ru == rv or ru not in known or rv not in known:
            continue
        if ru != u or rv != v:
            # Never blindly chain-merge two already-merged clusters using a stale intermediate pair score
            direct_pair = (ru, rv) if ru < rv else (rv, ru)
            d_scores = results.get(direct_pair)
            if not d_scores:
                continue
            same_p, contra_p, overlap_p = d_scores
        if contra_p >= CONTRA_VETO_FLOOR:
            _remove_direct_link(known[ru], normalize_label(known[rv]["name"]))
            _remove_direct_link(known[rv], normalize_label(known[ru]["name"]))
            vetoes += 1
            continue
        if same_p >= accept_threshold or (same_p >= PAIR_MERGE_COMBO_SAME and overlap_p >= PAIR_MERGE_COMBO_OVERLAP):
            kept = merge_recheck_pair(known, ru, rv, merges_out)
            if kept:
                redirect[rv if kept == ru else ru] = kept
                log_progress(f"  [Consolidate Merge] {ru} + {rv} (same={same_p:.2f}, contra={contra_p:.2f}, ov={overlap_p:.2f})")
            continue
        if same_p >= PAIR_LINK_SAME_FLOOR and overlap_p >= PAIR_LINK_OVERLAP_FLOOR:
            comb = round(max(same_p, (same_p + overlap_p) / 2.0), 4)
            tid_ref = (known[ru].get("seen_threads") or [""])[-1]
            _upsert_direct_link(known[ru], known[rv]["name"], comb, tid_ref)
            _upsert_direct_link(known[rv], known[ru]["name"], comb, tid_ref)

    if merges_out:
        existing_m = getattr(state, "post_stream_merges", None) or []
        setattr(state, "post_stream_merges", [*existing_m, *merges_out])

    log_progress(
        f"[Watchdog A] Post-stream 1-on-1 consolidation: {len(work)} pair(s), "
        f"merged={len(merges_out)}, vetoed={vetoes} in {time.perf_counter() - t0:.2f}s (c={workers})"
    )
    return len(work)
