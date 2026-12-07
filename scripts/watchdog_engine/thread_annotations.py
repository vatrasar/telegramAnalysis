"""Thread-level identifier resolution annotations for query_chat and entity_briefs."""

import json
import sqlite3
from typing import Any, Dict, List, Optional


def get_thread_resolutions(
    conn: sqlite3.Connection,
    chat_id: Optional[str],
    thread_id: str,
) -> List[Dict[str, Any]]:
    """Fetch all identifier resolutions for a thread, returning [] if table is absent."""
    cur = conn.cursor()
    cur.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_identifier_resolutions';"
    )
    if cur.fetchone()[0] == 0:
        return []

    sql = (
        "SELECT r.identifier, r.candidate_entity_ids_json, r.status, r.resolved_entity_id, "
        "r.confidence, r.resolved_by, r.notes, ce.name_or_alias "
        "FROM thread_identifier_resolutions r "
        "LEFT JOIN chat_entities ce ON r.chat_id = ce.chat_id AND r.resolved_entity_id = ce.entity_id "
        "WHERE r.thread_id = ?"
    )
    params: List[Any] = [thread_id]
    if chat_id:
        sql += " AND r.chat_id = ?"
        params.append(chat_id)
    sql += " ORDER BY r.identifier COLLATE NOCASE ASC;"
    cur.execute(sql, params)
    rows = cur.fetchall()
    if not rows:
        return []

    # Map candidate entity IDs to readable names
    ent_names: Dict[str, str] = {}
    if chat_id:
        cur.execute("SELECT entity_id, name_or_alias FROM chat_entities WHERE chat_id = ?;", (chat_id,))
    else:
        cur.execute("SELECT entity_id, name_or_alias FROM chat_entities;")
    for eid, ename in cur.fetchall():
        ent_names[eid] = ename

    out: List[Dict[str, Any]] = []
    for ident, cand_raw, status, res_eid, conf, res_by, notes, res_name in rows:
        try:
            cand_ids = json.loads(cand_raw) if cand_raw else []
        except Exception:
            cand_ids = []
        cand_names = [ent_names.get(eid, eid) for eid in cand_ids]
        out.append({
            "identifier": ident,
            "candidate_entity_ids": cand_ids,
            "candidate_names": cand_names,
            "status": status,
            "resolved_entity_id": res_eid,
            "resolved_name": res_name or (ent_names.get(res_eid, res_eid) if res_eid else None),
            "confidence": float(conf or 0.0),
            "resolved_by": res_by or "",
            "notes": notes or "",
        })
    return out


def format_thread_entity_header(
    resolutions: Optional[List[Dict[str, Any]]],
    indent: str = "",
) -> Optional[str]:
    """Format compact inline header showing resolved, NPC-excluded, or ambiguous identifiers."""
    if not resolutions:
        return None
    lines: List[str] = []
    for r in resolutions:
        ident = r["identifier"]
        status = r["status"]
        cands = ", ".join(r.get("candidate_names") or r.get("candidate_entity_ids") or [])
        if status == "resolved":
            target = r.get("resolved_name") or r.get("resolved_entity_id") or "unknown"
            by = r.get("resolved_by") or "system1"
            conf = r.get("confidence", 0.0)
            lines.append(f'{indent}🏷️ ENTITY MAP: "{ident}" -> {target} ({by}, P={conf:.2f})')
        elif status == "neither_npc":
            lines.append(
                f'{indent}🏷️ ENTITY MAP: "{ident}" -> NEITHER [{cands}] (incidental NPC — do NOT attribute)'
            )
        elif status == "multiple":
            lines.append(
                f'{indent}⚠️ MULTI-ENTITY THREAD: "{ident}" -> MULTIPLE candidates [{cands}] in thread — verify per message'
            )
        else:
            lines.append(
                f'{indent}⚠️ AMBIGUOUS REFERENCE: "{ident}" -> UNRESOLVED between [{cands}] '
                "(DO NOT attribute facts/traits without explicit proof!)"
            )
    return "\n".join(lines) if lines else None


def get_entity_confusable_labels(conn: sqlite3.Connection, chat_id: str) -> Dict[str, List[str]]:
    """Return {entity_id: [confusable_label, ...]} from POLYSEMOUS_K_GT_1 descriptors and resolutions."""
    mapping: Dict[str, List[str]] = {}

    def _add(eid: str, label: str) -> None:
        if not eid or not label:
            return
        lst = mapping.setdefault(eid, [])
        if label not in lst:
            lst.append(label)

    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='chat_descriptors';")
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT descriptor, mapped_entity_ids FROM chat_descriptors "
            "WHERE chat_id = ? AND cardinality = 'POLYSEMOUS_K_GT_1';",
            (chat_id,),
        )
        for desc, eids_csv in cur.fetchall():
            for eid in str(eids_csv or "").split(","):
                _add(eid.strip(), str(desc or "").strip())

    cur.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_identifier_resolutions';"
    )
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT identifier, candidate_entity_ids_json FROM thread_identifier_resolutions WHERE chat_id = ?;",
            (chat_id,),
        )
        for ident, cand_raw in cur.fetchall():
            try:
                cands = json.loads(cand_raw) if cand_raw else []
            except Exception:
                cands = []
            for eid in cands:
                _add(str(eid).strip(), str(ident or "").strip())

    return mapping
