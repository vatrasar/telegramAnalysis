"""Fact maintenance, deletion, and terminal output helpers for discovered_facts."""

import json
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from .facts_export import parse_fact_ids_arg
from .quote_grounding import DEFAULT_QUOTE_DISPLAY_CHARS, format_discovered_quote_line


def _table_exists(cur: sqlite3.Cursor, table_name: str) -> bool:
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?;", (table_name,))
    return cur.fetchone() is not None


def delete_discovered_facts(
    conn: sqlite3.Connection,
    chat_id: str,
    fact_ids: List[int],
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Delete one or more discovered facts and cascade-clean fact_quotes, fact_embeddings, and staging_facts."""
    unique_ids = list(dict.fromkeys(int(fid) for fid in fact_ids if int(fid) > 0))
    if not unique_ids:
        return {
            "status": "error",
            "error": "no_valid_fact_ids",
            "chat_id": chat_id,
            "deleted_count": 0,
            "deleted_facts": [],
            "not_found_ids": [],
            "quotes_deleted": 0,
            "reason": reason,
        }

    cur = conn.cursor()
    if not _table_exists(cur, "discovered_facts"):
        return {
            "status": "error",
            "error": "facts_table_missing",
            "chat_id": chat_id,
            "deleted_count": 0,
            "deleted_facts": [],
            "not_found_ids": unique_ids,
            "quotes_deleted": 0,
            "reason": reason,
        }

    ph = ",".join("?" for _ in unique_ids)
    cur.execute(
        f"""
        SELECT fact_id, fact_summary, sphere_id, coalesce(subject, '')
        FROM discovered_facts
        WHERE chat_id = ? AND fact_id IN ({ph})
        ORDER BY fact_id ASC;
        """,
        [chat_id, *unique_ids],
    )
    found_rows = cur.fetchall()
    found_ids = [int(r[0]) for r in found_rows]
    found_set = set(found_ids)
    not_found_ids = [fid for fid in unique_ids if fid not in found_set]

    if not found_ids:
        return {
            "status": "error",
            "error": "fact_not_found",
            "chat_id": chat_id,
            "deleted_count": 0,
            "deleted_facts": [],
            "not_found_ids": not_found_ids,
            "quotes_deleted": 0,
            "reason": reason,
        }

    fph = ",".join("?" for _ in found_ids)
    quotes_per_fact: Dict[int, int] = {}
    quotes_deleted = 0
    if _table_exists(cur, "fact_quotes"):
        cur.execute(
            f"SELECT fact_id, count(*) FROM fact_quotes WHERE chat_id = ? AND fact_id IN ({fph}) GROUP BY fact_id;",
            [chat_id, *found_ids],
        )
        quotes_per_fact = {int(r[0]): int(r[1]) for r in cur.fetchall()}
        cur.execute(
            f"DELETE FROM fact_quotes WHERE chat_id = ? AND fact_id IN ({fph});",
            [chat_id, *found_ids],
        )
        quotes_deleted = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else sum(quotes_per_fact.values())

    if _table_exists(cur, "fact_embeddings"):
        cur.execute(f"DELETE FROM fact_embeddings WHERE fact_id IN ({fph});", found_ids)

    if _table_exists(cur, "staging_facts"):
        cur.execute(
            f"UPDATE staging_facts SET promoted_fact_id = NULL WHERE promoted_fact_id IN ({fph});",
            found_ids,
        )

    cur.execute(
        f"DELETE FROM discovered_facts WHERE chat_id = ? AND fact_id IN ({fph});",
        [chat_id, *found_ids],
    )
    conn.commit()

    deleted_facts = [
        {
            "fact_id": int(r[0]),
            "fact_summary": r[1],
            "sphere_id": r[2],
            "subject": r[3],
            "quotes_deleted": quotes_per_fact.get(int(r[0]), 0),
        }
        for r in found_rows
    ]
    return {
        "status": "success",
        "chat_id": chat_id,
        "deleted_count": len(deleted_facts),
        "deleted_facts": deleted_facts,
        "not_found_ids": not_found_ids,
        "quotes_deleted": quotes_deleted,
        "reason": reason,
    }


def handle_delete_facts_action(args: Any, resolved_chat_id: Optional[str]) -> bool:
    """Handle CLI --delete-fact / --delete-facts flag."""
    raw_ids = getattr(args, "delete_fact", None)
    if not raw_ids:
        return False
    if not resolved_chat_id:
        print("[!] Error: Please specify chat using -C <chat_id> for --delete-fact.", file=sys.stderr)
        sys.exit(1)

    fact_ids = parse_fact_ids_arg(raw_ids)
    if not fact_ids:
        print(f"[!] Error: Invalid fact ID(s) for --delete-fact: '{raw_ids}'. Provide integers (e.g. 9 or 9,10,21).", file=sys.stderr)
        sys.exit(1)

    conn = sqlite3.connect(args.db)
    res = delete_discovered_facts(conn, resolved_chat_id, fact_ids, reason=getattr(args, "reason", None))
    conn.close()

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if res.get("status") != "success":
            sys.exit(1)
        return True

    if res.get("status") != "success":
        print(
            f"[!] Error: Could not delete fact(s) {fact_ids} in chat '{resolved_chat_id}' ({res.get('error')}).",
            file=sys.stderr,
        )
        sys.exit(1)

    reason_str = f" | Reason: {res['reason']}" if res.get("reason") else ""
    print(f"\n[✓] Deleted {res['deleted_count']} fact(s) and {res['quotes_deleted']} linked quote(s) from chat {resolved_chat_id}{reason_str}.")
    for df in res.get("deleted_facts", []):
        print(f"    - Deleted Fact #{df['fact_id']} ({df['quotes_deleted']} quotes): {df['fact_summary']}")
    if res.get("not_found_ids"):
        print(f"[!] Warning: Fact ID(s) not found in chat {resolved_chat_id}: {res['not_found_ids']}", file=sys.stderr)
    print("")
    return True


def print_discovered_facts(
    facts: List[Dict[str, Any]],
    filter_label: Optional[str] = None,
    max_quote_chars: int = DEFAULT_QUOTE_DISPLAY_CHARS,
) -> None:
    """Pretty print discovered facts and their linked quotes in terminal format."""
    print("\n" + "=" * 80)
    title = "📋 DISCOVERED FACTS & LINKED EVIDENCE"
    if filter_label:
        title += f" [{filter_label}]"
    print(title)
    print("=" * 80)

    if not facts:
        print("  (No facts recorded yet for this criteria)")
        print("=" * 80 + "\n")
        return

    seen_quotes: Set[Tuple[int, str]] = set()
    for f in facts:
        subj_str = f"Subject: {f['subject']} | " if f.get("subject") else ""
        sph_str = f"Sphere {f['sphere_id']} | " if f.get("sphere_id") else ""
        tid_str = f"Thread: {f['thread_id']} | " if f.get("thread_id") else ""
        quotes_count = len(f.get("quotes", []))
        print(f"\n[Fact #{f['fact_id']}] {subj_str}{sph_str}Category: {f['category']} | Quotes: {quotes_count}")
        print(f"  {tid_str}Discovered by: {f['discovered_by']} ({f['created_at'][:10]})")
        print(f"  Summary: {f['fact_summary']}")
        for q in f.get("quotes", []):
            print(format_discovered_quote_line(q, seen_quotes, max_chars=max_quote_chars))
    print("\n" + "=" * 80 + "\n")


def print_record_fact_outcome(res: Dict[str, Any], resolved_chat_id: str, as_json: bool) -> None:
    """Print single-fact record outcome and exit(1) on attribution mismatch rejection."""
    if as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if res.get("status") == "error":
            sys.exit(1)
        return

    if res.get("status") == "error":
        print(f"\n[!] Error: Fact NOT recorded for chat {resolved_chat_id} ({res.get('error', 'error')}).", file=sys.stderr)
        for w in res.get("warnings", []):
            print(f"    [!] ATTRIBUTION MISMATCH: {w}", file=sys.stderr)
        if res.get("message"):
            print(f"    Fix: {res['message']}", file=sys.stderr)
        print("", file=sys.stderr)
        sys.exit(1)

    forced_tag = " [FORCED]" if res.get("forced") else ""
    if res.get("status") == "corroborated":
        print(f"\n[✓] Corroborated existing Fact #{res['fact_id']} for chat {resolved_chat_id}{forced_tag}.")
        print(f"    Summary: {res.get('fact_summary')}")
        print(f"    Attached {res.get('quotes_added', 0)} new quotes to existing fact. Total input: {res.get('total_quotes_input', 0)}")
    else:
        print(f"\n[✓] Recorded new Fact #{res['fact_id']} for chat {resolved_chat_id} ({res.get('quotes_count', 1)} quotes){forced_tag}.")
        print(f"    Category: {res['category']} | Sphere: {res['sphere_id'] or 'None'} | Target: {res['target_agent']}")
        print(f"    Summary: {res['fact_summary']}")
    for w in res.get("warnings", []):
        print(f"    [!] ATTRIBUTION WARNING (forced override): {w}")
    print("")


def print_record_facts_batch_outcome(
    res: Dict[str, Any],
    resolved_chat_id: str,
    total_input: int,
    as_json: bool,
) -> None:
    """Print batch-fact record outcome and exit(1) if any item was rejected or 0 recorded."""
    has_rejected = res.get("rejected_count", 0) > 0
    if as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if has_rejected or (total_input and res["recorded_count"] == 0):
            sys.exit(1)
        return

    if total_input and res["recorded_count"] == 0 and not has_rejected:
        print(
            f"[!] Error: Recorded 0 of {total_input} facts into evidence repository for chat {resolved_chat_id}. "
            "Each item requires 'summary' (or 'fact_summary'/'findings') and 'quote' (or 'quotes').",
            file=sys.stderr,
        )
        for s in res.get("skipped", []):
            print(f"    - Item #{s.get('index')}: {s.get('reason')} (got keys: {s.get('keys', [])})", file=sys.stderr)
        sys.exit(1)

    if res["recorded_count"] > 0:
        created_cnt = res.get("created_count", res["recorded_count"])
        corrob_cnt = res.get("corroborated_count", 0)
        print(
            f"\n[✓] Processed {res['recorded_count']} fact(s) for chat {resolved_chat_id} "
            f"({created_cnt} new, {corrob_cnt} corroborated)."
        )
        for f in res.get("facts", []):
            forced_tag = " [FORCED]" if f.get("forced") else ""
            if f.get("status") == "corroborated":
                print(
                    f"    - Corroborated existing Fact #{f['fact_id']} "
                    f"(+{f.get('quotes_added', 0)} quotes){forced_tag}: {f.get('fact_summary', '')}"
                )
            else:
                print(
                    f"    - Recorded new Fact #{f['fact_id']} "
                    f"({f.get('quotes_count', 1)} quotes){forced_tag}: {f.get('fact_summary', '')}"
                )
            for w in f.get("warnings", []):
                print(f"      [!] ATTRIBUTION WARNING (forced override): {w}")

    if res.get("skipped_count", 0) > 0:
        print(f"[!] Warning: Skipped {res['skipped_count']} invalid item(s):", file=sys.stderr)
        for s in res.get("skipped", []):
            print(f"    - Item #{s.get('index')}: {s.get('reason')} (got keys: {s.get('keys', [])})", file=sys.stderr)

    if has_rejected:
        print(
            f"[!] Error: Rejected {res['rejected_count']} fact(s) in batch due to attribution mismatch (NOT recorded):",
            file=sys.stderr,
        )
        for r in res.get("rejected", []):
            print(f"    - Item #{r.get('index')}: {r.get('fact_summary', '')}", file=sys.stderr)
            for w in r.get("warnings", []):
                print(f"      [!] {w}", file=sys.stderr)
        print(
            "    Fix: Set per-quote '\"role\": \"trigger\"|\"reaction\"|\"context\"' in JSON for interlocutor quotes, "
            "or re-run with --force (or item-level '\"force\": true') to override.",
            file=sys.stderr,
        )
        sys.exit(1)
    print()
