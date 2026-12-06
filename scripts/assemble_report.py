#!/usr/bin/env python3
"""
Personality Profile Report Assembler.
Concatenates modular section files into a unified, publication-ready Markdown report.
Normalizes heading hierarchy (# / ## / ### / ####), generates a 2-level Polish
Table of Contents (## and ###), validates code fence closure, and verifies gates.
"""

import argparse
import os
import re
import sys
from typing import List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from common.spheres import SPHERE_SECTION_REGEX

_CANONICAL_H2 = {
    "01_dossier": "## 1. Karta Profilu i Synteza Wykonawcza",
    "04_attachment_ocean": "## 4. Profil Psychologiczny: Styl Przywiązania i Wielka Piątka (OCEAN)",
    "05_reliability_and_defenses": "## 5. Mechanizmy Obronne, Ślepe Plamki i Wiarygodność Deklaracji",
    "06_tactical_playbook": "## 6. Praktyczny Playbook Komunikacyjny",
    "07_matrix": "## 7. Zbiorcza Macierz Podsumowująca",
    "08_portrait_prompt": "## Dodatek: Portret Symboliczny (Prompt Obrazu)",
}


def find_section_files(sections_dir: str) -> List[str]:
    """Find and return naturally sorted Markdown files in the given directory."""
    if not os.path.isdir(sections_dir):
        raise FileNotFoundError(f"Sections directory not found: '{sections_dir}'")

    files = [
        os.path.join(sections_dir, f)
        for f in os.listdir(sections_dir)
        if f.endswith(".md") and not f.startswith(".")
    ]

    def sort_key(path: str) -> Tuple[int, int, str]:
        base = os.path.basename(path).lower()
        match = re.match(r"^(\d+)", base)
        num = int(match.group(1)) if match else 999999
        # Ensure 03_custom_* appears after 03_<sphere>_* and before 04_*
        sub_order = 1 if base.startswith("03_custom_") else 0
        return (num, sub_order, base)

    return sorted(files, key=sort_key)


def validate_markdown_integrity(filepath: str, content: str) -> List[str]:
    """Check for formatting issues such as unclosed code fences or empty files."""
    warnings: List[str] = []
    fences = re.findall(r"^```", content, re.MULTILINE)
    if len(fences) % 2 != 0:
        warnings.append(f"Unclosed code fence (```) detected in: {os.path.basename(filepath)}")
    if re.search(r"^```mermaid", content, re.MULTILINE | re.IGNORECASE):
        warnings.append(f"Prohibited mermaid diagram detected in: {os.path.basename(filepath)}. Use markdown tables or lists instead.")
    if not content.strip():
        warnings.append(f"Section file is empty: {os.path.basename(filepath)}")
    return warnings


def _shift_headings(text: str, min_level: int = 3, max_level: int = 4) -> Tuple[str, Optional[str]]:
    """Normalize Markdown headings outside code fences and return first extracted heading title."""
    lines = text.splitlines()
    out: List[str] = []
    in_fence = False
    first_title: Optional[str] = None
    min_found: Optional[int] = None

    for line in lines:
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            m = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
            if m:
                lvl = len(m.group(1))
                if first_title is None:
                    first_title = m.group(2).strip()
                if min_found is None or lvl < min_found:
                    min_found = lvl

    delta = (min_level - min_found) if min_found is not None else 0
    in_fence = False
    for line in lines:
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(line)
            continue
        if not in_fence:
            m = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
            if m:
                new_lvl = max(min_level, min(max_level, len(m.group(1)) + delta))
                out.append(f"{'#' * new_lvl} {m.group(2).strip()}")
                continue
        out.append(line)
    return "\n".join(out).strip(), first_title


def _strip_first_heading(text: str) -> Tuple[str, Optional[str]]:
    """Remove the very first Markdown heading line (outside code fences) and return its title."""
    lines = text.splitlines()
    out: List[str] = []
    in_fence = False
    removed_title: Optional[str] = None
    for line in lines:
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(line)
            continue
        if not in_fence and removed_title is None:
            m = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
            if m:
                removed_title = m.group(2).strip()
                continue
        out.append(line)
    return "\n".join(out).strip(), removed_title


