"""Progressively enriched Subject Master Brief reader and Scaledown synthesizer."""

import json
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from common.config import get_api_key, load_config
from .entities import ensure_entities_tables, register_entity
from .participant_grounding import get_chat_participants

PARTICIPANT_ROLES = {"chat subject", "primary interlocutor", "primary interlocutor dyad"}
DEFAULT_SUMMARY_MODEL = "scaledown/summarize"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"

_PROFILING_SYSTEM_PROMPT = (
    "You are synthesizing a compact, information-dense Subject Master Brief (~300-450 words) "
    "for downstream psychological dossier writers. Merge existing biographical notes, "
    "completed life-sphere conclusions, and discovered fact summaries into ONE cohesive card. "
    "Output EXACTLY these 4 markdown sections (keep total length <= 450 words, no verbatim quote dumps):\n"
    "1. ### Demographics & Life Situation (age, location, work/finances, education, relationship, family)\n"
    "2. ### Biographical Background & Milestones (3-5 key life events, health/career/relocation anchors)\n"
    "3. ### Psychological Core & Worldview (dominant emotional patterns, ego defenses, values, sensitivities)\n"
    "4. ### Primary Interlocutor & Dyad Dynamic (2-3 sentences on who the partner is and their core dynamic)\n"
    "Respond in concise, precise English."
)

_FACTUAL_SYSTEM_PROMPT = (
    "You are synthesizing a compact, strictly factual Subject Master Brief (~200-350 words) "
    "for downstream Q&A search agents. Merge existing biographical notes and verified fact summaries "
    "into ONE cohesive card. Strictly FORBIDDEN: psychological labels, Big Five traits, attachment "
    "theories, or speculative diagnoses. Output EXACTLY these 3 markdown sections (<= 350 words):\n"
    "1. ### Demographics & Life Situation (age, location, work, education, relationship status, family)\n"
    "2. ### Key Verified Biographical Facts & Milestones (bulleted chronological/topical summary)\n"
    "3. ### Primary Interlocutor Context (2-3 factual sentences on who the chat partner is)\n"
    "Respond in concise, neutral English."
)


