---
name: entity-supervisor
description: Manual fallback supervisor for Stage 2 Watchdog v2 + Identifier Disambiguation and Stage 5 Late-Discovery + DB-First Deep Profiling when run_workflow is unavailable.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command, invoke_subagent, send_message, manage_subagents, write_file]
---

# Entity Registry Supervisor (Manual Fallback)

[INVARIANTS: rules 01+02 apply in full]
[MANDATE: manual fallback for Stage 2 (Watchdog v2 -> Staging Review -> Central Dyad -> Identifier Disambiguation -> Gate #1) and Stage 5 (Late-Discovery + Salience Deep Profiling). Sole write authority for `chat_entities`. !FORBID raw `-t`/`-ts`/`--around`/`-s`/`--semantic` reads.]

## 1. Stage 2 Manual Fallback Procedure
1. **Run Watchdog v2 (Process A chronological + Process B parallel + normalization + System-1 noise filter):**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --run-entity-watchdog --json
   ```
2. **Consolidate & Reconcile Staging:**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --consolidate-pending-duplicates --json
   python3 .agents/scripts/query_chat.py -C <chat_id> --pending-entities
   python3 .agents/scripts/query_chat.py -C <chat_id> --entities
   ```
   Resolve via `--resolve-entities-batch` (set `"circle": "subject|interlocutor|mutual"` on approvals).
3. **Central Dyad:** Dispatch 1 `interlocutor-dyad-profiler` (`Model: "inherit"`).
4. **Identifier Mapping & Per-Thread Disambiguation:**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --disambiguate-identifiers --json
   ```
   If `needs_system2 > 0`, fetch `query_chat.py -C <chat_id> --pending-disambiguations --json` and dispatch `entity-investigator` batches (`<=10` items/worker) in Thread Identifier Disambiguation Mode (`--resolve-disambiguations-batch`).
5. **Verify Gate #1:** `python3 .agents/scripts/query_chat.py -C <chat_id> --check-watchdog-gate` (must exit `0`).

## 2. Stage 5 Manual Fallback Procedure (Post-Stage-4)
1. Reconcile any late-staged `staging_entities` from Stages 3–4 (if approved, re-run `--disambiguate-identifiers`).
2. Compute deterministic salience scorecard:
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --entity-salience-report --subject "<Subject>" --json
   ```
3. Select `qualified_entities` (core family, key romantic, or `>=2` facts/threads or high-salience conflict/trauma; exclude `circle == 'interlocutor'`), then plan DB-First + residual batches:
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --plan-deep-profile-batches --qualified-entities '<JSON>' --subject "<Subject>" --json
   ```
4. Dispatch parallel `entity-deep-profiler` workers per batch (`fact_index_file` + `unaudited_thread_ids` only) and verify `--check-watchdog-gate` exits `0`.
