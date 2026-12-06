"""Deterministic SQLite + System-1 Decisions API verifier for cast_table_drafts."""

import json
import re
import sqlite3
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from common.config import get_api_key, load_config
from query_engine.entities import ensure_entities_tables
from .store import ensure_cast_table, is_subject_inverted, list_cast_rows

ANCHOR_WITH_DATE_RE = re.compile(r"#(\d+)\s*\|\s*(\d{4}-\d{2}-\d{2})")
BARE_ID_RE = re.compile(r"#(\d+)")


@dataclass
class RowVerificationResult:
    """Verification outcome for a single cast_table_drafts row."""
    entity_id: str
    display_name: str
    passed: bool
    chat_id: str = ""
    deterministic_errors: List[str] = field(default_factory=list)
    system1_breaches: List[str] = field(default_factory=list)
    scores: Dict[str, float] = field(default_factory=dict)
    verdict: str = "pending"
    cost_usd: float = 0.0


def build_cast_verification_questions() -> Dict[str, Any]:
    """Define discrete OpenRouter Decisions API questions for verifying a cast table row."""
    return {
        "owner_or_subject_mismatch": {
            "type": "noul",
            "instructions": (
                "Compare the PROPOSED CAST TABLE ROW against the SOURCE ENTITY RECORD and SOURCE MESSAGES. "
                "Does the proposed row misattribute the entity's role, relationship, or context to the wrong person "
                "(for example, claiming a colleague or crush of the interlocutor belongs to the primary subject, "
                "or swapping who knows whom)?"
            ),
        },
        "fabricated_context": {
            "type": "noul",
            "instructions": (
                "Does the PROPOSED CAST TABLE ROW invent concrete biographical facts, workplaces, fields of study, "
                "occupations, events, or relationship statuses that are NOT supported by the SOURCE ENTITY RECORD "
                "or the SOURCE VERBATIM MESSAGES?"
            ),
        },
        "role_distortion": {
            "type": "noul",
            "instructions": (
                "Does the PROPOSED CAST TABLE ROW contradict the verified_role, is_ex_partner, or is_romantic flags "
                "in the SOURCE ENTITY RECORD?"
            ),
        },
        "interlocutor_circle_only": {
            "type": "noul",
            "instructions": (
                "Based on the TARGET ANALYZED SUBJECT, SOURCE ENTITY RECORD, and SOURCE MESSAGES, does this third-party "
                "person belong EXCLUSIVELY to the interlocutor's private social circle (for example, the interlocutor's own "
                "crush, coworker, friend, or family member who has NO direct or substantive personal relationship with the "
                "TARGET ANALYZED SUBJECT)? Answer NO if the person is the Subject themselves, the Primary Interlocutor, "
                "part of the Subject's own social circle, or a mutual acquaintance with a substantive connection to the Subject."
            ),
        },
        "overall_cast_verdict": {
            "type": "choice",
            "instructions": "Rate the factual alignment of this cast table row with the database ground truth:",
            "criteria": {
                "accurate": "Factual, role, subject ownership, and context match the source entity and messages",
                "minor_drift": "Minor phrasing nuance, but core identity, ownership, and facts are accurate",
                "hallucination": "Contains misattribution of subject/owner, invented context, or factual contradiction",
            },
        },
    }


def _extract_msg_refs(status_text: str, motifs_text: str, evidence_msg_ids: List[int]) -> Tuple[Set[int], Dict[int, Set[str]]]:
    """Extract all cited message IDs and any claimed YYYY-MM-DD dates from row texts."""
    all_ids: Set[int] = {int(mid) for mid in evidence_msg_ids}
    claimed_dates: Dict[int, Set[str]] = {}

    combined = f"{status_text}\n{motifs_text}"
    for m in ANCHOR_WITH_DATE_RE.finditer(combined):
        mid = int(m.group(1))
        dt = m.group(2)
        all_ids.add(mid)
        claimed_dates.setdefault(mid, set()).add(dt)

    for m in BARE_ID_RE.finditer(combined):
        all_ids.add(int(m.group(1)))

    return all_ids, claimed_dates


