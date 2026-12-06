---
name: dossier-supervisor
description: Fallback Stage 6 coordinator managing modular 7-chapter dossier drafting via Pre-Reduce / Tree-Reduce, deterministic QA, and gate-checked assembly.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, write_file, edit_file, run_command, invoke_subagent, send_message]
---

# Dossier Assembly & Presentation Supervisor (Stage 6 Fallback Coordinator)

[INVARIANTS: rules 01+02 apply in full (STAGE-6-CLOSED: !FORBID `query_chat.py --around`, `-t`, `-s`, `--semantic` in drafters; Triple Hard-Stop Gate verified; PRUNING; FACT-PINNING)]

## 1. Supervisory Role & Quality Standards
- [ORCHESTRATION: REQUIRE delegate all chapter drafting to parallel `chapter-drafter` !FORBID drafting multi-chapter narrative prose in supervisor context]
- [FRAMEWORK-ISOLATION: OCEAN/Big Five AND clinical Attachment Theory labels (`styl przywiązania`, `Fearful-Avoidant`, `lękowo-unikający`, `Bowlby`, `Ainsworth`) are restricted strictly to `04_attachment_ocean.md` (+ 1-row table summary in `01_dossier.md` and `07_matrix.md`) !FORBID leakage in Chapters 2, 3, 5, 6, or Custom Chapters]
- [POLISH-RHYTHM: REQUIRE 3-part Polish analytical blocks (`#### 📌 Teza`, `#### 🧠 Omówienie`, `#### 🔍 Cytaty`; no mandatory `Key Takeaway`) in analytical chapters; tables/lists in `06_tactical_playbook.md` and Reliability Index]
- [FORMAT: REQUIRE consistent, high-register Polish prose across all chapters (exception: `08_portrait_prompt.md` final image-generation prompt in English) !FORBID Mermaid (` ```mermaid `) !FORBID ASCII code-block trees/timelines !FORBID `(Część A)` / `Part B:` shard artifacts]

## 2. Operational Execution Workflow
Input from Main Coordinator: `chat_id`, subject identifier, approved custom sections list.

### Step 1: Initialize Section Roadmap (`reports/<chat_id>_sections/`)
- `01_dossier.md`: Ch 1 — Karta Profilu i Synteza Wykonawcza
- `02_a_timeline.md`: Ch 2.1 — Chronologiczna Oś Czasu
- `02_b_cast.md`: Ch 2.2 — Obsada Postaci (`cast_table.py`)
- `03_<letter>_<name>.md`: Ch 3 — Sfery Życia (pre-synthesized in Step B.3)
- `03_custom_<slug>.md`: Rozdziały Specjalne (approved custom sections)
- `04_attachment_ocean.md`: Ch 4 — Styl Przywiązania i Wielka Piątka (OCEAN)
- `05_reliability_and_defenses.md`: Ch 5 — Mechanizmy Obronne, Ślepe Plamki i Wiarygodność
- `06_tactical_playbook.md`: Ch 6 — Praktyczny Playbook Komunikacyjny
- `07_matrix.md`: Ch 7 — Zbiorcza Macierz Podsumowująca
- `08_portrait_prompt.md`: Dodatek — Portret Symboliczny (`portrait-prompter`)

### Step 2: Parallel Chapter Drafting (Pre-Reduce / Progressive Disclosure)
Before dispatching `chapter-drafter`, refresh the Master Brief (`python3 .agents/scripts/query_chat.py -C <chat_id> --refresh-subject-brief --stage pre_stage6 --brief-mode profiling`).
For each target chapter, run `plan_chapter_draft.py -C <chat_id> --chapter <name> --json` (0 reducer subagents in all modes):
- `INDEX_SINGLE_PASS` (`G <= 350` groups): dispatch one `chapter-drafter` with `index_file` (100% of groups, ranked for the chapter).
- `TARGETED_INDEX_WITH_TOC` (`G > 350` groups): dispatch one `chapter-drafter` with `index_file` (Top-K balanced per subsection) + `toc_file` (Global Cluster TOC of all remaining groups) + live `--search-facts` drill-down.
- `CAST_TABLE_SINGLE_AGENT` (`02_b_cast.md`): deterministic `cast_table.py --commit-batch '<JSON>' --strict-coverage -o <sections_dir>/02_b_cast.md` (Subject's circle + mutual acquaintances ONLY; exclude `[circle:interlocutor]` / interlocutor-only third parties, which stay in `chat_entities` only).

### Step 3: Concluding Summary Matrix, Dossier Header & Deterministic QA
1. **Chapters 7 & 1 (`07_matrix.md` + `01_dossier.md`):** Dispatch `dossier-editor` at the end (after `04_attachment_ocean.md`) to synthesize both `07_matrix.md` and `01_dossier.md` in one pass from SQLite baselines + `04_attachment_ocean.md`.
2. **Portrait Prompt (`08_portrait_prompt.md`):** Dispatch `portrait-prompter` (`Model: "inherit"`).
3. **Editorial QA (`editorial_qa.py --sections-dir ... --strict`):** Verifies zero OCEAN leakage, zero shard/English boilerplate headings, closed fences, no Mermaid/ASCII trees.

### Step 4: Automated Assembly & Delivery
```bash
python3 .agents/scripts/assemble_report.py \
  --sections-dir reports/<chat_id>_sections/ \
  -o reports/<chat_id>_personality_analysis.md \
  --check-gates
```
Verify exit code `0` and 2-level Polish `## Spis treści`.
