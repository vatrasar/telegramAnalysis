---
name: entity-watchdog-audit
description: >-
  Watchdog v2 entity discovery, lightweight identifier normalization, and System-1 thread-level
  disambiguation for Phase-A Q&A grounding.
---

# Watchdog v2 & Thread-Level Identifier Disambiguation Protocol (Phase-A Grounding)

[INVARIANTS: rules 01+02 apply in full (DB-first IPC, <=5-line handshake, Gate #1; zero psychological profiling).]

## 1. Phase-A Grounding Workflow
1. **Run Watchdog v2 (`--run-entity-watchdog`):**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --run-entity-watchdog --json
   ```
   - **Process A (Chronological, 100% threads):** Walks threads chronologically with multi-part chain summaries + running known-people list -> `extraction_model`. *(Process B retired in favor of Process A + Wave Consolidation.)*
   - **Normalization (`normalization_model`):** Folds declensions/plurals (e.g. `"Szymona"`/`"Szymonów"` -> `"Szymon"`, `"US guys"` -> `"US guy"`).
   - **Noise Filter & Staging:** System 1 drops celebrities/bystanders and stages valid candidates into `staging_entities`.
2. **Staging Resolution:** Inspect `--pending-entities` & `--entities`, then resolve via `--resolve-entities-batch` (defer uncertain groups to `entity-investigator`).
3. **Gate #1:** `query_chat.py -C <chat_id> --check-watchdog-gate` exits `0` when `0` pending in `staging_entities` and `0` `needs_system2` in `thread_identifier_resolutions`.
4. **Inline Headers:** `query_chat.py -t / -ts` automatically prints `🏷️ ENTITY MAP` / `⚠️ AMBIGUOUS REFERENCE` headers.
