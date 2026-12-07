"""CLI action handlers for Watchdog v2, thread-level disambiguation, and Stage 5 deep profiling."""

import json
import os
import sys
from typing import Any, List, Optional


def _parse_qualified_list(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    text = raw.strip()
    if os.path.exists(text):
        with open(text, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        try:
            data = json.loads(text)
        except Exception:
            data = [x.strip() for x in text.split(",") if x.strip()]
    if isinstance(data, dict) and "qualified_entities" in data:
        data = data["qualified_entities"]
    if not isinstance(data, list):
        raise ValueError("--qualified-entities must be a JSON array, file path, or comma-separated list.")
    return [str(x).strip() for x in data if str(x).strip()]


def handle_watchdog_v2_actions(args: Any, resolved_chat_id: Optional[str]) -> bool:
    """Handle Watchdog v2, disambiguation, and Stage 5 salience/batching CLI flags."""
    run_wd = getattr(args, "run_entity_watchdog", False)
    run_disambig = getattr(args, "disambiguate_identifiers", False)
    show_pending_disambig = getattr(args, "pending_disambiguations", False)
    resolve_disambig_raw = getattr(args, "resolve_disambiguations_batch", None)
    run_salience = getattr(args, "entity_salience_report", False)
    run_plan_s5 = getattr(args, "plan_deep_profile_batches", False)
    flag_dup_pair = getattr(args, "flag_duplicate_entity", None)
    show_dup_flags = getattr(args, "pending_duplicate_flags", False)

    if not any([run_wd, run_disambig, show_pending_disambig, resolve_disambig_raw, run_salience, run_plan_s5, flag_dup_pair, show_dup_flags]):
        return False

    if not resolved_chat_id:
        print("[!] Error: Please specify target chat via -C <chat_id>.")
        sys.exit(1)

    from watchdog_engine import (
        build_entity_salience_report,
        flag_duplicate_entity,
        get_pending_disambiguations,
        get_pending_duplicate_flags,
        plan_deep_profile_batches_v2,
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

    if run_salience:
        report = build_entity_salience_report(args.db, resolved_chat_id, subject=getattr(args, "subject", None))
        if getattr(args, "json", False):
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print(f"=== ENTITY SALIENCE REPORT ({report['eligible_count']} eligible | Chat: {resolved_chat_id}) ===")
            for e in report["eligible_entities"]:
                print(
                    f"  • {e['name']} ({e['entity_id']}) | circle={e['circle']} | role={e['role']} | "
                    f"facts={e['facts_count']} | threads={e['total_threads']} (hot={e['hot_threads']}, "
                    f"audited={e['audited_threads']}, unaudited={e['unaudited_count']})"
                )
        return True

    if run_plan_s5:
        qlist = _parse_qualified_list(getattr(args, "qualified_entities", None))
        plan = plan_deep_profile_batches_v2(
            db_path=args.db,
            chat_id=resolved_chat_id,
            qualified_entities=qlist,
            subject=getattr(args, "subject", None),
            output_dir=getattr(args, "output_dir", None),
            max_shard_size=int(getattr(args, "max_shard_size", 25) or 25),
        )
        if getattr(args, "json", False):
            print(json.dumps(plan, indent=2, ensure_ascii=False))
        else:
            print(
                f"[✓] Planned {plan['total_batches']} Stage-5 deep-profile batch(es) "
                f"for {plan['qualified_count']} qualified entities."
            )
        return True

    return False
