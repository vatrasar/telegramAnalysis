---
trigger: always_on
---

# Analytical CLI Engine & Search/Q&A Query Reference

Syntax: `[SCOPE: REQUIRE x !FORBID y]`. All queries run via `python3 .agents/scripts/query_chat.py --db chat.db -C "<chat_id>"` (multi-chat DBs REQUIRE `-C <chat_id>`, or explicit `-C all` for read-only cross-chat lookups).

## 1. Context Protection & Truncation Guard
- [RAW-JSON: !FORBID loading raw Telegram JSON exports (>1,000 msgs) into context; if `chat.db` missing, activate `chat-data-ingestion` skill]
- [TRUNCATION-GUARD: CLI display truncates messages >`1,500` chars (`[⚠️ WIADOMOŚĆ UCIĘTA: ...]`); inspect full text via `query_chat.py -m <msg_id> --part <N>` or `--all`]

## 2. Search & Context Inspection Matrix (`query_chat.py`)

### 2.1 Qualitative Search & Context Verification
```bash
# Pre-verified facts & semantic thread search (use short natural phrases; repeat --semantic for multiple angles):
python3 .agents/scripts/query_chat.py -C "<chat_id>" --semantic-facts "<question>"
python3 .agents/scripts/query_chat.py -C "<chat_id>" --semantic "<phrase 1>" --semantic "<phrase 2>" -n 10
python3 .agents/scripts/query_chat.py -C "<chat_id>" --facts-for-thread <thread_id>

# Lexical FTS5 search (supports OR/AND/NOT and prefix wildcards word*, sender filter):
python3 .agents/scripts/query_chat.py -C "<chat_id>" -s "keyword1* OR keyword2*" -S "<SenderName>" -n 15
python3 .agents/scripts/query_chat.py -C "<chat_id>" -st "topic1 OR topic2*"

# Multi-thread snippet reconnaissance (Scaledown extraction + windowed turns):
python3 .agents/scripts/query_chat.py -C "<chat_id>" -ts <tid1> <tid2> <tid3> --mentions "<Key_Terms>"

# Context verification (thread-scoped N-5..N+5 with auto-attached reply parents, cross-thread boundary audit, & reply chain):
python3 .agents/scripts/query_chat.py -C "<chat_id>" --around <msg_id> -n 5 --in-thread  # Recommended: same-thread window + auto-attached reply parents
python3 .agents/scripts/query_chat.py -C "<chat_id>" --around <msg_id> -n 5              # Cross-thread chronological audit (ONLY for boundary splits)
python3 .agents/scripts/query_chat.py -C "<chat_id>" -c <msg_id>                         # Required for multi-hop/ambiguous [Reply to #X] chains
python3 .agents/scripts/query_chat.py -C "<chat_id>" -t <thread_id>          # Partition (respects cache)
python3 .agents/scripts/query_chat.py -C "<chat_id>" -t <thread_id> --forward  # Forward to resolution
python3 .agents/scripts/query_chat.py -C "<chat_id>" -t <thread_id> --backward # Backward to origin
python3 .agents/scripts/query_chat.py -C "<chat_id>" -t <thread_id> --full     # All partitions
python3 .agents/scripts/query_chat.py -C "<chat_id>" -t <thread_id> --force    # Only per rule 01
python3 .agents/scripts/query_chat.py -C "<chat_id>" -t <thread_id> -so        # Summary + candidates only
python3 .agents/scripts/query_chat.py -C "<chat_id>" -c <msg_id>              # Vertical reply tree
python3 .agents/scripts/query_chat.py -C "<chat_id>" -m <msg_id> --part 1     # Paginated long msg
python3 .agents/scripts/query_chat.py -C "<chat_id>" -m <msg_id> --all        # Full long msg
```

### 2.2 Quantitative Relational & Timeline Metrics
```bash
python3 .agents/scripts/query_chat.py -C "<chat_id>" --stats
python3 .agents/scripts/query_chat.py -C "<chat_id>" --gaps --min-days 7
python3 .agents/scripts/query_chat.py -C "<chat_id>" --timeline
python3 .agents/scripts/query_chat.py -C "<chat_id>" --burning-days
```

### 2.3 Diagnostic Salience Radars (System-1 Triage)
```bash
python3 .agents/scripts/query_chat.py -C "<chat_id>" --anomalies-only
python3 .agents/scripts/query_chat.py -C "<chat_id>" --emotional-peaks
python3 .agents/scripts/query_chat.py -C "<chat_id>" --advice-seeking
python3 .agents/scripts/query_chat.py -C "<chat_id>" --triaged-threads --limit 25
python3 .agents/scripts/query_chat.py -C "<chat_id>" --triage-status
```

### 2.4 Watchdog v2 Entity Grounding, Staging & Sharding
```bash
# Cast & entity lookup (core cast index, hybrid core+minor search, full details + confusable warnings):
python3 .agents/scripts/query_chat.py -C "<chat_id>" --entity-briefs
python3 .agents/scripts/query_chat.py -C "<chat_id>" --entity-briefs --ids <id1,id2>
python3 .agents/scripts/query_chat.py -C "<chat_id>" --search-entities "<query>"
python3 .agents/scripts/query_chat.py -C "<chat_id>" --entities
python3 .agents/scripts/query_chat.py -C "<chat_id>" --descriptors
python3 .agents/scripts/query_chat.py -C "<chat_id>" --audit-descriptor "<role_or_descriptor>"

# Watchdog v2 scan, staging, circle classification & logical reconciliation:
python3 .agents/scripts/query_chat.py -C "<chat_id>" --run-entity-watchdog --pause-on-escalation --defer-staging
python3 .agents/scripts/query_chat.py -C "<chat_id>" --finalize-watchdog-staging --json
python3 .agents/scripts/query_chat.py -C "<chat_id>" --consolidate-pending-duplicates --json
python3 .agents/scripts/query_chat.py -C "<chat_id>" --classify-staging-circles --json
python3 .agents/scripts/query_chat.py -C "<chat_id>" --pending-reconcile-groups --json
python3 .agents/scripts/query_chat.py -C "<chat_id>" --resolve-entities-batch '{"resolutions":[...],"approve_remaining":true}'
python3 .agents/scripts/query_chat.py -C "<chat_id>" --flag-duplicate-entity "<EntityA>" "<EntityB>" --reason "<proof>"
python3 .agents/scripts/query_chat.py -C "<chat_id>" --pending-duplicate-flags
python3 .agents/scripts/query_chat.py -C "<chat_id>" --record-distinct-pair "<EntityA>" "<EntityB>" --reason "<anchors>"
python3 .agents/scripts/query_chat.py -C "<chat_id>" --check-watchdog-gate
python3 .agents/scripts/query_chat.py -C "<chat_id>" --shard-entity "<Name>" --batch-size 15
```
