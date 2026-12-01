---
name: entity-watchdog-audit
description: >-
  Supervised multi-agent candidate clustering, anti-conflation audits, and System-1 sweeps for registering
  third-party entities without context flooding.
---

# Supervised Multi-Agent Entity Watchdog & Anti-Conflation Protocol (Phase-A Grounding)

[INVARIANTS: rules 01+02 apply in full (in-flight registration, DB-first IPC, <=5-line/<=150-token handshake, K=1 vs K>=2 cardinality, watchdog gate).]

## 1. Two-Tier Supervisory Architecture
- **Coordinator:** delegates entity audit to `entity-supervisor`.
- **`entity-supervisor` (Sole Write Authority to `chat_entities`):** clusters candidates -> dispatches parallel `entity-investigator`s -> runs anti-conflation audit -> clears watchdog gate. [!FORBID reading raw transcripts (`-t`) or running `--watchdog-scan --sweep`]
- **`entity-investigator`:** parallel analysts scaled dynamically to candidate clusters (no artificial concurrency caps); inspect assigned cluster threads (max `15–20` threads/worker), stage via `--stage-entity`/`--record-thread-audit`/`--record-facts-batch` [!FORBID writes to `chat_entities`].

## 2. Supervisory Watchdog Protocol

### Step 1: Bulk System-1 Screening & Scaledown Extraction
Verify triage + batch enrichment:
```bash
python3 .agents/scripts/triage_threads.py -C <chat_id> --status
python3 .agents/scripts/query_chat.py -C <chat_id> --candidates
```

### Step 2: Candidate Screening & Logical Clustering
1. Inspect candidates (`--candidates`), then run System-1 screening (auto-logs transactional noise to `chat_descriptors`, keeps interpersonal contacts without spawning subagents):
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --triage-candidates-system1
   ```
2. Generate hybrid 2–3 candidate clusters + `high_conflation_risks` ($K=1$ vs $K \ge 2$):
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --suggest-clusters --json
   ```

### Step 3: Dynamic Parallel Investigator Dispatch on Clusters
Dispatch parallel `entity-investigator` (`Model: "inherit"`), 1 worker per cluster (2–3 candidates + explicit candidate-to-thread IDs; no wave caps):
- [SCOPE: REQUIRE stay within assigned thread IDs !FORBID `--semantic`, unconstrained `-s`, or `--candidates` without `-ts`]
- **Snippet recon (single initial call; space-separated or repeated `-ts`, comma-separated or repeated `--mentions`):**
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> -ts <tid1> <tid2> ... --mentions "<alias1>, <alias2>"
  ```
  - Auto-displays cached audit findings + unresolved pronouns (`he/she`) if thread already inspected.
  - [STOP-WHEN-IDENTIFIED: 2–3 turns target; identity + role + anchors clear with no contradictions => STOP immediately !FORBID full transcript reads]
  - [ANTI-HOMONYM: contradictory roles/locations (e.g. *Kaleb coworker* vs *Kaleb Tinder*) => split as distinct ($K=2$) and read ONLY that thread via `-t <id> --force`]
- **Cache thread audit & stage immediately (In-Flight Registration: Tier 1 after `-ts`, Tier 2 after `-t`):**
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> --record-thread-audit <thread_id> \
    --coverage full \
    --entities-detected "<Identified>" \
    --unresolved "on/he: <clues about unresolved mentions>" \
    --findings "<Summary>"
  ```
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> \
    --stage-entity "<Canonical_Name>" --role "<Role>" \
    --desc "<Anchors & Context>" --source-thread <tid>
  ```
- **Handshake template** (DB-first IPC -> `staging_entities`, `inspected_threads`; return via `send_message`/turn end):
  ```text
  AUDIT COMPLETE: cluster <Cluster_Name> (threads: <tid1>, <tid2>, ...).
  SQLITE PERSISTED: <N> entities staged in staging_entities, <M> threads audited in inspected_threads.
  UNRESOLVED / PRONOUN GAPS: None (or specific unresolved antecedent).
  READY FOR REVIEW.
  ```

### Step 4: Wave-1 Barrier, Batch Staging Review & Consolidated Anti-Conflation Audit
1. **Wave-1 Barrier -> Batch Review (max 10/call):** Wait for ALL Wave-1 handshakes -> inspect `python3 .agents/scripts/query_chat.py -C <chat_id> --pending-entities` -> resolve via `--resolve-entities-batch` (single-item `--approve-entity`/`--merge-entity`/`--reject-entity` for 1–2 items; supervisor never ingests worker JSONs):
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --resolve-entities-batch '[
     {"staging_id": 1, "action": "approve", "canonical_name": "<Name>", "role": "<Role>"},
     {"staging_id": 2, "action": "merge", "into_entity": "<Target_Name>", "reason": "<reason>"},
     {"staging_id": 3, "action": "reject", "reason": "<explicit_reason>"}
   ]'
   ```
