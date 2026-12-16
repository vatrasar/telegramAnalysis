"""Stage 5 Post-Stage-4 deterministic salience scorecard and DB-First + residual deep profile planner."""

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fact_reduce import pre_reduce_facts
from query_engine.entities import ensure_entities_tables
from query_engine.profiler_batching import build_balanced_shards

from .schema import connect_wal, ensure_watchdog_v2_tables
from .thread_annotations import get_entity_confusable_labels

_PARTICIPANT_ROLES = {"chat subject", "primary interlocutor", "primary interlocutor dyad"}
MAX_SALIENCE_CANDIDATES = 30
MAX_QUALIFIED_ENTITIES = 20
MAX_DEEP_PROFILER_BATCHES = 5


def _fetch_entity_facts(
    conn: sqlite3.Connection,
    chat_id: str,
    subject: Optional[str] = None,
) -> List[Dict[str, Any]]:
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='discovered_facts';")
    if cur.fetchone()[0] == 0:
        return []
    cur.execute("PRAGMA table_info(discovered_facts);")
    fcols = {c[1] for c in cur.fetchall()}
    has_subj = "subject" in fcols

    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='fact_embeddings';")
    has_emb = cur.fetchone()[0] > 0

    subj_clause = ""
    params: List[Any] = [chat_id]
    if subject and has_subj:
        subj_clause = " AND (df.subject IS NULL OR df.subject = '' OR LOWER(df.subject) = LOWER(?))"
        params.append(subject.strip())

    if has_emb:
        sql = (
            "SELECT df.fact_id, df.thread_id, df.category, df.fact_summary, df.verbatim_quote, "
            "df.anchor_msg_id, df.sphere_id, df.target_agent, df.created_at, fe.embedding "
            "FROM discovered_facts df "
            "LEFT JOIN fact_embeddings fe ON df.fact_id = fe.fact_id "
            f"WHERE df.chat_id = ?{subj_clause} ORDER BY df.fact_id ASC;"
        )
    else:
        sql = (
            "SELECT df.fact_id, df.thread_id, df.category, df.fact_summary, df.verbatim_quote, "
            "df.anchor_msg_id, df.sphere_id, df.target_agent, df.created_at, NULL "
            "FROM discovered_facts df "
            f"WHERE df.chat_id = ?{subj_clause} ORDER BY df.fact_id ASC;"
        )
    cur.execute(sql, params)
    facts: List[Dict[str, Any]] = []
    for r in cur.fetchall():
        facts.append({
            "fact_id": r[0],
            "thread_id": r[1] or "",
            "category": r[2] or "",
            "fact_summary": r[3] or "",
            "verbatim_quote": r[4] or "",
            "anchor_msg_id": r[5],
            "sphere_id": r[6] or "",
            "target_agent": r[7] or "",
            "created_at": r[8] or "",
            "embedding": r[9],
        })
    return facts


