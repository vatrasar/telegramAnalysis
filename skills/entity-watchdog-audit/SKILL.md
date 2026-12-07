---
name: entity-watchdog-audit
description: >-
  Watchdog v2 entity discovery, lightweight identifier normalization, System-1 thread-level
  disambiguation, and Stage 5 DB-first deep profiling protocol.
---

# Watchdog v2 & Thread-Level Identifier Disambiguation Protocol

[INVARIANTS: rules 01+02 apply in full (DB-first IPC, <=5-line handshake, Gate #1).]

## 1. Stage 2 Script-Driven Discovery & Disambiguation
1. **Run Watchdog v2 (`--run-entity-watchdog`):**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --run-entity-watchdog --json
   ```
   - **Process A (Chronological, 100% threads):** Walks threads in chronological order with multi-part chain summaries + running known-people list; System 1 gates `has_new_person` & `has_new_attribute_for_known` -> `scaledown/extract`.
   - **Process B (Parallel, 100% threads):** System 1 gates standalone shorthand/title/demographic identifiers -> `scaledown/extract` records `(identifier, thread_ids)`.
   - **Normalization:** Lightweight non-reasoning `normalization_model` folds declensions/plurals (e.g. `"Szymona"`/`"Szymonów"` -> `"Szymon"`, `"US guys"` -> `"US guy"`).
   - **Noise Filter & Staging:** System 1 drops celebrities/bystanders and stages valid candidates into `staging_entities` with `source_labels`.
2. **Lightweight Canonicalization:**
   Run `--consolidate-pending-duplicates`, then `entity-reconciler` resolves `--pending-entities` via `--resolve-entities-batch` (setting `circle: subject|interlocutor|mutual`, without reading raw threads).
3. **Central Dyad:** `interlocutor-dyad-profiler` registers `Chat Subject`, `Primary Interlocutor`, and `Interlocutor_Dyad`.
4. **Cross-Reference & Per-Thread Disambiguation (`--disambiguate-identifiers`):**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --disambiguate-identifiers --json
   ```
   - System 1 maps every Process B identifier against all `chat_entities` (`noul >= 0.55`) + deterministic homonymous proper-name detection.
   - For any identifier matching `>= 2` entities, System 1 evaluates every recorded thread (`choice` with `P >= 0.80` gate: `resolved`, `neither_npc`, `multiple`, or `needs_system2`).
   - Only `needs_system2` rows (`--pending-disambiguations`) escalate to `entity-investigator` -> `--resolve-disambiguations-batch` (`resolved|neither_npc|multiple|unresolved_ambiguous`).
5. **Gate #1:** `query_chat.py -C <chat_id> --check-watchdog-gate` exits `0` when `0` pending in `staging_entities` and `0` `needs_system2` in `thread_identifier_resolutions`.
6. **Automatic Inline Injection:** `query_chat.py -t / -ts` prints `🏷️ ENTITY MAP` / `⚠️ AMBIGUOUS REFERENCE` headers automatically on every annotated thread.

## 2. Stage 5 Post-Stage-4 Deep Profiling (DB-First + Residual Unaudited Threads)
1. Compute SQLite salience scorecard:
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --entity-salience-report --subject "<Subject>" --json
   ```
2. `entity-reconciler` selects `qualified_entities` (excluding `circle == 'interlocutor'`).
3. Plan DB-First fact indices (`fact_reduce`) + Overlap-First batches over **ONLY `unaudited_threads`**:
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --plan-deep-profile-batches --qualified-entities '<JSON>' --subject "<Subject>" --json
   ```
4. `entity-deep-profiler` reads `fact_index_file` + `--export-facts` for audited threads and inspects raw chat ONLY for `unaudited_thread_ids`.
