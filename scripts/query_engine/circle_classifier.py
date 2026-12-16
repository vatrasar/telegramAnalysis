"""Pre-classify staging_entities.proposed_circle via System 3 -> System 1 -> System 4."""

import json
import sqlite3
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple

from common.config import get_api_key, load_config
from .staging_entities import ensure_staging_tables

VALID_CIRCLES = ("subject", "interlocutor", "mutual")
SYSTEM1_CONFIDENCE_THRESHOLD = 0.65
CHAT_CHUNK_SIZE = 40


def _default_chat_fn(
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    reasoning: Dict[str, Any],
) -> Dict[str, Any]:
    """Call OpenRouter Chat Completions API with strict JSON output."""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Circle Classifier",
    }
    payload = {
        "model": model.strip(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.0,
        "reasoning": reasoning,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_msg = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"OpenRouter Chat API HTTP {exc.code} for {model}: {err_msg}") from exc
    content = data["choices"][0]["message"]["content"]
    return json.loads(content)


def _default_decisions_fn(
    api_key: str,
    model: str,
    state: str,
    questions: Dict[str, Any],
) -> Dict[str, Any]:
    """Call OpenRouter Decisions API (System 1)."""
    url = "https://openrouter.ai/api/alpha/decisions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Circle Classifier System 1",
    }
    payload = {"model": model.strip(), "state": state, "questions": questions}
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=35) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_msg = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"OpenRouter Decisions API HTTP {exc.code} for {model}: {err_msg}") from exc
    return data.get("answers", {})


def _resolve_chat_participants(
    conn: sqlite3.Connection,
    chat_id: str,
    subject_hint: Optional[str] = None,
) -> Tuple[str, str]:
    """Dynamically resolve Subject and Primary Interlocutor names from chat_entities or threads."""
    rows = conn.execute(
        "SELECT name_or_alias, COALESCE(verified_role, '') FROM chat_entities "
        "WHERE chat_id = ? AND LOWER(COALESCE(social_circle, '')) = 'participant' ORDER BY entity_id;",
        (chat_id,),
    ).fetchall()
    subj_name = (subject_hint or "").strip()
    inter_name = ""
    for name, role in rows:
        role_l = role.lower()
        if "subject" in role_l and not subj_name:
            subj_name = name
        elif "interlocutor" in role_l and not inter_name:
            inter_name = name
        elif not subj_name:
            subj_name = name
        elif not inter_name and name != subj_name:
            inter_name = name

    if not subj_name or not inter_name:
        t_row = conn.execute(
            "SELECT participants FROM threads WHERE chat_id = ? AND participants IS NOT NULL LIMIT 1;",
            (chat_id,),
        ).fetchone()
        if t_row and t_row[0]:
            parts = [p.strip() for p in str(t_row[0]).split(",") if p.strip()]
            if not subj_name and parts:
                subj_name = parts[0]
            if not inter_name:
                for p in parts:
                    if p.lower() != subj_name.lower():
                        inter_name = p
                        break

    return subj_name or "Subject", inter_name or "Primary Interlocutor"


def _build_system_prompt(subject_name: str, interlocutor_name: str) -> str:
    return (
        f"You classify third-party entities from a chat between Subject='{subject_name}' and "
        f"Primary Interlocutor='{interlocutor_name}' into one of three social_circle values:\n"
        f"- 'subject': person belongs to {subject_name}'s life/circle (family, friends, classmates, exes, doctors, etc.).\n"
        f"- 'interlocutor': person belongs ONLY to {interlocutor_name}'s life/circle (family, friends, colleagues, exes, "
        f"acquaintances, e.g. people in {interlocutor_name}'s group/company/city whom {subject_name} does not know personally).\n"
        f"- 'mutual': shared acquaintance or shared online group member whom BOTH {subject_name} and {interlocutor_name} "
        f"know or interact with directly.\n"
        "Return strict JSON: {\"results\": [{\"staging_id\": int, \"circle\": \"subject|interlocutor|mutual\"}]}"
    )


def _normalize_circle(val: Any) -> Optional[str]:
    cleaned = str(val or "").strip().lower()
    return cleaned if cleaned in VALID_CIRCLES else None


def _judge_one_system1(
    item: Dict[str, Any],
    s3_circle: Optional[str],
    subject_name: str,
    interlocutor_name: str,
    api_key: str,
    triage_model: str,
    decisions_fn: Callable[..., Dict[str, Any]],
) -> Tuple[int, bool, Optional[str], float]:
    """Verify System 3 circle assignment with System 1 Decisions API."""
    if not s3_circle:
        return item["staging_id"], True, None, 0.0

    state = (
        f"Chat Subject: {subject_name}\n"
        f"Primary Interlocutor: {interlocutor_name}\n"
        f"Entity Name: {item['name']}\n"
        f"Proposed Role: {item['role']}\n"
        f"Context: {item['context']}\n"
        f"Assigned Circle: {s3_circle}"
    )
    questions = {
        "is_circle_correct": {
            "type": "noul",
            "instructions": (
                f"Definitions: 'subject' = belongs to {subject_name}'s personal life/family/friends/doctors; "
                f"'interlocutor' = belongs ONLY to {interlocutor_name}'s life/family/colleagues/friends; "
                f"'mutual' = shared group member or acquaintance whom BOTH {subject_name} and {interlocutor_name} know/chat with. "
                f"Is the assigned circle '{s3_circle}' accurate for this entity?"
            ),
        },
        "best_circle": {
            "type": "choice",
            "instructions": "Select the most accurate social_circle for this entity",
            "criteria": {
                "subject": f"Belongs to {subject_name}'s (Subject) personal life, family, friends, or contacts",
                "interlocutor": f"Belongs ONLY to {interlocutor_name}'s (Primary Interlocutor) life, family, colleagues, or contacts",
                "mutual": f"Shared group member or mutual contact known/chatted with by both {subject_name} and {interlocutor_name}",
            },
        },
    }
    answers = decisions_fn(api_key, triage_model, state, questions)
    p_ok = float(answers.get("is_circle_correct", {}).get("noul", 0.0))
    s1_choice = _normalize_circle(answers.get("best_circle", {}).get("choice"))
    escalate = (p_ok < SYSTEM1_CONFIDENCE_THRESHOLD) or (s1_choice is not None and s1_choice != s3_circle)
    return item["staging_id"], escalate, s1_choice, p_ok