2. **Consolidated Anti-Conflation Audit:**
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --conflation-audit
   ```
   Try `--auto-triage-conflation` or, for any unresolved `HIGH_RISK` pair, dispatch `entity-investigator` for Disambiguation Scan:
   - **DISTINCT:** sets `NOT <Other>` boundaries, marks `GUARDED`, caches pair:
     ```bash
     python3 .agents/scripts/query_chat.py -C <chat_id> \
       --record-distinct-pair "<EntityA>" "<EntityB>" --reason "<evidence anchors>"
     ```
   - **SAME:** merge via `--merge-entity`.

### Step 5: Gate Clearance & Verification
```bash
python3 .agents/scripts/query_chat.py -C <chat_id> --check-watchdog-gate
```
Exits `0` (`[✓] PASSED: Entity Discovery verified`) when 0 pending in `staging_entities` and 0 unresolved `HIGH_RISK` conflations remain.

## 3. CLI Command Reference

```bash
# Extracted candidates:
python3 .agents/scripts/query_chat.py -C <chat_id> --candidates
python3 .agents/scripts/query_chat.py -C <chat_id> --candidates --json

# Candidate shard for screener subagents:
python3 .agents/scripts/query_chat.py -C <chat_id> --candidates --candidates-shard <X/Y> --json

# Recurring noise words (Supervisor ONLY):
python3 .agents/scripts/query_chat.py -C <chat_id> --add-noise-word "<word1>, <word2>"

# Stage candidate entities (Workers):
python3 .agents/scripts/query_chat.py -C <chat_id> --stage-entity "<Name>" --role "<Role>" --desc "<Context>" --source-thread <tid>
python3 .agents/scripts/query_chat.py -C <chat_id> --stage-entities-batch '<json_array>' --source-thread <tid>

# Pending proposals (Supervisor ONLY):
python3 .agents/scripts/query_chat.py -C <chat_id> --pending-entities

# Resolve proposals (Supervisor ONLY; max 10/batch):
python3 .agents/scripts/query_chat.py -C <chat_id> --resolve-entities-batch '<json_array>'
python3 .agents/scripts/query_chat.py -C <chat_id> --approve-entity <staging_id> --canonical-name "<Canonical_Name>"
python3 .agents/scripts/query_chat.py -C <chat_id> --merge-entity <staging_id> --into-entity "<Target_Name>" --reason "<reason>"
python3 .agents/scripts/query_chat.py -C <chat_id> --reject-entity <staging_id> --reason "<explicit_reason>"

# Distinct pair with negative boundaries (Supervisor ONLY):
python3 .agents/scripts/query_chat.py -C <chat_id> --record-distinct-pair "<EntityA>" "<EntityB>" --reason "<anchors>"

# Anti-conflation audit:
python3 .agents/scripts/query_chat.py -C <chat_id> --conflation-audit
python3 .agents/scripts/query_chat.py -C <chat_id> --auto-triage-conflation
python3 .agents/scripts/query_chat.py -C <chat_id> --conflation-audit --json

# Watchdog gate (exit 0 pass, 1 fail):
python3 .agents/scripts/query_chat.py -C <chat_id> --check-watchdog-gate
```

## 4. Hard-Stop Blocking Gate
- Answering queries involving third parties requires `--check-watchdog-gate` exit `0`.
- Blocks (`exit 1`) if any `staging_entities` row is `pending` or any unresolved `HIGH_RISK` collision exists in `--conflation-audit`; passes (`exit 0`) when all resolved (handles 0-entity chats gracefully).
- [SUPERVISOR: !FORBID raw `-t` dumps or `--watchdog-scan --sweep` for initial discovery; discovery runs via candidate triage, dynamic screener sharding, parallel snippet investigators, and supervised staging resolution]
