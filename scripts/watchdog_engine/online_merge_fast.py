"""Deterministic acceleration helpers for Stream A: speculative lookahead, batched embeds, parallel polish & re-check."""

import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .online_merge import (
    MERGE_SAFEGUARD_ACCEPT,
    build_bounded_candidate_dossier,
    clean_sender_possessive,
    embed_texts_cached,
    evaluate_merge_candidates_multi_noul,
    extract_verbatim_quote,
    find_merge_shortlist,
    format_person_embed_text,
    generate_canonical_label_system3,
    order_thread_people_universally,
    select_top_similar_labels,
)
from .people_store import apply_recheck_results
from .schema import log_progress, merge_unique_str_list, normalize_label
from .verification import is_chat_participant


def bump_person_version(kp: Dict[str, Any]) -> int:
    """Increment an entity's mutation counter used for exact speculative shortlist validation."""
    ver = int(kp.get("_ver") or 0) + 1
    kp["_ver"] = ver
    return ver


def snapshot_shortlist_immutable(
    shortlist: List[Tuple[str, Dict[str, Any], float]],
) -> Tuple[Tuple[Tuple[str, int], ...], List[Tuple[str, Dict[str, Any], float]]]:
    """Return exact (norm_key, _ver) signature + shallow-immutable copies for thread-safe HTTP calls."""
    sig_parts: List[Tuple[str, int]] = []
    copied: List[Tuple[str, Dict[str, Any], float]] = []
    for nk, kp, score in shortlist:
        sig_parts.append((nk, int(kp.get("_ver") or 0)))
        kp_copy = {
            "name": kp.get("name", ""),
            "role": kp.get("role", ""),
            "desc": kp.get("desc", ""),
            "aliases": list(kp.get("aliases") or []),
            "attributes": list(kp.get("attributes") or []),
            "quotes": list(kp.get("quotes") or []),
            "first_thread_id": kp.get("first_thread_id", ""),
            "seen_threads": list(kp.get("seen_threads") or []),
        }
        copied.append((nk, kp_copy, score))
    return tuple(sig_parts), copied


def flush_dirty_profile_vectors(
    state: Any,
    dirty_keys: Set[str],
    api_key: str,
    embed_fn: Optional[Callable[..., List[List[float]]]] = None,
) -> int:
    """Batch-embed all modified/new person profiles from the completed thread in one HTTP round-trip."""
    if not dirty_keys:
        return 0
    targets: List[Tuple[Dict[str, Any], str]] = []
    for nk in dirty_keys:
        kp = state.known_people.get(nk)
        if not kp:
            continue
        ptxt = format_person_embed_text(
            kp["name"], kp.get("role", ""), kp.get("attributes") or [], kp.get("aliases") or []
        )
        if ptxt:
            targets.append((kp, ptxt))
    if not targets:
        return 0
    vecs = embed_texts_cached(
        [ptxt for _, ptxt in targets],
        state.person_vec_cache,
        api_key,
        state.embed_model,
        embed_fn=embed_fn,
    )
    updated = 0
    for (kp, _), vec in zip(targets, vecs):
        if vec:
            kp["profile_vec"] = vec
            updated += 1
    return updated


