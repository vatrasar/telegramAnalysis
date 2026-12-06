"""Immediate anti-conflation and collision risk audit for registered entities with cluster grouping."""

import os
import re
import json
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Set, Tuple

from .entities import get_chat_entities
from .conflation_signals import (
    NEGATIVE_BOUNDARY_PATTERNS,
    GENERIC_IGNORE_TOKENS,
    strip_boundary_sections,
    collect_entity_anchors,
    collect_entity_source_labels,
    compute_rare_idf_tokens,
    compute_rare_name_tokens,
    compute_entity_semantic_matrix,
    is_synthetic_dyad_entity,
    is_subject_interlocutor_pair,
    is_chat_participant_entity,
)


def _get_chat_participant_tokens(db_path: str, chat_id: str) -> Set[str]:
    """Fetch participant and chat name tokens to exclude from cross-entity collisions dynamically."""
    tokens = set(GENERIC_IGNORE_TOKENS)
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("SELECT chat_name FROM chats WHERE chat_id = ?", (chat_id,))
        r = cur.fetchone()
        if r and r[0]:
            for w in re.findall(r"\b[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}\b", r[0].lower()):
                tokens.add(w)
        cur.execute("SELECT DISTINCT sender FROM messages WHERE chat_id = ? LIMIT 20", (chat_id,))
        for (sender,) in cur.fetchall():
            if sender:
                for w in re.findall(r"\b[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}\b", sender.lower()):
                    tokens.add(w)
        conn.close()
    except Exception:
        pass
    return tokens


def _extract_tokens(text: str, exclude_tokens: Optional[Set[str]] = None) -> Set[str]:
    """Tokenize text into lowercase alphanumeric words (min 3 chars), excluding noise tokens."""
    words = re.findall(r"\b[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}\b", text.lower())
    if exclude_tokens:
        return {w for w in words if w not in exclude_tokens}
    return set(words)


def _check_negative_boundary(
    e1: Dict[str, Any],
    e2: Dict[str, Any],
    verified_pairs: Optional[Set[Tuple[str, str]]] = None
) -> bool:
    """Check if entity e1 explicitly sets a negative boundary referencing e2 or is cached in disambiguation table."""
    name1 = e1.get("name_or_alias", "").lower()
    name2 = e2.get("name_or_alias", "").lower()
    pair = tuple(sorted([name1, name2]))
    if verified_pairs and pair in verified_pairs:
        return True

    notes1 = (e1.get("associated_descriptors", "") + " " + e1.get("notes", "")).lower()
    e2_name = e2.get("name_or_alias", "").lower()
    e2_id = e2.get("entity_id", "").lower()

    mentions_other = (e2_name in notes1) or (e2_id in notes1)
    has_neg_pattern = any(p.search(notes1) for p in NEGATIVE_BOUNDARY_PATTERNS)
    return mentions_other and has_neg_pattern


