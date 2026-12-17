---
name: entity-watchdog-audit
description: >-
  Watchdog v2 entity discovery, lightweight identifier normalization, and logical-cluster
  reconciliation for Phase-A Q&A grounding.
---

# Watchdog v2 & Entity Reconciliation Protocol (Phase-A Grounding)

[INVARIANTS: rules 01+02 apply in full (DB-first IPC, <=5-line handshake, Gate #1; zero psychological profiling).]

## 1. Phase-A Grounding Workflow
1. **Supervised Watchdog v2 (`watchdog-supervisor`):**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --run-entity-watchdog --pause-on-escalation --defer-staging
   ```
   - **Process A (Parallel Cached Preflight + Uninterrupted Chronological Stream A):** Phase-1 System-1 gate -> LPT-ordered parallel Phase-2A (`extraction_model` -> 3-zone System-1 verification -> System-4 Retry #2 on gray-zone/missed items; cached in `watchdog_preflight_cache`) -> chronological Stream A online merge + System-3 polish + wave-based Union-Find/contested-entity consolidation (`possible_same_as`) + Weak-S1 transitive veto. Incremental updates track `content_hash` to re-scan only new/modified threads and sync new attributes/aliases onto existing `chat_entities`. *(Process B retired in favor of Process A + Wave Consolidation.)*
   - **Escalation Resolution & Shift Rotation:** `watchdog-supervisor` reads ONLY the isolated thread + chain summary printed by the CLI, commits via `--resolve-watchdog-escalation <id> --resolution '<JSON>'` (or `--no-findings`), and rotates cleanly every **8 escalations** (`status="ROTATE"`).
   - **Normalization:** Lightweight non-reasoning `normalization_model` folds declensions/plurals across `watchdog_extracted_people` and `watchdog_attribute_evidence`.
2. **Direct Watchdog Staging, Auto-Consolidation & Circle Pre-Classification:**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --finalize-watchdog-staging --json
   python3 .agents/scripts/query_chat.py -C <chat_id> --consolidate-pending-duplicates --json
   python3 .agents/scripts/query_chat.py -C <chat_id> --classify-staging-circles --json
   ```
3. **Logical-Cluster Canonicalization (`entity-reconciler` -> `entity-investigator`):**
   - `entity-reconciler` inspects `--pending-reconcile-groups --json` + `--entities` (without reading raw threads).
   - Resolves staging items via `--resolve-entities-batch` using `{"resolutions": [...], "approve_remaining": true}` (preserving pre-classified `circle` and Watchdog role details).
   - Uncertain logical groups are deferred (`"action": "investigate"`) to `entity-investigator`, which inspects Watchdog `msg_anchors`/`seen_threads` **via snippets first** (`--around <msg_id> -n 5` / `-ts <tids> --mentions`) and submits `--submit-investigation-findings`. If genuinely unresolved, `entity-reconciler` approves with `"ambiguity_status": "ambiguous_identity"` and `"possible_same_as": [...]` persisted in `chat_entities`.
4. **Gate #1:** `query_chat.py -C <chat_id> --check-watchdog-gate` exits `0` when `0` `pending`/`needs_investigation` rows in `staging_entities`, `0` pending in `watchdog_escalations`, `0` pending in `entity_duplicate_flags`, and `0` unresolved `HARD_ANCHOR_OVERLAP` collisions.
5. **Inline Headers & Cast Search:** `query_chat.py -t / -ts` automatically prints `🏷️ ENTITY MAP` / `⚠️ AMBIGUOUS REFERENCE` headers; `--search-entities "<query>"` searches across both core and minor cast tiers.