def classify_pending_staging_circles(
    db_path: str,
    chat_id: str,
    subject_hint: Optional[str] = None,
    concurrency: int = 12,
    chat_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    decisions_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Pre-classify pending staging_entities with unknown proposed_circle via S3 -> S1 -> S4."""
    conn = sqlite3.connect(db_path)
    ensure_staging_tables(conn)
    rows = conn.execute(
        "SELECT staging_id, proposed_name, COALESCE(proposed_role, ''), COALESCE(context_notes, '') "
        "FROM staging_entities "
        "WHERE chat_id = ? AND status = 'pending' AND LOWER(COALESCE(proposed_circle, 'unknown')) IN ('', 'unknown') "
        "ORDER BY staging_id ASC;",
        (chat_id,),
    ).fetchall()
    if not rows:
        conn.close()
        return {"chat_id": chat_id, "classified_count": 0, "escalated_count": 0, "skipped": True}

    subject_name, interlocutor_name = _resolve_chat_participants(conn, chat_id, subject_hint=subject_hint)
    conn.close()

    cfg = load_config()
    api_key = get_api_key(cfg)
    if not api_key:
        raise ValueError("Missing OpenRouter api_key in config/embeddings_config.json")
    s3_model = (cfg.get("system3_model") or "").strip()
    s4_model = (cfg.get("system4_model") or "").strip()
    triage_model = (cfg.get("triage_model") or "").strip()
    for name_key, val in (("system3_model", s3_model), ("system4_model", s4_model), ("triage_model", triage_model)):
        if not val:
            raise ValueError(f"Missing '{name_key}' in config/embeddings_config.json")

    run_chat = chat_fn or _default_chat_fn
    run_decisions = decisions_fn or _default_decisions_fn
    sys_prompt = _build_system_prompt(subject_name, interlocutor_name)

    items = [
        {"staging_id": int(r[0]), "name": r[1] or "", "role": r[2] or "", "context": (r[3] or "")[:450]}
        for r in rows
    ]

    # Tier 1: System 3 batch classification
    s3_circles: Dict[int, Optional[str]] = {}
    for start in range(0, len(items), CHAT_CHUNK_SIZE):
        chunk = items[start : start + CHAT_CHUNK_SIZE]
        parsed = run_chat(
            api_key,
            s3_model,
            sys_prompt,
            json.dumps({"entities": chunk}, ensure_ascii=False),
            {"enabled": False},
        )
        for entry in parsed.get("results") or []:
            if isinstance(entry, dict) and entry.get("staging_id") is not None:
                s3_circles[int(entry["staging_id"])] = _normalize_circle(entry.get("circle"))

    # Tier 2: System 1 Judge (parallel)
    escalate_items: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, min(int(concurrency), len(items)))) as pool:
        futs = [
            pool.submit(
                _judge_one_system1,
                it,
                s3_circles.get(it["staging_id"]),
                subject_name,
                interlocutor_name,
                api_key,
                triage_model,
                run_decisions,
            )
            for it in items
        ]
        by_sid = {it["staging_id"]: it for it in items}
        for fut in as_completed(futs):
            sid, should_esc, _, _ = fut.result()
            if should_esc:
                escalate_items.append(by_sid[sid])

    # Tier 3: System 4 Escalation for uncertain items
    final_circles: Dict[int, str] = {}
    for it in items:
        c = s3_circles.get(it["staging_id"])
        if c:
            final_circles[it["staging_id"]] = c

    if escalate_items:
        for start in range(0, len(escalate_items), CHAT_CHUNK_SIZE):
            chunk = escalate_items[start : start + CHAT_CHUNK_SIZE]
            esc_payload = [
                {**it, "system3_guess": s3_circles.get(it["staging_id"])} for it in chunk
            ]
            parsed = run_chat(
                api_key,
                s4_model,
                sys_prompt,
                json.dumps({"entities": esc_payload}, ensure_ascii=False),
                {"effort": "minimal"},
            )
            for entry in parsed.get("results") or []:
                if isinstance(entry, dict) and entry.get("staging_id") is not None:
                    c4 = _normalize_circle(entry.get("circle"))
                    if c4:
                        final_circles[int(entry["staging_id"])] = c4

    # Persist into staging_entities
    conn = sqlite3.connect(db_path)
    updated = 0
    counts: Dict[str, int] = {"subject": 0, "interlocutor": 0, "mutual": 0}
    for sid, circle in final_circles.items():
        conn.execute(
            "UPDATE staging_entities SET proposed_circle = ? WHERE staging_id = ? AND chat_id = ?;",
            (circle, sid, chat_id),
        )
        updated += 1
        counts[circle] = counts.get(circle, 0) + 1
    conn.commit()
    conn.close()

    return {
        "chat_id": chat_id,
        "classified_count": updated,
        "escalated_count": len(escalate_items),
        "counts": counts,
        "skipped": False,
    }
