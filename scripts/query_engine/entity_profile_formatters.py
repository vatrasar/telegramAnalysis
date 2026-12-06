"""Terminal presentation formatters for System-1 entity profile maps and Phase B queues."""

from typing import Any, Dict


def print_entity_profile_map_report(profile_map: Dict[str, Any]) -> None:
    """Print readable terminal report of entity full-archive scan and dual-gate salience filtering."""
    entity = profile_map["entity_name"]
    min_sal = profile_map.get("min_salience_threshold", 0.8)
    print("\n" + "=" * 95)
    print(f"🎯 SYSTEM-1 ENTITY FULL-ARCHIVE SCAN & GROUNDING: {entity.upper()} [Chat: {profile_map['chat_id']}]")
    print("=" * 95)
    print(f"Aliases / Search Patterns:   {', '.join(profile_map['aliases'])}")
    print(f"Total Threads Scanned:       {profile_map.get('total_candidates_scanned', profile_map.get('total_threads_found', 0))} (Full System-1 Archive Scan)")
    print(f"Verified Salient Threads:    {profile_map['total_threads_found']} (Threshold >= {min_sal})")
    print("-" * 95)

    print("📋 MODULE A: BIOGRAPHICAL FACTSHEET (GROUNDING)")
    bio = profile_map.get("module_a_factsheet", {})
    occ = ", ".join(bio.get("occupations", [])) or "None detected"
    loc = ", ".join(bio.get("locations", [])) or "None detected"
    mar = ", ".join(bio.get("biographical_markers", [])) or "None detected"
    print(f"  • Occupation / Work: {occ}")
    print(f"  • Location / Origin: {loc}")
    print(f"  • Traits / Markers:  {mar}")
    print("-" * 95)

    print("🔍 MODULE B: VERIFIED RELATIONAL & BIOGRAPHICAL THREADS (SORTED BY SALIENCE)")
    print(f"{'Thread ID':<24} | {'RelDepth':<8} | {'BioSal':<7} | {'MaxSal':<7} | {'Conf':<5} | {'Preview'}")
    print("-" * 95)
    for t in profile_map.get("threads", []):
        tid = t["thread_id"]
        rel = f"{t.get('relational_depth', 0.0):.1f}"
        bio_s = f"{t.get('biographical_salience', 0.0):.1f}"
        mx = f"{t.get('max_salience', 0.0):.1f}"
        conf = f"{t.get('confidence', 0.0):.2f}"
        q = (t.get("quote_preview") or "").replace("\n", " ")
        if len(q) > 38:
            q = q[:35] + "..."
        print(f"{tid:<24} | {rel:<8} | {bio_s:<7} | {mx:<7} | {conf:<5} | {q}")

    shards = profile_map.get("shards", [])
    if shards:
        print("-" * 95)
        print(f"📦 RECOMMENDED SHARD PACKAGES FOR 'entity-shard-auditor' ({len(shards)} shards):")
        for s in shards:
            tids = ", ".join(s["thread_ids"])
            avg_s = s.get("avg_salience", s.get("avg_depth", 0.0))
            print(f"  • Shard {s['shard_id']} (Avg Salience: {avg_s}): {tids}")

    print("=" * 95 + "\n")


def print_entity_profile_queue_report(queue_data: Dict[str, Any]) -> None:
    """Print a compact 1-line-per-entity Phase B dispatch queue for entity-reconciler/supervisor."""
    items = queue_data.get("queue", [])
    cache_part = ""
    if "cache_reused" in queue_data or "newly_scanned" in queue_data:
        cache_part = f" | Cached: {queue_data.get('cache_reused', 0)} | Scanned: {queue_data.get('newly_scanned', len(items))}"
    print(f"\n📋 PHASE B SALIENCE QUEUE [Chat: {queue_data['chat_id']} | Entities: {len(items)} | MinSalience: {queue_data.get('min_salience_threshold', 0.8)}{cache_part}]")
    print("-" * 100)
    if not items:
        print("  (No registered third-party entities found.)")
    for item in items:
        circle = item.get("circle", "subject")
        extra_aliases = [a for a in (item.get("aliases") or []) if a.lower() != item["name"].lower()][:3]
        alias_part = f" | aliases=[{', '.join(extra_aliases)}]" if extra_aliases else ""
        print(f"• {item['name']} [role={item['role']} | circle={circle}] -> {item['salient_count']} salient threads{alias_part}")
    print("-" * 100)
    print("(Full salient_thread_ids & boundaries cached in SQLite for --plan-profile-batches; use --json to inspect raw IDs.)\n")
