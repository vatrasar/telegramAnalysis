"""Deterministic Markdown renderer for verified cast_table_drafts."""

import os
import sqlite3
from typing import List, Optional

from .store import ensure_cast_table, list_cast_rows, list_missing_entities
from common.scope import build_report_dir


def _sanitize_cell(text: str) -> str:
    """Escape pipe characters and normalize newlines for clean Markdown table cells."""
    cleaned = text.strip().replace("\r\n", "\n").replace("\n", "<br>")
    cleaned = cleaned.replace("|", "\\|")
    return cleaned


def render_cast_markdown(
    conn: sqlite3.Connection,
    chat_id: str,
    strict_coverage: bool = False,
    section_title: str = "## 2. Obsada Postaci (Cast of Characters)",
    subject: Optional[str] = None,
) -> str:
    """Render verified cast_table_drafts rows into a 3-column Markdown table."""
    ensure_cast_table(conn)
    rows = list_cast_rows(conn, chat_id, subject=subject)
    if not rows:
        raise ValueError(f"No rows found in cast_table_drafts for chat '{chat_id}'.")

    unverified = [r for r in rows if r["verification_status"] != "verified"]
    if unverified:
        details = ", ".join(f"{r['entity_id']} ({r['verification_status']})" for r in unverified)
        raise RuntimeError(
            f"Cannot render cast table: {len(unverified)} row(s) are not verified: {details}. "
            "Run `cast_table.py -C <chat_id> --verify` and fix any failed rows first."
        )

    if strict_coverage:
        missing = list_missing_entities(conn, chat_id, subject=subject)
        if missing:
            names = ", ".join(m["entity_id"] for m in missing)
            raise RuntimeError(
                f"Strict coverage failed: {len(missing)} entity/entities in chat_entities "
                f"missing from cast_table_drafts: {names}"
            )

    lines: List[str] = [
        section_title,
        "",
        "| Postać / Rola | Identyfikacja i Status | Główne Motywy i Dynamika Relacyjna |",
        "| :--- | :--- | :--- |",
    ]

    for r in rows:
        name_part = f"**{_sanitize_cell(r['display_name'])}**"
        if r.get("display_role_pl"):
            name_part += f"<br>*({_sanitize_cell(r['display_role_pl'])})*"
        status_col = _sanitize_cell(r["status_text"])
        motifs_col = _sanitize_cell(r["motifs_text"])
        lines.append(f"| {name_part} | {status_col} | {motifs_col} |")

    return "\n".join(lines) + "\n"


def write_cast_markdown(
    conn: sqlite3.Connection,
    chat_id: str,
    output_path: Optional[str] = None,
    strict_coverage: bool = False,
    subject: Optional[str] = None,
) -> str:
    """Render and write verified cast table to reports/<chat_id>[_<subject>]_sections/02_cast.md."""
    md = render_cast_markdown(conn, chat_id, strict_coverage=strict_coverage, subject=subject)
    out = output_path or os.path.join(build_report_dir(chat_id, subject), "02_cast.md")
    out_dir = os.path.dirname(out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(md)
    return out
