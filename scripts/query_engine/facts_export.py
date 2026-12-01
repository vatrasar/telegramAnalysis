"""Scoped fact export helpers for Chapter and Subsection Drafters.

Provides `--export-facts --fact-ids <id1,id2,...>` so subsection workers fetch
ONLY their assigned verified facts and verbatim quotes instead of dumping the
entire chat's `discovered_facts` table into every worker's context.
"""

import sqlite3
from typing import Any, Dict, List, Optional

from common.citation_tracker import format_citation_guidance, get_cited_quotes_map
from common.scope import get_chat_labels, is_all_chats_token
from .facts_engine import ensure_facts_tables
from .quote_grounding import backfill_quotes_metadata, format_quote_anchor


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
    chat_id: Optional[str],
    fact_ids: List[int],
    subject: Optional[str] = None,
) -> Dict[str, Any]:
    """Fetch only the specified `fact_ids` for `chat_id` (or all chats for `subject`), with linked quotes."""
    ensure_facts_tables(conn)
    if not fact_ids:
        return {"chat_id": chat_id or "all", "requested_ids": [], "total_facts": 0, "multi_chat": False, "facts": []}

    cur = conn.cursor()
    placeholders = ",".join("?" for _ in fact_ids)
    use_all = is_all_chats_token(chat_id) or chat_id is None
    if use_all:
        sql = f"""
        SELECT fact_id, chat_id, thread_id, anchor_msg_id, category, sphere_id,
               target_agent, fact_summary, verbatim_quote, discovered_by, created_at,
               coalesce(subject, '')
        FROM discovered_facts
        WHERE fact_id IN ({placeholders})
        """
        params: List[Any] = list(fact_ids)
        if subject and str(subject).strip():
            sql += " AND lower(coalesce(subject, '')) = lower(?)"
            params.append(str(subject).strip())
        sql += " ORDER BY fact_id ASC;"
    else:
        sql = f"""
        SELECT fact_id, chat_id, thread_id, anchor_msg_id, category, sphere_id,
               target_agent, fact_summary, verbatim_quote, discovered_by, created_at,
               coalesce(subject, '')
        FROM discovered_facts
        WHERE chat_id = ? AND fact_id IN ({placeholders})
        ORDER BY fact_id ASC;
        """
        params = [chat_id] + list(fact_ids)
    cur.execute(sql, params)
    rows = cur.fetchall()
    distinct_cids = sorted({str(r[1]) for r in rows if r[1]})
    chat_labels = get_chat_labels(conn, distinct_cids) if distinct_cids else {}
    multi_chat = use_all and len(distinct_cids) > 1
    citations_map = get_cited_quotes_map(conn, None if use_all else chat_id)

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
        backfill_quotes_metadata(conn, r[1], linked_quotes)
        anchor_id = r[3]
        locs = citations_map.get(anchor_id, [])
        facts.append(
            {
                "fact_id": fid,
                "chat_id": r[1],
                "chat_label": chat_labels.get(str(r[1]), str(r[1])),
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
        "chat_id": chat_id or "all",
        "requested_ids": fact_ids,
        "missing_ids": missing_ids,
        "total_facts": len(facts),
        "multi_chat": multi_chat,
        "facts": facts,
    }


def print_scoped_facts_package(res: Dict[str, Any], label: str = "SCOPED FACTS") -> None:
    """Render scoped facts and verbatim quotes in clean terminal format."""
    multi_chat = bool(res.get("multi_chat"))
    print("\n" + "=" * 80)
    print(f"📦 {label} (Total: {res['total_facts']} facts)")
    if res.get("missing_ids"):
        print(f"   ⚠️ Missing/unmatched fact IDs: {res['missing_ids']}")
    print("=" * 80)
    for f in res.get("facts", []):
        quotes_count = len(f.get("quotes", []))
        sph_tag = f" [Sphere {f['sphere_id']}]" if f.get("sphere_id") else ""
        chat_lbl = f.get("chat_label") or f.get("chat_id") or ""
        chat_tag = f" | Chat: {chat_lbl}" if multi_chat and chat_lbl else ""
        cite_tag = "⚠️ CITED" if f.get("is_cited") else "✓ UNCITED"
        print(f"\n[Fact #{f['fact_id']}]{sph_tag}{chat_tag} Category: {f['category']} | Quotes: {quotes_count} | {cite_tag}")
        print(f"  Summary: {f['fact_summary']}")
        for q in f.get("quotes", []):
            role_lbl = f"[{q['evidence_role']}]" if q.get("evidence_role") else ""
            anchor_lbl = format_quote_anchor(q, chat_lbl=chat_lbl, multi_chat=multi_chat)
            print(f"  ↳ {role_lbl} {anchor_lbl} {q['verbatim_quote']}")
    print("=" * 80 + "\n")