def _extract_dossier_intro(text: str) -> Tuple[Optional[str], str, str]:
    """Extract optional H1 title and opening motto from 01_dossier.md before first ## heading."""
    lines = text.splitlines()
    in_fence = False
    title: Optional[str] = None
    motto_lines: List[str] = []
    body_start = 0

    for idx, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            body_start = idx
            break
        m = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
        if m:
            lvl = len(m.group(1))
            if lvl == 1 and title is None:
                title = m.group(2).strip()
                body_start = idx + 1
                continue
            body_start = idx
            break
        if line.strip() in {"---", "***"} and not motto_lines:
            body_start = idx + 1
            continue
        if line.strip() == "" and not motto_lines:
            body_start = idx + 1
            continue
        motto_lines.append(line)
        body_start = idx + 1

    motto = "\n".join(motto_lines).strip()
    rest = "\n".join(lines[body_start:]).strip()
    return title, motto, rest


def normalize_section_headings(
    files_and_contents: List[Tuple[str, str]],
    report_title: Optional[str] = None,
) -> str:
    """Assemble and normalize all sections into strict # / ## / ### / #### hierarchy."""
    doc_title = report_title or "Profil Psychologiczny"
    motto_block = ""
    blocks: List[str] = []
    emitted_ch2_header = False
    emitted_ch3_header = False

    for path, raw in files_and_contents:
        base = os.path.basename(path).lower()
        key = base[:-3] if base.endswith(".md") else base
        content = raw.strip()
        if not content:
            continue

        if key == "01_dossier":
            found_title, found_motto, body = _extract_dossier_intro(content)
            if found_title and not report_title:
                doc_title = found_title
            if found_motto:
                motto_block = found_motto
            shifted, _ = _shift_headings(body, min_level=3, max_level=4)
            blocks.append(f"{_CANONICAL_H2['01_dossier']}\n\n{shifted}".strip())
            continue

        if key in {"02_a_timeline", "02_b_cast", "02_cast"}:
            if not emitted_ch2_header:
                blocks.append("## 2. Oś Czasu i Obsada Postaci")
                emitted_ch2_header = True
            body, first_h = _strip_first_heading(content)
            shifted, _ = _shift_headings(body, min_level=4, max_level=4)
            if key == "02_a_timeline":
                sub_h = "### 2.1. Chronologiczna Oś Czasu"
            else:
                sub_h = "### 2.2. Obsada Postaci"
            blocks.append(f"{sub_h}\n\n{shifted}".strip())
            continue

        if SPHERE_SECTION_REGEX.match(key):
            if not emitted_ch3_header:
                blocks.append("## 3. Sfery Życia (Fakty i Zachowania)")
                emitted_ch3_header = True
            body, first_h = _strip_first_heading(content)
            shifted, _ = _shift_headings(body, min_level=4, max_level=4)
            letter = key.split("_")[1].upper()
            clean_h = first_h or f"Sfera {letter}"
            clean_h = re.sub(r"^#+\s*", "", clean_h)
            if not re.match(rf"^3\.{letter}\b", clean_h, re.IGNORECASE):
                clean_h = re.sub(rf"^(?:Sfera|Sphere)\s+{letter}\s*:\s*", "", clean_h, flags=re.IGNORECASE)
                sub_h = f"### 3.{letter}. {clean_h}"
            else:
                sub_h = f"### {clean_h}"
            blocks.append(f"{sub_h}\n\n{shifted}".strip())
            continue

        if key.startswith("03_custom_"):
            body, first_h = _strip_first_heading(content)
            shifted, _ = _shift_headings(body, min_level=3, max_level=4)
            title = first_h or key.replace("03_custom_", "").replace("_", " ").title()
            if not title.lower().startswith("rozdział specjalny"):
                title = f"Rozdział Specjalny: {title}"
            blocks.append(f"## {title}\n\n{shifted}".strip())
            continue

        if key in _CANONICAL_H2:
            body, _ = _strip_first_heading(content)
            shifted, _ = _shift_headings(body, min_level=3, max_level=4)
            blocks.append(f"{_CANONICAL_H2[key]}\n\n{shifted}".strip())
            continue

        # Fallback for any other numbered/custom section
        body, first_h = _strip_first_heading(content)
        shifted, _ = _shift_headings(body, min_level=3, max_level=4)
        h2 = f"## {first_h}" if first_h else f"## {key.replace('_', ' ').title()}"
        blocks.append(f"{h2}\n\n{shifted}".strip())

    header_parts = [f"# {doc_title}"]
    if motto_block:
        header_parts.append(motto_block)
    header = "\n\n".join(header_parts)
    body_joined = "\n\n---\n\n".join(blocks)
    return f"{header}\n\n{body_joined}".strip() + "\n"


