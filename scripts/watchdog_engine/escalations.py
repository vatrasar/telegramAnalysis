"""Watchdog v2 System-2 escalation queue, supervisor formatter, and SQLite resolution."""

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .schema import (
    connect_wal,
    ensure_watchdog_v2_tables,
    load_json_list,
    load_thread_messages,
    load_thread_with_chain_context,
    merge_unique_str_list,
    normalize_label,
)
from .verification import resolve_evidence_msg_id


def queue_watchdog_escalation(
    conn: sqlite3.Connection,
    chat_id: str,
    process_type: str,
    thread_id: str,
    trigger_scores: Dict[str, Any],
    known_snapshot: str,
    attempt1: Dict[str, Any],
    attempt2: Dict[str, Any],
    failure_reasons: List[str],
) -> int:
    """Insert or update a pending System-2 escalation in watchdog_escalations."""
    now_iso = datetime.now(timezone.utc).isoformat()
    ptype = str(process_type).strip().upper()
    conn.execute(
        "INSERT INTO watchdog_escalations "
        "(chat_id, process_type, thread_id, status, trigger_scores_json, known_people_snapshot, "
        "attempt1_json, attempt2_json, failure_reasons_json, resolution_notes, created_at, resolved_at) "
        "VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?, '', ?, NULL) "
        "ON CONFLICT(chat_id, process_type, thread_id) DO UPDATE SET "
        "status = 'pending', trigger_scores_json = excluded.trigger_scores_json, "
        "known_people_snapshot = excluded.known_people_snapshot, "
        "attempt1_json = excluded.attempt1_json, attempt2_json = excluded.attempt2_json, "
        "failure_reasons_json = excluded.failure_reasons_json, "
        "resolution_notes = '', resolved_at = NULL;",
        (
            chat_id,
            ptype,
            thread_id,
            json.dumps(trigger_scores, ensure_ascii=False),
            known_snapshot[:6000],
            json.dumps(attempt1, ensure_ascii=False),
            json.dumps(attempt2, ensure_ascii=False),
            json.dumps(failure_reasons, ensure_ascii=False),
            now_iso,
        ),
    )
    row = conn.execute(
        "SELECT escalation_id FROM watchdog_escalations WHERE chat_id = ? AND process_type = ? AND thread_id = ?;",
        (chat_id, ptype, thread_id),
    ).fetchone()
    return int(row[0]) if row else 0