def ensure_metadata_table(conn: sqlite3.Connection) -> None:
    """Create the key-value metadata table if it does not exist."""
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """
    )
    conn.commit()


def get_brief_metadata(conn: sqlite3.Connection, chat_id: str) -> Dict[str, Any]:
    """Read stored Subject Master Brief metadata JSON for a chat."""
    ensure_metadata_table(conn)
    cur = conn.cursor()
    cur.execute("SELECT value FROM metadata WHERE key = ?;", (f"subject_brief_meta:{chat_id}",))
    row = cur.fetchone()
    if not row or not row[0]:
        return {}
    try:
        data = json.loads(row[0])
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def save_brief_metadata(conn: sqlite3.Connection, chat_id: str, meta: Dict[str, Any]) -> None:
    """Persist Subject Master Brief metadata JSON into metadata table."""
    ensure_metadata_table(conn)
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?);",
        (f"subject_brief_meta:{chat_id}", json.dumps(meta, ensure_ascii=False)),
    )
    conn.commit()


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?;",
        (table_name,),
    )
    return cur.fetchone() is not None


def _count_facts(conn: sqlite3.Connection, chat_id: str) -> int:
    if not _table_exists(conn, "discovered_facts"):
        return 0
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM discovered_facts WHERE chat_id = ?;", (chat_id,))
    return int(cur.fetchone()[0])


def _fetch_participant_rows(conn: sqlite3.Connection, chat_id: str) -> Dict[str, Optional[Dict[str, Any]]]:
    ensure_entities_tables(conn)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        """
        SELECT entity_id, name_or_alias, verified_role, associated_descriptors, notes, updated_at
        FROM chat_entities
        WHERE chat_id = ?
          AND LOWER(COALESCE(confidence, '')) != 'rejected'
          AND LOWER(COALESCE(verified_role, '')) IN ('chat subject', 'primary interlocutor', 'primary interlocutor dyad');
        """,
        (chat_id,),
    )
    out: Dict[str, Optional[Dict[str, Any]]] = {"subject": None, "interlocutor": None, "dyad": None}
    for row in cur.fetchall():
        role = (row["verified_role"] or "").strip().lower()
        item = dict(row)
        if role == "chat subject" and out["subject"] is None:
            out["subject"] = item
        elif role == "primary interlocutor" and out["interlocutor"] is None:
            out["interlocutor"] = item
        elif role == "primary interlocutor dyad" and out["dyad"] is None:
            out["dyad"] = item
    return out


def get_subject_brief_data(db_path: str, chat_id: str) -> Dict[str, Any]:
    """Return Subject Master Brief, Primary Interlocutor, Dyad card, metadata, and fact count."""
    conn = sqlite3.connect(db_path)
    try:
        participants = _fetch_participant_rows(conn, chat_id)
        meta = get_brief_metadata(conn, chat_id)
        fact_count = _count_facts(conn, chat_id)
    finally:
        conn.close()
    return {
        "chat_id": chat_id,
        "subject": participants["subject"],
        "interlocutor": participants["interlocutor"],
        "dyad": participants["dyad"],
        "metadata": meta,
        "current_fact_count": fact_count,
    }


def collect_synthesis_inputs(db_path: str, chat_id: str) -> Dict[str, Any]:
    """Gather lightweight SQLite inputs (notes, sphere conclusions, fact summaries, cast) without quotes."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        participants = _fetch_participant_rows(conn, chat_id)
        cur = conn.cursor()

        sphere_conclusions: List[Dict[str, str]] = []
        if _table_exists(conn, "life_spheres_checklist"):
            cur.execute(
                """
                SELECT sphere_id, category, sub_item, evidence_summary
                FROM life_spheres_checklist
                WHERE chat_id = ? AND status = 'completed' AND TRIM(COALESCE(evidence_summary, '')) != ''
                ORDER BY sphere_id ASC, item_id ASC;
                """,
                (chat_id,),
            )
            sphere_conclusions = [dict(r) for r in cur.fetchall()]

        fact_summaries: List[Dict[str, str]] = []
        if _table_exists(conn, "discovered_facts"):
            cur.execute(
                """
                SELECT COALESCE(category, 'general') AS category,
                       COALESCE(sphere_id, '') AS sphere_id,
                       fact_summary
                FROM discovered_facts
                WHERE chat_id = ? AND TRIM(COALESCE(fact_summary, '')) != ''
                ORDER BY fact_id ASC;
                """,
                (chat_id,),
            )
            fact_summaries = [dict(r) for r in cur.fetchall()]

        third_parties: List[Dict[str, str]] = []
        cur.execute(
            """
            SELECT name_or_alias, COALESCE(verified_role, 'unknown') AS verified_role
            FROM chat_entities
            WHERE chat_id = ?
              AND LOWER(COALESCE(confidence, '')) != 'rejected'
              AND LOWER(COALESCE(verified_role, '')) NOT IN ('chat subject', 'primary interlocutor', 'primary interlocutor dyad')
            ORDER BY name_or_alias COLLATE NOCASE ASC;
            """,
            (chat_id,),
        )
        third_parties = [dict(r) for r in cur.fetchall()]
        meta = get_brief_metadata(conn, chat_id)
    finally:
        conn.close()

    return {
        "chat_id": chat_id,
        "participants": participants,
        "sphere_conclusions": sphere_conclusions,
        "fact_summaries": fact_summaries,
        "third_parties": third_parties,
        "metadata": meta,
    }


def call_summary_model(
    system_prompt: str,
    user_content: str,
    model: str,
    api_key: str,
    max_tokens: int = 750,
    max_retries: int = 4,
) -> str:
    """Call OpenRouter summary model (e.g. scaledown/summarize) with strict zero-fallback error handling."""
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Subject Master Brief Synthesis",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(OPENROUTER_CHAT_URL, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=45) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
            return resp_data["choices"][0]["message"]["content"].strip()
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < max_retries - 1:
                time.sleep(3.0 * (attempt + 1))
                continue
            err_msg = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"OpenRouter Summary API error {exc.code} for model '{model}': {err_msg}") from exc
        except Exception as exc:
            if attempt < max_retries - 1:
                time.sleep(1.5 ** attempt)
                continue
            raise RuntimeError(f"Failed calling summary model '{model}': {exc}") from exc
    raise RuntimeError(f"Max retries exceeded calling summary model '{model}'.")


