#!/usr/bin/env python3
"""Lightweight Chapter Drafting & Scalable Knowledge Planner.

Replaces prose sharding (`_a/_b/_c`) with deterministic Pre-Reduce + 2-tier
knowledge scaling:
  - `INDEX_SINGLE_PASS` (G <= 80 deduplicated groups): writes a compact 1-line
    group index (`_pattern_cards/<chapter>_index.txt`) so a single
    `chapter-drafter` sees 100% of chapter knowledge (~1-3k tokens) and zooms
    into verbatim quotes on demand via `--export-facts --fact-ids ...`.
  - `TREE_REDUCE` (G > 80 deduplicated groups): partitions groups into balanced
    batches (~35-45 groups) for 1-2 rounds of `fact-reducer` Pattern Cards
    before a single `chapter-drafter` writes the unified chapter.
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
from fact_reduce import build_reduce_batches, format_compact_group_index, pre_reduce_facts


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
        sph_facts = [f for f in all_facts if (f.get("sphere_id") or "").upper() == sph_letter]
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

    outline = [{"slug": chapter_key, "title": custom_title, "spheres": sorted({(f.get("sphere_id") or "").upper() for f in filtered if f.get("sphere_id")})}]
    return filtered, outline


def build_chapter_plan(
    db_path: str,
    chat_id: str,
    chapter_raw: str,
    index_limit: int = 80,
    batch_size: int = 40,
    similarity_threshold: float = 0.82,
    subject: Optional[str] = None,
    write_index: bool = True,
) -> Dict[str, Any]:
    """Compute scalable Pre-Reduce / Tree-Reduce chapter drafting plan."""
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

    report_dir = build_report_dir(chat_id, subject)
    cards_dir = f"{report_dir}/_pattern_cards"
    fetch_subject_brief_cmd = f"python3 .agents/scripts/query_chat.py -C {chat_id}{subj_flag} --subject-brief"
    fetch_facts_cmd_template = f"python3 .agents/scripts/query_chat.py -C {chat_id}{subj_flag} --export-facts --fact-ids <fact_ids>"

    if total_groups <= index_limit:
        index_text = format_compact_group_index(groups)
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
            "fetch_facts_cmd_template": fetch_facts_cmd_template,
            "fetch_facts_cmd": f"python3 .agents/scripts/query_chat.py -C {chat_id}{subj_flag} --export-facts --fact-ids {fids_csv}" if fids else "",
            "reduce_batches": [],
            "fallback_notice": fallback_notice,
        }

    raw_batches = build_reduce_batches(groups, batch_size=batch_size)
    reduce_rounds = 1 if len(raw_batches) <= 5 else 2
    reduce_batches: List[Dict[str, Any]] = []
    for b_idx, b_groups in enumerate(raw_batches, 1):
        b_fids = sorted({fid for g in b_groups for fid in g["all_fact_ids"]})
        batch_index = format_compact_group_index(b_groups)
        batch_index_file = f"{cards_dir}/{chapter_key}_r1_b{b_idx}_index.txt"
        if write_index:
            os.makedirs(cards_dir, exist_ok=True)
            with open(batch_index_file, "w", encoding="utf-8") as fh:
                fh.write(batch_index + "\n")
        reduce_batches.append(
            {
                "batch_id": b_idx,
                "group_count": len(b_groups),
                "fact_count": len(b_fids),
                "fact_ids": b_fids,
                "index_file": batch_index_file,
                "index_text": batch_index,
                "output_file": f"{cards_dir}/{chapter_key}_r1_b{b_idx}.json",
            }
        )

    return {
        "chat_id": chat_id,
        "subject": subject,
        "chapter": chapter_key,
        "mode": "TREE_REDUCE",
        "recommended_subagents": len(reduce_batches),
        "reduce_rounds": reduce_rounds,
        "total_facts": total_facts,
        "total_groups": total_groups,
        "parent_must_not_fetch_facts": False,
        "pattern_cards_dir": cards_dir,
        "final_cards_file": f"{cards_dir}/{chapter_key}_final.json",
        "subsection_outline": outline,
        "fetch_subject_brief_cmd": fetch_subject_brief_cmd,
        "fetch_facts_cmd_template": fetch_facts_cmd_template,
        "reduce_batches": reduce_batches,
        "fallback_notice": fallback_notice,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Scalable Stage 6 Pre-Reduce & Chapter Drafting Planner")
    parser.add_argument("-C", "--chat-id", required=True, help="Target chat ID")
    parser.add_argument("--subject", default=None, help="Target subject alias for subject-scoped plan")
    parser.add_argument("--chapter", required=True, help="Chapter key or filename (e.g. 04_attachment_ocean)")
    parser.add_argument("--db-path", default=None, help="Path to SQLite chat.db")
    parser.add_argument("--index-limit", type=int, default=80, help="Max deduplicated groups for INDEX_SINGLE_PASS (default: 80)")
    parser.add_argument("--batch-size", type=int, default=40, help="Groups per fact-reducer batch in TREE_REDUCE (default: 40)")
    parser.add_argument("--similarity-threshold", type=float, default=0.82, help="Cosine similarity threshold for pre-reduce (default: 0.82)")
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
        batch_size=args.batch_size,
        similarity_threshold=args.similarity_threshold,
        subject=args.subject,
        write_index=not args.no_write_index,
    )
    if args.json:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return

    print(f"\n📐 CHAPTER DRAFTING PLAN: {plan['chapter']} (Chat: {plan['chat_id']})")
    print(f"   Mode: {plan['mode']} | Facts: {plan['total_facts']} -> Groups: {plan['total_groups']} | Reduce Rounds: {plan['reduce_rounds']}")
    if plan.get("fallback_notice"):
        print(f"   ⚠️ {plan['fallback_notice']}")
    if plan["mode"] == "INDEX_SINGLE_PASS":
        print(f"   ✅ Index File: {plan['index_file']}")
    elif plan["mode"] == "TREE_REDUCE":
        print(f"   🌳 Reduce Batches: {len(plan['reduce_batches'])} -> Final Cards: {plan['final_cards_file']}")


if __name__ == "__main__":
    main()
