"""System-1 Participant Biographical Grounding Engine.

Scans chat threads in parallel via OpenRouter Decisions API (native System-1 noul
classification) parameterized with the exact Chat Subject and Primary Interlocutor
names across 6 biographical vectors: age, job, education, location, relationship, family.
"""

import json
import re
import sqlite3
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from common.config import get_api_key, load_config
from .participant_identity import subject_sender_from_chat_id

BIOGRAPHICAL_VECTORS: Tuple[str, ...] = (
    "age",
    "job",
    "education",
    "location",
    "relationship",
    "family",
)

_VECTOR_PROMPTS: Dict[str, str] = {
    "age": "Does this conversation reveal a factual detail about {name}'s age, birth year, or birthday?",
    "job": "Does this conversation reveal a factual detail about {name}'s job, profession, business, company, or career?",
    "education": "Does this conversation reveal a factual detail about {name}'s education, university, degree, or field of study?",
    "location": "Does this conversation reveal a factual detail about where {name} lives, is from, or moved to (city, country, hometown)?",
    "relationship": "Does this conversation reveal a factual detail about {name}'s romantic relationship or marital status (single, dating, partner, married, divorced)?",
    "family": "Does this conversation reveal a factual detail about {name}'s family members (parents, siblings, children)?",
}

_MAX_CHUNK_CHARS = 24000


def _resolve_decider_model(cfg: Dict[str, Any]) -> str:
    """Resolve configured System-1 decider model without silent fallback."""
    model = (
        cfg.get("triage_model")
        or cfg.get("models", {}).get("system1_decider")
        or ""
    ).strip()
    if not model:
        raise ValueError(
            "Missing 'triage_model' (or 'models.system1_decider') in config/embeddings_config.json"
        )
    return model


def _normalize_participant_name(name: Optional[str]) -> str:
    """Normalize display name by stripping punctuation/whitespace for matching."""
    return re.sub(r"[^\w]+", " ", (name or "")).strip().lower()


def _participant_names_match(a: Optional[str], b: Optional[str]) -> bool:
    """Return True when two participant names refer to the same person."""
    na = _normalize_participant_name(a)
    nb = _normalize_participant_name(b)
    if not na or not nb:
        return False
    return na == nb or na.startswith(nb) or nb.startswith(na) or na.split()[0] == nb.split()[0]


def get_primary_interlocutor(conn: sqlite3.Connection, chat_id: str, subject: Optional[str] = None) -> Optional[str]:
    """Identify the primary conversational partner (sender with most messages other than subject)."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT sender, count(*) as cnt FROM messages
        WHERE chat_id = ? AND sender IS NOT NULL AND trim(sender) != ''
        GROUP BY sender
        ORDER BY cnt DESC;
        """,
        (chat_id,),
    )
    rows = cur.fetchall()

    if subject and str(subject).strip():
        subj_hint = str(subject).strip()
    else:
        id_subject = subject_sender_from_chat_id(conn, chat_id)
        if id_subject:
            for s, _cnt in rows:
                clean_s = s.strip()
                if clean_s != id_subject:
                    return clean_s
            return None
        cur.execute("SELECT chat_name FROM chats WHERE chat_id = ? LIMIT 1;", (chat_id,))
        row = cur.fetchone()
        subj_hint = (row[0] or "").strip() if row else ""

    for s, _cnt in rows:
        clean_s = s.strip()
        if not _participant_names_match(clean_s, subj_hint):
            return clean_s
    return rows[1][0].strip() if len(rows) > 1 else (rows[0][0].strip() if rows else None)


