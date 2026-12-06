"""Deterministic Overlap-First entity profiler batching, balanced sharding, and queue cache."""

import json
import math
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple


def build_balanced_shards(
    items: List[Any],
    max_shard_size: int = 25,
    min_tail_size: int = 8,
) -> List[List[Any]]:
    """Split items into balanced shards without empty chunks or tiny tails."""
    if not items:
        return []
    n = len(items)
    eff_max = max(1, int(max_shard_size))
    if n <= eff_max:
        return [list(items)]

    k = math.ceil(n / eff_max)
    eff_min_tail = max(1, min(int(min_tail_size), eff_max))
    while k > 1 and (n / k) < eff_min_tail:
        k -= 1

    base, rem = divmod(n, k)
    shards: List[List[Any]] = []
    idx = 0
    for i in range(k):
        size = base + (1 if i < rem else 0)
        shards.append(list(items[idx : idx + size]))
        idx += size
    return shards


def _ensure_metadata_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT);"
    )
    conn.commit()


def save_entity_profile_queue_cache(
    conn: sqlite3.Connection,
    chat_id: str,
    queue_data: Dict[str, Any],
) -> None:
    """Persist computed Phase B entity profile queue into chat.db metadata."""
    _ensure_metadata_table(conn)
    key = f"entity_profile_queue:{chat_id}"
    payload = json.dumps(queue_data, ensure_ascii=False)
    conn.execute(
        "INSERT INTO metadata (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value;",
        (key, payload),
    )
    conn.commit()


def load_entity_profile_queue_cache(
    conn: sqlite3.Connection,
    chat_id: str,
) -> Optional[Dict[str, Any]]:
    """Load cached Phase B entity profile queue from chat.db metadata if present."""
    _ensure_metadata_table(conn)
    row = conn.execute(
        "SELECT value FROM metadata WHERE key = ?;",
        (f"entity_profile_queue:{chat_id}",),
    ).fetchone()
    if not row or not row[0]:
        return None
    try:
        data = json.loads(row[0])
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def split_cached_queue_entities(
    cached_queue: Optional[Dict[str, Any]],
    current_rows: List[Tuple[Any, ...]],
    min_salience: float,
    profile_contexts: Dict[str, Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Tuple[Any, ...]]]:
    """Partition current_rows into (reused_cached_items, missing_rows_to_scan)."""
    if (
        not cached_queue
        or not isinstance(cached_queue.get("queue"), list)
        or abs(float(cached_queue.get("min_salience_threshold", -1.0)) - float(min_salience)) > 1e-6
    ):
        return [], list(current_rows)

    by_id: Dict[str, Dict[str, Any]] = {}
    by_name: Dict[str, Dict[str, Any]] = {}
    for it in cached_queue["queue"]:
        if not isinstance(it, dict):
            continue
        eid_k = str(it.get("entity_id") or "").strip().lower()
        name_k = str(it.get("name") or "").strip().lower()
        if eid_k:
            by_id[eid_k] = it
        if name_k:
            by_name[name_k] = it

    reused: List[Dict[str, Any]] = []
    missing: List[Tuple[Any, ...]] = []
    for row in current_rows:
        entity_id, name, role, _notes, circle = row
        hit = by_id.get(str(entity_id or "").strip().lower()) or by_name.get(str(name or "").strip().lower())
        if hit is not None:
            tids = list(dict.fromkeys(hit.get("salient_thread_ids") or []))
            reused.append({
                "entity_id": entity_id,
                "name": name,
                "role": role or "unknown",
                "circle": (circle or "subject").strip().lower(),
                "salient_count": len(tids),
                "salient_thread_ids": tids,
                "aliases": list(hit.get("aliases") or []),
                "negative_boundaries": profile_contexts[name]["boundaries"],
            })
        else:
            missing.append(row)
    return reused, missing


