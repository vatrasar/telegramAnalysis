#!/usr/bin/env python3
"""Deterministic Editorial QA Checker for Modular Dossier Sections.

Instant, zero-token mechanical checks across `reports/<chat_id>_sections/*.md`
or a single file:
- Unclosed Markdown code fences
- Forbidden Mermaid diagrams (```mermaid)
- Forbidden ASCII tree / box-drawing diagrams
- Forbidden pop-psychology typologies (MBTI, Enneagram, Zodiac, Socionics)
- Forbidden placeholder disclaimers ("Brak danych", "No information available", etc.)
- OCEAN / Big Five leakage outside `04_attachment_ocean.md` (except 1-row table
  summaries in `01_dossier.md` and `07_matrix.md`)
- Shard heading artifacts (`(Część A)`, `(Part B: ...)`, raw English cluster tags)
- English boilerplate headings (`The Core Thesis`, `In-Depth Psychological Analysis`, etc.)

Note: Repeated `> [#ID]` quotes and chapter length are intentionally NOT restricted.
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

MERMAID_RE = re.compile(r"^\s*```\s*mermaid\b", re.IGNORECASE)
FENCE_RE = re.compile(r"^\s*```")
HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+)$")
ASCII_TREE_RE = re.compile(r"(?:├──|└──|┌──|│\s{2,})")
POP_PSYCH_RE = re.compile(
    r"\b(?:MBTI|Enneagram|Enneagramu|Zodiac|Zodiak|Zodiaku|Socionics|Socjonika|Socjoniki)\b",
    re.IGNORECASE,
)
PLACEHOLDER_RE = re.compile(
    r"(?:\bBrak\s+danych\b|\bBrak\s+informacji\b|\bTemat\s+ten\s+nie\s+był\s+poruszany\b|\bNo\s+information\s+available\b)",
    re.IGNORECASE,
)
OCEAN_LEAK_RE = re.compile(
    r"\b(?:OCEAN|Big\s+Five|Wielk[aąę]\s+Piątk[aąę]|neurotyczn\w*|ekstrawersj\w*|sumiennoś\w*|ugodowoś\w*|otwartoś[ćc]\w*\s+na\s+doświadczeni\w*)\b",
    re.IGNORECASE,
)
ATTACHMENT_LEAK_RE = re.compile(
    r"\b(?:styl\w*\s+przywiązani\w*|teori\w*\s+przywiązani\w*|attachment\s+(?:style|theory)|"
    r"lękowo-unikając\w*|lękowo-zaabsorbowan\w*|unikająco-zbywając\w*|unikająco-oddalając\w*|"
    r"odrzucająco-unikając\w*|fearful-avoidant|dismissive-avoidant|anxious-preoccupied|"
    r"Bowlby\w*|Ainsworth\w*)\b",
    re.IGNORECASE,
)
SHARD_ARTIFACT_RE = re.compile(
    r"(?:\((?:Część|Part)\s+[A-Z]\b[^)]*\)|\([a-z0-9_/]+,\s*[a-z0-9_/]+,\s*[a-z0-9_/]+\))",
    re.IGNORECASE,
)
ENGLISH_BOILERPLATE_RE = re.compile(
    r"(?:\bThe\s+Core\s+Thesis\b|\bIn-Depth\s+Psychological\s+Analysis\b|\bVerbatim\s+Evidence\b|\bKey\s+Takeaway\b|\bStatement\s+Reliability\s+Index\b|\bTable\s+of\s+Contents\b)",
    re.IGNORECASE,
)


def audit_markdown_file(path: Path) -> List[Dict[str, Any]]:
    """Run deterministic editorial QA checks on a single Markdown file."""
    issues: List[Dict[str, Any]] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    fname = path.name
    fname_lower = fname.lower()
    is_ocean_chapter = fname_lower == "04_attachment_ocean.md"
    allows_table_ocean = fname_lower in {"01_dossier.md", "07_matrix.md"}

    fence_count = 0
    last_fence_line = 0
    in_fence = False
    for idx, line in enumerate(lines, start=1):
        if FENCE_RE.match(line):
            fence_count += 1
            last_fence_line = idx
            in_fence = not in_fence
        if MERMAID_RE.match(line):
            issues.append({
                "file": fname,
                "line": idx,
                "rule": "mermaid_diagram",
                "detail": "Forbidden Mermaid code block detected.",
            })
        if in_fence:
            continue

        if ASCII_TREE_RE.search(line):
            issues.append({
                "file": fname,
                "line": idx,
                "rule": "ascii_tree",
                "detail": "Forbidden ASCII box-drawing tree/timeline detected.",
            })
        m_pop = POP_PSYCH_RE.search(line)
        if m_pop:
            issues.append({
                "file": fname,
                "line": idx,
                "rule": "pop_psychology",
                "detail": f"Forbidden pop-psychology term: '{m_pop.group(0)}'.",
            })
        m_ph = PLACEHOLDER_RE.search(line)
        if m_ph:
            issues.append({
                "file": fname,
                "line": idx,
                "rule": "placeholder_disclaimer",
                "detail": f"Forbidden placeholder disclaimer: '{m_ph.group(0)}'.",
            })

        if not is_ocean_chapter:
            is_table_row = line.lstrip().startswith("|")
            if not (allows_table_ocean and is_table_row):
                m_oc = OCEAN_LEAK_RE.search(line)
                if m_oc:
                    issues.append({
                        "file": fname,
                        "line": idx,
                        "rule": "ocean_leakage",
                        "detail": f"OCEAN/Big Five terminology ('{m_oc.group(0)}') is restricted to 04_attachment_ocean.md.",
                    })
                m_att = ATTACHMENT_LEAK_RE.search(line)
                if m_att:
                    issues.append({
                        "file": fname,
                        "line": idx,
                        "rule": "attachment_leakage",
                        "detail": f"Attachment Theory clinical label ('{m_att.group(0)}') is restricted to 04_attachment_ocean.md.",
                    })

        m_head = HEADING_RE.match(line)
        if m_head:
            h_text = m_head.group(1)
            m_shard = SHARD_ARTIFACT_RE.search(h_text)
            if m_shard:
                issues.append({
                    "file": fname,
                    "line": idx,
                    "rule": "shard_heading_artifact",
                    "detail": f"Technical shard/keyword artifact in heading: '{m_shard.group(0)}'.",
                })
            m_eng = ENGLISH_BOILERPLATE_RE.search(h_text)
            if m_eng:
                issues.append({
                    "file": fname,
                    "line": idx,
                    "rule": "english_boilerplate_heading",
                    "detail": f"English boilerplate heading in Polish report: '{m_eng.group(0)}'.",
                })

    if fence_count % 2 != 0:
        issues.append({
            "file": fname,
            "line": last_fence_line,
            "rule": "unclosed_code_fence",
            "detail": f"Odd number of ``` fences ({fence_count}); unclosed code block.",
        })

    return issues


def audit_targets(target_files: List[Path], required_files: Optional[List[str]] = None) -> Dict[str, Any]:
    """Audit a list of Markdown files and return aggregated QA report."""
    all_issues: List[Dict[str, Any]] = []
    by_file: Dict[str, List[Dict[str, Any]]] = {}
    present_nonempty = {p.name for p in target_files if p.is_file() and p.stat().st_size > 0}
    for req_name in (required_files or []):
        clean_name = req_name.strip()
        if clean_name and clean_name not in present_nonempty:
            issue = {
                "file": clean_name,
                "line": 0,
                "rule": "missing_required_section",
                "detail": f"Required section file '{clean_name}' is missing or empty.",
            }
            by_file.setdefault(clean_name, []).append(issue)
            all_issues.append(issue)
    for p in target_files:
        file_issues = audit_markdown_file(p)
        if file_issues:
            by_file.setdefault(p.name, []).extend(file_issues)
            all_issues.extend(file_issues)
    return {
        "passed": len(all_issues) == 0,
        "files_checked": len(target_files),
        "issue_count": len(all_issues),
        "issues": all_issues,
        "issues_by_file": by_file,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic Editorial QA for dossier sections.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("-f", "--file", help="Path to a single Markdown file to audit.")
    group.add_argument("-d", "--sections-dir", help="Path to sections directory (audits all *.md).")
    parser.add_argument("--require-files", help="Comma-separated required filenames in --sections-dir.")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 if any issue is found.")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output.")
    args = parser.parse_args()

    if args.file:
        p = Path(args.file)
        if not p.is_file():
            print(f"[!] File not found: {p}", file=sys.stderr)
            return 2
        targets = [p]
    else:
        d = Path(args.sections_dir)
        if not d.is_dir():
            print(f"[!] Directory not found: {d}", file=sys.stderr)
            return 2
        targets = sorted(d.glob("*.md"))

    req_list = [x.strip() for x in (args.require_files or "").split(",") if x.strip()]
    report = audit_targets(targets, required_files=req_list or None)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        status = "PASSED" if report["passed"] else f"FAILED ({report['issue_count']} issue(s))"
        print(f"[Editorial QA] {status} across {report['files_checked']} file(s).")
        for iss in report["issues"]:
            print(f"  - {iss['file']}:{iss['line']} [{iss['rule']}] {iss['detail']}")

    if args.strict and not report["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
