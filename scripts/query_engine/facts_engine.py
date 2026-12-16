"""Discovered facts repository, 1:N quote evidence relations, and sphere tagging."""

import re
import json
import sqlite3
import datetime as dt_module
from typing import List, Dict, Any, Optional, Tuple, Set, Union

# Re-export thread inspection functions for backward compatibility
from .inspected_threads import (
    ensure_inspected_threads_table,
    mark_thread_inspected,
    get_inspected_threads,
    is_thread_inspected,
    get_thread_audit_and_facts,
    print_inspected_threads,
)
from common.spheres import (
    VALID_SPHERES_SET as VALID_SPHERES,
    get_sphere_category_aliases,
    get_sphere_target_agents,
    get_sphere_to_category,
)
from .quote_grounding import backfill_quotes_metadata, check_subject_sender_mismatch, enrich_quotes_from_db
from .fact_router_decider import (
    format_sphere_tags,
    merge_sphere_tags,
    merge_target_agents,
    parse_sphere_tags,
    sql_sphere_match_clause,
    sql_sphere_match_param,
    sql_target_agent_match_clause,
    sql_target_agent_match_param,
)

SPHERE_TO_CATEGORY: Dict[str, str] = get_sphere_to_category()
CATEGORY_TO_SPHERE: Dict[str, str] = {v: k for k, v in SPHERE_TO_CATEGORY.items()}

CATEGORY_ALIASES: Dict[str, Tuple[str, Optional[str]]] = {
    **get_sphere_category_aliases(),
    "biography": ("biography_timeline", None), "timeline": ("biography_timeline", None), "history": ("biography_timeline", None),
    "psychodynamics": ("psychodynamics", None), "defense": ("psychodynamics", None), "trauma": ("psychodynamics", None), "crisis": ("psychodynamics", None),
    "ocean": ("personality_ocean", None), "bigfive": ("personality_ocean", None), "traits": ("personality_ocean", None),
    "playbook": ("operational_playbook", None), "advice": ("operational_playbook", None), "rules": ("operational_playbook", None), "playbook_trigger": ("operational_playbook", None),
    "conflict": ("relational_conflict", None), "kłótnia": ("relational_conflict", None), "klotnia": ("relational_conflict", None), "argument": ("relational_conflict", None), "fight": ("relational_conflict", None), "rupture": ("relational_conflict", None), "relational_conflict": ("relational_conflict", None),
}

DEFAULT_TARGET_AGENTS: Dict[str, str] = {
    **get_sphere_target_agents(),
    "biography_timeline": "chapter-drafter", "psychodynamics": "forensic-thread-investigator",
    "personality_ocean": "chapter-drafter", "operational_playbook": "chapter-drafter", "relational_conflict": "chapter-drafter",
}


def normalize_category_and_sphere(raw_category: Optional[str], raw_sphere: Optional[str]) -> Tuple[str, Optional[str]]:
    """Normalize raw category and single/CSV sphere string to canonical pairs."""
    cat = (raw_category or "").strip().lower()
    sph = format_sphere_tags(parse_sphere_tags(raw_sphere))
    if sph and not cat:
        first_sph = parse_sphere_tags(sph)[0]
        return SPHERE_TO_CATEGORY[first_sph], sph
    if cat in CATEGORY_ALIASES:
        c, s = CATEGORY_ALIASES[cat]
        return c, sph or s
    if cat in SPHERE_TO_CATEGORY.values():
        return cat, sph or CATEGORY_TO_SPHERE.get(cat)
    if sph:
        first_sph = parse_sphere_tags(sph)[0]
        return cat or SPHERE_TO_CATEGORY[first_sph], sph
    return cat or "general_finding", sph


def extract_anchor_id_from_quote(quote: str) -> Optional[int]:
    """Attempt to extract anchor message ID from quote [#12345 | ...]."""
    m = re.search(r"\[#(\d+)", quote)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None
    return None


