#!/usr/bin/env python3
"""
Adaptive Portrait Context Builder for Stage 6 (`portrait-prompter`).

Prepares a compact, high-signal context bundle from SQLite `discovered_facts`
and drafted Stage 6 report sections:
- If total facts F <= threshold (default 100): outputs all fact summaries directly
  alongside core synthesis anchors (07_matrix.md, 01_dossier.md header).
- If F > threshold: summarizes each drafted chapter using `scaledown/summarize`
  with a strict output token cap, while always preserving 07_matrix.md,
  01_dossier.md header, and any `appearance` facts verbatim.
"""

import os
import sys
import json
import time
import sqlite3
import argparse
import urllib.request
import urllib.error
from typing import List, Dict, Any, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from common.config import load_config, get_api_key, get_workspace_root
from common.scope import build_report_dir, discover_chats_for_subject, is_all_chats_token
from assemble_report import find_section_files


def resolve_db_path(override_path: Optional[str] = None) -> str:
    """Resolve SQLite database path in workspace root or current directory."""
    if override_path:
        return override_path
    root = get_workspace_root()
    cand = os.path.join(root, "chat.db")
    if os.path.exists(cand):
        return cand
    if os.path.exists("chat.db"):
        return "chat.db"
    return cand


def fetch_facts_summary(
    conn: sqlite3.Connection,
    chat_id: str,
    subject: Optional[str] = None,
) -> Tuple[int, List[Dict[str, str]]]:
    """Return total fact count and compact list of (category, sphere_id, fact_summary)."""
    cur = conn.cursor()
    cur.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='discovered_facts';"
    )
    if cur.fetchone()[0] == 0:
        return 0, []

    if is_all_chats_token(chat_id) and subject and str(subject).strip():
        cids = discover_chats_for_subject(conn, str(subject).strip())
        if not cids:
            return 0, []
        placeholders = ",".join("?" for _ in cids)
        sql = f"""
            SELECT coalesce(category, 'general'), coalesce(sphere_id, ''), fact_summary
            FROM discovered_facts
            WHERE chat_id IN ({placeholders})
        """
        params: List[Any] = list(cids)
    else:
        sql = """
            SELECT coalesce(category, 'general'), coalesce(sphere_id, ''), fact_summary
            FROM discovered_facts
            WHERE chat_id = ?
        """
        params = [chat_id]
    if subject and str(subject).strip():
        sql += " AND lower(coalesce(subject, '')) = lower(?)"
        params.append(str(subject).strip())
    sql += " ORDER BY fact_id ASC"
    cur.execute(sql, params)
    rows = [
        {"category": r[0], "sphere_id": r[1], "fact_summary": r[2]}
        for r in cur.fetchall()
        if r[2] and r[2].strip()
    ]
    return len(rows), rows


