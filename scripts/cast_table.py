#!/usr/bin/env python3
"""CLI for SQLite-staged Cast of Characters drafting, System-1 verification, and Markdown rendering."""

import argparse
import json
import os
import sys
from typing import List

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from common.db import connect_db
from cast_engine import (
    delete_cast_row,
    list_cast_rows,
    list_missing_entities,
    upsert_cast_row,
    upsert_cast_rows_batch,
    verify_cast_rows,
    write_cast_markdown,
)


def _parse_msg_ids(raw: str) -> List[int]:
    parts = [p.strip().lstrip("#") for p in raw.split(",") if p.strip()]
    return [int(p) for p in parts]


def _load_batch_payload(raw_arg: str, flag_name: str, parser: argparse.ArgumentParser) -> List[dict]:
    """Load a JSON array payload from a file path or inline JSON string."""
    if os.path.exists(raw_arg):
        with open(raw_arg, "r", encoding="utf-8") as f:
            rows_payload = json.load(f)
    else:
        rows_payload = json.loads(raw_arg)
    if not isinstance(rows_payload, list):
        parser.error(f"{flag_name} expects a JSON array of row objects.")
    return rows_payload


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Stage, verify (SQLite + System-1), and render Cast of Characters table."
    )
    parser.add_argument("-C", "--chat-id", required=True, help="Target chat_id")
    parser.add_argument("--subject", default=None, help="Target subject alias for subject-scoped cast table")
    parser.add_argument("--db", default=None, help="Path to SQLite database (default: chat.db)")
    parser.add_argument("--json", action="store_true", help="Output results as JSON")

    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--upsert", action="store_true", help="Insert or update a cast table row in SQLite")
    action.add_argument("--upsert-batch", type=str, metavar="JSON_OR_PATH", help="Batch upsert cast table rows from JSON array string or file")
    action.add_argument("--commit-batch", type=str, metavar="JSON_OR_PATH", help="Atomically batch-upsert, verify (SQLite + System-1), and render verified cast rows to 02_b_cast.md")
    action.add_argument("--list", action="store_true", help="List staged cast table rows")
    action.add_argument("--missing", action="store_true", help="List chat_entities missing from cast_table_drafts")
    action.add_argument("--verify", action="store_true", help="Verify staged rows (SQLite + System-1 Decisions API)")
    action.add_argument("--render", action="store_true", help="Render verified rows to 02_b_cast.md")
    action.add_argument("--delete", action="store_true", help="Delete a staged cast table row by --entity-id (e.g. interlocutor-only entity rejected by --verify)")

    # Upsert fields
    parser.add_argument("--entity-id", help="Required for --upsert (and optional filter for --verify)")
    parser.add_argument("--display-name", help="Display name for column 1")
    parser.add_argument("--role-pl", default=None, help="Optional Polish subtitle/role for column 1")
    parser.add_argument("--status-text", help="Column 2: verified facts, status, context with [#ID | YYYY-MM-DD]")
    parser.add_argument("--motifs-text", help="Column 3: relational dynamics, recurring motifs, friction points")
    parser.add_argument("--msg-ids", help="Comma-separated integer message IDs grounding this row (e.g. 216221,216224)")

    # Verification & render options
    parser.add_argument("--no-system1", action="store_true", help="Run deterministic SQLite checks only")
    parser.add_argument("--threshold", type=float, default=0.5, help="System-1 breach threshold (default: 0.5)")
    parser.add_argument("--model", default=None, help="Override System-1 Decider model")
    parser.add_argument("--strict-coverage", action="store_true", help="Fail render if verified chat_entities are missing")
    parser.add_argument("-o", "--output", default=None, help="Output path for --render (default: reports/<chat_id>_sections/02_b_cast.md)")

    args = parser.parse_args()
    conn = connect_db(args.db)

    try:
        if args.upsert:
            missing_args = [
                name for name, val in [
                    ("--entity-id", args.entity_id),
                    ("--display-name", args.display_name),
                    ("--status-text", args.status_text),
                    ("--motifs-text", args.motifs_text),
                    ("--msg-ids", args.msg_ids),
                ] if not val
            ]
            if missing_args:
                parser.error(f"--upsert requires: {', '.join(missing_args)}")
            res = upsert_cast_row(
                conn=conn,
                chat_id=args.chat_id,
                entity_id=args.entity_id,
                display_name=args.display_name,
                display_role_pl=args.role_pl,
                status_text=args.status_text,
                motifs_text=args.motifs_text,
                evidence_msg_ids=_parse_msg_ids(args.msg_ids),
                subject=args.subject,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"[✓] Staged cast row for entity '{res['entity_id']}' (status: pending verification).")

        elif args.upsert_batch:
            rows_payload = _load_batch_payload(args.upsert_batch, "--upsert-batch", parser)
            res_list = upsert_cast_rows_batch(conn, args.chat_id, rows_payload, subject=args.subject)
            if args.json:
                print(json.dumps({"staged_count": len(res_list), "rows": res_list}, indent=2, ensure_ascii=False))
            else:
                print(f"[✓] Batch-staged {len(res_list)} cast rows (status: pending verification).")

        elif args.commit_batch:
            rows_payload = _load_batch_payload(args.commit_batch, "--commit-batch", parser)
            res_list = upsert_cast_rows_batch(conn, args.chat_id, rows_payload, subject=args.subject)
            results = verify_cast_rows(
                conn=conn,
                chat_id=args.chat_id,
                entity_id=None,
                use_system1=not args.no_system1,
                threshold=args.threshold,
                model=args.model,
                subject=args.subject,
            )
            failed = [r for r in results if not r.passed]
            total_cost = sum(r.cost_usd for r in results)
            if failed:
                if args.json:
                    print(json.dumps({
                        "status": "verification_failed",
                        "staged_count": len(res_list),
                        "total": len(results),
                        "passed": len(results) - len(failed),
                        "failed": len(failed),
                        "cost_usd": round(total_cost, 5),
                        "failed_rows": [
                            {
                                "entity_id": r.entity_id,
                                "display_name": r.display_name,
                                "verdict": r.verdict,
                                "deterministic_errors": r.deterministic_errors,
                                "system1_breaches": r.system1_breaches,
                                "scores": r.scores,
                            }
                            for r in failed
                        ],
                    }, indent=2, ensure_ascii=False))
                else:
                    print(f"\n[!] Cast Table --commit-batch verification failed: {len(results) - len(failed)}/{len(results)} passed (cost=${total_cost:.5f})")
                    for r in failed:
                        print(f"  [🚨 FAIL] {r.entity_id} ({r.display_name}) | verdict={r.verdict}")
                        for err in r.deterministic_errors + r.system1_breaches:
                            print(f"      - {err}")
                    print("  Tip: if a row is Interlocutor-Circle-Only, remove it with `--delete --entity-id <id>`, then re-run `--verify` and `--render`.")
                sys.exit(1)

            out_path = write_cast_markdown(
                conn=conn,
                chat_id=args.chat_id,
                output_path=args.output,
                strict_coverage=args.strict_coverage,
                subject=args.subject,
            )
            if args.json:
                print(json.dumps({
                    "status": "committed",
                    "rendered_path": out_path,
                    "staged_count": len(res_list),
                    "passed": len(results),
                    "cost_usd": round(total_cost, 5),
                }, indent=2, ensure_ascii=False))
            else:
                print(f"[✓] Committed {len(res_list)} cast rows ({len(results)}/{len(results)} verified, cost=${total_cost:.5f}) -> {out_path}")

        elif args.list:
            rows = list_cast_rows(conn, args.chat_id, subject=args.subject)
            if args.json:
                print(json.dumps({"rows": rows}, indent=2, ensure_ascii=False))
            else:
                print(f"Cast table drafts for '{args.chat_id}' ({len(rows)} rows):")
                for r in rows:
                    print(f"  - [{r['verification_status'].upper()}] {r['entity_id']} -> {r['display_name']}")
                    if r["verification_notes"]:
                        print(f"      Notes: {r['verification_notes']}")

        elif args.missing:
            missing = list_missing_entities(conn, args.chat_id, subject=args.subject)
            if args.json:
                print(json.dumps({"missing": missing}, indent=2, ensure_ascii=False))
            else:
                print(f"Entities in chat_entities missing from cast_table_drafts ({len(missing)}):")
                for m in missing:
                    print(f"  - {m['entity_id']} ({m['name_or_alias']}): {m['verified_role']}")

        elif args.verify:
            results = verify_cast_rows(
                conn=conn,
                chat_id=args.chat_id,
                entity_id=args.entity_id,
                use_system1=not args.no_system1,
                threshold=args.threshold,
                model=args.model,
                subject=args.subject,
            )
            failed = [r for r in results if not r.passed]
            total_cost = sum(r.cost_usd for r in results)
            if args.json:
                print(json.dumps({
                    "total": len(results),
                    "passed": len(results) - len(failed),
                    "failed": len(failed),
                    "cost_usd": round(total_cost, 5),
                    "results": [
                        {
                            "entity_id": r.entity_id,
                            "display_name": r.display_name,
                            "passed": r.passed,
                            "verdict": r.verdict,
                            "deterministic_errors": r.deterministic_errors,
                            "system1_breaches": r.system1_breaches,
                            "scores": r.scores,
                        }
                        for r in results
                    ],
                }, indent=2, ensure_ascii=False))
            else:
                print(f"\nCast Table Verification: {len(results) - len(failed)}/{len(results)} passed (cost=${total_cost:.5f})")
                for r in results:
                    tag = "[✓ PASS]" if r.passed else "[🚨 FAIL]"
                    print(f"  {tag} {r.entity_id} ({r.display_name}) | verdict={r.verdict}")
                    for err in r.deterministic_errors + r.system1_breaches:
                        print(f"      - {err}")
            if failed:
                sys.exit(1)

        elif args.delete:
            if not args.entity_id:
                parser.error("--delete requires --entity-id")
            deleted = delete_cast_row(conn, args.chat_id, args.entity_id, subject=args.subject)
            if args.json:
                print(json.dumps({"deleted": deleted, "entity_id": args.entity_id}, indent=2, ensure_ascii=False))
            elif deleted:
                print(f"[✓] Deleted cast row '{args.entity_id}' from cast_table_drafts.")
            else:
                print(f"[!] No cast row found for '{args.entity_id}' in chat '{args.chat_id}'.")

        elif args.render:
            out_path = write_cast_markdown(
                conn=conn,
                chat_id=args.chat_id,
                output_path=args.output,
                strict_coverage=args.strict_coverage,
                subject=args.subject,
            )
            if args.json:
                print(json.dumps({"rendered_path": out_path}, indent=2, ensure_ascii=False))
            else:
                print(f"[✓] Rendered verified Cast of Characters table to: {out_path}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
