"""Thread inspection state tracking and reconnaissance catalog for query engine."""

import sqlite3
import datetime as dt_module
from typing import List, Dict, Any, Optional, Tuple
from .thread_locks import release_thread_read_lock


def ensure_inspected_threads_table(conn: sqlite3.Connection) -> None:
    """Ensure inspected_threads table and required indexes exist."""
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS inspected_threads (
        chat_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        inspected_by TEXT NOT NULL,
        stage TEXT NOT NULL,
        findings_summary TEXT,
        thematic_tags TEXT,
        covered_spheres TEXT,
        inspected_at TEXT NOT NULL,
        coverage TEXT DEFAULT 'full',
        entities_detected TEXT,
        unresolved_pronouns TEXT,
        PRIMARY KEY (chat_id, thread_id)
    );
    """)
    cur.execute("PRAGMA table_info(inspected_threads);")
    cols = {c[1] for c in cur.fetchall()}
    if "coverage" not in cols:
        cur.execute("ALTER TABLE inspected_threads ADD COLUMN coverage TEXT DEFAULT 'full';")
    if "entities_detected" not in cols:
        cur.execute("ALTER TABLE inspected_threads ADD COLUMN entities_detected TEXT;")
    if "unresolved_pronouns" not in cols:
        cur.execute("ALTER TABLE inspected_threads ADD COLUMN unresolved_pronouns TEXT;")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_inspected_threads_chat ON inspected_threads(chat_id);")
    conn.commit()


def _merge_delimited(
    existing: Optional[str],
    incoming: Optional[str],
    sep: str = ",",
    case_insensitive: bool = True,
    sort_items: bool = False,
    uppercase: bool = False,
) -> str:
    """Merge two delimited strings, dropping empty tokens and deduplicating."""
    split_char = sep.strip() or sep
    seen: set = set()
    items: List[str] = []
    for raw_val in (existing, incoming):
        if not raw_val:
            continue
        for token in str(raw_val).split(split_char):
            cleaned = token.strip()
            if not cleaned:
                continue
            if uppercase:
                cleaned = cleaned.upper()
            key = cleaned.lower() if case_insensitive else cleaned
            if key not in seen:
                seen.add(key)
                items.append(cleaned)
    if sort_items:
        items.sort()
    return sep.join(items)


def _merge_inspectors(existing: Optional[str], incoming: Optional[str]) -> str:
    """Merge inspector roles, dropping generic 'agent' when concrete roles exist."""
    merged = _merge_delimited(existing, incoming, sep=",", case_insensitive=True)
    if not merged:
        return ""
    tokens = [t.strip() for t in merged.split(",") if t.strip()]
    concrete = [t for t in tokens if t.lower() != "agent"]
    return ",".join(concrete if concrete else tokens)


def _merge_findings(existing: Optional[str], incoming: Optional[str]) -> str:
    """Merge findings summaries separated by ' | ' without duplicates or empty edges."""
    seen: set = set()
    parts: List[str] = []
    for raw_val in (existing, incoming):
        if not raw_val:
            continue
        for seg in str(raw_val).split(" | "):
            cleaned = seg.strip()
            if not cleaned:
                continue
            if cleaned not in seen:
                seen.add(cleaned)
                parts.append(cleaned)
    return " | ".join(parts)


def mark_thread_inspected(
    conn: sqlite3.Connection,
    chat_id: str,
    thread_id: str,
    inspected_by: str = "agent",
    stage: str = "entity_discovery",
    findings: str = "",
    tags: str = "",
    spheres: str = "",
    coverage: str = "full",
    entities_detected: str = "",
    unresolved_pronouns: str = "",
) -> Dict[str, Any]:
    """Mark a thread as inspected/read so subsequent stages do not re-read it blindly."""
    ensure_inspected_threads_table(conn)
    cur = conn.cursor()
    now_iso = dt_module.datetime.now(dt_module.timezone.utc).isoformat()

    cur.execute(
        """
        SELECT inspected_by, stage, findings_summary, thematic_tags,
               covered_spheres, coverage, entities_detected, unresolved_pronouns
        FROM inspected_threads
        WHERE chat_id = ? AND thread_id = ?;
        """,
        (chat_id, thread_id),
    )
    existing = cur.fetchone()
    if existing:
        merged_by = _merge_inspectors(existing[0], inspected_by) or "agent"
        merged_stage = _merge_delimited(existing[1], stage, sep=",", case_insensitive=True) or "entity_discovery"
        merged_findings = _merge_findings(existing[2], findings)
        merged_tags = _merge_delimited(existing[3], tags, sep=",", case_insensitive=True)
        merged_spheres = _merge_delimited(
            existing[4], spheres, sep=",", case_insensitive=True, sort_items=True, uppercase=True
        )
        merged_coverage = "full" if (existing[5] == "full" or coverage == "full") else "partial"
        merged_entities = _merge_delimited(existing[6], entities_detected, sep="; ", case_insensitive=True)
        merged_pronouns = _merge_delimited(existing[7], unresolved_pronouns, sep="; ", case_insensitive=True)
    else:
        merged_by = _merge_inspectors("", inspected_by) or "agent"
        merged_stage = _merge_delimited("", stage, sep=",", case_insensitive=True) or "entity_discovery"
        merged_findings = _merge_findings("", findings)
        merged_tags = _merge_delimited("", tags, sep=",", case_insensitive=True)
        merged_spheres = _merge_delimited(
            "", spheres, sep=",", case_insensitive=True, sort_items=True, uppercase=True
        )
        merged_coverage = "full" if coverage == "full" else "partial"
        merged_entities = _merge_delimited("", entities_detected, sep="; ", case_insensitive=True)
        merged_pronouns = _merge_delimited("", unresolved_pronouns, sep="; ", case_insensitive=True)

    cur.execute("""
    INSERT INTO inspected_threads (
        chat_id, thread_id, inspected_by, stage, findings_summary, thematic_tags,
        covered_spheres, inspected_at, coverage, entities_detected, unresolved_pronouns
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(chat_id, thread_id) DO UPDATE SET
        inspected_by = excluded.inspected_by,
        stage = excluded.stage,
        findings_summary = excluded.findings_summary,
        thematic_tags = excluded.thematic_tags,
        covered_spheres = excluded.covered_spheres,
        inspected_at = excluded.inspected_at,
        coverage = excluded.coverage,
        entities_detected = excluded.entities_detected,
        unresolved_pronouns = excluded.unresolved_pronouns;
    """, (
        chat_id, thread_id, merged_by, merged_stage, merged_findings, merged_tags,
        merged_spheres, now_iso, merged_coverage, merged_entities, merged_pronouns,
    ))

    # Also synchronize with thread_audit_checklist if table exists
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_audit_checklist';")
    if cur.fetchone()[0] > 0:
        cur.execute("""
        UPDATE thread_audit_checklist
        SET status = CASE WHEN status = 'pending' THEN 'completed' ELSE status END,
            findings_summary = coalesce(findings_summary || ' | ', '') || ?,
            updated_at = ?
        WHERE chat_id = ? AND thread_id = ?;
        """, (f"[Inspected in {merged_stage} by {merged_by}] {findings}".strip(), now_iso, chat_id, thread_id))

    release_thread_read_lock(conn, chat_id, thread_id)
    conn.commit()
    return {
        "status": "success",
        "chat_id": chat_id,
        "thread_id": thread_id,
        "inspected_by": merged_by,
        "stage": merged_stage,
        "coverage": merged_coverage,
        "entities_detected": merged_entities,
        "unresolved_pronouns": merged_pronouns,
        "covered_spheres": merged_spheres,
        "inspected_at": now_iso,
    }


def get_inspected_threads(
    conn: sqlite3.Connection,
    chat_id: str,
    sphere_id: Optional[str] = None,
    tag: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Retrieve catalog of threads inspected in the database."""
    ensure_inspected_threads_table(conn)
    cur = conn.cursor()
    sql = """
    SELECT thread_id, inspected_by, stage, findings_summary, thematic_tags, covered_spheres, inspected_at
    FROM inspected_threads
    WHERE chat_id = ?
    """
    params: List[Any] = [chat_id]
    if sphere_id:
        sql += " AND (covered_spheres LIKE ? OR covered_spheres LIKE ?)"
        params.extend([f"%{sphere_id}%", f"%{sphere_id.upper()}%"])
    if tag:
        sql += " AND thematic_tags LIKE ?"
        params.append(f"%{tag}%")
    sql += " ORDER BY inspected_at DESC;"

    cur.execute(sql, params)
    rows = cur.fetchall()
    results = []
    for r in rows:
        results.append({
            "thread_id": r[0],
            "inspected_by": r[1],
            "stage": r[2],
            "findings_summary": r[3] or "",
            "thematic_tags": r[4] or "",
            "covered_spheres": r[5] or "",
            "inspected_at": r[6],
        })
    return results


def is_thread_inspected(conn: sqlite3.Connection, chat_id: str, thread_id: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Check if a specific thread has already been inspected."""
    ensure_inspected_threads_table(conn)
    cur = conn.cursor()
    cur.execute("""
    SELECT inspected_by, stage, findings_summary, thematic_tags, covered_spheres, inspected_at,
           coverage, entities_detected, unresolved_pronouns
    FROM inspected_threads
    WHERE chat_id = ? AND thread_id = ?;
    """, (chat_id, thread_id))
    row = cur.fetchone()
    if row:
        return True, {
            "inspected_by": row[0],
            "stage": row[1],
            "findings_summary": row[2] or "",
            "thematic_tags": row[3] or "",
            "covered_spheres": row[4] or "",
            "inspected_at": row[5],
            "coverage": row[6] or "full",
            "entities_detected": row[7] or "",
            "unresolved_pronouns": row[8] or "",
        }
    return False, None


def get_thread_audit_and_facts(
    conn: sqlite3.Connection,
    chat_id: str,
    thread_id: str
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Retrieve audit cache and compiled facts/quotes for a thread."""
    ensure_inspected_threads_table(conn)
    cur = conn.cursor()

    # 1. Audit metadata
    audit_data = None
    cur.execute("""
    SELECT inspected_by, stage, findings_summary, thematic_tags, covered_spheres, inspected_at,
           coverage, entities_detected, unresolved_pronouns
    FROM inspected_threads
    WHERE chat_id = ? AND thread_id = ?;
    """, (chat_id, thread_id))
    arow = cur.fetchone()
    if arow:
        audit_data = {
            "inspected_by": arow[0],
            "stage": arow[1],
            "findings_summary": arow[2] or "",
            "thematic_tags": arow[3] or "",
            "covered_spheres": arow[4] or "",
            "inspected_at": arow[5],
            "coverage": arow[6] or "full",
            "entities_detected": arow[7] or "",
            "unresolved_pronouns": arow[8] or "",
        }

    # 2. Discovered facts & quotes for this thread
    facts: List[Dict[str, Any]] = []
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='discovered_facts';")
    if cur.fetchone()[0] > 0:
        cur.execute("""
        SELECT fact_id, category, sphere_id, fact_summary, target_agent, discovered_by, created_at,
               anchor_msg_id, verbatim_quote
        FROM discovered_facts
        WHERE chat_id = ? AND thread_id = ?
        ORDER BY fact_id ASC;
        """, (chat_id, thread_id))
        f_rows = cur.fetchall()
        for f in f_rows:
            fid = f[0]
            quotes = []
            cur.execute("""
            SELECT quote_id, msg_id, verbatim_quote, evidence_role, sender, timestamp
            FROM fact_quotes
            WHERE fact_id = ?
            ORDER BY quote_id ASC;
            """, (fid,))
            for q in cur.fetchall():
                quotes.append({
                    "quote_id": q[0],
                    "msg_id": q[1],
                    "verbatim_quote": q[2],
                    "evidence_role": q[3],
                    "sender": q[4],
                    "timestamp": q[5],
                })
            facts.append({
                "fact_id": fid,
                "category": f[1],
                "sphere_id": f[2],
                "fact_summary": f[3],
                "target_agent": f[4],
                "discovered_by": f[5],
                "created_at": f[6],
                "anchor_msg_id": f[7],
                "verbatim_quote": f[8],
                "quotes": quotes
            })

    return audit_data, facts


def print_inspected_threads(threads: List[Dict[str, Any]], chat_id: str) -> None:
    """Pretty print inspected threads catalog in terminal format."""
    print("\n" + "=" * 80)
    print(f"🔍 INSPECTED THREADS RECONNAISSANCE CATALOG (Chat: {chat_id})")
    print(f"Total Inspected: {len(threads)} threads")
    print("=" * 80)

    if not threads:
        print("  (No threads marked as inspected yet)")
        print("=" * 80 + "\n")
        return

    print(f"{'Thread ID':<12} {'Stage':<18} {'Inspector':<20} {'Spheres':<10} {'Inspected At'}")
    print("-" * 80)
    for t in threads:
        sph = t.get("covered_spheres") or "-"
        print(f"{t['thread_id']:<12} {t['stage']:<18} {t['inspected_by']:<20} {sph:<10} {t['inspected_at'][:16]}")
        if t.get("findings_summary"):
            summary_snippet = t['findings_summary'][:75] + ("..." if len(t['findings_summary']) > 75 else "")
            print(f"  ↳ Findings: {summary_snippet}")
    print("=" * 80 + "\n")