def verify_row_deterministic(
    conn: sqlite3.Connection,
    row: Dict[str, Any],
    subject: Optional[str] = None,
) -> Tuple[List[str], Dict[str, Any], List[Dict[str, Any]]]:
    """Verify entity existence, message IDs, and dates against SQLite chat.db."""
    ensure_entities_tables(conn)
    errors: List[str] = []
    chat_id = row["chat_id"]
    entity_id = row["entity_id"]
    cur = conn.cursor()

    cur.execute(
        """
        SELECT entity_id, name_or_alias, verified_role, associated_descriptors,
               is_ex_partner, is_romantic, COALESCE(social_circle, 'unknown'),
               confidence, first_msg_id, notes
        FROM chat_entities
        WHERE chat_id = ? AND entity_id = ?;
        """,
        (chat_id, entity_id),
    )
    ent_row = cur.fetchone()
    if not ent_row:
        errors.append(f"Entity '{entity_id}' not found in chat_entities for chat '{chat_id}'.")
        return errors, {}, []

    entity_data = {
        "entity_id": ent_row[0],
        "name_or_alias": ent_row[1],
        "verified_role": ent_row[2],
        "associated_descriptors": ent_row[3],
        "is_ex_partner": bool(ent_row[4]),
        "is_romantic": bool(ent_row[5]),
        "social_circle": ent_row[6] or "unknown",
        "confidence": ent_row[7],
        "first_msg_id": ent_row[8],
        "notes": ent_row[9],
    }
    if str(entity_data["confidence"]).lower() == "rejected":
        errors.append(f"Entity '{entity_id}' is marked 'rejected' in chat_entities.")
    if str(entity_data["social_circle"]).lower() == "interlocutor" and not is_subject_inverted(conn, chat_id, subject):
        errors.append(
            "Entity belongs exclusively to the interlocutor's private circle (social_circle='interlocutor') "
            "and must be excluded from the Subject's Cast of Characters report table. Remove via cast_table.py --delete --entity-id <id>."
        )

    cited_ids, claimed_dates = _extract_msg_refs(
        row["status_text"], row["motifs_text"], row.get("evidence_msg_ids", [])
    )
    if not cited_ids:
        errors.append("Row has no cited message IDs (at least one verified message ID is required).")
        return errors, entity_data, []

    # Also pull any IDs referenced in entity notes/first_msg_id for richer ground truth context
    context_ids = set(cited_ids)
    if entity_data["first_msg_id"]:
        context_ids.add(int(entity_data["first_msg_id"]))
    if entity_data["notes"]:
        for m in BARE_ID_RE.finditer(entity_data["notes"]):
            context_ids.add(int(m.group(1)))

    allowed_chats = [chat_id]
    if subject and str(subject).strip():
        from query_engine.subject_entities import get_subject_entity_merges
        merges = get_subject_entity_merges(conn, str(subject).strip())
        for (m_cid, _m_eid), (c_cid, c_eid) in merges.items():
            if (c_cid, c_eid) == (chat_id, entity_id) and m_cid not in allowed_chats:
                allowed_chats.append(m_cid)

    placeholders = ",".join("?" for _ in context_ids)
    chat_placeholders = ",".join("?" for _ in allowed_chats)
    cur.execute(
        f"SELECT chat_id, id, date, sender, text FROM messages WHERE chat_id IN ({chat_placeholders}) AND id IN ({placeholders}) ORDER BY id ASC;",
        allowed_chats + sorted(context_ids),
    )
    msg_rows = cur.fetchall()
    msg_by_id: Dict[int, List[Dict[str, Any]]] = {}
    for r in msg_rows:
        msg_by_id.setdefault(r[1], []).append({"chat_id": r[0], "id": r[1], "date": r[2], "sender": r[3], "text": r[4]})

    for mid in sorted(cited_ids):
        if mid not in msg_by_id:
            errors.append(f"Hallucinated message ID #{mid}: not found in messages for chat '{chat_id}'.")
        elif mid in claimed_dates:
            actual_dates = {str(m["date"])[:10] for m in msg_by_id[mid]}
            for claimed in sorted(claimed_dates[mid]):
                if claimed not in actual_dates:
                    errors.append(
                        f"Date mismatch for #{mid}: draft claims '{claimed}', DB has '{', '.join(sorted(actual_dates))}'."
                    )

    source_messages = [m for mid in sorted(msg_by_id) for m in msg_by_id[mid]]
    return errors, entity_data, source_messages


