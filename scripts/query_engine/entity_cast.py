"""Core/minor cast tiering, thread_entities mapping, and confusable-entity disambiguation."""

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from watchdog_engine.thread_annotations import get_entity_confusable_labels

PARTICIPANT_ROLES = {"chat subject", "primary interlocutor", "primary interlocutor dyad"}
_GENERIC_ROLES = {"", "unknown", "third-party", "third party", "bystander", "acquaintance", "friend", "person"}
_STOP_TOKENS = {
    "from", "with", "that", "this", "they", "them", "their", "about", "anchors", "context",
    "attributes", "threads", "shared", "module", "notes", "circle", "traits", "distinct",
    "confuse", "entity", "unknown", "unspecified", "none", "chat", "person",
}


def _first_sentence(text: str, max_len: int = 100) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        return "No summary recorded"
    for sep in (". ", "; "):
        idx = clean.find(sep)
        if 10 < idx <= max_len:
            return clean[: idx + 1]
    return clean if len(clean) <= max_len else clean[: max_len - 3].rstrip() + "..."


def _norm_tokens(text: str, min_len: int = 3) -> Set[str]:
    toks = re.findall(r"[^\W\d_]+", (text or "").lower())
    return {t for t in toks if len(t) >= min_len and t not in _STOP_TOKENS}


def ensure_entity_cast_schema(conn: sqlite3.Connection) -> None:
    """Ensure cast_tier, thread_count, embedding columns and thread_entities table exist."""
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='chat_entities';")
    if cur.fetchone()[0] > 0:
        cur.execute("PRAGMA table_info(chat_entities);")
        ce_cols = {c[1] for c in cur.fetchall()}
        for cname, cdef in (
            ("social_circle", "TEXT DEFAULT 'unknown'"),
            ("source_labels", "TEXT DEFAULT ''"),
            ("ambiguity_status", "TEXT DEFAULT 'clear'"),
            ("possible_same_as_json", "TEXT DEFAULT '[]'"),
            ("cast_tier", "TEXT DEFAULT 'core'"),
            ("thread_count", "INTEGER DEFAULT 0"),
            ("embedding", "BLOB"),
            ("embedding_text", "TEXT DEFAULT ''"),
        ):
            if cname not in ce_cols:
                cur.execute(f"ALTER TABLE chat_entities ADD COLUMN {cname} {cdef};")

    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='entity_disambiguation_pairs';")
    if cur.fetchone()[0] > 0:
        cur.execute("PRAGMA table_info(entity_disambiguation_pairs);")
        edp_cols = {c[1] for c in cur.fetchall()}
        for cname, cdef in (
            ("is_confusable", "INTEGER DEFAULT 0"),
            ("confusable_reason", "TEXT DEFAULT ''"),
        ):
            if cname not in edp_cols:
                cur.execute(f"ALTER TABLE entity_disambiguation_pairs ADD COLUMN {cname} {cdef};")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS thread_entities (
        chat_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        source TEXT DEFAULT 'watchdog',
        PRIMARY KEY (chat_id, thread_id, entity_id)
    );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_thread_entities_thread ON thread_entities(chat_id, thread_id);")
    conn.commit()


def link_entity_threads(
    conn: sqlite3.Connection,
    chat_id: str,
    entity_id: str,
    thread_ids: List[str],
    source: str = "watchdog",
) -> int:
    """Insert thread_entities links and refresh chat_entities.thread_count for one entity."""
    ensure_entity_cast_schema(conn)
    clean_tids = sorted({str(t).strip() for t in thread_ids if str(t).strip()})
    if not clean_tids or not entity_id:
        return 0
    cur = conn.cursor()
    inserted = 0
    for tid in clean_tids:
        cur.execute(
            "INSERT OR IGNORE INTO thread_entities (chat_id, thread_id, entity_id, source) VALUES (?, ?, ?, ?);",
            (chat_id, tid, entity_id, source),
        )
        inserted += cur.rowcount
    cur.execute(
        "UPDATE chat_entities SET thread_count = ("
        "  SELECT COUNT(DISTINCT thread_id) FROM thread_entities WHERE chat_id = ? AND entity_id = ?"
        ") WHERE chat_id = ? AND entity_id = ?;",
        (chat_id, entity_id, chat_id, entity_id),
    )
    return inserted


