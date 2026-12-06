"""System-1 Participant Biographical Grounding Engine.

Provides automated, deterministic biographical grounding for both the Chat Subject
and Primary Interlocutor across 6 vectors: age, job, education, location,
relationship, and family.
"""

import json
import re
import sqlite3
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

from common.config import load_config, get_api_key
from .participant_identity import subject_sender_from_chat_id


BIOGRAPHICAL_KEYWORDS = {
    "age": [
        "years old", "age", "born", "birthday",
        "rocznik", "urodziny", "urodzony", "urodzona",
        "mam lat", "lat mam", "skończyłem", "skończyłam", "wieku"
    ],
    "job": [
        "work", "job", "boss", "company", "office", "project", "client", "salary", "career", "hire",
        "fired", "praca", "szef", "firma", "biuro", "projekt", "klient", "zarobki", "korpo", "pracuję", "pracowalem", "pracowałem"
    ],
    "education": [
        "study", "studies", "university", "college", "bachelor", "master", "degree", "exam", "campus",
        "studia", "uniwersytet", "licencjat", "magisterka", "egzamin", "studiuję", "studiowalem", "obrona", "uczelnia"
    ],
    "location": [
        "live in", "moved to", "apartment", "city", "country", "relocate", "hometown",
        "mieszkam", "przeprowadzka", "miasto", "kraj", "mieszkanie", "pochodzę"
    ],
    "relationship": [
        "girlfriend", "wife", "husband", "boyfriend", "fiance", "dating", "broke up", "single", "partner", "married", "divorced",
        "dziewczyna", "żona", "mąż", "męża", "mężem", "żonaty", "zamężna", "narzeczony", "narzeczona",
        "chłopak", "randka", "rozstanie", "rozwód", "rozwiedziony", "rozwiedziona", "singiel", "partnerka"
    ],
    "family": [
        "my father", "my mother", "mom", "dad", "brother", "sister", "parents",
        "mama", "tata", "brat", "siostra", "rodzice", "rodzina", "ojciec", "matka"
    ]
}


def _resolve_decider_model(cfg: Dict[str, Any]) -> str:
    """Resolve configured System-1 decider model without silent non-decider fallback."""
    return (
        cfg.get("triage_model")
        or cfg.get("models", {}).get("system1_decider")
        or "~perplexity/pplx-decider-latest"
    )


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
    cur.execute("""
    SELECT sender, count(*) as cnt FROM messages
    WHERE chat_id = ? AND sender IS NOT NULL AND trim(sender) != ''
    GROUP BY sender
    ORDER BY cnt DESC;
    """, (chat_id,))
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
    cur.execute("""
    SELECT sender, count(*) as cnt FROM messages
    WHERE chat_id = ? AND sender IS NOT NULL AND trim(sender) != ''
    GROUP BY sender
    ORDER BY cnt DESC;
    """, (chat_id,))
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


