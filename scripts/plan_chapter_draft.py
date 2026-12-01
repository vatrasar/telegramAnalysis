#!/usr/bin/env python3
"""Lightweight Chapter Drafting & Subsection Delegation Planner.

Evaluates fact volume `F` for a target chapter WITHOUT dumping full quotes or
fact bodies into the parent `chapter-drafter`'s context. Tells the drafter
deterministically:
  - `mode`: SINGLE_PASS (0 subagents), GROUPED_SUBSECTIONS (2-3), or FULL_FANOUT
  - `recommended_subagents`: exact number of `subsection-drafter` workers to spawn
  - `bundles`: disjoint/scoped `fact_ids`, `spheres`, `output_files`, and exact
    `--export-facts --fact-ids ...` commands so each worker loads ONLY its slice.

Heavy subsections (>20 facts by default) are automatically split semantically via
`cluster_facts.cluster_facts_hierarchical` into <=15-fact sub-parts.
"""

import argparse
import json
import os
import re
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from cluster_facts import (
    cluster_facts_hierarchical,
    extract_keywords_from_cluster,
    fetch_facts_and_vectors,
    find_medoid_fact,
    resolve_db_path,
)
from common.scope import build_report_dir, build_scoped_chat_key

# Canonical subsection blueprints: (slug, title, default_spheres, keywords)
CHAPTER_BLUEPRINTS: Dict[str, List[Tuple[str, str, List[str], List[str]]]] = {
    "01_dossier": [
        ("01_header_and_executive_summary", "Header, Case File & Executive Summary", ["A", "B", "C", "D", "E", "F"],
         ["identity", "personality", "defense", "conflict", "attachment", "worldview", "core", "coping", "pattern", "relational", "religion", "faith", "self", "dyad"]),
        ("02_chronological_life_timeline", "Chronological Life Timeline & Formative Crucibles", ["B", "D", "E", "F"],
         ["timeline", "childhood", "born", "grew up", "school", "university", "college", "graduat", "career", "job", "work", "surgery", "ill", "sick", "deaf", "year", "201", "202", "age", "moved", "past", "ex", "marriage", "divorce", "family"]),
    ],
    "04_attachment_ocean": [
        ("01_attachment_style", "Attachment Style Diagnosis (Primary & Secondary)", ["D", "E"],
         ["attachment", "anxious", "avoidant", "abandon", "trust", "intimacy", "silence", "protest", "deactivat", "mother", "father", "parent", "partner", "ex", "romantic", "marriage", "dyad", "reassur", "fear"]),
        ("02_ocean_neuroticism_agreeableness", "Big Five: Neuroticism & Agreeableness", ["A", "D", "E", "F"],
         ["anxiety", "worry", "stress", "neuroti", "mood", "sleep", "hypersomnia", "guilt", "conflict", "agreeable", "empathy", "boundary", "apolog", "sensitiv", "cry", "sad", "panic", "cancer", "health", "somatic", "overthink"]),
        ("03_ocean_openness_conscientiousness_extraversion", "Big Five: Openness, Conscientiousness & Extraversion", ["A", "B", "C", "F"],
         ["openness", "curios", "tech", "religion", "islam", "worldview", "polit", "travel", "conscient", "work", "study", "plan", "goal", "discipline", "routine", "finance", "extraver", "introver", "social", "friend", "awkward", "weird", "alone", "hobby"]),
        ("04_triangulation_and_archetypes", "Triangulation & Core Relational Archetypes", ["A", "D", "E"],
         ["triangul", "archetype", "compar", "third party", "rival", "jealous", "mentor", "savior", "caregiver", "control", "dynamic", "suitor", "peer", "interlocutor"]),
    ],
    "05_tactical_playbook": [
        ("01_emotional_triggers_and_warnings", "Emotional Triggers ('Red Buttons') & Early Warnings", ["A", "D", "E", "F"],
         ["trigger", "red button", "anger", "upset", "hurt", "warning", "withdraw", "silent", "stress", "fear", "jealous", "critic", "overwhelm", "pressure", "worry"]),
        ("02_acute_deescalation_protocols", "Acute Conflict De-escalation & Cooldown Protocols", ["D", "E"],
         ["de-escalat", "calm", "reassur", "cooldown", "conflict", "fight", "argument", "repair", "apolog", "space", "patience", "soothe", "dyad", "gap"]),
        ("03_dos_and_donts_case_studies", "Categorical Do's & Don'ts (Chat Case Studies)", ["A", "B", "C", "E"],
         ["react", "response", "humor", "joke", "validat", "praise", "avoid", "mistake", "miscommunicat", "advice", "religion", "respect", "positive", "support"]),
        ("04_constructive_boundary_enforcement", "Constructive Boundary Enforcement", ["A", "B", "D", "E"],
         ["boundary", "limit", "decline", "refuse", "pressure", "guilt", "expectation", "autonomy", "space", "assert", "demand", "burden", "reluctan"]),
    ],
    "06_reliability_and_defenses": [
        ("01_statement_reliability_index", "Statement Reliability Index", ["B", "C", "E"],
         ["promise", "plan", "declar", "contradict", "wishful", "dream", "future", "follow-through", "consisten", "reliable", "truth", "claim", "goal", "ambition"]),
        ("02_cognitive_blind_spots", "Cognitive Blind Spots", ["A", "B", "C", "D", "E"],
         ["blind spot", "rationaliz", "denial", "minimiz", "unaware", "self-decept", "contradict", "bias", "paradox", "cognitive", "rehearsal", "distortion"]),
        ("03_unspoken_core_need", "Unspoken Core Need Behind Defenses", ["D", "E", "F"],
         ["need", "longing", "validat", "safety", "love", "belong", "approval", "fear", "lonely", "abandon", "worth", "insecure", "burden", "care"]),
        ("04_defusing_distortions_and_defenses", "Defusing Cognitive Distortions & Defenses", ["A", "D", "E"],
         ["defense", "deflect", "humor", "joke", "intellectualiz", "avoid", "project", "guilt", "manipulat", "test", "passive", "withdraw", "cope", "positive"]),
    ],
}


