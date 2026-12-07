"""Context-budgeted paginated hallucination audit packets & decision applier for Watchdog v2."""

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from query_engine.chain_context import get_chain_context

from .schema import (
    connect_wal,
    ensure_watchdog_v2_tables,
    load_json_list,
    load_thread_messages,
    merge_unique_str_list,
    normalize_label,
)


def _build_snippet_for_location(
    conn: sqlite3.Connection,
    chat_id: str,
    thread_id: str,
    msg_id: Optional[int],
    window: int = 3,
    max_msg_chars: int = 280,
) -> str:
    """Build a focused msg_id ± window snippet from messages, falling back to threads.dialogue_text."""
    msgs = load_thread_messages(conn, chat_id, thread_id)
    if not msgs:
        row = conn.execute("SELECT dialogue_text FROM threads WHERE thread_id = ? LIMIT 1;", (thread_id,)).fetchone()
        return str(row[0] or "")[:900] if row else "(no dialogue)"

    target_idx = 0
    if msg_id is not None:
        for idx, m in enumerate(msgs):
            if int(m["id"]) == int(msg_id):
                target_idx = idx
                break

    lo = max(0, target_idx - window)
    hi = min(len(msgs), target_idx + window + 1)
    lines: List[str] = []
    t_row = conn.execute("SELECT anchor_message_id FROM threads WHERE thread_id = ? LIMIT 1;", (thread_id,)).fetchone()
    anchor_id = t_row[0] if t_row else None
    if lo == 0 and anchor_id and all(int(m["id"]) != int(anchor_id) for m in msgs):
        arow = conn.execute(
            "SELECT id, date, sender, text FROM messages WHERE chat_id = ? AND id = ? LIMIT 1;",
            (chat_id, int(anchor_id)),
        ).fetchone()
        if arow:
            lines.append(f"[Anchor #{arow[0]} | {str(arow[1] or '')[:16]}] {arow[2]}: {str(arow[3] or '')[:max_msg_chars]}")

    for m in msgs[lo:hi]:
        marker = ">>> " if (msg_id is not None and int(m["id"]) == int(msg_id)) else "    "
        txt = str(m["text"] or "").replace("\n", " ")[:max_msg_chars]
        lines.append(f"{marker}[#{m['id']} | {m['date'][:16]}] {m['sender']}: {txt}")
    return "\n".join(lines)


def _build_thread_summary_block(conn: sqlite3.Connection, thread_id: str) -> str:
    """Load thread summary_short plus multi-part chain summary when thread is partitioned."""
    parts: List[str] = []
    has_triage = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_triage';"
    ).fetchone()[0] > 0
    if has_triage:
        trow = conn.execute("SELECT summary_short FROM thread_triage WHERE thread_id = ? LIMIT 1;", (thread_id,)).fetchone()
        if trow and str(trow[0] or "").strip():
            parts.append(f"Thread summary: {str(trow[0]).strip()[:350]}")

    chain_ctx = get_chain_context(conn, thread_id)
    if chain_ctx.get("is_multi_part"):
        p_idx = int(chain_ctx.get("part_index", 1))
        p_cnt = int(chain_ctx.get("part_count", 1))
        c_sum = (
            chain_ctx.get("summary_map")
            if p_cnt >= 4 and chain_ctx.get("summary_map")
            else chain_ctx.get("summary_short")
        )
        if c_sum:
            parts.append(f"Multi-part chain (Part {p_idx}/{p_cnt}): {str(c_sum).strip()[:500]}")
    return " | ".join(parts)


