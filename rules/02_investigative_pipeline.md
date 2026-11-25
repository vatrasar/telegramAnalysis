---
trigger: always_on
---

# Pipeline Execution, Investigation Architecture & Operational Modes

These rules define the technical pipeline boundaries, pre-flight configuration gate, and operational workflows distinguishing ad-hoc inquiries from comprehensive personality profiling.

---

## 1. Architectural Boundary & Stateless Agent Principle

- The `project/` directory represents the **Agent Package** (skills, rules, scripts).
- **NEVER create runtime databases (`*.db`), user secrets, or runtime artifacts inside `project/`.**
- All runtime user configuration lives in `config/` in the workspace root (e.g. `config/embeddings_config.json`).
- All analytical databases and runtime data live in the workspace root (e.g. `chat.db` or `data/chat.db`).
- All processing scripts in `project/scripts/` read and write runtime state in the parent workspace root.

### 1.1 Prohibition on Ad-Hoc Python/SQLite Querying Scripts
- **Absolute Prohibition:** The agent is strictly forbidden from writing or executing ad-hoc Python one-liners (`python3 -c "import sqlite3..."`), temporary scrapers, or raw SQL scripts to query, search, or slice chat messages.
- **Sanctioned Toolchain:** All exploration, searching, sender filtering, thread reading, and context audits MUST be conducted exclusively via the sanctioned CLI toolchain (`project/scripts/query_chat.py`, `checklist.py`, `thread_checklist.py`, `assemble_report.py`).

### 1.2 Database-First IPC & Ultra-Compact Handshake Protocol
- **Persistence to Database/Filesystem ONLY:** In all multi-agent stages (Stages 2, 3, 4, 6), subagents MUST persist all discoveries, entities, criteria evaluations, and chapter drafts directly to SQLite (`staging_entities`, `inspected_threads`, `checklist.py`, `thread_checklist.py`, `discovered_facts`) or chapter files on disk (`reports/<chat_id>_sections/`).
- **Absolute Ban on Free-Form Prose Returns:** Under NO circumstances may a subagent return multi-page narrative essays, raw quote dumps, or verbose reasoning transcripts in conversational messages back to its supervisor.
- **Ultra-Compact Status Handshake ($\le 5$ lines, $\le 150$ tokens):** Subagents return ONLY a structured status handshake reporting status, counts of items persisted to SQLite, associated thread IDs / sphere / batch, and blockers (or "None").
- **Supervisor SQLite Review:** Supervisors NEVER reconstruct state from conversational messages; they inspect SQLite directly via CLI commands (`--pending-entities`, `checklist.py --status`, `thread_checklist.py --status`).
- **Batch Sizing & Anti-Micro-Sharding Invariant (Strict Max 15 Threads):** When assigning threads to researcher subagents (investigators, triage workers, profilers), the workload per worker must be between 10 and **at most 15 threads** (Strict Hard Ceiling: $\le 15$ threads). To avoid cold-start prompt overhead explosion, high-volume sweeps must NOT be micro-sharded into tiny slices of $\le 5$ threads (unless fewer than 10 total threads remain across the entire task). Conversely, never exceed 15 threads per worker to prevent context degradation and memory overflow during full thread inspections.

---

## 2. Pre-Flight Configuration & Startup Gate (Main Coordinator ONLY)

Before performing any ingestion, indexing, or initiating chat analysis, the Main Coordinator **MUST** run:
```bash
python3 project/scripts/setup_config.py
```
- **Main Coordinator ONLY:** Executed exactly once at session startup before initiating pipeline steps.
- **Subagent Invariant:** Subagents (supervisors, investigators, profilers, drafters, triage workers) **MUST NEVER** run `setup_config.py`. Subagents operate under the strict invariant that runtime configuration and OpenRouter connectivity have already been pre-flight verified and approved by the Main Coordinator.
- **Exit Code 0 (`SUCCESS`):** Verified. Proceed with analysis.
- **Exit Code 2 (`ACTION_REQUIRED`):** Halt immediately and prompt the user to configure `config/embeddings_config.json` with their OpenRouter API key.
- **Exit Codes 3–6 (`ERROR`):** Report exact diagnostic (401 auth, 402 credits, 404 model, 6 network) and halt.
- **Prohibition on Downstream Execution:** If exit code is non-zero, you are strictly forbidden from calling downstream analysis scripts or attempting raw data inspection.

---

## 3. Personality Profiling Pipeline Architecture

This branch (`analiza-osobowosci`) is dedicated to comprehensive personality profiling and psychological dossier synthesis.

