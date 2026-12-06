#!/usr/bin/env python3
"""Lightweight Chapter Drafting & Lossless Progressive Disclosure Planner.

Replaces lossy `TREE_REDUCE` (`fact-reducer` subagents) with deterministic
Pre-Reduce + 2-tier lossless Progressive Disclosure:
  - `INDEX_SINGLE_PASS` (G <= 350 deduplicated groups): writes a compact 1-line
    chapter-ranked group index (`_pattern_cards/<chapter>_index.txt`) so a
    single `chapter-drafter` sees 100% of chapter knowledge and zooms into
    verbatim quotes on demand via `--export-facts --fact-ids ...`.
  - `TARGETED_INDEX_WITH_TOC` (G > 350 deduplicated groups): selects a
    per-subsection balanced Top-K index (`_pattern_cards/<chapter>_index.txt`)
    plus a deterministic Global Cluster TOC (`_pattern_cards/<chapter>_toc.txt`)
    of all remaining facts, paired with live `--search-facts` drill-down.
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

from chapter_blueprints import CHAPTER_BLUEPRINTS, SPHERE_CHAPTER_MAP
from cluster_facts import fetch_facts_and_vectors, resolve_db_path
from common.scope import build_report_dir, build_scoped_chat_key, discover_chats_for_subject, is_all_chats_token
from query_engine.fact_router_decider import parse_sphere_tags, sphere_matches
from fact_reduce import (
    build_global_cluster_toc,
    format_compact_group_index,
    format_global_cluster_toc,
    pre_reduce_facts,
    rank_groups_for_chapter,
)


def normalize_chapter_key(raw: str) -> str:
    """Normalize chapter filename or key (e.g. '04_attachment_ocean.md' -> '04_attachment_ocean')."""
    base = os.path.basename(raw.strip()).lower()
    if base.endswith(".md"):
        base = base[:-3]
    return base


def _filter_facts_for_chapter(
    conn: sqlite3.Connection,
    chat_id: str,
    chapter_key: str,
    all_facts: List[Dict[str, Any]],
    subject: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Select chapter-relevant facts and canonical subsection outline."""
    if chapter_key in SPHERE_CHAPTER_MAP:
        sph_letter, sph_title = SPHERE_CHAPTER_MAP[chapter_key]
        sph_facts = [f for f in all_facts if sphere_matches(f.get("sphere_id"), sph_letter)]
        outline = [{"slug": f"01_sphere_{sph_letter.lower()}", "title": f"Sfera {sph_letter}: {sph_title}", "spheres": [sph_letter]}]
        return sph_facts, outline

    if chapter_key in CHAPTER_BLUEPRINTS:
        bp = CHAPTER_BLUEPRINTS[chapter_key]
        # For timeline & reliability/playbook/ocean, keep all subject facts so cross-sphere patterns aren't lost,
        # while tagging subsection relevance in outline.
        outline = [{"slug": slug, "title": title, "spheres": spheres} for slug, title, spheres, _ in bp]
        return all_facts, outline

    # Custom chapter (03_custom_*)
    filtered = all_facts
    if is_all_chats_token(chat_id) and subject:
        cids = discover_chats_for_subject(conn, subject)
        scoped_cid = build_scoped_chat_key(cids[0], subject) if cids else build_scoped_chat_key(chat_id, subject)
    else:
        scoped_cid = build_scoped_chat_key(chat_id, subject)

    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='custom_report_sections';")
    custom_title = chapter_key.replace("_", " ").title()
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT section_title, rationale, associated_threads FROM custom_report_sections "
            "WHERE chat_id = ? AND lower(replace(target_filename, '.md', '')) = ?;",
            (scoped_cid, chapter_key),
        )
        row = cur.fetchone()
        if row:
            custom_title = row[0] or custom_title
            tids = {t.strip() for t in re.split(r"[,\s]+", row[2] or "") if t.strip()}
            kws = [w for w in re.findall(r"[a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{4,}", f"{row[0] or ''} {row[1] or ''}".lower())]
            matched = [
                f for f in all_facts
                if (f.get("thread_id") in tids)
                or any(k in f"{f.get('category', '')} {f.get('fact_summary', '')}".lower() for k in kws)
            ]
            if matched:
                filtered = matched

    outline = [{"slug": chapter_key, "title": custom_title, "spheres": sorted({s for f in filtered for s in parse_sphere_tags(f.get("sphere_id"))})}]
    return filtered, outline


