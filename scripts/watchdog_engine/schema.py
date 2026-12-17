"""SQLite schema, normalization helpers, and chain-context loaders for Watchdog v2."""

import json
import re
import sqlite3
import sys
from typing import Any, Dict, List, Optional

from query_engine.chain_context import get_chain_context

_PUNCT_EDGE_RE = re.compile(r'^[\s"\'`.,;:!?()\[\]{}<>]+|[\s"\'`.,;:!?()\[\]{}<>]+$')
_WS_RE = re.compile(r"\s+")


def connect_wal(db_path: str, timeout: float = 30.0) -> sqlite3.Connection:
    """Open SQLite connection with WAL mode and generous busy timeout."""
    conn = sqlite3.connect(db_path, timeout=timeout)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)};")
    return conn


def log_progress(msg: str) -> None:
    """Emit real-time progress line to stderr without polluting --json stdout."""
    sys.stderr.write(f"{msg}\n")
    sys.stderr.flush()


def ensure_watchdog_v2_tables(conn: sqlite3.Connection) -> None:
    """Create Watchdog v2 and thread-level disambiguation tables if missing."""
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS watchdog_scan_progress (
        chat_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        process_a_done INTEGER NOT NULL DEFAULT 0,
        process_b_done INTEGER NOT NULL DEFAULT 0,
        content_hash TEXT DEFAULT '',
        updated_at TEXT NOT NULL,
        PRIMARY KEY (chat_id, thread_id)
    );
    """)
    cur.execute("PRAGMA table_info(watchdog_scan_progress);")
    if "content_hash" not in {col[1] for col in cur.fetchall()}:
        cur.execute("ALTER TABLE watchdog_scan_progress ADD COLUMN content_hash TEXT DEFAULT '';")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS watchdog_preflight_cache (
        chat_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        gate_json TEXT DEFAULT '',
        extract_a_json TEXT DEFAULT '',
        verified_a_json TEXT DEFAULT '',
        verified_a_status TEXT DEFAULT '',
        updated_at TEXT NOT NULL,
        PRIMARY KEY (chat_id, thread_id)
    );
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS watchdog_extracted_people (
        person_id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL,
        name_or_alias TEXT NOT NULL,
        norm_key TEXT NOT NULL,
        role TEXT DEFAULT '',
        attributes_json TEXT DEFAULT '[]',
        first_thread_id TEXT DEFAULT '',
        seen_threads_json TEXT DEFAULT '[]',
        first_msg_id INTEGER,
        status TEXT NOT NULL DEFAULT 'raw',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """)
    cur.execute("PRAGMA table_info(watchdog_extracted_people);")
    wp_cols = {col[1] for col in cur.fetchall()}
    if "audit_status" not in wp_cols:
        cur.execute("ALTER TABLE watchdog_extracted_people ADD COLUMN audit_status TEXT NOT NULL DEFAULT 'pending';")
    if "system1_prob" not in wp_cols:
        cur.execute("ALTER TABLE watchdog_extracted_people ADD COLUMN system1_prob REAL;")
    if "aliases_json" not in wp_cols:
        cur.execute("ALTER TABLE watchdog_extracted_people ADD COLUMN aliases_json TEXT DEFAULT '[]';")
    if "possible_same_as_json" not in wp_cols:
        cur.execute("ALTER TABLE watchdog_extracted_people ADD COLUMN possible_same_as_json TEXT DEFAULT '[]';")
    if "quotes_json" not in wp_cols:
        cur.execute("ALTER TABLE watchdog_extracted_people ADD COLUMN quotes_json TEXT DEFAULT '[]';")
    if "needs_sync" not in wp_cols:
        cur.execute("ALTER TABLE watchdog_extracted_people ADD COLUMN needs_sync INTEGER NOT NULL DEFAULT 0;")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_watchdog_people_chat_norm "
        "ON watchdog_extracted_people(chat_id, norm_key);"
    )
    cur.execute("""
    CREATE TABLE IF NOT EXISTS watchdog_identifiers (
        chat_id TEXT NOT NULL,
        identifier_norm TEXT NOT NULL,
        display_label TEXT NOT NULL,
        kind TEXT DEFAULT 'descriptor',
        thread_ids_json TEXT DEFAULT '[]',
        raw_variants_json TEXT DEFAULT '[]',
        mention_count INTEGER NOT NULL DEFAULT 0,
        audit_status TEXT NOT NULL DEFAULT 'pending',
        updated_at TEXT NOT NULL,
        PRIMARY KEY (chat_id, identifier_norm)
    );
    """)
    cur.execute("PRAGMA table_info(watchdog_identifiers);")
    wi_cols = {col[1] for col in cur.fetchall()}
    if "raw_variants_json" not in wi_cols:
        cur.execute("ALTER TABLE watchdog_identifiers ADD COLUMN raw_variants_json TEXT DEFAULT '[]';")
    if "audit_status" not in wi_cols:
        cur.execute("ALTER TABLE watchdog_identifiers ADD COLUMN audit_status TEXT NOT NULL DEFAULT 'pending';")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS watchdog_attribute_evidence (
        evidence_id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL,
        person_norm_key TEXT NOT NULL,
        attribute_text TEXT NOT NULL,
        attribute_norm TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        msg_id INTEGER,
        source_stage TEXT NOT NULL DEFAULT 'process_a',
        audit_status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(chat_id, person_norm_key, attribute_norm, thread_id)
    );
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_watchdog_attr_ev_chat_status "
        "ON watchdog_attribute_evidence(chat_id, audit_status);"
    )
    cur.execute("PRAGMA table_info(watchdog_attribute_evidence);")
    wae_cols = {col[1] for col in cur.fetchall()}
    if "system1_prob" not in wae_cols:
        cur.execute("ALTER TABLE watchdog_attribute_evidence ADD COLUMN system1_prob REAL;")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS watchdog_identifier_evidence (
        evidence_id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL,
        identifier_norm TEXT NOT NULL,
        display_label TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        msg_id INTEGER,
        source_stage TEXT NOT NULL DEFAULT 'process_b',
        audit_status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(chat_id, identifier_norm, thread_id)
    );
    """)
    cur.execute("PRAGMA table_info(watchdog_identifier_evidence);")
    wie_cols = {col[1] for col in cur.fetchall()}
    if "system1_prob" not in wie_cols:
        cur.execute("ALTER TABLE watchdog_identifier_evidence ADD COLUMN system1_prob REAL;")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_watchdog_ident_ev_chat_status "
        "ON watchdog_identifier_evidence(chat_id, audit_status);"
    )
    cur.execute("""
    CREATE TABLE IF NOT EXISTS watchdog_escalations (
        escalation_id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL,
        process_type TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        trigger_scores_json TEXT DEFAULT '{}',
        known_people_snapshot TEXT DEFAULT '',
        attempt1_json TEXT DEFAULT '{}',
        attempt2_json DEFAULT '{}',
        failure_reasons_json TEXT DEFAULT '[]',
        resolution_notes TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        resolved_at TEXT,
        UNIQUE(chat_id, process_type, thread_id)
    );
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_watchdog_escalations_chat_status "
        "ON watchdog_escalations(chat_id, status);"
    )
    cur.execute("""
    CREATE TABLE IF NOT EXISTS thread_identifier_resolutions (
        resolution_id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        identifier TEXT NOT NULL,
        candidate_entity_ids_json TEXT DEFAULT '[]',
        status TEXT NOT NULL,
        resolved_entity_id TEXT,
        confidence REAL DEFAULT 0.0,
        resolved_by TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        updated_at TEXT NOT NULL,
        UNIQUE(chat_id, thread_id, identifier)
    );
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_thread_id_res_chat_thread "
        "ON thread_identifier_resolutions(chat_id, thread_id);"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_thread_id_res_chat_status "
        "ON thread_identifier_resolutions(chat_id, status);"
    )
    cur.execute("""
    CREATE TABLE IF NOT EXISTS entity_duplicate_flags (
        flag_id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL,
        entity_a TEXT NOT NULL,
        entity_b TEXT NOT NULL,
        reason TEXT NOT NULL,
        thread_id TEXT DEFAULT '',
        flagged_by TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending',
        resolved_at TEXT,
        created_at TEXT NOT NULL,
        UNIQUE(chat_id, entity_a, entity_b)
    );
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_entity_dup_flags_chat_status "
        "ON entity_duplicate_flags(chat_id, status);"
    )
    conn.commit()