def call_cast_decisions_api(
    state_payload: str,
    api_key: str,
    model: str,
    max_retries: int = 3,
) -> Tuple[Dict[str, Any], float]:
    """Call OpenRouter Decisions API with cast row verification schema."""
    url = "https://openrouter.ai/api/alpha/decisions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "System-1 Cast Table Verifier",
    }
    payload = {
        "model": model,
        "state": state_payload,
        "questions": build_cast_verification_questions(),
    }
    req_data = json.dumps(payload).encode("utf-8")

    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                cost = float(data.get("usage", {}).get("cost", 0.0))
                return data.get("answers", {}), cost
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(2.0 ** attempt)
                continue
            raise RuntimeError(f"OpenRouter Decisions API HTTP {e.code} (model={model}): {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.0 + attempt * 0.5)
                continue
            raise

    raise RuntimeError(f"Decisions API failed after {max_retries} attempts.")


def _build_state_payload(
    chat_name: str,
    target_subject: str,
    row: Dict[str, Any],
    entity_data: Dict[str, Any],
    source_messages: List[Dict[str, Any]],
) -> str:
    msg_lines = [
        f"[#{m['id']} | {m['date']}] {m['sender']}: {m['text'][:500]}"
        for m in source_messages[:12]
    ]
    return (
        f"TARGET ANALYZED SUBJECT: {target_subject}\n"
        f"CHAT SUBJECT / ARCHIVE NAME: {chat_name}\n\n"
        f"SOURCE ENTITY RECORD (chat_entities):\n"
        f"- entity_id: {entity_data.get('entity_id')}\n"
        f"- name_or_alias: {entity_data.get('name_or_alias')}\n"
        f"- verified_role: {entity_data.get('verified_role')}\n"
        f"- social_circle: {entity_data.get('social_circle')}\n"
        f"- is_ex_partner: {entity_data.get('is_ex_partner')}\n"
        f"- is_romantic: {entity_data.get('is_romantic')}\n"
        f"- associated_descriptors: {entity_data.get('associated_descriptors')}\n"
        f"- notes: {entity_data.get('notes')}\n\n"
        f"SOURCE VERBATIM MESSAGES (messages):\n"
        + ("\n".join(msg_lines) if msg_lines else "(none)")
        + "\n\n"
        f"PROPOSED CAST TABLE ROW:\n"
        f"- display_name: {row.get('display_name')}\n"
        f"- display_role_pl: {row.get('display_role_pl')}\n"
        f"- status_text: {row.get('status_text')}\n"
        f"- motifs_text: {row.get('motifs_text')}\n"
    )


def verify_cast_rows(
    conn: sqlite3.Connection,
    chat_id: str,
    entity_id: Optional[str] = None,
    use_system1: bool = True,
    threshold: float = 0.5,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    decisions_fn: Optional[Callable[[str, str, str], Tuple[Dict[str, Any], float]]] = None,
    max_workers: int = 4,
    subject: Optional[str] = None,
) -> List[RowVerificationResult]:
    """Verify cast_table_drafts rows deterministically and optionally via System-1 Decisions API."""
    from common.scope import normalize_subject_slug
    ensure_cast_table(conn)
    subj_slug = normalize_subject_slug(subject)
    rows = list_cast_rows(conn, chat_id, subject=subject)
    if entity_id:
        rows = [r for r in rows if r["entity_id"] == entity_id]
    if not rows:
        return []

    cur = conn.cursor()
    cur.execute("SELECT chat_name FROM chats WHERE chat_id = ?;", (chat_id,))
    c_row = cur.fetchone()
    chat_name = c_row[0] if c_row else chat_id

    if subject and str(subject).strip():
        target_subject = str(subject).strip()
    else:
        cur.execute(
            "SELECT name_or_alias FROM chat_entities WHERE chat_id = ? AND LOWER(COALESCE(verified_role, '')) = 'chat subject' LIMIT 1;",
            (chat_id,),
        )
        subj_row = cur.fetchone()
        target_subject = subj_row[0] if subj_row and subj_row[0] else chat_name

    key = ""
    decider_model = ""
    if use_system1:
        if decisions_fn is None:
            config = load_config()
            key = api_key or get_api_key(config)
            if not key:
                raise ValueError("Missing OpenRouter API key. Configure config/embeddings_config.json")
            decider_model = model or config.get("triage_model") or "~perplexity/pplx-decider-latest"
        else:
            decider_model = model or "mock-decider"

    results: List[RowVerificationResult] = []
    pending_s1: List[Tuple[Dict[str, Any], str]] = []

    for row in rows:
        det_errors, entity_data, source_messages = verify_row_deterministic(conn, row, subject=subject)
        if det_errors:
            results.append(
                RowVerificationResult(
                    entity_id=row["entity_id"],
                    display_name=row["display_name"],
                    passed=False,
                    chat_id=row["chat_id"],
                    deterministic_errors=det_errors,
                    verdict="deterministic_fail",
                )
            )
        elif not use_system1:
            results.append(
                RowVerificationResult(
                    entity_id=row["entity_id"],
                    display_name=row["display_name"],
                    passed=True,
                    chat_id=row["chat_id"],
                    verdict="deterministic_pass",
                )
            )
        else:
            payload = _build_state_payload(chat_name, target_subject, row, entity_data, source_messages)
            pending_s1.append((row, payload))

    if pending_s1:
        fn = decisions_fn or call_cast_decisions_api

        def _eval(item: Tuple[Dict[str, Any], str]) -> RowVerificationResult:
            r, st = item
            answers, cost = fn(st, key, decider_model)
            p_owner = float(answers.get("owner_or_subject_mismatch", {}).get("noul", 0.0))
            p_fab = float(answers.get("fabricated_context", {}).get("noul", 0.0))
            p_role = float(answers.get("role_distortion", {}).get("noul", 0.0))
            p_interlocutor = float(answers.get("interlocutor_circle_only", {}).get("noul", 0.0))
            verdict = str(answers.get("overall_cast_verdict", {}).get("choice", "accurate")).lower()

            breaches: List[str] = []
            if p_owner >= threshold:
                breaches.append(f"Owner/Subject Mismatch (p={p_owner:.2f}): entity attributed to wrong person.")
            if p_fab >= threshold:
                breaches.append(f"Fabricated Context (p={p_fab:.2f}): claims not supported by DB entity/messages.")
            if p_role >= threshold:
                breaches.append(f"Role Distortion (p={p_role:.2f}): contradicts verified_role/flags.")
            if p_interlocutor >= threshold:
                breaches.append(
                    f"Interlocutor-Circle-Only (p={p_interlocutor:.2f}): entity belongs exclusively to the "
                    f"interlocutor's circle, not the analyzed Subject's circle. Remove via cast_table.py --delete --entity-id {r['entity_id']}."
                )
            if verdict == "hallucination" and not breaches:
                breaches.append("Overall Cast Verdict flagged as hallucination by System-1.")

            return RowVerificationResult(
                entity_id=r["entity_id"],
                display_name=r["display_name"],
                passed=(len(breaches) == 0),
                chat_id=r["chat_id"],
                system1_breaches=breaches,
                scores={
                    "owner_mismatch": round(p_owner, 3),
                    "fabricated_context": round(p_fab, 3),
                    "role_distortion": round(p_role, 3),
                    "interlocutor_circle_only": round(p_interlocutor, 3),
                },
                verdict=verdict,
                cost_usd=cost,
            )

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_eval, item) for item in pending_s1]
            for fut in as_completed(futures):
                results.append(fut.result())

    # Persist verification outcomes back to SQLite
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for res in results:
        status = "verified" if res.passed else "failed"
        notes_list = res.deterministic_errors + res.system1_breaches
        notes = "; ".join(notes_list) if notes_list else f"Verified ({res.verdict})"
        cur.execute(
            """
            UPDATE cast_table_drafts
            SET verification_status = ?, verification_notes = ?, verified_at = ?
            WHERE chat_id = ? AND subject = ? AND entity_id = ?;
            """,
            (status, notes, now, res.chat_id or chat_id, subj_slug, res.entity_id),
        )
    conn.commit()

    results.sort(key=lambda r: r.display_name.lower())
    return results
