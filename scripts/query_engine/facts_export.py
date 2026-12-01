"""Scoped fact export helpers for Chapter and Subsection Drafters.

Provides `--export-facts --fact-ids <id1,id2,...>` so subsection workers fetch
ONLY their assigned verified facts and verbatim quotes instead of dumping the
entire chat's `discovered_facts` table into every worker's context.
"""

import sqlite3
from typing import Any, Dict, List, Optional

from common.citation_tracker import format_citation_guidance, get_cited_quotes_map
from .facts_engine import ensure_facts_tables


def parse_fact_ids_arg(raw: Optional[str]) -> List[int]:
    """Parse comma- or space-separated fact IDs (accepts optional '#' prefix)."""
    if not raw:
        return []
    tokens = raw.replace(",", " ").split()
    ids: List[int] = []
    seen = set()
    for tok in tokens:
        cleaned = tok.strip().lstrip("#")
        if not cleaned:
            continue
        try:
            fid = int(cleaned)
        except ValueError:
            continue
        if fid not in seen:
            seen.add(fid)
            ids.append(fid)
    return ids


def export_facts_by_ids(
    conn: sqlite3.Connection,
    chat_id: str,
    fact_ids: List[int],
) -> Dict[str, Any]:
    """Fetch only the specified `fact_ids` for `chat_id`, with linked quotes and citation status."""
    ensure_facts_tables(conn)
    if not fact_ids:
        return {"chat_id": chat_id, "requested_ids": [], "total_facts": 0, "facts": []}

    cur = conn.cursor()
    placeholders = ",".join("?" for _ in fact_ids)
    cur.execute(
        f"""
        SELECT fact_id, chat_id, thread_id, anchor_msg_id, category, sphere_id,
               target_agent, fact_summary, verbatim_quote, discovered_by, created_at,
               coalesce(subject, '')
        FROM discovered_facts
        WHERE chat_id = ? AND fact_id IN ({placeholders})
        ORDER BY fact_id ASC;
        """,
        [chat_id] + fact_ids,
    )
    rows = cur.fetchall()
    citations_map = get_cited_quotes_map(conn, chat_id)

    facts: List[Dict[str, Any]] = []
    for r in rows:
        fid = r[0]
        cur.execute(
            """
            SELECT quote_id, msg_id, thread_id, sender, timestamp, verbatim_quote, evidence_role
            FROM fact_quotes
            WHERE fact_id = ?
            ORDER BY quote_id ASC;
            """,
            (fid,),
        )
        linked_quotes = [
            {
                "quote_id": qr[0],
                "msg_id": qr[1],
                "thread_id": qr[2],
                "sender": qr[3],
                "timestamp": qr[4],
                "verbatim_quote": qr[5],
                "evidence_role": qr[6],
            }
            for qr in cur.fetchall()
        ]
        if not linked_quotes and r[8]:
            linked_quotes.append(
                {
                    "quote_id": None,
                    "msg_id": r[3],
                    "thread_id": r[2],
                    "sender": None,
                    "timestamp": None,
                    "verbatim_quote": r[8],
                    "evidence_role": "primary_evidence",
                }
            )
        anchor_id = r[3]
        locs = citations_map.get(anchor_id, [])
        facts.append(
            {
                "fact_id": fid,
                "chat_id": r[1],
                "thread_id": r[2],
                "anchor_msg_id": anchor_id,
                "category": r[4],
                "sphere_id": r[5],
                "target_agent": r[6],
                "fact_summary": r[7],
                "verbatim_quote": r[8],
                "discovered_by": r[9],
                "created_at": r[10],
                "subject": r[11] or "",
                "is_cited": bool(locs),
                "citation_guidance": format_citation_guidance(bool(locs), locs),
                "quotes": linked_quotes,
            }
        )

    found_ids = {f["fact_id"] for f in facts}
    missing_ids = [fid for fid in fact_ids if fid not in found_ids]
    return {
        "chat_id": chat_id,
        "requested_ids": fact_ids,
        "missing_ids": missing_ids,
        "total_facts": len(facts),
        "facts": facts,
    }


def print_scoped_facts_package(res: Dict[str, Any], label: str = "SCOPED FACTS") -> None:
    """Render scoped facts and verbatim quotes in clean terminal format."""
    print("\n" + "=" * 80)
    print(f"📦 {label} (Total: {res['total_facts']} facts)")
    if res.get("missing_ids"):
        print(f"   ⚠️ Missing/unmatched fact IDs: {res['missing_ids']}")
    print("=" * 80)
    for f in res.get("facts", []):
        quotes_count = len(f.get("quotes", []))
        sph_tag = f" [Sphere {f['sphere_id']}]" if f.get("sphere_id") else ""
        cite_tag = "⚠️ CITED" if f.get("is_cited") else "✓ UNCITED"
        print(f"\n[Fact #{f['fact_id']}]{sph_tag} Category: {f['category']} | Quotes: {quotes_count} | {cite_tag}")
        print(f"  Summary: {f['fact_summary']}")
        for q in f.get("quotes", []):
            role_lbl = f"[{q['evidence_role']}]" if q.get("evidence_role") else ""
            print(f"  ↳ {role_lbl} [#{q['msg_id']}] {q['verbatim_quote']}")
    print("=" * 80 + "\n")