class SpeculativeMergePrefetcher:
    """CPU-style deterministic lookahead prefetcher for Stream A `multi-noul` merge calls.

    Main thread computes upcoming shortlist signatures on the live `known_people` and submits
    read-only HTTP evaluations on immutable candidate copies to a background thread pool.
    When the chronological loop reaches a mention, it validates exact `(norm_key, _ver)` equality:
    - Exact match -> 0 ms cache hit (bit-for-bit identical to sequential execution).
    - Any candidate added/mutated/re-ranked -> discard stale speculation and evaluate live.
    """

    def __init__(
        self,
        state: Any,
        api_key: str,
        triage_model: str,
        decider_fn: Optional[Callable[..., Dict[str, Any]]] = None,
        max_workers: int = 6,
        window: int = 6,
    ) -> None:
        self.state = state
        self.api_key = api_key
        self.triage_model = triage_model
        self.decider_fn = decider_fn
        self.window = max(0, int(window))
        self.max_workers = max(1, int(max_workers))
        self._live_pool: Optional[ThreadPoolExecutor] = (
            ThreadPoolExecutor(max_workers=max(4, self.max_workers)) if self.max_workers > 1 else None
        )
        self._spec_pool: Optional[ThreadPoolExecutor] = (
            ThreadPoolExecutor(max_workers=max(2, self.max_workers)) if (self.max_workers > 1 and self.window > 0) else None
        )
        # Key: (thread_id, norm_key) -> (sig, shortlist, Future)
        self._inflight: Dict[Tuple[str, str], Tuple[Tuple[Tuple[str, int], ...], List[Tuple[str, Dict[str, Any], float]], Future]] = {}
        self.hits = 0
        self.misses = 0
        self.submitted = 0

    def close(self) -> None:
        if self._live_pool is not None:
            self._live_pool.shutdown(wait=False, cancel_futures=True)
            self._live_pool = None
        if self._spec_pool is not None:
            self._spec_pool.shutdown(wait=False, cancel_futures=True)
            self._spec_pool = None
        self._inflight.clear()

    def _compute_shortlist(
        self,
        item: Dict[str, Any],
        p: Dict[str, Any],
    ) -> Tuple[str, str, str, List[str], str, List[Tuple[str, Dict[str, Any], float]]]:
        tid = item["thread_id"]
        pnorms = item["participant_norms"]
        pname = clean_sender_possessive(str(p.get("name") or "").strip())
        prole = str(p.get("role") or "").strip()
        nk = normalize_label(pname)
        pattrs = [str(a).strip() for a in (p.get("attributes") or []) if str(a).strip()]
        quote = extract_verbatim_quote(item.get("context", ""), p.get("msg_id"))
        cur_pvec = self.state.person_vec_cache.get(format_person_embed_text(pname, prole, pattrs), [])
        known = self.state.known_people
        shortlist = find_merge_shortlist(
            tid, pname, prole, pattrs, known, self.state.thread_vecs,
            cur_person_vec=cur_pvec, extra_stopwords=pnorms, thread_meta=self.state.thread_meta, limit=5,
            thread_sim_cache=getattr(self.state, "thread_sim_cache", None),
            prenormalized=bool(getattr(self.state, "prenormalized", False)),
        )
        if nk in known and tid not in (known[nk].get("seen_threads") or []) and all(c[0] != nk for c in shortlist):
            shortlist = [(nk, known[nk], 99.0)] + shortlist[:4]
        return pname, prole, nk, pattrs, quote, shortlist

    def prefetch_upcoming(
        self,
        upcoming_pairs: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]],
    ) -> None:
        """Schedule background read-only multi-noul calls for upcoming lookahead threads."""
        if self._spec_pool is None or self.window <= 0 or not self.state.known_people:
            return
        for item, parsed_people in upcoming_pairs[: self.window]:
            tid = item["thread_id"]
            pnorms = item["participant_norms"]
            ordered = order_thread_people_universally(parsed_people, pnorms)
            for p in ordered:
                pname = clean_sender_possessive(str(p.get("name") or "").strip())
                prole = str(p.get("role") or "").strip()
                if not pname or is_chat_participant(pname, prole, pnorms):
                    continue
                nk = normalize_label(pname)
                if not nk:
                    continue
                key = (tid, nk)
                pname, prole, nk, pattrs, quote, shortlist = self._compute_shortlist(item, p)
                if not shortlist:
                    continue
                sig, copied_sl = snapshot_shortlist_immutable(shortlist)
                prev = self._inflight.get(key)
                if prev is not None and prev[0] == sig:
                    continue
                item_copy = {
                    "thread_id": tid,
                    "start_date": item.get("start_date", ""),
                    "context": item.get("context", ""),
                }
                fut = self._spec_pool.submit(
                    evaluate_merge_candidates_multi_noul,
                    item_copy,
                    pname,
                    prole,
                    pattrs,
                    quote,
                    copied_sl,
                    self.state.thread_vecs,
                    self.state.thread_summaries,
                    self.api_key,
                    self.triage_model,
                    self.decider_fn,
                    self.state.thread_meta,
                    p.get("msg_id"),
                )
                self._inflight[key] = (sig, shortlist, fut)
                self.submitted += 1

    def evaluate_thread_batch(
        self,
        item: Dict[str, Any],
        ordered: List[Dict[str, Any]],
    ) -> Dict[str, Tuple[Tuple[Tuple[str, int], ...], List[Tuple[str, Dict[str, Any], float]], List[Tuple[str, float, float]]]]:
        """Validate speculative hits and run remaining mentions in the SAME thread concurrently."""
        tid = item["thread_id"]
        pnorms = item["participant_norms"]
        results: Dict[str, Tuple[Tuple[Tuple[str, int], ...], List[Tuple[str, Dict[str, Any], float]], List[Tuple[str, float, float]]]] = {}
        to_run: List[Tuple[str, Tuple[Tuple[str, int], ...], List[Tuple[str, Dict[str, Any], float]], Tuple[Any, ...]]] = []

        for p in ordered:
            pname = clean_sender_possessive(str(p.get("name") or "").strip())
            prole = str(p.get("role") or "").strip()
            if not pname or is_chat_participant(pname, prole, pnorms):
                continue
            nk = normalize_label(pname)
            if not nk:
                continue
            if nk in self.state.known_people and tid in (self.state.known_people[nk].get("seen_threads") or []):
                continue
            pname, prole, nk, pattrs, quote, shortlist = self._compute_shortlist(item, p)
            if not shortlist:
                results[nk] = ((), [], [])
                continue
            sig, copied_sl = snapshot_shortlist_immutable(shortlist)
            key = (tid, nk)
            spec = self._inflight.pop(key, None)
            if spec is not None and spec[0] == sig:
                self.hits += 1
                results[nk] = (sig, shortlist, spec[2].result())
            else:
                if spec is not None:
                    self.misses += 1
                item_copy = {
                    "thread_id": tid,
                    "start_date": item.get("start_date", ""),
                    "context": item.get("context", ""),
                }
                to_run.append((
                    nk,
                    sig,
                    shortlist,
                    (
                        item_copy, pname, prole, pattrs, quote, copied_sl,
                        self.state.thread_vecs, self.state.thread_summaries,
                        self.api_key, self.triage_model, self.decider_fn, self.state.thread_meta, p.get("msg_id"),
                    ),
                ))

        if len(to_run) == 1 or self._live_pool is None:
            for nk, sig, shortlist, call_args in to_run:
                results[nk] = (sig, shortlist, evaluate_merge_candidates_multi_noul(*call_args))
        elif len(to_run) > 1:
            futs = {
                self._live_pool.submit(evaluate_merge_candidates_multi_noul, *call_args): (nk, sig, shortlist)
                for nk, sig, shortlist, call_args in to_run
            }
            for fut in as_completed(futs):
                nk, sig, shortlist = futs[fut]
                results[nk] = (sig, shortlist, fut.result())
        return results