def normalize_label(text: str) -> str:
    """Normalize a person name or identifier label while preserving Unicode letters."""
    cleaned = _PUNCT_EDGE_RE.sub("", str(text or "").strip())
    cleaned = _WS_RE.sub(" ", cleaned).strip().lower()
    return cleaned


def load_json_list(raw: Optional[str]) -> List[str]:
    """Safely parse a JSON string array into a list of non-empty strings."""
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip()]
    except Exception:
        pass
    return []


def merge_unique_str_list(existing: List[str], additions: List[str]) -> List[str]:
    """Merge string lists preserving order and case-insensitive uniqueness."""
    out: List[str] = []
    seen = set()
    for item in [*existing, *additions]:
        val = str(item or "").strip()
        if not val:
            continue
        key = val.lower()
        if key not in seen:
            seen.add(key)
            out.append(val)
    return out


def load_thread_messages(
    conn: sqlite3.Connection,
    chat_id: str,
    thread_id: str,
) -> List[Dict[str, Any]]:
    """Load ordered messages (id, date, sender, text) for a thread."""
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='messages';")
    if cur.fetchone()[0] == 0:
        return []
    cur.execute(
        "SELECT id, date, sender, text FROM messages "
        "WHERE chat_id = ? AND thread_id = ? "
        "ORDER BY timestamp ASC, id ASC;",
        (chat_id, thread_id),
    )
    return [
        {
            "id": int(mid),
            "date": str(dt or ""),
            "sender": str(snd or ""),
            "text": str(txt or ""),
        }
        for mid, dt, snd, txt in cur.fetchall()
    ]