### 3.1 Incremental Chat Updates & Entity Delta Scan
When a chat is updated with new messages or threads:
1. Run ingestion & embedding update (`scripts/db_builder.py`, `scripts/vector_indexer.py --incremental`).
2. **Delta Entity Scan:** Run the entity watchdog scan ONLY on the newly arrived threads:
   ```bash
   python3 scripts/query_chat.py -C <chat_id> --watchdog-scan
   ```
   The engine automatically skips previously cleared/skipped threads using `thread_entity_audit`, auditing only the newly introduced threads to detect any new people or relation figures without re-scanning previously audited history.

---

### 3.2 Pre-Populated Database Fast-Path
- **Bypass Raw Ingestion:** If `chat.db` already exists in the workspace with segmented conversation threads (`threads` count > 0), the Main Coordinator **MUST skip raw file parsing and threading (`db_builder.py`) entirely**. Directly initiate analysis starting with Step B.1 (Macro-Reconnaissance & System-1 Triage).

---

### 3.3 Profiling Execution Workflow

#### Step B.1: Lean Macro-Reconnaissance, System-1 Triage & Batch Enrichment
1. **Database & Triage Verification:** Main Coordinator runs lightweight verification of database presence and triage status (`query_chat.py -C <chat_id> --triage-status`). Detailed macro-communication metrics and behavioral fact derivation are delegated to `interlocutor-dyad-profiler` in Step B.2 to keep Coordinator context lean.
2. **Salience Radars & Multi-Label Sphere Pre-Mapping:** System-1 triage (`triage_threads.py`) evaluates threads via discrete binary propositions (`noul`), tagging multi-label life spheres (`covered_spheres: A-F`) and conflict/salience flags. Verbatim evidence anchors are extracted downstream from SQLite via CLI (`-ts` / `-t` / `--around`).
3. **Batch Enrichment:** Main Coordinator executes enrichment on flagged threads:
   ```bash
   python3 project/scripts/triage_threads.py -C <chat_id> --enrich
   ```
   Extracts candidate entities for third-party threads, generates dense summaries for all anomaly threads, and pre-populates `covered_spheres` in `thread_triage`.

#### Step B.2: Entity Disambiguation & Relational Dossiers (Delegated to `entity-supervisor`)
- **Mandatory Supervisory Delegation:** To protect primary context, the Main Coordinator does NOT process individual candidate mentions or register entities directly.
- **Phase 2 Supervisory Governance Invariant:** To prevent knowledge-base poisoning during early identity resolution, workers (`entity-investigator`) DO NOT commit directly to production tables (`chat_entities`). Entities are staged via `--stage-entity` (`staging_entities`), thread audits recorded via `--record-thread-audit`, and facts staged via `--record-facts-batch`. Workers return strictly ultra-compact $\le 5$-line status handshakes ($\le 150$ tokens) without prose essays. The Supervisor inspects `--pending-entities` and alone commits verified entities (`chat_entities`) following anti-conflation audits.
- **Two-Tier In-Flight Immediate Registration Invariant:** When conducting entity investigation (whether via batch snippets `-ts` or full transcript `-t`), agents MUST register/stage verified entities into SQLite immediately at each step, and NEVER postpone or accumulate registrations until the end of the batch:
  - **Tier 1 (Immediately After Snippet Batch):** The moment `-ts` returns clear, unambiguous evidence for an entity (identity, role, and quote anchor confirmed without conflict), the agent MUST register/stage that entity immediately in SQLite before moving to the next command or escalating.
  - **Tier 2 (Immediately After Full Thread Escalation):** Whenever escalating to a full thread transcript (`-t`), the moment the transcript is read, the agent MUST immediately register/stage all entities identified in that thread before proceeding to any other thread.
  - **Strict Prohibition on Late Batching:** Deferring entity registrations to the end of a multi-thread audit causes severe memory buffer overflow, attention degradation, and dropped entities across long horizons.
