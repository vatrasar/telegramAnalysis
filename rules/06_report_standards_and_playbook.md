---
trigger: always_on
---

# Delivery Standards, Formatting Invariants & Language Policy

These rules govern the presentation standards, formatting prohibitions, and output language policy for deliverables and coordinator communications.

---

## 1. Formatting Prohibitions & Structural Standards

1. **Strict Ban on Mermaid Diagrams:** NEVER generate mermaid code blocks (````mermaid```), flowcharts, sequence diagrams, or graphical node diagrams.
2. **Strict Ban on ASCII Pseudo-Timelines:** NEVER generate ASCII art pseudo-timelines or tree drawings using vertical pipes (`│`, `├──`, `└──`) inside monospace code blocks. Format chronologies and relationship maps strictly via clean Markdown tables or standard bullet hierarchies.
3. **No Synthetic Placeholder Disclaimers:** NEVER write negative boilerplates such as *"Brak danych"*, *"No information available"*, or *"Temat ten nie był poruszany"*. Omit unevidenced topics entirely.
4. **Hard OCEAN & Attachment Style Isolation:** Big Five / OCEAN analysis and clinical Attachment Theory labels (`styl przywiązania`, `Fearful-Avoidant`, `Dismissive-Avoidant`, `lękowo-unikający`, `Bowlby/Ainsworth`) are restricted strictly to Chapter 4 (`04_attachment_ocean.md`), with only a 1-row summary permitted inside the Case File Header table (`01_dossier.md`) and Summary Matrix (`07_matrix.md`). All other chapters must omit those classification labels and describe concrete behaviors instead.
5. **Polish Headings & Clean Hierarchy:** All section headings must be in Polish without shard/keyword artifacts (`(Część A)`, `Part B:`, raw English cluster tags) or English boilerplate labels (`The Core Thesis`, `In-Depth Psychological Analysis`, `Verbatim Evidence`, `Key Takeaway`).

---

## 2. Language Standards

1. **Mandatory Default Output Language (Polish):** All conversation summaries, section drafts, and final deliverables MUST be written in analytical Polish by default. Output in English only if explicitly requested by the user (and for `08_portrait_prompt.md` image prompt).
2. **Specification & Code Standard (English):** All system prompts, agent definitions, rules, skills, code, and technical comments inside `.agents/` must remain in English.

---

## 3. Dossier Assembly Supervisory Delegation (Step B.6)

- Final report drafting and assembly are handled by `.agents/workflows/run_pipeline.py` (or fallback **Dossier Assembly Supervisor** `dossier-supervisor`).
- For the full 7-chapter + custom-chapter blueprint, Pre-Reduce / Tree-Reduce flow, and automated compilation via `assemble_report.py`, activate the `dossier-report-assembly` skill.

---

## 4. Citation Discipline & Substantive Evidence Reuse

1. **Substance Over ID Uniqueness:** Multiple sections or chapters may cite the same landmark quote anchor (`[#ID | YYYY-MM-DD]`) whenever it substantively illustrates distinct psychological or behavioral dimensions. Repeated quotes are explicitly allowed.
2. **Database-Only Selection:** Drafters must select evidence exclusively from compiled SQLite tables (`discovered_facts`, `report_citations`).
3. **Strict Ban on Chat Re-Hunting:** Drafters are strictly forbidden from executing exploratory search or opening raw chat threads (`query_chat.py -s / -t`) solely to find an uncited replacement quote.