def get_chat_participants(conn: sqlite3.Connection, chat_id: str, subject: Optional[str] = None) -> Dict[str, Optional[str]]:
    """Identify the Chat Subject and Primary Interlocutor from chat metadata and message counts."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT sender, count(*) as cnt FROM messages
        WHERE chat_id = ? AND sender IS NOT NULL AND trim(sender) != ''
        GROUP BY sender
        ORDER BY cnt DESC;
        """,
        (chat_id,),
    )
    senders = [r[0].strip() for r in cur.fetchall() if r[0] and r[0].strip()]

    if not senders:
        return {"subject": None, "interlocutor": None}

    if subject and str(subject).strip():
        matched = next((s for s in senders if _participant_names_match(s, subject)), None)
        if matched:
            interlocutor = next((s for s in senders if s != matched), None)
            return {"subject": matched, "interlocutor": interlocutor}

    id_subject = subject_sender_from_chat_id(conn, chat_id)
    if id_subject and id_subject in senders:
        interlocutor = next((s for s in senders if s != id_subject), None)
        return {"subject": id_subject, "interlocutor": interlocutor}

    interlocutor = get_primary_interlocutor(conn, chat_id, subject=subject)
    resolved_subject: Optional[str] = next((s for s in senders if s != interlocutor), None)
    return {"subject": resolved_subject, "interlocutor": interlocutor}


def _call_decisions_api(
    payload: Dict[str, Any], api_key: str, max_retries: int = 5
) -> Dict[str, Any]:
    """Execute POST request to OpenRouter Decisions API with retry backoff."""
    url = "https://openrouter.ai/api/alpha/decisions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "System-1 Participant Grounding Engine",
    }
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=45) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code in (429, 500, 502, 503, 504) and attempt < max_retries - 1:
                time.sleep(2.5 * (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Decisions API HTTP {e.code}: {err_msg}") from e
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.2 ** attempt)
                continue
            raise
    return {}


def _fetch_chat_threads(conn: sqlite3.Connection, chat_id: str) -> List[Dict[str, Any]]:
    """Fetch threads for chat_id, falling back to grouping messages if threads table is empty."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT thread_id, start_date, end_date, dialogue_text
        FROM threads
        WHERE chat_id = ? AND dialogue_text IS NOT NULL AND trim(dialogue_text) != ''
        ORDER BY start_timestamp ASC;
        """,
        (chat_id,),
    )
    rows = cur.fetchall()
    if rows:
        return [
            {
                "thread_id": r[0],
                "start_date": str(r[1] or "")[:10],
                "end_date": str(r[2] or "")[:10],
                "dialogue_text": r[3],
            }
            for r in rows
        ]

    # Fallback for minimal test databases that populate messages without threads
    cur.execute(
        """
        SELECT thread_id, min(date), max(date),
               group_concat('[#' || id || ' | ' || substr(date, 1, 16) || '] ' || sender || ': ' || text, char(10))
        FROM messages
        WHERE chat_id = ? AND thread_id IS NOT NULL AND text IS NOT NULL
        GROUP BY thread_id
        ORDER BY min(timestamp) ASC;
        """,
        (chat_id,),
    )
    return [
        {
            "thread_id": r[0],
            "start_date": str(r[1] or "")[:10],
            "end_date": str(r[2] or "")[:10],
            "dialogue_text": r[3] or "",
        }
        for r in cur.fetchall()
        if r[3]
    ]


def _build_thread_questions(targets: List[Tuple[str, str, str]]) -> Dict[str, Any]:
    """Build System-1 noul questions parameterized by exact participant names."""
    questions: Dict[str, Any] = {}
    for target_key, _role_label, speaker_name in targets:
        for domain in BIOGRAPHICAL_VECTORS:
            q_key = f"{target_key}__{domain}"
            questions[q_key] = {
                "type": "noul",
                "instructions": _VECTOR_PROMPTS[domain].format(name=speaker_name),
            }
    return questions


def _scan_single_thread(
    thread: Dict[str, Any],
    questions: Dict[str, Any],
    api_key: str,
    model: str,
) -> Dict[str, float]:
    """Evaluate one thread (chunked if huge) via System-1 Decisions API and return max noul per question."""
    text = thread["dialogue_text"]
    chunks = [
        text[i : i + _MAX_CHUNK_CHARS]
        for i in range(0, len(text), _MAX_CHUNK_CHARS)
    ] or [""]

    best_scores: Dict[str, float] = {k: 0.0 for k in questions}
    for chunk in chunks:
        payload = {
            "model": model,
            "state": (
                f"THREAD {thread['thread_id']} [{thread['start_date']} .. {thread['end_date']}]:\n"
                f"{chunk}"
            ),
            "questions": questions,
        }
        res = _call_decisions_api(payload, api_key)
        answers = res.get("answers", {})
        for q_key in questions:
            prob = float(answers.get(q_key, {}).get("noul", 0.0))
            if prob > best_scores[q_key]:
                best_scores[q_key] = prob
    return best_scores


