"""SQLite storage and input collection helpers for Subject Master Brief."""

import json
import sqlite3
from typing import Any, Dict, List, Optional

from common.scope import (
    build_scoped_chat_key,
    discover_chats_for_subject,
    get_chat_labels,
    is_all_chats_token,
    normalize_subject_slug,
)
from .entities import ensure_entities_tables, register_entity
from .participant_grounding import get_chat_participants


def ensure_metadata_table(conn: sqlite3.Connection) -> None:
    """Create the key-value metadata table if it does not exist."""
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """
    )
    conn.commit()


def brief_meta_key(chat_id: str, subject: Optional[str] = None) -> str:
    """Return metadata key scoped by chat_id and optional normalized subject slug."""
    slug = normalize_subject_slug(subject)
    return f"subject_brief_meta:{chat_id}:{slug}" if slug else f"subject_brief_meta:{chat_id}"


def get_brief_metadata(conn: sqlite3.Connection, chat_id: str, subject: Optional[str] = None) -> Dict[str, Any]:
    """Read stored Subject Master Brief metadata JSON for a chat (and optional subject)."""
    ensure_metadata_table(conn)
    cur = conn.cursor()
    cur.execute("SELECT value FROM metadata WHERE key = ?;", (brief_meta_key(chat_id, subject),))
    row = cur.fetchone()
    if not row or not row[0]:
        return {}
    try:
        data = json.loads(row[0])
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def save_brief_metadata(conn: sqlite3.Connection, chat_id: str, meta: Dict[str, Any], subject: Optional[str] = None) -> None:
    """Persist Subject Master Brief metadata JSON into metadata table."""
    ensure_metadata_table(conn)
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?);",
        (brief_meta_key(chat_id, subject), json.dumps(meta, ensure_ascii=False)),
    )
    conn.commit()


def table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?;", (table_name,))
    return cur.fetchone() is not None


def brief_text_key(chat_id: str, subject: Optional[str] = None) -> str:
    """Return metadata key for stored cross-chat Subject Master Brief text."""
    slug = normalize_subject_slug(subject)
    return f"subject_brief_text:{chat_id}:{slug}" if slug else f"subject_brief_text:{chat_id}"


def get_brief_text(conn: sqlite3.Connection, chat_id: str, subject: Optional[str] = None) -> str:
    """Read stored cross-chat Subject Master Brief text from metadata table."""
    ensure_metadata_table(conn)
    cur = conn.cursor()
    cur.execute("SELECT value FROM metadata WHERE key = ?;", (brief_text_key(chat_id, subject),))
    row = cur.fetchone()
    return str(row[0]) if row and row[0] else ""


def save_brief_text(conn: sqlite3.Connection, chat_id: str, text: str, subject: Optional[str] = None) -> None:
    """Persist cross-chat Subject Master Brief text into metadata table."""
    ensure_metadata_table(conn)
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?);",
        (brief_text_key(chat_id, subject), text),
    )
    conn.commit()


def count_facts(conn: sqlite3.Connection, chat_id: str, subject: Optional[str] = None) -> int:
    if not table_exists(conn, "discovered_facts"):
        return 0
    cur = conn.cursor()
    if is_all_chats_token(chat_id) and subject and str(subject).strip():
        cids = discover_chats_for_subject(conn, str(subject).strip())
        if not cids:
            return 0
        placeholders = ",".join("?" for _ in cids)
        cur.execute(
            f"SELECT count(*) FROM discovered_facts WHERE chat_id IN ({placeholders}) AND lower(coalesce(subject, '')) = lower(?);",
            cids + [str(subject).strip()],
        )
        return int(cur.fetchone()[0])
    if subject and str(subject).strip():
        cur.execute(
            "SELECT count(*) FROM discovered_facts WHERE chat_id = ? AND lower(coalesce(subject, '')) = lower(?);",
            (chat_id, str(subject).strip()),
        )
    else:
        cur.execute("SELECT count(*) FROM discovered_facts WHERE chat_id = ?;", (chat_id,))
    return int(cur.fetchone()[0])


def fetch_participant_rows(
    conn: sqlite3.Connection,
    chat_id: str,
    subject: Optional[str] = None,
) -> Dict[str, Optional[Dict[str, Any]]]:
    ensure_entities_tables(conn)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        """
        SELECT entity_id, name_or_alias, verified_role, associated_descriptors, notes, updated_at
        FROM chat_entities
        WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected';
        """,
        (chat_id,),
    )
    all_rows = [dict(r) for r in cur.fetchall()]
    out: Dict[str, Optional[Dict[str, Any]]] = {"subject": None, "interlocutor": None, "dyad": None}

    subj_clean = str(subject).strip().lower() if subject and str(subject).strip() else ""
    if subj_clean:
        for item in all_rows:
            if (item["name_or_alias"] or "").strip().lower() == subj_clean or (item["entity_id"] or "").strip().lower() == subj_clean:
                out["subject"] = item
                break
        subj_eid = out["subject"]["entity_id"] if out["subject"] else None
        for item in all_rows:
            role = (item["verified_role"] or "").strip().lower()
            if role in ("chat subject", "primary interlocutor") and item["entity_id"] != subj_eid and out["interlocutor"] is None:
                out["interlocutor"] = item
            elif role == "primary interlocutor dyad" and out["dyad"] is None:
                out["dyad"] = item
        return out

    for item in all_rows:
        role = (item["verified_role"] or "").strip().lower()
        if role == "chat subject" and out["subject"] is None:
            out["subject"] = item
        elif role == "primary interlocutor" and out["interlocutor"] is None:
            out["interlocutor"] = item
        elif role == "primary interlocutor dyad" and out["dyad"] is None:
            out["dyad"] = item
    return out


def ensure_subject_entity(db_path: str, chat_id: str, subject: Optional[str] = None) -> str:
    conn = sqlite3.connect(db_path)
    try:
        participants = fetch_participant_rows(conn, chat_id, subject=subject)
        if participants["subject"]:
            return str(participants["subject"]["entity_id"])
        has_existing_subj = fetch_participant_rows(conn, chat_id, subject=None)["subject"] is not None
        if subject and str(subject).strip():
            subject_name = str(subject).strip()
            role = "Chat Participant" if has_existing_subj else "Chat Subject"
        else:
            inferred = get_chat_participants(conn, chat_id)
            subject_name = inferred.get("subject") or chat_id
            role = "Chat Subject"
    finally:
        conn.close()

    res = register_entity(
        db_path=db_path,
        chat_id=chat_id,
        name_or_alias=subject_name,
        verified_role=role,
        confidence="verified",
    )
    return str(res["entity_id"])


def collect_brief_inputs(db_path: str, chat_id: str, subject: Optional[str] = None) -> Dict[str, Any]:
    """Gather lightweight SQLite inputs (notes, sphere conclusions, fact summaries, cast) without quotes."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        if is_all_chats_token(chat_id) and subject and str(subject).strip():
            cids = discover_chats_for_subject(conn, str(subject).strip())
            labels = get_chat_labels(conn, cids)
            stored_text = get_brief_text(conn, "all", subject=subject)
            subj_notes_parts: List[str] = [stored_text] if stored_text else []
            sphere_conclusions: List[Dict[str, str]] = []
            fact_summaries: List[Dict[str, str]] = []
            third_parties: List[Dict[str, str]] = []
            seen_tp: set = set()
            cur = conn.cursor()
            for cid in cids:
                lbl = labels.get(cid, cid)
                p = fetch_participant_rows(conn, cid, subject=subject)
                if not stored_text and p["subject"] and (p["subject"].get("notes") or "").strip():
                    subj_notes_parts.append(f"[{lbl}] {p['subject']['notes'].strip()}")
                scoped_cid = build_scoped_chat_key(cid, subject)
                if table_exists(conn, "life_spheres_checklist"):
                    cur.execute(
                        "SELECT sphere_id, category, sub_item, evidence_summary FROM life_spheres_checklist "
                        "WHERE chat_id = ? AND status = 'completed' AND TRIM(COALESCE(evidence_summary, '')) != '' "
                        "ORDER BY sphere_id ASC, item_id ASC;",
                        (scoped_cid,),
                    )
                    for r in cur.fetchall():
                        d = dict(r)
                        d["evidence_summary"] = f"[{lbl}] {d['evidence_summary']}"
                        sphere_conclusions.append(d)
                if table_exists(conn, "discovered_facts"):
                    cur.execute(
                        "SELECT COALESCE(category, 'general') AS category, COALESCE(sphere_id, '') AS sphere_id, fact_summary "
                        "FROM discovered_facts WHERE chat_id = ? AND lower(coalesce(subject, '')) = lower(?) "
                        "AND TRIM(COALESCE(fact_summary, '')) != '' ORDER BY fact_id ASC;",
                        (cid, str(subject).strip()),
                    )
                    for r in cur.fetchall():
                        d = dict(r)
                        d["fact_summary"] = f"[{lbl}] {d['fact_summary']}"
                        fact_summaries.append(d)
                cur.execute(
                    "SELECT name_or_alias, COALESCE(verified_role, 'unknown') AS verified_role FROM chat_entities "
                    "WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected' "
                    "AND LOWER(COALESCE(verified_role, '')) NOT IN ('chat subject', 'primary interlocutor', 'primary interlocutor dyad', 'chat participant') "
                    "ORDER BY name_or_alias COLLATE NOCASE ASC;",
                    (cid,),
                )
                for r in cur.fetchall():
                    key = (r["name_or_alias"].lower(), r["verified_role"].lower())
                    if key not in seen_tp:
                        seen_tp.add(key)
                        third_parties.append(dict(r))
            participants = {
                "subject": {"entity_id": "subject_all", "name_or_alias": subject, "notes": "\n".join(subj_notes_parts)},
                "interlocutor": None,
                "dyad": None,
            }
            meta = get_brief_metadata(conn, "all", subject=subject)
            return {
                "chat_id": "all",
                "source_chats": cids,
                "participants": participants,
                "sphere_conclusions": sphere_conclusions,
                "fact_summaries": fact_summaries,
                "third_parties": third_parties,
                "metadata": meta,
            }

        scoped_cid = build_scoped_chat_key(chat_id, subject)
        participants = fetch_participant_rows(conn, chat_id, subject=subject)
        cur = conn.cursor()

        sphere_conclusions: List[Dict[str, str]] = []
        if table_exists(conn, "life_spheres_checklist"):
            cur.execute(
                """
                SELECT sphere_id, category, sub_item, evidence_summary
                FROM life_spheres_checklist
                WHERE chat_id = ? AND status = 'completed' AND TRIM(COALESCE(evidence_summary, '')) != ''
                ORDER BY sphere_id ASC, item_id ASC;
                """,
                (scoped_cid,),
            )
            sphere_conclusions = [dict(r) for r in cur.fetchall()]

        fact_summaries: List[Dict[str, str]] = []
        if table_exists(conn, "discovered_facts"):
            if subject and str(subject).strip():
                cur.execute(
                    """
                    SELECT COALESCE(category, 'general') AS category,
                           COALESCE(sphere_id, '') AS sphere_id,
                           fact_summary
                    FROM discovered_facts
                    WHERE chat_id = ? AND lower(coalesce(subject, '')) = lower(?)
                      AND TRIM(COALESCE(fact_summary, '')) != ''
                    ORDER BY fact_id ASC;
                    """,
                    (chat_id, str(subject).strip()),
                )
            else:
                cur.execute(
                    """
                    SELECT COALESCE(category, 'general') AS category,
                           COALESCE(sphere_id, '') AS sphere_id,
                           fact_summary
                    FROM discovered_facts
                    WHERE chat_id = ? AND TRIM(COALESCE(fact_summary, '')) != ''
                    ORDER BY fact_id ASC;
                    """,
                    (chat_id,),
                )
            fact_summaries = [dict(r) for r in cur.fetchall()]

        cur.execute(
            """
            SELECT name_or_alias, COALESCE(verified_role, 'unknown') AS verified_role
            FROM chat_entities
            WHERE chat_id = ?
              AND LOWER(COALESCE(confidence, '')) != 'rejected'
              AND LOWER(COALESCE(verified_role, '')) NOT IN ('chat subject', 'primary interlocutor', 'primary interlocutor dyad', 'chat participant')
            ORDER BY name_or_alias COLLATE NOCASE ASC;
            """,
            (chat_id,),
        )
        third_parties = [dict(r) for r in cur.fetchall()]
        meta = get_brief_metadata(conn, chat_id, subject=subject)
    finally:
        conn.close()

    return {
        "chat_id": chat_id,
        "participants": participants,
        "sphere_conclusions": sphere_conclusions,
        "fact_summaries": fact_summaries,
        "third_parties": third_parties,
        "metadata": meta,
    }