def load_thread_with_chain_context(
    conn: sqlite3.Connection,
    thread_id: str,
    max_dialogue_chars: int = 16000,
) -> str:
    """Load [#msg_id] numbered dialogue_text plus multi-part chain summary context."""
    cur = conn.cursor()
    cur.execute(
        "SELECT chat_id, anchor_message_id, start_date, participants, dialogue_text "
        "FROM threads WHERE thread_id = ? LIMIT 1;",
        (thread_id,),
    )
    row = cur.fetchone()
    if not row:
        return ""
    chat_id, anchor_id, start_date, participants, dialogue_text = row
    chain_ctx = get_chain_context(conn, thread_id)
    parts: List[str] = [
        f"THREAD_ID: {thread_id}",
        f"START_DATE: {start_date or ''}",
        f"CHAT_PARTICIPANTS: {participants or ''}",
    ]
    if chain_ctx.get("is_multi_part"):
        part_count = int(chain_ctx.get("part_count", 1))
        part_idx = int(chain_ctx.get("part_index", 1))
        summary = (
            chain_ctx.get("summary_map")
            if part_count >= 4 and chain_ctx.get("summary_map")
            else chain_ctx.get("summary_short")
        )
        if summary:
            parts.append(
                f"MULTI-PART CHAIN CONTEXT (Part {part_idx}/{part_count} — background only, NOT verbatim evidence):\n"
                f"{str(summary).strip()[:3000]}"
            )
    msgs = load_thread_messages(conn, str(chat_id or ""), thread_id)
    if msgs:
        lines: List[str] = []
        msg_ids = {m["id"] for m in msgs}
        if anchor_id and int(anchor_id) not in msg_ids:
            cur.execute(
                "SELECT id, date, sender, text FROM messages WHERE chat_id = ? AND id = ? LIMIT 1;",
                (chat_id, int(anchor_id)),
            )
            arow = cur.fetchone()
            if arow:
                lines.append(f"[Anchor #{arow[0]} | {str(arow[1] or '')[:16]}] {arow[2]}: {arow[3]}")
                lines.append("----------------------------------------")
        for m in msgs:
            lines.append(f"[#{m['id']} | {m['date'][:16]}] {m['sender']}: {m['text']}")
        rendered_dialogue = "\n".join(lines)
    else:
        rendered_dialogue = str(dialogue_text or "")
    parts.append(f"THREAD DIALOGUE:\n{rendered_dialogue[:max_dialogue_chars]}")
    return "\n\n".join(parts)
