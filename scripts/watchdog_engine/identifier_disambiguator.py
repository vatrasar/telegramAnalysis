"""System-1 cross-reference mapping and per-thread identifier disambiguation."""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from query_engine.entities import ensure_entities_tables

from .clients import (
    call_decisions_api,
    extract_choice_with_prob,
    extract_noul_prob,
    load_watchdog_models,
)
from .schema import (
    connect_wal,
    ensure_watchdog_v2_tables,
    load_json_list,
    load_thread_with_chain_context,
    log_progress,
    merge_unique_str_list,
    normalize_label,
)

DISAMBIGUATION_CONFIDENCE_THRESHOLD = 0.80
IDENTIFIER_MATCH_THRESHOLD = 0.55

_PARTICIPANT_ROLES = {"chat subject", "primary interlocutor", "primary interlocutor dyad"}
_NAME_STOP_PREFIXES = {"dr", "mr", "mrs", "ms", "miss", "prof", "pan", "pani", "ex", "my", "the", "a", "an"}
_VALID_SYSTEM2_STATUSES = {"resolved", "neither_npc", "multiple", "unresolved_ambiguous"}


def _load_active_third_party_entities(conn: Any, chat_id: str) -> List[Dict[str, Any]]:
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(chat_entities);")
    cols = {c[1] for c in cur.fetchall()}
    circle_sel = "COALESCE(social_circle, 'unknown')" if "social_circle" in cols else "'unknown'"
    labels_sel = "COALESCE(source_labels, '')" if "source_labels" in cols else "''"
    cur.execute(
        f"SELECT entity_id, name_or_alias, verified_role, associated_descriptors, notes, {circle_sel}, {labels_sel} "
        "FROM chat_entities WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected' "
        "ORDER BY name_or_alias COLLATE NOCASE ASC;",
        (chat_id,),
    )
    out: List[Dict[str, Any]] = []
    for eid, name, role, desc, notes, circle, labels in cur.fetchall():
        rlow = (role or "").strip().lower()
        clow = (circle or "").strip().lower()
        if rlow in _PARTICIPANT_ROLES or clow == "participant":
            continue
        out.append({
            "entity_id": eid,
            "name": name,
            "role": role or "",
            "desc": desc or "",
            "notes": notes or "",
            "circle": clow or "unknown",
            "source_labels": labels or "",
        })
    return out


