"""SQLite-backed concise entity briefs, full entity detail retrieval, and notes persistence."""

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .entities import ensure_entities_tables, normalize_social_circle
from .entity_cast import get_confusable_warnings
from .quote_grounding import normalize_anchor_dates
from watchdog_engine.thread_annotations import get_entity_confusable_labels


PARTICIPANT_ROLES = {"chat subject", "primary interlocutor", "primary interlocutor dyad"}


def _first_sentence(text: str, max_len: int = 120) -> str:
    """Return a concise one-line summary from role or notes."""
    clean = " ".join((text or "").split())
    if not clean:
        return "No summary recorded"
    for sep in (". ", "; "):
        idx = clean.find(sep)
        if 10 < idx <= max_len:
            return clean[: idx + 1]
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 3].rstrip() + "..."


def count_minor_entities(db_path: str, chat_id: str) -> int:
    """Count non-rejected entities classified as cast_tier = 'minor'."""
    conn = sqlite3.connect(db_path)
    ensure_entities_tables(conn)
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) FROM chat_entities "
        "WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected' "
        "AND LOWER(COALESCE(cast_tier, 'core')) = 'minor';",
        (chat_id,),
    )
    cnt = int(cur.fetchone()[0] or 0)
    conn.close()
    return cnt


def get_entity_briefs_index(db_path: str, chat_id: str, include_all: bool = False) -> List[Dict[str, Any]]:
    """Return a lightweight 1-line situational index of core (or all) non-rejected entities."""
    conn = sqlite3.connect(db_path)
    ensure_entities_tables(conn)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    tier_filter = "" if include_all else "AND LOWER(COALESCE(cast_tier, 'core')) != 'minor' "
    cur.execute(
        f"""
        SELECT entity_id, name_or_alias, verified_role, is_romantic, is_ex_partner,
               COALESCE(social_circle, 'unknown') AS social_circle,
               COALESCE(cast_tier, 'core') AS cast_tier, notes
        FROM chat_entities
        WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected'
        {tier_filter}
        ORDER BY name_or_alias COLLATE NOCASE ASC;
        """,
        (chat_id,),
    )
    rows = cur.fetchall()
    confusable_map = get_entity_confusable_labels(conn, chat_id)
    conn.close()

    index: List[Dict[str, Any]] = []
    for r in rows:
        role = (r["verified_role"] or "").strip()
        notes = (r["notes"] or "").strip()
        if role.lower() in PARTICIPANT_ROLES and notes:
            one_liner = f"{role}: {_first_sentence(notes, max_len=110)}"
        else:
            one_liner = _first_sentence(role if role else notes)
        index.append({
            "entity_id": r["entity_id"],
            "name_or_alias": r["name_or_alias"],
            "one_liner": one_liner,
            "is_romantic": bool(r["is_romantic"]),
            "is_ex_partner": bool(r["is_ex_partner"]),
            "social_circle": r["social_circle"] or "unknown",
            "confusable_labels": confusable_map.get(r["entity_id"], []),
        })
    return index