- Activate `entity-watchdog-audit` skill and invoke the **Entity Registry Supervisor** (`entity-supervisor`, `Model: "inherit"`):
  - Manages automated System-1 candidate screening (`--triage-candidates-system1`), parallel snippet investigation (`entity-investigator`), thread audit caching (`--record-thread-audit`), fact persistence (`--record-facts-batch`), staging resolution (`--approve-entity` / `--merge-entity` / `--reject-entity`), and anti-conflation audits (`--conflation-audit`).
  - Oversees parallel deep relational profiling across salient figures (dispatching `interlocutor-dyad-profiler` for the central dyad via `--stats --gaps --timeline --burning-days --interlocutor-grounding --dyad-episodes` to synthesize `reports/<chat_id>_entities/Interlocutor_Dyad.md` and persist targeted macro-behavioral facts into `discovered_facts`, and batched `entity-deep-profiler` workers — up to 5 entities and $\le 15$ combined unique threads per worker; dedicated worker with `entity-shard-auditor` helper scaling only for heavy entities $> 10$ threads — via `--entity-profile-map`), synthesizing the complete Relational Dossier (`reports/<chat_id>_entities/`).
- **Prerequisite Gate:** Step B.2 is complete when `query_chat.py --check-watchdog-gate -C <chat_id>` exits with code 0. Initializing downstream checklists is programmatically blocked until this gate clears.

#### Step B.3: Life Spheres Baseline Investigation (Delegated to `sphere-supervisor`)
- **Mandatory Supervisory Delegation:** The Main Coordinator delegates Step B.3 entirely to the **Life Spheres Supervisor** (`sphere-supervisor`, `Model: "inherit"`).
- Activate `life-spheres-investigation` skill.
- The Supervisor initializes `checklist.py -C <chat_id> --init`, partitions the 6 life spheres (A–F) across parallel `life-sphere-investigator` subagents, tracks progress via `checklist.py --status`, and ensures each investigator directly resolves criteria in `checklist.py` and drafts its modular chapter section (`reports/<chat_id>_sections/03_<sphere_letter>_<canonical_name>.md`). Workers return strictly ultra-compact status handshakes.
- **Direct Worker Persistence, Atomic Batch Facts & Late-Entity Staging:** In Phase 3 and Phase 4, workers directly persist distinct discovered facts and their supporting verbatim quote cascades to SQLite via `--record-facts-batch` (or `--record-fact` with multiple `--quote` flags; do not collapse unrelated discoveries into one vague mega-fact). System-1 Decider automatically corroborates incoming facts against existing domain facts via dynamic `choice`, attaching new quotes to existing `fact_id`s without creating duplicate entries. If a worker discovers a genuine human third party **not registered in `chat_entities`**, it MUST immediately stage them via `--stage-entity` into `staging_entities` (never `--register-entity`) so Stage 5 automatically reconciles them via `entity-supervisor`. Workers return only lightweight status receipts to their supervisors to prevent supervisor prompt bloat.
- **Fact Reuse & Verification Inheritance:** If an assigned or discovered thread already contains pre-extracted facts answering criteria (`--facts-for-thread <tid>`), investigators MUST leverage them directly without reading the full transcript (`-t`). Do not re-audit already verified facts.
- **Adaptive Thread-Volume Scaling & DB-First IPC (Step B.3):** Within Step B.3, each `life-sphere-investigator` checks un-audited System-1 triaged threads `U` (`--shard-sphere <letter>`):
  - **`U <= 20` (`DIRECT_SNIPPET`):** Inspects directly via `-ts <tids> --sphere <letter>` (zero sub-workers), escalating to `-t <tid>` only when needed, and persists facts directly to SQLite (`--record-fact --sphere <letter> --quote ...`).
  - **`U > 20` (`SHARD_DELEGATION`):** Dispatches parallel `forensic-thread-investigator` workers (15–20 threads/worker). Workers persist all facts and verbatim quotes directly into SQLite (`--record-fact --sphere <letter> --quote ...`) and return ONLY an ultra-compact $\le 4$-line receipt via `send_message` (strict ban on narrative summaries). The `life-sphere-investigator` then reads all evidence from SQLite via `--facts-for-sphere <letter>` to update `checklist.py` and draft `03_<letter>_*.md`. Redundant `--semantic` and `-s` searches remain prohibited.
- **Absence of Evidence & `no_data` Legitimacy:** In everyday dialogue, many specific life dimensions (state pensions, fiscal policy, workout routines, pet keeping) never arise. When an investigator audits assigned sphere threads and finds no mentions, resolving the item to `--set-status no_data` with explanatory notes is completely valid, expected, and 100% passes the verification gate (`checklist.py --check`). Desperate, unscoped keyword hunting across the entire chat archive is strictly forbidden.
- Completing the 50 spheres establishes the empirical psychological baseline.

