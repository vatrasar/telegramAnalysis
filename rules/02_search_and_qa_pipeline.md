---
trigger: always_on
---

# Information Search, Entity Grounding & Chat Q&A Pipeline

Syntax: `[SCOPE: REQUIRE x !FORBID y]`. `!` = forbidden. Mode: **Information Retrieval & Chat Q&A** (zero unsolicited profiling).

## 1. Stateless Boundary & Toolchain
- [STATELESS: `.agents/` = distributable agent package ONLY !FORBID writing `*.db`, user secrets, or runtime artifacts inside `.agents/`; runtime config = `config/embeddings_config.json`, DB = `chat.db` (or `data/chat.db`) in workspace root]
- [TOOLCHAIN: REQUIRE all chat/DB queries via `.agents/scripts/query_chat.py` !FORBID ad-hoc `python3 -c "import sqlite3..."`, raw SQL, or temporary scrapers]

## 2. Pre-Flight & Multi-Chat Isolation / Fast-Path
- [PRE-FLIGHT: Main Coordinator runs `python3 .agents/scripts/setup_config.py` once before ingestion/queries: exit `0` proceed | `2` halt (prompt user for OpenRouter key in `config/embeddings_config.json`) | `3–6` halt with exact diagnostic (401/402/404/6)]
- [MULTI-CHAT-ISOLATION: multiple chats safely coexist in `chat.db`; multi-chat DBs REQUIRE `-C <chat_id>` on all queries/writes (`-C all` allowed ONLY for intentional read-only cross-chat Q&A); `--subject "<name>"` isolates `--subject-brief`/`--refresh-subject-brief` and `--record-fact`/`--record-facts-batch`; third-party roles REQUIRE explicit owner (e.g. `"Subject's ex-partner"`, never ambiguous `"ex-partner"`)]
- [FAST-PATH: if `chat.db` already has `threads > 0` for target `<chat_id>`, skip raw JSON ingestion and threading]

## 3. Initial Chat Invocation & Phase-A Entity Grounding
- [FIRST-RUN: first interaction with `<chat_id>` REQUIRE Phase-A Entity Watchdog scan to prevent third-party misattribution]
- [DELEGATE-PARTICIPANTS: when initializing a chat (or when `chat_entities` lacks `Chat Subject` / `Primary Interlocutor`), invoke `participant-grounder` (`Model: "inherit"`) in parallel with `watchdog-supervisor` to persist concise 6-vector bio cards into `chat_entities` for `--entity-briefs`]
- [DELEGATE-ENTITIES: execute Phase-A Watchdog v2 Registry ONLY (!FORBID Phase B deep profiling, dossiers, or dyad profiling)]:
  1. Summarize chains: `python3 .agents/scripts/triage_threads.py -C <chat_id> --summarize-only`
  2. Run Watchdog v2 via `watchdog-supervisor` (`Model: "inherit"`, rotating on `status="ROTATE"` every 8 escalations; runs `--run-entity-watchdog --pause-on-escalation --defer-staging` until `READY_FOR_AUDIT`; Process B retired)
  3. Stage, consolidate & pre-classify circles:
     ```bash
     python3 .agents/scripts/query_chat.py -C <chat_id> --finalize-watchdog-staging --json
     python3 .agents/scripts/query_chat.py -C <chat_id> --consolidate-pending-duplicates --json
     python3 .agents/scripts/query_chat.py -C <chat_id> --classify-staging-circles --json
     ```
  4. Reconcile via `entity-reconciler` (`Model: "inherit"`, inspects `--pending-reconcile-groups --json` + `--entities`, resolves via `--resolve-entities-batch` with `{"resolutions": [...], "approve_remaining": true}`, defers uncertain groups via `"action": "investigate"`). If `deferred_to_investigator > 0`, dispatch `entity-investigator` snippet-first on `needs_investigation_groups` (`--submit-investigation-findings`), then run one final `entity-reconciler` commit (persisting `ambiguity_status: "ambiguous_identity"` + `possible_same_as` when `unresolved_ambiguous`).
  5. Verify gate: `python3 .agents/scripts/query_chat.py -C <chat_id> --check-watchdog-gate` (exit `0` before answering third-party queries; `-t`/`-ts` auto-display `🏷️ ENTITY MAP` / `⚠️ AMBIGUOUS REFERENCE` headers)

## 4. Incremental Chat Updates (Delta Entity Scan)
When a chat log is updated with newly exported messages:
1. Update SQLite, vector index, and chain/thread summaries:
   ```bash
   python3 .agents/scripts/db_builder.py
   python3 .agents/scripts/vector_indexer.py --db chat.db -C <chat_id> --index
   python3 .agents/scripts/triage_threads.py --db chat.db -C <chat_id> --summarize-only
   ```
