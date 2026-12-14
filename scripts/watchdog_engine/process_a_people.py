"""Process A: Chronological Extraction Watchdog for third-party people and attributes."""

import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set

from query_engine.entities import ensure_entities_tables

from .clients import call_decisions_api, call_extraction_schema, extract_noul_prob
from .escalations import queue_watchdog_escalation
from .online_merge import clean_sender_possessive, order_thread_people_universally
from .schema import (
    connect_wal,
    ensure_watchdog_v2_tables,
    load_json_list,
    load_thread_messages,
    load_thread_with_chain_context,
    log_progress,
    merge_unique_str_list,
    normalize_label,
)
from .verification import (
    build_retry_state,
    extract_participant_norms,
    parse_process_a_extraction,
    resolve_evidence_msg_id,
    verify_process_a_extraction,
)

PROCESS_A_SYSTEM_PROMPT = (
    "Extract every unique third-party human individual mentioned in THREAD DIALOGUE (NOT the two chat participants).\n"
    "Return ONE consolidated entry per person in `mentioned_people` with:\n"
    "- `name`: primary name or relational label (e.g. 'Szymon\\'s mom', 'Baran', 'third sister', 'US guy')\n"
    "- `role`: concise relationship/role to the speakers\n"
    "- `descriptors`: semicolon-separated adjectives, titles, nationality, profession, age, location, or traits explicitly stated about them (empty string '' if none)\n"
    "- `msg_id`: integer message ID from `[#ID | ...]` where they or the trait are mentioned (or 0 if unsure)\n"
    "STRICT EXCLUSIONS: Do NOT extract the two chat participants, bare pronouns (he/she/her), celebrities, politicians, fictional characters, "
    "medications, apps, companies, or one-off anonymous transactional bystanders (waiter, courier, uber driver).\n"
    "Respond strictly matching the JSON schema."
)

