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
PAIR_MERGE_OVERLAP_FLOOR = 0.48
PAIR_MERGE_SLAM_SAME = 0.88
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
                "(e.g. two incompatible proper names, different city/country/nationality, profession, marital status, "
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
    return (extract_noul_prob(ans.get("same_person")), extract_noul_prob(ans.get("has_contradiction")), extract_noul_prob(ans.get("specific_overlap")))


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
    links.append({"name": target_name, "safeguard_prob": round(prob, 4), "choice_prob": round(prob, 4), "thread_id": tid})


def _can_evaluate_pair(kp_a: Dict[str, Any], kp_b: Dict[str, Any]) -> bool:
    """Allow non-co-occurring pairs, or co-occurring pairs sharing a label/alias or >=0.80 direct link."""
    if not is_hard_cooccurring(kp_a, kp_b):
        return True
    la = {normalize_label(kp_a.get("name", "")), *(normalize_label(a) for a in (kp_a.get("aliases") or []))} - {""}
    lb = {normalize_label(kp_b.get("name", "")), *(normalize_label(a) for a in (kp_b.get("aliases") or []))} - {""}
    if la & lb:
        return True
    return any(
        not lnk.get("transitive") and float(lnk.get("safeguard_prob") or 0.0) >= 0.80
        and normalize_label(str(lnk.get("name") or "")) in tgt
        for src, tgt in ((kp_a, lb), (kp_b, la)) for lnk in (src.get("possible_same_as") or [])
    )


