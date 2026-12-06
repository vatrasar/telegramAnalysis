"""System-1 Interlocutor Grounding & Dyadic Episode Mapper.

Re-exports biographical grounding helpers from `.participant_grounding` and implements
algorithmic extraction & System-1 classification of pivotal dyadic interaction episodes.
"""

import sqlite3
import time
from typing import Dict, Any, List, Optional, Set

from common.config import load_config, get_api_key
from .participant_grounding import (
    BIOGRAPHICAL_KEYWORDS,
    _call_decisions_api,
    _resolve_decider_model,
    get_chat_participants,
    get_primary_interlocutor,
    extract_autobiographical_candidates,
    evaluate_grounding_candidate_system1,
    reconcile_chronology_system1,
    build_speaker_grounding_card,
    build_interlocutor_grounding_card,
    build_participant_grounding_cards,
    print_interlocutor_grounding_report,
    print_participant_grounding_report,
)


def extract_dyad_episodes(
    conn: sqlite3.Connection,
    chat_id: str,
    interlocutor: str,
    subject_sender: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Algorithmic selection of 10-12 key dyad interaction episodes across chat lifetime."""
    cur = conn.cursor()
    if subject_sender and str(subject_sender).strip():
        sender_filter = "trim(m.sender) = ?"
        sender_param = str(subject_sender).strip()
    else:
        cur.execute("SELECT chat_name FROM chats WHERE chat_id = ? LIMIT 1;", (chat_id,))
        row = cur.fetchone()
        subject_name = (row[0] or "").strip() if row else ""
        sender_filter = "m.sender LIKE ?"
        sender_param = f"%{subject_name}%"

    episodes: List[Dict[str, Any]] = []
    seen_threads: Set[str] = set()

    # 1. Genesis (first 2 threads in chronological history)
    cur.execute("SELECT thread_id, start_date, message_count FROM threads WHERE chat_id = ? ORDER BY start_date ASC LIMIT 2;", (chat_id,))
    for tid, st, cnt in cur.fetchall():
        if tid not in seen_threads:
            seen_threads.add(tid)
            episodes.append({"thread_id": tid, "category": "genesis", "reason": "Relationship start / initial contact", "start_date": st})

    # 2. Emotional Peaks & Intensive engagement (threads with high subject word count)
    cur.execute(f"""
    SELECT t.thread_id, t.start_date, count(m.id) as msg_cnt, avg(m.char_count) as avg_len
    FROM threads t
    JOIN messages m ON t.thread_id = m.thread_id AND m.chat_id = t.chat_id
    WHERE t.chat_id = ? AND {sender_filter} AND length(m.text) >= 15
    GROUP BY t.thread_id
    HAVING msg_cnt >= 8 AND avg_len >= 120
    ORDER BY avg_len DESC
    LIMIT 4;
    """, (chat_id, sender_param))
    for tid, st, cnt, avg_len in cur.fetchall():
        if tid not in seen_threads:
            seen_threads.add(tid)
            episodes.append({"thread_id": tid, "category": "deep_vulnerability", "reason": f"High emotional disclosure (avg words: {int(avg_len/5)})", "start_date": st})

    # 3. Long conversations (multi-turn back-and-forth)
    cur.execute("""
    SELECT thread_id, start_date, message_count FROM threads
    WHERE chat_id = ?
    ORDER BY message_count DESC
    LIMIT 4;
    """, (chat_id,))
    for tid, st, cnt in cur.fetchall():
        if tid not in seen_threads and len(episodes) < 10:
            seen_threads.add(tid)
            episodes.append({"thread_id": tid, "category": "extended_dialogue", "reason": f"Extended discussion ({cnt} messages)", "start_date": st})

    # 4. Threads surrounding long silences (>24h gaps)
    cur.execute("""
    SELECT after_thread_id, silence_duration_hours FROM silence_gaps
    WHERE chat_id = ? AND silence_duration_hours >= 48
    ORDER BY silence_duration_hours DESC LIMIT 2;
    """, (chat_id,))
    for tid, gh in cur.fetchall():
        if tid and tid not in seen_threads and len(episodes) < 12:
            seen_threads.add(tid)
            episodes.append({"thread_id": tid, "category": "silence_reconnection", "reason": f"Reconnection after {int(gh)}h silence", "start_date": ""})

    return sorted(episodes, key=lambda x: str(x.get("start_date", "")))


def classify_dyad_episode_system1(
    conn: sqlite3.Connection,
    chat_id: str,
    thread_id: str,
    api_key: str,
    model: str
) -> Optional[Dict[str, Any]]:
    """Evaluate dyadic exchange using System-1 Decisions API to classify dynamic and extract quote."""
    cur = conn.cursor()
    cur.execute("""
    SELECT id, date, sender, text FROM messages
    WHERE chat_id = ? AND thread_id = ?
    ORDER BY date ASC LIMIT 40;
    """, (chat_id, thread_id))
    rows = cur.fetchall()
    if not rows or len(rows) < 4:
        return None

    transcript_lines = [f"[#{r[0]} | {r[1]} | {r[2]}]: {r[3][:300]}" for r in rows]
    state_text = "\n".join(transcript_lines)[:24000]

    payload = {
        "model": model,
        "state": f"CONVERSATION TRANSCRIPT (Thread {thread_id}):\n{state_text}",
        "questions": {
            "interaction_type": {
                "type": "choice",
                "instructions": "Classify the predominant relational and psychological dynamic in this exchange:",
                "criteria": {
                    "mentor_reality_filter": "Interlocutor provides rational advice, reality check, or calms subject's distress",
                    "vulnerability_confession": "Subject discloses deep fear, personal struggle, family pressure, or emotional pain",
                    "worldview_friction": "Friction, debate, or divergence on religion, ethics, lifestyle, or core values",
                    "boundary_testing": "Probing relational boundaries, intimacy, relationship status, or dating criteria",
                    "routine_collaborative": "Cooperative daily exchange, logistics, humor, or intellectual banter"
                }
            },
            "dyadic_tension": {
                "type": "score",
                "instructions": "Rate emotional intimacy depth and relational tension in this exchange (1: minimal/routine, 3: moderate personal disclosure, 5: critical turning point or intense emotional clash).",
                "criteria": [
                    "Minimal / routine exchange",
                    "Casual personal sharing",
                    "Moderate personal disclosure or emotional exchange",
                    "Significant intimacy, vulnerability, or friction",
                    "Critical turning point or intense emotional clash"
                ]
            }
        }
    }
    res = _call_decisions_api(payload, api_key)
    decisions = res.get("decisions", {})
    itype = decisions.get("interaction_type", {}).get("choice", "routine_collaborative")
    score_val = decisions.get("dyadic_tension", {}).get("score", 2)
    quote_obj = decisions.get("relational_anchor_quote", {})
    quote_text = quote_obj.get("text", "").strip() if quote_obj else ""

    return {
        "thread_id": thread_id,
        "interaction_type": itype,
        "dyadic_tension": score_val,
        "relational_anchor_quote": quote_text
    }


def build_dyad_episodes_map(
    conn: sqlite3.Connection,
    chat_id: str,
    subject: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Execute complete automated System-1 dyadic episode mapping pipeline."""
    participants = get_chat_participants(conn, chat_id, subject=subject)
    interlocutor = participants.get("interlocutor")
    subject_sender = participants.get("subject")
    if not interlocutor:
        return []

    cfg = load_config()
    api_key = get_api_key(cfg)
    model = _resolve_decider_model(cfg)

    raw_episodes = extract_dyad_episodes(conn, chat_id, interlocutor, subject_sender=subject_sender)
    classified = []

    for ep in raw_episodes:
        c_res = classify_dyad_episode_system1(conn, chat_id, ep["thread_id"], api_key, model)
        time.sleep(0.8)
        if c_res:
            ep.update(c_res)
            classified.append(ep)

    return sorted(classified, key=lambda x: x.get("dyadic_tension", 0), reverse=True)


def print_dyad_episodes_report(episodes: List[Dict[str, Any]], chat_id: str) -> None:
    """Print readable terminal report of key dyad interaction episodes."""
    print("\n" + "=" * 85)
    print(f"🔄 CENTRAL RELATIONAL DYAD EPISODES MATRIX [Chat: {chat_id}]")
    print("=" * 85)
    print(f"{'Thread ID':<25} | {'Type':<24} | {'Tension':<7} | {'Anchor Quote Preview'}")
    print("-" * 85)

    for ep in episodes:
        tid = ep.get("thread_id", "")
        itype = ep.get("interaction_type", "routine")
        tension = f"{ep.get('dyadic_tension', 1)}/5"
        q = (ep.get("relational_anchor_quote") or "").strip().replace("\n", " ")
        if len(q) > 25:
            q = q[:22] + "..."
        print(f"{tid:<25} | {itype:<24} | {tension:<7} | {q}")

    print("=" * 85 + "\n")