def _render_group_text(chat_id: str, grp: Dict[str, Any]) -> str:
    lines: List[str] = []
    gtype = grp["group_type"]
    if gtype == "person":
        lines.append(
            f"[PERSON #{grp['person_id']}] {grp['name']} (role={grp['role'] or 'unspecified'}) "
            f"@ {grp['thread_id']} #{grp.get('msg_id') or '?'}"
        )
        if grp.get("summary"):
            lines.append(f"  Summary: {grp['summary']}")
        lines.append(grp["snippet"])
        for a in grp["attributes"]:
            lines.append(f"  - ATTR #{a['evidence_id']}: \"{a['attribute_text']}\" @ {a['thread_id']} #{a.get('msg_id') or '?'}")
            if a.get("thread_id") != grp["thread_id"] or a.get("msg_id") != grp.get("msg_id"):
                if a.get("summary"):
                    lines.append(f"    Summary: {a['summary']}")
                lines.append(a["snippet"])
    elif gtype == "known_person_attrs":
        lines.append(f"[KNOWN PERSON ATTRIBUTES] {grp['person_norm_key']}")
        for a in grp["attributes"]:
            lines.append(f"  - ATTR #{a['evidence_id']}: \"{a['attribute_text']}\" @ {a['thread_id']} #{a.get('msg_id') or '?'}")
            if a.get("summary"):
                lines.append(f"    Summary: {a['summary']}")
            lines.append(a["snippet"])
    else:
        lines.append(f"[IDENTIFIER] \"{grp['display_label']}\" (norm={grp['identifier_norm']}, kind={grp['kind']})")
        for ev in grp["occurrences"]:
            lines.append(f"  - Occurrence #{ev['evidence_id']} @ {ev['thread_id']} #{ev.get('msg_id') or '?'}")
            if ev.get("summary"):
                lines.append(f"    Summary: {ev['summary']}")
            lines.append(ev["snippet"])
    lines.append(f"  (Escalate full thread if ambiguous: python3 .agents/scripts/query_chat.py -C {chat_id} -t {grp['escalation_thread_id']})")
    return "\n".join(lines)


def _collect_pending_groups(conn: sqlite3.Connection, chat_id: str) -> List[Dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        "SELECT person_id, name_or_alias, norm_key, role, first_thread_id, first_msg_id "
        "FROM watchdog_extracted_people "
        "WHERE chat_id = ? AND status = 'raw' AND COALESCE(audit_status, 'pending') = 'pending' "
        "ORDER BY person_id ASC;",
        (chat_id,),
    )
    people_rows = cur.fetchall()

    cur.execute(
        "SELECT evidence_id, person_norm_key, attribute_text, thread_id, msg_id "
        "FROM watchdog_attribute_evidence WHERE chat_id = ? AND audit_status = 'pending' "
        "ORDER BY evidence_id ASC;",
        (chat_id,),
    )
    attrs_by_person: Dict[str, List[Dict[str, Any]]] = {}
    for eid, pnk, atext, tid, mid in cur.fetchall():
        attrs_by_person.setdefault(str(pnk), []).append({
            "evidence_id": int(eid),
            "attribute_text": str(atext),
            "thread_id": str(tid),
            "msg_id": mid,
            "summary": _build_thread_summary_block(conn, str(tid)),
            "snippet": _build_snippet_for_location(conn, chat_id, str(tid), mid),
        })

    groups: List[Dict[str, Any]] = []
    covered_pnks = set()
    for pid, name, nk, role, first_tid, first_mid in people_rows:
        pnk = str(nk or normalize_label(name))
        covered_pnks.add(pnk)
        tid = str(first_tid or "")
        grp = {
            "group_type": "person",
            "person_id": int(pid),
            "name": str(name),
            "norm_key": pnk,
            "role": str(role or ""),
            "thread_id": tid,
            "msg_id": first_mid,
            "escalation_thread_id": tid,
            "summary": _build_thread_summary_block(conn, tid) if tid else "",
            "snippet": _build_snippet_for_location(conn, chat_id, tid, first_mid) if tid else "(no thread)",
            "attributes": attrs_by_person.get(pnk, []),
        }
        groups.append(grp)

    for pnk, alist in attrs_by_person.items():
        if pnk in covered_pnks or not alist:
            continue
        groups.append({
            "group_type": "known_person_attrs",
            "person_norm_key": pnk,
            "escalation_thread_id": alist[0]["thread_id"],
            "attributes": alist,
        })

    cur.execute(
        "SELECT identifier_norm, display_label, kind, thread_ids_json "
        "FROM watchdog_identifiers "
        "WHERE chat_id = ? AND COALESCE(audit_status, 'pending') = 'pending' "
        "ORDER BY identifier_norm ASC;",
        (chat_id,),
    )
    ident_rows = cur.fetchall()
    cur.execute(
        "SELECT evidence_id, identifier_norm, display_label, thread_id, msg_id "
        "FROM watchdog_identifier_evidence WHERE chat_id = ? AND audit_status = 'pending' "
        "ORDER BY evidence_id ASC;",
        (chat_id,),
    )
    ev_by_ident: Dict[str, List[Dict[str, Any]]] = {}
    for eid, inorm, dlabel, tid, mid in cur.fetchall():
        ev_by_ident.setdefault(str(inorm), []).append({
            "evidence_id": int(eid),
            "thread_id": str(tid),
            "msg_id": mid,
            "summary": _build_thread_summary_block(conn, str(tid)),
            "snippet": _build_snippet_for_location(conn, chat_id, str(tid), mid),
        })

    for inorm, dlabel, kind, tids_raw in ident_rows:
        occs = ev_by_ident.get(str(inorm), [])[:3]
        if not occs:
            tids = load_json_list(tids_raw)[:2]
            occs = [
                {
                    "evidence_id": 0,
                    "thread_id": t,
                    "msg_id": None,
                    "summary": _build_thread_summary_block(conn, t),
                    "snippet": _build_snippet_for_location(conn, chat_id, t, None),
                }
                for t in tids
            ]
        groups.append({
            "group_type": "identifier",
            "identifier_norm": str(inorm),
            "display_label": str(dlabel),
            "kind": str(kind or "descriptor"),
            "escalation_thread_id": occs[0]["thread_id"] if occs else "",
            "occurrences": occs,
        })
    return groups


