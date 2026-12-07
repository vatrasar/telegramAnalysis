---
trigger: always_on
---

# Pipeline Invariants & Coordinator Workflow (Dense Notation)

Syntax: `[SCOPE: REQUIRE x !FORBID y]`. `!` = forbidden. Per-stage worker procedures live in `.agents/agents/*.md` and `.agents/skills/*/SKILL.md`; this rule holds only global invariants and the Main Coordinator's orchestration map.

## 1. Global Invariants (All Agents)
- [STATELESS: `.agents/` = agent package; runtime config in `config/` (e.g. `config/embeddings_config.json`), DBs/runtime data in workspace root (`chat.db`, `data/chat.db`, `reports/`) !FORBID `*.db`, secrets, runtime artifacts inside `.agents/`]
- [TOOLCHAIN: REQUIRE all search/filter/read/context audits via `.agents/scripts/query_chat.py`, `checklist.py`, `thread_checklist.py`, `assemble_report.py` !FORBID ad-hoc `python3 -c "import sqlite3..."`, temp scrapers, raw SQL against chat data]
- [ISOLATION: multi-chat DBs REQUIRE `-C <chat_id>` on all queries/writes (`-C all` allowed ONLY for intentional read-only cross-chat lookups); multi-subject profiling on the same chat REQUIRE `--subject "<name>"` on `checklist.py`, `thread_checklist.py`, `--subject-brief`/`--refresh-subject-brief`, `--record-fact`/`--record-facts-batch`, `cast_table.py`, `plan_chapter_draft.py`, `portrait_context.py`, `assemble_report.py` + explicit owner in third-party roles (e.g. `"Ismi's ex-partner"`, never ambiguous `"ex-partner"`)]
- [IPC: Stages 2/3/4/6 REQUIRE persist discoveries to SQLite (`staging_entities`, `inspected_threads`, `checklist.py`, `thread_checklist.py`, `discovered_facts`) or `reports/<chat_id>_sections/` !FORBID prose essays, quote dumps, reasoning transcripts in messages to supervisor]
- [HANDSHAKE: subagent reply <=5 lines, <=150 tokens: status | counts persisted | thread IDs / sphere / batch | blockers or "None"]
- [SUPERVISOR: REQUIRE reconstruct state from SQLite (`--pending-entities`, `checklist.py --status`, `thread_checklist.py --status`) !FORBID reconstructing from messages]
- [BATCHING: researcher workload 10–20 threads/worker, hard ceiling 20 !FORBID micro-shards <=5 threads (unless <10 threads remain task-wide); intentional exception: Stage 4 `forensic-thread-investigator` deep dives cap at <=10 threads/worker]
- [IN-FLIGHT-REGISTRATION: Tier 1 = stage entity immediately after unambiguous `-ts` evidence; Tier 2 = stage all entities immediately after reading `-t` transcript, before next thread !FORBID deferring registrations to batch end]
- [LATE-ENTITY: Stage 3/4 worker finds third party absent from `chat_entities` => REQUIRE `--stage-entity` !FORBID `--register-entity`]
- [DUPLICATE-FLAG: any investigator seeing proof that two registered entities in `--entity-briefs` (e.g. `Caleb` + `CJ`) are the SAME person => REQUIRE `query_chat.py -C <chat_id> --flag-duplicate-entity "<A>" "<B>" --reason "[#ID] <proof>" --fact-thread <tid>`]
- [FACTS: REQUIRE distinct facts + quote cascades via `--record-facts-batch` or `--record-fact` with multiple `--quote` !FORBID collapsing unrelated discoveries into one mega-fact; System-1 `choice` auto-attaches corroborating quotes to existing `fact_id`]
- [NO-DATA: unmentioned dimension after auditing assigned threads => `--set-status no_data` + notes = valid, passes `checklist.py --check` !FORBID unscoped archive-wide keyword hunting, redundant `--semantic`/`-s`]
- [STAGE-6-CLOSED: drafters/supervisors operate ONLY on DB facts (`discovered_facts`, `cluster_facts.py`, `--export-chapter-evidence`) !FORBID `query_chat.py --around`, `-t`, `-s`, `--semantic`]

