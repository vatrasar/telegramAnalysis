"""Online merge orchestration for Process A: profile embeddings, multi-noul verification, System 3 labels, and re-check."""

import json
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from vector_engine import deserialize_vector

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
from .schema import log_progress, merge_unique_str_list, normalize_label
from .transitive_links import TRANSITIVE_MIN_PROB, propagate_transitive_links
from .verification import is_chat_participant, is_historical_or_fictional, split_flat_descriptors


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
        self.thread_vecs = thread_vecs
        self.thread_summaries = thread_summaries
        self.thread_meta = thread_meta
        self.sys3_model = sys3_model
        self.embed_model = embed_model
        self.person_vec_cache: Dict[str, List[float]] = {}
        self.known_people: Dict[str, Dict[str, Any]] = known_people if known_people is not None else {}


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
        or (p_prob >= MERGE_SAFEGUARD_GRAY and s_prob >= MERGE_MIN_EVIDENCE_FLOOR)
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
    for rk, s_prob, p_prob in cand_scores:
        if rk == exclude_key or rk not in known_people or not _passes_link_floor(s_prob, p_prob):
            continue
        target_kp = known_people[rk]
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
) -> List[Dict[str, Any]]:
    """Run universal ordering, profile embeddings, multi-noul merge check, re-check, and System 3 labeling."""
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

    label_fn = sys3_fn or generate_canonical_label_system3
    thread_resolved_labels: List[str] = []
    resolved_records: List[Dict[str, Any]] = []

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
        cur_pvec = state.person_vec_cache.get(format_person_embed_text(pname, prole, pattrs), [])
        known = state.known_people

        if nk in known and tid in (known[nk].get("seen_threads") or []):
            kp_m = known[nk]
            kp_m["attributes"] = merge_unique_str_list(kp_m.get("attributes") or [], pattrs)
            if quote and len(kp_m.setdefault("quotes", [])) < 3 and quote not in kp_m["quotes"]:
                kp_m["quotes"].append(quote)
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

        shortlist = find_merge_shortlist(
            tid, pname, prole, pattrs, known, state.thread_vecs,
            cur_person_vec=cur_pvec, extra_stopwords=pnorms, thread_meta=state.thread_meta, limit=5,
        )
        if nk in known and all(c[0] != nk for c in shortlist):
            shortlist = [(nk, known[nk], 99.0)] + shortlist[:4]

        merged_key = ""
        cand_scores: List[Tuple[str, float, float]] = []
        if shortlist:
            cand_scores = evaluate_merge_candidates_multi_noul(
                item, pname, prole, pattrs, quote, shortlist, state.thread_vecs, state.thread_summaries,
                api_key, triage_model, decider_fn=decider_fn, thread_meta=state.thread_meta,
            )
            top_key, top_s, _ = cand_scores[0] if cand_scores else ("", 0.0, 0.0)
            if top_key and top_s >= MERGE_SAFEGUARD_ACCEPT:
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
                if has_new_alias or has_new_attrs:
                    obs_labels = merge_unique_str_list([kp_m["name"]], (kp_m.get("aliases") or []) + [pname])
                    other_labels = select_top_similar_labels(
                        tid, kp_m["name"], kp_m.get("role", ""), kp_m["attributes"],
                        known, state.thread_vecs, cur_person_vec=cur_pvec, extra_stopwords=pnorms, exclude_key=top_key, limit=10,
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
                elif norm_pname != normalize_label(kp_m["name"]):
                    kp_m["aliases"] = merge_unique_str_list(kp_m.get("aliases") or [], [pname])

                ptxt_m = format_person_embed_text(kp_m["name"], kp_m.get("role", ""), kp_m["attributes"], kp_m.get("aliases", []))
                kp_m["profile_vec"] = embed_texts_cached([ptxt_m], state.person_vec_cache, api_key, state.embed_model, embed_fn=embed_fn)[0]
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

                if len(kp_m["attributes"]) > prev_attr_cnt or len(kp_m.get("quotes") or []) > prev_q_cnt:
                    existing_links = {normalize_label(x.get("name", "")) for x in (kp_m.get("possible_same_as") or [])}
                    re_sl = [
                        c for c in find_merge_shortlist(
                            tid, kp_m["name"], kp_m.get("role", ""), kp_m["attributes"], known, state.thread_vecs,
                            cur_person_vec=kp_m["profile_vec"], extra_stopwords=pnorms, thread_meta=state.thread_meta, limit=5,
                        )
                        if c[0] != final_key and normalize_label(c[1]["name"]) not in existing_links
                    ]
                    if re_sl:
                        re_scores = evaluate_merge_candidates_multi_noul(
                            item, kp_m["name"], kp_m.get("role", ""), kp_m["attributes"], quote, re_sl,
                            state.thread_vecs, state.thread_summaries, api_key, triage_model, decider_fn=decider_fn, thread_meta=state.thread_meta,
                        )
                        _record_suspected_links(kp_m, re_scores, known, tid, exclude_key=final_key)

        if not merged_key:
            existing_names = select_top_similar_labels(
                tid, pname, prole, pattrs, known, state.thread_vecs,
                cur_person_vec=cur_pvec, extra_stopwords=pnorms, exclude_key="", limit=10,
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
            pvec_new = embed_texts_cached([ptxt_new], state.person_vec_cache, api_key, state.embed_model, embed_fn=embed_fn)[0]
            new_kp: Dict[str, Any] = {
                "name": canon_name, "role": prole, "aliases": init_aliases, "quotes": [quote] if quote else [],
                "possible_same_as": [], "first_thread_id": tid, "attributes": list(pattrs),
                "seen_threads": [tid], "profile_vec": pvec_new,
            }
            if cand_scores:
                _record_suspected_links(new_kp, cand_scores, known, tid, exclude_key=canon_key)
            known[canon_key] = new_kp
            thread_resolved_labels.append(canon_name)
            resolved_records.append({
                **p,
                "name": canon_name,
                "norm_key": canon_key,
                "aliases": init_aliases,
                "_is_new": True,
                "_enriched": False,
            })

    return resolved_records


def preembed_phase2a_extractions(
    state: OnlineMergeState,
    raw_extractions: Dict[str, Dict[str, Any]],
    participant_norms: Set[str],
    api_key: str,
    embed_fn: Optional[Callable[..., List[List[float]]]] = None,
    batch_size: int = 128,
) -> int:
    """Batch-embed all Phase 2A extracted mentions upfront to avoid per-thread embedding roundtrips."""
    texts: List[str] = []
    for res in raw_extractions.values():
        if not isinstance(res, dict):
            continue
        items = res.get("mentioned_people") if isinstance(res.get("mentioned_people"), list) else (res.get("new_people") or [])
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


def hydrate_known_people_vectors(
    state: OnlineMergeState,
    api_key: str,
    embed_fn: Optional[Callable[..., List[List[float]]]] = None,
) -> int:
    """Batch-hydrate missing `profile_vec` embeddings for preloaded known_people after resume."""
    targets: List[Tuple[Dict[str, Any], str]] = []
    for kp in state.known_people.values():
        if kp.get("profile_vec"):
            continue
        ptxt = format_person_embed_text(
            str(kp.get("name") or ""),
            str(kp.get("role") or ""),
            [str(a).strip() for a in (kp.get("attributes") or []) if str(a).strip()],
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


def finalize_online_merges(
    conn: sqlite3.Connection,
    chat_id: str,
    state: OnlineMergeState,
    now_iso: str,
) -> int:
    """Propagate transitive possible_same_as links and persist aliases/links/quotes to watchdog_extracted_people."""
    added = propagate_transitive_links(
        state.known_people, min_path_prob=MERGE_SAFEGUARD_GRAY, min_transitive_prob=TRANSITIVE_MIN_PROB
    )
    for nk, kp in state.known_people.items():
        conn.execute(
            "UPDATE watchdog_extracted_people "
            "SET name_or_alias = ?, aliases_json = ?, possible_same_as_json = ?, quotes_json = ?, updated_at = ? "
            "WHERE chat_id = ? AND norm_key = ?;",
            (
                kp["name"],
                json.dumps(kp.get("aliases") or [], ensure_ascii=False),
                json.dumps(kp.get("possible_same_as") or [], ensure_ascii=False),
                json.dumps((kp.get("quotes") or [])[:3], ensure_ascii=False),
                now_iso,
                chat_id,
                nk,
            ),
        )
    if added:
        log_progress(f"[Watchdog A] Propagated +{added} transitive possible_same_as link(s).")
    return added