def build_entity_salience_report(
    db_path: str,
    chat_id: str,
    subject: Optional[str] = None,
    top_n: Optional[int] = MAX_SALIENCE_CANDIDATES,
) -> Dict[str, Any]:
    """Build deterministic SQLite salience scorecard for top third-party entities after Stage 4."""
    conn = connect_wal(db_path)
    ensure_entities_tables(conn)
    ensure_watchdog_v2_tables(conn)
    cur = conn.cursor()

    cur.execute("PRAGMA table_info(chat_entities);")
    ce_cols = {c[1] for c in cur.fetchall()}
    circle_sel = "COALESCE(social_circle, 'unknown')" if "social_circle" in ce_cols else "'unknown'"
    labels_sel = "COALESCE(source_labels, '')" if "source_labels" in ce_cols else "''"
    cur.execute(
        f"SELECT entity_id, name_or_alias, verified_role, is_romantic, is_ex_partner, {circle_sel}, notes, {labels_sel} "
        "FROM chat_entities WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected' "
        "ORDER BY name_or_alias COLLATE NOCASE ASC;",
        (chat_id,),
    )
    ent_rows = cur.fetchall()

    te_tids_by_eid: Dict[str, Set[str]] = {}
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_entities';")
    if cur.fetchone()[0] > 0:
        cur.execute("SELECT entity_id, thread_id FROM thread_entities WHERE chat_id = ?;", (chat_id,))
        for te_eid, te_tid in cur.fetchall():
            if te_eid and te_tid:
                te_tids_by_eid.setdefault(te_eid, set()).add(te_tid)

    cur.execute("SELECT thread_id, dialogue_text FROM threads WHERE chat_id = ?;", (chat_id,))
    thread_texts = cur.fetchall()

    hot_tids: Set[str] = set()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_triage';")
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT thread_id FROM thread_triage WHERE chat_id = ? AND ("
            "COALESCE(salience_score, 0) >= 3.0 OR COALESCE(is_relational_conflict, 0) = 1 "
            "OR COALESCE(is_atypical, 0) = 1 OR COALESCE(is_medical_or_grief_crisis, 0) = 1 "
            "OR (emotional_peak IS NOT NULL AND emotional_peak != 'none'));",
            (chat_id,),
        )
        hot_tids = {r[0] for r in cur.fetchall()}

    full_audited_tids: Set[str] = set()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='inspected_threads';")
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT thread_id FROM inspected_threads WHERE chat_id = ? AND LOWER(COALESCE(coverage, 'full')) = 'full';",
            (chat_id,),
        )
        full_audited_tids = {r[0] for r in cur.fetchall()}

    resolved_tids_by_eid: Dict[str, Set[str]] = {}
    resolved_idents_by_tid_eid: Dict[str, List[str]] = {}
    cur.execute(
        "SELECT thread_id, identifier, resolved_entity_id FROM thread_identifier_resolutions "
        "WHERE chat_id = ? AND status = 'resolved' AND resolved_entity_id IS NOT NULL;",
        (chat_id,),
    )
    for tid, ident, eid in cur.fetchall():
        resolved_tids_by_eid.setdefault(eid, set()).add(tid)
        resolved_idents_by_tid_eid.setdefault(f"{tid}::{eid}", []).append(ident)

    all_facts = _fetch_entity_facts(conn, chat_id, subject=subject)
    confusable_map = get_entity_confusable_labels(conn, chat_id)
    conn.close()

    eligible: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []

    for eid, name, role, is_rom, is_ex, circle, notes, src_labels in ent_rows:
        rlow = (role or "").strip().lower()
        clow = (circle or "unknown").strip().lower()
        if rlow in _PARTICIPANT_ROLES or clow == "participant":
            continue
        if clow == "interlocutor":
            excluded.append({"entity_id": eid, "name": name, "role": role or "", "circle": clow})
            continue

        alias_terms = [name.strip()] if len(name.strip()) >= 2 else []
        for lbl in (src_labels or "").split(","):
            s = lbl.strip()
            if len(s) >= 3 and s.lower() not in {t.lower() for t in alias_terms}:
                alias_terms.append(s)
        alias_pats = [re.compile(rf"\b{re.escape(t)}\b", re.IGNORECASE) for t in alias_terms]
        name_pat = alias_pats[0] if alias_pats else None
        eid_low = eid.lower()
        linked_tids = resolved_tids_by_eid.get(eid, set()) | te_tids_by_eid.get(eid, set())

        matched_fact_ids: List[int] = []
        fact_tids: Set[str] = set()
        for f in all_facts:
            blob = f"{f['category']} {f['fact_summary']} {f['verbatim_quote']}".lower()
            hit = (
                (eid_low in blob)
                or any(p.search(blob) for p in alias_pats)
                or (bool(f["thread_id"]) and f["thread_id"] in linked_tids)
            )
            if not hit and f["thread_id"]:
                for ident in resolved_idents_by_tid_eid.get(f"{f['thread_id']}::{eid}", []):
                    if ident.lower() in blob:
                        hit = True
                        break
            if hit:
                matched_fact_ids.append(int(f["fact_id"]))
                if f["thread_id"]:
                    fact_tids.add(f["thread_id"])

        mention_tids: Set[str] = set()
        if name_pat:
            for tid, dtext in thread_texts:
                if dtext and name_pat.search(dtext):
                    mention_tids.add(tid)

        total_tids = sorted(mention_tids | linked_tids | fact_tids)
        audited = [t for t in total_tids if t in full_audited_tids]
        unaudited = [t for t in total_tids if t not in full_audited_tids]
        hot = [t for t in total_tids if t in hot_tids]

        salience_score = round(
            (len(hot) * 5.0)
            + (len(matched_fact_ids) * 2.5)
            + (len(total_tids) * 1.5)
            + (6.0 if (is_rom or is_ex) else 0.0)
            + (1.5 if clow in ("subject", "mutual") else 0.0),
            2,
        )

        eligible.append({
            "entity_id": eid,
            "name": name,
            "role": role or "unspecified",
            "circle": clow,
            "is_romantic": bool(is_rom),
            "is_ex_partner": bool(is_ex),
            "salience_score": salience_score,
            "facts_count": len(matched_fact_ids),
            "fact_ids": matched_fact_ids,
            "total_threads": len(total_tids),
            "hot_threads": len(hot),
            "audited_threads": len(audited),
            "unaudited_threads": unaudited,
            "unaudited_count": len(unaudited),
            "confusable_labels": confusable_map.get(eid, []),
            "already_has_notes": bool(notes and len(notes.strip()) > 40),
        })

    eligible.sort(
        key=lambda x: (-x["salience_score"], -x["hot_threads"], -x["facts_count"], -x["total_threads"], x["name"].lower())
    )
    total_eligible_count = len(eligible)
    if top_n is not None and top_n > 0:
        eligible = eligible[:top_n]
    return {
        "chat_id": chat_id,
        "subject": subject or "",
        "eligible_count": len(eligible),
        "total_eligible_count": total_eligible_count,
        "truncated_count": max(0, total_eligible_count - len(eligible)),
        "eligible_entities": eligible,
        "excluded_interlocutor_count": len(excluded),
        "excluded_interlocutor_entities": excluded,
    }


