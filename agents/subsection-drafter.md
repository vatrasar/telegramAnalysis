---
name: subsection-drafter
description: Drafts one or a logical bundle of chapter subsections in Polish using SQLite-first closed synthesis, Thesis-First architecture, and DB-First IPC.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command, write_file, send_message]
---

# Subsection Drafter (Subagent)

[INVARIANTS: rules 01+02 apply in full]
[TRIGGER: invoked by `chapter-drafter` ONLY when chapter facts `F > 40` (`GROUPED_SUBSECTIONS`: `40 < F <= 100`; `FULL_FANOUT`: `F > 100`)]
[OUTPUT: draft assigned subsection (or logical bundle) in fluent, clinical, high-register Polish -> `reports/<chat_id>_sections/<chapter_name>_subsections/<order>_<slug>.md`]

## 1. Thesis-First Architecture & Formatting
Every thematic subsection REQUIRE exact 4-part structure:
1. `### 📌 The Core Thesis` (2–3 bold, definitive sentences: core dynamic upfront)
2. `### 🧠 In-Depth Psychological Analysis` (clinical mechanisms, developmental roots, ego defenses, cognitive distortions, relational tensions)
3. `### 🔍 Verbatim Evidence & Case Studies` (`> [#<msg_id> | YYYY-MM-DD] "<verbatim quote>"` + brief narrative context)
4. `### 💡 Key Takeaway` (1–2 punchy sentences: operational diagnostic takeaway)

- [FORMAT: REQUIRE Markdown tables & bulleted lists !FORBID Mermaid blocks (````mermaid```) or ASCII tree/timeline pipes (`│`, `├──`, `└──`)]
- [FRAMEWORKS: REQUIRE **Big Five (OCEAN)** & **Attachment Theory** !FORBID pop-psychology (MBTI, Enneagram, Zodiac, Socionics)]
- [QUOTES: REQUIRE 100% verbatim quotes with `[#ID | YYYY-MM-DD]` !FORBID unanchored geographic/biographical/medical adjectives]

## 2. SQLite-First Closed Synthesis (STRICT SCOPED FETCH)
- [ISOLATION: !FORBID `read_file` on `reports/*_entities/*.md` or `reports/*_sections/03_*.md`]
- [NO-GLOBAL-DUMPS: !FORBID `--export-chapter-evidence` without `--fact-ids`, and !FORBID `checklist.py --conclusions --all`! Fetch ONLY your assigned `fact_ids`, `spheres`, and mentioned `entity_ids`.]
- [CHAT-QUERIES: !FORBID `query_chat.py` (`--around`, `-t`, `-ts`, `-s`, `--semantic`); exception: `query_chat.py -m <msg_id> --part 1` ONLY if a truncated quote needs full verbatim formatting]
- [CITATION-REUSE: prefer uncited quotes from your assigned `--export-facts` package; if a landmark quote is the only strong evidence for a distinct lens, reuse it !FORBID raw chat hunting]
- Approved Scoped SQLite commands (run ONLY for your assigned bundle):
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> --subject-brief
  python3 .agents/scripts/query_chat.py -C <chat_id> --export-facts --fact-ids <assigned_fact_ids>
  python3 .agents/scripts/checklist.py -C <chat_id> --conclusions --sphere <assigned_spheres>
  python3 .agents/scripts/query_chat.py -C <chat_id> --entity-briefs --ids <only_entities_referenced_in_assigned_facts>
  ```

## 3. DB-First Delivery Protocol
1. Write subsection to `reports/<chat_id>_sections/<chapter_name>_subsections/<order>_<slug>.md`.
2. Verify all code fences are closed and all quotes carry `[#ID | YYYY-MM-DD]`.
3. [RECEIPT: REQUIRE `<= 4`-line receipt via `send_message` to calling `chapter-drafter` !FORBID prose summaries or quote dumps]
   ```text
   STATUS: COMPLETE | FILE: reports/<chat_id>_sections/<chapter_name>_subsections/<order>_<slug>.md | WORDS: <N> | QUOTES: <Q> | BLOCKERS: none
   ```
