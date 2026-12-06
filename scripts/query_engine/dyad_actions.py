"""CLI action handlers for Interlocutor Dyad and Entity Pre-Mapping tools."""

import json
import os
import sqlite3
import sys
from typing import Dict, Any, List, Optional

from .interlocutor_dyad import (
    build_interlocutor_grounding_card,
    build_participant_grounding_cards,
    build_dyad_episodes_map,
    print_interlocutor_grounding_report,
    print_participant_grounding_report,
    print_dyad_episodes_report,
)
from .entity_profile_decider import (
    map_entity_profile_system1,
    print_entity_profile_map_report,
    build_entity_profile_queue,
    print_entity_profile_queue_report,
)
from .entity_profile_data import _load_entity_profile_context
from .profiler_batching import (
    load_entity_profile_queue_cache,
    save_entity_profile_queue_cache,
    plan_profiler_batches,
    print_profiler_batches_report,
)


def _parse_qualified_entities(raw: Any) -> Optional[List[str]]:
    if raw is None:
        return None
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    text = str(raw).strip()
    if not text:
        return []
    if os.path.isfile(text):
        with open(text, "r", encoding="utf-8") as fh:
            text = fh.read().strip()
    if text.startswith("["):
        parsed = json.loads(text)
        return [str(x).strip() for x in parsed if str(x).strip()]
    return [tok.strip() for tok in text.split(",") if tok.strip()]


def handle_dyad_and_profile_actions(
    args: Any,
    batch_config: Dict[str, Any],
    resolved_chat_id: Optional[str]
) -> bool:
    """Handle CLI dispatch for dyad grounding, entity pre-mapping, profile queue, and deterministic batch planning."""
    participant_target = getattr(args, "participant_grounding", None) or batch_config.get("participant_grounding")
    do_grounding = getattr(args, "interlocutor_grounding", False) or batch_config.get("interlocutor_grounding", False)
    do_dyad_episodes = getattr(args, "dyad_episodes", False) or batch_config.get("dyad_episodes", False)
    entity_map_target = getattr(args, "entity_profile_map", None) or batch_config.get("entity_profile_map")
    do_profile_queue = getattr(args, "entity_profile_queue", False) or batch_config.get("entity_profile_queue", False)
    do_plan_batches = getattr(args, "plan_profile_batches", False) or batch_config.get("plan_profile_batches", False)

    if not any([participant_target, do_grounding, do_dyad_episodes, entity_map_target, do_profile_queue, do_plan_batches]):
        return False

    if not resolved_chat_id:
        print("[!] Error: A valid chat ID (-C <chat_id>) is required.", file=sys.stderr)
        sys.exit(1)

    conn = sqlite3.connect(args.db)

    try:
        if participant_target:
            print(f"[*] Extracting System-1 6-Vector Participant Grounding ({participant_target}) for chat '{resolved_chat_id}'...")
            res = build_participant_grounding_cards(
                conn, resolved_chat_id, target=participant_target, subject=getattr(args, "subject", None)
            )
            if getattr(args, "json", False):
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print_participant_grounding_report(res)

        if do_grounding:
            print(f"[*] Extracting System-1 Interlocutor Biographical Grounding for chat '{resolved_chat_id}'...")
            card = build_interlocutor_grounding_card(conn, resolved_chat_id, subject=getattr(args, "subject", None))
            print_interlocutor_grounding_report(card)

        if do_dyad_episodes:
            print(f"[*] Extracting System-1 Dyadic Interaction Episodes for chat '{resolved_chat_id}'...")
            episodes = build_dyad_episodes_map(conn, resolved_chat_id, subject=getattr(args, "subject", None))
            print_dyad_episodes_report(episodes, resolved_chat_id)

        if entity_map_target:
            batch_size = getattr(args, "batch_size", 25) or 25
            min_sal = getattr(args, "min_salience", None)
            min_salience = min_sal if (min_sal is not None and min_sal > 0.0) else 0.8
            print(f"[*] Pre-mapping threads & filtering via System-1 dual-gate (min_salience >= {min_salience}) for '{entity_map_target}'...")
            profile_map = map_entity_profile_system1(
                conn, resolved_chat_id, entity_map_target, batch_size=batch_size, min_salience=min_salience
            )
            print_entity_profile_map_report(profile_map)

        if do_profile_queue:
            batch_size = getattr(args, "batch_size", 25) or 25
            min_sal = getattr(args, "min_salience", None)
            min_salience = min_sal if (min_sal is not None and min_sal > 0.0) else 0.8
            queue = build_entity_profile_queue(
                conn,
                resolved_chat_id,
                batch_size=batch_size,
                min_salience=min_salience,
                force_refresh=getattr(args, "force_full", False),
            )
            if getattr(args, "json", False):
                print(json.dumps(queue, indent=2, ensure_ascii=False))
            else:
                print_entity_profile_queue_report(queue)

        if do_plan_batches:
            batch_size = getattr(args, "batch_size", 25) or 25
            min_sal = getattr(args, "min_salience", None)
            min_salience = min_sal if (min_sal is not None and min_sal > 0.0) else 0.8
            raw_qualified = getattr(args, "qualified_entities", None)
            if raw_qualified is None:
                raw_qualified = batch_config.get("qualified_entities")
            qualified_names = _parse_qualified_entities(raw_qualified)

            queue = load_entity_profile_queue_cache(conn, resolved_chat_id)
            if not queue or not isinstance(queue.get("queue"), list):
                queue = build_entity_profile_queue(
                    conn, resolved_chat_id, batch_size=batch_size, min_salience=min_salience
                )

            queue_items: List[Dict[str, Any]] = list(queue.get("queue", []))
            if qualified_names:
                known = {str(it.get("name", "")).strip().lower() for it in queue_items}
                added_any = False
                for qn in qualified_names:
                    if qn.lower() not in known:
                        row = conn.execute(
                            "SELECT entity_id, name_or_alias, verified_role FROM chat_entities "
                            "WHERE chat_id = ? AND lower(name_or_alias) = lower(?);",
                            (resolved_chat_id, qn),
                        ).fetchone()
                        if row:
                            pm = map_entity_profile_system1(
                                conn, resolved_chat_id, row[1], batch_size=batch_size, min_salience=min_salience
                            )
                            tids = [t["thread_id"] for t in pm.get("threads", [])]
                            pctx = _load_entity_profile_context(conn, resolved_chat_id, row[1])
                            queue_items.append({
                                "entity_id": row[0],
                                "name": row[1],
                                "role": row[2] or "unknown",
                                "salient_count": len(tids),
                                "salient_thread_ids": tids,
                                "aliases": pm.get("aliases", []),
                                "negative_boundaries": pctx.get("boundaries", []),
                            })
                            known.add(row[1].lower())
                            added_any = True
                if added_any:
                    queue["queue"] = queue_items
                    queue["entity_count"] = len(queue_items)
                    save_entity_profile_queue_cache(conn, resolved_chat_id, queue)

            plan = plan_profiler_batches(
                queue_items,
                qualified_names=qualified_names,
                max_standard_threads=batch_size,
                max_shard_size=batch_size,
            )
            if getattr(args, "json", False):
                print(json.dumps(plan, indent=2, ensure_ascii=False))
            else:
                print_profiler_batches_report(plan)

    finally:
        conn.close()

    return True
