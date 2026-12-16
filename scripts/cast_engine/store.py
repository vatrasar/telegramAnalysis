"""SQLite CRUD operations for cast_table_drafts staging table."""

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from common.scope import discover_chats_for_subject, is_all_chats_token, normalize_subject_slug
from query_engine.entities import ensure_entities_tables


def ensure_cast_table(conn: sqlite3.Connection) -> None:
    """Create or migrate cast_table_drafts table with subject-scoped composite PK."""
    ensure_entities_tables(conn)
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS cast_table_drafts (
        chat_id TEXT NOT NULL,
        subject TEXT NOT NULL DEFAULT '',
        entity_id TEXT NOT NULL,
        display_name TEXT NOT NULL,
        display_role_pl TEXT,
        status_text TEXT NOT NULL,
        motifs_text TEXT NOT NULL,
        evidence_msg_ids TEXT NOT NULL,
        verification_status TEXT NOT NULL DEFAULT 'pending',
        verification_notes TEXT,
        verified_at TEXT,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (chat_id, subject, entity_id),
        FOREIGN KEY (chat_id, entity_id) REFERENCES chat_entities(chat_id, entity_id)
    );
    """)
    cur.execute("PRAGMA table_info(cast_table_drafts);")
    cols = {c[1] for c in cur.fetchall()}
    if "subject" not in cols:
        cur.execute("""
        CREATE TABLE cast_table_drafts_new (
            chat_id TEXT NOT NULL,
            subject TEXT NOT NULL DEFAULT '',
            entity_id TEXT NOT NULL,
            display_name TEXT NOT NULL,
            display_role_pl TEXT,
            status_text TEXT NOT NULL,
            motifs_text TEXT NOT NULL,
            evidence_msg_ids TEXT NOT NULL,
            verification_status TEXT NOT NULL DEFAULT 'pending',
            verification_notes TEXT,
            verified_at TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (chat_id, subject, entity_id),
            FOREIGN KEY (chat_id, entity_id) REFERENCES chat_entities(chat_id, entity_id)
        );
        """)
        cur.execute("""
        INSERT INTO cast_table_drafts_new (
            chat_id, subject, entity_id, display_name, display_role_pl,
            status_text, motifs_text, evidence_msg_ids,
            verification_status, verification_notes, verified_at, updated_at
        )
        SELECT chat_id, '', entity_id, display_name, display_role_pl,
               status_text, motifs_text, evidence_msg_ids,
               verification_status, verification_notes, verified_at, updated_at
        FROM cast_table_drafts;
        """)
        cur.execute("DROP TABLE cast_table_drafts;")
        cur.execute("ALTER TABLE cast_table_drafts_new RENAME TO cast_table_drafts;")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_cast_drafts_chat_status "
        "ON cast_table_drafts(chat_id, subject, verification_status);"
    )
    conn.commit()


_CAST_PARTICIPANT_ROLES = {"chat subject", "primary interlocutor", "chat participant"}


def _is_participant_entity(verified_role: Optional[str], social_circle: Optional[str]) -> bool:
    """Return True if entity is a chat participant (Subject, Primary Interlocutor, or Participant)."""
    return (
        str(verified_role or "").strip().lower() in _CAST_PARTICIPANT_ROLES
        or str(social_circle or "").strip().lower() == "participant"
    )


def _is_deep_profile_gate_active(conn: sqlite3.Connection, chat_id: str) -> bool:
    """Return True if Stage 5 deep profiling has run or deep_profiled=1 is marked on chat_entities."""
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM chat_entities WHERE chat_id = ? AND COALESCE(deep_profiled, 0) = 1 LIMIT 1;",
        (chat_id,),
    )
    if cur.fetchone():
        return True
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pipeline_checkpoints';")
    if cur.fetchone():
        cur.execute(
            "SELECT 1 FROM pipeline_checkpoints "
            "WHERE chat_id = ? AND stage IN ('5a_late_reconcile', '5b_deep_profile') AND status = 'done' LIMIT 1;",
            (chat_id,),
        )
        if cur.fetchone():
            return True
    return False


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_subject_inverted(conn: sqlite3.Connection, chat_id: str, subject: Optional[str]) -> bool:
    """Return True when `subject` explicitly targets the Primary Interlocutor instead of Chat Subject."""
    if not subject or not str(subject).strip():
        return False
    subj_clean = str(subject).strip().lower()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT name_or_alias, verified_role
        FROM chat_entities
        WHERE chat_id = ? AND LOWER(COALESCE(verified_role, '')) IN ('chat subject', 'primary interlocutor');
        """,
        (chat_id,),
    )
    rows = cur.fetchall()
    for name, role in rows:
        if (role or "").strip().lower() == "chat subject" and (name or "").strip().lower() == subj_clean:
            return False
    for name, role in rows:
        if (role or "").strip().lower() == "primary interlocutor" and (name or "").strip().lower() == subj_clean:
            return True
    return False