def _discovered_facts_subject_col(cur: sqlite3.Cursor) -> Optional[str]:
    """Return the entity/subject column available on discovered_facts, or None."""
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='discovered_facts';")
    if cur.fetchone()[0] == 0:
        return None
    cur.execute("PRAGMA table_info(discovered_facts);")
    cols = {row[1] for row in cur.fetchall()}
    if "subject_entity" in cols:
        return "subject_entity"
    if "subject" in cols:
        return "subject"
    return None


def sync_thread_entities_for_chat(conn: sqlite3.Connection, chat_id: str) -> int:
    """Backfill thread_entities from staging_entities, watchdog_extracted_people, resolutions, and facts."""
    ensure_entity_cast_schema(conn)
    cur = conn.cursor()
    cur.execute(
        "SELECT entity_id, name_or_alias FROM chat_entities "
        "WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected';",
        (chat_id,),
    )
    name_to_eids: Dict[str, List[str]] = {}
    for eid, name in cur.fetchall():
        key = " ".join((name or "").strip().lower().split())
        if key:
            name_to_eids.setdefault(key, []).append(eid)

    pairs: Set[Tuple[str, str, str]] = set()

    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='staging_entities';")
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT proposed_name, COALESCE(seen_threads_json, '[]'), COALESCE(source_thread_id, '') "
            "FROM staging_entities WHERE chat_id = ? AND status IN ('approved', 'merged');",
            (chat_id,),
        )
        for pname, seen_raw, src_tid in cur.fetchall():
            eids = name_to_eids.get(" ".join((pname or "").strip().lower().split()), [])
            try:
                tids = json.loads(seen_raw) if seen_raw else []
            except Exception:
                tids = []
            if src_tid:
                tids.append(src_tid)
            for eid in eids:
                for tid in tids:
                    if str(tid).strip():
                        pairs.add((str(tid).strip(), eid, "staging"))

    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='watchdog_extracted_people';")
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT name_or_alias, COALESCE(aliases_json, '[]'), COALESCE(seen_threads_json, '[]'), COALESCE(first_thread_id, '') "
            "FROM watchdog_extracted_people WHERE chat_id = ?;",
            (chat_id,),
        )
        for pname, aliases_raw, seen_raw, first_tid in cur.fetchall():
            keys = [" ".join((pname or "").strip().lower().split())]
            try:
                for al in json.loads(aliases_raw or "[]"):
                    keys.append(" ".join(str(al).strip().lower().split()))
            except Exception:
                pass
            matched_eids: Set[str] = set()
            for k in keys:
                matched_eids.update(name_to_eids.get(k, []))
            if not matched_eids:
                continue
            try:
                tids = json.loads(seen_raw) if seen_raw else []
            except Exception:
                tids = []
            if first_tid:
                tids.append(first_tid)
            for eid in matched_eids:
                for tid in tids:
                    if str(tid).strip():
                        pairs.add((str(tid).strip(), eid, "watchdog"))

    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_identifier_resolutions';")
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT thread_id, resolved_entity_id FROM thread_identifier_resolutions "
            "WHERE chat_id = ? AND status = 'resolved' AND resolved_entity_id IS NOT NULL;",
            (chat_id,),
        )
        for tid, eid in cur.fetchall():
            if tid and eid:
                pairs.add((str(tid).strip(), str(eid).strip(), "resolution"))

    facts_col = _discovered_facts_subject_col(cur)
    if facts_col:
        cur.execute(
            f"SELECT thread_id, COALESCE({facts_col}, '') FROM discovered_facts WHERE chat_id = ?;",
            (chat_id,),
        )
        for tid, subj_ent in cur.fetchall():
            if not tid or not subj_ent:
                continue
            for eid in name_to_eids.get(" ".join(subj_ent.strip().lower().split()), []):
                pairs.add((str(tid).strip(), eid, "fact"))

    added = 0
    for tid, eid, src in pairs:
        cur.execute(
            "INSERT OR IGNORE INTO thread_entities (chat_id, thread_id, entity_id, source) VALUES (?, ?, ?, ?);",
            (chat_id, tid, eid, src),
        )
        added += cur.rowcount

    cur.execute(
        "UPDATE chat_entities SET thread_count = ("
        "  SELECT COUNT(DISTINCT te.thread_id) FROM thread_entities te "
        "  WHERE te.chat_id = chat_entities.chat_id AND te.entity_id = chat_entities.entity_id"
        ") WHERE chat_id = ?;",
        (chat_id,),
    )
    conn.commit()
    return added


