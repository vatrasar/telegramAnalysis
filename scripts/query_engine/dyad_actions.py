"""CLI action handlers for Interlocutor Dyad and Entity Pre-Mapping tools."""

import sqlite3
import sys
from typing import Dict, Any, Optional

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


def handle_dyad_and_profile_actions(
    args: Any,
    batch_config: Dict[str, Any],
    resolved_chat_id: Optional[str]
) -> bool:
    """Handle CLI dispatch for --participant-grounding, --interlocutor-grounding, --dyad-episodes, --entity-profile-map, and --entity-profile-queue."""
    participant_target = getattr(args, "participant_grounding", None) or batch_config.get("participant_grounding")
    do_grounding = getattr(args, "interlocutor_grounding", False) or batch_config.get("interlocutor_grounding", False)
    do_dyad_episodes = getattr(args, "dyad_episodes", False) or batch_config.get("dyad_episodes", False)
    entity_map_target = getattr(args, "entity_profile_map", None) or batch_config.get("entity_profile_map")
    do_profile_queue = getattr(args, "entity_profile_queue", False) or batch_config.get("entity_profile_queue", False)

    if not participant_target and not do_grounding and not do_dyad_episodes and not entity_map_target and not do_profile_queue:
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
                import json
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
            batch_size = getattr(args, "batch_size", 4) or 4
            min_sal = getattr(args, "min_salience", None)
            min_salience = min_sal if (min_sal is not None and min_sal > 0.0) else 0.8
            print(f"[*] Pre-mapping threads & filtering via System-1 dual-gate (min_salience >= {min_salience}) for '{entity_map_target}'...")
            profile_map = map_entity_profile_system1(
                conn, resolved_chat_id, entity_map_target, batch_size=batch_size, min_salience=min_salience
            )
            print_entity_profile_map_report(profile_map)

        if do_profile_queue:
            batch_size = getattr(args, "batch_size", 15) or 15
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
                import json
                print(json.dumps(queue, indent=2, ensure_ascii=False))
            else:
                print_entity_profile_queue_report(queue)

    finally:
        conn.close()

    return True
