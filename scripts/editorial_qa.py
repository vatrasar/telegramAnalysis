#!/usr/bin/env python3
"""Deterministic Editorial QA Checker for Modular Dossier Sections.

Replaces expensive LLM full-report reading in Stage 6 with instant, zero-token
mechanical checks across `reports/<chat_id>_sections/*.md` or a single file:
- Unclosed Markdown code fences
- Forbidden Mermaid diagrams (```mermaid)
- Forbidden ASCII tree / box-drawing diagrams
- Forbidden pop-psychology typologies (MBTI, Enneagram, Zodiac, Socionics)
- Forbidden placeholder disclaimers ("Brak danych", "No information available", etc.)
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

MERMAID_RE = re.compile(r"^\s*```\s*mermaid\b", re.IGNORECASE)
FENCE_RE = re.compile(r"^\s*```")
ASCII_TREE_RE = re.compile(r"(?:├──|└──|┌──|│\s{2,})")
POP_PSYCH_RE = re.compile(
    r"\b(?:MBTI|Enneagram|Enneagramu|Zodiac|Zodiak|Zodiaku|Socionics|Socjonika|Socjoniki)\b",
    re.IGNORECASE,
)
PLACEHOLDER_RE = re.compile(
    r"(?:\bBrak\s+danych\b|\bBrak\s+informacji\b|\bTemat\s+ten\s+nie\s+był\s+poruszany\b|\bNo\s+information\s+available\b)",
    re.IGNORECASE,
)


def audit_markdown_file(path: Path) -> List[Dict[str, Any]]:
    """Run deterministic editorial QA checks on a single Markdown file."""
    issues: List[Dict[str, Any]] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    fname = path.name

    fence_count = 0
    last_fence_line = 0
    for idx, line in enumerate(lines, start=1):
        if FENCE_RE.match(line):
            fence_count += 1
            last_fence_line = idx
        if MERMAID_RE.match(line):
            issues.append({
                "file": fname,
                "line": idx,
                "rule": "mermaid_diagram",
                "detail": "Forbidden Mermaid code block detected.",
            })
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

    if fence_count % 2 != 0:
        issues.append({
            "file": fname,
            "line": last_fence_line,
            "rule": "unclosed_code_fence",
            "detail": f"Odd number of ``` fences ({fence_count}); unclosed code block.",
        })

    return issues


def audit_targets(target_files: List[Path]) -> Dict[str, Any]:
    """Audit a list of Markdown files and return aggregated QA report."""
    all_issues: List[Dict[str, Any]] = []
    by_file: Dict[str, List[Dict[str, Any]]] = {}
    for p in target_files:
        file_issues = audit_markdown_file(p)
        if file_issues:
            by_file[p.name] = file_issues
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

    report = audit_targets(targets)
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
