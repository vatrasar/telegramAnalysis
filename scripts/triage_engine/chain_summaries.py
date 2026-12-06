"""Whole-chain SLM summarization with conservative 80k-token rolling chunking."""

import datetime
import json
import re
import sqlite3
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple

from common.config import load_config
from common.tokens import (
    DEFAULT_CHAIN_SUMMARY_TOKEN_BUDGET,
    chunk_chain_parts,
    estimate_tokens,
)
from triage_engine.schema import init_chain_summaries_table

_FACTUAL_SYSTEM_BASE = (
    "You are a strictly factual conversation indexer. Summarize ONLY concrete topics, "
    "named individuals, events, decisions, and explicit clarifications, corrections, or jokes/sarcasm. "
    "FORBIDDEN: psychological diagnoses, speculating about hidden motives, or emotional/relational labels "
    "not explicitly stated in the text. Do not use filler introductions."
)


def call_openrouter_chain_summary(
    prompt_text: str,
    system_prompt: str,
    model: str,
    api_key: str,
    max_tokens: int,
    max_retries: int = 5,
) -> str:
    """Call OpenRouter Chat Completions API for whole-chain summarization."""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Thread Chain Summarization",
    }
    payload = {
        "model": model.strip(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt_text},
        ],
        "temperature": 0.2,
        "max_tokens": int(max_tokens),
    }
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
            return resp_data["choices"][0]["message"]["content"].strip()
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(3.0 * (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Chain Summary API error {e.code}: {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.5 ** attempt)
                continue
            raise RuntimeError(f"OpenRouter Chain Summary request failed: {e}") from e
    raise RuntimeError("Max retries exceeded calling call_openrouter_chain_summary.")


def parse_short_and_map(raw_text: str) -> Tuple[str, str]:
    """Parse SHORT: and optional MAP: sections from model output."""
    text = (raw_text or "").strip()
    if not text:
        return "", ""

    map_match = re.search(r"(?:^|\n)\s*(?:\*{0,2})MAP\s*:(?:\*{0,2})\s*", text, flags=re.IGNORECASE)
    short_match = re.search(r"(?:^|\n)\s*(?:\*{0,2})SHORT\s*:(?:\*{0,2})\s*", text, flags=re.IGNORECASE)

    if map_match:
        short_start = short_match.end() if short_match and short_match.start() < map_match.start() else 0
        short_part = text[short_start:map_match.start()].strip()
        map_part = text[map_match.end():].strip()
        # Normalize multiline MAP into compact pipe-delimited string if needed
        map_part = re.sub(r"\s*\n+\s*", " | ", map_part).strip(" |")
        return short_part, map_part

    if short_match:
        return text[short_match.end():].strip(), ""

    return text, ""


def _build_system_prompt(need_map: bool, is_continuation: bool = False) -> str:
    if not need_map:
        if not is_continuation:
            return (
                f"{_FACTUAL_SYSTEM_BASE} "
                "Write a concise factual summary in 3 to 4 sentences (~110-140 tokens) with part "
                "references like (p1), (p2), (p3). Output plain text only (or prefixed with SHORT:)."
            )
        return (
            f"{_FACTUAL_SYSTEM_BASE} "
            "Update the factual summary to cover both the PREVIOUS CONTEXT and the new dialogue parts "
            "in 3 to 4 concise sentences (~110-140 tokens) preserving key part references (p1..pN). "
            "Prefix with SHORT:."
        )

    if not is_continuation:
        return (
            f"{_FACTUAL_SYSTEM_BASE}\n"
            "Output EXACTLY two labeled sections:\n"
            "SHORT: 3 to 4 concise factual sentences (~110-140 tokens) covering the whole chain with part references like (p1), (p4).\n"
            "MAP: Compact pipe-separated part-by-part index (`p1-p2: <named people, concrete events/reversals> | p3: ...`). "
            "Include specific names, decisions, and explicit corrections/jokes—never vague topic labels."
        )
    return (
        f"{_FACTUAL_SYSTEM_BASE}\n"
        "You are given PREVIOUS CONTEXT from earlier parts plus new dialogue parts.\n"
        "Output EXACTLY two labeled sections:\n"
        "SHORT: Updated 3 to 4 concise factual sentences (~110-140 tokens) covering BOTH previous context and the new parts.\n"
        "MAP: Pipe-separated index covering ONLY the NEW parts shown below (`pX: <named people, concrete events/reversals> | ...`). "
        "Do NOT repeat earlier parts already summarized in PREVIOUS CONTEXT."
    )


def summarize_chain(
    chain_parts: List[Dict[str, Any]],
    model: str,
    api_key: str,
    max_input_tokens: int = DEFAULT_CHAIN_SUMMARY_TOKEN_BUDGET,
    call_fn: Optional[Callable[[str, str, str, str, int], str]] = None,
) -> Dict[str, Any]:
    """Summarize a multi-part thread chain, using rolling chunking if > max_input_tokens."""
    if not chain_parts:
        return {"summary_short": "", "summary_map": "", "input_tokens_est": 0, "chunk_count": 0}

    invoker = call_fn or call_openrouter_chain_summary
    chunks = chunk_chain_parts(chain_parts, max_tokens=max_input_tokens, reserved_tokens=2000)
    total_tokens_est = sum(estimate_tokens(item["formatted_text"]) for ch in chunks for item in ch)
    need_map = len(chain_parts) >= 4

    running_short = ""
    map_segments: List[str] = []

    for idx, chunk in enumerate(chunks):
        chunk_text = "\n\n".join(item["formatted_text"] for item in chunk)
        distinct_parts = len({item.get("part_index") for item in chunk})
        dyn_max_tokens = 260 if not need_map else min(1000, 320 + 28 * max(1, distinct_parts))

        if idx == 0:
            sys_prompt = _build_system_prompt(need_map=need_map, is_continuation=False)
            user_prompt = chunk_text
        else:
            prev_end = max(item.get("part_index", 1) for item in chunks[idx - 1])
            sys_prompt = _build_system_prompt(need_map=need_map, is_continuation=True)
            user_prompt = f"[PREVIOUS CONTEXT (p1..p{prev_end}): {running_short}]\n\n{chunk_text}"

        raw_resp = invoker(user_prompt, sys_prompt, model, api_key, dyn_max_tokens)
        parsed_short, parsed_map = parse_short_and_map(raw_resp)
        if parsed_short:
            running_short = parsed_short
        if need_map and parsed_map:
            map_segments.append(parsed_map)

    return {
        "summary_short": running_short.strip(),
        "summary_map": " | ".join(seg for seg in map_segments if seg).strip() if need_map else "",
        "input_tokens_est": total_tokens_est,
        "chunk_count": len(chunks),
    }


def _qualifies_expr(tcols: set) -> str:
    parts = ["tr.salience_score >= 2.0", "tr.is_atypical = 1", "tr.interlocutor_surprised = 1"]
    for col in (
        "is_advice_seeking",
        "is_relational_conflict",
        "is_medical_or_grief_crisis",
        "is_bizarre_or_boundary_violation",
        "is_acute_vulnerability_or_breakdown",
        "mentions_third_party",
    ):
        if col in tcols:
            parts.append(f"tr.{col} = 1")
    if "emotional_peak" in tcols:
        parts.append("(tr.emotional_peak IS NOT NULL AND tr.emotional_peak != 'none')")
    return " OR ".join(parts)


def discover_qualifying_chains(
    conn: sqlite3.Connection,
    chat_id: Optional[str] = None,
    force: bool = False,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Build ordered multi-part chains where at least one part qualifies in thread_triage."""
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(threads)")
    thread_cols = {c[1] for c in cur.fetchall()}
    if "parent_thread_id" not in thread_cols:
        return []

    sql = """
    SELECT thread_id, chat_id, parent_thread_id, start_date, start_timestamp, dialogue_text
    FROM threads
    """
    params: List[Any] = []
    if chat_id:
        sql += " WHERE chat_id = ?"
        params.append(chat_id)
    sql += " ORDER BY start_timestamp ASC, start_date ASC"
    cur.execute(sql, params)
    rows = cur.fetchall()
    if not rows:
        return []

    by_tid: Dict[str, Dict[str, Any]] = {}
    children_by_parent: Dict[str, List[str]] = {}
    roots: List[str] = []
    for tid, cid, ptid, sdate, sts, dtext in rows:
        by_tid[tid] = {
            "thread_id": tid,
            "chat_id": cid,
            "parent_thread_id": ptid,
            "start_date": sdate or "",
            "start_timestamp": sts or 0,
            "dialogue_text": dtext or "",
        }
        if ptid:
            children_by_parent.setdefault(ptid, []).append(tid)
        else:
            roots.append(tid)

    cur.execute("PRAGMA table_info(thread_triage)")
    tcols = {c[1] for c in cur.fetchall()}
    qualifying_tids: set = set()
    if tcols:
        q_sql = f"SELECT tr.thread_id FROM thread_triage tr WHERE ({_qualifies_expr(tcols)})"
        q_params: List[Any] = []
        if chat_id:
            q_sql += " AND tr.chat_id = ?"
            q_params.append(chat_id)
        cur.execute(q_sql, q_params)
        qualifying_tids = {r[0] for r in cur.fetchall()}

    existing_roots: set = set()
    if not force:
        cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_chain_summaries';")
        if cur.fetchone()[0] > 0:
            cur.execute("SELECT root_thread_id FROM thread_chain_summaries")
            existing_roots = {r[0] for r in cur.fetchall()}

    chains: List[Dict[str, Any]] = []
    for root_tid in roots:
        if root_tid not in children_by_parent:
            continue
        ordered: List[Dict[str, Any]] = []
        curr: Optional[str] = root_tid
        visited = set()
        while curr and curr not in visited and curr in by_tid:
            visited.add(curr)
            ordered.append(by_tid[curr])
            kids = children_by_parent.get(curr, [])
            curr = kids[0] if kids else None

        if len(ordered) < 2:
            continue
        if not force and root_tid in existing_roots:
            continue
        if qualifying_tids and not any(p["thread_id"] in qualifying_tids for p in ordered):
            continue

        total_parts = len(ordered)
        formatted_parts = [
            {
                "part_index": idx,
                "total_parts": total_parts,
                "thread_id": p["thread_id"],
                "start_date": p["start_date"],
                "dialogue_text": p["dialogue_text"],
            }
            for idx, p in enumerate(ordered, 1)
        ]
        chains.append({
            "root_thread_id": root_tid,
            "chat_id": ordered[0]["chat_id"],
            "part_count": total_parts,
            "part_ids": [p["thread_id"] for p in ordered],
            "parts": formatted_parts,
        })

    if limit:
        chains = chains[:int(limit)]
    return chains


def run_chain_enrichment(
    db_path: str,
    limit: Optional[int] = None,
    force: bool = False,
    concurrency_override: Optional[int] = None,
    chat_id: Optional[str] = None,
) -> int:
    """Generate whole-chain SLM summaries for qualifying multi-part threads."""
    config = load_config()
    api_key = str(config.get("api_key") or "").strip()
    if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key:
        print("[ERROR] OpenRouter API key missing in config/embeddings_config.json")
        return 2

    summary_model = str(config.get("summary_model") or "").strip()
    if not summary_model:
        print("[ERROR] Missing summary_model in config/embeddings_config.json")
        return 2

    concurrency = concurrency_override or int(config.get("concurrency", 4))
    conn = sqlite3.connect(db_path)
    init_chain_summaries_table(conn)
    chains = discover_qualifying_chains(conn, chat_id=chat_id, force=force, limit=limit)

    if not chains:
        print("[✓] All qualifying multi-part chains already have chain summaries.")
        conn.close()
        return 0

    print(f"[*] Generating Whole-Chain Summaries for {len(chains)} multi-part chains (Model: {summary_model})...")
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    cur = conn.cursor()

    def _process(chain: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        res = summarize_chain(chain["parts"], model=summary_model, api_key=api_key)
        return chain, res

    completed = 0
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        future_map = {executor.submit(_process, c): c["root_thread_id"] for c in chains}
        for fut in as_completed(future_map):
            chain, res = fut.result()
            cur.execute(
                """
                INSERT OR REPLACE INTO thread_chain_summaries
                (root_thread_id, chat_id, part_count, part_ids_json, input_tokens_est,
                 chunk_count, summary_short, summary_map, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    chain["root_thread_id"],
                    chain["chat_id"],
                    chain["part_count"],
                    json.dumps(chain["part_ids"]),
                    res["input_tokens_est"],
                    res["chunk_count"],
                    res["summary_short"],
                    res["summary_map"],
                    now_iso,
                ),
            )
            conn.commit()
            completed += 1
            print(
                f"[{completed}/{len(chains)}] Chain {chain['root_thread_id']} "
                f"({chain['part_count']} parts, ~{res['input_tokens_est']} tok, {res['chunk_count']} chunk(s))"
            )

    conn.close()
    print(f"[✓] Successfully generated {completed} whole-chain summaries.")
    return 0