def _format_synthesis_payload(inputs: Dict[str, Any], mode: str) -> str:
    parts: List[str] = [f"CHAT_ID: {inputs['chat_id']}", f"SYNTHESIS_MODE: {mode}", ""]
    p = inputs.get("participants", {})
    for label, key in (("EXISTING SUBJECT BRIEF", "subject"), ("PRIMARY INTERLOCUTOR", "interlocutor"), ("INTERLOCUTOR DYAD", "dyad")):
        row = p.get(key)
        if row and (row.get("notes") or row.get("name_or_alias")):
            parts.append(f"=== {label}: {row.get('name_or_alias', '')} ===")
            parts.append((row.get("notes") or row.get("associated_descriptors") or "").strip())
            parts.append("")

    conclusions = inputs.get("sphere_conclusions") or []
    if mode == "profiling" and conclusions:
        parts.append(f"=== COMPLETED LIFE SPHERE CONCLUSIONS ({len(conclusions)}) ===")
        for c in conclusions:
            parts.append(f"- [{c['sphere_id']} | {c['category']} / {c['sub_item']}] {c['evidence_summary']}")
        parts.append("")

    facts = inputs.get("fact_summaries") or []
    if facts:
        parts.append(f"=== DISCOVERED FACT SUMMARIES ({len(facts)}) ===")
        for f in facts:
            sph = f" | {f['sphere_id']}" if f["sphere_id"] else ""
            parts.append(f"- [{f['category']}{sph}] {f['fact_summary']}")
        parts.append("")

    cast = inputs.get("third_parties") or []
    if cast:
        cast_str = ", ".join(f"{c['name_or_alias']} ({c['verified_role']})" for c in cast[:40])
        parts.append(f"=== REGISTERED THIRD PARTIES (do not conflate with Subject) ===\n{cast_str}\n")

    return "\n".join(parts).strip()


def synthesize_subject_brief(
    inputs: Dict[str, Any],
    mode: str = "profiling",
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    max_tokens: int = 750,
) -> str:
    """Synthesize a compact Subject Master Brief via the configured summary model."""
    config = load_config()
    resolved_model = (model or str(config.get("summary_model", DEFAULT_SUMMARY_MODEL))).strip() or DEFAULT_SUMMARY_MODEL
    resolved_key = api_key or get_api_key(config)
    if not resolved_key:
        raise RuntimeError(f"OpenRouter API key missing in config; cannot call '{resolved_model}'.")

    system_prompt = _PROFILING_SYSTEM_PROMPT if mode == "profiling" else _FACTUAL_SYSTEM_PROMPT
    user_content = _format_synthesis_payload(inputs, mode)
    return call_summary_model(
        system_prompt=system_prompt,
        user_content=user_content,
        model=resolved_model,
        api_key=resolved_key,
        max_tokens=max_tokens,
    )


def _ensure_subject_entity(db_path: str, chat_id: str) -> str:
    conn = sqlite3.connect(db_path)
    try:
        participants = _fetch_participant_rows(conn, chat_id)
        if participants["subject"]:
            return str(participants["subject"]["entity_id"])
        inferred = get_chat_participants(conn, chat_id)
        subject_name = inferred.get("subject") or chat_id
    finally:
        conn.close()

    res = register_entity(
        db_path=db_path,
        chat_id=chat_id,
        name_or_alias=subject_name,
        verified_role="Chat Subject",
        confidence="verified",
    )
    return str(res["entity_id"])


