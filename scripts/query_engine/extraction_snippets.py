"""Extraction-driven thread snippet resolution and ASCII output formatting.

Uses task-specific extraction (configured via extraction_model, e.g. qwen/qwen4-35b-a3b) to locate key psychological facts,
quotes, and anomalies, then anchors them in SQLite to generate contextual windowed snippets.
"""

import sys
import json
import time
import urllib.request
import urllib.error
from typing import List, Dict, Any, Optional
import sqlite3

from common.config import load_config, get_api_key
from common.spheres import get_sphere_extraction_prompts
from .formatters import format_snippet_messages
from .thread_resolver import resolve_canonical_thread_id
from .reply_context import fetch_missing_reply_parents, resolve_in_memory_reply_parents, format_missing_reply_parents_block
from .extraction_cache import resolve_sphere_targets_and_prompt, check_snippet_cache_or_acquire_lock
from .chain_context import BATCH_SLM_NOTICE, attach_thread_context_fields, format_part_badge, format_snippet_context_footer, has_batch_slm_context
from watchdog_engine.thread_annotations import get_thread_resolutions, format_thread_entity_header

SHORT_THREAD_THRESHOLD: int = 15
DEFAULT_WINDOW_RADIUS: int = 4
MAX_COVERAGE_RATIO: float = 0.70

SPHERE_EXTRACTION_PROMPTS: Dict[str, str] = get_sphere_extraction_prompts()

ANOMALY_EXTRACTION_PROMPT: str = (
    "Extract key verbatim quotes demonstrating psychological anomalies, acute vulnerability, "
    "emotional breakdowns, intense guilt, boundary violations, or interpersonal crises."
)

DEFAULT_EXTRACTION_PROMPT: str = (
    "Extract key verbatim quotes reflecting significant psychological dynamics, personal stances, "
    "emotional peaks, biographical milestones, or relational interactions."
)


def get_thread_messages(conn: sqlite3.Connection, thread_id: str) -> List[Dict[str, Any]]:
    """Retrieve chronologically ordered messages for a thread."""
    cur = conn.cursor()
    cur.execute("""
        SELECT id, date, sender, text, reply_to_id, chat_id
        FROM messages
        WHERE thread_id = ?
        ORDER BY id ASC;
    """, (thread_id,))
    rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "date": r[1] or "",
            "sender": r[2] or "Unknown",
            "text": r[3] or "",
            "reply_to_id": r[4],
            "chat_id": r[5],
        }
        for r in rows
    ]


def call_scaledown_extraction(
    dialogue_text: str,
    focus_prompt: str,
    config: Optional[Dict[str, Any]] = None,
    max_retries: int = 3
) -> List[Dict[str, Any]]:
    """Query OpenRouter extraction model with a strict JSON schema for quotes and facts."""
    if config is None:
        config = load_config()

    api_key = get_api_key(config)
    if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key:
        return []

    model = str(config.get("extraction_model") or "").strip()
    if not model:
        raise ValueError("Missing extraction_model in config/embeddings_config.json")
    endpoint = "https://openrouter.ai/api/v1/chat/completions"

    schema = {
        "type": "object",
        "properties": {
            "quotes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "verbatim_quote": {"type": "string"},
                        "speaker": {"type": "string"},
                        "fact_summary": {"type": "string"}
                    },
                    "required": ["verbatim_quote", "speaker", "fact_summary"]
                }
            }
        },
        "required": ["quotes"]
    }

    sys_prompt = (
        f"You are a forensic conversational extraction model. {focus_prompt}\n"
        'Respond ONLY as JSON: {"quotes": [{"verbatim_quote": "...", "speaker": "...", "fact_summary": "..."}]}. '
        'If no relevant quotes exist, return {"quotes": []}.'
    )
    payload: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {
                "role": "user",
                "content": f"Extract relevant quotes and facts from this dialogue:\n\n{dialogue_text}"
            }
        ],
        "temperature": 0.0,
        "max_tokens": 1800,
    }
    if "extract" in model.lower():
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "extract_quotes",
                "strict": True,
                "schema": schema
            }
        }
    else:
        payload["reasoning"] = {"enabled": False}
        payload["response_format"] = {"type": "json_object"}

    data_bytes = json.dumps(payload).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Thread Extraction Snippets"
    }

    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(endpoint, data=data_bytes, headers=headers)
            with urllib.request.urlopen(req, timeout=45) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
                choices = resp_data.get("choices", [])
                if not choices:
                    return []
                raw_content = (choices[0].get("message", {}).get("content") or "{}").strip()
                if raw_content.startswith("```"):
                    parts = raw_content.split("```")
                    if len(parts) >= 2:
                        raw_content = parts[1].strip()
                        if raw_content.lower().startswith("json"):
                            raw_content = raw_content[4:].strip()
                parsed = json.loads(raw_content)
                if isinstance(parsed, dict):
                    if "structured_result" in parsed:
                        sr = parsed["structured_result"]
                        if isinstance(sr, str):
                            sr = json.loads(sr)
                        return sr.get("quotes", []) if isinstance(sr, dict) else []
                    return parsed.get("quotes", [])
                return []
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < max_retries - 1:
                time.sleep(2.0 * (attempt + 1))
                continue
            print(f"[!] Warning: Extraction API call failed (HTTP {exc.code}): {exc}", file=sys.stderr)
            return []
        except Exception as exc:
            if attempt < max_retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            print(f"[!] Warning: Extraction API call error: {exc}", file=sys.stderr)
            return []
    return []


