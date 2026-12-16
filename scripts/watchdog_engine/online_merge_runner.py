"""Online merge orchestration for Process A: profile embeddings, multi-noul verification, System 3 labels, and batch finalization."""

import json
import sqlite3
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from vector_engine import deserialize_vector, normalize_vector

from .online_merge import (
    MERGE_HIGH_PLAUSIBLE_FLOOR,
    MERGE_MIN_EVIDENCE_FLOOR,
    MERGE_SAFEGUARD_ACCEPT,
    MERGE_SAFEGUARD_GRAY,
    clean_sender_possessive,
    embed_texts_cached,
    evaluate_merge_candidates_multi_noul,
    extract_verbatim_quote,
    find_merge_shortlist,
    format_person_embed_text,
    generate_canonical_label_system3,
    load_system3_and_embed_models,
    order_thread_people_universally,
    select_top_similar_labels,
)
from .online_merge_fast import (
    SpeculativeMergePrefetcher,
    bump_person_version,
    flush_dirty_profile_vectors,
    hydrate_known_people_vectors,
    snapshot_shortlist_immutable,
)
from .people_store import finalize_online_merges, should_accept_merge  # noqa: F401
from .schema import log_progress, merge_unique_str_list, normalize_label
from .transitive_links import TRANSITIVE_MIN_PROB, propagate_transitive_links
from .verification import is_chat_participant, is_historical_or_fictional, split_flat_descriptors

SYS3_EARLY_ATTR_THRESHOLD = 2