def build_chapter_plan(
    db_path: str,
    chat_id: str,
    chapter_raw: str,
    index_limit: int = 350,
    target_top_k: int = 250,
    toc_max_clusters: int = 35,
    similarity_threshold: float = 0.78,
    subject: Optional[str] = None,
    write_index: bool = True,
) -> Dict[str, Any]:
    """Compute lossless Pre-Reduce / Progressive Disclosure chapter drafting plan."""
    chapter_key = normalize_chapter_key(chapter_raw)
    subj_flag = f" --subject {subject}" if subject and str(subject).strip() else ""
    if chapter_key in {"02_cast", "02_b_cast"}:
        return {
            "chat_id": chat_id,
            "subject": subject,
            "chapter": chapter_key,
            "mode": "CAST_TABLE_SINGLE_AGENT",
            "recommended_subagents": 0,
            "reduce_rounds": 0,
            "total_facts": 0,
            "total_groups": 0,
            "parent_must_not_fetch_facts": False,
            "instruction": "Use cast_table.py (--upsert-batch -> --verify -> --render); 0 subagents.",
            "reduce_batches": [],
        }

    conn = sqlite3.connect(db_path)
    try:
        if chapter_key in SPHERE_CHAPTER_MAP:
            sph_letter, _ = SPHERE_CHAPTER_MAP[chapter_key]
            all_facts = fetch_facts_and_vectors(conn, chat_id, sphere_id=sph_letter, subject=subject)
        else:
            all_facts = fetch_facts_and_vectors(conn, chat_id, subject=subject)
        chapter_facts, outline = _filter_facts_for_chapter(conn, chat_id, chapter_key, all_facts, subject=subject)
    finally:
        conn.close()

    groups, fallback_notice = pre_reduce_facts(chapter_facts, similarity_threshold=similarity_threshold)
    total_facts = len(chapter_facts)
    total_groups = len(groups)
    fids = sorted(int(f["fact_id"]) for f in chapter_facts)
    fids_csv = ",".join(str(x) for x in fids)
    blueprint = CHAPTER_BLUEPRINTS.get(chapter_key, [])

    report_dir = build_report_dir(chat_id, subject)
    cards_dir = f"{report_dir}/_pattern_cards"
    fetch_subject_brief_cmd = f"python3 .agents/scripts/query_chat.py -C {chat_id}{subj_flag} --subject-brief"
    fetch_conclusions_cmd = f"python3 .agents/scripts/checklist.py -C {chat_id}{subj_flag} --conclusions"
    fetch_facts_cmd_template = f"python3 .agents/scripts/query_chat.py -C {chat_id}{subj_flag} --export-facts --fact-ids <fact_ids>"
    search_facts_cmd_template = f'python3 .agents/scripts/query_chat.py -C {chat_id}{subj_flag} --search-facts "<query>" --limit 25'

    if total_groups <= index_limit:
        ranked_groups, _ = rank_groups_for_chapter(groups, blueprint, chapter_key, top_k=None)
        index_text = format_compact_group_index(ranked_groups)
        index_file = f"{cards_dir}/{chapter_key}_index.txt"
        if write_index:
            os.makedirs(cards_dir, exist_ok=True)
            with open(index_file, "w", encoding="utf-8") as fh:
                fh.write(index_text + ("\n" if index_text else ""))
        return {
            "chat_id": chat_id,
            "subject": subject,
            "chapter": chapter_key,
            "mode": "INDEX_SINGLE_PASS",
            "recommended_subagents": 0,
            "reduce_rounds": 0,
            "total_facts": total_facts,
            "total_groups": total_groups,
            "parent_must_not_fetch_facts": False,
            "index_file": index_file,
            "compact_index": index_text,
            "fact_ids": fids,
            "subsection_outline": outline,
            "fetch_subject_brief_cmd": fetch_subject_brief_cmd,
            "fetch_conclusions_cmd": fetch_conclusions_cmd,
            "fetch_facts_cmd_template": fetch_facts_cmd_template,
            "search_facts_cmd_template": search_facts_cmd_template,
            "fetch_facts_cmd": f"python3 .agents/scripts/query_chat.py -C {chat_id}{subj_flag} --export-facts --fact-ids {fids_csv}" if fids else "",
            "reduce_batches": [],
            "fallback_notice": fallback_notice,
        }

    selected, remaining = rank_groups_for_chapter(groups, blueprint, chapter_key, top_k=target_top_k)
    toc_clusters = build_global_cluster_toc(remaining, max_clusters=toc_max_clusters)
    index_text = format_compact_group_index(selected)
    toc_body = format_global_cluster_toc(toc_clusters)
    toc_header = (
        f"# Global Cluster TOC — Remaining {len(remaining)} group(s) outside Top-{len(selected)} for `{chapter_key}`\n"
        f"# Drill down on demand: `{search_facts_cmd_template}` OR `{fetch_facts_cmd_template}`\n"
    )
    toc_text = toc_header + toc_body if toc_body else toc_header.rstrip("\n")

    index_file = f"{cards_dir}/{chapter_key}_index.txt"
    toc_file = f"{cards_dir}/{chapter_key}_toc.txt"
    if write_index:
        os.makedirs(cards_dir, exist_ok=True)
        with open(index_file, "w", encoding="utf-8") as fh:
            fh.write(index_text + ("\n" if index_text else ""))
        with open(toc_file, "w", encoding="utf-8") as fh:
            fh.write(toc_text + ("\n" if toc_text else ""))

    selected_fids = sorted({fid for g in selected for fid in g["all_fact_ids"]})
    toc_fids = sorted({fid for g in remaining for fid in g["all_fact_ids"]})

    return {
        "chat_id": chat_id,
        "subject": subject,
        "chapter": chapter_key,
        "mode": "TARGETED_INDEX_WITH_TOC",
        "recommended_subagents": 0,
        "reduce_rounds": 0,
        "total_facts": total_facts,
        "total_groups": total_groups,
        "selected_groups_count": len(selected),
        "toc_groups_count": len(remaining),
        "toc_clusters_count": len(toc_clusters),
        "parent_must_not_fetch_facts": False,
        "index_file": index_file,
        "toc_file": toc_file,
        "compact_index": index_text,
        "toc_text": toc_text,
        "fact_ids": fids,
        "selected_fact_ids": selected_fids,
        "toc_fact_ids": toc_fids,
        "subsection_outline": outline,
        "fetch_subject_brief_cmd": fetch_subject_brief_cmd,
        "fetch_conclusions_cmd": fetch_conclusions_cmd,
        "fetch_facts_cmd_template": fetch_facts_cmd_template,
        "search_facts_cmd_template": search_facts_cmd_template,
        "reduce_batches": [],
        "fallback_notice": fallback_notice,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Scalable Stage 6 Pre-Reduce & Progressive Disclosure Planner")
    parser.add_argument("-C", "--chat-id", required=True, help="Target chat ID")
    parser.add_argument("--subject", default=None, help="Target subject alias for subject-scoped plan")
    parser.add_argument("--chapter", required=True, help="Chapter key or filename (e.g. 04_attachment_ocean)")
    parser.add_argument("--db-path", default=None, help="Path to SQLite chat.db")
    parser.add_argument("--index-limit", type=int, default=350, help="Max deduplicated groups for INDEX_SINGLE_PASS (default: 350)")
    parser.add_argument("--top-k", type=int, default=250, help="Chapter-targeted groups in TARGETED_INDEX_WITH_TOC (default: 250)")
    parser.add_argument("--toc-clusters", type=int, default=35, help="Max clusters in Global TOC for remaining groups (default: 35)")
    parser.add_argument("--similarity-threshold", type=float, default=0.78, help="Cosine similarity threshold for pre-reduce (default: 0.78)")
    parser.add_argument("--no-write-index", action="store_true", help="Do not write _pattern_cards index files to disk")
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
        index_limit=args.index_limit,
        target_top_k=args.top_k,
        toc_max_clusters=args.toc_clusters,
        similarity_threshold=args.similarity_threshold,
        subject=args.subject,
        write_index=not args.no_write_index,
    )
    if args.json:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return

    print(f"\n📐 CHAPTER DRAFTING PLAN: {plan['chapter']} (Chat: {plan['chat_id']})")
    print(f"   Mode: {plan['mode']} | Facts: {plan['total_facts']} -> Groups: {plan['total_groups']} | Subagents: {plan['recommended_subagents']}")
    if plan.get("fallback_notice"):
        print(f"   ⚠️ {plan['fallback_notice']}")
    if plan["mode"] == "INDEX_SINGLE_PASS":
        print(f"   ✅ Index File: {plan['index_file']}")
    elif plan["mode"] == "TARGETED_INDEX_WITH_TOC":
        print(f"   📚 Targeted Index ({plan['selected_groups_count']} groups): {plan['index_file']}")
        print(f"   🗺️ Global Cluster TOC ({plan['toc_clusters_count']} clusters / {plan['toc_groups_count']} groups): {plan['toc_file']}")


if __name__ == "__main__":
    main()