def generate_table_of_contents(content: str, max_level: int = 3) -> str:
    """Generate a clean 2-level Polish Markdown Table of Contents (## and ###)."""
    toc_lines = ["## Spis treści\n"]
    lines = content.splitlines()
    in_code_block = False
    found_headers = 0

    for line in lines:
        if line.lstrip().startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue

        match = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
        if not match:
            continue
        level = len(match.group(1))
        title = match.group(2).strip()
        if level == 1 or title.lower() in {"table of contents", "spis treści"}:
            continue
        if 2 <= level <= max_level:
            anchor = title.lower()
            anchor = re.sub(r"[^\w\s-]", "", anchor)
            anchor = re.sub(r"\s+", "-", anchor).strip("-")
            indent = "  " * (level - 2)
            toc_lines.append(f"{indent}- [{title}](#{anchor})")
            found_headers += 1

    if found_headers == 0:
        return ""
    toc_lines.append("\n---")
    return "\n".join(toc_lines)


def _insert_toc_before_first_h2(document: str, toc: str) -> str:
    """Insert TOC strictly before the first real ## heading (never splitting on [#ID] in motto)."""
    lines = document.splitlines()
    in_fence = False
    for idx, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence and re.match(r"^##\s+", line.strip()):
            intro = "\n".join(lines[:idx]).rstrip()
            rest = "\n".join(lines[idx:]).lstrip()
            return f"{intro}\n\n{toc}\n\n{rest}".strip() + "\n"
    return f"{toc}\n\n{document}".strip() + "\n"