def _build_alias_map(known: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, kp in known.items():
        out[k] = k
        for lbl in [kp.get("name", ""), *(kp.get("aliases") or [])]:
            nl = normalize_label(lbl)
            if nl and nl not in out:
                out[nl] = k
    return out


def collect_consolidation_pairs(
    state: Any,
    global_pnorms: Set[str],
) -> List[Tuple[str, str]]:
    """Collect unique non-co-occurring pairs from existing possible_same_as links and _recheck_needed entities."""
    known = state.known_people
    alias_to_key = _build_alias_map(known)

    pairs: Set[Tuple[str, str]] = set()

    for u, kp in known.items():
        for lnk in kp.get("possible_same_as") or []:
            if lnk.get("transitive"):
                continue
            v = alias_to_key.get(normalize_label(str(lnk.get("name") or "")), "")
            if v and v != u and v in known and _can_evaluate_pair(known[u], known[v]):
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
            if cand_k != nk and cand_k in known and _can_evaluate_pair(known[nk], known[cand_k]):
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
            v_labels = {normalize_label(known[v].get("name", "")), *(normalize_label(a) for a in (known[v].get("aliases") or []))} - {""}
            if u_labels & v_labels:
                pairs.add((u, v))
                continue
            if not _can_evaluate_pair(known[u], known[v]):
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
    """Run wave-based 1-on-1 atomic audits with Union-Find + cannot-link pruning."""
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

    from vector_engine import dot_product

    prenorm = bool(getattr(state, "prenormalized", False))
    label_cache: Dict[str, Set[str]] = {
        k: ({normalize_label(kp.get("name", "")), *(normalize_label(a) for a in (kp.get("aliases") or []))} - {""})
        for k, kp in known.items()
    }
    base_cache: Dict[str, Set[str]] = {
        k: {s for lbl in [kp.get("name", ""), *(kp.get("aliases") or [])] for s in [normalize_label(lbl.split("(")[0])] if len(s) >= 2}
        for k, kp in known.items()
    }

    def _pair_priority(pair: Tuple[str, str]) -> float:
        u, v = pair
        if u not in known or v not in known:
            return 0.0
        sc = 0.0
        if label_cache.get(u, set()) & label_cache.get(v, set()):
            sc += 0.35
        va, vb = known[u].get("profile_vec"), known[v].get("profile_vec")
        if va and vb:
            sc += dot_product(va, vb, prenormalized=prenorm)
        return sc

    remaining: List[Tuple[str, str]] = sorted(pairs, key=_pair_priority, reverse=True)
    redirect: Dict[str, str] = {}
    merges_out: List[Tuple[str, str, str]] = []
    cannot_link: Set[Tuple[str, str]] = set()
    evaluated_pairs: Set[Tuple[str, str]] = set()
    positive_matches: Dict[str, Set[str]] = {}
    deferred_merges: List[Tuple[str, str, float, float, float]] = []
    vetoes = 0
    evaluated_calls = 0
    pruned_calls = 0
    workers = max(1, int(concurrency))

    def _resolve(k: str) -> str:
        cur = redirect.get(k, k)
        while cur in redirect and redirect[cur] != cur:
            cur = redirect[cur]
        return cur

    def _remap_pair_set(pset: Set[Tuple[str, str]], old_k: str, kept_k: str) -> Set[Tuple[str, str]]:
        out: Set[Tuple[str, str]] = set()
        for a, b in pset:
            na = kept_k if a == old_k else a
            nb = kept_k if b == old_k else b
            if na != nb:
                out.add((na, nb) if na < nb else (nb, na))
        return out

    def _is_contested_pair(a: str, b: str, same_p: float = 0.0) -> bool:
        """True if a or b has another merge-level match w that is explicitly contradicted (cannot_link) with the other side."""
        if same_p >= 0.92 and ((label_cache.get(a, set()) & label_cache.get(b, set())) or (base_cache.get(a, set()) & base_cache.get(b, set()))):
            return False
        for w in positive_matches.get(a, set()):
            rw = _resolve(w)
            if rw not in (a, b) and rw in known:
                ck_wb = (rw, b) if rw < b else (b, rw)
                if ck_wb in cannot_link:
                    return True
        for w in positive_matches.get(b, set()):
            rw = _resolve(w)
            if rw not in (a, b) and rw in known:
                ck_wa = (rw, a) if rw < a else (a, rw)
                if ck_wa in cannot_link:
                    return True
        return False

    def _apply_merge_or_link(a: str, b: str, same_p: float, contra_p: float, overlap_p: float) -> None:
        nonlocal cannot_link, evaluated_pairs
        ra, rb = _resolve(a), _resolve(b)
        if ra == rb or ra not in known or rb not in known:
            return
        ck_ab = (ra, rb) if ra < rb else (rb, ra)
        if ck_ab in cannot_link or not _can_evaluate_pair(known[ra], known[rb]):
            return
        if _is_contested_pair(ra, rb, same_p=same_p):
            comb = round(max(same_p, (same_p + overlap_p) / 2.0), 4)
            tid_ref = (known[ra].get("seen_threads") or [""])[-1]
            _upsert_direct_link(known[ra], known[rb]["name"], comb, tid_ref)
            _upsert_direct_link(known[rb], known[ra]["name"], comb, tid_ref)
            log_progress(f"  [Consolidate Contested->Link] {ra} <-> {rb} (held separate due to incompatible match)")
            return
        kept = merge_recheck_pair(known, ra, rb, merges_out, allow_cooccurring=True)
        if kept:
            other = rb if kept == ra else ra
            redirect[other] = kept
            cannot_link = _remap_pair_set(cannot_link, other, kept)
            evaluated_pairs = _remap_pair_set(evaluated_pairs, other, kept)
            pos_other = positive_matches.pop(other, set())
            positive_matches.setdefault(kept, set()).update(pos_other)
            label_cache.setdefault(kept, set()).update(label_cache.get(other, set()))
            base_cache.setdefault(kept, set()).update(base_cache.get(other, set()))
            log_progress(f"  [Consolidate Merge] {ra} + {rb} (same={same_p:.2f}, contra={contra_p:.2f}, ov={overlap_p:.2f})")

    while remaining:
        active_edges: List[Tuple[str, str, Tuple[str, str]]] = []
        seen_ck: Set[Tuple[str, str]] = set()
        for u, v in remaining:
            ru, rv = _resolve(u), _resolve(v)
            if ru == rv or ru not in known or rv not in known:
                pruned_calls += 1
                continue
            ck = (ru, rv) if ru < rv else (rv, ru)
            if ck in cannot_link or ck in evaluated_pairs or not _can_evaluate_pair(known[ru], known[rv]):
                pruned_calls += 1
                continue
            if ck in seen_ck:
                pruned_calls += 1
                continue
            seen_ck.add(ck)
            active_edges.append((ru, rv, ck))

        if not active_edges:
            break

        # Pick vertex-disjoint edges first (safe parallel merges), then fill up to concurrency
        wave: List[Tuple[str, str, Tuple[str, str]]] = []
        wave_nodes: Set[str] = set()
        leftover: List[Tuple[str, str, Tuple[str, str]]] = []
        for edge in active_edges:
            ru, rv, ck = edge
            if len(wave) < workers and ru not in wave_nodes and rv not in wave_nodes:
                wave.append(edge)
                wave_nodes.add(ru)
                wave_nodes.add(rv)
            else:
                leftover.append(edge)
        for edge in leftover:
            if len(wave) >= workers:
                break
            wave.append(edge)

        wave_ck = {ck for _, _, ck in wave}
        remaining = [
            (u, v) for (u, v) in remaining
            if ((_resolve(u), _resolve(v)) if _resolve(u) < _resolve(v) else (_resolve(v), _resolve(u))) not in wave_ck
        ]

        work = [(ru, rv, ck, _snapshot(known[ru]), _snapshot(known[rv])) for ru, rv, ck in wave]
        wave_results: Dict[Tuple[str, str], Tuple[float, float, float]] = {}
        w_workers = min(workers, len(work))
        if w_workers > 1:
            with ThreadPoolExecutor(max_workers=w_workers) as pool:
                futs = {
                    pool.submit(
                        evaluate_pair_atomic_noul,
                        ka, kb, state.thread_vecs, state.thread_summaries, state.thread_meta,
                        api_key, triage_model, decider_fn,
                    ): ck
                    for _, _, ck, ka, kb in work
                }
                for fut in as_completed(futs):
                    wave_results[futs[fut]] = fut.result()
        else:
            for _, _, ck, ka, kb in work:
                wave_results[ck] = evaluate_pair_atomic_noul(
                    ka, kb, state.thread_vecs, state.thread_summaries, state.thread_meta,
                    api_key, triage_model, decider_fn,
                )
        evaluated_calls += len(work)

        for ru, rv, ck in wave:
            same_p, contra_p, overlap_p = wave_results[ck]
            ru2, rv2 = _resolve(ru), _resolve(rv)
            if ru2 == rv2 or ru2 not in known or rv2 not in known:
                continue
            if ru2 != ru or rv2 != rv:
                # Re-queue resolved cluster pair for clean evaluation rather than using stale snapshot
                remaining.insert(0, (ru2, rv2))
                continue
            evaluated_pairs.add(ck)
            if contra_p >= CONTRA_VETO_FLOOR:
                _remove_direct_link(known[ru2], normalize_label(known[rv2]["name"]))
                _remove_direct_link(known[rv2], normalize_label(known[ru2]["name"]))
                cannot_link.add(ck)
                vetoes += 1
                continue
            is_merge_hit = (
                (same_p >= PAIR_MERGE_SLAM_SAME and contra_p < 0.05)
                or same_p >= 0.92
                or (same_p >= accept_threshold and overlap_p >= PAIR_MERGE_OVERLAP_FLOOR)
                or (same_p >= PAIR_MERGE_COMBO_SAME and overlap_p >= PAIR_MERGE_COMBO_OVERLAP)
            )
            if is_merge_hit:
                positive_matches.setdefault(ru2, set()).add(rv2)
                positive_matches.setdefault(rv2, set()).add(ru2)
                is_slam_dunk = (same_p >= 0.95 and contra_p < 0.05)
                has_other_pending = (not is_slam_dunk) and any(
                    _resolve(x) in (ru2, rv2) and _resolve(y) not in (ru2, rv2)
                    for a, b in remaining
                    for x, y in ((a, b), (b, a))
                )
                if has_other_pending:
                    deferred_merges.append((ru2, rv2, same_p, contra_p, overlap_p))
                else:
                    _apply_merge_or_link(ru2, rv2, same_p, contra_p, overlap_p)
                continue
            if same_p >= PAIR_LINK_SAME_FLOOR and overlap_p >= PAIR_LINK_OVERLAP_FLOOR:
                comb = round(max(same_p, (same_p + overlap_p) / 2.0), 4)
                tid_ref = (known[ru2].get("seen_threads") or [""])[-1]
                _upsert_direct_link(known[ru2], known[rv2]["name"], comb, tid_ref)
                _upsert_direct_link(known[rv2], known[ru2]["name"], comb, tid_ref)

    for a, b, sp, cp, op in deferred_merges:
        _apply_merge_or_link(a, b, sp, cp, op)

    if merges_out:
        existing_m = getattr(state, "post_stream_merges", None) or []
        setattr(state, "post_stream_merges", [*existing_m, *merges_out])

    log_progress(
        f"[Watchdog A] Post-stream 1-on-1 consolidation: {evaluated_calls}/{len(pairs)} pair(s) "
        f"(pruned={pruned_calls}), merged={len(merges_out)}, vetoed={vetoes} in {time.perf_counter() - t0:.2f}s (c={workers})"
    )
    return evaluated_calls


def veto_transitive_contradictions(
    known_people: Dict[str, Dict[str, Any]],
    thread_vecs: Dict[str, List[float]],
    thread_summaries: Dict[str, str],
    thread_meta: Optional[Dict[str, Tuple[int, str]]],
    api_key: str,
    fast_model: str,
    decider_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    concurrency: int = 8,
) -> int:
    """Audit newly propagated transitive links with Weak System 1 (has_contradiction) and veto contradictions."""
    if not api_key or not fast_model:
        return 0
    alias_to_key = _build_alias_map(known_people)

    trans_pairs: Set[Tuple[str, str]] = set()
    for u, kp in known_people.items():
        for lnk in kp.get("possible_same_as") or []:
            if not lnk.get("transitive"):
                continue
            v = alias_to_key.get(normalize_label(str(lnk.get("name") or "")), "")
            if v and v != u and v in known_people:
                trans_pairs.add((u, v) if u < v else (v, u))
    if not trans_pairs:
        return 0

    pairs_list = sorted(trans_pairs)
    decider = decider_fn or call_decisions_api

    def _check_contra(uv: Tuple[str, str]) -> Tuple[Tuple[str, str], float]:
        u, v = uv
        ka, kb = known_people[u], known_people[v]
        sa, sb = ka.get("seen_threads") or [], kb.get("seen_threads") or []
        ra = sb[-1] if sb else (sa[-1] if sa else "")
        rb = sa[-1] if sa else (sb[-1] if sb else "")
        da = build_bounded_candidate_dossier("ENTITY_A", ka, ra, thread_vecs, thread_summaries, thread_meta=thread_meta)
        db = build_bounded_candidate_dossier("ENTITY_B", kb, rb, thread_vecs, thread_summaries, thread_meta=thread_meta)
        qs = {"has_contradiction": {
            "type": "noul",
            "instructions": (
                "Is there ANY concrete biographical or relational contradiction between ENTITY_A and ENTITY_B "
                "(e.g. two incompatible proper names, different city/country/nationality, profession, marital status, "
                "different participant's circle, or explicitly contrasted as two distinct people)?"
            ),
        }}
        ans = decider(f"{da}\n\n{db}", qs, api_key, fast_model, title="Strong-S1 Transitive Veto")
        return uv, extract_noul_prob(ans.get("has_contradiction"))

    vetoed = 0
    workers = min(max(1, int(concurrency)), len(pairs_list))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for (u, v), contra in pool.map(_check_contra, pairs_list):
            if contra >= CONTRA_VETO_FLOOR:
                _remove_direct_link(known_people[u], normalize_label(known_people[v]["name"]))
                _remove_direct_link(known_people[v], normalize_label(known_people[u]["name"]))
                vetoed += 1
                log_progress(f"  [Strong-S1 Transitive Veto] {u} <-> {v} (contra={contra:.2f})")
    return vetoed