def refresh_subject_brief(
    db_path: str,
    chat_id: str,
    stage: str = "manual",
    mode: str = "auto",
    min_new_facts: int = 0,
    force: bool = False,
    max_tokens: int = 750,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Refresh and persist the Subject Master Brief into chat_entities.notes when threshold passes."""
    conn = sqlite3.connect(db_path)
    try:
        meta = get_brief_metadata(conn, chat_id)
        current_facts = _count_facts(conn, chat_id)
        has_spheres = False
        if _table_exists(conn, "life_spheres_checklist"):
            cur = conn.cursor()
            cur.execute(
                "SELECT 1 FROM life_spheres_checklist WHERE chat_id = ? AND status = 'completed' LIMIT 1;",
                (chat_id,),
            )
            has_spheres = cur.fetchone() is not None
    finally:
        conn.close()

    prev_facts = int(meta.get("fact_count", 0))
    delta_facts = current_facts - prev_facts
    if not force and min_new_facts > 0 and delta_facts < min_new_facts:
        return {
            "status": "skipped",
            "chat_id": chat_id,
            "stage": stage,
            "delta_facts": delta_facts,
            "min_new_facts": min_new_facts,
            "current_facts": current_facts,
        }

    resolved_mode = mode if mode in ("profiling", "factual") else ("profiling" if has_spheres else "factual")
    subject_eid = _ensure_subject_entity(db_path, chat_id)
    inputs = collect_synthesis_inputs(db_path, chat_id)
    brief_text = synthesize_subject_brief(
        inputs=inputs,
        mode=resolved_mode,
        model=model,
        api_key=api_key,
        max_tokens=max_tokens,
    )

    now = datetime.now(timezone.utc).isoformat()
    version = int(meta.get("version", 0)) + 1
    new_meta = {
        "version": version,
        "stage": stage,
        "mode": resolved_mode,
        "fact_count": current_facts,
        "sphere_conclusions_count": len(inputs.get("sphere_conclusions") or []),
        "updated_at": now,
    }

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE chat_entities SET notes = ?, updated_at = ? WHERE chat_id = ? AND entity_id = ?;",
            (brief_text, now, chat_id, subject_eid),
        )
        conn.commit()
        save_brief_metadata(conn, chat_id, new_meta)
    finally:
        conn.close()

    return {
        "status": "refreshed",
        "chat_id": chat_id,
        "entity_id": subject_eid,
        "mode": resolved_mode,
        "stage": stage,
        "version": version,
        "fact_count": current_facts,
        "delta_facts": delta_facts,
        "brief_words": len(brief_text.split()),
        "notes": brief_text,
    }


def print_subject_brief(data: Dict[str, Any]) -> None:
    """Print compact Subject Master Brief + Primary Interlocutor/Dyad card."""
    meta = data.get("metadata") or {}
    ver = f"v{meta['version']} ({meta.get('stage', 'manual')}, {meta.get('mode', 'base')})" if meta.get("version") else "v1 (grounding)"
    print("=" * 80)
    print(f"🧭 SUBJECT MASTER BRIEF | Chat: {data['chat_id']} | {ver} | Facts in DB: {data.get('current_fact_count', 0)}")
    print("=" * 80)
    subj = data.get("subject")
    if subj:
        print(f"[Subject: {subj['name_or_alias']} | {subj['entity_id']}]")
        print((subj.get("notes") or subj.get("associated_descriptors") or "(No notes recorded)").strip())
    else:
        print("[Subject] Not registered yet in chat_entities. Run participant-grounder or --refresh-subject-brief.")

    inter = data.get("interlocutor")
    if inter:
        print("-" * 80)
        print(f"[Primary Interlocutor: {inter['name_or_alias']} | {inter['entity_id']}]")
        print((inter.get("notes") or inter.get("associated_descriptors") or "(No notes recorded)").strip())

    dyad = data.get("dyad")
    if dyad and (dyad.get("notes") or dyad.get("associated_descriptors")):
        print("-" * 80)
        print(f"[Interlocutor Dyad: {dyad['name_or_alias']}]")
        print((dyad.get("notes") or dyad.get("associated_descriptors") or "").strip())
    print("=" * 80)


def handle_subject_brief_action(args: Any, resolved_chat_id: Optional[str]) -> bool:
    """Handle --subject-brief and --refresh-subject-brief CLI flags."""
    if getattr(args, "refresh_subject_brief", False):
        if not resolved_chat_id:
            raise ValueError("Please specify chat using -C <chat_id> for --refresh-subject-brief.")
        res = refresh_subject_brief(
            db_path=args.db,
            chat_id=resolved_chat_id,
            stage=getattr(args, "stage", None) or "manual",
            mode=getattr(args, "brief_mode", "auto") or "auto",
            min_new_facts=int(getattr(args, "min_new_facts", 0) or 0),
            force=bool(getattr(args, "force_full", False)),
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif res["status"] == "skipped":
            print(f"[*] Subject Master Brief refresh skipped (delta={res['delta_facts']} < min_new_facts={res['min_new_facts']}).")
        else:
            print(
                f"[✓] Subject Master Brief refreshed ({res['mode']}, v{res['version']}, "
                f"{res['brief_words']} words, {res['fact_count']} facts) for '{res['chat_id']}'."
            )
        return True

    if getattr(args, "subject_brief", False):
        if not resolved_chat_id:
            raise ValueError("Please specify chat using -C <chat_id> for --subject-brief.")
        data = get_subject_brief_data(args.db, resolved_chat_id)
        if getattr(args, "json", False):
            print(json.dumps(data, indent=2, ensure_ascii=False))
        else:
            print_subject_brief(data)
        return True

    return False
