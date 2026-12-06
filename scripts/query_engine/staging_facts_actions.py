"""CLI action handlers for staging_facts IPC (--stage-facts-batch, --pending-staged-facts, --resolve-staged-facts-batch)."""

import json
import sqlite3
import sys
from typing import Any, Dict, Optional

from .staging_facts import (
    get_pending_staged_facts,
    resolve_staged_facts_batch,
    stage_facts_batch,
)
from .staging_facts_dedup import print_pending_staged_facts_report


def handle_staging_facts_actions(
    args: Any,
    batch_config: Dict[str, Any],
    resolved_chat_id: Optional[str],
) -> bool:
    """Handle CLI dispatch for staging_facts IPC commands."""
    stage_payload = getattr(args, "stage_facts_batch", None) or batch_config.get("stage_facts_batch")
    do_pending = getattr(args, "pending_staged_facts", False) or batch_config.get("pending_staged_facts", False)
    resolve_payload = getattr(args, "resolve_staged_facts_batch", None) or batch_config.get("resolve_staged_facts_batch")

    if not stage_payload and not do_pending and not resolve_payload:
        return False

    if not resolved_chat_id:
        print("[!] Error: A valid chat ID (-C <chat_id>) is required.", file=sys.stderr)
        sys.exit(1)

    batch_key = getattr(args, "batch_key", None) or batch_config.get("batch_key")
    shard_id = getattr(args, "shard_id", 0) or batch_config.get("shard_id", 0)
    discovered_by = getattr(args, "discovered_by", None) or batch_config.get("discovered_by")
    subject = getattr(args, "subject", "") or batch_config.get("subject", "")
    no_corroborate = getattr(args, "no_corroborate", False) or batch_config.get("no_corroborate", False)
    no_vector_dedup = getattr(args, "no_vector_dedup", False) or batch_config.get("no_vector_dedup", False)

    conn = sqlite3.connect(args.db)
    try:
        if stage_payload:
            res = stage_facts_batch(
                conn,
                resolved_chat_id,
                batch_key=batch_key or "",
                items_json_or_list=stage_payload,
                shard_id=int(shard_id or 0),
                discovered_by=discovered_by or "entity-shard-auditor",
            )
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                if res.get("status") == "error":
                    print(f"[!] {res['error']}", file=sys.stderr)
                    sys.exit(1)
                print(
                    f"[+] Staged {res['staged_count']} fact(s) into staging_facts "
                    f"(batch={res['batch_key']}, shard={res['shard_id']}, skipped_dups={res['skipped_duplicates']})."
                )
                for err in res.get("errors", []):
                    print(f"[!] {err}", file=sys.stderr)

        if do_pending:
            data = get_pending_staged_facts(
                conn,
                resolved_chat_id,
                batch_key=batch_key,
                use_vectors=not no_vector_dedup,
            )
            if getattr(args, "json", False):
                print(json.dumps(data, indent=2, ensure_ascii=False))
            else:
                print_pending_staged_facts_report(data)

        if resolve_payload:
            res = resolve_staged_facts_batch(
                conn,
                resolved_chat_id,
                decisions_json_or_list=resolve_payload,
                subject=subject,
                discovered_by=discovered_by or "entity-deep-profiler",
                corroborate_with_system1=not no_corroborate,
            )
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                if res.get("status") == "error":
                    print(f"[!] {res['error']}", file=sys.stderr)
                    sys.exit(1)
                print(
                    f"[+] Resolved staged facts: +{res['promoted']} promoted, "
                    f"{res['merged']} merged, {res['rejected']} rejected "
                    f"(fact_ids={res['created_fact_ids']})."
                )
                for err in res.get("errors", []):
                    print(f"[!] {err}", file=sys.stderr)
    finally:
        conn.close()

    return True
