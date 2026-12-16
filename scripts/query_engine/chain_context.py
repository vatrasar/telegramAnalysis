"""Non-imperative multi-part chain context lookup and display formatting."""

import sqlite3
from typing import Any, Dict, List, Optional

BATCH_SLM_NOTICE = "ℹ️ SLM context notes below are unverified (not evidence)."


def get_chain_context(conn: sqlite3.Connection, thread_id: str) -> Dict[str, Any]:
    """Resolve chain lineage (Part k/N) and whole-chain SLM summaries for a thread."""
    default_ctx: Dict[str, Any] = {
        "root_thread_id": thread_id,
        "part_ids": [thread_id],
        "part_index": 1,
        "part_count": 1,
        "is_multi_part": False,
        "summary_short": None,
        "summary_map": None,
    }
    if not thread_id:
        return default_ctx

    cur = conn.cursor()
    cur.execute("PRAGMA table_info(threads);")
    cols = {c[1] for c in cur.fetchall()}
    if "parent_thread_id" not in cols:
        return default_ctx

    # Walk up to root
    curr = thread_id
    visited = {curr}
    while True:
        cur.execute("SELECT parent_thread_id FROM threads WHERE thread_id = ?;", (curr,))
        row = cur.fetchone()
        if not row or not row[0] or row[0] in visited:
            break
        curr = row[0]
        visited.add(curr)
    root_tid = curr

    # Walk down from root
    part_ids: List[str] = [root_tid]
    seen_down = {root_tid}
    curr_p = root_tid
    while True:
        cur.execute(
            "SELECT thread_id FROM threads WHERE parent_thread_id = ? ORDER BY start_timestamp ASC, start_date ASC;",
            (curr_p,),
        )
        crow = cur.fetchone()
        if not crow or crow[0] in seen_down:
            break
        part_ids.append(crow[0])
        seen_down.add(crow[0])
        curr_p = crow[0]

    part_count = len(part_ids)
    is_multi = part_count > 1
    try:
        part_index = part_ids.index(thread_id) + 1
    except ValueError:
        part_index = 1

    summary_short: Optional[str] = None
    summary_map: Optional[str] = None
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_chain_summaries';")
    has_chain_tbl = cur.fetchone()[0] > 0
    if has_chain_tbl:
        if is_multi:
            cur.execute(
                "SELECT summary_short, summary_map FROM thread_chain_summaries WHERE root_thread_id = ?;",
                (root_tid,),
            )
            srow = cur.fetchone()
            if srow:
                summary_short = srow[0] or None
                summary_map = srow[1] or None
        if summary_short is None and summary_map is None:
            # Pruned/partial test DBs may drop root or sibling parts from `threads`;
            # recover full chain metadata from `thread_chain_summaries` if present.
            cur.execute("PRAGMA table_info(thread_chain_summaries);")
            cs_cols = {c[1] for c in cur.fetchall()}
            if {"root_thread_id", "part_count", "part_ids_json", "summary_short", "summary_map"}.issubset(cs_cols):
                cur.execute(
                    "SELECT root_thread_id, part_count, part_ids_json, summary_short, summary_map "
                    "FROM thread_chain_summaries "
                    "WHERE root_thread_id = ? OR part_ids_json LIKE ? LIMIT 1;",
                    (thread_id, f'%"{thread_id}"%'),
                )
                crow = cur.fetchone()
                if crow:
                    import json
                    try:
                        loaded_ids = json.loads(crow[2] or "[]")
                    except Exception:
                        loaded_ids = []
                    if isinstance(loaded_ids, list) and thread_id in loaded_ids and len(loaded_ids) > 1:
                        root_tid = str(crow[0] or root_tid)
                        part_ids = [str(x) for x in loaded_ids]
                        part_count = int(crow[1] or len(part_ids))
                        is_multi = part_count > 1
                        part_index = part_ids.index(thread_id) + 1
                        summary_short = crow[3] or None
                        summary_map = crow[4] or None

    return {
        "root_thread_id": root_tid,
        "part_ids": part_ids,
        "part_index": part_index,
        "part_count": part_count,
        "is_multi_part": is_multi,
        "summary_short": summary_short,
        "summary_map": summary_map,
    }