def get_pending_escalations(db_path: str, chat_id: str) -> List[Dict[str, Any]]:
    """Return all pending watchdog escalations with isolated single-thread + chain context."""
    conn = connect_wal(db_path)
    ensure_watchdog_v2_tables(conn)
    rows = conn.execute(
        "SELECT escalation_id, process_type, thread_id, trigger_scores_json, known_people_snapshot, "
        "attempt1_json, attempt2_json, failure_reasons_json, created_at "
        "FROM watchdog_escalations WHERE chat_id = ? AND status = 'pending' "
        "ORDER BY escalation_id ASC;",
        (chat_id,),
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for eid, ptype, tid, trig_raw, known_snap, a1_raw, a2_raw, fail_raw, created_at in rows:
        def _safe_json(raw: Optional[str], default: Any) -> Any:
            if not raw:
                return default
            try:
                return json.loads(raw)
            except Exception:
                return default

        out.append({
            "escalation_id": int(eid),
            "process_type": str(ptype),
            "thread_id": str(tid),
            "trigger_scores": _safe_json(trig_raw, {}),
            "known_people_snapshot": str(known_snap or ""),
            "attempt1": _safe_json(a1_raw, {}),
            "attempt2": _safe_json(a2_raw, {}),
            "failure_reasons": _safe_json(fail_raw, []),
            "created_at": str(created_at or ""),
            "context": load_thread_with_chain_context(conn, str(tid)),
        })
    conn.close()
    return out


def format_escalations_for_supervisor(
    chat_id: str,
    escalations: List[Dict[str, Any]],
    progress_summary: Optional[Dict[str, Any]] = None,
    max_batch: int = 8,
) -> str:
    """Format pending escalations (capped to max_batch) for the watchdog-supervisor System-2 agent."""
    total_pending = len(escalations)
    shown = escalations[: max(1, int(max_batch))]
    lines: List[str] = [
        "STATUS: ESCALATION_REQUIRED",
        f"CHAT_ID: {chat_id}",
        f"PENDING_ESCALATIONS: {total_pending} (SHOWING {len(shown)} IN THIS BATCH)",
    ]
    if progress_summary:
        lines.append(f"PROGRESS: {json.dumps(progress_summary, ensure_ascii=False)}")
    lines.append(
        "INSTRUCTIONS FOR WATCHDOG-SUPERVISOR:\n"
        "- Decide ONLY from the isolated thread dialogue + multi-part chain summary below.\n"
        "- Do NOT search or read any other threads in the database.\n"
        "- Resolve EVERY escalation printed below via `--resolve-watchdog-escalation <ID> --resolution '<JSON>'` "
        "(or `--no-findings`), then rotate if shift quota is reached or resume `--run-entity-watchdog --pause-on-escalation --defer-staging`."
    )
    for esc in shown:
        lines.append("=" * 72)
        lines.append(
            f"ESCALATION #{esc['escalation_id']} | PROCESS {esc['process_type']} | THREAD {esc['thread_id']}"
        )
        lines.append(f"System-1 Trigger Scores: {json.dumps(esc['trigger_scores'], ensure_ascii=False)}")
        lines.append(f"Failure Reasons (after Attempt 2): {json.dumps(esc['failure_reasons'], ensure_ascii=False)}")
        lines.append(f"Attempt 1 Extraction: {json.dumps(esc['attempt1'], ensure_ascii=False)}")
        lines.append(f"Attempt 2 Extraction: {json.dumps(esc['attempt2'], ensure_ascii=False)}")
        if esc["process_type"] == "A":
            if esc.get("known_people_snapshot"):
                lines.append(f"KNOWN PEOPLE SO FAR:\n{esc['known_people_snapshot']}")
            lines.append(
                "Expected resolution JSON for Process A (local extraction from THIS thread only — online merge runs chronologically afterwards):\n"
                '{"new_people":[{"name":"...","role":"...","attributes":["..."],"msg_id":123}],'
                '"notes":"..."}'
            )
        else:
            lines.append(
                "Expected resolution JSON for Process B:\n"
                '{"standalone_identifiers":[{"label":"...","kind":"descriptor|title|relational|other","msg_id":123}],'
                '"notes":"..."}'
            )
        lines.append("--- ISOLATED THREAD CONTEXT ---")
        lines.append(esc["context"] or "(Thread context unavailable)")
        lines.append(
            f"CLI: python3 .agents/scripts/query_chat.py -C {chat_id} "
            f"--resolve-watchdog-escalation {esc['escalation_id']} --resolution '<JSON>' "
            f"(or add --no-findings if nothing valid should be recorded)"
        )
    lines.append("=" * 72)
    lines.append(
        f"RESUME COMMAND: python3 .agents/scripts/query_chat.py -C {chat_id} "
        "--run-entity-watchdog --pause-on-escalation --defer-staging"
    )
    return "\n".join(lines)


def _load_json_payload(raw: Optional[str]) -> Dict[str, Any]:
    if not raw or not str(raw).strip():
        return {}
    text = str(raw).strip()
    if os.path.exists(text):
        with open(text, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Resolution payload must be a JSON object.")
    return data


def _upsert_attr_evidence(
    conn: sqlite3.Connection,
    chat_id: str,
    person_nk: str,
    attr_text: str,
    thread_id: str,
    msg_id: Optional[int],
    source_stage: str,
    now_iso: str,
) -> None:
    anorm = normalize_label(attr_text)
    if not person_nk or not anorm:
        return
    conn.execute(
        "INSERT INTO watchdog_attribute_evidence "
        "(chat_id, person_norm_key, attribute_text, attribute_norm, thread_id, msg_id, "
        "source_stage, audit_status, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?) "
        "ON CONFLICT(chat_id, person_norm_key, attribute_norm, thread_id) DO UPDATE SET "
        "msg_id = COALESCE(excluded.msg_id, watchdog_attribute_evidence.msg_id), "
        "updated_at = excluded.updated_at;",
        (chat_id, person_nk, attr_text.strip(), anorm, thread_id, msg_id, source_stage, now_iso, now_iso),
    )


def resolve_watchdog_escalation(
    db_path: str,
    chat_id: str,
    escalation_id: int,
    resolution_raw: Optional[str] = None,
    no_findings: bool = False,
) -> Dict[str, Any]:
    """Commit System-2 supervisor decision for an escalated thread and mark scan progress done."""
    payload = {} if no_findings else _load_json_payload(resolution_raw)
    if not no_findings and not resolution_raw:
        raise ValueError("Provide --resolution '<JSON>' or pass --no-findings.")

    conn = connect_wal(db_path)
    ensure_watchdog_v2_tables(conn)
    row = conn.execute(
        "SELECT process_type, thread_id, status FROM watchdog_escalations "
        "WHERE escalation_id = ? AND chat_id = ? LIMIT 1;",
        (int(escalation_id), chat_id),
    ).fetchone()
    if not row:
        conn.close()
        raise ValueError(f"Escalation #{escalation_id} not found for chat '{chat_id}'.")
    ptype, tid, status = str(row[0]), str(row[1]), str(row[2])
    if status != "pending":
        conn.close()
        raise ValueError(f"Escalation #{escalation_id} is already '{status}'.")

    thread_msgs = load_thread_messages(conn, chat_id, tid)
    t_row = conn.execute("SELECT anchor_message_id FROM threads WHERE thread_id = ? LIMIT 1;", (tid,)).fetchone()
    anchor_id = t_row[0] if t_row else None
    now_iso = datetime.now(timezone.utc).isoformat()
    applied = {"people_added": 0, "attr_updates": 0, "identifiers_added": 0}

    # Check if this Process A escalation belongs to the pre-Stream-A parallel preflight cache.
    # If so, commit the supervisor's local extraction into watchdog_preflight_cache ('resolved_s2')
    # so chronological Stream A runs Online Merge + System 3 in exact thread order (1 -> N).
    preflight_escalated = False
    if ptype == "A":
        pf_row = conn.execute(
            "SELECT verified_a_status FROM watchdog_preflight_cache WHERE chat_id = ? AND thread_id = ? LIMIT 1;",
            (chat_id, tid),
        ).fetchone()
        preflight_escalated = bool(pf_row and str(pf_row[0] or "") == "escalated")

    if ptype == "A" and preflight_escalated:
        verified_local: List[Dict[str, Any]] = []
        if not no_findings:
            raw_items = list(payload.get("mentioned_people") or []) + list(payload.get("new_people") or [])
            for p in raw_items:
                if not isinstance(p, dict) or not str(p.get("name") or "").strip():
                    continue
                pname = str(p["name"]).strip()
                prole = str(p.get("role") or "").strip()
                raw_attrs = p.get("attributes") if isinstance(p.get("attributes"), list) else p.get("descriptors")
                pattrs = (
                    [str(a).strip() for a in raw_attrs if str(a).strip()]
                    if isinstance(raw_attrs, list)
                    else [a.strip() for a in str(raw_attrs or "").split(";") if a.strip()]
                )
                mid = resolve_evidence_msg_id(thread_msgs, p.get("msg_id"), [pname, *pattrs], fallback_msg_id=anchor_id)
                verified_local.append({
                    "name": pname,
                    "role": prole,
                    "attributes": pattrs,
                    "msg_id": mid or 0,
                    "system1_prob": 1.0,
                    "attr_probs": {a: 1.0 for a in pattrs},
                })
                applied["people_added"] += 1
            for u in payload.get("attribute_updates") or []:
                if not isinstance(u, dict) or not str(u.get("target_name") or "").strip():
                    continue
                tname = str(u["target_name"]).strip()
                nattrs = [str(a).strip() for a in (u.get("new_attributes") or []) if str(a).strip()]
                if not nattrs:
                    continue
                mid = resolve_evidence_msg_id(thread_msgs, u.get("msg_id"), [tname, *nattrs], fallback_msg_id=anchor_id)
                verified_local.append({
                    "name": tname,
                    "role": "",
                    "attributes": nattrs,
                    "msg_id": mid or 0,
                    "system1_prob": 1.0,
                    "attr_probs": {a: 1.0 for a in nattrs},
                })
                applied["attr_updates"] += 1
        conn.execute(
            "UPDATE watchdog_preflight_cache "
            "SET verified_a_json = ?, verified_a_status = 'resolved_s2', updated_at = ? "
            "WHERE chat_id = ? AND thread_id = ?;",
            (json.dumps(verified_local, ensure_ascii=False), now_iso, chat_id, tid),
        )
        notes = "no_findings" if no_findings else str(payload.get("notes") or "resolved_by_supervisor")
        conn.execute(
            "UPDATE watchdog_escalations SET status = 'resolved', resolution_notes = ?, resolved_at = ? "
            "WHERE escalation_id = ?;",
            (notes[:1000], now_iso, int(escalation_id)),
        )
        conn.commit()
        conn.close()
        return {
            "escalation_id": int(escalation_id),
            "process_type": ptype,
            "thread_id": tid,
            "status": "resolved",
            "deferred_to_stream_a": True,
            **applied,
        }

    if ptype == "A" and not no_findings:
        for p in payload.get("new_people") or []:
            if not isinstance(p, dict) or not str(p.get("name") or "").strip():
                continue
            pname = str(p["name"]).strip()
            prole = str(p.get("role") or "").strip()
            pattrs = [str(a).strip() for a in (p.get("attributes") or []) if str(a).strip()]
            nk = normalize_label(pname)
            if not nk:
                continue
            mid = resolve_evidence_msg_id(thread_msgs, p.get("msg_id"), [pname, *pattrs], fallback_msg_id=anchor_id)
            existing = conn.execute(
                "SELECT person_id, role, attributes_json, seen_threads_json FROM watchdog_extracted_people "
                "WHERE chat_id = ? AND norm_key = ? LIMIT 1;",
                (chat_id, nk),
            ).fetchone()
            if existing:
                pid, old_role, old_attrs_raw, old_tids_raw = existing
                m_attrs = merge_unique_str_list(load_json_list(old_attrs_raw), pattrs)
                m_tids = merge_unique_str_list(load_json_list(old_tids_raw), [tid])
                f_role = old_role if (old_role and len(old_role) >= len(prole)) else (prole or old_role)
                conn.execute(
                    "UPDATE watchdog_extracted_people SET role = ?, attributes_json = ?, seen_threads_json = ?, updated_at = ? "
                    "WHERE person_id = ?;",
                    (f_role, json.dumps(m_attrs, ensure_ascii=False), json.dumps(m_tids, ensure_ascii=False), now_iso, pid),
                )
            else:
                conn.execute(
                    "INSERT INTO watchdog_extracted_people "
                    "(chat_id, name_or_alias, norm_key, role, attributes_json, first_thread_id, seen_threads_json, "
                    "first_msg_id, status, audit_status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'raw', 'pending', ?, ?);",
                    (
                        chat_id, pname, nk, prole,
                        json.dumps(merge_unique_str_list([], pattrs), ensure_ascii=False),
                        tid, json.dumps([tid], ensure_ascii=False), mid, now_iso, now_iso,
                    ),
                )
            for attr in pattrs:
                amid = resolve_evidence_msg_id(thread_msgs, p.get("msg_id"), [attr, pname], fallback_msg_id=mid)
                _upsert_attr_evidence(conn, chat_id, nk, attr, tid, amid, "supervisor_escalation", now_iso)
            applied["people_added"] += 1

        for u in payload.get("attribute_updates") or []:
            if not isinstance(u, dict) or not str(u.get("target_name") or "").strip():
                continue
            tname = str(u["target_name"]).strip()
            nk = normalize_label(tname)
            nattrs = [str(a).strip() for a in (u.get("new_attributes") or []) if str(a).strip()]
            if not nk or not nattrs:
                continue
            existing = conn.execute(
                "SELECT person_id, attributes_json, seen_threads_json FROM watchdog_extracted_people "
                "WHERE chat_id = ? AND norm_key = ? LIMIT 1;",
                (chat_id, nk),
            ).fetchone()
            if existing:
                pid, old_attrs_raw, old_tids_raw = existing
                m_attrs = merge_unique_str_list(load_json_list(old_attrs_raw), nattrs)
                m_tids = merge_unique_str_list(load_json_list(old_tids_raw), [tid])
                conn.execute(
                    "UPDATE watchdog_extracted_people SET attributes_json = ?, seen_threads_json = ?, updated_at = ? "
                    "WHERE person_id = ?;",
                    (json.dumps(m_attrs, ensure_ascii=False), json.dumps(m_tids, ensure_ascii=False), now_iso, pid),
                )
            for attr in nattrs:
                amid = resolve_evidence_msg_id(thread_msgs, u.get("msg_id"), [attr, tname], fallback_msg_id=anchor_id)
                _upsert_attr_evidence(conn, chat_id, nk, attr, tid, amid, "supervisor_escalation", now_iso)
            applied["attr_updates"] += 1

    if ptype == "B" and not no_findings:
        for item in payload.get("standalone_identifiers") or []:
            if not isinstance(item, dict) or not str(item.get("label") or "").strip():
                continue
            label = str(item["label"]).strip()
            inorm = normalize_label(label)
            if not inorm or len(inorm) < 2:
                continue
            kind = str(item.get("kind") or "descriptor").strip().lower()
            if kind not in ("descriptor", "title", "relational", "other"):
                kind = "descriptor"
            mid = resolve_evidence_msg_id(thread_msgs, item.get("msg_id"), [label], fallback_msg_id=anchor_id)
            ex = conn.execute(
                "SELECT thread_ids_json, mention_count FROM watchdog_identifiers WHERE chat_id = ? AND identifier_norm = ?;",
                (chat_id, inorm),
            ).fetchone()
            if ex:
                tids = merge_unique_str_list(load_json_list(ex[0]), [tid])
                cnt = int(ex[1] or 0) + 1
                conn.execute(
                    "UPDATE watchdog_identifiers SET thread_ids_json = ?, mention_count = ?, updated_at = ? "
                    "WHERE chat_id = ? AND identifier_norm = ?;",
                    (json.dumps(tids, ensure_ascii=False), cnt, now_iso, chat_id, inorm),
                )
            else:
                conn.execute(
                    "INSERT INTO watchdog_identifiers "
                    "(chat_id, identifier_norm, display_label, kind, thread_ids_json, mention_count, audit_status, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 1, 'pending', ?);",
                    (chat_id, inorm, label, kind, json.dumps([tid], ensure_ascii=False), now_iso),
                )
            conn.execute(
                "INSERT INTO watchdog_identifier_evidence "
                "(chat_id, identifier_norm, display_label, thread_id, msg_id, source_stage, audit_status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'supervisor_escalation', 'pending', ?, ?) "
                "ON CONFLICT(chat_id, identifier_norm, thread_id) DO UPDATE SET "
                "msg_id = COALESCE(excluded.msg_id, watchdog_identifier_evidence.msg_id), updated_at = excluded.updated_at;",
                (chat_id, inorm, label, tid, mid, now_iso, now_iso),
            )
            applied["identifiers_added"] += 1

    col = "process_a_done" if ptype == "A" else "process_b_done"
    conn.execute(
        f"INSERT INTO watchdog_scan_progress (chat_id, thread_id, process_a_done, process_b_done, updated_at) "
        f"VALUES (?, ?, ?, ?, ?) "
        f"ON CONFLICT(chat_id, thread_id) DO UPDATE SET {col} = 1, updated_at = excluded.updated_at;",
        (chat_id, tid, 1 if ptype == "A" else 0, 1 if ptype == "B" else 0, now_iso),
    )
    notes = "no_findings" if no_findings else str(payload.get("notes") or "resolved_by_supervisor")
    conn.execute(
        "UPDATE watchdog_escalations SET status = 'resolved', resolution_notes = ?, resolved_at = ? "
        "WHERE escalation_id = ?;",
        (notes[:1000], now_iso, int(escalation_id)),
    )
    conn.commit()
    conn.close()
    return {
        "escalation_id": int(escalation_id),
        "process_type": ptype,
        "thread_id": tid,
        "status": "resolved",
        **applied,
    }