def run_post_stream_sys3_polish(
    state: Any,
    global_pnorms: Set[str],
    api_key: str,
    embed_fn: Optional[Callable[..., List[List[float]]]] = None,
    sys3_fn: Optional[Callable[..., str]] = None,
    concurrency: int = 15,
) -> List[Tuple[str, str, str]]:
    """Run one parallel System-3 labeling pass over new/enriched entities after Stream A."""
    known = state.known_people
    candidates = [nk for nk, kp in sorted(known.items()) if kp.get("_sys3_polish_needed")]
    if not candidates:
        return []
    t0 = time.perf_counter()
    label_fn = sys3_fn or generate_canonical_label_system3
    sim_cache = getattr(state, "thread_sim_cache", None)
    prenorm = bool(getattr(state, "prenormalized", False))
    tasks: List[Tuple[str, List[str], str, List[str], str, List[str], List[str]]] = []
    for nk in candidates:
        kp = known[nk]
        obs_labels = merge_unique_str_list([kp["name"]], kp.get("aliases") or [])
        last_tid = (kp.get("seen_threads") or [""])[-1]
        other_labels = select_top_similar_labels(
            last_tid, kp["name"], kp.get("role", ""), kp.get("attributes") or [],
            known, state.thread_vecs, cur_person_vec=kp.get("profile_vec"),
            extra_stopwords=global_pnorms, exclude_key=nk, limit=10,
            thread_sim_cache=sim_cache, prenormalized=prenorm,
        )
        t_labels = list(kp.get("_thread_people_labels") or [])
        tasks.append((
            nk, obs_labels, kp.get("role", ""), list(kp.get("attributes") or []),
            state.thread_summaries.get(last_tid, ""), other_labels, t_labels,
        ))

    def _polish_one(t: Tuple[str, List[str], str, List[str], str, List[str], List[str]]) -> Tuple[str, str]:
        nk, obs, role, attrs, summ, others, t_labels = t
        lbl = clean_sender_possessive(label_fn(
            obs, role, attrs, summ, api_key, state.sys3_model,
            forbidden_participants=sorted(global_pnorms), existing_labels=others, thread_people_labels=t_labels,
        ))
        return nk, lbl

    proposals: Dict[str, str] = {}
    workers = min(max(1, int(concurrency)), len(tasks))
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for nk, lbl in pool.map(_polish_one, tasks):
                proposals[nk] = lbl
    else:
        for t in tasks:
            nk, lbl = _polish_one(t)
            proposals[nk] = lbl

    renames: List[Tuple[str, str, str]] = []
    dirty_vecs: Set[str] = set()
    for nk in candidates:
        kp = known.get(nk)
        if not kp:
            continue
        kp.pop("_sys3_polish_needed", None)
        kp.pop("_thread_people_labels", None)
        lbl = proposals.get(nk, "")
        if not lbl or is_chat_participant(lbl, kp.get("role", ""), global_pnorms):
            continue
        new_key = normalize_label(lbl)
        if new_key and new_key != nk and new_key in known:
            attrs_l = kp.get("attributes") or []
            hint = attrs_l[0][:24].strip() if attrs_l else (kp.get("role") or "").strip()
            if hint:
                lbl = f"{lbl} ({hint})"
                new_key = normalize_label(lbl)
        if new_key and lbl != kp["name"] and (new_key == nk or new_key not in known):
            kp["aliases"] = merge_unique_str_list(kp.get("aliases") or [], [kp["name"]])
            kp["name"] = lbl
            if new_key != nk:
                del known[nk]
                known[new_key] = kp
            renames.append((nk, new_key, lbl))
            dirty_vecs.add(new_key)

    if dirty_vecs:
        flush_dirty_profile_vectors(state, dirty_vecs, api_key, embed_fn=embed_fn)
    log_progress(
        f"[Watchdog A] Post-stream System-3 polish: {len(candidates)} checked, "
        f"{len(renames)} refined in {time.perf_counter() - t0:.2f}s (c={workers})"
    )
    return renames


