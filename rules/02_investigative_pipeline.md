---
trigger: always_on
---

# Pipeline Invariants & Coordinator Workflow (Dense Notation)

Syntax: `[SCOPE: REQUIRE x !FORBID y]`. `!` = forbidden. Per-stage worker procedures live in `project/agents/*.md` and `project/skills/*/SKILL.md`; this rule holds only global invariants and the Main Coordinator's orchestration map.

## 1. Global Invariants (All Agents)
- [STATELESS: `project/` = agent package; runtime config in `config/` (e.g. `config/embeddings_config.json`), DBs/runtime data in workspace root (`chat.db`, `data/chat.db`, `reports/`) !FORBID `*.db`, secrets, runtime artifacts inside `project/`]
- [TOOLCHAIN: REQUIRE all search/filter/read/context audits via `project/scripts/query_chat.py`, `checklist.py`, `thread_checklist.py`, `assemble_report.py` !FORBID ad-hoc `python3 -c "import sqlite3..."`, temp scrapers, raw SQL against chat data]
- [IPC: Stages 2/3/4/6 REQUIRE persist discoveries to SQLite (`staging_entities`, `inspected_threads`, `checklist.py`, `thread_checklist.py`, `discovered_facts`) or `reports/<chat_id>_sections/` !FORBID prose essays, quote dumps, reasoning transcripts in messages to supervisor]
- [HANDSHAKE: subagent reply <=5 lines, <=150 tokens: status | counts persisted | thread IDs / sphere / batch | blockers or "None"]
- [SUPERVISOR: REQUIRE reconstruct state from SQLite (`--pending-entities`, `checklist.py --status`, `thread_checklist.py --status`) !FORBID reconstructing from messages]
- [BATCHING: researcher workload 10–20 threads/worker, hard ceiling 20 !FORBID micro-shards <=5 threads (unless <10 threads remain task-wide); intentional exception: Stage 4 `forensic-thread-investigator` deep dives cap at <=10 threads/worker]
- [IN-FLIGHT-REGISTRATION: Tier 1 = stage entity immediately after unambiguous `-ts` evidence; Tier 2 = stage all entities immediately after reading `-t` transcript, before next thread !FORBID deferring registrations to batch end]
- [LATE-ENTITY: Stage 3/4 worker finds third party absent from `chat_entities` => REQUIRE `--stage-entity` !FORBID `--register-entity`]
- [FACTS: REQUIRE distinct facts + quote cascades via `--record-facts-batch` or `--record-fact` with multiple `--quote` !FORBID collapsing unrelated discoveries into one mega-fact; System-1 `choice` auto-attaches corroborating quotes to existing `fact_id`]
- [NO-DATA: unmentioned dimension after auditing assigned threads => `--set-status no_data` + notes = valid, passes `checklist.py --check` !FORBID unscoped archive-wide keyword hunting, redundant `--semantic`/`-s`]
- [STAGE-6-CLOSED: drafters/supervisors operate ONLY on DB facts (`discovered_facts`, `cluster_facts.py`, `--export-chapter-evidence`) !FORBID `query_chat.py --around`, `-t`, `-s`, `--semantic`]

## 2. Pre-Flight Gate (Main Coordinator ONLY)
- [PRE-FLIGHT: REQUIRE `python3 project/scripts/setup_config.py` exactly once at session start, before any ingestion/indexing/analysis; subagents !FORBID running it (config pre-verified)]
- Exit codes: `0` proceed | `2` halt, ask user to set OpenRouter key in `config/embeddings_config.json` | `3–6` report exact diagnostic (401 auth, 402 credits, 404 model, 6 network) and halt.
- [NON-ZERO: !FORBID any downstream script or raw data inspection]

## 3. Coordinator Workflow (branch `analiza-osobowosci`)
- [FAST-PATH: `chat.db` exists with `threads` > 0 => skip `db_builder.py`, start at B.1]
- [INCREMENTAL-UPDATE: new messages => `scripts/db_builder.py` + `scripts/vector_indexer.py --incremental` -> `python3 scripts/query_chat.py -C <chat_id> --watchdog-scan` (auto-skips cleared threads via `thread_entity_audit`; audits only new threads)]
- **B.1 Recon & Triage (Coordinator):** `query_chat.py -C <chat_id> --triage-status` (lean check; macro metrics delegated to `interlocutor-dyad-profiler` in B.2) -> System-1 `triage_threads.py` (`noul`, multi-label `covered_spheres: A-F`, conflict/salience flags) -> `python3 project/scripts/triage_threads.py -C <chat_id> --enrich`.
- **B.2 Entities:** skill `entity-watchdog-audit` + delegate `entity-supervisor` (`Model: "inherit"`). [COORDINATOR !FORBID processing mentions or registering entities directly] [WORKERS: stage via `--stage-entity`, `--record-thread-audit`, `--record-facts-batch` !FORBID writes to `chat_entities`; supervisor alone commits after `--conflation-audit`]. Done when `query_chat.py --check-watchdog-gate -C <chat_id>` exits 0.
- **B.3 Life Spheres:** skill `life-spheres-investigation` + delegate `sphere-supervisor` (`Model: "inherit"`).
- **B.4 Thread Delta Audit:** skill `subagent-thread-delta-audit` + delegate `thread-supervisor` (`Model: "inherit"`); init `python3 project/scripts/thread_checklist.py --init -C <chat_id>`.
- **B.5 Triple Hard-Stop Gate (Coordinator):** [DRAFTING: REQUIRE exit 0 on all three !FORBID chapter drafting before]
  ```bash
  python3 project/scripts/query_chat.py --check-watchdog-gate -C <chat_id>
  python3 project/scripts/thread_checklist.py --check -C <chat_id>
  python3 project/scripts/checklist.py --check -C <chat_id>
  ```
  - [LATE-DISCOVERY: watchdog exit 1 from entities staged in B.3/B.4 => wake `entity-supervisor` in Late-Discovery Reconciliation Mode: review `--pending-entities` (`--approve-entity`/`--merge-entity`/`--reject-entity`) -> `--conflation-audit` -> Phase B Salience Gate (`entity-deep-profiler` only if warranted) -> watchdog exit 0]
  - [SNAPSHOTS: !FORBID manual `facts_snapshot.md`; downstream reads `discovered_facts`/`chat_entities` via CLI]
  - Review custom sections: `python3 project/scripts/thread_checklist.py -C <chat_id> --list-custom-sections` -> pass approved ones to B.6.
- **B.6 Dossier:** skills `forensic-personality-frameworks` + `dossier-report-assembly`; delegate `dossier-supervisor` (`Model: "inherit"`) with `chat_id`, subject identifier, approved custom sections. Returns compiled report receipt (`assemble_report.py --check-gates`) + executive summary.