def scan_threads_for_participants_system1(
    conn: sqlite3.Connection,
    chat_id: str,
    targets: List[Tuple[str, str, str]],
    min_prob: float = 0.65,
    max_threads_per_vector: int = 5,
    concurrency: int = 8,
) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    """Scan all chat threads in parallel via System-1 and return matched threads per target/vector."""
    cfg = load_config()
    api_key = get_api_key(cfg)
    model = _resolve_decider_model(cfg)

    threads = _fetch_chat_threads(conn, chat_id)
    questions = _build_thread_questions(targets)

    results: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
        t_key: {d: [] for d in BIOGRAPHICAL_VECTORS} for t_key, _, _ in targets
    }
    if not threads or not questions:
        return results

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as executor:
        future_map = {
            executor.submit(_scan_single_thread, th, questions, api_key, model): th
            for th in threads
        }
        for future in as_completed(future_map):
            th = future_map[future]
            scores = future.result()
            for t_key, _, _ in targets:
                for domain in BIOGRAPHICAL_VECTORS:
                    prob = scores.get(f"{t_key}__{domain}", 0.0)
                    if prob >= min_prob:
                        results[t_key][domain].append(
                            {
                                "thread_id": th["thread_id"],
                                "start_date": th["start_date"],
                                "probability": round(prob, 3),
                            }
                        )

    for t_key in results:
        for domain in BIOGRAPHICAL_VECTORS:
            results[t_key][domain].sort(key=lambda x: x["probability"], reverse=True)
            results[t_key][domain] = results[t_key][domain][:max_threads_per_vector]

    return results


def _format_vector_summary(matches: List[Dict[str, Any]]) -> str:
    """Format matched thread list into a compact human-readable status string."""
    if not matches:
        return "No threads matched (System-1 scan)"
    parts = [f"{m['thread_id']} [{m['start_date']}, p={m['probability']:.2f}]" for m in matches]
    return f"Matched {len(matches)} thread(s): " + ", ".join(parts)