def filter_appearance_facts(facts: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Extract facts explicitly tagged with appearance/visual categories."""
    markers = ("appearance", "visual", "wyglad")
    return [
        f for f in facts
        if any(m in f["category"].lower() for m in markers)
    ]


def extract_dossier_header(sections_dir: str) -> str:
    """Extract the opening motto and case file header from 01_dossier.md if present."""
    path = os.path.join(sections_dir, "01_dossier.md")
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()

    collected: List[str] = []
    h2_count = 0
    for line in lines:
        if line.strip().startswith("## "):
            h2_count += 1
            if h2_count >= 2:
                break
        collected.append(line)
        if len(collected) >= 45:
            break
    return "\n".join(collected).strip()


def read_matrix_section(sections_dir: str) -> str:
    """Read 07_matrix.md in full if present."""
    path = os.path.join(sections_dir, "07_matrix.md")
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        return f.read().strip()


def summarize_chapter(
    chapter_name: str,
    chapter_text: str,
    model: str,
    api_key: str,
    max_tokens: int = 2000,
    max_retries: int = 4,
) -> str:
    """Summarize a drafted chapter using the configured summary model with a strict token cap."""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Chapter Portrait Digest Summarization",
    }
    system_prompt = (
        "You are distilling a psychological profile chapter for an artistic, symbolic portrait painter. "
        "Summarize all key biographical anchors, personality traits, emotional tensions, hobbies, pets, "
        "favorite objects/foods, recurring life motifs, and any physical appearance details in concise, "
        "information-dense bullet points. Omit quote IDs and clinical jargon where possible; focus on vivid, "
        "concrete imagery and inner character dynamics. Respond in concise English."
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Chapter: {chapter_name}\n\n{chapter_text[:24000]}"},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=45) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
            return resp_data["choices"][0]["message"]["content"].strip()
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(3.0 * (attempt + 1))
                continue
            err_msg = e.read().decode("utf-8", errors="ignore")
            raise RuntimeError(
                f"OpenRouter Summary API error {e.code} for model '{model}': {err_msg}"
            )
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.5 ** attempt)
                continue
            raise RuntimeError(f"Failed calling summary model '{model}': {e}") from e
    raise RuntimeError(f"Max retries exceeded calling summary model '{model}'.")


def build_portrait_context(
    chat_id: str,
    sections_dir: Optional[str] = None,
    db_path: Optional[str] = None,
    threshold: int = 100,
    max_tokens: int = 2000,
    subject: Optional[str] = None,
) -> str:
    """Build the adaptive portrait context string for `portrait-prompter`."""
    resolved_db = resolve_db_path(db_path)
    if not os.path.exists(resolved_db):
        raise FileNotFoundError(f"Database not found: '{resolved_db}'")

    resolved_sections_dir = sections_dir or build_report_dir(chat_id, subject)
    conn = sqlite3.connect(resolved_db)
    try:
        fact_count, facts = fetch_facts_summary(conn, chat_id, subject=subject)
    finally:
        conn.close()

    dossier_header = extract_dossier_header(resolved_sections_dir)
    matrix_text = read_matrix_section(resolved_sections_dir)
    appearance_facts = filter_appearance_facts(facts)

    out: List[str] = []
    out.append(f"=== PORTRAIT CONTEXT FOR CHAT: {chat_id} ===")
    out.append(f"TOTAL_FACTS: {fact_count} | THRESHOLD: {threshold}")

    if fact_count <= threshold:
        out.append("MODE: DIRECT_FACTS")
        out.append("")
        if dossier_header:
            out.append("--- CORE ANCHOR: 01_dossier.md (HEADER) ---")
            out.append(dossier_header)
            out.append("")
        if matrix_text:
            out.append("--- CORE ANCHOR: 07_matrix.md ---")
            out.append(matrix_text)
            out.append("")
        out.append(f"--- ALL DISCOVERED FACTS ({fact_count}) ---")
        for f in facts:
            sphere = f" | {f['sphere_id']}" if f["sphere_id"] else ""
            out.append(f"- [{f['category']}{sphere}] {f['fact_summary']}")
        return "\n".join(out)

    out.append("MODE: SUMMARIZED_CHAPTERS")
    out.append("")
    if dossier_header:
        out.append("--- CORE ANCHOR: 01_dossier.md (HEADER) ---")
        out.append(dossier_header)
        out.append("")
    if matrix_text:
        out.append("--- CORE ANCHOR: 07_matrix.md ---")
        out.append(matrix_text)
        out.append("")
    if appearance_facts:
        out.append(f"--- VERBATIM APPEARANCE FACTS ({len(appearance_facts)}) ---")
        for f in appearance_facts:
            out.append(f"- [{f['category']}] {f['fact_summary']}")
        out.append("")

    config = load_config()
    api_key = get_api_key(config)
    if not api_key:
        raise RuntimeError("Missing OpenRouter API key in config/embeddings_config.json.")
    summary_model = str(config.get("summary_model", "scaledown/summarize")).strip()

    skip_files = {"07_matrix.md", "08_portrait_prompt.md", "02_cast.md", "02_b_cast.md"}
    section_files = find_section_files(sections_dir)
    out.append(f"--- CHAPTER SUMMARIES (model={summary_model}, max_tokens={max_tokens}) ---")
    for path in section_files:
        fname = os.path.basename(path)
        if fname in skip_files:
            continue
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if not content:
            continue
        digest = summarize_chapter(
            chapter_name=fname,
            chapter_text=content,
            model=summary_model,
            api_key=api_key,
            max_tokens=max_tokens,
        )
        out.append(f"### {fname}")
        out.append(digest)
        out.append("")

    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build adaptive portrait context for Stage 6 portrait-prompter."
    )
    parser.add_argument("-C", "--chat-id", required=True, help="Target chat ID")
    parser.add_argument("--subject", default=None, help="Target subject alias for subject-scoped portrait context")
    parser.add_argument(
        "--sections-dir", "-d", default=None,
        help="Path to drafted Stage 6 sections directory (default: subject-scoped reports/<chat_id>[_<subject>]_sections/)"
    )
    parser.add_argument("--db", default=None, help="Optional override path to chat.db")
    parser.add_argument(
        "--threshold", type=int, default=100,
        help="Fact count threshold for direct dump vs chapter summarization (default: 100)"
    )
    parser.add_argument(
        "--max-tokens", type=int, default=2000,
        help="Max output tokens per chapter summary when F > threshold (default: 2000)"
    )
    args = parser.parse_args()

    try:
        result = build_portrait_context(
            chat_id=args.chat_id,
            sections_dir=args.sections_dir,
            db_path=args.db,
            threshold=args.threshold,
            max_tokens=args.max_tokens,
            subject=args.subject,
        )
        print(result)
    except Exception as exc:
        print(f"[!] portrait_context error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
