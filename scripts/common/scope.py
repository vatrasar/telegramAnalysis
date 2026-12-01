"""Shared chat_id and subject scoping helpers for multi-chat & multi-subject isolation."""

import re
import sqlite3
from typing import Dict, List, Optional, Tuple


def normalize_subject_slug(subject: Optional[str]) -> str:
    """Normalize a subject name into a safe lowercase slug (empty string if None/blank)."""
    if not subject or not str(subject).strip():
        return ""
    raw = str(subject).strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", raw).strip("_")
    return slug


def build_scoped_chat_key(chat_id: str, subject: Optional[str] = None) -> str:
    """Return '<chat_id>::<subject_slug>' if subject is non-empty, else '<chat_id>'."""
    slug = normalize_subject_slug(subject)
    if not slug:
        return chat_id
    suffix = f"::{slug}"
    if chat_id.lower().endswith(suffix):
        return chat_id
    return f"{chat_id}{suffix}"


def split_scoped_chat_key(scoped_key: str) -> Tuple[str, Optional[str]]:
    """Split '<chat_id>::<subject>' into (raw_chat_id, subject_or_none)."""
    if "::" in scoped_key:
        base, subj = scoped_key.split("::", 1)
        subj_clean = subj.strip()
        return base, (subj_clean if subj_clean else None)
    return scoped_key, None


def build_report_dir(chat_id: str, subject: Optional[str] = None) -> str:
    """Return subject-isolated sections directory path."""
    slug = normalize_subject_slug(subject)
    if is_all_chats_token(chat_id) and slug:
        return f"reports/subject_{slug}_sections"
    if slug:
        return f"reports/{chat_id}_{slug}_sections"
    return f"reports/{chat_id}_sections"


def build_report_file(chat_id: str, subject: Optional[str] = None) -> str:
    """Return subject-isolated final report markdown path."""
    slug = normalize_subject_slug(subject)
    if is_all_chats_token(chat_id) and slug:
        return f"reports/subject_{slug}_personality_analysis.md"
    if slug:
        return f"reports/{chat_id}_{slug}_personality_analysis.md"
    return f"reports/{chat_id}_personality_analysis.md"


def discover_chats_for_subject(conn: sqlite3.Connection, subject: str) -> List[str]:
    """Return sorted distinct raw chat_ids that have analyzed data for `subject`."""
    if not subject or not str(subject).strip():
        return []
    subj_lower = str(subject).strip().lower()
    slug = normalize_subject_slug(subject)
    cur = conn.cursor()
    found: set[str] = set()

    def _has_table(name: str) -> bool:
        cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?;", (name,))
        return cur.fetchone() is not None

    if _has_table("discovered_facts"):
        cur.execute(
            "SELECT DISTINCT chat_id FROM discovered_facts WHERE lower(coalesce(subject, '')) = ?;",
            (subj_lower,),
        )
        for (cid,) in cur.fetchall():
            if cid:
                found.add(str(cid))

    if slug:
        suffix_pat = f"%::{slug}"
        for tbl in ("life_spheres_checklist", "thread_audit_checklist"):
            if _has_table(tbl):
                cur.execute(f"SELECT DISTINCT chat_id FROM {tbl} WHERE lower(chat_id) LIKE ?;", (suffix_pat,))
                for (scoped_cid,) in cur.fetchall():
                    if scoped_cid:
                        raw_cid, _ = split_scoped_chat_key(str(scoped_cid))
                        if raw_cid:
                            found.add(raw_cid)

    return sorted(found)


def get_chat_labels(conn: sqlite3.Connection, chat_ids: List[str]) -> Dict[str, str]:
    """Build short clean display labels for chat_ids (deduplicated on collision)."""
    if not chat_ids:
        return {}
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chats';")
    has_chats = cur.fetchone() is not None
    raw_names: Dict[str, str] = {}
    if has_chats:
        placeholders = ",".join("?" for _ in chat_ids)
        cur.execute(
            f"SELECT chat_id, chat_name FROM chats WHERE chat_id IN ({placeholders});",
            list(chat_ids),
        )
        for cid, cname in cur.fetchall():
            raw_names[str(cid)] = str(cname or cid)

    labels: Dict[str, str] = {}
    counts: Dict[str, int] = {}
    cleaned_map: Dict[str, str] = {}
    for cid in chat_ids:
        base = raw_names.get(cid, cid).strip()
        for ch in ("[", "]", "|", "#"):
            base = base.replace(ch, "")
        base = " ".join(base.split())[:20].strip() or cid
        cleaned_map[cid] = base
        counts[base] = counts.get(base, 0) + 1

    for cid in chat_ids:
        lbl = cleaned_map[cid]
        labels[cid] = f"{lbl}_{cid}" if counts.get(lbl, 0) > 1 else lbl
    return labels


def is_all_chats_token(chat_arg: Optional[str]) -> bool:
    """Return True if caller explicitly passed 'all' to opt into cross-chat mode."""
    return bool(chat_arg and str(chat_arg).strip().lower() == "all")


def require_single_chat_or_all(
    db_path: str,
    chat_arg: Optional[str],
    allow_all: bool = False,
) -> Optional[str]:
    """Resolve chat_arg into exact chat_id (or None for explicit 'all' when allowed).

    Auto-resolves if the database contains exactly 1 chat.
    Raises ValueError if >= 2 chats exist and chat_arg is omitted or invalid.
    """
    if is_all_chats_token(chat_arg):
        if not allow_all:
            raise ValueError("Explicit 'all' is not permitted for this operation; specify -C <chat_id>.")
        return None

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='chats';")
        if cur.fetchone()[0] == 0:
            if chat_arg:
                return str(chat_arg).strip()
            return None

        cur.execute("SELECT chat_id, chat_name, total_messages FROM chats ORDER BY total_messages DESC;")
        chats = cur.fetchall()
    finally:
        conn.close()

    if not chat_arg:
        if len(chats) == 1:
            return str(chats[0][0])
        if len(chats) == 0:
            return None
        lines = "\n".join(f"  - {c[0]}: '{c[1]}' ({c[2]} msgs)" for c in chats)
        hint = " or -C all" if allow_all else ""
        raise ValueError(
            f"Multiple chats found in database. Specify target chat via -C <chat_id>{hint}:\n{lines}"
        )

    arg = str(chat_arg).strip()
    for cid, cname, _ in chats:
        if cid == arg:
            return cid
    for cid, cname, _ in chats:
        if cname.lower() == arg.lower():
            return cid
    sub_matches = [c for c in chats if arg.lower() in c[1].lower()]
    if len(sub_matches) == 1:
        return str(sub_matches[0][0])
    if len(sub_matches) > 1:
        lines = "\n".join(f"  - {c[0]}: '{c[1]}'" for c in sub_matches)
        raise ValueError(f"Ambiguous chat identifier '{arg}'. Matches:\n{lines}")

    lines = "\n".join(f"  - {c[0]}: '{c[1]}' ({c[2]} msgs)" for c in chats)
    raise ValueError(f"Chat '{arg}' not found in database. Available chats:\n{lines}")