def _assemble_card(
    chat_id: str,
    role_label: str,
    speaker: str,
    model: str,
    vector_matches: Dict[str, List[Dict[str, Any]]],
    total_threads_scanned: int,
) -> Dict[str, Any]:
    """Assemble a participant grounding card from System-1 thread matches."""
    vectors: Dict[str, Any] = {}
    unique_tids: List[str] = []
    seen = set()

    for domain in BIOGRAPHICAL_VECTORS:
        matches = vector_matches.get(domain, [])
        vectors[domain] = {
            "domain": domain,
            "summary": _format_vector_summary(matches),
            "matched_threads": matches,
        }
        for m in matches:
            tid = m["thread_id"]
            if tid not in seen:
                seen.add(tid)
                unique_tids.append(tid)

    return {
        "chat_id": chat_id,
        "speaker": speaker,
        "role": role_label,
        "interlocutor": speaker,
        "model": model,
        "threads_scanned": total_threads_scanned,
        "vectors": vectors,
        "domains": vectors,
        "matched_thread_ids": unique_tids,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def build_participant_grounding_cards(
    conn: sqlite3.Connection,
    chat_id: str,
    target: str = "both",
    min_prob: float = 0.65,
    max_threads_per_vector: int = 5,
    concurrency: int = 8,
    subject: Optional[str] = None,
) -> Dict[str, Any]:
    """Build 6-vector System-1 thread-scan grounding cards for Subject, Primary Interlocutor, or both."""
    participants = get_chat_participants(conn, chat_id, subject=subject)
    targets: List[Tuple[str, str, str]] = []
    if target in ("both", "subject") and participants.get("subject"):
        targets.append(("subject", "Chat Subject", participants["subject"]))
    if target in ("both", "interlocutor") and participants.get("interlocutor"):
        targets.append(("interlocutor", "Primary Interlocutor", participants["interlocutor"]))

    if not targets:
        return {
            "error": "No participants found for chat.",
            "chat_id": chat_id,
            "target": target,
            "participants": [],
            "all_matched_thread_ids": [],
        }

    cfg = load_config()
    model = _resolve_decider_model(cfg)
    threads = _fetch_chat_threads(conn, chat_id)
    scan_results = scan_threads_for_participants_system1(
        conn,
        chat_id,
        targets,
        min_prob=min_prob,
        max_threads_per_vector=max_threads_per_vector,
        concurrency=concurrency,
    )

    cards: List[Dict[str, Any]] = []
    all_tids: List[str] = []
    seen_all = set()
    for t_key, role_label, speaker in targets:
        card = _assemble_card(
            chat_id, role_label, speaker, model, scan_results[t_key], len(threads)
        )
        cards.append(card)
        for tid in card["matched_thread_ids"]:
            if tid not in seen_all:
                seen_all.add(tid)
                all_tids.append(tid)

    return {
        "chat_id": chat_id,
        "target": target,
        "threads_scanned": len(threads),
        "participants": cards,
        "all_matched_thread_ids": all_tids,
    }


def build_speaker_grounding_card(
    conn: sqlite3.Connection,
    chat_id: str,
    speaker: str,
    role_label: str = "Participant",
    min_prob: float = 0.65,
    max_threads_per_vector: int = 5,
    concurrency: int = 8,
) -> Dict[str, Any]:
    """Execute System-1 thread-scan biographical grounding for a single chat participant."""
    cfg = load_config()
    model = _resolve_decider_model(cfg)
    threads = _fetch_chat_threads(conn, chat_id)
    targets = [("speaker", role_label, speaker)]
    scan_results = scan_threads_for_participants_system1(
        conn,
        chat_id,
        targets,
        min_prob=min_prob,
        max_threads_per_vector=max_threads_per_vector,
        concurrency=concurrency,
    )
    return _assemble_card(
        chat_id, role_label, speaker, model, scan_results["speaker"], len(threads)
    )


def build_interlocutor_grounding_card(
    conn: sqlite3.Connection,
    chat_id: str,
    subject: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute System-1 thread-scan biographical grounding for the primary interlocutor."""
    interlocutor = get_primary_interlocutor(conn, chat_id, subject=subject)
    if not interlocutor:
        return {"error": "No interlocutor found for chat."}
    return build_speaker_grounding_card(
        conn, chat_id, interlocutor, role_label="Primary Interlocutor"
    )


def print_interlocutor_grounding_report(card: Dict[str, Any]) -> None:
    """Print readable terminal report of participant grounding."""
    if "error" in card:
        print(f"[!] {card['error']}")
        return

    name = card.get("speaker") or card.get("interlocutor") or "Unknown"
    role = card.get("role", "INTERLOCUTOR")
    scanned = card.get("threads_scanned", 0)
    print("\n" + "=" * 90)
    print(f"👤 {role.upper()} GROUNDING CARD: {name.upper()} [Chat: {card['chat_id']} | Threads scanned: {scanned}]")
    print("=" * 90)
    print(f"{'Domain Vector':<15} | {'System-1 Matched Threads'}")
    print("-" * 90)

    for domain, data in card.get("vectors", {}).items():
        summary = data.get("summary", "No threads matched (System-1 scan)")
        print(f"{domain.capitalize():<15} | {summary}")

    print("=" * 90)


def print_participant_grounding_report(result: Dict[str, Any]) -> None:
    """Print readable terminal report for one or both grounded chat participants."""
    if "error" in result and not result.get("participants"):
        print(f"[!] {result['error']}")
        return
    for card in result.get("participants", []):
        print_interlocutor_grounding_report(card)
    all_tids = result.get("all_matched_thread_ids", [])
    chat_id = result.get("chat_id", "<chat_id>")
    if all_tids:
        print(f"\n📌 SYSTEM-1 FLAGGED THREADS ({len(all_tids)} unique):")
        print(f"   python3 .agents/scripts/query_chat.py -C {chat_id} -ts {','.join(all_tids)}")
    else:
        print("\n📌 SYSTEM-1 FLAGGED THREADS: None (0 threads crossed threshold).")