def get_entity_briefs_detail(
    db_path: str,
    chat_id: str,
    entity_ids: List[str],
) -> List[Dict[str, Any]]:
    """Return full SQLite records, descriptors, and linked facts for selected entities."""
    if not entity_ids:
        return []
    conn = sqlite3.connect(db_path)
    ensure_entities_tables(conn)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    wanted_lower = [eid.strip().lower() for eid in entity_ids if eid.strip()]
    cur.execute(
        """
        SELECT entity_id, name_or_alias, verified_role, associated_descriptors,
               is_ex_partner, is_romantic, COALESCE(social_circle, 'unknown') AS social_circle,
               confidence, first_msg_id, notes, updated_at
        FROM chat_entities
        WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected';
        """,
        (chat_id,),
    )
    all_ents = cur.fetchall()

    matched = [
        r for r in all_ents
        if r["entity_id"].lower() in wanted_lower
        or (r["name_or_alias"] or "").lower() in wanted_lower
    ]

    results: List[Dict[str, Any]] = []
    for ent in matched:
        eid = ent["entity_id"]
        alias = ent["name_or_alias"] or eid

        # Linked descriptors
        cur.execute(
            """
            SELECT descriptor, cardinality, evidence_msg_ids
            FROM chat_descriptors
            WHERE chat_id = ? AND LOWER(COALESCE(mapped_entity_ids, '')) LIKE ?;
            """,
            (chat_id, f"%{eid.lower()}%"),
        )
        descs = [dict(d) for d in cur.fetchall()]

        # Linked discovered_facts mentioning entity_id or alias (skip for participants to avoid DB dump)
        facts: List[Dict[str, Any]] = []
        facts_omitted_reason: Optional[str] = None
        if (ent["verified_role"] or "").strip().lower() in PARTICIPANT_ROLES:
            facts_omitted_reason = "Participant entity: use --subject-brief or --export-facts --fact-ids to avoid context bloat"
        else:
            cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='discovered_facts';")
            has_df = cur.fetchone()[0] > 0
            if has_df:
                cur.execute(
                    """
                    SELECT fact_id, category, sphere_id, fact_summary, anchor_msg_id
                    FROM discovered_facts
                    WHERE chat_id = ?
                      AND (LOWER(fact_summary) LIKE ? OR LOWER(fact_summary) LIKE ? OR LOWER(category) LIKE ?)
                    ORDER BY fact_id ASC;
                    """,
                    (chat_id, f"%{alias.lower()}%", f"%{eid.lower()}%", f"%{eid.lower()}%"),
                )
            for f_row in (cur.fetchall() if has_df else []):
                cur.execute(
                    "SELECT msg_id, evidence_role, verbatim_quote FROM fact_quotes WHERE fact_id = ? ORDER BY rowid ASC;",
                    (f_row["fact_id"],),
                )
                quotes = []
                for q in cur.fetchall():
                    q_dict = dict(q)
                    q_dict["verbatim_quote"] = normalize_anchor_dates(conn, chat_id, q_dict.get("verbatim_quote"))[0]
                    quotes.append(q_dict)
                f_dict = dict(f_row)
                f_dict["quotes"] = quotes
                facts.append(f_dict)

        normalized_notes = normalize_anchor_dates(conn, chat_id, ent["notes"])[0]
        item_dict: Dict[str, Any] = {
            "entity_id": eid,
            "name_or_alias": alias,
            "verified_role": ent["verified_role"],
            "is_romantic": bool(ent["is_romantic"]),
            "is_ex_partner": bool(ent["is_ex_partner"]),
            "social_circle": ent["social_circle"] or "unknown",
            "confidence": ent["confidence"],
            "first_msg_id": ent["first_msg_id"],
            "notes": normalized_notes,
            "associated_descriptors": ent["associated_descriptors"],
            "descriptors": descs,
            "confusable_warnings": get_confusable_warnings(conn, chat_id, eid),
            "facts": facts,
            "updated_at": ent["updated_at"],
        }
        if facts_omitted_reason:
            item_dict["facts_omitted_reason"] = facts_omitted_reason
        results.append(item_dict)

    conn.close()
    return results