def normalize_chapter_key(raw: str) -> str:
    """Normalize chapter filename or key (e.g. '04_attachment_ocean.md' -> '04_attachment_ocean')."""
    base = os.path.basename(raw.strip()).lower()
    if base.endswith(".md"):
        base = base[:-3]
    return base


def _score_fact_for_subsection(fact: Dict[str, Any], spheres: List[str], keywords: List[str]) -> float:
    text = f"{fact.get('category', '')} {fact.get('fact_summary', '')} {fact.get('verbatim_quote', '')}".lower()
    score = 0.0
    sph = (fact.get("sphere_id") or "").upper()
    if sph and sph in spheres:
        score += 2.0
    for kw in keywords:
        if kw in text:
            score += 1.5
    return score


def _partition_facts_by_blueprint(
    facts: List[Dict[str, Any]],
    blueprint: List[Tuple[str, str, List[str], List[str]]],
) -> List[Dict[str, Any]]:
    """Assign each fact exclusively to its best-matching subsection (zero duplication)."""
    buckets: List[List[Dict[str, Any]]] = [[] for _ in blueprint]
    for f in facts:
        best_idx = 0
        best_score = -1.0
        for idx, (_, _, spheres, keywords) in enumerate(blueprint):
            sc = _score_fact_for_subsection(f, spheres, keywords)
            # Tie-break toward smaller bucket for balanced load
            if sc > best_score or (sc == best_score and len(buckets[idx]) < len(buckets[best_idx])):
                best_score = sc
                best_idx = idx
        buckets[best_idx].append(f)

    sections: List[Dict[str, Any]] = []
    for (slug, title, spheres, _), b_facts in zip(blueprint, buckets):
        used_spheres = sorted({(f.get("sphere_id") or "").upper() for f in b_facts if f.get("sphere_id")})
        sections.append(
            {
                "slug": slug,
                "title": title,
                "spheres": used_spheres or spheres,
                "facts": b_facts,
            }
        )
    return sections


