---
name: chat-data-ingestion
description: >-
  Ingests, parses, and vectorizes raw Telegram chat exports into SQLite using RAT-FBP threading.
  Use when setting up new chats, building databases, or creating vector embeddings.
---

# Chat Data Ingestion, Indexing & SQLite Architecture

[INVARIANTS: rules 01+02 apply in full — stateless `.agents/`, sanctioned CLI only !FORBID ad-hoc SQL, pre-flight `setup_config.py` once by Main Coordinator]

## 1. Overview
- [RAW-JSON: !FORBID loading raw Telegram JSON exports directly into LLM context; REQUIRE ingestion into `chat.db` (RAT-FBP threading + FTS5 BM25 + dense vector embeddings + System-1 salience triage)]

## 2. When to Use
- New Telegram JSON export (`rozmowy/` or user-provided) | rebuilding/refreshing `chat.db` | `vector_indexer.py --index` | `triage_threads.py` | `chat.db` schema lookup.

## 3. Pre-Flight Configuration Gate (`setup_config.py`)
- [PRE-FLIGHT: per rule 02 — run once before ingestion/indexing; exit `0` proceed | `2` halt (set OpenRouter key in `config/embeddings_config.json`) | `3–6` halt with exact diagnostic (401/402/404/6)]
```bash
python3 .agents/scripts/setup_config.py
```

## 4. Database Ingestion Pipeline
- [CLEAN-SLATE: new analysis on different chat data REQUIRE `--clean` (deletes prior `chat.db`) or fresh isolated DB file !FORBID ingesting new subject/dataset into leftover `chat.db`]

### Step 4.1: Parse & Build Analytical Database (`db_builder.py`)
```bash
# Clean rebuild — MANDATORY when starting a new analysis on different data (deletes existing chat.db):
python3 .agents/scripts/db_builder.py rozmowy/new_chat.json -o chat.db --clean

# Standard incremental build (ONLY for updating the same ongoing chat; detects changes via SHA-256 manifests):
python3 .agents/scripts/db_builder.py rozmowy/*.json -o chat.db

# Isolated database per subject:
python3 .agents/scripts/db_builder.py rozmowy/subject.json -o chat_subject.db
```

### Step 4.2: Semantic Vector Indexing (`vector_indexer.py`)
```bash
# Generate embeddings using configured OpenRouter model or local PyTorch:
python3 .agents/scripts/vector_indexer.py --db chat.db --index

# Test vector retrieval directly:
python3 .agents/scripts/vector_indexer.py --db chat.db --search "fear of intimacy and avoidance"
```

### Step 4.3: System-1 Dialogue Thread Triage & Enrichment (`triage_threads.py`)
Populates `thread_triage` (Radars 1–3) + optional `--enrich` (`summary_model`, `extraction_model` from `config/embeddings_config.json` -> `summary_short`, `candidate_entities`):
```bash
# Standard System-1 triage across all threads:
python3 .agents/scripts/triage_threads.py --db chat.db

# Enrich salient threads with summaries and entity candidates using configured models:
python3 .agents/scripts/triage_threads.py --db chat.db --enrich
```
- **Radar 1 (Behavioral Anomalies):** `is_atypical`, `interlocutor_surprised`.
- **Radar 2 (Acute Emotional Peaks):** `profound_sadness`, `euphoric_joy`, `intense_rage`.
- **Radar 3 (Advice-Seeking Dilemmas):** `is_advice_seeking` (intimate confessions, existential crises, advice requests).

## 5. Thread Disentanglement Engine (RAT-FBP)
1. **Explicit Reply (`reply_to_id`):** quotes anchor -> attaches to anchor's topic cluster.
2. **Forward Burst Continuation:** same sender, <=180s, no quote -> inherits active thread & parent.
3. **Inferred Response:** interlocutor reply <=60m (3600s), no quote -> links to active exchange.
4. **50-Message Cap:** `MAX_THREAD_MESSAGES = 50`; overflow deterministically splits into `_p2`, `_p3`, ... linked via `parent_thread_id`.
5. **Silence Segmentation:** gap >2h splits session; gap >24h inserts into `silence_gaps`.
6. **Query-Time Context Audit:** threads stay topic-partitioned in SQLite; audit ±5 boundary/lineage context via `query_chat.py --around <id> -n 5` or `query_chat.py -t <parent_or_child_thread_id>`.