def update_entity_notes(
    db_path: str,
    chat_id: str,
    entity_id: str,
    notes: str,
    verified_role: Optional[str] = None,
    social_circle: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist concise clinical synthesis into chat_entities.notes (and optionally verified_role/social_circle)."""
    conn = sqlite3.connect(db_path)
    ensure_entities_tables(conn)
    cur = conn.cursor()
    target = entity_id.strip()
    cur.execute(
        "SELECT entity_id, name_or_alias FROM chat_entities WHERE chat_id = ? AND LOWER(entity_id) = LOWER(?);",
        (chat_id, target),
    )
    row = cur.fetchone()
    if not row:
        cur.execute(
            "SELECT entity_id, name_or_alias FROM chat_entities WHERE chat_id = ? AND LOWER(name_or_alias) = LOWER(?);",
            (chat_id, target),
        )
        row = cur.fetchone()
    if not row:
        slug = re.sub(r"[^a-z0-9_]+", "_", target.lower()).strip("_")
        if slug:
            cur.execute(
                "SELECT entity_id, name_or_alias FROM chat_entities WHERE chat_id = ? AND LOWER(entity_id) = LOWER(?);",
                (chat_id, slug),
            )
            row = cur.fetchone()
    if not row:
        conn.close()
        raise ValueError(
            f"Entity '{entity_id}' not found in chat_entities for chat '{chat_id}'. "
            "Use --entities or --entity-briefs to list valid entity_ids."
        )

    clean_notes, date_corrections = normalize_anchor_dates(conn, chat_id, notes.strip())
    now = datetime.now(timezone.utc).isoformat()
    set_parts = ["notes = ?", "updated_at = ?"]
    params: List[Any] = [clean_notes, now]
    if verified_role:
        set_parts.append("verified_role = ?")
        params.append(verified_role.strip())
    if social_circle:
        set_parts.append("social_circle = ?")
        params.append(normalize_social_circle(social_circle, verified_role))
    params.extend([chat_id, row[0]])
    cur.execute(
        f"UPDATE chat_entities SET {', '.join(set_parts)} WHERE chat_id = ? AND entity_id = ?;",
        params,
    )
    conn.commit()
    conn.close()
    return {
        "chat_id": chat_id,
        "entity_id": row[0],
        "name_or_alias": row[1],
        "updated_at": now,
        "date_corrections": date_corrections,
    }


def print_entity_briefs_index(index: List[Dict[str, Any]], chat_id: str, minor_count: int = 0) -> None:
    """Print ultra-compact 1-line entity index for situational awareness."""
    print("=" * 80)
    print(f"👥 ENTITY BRIEFS INDEX ({len(index)} core entities | Chat: {chat_id})")
    print("=" * 80)
    if not index:
        print("  (No entities registered)")
    for item in index:
        tags = []
        circle = (item.get("social_circle") or "unknown").lower()
        if circle != "unknown":
            tags.append(f"circle:{circle}")
        if item["is_romantic"]:
            tags.append("romantic")
        if item["is_ex_partner"]:
            tags.append("ex")
        conf = item.get("confusable_labels") or []
        if conf:
            tags.append(f"confusable:{'/'.join(conf[:3])}")
        tag_str = f" [{','.join(tags)}]" if tags else ""
        chats_list = item.get("source_chats")
        chat_tag = f" [chats: {','.join(chats_list)}]" if chats_list and len(chats_list) > 1 else (
            f" [{item['chat_id']}]" if item.get("chat_id") else ""
        )
        print(f"  • {item['entity_id']:<28} | {item['name_or_alias']}{tag_str}{chat_tag} — {item['one_liner']}")
    print("-" * 80)
    if minor_count > 0:
        print(f"ℹ️  +{minor_count} minor/incidental entities in SQLite (omitted to save context).")
        print('   Search by name/role/trait: --search-entities "<query>" | Show all: --entity-briefs --all')
    print("⚠️  SITUATIONAL INDEX ONLY: Before writing about ANY character in a chapter,")
    print("    fetch full details via: --entity-briefs --ids <id1,id2,...>")
    print("    For full Subject Master Brief (without dumping facts): --subject-brief")
    print("=" * 80)


def print_entity_briefs_detail(details: List[Dict[str, Any]]) -> None:
    """Print full SQLite details and linked facts for selected entities."""
    if not details:
        print("[!] No matching entities found for the requested --ids.")
        return
    print("=" * 80)
    print(f"👤 ENTITY FULL DETAILS ({len(details)} selected)")
    print("=" * 80)
    for d in details:
        chats_list = d.get("source_chats")
        chat_info = f" | Chats: {','.join(chats_list)}" if chats_list else ""
        print(f"\n[{d['entity_id']}] {d['name_or_alias']} | Role: {d['verified_role'] or 'N/A'}{chat_info}")
        print(f"  Flags: circle={d.get('social_circle', 'unknown')}, romantic={d['is_romantic']}, ex_partner={d['is_ex_partner']}, confidence={d['confidence']}")
        if d.get("notes"):
            print(f"  Notes: {d['notes']}")
        if d.get("descriptors"):
            desc_str = ", ".join(f"{x['descriptor']} ({x['cardinality']})" for x in d["descriptors"])
            print(f"  Descriptors: {desc_str}")
        if d.get("confusable_warnings"):
            print("  ⚠️  DO NOT CONFUSE WITH (Disambiguation Guard):")
            for w in d["confusable_warnings"]:
                oid = f"[{w['other_entity_id']}] " if w.get("other_entity_id") else ""
                orole = f" ({w['other_role']})" if w.get("other_role") else ""
                print(f"    - {oid}{w.get('other_name', '')}{orole}: {w.get('reason', '')}")
        if d.get("facts_omitted_reason"):
            print(f"  Linked Facts: ({d['facts_omitted_reason']})")
        elif d.get("facts"):
            print(f"  Linked Facts ({len(d['facts'])}):")
            for f in d["facts"]:
                sph = f" [Sphere {f['sphere_id']}]" if f.get("sphere_id") else ""
                print(f"    - [Fact #{f['fact_id']}]{sph} {f['fact_summary']}")
                for q in f.get("quotes", []):
                    print(f"      ↳ [#{q['msg_id']}] {q['verbatim_quote']}")
        print("-" * 80)


def handle_entity_briefs_action(args: Any, resolved_chat_id: Optional[str]) -> bool:
    """Handle --entity-briefs and --update-entity-notes CLI flags."""
    if getattr(args, "entity_briefs", False):
        from common.scope import is_all_chats_token
        subj = getattr(args, "subject", None)
        use_subject_all = (resolved_chat_id is None or is_all_chats_token(getattr(args, "chat", None))) and bool(subj)
        if not resolved_chat_id and not use_subject_all:
            raise ValueError("Please specify chat using -C <chat_id> (or -C all --subject <name>) for --entity-briefs.")
        raw_ids = getattr(args, "ids", None)
        if raw_ids:
            id_list = [x.strip() for x in raw_ids.split(",") if x.strip()]
            if use_subject_all:
                from .subject_entities import get_subject_entity_briefs_detail
                details = get_subject_entity_briefs_detail(args.db, subj, id_list)
            else:
                details = get_entity_briefs_detail(args.db, resolved_chat_id, id_list)
            if getattr(args, "json", False):
                print(json.dumps({"entities": details}, indent=2, ensure_ascii=False))
            else:
                print_entity_briefs_detail(details)
        else:
            if use_subject_all:
                from .subject_entities import get_subject_entity_briefs_index
                index = get_subject_entity_briefs_index(args.db, subj)
                label = f"all (subject: {subj})"
            else:
                include_all = bool(getattr(args, "all", False))
                index = get_entity_briefs_index(args.db, resolved_chat_id, include_all=include_all)
                minor_cnt = 0 if include_all else count_minor_entities(args.db, resolved_chat_id)
                label = resolved_chat_id
            if getattr(args, "json", False):
                payload: Dict[str, Any] = {"entity_index": index}
                if not use_subject_all and not getattr(args, "all", False):
                    payload["minor_entities_omitted"] = minor_cnt
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            else:
                print_entity_briefs_index(index, label, minor_count=0 if use_subject_all else minor_cnt)
        return True

    if getattr(args, "update_entity_notes", None):
        if not resolved_chat_id:
            raise ValueError("Please specify chat using -C <chat_id> for --update-entity-notes.")
        notes_val = getattr(args, "notes", None) or getattr(args, "desc", None)
        if not notes_val:
            raise ValueError("--notes is required with --update-entity-notes.")
        res = update_entity_notes(
            args.db,
            resolved_chat_id,
            args.update_entity_notes,
            notes_val,
            verified_role=getattr(args, "verified_role", None),
            social_circle=getattr(args, "circle", None),
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[✓] Updated chat_entities.notes for '{res['entity_id']}' ({res['name_or_alias']}).")
            for msg in res.get("date_corrections", []):
                print(f"  [i] {msg}")
        return True

    return False