def _partition_custom_chapter(
    conn: sqlite3.Connection,
    chat_id: str,
    chapter_key: str,
    facts: List[Dict[str, Any]],
    max_cluster_size: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Filter facts for a custom section (if registered) and cluster into 2-4 subsections."""
    filtered = facts
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='custom_report_sections';")
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT section_title, rationale, associated_threads FROM custom_report_sections "
            "WHERE chat_id = ? AND lower(replace(target_filename, '.md', '')) = ?;",
            (chat_id, chapter_key),
        )
        row = cur.fetchone()
        if row:
            tids = {t.strip() for t in re.split(r"[,\s]+", row[2] or "") if t.strip()}
            kws = [w for w in re.findall(r"[a-zA-Z]{4,}", f"{row[0] or ''} {row[1] or ''}".lower())]
            matched = [
                f for f in facts
                if (f.get("thread_id") in tids)
                or any(k in f"{f.get('category', '')} {f.get('fact_summary', '')}".lower() for k in kws)
            ]
            if matched:
                filtered = matched

    if len(filtered) <= max_cluster_size:
        return filtered, [
            {
                "slug": f"01_{chapter_key}",
                "title": chapter_key.replace("_", " ").title(),
                "spheres": sorted({(f.get("sphere_id") or "").upper() for f in filtered if f.get("sphere_id")}),
                "facts": filtered,
            }
        ]

    k = max(2, min(4, (len(filtered) + max_cluster_size - 1) // max_cluster_size))
    clusters = cluster_facts_hierarchical(filtered, k)
    sections = []
    for idx, c_facts in enumerate(clusters, 1):
        med = find_medoid_fact(c_facts)
        kws = extract_keywords_from_cluster(c_facts)[:3]
        slug_tail = "_".join(kws) if kws else f"part_{idx}"
        sections.append(
            {
                "slug": f"{idx:02d}_{slug_tail}",
                "title": (med.get("fact_summary") or f"Part {idx}")[:70],
                "spheres": sorted({(f.get("sphere_id") or "").upper() for f in c_facts if f.get("sphere_id")}),
                "facts": c_facts,
            }
        )
    return filtered, sections


def _split_heavy_subsections(
    sections: List[Dict[str, Any]],
    subsection_threshold: int,
    max_cluster_size: int,
) -> List[Dict[str, Any]]:
    """Split any single subsection exceeding `subsection_threshold` into <=max_cluster_size sub-parts."""
    expanded: List[Dict[str, Any]] = []
    for sec in sections:
        s_facts = sec["facts"]
        if len(s_facts) <= subsection_threshold:
            expanded.append(sec)
            continue
        k = max(2, (len(s_facts) + max_cluster_size - 1) // max_cluster_size)
        sub_clusters = cluster_facts_hierarchical(s_facts, k)
        for sub_idx, c_facts in enumerate(sub_clusters):
            letter = chr(ord("a") + sub_idx)
            med = find_medoid_fact(c_facts)
            kws = extract_keywords_from_cluster(c_facts)[:3]
            used_spheres = sorted({(f.get("sphere_id") or "").upper() for f in c_facts if f.get("sphere_id")})
            expanded.append(
                {
                    "slug": f"{sec['slug']}_{letter}",
                    "title": f"{sec['title']} (Part {letter.upper()}: {', '.join(kws) or 'sub-cluster'})",
                    "spheres": used_spheres or sec["spheres"],
                    "facts": c_facts,
                    "medoid_hint": (med.get("fact_summary") or "")[:90],
                }
            )
    return expanded


def _pack_into_bundles(
    sections: List[Dict[str, Any]],
    chapter_key: str,
    chat_id: str,
    mode: str,
    max_bundle_facts: int = 35,
    max_workers: int = 5,
    subject: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Pack subsections into balanced workers (2-3 in GROUPED_SUBSECTIONS, up to max_workers in FULL_FANOUT)."""
    non_empty = [s for s in sections if s["facts"]] or sections
    worker_cap = 3 if mode == "GROUPED_SUBSECTIONS" else max_workers

    # Greedy sequential bin-packing so small subsections (e.g. 8 facts) share a worker instead of spawning micro-agents
    raw_bundles: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    current_count = 0
    for sec in non_empty:
        cnt = len(sec["facts"])
        if current and (current_count + cnt > max_bundle_facts):
            raw_bundles.append(current)
            current = [sec]
            current_count = cnt
        else:
            current.append(sec)
            current_count += cnt
    if current:
        raw_bundles.append(current)

    # Merge smallest adjacent pair if over worker_cap
    while len(raw_bundles) > worker_cap:
        best_i = min(
            range(len(raw_bundles) - 1),
            key=lambda i: sum(len(s["facts"]) for s in raw_bundles[i]) + sum(len(s["facts"]) for s in raw_bundles[i + 1]),
        )
        raw_bundles[best_i].extend(raw_bundles[best_i + 1])
        raw_bundles.pop(best_i + 1)

    out_bundles: List[Dict[str, Any]] = []
    report_dir = build_report_dir(chat_id, subject)
    sub_dir = f"{report_dir}/{chapter_key}_subsections"
    subj_flag = f" --subject {subject}" if subject and str(subject).strip() else ""
    for b_idx, b_secs in enumerate(raw_bundles, 1):
        fids = sorted({f["fact_id"] for s in b_secs for f in s["facts"]})
        spheres = sorted({sp for s in b_secs for sp in s["spheres"] if sp})
        fids_csv = ",".join(str(x) for x in fids)
        out_bundles.append(
            {
                "bundle_id": b_idx,
                "role": f"{chapter_key} Subsection Bundle {b_idx}",
                "subsections": [
                    {
                        "slug": s["slug"],
                        "title": s["title"],
                        "output_file": f"{sub_dir}/{s['slug']}.md",
                        "fact_count": len(s["facts"]),
                        "fact_ids": [f["fact_id"] for f in s["facts"]],
                    }
                    for s in b_secs
                ],
                "fact_count": len(fids),
                "fact_ids": fids,
                "spheres": spheres,
                "fetch_subject_brief_cmd": f"python3 project/scripts/query_chat.py -C {chat_id}{subj_flag} --subject-brief",
                "fetch_facts_cmd": f"python3 project/scripts/query_chat.py -C {chat_id} --export-facts --fact-ids {fids_csv}" if fids else "",
                "fetch_conclusions_cmd": (
                    f"python3 project/scripts/checklist.py -C {chat_id}{subj_flag} --conclusions --sphere {','.join(spheres)}"
                    if spheres
                    else ""
                ),
            }
        )
    return out_bundles


def build_chapter_plan(
    db_path: str,
    chat_id: str,
    chapter_raw: str,
    single_pass_limit: int = 40,
    grouped_limit: int = 100,
    subsection_threshold: int = 35,
    max_cluster_size: int = 25,
    subject: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute lightweight chapter drafting plan without dumping quote bodies."""
    chapter_key = normalize_chapter_key(chapter_raw)
    subj_flag = f" --subject {subject}" if subject and str(subject).strip() else ""
    if chapter_key == "02_cast":
        return {
            "chat_id": chat_id,
            "subject": subject,
            "chapter": chapter_key,
            "mode": "CAST_TABLE_SINGLE_AGENT",
            "recommended_subagents": 0,
            "total_facts": 0,
            "parent_must_not_fetch_facts": False,
            "instruction": "Use cast_table.py (--upsert-batch -> --verify -> --render); 0 subagents.",
            "bundles": [],
        }

    conn = sqlite3.connect(db_path)
    try:
        all_facts = fetch_facts_and_vectors(conn, chat_id, subject=subject)
        if chapter_key in CHAPTER_BLUEPRINTS:
            chapter_facts = all_facts
            sections = _partition_facts_by_blueprint(chapter_facts, CHAPTER_BLUEPRINTS[chapter_key])
        else:
            scoped_cid = build_scoped_chat_key(chat_id, subject)
            chapter_facts, sections = _partition_custom_chapter(conn, scoped_cid, chapter_key, all_facts, max_cluster_size)
    finally:
        conn.close()

    total_facts = len(chapter_facts)
    max_raw_sub = max((len(s["facts"]) for s in sections), default=0)

    if total_facts <= single_pass_limit and max_raw_sub <= subsection_threshold + 5:
        fids = sorted(f["fact_id"] for f in chapter_facts)
        fids_csv = ",".join(str(x) for x in fids)
        return {
            "chat_id": chat_id,
            "subject": subject,
            "chapter": chapter_key,
            "mode": "SINGLE_PASS",
            "recommended_subagents": 0,
            "total_facts": total_facts,
            "max_subsection_facts": max_raw_sub,
            "parent_must_not_fetch_facts": False,
            "fact_ids": fids,
            "fetch_subject_brief_cmd": f"python3 project/scripts/query_chat.py -C {chat_id}{subj_flag} --subject-brief",
            "fetch_facts_cmd": f"python3 project/scripts/query_chat.py -C {chat_id} --export-facts --fact-ids {fids_csv}" if fids else "",
            "subsection_counts": [{"slug": s["slug"], "fact_count": len(s["facts"])} for s in sections],
            "bundles": [],
        }

    expanded = _split_heavy_subsections(sections, subsection_threshold, max_cluster_size)
    mode = "FULL_FANOUT" if total_facts > grouped_limit else "GROUPED_SUBSECTIONS"
    bundles = _pack_into_bundles(expanded, chapter_key, chat_id, mode, subject=subject)
    report_dir = build_report_dir(chat_id, subject)
    stitch_cmd = (
        f"python3 project/scripts/stitch_chapter.py -C {chat_id} "
        f"-d {report_dir}/{chapter_key}_subsections "
        f"-o {report_dir}/{chapter_key}.md "
        f"--audit-epistemic --strict-epistemic"
    )
    return {
        "chat_id": chat_id,
        "subject": subject,
        "chapter": chapter_key,
        "mode": mode,
        "recommended_subagents": len(bundles),
        "total_facts": total_facts,
        "max_subsection_facts_before_split": max_raw_sub,
        "heavy_subsections_split": len(expanded) > len(sections),
        "parent_must_not_fetch_facts": True,
        "stitch_cmd": stitch_cmd,
        "bundles": bundles,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Lightweight Stage 6 chapter drafting & subagent planner")
    parser.add_argument("-C", "--chat-id", required=True, help="Target chat ID")
    parser.add_argument("--subject", default=None, help="Target subject alias for subject-scoped plan")
    parser.add_argument("--chapter", required=True, help="Chapter key or filename (e.g. 04_attachment_ocean)")
    parser.add_argument("--db-path", default=None, help="Path to SQLite chat.db")
    parser.add_argument("--single-pass-limit", type=int, default=40, help="Max facts for 0-subagent SINGLE_PASS (default: 40)")
    parser.add_argument("--grouped-limit", type=int, default=100, help="Max facts for GROUPED_SUBSECTIONS before FULL_FANOUT (default: 100)")
    parser.add_argument("--subsection-threshold", type=int, default=35, help="Auto-split single subsection above this fact count (default: 35)")
    parser.add_argument("--max-cluster-size", type=int, default=25, help="Target max facts per split sub-part (default: 25)")
    parser.add_argument("--json", action="store_true", help="Output compact JSON plan")
    args = parser.parse_args()

    db_path = resolve_db_path(args.db_path)
    if not os.path.exists(db_path):
        print(json.dumps({"error": f"Database not found: {db_path}"}) if args.json else f"[!] DB not found: {db_path}")
        sys.exit(1)

    plan = build_chapter_plan(
        db_path=db_path,
        chat_id=args.chat_id,
        chapter_raw=args.chapter,
        single_pass_limit=args.single_pass_limit,
        grouped_limit=args.grouped_limit,
        subsection_threshold=args.subsection_threshold,
        max_cluster_size=args.max_cluster_size,
        subject=args.subject,
    )
    if args.json:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return

    print(f"\n📐 CHAPTER DRAFTING PLAN: {plan['chapter']} (Chat: {plan['chat_id']})")
    print(f"   Mode: {plan['mode']} | Total Facts (F): {plan['total_facts']} | Recommended Subagents: {plan['recommended_subagents']}")
    if plan.get("parent_must_not_fetch_facts"):
        print("   🚫 PARENT ISOLATION: Do NOT fetch facts/conclusions in chapter-drafter! Dispatch bundles below.")
        for b in plan["bundles"]:
            files = ", ".join(s["output_file"] for s in b["subsections"])
            print(f"   • Bundle {b['bundle_id']} ({b['fact_count']} facts, spheres={b['spheres']}): {files}")
            print(f"     Fetch: {b['fetch_facts_cmd']}")
        print(f"   Stitch: {plan['stitch_cmd']}\n")
    elif plan.get("fetch_facts_cmd"):
        print(f"   ✅ SINGLE PASS: Draft directly using -> {plan['fetch_facts_cmd']}\n")


if __name__ == "__main__":
    main()