def run_post_stream_recheck_parallel(
    state: Any,
    global_pnorms: Set[str],
    api_key: str,
    triage_model: str,
    decider_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    record_links_fn: Optional[Callable[..., None]] = None,
    concurrency: int = 12,
) -> int:
    """Run one parallel multi-noul re-check pass on complete enriched profiles for possible_same_as links."""
    known = state.known_people
    targets = [nk for nk, kp in sorted(known.items()) if kp.get("_recheck_needed")]
    if not targets:
        return 0
    t0 = time.perf_counter()

    work: List[Tuple[str, str, Tuple[Any, ...]]] = []
    for nk in targets:
        kp = known[nk]
        kp.pop("_recheck_needed", None)
        recheck_item = kp.pop("_last_item", None)
        if not isinstance(recheck_item, dict):
            seen = kp.get("seen_threads") or []
            last_tid = seen[-1] if seen else ""
            recheck_item = {
                "thread_id": last_tid,
                "start_date": (state.thread_meta.get(last_tid, (0, ""))[1] if last_tid else ""),
                "context": " | ".join(kp.get("quotes") or []),
            }
        tid = str(recheck_item.get("thread_id") or "")
        existing_links = {normalize_label(x.get("name", "")) for x in (kp.get("possible_same_as") or [])}
        re_sl = [
            c for c in find_merge_shortlist(
                tid, kp["name"], kp.get("role", ""), kp.get("attributes") or [], known, state.thread_vecs,
                cur_person_vec=kp.get("profile_vec"), extra_stopwords=global_pnorms,
                thread_meta=state.thread_meta, limit=5,
                thread_sim_cache=getattr(state, "thread_sim_cache", None),
                prenormalized=bool(getattr(state, "prenormalized", False)),
            )
            if c[0] != nk and normalize_label(c[1]["name"]) not in existing_links
        ]
        if not re_sl:
            continue
        _, copied_sl = snapshot_shortlist_immutable(re_sl)
        quote = (kp.get("quotes") or [""])[-1]
        all_attrs = list(kp.get("attributes") or [])
        k_attrs = all_attrs if len(all_attrs) <= 12 else (all_attrs[:6] + all_attrs[-6:])
        subject_dossier = build_bounded_candidate_dossier(
            "SUBJECT", kp, tid, state.thread_vecs, state.thread_summaries, thread_meta=state.thread_meta
        )
        work.append((
            nk,
            tid,
            (
                recheck_item, kp["name"], kp.get("role", ""), k_attrs, quote,
                copied_sl, state.thread_vecs, state.thread_summaries, api_key, triage_model,
                decider_fn, state.thread_meta, None, subject_dossier,
            ),
        ))

    if not work:
        return 0

    scored_map: Dict[str, Tuple[str, List[Tuple[str, float, float]]]] = {}
    workers = min(max(1, int(concurrency)), len(work))
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {
                pool.submit(evaluate_merge_candidates_multi_noul, *args): (nk, tid)
                for nk, tid, args in work
            }
            for fut in as_completed(futs):
                nk, tid = futs[fut]
                scored_map[nk] = (tid, fut.result())
    else:
        for nk, tid, args in work:
            scored_map[nk] = (tid, evaluate_merge_candidates_multi_noul(*args))

    merged_cnt = apply_recheck_results(state, scored_map, record_links_fn, MERGE_SAFEGUARD_ACCEPT)

    log_progress(
        f"[Watchdog A] Post-stream parallel re-check: {len(work)} entity(ies), merged={merged_cnt} in {time.perf_counter() - t0:.2f}s (c={workers})"
    )
    return len(work)