def _write_entity_fact_index(
    out_dir: Path,
    entity: Dict[str, Any],
    facts: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Run fact_reduce.pre_reduce_facts on an entity's facts and write compact 1-line index (+ TOC if >150)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    eid = entity["entity_id"]
    idx_path = out_dir / f"{eid}_index.txt"
    if not facts:
        idx_path.write_text(f"# {entity['name']} ({eid}) — 0 recorded facts in SQLite\n", encoding="utf-8")
        return {"fact_index_file": str(idx_path), "fact_toc_file": "", "group_count": 0}

    groups, notice = pre_reduce_facts(facts)
    fact_by_id = {int(f["fact_id"]): f for f in facts}
    lines: List[str] = [f"# {entity['name']} ({eid}) — {len(facts)} facts -> {len(groups)} reduced group(s)"]
    if notice:
        lines.append(f"# {notice}")

    toc_lines: List[str] = []
    limit = 150 if len(groups) > 150 else len(groups)
    for idx, g in enumerate(groups):
        med = fact_by_id.get(g["medoid_fact_id"], {})
        summary = " ".join(str(med.get("fact_summary") or "").split())[:160]
        sph = ",".join(g.get("spheres") or []) or "-"
        dspan = g.get("date_span") or "-"
        fids_str = ",".join(str(x) for x in g["all_fact_ids"][:10])
        if len(g["all_fact_ids"]) > 10:
            fids_str += f",+{len(g['all_fact_ids']) - 10}"
        line = f"{g['group_id']} (w={g['evidence_weight']}, {dspan}, [{sph}]) {summary} [ids: {fids_str}]"
        if idx < limit:
            lines.append(line)
        else:
            toc_lines.append(line)

    idx_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    toc_path_str = ""
    if toc_lines:
        toc_path = out_dir / f"{eid}_toc.txt"
        toc_path.write_text("\n".join(toc_lines) + "\n", encoding="utf-8")
        toc_path_str = str(toc_path)
    return {"fact_index_file": str(idx_path), "fact_toc_file": toc_path_str, "group_count": len(groups)}


def _merge_excess_batches(
    batches: List[Dict[str, Any]],
    max_batches: int,
    max_shard_size: int,
) -> List[Dict[str, Any]]:
    """Merge smallest batches until total batch count <= max_batches."""
    if max_batches <= 0 or len(batches) <= max_batches:
        return batches
    merged = [dict(b) for b in batches]
    while len(merged) > max_batches:
        # Prefer merging two db_first_only batches if available, else two smallest batches
        db_idxs = [i for i, b in enumerate(merged) if b["mode"] == "db_first_only"]
        if len(db_idxs) >= 2:
            pair = sorted(db_idxs, key=lambda i: len(merged[i]["entities"]))[:2]
        else:
            pair = sorted(
                range(len(merged)),
                key=lambda i: (len(merged[i]["entities"]), len(merged[i]["union_unaudited_thread_ids"])),
            )[:2]
        i1, i2 = sorted(pair)
        b2 = merged.pop(i2)
        b1 = merged[i1]
        b1["entities"] = list(b1["entities"]) + list(b2["entities"])
        seen_tids = set(b1["union_unaudited_thread_ids"])
        union_tids = list(b1["union_unaudited_thread_ids"])
        for tid in b2["union_unaudited_thread_ids"]:
            if tid not in seen_tids:
                seen_tids.add(tid)
                union_tids.append(tid)
        b1["union_unaudited_thread_ids"] = union_tids
        b1["mode"] = "db_first_plus_residual" if union_tids else "db_first_only"
        raw_shards = build_balanced_shards(union_tids, max_shard_size=max_shard_size) if len(union_tids) > max_shard_size else []
        b1["shards"] = [{"shard_id": idx + 1, "thread_ids": sh} for idx, sh in enumerate(raw_shards)]
    for idx, b in enumerate(merged, start=1):
        if len(b["entities"]) > 1:
            b["batch_name"] = f"cluster_{idx}"
            b["batch_key"] = f"s5_cluster_{idx}"
    return merged


def plan_deep_profile_batches_v2(
    db_path: str,
    chat_id: str,
    qualified_entities: List[str],
    subject: Optional[str] = None,
    output_dir: Optional[str] = None,
    max_shard_size: int = 25,
    max_entities: int = MAX_QUALIFIED_ENTITIES,
    max_batches: int = MAX_DEEP_PROFILER_BATCHES,
) -> Dict[str, Any]:
    """Build Stage 5 DB-First fact indices + Overlap-First batches over ONLY unaudited threads (capped at 20 entities, 5 batches)."""
    report = build_entity_salience_report(db_path, chat_id, subject=subject, top_n=None)
    wanted_low = {str(x).strip().lower() for x in qualified_entities if str(x).strip()}
    selected = [
        e for e in report["eligible_entities"]
        if e["name"].lower() in wanted_low or e["entity_id"].lower() in wanted_low
    ]
    capped_from = len(selected)
    if max_entities > 0 and len(selected) > max_entities:
        selected = selected[:max_entities]

    conn = connect_wal(db_path)
    ensure_entities_tables(conn)
    if selected:
        sel_ids = [e["entity_id"] for e in selected]
        placeholders = ",".join("?" for _ in sel_ids)
        conn.execute(
            f"UPDATE chat_entities SET deep_profiled = 1 WHERE chat_id = ? AND entity_id IN ({placeholders});",
            [chat_id] + sel_ids,
        )
        conn.commit()
    all_facts = _fetch_entity_facts(conn, chat_id, subject=subject)
    conn.close()
    fact_by_id = {int(f["fact_id"]): f for f in all_facts}

    idx_dir = Path(output_dir) if output_dir else Path(f"reports/{chat_id}_entity_facts")
    enriched: List[Dict[str, Any]] = []
    for ent in selected:
        ent_facts = [fact_by_id[fid] for fid in ent["fact_ids"] if fid in fact_by_id]
        idx_meta = _write_entity_fact_index(idx_dir, ent, ent_facts)
        enriched.append({
            "entity_id": ent["entity_id"],
            "name": ent["name"],
            "role": ent["role"],
            "circle": ent["circle"],
            "facts_count": ent["facts_count"],
            "fact_index_file": idx_meta["fact_index_file"],
            "fact_toc_file": idx_meta["fact_toc_file"],
            "audited_thread_count": ent["audited_threads"],
            "unaudited_thread_ids": ent["unaudited_threads"],
            "confusable_labels": ent["confusable_labels"],
        })

    # Group DB-first-only entities together (up to 6 per batch), and overlap-group entities with unaudited threads
    db_only = [e for e in enriched if not e["unaudited_thread_ids"]]
    with_residual = [e for e in enriched if e["unaudited_thread_ids"]]

    batches: List[Dict[str, Any]] = []
    for chunk_idx in range(0, len(db_only), 6):
        chunk = db_only[chunk_idx : chunk_idx + 6]
        bname = chunk[0]["name"] if len(chunk) == 1 else f"db_only_{chunk_idx // 6 + 1}"
        batches.append({
            "batch_name": bname,
            "batch_key": f"s5_{re.sub(r'[^a-z0-9]+', '_', bname.lower()).strip('_')}",
            "mode": "db_first_only",
            "entities": chunk,
            "union_unaudited_thread_ids": [],
            "shards": [],
        })

    # Greedy overlap clustering over unaudited_thread_ids
    remaining = list(with_residual)
    res_idx = 0
    while remaining:
        res_idx += 1
        seed = remaining.pop(0)
        group = [seed]
        union_tids: List[str] = list(seed["unaudited_thread_ids"])
        union_set = set(union_tids)
        while len(group) < 6 and remaining:
            best_i = -1
            best_ov = 0
            for i, cand in enumerate(remaining):
                ov = len(union_set & set(cand["unaudited_thread_ids"]))
                if ov > best_ov and len(union_set | set(cand["unaudited_thread_ids"])) <= max_shard_size:
                    best_ov = ov
                    best_i = i
            if best_i >= 0 and best_ov > 0:
                nxt = remaining.pop(best_i)
                group.append(nxt)
                for tid in nxt["unaudited_thread_ids"]:
                    if tid not in union_set:
                        union_set.add(tid)
                        union_tids.append(tid)
            else:
                break

        raw_shards = build_balanced_shards(union_tids, max_shard_size=max_shard_size) if len(union_tids) > max_shard_size else []
        shards = [{"shard_id": i + 1, "thread_ids": sh} for i, sh in enumerate(raw_shards)]
        bname = group[0]["name"] if len(group) == 1 else f"residual_{res_idx}"
        batches.append({
            "batch_name": bname,
            "batch_key": f"s5_{re.sub(r'[^a-z0-9]+', '_', bname.lower()).strip('_')}",
            "mode": "db_first_plus_residual",
            "entities": group,
            "union_unaudited_thread_ids": union_tids,
            "shards": shards,
        })

    batches = _merge_excess_batches(batches, max_batches=max_batches, max_shard_size=max_shard_size)

    return {
        "chat_id": chat_id,
        "qualified_count": len(enriched),
        "capped_from": capped_from if capped_from > len(enriched) else 0,
        "total_batches": len(batches),
        "batches": batches,
    }
