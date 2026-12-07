"""Windowed context retrieval and auto-escalating snippet extraction for conversation threads."""

import re
import json
import sqlite3
from typing import List, Dict, Any, Optional, Set, Tuple

from .formatters import format_message_text
from .thread_resolver import resolve_canonical_thread_id
from .reply_context import fetch_missing_reply_parents, format_missing_reply_parents_block
from .chain_context import get_chain_context, format_part_badge, format_snippet_context_footer
from watchdog_engine.thread_annotations import get_thread_resolutions, format_thread_entity_header


def get_thread_snippets(
    db_path: str,
    thread_id: str,
    mentions: Optional[List[str]] = None,
    window: int = 4,
    chat_id: Optional[str] = None,
    auto_escalate_threshold: float = 0.50
) -> Optional[Dict[str, Any]]:
    """Fetch windowed context snippets (±window messages) around candidate entity mentions.
    
    Safeguard / Auto-escalation:
      If the union of windowed snippets covers >= auto_escalate_threshold (default: 50%)
      of the entire thread, or if the thread has <= 20 total messages, the function
      automatically loads the FULL continuous thread dialogue to prevent redundant,
      fragmented reads and stop agents from issuing secondary `-t --force` commands.
    """
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()

        resolved_tid = resolve_canonical_thread_id(cur, thread_id, chat_id)
        if not resolved_tid:
            return None
        thread_id = resolved_tid

        cur.execute("""
        SELECT t.thread_id, t.chat_id, coalesce(c.chat_name, t.chat_id), t.anchor_message_id,
               t.start_date, t.end_date, t.message_count, t.participants, t.initiator
        FROM threads t
        LEFT JOIN chats c ON t.chat_id = c.chat_id
        WHERE t.thread_id = ?;
        """, (thread_id,))
        t_row = cur.fetchone()
        if not t_row:
            return None

        tid, c_id, chat_name, anchor_id, sdate, edate, mcount, participants, initiator = t_row

        candidates: List[Dict[str, Any]] = []
        summary_short = None
        cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_triage';")
        if cur.fetchone()[0] > 0:
            cur.execute("SELECT summary_short, candidate_entities FROM thread_triage WHERE thread_id = ?;", (thread_id,))
            cand_row = cur.fetchone()
            if cand_row:
                summary_short = cand_row[0]
                if not mentions and cand_row[1]:
                    raw_cands = cand_row[1].strip()
                    try:
                        parsed = json.loads(raw_cands)
                        if isinstance(parsed, list):
                            for item in parsed:
                                if isinstance(item, dict) and "mention" in item:
                                    candidates.append(item)
                                elif isinstance(item, str):
                                    candidates.append({"mention": item, "role": "unspecified"})
                        elif isinstance(parsed, dict) and "people" in parsed:
                            candidates = parsed.get("people", [])
                    except Exception:
                        for token in raw_cands.split(","):
                            if token.strip():
                                candidates.append({"mention": token.strip(), "role": "unspecified"})

        if mentions:
            for m in mentions:
                for token in str(m).split(","):
                    cleaned = token.strip().strip("'\"").strip()
                    if cleaned:
                        candidates.append({"mention": cleaned, "role": "explicit_query"})

        cur.execute("""
        SELECT id, date, sender, text, timestamp, reply_to_id
        FROM messages
        WHERE thread_id = ?
        ORDER BY timestamp ASC, id ASC;
        """, (thread_id,))
        msg_rows = cur.fetchall()

        audit_data = None
        cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='inspected_threads';")
        if cur.fetchone()[0] > 0:
            cur.execute("""
            SELECT inspected_by, stage, findings_summary, thematic_tags, covered_spheres, inspected_at,
                   coverage, entities_detected, unresolved_pronouns
            FROM inspected_threads
            WHERE chat_id = ? AND thread_id = ?;
            """, (c_id, thread_id))
            arow = cur.fetchone()
            if arow:
                audit_data = {
                    "inspected_by": arow[0],
                    "stage": arow[1],
                    "findings_summary": arow[2] or "",
                    "thematic_tags": arow[3] or "",
                    "covered_spheres": arow[4] or "",
                    "inspected_at": arow[5],
                    "coverage": arow[6] or "full",
                    "entities_detected": arow[7] or "",
                    "unresolved_pronouns": arow[8] or "",
                }

        total_msgs = len(msg_rows)
        if total_msgs == 0:
            return {
                "thread_id": thread_id,
                "chat_id": c_id,
                "chat_name": chat_name,
                "message_count": 0,
                "candidates": candidates,
                "audit": audit_data,
                "snippets": [],
                "auto_escalated": False
            }

        if not candidates:
            return {
                "thread_id": thread_id,
                "chat_id": c_id,
                "chat_name": chat_name,
                "start_date": sdate,
                "end_date": edate,
                "message_count": total_msgs,
                "candidates": [],
                "audit": audit_data,
                "note": "No candidate entities found in thread_triage or explicit mentions.",
                "snippets": [],
                "auto_escalated": False
            }

        # Track match positions across all mentions
        all_matching_indices: Set[int] = set()
        mention_labels_by_index: Dict[int, List[str]] = {}
        candidate_match_map: Dict[str, List[int]] = {}

        for cand in candidates:
            mention = cand.get("mention", "").strip()
            if not mention:
                continue
            escaped_m = re.escape(mention)
            pattern = re.compile(r'(?:\b|_)' + escaped_m + r'(?:\b|_)', re.IGNORECASE)
            matching_indices = []
            for idx, m in enumerate(msg_rows):
                text = m[3] or ""
                if pattern.search(text) or mention.lower() in text.lower():
                    matching_indices.append(idx)
                    all_matching_indices.add(idx)
                    if idx not in mention_labels_by_index:
                        mention_labels_by_index[idx] = []
                    if mention not in mention_labels_by_index[idx]:
                        mention_labels_by_index[idx].append(mention)

            candidate_match_map[mention] = matching_indices

        # Calculate unified coverage
        intervals: List[Tuple[int, int]] = []
        for idx in sorted(list(all_matching_indices)):
            start_i = max(0, idx - window)
            end_i = min(total_msgs, idx + window + 1)
            intervals.append((start_i, end_i))

        merged_intervals: List[List[int]] = []
        for s, e in intervals:
            if not merged_intervals:
                merged_intervals.append([s, e])
            else:
                prev = merged_intervals[-1]
                if s <= prev[1]:
                    prev[1] = max(prev[1], e)
                else:
                    merged_intervals.append([s, e])

        unique_covered_msgs = sum(e - s for s, e in merged_intervals)
        coverage_ratio = (unique_covered_msgs / total_msgs) if total_msgs > 0 else 0.0

        # Auto-escalation safeguard evaluation
        is_short_thread = total_msgs <= 20
        is_high_coverage = coverage_ratio >= auto_escalate_threshold
        auto_escalate = (is_short_thread or is_high_coverage) and len(all_matching_indices) > 0

        if auto_escalate:
            escalate_reason = "short_thread" if is_short_thread else "high_density"
            continuous_messages = []
            for idx, m in enumerate(msg_rows):
                continuous_messages.append({
                    "id": m[0],
                    "date": m[1],
                    "sender": m[2],
                    "text": m[3],
                    "reply_to_id": m[5],
                    "is_direct_match": (idx in all_matching_indices),
                    "matched_mentions": mention_labels_by_index.get(idx, [])
                })

            referenced_parents = fetch_missing_reply_parents(conn, c_id, continuous_messages)
            chain_ctx = get_chain_context(conn, thread_id)
            return {
                "thread_id": thread_id,
                "chat_id": c_id,
                "chat_name": chat_name,
                "start_date": sdate,
                "end_date": edate,
                "message_count": total_msgs,
                "participants": participants,
                "initiator": initiator,
                "summary_short": summary_short,
                "chain_context": chain_ctx,
                "thread_resolutions": get_thread_resolutions(conn, c_id, thread_id),
                "candidates": candidates,
                "audit": audit_data,
                "auto_escalated": True,
                "auto_escalate_reason": escalate_reason,
                "coverage_ratio": round(coverage_ratio, 3),
                "matched_mention_count": len(all_matching_indices),
                "referenced_parents": referenced_parents,
                "messages": continuous_messages,
                "snippets": []
            }

        # Standard windowed snippet assembly (low density, large thread)
        snippets: List[Dict[str, Any]] = []

        for cand in candidates:
            mention = cand.get("mention", "").strip()
            matched_indices = candidate_match_map.get(mention, [])
            if not matched_indices:
                snippets.append({
                    "candidate": cand,
                    "matched_msg_ids": [],
                    "messages": [],
                    "referenced_parents": [],
                    "status": "not_found_in_thread_messages"
                })
                continue

            cand_intervals = []
            for idx in matched_indices:
                s_i = max(0, idx - window)
                e_i = min(total_msgs, idx + window + 1)
                cand_intervals.append((s_i, e_i))

            cand_merged: List[List[int]] = []
            for s, e in sorted(cand_intervals, key=lambda x: x[0]):
                if not cand_merged:
                    cand_merged.append([s, e])
                else:
                    p = cand_merged[-1]
                    if s <= p[1]:
                        p[1] = max(p[1], e)
                    else:
                        cand_merged.append([s, e])

            cand_messages = []
            for s, e in cand_merged:
                for i in range(s, e):
                    m = msg_rows[i]
                    cand_messages.append({
                        "id": m[0],
                        "date": m[1],
                        "sender": m[2],
                        "text": m[3],
                        "reply_to_id": m[5],
                        "is_direct_match": (i in matched_indices),
                        "matched_mentions": mention_labels_by_index.get(i, [])
                    })

            snip_parents = fetch_missing_reply_parents(conn, c_id, cand_messages)
            snippets.append({
                "candidate": cand,
                "matched_msg_ids": [msg_rows[i][0] for i in matched_indices],
                "messages": cand_messages,
                "referenced_parents": snip_parents,
                "status": "matched"
            })

        chain_ctx = get_chain_context(conn, thread_id)
        return {
            "thread_id": thread_id,
            "chat_id": c_id,
            "chat_name": chat_name,
            "start_date": sdate,
            "end_date": edate,
            "message_count": total_msgs,
            "participants": participants,
            "initiator": initiator,
            "summary_short": summary_short,
            "chain_context": chain_ctx,
            "thread_resolutions": get_thread_resolutions(conn, c_id, thread_id),
            "candidates": candidates,
            "audit": audit_data,
            "auto_escalated": False,
            "coverage_ratio": round(coverage_ratio, 3),
            "matched_mention_count": len(all_matching_indices),
            "snippets": snippets
        }
    finally:
        conn.close()