## 6. Complete SQLite Database Schema Reference
Access/mutate via sanctioned CLI only (`[TOOLCHAIN]` rule 02).

- **`chats`**: `chat_id` (TEXT PK, e.g. `c_11111`, `c_mama`), `chat_name` (TEXT), `chat_type` (TEXT: `personal_chat`, `private_group`, ...), `source_files` (TEXT), `total_messages` (INT), `total_threads` (INT), `start_date` (TEXT ISO8601), `end_date` (TEXT ISO8601).
- **`messages`**: `chat_id` (TEXT), `id` (INT) — `PK(chat_id, id)`; `date` (TEXT `YYYY-MM-DDTHH:MM:SS`), `sender` (TEXT), `reply_to_id` (INT), `thread_id` (TEXT, e.g. `c_11111_t101`), `link_type` (TEXT: `explicit_reply`|`burst_continuation`|`inferred_response`|`session_root`), `text` (TEXT), `char_count` (INT), `word_count` (INT).
- **`threads`**: `thread_id` (TEXT PK: `<chat_id>_t<id>` or `<chat_id>_t<id>_p<N>`), `chat_id` (TEXT), `parent_thread_id` (TEXT, NULL for roots; set on 50-msg split), `anchor_message_id` (INT), `start_date` (TEXT), `end_date` (TEXT), `message_count` (INT, <=50), `participants` (TEXT CSV), `initiator` (TEXT), `dialogue_text` (TEXT).
- **`silence_gaps`**: `chat_id` (TEXT), `silence_start_date` (TEXT), `silence_end_date` (TEXT), `silence_duration_hours` (REAL), `last_sender` (TEXT), `initiator` (TEXT, broke silence).
- **`thread_triage`**: `thread_id` (TEXT PK), `chat_id` (TEXT), `salience_score` (INT 0–100), `psychological_category` (TEXT, e.g. `vulnerability_admission`, `conflict_interpersonal`), `is_atypical` (BOOL, R1), `interlocutor_surprised` (BOOL, R1), `is_acute_emotional_peak` (BOOL, R2), `peak_type` (TEXT: `profound_sadness`|`euphoric_joy`|`intense_rage`), `is_advice_seeking` (BOOL, R3), `mentions_third_party` (BOOL, R4), `triage_reason` (TEXT).
- **`chat_entities`**: `entity_id` (TEXT NOT NULL, slug e.g. `john_smith`, `older_sister`), `chat_id` (TEXT NOT NULL) — `PK(chat_id, entity_id)`; `name_or_alias` (TEXT NOT NULL), `verified_role` (TEXT, e.g. `ex-partner`, `platonic friend`), `associated_descriptors` (TEXT, e.g. `software engineer`, `university mentor`), `is_ex_partner` (INT DEFAULT 0), `is_romantic` (INT DEFAULT 0), `confidence` (TEXT DEFAULT `'unverified'`: `verified`|`unverified`|`hypothetical`), `first_msg_id` (INT), `notes` (TEXT), `created_at` (TEXT ISO8601), `updated_at` (TEXT ISO8601).
- **`chat_descriptors`**: `chat_id` (TEXT NOT NULL), `descriptor` (TEXT NOT NULL, lowercase e.g. `sister`, `us guy`) — `PK(chat_id, descriptor)`; `cardinality` (TEXT NOT NULL: `SINGLETON_K1`|`POLYSEMOUS_K_GT_1`|`UNRESOLVED`), `estimated_count` (INT DEFAULT 1), `mapped_entity_ids` (TEXT CSV), `evidence_msg_ids` (TEXT), `needs_recheck` (INT DEFAULT 0; set to 1 on manifest refresh), `audited_at` (TEXT ISO8601).
- **`staging_entities`**: `staging_id` (INT PK AUTOINCREMENT), `chat_id` (TEXT NOT NULL), `proposed_name` (TEXT NOT NULL), `proposed_role` (TEXT), `anchors` (TEXT), `context_notes` (TEXT), `source_thread_id` (TEXT), `proposed_by` (TEXT NOT NULL DEFAULT `'entity-investigator'`), `status` (TEXT NOT NULL DEFAULT `'pending'`: `pending`|`approved`|`merged`|`rejected`), `reviewed_at` (TEXT), `resolution_notes` (TEXT), `created_at` (TEXT).
- **`thread_entity_audit`**: `thread_id` (TEXT PK), `chat_id` (TEXT NOT NULL), `status` (TEXT NOT NULL), `last_known_count` (INT DEFAULT 0), `probability` (REAL), `notes` (TEXT), `audited_at` (TEXT NOT NULL).
- **`inspected_threads`**: `chat_id` (TEXT NOT NULL), `thread_id` (TEXT NOT NULL) — `PK(chat_id, thread_id)`; `inspected_by` (TEXT NOT NULL), `stage` (TEXT NOT NULL), `findings_summary` (TEXT), `thematic_tags` (TEXT), `covered_spheres` (TEXT), `coverage` (TEXT DEFAULT `'full'`), `entities_detected` (TEXT), `unresolved_pronouns` (TEXT), `inspected_at` (TEXT NOT NULL).
- **`discovered_facts`**: `fact_id` (INT PK AUTOINCREMENT), `chat_id` (TEXT NOT NULL), `thread_id` (TEXT), `anchor_msg_id` (INT), `category` (TEXT NOT NULL), `sphere_id` (TEXT), `target_agent` (TEXT), `subject` (TEXT DEFAULT `''`), `fact_summary` (TEXT NOT NULL), `verbatim_quote` (TEXT NOT NULL), `discovered_by` (TEXT), `created_at` (TEXT NOT NULL).
- **`fact_quotes`**: `quote_id` (INT PK AUTOINCREMENT), `fact_id` (INT NOT NULL REFERENCES `discovered_facts(fact_id)` ON DELETE CASCADE), `chat_id` (TEXT NOT NULL), `thread_id` (TEXT), `msg_id` (INT NOT NULL), `sender` (TEXT), `timestamp` (TEXT), `verbatim_quote` (TEXT NOT NULL), `evidence_role` (TEXT DEFAULT `'core_evidence'`), `created_at` (TEXT NOT NULL).
- **`custom_report_sections`**: `section_id` (INT PK AUTOINCREMENT), `chat_id` (TEXT NOT NULL), `section_title` (TEXT NOT NULL), `section_type` (TEXT NOT NULL DEFAULT `'chapter'`), `target_filename` (TEXT NOT NULL), `rationale` (TEXT NOT NULL), `suggested_target_agent` (TEXT NOT NULL DEFAULT `'chapter-drafter'`), `associated_threads` (TEXT), `key_quotes` (TEXT), `status` (TEXT NOT NULL DEFAULT `'pending'`), `created_at` (TEXT NOT NULL).
- **`report_citations`**: `citation_id` (INT PK AUTOINCREMENT), `chat_id` (TEXT NOT NULL), `anchor_msg_id` (INT NOT NULL), `chapter` (TEXT NOT NULL), `section_file` (TEXT), `created_at` (TEXT NOT NULL).

## 7. Verification Checklist
- [ ] New analysis on different data -> prior `chat.db` purged via `--clean` (or isolated DB).
- [ ] `setup_config.py` exited `0`.
- [ ] `db_builder.py` completed without errors.
- [ ] `vector_indexer.py --index` vectorized threads.
- [ ] `triage_threads.py` populated `thread_triage`.
- [ ] `query_chat.py --db chat.db --stats` reports valid non-zero counts.
