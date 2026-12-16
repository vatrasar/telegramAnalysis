---
trigger: always_on
---

# Analytical CLI Engine & Database Query Protocol (Coordinator Tools)

These rules govern database access, macro-analytical exploration tools, diagnostic radars, and programmatic gates executed by the Main Coordinator.

---

## 1. Zero-Context-Pollution & Database Location Standard

1. **Context Protection Mandate:** NEVER load raw chat files (>1,000 messages) directly into context. All exploration operates via CLI queries against analytical SQLite databases.
2. **Standard Database Location:** Workspace root: `chat.db` (or `data/chat.db`).
3. **One-Off Database Setup & Fast-Path:** For initial raw ingestion (`db_builder.py`), database rebuilding, and vector index generation (`vector_indexer.py --index`), activate the `chat-data-ingestion` skill. If `chat.db` already exists with populated threads (`threads` count > 0), skip raw file parsing and threading entirely.
4. **Thread Inspection Delegation:** All System-1 triaged snippet audits (`-ts`), thread partition inspections (`-t`), and quote context verifications are executed exclusively by specialized subagents, protecting the Main Coordinator's primary context.

---

## 2. Coordinator Analytical CLI Matrix (`query_chat.py`)

The Main Coordinator executes the following CLI tools during session execution:

### 2.1 Step B.1: Lean Database Verification & Batch Enrichment (Coordinator ONLY)
To protect the Main Coordinator's primary context, macro-relational metrics (`--stats --gaps --timeline --burning-days`) are delegated to `interlocutor-dyad-profiler` in Step B.2, and salience radar sweeps / deep inspections are executed by subagents in Steps B.2–B.4. The Coordinator executes only:
```bash
# Verify database presence and System-1 triage status:
python3 .agents/scripts/query_chat.py -C "<chat_id>" --triage-status

# Scaledown batch enrichment (candidate entity extraction & short summaries for anomaly threads):
python3 .agents/scripts/triage_threads.py -C "<chat_id>" --enrich
```

### 2.3 Step B.5: Programmatic Hard-Stop Gates & Fact Blackboard Inspection
```bash
# Mandatory Triple Hard-Stop Gate Verification (must all exit 0 before Step B.6):
python3 .agents/scripts/query_chat.py --check-watchdog-gate -C <chat_id>
python3 .agents/scripts/thread_checklist.py --check -C <chat_id> [--subject "<name>"]
python3 .agents/scripts/checklist.py --check -C <chat_id> [--subject "<name>"]

# Fact Blackboard & Cast of Characters Inspection (require -C <chat_id> in multi-chat DBs; -C all for read-only cross-chat):
python3 .agents/scripts/query_chat.py -C "<chat_id>" --entity-briefs          # Core cast index (omits minor cast)
python3 .agents/scripts/query_chat.py -C "<chat_id>" --search-entities "<query>" # Hybrid semantic+lexical search (core+minor)
python3 .agents/scripts/query_chat.py -C "<chat_id>" --entity-briefs --ids <id1,id2> # Full details + confusable warnings
python3 .agents/scripts/query_chat.py -C "<chat_id>" --entities
python3 .agents/scripts/query_chat.py -C "<chat_id>" --descriptors

# Review Proposed Dynamic Custom Sections:
python3 .agents/scripts/thread_checklist.py -C <chat_id> [--subject "<name>"] --list-custom-sections
```