## 2. Pre-Flight Gate (Main Coordinator ONLY)
- [PRE-FLIGHT: REQUIRE `python3 .agents/scripts/setup_config.py` exactly once at session start, before any ingestion/indexing/analysis; subagents !FORBID running it (config pre-verified)]
- Exit codes: `0` proceed | `2` halt, ask user to set OpenRouter key in `config/embeddings_config.json` | `3–6` report exact diagnostic (401 auth, 402 credits, 404 model, 6 network) and halt.
- [NON-ZERO: !FORBID any downstream script or raw data inspection]

## 3. Coordinator Workflow (branch `analiza-osobowosci`)
- [FAST-PATH: `chat.db` exists with `threads` > 0 => skip `db_builder.py`, launch workflow directly]
- [PRIMARY-ORCHESTRATION: full personality profiling REQUIRE `run_workflow` with `ScriptPath: "<workspace>/.agents/workflows/run_pipeline.py"` and `Args: {"chat_id": "<chat_id>", "subject": "<subject>", "mode": "full|vextra|atena"}` (omit `chat_id`/`subject` to auto-detect from `chat.db`; `mode` defaults to `"full"`). !FORBID manually replicating Stages 1–6 via supervisor subagents when `run_workflow` is available.]
  - `mode="full"` (default): Stages 0–6 on `(chat_id, subject)`.
  - `mode="vextra"`: `Args: {"mode": "vextra", "chat_id": "<chat_id>", "subject": "<subject>"}` — extraction-only Stages 0–5 (skips drafting `03_*.md` and Stage 6); repeatable across multiple chats for the same `subject`.
  - `mode="atena"`: `Args: {"mode": "atena", "subject": "<subject>"}` — synthesis-only Stage 6 across all chats analyzed for `subject` (gate checks + cross-chat `entity-reconciler` + unified brief if >1 chat + Chapter 3 `03_a`–`03_g` active spheres synthesis + final assembly).
  - `[RESUME]`: `resume=True` (default) uses SQLite `pipeline_checkpoints` + DB state to skip completed sub-stages and auto-retries a subagent once if it ends without `finish`; override entry via `start_stage=0..6` or `start_substage` (`2a_watchdog|2a_reconcile|2b_dyad|2c_disambiguate|2_gate1|3a_extract|3b_synthesize|3_spheres|4a_triage|4b_forensic|4c_curate|5a_late_reconcile|5b_deep_profile|5_gates|6_chapters|6_matrix|6_assemble`).
- [INCREMENTAL-UPDATE: new messages => `.agents/scripts/db_builder.py` + `.agents/scripts/vector_indexer.py --incremental` -> `python3 .agents/scripts/query_chat.py -C <chat_id> --run-entity-watchdog` -> `--disambiguate-identifiers` (resumes via `watchdog_scan_progress`)]
- [MANUAL-FALLBACK (single-stage runs or environments without `run_workflow`):
  - **B.1:** `query_chat.py -C <chat_id> --triage-status` -> `triage_threads.py` -> `triage_threads.py -C <chat_id> --summarize-only`.
  - **B.2:** skill `entity-watchdog-audit` + `entity-supervisor` (`Model: "inherit"`); runs `--run-entity-watchdog` + `entity-reconciler` + `interlocutor-dyad-profiler` + `--disambiguate-identifiers` until `--check-watchdog-gate` exits 0.
  - **B.3:** `sphere-supervisor` (`Model: "inherit"`) + `life-sphere-investigator` workers (criteria via `checklist.py --list --sphere <Letter> --detailed`); on completion run `query_chat.py -C <chat_id> --refresh-subject-brief --stage post_stage3 --brief-mode profiling`.
  - **B.4:** skill `subagent-thread-delta-audit` + `thread-supervisor` (`Model: "inherit"`); init `thread_checklist.py --init -C <chat_id>`.
  - **B.5:** Stage 5 Late-Discovery + `--entity-salience-report` + `--plan-deep-profile-batches` (`entity-deep-profiler` DB-first + residual unaudited threads) + Triple Hard-Stop Gate (`--check-watchdog-gate`, `thread_checklist.py --check`, `checklist.py --check` all exit 0; `!FORBID` manual `facts_snapshot.md`; review `--list-custom-sections`); then run `query_chat.py -C <chat_id> --refresh-subject-brief --stage pre_stage6 --brief-mode profiling`.
  - **B.6:** skills `forensic-personality-frameworks` + `dossier-report-assembly` + `dossier-supervisor` (`Model: "inherit"`).]