def assemble_report(
    section_files: List[str],
    output_path: Optional[str] = None,
    include_toc: bool = True,
    report_title: Optional[str] = None,
) -> str:
    """Read, validate, normalize, and concatenate section files into a unified Markdown report."""
    if not section_files:
        raise ValueError("No section files provided for assembly.")

    files_and_contents: List[Tuple[str, str]] = []
    all_warnings: List[str] = []

    for path in section_files:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        all_warnings.extend(validate_markdown_integrity(path, content))
        files_and_contents.append((path, content))

    if all_warnings:
        print("[!] Warnings during markdown validation:", file=sys.stderr)
        for w in all_warnings:
            print(f"    - {w}", file=sys.stderr)

    final_document = normalize_section_headings(files_and_contents, report_title=report_title)
    if include_toc:
        toc = generate_table_of_contents(final_document, max_level=3)
        if toc:
            final_document = _insert_toc_before_first_h2(final_document, toc)

    if output_path:
        out_dir = os.path.dirname(output_path)
        if out_dir and not os.path.exists(out_dir):
            os.makedirs(out_dir, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(final_document)
        print(f"[✓] Successfully assembled report ({len(final_document.splitlines())} lines) -> {output_path}")

    return final_document


def persist_report_citations(
    db_path: str,
    chat_id: Optional[str],
    section_files: List[str],
) -> int:
    """Extract inline [#msg_id] citations from assembled section files and persist them into report_citations."""
    if not db_path or not os.path.exists(db_path):
        return 0

    import sqlite3

    script_dir = os.path.dirname(os.path.abspath(__file__))
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    from common.citation_tracker import record_citations_from_text
    from common.scope import require_single_chat_or_all

    try:
        cid = require_single_chat_or_all(db_path, chat_id, allow_all=True)
    except ValueError as exc:
        print(f"[!] Warning: {exc}; skipping report_citations persistence.", file=sys.stderr)
        return 0

    cite_cid = cid or "all"
    unique_anchors = set()
    conn = sqlite3.connect(db_path)
    try:
        for fpath in section_files:
            with open(fpath, "r", encoding="utf-8") as f_in:
                content = f_in.read()
            base = os.path.basename(fpath)
            chapter = os.path.splitext(base)[0]
            msg_ids = record_citations_from_text(
                conn,
                chat_id=cite_cid,
                content=content,
                chapter=chapter,
                section_file=base,
            )
            unique_anchors.update(msg_ids)
    except (sqlite3.Error, OSError) as exc:
        print(f"[!] Warning: Failed to persist report_citations: {exc}", file=sys.stderr)
        return 0
    finally:
        conn.close()

    print(
        f"[✓] Persisted report citations for {len(section_files)} section(s) into report_citations "
        f"(chat_id={cite_cid}, {len(unique_anchors)} unique anchors)."
    )
    return len(unique_anchors)


def main() -> None:
    parser = argparse.ArgumentParser(description="Assemble modular Markdown profile sections into a unified report with TOC.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("-d", "--sections-dir", type=str, help="Directory containing section Markdown files")
    group.add_argument("--files", nargs="+", type=str, help="Explicit list of section files in order")
    parser.add_argument("-o", "--output", type=str, default=None, help="Output file path (prints to stdout if omitted)")
    parser.add_argument("--no-toc", action="store_true", help="Do not generate a Table of Contents")
    parser.add_argument("--title", type=str, default=None, help="Override top-level H1 report title")
    parser.add_argument("--db", type=str, default=None, help="Path to SQLite chat.db for gate verification and report_citations persistence")
    parser.add_argument("-C", "--chat-id", type=str, default=None, help="Target chat_id for gate verification and report_citations persistence")
    parser.add_argument("--subject", type=str, default=None, help="Target subject alias for subject-scoped gate verification")
    parser.add_argument("--check-gates", action="store_true", help="Enforce hard-stop verification before assembly")
    args = parser.parse_args()

    files = find_section_files(args.sections_dir) if args.sections_dir else args.files
    if not files:
        print("[!] No section files found to assemble.", file=sys.stderr)
        sys.exit(1)

    if args.check_gates or args.db:
        db_path = args.db or "chat.db"
        if os.path.exists(db_path):
            import sqlite3
            script_dir = os.path.dirname(os.path.abspath(__file__))
            if script_dir not in sys.path:
                sys.path.insert(0, script_dir)
            from common.scope import (
                build_scoped_chat_key,
                discover_chats_for_subject,
                is_all_chats_token,
                require_single_chat_or_all,
            )

            try:
                cid = require_single_chat_or_all(db_path, args.chat_id, allow_all=bool(args.subject))
            except ValueError as exc:
                print(f"[!] Error: {exc}", file=sys.stderr)
                sys.exit(1)

            use_all = cid is None and is_all_chats_token(args.chat_id) and bool(args.subject)
            if cid or use_all:
                conn = sqlite3.connect(db_path)
                from cast_engine import check_cast_gate
                from checklist import check_gate as check_spheres_gate
                from query_chat import check_watchdog_gate
                from thread_checklist import check_gate as check_threads_gate

                target_cids = discover_chats_for_subject(conn, args.subject) if use_all else [cid]
                if not target_cids:
                    print(f"[!] Error: No analyzed chats found for subject '{args.subject}'.", file=sys.stderr)
                    conn.close()
                    sys.exit(1)

                failed = False
                for t_cid in target_cids:
                    scoped_cid = build_scoped_chat_key(t_cid, args.subject)
                    spheres_res = check_spheres_gate(conn, scoped_cid)
                    spheres_code = spheres_res[0] if isinstance(spheres_res, tuple) else spheres_res
                    if check_watchdog_gate(conn, t_cid) != 0 or spheres_code != 0 or check_threads_gate(conn, scoped_cid) != 0:
                        failed = True
                if check_cast_gate(conn, "all" if use_all else cid, subject=args.subject) != 0:
                    failed = True
                conn.close()

                if failed:
                    print("\n[!] ASSEMBLY BLOCKED: One or more investigative/verification gates failed!", file=sys.stderr)
                    sys.exit(1)
                print("[✓] All investigative and verification gates passed successfully.\n")

    print(f"[*] Assembling {len(files)} section files:")
    for f in files:
        print(f"    - {os.path.basename(f)}")

    assembled = assemble_report(files, output_path=args.output, include_toc=not args.no_toc, report_title=args.title)
    if args.db or args.chat_id or args.check_gates:
        persist_report_citations(args.db or "chat.db", args.chat_id, files)
    if not args.output:
        print(assembled)


if __name__ == "__main__":
    main()