def _attach_extraction_parents(
    result: Dict[str, Any],
    all_messages: List[Dict[str, Any]],
    selected_msgs: List[Dict[str, Any]],
    conn: Optional[sqlite3.Connection] = None,
    chat_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve missing reply parents and prepend them to formatted_snippet when present."""
    if conn is not None:
        parents = fetch_missing_reply_parents(conn, chat_id, selected_msgs)
    else:
        parents = resolve_in_memory_reply_parents(all_messages, selected_msgs)

    result["referenced_parents"] = parents
    if parents:
        header = format_missing_reply_parents_block(parents, indent="  ")
        result["formatted_snippet"] = f"{header}\n{result['formatted_snippet']}"
    return result


def build_extraction_snippet_from_quotes(
    messages: List[Dict[str, Any]],
    extracted_quotes: List[Dict[str, Any]],
    window_radius: int = DEFAULT_WINDOW_RADIUS,
    max_coverage_ratio: float = MAX_COVERAGE_RATIO,
    conn: Optional[sqlite3.Connection] = None,
    chat_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Anchor extracted quotes in messages and construct windowed snippet clusters."""
    total_msgs = len(messages)
    if total_msgs == 0:
        return {
            "is_full_thread": False,
            "total_messages": 0,
            "selected_messages": 0,
            "reduction_pct": 0,
            "formatted_snippet": "No messages found.",
            "verified_quotes": [],
            "referenced_parents": [],
        }

    # If thread is short, return continuous dialogue
    if total_msgs <= SHORT_THREAD_THRESHOLD:
        return _attach_extraction_parents({
            "is_full_thread": True,
            "total_messages": total_msgs,
            "selected_messages": total_msgs,
            "reduction_pct": 0,
            "formatted_snippet": format_snippet_messages(messages),
            "verified_quotes": [],
        }, messages, messages, conn=conn, chat_id=chat_id)

    # Match quotes to exact message indices in SQLite messages
    matched_indices: List[int] = []
    verified_quotes: List[Dict[str, Any]] = []

    for q in extracted_quotes:
        raw_q = str(q.get("verbatim_quote", "")).strip()
        if not raw_q:
            continue
        q_lower = raw_q.lower()
        for idx, m in enumerate(messages):
            m_text_lower = m["text"].lower()
            if q_lower in m_text_lower or (len(m_text_lower) >= 15 and m_text_lower in q_lower):
                matched_indices.append(idx)
                verified_quotes.append({
                    "message_id": m["id"],
                    "date": m["date"],
                    "sender": m["sender"],
                    "verbatim_quote": raw_q,
                    "fact_summary": q.get("fact_summary", "")
                })
                break

    if not matched_indices:
        # Fallback to middle window or short excerpt if no quotes matched
        mid = total_msgs // 2
        s = max(0, mid - window_radius)
        e = min(total_msgs - 1, mid + window_radius)
        sel_msgs = messages[s:e+1]
        return _attach_extraction_parents({
            "is_full_thread": False,
            "total_messages": total_msgs,
            "selected_messages": len(sel_msgs),
            "reduction_pct": round(100.0 * (1.0 - (len(sel_msgs) / total_msgs))),
            "formatted_snippet": format_snippet_messages(sel_msgs),
            "verified_quotes": [],
        }, messages, sel_msgs, conn=conn, chat_id=chat_id)

    # Build and merge clusters around matched indices
    matched_indices = sorted(set(matched_indices))
    clusters: List[List[int]] = []
    for idx in matched_indices:
        start = max(0, idx - window_radius)
        end = min(total_msgs - 1, idx + window_radius)
        if clusters and clusters[-1][1] >= start - 1:
            clusters[-1][1] = max(clusters[-1][1], end)
        else:
            clusters.append([start, end])

    total_selected = sum(e - s + 1 for s, e in clusters)

    # If clusters cover >= 70% of the thread, provide full thread
    if total_selected >= max_coverage_ratio * total_msgs:
        return _attach_extraction_parents({
            "is_full_thread": True,
            "total_messages": total_msgs,
            "selected_messages": total_msgs,
            "reduction_pct": 0,
            "formatted_snippet": format_snippet_messages(messages),
            "verified_quotes": verified_quotes,
        }, messages, messages, conn=conn, chat_id=chat_id)

    out_parts: List[str] = []
    selected_msgs: List[Dict[str, Any]] = []
    for i, (s, e) in enumerate(clusters):
        if i > 0:
            omitted = s - clusters[i-1][1] - 1
            if omitted > 0:
                out_parts.append(f"   ... [{omitted} messages omitted] ...")
        chunk = messages[s:e+1]
        selected_msgs.extend(chunk)
        out_parts.append(format_snippet_messages(chunk))

    reduction = round(100.0 * (1.0 - (total_selected / total_msgs)))
    return _attach_extraction_parents({
        "is_full_thread": False,
        "total_messages": total_msgs,
        "selected_messages": total_selected,
        "reduction_pct": reduction,
        "formatted_snippet": "\n".join(out_parts),
        "verified_quotes": verified_quotes,
    }, messages, selected_msgs, conn=conn, chat_id=chat_id)


def resolve_single_thread_extraction_snippet(
    conn: sqlite3.Connection,
    thread_id: str,
    focus_prompt: str,
    window_radius: int = DEFAULT_WINDOW_RADIUS,
    config: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Fetch messages, invoke extraction model, and build snippet for one thread."""
    messages = get_thread_messages(conn, thread_id)
    if not messages:
        return {
            "thread_id": thread_id,
            "error": "thread_not_found_or_empty",
            "total_messages": 0,
            "selected_messages": 0,
            "formatted_snippet": f"[!] Thread '{thread_id}' not found or has no messages."
        }

    msg_chat_id = messages[0].get("chat_id")
    if len(messages) <= SHORT_THREAD_THRESHOLD:
        res = build_extraction_snippet_from_quotes(messages, [], window_radius=window_radius, conn=conn, chat_id=msg_chat_id)
        res["thread_id"] = thread_id
        return attach_thread_context_fields(conn, thread_id, res)

    dialogue_lines = []
    for m in messages:
        reply_prefix = f"[Reply to #{m['reply_to_id']}] " if m.get("reply_to_id") else ""
        dialogue_lines.append(f"[#{m['id']} | {m['date']}] {m['sender']}: {reply_prefix}{m['text']}")
    dialogue_text = "\n".join(dialogue_lines)

    extracted_quotes = call_scaledown_extraction(dialogue_text, focus_prompt, config)
    res = build_extraction_snippet_from_quotes(messages, extracted_quotes, window_radius=window_radius, conn=conn, chat_id=msg_chat_id)
    res["thread_id"] = thread_id
    return attach_thread_context_fields(conn, thread_id, res)


def run_extraction_thread_snippets(
    db_path: str,
    thread_ids: List[str],
    sphere: Optional[str] = None,
    query: Optional[str] = None,
    is_anomaly: bool = False,
    chat_id: Optional[str] = None,
    window: int = DEFAULT_WINDOW_RADIUS,
    config: Optional[Dict[str, Any]] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Execute extraction snippets across a list of thread IDs."""
    if not thread_ids:
        return {"error": "no_threads_specified", "threads": {}}

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    canonical_tids: List[str] = []
    for tid in thread_ids:
        res = resolve_canonical_thread_id(cur, tid, chat_id)
        if res:
            canonical_tids.append(res)

    if not canonical_tids:
        conn.close()
        return {"error": "no_valid_threads_found", "threads": {}}

    if sphere:
        s_upper = sphere.upper().strip()
        focus_label = "Auto Spheres" if s_upper in ("AUTO", "ALL") else f"Sphere {s_upper}"
    elif is_anomaly:
        focus_prompt = ANOMALY_EXTRACTION_PROMPT
        focus_label = "Psychological Anomalies / Crises"
    elif query:
        focus_prompt = f"Extract key verbatim quotes directly relevant to the topic: {query}"
        focus_label = f"Query: {query}"
    else:
        focus_prompt = DEFAULT_EXTRACTION_PROMPT
        focus_label = "General Salience & Dynamics"

    results: Dict[str, Any] = {}
    for c_tid in canonical_tids:
        target_spheres: List[str] = []
        thread_prompt = focus_prompt if not sphere else DEFAULT_EXTRACTION_PROMPT
        if sphere:
            target_spheres, thread_prompt, _ = resolve_sphere_targets_and_prompt(
                conn, chat_id, c_tid, sphere, SPHERE_EXTRACTION_PROMPTS, DEFAULT_EXTRACTION_PROMPT
            )

        cached = check_snippet_cache_or_acquire_lock(
            db_path, conn, chat_id, c_tid, target_spheres, force=force
        )
        if cached is not None:
            results[c_tid] = cached
            continue

        snip_info = resolve_single_thread_extraction_snippet(
            conn=conn,
            thread_id=c_tid,
            focus_prompt=thread_prompt,
            window_radius=window,
            config=config
        )
        if target_spheres:
            snip_info["target_spheres"] = target_spheres
        snip_info["thread_resolutions"] = get_thread_resolutions(conn, chat_id, c_tid)
        results[c_tid] = snip_info

    conn.close()

    total_orig = sum(info.get("total_messages", 0) for info in results.values())
    total_sel = sum(info.get("selected_messages", 0) for info in results.values())
    overall_reduction = round(100.0 * (1.0 - (total_sel / total_orig))) if total_orig > 0 else 0

    return {
        "focus": focus_label,
        "total_threads": len(canonical_tids),
        "total_messages": total_orig,
        "selected_messages": total_sel,
        "overall_reduction_pct": overall_reduction,
        "threads": results
    }


def print_extraction_thread_snippets(data: Dict[str, Any]) -> None:
    """Format and print extraction snippets to terminal."""
    if "error" in data:
        print(f"\n[!] Snippet Extraction Error: {data['error']}")
        return

    focus = data.get("focus", "Extraction")
    t_count = data.get("total_threads", 0)
    orig_m = data.get("total_messages", 0)
    sel_m = data.get("selected_messages", 0)
    red_pct = data.get("overall_reduction_pct", 0)

    print("\n" + "=" * 80)
    print(f"🎯 EXTRACTION SNIPPETS BATCH [{focus}]")
    print(f"   Threads: {t_count} | Selected Messages: {sel_m} / {orig_m} ({red_pct}% context reduction)")
    if has_batch_slm_context(data):
        print(f"   {BATCH_SLM_NOTICE}")
    print("=" * 80)

    seen_chains: Dict[str, str] = {}
    for tid, info in data.get("threads", {}).items():
        spheres_tag = f" [Target Spheres: {', '.join(info['target_spheres'])}]" if info.get("target_spheres") else ""
        if info.get("cache_hit"):
            waited_str = " (after waiting for concurrent auditor)" if info.get("waited") else ""
            audit = info.get("audit") or {}
            facts = info.get("facts") or []
            print(f"\n--- [THREAD: {tid}]{spheres_tag} (CACHE HIT{waited_str}) ---")
            if audit.get("findings_summary"):
                print(f"  💡 Cached Audit ({audit.get('coverage', 'full')}): {audit['findings_summary']}")
            for f in facts:
                print(f"     • Fact #{f.get('fact_id')} [{f.get('sphere_letter') or '-'}]: {f.get('fact_summary')}")
            continue

        t_tot = info.get("total_messages", 0)
        t_sel = info.get("selected_messages", 0)
        t_red = info.get("reduction_pct", 0)
        is_full = info.get("is_full_thread", False)
        mode_str = "Full Thread" if is_full else f"Snippets ({t_red}% reduced)"
        badge = format_part_badge(info.get("chain_context"))
        part_tag = f" | {badge}" if badge else ""

        print(f"\n--- [THREAD: {tid}]{spheres_tag} ({t_sel}/{t_tot} msgs | {mode_str}{part_tag}) ---")
        ent_hdr = format_thread_entity_header(info.get("thread_resolutions"), indent="  ")
        if ent_hdr:
            print(ent_hdr)
        quotes = info.get("verified_quotes", [])
        if quotes:
            print("  📌 Key Extracted Quotes:")
            for q in quotes:
                print(f"     • [#{q['message_id']} | {q['date']}] {q['sender']}: \"{q['verbatim_quote']}\"")

        print("\n" + info.get("formatted_snippet", ""))
        footer = format_snippet_context_footer(
            info.get("chain_context"),
            info.get("summary_short"),
            is_full_thread=is_full,
            seen_chains=seen_chains,
            current_tid=tid,
        )
        if footer:
            print(f"\n{footer}")
    print("\n" + "=" * 80)