#### Step B.4: Subagent Thread Delta Audit & Evidence Curation (Delegated to `thread-supervisor`)
- **Mandatory Supervisory Delegation:** The Main Coordinator delegates Step B.4 entirely to the **Thread Audit Supervisor** (`thread-supervisor`, `Model: "inherit"`).
- Activate `subagent-thread-delta-audit` skill.
- Init: `python3 project/scripts/thread_checklist.py --init -C <chat_id>`.
- The Supervisor exports the delta manifest, executes automated System-1 delta triage (`--auto-triage-delta`) or coordinates parallel worker sweeps in batches of 12–15 threads (avoiding micro-sharding), resolves redundant threads via `thread_checklist.py --resolve-redundant`, dispatches `forensic-thread-investigator` in parallel batches of up to 10 novel threads per worker, and coordinates `evidence-curator` to route findings and propose dynamic custom sections. Workers return strictly ultra-compact status handshakes.

#### Step B.5: Mandatory Triple Hard-Stop Gate & Custom Plan Review (Main Coordinator ONLY)
Drafting final profile chapters is **STRICTLY FORBIDDEN** until all three investigative gates pass verification (exit code 0):
```bash
python3 project/scripts/query_chat.py --check-watchdog-gate -C <chat_id>
python3 project/scripts/thread_checklist.py --check -C <chat_id>
python3 project/scripts/checklist.py --check -C <chat_id>
```
1. **Lean Coordinator Handshake & Stage 5 Late-Discovery Entity Reconciliation Loop:** Main Coordinator verifies exit code 0 across all three gates. If `--check-watchdog-gate` exits with code 1 because late-discovered characters were staged into `staging_entities` during Step B.3 (`life-sphere-investigator`) or Step B.4 (`forensic-thread-investigator`), the Coordinator **wakes up `entity-supervisor` in Late-Discovery Reconciliation Mode**: the supervisor reviews `--pending-entities` (`--approve-entity` / `--merge-entity` / `--reject-entity`), runs `--conflation-audit` to detect any entity conflations, evaluates newly approved characters against the Phase B Salience Gate (dispatching `entity-deep-profiler` only if deep investigation is warranted), and clears `--check-watchdog-gate` (exit 0) before proceeding to Step B.6. Manual markdown compilation of intermediate snapshots (`facts_snapshot.md`) by the Coordinator is eliminated—all verified facts, behavioral metrics, and cast entities are already persisted in `discovered_facts` and `chat_entities` for `dossier-supervisor` and downstream chapter drafters to query directly via CLI.
2. **Review Proposed Custom Sections:** Main Coordinator reviews custom sections registered by the curator:
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --list-custom-sections
   ```
   Incorporate approved custom sections into the chapter drafting roadmap for Step B.6.

#### Step B.6: Diagnostic Frameworks & Modular Dossier Assembly (Delegated to `dossier-supervisor`)
- **Mandatory Supervisory Delegation:** Following gate clearance in Step B.5, the Main Coordinator delegates Step B.6 entirely to the **Dossier Assembly Supervisor** (`dossier-supervisor`, `Model: "inherit"`), passing `chat_id`, subject identifier, and approved custom sections.
- Activate `forensic-personality-frameworks` and `dossier-report-assembly` skills.
- **Pure Closed Synthesis Invariant:** Stage 6 operates strictly upon pre-verified database facts (`discovered_facts`, `cluster_facts.py`, `--export-chapter-evidence`). Drafters and supervisors are strictly prohibited from executing exploratory searches or chat context queries (`query_chat.py --around`, `-t`, `-s`, `--semantic`).
- The Supervisor dispatches one parallel `chapter-drafter` per chapter (SQLite-first evidence via `--entity-briefs`, `checklist.py --conclusions`, `--export-chapter-evidence`, `cluster_facts.py`). Each `chapter-drafter` applies **Adaptive Fact-Volume Scaling** on chapter fact count `F`: `F <= 40` -> single-pass direct draft + `audit_epistemic.py -f` (0 sub-drafters); `40 < F <= 100` -> 2–3 `subsection-drafter` workers on logical subsection bundles + `stitch_chapter.py --audit-epistemic --strict-epistemic`; `F > 100` -> 1 `subsection-drafter` per subsection/cluster + `stitch_chapter.py --audit-epistemic --strict-epistemic` (Chapter 2 `02_cast.md` always single-agent via `cast_table.py`). The Supervisor integrates pre-synthesized Life Sphere sections (`reports/<chat_id>_sections/03_<letter>_*`), drafts `07_matrix.md`, executes editorial QA, and compiles the final deliverable via `assemble_report.py --check-gates`.
- The Supervisor delivers the compiled report receipt and executive summary to the Main Coordinator.