def ensure_facts_tables(conn: sqlite3.Connection) -> None:
    """Ensure inspected_threads, discovered_facts, and fact_quotes tables and indexes exist."""
    ensure_inspected_threads_table(conn)
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS discovered_facts (
        fact_id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL,
        thread_id TEXT,
        anchor_msg_id INTEGER,
        category TEXT NOT NULL,
        sphere_id TEXT,
        target_agent TEXT,
        fact_summary TEXT NOT NULL,
        verbatim_quote TEXT NOT NULL,
        discovered_by TEXT,
        created_at TEXT NOT NULL
    );
    """)
    cur.execute("PRAGMA table_info(discovered_facts);")
    f_cols = {c[1] for c in cur.fetchall()}
    if "subject" not in f_cols:
        cur.execute("ALTER TABLE discovered_facts ADD COLUMN subject TEXT DEFAULT '';")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_discovered_facts_chat ON discovered_facts(chat_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_discovered_facts_cat ON discovered_facts(chat_id, category);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_discovered_facts_sphere ON discovered_facts(chat_id, sphere_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_discovered_facts_thread ON discovered_facts(chat_id, thread_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_discovered_facts_subj ON discovered_facts(chat_id, subject);")

    # Table 2: 1:N Relation for Fact Quotes
    cur.execute("""
    CREATE TABLE IF NOT EXISTS fact_quotes (
        quote_id INTEGER PRIMARY KEY AUTOINCREMENT,
        fact_id INTEGER NOT NULL REFERENCES discovered_facts(fact_id) ON DELETE CASCADE,
        chat_id TEXT NOT NULL,
        thread_id TEXT,
        msg_id INTEGER NOT NULL,
        sender TEXT,
        timestamp TEXT,
        verbatim_quote TEXT NOT NULL,
        evidence_role TEXT DEFAULT 'core_evidence',
        created_at TEXT NOT NULL
    );
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_fact_quotes_fact_id ON fact_quotes(fact_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_fact_quotes_msg_id ON fact_quotes(chat_id, msg_id);")

    # One-time automated backward migration of single quotes into fact_quotes
    cur.execute("""
    INSERT INTO fact_quotes (fact_id, chat_id, thread_id, msg_id, verbatim_quote, created_at, evidence_role)
    SELECT f.fact_id, f.chat_id, f.thread_id, f.anchor_msg_id, f.verbatim_quote, f.created_at, 'core_evidence'
    FROM discovered_facts f
    WHERE f.anchor_msg_id IS NOT NULL AND length(trim(f.verbatim_quote)) > 0
      AND NOT EXISTS (
          SELECT 1 FROM fact_quotes fq WHERE fq.fact_id = f.fact_id AND fq.msg_id = f.anchor_msg_id
      );
    """)
    conn.commit()


def normalize_quote_entries(
    raw_quotes: Union[None, str, List[Union[str, Dict[str, Any]]]],
    fallback_quote: Optional[str] = None,
    default_anchor: Optional[int] = None,
    default_role: str = "core_evidence"
) -> List[Dict[str, Any]]:
    """Parse, extract anchor IDs, and normalize quotes into structured dictionaries."""
    normalized: List[Dict[str, Any]] = []

    items: List[Any] = []
    if isinstance(raw_quotes, list):
        items.extend(raw_quotes)
    elif isinstance(raw_quotes, str) and raw_quotes.strip():
        items.append(raw_quotes.strip())

    if fallback_quote and fallback_quote.strip() and not items:
        items.append(fallback_quote.strip())

    for item in items:
        if isinstance(item, dict):
            q_text = item.get("quote") or item.get("verbatim_quote") or ""
            if not str(q_text).strip():
                raise ValueError(
                    f"Quote object is missing non-empty 'quote' or 'verbatim_quote' key (got keys: {sorted(item.keys())})."
                )
            m_id = item.get("msg_id") or item.get("anchor_msg_id") or extract_anchor_id_from_quote(q_text) or default_anchor
            role = item.get("role") or item.get("evidence_role") or default_role
            sender = item.get("sender") or ""
            ts = item.get("timestamp") or item.get("date") or ""
            normalized.append({
                "msg_id": int(m_id) if m_id else 0,
                "verbatim_quote": str(q_text).strip(),
                "evidence_role": role,
                "sender": sender,
                "timestamp": ts,
            })
        elif isinstance(item, str) and item.strip():
            m_id = extract_anchor_id_from_quote(item) or default_anchor
            normalized.append({
                "msg_id": int(m_id) if m_id else 0,
                "verbatim_quote": item.strip(),
                "evidence_role": default_role,
                "sender": "",
                "timestamp": "",
            })
    return normalized


def record_discovered_fact(
    conn: sqlite3.Connection,
    chat_id: str,
    fact_summary: str,
    verbatim_quote: Optional[str] = None,
    quotes: Optional[List[Union[str, Dict[str, Any]]]] = None,
    category: Optional[str] = None,
    sphere_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    anchor_msg_id: Optional[int] = None,
    target_agent: Optional[str] = None,
    discovered_by: Optional[str] = None,
    subject: str = "",
    fact_id: Optional[int] = None,
    corroborate_with_system1: bool = True,
    default_role: str = "core_evidence",
    force: bool = False,
    route_with_system1: Optional[bool] = None,
) -> Dict[str, Any]:
    """Record an anchored discovered fact with 1:N quotes and System-1 routing/dedup."""
    ensure_facts_tables(conn)
    cur = conn.cursor()
    now_iso = dt_module.datetime.now(dt_module.timezone.utc).isoformat()
    canon_cat, canon_sph = normalize_category_and_sphere(category, sphere_id)
    agent = target_agent or DEFAULT_TARGET_AGENTS.get(canon_cat, "life-sphere-investigator")
    subj_val = (subject or "").strip()
    norm_quotes = enrich_quotes_from_db(
        conn, chat_id, normalize_quote_entries(quotes, fallback_quote=verbatim_quote, default_anchor=anchor_msg_id, default_role=default_role)
    )
    attribution_warnings = check_subject_sender_mismatch(subj_val, norm_quotes)
    if attribution_warnings and not force:
        return {
            "status": "error", "error": "attribution_mismatch", "fact_id": None,
            "chat_id": chat_id, "subject": subj_val, "fact_summary": fact_summary.strip(),
            "warnings": attribution_warnings,
            "message": (
                "Attribution mismatch: 'core_evidence' quote sender differs from subject. "
                "Use --quote-role trigger/reaction/context (or per-quote 'role' in JSON), or pass --force to override."
            ),
        }

    should_route = corroborate_with_system1 if route_with_system1 is None else route_with_system1
    if not fact_id and should_route:
        from .fact_router_decider import route_fact_with_system1
        routing = route_fact_with_system1(fact_summary=fact_summary, quotes=norm_quotes, category=canon_cat)
        if routing.get("routed"):
            if routing.get("sphere_id"):
                canon_sph = routing["sphere_id"]
            if routing.get("target_agent"):
                agent = routing["target_agent"]
            if (not category or canon_cat == "general_finding") and routing.get("primary_category"):
                canon_cat = routing["primary_category"]

    # 1. Explicit target fact_id requested
    target_fact_id = fact_id

    # 2. Automated System-1 Hybrid (Thread/Quote + Vector Top-K) Deduplication Check
    cand_embedding: Optional[List[float]] = None
    if not target_fact_id and corroborate_with_system1:
        from .fact_corroboration_decider import match_or_deduplicate_fact
        verdict, matched_id, rationale, cand_embedding = match_or_deduplicate_fact(
            conn=conn, chat_id=chat_id, candidate_summary=fact_summary,
            category=canon_cat, sphere_id=canon_sph, candidate_quotes=norm_quotes,
            subject=subj_val, thread_id=thread_id, target_agent=agent, return_embedding=True,
        )
        if verdict == "corroborates_existing" and matched_id:
            target_fact_id = matched_id

    # CASE A: Corroborate existing fact (Attach quotes + union spheres/targets)
    if target_fact_id:
        cur.execute("SELECT fact_id, fact_summary, sphere_id, coalesce(subject, ''), coalesce(target_agent, '') FROM discovered_facts WHERE fact_id = ? AND chat_id = ?;", (target_fact_id, chat_id))
        row = cur.fetchone()
        if row:
            added_quotes = 0
            for q in norm_quotes:
                cur.execute("SELECT count(*) FROM fact_quotes WHERE fact_id = ? AND msg_id = ?;", (target_fact_id, q["msg_id"]))
                if cur.fetchone()[0] == 0:
                    cur.execute("""
                    INSERT INTO fact_quotes (fact_id, chat_id, thread_id, msg_id, sender, timestamp, verbatim_quote, evidence_role, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """, (target_fact_id, chat_id, thread_id, q["msg_id"], q.get("sender", ""), q.get("timestamp", ""), q["verbatim_quote"], q.get("evidence_role", "core_evidence"), now_iso))
                    added_quotes += 1
            merged_sph = merge_sphere_tags(row[2], canon_sph)
            merged_ta = merge_target_agents(row[4], agent)
            if merged_sph != row[2] or merged_ta != (row[4] or ""):
                cur.execute("UPDATE discovered_facts SET sphere_id = ?, target_agent = ? WHERE fact_id = ?;", (merged_sph, merged_ta, target_fact_id))
                try:
                    cur.execute("UPDATE fact_embeddings SET sphere_id = ? WHERE fact_id = ?;", (merged_sph, target_fact_id))
                except sqlite3.OperationalError:
                    pass
            if subj_val and not (row[3] or "").strip():
                cur.execute("UPDATE discovered_facts SET subject = ? WHERE fact_id = ?;", (subj_val, target_fact_id))
                try:
                    cur.execute("UPDATE fact_embeddings SET subject = ? WHERE fact_id = ?;", (subj_val, target_fact_id))
                except sqlite3.OperationalError:
                    pass
            conn.commit()
            eff_tid = thread_id or (norm_quotes[0].get("thread_id") if norm_quotes else None)
            if eff_tid:
                try:
                    mark_thread_inspected(
                        conn,
                        chat_id,
                        eff_tid,
                        inspected_by=discovered_by or "agent",
                        stage="fact_extraction",
                        findings=row[1],
                        spheres=merged_sph or "",
                        coverage="full",
                    )
                except Exception:
                    pass
            return {
                "status": "corroborated", "action": "quotes_attached", "fact_id": target_fact_id,
                "fact_summary": row[1], "sphere_id": merged_sph, "target_agent": merged_ta,
                "quotes_added": added_quotes, "total_quotes_input": len(norm_quotes),
                "warnings": attribution_warnings, "forced": bool(force and attribution_warnings),
            }

    # CASE B: Create new fact + attach quotes
    primary_anchor = norm_quotes[0]["msg_id"] if norm_quotes and norm_quotes[0]["msg_id"] > 0 else anchor_msg_id
    primary_quote = norm_quotes[0]["verbatim_quote"] if norm_quotes else (verbatim_quote or "")

    cur.execute("""
    INSERT INTO discovered_facts (
        chat_id, thread_id, anchor_msg_id, category, sphere_id,
        target_agent, fact_summary, verbatim_quote, discovered_by, created_at, subject
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
    """, (
        chat_id, thread_id, primary_anchor, canon_cat, canon_sph,
        agent, fact_summary.strip(), primary_quote.strip(),
        discovered_by or "agent", now_iso, subj_val
    ))
    new_fact_id = cur.lastrowid

    for q in norm_quotes:
        cur.execute("""
        INSERT INTO fact_quotes (fact_id, chat_id, thread_id, msg_id, sender, timestamp, verbatim_quote, evidence_role, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, (new_fact_id, chat_id, thread_id, q["msg_id"], q.get("sender", ""), q.get("timestamp", ""), q["verbatim_quote"], q.get("evidence_role", "core_evidence"), now_iso))

    conn.commit()
    try:
        from .fact_corroboration_decider import upsert_fact_embedding
        upsert_fact_embedding(conn, new_fact_id, chat_id, canon_cat, canon_sph, fact_summary, primary_quote, subj_val, embedding=cand_embedding)
    except Exception:
        pass
    eff_tid = thread_id or (norm_quotes[0].get("thread_id") if norm_quotes else None)
    if eff_tid:
        try:
            cov = "full" if len(norm_quotes) >= 2 else "partial"
            mark_thread_inspected(
                conn,
                chat_id,
                eff_tid,
                inspected_by=discovered_by or "agent",
                stage="fact_extraction",
                findings=fact_summary.strip(),
                spheres=canon_sph or "",
                coverage=cov,
            )
        except Exception:
            pass
    return {
        "status": "success", "action": "created", "fact_id": new_fact_id, "chat_id": chat_id,
        "subject": subj_val, "thread_id": thread_id, "anchor_msg_id": primary_anchor,
        "category": canon_cat, "sphere_id": canon_sph, "target_agent": agent,
        "fact_summary": fact_summary.strip(), "quotes_count": len(norm_quotes),
        "created_at": now_iso, "warnings": attribution_warnings, "forced": bool(force and attribution_warnings),
    }


def record_facts_batch(
    conn: sqlite3.Connection,
    chat_id: str,
    facts: List[Dict[str, Any]],
    discovered_by: Optional[str] = None,
    default_thread_id: Optional[str] = None,
    default_subject: Optional[str] = None,
    corroborate_with_system1: bool = True,
    force: bool = False,
) -> Dict[str, Any]:
    """Batch record multiple discovered facts with 1:N quote support."""
    ensure_facts_tables(conn)
    recorded, skipped, rejected = [], [], []
    for idx, item in enumerate(facts):
        if not isinstance(item, dict):
            skipped.append({"index": idx, "reason": "item is not a JSON object", "keys": []})
            continue
        summary = item.get("summary") or item.get("fact_summary") or item.get("findings") or item.get("fact") or ""
        q_list = item.get("quotes") or item.get("evidence") or item.get("quotes_json")
        single_quote = item.get("quote") or item.get("verbatim_quote")
        if not summary or (not q_list and not single_quote):
            reason = "missing summary" if not summary else "missing quote/quotes"
            skipped.append({"index": idx, "reason": reason, "keys": sorted(item.keys())})
            continue
        item_res = record_discovered_fact(
            conn=conn, chat_id=chat_id, fact_summary=summary, verbatim_quote=single_quote,
            quotes=q_list, category=item.get("category") or item.get("suggested_category"),
            sphere_id=item.get("sphere") or item.get("sphere_id"),
            thread_id=item.get("thread_id") or default_thread_id,
            anchor_msg_id=item.get("anchor_msg_id"), target_agent=item.get("target_agent"),
            discovered_by=item.get("discovered_by") or discovered_by,
            subject=item.get("subject") or default_subject or "",
            fact_id=item.get("fact_id"), corroborate_with_system1=corroborate_with_system1,
            force=force or bool(item.get("force", False)),
        )
        if item_res.get("status") == "error":
            item_res["index"] = idx
            rejected.append(item_res)
        else:
            recorded.append(item_res)

    corroborated = [f for f in recorded if f.get("status") == "corroborated"]
    created = [f for f in recorded if f.get("status") != "corroborated"]
    return {
        "status": "error" if (rejected or (facts and not recorded)) else "success",
        "chat_id": chat_id, "recorded_count": len(recorded), "created_count": len(created),
        "corroborated_count": len(corroborated),
        "corroborated_fact_ids": [f["fact_id"] for f in corroborated if f.get("fact_id") is not None],
        "skipped_count": len(skipped), "skipped": skipped, "rejected_count": len(rejected),
        "rejected": rejected, "facts": recorded,
    }


def get_discovered_facts(
    conn: sqlite3.Connection,
    chat_id: str,
    category: Optional[str] = None,
    sphere_id: Optional[str] = None,
    target_agent: Optional[str] = None,
    thread_id: Optional[str] = None,
    subject: Optional[str] = None,
    include_quotes: bool = True,
    include_unscoped: bool = False,
) -> List[Dict[str, Any]]:
    """Retrieve filtered discovered facts with their linked 1:N quotes."""
    ensure_facts_tables(conn)
    cur = conn.cursor()
    sql = """
    SELECT fact_id, chat_id, thread_id, anchor_msg_id, category, sphere_id,
           target_agent, fact_summary, verbatim_quote, discovered_by, created_at, subject
    FROM discovered_facts
    WHERE 1=1
    """
    params: List[Any] = []
    if chat_id:
        sql += " AND chat_id = ?"
        params.append(chat_id)

    if subject and str(subject).strip():
        sql += " AND (lower(coalesce(subject, '')) = lower(?) OR coalesce(subject, '') = '')" if include_unscoped else " AND lower(coalesce(subject, '')) = lower(?)"
        params.append(str(subject).strip())

    if sphere_id:
        sql += f" AND {sql_sphere_match_clause('sphere_id')}"
        params.append(sql_sphere_match_param(sphere_id))
    elif category:
        canon_cat, canon_sph = normalize_category_and_sphere(category, None)
        sql += " AND (category = ? OR category LIKE ?)"
        params.extend([canon_cat, f"%{category}%"])

    if target_agent:
        sql += f" AND {sql_target_agent_match_clause('target_agent')}"
        params.append(sql_target_agent_match_param(target_agent))

    if thread_id:
        sql += " AND thread_id = ?"
        params.append(thread_id)

    sql += " ORDER BY fact_id ASC;"
    cur.execute(sql, params)
    rows = cur.fetchall()

    results = []
    for r in rows:
        fid = r[0]
        linked_quotes = []
        if include_quotes:
            cur.execute("""
            SELECT quote_id, msg_id, verbatim_quote, evidence_role, sender, timestamp
            FROM fact_quotes
            WHERE fact_id = ?
            ORDER BY quote_id ASC;
            """, (fid,))
            for qr in cur.fetchall():
                linked_quotes.append({
                    "quote_id": qr[0],
                    "msg_id": qr[1],
                    "verbatim_quote": qr[2],
                    "evidence_role": qr[3],
                    "sender": qr[4],
                    "timestamp": qr[5],
                })

        results.append({
            "fact_id": fid, "chat_id": r[1], "thread_id": r[2], "anchor_msg_id": r[3],
            "category": r[4], "sphere_id": r[5], "target_agent": r[6], "fact_summary": r[7],
            "verbatim_quote": r[8], "discovered_by": r[9], "created_at": r[10],
            "subject": r[11] or "", "quotes": linked_quotes,
        })
    return results


def export_chapter_evidence_package(
    conn: sqlite3.Connection,
    chat_id: str,
    target_chapter: Optional[str] = None,
    sphere_id: Optional[str] = None
) -> Dict[str, Any]:
    """Export complete evidence package with facts and linked quotes ready for Chapter Drafters."""
    facts = get_discovered_facts(conn, chat_id, sphere_id=sphere_id, include_quotes=True)
    return {
        "chat_id": chat_id,
        "target_chapter": target_chapter or "all",
        "total_facts": len(facts),
        "facts": facts
    }


from .facts_maintenance import delete_discovered_facts, print_discovered_facts  # noqa: E402, F401