def upsert_cast_row(
    conn: sqlite3.Connection,
    chat_id: str,
    entity_id: str,
    display_name: str,
    status_text: str,
    motifs_text: str,
    evidence_msg_ids: List[int],
    display_role_pl: Optional[str] = None,
    subject: Optional[str] = None,
) -> Dict[str, Any]:
    """Insert or update a cast table draft row, resetting verification status to pending."""
    ensure_cast_table(conn)
    conn.execute("PRAGMA foreign_keys = ON;")
    cur = conn.cursor()

    if is_all_chats_token(chat_id):
        if not subject or not str(subject).strip():
            raise ValueError("--subject is required when using -C all with cast_table.")
        cids = discover_chats_for_subject(conn, str(subject).strip())
        if not cids:
            raise ValueError(f"No analyzed chats found for subject '{subject}'.")
        from query_engine.subject_entities import get_subject_entity_merges
        merges = get_subject_entity_merges(conn, str(subject).strip())
        placeholders = ",".join("?" for _ in cids)
        cur.execute(
            f"SELECT chat_id, name_or_alias, confidence, COALESCE(social_circle, 'unknown'), verified_role, COALESCE(deep_profiled, 0) "
            f"FROM chat_entities WHERE chat_id IN ({placeholders}) AND entity_id = ?;",
            cids + [entity_id],
        )
        candidates = cur.fetchall()
        non_merged = [c for c in candidates if (c[0], entity_id) not in merges]
        picked = non_merged[0] if non_merged else (candidates[0] if candidates else None)
        if not picked:
            raise ValueError(
                f"Entity '{entity_id}' does not exist in chat_entities for subject '{subject}'."
            )
        chat_id = picked[0]
        ent = (picked[1], picked[2], picked[3], picked[4], picked[5])
    else:
        # Validate foreign key explicitly for clear error message
        cur.execute(
            "SELECT name_or_alias, confidence, COALESCE(social_circle, 'unknown'), verified_role, COALESCE(deep_profiled, 0) "
            "FROM chat_entities WHERE chat_id = ? AND entity_id = ?;",
            (chat_id, entity_id),
        )
        ent = cur.fetchone()
        if not ent:
            raise ValueError(
                f"Entity '{entity_id}' does not exist in chat_entities for chat '{chat_id}'. "
                "Provide a valid entity_id from `query_chat.py -C <chat_id> --entities --json`."
            )
    if str(ent[1]).lower() == "rejected":
        raise ValueError(
            f"Entity '{entity_id}' has confidence='rejected' in chat_entities and cannot be added to cast table."
        )
    if str(ent[2] or "unknown").lower() == "interlocutor" and not is_subject_inverted(conn, chat_id, subject):
        raise ValueError(
            f"Entity '{entity_id}' has social_circle='interlocutor' (belongs exclusively to the interlocutor's private circle) "
            "and must NOT be included in the Subject's Cast of Characters table. Keep it in chat_entities only for anti-hallucination grounding."
        )
    if _is_deep_profile_gate_active(conn, chat_id) and not _is_participant_entity(ent[3], ent[2]) and not bool(ent[4]):
        raise ValueError(
            f"Entity '{entity_id}' was not selected for Stage 5 Deep Profiling (deep_profiled=0) "
            "and must NOT be included in the Cast of Characters table (02_b_cast.md)."
        )

    clean_ids = sorted({int(mid) for mid in evidence_msg_ids})
    if not clean_ids:
        raise ValueError("evidence_msg_ids must contain at least one integer message ID.")

    subj_slug = normalize_subject_slug(subject)
    now = _now_iso()
    cur.execute(
        """
        INSERT INTO cast_table_drafts (
            chat_id, subject, entity_id, display_name, display_role_pl,
            status_text, motifs_text, evidence_msg_ids,
            verification_status, verification_notes, verified_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL, ?)
        ON CONFLICT(chat_id, subject, entity_id) DO UPDATE SET
            display_name = excluded.display_name,
            display_role_pl = excluded.display_role_pl,
            status_text = excluded.status_text,
            motifs_text = excluded.motifs_text,
            evidence_msg_ids = excluded.evidence_msg_ids,
            verification_status = 'pending',
            verification_notes = NULL,
            verified_at = NULL,
            updated_at = excluded.updated_at;
        """,
        (
            chat_id,
            subj_slug,
            entity_id,
            display_name.strip(),
            display_role_pl.strip() if display_role_pl else None,
            status_text.strip(),
            motifs_text.strip(),
            json.dumps(clean_ids),
            now,
        ),
    )
    conn.commit()
    return {
        "chat_id": chat_id,
        "subject": subj_slug,
        "entity_id": entity_id,
        "display_name": display_name.strip(),
        "evidence_msg_ids": clean_ids,
        "verification_status": "pending",
        "updated_at": now,
    }


