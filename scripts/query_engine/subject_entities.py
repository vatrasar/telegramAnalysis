"""Cross-chat subject entity merging and unified entity briefs helpers."""

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from common.scope import discover_chats_for_subject, normalize_subject_slug
from .entities import ensure_entities_tables
from .quote_grounding import normalize_anchor_dates

PARTICIPANT_ROLES = {"chat subject", "primary interlocutor", "primary interlocutor dyad"}


def ensure_subject_entity_merges_table(conn: sqlite3.Connection) -> None:
    """Create subject_entity_merges table for cross-chat Atena entity consolidation."""
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS subject_entity_merges (
            subject_slug TEXT NOT NULL,
            canonical_chat_id TEXT NOT NULL,
            canonical_entity_id TEXT NOT NULL,
            merged_chat_id TEXT NOT NULL,
            merged_entity_id TEXT NOT NULL,
            reason TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (subject_slug, merged_chat_id, merged_entity_id)
        );
        """
    )
    conn.commit()


def get_subject_entity_merges(
    conn: sqlite3.Connection,
    subject: str,
) -> Dict[Tuple[str, str], Tuple[str, str]]:
    """Return mapping (merged_chat_id, merged_entity_id) -> (canonical_chat_id, canonical_entity_id)."""
    ensure_subject_entity_merges_table(conn)
    slug = normalize_subject_slug(subject)
    if not slug:
        return {}
    cur = conn.cursor()
    cur.execute(
        """
        SELECT merged_chat_id, merged_entity_id, canonical_chat_id, canonical_entity_id
        FROM subject_entity_merges
        WHERE subject_slug = ?;
        """,
        (slug,),
    )
    return {(r[0], r[1]): (r[2], r[3]) for r in cur.fetchall()}


def merge_subject_entities(
    conn: sqlite3.Connection,
    subject: str,
    merges: List[Dict[str, str]],
) -> Dict[str, Any]:
    """Validate and persist cross-chat entity merges for a subject."""
    ensure_subject_entity_merges_table(conn)
    slug = normalize_subject_slug(subject)
    if not slug:
        raise ValueError("A non-empty --subject is required for --merge-subject-entities.")
    if not isinstance(merges, list):
        raise ValueError("--merge-subject-entities payload must be a JSON array.")

    cur = conn.cursor()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    merged_count = 0
    errors: List[str] = []

    for idx, item in enumerate(merges):
        if not isinstance(item, dict):
            errors.append(f"Item {idx}: must be an object.")
            continue
        c_cid = str(item.get("canonical_chat_id") or "").strip()
        c_eid = str(item.get("canonical_entity_id") or "").strip()
        m_cid = str(item.get("merged_chat_id") or "").strip()
        m_eid = str(item.get("merged_entity_id") or "").strip()
        reason = str(item.get("reason") or "cross-chat merge").strip()
        if not (c_cid and c_eid and m_cid and m_eid):
            errors.append(f"Item {idx}: canonical_chat_id, canonical_entity_id, merged_chat_id, merged_entity_id are required.")
            continue
        if (c_cid, c_eid) == (m_cid, m_eid):
            errors.append(f"Item {idx}: cannot merge entity ({c_cid}, {c_eid}) into itself.")
            continue

        cur.execute("SELECT 1 FROM chat_entities WHERE chat_id = ? AND entity_id = ?;", (c_cid, c_eid))
        if not cur.fetchone():
            errors.append(f"Item {idx}: canonical entity ({c_cid}, {c_eid}) not found in chat_entities.")
            continue
        cur.execute("SELECT 1 FROM chat_entities WHERE chat_id = ? AND entity_id = ?;", (m_cid, m_eid))
        if not cur.fetchone():
            errors.append(f"Item {idx}: merged entity ({m_cid}, {m_eid}) not found in chat_entities.")
            continue

        cur.execute(
            """
            INSERT OR REPLACE INTO subject_entity_merges (
                subject_slug, canonical_chat_id, canonical_entity_id,
                merged_chat_id, merged_entity_id, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (slug, c_cid, c_eid, m_cid, m_eid, reason, now_iso),
        )
        merged_count += 1

    conn.commit()
    if errors and merged_count == 0:
        raise ValueError("; ".join(errors))
    return {"subject": subject, "subject_slug": slug, "merged_count": merged_count, "errors": errors}