def hydrate_known_people_vectors(
    state: Any,
    api_key: str,
    embed_fn: Optional[Callable[..., List[List[float]]]] = None,
) -> int:
    """Batch-hydrate missing `profile_vec` embeddings for preloaded known_people after resume."""
    targets: List[Tuple[Dict[str, Any], str]] = []
    for kp in state.known_people.values():
        if kp.get("profile_vec"):
            continue
        attrs_list = [str(a).strip() for a in (kp.get("attributes") or []) if str(a).strip()]
        desc_txt = str(kp.get("desc") or "").strip()
        if desc_txt and desc_txt not in attrs_list:
            attrs_list = [desc_txt, *attrs_list]
        ptxt = format_person_embed_text(
            str(kp.get("name") or ""),
            str(kp.get("role") or ""),
            attrs_list,
            [str(a).strip() for a in (kp.get("aliases") or []) if str(a).strip()],
        )
        if ptxt:
            targets.append((kp, ptxt))
    if not targets:
        return 0
    vecs = embed_texts_cached(
        [ptxt for _, ptxt in targets],
        state.person_vec_cache,
        api_key,
        state.embed_model,
        embed_fn=embed_fn,
    )
    hydrated = 0
    for (kp, _), vec in zip(targets, vecs):
        if vec:
            kp["profile_vec"] = vec
            hydrated += 1
    return hydrated