def upsert_cast_rows_batch(
    conn: sqlite3.Connection,
    chat_id: str,
    rows: List[Dict[str, Any]],
    subject: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Batch upsert multiple cast table draft rows in one call."""
    results: List[Dict[str, Any]] = []
    for row in rows:
        raw_ids = row.get("msg_ids") or row.get("evidence_msg_ids") or []
        if isinstance(raw_ids, str):
            msg_ids = [int(p.strip().lstrip("#")) for p in raw_ids.split(",") if p.strip()]
        else:
            msg_ids = [int(x) for x in raw_ids]
        res = upsert_cast_row(
            conn=conn,
            chat_id=str(row.get("chat_id") or chat_id),
            entity_id=row["entity_id"],
            display_name=row["display_name"],
            status_text=row["status_text"],
            motifs_text=row["motifs_text"],
            evidence_msg_ids=msg_ids,
            display_role_pl=row.get("role_pl") or row.get("display_role_pl"),
            subject=subject,
        )
        results.append(res)
    return results


def list_cast_rows(
    conn: sqlite3.Connection,
    chat_id: str,
    status_filter: Optional[str] = None,
    subject: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return cast_table_drafts rows for a chat (and optional subject)."""
    ensure_cast_table(conn)
    subj_slug = normalize_subject_slug(subject)
    cur = conn.cursor()
    if is_all_chats_token(chat_id) and subject and str(subject).strip():
        cids = discover_chats_for_subject(conn, str(subject).strip())
        if not cids:
            return []
        placeholders = ",".join("?" for _ in cids)
        query = f"""
            SELECT d.chat_id, d.entity_id, d.display_name, d.display_role_pl,
                   d.status_text, d.motifs_text, d.evidence_msg_ids,
                   d.verification_status, d.verification_notes, d.verified_at, d.updated_at,
                   e.name_or_alias, e.verified_role
            FROM cast_table_drafts d
            LEFT JOIN chat_entities e
              ON d.chat_id = e.chat_id AND d.entity_id = e.entity_id
            WHERE d.chat_id IN ({placeholders}) AND d.subject = ?
        """
        params: List[Any] = list(cids) + [subj_slug]
    else:
        query = """
            SELECT d.chat_id, d.entity_id, d.display_name, d.display_role_pl,
                   d.status_text, d.motifs_text, d.evidence_msg_ids,
                   d.verification_status, d.verification_notes, d.verified_at, d.updated_at,
                   e.name_or_alias, e.verified_role
            FROM cast_table_drafts d
            LEFT JOIN chat_entities e
              ON d.chat_id = e.chat_id AND d.entity_id = e.entity_id
            WHERE d.chat_id = ? AND d.subject = ?
        """
        params = [chat_id, subj_slug]
    if status_filter:
        query += " AND d.verification_status = ?"
        params.append(status_filter)
    query += " ORDER BY d.display_name COLLATE NOCASE ASC;"

    cur.execute(query, params)
    rows = []
    for r in cur.fetchall():
        try:
            msg_ids = json.loads(r[6]) if r[6] else []
        except json.JSONDecodeError:
            msg_ids = []
        rows.append({
            "chat_id": r[0],
            "entity_id": r[1],
            "display_name": r[2],
            "display_role_pl": r[3],
            "status_text": r[4],
            "motifs_text": r[5],
            "evidence_msg_ids": msg_ids,
            "verification_status": r[7],
            "verification_notes": r[8],
            "verified_at": r[9],
            "updated_at": r[10],
            "entity_name_or_alias": r[11],
            "entity_verified_role": r[12],
        })
    return rows


def delete_cast_row(conn: sqlite3.Connection, chat_id: str, entity_id: str, subject: Optional[str] = None) -> bool:
    """Delete a row from cast_table_drafts."""
    ensure_cast_table(conn)
    subj_slug = normalize_subject_slug(subject)
    cur = conn.cursor()
    if is_all_chats_token(chat_id) and subject and str(subject).strip():
        cids = discover_chats_for_subject(conn, str(subject).strip())
        if not cids:
            return False
        placeholders = ",".join("?" for _ in cids)
        cur.execute(
            f"DELETE FROM cast_table_drafts WHERE chat_id IN ({placeholders}) AND subject = ? AND entity_id = ?;",
            list(cids) + [subj_slug, entity_id],
        )
    else:
        cur.execute(
            "DELETE FROM cast_table_drafts WHERE chat_id = ? AND subject = ? AND entity_id = ?;",
            (chat_id, subj_slug, entity_id),
        )
    conn.commit()
    return cur.rowcount > 0


def list_missing_entities(conn: sqlite3.Connection, chat_id: str, subject: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return verified chat_entities that do not yet have a row in cast_table_drafts."""
    ensure_cast_table(conn)
    subj_slug = normalize_subject_slug(subject)
    cur = conn.cursor()
    if is_all_chats_token(chat_id) and subject and str(subject).strip():
        cids = discover_chats_for_subject(conn, str(subject).strip())
        if not cids:
            return []
        from query_engine.subject_entities import get_subject_entity_merges
        merges = get_subject_entity_merges(conn, str(subject).strip())
        placeholders = ",".join("?" for _ in cids)
        cur.execute(
            f"""
            SELECT e.chat_id, e.entity_id, e.name_or_alias, e.verified_role, e.confidence,
                   COALESCE(e.social_circle, 'unknown'), COALESCE(e.deep_profiled, 0)
            FROM chat_entities e
            LEFT JOIN cast_table_drafts d
              ON e.chat_id = d.chat_id AND d.subject = ? AND e.entity_id = d.entity_id
            WHERE e.chat_id IN ({placeholders})
              AND LOWER(COALESCE(e.confidence, '')) != 'rejected'
              AND LOWER(COALESCE(e.verified_role, '')) != 'primary interlocutor dyad'
              AND d.entity_id IS NULL
            ORDER BY e.name_or_alias COLLATE NOCASE ASC;
            """,
            [subj_slug] + list(cids),
        )
        gate_by_chat = {cid: _is_deep_profile_gate_active(conn, cid) for cid in cids}
        return [
            {
                "chat_id": r[0],
                "entity_id": r[1],
                "name_or_alias": r[2],
                "verified_role": r[3],
                "confidence": r[4],
                "social_circle": r[5],
            }
            for r in cur.fetchall()
            if (r[0], r[1]) not in merges
            and not (str(r[5]).lower() == "interlocutor" and not is_subject_inverted(conn, r[0], subject))
            and (not gate_by_chat.get(r[0], False) or _is_participant_entity(r[3], r[5]) or bool(r[6]))
        ]

    inverted = is_subject_inverted(conn, chat_id, subject)
    gate_active = _is_deep_profile_gate_active(conn, chat_id)
    cur.execute(
        """
        SELECT e.entity_id, e.name_or_alias, e.verified_role, e.confidence,
               COALESCE(e.social_circle, 'unknown'), COALESCE(e.deep_profiled, 0)
        FROM chat_entities e
        LEFT JOIN cast_table_drafts d
          ON e.chat_id = d.chat_id AND d.subject = ? AND e.entity_id = d.entity_id
        WHERE e.chat_id = ?
          AND LOWER(COALESCE(e.confidence, '')) != 'rejected'
          AND LOWER(COALESCE(e.verified_role, '')) != 'primary interlocutor dyad'
          AND d.entity_id IS NULL
        ORDER BY e.name_or_alias COLLATE NOCASE ASC;
        """,
        (subj_slug, chat_id),
    )
    return [
        {
            "entity_id": r[0],
            "name_or_alias": r[1],
            "verified_role": r[2],
            "confidence": r[3],
            "social_circle": r[4],
        }
        for r in cur.fetchall()
        if not (str(r[4]).lower() == "interlocutor" and not inverted)
        and (not gate_active or _is_participant_entity(r[2], r[4]) or bool(r[5]))
    ]


def check_cast_gate(conn: sqlite3.Connection, chat_id: str, subject: Optional[str] = None) -> int:
    """Gate check for assemble_report.py: returns 0 if no unverified/failed cast rows exist, 1 otherwise."""
    ensure_cast_table(conn)
    subj_slug = normalize_subject_slug(subject)
    cur = conn.cursor()
    if is_all_chats_token(chat_id) and subject and str(subject).strip():
        cids = discover_chats_for_subject(conn, str(subject).strip())
        if not cids:
            return 0
        placeholders = ",".join("?" for _ in cids)
        cur.execute(
            f"""
            SELECT entity_id, verification_status, verification_notes
            FROM cast_table_drafts
            WHERE chat_id IN ({placeholders}) AND subject = ? AND verification_status != 'verified';
            """,
            list(cids) + [subj_slug],
        )
    else:
        cur.execute(
            """
            SELECT entity_id, verification_status, verification_notes
            FROM cast_table_drafts
            WHERE chat_id = ? AND subject = ? AND verification_status != 'verified';
            """,
            (chat_id, subj_slug),
        )
    bad = cur.fetchall()
    if bad:
        print(f"[!] Cast Table Gate FAILED for chat '{chat_id}': {len(bad)} row(s) not verified:")
        for eid, st, notes in bad:
            print(f"    - {eid}: status={st} ({notes or 'run cast_table.py --verify'})")
        return 1
    return 0
