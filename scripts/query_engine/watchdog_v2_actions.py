"""CLI action handlers for Watchdog v2 and thread-level disambiguation."""

import json
import sys
from typing import Any, Optional


def handle_watchdog_v2_actions(args: Any, resolved_chat_id: Optional[str]) -> bool:
    """Handle Watchdog v2 and thread-level identifier disambiguation CLI flags."""
    run_wd = getattr(args, "run_entity_watchdog", False)
    run_disambig = getattr(args, "disambiguate_identifiers", False)
    show_pending_disambig = getattr(args, "pending_disambiguations", False)
    resolve_disambig_raw = getattr(args, "resolve_disambiguations_batch", None)
    flag_dup_pair = getattr(args, "flag_duplicate_entity", None)
    show_dup_flags = getattr(args, "pending_duplicate_flags", False)

    if not any([run_wd, run_disambig, show_pending_disambig, resolve_disambig_raw, flag_dup_pair, show_dup_flags]):
        return False

    if not resolved_chat_id:
        print("[!] Error: Please specify target chat via -C <chat_id>.")
        sys.exit(1)

    from watchdog_engine import (
        flag_duplicate_entity,
        get_pending_disambiguations,
        get_pending_duplicate_flags,
        resolve_disambiguations_batch,
        run_identifier_disambiguation,
        run_watchdog_scan_v2,
    )

    if flag_dup_pair:
        ent_a, ent_b = flag_dup_pair[0], flag_dup_pair[1]
        tid = getattr(args, "fact_thread", None) or getattr(args, "staging_thread", None) or ""
        reason = getattr(args, "reason", None) or "Suspected duplicate discovered during thread inspection"
        fby = getattr(args, "discovered_by", None) or getattr(args, "inspected_by", None) or ""
        res = flag_duplicate_entity(args.db, resolved_chat_id, ent_a, ent_b, reason=reason, thread_id=tid, flagged_by=fby)
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif "error" in res:
            print(f"[!] Error: {res['error']}")
            sys.exit(1)
        else:
            print(f"[✓] Flagged suspected duplicate pair: '{res['entity_a']}' <-> '{res['entity_b']}' ({res['reason']}).")
        return True

    if show_dup_flags:
        flags = get_pending_duplicate_flags(args.db, resolved_chat_id)
        if getattr(args, "json", False):
            print(json.dumps({"chat_id": resolved_chat_id, "pending_count": len(flags), "pending_flags": flags}, indent=2, ensure_ascii=False))
        else:
            print(f"=== PENDING DUPLICATE ENTITY FLAGS ({len(flags)}) [{resolved_chat_id}] ===")
            for fl in flags:
                t_info = f" (thread={fl['thread_id']})" if fl["thread_id"] else ""
                print(f"  - [#{fl['flag_id']}] '{fl['entity_a']}' <-> '{fl['entity_b']}'{t_info}: {fl['reason']}")
        return True

    if run_wd:
        res = run_watchdog_scan_v2(
            db_path=args.db,
            chat_id=resolved_chat_id,
            force=bool(getattr(args, "force_full", False)),
            concurrency=int(getattr(args, "concurrency", 4) or 4),
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            pa, pb, st = res["process_a"], res["process_b"], res["staging"]
            print(
                f"[✓] Watchdog v2 ({resolved_chat_id}): "
                f"Process A scanned {pa['threads_scanned']} threads (+{pa['new_people_discovered']} people, "
                f"+{pa['attribute_updates']} attr updates) | "
                f"Process B scanned {pb['threads_scanned']} threads ({pb['identifiers_touched']} identifiers) | "
                f"Staged {st['staged_for_reconciler']} (filtered {st['filtered_noise']} noise)."
            )
        return True

    if run_disambig:
        res = run_identifier_disambiguation(
            db_path=args.db,
            chat_id=resolved_chat_id,
            force=bool(getattr(args, "force_full", False)),
            concurrency=int(getattr(args, "concurrency", 4) or 4),
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"[✓] Disambiguation ({resolved_chat_id}): {res['conflicting_identifiers']} conflicting identifier(s), "
                f"{res['threads_evaluated']} thread(s) evaluated -> "
                f"resolved_s1={res['resolved_system1']}, neither_npc={res['neither_npc']}, "
                f"multiple={res['multiple']}, needs_system2={res['needs_system2']}."
            )
        return True

    if show_pending_disambig:
        items = get_pending_disambiguations(args.db, resolved_chat_id)
        if getattr(args, "json", False):
            print(json.dumps({"chat_id": resolved_chat_id, "pending_count": len(items), "pending": items}, indent=2, ensure_ascii=False))
        else:
            print(f"=== PENDING SYSTEM-2 DISAMBIGUATIONS ({len(items)}) [{resolved_chat_id}] ===")
            for it in items:
                cstr = ", ".join(f"{c['name']} ({c['entity_id']})" for c in it["candidates"])
                print(f"  - [{it['resolution_id']}] {it['thread_id']} | \"{it['identifier']}\" | candidates=[{cstr}] | P={it['system1_confidence']:.2f}")
        return True

    if resolve_disambig_raw:
        res = resolve_disambiguations_batch(args.db, resolved_chat_id, resolve_disambig_raw)
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[✓] Updated {res['updated']} disambiguation resolution(s) for {resolved_chat_id}.")
        return True

    return False