def _slug_label(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_") or "label"


def _connected_components(pairs: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Group collision pairs into connected components on the entity graph."""
    adj: Dict[str, Set[str]] = {}
    for p in pairs:
        n1 = p["entity_1"]["name"]
        n2 = p["entity_2"]["name"]
        adj.setdefault(n1, set()).add(n2)
        adj.setdefault(n2, set()).add(n1)

    visited: Set[str] = set()
    components: List[Tuple[Set[str], List[Dict[str, Any]]]] = []
    for node in sorted(adj.keys()):
        if node in visited:
            continue
        comp_nodes: Set[str] = set()
        stack = [node]
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            comp_nodes.add(cur)
            stack.extend(adj[cur] - visited)
        comp_pairs = [
            p for p in pairs
            if p["entity_1"]["name"] in comp_nodes and p["entity_2"]["name"] in comp_nodes
        ]
        components.append((comp_nodes, comp_pairs))

    components.sort(key=lambda x: (-len(x[0]), -len(x[1]), sorted(x[0])[0].lower()))
    return [cp for _, cp in components]


def run_conflation_audit(
    db_path: str,
    chat_id: str,
    semantic_threshold: float = 0.80,
    use_semantic: bool = True,
    precomputed_vectors: Optional[List[List[float]]] = None,
) -> Dict[str, Any]:
    """Run language-agnostic anti-conflation audit on registered entities with cohort grouping."""
    entities = get_chat_entities(db_path, chat_id=chat_id)
    if len(entities) < 2:
        return {
            "chat_id": chat_id,
            "total_entities": len(entities),
            "collision_pairs": [],
            "clusters": [],
            "status": "clear",
            "message": "Fewer than 2 entities registered. No collision risk possible yet."
        }

    exclude_tokens = _get_chat_participant_tokens(db_path, chat_id)
    entity_anchors = collect_entity_anchors(db_path, chat_id, entities)
    entity_labels = collect_entity_source_labels(db_path, chat_id, entities)
    rare_name_by_eid = compute_rare_name_tokens(entities, exclude_tokens)
    rare_tokens_by_eid = compute_rare_idf_tokens(entities, exclude_tokens)
    semantic_matrix: Optional[List[List[float]]] = None
    semantic_fallback_reason: Optional[str] = None
    if use_semantic:
        semantic_matrix, semantic_fallback_reason = compute_entity_semantic_matrix(
            entities, precomputed_vectors=precomputed_vectors
        )

    # Load verified distinct pairs from SQLite
    verified_pairs: Set[Tuple[str, str]] = set()
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute(
            "SELECT entity_a, entity_b FROM entity_disambiguation_pairs WHERE chat_id = ? AND status = 'verified_distinct';",
            (chat_id,)
        )
        for r in cur.fetchall():
            verified_pairs.add(tuple(sorted([r[0].lower(), r[1].lower()])))
        conn.close()
    except Exception:
        pass

    collision_pairs: List[Dict[str, Any]] = []

    for i in range(len(entities)):
        for j in range(i + 1, len(entities)):
            e1 = entities[i]
            e2 = entities[j]

            # Synthetic dyads, Subject<->Interlocutor, and Participant<->Third-Party pairs are structurally distinct
            if (
                is_synthetic_dyad_entity(e1) != is_synthetic_dyad_entity(e2)
                or is_subject_interlocutor_pair(e1, e2)
                or is_chat_participant_entity(e1) != is_chat_participant_entity(e2)
            ):
                continue

            # Separate Subject-circle third parties from Interlocutor-circle third parties
            c1 = (e1.get("social_circle") or "subject").strip().lower()
            c2 = (e2.get("social_circle") or "subject").strip().lower()
            if {c1, c2} == {"subject", "interlocutor"}:
                continue

            shared_anchors = sorted(
                entity_anchors.get(e1["entity_id"], set()) & entity_anchors.get(e2["entity_id"], set())
            )
            shared_labels = sorted(
                entity_labels.get(e1["entity_id"], set()) & entity_labels.get(e2["entity_id"], set())
            )
            shared_name_tokens = sorted(
                rare_name_by_eid.get(e1["entity_id"], set()) & rare_name_by_eid.get(e2["entity_id"], set())
            )
            shared_rare = sorted(
                rare_tokens_by_eid.get(e1["entity_id"], set()) & rare_tokens_by_eid.get(e2["entity_id"], set())
            )
            sem_sim = semantic_matrix[i][j] if semantic_matrix is not None else None
            has_sem = sem_sim is not None and sem_sim >= semantic_threshold

            # Interlocutor-only entities never enter Phase B or Cast; only flag strong identity overlaps
            if c1 == "interlocutor" and c2 == "interlocutor" and not shared_anchors and not shared_labels and not shared_name_tokens:
                continue

            reasons = []
            if shared_anchors:
                reasons.append(f"HARD_ANCHOR_OVERLAP: Shared message ID(s): [{', '.join(f'#{m}' for m in shared_anchors)}]")
            if shared_labels:
                reasons.append(f"SHARED_CHAT_LABEL: [{', '.join(shared_labels)}]")
            if shared_name_tokens:
                reasons.append(f"Shared rare name token(s): [{', '.join(shared_name_tokens)}]")
            if len(shared_rare) >= 2:
                reasons.append(f"Shared rare descriptor token(s): [{', '.join(shared_rare)}]")
            if has_sem:
                reasons.append(f"SEMANTIC_OVERLAP (cos={sem_sim:.2f})")

            if reasons:
                e1_guarded = _check_negative_boundary(e1, e2, verified_pairs)
                e2_guarded = _check_negative_boundary(e2, e1, verified_pairs)
                pair_key = tuple(sorted([e1['name_or_alias'].lower(), e2['name_or_alias'].lower()]))
                is_fully_guarded = e1_guarded or e2_guarded or (pair_key in verified_pairs)

                risk_level = "GUARDED" if is_fully_guarded else "HIGH_RISK"

                pair_entry: Dict[str, Any] = {
                    "entity_1": {
                        "id": e1["entity_id"],
                        "name": e1["name_or_alias"],
                        "role": e1["verified_role"],
                        "descriptors": e1["associated_descriptors"],
                        "has_negative_boundary": e1_guarded
                    },
                    "entity_2": {
                        "id": e2["entity_id"],
                        "name": e2["name_or_alias"],
                        "role": e2["verified_role"],
                        "descriptors": e2["associated_descriptors"],
                        "has_negative_boundary": e2_guarded
                    },
                    "reasons": reasons,
                    "shared_labels": shared_labels,
                    "risk_level": risk_level,
                    "status": "GUARDED" if is_fully_guarded else "UNRESOLVED_CONFLATION_RISK"
                }
                if shared_anchors:
                    pair_entry["hard_anchor_overlap"] = True
                    pair_entry["shared_anchors"] = shared_anchors
                if sem_sim is not None and sem_sim >= semantic_threshold:
                    pair_entry["semantic_similarity"] = round(sem_sim, 3)
                collision_pairs.append(pair_entry)

    # Group unresolved pairs: label-based cohorts first, then connected components ('other', 'other_2', ...)
    cluster_buckets: Dict[str, Set[str]] = {}
    cluster_pairs: Dict[str, List[Dict[str, Any]]] = {}
    cluster_titles: Dict[str, str] = {}

    unresolved_pairs = [p for p in collision_pairs if p["risk_level"] == "HIGH_RISK"]
    unlabeled_pairs: List[Dict[str, Any]] = []
    for p in unresolved_pairs:
        slabels = p.get("shared_labels", [])
        if slabels:
            lbl = slabels[0]
            cgroup = f"label:{_slug_label(lbl)}"
            cluster_titles[cgroup] = f"Label: {lbl}"
            cluster_buckets.setdefault(cgroup, set()).update([p["entity_1"]["name"], p["entity_2"]["name"]])
            cluster_pairs.setdefault(cgroup, []).append(p)
        else:
            unlabeled_pairs.append(p)

    for idx, comp_pairs in enumerate(_connected_components(unlabeled_pairs), 1):
        cgroup = "other" if idx == 1 else f"other_{idx}"
        cluster_titles[cgroup] = "Other" if idx == 1 else f"Other #{idx}"
        for p in comp_pairs:
            cluster_buckets.setdefault(cgroup, set()).update([p["entity_1"]["name"], p["entity_2"]["name"]])
            cluster_pairs.setdefault(cgroup, []).append(p)

    clusters_report = []
    for cgroup, members in sorted(cluster_buckets.items(), key=lambda x: (-len(x[1]), x[0])):
        if len(members) >= 2:
            cp_list = cluster_pairs[cgroup]
            clusters_report.append({
                "cluster_id": cgroup,
                "title": cluster_titles.get(cgroup, cgroup.capitalize()),
                "member_count": len(members),
                "members": sorted(list(members)),
                "unresolved_pair_count": len(cp_list),
                "pairs": cp_list
            })

    high_risk_count = len(unresolved_pairs)
    overall_status = "WARNING_CONFLATION_DETECTED" if high_risk_count > 0 else "OK"

    result: Dict[str, Any] = {
        "chat_id": chat_id,
        "total_entities": len(entities),
        "total_potential_collisions": len(collision_pairs),
        "high_risk_unresolved": high_risk_count,
        "clusters_count": len(clusters_report),
        "clusters": clusters_report,
        "status": overall_status,
        "collision_pairs": collision_pairs
    }
    if semantic_fallback_reason:
        result["semantic_fallback_reason"] = semantic_fallback_reason
    return result


def print_conflation_audit(report: Dict[str, Any]) -> None:
    """Print ASCII report of anti-conflation audit organized into thematic clusters."""
    chat_id = report.get("chat_id", "")
    print("\n" + "=" * 80)
    print(f"🚨 IMMEDIATE ANTI-CONFLATION & COLLISION AUDIT [Chat: {chat_id}]")
    print(f"   Registered Entities Scanned:  {report.get('total_entities', 0)}")
    print(f"   Potential Collision Pairs:    {report.get('total_potential_collisions', 0)}")
    print(f"   High Risk Unresolved:         {report.get('high_risk_unresolved', 0)}")
    print(f"   Unresolved Thematic Clusters: {report.get('clusters_count', 0)}")
    if report.get("semantic_fallback_reason"):
        print(f"   [!] Semantic fallback:        {report['semantic_fallback_reason']} (deterministic signals only)")
    print("=" * 80)

    clusters = report.get("clusters", [])
    all_pairs = report.get("collision_pairs", [])
    guarded_count = sum(1 for p in all_pairs if p["risk_level"] == "GUARDED")

    if report.get("high_risk_unresolved", 0) == 0:
        print("✓ All registered entities verified. No unresolved conflation risks detected.")
        if guarded_count > 0:
            print(f"🛡️  {guarded_count} pairwise relations verified & guarded in SQLite (entity_disambiguation_pairs).")
        print("=" * 80 + "\n")
        return

    # 1. Print thematic clusters
    if clusters:
        print("\n👥 THEMATIC CONFLATION CLUSTERS (AUDIT TOGETHER AS A COHORT):")
        print("   Do not split into individual pairwise reviews. Delegate each cluster to an entity-investigator subagent.\n")

        for idx, cl in enumerate(clusters, 1):
            cid = cl["cluster_id"]
            cnt = cl["member_count"]
            pr_cnt = cl["unresolved_pair_count"]
            print(f"[{idx}] CLUSTER: '{cl['title']}' ({cnt} members | {pr_cnt} pairwise collisions)")
            print("   Members in Cohort:")
            for m in cl["members"]:
                print(f"     • {m}")

            print("   👉 SUBAGENT INVESTIGATION MANDATE:")
            print(f"      1. Dispatch an entity-investigator subagent to audit this entire {cnt}-member cohort.")
            print("      2. If any members are duplicate aliases of the same person, merge them:")
            print(f"         python3 .agents/scripts/query_chat.py -C {chat_id} --merge-entity <src> --into-entity <tgt> --reason '<evidence>'")
            print("      3. If all members in this cohort are verified distinct individuals, resolve the entire cluster at once:")
            print(f"         python3 .agents/scripts/query_chat.py -C {chat_id} --resolve-cluster \"{cid}\" --reason '<investigation notes & distinct anchors>'")
            print("-" * 80)

    # 2. Print any individual isolated pairs not already covered by a printed cluster
    clustered_pair_keys = {
        tuple(sorted([p["entity_1"]["name"], p["entity_2"]["name"]]))
        for cl in clusters
        for p in cl.get("pairs", [])
    }
    isolated_pairs = [
        p for p in all_pairs
        if p["risk_level"] == "HIGH_RISK"
        and tuple(sorted([p["entity_1"]["name"], p["entity_2"]["name"]])) not in clustered_pair_keys
    ]
    if isolated_pairs:
        print(f"\n⚠️  ISOLATED COLLISION PAIRS ({len(isolated_pairs)} pairs):")
        for idx, p in enumerate(isolated_pairs, 1):
            e1 = p["entity_1"]
            e2 = p["entity_2"]
            print(f"  [{idx}] '{e1['name']}' vs '{e2['name']}'")
            print(f"      Factor: {'; '.join(p['reasons'])}")
            print(f"      Action: python3 .agents/scripts/query_chat.py -C {chat_id} --record-distinct-pair \"{e1['name']}\" \"{e2['name']}\" --reason '<evidence>'")

    if guarded_count > 0:
        print(f"\n🛡️  {guarded_count} other collision pairs are already GUARDED in SQLite.")

    print("\n" + "=" * 80 + "\n")


def resolve_entity_cluster(
    db_path: str,
    chat_id: str,
    cluster_key: str,
    reason: str
) -> Dict[str, Any]:
    """Resolve all pairwise collisions in a named cluster in a single atomic SQLite transaction."""
    if not reason or not reason.strip():
        return {"error": "Resolving a cluster requires an explicit --reason '<audit findings & anchors>'."}

    entities = get_chat_entities(db_path, chat_id=chat_id)
    ck = cluster_key.strip().lower()

    # Prefer the exact cluster cohort computed by run_conflation_audit so 'other' and role clusters match 1:1
    audit = run_conflation_audit(db_path, chat_id, use_semantic=True)
    matched_cluster = next(
        (cl for cl in audit.get("clusters", []) if str(cl.get("cluster_id", "")).strip().lower() == ck),
        None,
    )

    by_name = {e["name_or_alias"]: e for e in entities}
    matched_entities: List[Dict[str, Any]] = []
    if matched_cluster is not None:
        matched_entities = [by_name[m] for m in matched_cluster.get("members", []) if m in by_name]
    elif ck:
        label_key = ck[6:] if ck.startswith("label:") else ck
        pat = re.compile(r"\b" + re.escape(label_key) + r"\b", re.IGNORECASE)
        for e in entities:
            text = f"{e['name_or_alias']} {e.get('verified_role') or ''} {e.get('source_labels') or ''}"
            if pat.search(text):
                matched_entities.append(e)

    if len(matched_entities) < 2:
        return {
            "error": f"Found fewer than 2 entities matching cluster '{cluster_key}'. Matching: {[e['name_or_alias'] for e in matched_entities]}"
        }

    now_iso = datetime.now(timezone.utc).isoformat()
    reason_clean = reason.strip()

    records = []
    names = [e["name_or_alias"] for e in matched_entities]
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            p1, p2 = sorted([names[i], names[j]])
            records.append((chat_id, p1, p2, now_iso, reason_clean, now_iso, reason_clean))

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.executemany("""
    INSERT INTO entity_disambiguation_pairs (chat_id, entity_a, entity_b, status, audited_at, reason)
    VALUES (?, ?, ?, 'verified_distinct', ?, ?)
    ON CONFLICT(chat_id, entity_a, entity_b) DO UPDATE SET
        status = 'verified_distinct', audited_at = ?, reason = ?;
    """, records)

    # Append single clean cluster note to matching entities
    cluster_tag = f"Cohort verified distinct ({cluster_key}): {reason_clean}"
    for e in matched_entities:
        eid = e["entity_id"]
        cur.execute("SELECT notes FROM chat_entities WHERE entity_id = ? AND chat_id = ?;", (eid, chat_id))
        r = cur.fetchone()
        old_notes = r[0] if r and r[0] else ""
        if cluster_tag not in old_notes:
            new_notes = f"{old_notes}; {cluster_tag}" if old_notes else cluster_tag
            cur.execute("UPDATE chat_entities SET notes = ?, updated_at = ? WHERE entity_id = ? AND chat_id = ?;",
                        (new_notes, now_iso, eid, chat_id))

    conn.commit()
    conn.close()

    return {
        "status": "cluster_resolved",
        "chat_id": chat_id,
        "cluster": cluster_key,
        "entities_count": len(matched_entities),
        "entities": names,
        "pairs_recorded": len(records),
        "reason": reason_clean
    }


def resolve_distinct_pairs_batch(db_path: str, chat_id: str, batch_input: str) -> Dict[str, Any]:
    """Batch record verified distinct entity pairs from a JSON file or JSON string."""
    if os.path.isfile(batch_input):
        with open(batch_input, "r", encoding="utf-8") as f:
            pairs_data = json.load(f)
    else:
        pairs_data = json.loads(batch_input)

    if not isinstance(pairs_data, list):
        return {"error": "Batch input must be a JSON array of objects with 'entity_1', 'entity_2', and 'reason'."}

    now_iso = datetime.now(timezone.utc).isoformat()
    records = []
    for it in pairs_data:
        e1 = it.get("entity_1") or it.get("entity_a")
        e2 = it.get("entity_2") or it.get("entity_b")
        reason = it.get("reason", "").strip()
        if not e1 or not e2 or not reason:
            continue
        p1, p2 = sorted([e1, e2])
        records.append((chat_id, p1, p2, now_iso, reason, now_iso, reason))

    if not records:
        return {"error": "No valid pairs found in batch input."}

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.executemany("""
    INSERT INTO entity_disambiguation_pairs (chat_id, entity_a, entity_b, status, audited_at, reason)
    VALUES (?, ?, ?, 'verified_distinct', ?, ?)
    ON CONFLICT(chat_id, entity_a, entity_b) DO UPDATE SET
        status = 'verified_distinct', audited_at = ?, reason = ?;
    """, records)
    conn.commit()
    conn.close()

    return {"status": "batch_pairs_recorded", "chat_id": chat_id, "total_pairs_recorded": len(records)}
