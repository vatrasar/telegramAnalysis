---
name: dossier-report-assembly
description: >-
  Blueprint, section templates, and assembly tools (assemble_report.py) for final psychological personality
  profiles. Use when drafting or compiling final dossiers.
---

# Dossier Report Blueprint & Assembly

[INVARIANTS: rules 01+02 apply in full (pruning, fact-pinning, Stage-6 closed synthesis, Triple Hard-Stop Gate)]
[LANGUAGE: REQUIRE Polish by default]
[STRUCTURE: REQUIRE modular section files in `reports/<chat_id>_sections/` -> automated assembly via `assemble_report.py`]

## 1. The 9 Core Dossier Components

### 1. Executive Summary & Opening Motto
- **Opening Motto:** verbatim quote capturing core philosophy / existential longing.
- **Case File Header:** subject name/alias, Attachment Style, Big Five (OCEAN) summary (e.g. *O: High, C: High, E: Low, A: Low-Mod, N: High*), date range, total message volume.
- **Executive Summary:** psychological portrait, central conflicts, core defense architecture, primary relational thesis.

### 2. Biographical Dossier & Life Timeline
- Chronological origin story: childhood, family discipline, education, relationships, formative crucibles.
- [TIMELINE: REQUIRE hierarchical Markdown bullets !FORBID ASCII trees, Mermaid]
  ```markdown
  ### 📅 Chronological Life Timeline
  * **[Year / Date Span] — [Phase or Formative Theme Title]**
    * **[Specific Event / Crucible]:** Detailed narrative, psychological impact, and verbatim anchor `[#ID | YYYY-MM-DD]`.
    * **[Additional Dynamic]:** Context and observations.
  ```

### 3. Cast of Characters (Relational Constellation)
- [CAST-TABLE: REQUIRE deterministic SQLite-staged pipeline !FORBID freehand Markdown table, unverified political/psychological filler labels]
  - Flow: `query_chat.py -C <chat_id> --entity-briefs [--ids ...]` -> `cast_table.py -C <chat_id> --upsert-batch ...` (stages to `cast_table_drafts`) -> `cast_table.py -C <chat_id> --verify` (validates `#ID`/dates vs `messages` + System-1 Decisions API ownership/context vs `chat_entities`) -> `cast_table.py -C <chat_id> --render` (`02_cast.md`).
- Rendered 3-column table:
  ```markdown
  | Postać / Rola | Identyfikacja i Status | Główne Motywy i Dynamika Relacyjna |
  | :--- | :--- | :--- |
  | **[Postać / Rola]** | [Zweryfikowane fakty, status, kontekst] | [Powracające motywy, dynamika, punkty tarć] |
  ```

### 4. Core Thematic Life Spheres Chapters
- Domains surfaced in logs (e.g. Social Matrix, Work & Ambition, Worldview & Tech, Family Roots, Leisure & Animals); omit unmentioned spheres (rule 01 PRUNING).
- [CHAPTER-SCHEMA: REQUIRE 4-part Thesis-First headings]
  1. `### 📌 The Core Thesis` (2–3 bold definitive sentences)
  2. `### 🧠 In-Depth Psychological Analysis` (mechanisms, ego defenses, developmental roots)
  3. `### 🔍 Verbatim Evidence & Case Studies` (anchored quotes `[#ID | YYYY-MM-DD]`)
  4. `### 💡 Key Takeaway` (1–2 punchy practical sentences)

### 5. Attachment Style Diagnosis
- Primary + secondary style (`Secure`, `Anxious-Preoccupied`, `Dismissive-Avoidant`, `Fearful-Avoidant`).
- Detail: deactivating strategies, protest behaviors, intimacy ceilings, geographic/relational buffers.

### 6. Big Five Personality Model (OCEAN)
- [OCEAN: REQUIRE rate all 5 spectrums (`Low`, `Moderate`, `High`) with conversational markers !FORBID MBTI types]

### 7. Tactical Communication & De-escalation Playbook
- **Emotional Triggers (Red Buttons):** words, attitudes, scenarios sparking defensive regression, anger, or withdrawal.
- **Early Warning Indicators:** subtle frequency/tone shifts preceding escalation.
- **Acute Phase Step-by-Step Procedure:** de-escalation rules (mandatory cooldown windows, emotional validation phrasing, verbal minimalism).
- **Categorical Do's and Don'ts:** best practices vs forbidden behaviors grounded in chat case studies.
- **Boundary Enforcement:** constructive confrontation formulas setting limits without triggering abandonment panic.

### 8. Statement Reliability Index & Defenses
- **Statement Reliability Index:** ironclad declarations vs wishful thinking, temporary venting, or phantom plans.
- **Cognitive Blind Spots:** chronic misperceptions of own behavior / impact on others.
- **Unspoken Core Need:** primary unvoiced emotional hunger.
- **Defusing Cognitive Distortions & Manipulation:** response templates neutralizing blame-shifting, minimization, double binds.

### 9. Concluding Summary Matrix
```markdown
## Summary Matrix

| Wymiar Psychologiczny | Obserwowane Zachowanie | Źródło Rozwojowe i Ukryty Sens |
| :--- | :--- | :--- |
| **Big Five (OCEAN)** | [np. O: High, C: High, E: Low, A: Low-Mod, N: High] | [np. Intelektualizacja i perfekcjonizm jako zbroja przed chaosem emocjonalnym] |
| **Styl Przywiązania** | [np. Lękowo-Unikający (Pancerz deaktywacyjny do momentu silnej więzi)] | [np. Obserwacja uwięzionego małżeństwa matki; wczesna parentyfikacja] |
| **Postawa Społeczna** | [np. Wąski krąg zaufanych; bezwzględny door-slamming przy nielojalności] | [np. Ochrona przed zdradą; unikanie odsłonięcia przed przypadkowymi kontaktami] |
| **Odpowiedzialność** | [np. Warunkowe przeprosiny ("Przepraszam JEŚLI"); intelektualizacja] | [np. Perfekcjonistyczne superego, w którym błąd wywołuje paraliżujący wstyd] |
| **Niezaspokojona Potrzeba**| [np. Pragnienie bezwarunkowej akceptacji bez konieczności udowadniania wartości] | [np. Dziecięca aprobata uzależniona wyłącznie od wybitnych osiągnięć] |
```

## 2. Modular Section Drafting & Supervisory Assembly Workflow (Step B.6)

Orchestrated by `dossier-supervisor` after Main Coordinator clears Step B.5 (Triple Hard-Stop Gate + custom section approval):

### Step 1: Section Roadmap Initialization
`dossier-supervisor` receives `chat_id`, subject identifier, and approved custom sections; audits existing sections (e.g. `03_<letter>_*` from Step B.3):
```
reports/<chat_id>_sections/
├── 01_dossier.md                 # Executive summary & biographical timeline
├── 02_cast.md                    # Cast of characters relational constellation table
├── 03_<letter>_<name>.md         # Core life spheres (pre-synthesized in Step B.3)
├── 03_custom_<slug>.md           # Approved custom sections passed by Main Coordinator
├── 04_attachment_ocean.md        # Attachment style diagnosis & Big Five ratings
├── 05_tactical_playbook.md       # Tactical Communication & De-escalation Playbook (Ch. 7)
├── 06_reliability_and_defenses.md# Statement Reliability Index & Defenses (Ch. 8)
└── 07_matrix.md                  # Concluding Summary Matrix (Ch. 9)
```

### Step 2: Parallel Chapter Drafting
- [DISPATCH: REQUIRE one `chapter-drafter` (`Model: "inherit"`) in parallel per narrative, clinical, tactical, and custom chapter !FORBID per-subsection subagents]
- Worker flow: pull pre-verified SQLite data (`--entity-briefs`, `checklist.py --conclusions`, `--export-chapter-evidence`, `cluster_facts.py --threshold 20 --json` when needed) -> draft complete chapter to `reports/<chat_id>_sections/<chapter_filename>.md` -> run System-1 epistemic audit:
  ```bash
  python3 project/scripts/audit_epistemic.py -f reports/<chat_id>_sections/<chapter_filename>.md
  ```

### Step 3: Synthesis, QA & Gate-Checked Assembly
1. `dossier-supervisor` writes `07_matrix.md` and audits all drafts (closed code fences, `[#ID | YYYY-MM-DD]` citations, no Mermaid/ASCII trees).
2. Compile final report (verifies all 3 gates, fence closure, structural completeness; auto-generates TOC):
```bash
python3 project/scripts/assemble_report.py \
  --sections-dir reports/<chat_id>_sections/ \
  -o reports/<chat_id>_personality_analysis.md \
  --check-gates
```

## 3. Final Verification Gate
- [FINAL-CHECK: REQUIRE all true before delivery]
  - Triple Hard-Stop Gate exit 0 (rule 02 B.5: `query_chat.py -C <chat_id> --check-watchdog-gate`, `thread_checklist.py --check -C <chat_id>`, `checklist.py --check -C <chat_id>`).
  - All 9 components present; written in Polish by default.
  - 4-part Thesis-First headings on all thematic chapters; unmentioned spheres omitted without placeholders.
  - Timeline = Markdown bullets only (no Mermaid/ASCII); Cast table anchored with `[#ID | YYYY-MM-DD]`.
  - `assemble_report.py` exited 0.