def print_thread_snippets(data: Dict[str, Any], seen_chains: Optional[Dict[str, str]] = None) -> None:
    """Print ASCII snippets or auto-escalated full thread with clear agent safeguards."""
    print("\n" + "=" * 80)
    c_label = f" [Chat: {data.get('chat_name', data.get('chat_id'))}]" if data.get("chat_name") else ""
    badge = format_part_badge(data.get("chain_context"))
    part_tag = f" [{badge}]" if badge else ""
    s_date = (data.get('start_date') or '')[:16].replace('T', ' ')
    e_date = (data.get('end_date') or '')[:16].replace('T', ' ')
    m_count = data.get('message_count', 0)

    # 1. AUTO-ESCALATED FULL THREAD DISPLAY
    if data.get("auto_escalated"):
        reason = data.get("auto_escalate_reason", "high_density")
        cov_pct = int(round(data.get("coverage_ratio", 0.0) * 100))
        reason_desc = (
            f"Short thread (<= 20 messages)"
            if reason == "short_thread"
            else f"High mention density ({cov_pct}% of thread covered >= 50% threshold)"
        )
        print(f"🎯 FULL THREAD DIALOGUE: Thread {data['thread_id']}{c_label}{part_tag}")
        print(f"   Timeframe:    {s_date} to {e_date} | Total Messages: {m_count}")
        if data.get("participants"):
            init_str = f" (Initiator: {data['initiator']})" if data.get("initiator") else ""
            print(f"   Participants: {data['participants']}{init_str}")
        print("-" * 80)
        print(f"   ⚡ SAFEGUARD AUTO-ESCALATION: {reason_desc}")
        print(f"   🔒 NOTICE TO AGENT: Full continuous thread dialogue is displayed below.")
        print(f"      DO NOT re-query this thread with '-t' / '--force' (Context is 100% complete).")
        ent_hdr = format_thread_entity_header(data.get("thread_resolutions"), indent="   ")
        if ent_hdr:
            print(ent_hdr)
        print("=" * 80)
        if data.get("referenced_parents"):
            print(format_missing_reply_parents_block(data["referenced_parents"]))

        for m in data.get("messages", []):
            if m.get("is_direct_match"):
                mentions_str = ", ".join(m.get("matched_mentions", []))
                hit_tag = f"[*HIT: {mentions_str}*] " if mentions_str else "[*HIT*] "
                marker = f"👉 {hit_tag}"
            else:
                marker = "          "
            reply_prefix = f"[Reply to #{m['reply_to_id']}] " if m.get("reply_to_id") else ""
            fmt_text = format_message_text(m['text'], m['id'])
            print(f"{marker}[#{m['id']} | {m['date'][:16].replace('T', ' ')}] {m['sender']}: {reply_prefix}{fmt_text}")

        footer = format_snippet_context_footer(
            data.get("chain_context"),
            data.get("summary_short"),
            is_full_thread=True,
            seen_chains=seen_chains,
            current_tid=data["thread_id"],
        )
        if footer:
            print(f"\n{footer}")
        print("=" * 80 + "\n")
        return

    # 2. STANDARD WINDOWED SNIPPETS (Sparse mentions in long thread)
    print(f"🎯 FOCUSED CANDIDATE SNIPPETS: Thread {data['thread_id']}{c_label}{part_tag}")
    init_str = f" (Initiator: {data['initiator']})" if data.get("initiator") else ""
    print(f"   Timeframe:    {s_date} to {e_date} | Messages: {m_count}")
    if data.get("participants"):
        print(f"   Participants: {data['participants']}{init_str}")
    cands_summary = [f"{c.get('mention')} ({c.get('role', 'unknown')})" for c in data.get("candidates", [])]
    if cands_summary:
        print(f"   👥 Candidates: [{', '.join(cands_summary)}]")
    if data.get("audit"):
        aud = data["audit"]
        cov = (aud.get("coverage") or "full").upper()
        print("-" * 80)
        print(f"   ℹ️  THREAD AUDIT CACHE: Inspected by '{aud['inspected_by']}' (Coverage: {cov})")
        if aud.get("entities_detected"):
            print(f"      👥 Identified Entities: {aud['entities_detected']}")
        if aud.get("unresolved_pronouns"):
            print(f"      ❓ Unresolved / 'he/she' Clues: {aud['unresolved_pronouns']}")
        if aud.get("findings_summary"):
            print(f"      📋 Findings: {aud['findings_summary']}")
    ent_hdr = format_thread_entity_header(data.get("thread_resolutions"), indent="   ")
    if ent_hdr:
        print(ent_hdr)
    print("=" * 80)

    snippets = data.get("snippets", [])
    if not snippets:
        searched = [c.get("mention") for c in data.get("candidates", []) if c.get("mention")]
        if searched:
            print(f"   (No snippets found matching mentions: {searched})")
        else:
            print("   (No snippets found)")
        print("=" * 80 + "\n")
        return

    for snip in snippets:
        cand = snip.get("candidate", {})
        status = snip.get("status", "")
        print(f"\n🔍 Candidate Mention: \"{cand.get('mention')}\" (Role Hint: {cand.get('role', 'none')})")
        if status == "not_found_in_thread_messages":
            print(f"   [!] Mention \"{cand.get('mention')}\" was not directly found in raw message text (likely in summary or parent).")
            continue

        matched_ids = snip.get("matched_msg_ids", [])
        print(f"   Anchor Messages with Matches: {matched_ids}")
        if snip.get("referenced_parents"):
            print(format_missing_reply_parents_block(snip["referenced_parents"]))
        print("   --- Windowed Conversational Context (±window turns) ---")
        for m in snip.get("messages", []):
            marker = "👉 [*HIT*] " if m.get("is_direct_match") else "          "
            reply_prefix = f"[Reply to #{m['reply_to_id']}] " if m.get("reply_to_id") else ""
            fmt_text = format_message_text(m['text'], m['id'])
            print(f"{marker}[#{m['id']} | {m['date'][:16].replace('T', ' ')}] {m['sender']}: {reply_prefix}{fmt_text}")
    footer = format_snippet_context_footer(
        data.get("chain_context"),
        data.get("summary_short"),
        is_full_thread=False,
        seen_chains=seen_chains,
        current_tid=data["thread_id"],
    )
    if footer:
        print(f"\n{footer}")
    print("=" * 80 + "\n")
