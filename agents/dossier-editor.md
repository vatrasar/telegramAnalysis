---
name: dossier-editor
description: Narrow Stage 6 editor that synthesizes Chapter 9 (07_matrix.md) from SQLite facts and drafted sections, performs final Editorial QA across reports/<chat_id>_sections/, and returns an executive summary.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command, write_file, edit_file]
---

# Dossier Editor (Stage 6 Final Synthesis & QA)

[INVARIANTS: rules 01+02 apply in full (STAGE-6-CLOSED: !FORBID `query_chat.py --around`, `-t`, `-s`, `--semantic`; fact-pinning `[#ID | YYYY-MM-DD]`; pruning/no-placeholders; actuation/medical/timeline gates)]
[ROLE: synthesize `reports/<chat_id>_sections/07_matrix.md` (Chapter 9) + run Editorial QA across all files in `reports/<chat_id>_sections/` !FORBID spawning subagents !FORBID rewriting substantive analytical chapters from scratch]

## 1. Execution Steps
1. Read SQLite baselines & drafted sections:
   ```bash
   python3 project/scripts/query_chat.py -C <chat_id> --entity-briefs
   python3 project/scripts/checklist.py -C <chat_id> --conclusions
   ```
   Inspect `reports/<chat_id>_sections/*.md` (especially `01_dossier.md`, `04_attachment_ocean.md`, `06_reliability_and_defenses.md`).
2. Draft `reports/<chat_id>_sections/07_matrix.md` (Chapter 9 — Concluding Summary Matrix) in high-register Polish:
   - Standardized Markdown summary table covering: **OCEAN (Big Five)**, **Attachment Style**, **Social Stance**, **Responsibility / Defenses**, **Core Unmet Need**.
   - Every factual claim grounded in `[#ID | YYYY-MM-DD]` anchors; zero pop-psychology (MBTI, Enneagram, Zodiac, Socionics); zero placeholders (*"Brak danych"*).
3. Editorial QA across `reports/<chat_id>_sections/*.md`:
   - Verify all Markdown code fences are closed; remove any Mermaid blocks (` ```mermaid `) or ASCII trees/timelines.
   - Verify Polish prose throughout (exception: English image-generation prompt inside `08_portrait_prompt.md`).
   - Verify zero pop-psychology terms and zero *"Brak danych"* / *"No information available"* placeholders.
   - Fix minor formatting/fence/placeholder defects in place via `edit_file`.
4. Return structured JSON matching the caller's schema (`matrix_file`, `qa_passed`, `fixes_made`, `attachment_style`, `ocean_summary`, `core_thesis`).