def recompute_cast_tiers(conn: sqlite3.Connection, chat_id: str, max_core: int = 30) -> Dict[str, Any]:
    """Deterministically assign cast_tier ('core' vs 'minor') based on role, flags, and salience."""
    ensure_entity_cast_schema(conn)
    cur = conn.cursor()
    cur.execute(
        "SELECT entity_id, name_or_alias, COALESCE(verified_role, ''), is_romantic, is_ex_partner, "
        "COALESCE(social_circle, 'unknown'), COALESCE(thread_count, 0), COALESCE(notes, '') "
        "FROM chat_entities WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected';",
        (chat_id,),
    )
    rows = cur.fetchall()
    if not rows:
        return {"core": 0, "minor": 0}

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

    fact_counts: Dict[str, int] = {}
    facts_col = _discovered_facts_subject_col(cur)
    if facts_col:
        cur.execute(
            f"SELECT COALESCE({facts_col}, ''), COUNT(*) FROM discovered_facts WHERE chat_id = ? GROUP BY {facts_col};",
            (chat_id,),
        )
        for s_ent, cnt in cur.fetchall():
            if s_ent:
                fact_counts[" ".join(s_ent.strip().lower().split())] = int(cnt)

    cur.execute("SELECT entity_id, thread_id FROM thread_entities WHERE chat_id = ?;", (chat_id,))
    ent_threads: Dict[str, Set[str]] = {}
    for eid, tid in cur.fetchall():
        ent_threads.setdefault(eid, set()).add(tid)

    always_core: List[str] = []
    candidates: List[Tuple[float, int, str]] = []
    for eid, name, role, is_rom, is_ex, circle, t_cnt, notes in rows:
        role_low = role.strip().lower()
        if role_low in PARTICIPANT_ROLES or bool(is_rom) or bool(is_ex):
            always_core.append(eid)
            continue
        tset = ent_threads.get(eid, set())
        eff_threads = max(int(t_cnt or 0), len(tset))
        hot_hits = len(tset & hot_tids)
        f_cnt = fact_counts.get(" ".join((name or "").strip().lower().split()), 0)
        circle_bonus = 2.0 if (circle or "").lower() in ("subject", "mutual") else 0.0
        notes_bonus = 1.0 if len((notes or "").strip()) > 20 else 0.0
        score = (hot_hits * 4.0) + (eff_threads * 2.0) + (f_cnt * 2.0) + circle_bonus + notes_bonus
        candidates.append((score, eff_threads, eid))

    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    remaining_slots = max(0, max_core - len(always_core))
    core_ids = set(always_core)
    for score, eff_threads, eid in candidates[:remaining_slots]:
        if len(rows) <= max_core or score >= 2.0 or eff_threads >= 2:
            core_ids.add(eid)

    for eid, *_ in rows:
        tier = "core" if eid in core_ids else "minor"
        cur.execute("UPDATE chat_entities SET cast_tier = ? WHERE chat_id = ? AND entity_id = ?;", (tier, chat_id, eid))
    conn.commit()
    return {"core": len(core_ids), "minor": len(rows) - len(core_ids)}


def mark_pair_confusable(
    conn: sqlite3.Connection,
    chat_id: str,
    entity_a: str,
    entity_b: str,
    reason: str,
) -> None:
    """Mark a pair of entities as confusable_distinct in entity_disambiguation_pairs."""
    ensure_entity_cast_schema(conn)
    a, b = sorted([entity_a.strip(), entity_b.strip()], key=str.lower)
    if not a or not b or a.lower() == b.lower():
        return
    cur = conn.cursor()
    cur.execute(
        "SELECT status, COALESCE(confusable_reason, '') FROM entity_disambiguation_pairs "
        "WHERE chat_id = ? AND lower(entity_a) = lower(?) AND lower(entity_b) = lower(?);",
        (chat_id, a, b),
    )
    row = cur.fetchone()
    now_iso = datetime.now(timezone.utc).isoformat()
    if row:
        cur.execute(
            "UPDATE entity_disambiguation_pairs SET is_confusable = 1, confusable_reason = ?, audited_at = ? "
            "WHERE chat_id = ? AND lower(entity_a) = lower(?) AND lower(entity_b) = lower(?);",
            (reason, now_iso, chat_id, a, b),
        )
    else:
        cur.execute(
            "INSERT INTO entity_disambiguation_pairs "
            "(chat_id, entity_a, entity_b, status, audited_at, reason, is_confusable, confusable_reason) "
            "VALUES (?, ?, ?, 'confusable_distinct', ?, ?, 1, ?);",
            (chat_id, a, b, now_iso, reason, reason),
        )