def _overlap_coeff(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(min(len(a), len(b)))


def _safe_slug(text: str, max_len: int = 32) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return (cleaned[:max_len].strip("_")) or "cluster"


def _make_batch_name(members: List[Dict[str, Any]], idx: int, is_heavy: bool) -> str:
    names = [m["name"] for m in members]
    if is_heavy and len(names) == 1:
        return f"Heavy: {names[0]}"
    prefix = f"Heavy Cluster {idx}" if is_heavy else f"Batch {idx}"
    shown = " + ".join(names[:3])
    if len(names) > 3:
        shown += f" (+{len(names) - 3})"
    return f"{prefix}: {shown}"


def plan_profiler_batches(
    queue_items: List[Dict[str, Any]],
    qualified_names: Optional[List[str]] = None,
    heavy_threshold: int = 10,
    heavy_overlap_min: float = 0.55,
    satellite_overlap_min: float = 0.70,
    max_heavy_entities: int = 4,
    max_cluster_entities_sharded: int = 5,
    max_standard_entities: int = 6,
    max_standard_threads: int = 25,
    max_shard_size: int = 25,
) -> Dict[str, Any]:
    """Deterministically pack qualified entities into Overlap-First batches and balanced shards."""
    by_lower: Dict[str, Dict[str, Any]] = {
        str(item.get("name", "")).strip().lower(): item
        for item in queue_items
        if item.get("name")
    }

    missing_from_queue: List[str] = []
    if qualified_names is not None:
        selected: List[Dict[str, Any]] = []
        seen_keys: Set[str] = set()
        for qn in qualified_names:
            key = str(qn).strip().lower()
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            if key in by_lower:
                selected.append(by_lower[key])
            else:
                missing_from_queue.append(str(qn).strip())
    else:
        selected = list(queue_items)

    skipped_zero_threads: List[str] = []
    active_items: List[Dict[str, Any]] = []
    for item in selected:
        tids = list(dict.fromkeys(item.get("salient_thread_ids") or []))
        if not tids:
            skipped_zero_threads.append(str(item.get("name", "")))
            continue
        copy_item = dict(item)
        copy_item["salient_thread_ids"] = tids
        copy_item["salient_count"] = len(tids)
        copy_item["_tset"] = set(tids)
        active_items.append(copy_item)

    heavy_items = sorted(
        [x for x in active_items if x["salient_count"] > heavy_threshold],
        key=lambda x: (-x["salient_count"], x["name"].lower()),
    )
    std_items = sorted(
        [x for x in active_items if x["salient_count"] <= heavy_threshold],
        key=lambda x: (-x["salient_count"], x["name"].lower()),
    )

    # Phase 1: Heavy clustering (overlap >= heavy_overlap_min, max_heavy_entities)
    heavy_clusters: List[Dict[str, Any]] = []
    for item in heavy_items:
        best_idx = -1
        best_ov = -1.0
        for idx, cl in enumerate(heavy_clusters):
            if len(cl["members"]) >= max_heavy_entities:
                continue
            ov = _overlap_coeff(item["_tset"], cl["union"])
            if ov >= heavy_overlap_min and ov > best_ov:
                best_ov = ov
                best_idx = idx
        if best_idx >= 0:
            cl = heavy_clusters[best_idx]
            cl["members"].append(item)
            cl["union"] |= item["_tset"]
        else:
            heavy_clusters.append({
                "members": [item],
                "union": set(item["_tset"]),
                "is_heavy": True,
            })

    # Phase 2: Satellite attachment (standard entities with >= satellite_overlap_min inside a heavy cluster)
    remaining_std: List[Dict[str, Any]] = []
    for item in std_items:
        best_idx = -1
        best_ov = -1.0
        tset = item["_tset"]
        for idx, cl in enumerate(heavy_clusters):
            if len(cl["members"]) >= max_cluster_entities_sharded:
                continue
            containment = len(tset & cl["union"]) / float(len(tset))
            if containment >= satellite_overlap_min and containment > best_ov:
                best_ov = containment
                best_idx = idx
        if best_idx >= 0:
            cl = heavy_clusters[best_idx]
            cl["members"].append(item)
            cl["union"] |= tset
        else:
            remaining_std.append(item)

    # Phase 3: Standard Overlap-First greedy packing
    std_clusters: List[Dict[str, Any]] = []
    unassigned = list(remaining_std)
    while unassigned:
        seed = unassigned.pop(0)
        members = [seed]
        union = set(seed["_tset"])

        while len(members) < max_standard_entities and unassigned:
            best_pos = -1
            best_score: Optional[Tuple[float, int, int]] = None
            for pos, cand in enumerate(unassigned):
                cand_union = union | cand["_tset"]
                if len(cand_union) > max_standard_threads:
                    continue
                ov = _overlap_coeff(cand["_tset"], union)
                shared = len(cand["_tset"] & union)
                score = (round(ov, 6), shared, -len(cand_union))
                if best_score is None or score > best_score:
                    best_score = score
                    best_pos = pos
            if best_pos < 0:
                break
            chosen = unassigned.pop(best_pos)
            members.append(chosen)
            union |= chosen["_tset"]

        std_clusters.append({
            "members": members,
            "union": union,
            "is_heavy": False,
        })

    # Phase 4: Build structured output + balanced shards
    all_clusters = heavy_clusters + std_clusters
    batches: List[Dict[str, Any]] = []
    sum_entity_threads = 0
    sum_batch_union_threads = 0
    global_union: Set[str] = set()
    total_shards = 0

    for idx, cl in enumerate(all_clusters, 1):
        members = cl["members"]
        ordered_union: List[str] = []
        seen_t: Set[str] = set()
        for m in members:
            for tid in m["salient_thread_ids"]:
                if tid not in seen_t:
                    seen_t.add(tid)
                    ordered_union.append(tid)

        sum_entity_threads += sum(m["salient_count"] for m in members)
        sum_batch_union_threads += len(ordered_union)
        global_union |= seen_t

        sharding_rec = len(ordered_union) > max_shard_size
        shards: List[Dict[str, Any]] = []
        if sharding_rec:
            chunks = build_balanced_shards(ordered_union, max_shard_size=max_shard_size)
            for s_idx, ch in enumerate(chunks, 1):
                shards.append({
                    "shard_id": s_idx,
                    "thread_ids": ch,
                    "thread_count": len(ch),
                })
            total_shards += len(shards)

        lead_slug = _safe_slug(members[0]["name"], max_len=24)
        batch_key = f"b{idx:02d}_{lead_slug}"
        batch_name = _make_batch_name(members, idx, cl["is_heavy"])

        entities_payload = [
            {
                "entity_id": m.get("entity_id"),
                "canonical_name": m["name"],
                "role": m.get("role", "unknown"),
                "salient_count": m["salient_count"],
                "thread_ids": m["salient_thread_ids"],
                "aliases": m.get("aliases", []),
                "negative_boundaries": m.get("negative_boundaries", []),
            }
            for m in members
        ]

        batches.append({
            "batch_key": batch_key,
            "batch_name": batch_name,
            "is_heavy_cluster": cl["is_heavy"],
            "entities": entities_payload,
            "union_thread_ids": ordered_union,
            "unique_thread_count": len(ordered_union),
            "sharding_recommended": sharding_rec,
            "shards": shards,
        })

    g_cnt = max(1, len(global_union))
    return {
        "batches": batches,
        "skipped_zero_threads": skipped_zero_threads,
        "missing_from_queue": missing_from_queue,
        "stats": {
            "total_entities": len(active_items),
            "total_batches": len(batches),
            "total_shards": total_shards,
            "sum_entity_threads": sum_entity_threads,
            "sum_batch_union_threads": sum_batch_union_threads,
            "global_unique_threads": len(global_union),
            "overlap_multiplier_before": round(sum_entity_threads / g_cnt, 2) if active_items else 0.0,
            "overlap_multiplier_after": round(sum_batch_union_threads / g_cnt, 2) if active_items else 0.0,
        },
    }


def print_profiler_batches_report(plan: Dict[str, Any]) -> None:
    """Print readable Overlap-First profiler batching plan."""
    st = plan.get("stats", {})
    print("\n" + "=" * 95)
    print("📦 DETERMINISTIC OVERLAP-FIRST PHASE B PROFILER BATCHES")
    print("=" * 95)
    print(
        f"Entities: {st.get('total_entities', 0)} -> Batches: {st.get('total_batches', 0)} "
        f"(Shards: {st.get('total_shards', 0)}) | Global Unique Threads: {st.get('global_unique_threads', 0)}"
    )
    print(
        f"Thread Overlap Multiplier: {st.get('overlap_multiplier_before', 0.0):.2f}x -> "
        f"{st.get('overlap_multiplier_after', 0.0):.2f}x"
    )
    if plan.get("skipped_zero_threads"):
        print(f"Skipped (0 salient threads): {', '.join(plan['skipped_zero_threads'])}")
    if plan.get("missing_from_queue"):
        print(f"Missing from queue: {', '.join(plan['missing_from_queue'])}")
    print("-" * 95)
    for b in plan.get("batches", []):
        names = ", ".join(f"{e['canonical_name']}({e['salient_count']})" for e in b["entities"])
        shard_info = (
            f" -> {len(b['shards'])} balanced shards {[s['thread_count'] for s in b['shards']]}"
            if b["shards"] else " (direct)"
        )
        print(f"• [{b['batch_key']}] {b['batch_name']} | {b['unique_thread_count']} unique threads{shard_info}")
        print(f"    Members: {names}")
    print("=" * 95 + "\n")