2. Scan ONLY newly arrived or content-changed threads (`watchdog_scan_progress` tracks `content_hash` to skip unchanged threads and invalidate modified ones) via `watchdog-supervisor` (`--run-entity-watchdog --pause-on-escalation --defer-staging`), run `--finalize-watchdog-staging` (also syncs new attributes/aliases onto existing `chat_entities`) + `--consolidate-pending-duplicates` + `--classify-staging-circles`, and reconcile any newly staged proposals via `entity-reconciler` until `--check-watchdog-gate` exits `0`. Then incrementally refresh the factual Subject Master Brief (`--min-new-facts 10` skips if <10 new facts):
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --subject "<name>" --refresh-subject-brief --brief-mode factual --min-new-facts 10
   ```

## 5. Semantic Search Priority, Chunk Snippets & Autonomous Sharding

### 5.1 Pre-Verified Fact & Entity Lookup (Run First)
Before deep chat searches, check pre-verified SQLite facts, Subject Master Brief, and compact entity briefs (fetch full third-party entity details via `--entity-briefs --ids <id1,id2,...>` only when needed):
```bash
python3 .agents/scripts/query_chat.py -C <chat_id> --semantic-facts "<question or concept>"
python3 .agents/scripts/query_chat.py -C <chat_id> --subject "<name>" --subject-brief
python3 .agents/scripts/query_chat.py -C <chat_id> --entity-briefs
python3 .agents/scripts/query_chat.py -C <chat_id> --search-entities "<name, role, or trait>"
python3 .agents/scripts/query_chat.py -C <chat_id> --facts-for-thread <thread_id>
```

### 5.2 Semantic Thread Search (Primary Discovery)
`--semantic` returns thread matches with chunk-level matched snippets (`#start_msg_id-#end_msg_id`) automatically.
- [SEMANTIC-QUERY-HYGIENE: use short, natural descriptive phrases; !FORBID stuffing 5+ unrelated keywords into one `--semantic` string — repeat `--semantic "<phrase1>" --semantic "<phrase2>"` in one command instead]
```bash
python3 .agents/scripts/query_chat.py -C <chat_id> --semantic "<descriptive phrase 1>" --semantic "<descriptive phrase 2>" -n 10
```

### 5.3 Lexical FTS5 Search (Exact Nouns, Numbers, URLs, Dates)
Supports `OR`/`AND`/`NOT` and prefix wildcards (`word*` for plurals/inflections):
```bash
python3 .agents/scripts/query_chat.py -C <chat_id> -s "hospital* OR clinic*" -S "<sender>" -n 15
```

### 5.4 Single-Shot Multi-Thread Snippet Reconnaissance (`-ts`)
Supports space-separated or comma-separated thread IDs and Scaledown extraction snippets:
```bash
python3 .agents/scripts/query_chat.py -C <chat_id> -ts <tid1> <tid2> <tid3> --mentions "<Key_Terms>"
```

### 5.5 Autonomous Sharding for Broad / Longitudinal Queries (`N > 10` Threads)
- [SHARDING: query spanning `> 10` candidate threads !FORBID dumping all threads into main context]
- Generate full-archive System-1 shards:
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> --shard-entity "<Name>" --batch-size 15
  ```
- Dispatch parallel `search-investigator` workers (`Model: "inherit"`, up to `15–20` threads/worker; pass key `--entity-briefs` context or let workers load `--entity-briefs` for situational awareness), consolidate returned JSON packets, and deliver a single chronologically anchored answer.

## 6. Grounded Answering, Locks, Cache & Zero-Profiling Boundary
- [CACHE-AND-LOCKS: respect `[CACHED AUDIT]` (`📌 VERIFIED EVIDENTIARY ANCHORS IN SQLITE`) and single-flight `[IN-FLIGHT LOCK]`; `--force` allowed ONLY per rule 01]
- [IN-FLIGHT-PERSIST: record verified factual milestones immediately via `--record-facts-batch` (auto-registers inspected threads); when `>= 10` new facts accumulate, refresh via `query_chat.py -C <chat_id> --refresh-subject-brief --brief-mode factual --min-new-facts 10`]
- [ANCHORS: every factual claim, amount, date, or quote REQUIRE `[#<msg_id> | YYYY-MM-DD]` + explicit sender vs. third-party distinction]
- [ABSENCE-OF-EVIDENCE: if semantic + lexical probes find no proof, state absence clearly !FORBID guessing]
- [NO-PROFILING: !FORBID unsolicited psychological profiling (no Big Five, attachment styles, or 8-part dossiers)]
- [COMPACT-HINT: at end of reply, recommend user run `/compact` after: (1) first-run ingestion + Phase-A Entity Grounding + first answer, or (2) broad `N > 10` `search-investigator` fan-out — verified state/facts already persisted in `chat.db`]