def format_part_badge(chain_ctx: Optional[Dict[str, Any]]) -> str:
    """Return 'Part k/N' badge for multi-part threads, else empty string."""
    if not chain_ctx or not chain_ctx.get("is_multi_part"):
        return ""
    return f"Part {chain_ctx['part_index']}/{chain_ctx['part_count']}"


def format_full_read_chain_footer(
    chain_ctx: Optional[Dict[str, Any]],
    chain_mode: str = "single",
) -> Optional[str]:
    """Format non-imperative chain context footer for full-read (-t) multi-part threads."""
    if not chain_ctx or not chain_ctx.get("is_multi_part") or chain_mode == "full":
        return None
    part_count = int(chain_ctx.get("part_count", 1))
    s_map = chain_ctx.get("summary_map")
    s_short = chain_ctx.get("summary_short")
    text = s_map if (part_count >= 4 and s_map) else s_short
    if not text:
        return None
    return f"🧭 SLM CHAIN CONTEXT (unverified; not evidence):\n   {text}"


def format_snippet_context_footer(
    chain_ctx: Optional[Dict[str, Any]],
    thread_summary_short: Optional[str],
    is_full_thread: bool,
    seen_chains: Optional[Dict[str, str]],
    current_tid: str,
) -> Optional[str]:
    """Format deduplicated non-imperative SLM context footer for snippet / auto-escalated reads."""
    is_multi = bool(chain_ctx and chain_ctx.get("is_multi_part"))

    if is_full_thread:
        if not is_multi:
            return None
        root_tid = chain_ctx["root_thread_id"]
        if seen_chains is not None and root_tid in seen_chains:
            first_tid = seen_chains[root_tid]
            return f"   ↳ Part {chain_ctx['part_index']}/{chain_ctx['part_count']} (chain context shown under {first_tid})"
        part_count = int(chain_ctx.get("part_count", 1))
        s_map = chain_ctx.get("summary_map")
        s_short = chain_ctx.get("summary_short")
        text = s_map if (part_count >= 4 and s_map) else s_short
        if not text:
            return None
        if seen_chains is not None:
            seen_chains[root_tid] = current_tid
        return f"   🧭 SLM CHAIN CONTEXT (unverified; not evidence):\n      {text}"

    # Trimmed snippet
    if is_multi:
        root_tid = chain_ctx["root_thread_id"]
        if seen_chains is not None and root_tid in seen_chains:
            first_tid = seen_chains[root_tid]
            return f"   ↳ Part {chain_ctx['part_index']}/{chain_ctx['part_count']} (chain context shown under {first_tid})"
        text = chain_ctx.get("summary_short") or thread_summary_short
        if not text:
            return None
        if seen_chains is not None:
            seen_chains[root_tid] = current_tid
        return f"   🧭 SLM CONTEXT (unverified): {text}"

    if thread_summary_short:
        return f"   🧭 SLM CONTEXT (unverified): {thread_summary_short}"
    return None


def attach_thread_context_fields(
    conn: sqlite3.Connection,
    thread_id: str,
    res: Dict[str, Any],
) -> Dict[str, Any]:
    """Attach chain_context and thread_triage.summary_short to an extraction snippet dict."""
    res["chain_context"] = get_chain_context(conn, thread_id)
    summary_short = None
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_triage';")
    if cur.fetchone()[0] > 0:
        cur.execute("SELECT summary_short FROM thread_triage WHERE thread_id = ?;", (thread_id,))
        row = cur.fetchone()
        if row and row[0]:
            summary_short = row[0]
    res["summary_short"] = summary_short
    return res


def has_batch_slm_context(data: Dict[str, Any]) -> bool:
    """Return True if any non-cache thread in an extraction batch has SLM context to display."""
    for info in data.get("threads", {}).values():
        if info.get("cache_hit"):
            continue
        ctx = info.get("chain_context")
        if ctx and ctx.get("is_multi_part") and (ctx.get("summary_short") or ctx.get("summary_map")):
            return True
        if not info.get("is_full_thread") and info.get("summary_short"):
            return True
    return False