PROCESS_A_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "mentioned_people": {
            "type": "array",
            "description": "Unique third-party human individuals mentioned in THREAD DIALOGUE (one entry per distinct person; exclude the two chat participants).",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Person name or relational label (e.g. Szymon's mom, Baran, third sister, US guy)"},
                    "role": {"type": "string", "description": "Concise relationship/role (e.g. Szymon's mother, friend, sibling)"},
                    "descriptors": {
                        "type": "string",
                        "description": "Semicolon-separated adjectives, titles, nationality, profession, age, location, or traits explicitly stated about this person (or empty string if none)",
                    },
                    "msg_id": {"type": "integer", "description": "First integer message ID from [#ID] where this person or trait is mentioned (or 0 if unsure)"},
                },
                "required": ["name", "role", "descriptors", "msg_id"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["mentioned_people"],
    "additionalProperties": False,
}


def _load_initial_known_people(conn: sqlite3.Connection, chat_id: str) -> Dict[str, Dict[str, Any]]:
    """Seed chronological registry from existing chat_entities and watchdog_extracted_people."""
    known: Dict[str, Dict[str, Any]] = {}
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='chat_entities';")
    if cur.fetchone()[0] > 0:
        ensure_entities_tables(conn)
        cur.execute("PRAGMA table_info(chat_entities);")
        cols = {c[1] for c in cur.fetchall()}
        labels_sel = "COALESCE(source_labels, '')" if "source_labels" in cols else "''"
        desc_sel = "COALESCE(associated_descriptors, '')" if "associated_descriptors" in cols else "''"
        conf_clause = " AND LOWER(COALESCE(confidence, '')) != 'rejected'" if "confidence" in cols else ""
        cur.execute(
            f"SELECT name_or_alias, verified_role, {desc_sel}, {labels_sel} "
            f"FROM chat_entities WHERE chat_id = ?{conf_clause};",
            (chat_id,),
        )
        for name, role, desc, labels in cur.fetchall():
            nk = normalize_label(name)
            if not nk:
                continue
            attrs = [x.strip() for x in str(labels or "").split(",") if x.strip()]
            known[nk] = {"name": name, "role": role or "", "attributes": attrs, "desc": desc or ""}

    cur.execute(
        "SELECT name_or_alias, norm_key, role, attributes_json FROM watchdog_extracted_people "
        "WHERE chat_id = ? AND status != 'filtered_noise';",
        (chat_id,),
    )
    for name, nk, role, attrs_raw in cur.fetchall():
        key = nk or normalize_label(name)
        if not key:
            continue
        attrs = load_json_list(attrs_raw)
        if key in known:
            known[key]["attributes"] = merge_unique_str_list(known[key]["attributes"], attrs)
            if not known[key]["role"] and role:
                known[key]["role"] = role
        else:
            known[key] = {"name": name, "role": role or "", "attributes": attrs, "desc": ""}
    return known


def _format_known_people_block(known: Dict[str, Dict[str, Any]], max_items: int = 200) -> str:
    if not known:
        return "(None yet)"
    lines: List[str] = []
    for item in list(known.values())[:max_items]:
        attrs = ", ".join(item.get("attributes") or [])
        role = item.get("role") or "unspecified"
        extra = f"; attributes: {attrs}" if attrs else ""
        lines.append(f"- {item['name']} (role: {role}{extra})")
    return "\n".join(lines)


def _upsert_person(
    conn: sqlite3.Connection,
    chat_id: str,
    name: str,
    role: str,
    attributes: List[str],
    thread_id: str,
    first_msg_id: Optional[int],
    now_iso: str,
    system1_prob: Optional[float] = None,
) -> None:
    nk = normalize_label(name)
    if not nk:
        return
    cur = conn.cursor()
    cur.execute(
        "SELECT person_id, role, attributes_json, seen_threads_json, system1_prob FROM watchdog_extracted_people "
        "WHERE chat_id = ? AND norm_key = ? LIMIT 1;",
        (chat_id, nk),
    )
    row = cur.fetchone()
    if row:
        pid, old_role, old_attrs_raw, old_threads_raw, old_prob = row
        merged_attrs = merge_unique_str_list(load_json_list(old_attrs_raw), attributes)
        merged_threads = merge_unique_str_list(load_json_list(old_threads_raw), [thread_id])
        final_role = old_role if (old_role and len(old_role) >= len(role)) else (role or old_role)
        final_prob = old_prob if old_prob is not None else system1_prob
        if old_prob is not None and system1_prob is not None:
            final_prob = max(float(old_prob), float(system1_prob))
        cur.execute(
            "UPDATE watchdog_extracted_people SET role = ?, attributes_json = ?, seen_threads_json = ?, "
            "system1_prob = ?, updated_at = ? WHERE person_id = ?;",
            (
                final_role,
                json.dumps(merged_attrs, ensure_ascii=False),
                json.dumps(merged_threads, ensure_ascii=False),
                final_prob,
                now_iso,
                pid,
            ),
        )
    else:
        cur.execute(
            "INSERT INTO watchdog_extracted_people "
            "(chat_id, name_or_alias, norm_key, role, attributes_json, first_thread_id, seen_threads_json, "
            "first_msg_id, status, system1_prob, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'raw', ?, ?, ?);",
            (
                chat_id,
                name.strip(),
                nk,
                (role or "").strip(),
                json.dumps(merge_unique_str_list([], attributes), ensure_ascii=False),
                thread_id,
                json.dumps([thread_id], ensure_ascii=False),
                first_msg_id,
                system1_prob,
                now_iso,
                now_iso,
            ),
        )


def _record_attr_evidence(
    conn: sqlite3.Connection,
    chat_id: str,
    person_nk: str,
    attr: str,
    thread_id: str,
    msg_id: Optional[int],
    now_iso: str,
    system1_prob: Optional[float] = None,
) -> None:
    anorm = normalize_label(attr)
    if not person_nk or not anorm:
        return
    conn.execute(
        "INSERT INTO watchdog_attribute_evidence "
        "(chat_id, person_norm_key, attribute_text, attribute_norm, thread_id, msg_id, "
        "source_stage, audit_status, system1_prob, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'process_a', 'pending', ?, ?, ?) "
        "ON CONFLICT(chat_id, person_norm_key, attribute_norm, thread_id) DO UPDATE SET "
        "msg_id = COALESCE(excluded.msg_id, watchdog_attribute_evidence.msg_id), "
        "system1_prob = COALESCE(excluded.system1_prob, watchdog_attribute_evidence.system1_prob), "
        "updated_at = excluded.updated_at;",
        (chat_id, person_nk, attr.strip(), anorm, thread_id, msg_id, system1_prob, now_iso, now_iso),
    )


def run_process_a_chronological(
    db_path: str,
    chat_id: str,
    api_key: str,
    triage_model: str,
    extraction_model: str,
    force: bool = False,
    pause_on_escalation: bool = False,
    stop_event: Optional[threading.Event] = None,
    db_lock: Optional[threading.Lock] = None,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    extract_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run chronological Process A across 100% of threads with System-1 verification & escalation."""
    decider = decisions_fn or call_decisions_api
    extractor = extract_fn or call_extraction_schema
    lock = db_lock or threading.Lock()

    with lock:
        conn = connect_wal(db_path)
        ensure_watchdog_v2_tables(conn)
        known = _load_initial_known_people(conn, chat_id)
        cur = conn.cursor()
        extra_part_norms: Set[str] = set()
        cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='chat_entities';")
        if cur.fetchone()[0] > 0:
            cur.execute("PRAGMA table_info(chat_entities);")
            ce_cols = {c[1] for c in cur.fetchall()}
            if "social_circle" in ce_cols:
                for (pn,) in cur.execute(
                    "SELECT name_or_alias FROM chat_entities WHERE chat_id = ? AND social_circle = 'participant';",
                    (chat_id,),
                ).fetchall():
                    extra_part_norms |= extract_participant_norms(str(pn or ""))
        cur.execute(
            "SELECT thread_id, anchor_message_id, participants FROM threads WHERE chat_id = ? "
            "ORDER BY start_timestamp ASC, start_date ASC, thread_id ASC;",
            (chat_id,),
        )
        all_threads = cur.fetchall()
        done_tids = set()
        if not force:
            cur.execute(
                "SELECT thread_id FROM watchdog_scan_progress WHERE chat_id = ? AND process_a_done = 1;",
                (chat_id,),
            )
            done_tids = {r[0] for r in cur.fetchall()}
        thread_contexts: List[Dict[str, Any]] = []
        for tid, anchor_id, participants in all_threads:
            if tid in done_tids:
                continue
            thread_contexts.append({
                "thread_id": tid,
                "anchor_id": anchor_id,
                "participant_norms": extract_participant_norms(str(participants or "")) | extra_part_norms,
                "context": load_thread_with_chain_context(conn, tid),
                "messages": load_thread_messages(conn, chat_id, tid),
            })
        conn.close()

    scanned = 0
    extracted_calls = 0
    new_people_count = 0
    attr_updates_count = 0
    retries_triggered = 0
    auto_pruned_count = 0
    escalations_queued = 0
    paused_for_escalation = False
    total_todo = len(thread_contexts)
    log_progress(f"[Watchdog A] Starting chronological scan: {total_todo} thread(s) to scan ({len(done_tids)} cached)...")

    for idx, item in enumerate(thread_contexts, 1):
        if stop_event is not None and stop_event.is_set():
            paused_for_escalation = True
            break
        tid = item["thread_id"]
        tmsgs = item["messages"]
        known_block = _format_known_people_block(known)
        state = f"KNOWN PEOPLE SO FAR:\n{known_block}\n\n{item['context']}"
        questions = {
            "has_new_person": {
                "type": "noul",
                "instructions": (
                    "Does this dialogue mention any third-party human individual (acquaintance, relative, friend, "
                    "romantic figure, boss, doctor, etc. — NOT the two chat participants, celebrities, or one-off "
                    "service bystanders) who is NOT yet listed in KNOWN PEOPLE SO FAR?"
                ),
            },
            "has_new_attribute_for_known": {
                "type": "noul",
                "instructions": (
                    "Does this dialogue UNAMBIGUOUSLY assign a new descriptive adjective, title, nationality, "
                    "profession, or location to a specific person already in KNOWN PEOPLE SO FAR?"
                ),
            },
        }
        answers = decider(state, questions, api_key, triage_model, title="Watchdog Process-A")
        p_new = extract_noul_prob(answers.get("has_new_person"))
        p_attr = extract_noul_prob(answers.get("has_new_attribute_for_known"))

        now_iso = datetime.now(timezone.utc).isoformat()
        parsed_new: List[Dict[str, Any]] = []
        parsed_upd: List[Dict[str, Any]] = []
        escalated_this_thread = False

        if p_new >= 0.50 or p_attr >= 0.65:
            extracted_calls += 1
            res1 = extractor(
                item["context"], PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA, "watchdog_process_a_people", api_key, extraction_model
            )
            parsed_new, parsed_upd = parse_process_a_extraction(res1, known, item["participant_norms"])
            v1 = verify_process_a_extraction(
                state, p_new, p_attr, parsed_new, parsed_upd, set(known.keys()), api_key, triage_model, decider
            )
            if v1["passed"]:
                parsed_new = v1["kept_new"]
                parsed_upd = v1["kept_upd"]
                if v1["dropped"]:
                    auto_pruned_count += len(v1["dropped"])
                    log_progress(f"[Watchdog A {idx}/{total_todo}] {tid} auto-pruned: {', '.join(v1['dropped'][:6])}")
            else:
                retries_triggered += 1
                extracted_calls += 1
                retry_ctx = build_retry_state(item["context"], res1, [*v1["failures"], *v1["dropped"]])
                res2 = extractor(
                    retry_ctx, PROCESS_A_SYSTEM_PROMPT, PROCESS_A_SCHEMA, "watchdog_process_a_people", api_key, extraction_model
                )
                parsed_new, parsed_upd = parse_process_a_extraction(res2, known, item["participant_norms"])
                v2 = verify_process_a_extraction(
                    state, p_new, p_attr, parsed_new, parsed_upd, set(known.keys()), api_key, triage_model, decider
                )
                if v2["passed"]:
                    parsed_new = v2["kept_new"]
                    parsed_upd = v2["kept_upd"]
                    if v2["dropped"]:
                        auto_pruned_count += len(v2["dropped"])
                        log_progress(f"[Watchdog A {idx}/{total_todo}] {tid} auto-pruned (retry): {', '.join(v2['dropped'][:6])}")
                else:
                    escalated_this_thread = True
                    escalations_queued += 1
                    fail_notes = [*v2["failures"], *v2["dropped"]]
                    with lock:
                        wconn = connect_wal(db_path)
                        esc_id = queue_watchdog_escalation(
                            wconn,
                            chat_id,
                            "A",
                            tid,
                            {"has_new_person": round(p_new, 4), "has_new_attribute_for_known": round(p_attr, 4)},
                            known_block,
                            res1,
                            res2,
                            fail_notes,
                        )
                        wconn.commit()
                        wconn.close()
                    log_progress(
                        f"[Watchdog A {idx}/{total_todo}] ESCALATION #{esc_id} queued on {tid}: {fail_notes}"
                    )
                    if pause_on_escalation:
                        paused_for_escalation = True
                        if stop_event is not None:
                            stop_event.set()
                        break

        if escalated_this_thread:
            scanned += 1
            continue

        with lock:
            wconn = connect_wal(db_path)
            ordered_new = order_thread_people_universally(parsed_new, item["participant_norms"])
            for p in ordered_new:
                pname = clean_sender_possessive(str(p.get("name") or "").strip())
                prole = str(p.get("role") or "").strip()
                pattrs = [str(a).strip() for a in (p.get("attributes") or []) if str(a).strip()]
                nk = normalize_label(pname)
                if not nk:
                    continue
                pmid = resolve_evidence_msg_id(tmsgs, p.get("msg_id"), [pname, *pattrs], fallback_msg_id=item["anchor_id"])
                attr_probs = p.get("attr_probs") or {}
                _upsert_person(
                    wconn, chat_id, pname, prole, pattrs, tid, pmid, now_iso,
                    system1_prob=p.get("system1_prob"),
                )
                for attr in pattrs:
                    amid = resolve_evidence_msg_id(tmsgs, p.get("msg_id"), [attr, pname], fallback_msg_id=pmid)
                    _record_attr_evidence(
                        wconn, chat_id, nk, attr, tid, amid, now_iso,
                        system1_prob=attr_probs.get(attr),
                    )
                if nk not in known:
                    known[nk] = {"name": pname, "role": prole, "attributes": pattrs, "desc": ""}
                    new_people_count += 1
                else:
                    known[nk]["attributes"] = merge_unique_str_list(known[nk]["attributes"], pattrs)

            for u in parsed_upd:
                tname = str(u.get("target_name") or "").strip()
                nattrs = [str(a).strip() for a in (u.get("new_attributes") or []) if str(a).strip()]
                nk = normalize_label(tname)
                if not nk or not nattrs or nk not in known:
                    continue
                known[nk]["attributes"] = merge_unique_str_list(known[nk]["attributes"], nattrs)
                attr_updates_count += 1
                uattr_probs = u.get("attr_probs") or {}
                _upsert_person(wconn, chat_id, known[nk]["name"], "", nattrs, tid, item["anchor_id"], now_iso)
                for attr in nattrs:
                    amid = resolve_evidence_msg_id(tmsgs, u.get("msg_id"), [attr, tname], fallback_msg_id=item["anchor_id"])
                    _record_attr_evidence(
                        wconn, chat_id, nk, attr, tid, amid, now_iso,
                        system1_prob=uattr_probs.get(attr),
                    )

            wconn.execute(
                "INSERT INTO watchdog_scan_progress (chat_id, thread_id, process_a_done, process_b_done, updated_at) "
                "VALUES (?, ?, 1, 0, ?) "
                "ON CONFLICT(chat_id, thread_id) DO UPDATE SET process_a_done = 1, updated_at = excluded.updated_at;",
                (chat_id, tid, now_iso),
            )
            wconn.commit()
            wconn.close()
        scanned += 1
        if parsed_new or parsed_upd:
            names_prev = ", ".join(
                [*(str(p.get("name") or "") for p in parsed_new), *(str(u.get("target_name") or "") for u in parsed_upd)]
            )[:80]
            log_progress(
                f"[Watchdog A {idx}/{total_todo}] {tid} | p_new={p_new:.2f} p_attr={p_attr:.2f} "
                f"-> +{len(parsed_new)} people, +{len(parsed_upd)} attrs ({names_prev}) | known={len(known)}"
            )
        elif idx % 25 == 0 or idx == total_todo:
            log_progress(
                f"[Watchdog A {idx}/{total_todo}] scanned={scanned}/{total_todo} | "
                f"extract_calls={extracted_calls} | known={len(known)}"
            )

    log_progress(
        f"[Watchdog A] {'Paused for escalation' if paused_for_escalation else 'Done'}: "
        f"scanned={scanned}, extract_calls={extracted_calls}, retries={retries_triggered}, "
        f"escalations={escalations_queued}, new_people={new_people_count}, attr_updates={attr_updates_count}, known_total={len(known)}"
    )
    return {
        "threads_scanned": scanned,
        "threads_skipped_cached": len(done_tids),
        "extraction_calls": extracted_calls,
        "retries_triggered": retries_triggered,
        "auto_pruned": auto_pruned_count,
        "escalations_queued": escalations_queued,
        "paused_for_escalation": paused_for_escalation,
        "new_people_discovered": new_people_count,
        "attribute_updates": attr_updates_count,
        "known_people_total": len(known),
    }