def _call_decisions_api(payload: Dict[str, Any], api_key: str, max_retries: int = 5) -> Dict[str, Any]:
    """Execute POST request to OpenRouter Decisions API with retry backoff."""
    url = "https://openrouter.ai/api/alpha/decisions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "System-1 Participant Grounding Engine"
    }
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(3.0 * (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Decisions API HTTP {e.code}: {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.2 ** attempt)
                continue
            raise e
    return {}


def extract_autobiographical_candidates(
    conn: sqlite3.Connection,
    chat_id: str,
    speaker: str,
    limit_per_domain: int = 6
) -> Dict[str, List[Dict[str, Any]]]:
    """Filter messages where sender == speaker for autobiographical keyword hits."""
    cur = conn.cursor()
    domain_candidates: Dict[str, List[Dict[str, Any]]] = {d: [] for d in BIOGRAPHICAL_KEYWORDS}

    for domain, kws in BIOGRAPHICAL_KEYWORDS.items():
        like_clauses = " OR ".join(["lower(text) LIKE ?" for _ in kws])
        params = [chat_id, speaker] + [f"%{kw}%" for kw in kws]
        sql = f"""
        SELECT id, thread_id, date, text
        FROM messages
        WHERE chat_id = ? AND sender = ? AND text IS NOT NULL AND length(text) >= 10
          AND ({like_clauses})
        ORDER BY date ASC;
        """
        cur.execute(sql, params)
        rows = cur.fetchall()

        if len(rows) > limit_per_domain:
            step = len(rows) / limit_per_domain
            picked = [rows[int(i * step)] for i in range(limit_per_domain)]
        else:
            picked = rows

        for r in picked:
            domain_candidates[domain].append({
                "message_id": r[0],
                "thread_id": r[1],
                "timestamp": r[2],
                "text": r[3]
            })
    return domain_candidates


def evaluate_grounding_candidate_system1(
    candidate: Dict[str, Any],
    domain: str,
    api_key: str,
    model: str
) -> Optional[Dict[str, Any]]:
    """Evaluate candidate utterance via System-1 to verify factual self-disclosure."""
    text_snippet = candidate["text"][:1200]
    payload = {
        "model": model,
        "state": f"SPEAKER AUTOBIOGRAPHICAL UTTERANCE [{candidate['timestamp']}]:\n{text_snippet}",
        "questions": {
            "is_factual_self_disclosure": {
                "type": "noul",
                "instructions": (
                    f"Does the speaker disclose an authentic, factual personal detail about their own {domain} "
                    f"(NOT hypothetical, NOT a joke, NOT referring to someone else)?"
                )
            },
            "status_nature": {
                "type": "choice",
                "instructions": f"What is the factual status regarding {domain} disclosed here?",
                "criteria": {
                    "active_current": "An active, confirmed current reality or completed milestone",
                    "historical_past": "A past status, previous job, or former reality",
                    "unexecuted_plan": "A future desire, proposal, wish, or unconfirmed plan",
                    "not_applicable": "Not an authentic personal self-disclosure"
                }
            }
        }
    }
    res = _call_decisions_api(payload, api_key)
    decisions = res.get("decisions", {})
    p_fact = decisions.get("is_factual_self_disclosure", {}).get("probability", 0.0)
    status = decisions.get("status_nature", {}).get("choice", "not_applicable")
    quote_obj = decisions.get("verbatim_fact", {})
    quote_text = quote_obj.get("text", "").strip() if quote_obj else ""
    if not quote_text:
        quote_text = str(candidate.get("text", "")).strip()

    if p_fact >= 0.65 and status in ("active_current", "historical_past") and quote_text:
        return {
            "domain": domain,
            "message_id": candidate["message_id"],
            "thread_id": candidate["thread_id"],
            "timestamp": candidate["timestamp"],
            "status": status,
            "confidence": round(p_fact, 3),
            "verbatim_quote": quote_text
        }
    return None


def reconcile_chronology_system1(
    facts: List[Dict[str, Any]],
    domain: str,
    api_key: str,
    model: str
) -> Dict[str, Any]:
    """Reconcile multiple chronological facts in the same domain."""
    if not facts:
        return {"domain": domain, "summary": "No verified data", "current": None, "history": []}
    if len(facts) == 1:
        f = facts[0]
        return {
            "domain": domain,
            "summary": f["verbatim_quote"],
            "current": f,
            "history": []
        }

    sorted_facts = sorted(facts, key=lambda x: str(x.get("timestamp", "")))
    fact_a = sorted_facts[0]
    fact_b = sorted_facts[-1]

    payload = {
        "model": model,
        "state": (
            f"DOMAIN: {domain.upper()}\n"
            f"EARLIER FACT A [{fact_a['timestamp']} | #{fact_a['message_id']}]: \"{fact_a['verbatim_quote']}\"\n"
            f"LATER FACT B [{fact_b['timestamp']} | #{fact_b['message_id']}]: \"{fact_b['verbatim_quote']}\""
        ),
        "questions": {
            "chronological_relation": {
                "type": "choice",
                "instructions": "Determine the chronological relationship between earlier FACT A and later FACT B:",
                "criteria": {
                    "career_or_status_progression": "FACT B is a later career/milestone evolution superseding FACT A over time",
                    "parallel_or_combined": "Both facts are true simultaneously (e.g. dual roles, side-gig)",
                    "contradiction_or_joke": "One of the facts is inaccurate, sarcastic, or retracted",
                    "unrelated": "The statements refer to unrelated topics"
                }
            },
            "current_effective_status": {
                "type": "choice",
                "instructions": "Which statement represents the current / latest established reality?",
                "criteria": {
                    "fact_b_latest": "FACT B is the latest active reality",
                    "both_valid": "Both are concurrently valid",
                    "fact_a_only": "FACT A remains valid",
                    "unresolved": "Ambiguous"
                }
            }
        }
    }
    res = _call_decisions_api(payload, api_key)
    decisions = res.get("decisions", {})
    rel = decisions.get("chronological_relation", {}).get("choice", "career_or_status_progression")

    if rel == "career_or_status_progression":
        summary = f"{fact_b['verbatim_quote']} (Since {fact_b['timestamp'][:7]}; Previously: {fact_a['verbatim_quote']} [{fact_a['timestamp'][:7]}])"
    else:
        summary = f"{fact_b['verbatim_quote']} [{fact_b['timestamp'][:10]}]"

    return {
        "domain": domain,
        "summary": summary,
        "current": fact_b,
        "history": sorted_facts[:-1],
        "relation_type": rel
    }


def build_speaker_grounding_card(
    conn: sqlite3.Connection,
    chat_id: str,
    speaker: str,
    role_label: str = "Participant",
    limit_per_domain: int = 6
) -> Dict[str, Any]:
    """Execute automated System-1 biographical grounding pipeline for a single chat participant."""
    cfg = load_config()
    api_key = get_api_key(cfg)
    model = _resolve_decider_model(cfg)

    domain_cands = extract_autobiographical_candidates(
        conn, chat_id, speaker, limit_per_domain=limit_per_domain
    )
    grounded_vectors: Dict[str, Any] = {}

    for domain, cands in domain_cands.items():
        verified_facts = []
        for c in cands:
            fact = evaluate_grounding_candidate_system1(c, domain, api_key, model)
            time.sleep(0.8)
            if fact:
                verified_facts.append(fact)
        grounded_vectors[domain] = reconcile_chronology_system1(verified_facts, domain, api_key, model)

    return {
        "chat_id": chat_id,
        "speaker": speaker,
        "role": role_label,
        "interlocutor": speaker,
        "model": model,
        "vectors": grounded_vectors,
        "domains": grounded_vectors,
        "generated_at": datetime.now(timezone.utc).isoformat()
    }


def build_interlocutor_grounding_card(
    conn: sqlite3.Connection,
    chat_id: str,
    subject: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute complete automated System-1 biographical grounding pipeline for the primary interlocutor."""
    interlocutor = get_primary_interlocutor(conn, chat_id, subject=subject)
    if not interlocutor:
        return {"error": "No interlocutor found for chat."}
    return build_speaker_grounding_card(
        conn, chat_id, interlocutor, role_label="Primary Interlocutor"
    )


def build_participant_grounding_cards(
    conn: sqlite3.Connection,
    chat_id: str,
    target: str = "both",
    limit_per_domain: int = 6,
    subject: Optional[str] = None,
) -> Dict[str, Any]:
    """Build 6-vector biographical grounding cards for Subject, Primary Interlocutor, or both."""
    participants = get_chat_participants(conn, chat_id, subject=subject)
    cards: List[Dict[str, Any]] = []

    targets: List[tuple] = []
    if target in ("both", "subject") and participants.get("subject"):
        targets.append(("Chat Subject", participants["subject"]))
    if target in ("both", "interlocutor") and participants.get("interlocutor"):
        targets.append(("Primary Interlocutor", participants["interlocutor"]))

    if not targets:
        return {"error": "No participants found for chat.", "chat_id": chat_id, "target": target, "participants": []}

    for role_label, speaker in targets:
        cards.append(
            build_speaker_grounding_card(
                conn, chat_id, speaker, role_label=role_label, limit_per_domain=limit_per_domain
            )
        )

    return {
        "chat_id": chat_id,
        "target": target,
        "participants": cards
    }


def print_interlocutor_grounding_report(card: Dict[str, Any]) -> None:
    """Print readable terminal report of participant grounding."""
    if "error" in card:
        print(f"[!] {card['error']}")
        return

    name = card.get("speaker") or card.get("interlocutor") or "Unknown"
    role = card.get("role", "INTERLOCUTOR")
    print("\n" + "=" * 80)
    print(f"👤 {role.upper()} GROUNDING CARD: {name.upper()} [Chat: {card['chat_id']}]")
    print("=" * 80)
    print(f"{'Domain Vector':<20} | {'Current Grounded Status':<55}")
    print("-" * 80)

    for domain, data in card.get("vectors", {}).items():
        summary = data.get("summary", "No verified data")
        if len(summary) > 55:
            summary = summary[:52] + "..."
        print(f"{domain.capitalize():<20} | {summary:<55}")

    print("=" * 80)


def print_participant_grounding_report(result: Dict[str, Any]) -> None:
    """Print readable terminal report for one or both grounded chat participants."""
    if "error" in result and not result.get("participants"):
        print(f"[!] {result['error']}")
        return
    for card in result.get("participants", []):
        print_interlocutor_grounding_report(card)
