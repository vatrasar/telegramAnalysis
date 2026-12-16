---
name: entity-watchdog-audit
description: >-
  Watchdog v2 entity discovery, lightweight identifier normalization, System-1 thread-level
  disambiguation, and Stage 5 DB-first deep profiling protocol.
---

# Watchdog v2 & Thread-Level Identifier Disambiguation Protocol

[INVARIANTS: rules 01+02 apply in full (DB-first IPC, <=5-line handshake, Gate #1).]

## 1. Stage 2 Script-Driven Discovery, Escalation & Audit
1. **Supervised Watchdog v2 (`watchdog-supervisor`):**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --run-entity-watchdog --pause-on-escalation --defer-staging
   ```
   - **Process A (Chronological, 100% threads):** Walks `[#msg_id]` numbered threads with multi-part chain summaries + running known-people list; System 1 gates `has_new_person` & `has_new_attribute_for_known` -> `extraction_model` receives **clean thread context ONLY** (no `KNOWN PEOPLE SO FAR`) using a flat `mentioned_people` + semicolon-separated `descriptors` schema -> Python deterministically filters chat participants/bare pronouns and diffs against `KNOWN PEOPLE SO FAR` -> **3-zone System-1 post-extraction verification** (auto-prunes `<0.35` noise/unmatched targets, keeps `>=0.50/0.55`, triggers **Retry #2** on gray-zone `0.35..accept` or `missed_*`) -> pauses & queues `watchdog_escalations` only if Attempt 2 still fails.
   - **Process B (Parallel, 100% threads):** System 1 gates standalone shorthand/title/demographic identifiers -> `extraction_model` (with `msg_id` & schema descriptions) -> Python drops bare pronouns & chat participants -> **3-zone System-1 verification** (auto-prunes `<0.35` generic words, keeps `>=0.45`, **Retry #2** on gray-zone `0.35..0.45` or `missed_identifier`) -> `watchdog_escalations` on second failure.
   - **Escalation Resolution & Shift Rotation:** `watchdog-supervisor` reads ONLY the isolated thread + chain summary printed by the CLI, writes directly to SQLite via `--resolve-watchdog-escalation <id> --resolution '<JSON>'` (or `--no-findings`), and rotates cleanly every **8 escalations** (`status="ROTATE"` -> fresh supervisor shift in `run_pipeline.py`).
   - **Normalization:** Lightweight non-reasoning `normalization_model` folds declensions/plurals across `watchdog_identifiers`, `watchdog_extracted_people`, `watchdog_attribute_evidence`, and `watchdog_identifier_evidence`.
2. **Direct Watchdog Staging (`--finalize-watchdog-staging`):**
   - Runs System-1 noise filter over Watchdog v2a extractions and stages verified candidates directly into `staging_entities` (preserving `possible_same_as_json`, `quotes_json` with `msg_id` anchors, and `seen_threads_json`).
3. **Logical-Cluster Canonicalization (`entity-reconciler` -> `entity-investigator`):**
   - Run `--consolidate-pending-duplicates`, then `entity-reconciler` inspects `--pending-reconcile-groups --json` + `--entities` (without reading raw threads).
   - Clear items/clusters are resolved immediately via `--resolve-entities-batch` (`approve`/`merge`/`reject` with `circle: subject|interlocutor|mutual`).
   - Uncertain logical groups are deferred (`"action": "investigate"`) to `entity-investigator`, which inspects Watchdog-marked `msg_anchors`/`seen_threads` **via snippets first** (`--around <msg_id> -n 5` / `-ts <tids> --mentions`) and submits `--submit-investigation-findings`. If genuinely unresolved, `entity-reconciler` approves with `"ambiguity_status": "ambiguous_identity"` and `"possible_same_as": [...]` persisted in `chat_entities`.
4. **Central Dyad:** `interlocutor-dyad-profiler` registers `Chat Subject`, `Primary Interlocutor`, and `Interlocutor_Dyad`.
5. **Cross-Reference & Per-Thread Disambiguation (`--disambiguate-identifiers`):**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --disambiguate-identifiers --json
   ```
   - System 1 maps every non-rejected Process B identifier against all `chat_entities` (`noul >= 0.55`) + deterministic homonymous proper-name detection.
   - For any identifier matching `>= 2` entities, System 1 evaluates every recorded thread (`choice` with `P >= 0.80` gate: `resolved`, `neither_npc`, `multiple`, or `needs_system2`).
   - Only `needs_system2` rows (`--pending-disambiguations`) escalate to `entity-investigator` -> `--resolve-disambiguations-batch` (`resolved|neither_npc|multiple|unresolved_ambiguous`).
6. **Gate #1:** `query_chat.py -C <chat_id> --check-watchdog-gate` exits `0` when `0` pending in `staging_entities`, `0` pending in `watchdog_escalations`, `0` pending in `entity_duplicate_flags`, and `0` `needs_system2` in `thread_identifier_resolutions`.
7. **Automatic Inline Injection:** `query_chat.py -t / -ts` prints `🏷️ ENTITY MAP` / `⚠️ AMBIGUOUS REFERENCE` headers automatically on every annotated thread.

## 2. Stage 5 Post-Stage-4 Deep Profiling (DB-First + Residual Unaudited Threads)
1. Compute SQLite salience scorecard (ranked Top-30 candidates):
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --entity-salience-report --subject "<Subject>" --json
   ```
2. `entity-reconciler` selects at most **20** `qualified_entities` (excluding `circle == 'interlocutor'` and marginal figures).
3. Plan DB-First fact indices (`fact_reduce`) + Overlap-First batches (capped at **max 20 entities** and **max 5 batches**, marking `deep_profiled=1` in `chat_entities`) over **ONLY `unaudited_threads`**:
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --plan-deep-profile-batches --qualified-entities '<JSON>' --subject "<Subject>" --json
   ```
4. `entity-deep-profiler` reads `fact_index_file` + `--export-facts` for audited threads and inspects raw chat ONLY for `unaudited_thread_ids`.