def detect_homonymous_name_identifiers(
    conn: Any,
    chat_id: str,
    entities: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Detect 2+ distinct entities sharing a base first name and locate matching threads."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for ent in entities:
        tokens = [
            t.lower()
            for t in re.findall(r"[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}", ent["name"])
            if t.lower() not in _NAME_STOP_PREFIXES
        ]
        if not tokens:
            continue
        base = tokens[0]
        groups.setdefault(base, []).append(ent)

    homonyms = [(base, ents) for base, ents in groups.items() if len(ents) >= 2]
    if not homonyms:
        return []

    cur = conn.cursor()
    cur.execute("SELECT thread_id, dialogue_text FROM threads WHERE chat_id = ?;", (chat_id,))
    thread_rows = cur.fetchall()

    results: List[Dict[str, Any]] = []
    for base, ents in homonyms:
        pat = re.compile(rf"\b{re.escape(base)}\b", re.IGNORECASE)
        tids = [tid for tid, dtext in thread_rows if dtext and pat.search(dtext)]
        if not tids:
            continue
        results.append({
            "identifier": base.capitalize(),
            "kind": "homonymous_name",
            "candidate_ids": [e["entity_id"] for e in ents],
            "thread_ids": tids,
        })
    return results


def _format_entity_line(ent: Dict[str, Any]) -> str:
    details: List[str] = []
    if ent.get("role"):
        details.append(f"role={ent['role']}")
    if ent.get("source_labels"):
        details.append(f"labels={ent['source_labels']}")
    if ent.get("desc"):
        details.append(f"desc={ent['desc'][:140]}")
    if ent.get("notes"):
        details.append(f"notes={ent['notes'][:120]}")
    return f"{ent['name']} ({'; '.join(details) if details else 'no details'})"


def map_identifier_to_entities_system1(
    identifier: str,
    entities: List[Dict[str, Any]],
    api_key: str,
    model: str,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    chunk_size: int = 60,
) -> List[str]:
    """Use multi-label System-1 noul questions to find all entities compatible with an identifier."""
    if not entities:
        return []
    decider = decisions_fn or call_decisions_api
    matched_ids: List[str] = []

    for start in range(0, len(entities), max(1, chunk_size)):
        chunk = entities[start : start + max(1, chunk_size)]
        roster_lines = [f"- [{e['entity_id']}] {_format_entity_line(e)}" for e in chunk]
        state = (
            f"STANDALONE CHAT IDENTIFIER: \"{identifier}\"\n\n"
            f"REGISTERED THIRD-PARTY ENTITIES:\n" + "\n".join(roster_lines)
        )
        questions: Dict[str, Any] = {}
        for idx, ent in enumerate(chunk):
            questions[f"match_{idx}"] = {
                "type": "noul",
                "instructions": (
                    f"Could the standalone chat identifier \"{identifier}\" plausibly be used by the speakers "
                    f"to refer to {_format_entity_line(ent)}? Consider nationality, location, profession, "
                    f"gender, title, and role compatibility (e.g. a man from NY or Oregon can be 'US guy'; "
                    f"a woman/mother CANNOT be 'Indian guy')."
                ),
            }
        answers = decider(state, questions, api_key, model, title="Identifier-Entity Compatibility")
        for idx, ent in enumerate(chunk):
            prob = extract_noul_prob(answers.get(f"match_{idx}"))
            if prob >= IDENTIFIER_MATCH_THRESHOLD:
                matched_ids.append(ent["entity_id"])
    return matched_ids


def disambiguate_thread_identifier_system1(
    conn: Any,
    chat_id: str,
    thread_id: str,
    identifier: str,
    candidates: List[Dict[str, Any]],
    api_key: str,
    model: str,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Disambiguate which candidate an identifier refers to in a single thread using System-1 choice."""
    decider = decisions_fn or call_decisions_api
    thread_ctx = load_thread_with_chain_context(conn, thread_id)
    cand_lines = [f"- {c['entity_id']}: {_format_entity_line(c)}" for c in candidates]
    state = (
        f"AMBIGUOUS IDENTIFIER IN THIS THREAD: \"{identifier}\"\n\n"
        f"POSSIBLE REGISTERED CANDIDATES:\n" + "\n".join(cand_lines) + "\n\n" + thread_ctx
    )
    criteria: Dict[str, str] = {}
    key_to_eid: Dict[str, str] = {}
    for c in candidates:
        k = f"ent_{c['entity_id']}"
        key_to_eid[k] = c["entity_id"]
        criteria[k] = f"The identifier \"{identifier}\" in this thread clearly refers to {_format_entity_line(c)}."
    criteria["neither_other_npc"] = (
        f"The identifier \"{identifier}\" clearly refers to a DIFFERENT incidental/unknown person (NOT any of the listed candidates)."
    )
    criteria["multiple_candidates"] = (
        f"Multiple listed candidates are explicitly referenced by \"{identifier}\" in this same thread."
    )
    criteria["ambiguous_unclear"] = (
        "Insufficient evidence or genuinely ambiguous which candidate is meant without broader context."
    )
    questions = {
        "who_is_referenced": {
            "type": "choice",
            "instructions": (
                f"In this thread, who does the identifier \"{identifier}\" refer to? "
                "Pick a specific candidate ONLY if context makes it clear; pick neither_other_npc if context proves "
                "it is an unrelated random NPC; pick ambiguous_unclear if uncertain."
            ),
            "criteria": criteria,
        }
    }
    answers = decider(state, questions, api_key, model, title="Thread Identifier Disambiguation")
    chosen, prob = extract_choice_with_prob(answers.get("who_is_referenced"))

    if chosen in key_to_eid and prob >= DISAMBIGUATION_CONFIDENCE_THRESHOLD:
        return {
            "thread_id": thread_id,
            "identifier": identifier,
            "status": "resolved",
            "resolved_entity_id": key_to_eid[chosen],
            "confidence": round(prob, 4),
            "resolved_by": "system1",
            "notes": f"System-1 choice ({prob:.2f})",
        }
    if chosen == "neither_other_npc" and prob >= DISAMBIGUATION_CONFIDENCE_THRESHOLD:
        return {
            "thread_id": thread_id,
            "identifier": identifier,
            "status": "neither_npc",
            "resolved_entity_id": None,
            "confidence": round(prob, 4),
            "resolved_by": "system1",
            "notes": f"System-1 excluded all candidates as incidental NPC ({prob:.2f})",
        }
    if chosen == "multiple_candidates" and prob >= DISAMBIGUATION_CONFIDENCE_THRESHOLD:
        return {
            "thread_id": thread_id,
            "identifier": identifier,
            "status": "multiple",
            "resolved_entity_id": None,
            "confidence": round(prob, 4),
            "resolved_by": "system1",
            "notes": f"System-1 detected multiple candidates in thread ({prob:.2f})",
        }
    return {
        "thread_id": thread_id,
        "identifier": identifier,
        "status": "needs_system2",
        "resolved_entity_id": None,
        "confidence": round(prob, 4),
        "resolved_by": "system1_escalated",
        "notes": f"Low confidence or unclear ({chosen or 'none'}, P={prob:.2f} < {DISAMBIGUATION_CONFIDENCE_THRESHOLD:.2f})",
    }


def _record_polysemous_descriptor_and_boundaries(
    conn: Any,
    chat_id: str,
    identifier: str,
    candidates: List[Dict[str, Any]],
    now_iso: str,
) -> None:
    desc_norm = normalize_label(identifier)
    mapped_str = ",".join(sorted(c["entity_id"] for c in candidates))
    conn.execute(
        "INSERT INTO chat_descriptors "
        "(chat_id, descriptor, cardinality, estimated_count, mapped_entity_ids, evidence_msg_ids, needs_recheck, audited_at) "
        "VALUES (?, ?, 'POLYSEMOUS_K_GT_1', ?, ?, '', 0, ?) "
        "ON CONFLICT(chat_id, descriptor) DO UPDATE SET "
        "cardinality = 'POLYSEMOUS_K_GT_1', estimated_count = excluded.estimated_count, "
        "mapped_entity_ids = excluded.mapped_entity_ids, audited_at = excluded.audited_at;",
        (chat_id, desc_norm, len(candidates), mapped_str, now_iso),
    )
    for c in candidates:
        others = [o["name"] for o in candidates if o["entity_id"] != c["entity_id"]]
        existing_desc = c.get("desc") or ""
        additions = [f"NOT {oname} (shared '{identifier}')" for oname in others if f"NOT {oname}" not in existing_desc]
        if additions:
            new_desc = (existing_desc + "; " if existing_desc else "") + "; ".join(additions)
            conn.execute(
                "UPDATE chat_entities SET associated_descriptors = ?, updated_at = ? "
                "WHERE chat_id = ? AND entity_id = ?;",
                (new_desc, now_iso, chat_id, c["entity_id"]),
            )
            c["desc"] = new_desc


def run_identifier_disambiguation(
    db_path: str,
    chat_id: str,
    force: bool = False,
    concurrency: int = 4,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Cross-reference Process B identifiers + homonyms against chat_entities and disambiguate threads."""
    api_key, triage_model, _ = load_watchdog_models()
    conn = connect_wal(db_path)
    ensure_entities_tables(conn)
    ensure_watchdog_v2_tables(conn)

    entities = _load_active_third_party_entities(conn, chat_id)
    ent_by_id = {e["entity_id"]: e for e in entities}

    cur = conn.cursor()
    cur.execute(
        "SELECT display_label, kind, thread_ids_json FROM watchdog_identifiers "
        "WHERE chat_id = ? AND COALESCE(audit_status, 'pending') != 'rejected';",
        (chat_id,),
    )
    raw_idents = cur.fetchall()
    log_progress(f"[Disambig] Mapping {len(raw_idents)} identifier(s) against {len(entities)} entities...")

    conflicts: List[Dict[str, Any]] = []
    for disp, _kind, tids_raw in raw_idents:
        tids = load_json_list(tids_raw)
        if not tids:
            continue
        matched_ids = map_identifier_to_entities_system1(disp, entities, api_key, triage_model, decisions_fn=decisions_fn)
        if len(matched_ids) >= 2:
            cnames = ", ".join(ent_by_id[eid]["name"] for eid in matched_ids if eid in ent_by_id)
            log_progress(f'[Disambig Map] "{disp}" -> {len(matched_ids)} candidates: [{cnames}] ({len(tids)} threads)')
            conflicts.append({"identifier": disp, "candidate_ids": matched_ids, "thread_ids": tids})

    seen_norms = {normalize_label(c["identifier"]) for c in conflicts}
    for hom in detect_homonymous_name_identifiers(conn, chat_id, entities):
        if normalize_label(hom["identifier"]) not in seen_norms:
            conflicts.append(hom)

    existing_done = set()
    if not force:
        cur.execute(
            "SELECT thread_id, identifier FROM thread_identifier_resolutions "
            "WHERE chat_id = ? AND status != 'needs_system2';",
            (chat_id,),
        )
        existing_done = {(r[0], normalize_label(r[1])) for r in cur.fetchall()}

    now_iso = datetime.now(timezone.utc).isoformat()
    tasks: List[Tuple[str, str, List[Dict[str, Any]]]] = []
    for conf in conflicts:
        cands = [ent_by_id[eid] for eid in conf["candidate_ids"] if eid in ent_by_id]
        if len(cands) < 2:
            continue
        _record_polysemous_descriptor_and_boundaries(conn, chat_id, conf["identifier"], cands, now_iso)
        for tid in conf["thread_ids"]:
            if (tid, normalize_label(conf["identifier"])) in existing_done:
                continue
            tasks.append((tid, conf["identifier"], cands))
    conn.commit()
    conn.close()

    def _worker(task: Tuple[str, str, List[Dict[str, Any]]]) -> Tuple[Dict[str, Any], List[str]]:
        tid, ident, cands = task
        tconn = connect_wal(db_path)
        try:
            res = disambiguate_thread_identifier_system1(
                tconn, chat_id, tid, ident, cands, api_key, triage_model, decisions_fn=decisions_fn
            )
            return res, [c["entity_id"] for c in cands]
        finally:
            tconn.close()

    counts = {"resolved_system1": 0, "neither_npc": 0, "multiple": 0, "needs_system2": 0}
    results_to_save: List[Tuple[Dict[str, Any], List[str]]] = []
    if tasks:
        log_progress(f"[Disambig] Evaluating {len(tasks)} thread-identifier pair(s) via System 1...")
        with ThreadPoolExecutor(max_workers=max(1, int(concurrency))) as pool:
            futs = [pool.submit(_worker, t) for t in tasks]
            for idx, fut in enumerate(as_completed(futs), 1):
                res, cids = fut.result()
                results_to_save.append((res, cids))
                if res["status"] == "needs_system2" or idx % 15 == 0 or idx == len(tasks):
                    log_progress(f'[Disambig {idx}/{len(tasks)}] {res["thread_id"]} "{res["identifier"]}" -> {res["status"]} (P={res["confidence"]:.2f})')

    wconn = connect_wal(db_path)
    save_iso = datetime.now(timezone.utc).isoformat()
    for res, cand_ids in results_to_save:
        st = res["status"]
        if st == "resolved":
            counts["resolved_system1"] += 1
        elif st in ("neither_npc", "multiple", "needs_system2"):
            counts[st] += 1
        wconn.execute(
            "INSERT INTO thread_identifier_resolutions "
            "(chat_id, thread_id, identifier, candidate_entity_ids_json, status, resolved_entity_id, "
            "confidence, resolved_by, notes, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(chat_id, thread_id, identifier) DO UPDATE SET "
            "candidate_entity_ids_json = excluded.candidate_entity_ids_json, status = excluded.status, "
            "resolved_entity_id = excluded.resolved_entity_id, confidence = excluded.confidence, "
            "resolved_by = excluded.resolved_by, notes = excluded.notes, updated_at = excluded.updated_at;",
            (
                chat_id,
                res["thread_id"],
                res["identifier"],
                json.dumps(cand_ids, ensure_ascii=False),
                st,
                res["resolved_entity_id"],
                res["confidence"],
                res["resolved_by"],
                res["notes"],
                save_iso,
            ),
        )
    wconn.commit()
    wconn.close()

    return {
        "chat_id": chat_id,
        "conflicting_identifiers": len(conflicts),
        "threads_evaluated": len(results_to_save),
        **counts,
    }


def get_pending_disambiguations(db_path: str, chat_id: str) -> List[Dict[str, Any]]:
    """Return all thread-identifier pairs awaiting System-2 disambiguation."""
    conn = connect_wal(db_path)
    ensure_entities_tables(conn)
    ensure_watchdog_v2_tables(conn)
    entities = {e["entity_id"]: e for e in _load_active_third_party_entities(conn, chat_id)}
    cur = conn.cursor()
    cur.execute(
        "SELECT resolution_id, thread_id, identifier, candidate_entity_ids_json, confidence, notes "
        "FROM thread_identifier_resolutions WHERE chat_id = ? AND status = 'needs_system2' "
        "ORDER BY thread_id ASC, identifier ASC;",
        (chat_id,),
    )
    out: List[Dict[str, Any]] = []
    for rid, tid, ident, cand_raw, conf, notes in cur.fetchall():
        cids = load_json_list(cand_raw)
        cands = [
            {"entity_id": eid, "name": entities[eid]["name"], "role": entities[eid]["role"]}
            if eid in entities
            else {"entity_id": eid, "name": eid, "role": ""}
            for eid in cids
        ]
        out.append({
            "resolution_id": rid,
            "thread_id": tid,
            "identifier": ident,
            "candidates": cands,
            "system1_confidence": float(conf or 0.0),
            "notes": notes or "",
        })
    conn.close()
    return out


def resolve_disambiguations_batch(db_path: str, chat_id: str, raw_payload: str) -> Dict[str, Any]:
    """Persist System-2 disambiguation verdicts from JSON string or file path."""
    text = raw_payload.strip()
    if os.path.exists(text):
        with open(text, "r", encoding="utf-8") as f:
            items = json.load(f)
    else:
        items = json.loads(text)
    if isinstance(items, dict) and "resolutions" in items:
        items = items["resolutions"]
    if not isinstance(items, list):
        raise ValueError("Expected JSON array for --resolve-disambiguations-batch")

    conn = connect_wal(db_path)
    ensure_entities_tables(conn)
    ensure_watchdog_v2_tables(conn)
    cur = conn.cursor()
    cur.execute("SELECT entity_id, name_or_alias FROM chat_entities WHERE chat_id = ?;", (chat_id,))
    lookup: Dict[str, str] = {}
    for eid, name in cur.fetchall():
        lookup[eid.lower()] = eid
        lookup[name.lower()] = eid

    now_iso = datetime.now(timezone.utc).isoformat()
    updated = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("thread_id") or "").strip()
        ident = str(item.get("identifier") or "").strip()
        st = str(item.get("status") or "").strip().lower()
        if st not in _VALID_SYSTEM2_STATUSES:
            raise ValueError(f"Invalid disambiguation status '{st}'. Allowed: {sorted(_VALID_SYSTEM2_STATUSES)}")
        raw_ent = str(item.get("resolved_entity") or item.get("resolved_entity_id") or "").strip()
        res_eid = lookup.get(raw_ent.lower()) if raw_ent else None
        if st == "resolved" and not res_eid:
            raise ValueError(f"Status 'resolved' requires valid resolved_entity for ({tid}, {ident}); got '{raw_ent}'.")
        notes = str(item.get("notes") or item.get("reason") or "System-2 disambiguation").strip()

        cur.execute(
            "UPDATE thread_identifier_resolutions SET status = ?, resolved_entity_id = ?, "
            "confidence = ?, resolved_by = 'system2', notes = ?, updated_at = ? "
            "WHERE chat_id = ? AND thread_id = ? AND LOWER(identifier) = LOWER(?);",
            (st, res_eid, 1.0 if st == "resolved" else 0.0, notes, now_iso, chat_id, tid, ident),
        )
        if cur.rowcount == 0 and item.get("resolution_id"):
            cur.execute(
                "UPDATE thread_identifier_resolutions SET status = ?, resolved_entity_id = ?, "
                "confidence = ?, resolved_by = 'system2', notes = ?, updated_at = ? "
                "WHERE chat_id = ? AND resolution_id = ?;",
                (st, res_eid, 1.0 if st == "resolved" else 0.0, notes, now_iso, chat_id, int(item["resolution_id"])),
            )
        updated += cur.rowcount

    conn.commit()
    conn.close()
    return {"chat_id": chat_id, "updated": updated}
