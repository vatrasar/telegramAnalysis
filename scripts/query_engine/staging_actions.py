"""CLI presentation and action routing for entity staging and disambiguation."""

import sys
import json
from typing import Any, Optional

from .staging_entities import (
    stage_entity,
    stage_entities_batch,
    get_pending_staging_entities,
    approve_staging_entity,
    merge_staging_entity,
    reject_staging_entity,
    record_distinct_pair,
)
from .staging_batch import resolve_entities_batch, consolidate_pending_duplicates, record_confusable_cohorts_batch
from .staging_neighbors import merge_registered_entity


def handle_staging_cli_actions(
    args: Any,
    resolved_chat_id: Optional[str],
    resolved_chat_name: Optional[str]
) -> bool:
    """Handle CLI flags for candidate entity staging and supervisor review."""
    has_staging_flag = any([
        getattr(args, "stage_entity", None),
        getattr(args, "stage_entities_batch", None),
        getattr(args, "pending_entities", False),
        getattr(args, "approve_entity", None) is not None,
        getattr(args, "merge_entity", None),
        getattr(args, "merge_registered_entity", None),
        getattr(args, "reject_entity", None) is not None,
        getattr(args, "record_distinct_pair", None),
        getattr(args, "resolve_entities_batch", None),
        getattr(args, "classify_staging_circles", False),
        getattr(args, "consolidate_pending_duplicates", False),
        getattr(args, "record_cohorts_batch", None),
    ])
    if not has_staging_flag:
        return False

    if not resolved_chat_id:
        print("[!] Error: Staging actions require a single target chat via -C <chat_id> ('all' is not permitted).")
        sys.exit(1)

    if getattr(args, "stage_entity", None):
        res = stage_entity(
            db_path=args.db,
            chat_id=resolved_chat_id,
            name=args.stage_entity,
            role=getattr(args, "role", None),
            desc=getattr(args, "desc", None),
            thread_id=getattr(args, "staging_thread", None),
            proposed_by=getattr(args, "inspected_by", None) or "entity-investigator",
            circle=getattr(args, "circle", None),
            source_labels=getattr(args, "labels", None),
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[✓] Staged candidate entity [#{res.get('staging_id')}] '{args.stage_entity}' for supervisor review.")
        return True

    if getattr(args, "stage_entities_batch", None):
        res = stage_entities_batch(
            db_path=args.db,
            chat_id=resolved_chat_id,
            raw_payload=args.stage_entities_batch,
            thread_id=getattr(args, "staging_thread", None),
            proposed_by=getattr(args, "inspected_by", None) or "entity-investigator"
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif "error" in res:
            print(f"[!] Error: {res['error']}", file=sys.stderr)
            for s in res.get("skipped", []):
                print(f"    - Item #{s.get('index')}: {s.get('reason')} (got keys: {s.get('keys', [])})", file=sys.stderr)
        else:
            print(f"[✓] Staged {res.get('staged_count', 0)} candidate entities for supervisor review.")
            if res.get("skipped_count", 0) > 0:
                print(f"[!] Warning: Skipped {res['skipped_count']} invalid item(s):", file=sys.stderr)
                for s in res.get("skipped", []):
                    print(f"    - Item #{s.get('index')}: {s.get('reason')} (got keys: {s.get('keys', [])})", file=sys.stderr)
        if "error" in res:
            sys.exit(1)
        return True

    if getattr(args, "pending_entities", False):
        pending = get_pending_staging_entities(args.db, resolved_chat_id)
        if args.json:
            print(json.dumps({"pending_entities": pending, "count": len(pending)}, indent=2, ensure_ascii=False))
        else:
            print(f"\n" + "=" * 80)
            print(f"📋 PENDING CANDIDATE ENTITIES FOR SUPERVISOR REVIEW [Chat: {resolved_chat_name or resolved_chat_id}]")
            print(f"   Total Pending: {len(pending)}")
            print("=" * 80)
            if not pending:
                print("   (No pending candidate entities in staging. All proposals reviewed.)")
            for p in pending:
                t_str = f" [Thread: {p['source_thread_id']}]" if p['source_thread_id'] else ""
                dr = p.get("date_range")
                d_str = f" [Dates: {dr['min']}..{dr['max']}]" if dr else ""
                c_str = f" | Circle: {p['proposed_circle']}" if p.get("proposed_circle") and p["proposed_circle"] != "unknown" else ""
                print(f"  [#{p['staging_id']}] {p['proposed_name']} | Role: {p['proposed_role'] or 'N/A'}{c_str}{t_str}{d_str}")
                if p.get("extracted_anchors"):
                    notes_anc_blob = f"{p.get('context_notes') or ''} {p.get('anchors') or ''}"
                    missing_ids = [m for m in p["extracted_anchors"] if f"#{m}" not in notes_anc_blob]
                    if missing_ids:
                        print(f"      Extracted #IDs: {', '.join(f'#{m}' for m in missing_ids)}")
                if p['context_notes']:
                    print(f"      Notes: {p['context_notes']}")
                if p['anchors']:
                    print(f"      Anchors: {p['anchors']}")
                for nb in p.get("suspected_neighbors", []):
                    print(f"      ⚠️ Suspected Neighbor ({nb['kind']}): {nb['name']} ({nb['ref']}) -> {', '.join(nb['reasons'])}")
                if p.get("suspected_neighbors_omitted", 0) > 0:
                    print(f"      (+{p['suspected_neighbors_omitted']} lower-priority neighbor(s) omitted)")
            print("=" * 80 + "\n")
        return True

    if getattr(args, "approve_entity", None) is not None:
        res = approve_staging_entity(
            db_path=args.db,
            chat_id=resolved_chat_id,
            staging_id=args.approve_entity,
            canonical_name=getattr(args, "canonical_name", None),
            role=getattr(args, "role", None),
            desc=getattr(args, "desc", None),
            is_ex=getattr(args, "ex", False),
            is_romantic=getattr(args, "romantic", False),
            social_circle=getattr(args, "circle", None)
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if "error" in res:
                print(f"[!] Error: {res['error']}")
            else:
                print(f"[✓] {res.get('resolution')}")
        return True

    if getattr(args, "merge_entity", None) is not None:
        if not getattr(args, "into_entity", None):
            print("[!] Error: --merge-entity requires --into-entity '<Target_Name>'")
            sys.exit(1)
        res = merge_staging_entity(
            db_path=args.db,
            chat_id=resolved_chat_id,
            staging_id=args.merge_entity,
            into_entity=args.into_entity,
            reason=getattr(args, "reason", None)
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if "error" in res:
                print(f"[!] Error: {res['error']}")
            else:
                print(f"[✓] {res.get('resolution')}")
        return True

    if getattr(args, "merge_registered_entity", None):
        if not getattr(args, "into_entity", None):
            print("[!] Error: --merge-registered-entity requires --into-entity '<Target_Name_Or_ID>'")
            sys.exit(1)
        res = merge_registered_entity(
            db_path=args.db,
            chat_id=resolved_chat_id,
            source_entity=args.merge_registered_entity,
            target_entity=args.into_entity,
            reason=getattr(args, "reason", None),
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif "error" in res:
            print(f"[!] Error: {res['error']}")
        else:
            print(f"[✓] {res.get('resolution')}")
        if "error" in res:
            sys.exit(1)
        return True

    if getattr(args, "reject_entity", None) is not None:
        if not getattr(args, "reason", None):
            print("[!] Error: --reject-entity requires an explicit --reason '<reason>'")
            sys.exit(1)
        res = reject_staging_entity(
            db_path=args.db,
            chat_id=resolved_chat_id,
            staging_id=args.reject_entity,
            reason=args.reason
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if "error" in res:
                print(f"[!] Error: {res['error']}")
            else:
                print(f"[✓] {res.get('resolution')}")
        return True

    if getattr(args, "record_cohorts_batch", None):
        res = record_confusable_cohorts_batch(args.db, resolved_chat_id, args.record_cohorts_batch)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif "error" in res:
            print(f"[!] Error: {res['error']}")
            sys.exit(1)
        else:
            print(f"[✓] Recorded {res['cohorts_recorded']} confusable cohort(s) ({res['pairs_recorded']} pairs + NOT boundaries).")
        return True

    if getattr(args, "classify_staging_circles", False):
        from .circle_classifier import classify_pending_staging_circles
        res = classify_pending_staging_circles(
            db_path=args.db,
            chat_id=resolved_chat_id,
            subject_hint=getattr(args, "subject", None),
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif res.get("skipped"):
            print(f"[✓] No pending staging entities with unknown circle for {resolved_chat_id}.")
        else:
            print(
                f"[✓] Classified {res['classified_count']} staging entity circle(s) "
                f"(escalated_to_s4={res['escalated_count']}, counts={res.get('counts')})."
            )
        return True

    if getattr(args, "consolidate_pending_duplicates", False):
        res = consolidate_pending_duplicates(args.db, resolved_chat_id)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"[✓] Consolidated {res['duplicates_merged']} exact-name duplicate(s) "
                f"across {res['groups_collapsed']} group(s); {res['remaining_pending']} pending left."
            )
        return True

    if getattr(args, "resolve_entities_batch", None):
        res = resolve_entities_batch(
            db_path=args.db,
            chat_id=resolved_chat_id,
            raw_payload=args.resolve_entities_batch,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if "error" in res:
                print(f"[!] Error: {res['error']}")
                sys.exit(1)
            print(f"[✓] Batch resolved {res.get('resolved_count', 0)} staged entities (errors: {res.get('error_count', 0)}).")
            for item in res.get("results", []):
                print(f"    - [#{item.get('staging_id')}] {item.get('resolution')}")
            for err in res.get("errors", []):
                print(f"    [!] Error (staging_id={err.get('staging_id')}): {err.get('error')}")
        return True

    if getattr(args, "record_distinct_pair", None):
        pair = args.record_distinct_pair
        reason = getattr(args, "reason", "")
        if not reason:
            print("[!] Error: --record-distinct-pair requires an explicit --reason '<notes & evidence anchors>'")
            sys.exit(1)
        res = record_distinct_pair(
            db_path=args.db,
            chat_id=resolved_chat_id,
            entity_a=pair[0],
            entity_b=pair[1],
            reason=reason
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if "error" in res:
                print(f"[!] Error: {res['error']}")
            else:
                print(f"[✓] Recorded distinct pair '{res['entity_1']}' and '{res['entity_2']}'. Negative boundaries added.")
        return True

    return False