def get_next_watchdog_audit_batch(
    db_path: str,
    chat_id: str,
    max_items: int = 8,
    max_chars: int = 12000,
) -> Dict[str, Any]:
    """Return the next context-budgeted batch of pending people, attributes, and identifiers."""
    conn = connect_wal(db_path)
    ensure_watchdog_v2_tables(conn)
    groups = _collect_pending_groups(conn, chat_id)
    total_pending = len(groups)

    selected: List[Dict[str, Any]] = []
    rendered_blocks: List[str] = []
    cur_chars = 0
    for grp in groups:
        block = _render_group_text(chat_id, grp)
        blen = len(block)
        if selected and (len(selected) >= max(1, int(max_items)) or cur_chars + blen > max(1000, int(max_chars))):
            break
        selected.append(grp)
        rendered_blocks.append(block)
        cur_chars += blen

    batch_person_ids = [g["person_id"] for g in selected if g["group_type"] == "person"]
    batch_attr_ids = [
        a["evidence_id"]
        for g in selected
        if g["group_type"] in ("person", "known_person_attrs")
        for a in g.get("attributes", [])
    ]
    batch_ident_norms = [g["identifier_norm"] for g in selected if g["group_type"] == "identifier"]
    remaining = max(0, total_pending - len(selected))
    conn.close()

    header = (
        f"=== WATCHDOG POST-SCAN AUDIT BATCH ({len(selected)}/{total_pending} groups, "
        f"remaining_after_batch={remaining}) [{chat_id}] ==="
    )
    footer = (
        "COMMIT TEMPLATE:\n"
        f"python3 .agents/scripts/query_chat.py -C {chat_id} --apply-watchdog-audit '{{"
        f"\"verified_person_ids\":{json.dumps(batch_person_ids)},"
        f"\"verified_attribute_ids\":{json.dumps(batch_attr_ids)},"
        f"\"verified_identifier_norms\":{json.dumps(batch_ident_norms)},"
        "\"drop_people\":[],\"drop_attributes\":[],\"reassign_attributes\":[],\"drop_identifiers\":[]}}'"
    )
    rendered_text = "\n\n".join([header, *rendered_blocks, footer]) if selected else f"{header}\n(No pending audit items.)"

    return {
        "chat_id": chat_id,
        "total_pending_groups": total_pending,
        "returned_groups": len(selected),
        "remaining_groups_after_batch": remaining,
        "batch_person_ids": batch_person_ids,
        "batch_attribute_ids": batch_attr_ids,
        "batch_identifier_norms": batch_ident_norms,
        "groups": selected,
        "rendered_text": rendered_text,
    }


