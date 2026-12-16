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
    show_wd_esc = getattr(args, "pending_watchdog_escalations", False)
    resolve_wd_esc = getattr(args, "resolve_watchdog_escalation", None)
    run_wd_audit = getattr(args, "watchdog_audit_batch", False)
    apply_wd_audit = getattr(args, "apply_watchdog_audit", None)
    finalize_wd_stage = getattr(args, "finalize_watchdog_staging", False)
    run_disambig = getattr(args, "disambiguate_identifiers", False)
    show_pending_disambig = getattr(args, "pending_disambiguations", False)
    resolve_disambig_raw = getattr(args, "resolve_disambiguations_batch", None)
    run_salience = getattr(args, "entity_salience_report", False)
    run_plan_s5 = getattr(args, "plan_deep_profile_batches", False)
    flag_dup_pair = getattr(args, "flag_duplicate_entity", None)
    show_dup_flags = getattr(args, "pending_duplicate_flags", False)
    show_rec_groups = getattr(args, "pending_reconcile_groups", False)
    submit_inv = getattr(args, "submit_investigation_findings", None)

    if not any([
        run_wd, show_wd_esc, resolve_wd_esc is not None, run_wd_audit, apply_wd_audit, finalize_wd_stage,
        run_disambig, show_pending_disambig, resolve_disambig_raw, run_salience, run_plan_s5,
        flag_dup_pair, show_dup_flags, show_rec_groups, submit_inv,
    ]):
        return False

    if not resolved_chat_id:
        print("[!] Error: Please specify target chat via -C <chat_id>.")
        sys.exit(1)

    from watchdog_engine import (
        apply_watchdog_audit_decision,
        build_entity_salience_report,
        flag_duplicate_entity,
        format_escalations_for_supervisor,
        get_next_watchdog_audit_batch,
        get_pending_disambiguations,
        get_pending_duplicate_flags,
        get_pending_escalations,
        load_watchdog_models,
        plan_deep_profile_batches_v2,
        prepare_staging_from_watchdog,
        resolve_disambiguations_batch,
        resolve_watchdog_escalation,
        run_identifier_disambiguation,
        run_watchdog_scan_v2,
    )

    if show_rec_groups:
        from .reconcile_groups import build_reconcile_groups, print_reconcile_groups
        rep = build_reconcile_groups(args.db, resolved_chat_id)
        if getattr(args, "json", False):
            print(json.dumps(rep, indent=2, ensure_ascii=False))
        else:
            print_reconcile_groups(rep)
        return True

    if submit_inv:
        from .reconcile_groups import submit_investigation_findings
        payload = open(submit_inv, "r", encoding="utf-8").read() if os.path.isfile(submit_inv) else submit_inv
        res = submit_investigation_findings(args.db, resolved_chat_id, payload)
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[✓] Submitted investigation findings ({resolved_chat_id}): updated={res.get('updated_count', 0)}.")
        return True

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

    if show_wd_esc:
        escs = get_pending_escalations(args.db, resolved_chat_id)
        if getattr(args, "json", False):
            print(json.dumps({"chat_id": resolved_chat_id, "pending_count": len(escs), "escalations": escs}, indent=2, ensure_ascii=False))
        elif escs:
            print(format_escalations_for_supervisor(resolved_chat_id, escs))
        else:
            print(f"[✓] No pending Watchdog v2 escalations for {resolved_chat_id}.")
        return True

    if resolve_wd_esc is not None:
        res = resolve_watchdog_escalation(
            args.db,
            resolved_chat_id,
            int(resolve_wd_esc),
            resolution_raw=getattr(args, "resolution", None),
            no_findings=bool(getattr(args, "no_findings", False)),
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"[✓] Resolved Escalation #{res['escalation_id']} (Process {res['process_type']}, {res['thread_id']}): "
                f"+{res['people_added']} people, +{res['attr_updates']} attr updates, +{res['identifiers_added']} identifiers."
            )
        return True

    if run_wd_audit:
        batch = get_next_watchdog_audit_batch(
            args.db,
            resolved_chat_id,
            max_items=int(getattr(args, "max_items", 8) or 8),
            max_chars=int(getattr(args, "max_chars", 12000) or 12000),
        )
        if getattr(args, "json", False):
            print(json.dumps(batch, indent=2, ensure_ascii=False))
        else:
            print(batch["rendered_text"])
        return True

    if apply_wd_audit:
        res = apply_watchdog_audit_decision(args.db, resolved_chat_id, apply_wd_audit)
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"[✓] Applied Watchdog audit ({resolved_chat_id}): verified=({res['verified_people']}p/{res['verified_attrs']}a/{res['verified_idents']}i), "
                f"dropped=({res['dropped_people']}p/{res['dropped_attrs']}a/{res['dropped_idents']}i), "
                f"reassigned={res['reassigned_attrs']} | remaining_groups={res['remaining_pending_groups']}."
            )
        return True

    if finalize_wd_stage:
        api_key, triage_model, _ = load_watchdog_models()
        st = prepare_staging_from_watchdog(
            db_path=args.db,
            chat_id=resolved_chat_id,
            api_key=api_key,
            triage_model=triage_model,
            concurrency=int(getattr(args, "concurrency", 16) or 16),
        )
        if getattr(args, "json", False):
            print(json.dumps({"chat_id": resolved_chat_id, "staging": st}, indent=2, ensure_ascii=False))
        else:
            print(
                f"[✓] Finalized Watchdog v2 staging ({resolved_chat_id}): "
                f"staged={st['staged_for_reconciler']}, filtered_noise={st['filtered_noise']}, skipped_known={st['already_known_skipped']}."
            )
        return True

    if run_wd:
        res = run_watchdog_scan_v2(
            db_path=args.db,
            chat_id=resolved_chat_id,
            force=bool(getattr(args, "force_full", False)),
            concurrency=int(getattr(args, "concurrency", 16) or 16),
            pause_on_escalation=bool(getattr(args, "pause_on_escalation", False)),
            defer_staging=bool(getattr(args, "defer_staging", False)),
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif res.get("status") == "ESCALATION_REQUIRED":
            print(format_escalations_for_supervisor(
                resolved_chat_id,
                res.get("pending_escalations") or [],
                progress_summary={"process_a": res.get("process_a"), "process_b": res.get("process_b")},
            ))
        elif res.get("status") == "READY_FOR_AUDIT":
            pa, pb = res["process_a"], res["process_b"]
            print(
                f"[✓] Watchdog v2 READY_FOR_AUDIT ({resolved_chat_id}): "
                f"Process A scanned {pa['threads_scanned']} threads (+{pa['new_people_discovered']} people, +{pa['attribute_updates']} attrs) | "
                f"Process B scanned {pb['threads_scanned']} threads ({pb['identifiers_touched']} identifiers)."
            )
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
            concurrency=int(getattr(args, "concurrency", 16) or 16),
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