def get_subject_entity_briefs_index(db_path: str, subject: str) -> List[Dict[str, Any]]:
    """Return consolidated 1-line entity index across all chats analyzed for `subject`."""
    conn = sqlite3.connect(db_path)
    ensure_entities_tables(conn)
    conn.row_factory = sqlite3.Row
    try:
        chat_ids = discover_chats_for_subject(conn, subject)
        if not chat_ids:
            return []
        merges = get_subject_entity_merges(conn, subject)
        placeholders = ",".join("?" for _ in chat_ids)
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT chat_id, entity_id, name_or_alias, verified_role, is_romantic, is_ex_partner,
                   COALESCE(social_circle, 'unknown') AS social_circle, notes
            FROM chat_entities
            WHERE chat_id IN ({placeholders}) AND LOWER(COALESCE(confidence, '')) != 'rejected'
            ORDER BY name_or_alias COLLATE NOCASE ASC, chat_id ASC;
            """,
            chat_ids,
        )
        rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        key = (r["chat_id"], r["entity_id"])
        if key in merges:
            continue
        role = (r["verified_role"] or "").strip()
        notes = (r["notes"] or "").strip()
        snippet = notes[:107].rstrip() + "..." if len(notes) > 110 else notes
        one_liner = f"{role}: {snippet}" if (role.lower() in PARTICIPANT_ROLES and notes) else (role or snippet or "No summary recorded")
        by_key[key] = {
            "chat_id": r["chat_id"],
            "source_chats": [r["chat_id"]],
            "entity_id": r["entity_id"],
            "name_or_alias": r["name_or_alias"],
            "one_liner": one_liner,
            "is_romantic": bool(r["is_romantic"]),
            "is_ex_partner": bool(r["is_ex_partner"]),
            "social_circle": r["social_circle"] or "unknown",
        }

    for r in rows:
        key = (r["chat_id"], r["entity_id"])
        canon = merges.get(key)
        if canon and canon in by_key:
            entry = by_key[canon]
            if r["chat_id"] not in entry["source_chats"]:
                entry["source_chats"].append(r["chat_id"])
            entry["is_romantic"] = entry["is_romantic"] or bool(r["is_romantic"])
            entry["is_ex_partner"] = entry["is_ex_partner"] or bool(r["is_ex_partner"])
            if entry["social_circle"] == "unknown" and (r["social_circle"] or "unknown") != "unknown":
                entry["social_circle"] = r["social_circle"]

    return list(by_key.values())


def get_subject_entity_briefs_detail(
    db_path: str,
    subject: str,
    entity_ids: List[str],
) -> List[Dict[str, Any]]:
    """Return consolidated entity details across all chats for `subject`, folding merged aliases."""
    if not entity_ids:
        return []
    conn = sqlite3.connect(db_path)
    ensure_entities_tables(conn)
    conn.row_factory = sqlite3.Row
    try:
        chat_ids = discover_chats_for_subject(conn, subject)
        if not chat_ids:
            return []
        merges = get_subject_entity_merges(conn, subject)
        placeholders = ",".join("?" for _ in chat_ids)
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT chat_id, entity_id, name_or_alias, verified_role, associated_descriptors,
                   is_ex_partner, is_romantic, COALESCE(social_circle, 'unknown') AS social_circle,
                   confidence, first_msg_id, notes, updated_at
            FROM chat_entities
            WHERE chat_id IN ({placeholders}) AND LOWER(COALESCE(confidence, '')) != 'rejected';
            """,
            chat_ids,
        )
        all_ents = [dict(r) for r in cur.fetchall()]
        wanted = {eid.strip().lower() for eid in entity_ids if eid.strip()}

        # Build reverse map: canonical -> list of merged rows
        merged_into: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        ent_lookup = {(e["chat_id"], e["entity_id"]): e for e in all_ents}
        for m_key, c_key in merges.items():
            if m_key in ent_lookup:
                merged_into.setdefault(c_key, []).append(ent_lookup[m_key])

        results: List[Dict[str, Any]] = []
        for ent in all_ents:
            key = (ent["chat_id"], ent["entity_id"])
            if key in merges:
                continue
            if ent["entity_id"].lower() not in wanted and (ent["name_or_alias"] or "").lower() not in wanted:
                continue
            copies = [ent] + merged_into.get(key, [])
            source_chats = sorted({c["chat_id"] for c in copies})
            combined_notes = "\n".join(
                f"[{c['chat_id']}] {normalize_anchor_dates(conn, c['chat_id'], c['notes'].strip())[0]}"
                for c in copies
                if (c.get("notes") or "").strip()
            )
            circles = [str(c.get("social_circle") or "unknown").lower() for c in copies]
            resolved_circle = next((c for c in circles if c != "unknown"), "unknown")
            results.append({
                "chat_id": ent["chat_id"],
                "source_chats": source_chats,
                "entity_id": ent["entity_id"],
                "name_or_alias": ent["name_or_alias"],
                "verified_role": ent["verified_role"],
                "associated_descriptors": ent["associated_descriptors"],
                "is_ex_partner": any(bool(c["is_ex_partner"]) for c in copies),
                "is_romantic": any(bool(c["is_romantic"]) for c in copies),
                "social_circle": resolved_circle,
                "confidence": ent["confidence"],
                "first_msg_id": ent["first_msg_id"],
                "notes": combined_notes,
                "updated_at": ent["updated_at"],
                "descriptors": [],
                "facts": [],
            })
        return results
    finally:
        conn.close()


def handle_merge_subject_entities_action(args: Any) -> bool:
    """CLI handler for --merge-subject-entities."""
    subj = getattr(args, "subject", None)
    if not subj:
        print("[!] Error: --subject is required with --merge-subject-entities.")
        raise SystemExit(1)
    try:
        payload = json.loads(args.merge_subject_entities)
        conn = sqlite3.connect(args.db)
        try:
            res = merge_subject_entities(conn, subj, payload)
        finally:
            conn.close()
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[✓] Merged {res['merged_count']} cross-chat entity alias(es) for subject '{subj}'.")
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"[!] Error: {exc}")
        raise SystemExit(1)
    return True