def _parse_audit_payload(payload_raw: str) -> Dict[str, Any]:
    text = str(payload_raw or "").strip()
    if os.path.exists(text):
        with open(text, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("--apply-watchdog-audit payload must be a JSON object.")
    return data


def _extract_id(item: Any, key: str) -> Optional[int]:
    if isinstance(item, int):
        return item
    if isinstance(item, dict) and item.get(key) is not None:
        return int(item[key])
    return None


def apply_watchdog_audit_decision(
    db_path: str,
    chat_id: str,
    payload_raw: str,
) -> Dict[str, Any]:
    """Persist watchdog-auditor verdicts (verify, drop, reassign) atomically into SQLite."""
    data = _parse_audit_payload(payload_raw)
    conn = connect_wal(db_path)
    ensure_watchdog_v2_tables(conn)
    now_iso = datetime.now(timezone.utc).isoformat()
    counts = {"verified_people": 0, "verified_attrs": 0, "verified_idents": 0, "dropped_people": 0, "dropped_attrs": 0, "reassigned_attrs": 0, "dropped_idents": 0}

    for pid in data.get("verified_person_ids") or []:
        cur = conn.execute(
            "UPDATE watchdog_extracted_people SET audit_status = 'verified', updated_at = ? "
            "WHERE chat_id = ? AND person_id = ?;",
            (now_iso, chat_id, int(pid)),
        )
        counts["verified_people"] += cur.rowcount

    for eid in data.get("verified_attribute_ids") or []:
        cur = conn.execute(
            "UPDATE watchdog_attribute_evidence SET audit_status = 'verified', updated_at = ? "
            "WHERE chat_id = ? AND evidence_id = ?;",
            (now_iso, chat_id, int(eid)),
        )
        counts["verified_attrs"] += cur.rowcount

    for inorm in data.get("verified_identifier_norms") or []:
        nk = normalize_label(str(inorm))
        cur = conn.execute(
            "UPDATE watchdog_identifiers SET audit_status = 'verified', updated_at = ? "
            "WHERE chat_id = ? AND identifier_norm = ?;",
            (now_iso, chat_id, nk),
        )
        conn.execute(
            "UPDATE watchdog_identifier_evidence SET audit_status = 'verified', updated_at = ? "
            "WHERE chat_id = ? AND identifier_norm = ?;",
            (now_iso, chat_id, nk),
        )
        counts["verified_idents"] += cur.rowcount

    for item in data.get("drop_people") or []:
        pid = _extract_id(item, "person_id")
        if pid is None:
            continue
        row = conn.execute(
            "SELECT norm_key FROM watchdog_extracted_people WHERE chat_id = ? AND person_id = ?;",
            (chat_id, pid),
        ).fetchone()
        conn.execute(
            "UPDATE watchdog_extracted_people SET status = 'auditor_rejected', audit_status = 'rejected', updated_at = ? "
            "WHERE chat_id = ? AND person_id = ?;",
            (now_iso, chat_id, pid),
        )
        if row:
            conn.execute(
                "UPDATE watchdog_attribute_evidence SET audit_status = 'rejected', updated_at = ? "
                "WHERE chat_id = ? AND person_norm_key = ?;",
                (now_iso, chat_id, row[0]),
            )
        counts["dropped_people"] += 1

    for item in data.get("drop_attributes") or []:
        eid = _extract_id(item, "evidence_id")
        if eid is None:
            continue
        row = conn.execute(
            "SELECT person_norm_key, attribute_text FROM watchdog_attribute_evidence WHERE chat_id = ? AND evidence_id = ?;",
            (chat_id, eid),
        ).fetchone()
        conn.execute(
            "UPDATE watchdog_attribute_evidence SET audit_status = 'rejected', updated_at = ? "
            "WHERE chat_id = ? AND evidence_id = ?;",
            (now_iso, chat_id, eid),
        )
        if row:
            pnk, atext = row[0], str(row[1] or "").strip().lower()
            prow = conn.execute(
                "SELECT person_id, attributes_json FROM watchdog_extracted_people WHERE chat_id = ? AND norm_key = ?;",
                (chat_id, pnk),
            ).fetchone()
            if prow:
                kept = [a for a in load_json_list(prow[1]) if a.strip().lower() != atext]
                conn.execute(
                    "UPDATE watchdog_extracted_people SET attributes_json = ?, updated_at = ? WHERE person_id = ?;",
                    (json.dumps(kept, ensure_ascii=False), now_iso, prow[0]),
                )
        counts["dropped_attrs"] += 1

    for item in data.get("reassign_attributes") or []:
        if not isinstance(item, dict) or item.get("evidence_id") is None or not str(item.get("to_person") or "").strip():
            continue
        eid = int(item["evidence_id"])
        to_nk = normalize_label(str(item["to_person"]))
        row = conn.execute(
            "SELECT person_norm_key, attribute_text, attribute_norm, thread_id FROM watchdog_attribute_evidence "
            "WHERE chat_id = ? AND evidence_id = ?;",
            (chat_id, eid),
        ).fetchone()
        if not row or not to_nk:
            continue
        old_pnk, atext, anorm, tid = row
        # Remove from old person attributes_json
        old_p = conn.execute(
            "SELECT person_id, attributes_json FROM watchdog_extracted_people WHERE chat_id = ? AND norm_key = ?;",
            (chat_id, old_pnk),
        ).fetchone()
        if old_p:
            kept = [a for a in load_json_list(old_p[1]) if a.strip().lower() != str(atext).strip().lower()]
            conn.execute(
                "UPDATE watchdog_extracted_people SET attributes_json = ?, updated_at = ? WHERE person_id = ?;",
                (json.dumps(kept, ensure_ascii=False), now_iso, old_p[0]),
            )
        # Re-point evidence row (avoid UNIQUE collision if target already has this attr in same thread)
        dup = conn.execute(
            "SELECT evidence_id FROM watchdog_attribute_evidence "
            "WHERE chat_id = ? AND person_norm_key = ? AND attribute_norm = ? AND thread_id = ?;",
            (chat_id, to_nk, anorm, tid),
        ).fetchone()
        if dup and int(dup[0]) != eid:
            conn.execute("DELETE FROM watchdog_attribute_evidence WHERE evidence_id = ?;", (eid,))
            conn.execute(
                "UPDATE watchdog_attribute_evidence SET audit_status = 'verified', updated_at = ? WHERE evidence_id = ?;",
                (now_iso, int(dup[0])),
            )
        else:
            conn.execute(
                "UPDATE watchdog_attribute_evidence SET person_norm_key = ?, audit_status = 'verified', updated_at = ? "
                "WHERE evidence_id = ?;",
                (to_nk, now_iso, eid),
            )
        # Append to target person if present in watchdog_extracted_people
        new_p = conn.execute(
            "SELECT person_id, attributes_json FROM watchdog_extracted_people WHERE chat_id = ? AND norm_key = ?;",
            (chat_id, to_nk),
        ).fetchone()
        if new_p:
            merged = merge_unique_str_list(load_json_list(new_p[1]), [atext])
            conn.execute(
                "UPDATE watchdog_extracted_people SET attributes_json = ?, updated_at = ? WHERE person_id = ?;",
                (json.dumps(merged, ensure_ascii=False), now_iso, new_p[0]),
            )
        counts["reassigned_attrs"] += 1

    for item in data.get("drop_identifiers") or []:
        raw_id = item.get("identifier_norm") if isinstance(item, dict) else item
        nk = normalize_label(str(raw_id or ""))
        if not nk:
            continue
        conn.execute(
            "UPDATE watchdog_identifiers SET audit_status = 'rejected', updated_at = ? "
            "WHERE chat_id = ? AND identifier_norm = ?;",
            (now_iso, chat_id, nk),
        )
        conn.execute(
            "UPDATE watchdog_identifier_evidence SET audit_status = 'rejected', updated_at = ? "
            "WHERE chat_id = ? AND identifier_norm = ?;",
            (now_iso, chat_id, nk),
        )
        counts["dropped_idents"] += 1

    conn.commit()
    remaining = len(_collect_pending_groups(conn, chat_id))
    conn.close()
    return {"chat_id": chat_id, **counts, "remaining_pending_groups": remaining}
