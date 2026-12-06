"""Text formatting and duration utilities for query output."""

import math
import re
from typing import Optional, Any, List, Dict, Set, Tuple

SAFE_MESSAGE_CHAR_LIMIT = 1500


def format_duration(seconds: int) -> str:
    """Format seconds into human-readable string (days, hours, minutes)."""
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    rem_min = minutes % 60
    if hours < 24:
        return f"{hours}h {rem_min}m"
    days = hours // 24
    rem_hours = hours % 24
    return f"{days}d {rem_hours}h"


def format_message_text(
    text: Optional[str],
    msg_id: Optional[Any] = None,
    max_chars: int = SAFE_MESSAGE_CHAR_LIMIT
) -> str:
    """Safely format single message text with per-message truncation guard.

    Protects LLM context from being flooded by individual outlier messages (pasted texts,
    long forwardings, or articles) without restricting normal multi-message dialogue flow.
    """
    if not text:
        return ""
    if len(text) <= max_chars:
        return text

    total_parts = math.ceil(len(text) / max_chars)
    # Attempt word boundary break within the last 100 characters before limit
    trunc_point = max_chars
    last_space = text[:max_chars].rfind(" ")
    last_newline = text[:max_chars].rfind("\n")
    best_break = max(last_space, last_newline)
    if best_break > max_chars - 100:
        trunc_point = best_break

    truncated_content = text[:trunc_point].rstrip()
    id_arg = str(msg_id) if msg_id is not None else "<msg_id>"
    warning_notice = (
        f"\n\n... [⚠️ WIADOMOŚĆ UCIĘTA: Wyświetlono {len(truncated_content)} z {len(text)} znaków (Część 1/{total_parts}).\n"
        f"    Aby przeczytać pełną treść lub kolejne części, użyj:\n"
        f"    python3 .agents/scripts/query_chat.py -m {id_arg} --part 2 (lub --all)]"
    )
    return truncated_content + warning_notice


def format_snippet_messages(messages: List[Dict[str, Any]]) -> str:
    """Format a contiguous list of messages into an inspection snippet."""
    lines = []
    for m in messages:
        raw_date = str(m.get("date", ""))
        date_str = raw_date[:16].replace("T", " ") if len(raw_date) >= 16 else raw_date
        reply_prefix = f"[Reply to #{m['reply_to_id']}] " if m.get("reply_to_id") else ""
        txt = str(m.get("text", "")).strip() if m.get("text") else "<empty>"
        lines.append(f"[#{m['id']} | {date_str}] {m.get('sender', 'Unknown')}: {reply_prefix}{txt}")
    return "\n".join(lines)


DEFAULT_QUOTE_DISPLAY_CHARS = 400
_LEADING_ANCHOR_RE = re.compile(r"^\s*\[#?\d+(?:\s*\|\s*[^\]]*)?\]\s*")


def strip_leading_quote_anchor(text: str) -> str:
    """Strip a duplicated leading [#ID | ...] prefix from a verbatim quote if present."""
    raw = (text or "").strip()
    if not raw:
        return ""
    stripped = _LEADING_ANCHOR_RE.sub("", raw, count=1).strip()
    return stripped or raw


def format_discovered_quote_line(
    q: Dict[str, Any],
    seen_quotes: Set[Tuple[int, str]],
    max_chars: int = DEFAULT_QUOTE_DISPLAY_CHARS,
) -> str:
    """Format a discovered-fact quote line with anchor dedup, 400-char limit, and repeat collapse."""
    role_tag = f"[{q['evidence_role']}] " if q.get("evidence_role") else ""
    msg_id = int(q.get("msg_id") or 0)
    anchor = f"[#{msg_id}]"
    cleaned = strip_leading_quote_anchor(q.get("verbatim_quote") or "")
    if msg_id > 0:
        key = (msg_id, cleaned)
        if key in seen_quotes:
            return f"    ↳ {role_tag}{anchor} (same quote as above — see #{msg_id})"
        seen_quotes.add(key)
    if len(cleaned) > max_chars:
        suffix = f"... [truncated; full: -m {msg_id}]" if msg_id > 0 else "... [truncated]"
        display_text = f"{cleaned[:max_chars].rstrip()}{suffix}"
    else:
        display_text = cleaned
    return f"    ↳ {role_tag}{anchor} {display_text}"