def detect_and_record_confusable_distinct(conn: sqlite3.Connection, chat_id: str) -> int:
    """Detect distinct entities sharing first name, specific role, or descriptor labels."""
    ensure_entity_cast_schema(conn)
    cur = conn.cursor()
    cur.execute(
        "SELECT entity_id, name_or_alias, COALESCE(verified_role, ''), "
        "COALESCE(source_labels, ''), COALESCE(associated_descriptors, '') "
        "FROM chat_entities WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected';",
        (chat_id,),
    )
    all_rows = cur.fetchall()
    participant_tokens: Set[str] = set()
    for _eid, pname, prole, _lbl, _desc in all_rows:
        if (prole or "").strip().lower() in PARTICIPANT_ROLES:
            for tok in re.findall(r"[^\W\d_]+", (pname or "").lower()):
                if len(tok) >= 3:
                    participant_tokens.add(tok)

    def _clean_desc_tokens(raw_lbl: str, raw_desc: str) -> Set[str]:
        cleaned_desc = re.sub(r"\bThreads:.*?(?:;|$)", " ", raw_desc or "", flags=re.IGNORECASE)
        cleaned_desc = re.split(r"(?:\bNOT\b|\bBoundaries\s*:|\bDistinct\s+from\b)", cleaned_desc, maxsplit=1, flags=re.IGNORECASE)[0]
        toks = _norm_tokens(f"{raw_lbl} {cleaned_desc}", min_len=4)
        return toks - participant_tokens

    ents = [r for r in all_rows if (r[2] or "").strip().lower() not in PARTICIPANT_ROLES]
    marked = 0
    for i in range(len(ents)):
        eid_a, name_a, role_a, lbl_a, desc_a = ents[i]
        first_a = (re.findall(r"[^\W\d_]+", name_a.lower()) or [""])[0]
        tok_a = _clean_desc_tokens(lbl_a, desc_a)
        role_al = role_a.strip().lower()
        for j in range(i + 1, len(ents)):
            eid_b, name_b, role_b, lbl_b, desc_b = ents[j]
            reasons: List[str] = []
            first_b = (re.findall(r"[^\W\d_]+", name_b.lower()) or [""])[0]
            if len(first_a) >= 3 and first_a == first_b and first_a not in participant_tokens:
                reasons.append(f"shared name '{first_a}'")
            role_bl = role_b.strip().lower()
            if role_al not in _GENERIC_ROLES and role_al == role_bl:
                reasons.append(f"shared role '{role_a.strip()}'")
            shared_toks = sorted(tok_a & _clean_desc_tokens(lbl_b, desc_b))
            if shared_toks:
                reasons.append(f"shared traits ({', '.join(shared_toks[:3])})")
            if reasons:
                mark_pair_confusable(conn, chat_id, name_a, name_b, "; ".join(reasons))
                marked += 1
    conn.commit()
    return marked


