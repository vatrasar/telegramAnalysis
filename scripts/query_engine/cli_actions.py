"""Dedicated handlers for early-exit CLI actions (entities, watchdogs, checklists)."""

import os
import sys
import json
import sqlite3
from typing import Dict, Any, Optional

from .entities import (
    get_chat_entities, print_chat_entities, register_entity,
    get_chat_descriptors, print_chat_descriptors, audit_descriptor, print_descriptor_audit,
)
from .candidate_inspect import get_candidate_entities_data, print_candidate_entities_summary, add_noise_words
from .candidate_clustering import generate_candidate_clusters, print_suggested_clusters
from .conflation_audit import run_conflation_audit, print_conflation_audit, resolve_entity_cluster, resolve_distinct_pairs_batch
from .conflation_decider import auto_triage_conflations
from .staging_actions import handle_staging_cli_actions
from .watchdog_api import (
    run_watchdog_check, print_watchdog_result, run_anomaly_check,
    print_anomaly_check_result, skip_watchdog_thread, print_watchdog_status, check_watchdog_gate,
)
from .watchdog_scan import run_sequential_watchdog_scan


def handle_entity_actions(args: Any, batch_config: Dict[str, Any], resolved_chat_id: Optional[str], resolved_chat_name: Optional[str]) -> bool:
    """Handle entity and descriptor registration/audit CLI flags. Returns True if handled."""
    if handle_staging_cli_actions(args, resolved_chat_id, resolved_chat_name):
        return True

    if args.register_entity:
        if not resolved_chat_id:
            print("[!] Error: Multiple chats found in database. Please specify chat using -C <chat_id>.")
            sys.exit(1)
        is_ex = bool(args.ex)
        is_rom = True if args.romantic else (False if args.non_romantic else False)
        reg_res = register_entity(
            db_path=args.db, chat_id=resolved_chat_id, name_or_alias=args.register_entity,
            verified_role=args.role, associated_descriptors=args.desc,
            is_ex_partner=is_ex, is_romantic=is_rom,
            confidence=args.confidence or "verified", first_msg_id=args.first_msg,
            notes=args.desc, social_circle=getattr(args, "circle", None),
            source_labels=getattr(args, "labels", None),
        )
        if args.json:
            print(json.dumps(reg_res, indent=2, ensure_ascii=False))
        else:
            print(f"\n[SUCCESS] Registered entity '{args.register_entity}' for chat {resolved_chat_id}.")
            entities = get_chat_entities(args.db, chat_id=resolved_chat_id)
            print_chat_entities(entities, chat_name=resolved_chat_name or resolved_chat_id)
        return True

    if args.entities or batch_config.get("entities", False):
        entities = get_chat_entities(args.db, chat_id=resolved_chat_id)
        if args.json:
            print(json.dumps({"entities": entities}, indent=2, ensure_ascii=False))
        else:
            print_chat_entities(entities, chat_name=resolved_chat_name)
        return True

    if getattr(args, "merge_subject_entities", None):
        from .subject_entities import handle_merge_subject_entities_action
        return handle_merge_subject_entities_action(args)

    if getattr(args, "entity_briefs", False) or getattr(args, "update_entity_notes", None):
        from .entity_briefs import handle_entity_briefs_action
        try:
            return handle_entity_briefs_action(args, resolved_chat_id)
        except ValueError as exc:
            print(f"[!] Error: {exc}")
            sys.exit(1)
    if getattr(args, "search_entities", None) or getattr(args, "index_entities", False):
        from .entity_search import handle_entity_search_action
        return handle_entity_search_action(args, resolved_chat_id)

    if getattr(args, "subject_brief", False) or getattr(args, "refresh_subject_brief", False):
        from .subject_brief import handle_subject_brief_action
        try:
            return handle_subject_brief_action(args, resolved_chat_id)
        except (ValueError, RuntimeError) as exc:
            print(f"[!] Error: {exc}")
            sys.exit(1)

    if args.descriptors or batch_config.get("descriptors", False):
        descriptors = get_chat_descriptors(args.db, chat_id=resolved_chat_id)
        if args.json:
            print(json.dumps({"descriptors": descriptors}, indent=2, ensure_ascii=False))
        else:
            print_chat_descriptors(descriptors, chat_name=resolved_chat_name)
        return True

    if args.audit_descriptor:
        if not resolved_chat_id:
            print("[!] Error: Multiple chats found in database. Please specify chat using -C <chat_id>.")
            sys.exit(1)
        audit_res = audit_descriptor(args.db, args.audit_descriptor, chat_id=resolved_chat_id)
        if args.json:
            print(json.dumps(audit_res, indent=2, ensure_ascii=False))
        else:
            print_descriptor_audit(audit_res)
        return True

    if getattr(args, "add_noise_word", None):
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --add-noise-word.")
            sys.exit(1)
        words_to_add = [w.strip() for w in args.add_noise_word.split(",") if w.strip()]
        res = add_noise_words(args.db, resolved_chat_id, words_to_add)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[✓] Added {len(res['added_noise_words'])} custom noise words for chat {resolved_chat_id}: {res['added_noise_words']}")
        return True

    if args.candidates or batch_config.get("candidates", False):
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --candidates.")
            sys.exit(1)
        filter_noise = not getattr(args, "raw_candidates", False)
        min_count = getattr(args, "min_count", 1)
        page = getattr(args, "page", 1)
        page_size = getattr(args, "page_size", None)
        shard = getattr(args, "candidates_shard", None)

        extra_noise = []
        if getattr(args, "exclude_words", None):
            extra_noise = [w.strip() for w in args.exclude_words.split(",") if w.strip()]

        # Limit logic: in JSON mode, return all unless limit or pagination explicitly set.
        # In ASCII table mode, if no pagination or limit set, default page_size to 50 for readability.
        limit = None
        if "--limit" in sys.argv or "-n" in sys.argv:
            limit = args.limit if args.limit > 0 else None
        elif not args.json and not page_size and not shard:
            page_size = 50

        target_threads = []
        for src in (getattr(args, "thread_snippets", None), getattr(args, "thread", None), getattr(args, "threads", None)):
            if src:
                for item in (src if isinstance(src, list) else [src]):
                    target_threads.extend([t.strip() for t in str(item).split(",") if t.strip()])
        target_threads = list(dict.fromkeys(target_threads)) or None

        cdata = get_candidate_entities_data(
            args.db,
            resolved_chat_id,
            min_count=min_count,
            filter_noise=filter_noise,
            limit=limit,
            page=page,
            page_size=page_size,
            shard=shard,
            extra_noise_words=extra_noise,
            threads=target_threads,
        )
        if args.json:
            print(json.dumps(cdata, indent=2, ensure_ascii=False))
        else:
            print_candidate_entities_summary(cdata, chat_name=resolved_chat_name)
        return True

    if getattr(args, "triage_candidates_system1", False) or batch_config.get("triage_candidates_system1", False):
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --triage-candidates-system1.")
            sys.exit(1)
        from .candidate_triage_decider import run_candidate_triage_system1
        limit_val = None
        if "--limit" in sys.argv or "-n" in sys.argv:
            limit_val = args.limit if args.limit > 0 else None
        run_candidate_triage_system1(
            db_path=args.db,
            chat_id=resolved_chat_id,
            model_override=getattr(args, "model", None),
            auto_discard=getattr(args, "auto_discard_noise", True),
            concurrency=getattr(args, "concurrency", 6) or 6,
            limit=limit_val if limit_val and limit_val > 0 else None,
            force=getattr(args, "force_candidates_triage", False),
            json_output=args.json
        )
        return True

    if args.suggest_clusters or batch_config.get("suggest_clusters", False):
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --suggest-clusters.")
            sys.exit(1)
        extra_noise = [w.strip() for w in (getattr(args, "exclude_words", None) or "").split(",") if w.strip()]
        cdata = get_candidate_entities_data(
            args.db,
            resolved_chat_id,
            min_count=getattr(args, "min_count", 1),
            filter_noise=not getattr(args, "raw_candidates", False),
            limit=None,
            extra_noise_words=extra_noise,
        )
        clusters_data = generate_candidate_clusters(
            candidates=cdata.get("candidates", []),
            chat_id=resolved_chat_id,
            target_cluster_size=getattr(args, "cluster_size", 15),
            max_threads_per_cluster=getattr(args, "max_cluster_threads", 50),
            synonym_threshold=getattr(args, "synonym_threshold", 0.85),
            use_embeddings=not getattr(args, "no_cluster_embeddings", False),
        )
        if args.json:
            print(json.dumps(clusters_data, indent=2, ensure_ascii=False))
        else:
            print_suggested_clusters(clusters_data, chat_name=resolved_chat_name)
        return True

    if getattr(args, "resolve_cluster", None):
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --resolve-cluster.")
            sys.exit(1)
        reason = getattr(args, "reason", "")
        if not reason:
            print("[!] Error: --resolve-cluster requires an explicit --reason '<audit findings & anchors>'")
            sys.exit(1)
        res = resolve_entity_cluster(args.db, resolved_chat_id, args.resolve_cluster, reason)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if "error" in res:
                print(f"[!] Error: {res['error']}")
            else:
                print(f"[✓] Cluster '{res['cluster']}' resolved ({res['entities_count']} entities, {res['pairs_recorded']} pairs recorded in SQLite).")
        return True

    if getattr(args, "resolve_distinct_batch", None):
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --resolve-distinct-batch.")
            sys.exit(1)
        res = resolve_distinct_pairs_batch(args.db, resolved_chat_id, args.resolve_distinct_batch)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if "error" in res:
                print(f"[!] Error: {res['error']}")
            else:
                print(f"[✓] Batch resolved: recorded {res['total_pairs_recorded']} distinct entity pairs in SQLite.")
        return True

    if getattr(args, "auto_triage_conflation", False):
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --auto-triage-conflation.")
            sys.exit(1)
        res = auto_triage_conflations(
            args.db,
            resolved_chat_id,
            model=getattr(args, "conflation_model", None),
            dry_run=getattr(args, "dry_run", False)
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if "error" in res:
                print(f"[!] Error: {res['error']}")
            else:
                print(f"[✓] System-1 Conflation Triage completed for chat '{resolved_chat_id}':")
                print(f"    Model:             {res.get('model')}")
                print(f"    Elapsed:           {res.get('elapsed_seconds')}s")
                print(f"    Resolved Clusters: {res.get('resolved_clusters_count')}")
                for cl in res.get("resolved_clusters", []):
                    print(f"      • Cluster '{cl['title']}': {cl['member_count']} members -> {cl['pairs_resolved']} pairs recorded")
                    print(f"        Reason: {cl['reason']}")
                if res.get("drilled_down_clusters"):
                    print(f"    Drilled-Down Clusters: {res.get('drilled_down_clusters_count', len(res['drilled_down_clusters']))}")
                    for dc in res.get("drilled_down_clusters", []):
                        print(f"      • Drilled-Down '{dc['title']}' ({dc['member_count']} members): {dc['pairs_resolved']} distinct, {dc['pairs_flagged']} flagged ({dc['cohort_reason']})")
                if res.get("resolved_isolated_pairs"):
                    iso_list = res["resolved_isolated_pairs"]
                    print(f"    Resolved Isolated Pairs: {res.get('resolved_isolated_pairs_count')}")
                    for ip in iso_list[:10]:
                        print(f"      • '{ip['entity_1']}' vs '{ip['entity_2']}': {ip['reason']}")
                    if len(iso_list) > 10:
                        print(f"      ... and {len(iso_list) - 10} more distinct isolated pair(s)")
                if res.get("flagged_merges"):
                    print(f"    🔍 Flagged for Subagent Investigation ({len(res['flagged_merges'])} genuine ambiguity cases):")
                    for fm in res.get("flagged_merges", []):
                        src = fm.get('source')
                        tgt = fm.get('target')
                        print(f"      • Ambiguity: '{src}' vs '{tgt}'")
                        print(f"        Hypothesis: {fm.get('reason')}")
                        print(f"        Mandate: Dispatch entity-investigator to audit source threads.")
                        print(f"                 - If DIFFERENT people: python3 .agents/scripts/query_chat.py -C {resolved_chat_id} --record-distinct-pair \"{src}\" \"{tgt}\" --reason '<anchors & evidence>'")
                        print(f"                 - If SAME person:      python3 .agents/scripts/query_chat.py -C {resolved_chat_id} --merge-entity \"{src}\" --into-entity \"{tgt}\" --reason '<evidence>'")
                print(f"    Total Pairs Recorded: {res.get('total_pairs_recorded')}")
        return True

    if args.conflation_audit or batch_config.get("conflation_audit", False):
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --conflation-audit.")
            sys.exit(1)
        caudit = run_conflation_audit(args.db, resolved_chat_id)
        if args.json:
            print(json.dumps(caudit, indent=2, ensure_ascii=False))
        else:
            print_conflation_audit(caudit)
        return True

    return False


def handle_watchdog_actions(args: Any, resolved_chat_id: Optional[str]) -> bool:
    """Handle watchdog adversarial checks and scan CLI flags. Returns True if handled."""
    if args.watchdog_check:
        watchdog_res = run_watchdog_check(
            db_path=args.db,
            thread_id=args.watchdog_check,
            chat_id=resolved_chat_id,
            explicit_known_names=args.known
        )
        if args.json:
            print(json.dumps(watchdog_res, indent=2, ensure_ascii=False))
        else:
            print_watchdog_result(watchdog_res)
        return True

    if args.anomaly_check:
        identified_list = args.identified or []
        anomaly_res = run_anomaly_check(
            db_path=args.db,
            thread_id=args.anomaly_check,
            chat_id=resolved_chat_id,
            identified=identified_list
        )
        if args.json:
            print(json.dumps(anomaly_res, indent=2, ensure_ascii=False))
        else:
            print_anomaly_check_result(anomaly_res)
        return True

    if args.watchdog_status:
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --watchdog-status.")
            sys.exit(1)
        print_watchdog_status(args.db, resolved_chat_id)
        return True

    if args.check_watchdog_gate:
        if not resolved_chat_id:
            print("[!] Error: Please specify a single target chat via -C <chat_id> for --check-watchdog-gate ('all' is not permitted).")
            sys.exit(1)
        gate_code = check_watchdog_gate(args.db, resolved_chat_id)
        sys.exit(gate_code)

    if args.skip_thread:
        skip_watchdog_thread(args.db, args.skip_thread, resolved_chat_id)
        return True

    if args.watchdog_scan:
        if not resolved_chat_id:
            print("[!] Error: Please specify target chat via -C <chat_id> for --watchdog-scan.")
            sys.exit(1)
        scan_res = run_sequential_watchdog_scan(
            db_path=args.db,
            chat_id=resolved_chat_id,
            limit=args.limit,
            reset=args.reset_watchdog_scan,
            sweep=bool(getattr(args, "sweep", False))
        )
        if args.json:
            print(json.dumps(scan_res, indent=2, ensure_ascii=False))
        return True

    return False


def handle_checklist_actions(args: Any, batch_config: Dict[str, Any], resolved_chat_id: Optional[str]) -> bool:
    """Handle life spheres and thread audit checklists CLI flags. Returns True if handled."""
    if args.waive_checklist:
        try:
            from checklist import waive_checklist
        except ImportError:
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            from checklist import waive_checklist

        if not resolved_chat_id:
            print("[!] Error: Multiple chats found in database. Please specify chat using -C <chat_id>.")
            sys.exit(1)

        conn = sqlite3.connect(args.db)
        waived_count = waive_checklist(conn, resolved_chat_id, reason=args.reason)
        conn.close()
        if args.json:
            print(json.dumps({"action": "waive", "chat_id": resolved_chat_id, "waived_items": waived_count, "reason": args.reason}))
        else:
            print(f"[✓] Life spheres checklist WAIVED/DISABLED for chat '{resolved_chat_id}'.")
            print(f"    Reason: {args.reason}")
            print(f"    {waived_count} pending items marked as not_applicable. Full checklist audit is not required.")
        return True

    if args.checklist or batch_config.get("checklist", False):
        try:
            from checklist import get_checklist_stats, print_status_summary
        except ImportError:
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            from checklist import get_checklist_stats, print_status_summary

        if not resolved_chat_id:
            print("[!] Error: Multiple chats found in database. Please specify chat using -C <chat_id>.")
            sys.exit(1)

        conn = sqlite3.connect(args.db)
        stats = get_checklist_stats(conn, resolved_chat_id)
        conn.close()
        if args.json:
            print(json.dumps(stats, indent=2, ensure_ascii=False))
        else:
            print_status_summary(stats)
        return True

    if args.waive_threads_checklist:
        try:
            from thread_checklist import waive_thread_checklist
        except ImportError:
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            from thread_checklist import waive_thread_checklist

        if not resolved_chat_id:
            print("[!] Error: Multiple chats found in database. Please specify chat using -C <chat_id>.")
            sys.exit(1)

        conn = sqlite3.connect(args.db)
        waived_count = waive_thread_checklist(conn, resolved_chat_id, reason=args.reason)
        conn.close()
        if args.json:
            print(json.dumps({"action": "waive_thread_checklist", "chat_id": resolved_chat_id, "waived_threads": waived_count, "reason": args.reason}))
        else:
            print(f"[✓] Thread audit checklist WAIVED/DISABLED for chat '{resolved_chat_id}'.")
            print(f"    Reason: {args.reason}")
            print(f"    {waived_count} pending threads marked as not_applicable. Full thread audit is not required.")
        return True

    if args.threads_checklist or batch_config.get("threads_checklist", False):
        try:
            from thread_checklist import get_thread_checklist_stats, print_thread_status
        except ImportError:
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            from thread_checklist import get_thread_checklist_stats, print_thread_status

        if not resolved_chat_id:
            print("[!] Error: Multiple chats found in database. Please specify chat using -C <chat_id>.")
            sys.exit(1)

        conn = sqlite3.connect(args.db)
        stats = get_thread_checklist_stats(conn, resolved_chat_id)
        conn.close()
        if args.json:
            print(json.dumps(stats, indent=2, ensure_ascii=False))
        else:
            print_thread_status(stats)
        return True

    if args.next_thread:
        try:
            from thread_checklist import print_next_thread
        except ImportError:
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            from thread_checklist import print_next_thread

        if not resolved_chat_id:
            print("[!] Error: Multiple chats found in database. Please specify chat using -C <chat_id>.")
            sys.exit(1)

        conn = sqlite3.connect(args.db)
        print_next_thread(conn, resolved_chat_id)
        conn.close()
        return True

    return False


def handle_sharding_actions(args: Any, batch_config: Dict[str, Any], resolved_chat_id: Optional[str]) -> bool:
    """Handle volume assessment and sharding CLI flags. Returns True if handled."""
    shard_entity_arg = getattr(args, "shard_entity", None) or batch_config.get("shard_entity")
    shard_sphere_arg = getattr(args, "shard_sphere", None) or batch_config.get("shard_sphere")

    if not shard_entity_arg and not shard_sphere_arg:
        return False

    if not resolved_chat_id:
        print("[!] Error: Multiple chats found in database. Please specify chat using -C <chat_id>.")
        sys.exit(1)

    batch_size = getattr(args, "batch_size", 5) or batch_config.get("batch_size", 5)

    from .sharding import shard_entity, shard_sphere, print_sharding_report

    if shard_entity_arg:
        res = shard_entity(args.db, resolved_chat_id, shard_entity_arg, batch_size=batch_size)
        print_sharding_report(res, json_output=args.json)
        return True

    if shard_sphere_arg:
        res = shard_sphere(args.db, resolved_chat_id, shard_sphere_arg, batch_size=batch_size)
        print_sharding_report(res, json_output=args.json)
        return True

    return False