class OnlineMergeState:
    """In-memory state for chronological online entity resolution and DB synchronization."""

    def __init__(
        self,
        thread_vecs: Dict[str, List[float]],
        thread_summaries: Dict[str, str],
        thread_meta: Dict[str, Tuple[int, str]],
        sys3_model: str,
        embed_model: str,
        known_people: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> None:
        self.thread_vecs = {k: normalize_vector(v) for k, v in thread_vecs.items()}
        self.thread_summaries = thread_summaries
        self.thread_meta = thread_meta
        self.sys3_model = sys3_model
        self.embed_model = embed_model
        self.person_vec_cache: Dict[str, List[float]] = {}
        self.thread_sim_cache: Dict[Tuple[str, str], float] = {}
        self.prenormalized: bool = True
        self.known_people: Dict[str, Dict[str, Any]] = known_people if known_people is not None else {}
        self._bg_embed_pool: Optional[ThreadPoolExecutor] = None
        self._bg_embed_futures: List[Future] = []

    def submit_bg_profile_embeds(
        self,
        dirty_keys: Set[str],
        api_key: str,
        embed_fn: Optional[Callable[..., List[List[float]]]] = None,
    ) -> None:
        """Refresh modified profile vectors asynchronously without stalling Stream A."""
        if not dirty_keys:
            return
        if self._bg_embed_pool is None:
            self._bg_embed_pool = ThreadPoolExecutor(max_workers=2)
        self._bg_embed_futures = [f for f in self._bg_embed_futures if not f.done()]
        self._bg_embed_futures.append(
            self._bg_embed_pool.submit(flush_dirty_profile_vectors, self, set(dirty_keys), api_key, embed_fn)
        )

    def drain_bg_profile_embeds(self) -> None:
        """Wait for any in-flight background profile embedding updates and close pool."""
        for fut in self._bg_embed_futures:
            try:
                fut.result()
            except Exception:
                pass
        self._bg_embed_futures.clear()
        if self._bg_embed_pool is not None:
            self._bg_embed_pool.shutdown(wait=False)
            self._bg_embed_pool = None


def load_online_merge_state(
    conn: sqlite3.Connection,
    chat_id: str,
    sys3_model: Optional[str] = None,
    embed_model: Optional[str] = None,
) -> OnlineMergeState:
    """Load thread vectors, summaries, and temporal metadata from chat.db."""
    s3, emb = (sys3_model, embed_model) if (sys3_model and embed_model) else load_system3_and_embed_models()
    cur = conn.cursor()
    thread_meta: Dict[str, Tuple[int, str]] = {}
    for tid, sts, sdate in cur.execute(
        "SELECT thread_id, start_timestamp, start_date FROM threads WHERE chat_id = ?;", (chat_id,)
    ).fetchall():
        thread_meta[tid] = (int(sts or 0), str(sdate or "")[:10])

    thread_summaries: Dict[str, str] = {}
    if cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_triage';").fetchone()[0] > 0:
        for tid, summ in cur.execute(
            "SELECT thread_id, summary_short FROM thread_triage WHERE chat_id = ? AND summary_short IS NOT NULL;",
            (chat_id,),
        ).fetchall():
            thread_summaries[tid] = str(summ or "")

    thread_vecs: Dict[str, List[float]] = {}
    if cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_embeddings';").fetchone()[0] > 0:
        for tid, blob in cur.execute(
            "SELECT thread_id, embedding FROM thread_embeddings WHERE chat_id = ? AND embedding IS NOT NULL;",
            (chat_id,),
        ).fetchall():
            if blob:
                thread_vecs[tid] = deserialize_vector(blob)

    return OnlineMergeState(thread_vecs, thread_summaries, thread_meta, s3, emb)


def _passes_link_floor(s_prob: float, p_prob: float) -> bool:
    return (
        s_prob >= MERGE_SAFEGUARD_GRAY
        or (p_prob >= 0.70 and s_prob >= MERGE_MIN_EVIDENCE_FLOOR)
        or (p_prob >= 0.90 and s_prob >= MERGE_HIGH_PLAUSIBLE_FLOOR)
    )


def _record_suspected_links(
    kp_a: Dict[str, Any],
    cand_scores: List[Tuple[str, float, float]],
    known_people: Dict[str, Dict[str, Any]],
    tid: str,
    exclude_key: str = "",
) -> None:
    existing_links = {normalize_label(x.get("name", "")) for x in (kp_a.get("possible_same_as") or [])}
    a_threads = set(kp_a.get("seen_threads") or [])
    for rk, s_prob, p_prob in cand_scores:
        if rk == exclude_key or rk not in known_people or not _passes_link_floor(s_prob, p_prob):
            continue
        target_kp = known_people[rk]
        if a_threads and (a_threads & set(target_kp.get("seen_threads") or [])):
            continue
        target_name = target_kp["name"]
        if normalize_label(target_name) in existing_links:
            continue
        existing_links.add(normalize_label(target_name))
        link_prob = round(max(s_prob, p_prob), 4)
        kp_a.setdefault("possible_same_as", []).append({
            "name": target_name, "safeguard_prob": link_prob, "choice_prob": round(p_prob, 4), "thread_id": tid,
        })
        target_kp.setdefault("possible_same_as", []).append({
            "name": kp_a["name"], "safeguard_prob": link_prob, "choice_prob": round(p_prob, 4), "thread_id": tid,
        })


def resolve_thread_people_online(
    state: OnlineMergeState,
    item: Dict[str, Any],
    parsed_new: List[Dict[str, Any]],
    api_key: str,
    triage_model: str,
    decider_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    embed_fn: Optional[Callable[..., List[List[float]]]] = None,
    sys3_fn: Optional[Callable[..., str]] = None,
    prefetcher: Optional[SpeculativeMergePrefetcher] = None,
    defer_sys3: bool = False,
    async_embeds: bool = False,
) -> List[Dict[str, Any]]:
    """Run universal ordering, intra-thread/speculative multi-noul merge, System 3 labeling, and batched end-of-thread embeds."""
    tid = item["thread_id"]
    pnorms = item["participant_norms"]
    ordered = order_thread_people_universally(parsed_new, pnorms)
    if not ordered:
        return []

    embed_inputs = [
        format_person_embed_text(
            clean_sender_possessive(str(p.get("name") or "")),
            str(p.get("role") or ""),
            [str(a).strip() for a in (p.get("attributes") or []) if str(a).strip()],
        )
        for p in ordered
    ]
    embed_texts_cached(embed_inputs, state.person_vec_cache, api_key, state.embed_model, embed_fn=embed_fn)

    # Evaluate all mentions in THIS thread concurrently (or claim validated speculative prefetch hits)
    batch_scores = prefetcher.evaluate_thread_batch(item, ordered) if prefetcher is not None else {}

    label_fn = sys3_fn or generate_canonical_label_system3
    thread_resolved_labels: List[str] = []
    resolved_records: List[Dict[str, Any]] = []
    dirty_vec_keys: Set[str] = set()
    claimed_keys_in_thread: Set[str] = set()
    created_in_thread_keys: List[str] = []

    for p in ordered:
        pname = clean_sender_possessive(str(p.get("name") or "").strip())
        prole = str(p.get("role") or "").strip()
        if not pname or is_chat_participant(pname, prole, pnorms):
            continue
        nk = normalize_label(pname)
        if not nk:
            continue
        pattrs = [str(a).strip() for a in (p.get("attributes") or []) if str(a).strip()]
        quote = extract_verbatim_quote(item.get("context", ""), p.get("msg_id"))
        orig_ptxt = format_person_embed_text(pname, prole, pattrs)
        cur_pvec = state.person_vec_cache.get(orig_ptxt, [])
        known = state.known_people

        if nk in known and tid in (known[nk].get("seen_threads") or []):
            kp_m = known[nk]
            kp_m["attributes"] = merge_unique_str_list(kp_m.get("attributes") or [], pattrs)
            if quote and len(kp_m.setdefault("quotes", [])) < 3 and quote not in kp_m["quotes"]:
                kp_m["quotes"].append(quote)
            if pattrs:
                dirty_vec_keys.add(nk)
                bump_person_version(kp_m)
            thread_resolved_labels.append(kp_m["name"])
            resolved_records.append({
                **p,
                "name": kp_m["name"],
                "norm_key": nk,
                "aliases": kp_m.get("aliases", []),
                "_is_new": False,
                "_enriched": bool(pattrs),
            })
            continue

        cached_batch = batch_scores.get(nk)
        if cached_batch is not None and not claimed_keys_in_thread:
            shortlist = cached_batch[1]
        else:
            shortlist = find_merge_shortlist(
                tid, pname, prole, pattrs, known, state.thread_vecs,
                cur_person_vec=cur_pvec, extra_stopwords=pnorms, thread_meta=state.thread_meta, limit=5,
                thread_sim_cache=state.thread_sim_cache, prenormalized=state.prenormalized,
            )
            if nk in known and tid not in (known[nk].get("seen_threads") or []) and all(c[0] != nk for c in shortlist):
                shortlist = [(nk, known[nk], 99.0)] + shortlist[:4]

        merged_key = ""
        cand_scores: List[Tuple[str, float, float]] = []
        if shortlist:
            cur_sig, _ = snapshot_shortlist_immutable(shortlist)
            if cached_batch is not None and cached_batch[0] == cur_sig and not (
                claimed_keys_in_thread and any(c[0] in claimed_keys_in_thread for c in shortlist)
            ):
                cand_scores = cached_batch[2]
            else:
                cand_scores = evaluate_merge_candidates_multi_noul(
                    item, pname, prole, pattrs, quote, shortlist, state.thread_vecs, state.thread_summaries,
                    api_key, triage_model, decider_fn=decider_fn, thread_meta=state.thread_meta, msg_id=p.get("msg_id"),
                )
            top_key, top_s, top_p = cand_scores[0] if cand_scores else ("", 0.0, 0.0)
            if (
                top_key
                and top_key in known
                and should_accept_merge(
                    pname, known[top_key], top_s, top_p, tid,
                    accept_threshold=MERGE_SAFEGUARD_ACCEPT, extra_stopwords=pnorms,
                    prole=prole, pattrs=pattrs,
                )
            ):
                kp_m = known[top_key]
                prev_attr_cnt = len(kp_m.get("attributes") or [])
                prev_q_cnt = len(kp_m.get("quotes") or [])
                kp_m["attributes"] = merge_unique_str_list(kp_m.get("attributes") or [], pattrs)
                kp_m["seen_threads"] = merge_unique_str_list(kp_m.get("seen_threads") or [], [tid])
                if not kp_m.get("role") and prole:
                    kp_m["role"] = prole
                if quote and len(kp_m.setdefault("quotes", [])) < 3 and quote not in kp_m["quotes"]:
                    kp_m["quotes"].append(quote)
                norm_pname = normalize_label(pname)
                existing_alias_norms = {
                    normalize_label(kp_m["name"]),
                    *(normalize_label(a) for a in (kp_m.get("aliases") or [])),
                }
                has_new_alias = bool(norm_pname and norm_pname not in existing_alias_norms)
                has_new_attrs = len(kp_m["attributes"]) > prev_attr_cnt

                final_key = top_key
                if defer_sys3:
                    if has_new_alias or has_new_attrs:
                        kp_m["_sys3_polish_needed"] = True
                        kp_m["_thread_people_labels"] = list(thread_resolved_labels)
                    if norm_pname != normalize_label(kp_m["name"]):
                        kp_m["aliases"] = merge_unique_str_list(kp_m.get("aliases") or [], [pname])
                elif has_new_alias or (has_new_attrs and prev_attr_cnt <= SYS3_EARLY_ATTR_THRESHOLD):
                    obs_labels = merge_unique_str_list([kp_m["name"]], (kp_m.get("aliases") or []) + [pname])
                    other_labels = select_top_similar_labels(
                        tid, kp_m["name"], kp_m.get("role", ""), kp_m["attributes"],
                        known, state.thread_vecs, cur_person_vec=cur_pvec, extra_stopwords=pnorms, exclude_key=top_key, limit=10,
                        thread_sim_cache=state.thread_sim_cache, prenormalized=state.prenormalized,
                    )
                    sys3_lbl = clean_sender_possessive(label_fn(
                        obs_labels, kp_m.get("role", ""), kp_m["attributes"], state.thread_summaries.get(tid, ""),
                        api_key, state.sys3_model, forbidden_participants=sorted(pnorms),
                        existing_labels=other_labels, thread_people_labels=thread_resolved_labels,
                    ))
                    if is_chat_participant(sys3_lbl, kp_m.get("role", ""), pnorms):
                        sys3_lbl = kp_m["name"]
                    sys3_key = normalize_label(sys3_lbl)
                    if sys3_key and sys3_lbl != kp_m["name"] and (sys3_key == top_key or sys3_key not in known):
                        kp_m["aliases"] = merge_unique_str_list(kp_m.get("aliases") or [], [kp_m["name"]])
                        kp_m["name"] = sys3_lbl
                        if sys3_key != top_key:
                            del known[top_key]
                            known[sys3_key] = kp_m
                            final_key = sys3_key
                    elif norm_pname != normalize_label(kp_m["name"]):
                        kp_m["aliases"] = merge_unique_str_list(kp_m.get("aliases") or [], [pname])
                else:
                    if has_new_attrs:
                        kp_m["_sys3_polish_needed"] = True
                    if norm_pname != normalize_label(kp_m["name"]):
                        kp_m["aliases"] = merge_unique_str_list(kp_m.get("aliases") or [], [pname])

                dirty_vec_keys.add(final_key)
                bump_person_version(kp_m)
                claimed_keys_in_thread.add(top_key)
                claimed_keys_in_thread.add(final_key)
                if final_key not in created_in_thread_keys:
                    created_in_thread_keys.append(final_key)
                merged_key = final_key
                thread_resolved_labels.append(kp_m["name"])
                resolved_records.append({
                    **p,
                    "name": kp_m["name"],
                    "norm_key": final_key,
                    "aliases": kp_m.get("aliases", []),
                    "old_norm_key": top_key,
                    "_is_new": False,
                    "_enriched": bool(has_new_alias or has_new_attrs),
                })

                # Defer re-check to one parallel post-Stream-A pass on complete enriched profiles
                if len(kp_m["attributes"]) > prev_attr_cnt or len(kp_m.get("quotes") or []) > prev_q_cnt:
                    kp_m["_recheck_needed"] = True
                    kp_m["_last_item"] = {
                        "thread_id": tid,
                        "start_date": item.get("start_date", ""),
                        "context": str(item.get("context") or "")[:3000],
                    }

        if not merged_key and created_in_thread_keys:
            intra_sl = [(ck, known[ck], 5.0) for ck in created_in_thread_keys if ck in known and ck != nk][:5]
            if intra_sl:
                intra_scores = evaluate_merge_candidates_multi_noul(
                    item, pname, prole, pattrs, quote, intra_sl, state.thread_vecs, state.thread_summaries,
                    api_key, triage_model, decider_fn=decider_fn, thread_meta=state.thread_meta, msg_id=p.get("msg_id"),
                )
                ik, is_prob, _ = intra_scores[0] if intra_scores else ("", 0.0, 0.0)
                if ik and is_prob >= MERGE_SAFEGUARD_ACCEPT and ik in known:
                    kp_m = known[ik]
                    kp_m["attributes"] = merge_unique_str_list(kp_m.get("attributes") or [], pattrs)
                    if quote and len(kp_m.setdefault("quotes", [])) < 3 and quote not in kp_m["quotes"]:
                        kp_m["quotes"].append(quote)
                    if normalize_label(pname) != normalize_label(kp_m["name"]):
                        kp_m["aliases"] = merge_unique_str_list(kp_m.get("aliases") or [], [pname])
                    kp_m["_sys3_polish_needed"] = True
                    bump_person_version(kp_m)
                    dirty_vec_keys.add(ik)
                    merged_key = ik
                    resolved_records.append({
                        **p, "name": kp_m["name"], "norm_key": ik, "aliases": kp_m.get("aliases", []),
                        "_is_new": False, "_enriched": bool(pattrs),
                    })

        if not merged_key:
            if defer_sys3:
                canon_name = pname
            else:
                existing_names = select_top_similar_labels(
                    tid, pname, prole, pattrs, known, state.thread_vecs,
                    cur_person_vec=cur_pvec, extra_stopwords=pnorms, exclude_key="", limit=10,
                    thread_sim_cache=state.thread_sim_cache, prenormalized=state.prenormalized,
                )
                if nk in known and known[nk]["name"] not in existing_names:
                    existing_names = [known[nk]["name"]] + existing_names[:9]
                canon_name = clean_sender_possessive(label_fn(
                    [pname], prole, pattrs, state.thread_summaries.get(tid, ""),
                    api_key, state.sys3_model, forbidden_participants=sorted(pnorms),
                    existing_labels=existing_names, thread_people_labels=thread_resolved_labels,
                ))
                if is_chat_participant(canon_name, prole, pnorms):
                    canon_name = pname
                if is_chat_participant(canon_name, prole, pnorms):
                    continue
            canon_key = normalize_label(canon_name) or nk
            if canon_key in known:
                hint = pattrs[0][:24].strip() if pattrs else prole.strip()
                if hint:
                    canon_name = f"{pname} ({hint})"
                    canon_key = normalize_label(canon_name)
            if canon_key in known:
                canon_name = f"{pname} ({tid.split('_')[-1]})"
                canon_key = normalize_label(canon_name)

            init_aliases = [pname] if normalize_label(pname) != canon_key else []
            ptxt_new = format_person_embed_text(canon_name, prole, pattrs, init_aliases)
            pvec_init = state.person_vec_cache.get(ptxt_new) or cur_pvec
            if ptxt_new != orig_ptxt and ptxt_new not in state.person_vec_cache:
                dirty_vec_keys.add(canon_key)
            new_kp: Dict[str, Any] = {
                "name": canon_name, "role": prole, "aliases": init_aliases, "quotes": [quote] if quote else [],
                "possible_same_as": [], "first_thread_id": tid, "attributes": list(pattrs),
                "seen_threads": [tid], "profile_vec": pvec_init, "_ver": 1,
            }
            if defer_sys3:
                new_kp["_sys3_polish_needed"] = True
                new_kp["_thread_people_labels"] = list(thread_resolved_labels)
            if cand_scores:
                _record_suspected_links(new_kp, cand_scores, known, tid, exclude_key=canon_key)
            known[canon_key] = new_kp
            claimed_keys_in_thread.add(canon_key)
            created_in_thread_keys.append(canon_key)
            thread_resolved_labels.append(canon_name)
            resolved_records.append({
                **p,
                "name": canon_name,
                "norm_key": canon_key,
                "aliases": init_aliases,
                "_is_new": True,
                "_enriched": False,
            })

    # Refresh modified profile vectors (non-blocking when async_embeds=True)
    if dirty_vec_keys:
        if async_embeds:
            state.submit_bg_profile_embeds(dirty_vec_keys, api_key, embed_fn=embed_fn)
        else:
            flush_dirty_profile_vectors(state, dirty_vec_keys, api_key, embed_fn=embed_fn)

    return resolved_records


def preembed_phase2a_extractions(
    state: OnlineMergeState,
    raw_extractions: Dict[str, Any],
    participant_norms: Set[str],
    api_key: str,
    embed_fn: Optional[Callable[..., List[List[float]]]] = None,
    batch_size: int = 128,
) -> int:
    """Batch-embed all Phase 2A extracted or verified mentions upfront to avoid per-thread embedding roundtrips."""
    texts: List[str] = []
    for res in raw_extractions.values():
        if isinstance(res, list):
            items = res
        elif isinstance(res, dict):
            items = res.get("mentioned_people") if isinstance(res.get("mentioned_people"), list) else (res.get("new_people") or [])
        else:
            continue
        for p in items:
            if not isinstance(p, dict):
                continue
            pname = clean_sender_possessive(str(p.get("name") or "").strip())
            prole = str(p.get("role") or "").strip()
            if not pname or is_chat_participant(pname, prole, participant_norms) or is_historical_or_fictional(pname, prole):
                continue
            raw_desc = p.get("descriptors") if "descriptors" in p else p.get("attributes")
            pattrs = split_flat_descriptors(raw_desc)
            ptxt = format_person_embed_text(pname, prole, pattrs)
            if ptxt and ptxt not in state.person_vec_cache:
                texts.append(ptxt)
    unique_texts = list(dict.fromkeys(texts))
    if not unique_texts:
        return 0
    step = max(1, int(batch_size))
    for idx in range(0, len(unique_texts), step):
        embed_texts_cached(
            unique_texts[idx : idx + step],
            state.person_vec_cache,
            api_key,
            state.embed_model,
            embed_fn=embed_fn,
        )
    return len(unique_texts)