def get_confusable_warnings(conn: sqlite3.Connection, chat_id: str, entity_id: str) -> List[Dict[str, Any]]:
    """Collect all confusable-entity and ambiguous-identity warnings for one entity."""
    ensure_entity_cast_schema(conn)
    cur = conn.cursor()
    cur.execute(
        "SELECT entity_id, name_or_alias, COALESCE(verified_role, ''), COALESCE(cast_tier, 'core'), "
        "COALESCE(ambiguity_status, 'clear'), COALESCE(possible_same_as_json, '[]') "
        "FROM chat_entities WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected';",
        (chat_id,),
    )
    by_eid: Dict[str, Tuple[str, str, str]] = {}
    by_name: Dict[str, str] = {}
    target_row = None
    for eid, name, role, tier, amb, poss_raw in cur.fetchall():
        by_eid[eid] = (name, role, tier)
        by_name[(name or "").strip().lower()] = eid
        if eid == entity_id:
            target_row = (name, amb, poss_raw)
    if not target_row:
        return []

    target_name, amb_status, poss_raw = target_row
    warnings: List[Dict[str, Any]] = []
    seen_targets: Set[str] = set()

    try:
        for lnk in json.loads(poss_raw or "[]"):
            other_name = str(lnk.get("name") or lnk.get("entity_id") or "").strip()
            if not other_name:
                continue
            other_eid = by_name.get(other_name.lower(), other_name)
            seen_targets.add(other_eid.lower())
            warnings.append({
                "kind": "possible_same_as" if amb_status != "clear" else "linked_candidate",
                "other_entity_id": other_eid,
                "other_name": other_name,
                "reason": lnk.get("reason") or "Uncertain identity overlap from Watchdog — verify before merging or separating",
            })
    except Exception:
        pass

    cur.execute(
        "SELECT entity_a, entity_b, status, COALESCE(confusable_reason, ''), COALESCE(reason, '') "
        "FROM entity_disambiguation_pairs WHERE chat_id = ? AND (is_confusable = 1 OR status = 'confusable_distinct');",
        (chat_id,),
    )
    t_low = target_name.strip().lower()
    eid_low = entity_id.strip().lower()
    for ea, eb, st, creason, reason in cur.fetchall():
        ea_l, eb_l = ea.strip().lower(), eb.strip().lower()
        if ea_l in (t_low, eid_low):
            other_raw = eb
        elif eb_l in (t_low, eid_low):
            other_raw = ea
        else:
            continue
        other_eid = by_name.get(other_raw.strip().lower(), other_raw)
        if other_eid.lower() in seen_targets:
            continue
        seen_targets.add(other_eid.lower())
        o_name, o_role, o_tier = by_eid.get(other_eid, (other_raw, "", "unknown"))
        warnings.append({
            "kind": "confusable_distinct",
            "other_entity_id": other_eid,
            "other_name": o_name,
            "other_role": o_role,
            "other_tier": o_tier,
            "reason": creason or reason or "Distinct entity with overlapping traits/labels",
        })

    conf_labels = get_entity_confusable_labels(conn, chat_id).get(entity_id, [])
    if conf_labels:
        warnings.append({
            "kind": "shared_descriptor_labels",
            "other_entity_id": "",
            "other_name": ", ".join(conf_labels),
            "reason": "Polysemous descriptor shared by multiple distinct people",
        })
    return warnings


def get_thread_cast(conn: sqlite3.Connection, chat_id: str, thread_id: str) -> List[Dict[str, Any]]:
    """Return compact cast bios and confusable hints for all entities linked to a thread."""
    cur = conn.cursor()
    tbls = {
        r[0]
        for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    if "chat_entities" not in tbls:
        return []
    ensure_entity_cast_schema(conn)
    cur.execute(
        "SELECT ce.entity_id, ce.name_or_alias, COALESCE(ce.verified_role, ''), "
        "COALESCE(ce.social_circle, 'unknown'), COALESCE(ce.cast_tier, 'core'), COALESCE(ce.notes, '') "
        "FROM thread_entities te "
        "JOIN chat_entities ce ON te.chat_id = ce.chat_id AND te.entity_id = ce.entity_id "
        "WHERE te.chat_id = ? AND te.thread_id = ? AND LOWER(COALESCE(ce.confidence, '')) != 'rejected' "
        "ORDER BY CASE WHEN COALESCE(ce.cast_tier, 'core') = 'core' THEN 0 ELSE 1 END, ce.name_or_alias COLLATE NOCASE;",
        (chat_id, thread_id),
    )
    rows = cur.fetchall()
    out: List[Dict[str, Any]] = []
    for eid, name, role, circle, tier, notes in rows:
        warns = get_confusable_warnings(conn, chat_id, eid)
        conf_names = [w["other_name"] for w in warns if w.get("other_name")]
        out.append({
            "entity_id": eid,
            "name_or_alias": name,
            "verified_role": role,
            "social_circle": circle,
            "cast_tier": tier,
            "one_liner": _first_sentence(role if role else notes, max_len=90),
            "confusable_with": conf_names[:3],
        })
    return out


def format_thread_cast_header(cast_list: Optional[List[Dict[str, Any]]]) -> Optional[str]:
    """Format compact thread-scoped cast roster with confusable-entity hints."""
    if not cast_list:
        return None
    lines = [f"👥 THREAD CAST ({len(cast_list)}):"]
    for c in cast_list:
        conf = f" [⚠️ confusable with: {', '.join(c['confusable_with'])}]" if c.get("confusable_with") else ""
        lines.append(
            f"   • [{c['entity_id']}] {c['name_or_alias']} "
            f"({c['cast_tier']}, circle:{c['social_circle']}) — {c['one_liner']}{conf}"
        )
    return "\n".join(lines)
