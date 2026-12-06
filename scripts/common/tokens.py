"""Conservative token estimation and budget-aware chunking for multi-part thread chains."""

import math
from typing import Any, Dict, List

DEFAULT_CHAIN_SUMMARY_TOKEN_BUDGET = 80_000


def estimate_tokens(text: str) -> int:
    """Estimate token count conservatively (~3 chars/token) for Polish/multilingual text."""
    if not text:
        return 0
    return int(math.ceil(len(text) / 3.0))


def _format_part_block(part: Dict[str, Any], seg_label: str = "") -> str:
    p_idx = part.get("part_index", 1)
    total = part.get("total_parts", 1)
    tid = part.get("thread_id", "")
    sdate = (part.get("start_date") or "")[:16]
    dtext = part.get("dialogue_text") or ""
    if seg_label:
        header = f"[PART {p_idx}/{total} ({seg_label}): {tid} | {sdate}]"
    else:
        header = f"[PART {p_idx}/{total}: {tid} | {sdate}]"
    return f"{header}\n{dtext}".strip()


def _split_oversized_part(part: Dict[str, Any], budget: int) -> List[Dict[str, Any]]:
    """Split a single part exceeding budget along newline/message boundaries."""
    dtext = part.get("dialogue_text") or ""
    lines = dtext.splitlines()
    if not lines:
        return [dict(part, formatted_text=_format_part_block(part))]

    raw_segments: List[str] = []
    cur_lines: List[str] = []
    cur_tok = 32  # reserve for header

    for line in lines:
        line_tok = estimate_tokens(line) + 1
        if line_tok > budget:
            # Hard-split an extraordinarily long single line by character budget
            if cur_lines:
                raw_segments.append("\n".join(cur_lines))
                cur_lines = []
                cur_tok = 32
            max_chars = max(300, (budget - 40) * 3)
            for i in range(0, len(line), max_chars):
                raw_segments.append(line[i:i + max_chars])
            continue

        if cur_lines and cur_tok + line_tok > budget:
            raw_segments.append("\n".join(cur_lines))
            cur_lines = [line]
            cur_tok = 32 + line_tok
        else:
            cur_lines.append(line)
            cur_tok += line_tok

    if cur_lines:
        raw_segments.append("\n".join(cur_lines))

    total_segs = len(raw_segments)
    out: List[Dict[str, Any]] = []
    for s_idx, seg_text in enumerate(raw_segments, 1):
        seg_part = dict(part)
        seg_part["dialogue_text"] = seg_text
        seg_part["segment_index"] = s_idx
        seg_part["segment_total"] = total_segs
        seg_part["formatted_text"] = _format_part_block(
            seg_part, seg_label=f"seg {s_idx}/{total_segs}"
        )
        out.append(seg_part)
    return out


def chunk_chain_parts(
    parts: List[Dict[str, Any]],
    max_tokens: int = DEFAULT_CHAIN_SUMMARY_TOKEN_BUDGET,
    reserved_tokens: int = 2000,
) -> List[List[Dict[str, Any]]]:
    """Pack ordered chain parts into chunks whose estimated tokens stay within max_tokens."""
    if not parts:
        return []

    budget = max(1000, max_tokens - reserved_tokens)
    total = len(parts)

    # Normalize parts and split any single part that exceeds budget
    normalized: List[Dict[str, Any]] = []
    for idx, p in enumerate(parts, 1):
        item = dict(p)
        item.setdefault("part_index", idx)
        item.setdefault("total_parts", total)
        formatted = _format_part_block(item)
        if estimate_tokens(formatted) > budget:
            normalized.extend(_split_oversized_part(item, budget))
        else:
            item["formatted_text"] = formatted
            normalized.append(item)

    chunks: List[List[Dict[str, Any]]] = []
    cur_chunk: List[Dict[str, Any]] = []
    cur_tokens = 0

    for item in normalized:
        item_tok = estimate_tokens(item["formatted_text"]) + 2
        if cur_chunk and cur_tokens + item_tok > budget:
            chunks.append(cur_chunk)
            cur_chunk = [item]
            cur_tokens = item_tok
        else:
            cur_chunk.append(item)
            cur_tokens += item_tok

    if cur_chunk:
        chunks.append(cur_chunk)

    return chunks
