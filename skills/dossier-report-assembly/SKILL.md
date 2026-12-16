---
name: dossier-report-assembly
description: >-
  Blueprint, 7-chapter structure, Pre-Reduce/Tree-Reduce flow, and assembly tools (assemble_report.py) for final psychological profiles.
---

# Dossier Report Blueprint & Assembly

[INVARIANTS: rules 01+02+06 apply in full (pruning, fact-pinning, Stage-6 closed synthesis, Triple Hard-Stop Gate, OCEAN isolation)]
[LANGUAGE: REQUIRE Polish by default (except English painterly prompt in `08_portrait_prompt.md`)]
[STRUCTURE: REQUIRE modular section files in `reports/<chat_id>_sections/` -> automated assembly via `assemble_report.py`]

## 1. The 7-Chapter Blueprint + AI Custom Chapters

### Chapter 1 (`01_dossier.md`): Karta Profilu i Synteza Wykonawcza
- **Opening Motto:** verbatim quote capturing core philosophy (`> *"..."* — <Podmiot> [#ID | YYYY-MM-DD]`).
- **Case File Header (`### 1.1. Karta Sprawy i Metryka Badania`):** subject, date range, message volume, Attachment Style, 1-row OCEAN summary.
- **Executive Summary (`### 1.2. Synteza Wykonawcza`):** 4–5 core theses (central conflicts, primary defense architecture, relational thesis; NO block quotes, NO OCEAN deep dive).

### Chapter 2 (`02_a_timeline.md` + `02_b_cast.md`): Oś Czasu i Obsada Postaci
- **`02_a_timeline.md` (`### 2.1. Chronologiczna Oś Czasu`):** single unified chronological list grouped by years/phases as nested Markdown bullets with `[#ID | YYYY-MM-DD]` anchors.
- **`02_b_cast.md` (`### 2.2. Obsada Postaci`):** deterministic SQLite-staged pipeline via `cast_table.py --commit-batch '<JSON>' --strict-coverage -o <sections_dir>/02_b_cast.md` (atomic upsert + verify + render; `!FORBID` hand-writing). Include ONLY chat participants (Subject, Primary Interlocutor) and Stage 5 Deep-Profiled Subject/mutual entities (`deep_profiled=1`); exclude non-deep-profiled minor figures and third parties exclusive to interlocutor's private circle (`[circle:interlocutor]` stays in `chat_entities` only for anti-hallucination grounding).

### Chapter 3 (`03_<letter>_<name>.md`): Sfery Życia (Fakty i Zachowania)
- Domains surfaced in logs (`03_a_social_matrix.md` .. `03_g_health_and_somatics.md`); omit `no_data` spheres.
- **3-part Polish analytical rhythm:** `#### 📌 Teza` -> `#### 🧠 Omówienie` -> `#### 🔍 Cytaty` (NO `Key Takeaway`, NO OCEAN).
- **Custom Chapters (`03_custom_<slug>.md`):** AI-proposed special chapters for cross-cutting themes requiring dedicated focus (`## Rozdział Specjalny: <Tytuł>`).

### Chapter 4 (`04_attachment_ocean.md`): Profil Psychologiczny — Styl Przywiązania i Wielka Piątka (OCEAN)
- **ONLY chapter in the report analyzing Big Five / OCEAN or using clinical Attachment Theory labels** (`styl przywiązania`, `Fearful-Avoidant`, `Dismissive-Avoidant`, `lękowo-unikający`, `Bowlby/Ainsworth`). All other chapters must describe concrete behaviors without repeating these labels (except 1-row table summaries in `01_dossier.md` and `07_matrix.md`).
- Clean logical subsections: `### 4.1. Styl Przywiązania` (`Secure`, `Anxious-Preoccupied`, `Dismissive-Avoidant`, `Fearful-Avoidant`), `### 4.2. Otwartość (O)`, `### 4.3. Sumienność (C)`, `### 4.4. Ekstrawersja (E)`, `### 4.5. Ugodowość (A)`, `### 4.6. Neurotyczność (N)` (each with `Low/Moderate/High` + subscale table where helpful), `### 4.7. Triangulacja i Archetypy Relacyjne`.

### Chapter 5 (`05_reliability_and_defenses.md`): Mechanizmy Obronne, Ślepe Plamki i Wiarygodność Deklaracji
- `### 5.1. Indeks Wiarygodności Deklaracji` (comparison table: declared vs. observed behavior).
- `### 5.2. Ślepe Plamki Poznawcze`, `### 5.3. Niewypowiedziana Potrzeba Podstawowa`, `### 5.4. Mechanizmy Obronne i Neutralizacja Zniekształceń` (3-part Polish rhythm + response templates; NO OCEAN).

### Chapter 6 (`06_tactical_playbook.md`): Praktyczny Playbook Komunikacyjny
- Tables and actionable lists ONLY (`### 6.1. Wyzwalacze Emocjonalne i Wczesne Sygnały`, `### 6.2. Procedura Deeskalacji w Fazie Ostrej`, `### 6.3. Kategoryczne Do's & Don'ts`, `### 6.4. Konstruktywne Stawianie Granic`; NO long essays, NO OCEAN).

### Chapter 7 (`07_matrix.md`), Chapter 1 (`01_dossier.md`) & Appendix (`08_portrait_prompt.md`)
- `07_matrix.md` & `01_dossier.md`: synthesized together at the end of Stage 6 by `dossier-editor` after `04_attachment_ocean.md` so OCEAN/Attachment baselines match verbatim (`07_matrix.md`: `## 7. Zbiorcza Macierz Podsumowująca`; `01_dossier.md`: motto, Case File Header table, 4–5 crisp theses in `### 1.2. Synteza Wykonawcza`).
- `08_portrait_prompt.md`: `## Dodatek: Portret Symboliczny (Prompt Obrazu)` (`portrait-prompter`).

## 2. Scalable Knowledge Flow & Assembly (Stage 6)
1. **Plan (`plan_chapter_draft.py -C <chat_id> --chapter <name> --json`, 0 reducer subagents):**
   - `INDEX_SINGLE_PASS` (`G <= 350` groups): writes chapter-ranked 1-line group index -> single `chapter-drafter` zooms in via `--export-facts --fact-ids ...`.
   - `TARGETED_INDEX_WITH_TOC` (`G > 350` groups): writes per-subsection balanced Top-K index + Global Cluster TOC of all remaining groups -> single `chapter-drafter` drills down via `--search-facts` and `--export-facts --fact-ids ...`.
2. **Audit (`audit_epistemic.py` + `editorial_qa.py --strict`):** enforces epistemic invariants, OCEAN isolation, clean Polish headings (no word-count caps, repeated `#ID` quotes allowed).
3. **Assemble (`assemble_report.py --sections-dir ... -o ... --check-gates`):** normalizes `#` / `##` / `###` / `####`, generates 2-level Polish `## Spis treści`.
