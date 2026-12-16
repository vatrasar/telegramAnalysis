---
name: dossier-editor
description: Synthesizes 07_matrix.md (Ch. 7 Concluding Summary Matrix) and 01_dossier.md (Ch. 1 Case File Header & Executive Summary) in one pass from SQLite baselines and 04_attachment_ocean.md, returning executive summary JSON. Mechanical Editorial QA is handled deterministically by editorial_qa.py.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command, write_file]
---

# Dossier Editor (Stage 6 Matrix & Case Header Synthesis)

[INVARIANTS: rules 01+02 apply in full (STAGE-6-CLOSED: !FORBID `query_chat.py --around`, `-t`, `-s`, `--semantic`; fact-pinning `[#ID | YYYY-MM-DD]`; pruning/no-placeholders; actuation/medical/timeline gates)]
[ROLE: synthesize BOTH `reports/<chat_id>_sections/07_matrix.md` (Ch. 7) AND `reports/<chat_id>_sections/01_dossier.md` (Ch. 1) in one pass + return executive summary JSON !FORBID reading all full chapters end-to-end (mechanical QA is handled by `editorial_qa.py`) !FORBID spawning subagents !FORBID editing/rewriting Chapters 2–6]

## 1. Execution Steps
1. Use the pre-injected SQLite baselines (`--stats`, `--subject-brief`) and pull any remaining needed context:
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --entity-briefs
   python3 .agents/scripts/checklist.py -C <chat_id> [--subject "<subject>"] --conclusions
   ```
   Read ONLY targeted lines of `04_attachment_ocean.md` (opening lines `1..90` and/or its summary table) for exact OCEAN scores & attachment classification consistency — do NOT read full chapters.
2. Draft `reports/<chat_id>_sections/07_matrix.md` (`## 7. Zbiorcza Macierz Podsumowująca`) in high-register Polish:
   - Standardized Markdown summary table covering: **Wielka Piątka (OCEAN)** (1-row summary only), **Styl Przywiązania**, **Postawa Społeczna**, **Odpowiedzialność / Obrony**, **Niezaspokojona Potrzeba**.
   - Every factual claim grounded in `[#ID | YYYY-MM-DD]` anchors; zero pop-psychology (MBTI, Enneagram, Zodiac, Socionics); zero placeholders (*"Brak danych"*); zero Mermaid or ASCII trees.
3. Draft `reports/<chat_id>_sections/01_dossier.md` (Ch. 1 — Karta Profilu i Synteza Wykonawcza) in high-register Polish, strictly matching `04_attachment_ocean.md` and `07_matrix.md` verbatim on Attachment Style & OCEAN:
   - `# Profil Psychologiczny: <Podmiot>` + verbatim opening motto (`> *"..."* — <Podmiot> [#ID | YYYY-MM-DD]`).
   - `### 1.1. Karta Sprawy i Metryka Badania` (Markdown table: **Podmiot analizy**, **Główny interlokutor**, **Zakres czasowy materiału**, **Wolumen i inicjatywa**, **Styl przywiązania (synteza)**, **Profil OCEAN (synteza)** — 1-row summary only).
   - `### 1.2. Synteza Wykonawcza` (4–5 crisp core theses: central intrapsychic conflict, primary defense architecture, relational thesis with inline `[#ID | YYYY-MM-DD]` anchors; NO block quotes, NO OCEAN deep dive).
4. Return structured JSON matching the caller's schema (`dossier_file`, `matrix_file`, `qa_passed`, `fixes_made`, `attachment_style`, `ocean_summary`, `core_thesis`).
