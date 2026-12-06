"""Multi-sphere prompt resolution, SQLite audit cache checks, and single-flight locks for `-ts`."""

import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from .inspected_threads import get_thread_audit_and_facts
from .thread_locks import try_acquire_lock, wait_for_thread_lock

VALID_SPHERES = ("A", "B", "C", "D", "E", "F")


def parse_sphere_letters(raw: Optional[str]) -> List[str]:
    """Parse comma/space-separated sphere tokens into sorted unique valid letters A-F."""
    if not raw:
        return []
    tokens = re.findall(r"\b([A-F])\b", str(raw).upper())
    # Also support compact forms like "ADE" or "A,D,E"
    if not tokens:
        tokens = [ch for ch in str(raw).upper() if ch in VALID_SPHERES]
    seen = set()
    ordered = []
    for letter in VALID_SPHERES:
        if letter in tokens and letter not in seen:
            seen.add(letter)
            ordered.append(letter)
    return ordered


def get_thread_triage_spheres(
    conn: sqlite3.Connection, chat_id: Optional[str], thread_id: str
) -> List[str]:
    """Read `thread_triage.covered_spheres` for `thread_id` if available."""
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_triage';")
    if cur.fetchone()[0] == 0:
        return []
    cur.execute("PRAGMA table_info(thread_triage);")
    cols = {row[1] for row in cur.fetchall()}
    if "covered_spheres" not in cols:
        return []

    if chat_id:
        cur.execute(
            "SELECT covered_spheres FROM thread_triage WHERE chat_id = ? AND thread_id = ? LIMIT 1;",
            (chat_id, thread_id),
        )
    else:
        cur.execute(
            "SELECT covered_spheres FROM thread_triage WHERE thread_id = ? LIMIT 1;",
            (thread_id,),
        )
    row = cur.fetchone()
    return parse_sphere_letters(row[0] if row else None)


def _merge_sphere_prompts(
    letters: List[str],
    prompts_map: Dict[str, str],
    default_prompt: str,
) -> str:
    """Combine sphere extraction instructions into a single SLM prompt."""
    parts = [f"- Sphere {s}: {prompts_map[s]}" for s in letters if s in prompts_map]
    if not parts:
        return default_prompt
    if len(parts) == 1:
        return prompts_map[letters[0]]
    return (
        "Extract all key verbatim quotes relevant to ANY of the following life spheres:\n"
        + "\n".join(parts)
    )


def resolve_sphere_targets_and_prompt(
    conn: sqlite3.Connection,
    chat_id: Optional[str],
    thread_id: str,
    sphere_arg: str,
    prompts_map: Dict[str, str],
    default_prompt: str,
) -> Tuple[List[str], str, str]:
    """Resolve target sphere letters, merged SLM prompt, and label for a thread."""
    raw = str(sphere_arg).upper().strip()
    if raw in ("AUTO", "ALL"):
        letters = get_thread_triage_spheres(conn, chat_id, thread_id)
        if not letters:
            return [], default_prompt, "Auto Spheres (general)"
        prompt = _merge_sphere_prompts(letters, prompts_map, default_prompt)
        return letters, prompt, f"Auto Spheres ({','.join(letters)})"

    letters = parse_sphere_letters(raw)
    if not letters:
        return [], default_prompt, f"Sphere {raw}"
    prompt = _merge_sphere_prompts(letters, prompts_map, default_prompt)
    if len(letters) == 1:
        return letters, prompt, f"Sphere {letters[0]}"
    return letters, prompt, f"Spheres {','.join(letters)}"


def is_thread_cached_for_spheres(
    audit: Optional[Dict[str, Any]],
    facts: List[Dict[str, Any]],
    target_spheres: List[str],
) -> bool:
    """Return True if `inspected_threads` already holds a full admissible audit."""
    if not audit:
        return False
    if (audit.get("coverage") or "full") != "full":
        return False

    if target_spheres:
        audited_spheres = set(parse_sphere_letters(audit.get("covered_spheres")))
        return all(s in audited_spheres for s in target_spheres)

    return bool((audit.get("findings_summary") or "").strip()) or bool(facts)


def _resolve_thread_chat_id(
    conn: sqlite3.Connection, chat_id: Optional[str], thread_id: str
) -> Optional[str]:
    if chat_id:
        return chat_id
    cur = conn.cursor()
    cur.execute("SELECT chat_id FROM threads WHERE thread_id = ? LIMIT 1;", (thread_id,))
    row = cur.fetchone()
    return row[0] if row else None


def check_snippet_cache_or_acquire_lock(
    db_path: str,
    conn: sqlite3.Connection,
    chat_id: Optional[str],
    thread_id: str,
    target_spheres: List[str],
    force: bool = False,
) -> Optional[Dict[str, Any]]:
    """Return cached audit payload if admissible, or acquire a single-flight read lock."""
    if force:
        return None
    resolved_cid = _resolve_thread_chat_id(conn, chat_id, thread_id)
    if not resolved_cid:
        return None

    audit, facts = get_thread_audit_and_facts(conn, resolved_cid, thread_id)
    if is_thread_cached_for_spheres(audit, facts, target_spheres):
        return {
            "thread_id": thread_id,
            "chat_id": resolved_cid,
            "cache_hit": True,
            "waited": False,
            "target_spheres": target_spheres,
            "audit": audit,
            "facts": facts,
            "total_messages": 0,
            "selected_messages": 0,
            "reduction_pct": 100,
            "formatted_snippet": "",
        }

    if not try_acquire_lock(db_path, resolved_cid, thread_id, holder="snippet_extractor"):
        waited = wait_for_thread_lock(db_path, resolved_cid, thread_id)
        audit, facts = get_thread_audit_and_facts(conn, resolved_cid, thread_id)
        if is_thread_cached_for_spheres(audit, facts, target_spheres):
            return {
                "thread_id": thread_id,
                "chat_id": resolved_cid,
                "cache_hit": True,
                "waited": waited,
                "target_spheres": target_spheres,
                "audit": audit,
                "facts": facts,
                "total_messages": 0,
                "selected_messages": 0,
                "reduction_pct": 100,
                "formatted_snippet": "",
            }
        try_acquire_lock(db_path, resolved_cid, thread_id, holder="snippet_extractor")

    return None
