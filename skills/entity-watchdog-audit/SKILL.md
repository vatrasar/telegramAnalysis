---
name: entity-watchdog-audit
description: >-
  Supervised multi-agent candidate clustering, anti-conflation audits, and System-1 sweeps for registering
  third-party entities without context flooding.
---

# Supervised Multi-Agent Entity Watchdog & Anti-Conflation Protocol

This skill provides the operational protocol, candidate clustering flow, immediate anti-conflation audits, and System-1 sweep verification for registering third-party entities with zero context flooding and strict anti-bleeding guards.

---

## 1. Overview & Two-Tier Supervisory Architecture

In longitudinal chat archives, participants frequently discuss dozens of third-party individuals (family, suitors, coworkers, medical staff). Analyzing these sequentially through slow single-thread loops causes severe operational latency.

To maximize throughput while eliminating duplicate registrations and character conflation:
1. **Main Agent (Coordinator):** Fully delegates the entity audit milestone to the dedicated **Entity Registry Supervisor** (`entity-supervisor`).
2. **Entity Supervisor (`entity-supervisor`):** Acts as the **Single Source of Truth and Sole Write Authority**. It groups extracted candidates into logical character clusters, dispatches parallel investigator subagents, enforces immediate anti-conflation audits, and clears the watchdog gate. **The Supervisor NEVER reads raw thread transcripts directly (`-t`) — thread reconnaissance belongs strictly to `entity-investigator`.**
3. **Investigator Subagents (`entity-investigator`):** Parallel read-only analysts dynamically scaled to candidate clusters (without artificial concurrency caps). They inspect threads assigned to character clusters, verify real identity, and return structured findings. **Workers do not write to SQLite.**
4. **Immediate Anti-Conflation Guard:** The Supervisor immediately audits colliding entities (sharing names, roles, or nationalities) to prevent attribute bleeding before deep profiling.

---

## 2. The 6-Step Supervisory Watchdog Protocol

### Step 1: Bulk System-1 Screening & Scaledown Candidate Extraction
1. Verify whole-chat System-1 triage has screened all threads:
   ```bash
   python3 project/scripts/triage_threads.py -C <chat_id> --status
   ```
2. Verify batch enrichment (summary & candidate entity extraction) is complete:
   ```bash
   python3 project/scripts/query_chat.py -C <chat_id> --candidates
   ```

### Step 2: Candidate Screening & Logical Clustering
1. The Supervisor checks candidate mentions across third-party threads:
   ```bash
   python3 project/scripts/query_chat.py -C <chat_id> --candidates
   ```
2. **Automated System-1 Candidate Screening & Noise Discard:**
   The Supervisor executes automated System-1 screening via OpenRouter Decisions API:
   ```bash
   python3 project/scripts/query_chat.py -C <chat_id> --triage-candidates-system1
   ```
   This separates genuine interpersonal third parties from transactional noise, automatically registering discarded noise words in the database (`chat_descriptors`) and retaining genuine interpersonal contacts without spawning subagents.
3. **Generate Hybrid Clusters & Conflation Alerts:**
   The Supervisor runs: `python3 project/scripts/query_chat.py -C <chat_id> --suggest-clusters --json`
   This automatically forms 2–3 candidate clusters based on shared thread co-occurrence and role match, while highlighting `high_conflation_risks` to prevent accidental merges ($K=1$ vs $K \ge 2$).

### Step 3: Dynamic Parallel Investigator Dispatch on Clusters
The Supervisor invokes parallel `entity-investigator` subagents (`Model: "inherit"`), dynamically scaled to the number of candidate clusters without artificial limits or wave batching:
- Each worker receives one specific character cluster (2–3 candidates) with explicit candidate-to-thread mappings (e.g. from `--suggest-clusters`) and associated thread IDs.
- **Strict Assigned-Threads Boundary:** Workers are strictly confined to their assigned thread IDs. Global vector/semantic queries (`--semantic`), unconstrained keyword digging (`-s`), and unconstrained candidate extractions (`--candidates` without `-ts`) across unrelated threads are strictly prohibited.
- **Rapid Snippet Reconnaissance Protocol:** Workers execute a single initial call:
  ```bash
  python3 project/scripts/query_chat.py -C <chat_id> -ts <tid1> -ts <tid2> ... --mentions "<alias1>, <alias2>"
  ```
  *(Supports comma-separated keyword lists or repeated `--mentions` flags).*
  - Inspect Thread Audit Cache: If any thread was already inspected, cached findings and unresolved pronouns (`he/she`) are automatically displayed.
  - **Stop-When-Identified & Rapid Closure (2–3 Turns Target):** Once identity, role, and quote anchors are established and no contradictions exist across snippets, workers **STOP** immediately without loading full transcripts or digging further.
  - **Split Entity (Anti-Homonim) Guard:** If snippets reveal contradictory roles or locations (e.g. *Kaleb coworker* vs. *Kaleb Tinder*), workers treat them as distinct individuals ($K=2$) and read only that specific thread (`-t <id> --force`).
- **Thread Audit Cache Recording:** Workers cache their findings in SQLite:
  ```bash
  python3 project/scripts/query_chat.py -C <chat_id> --record-thread-audit <thread_id> \
    --coverage full \
    --entities-detected "<Identified>" \
    --unresolved "on/he: <clues about unresolved mentions>" \
    --findings "<Summary>"
  ```
- **Two-Tier In-Flight Immediate Registration Invariant:**
  Workers MUST stage verified candidates into SQLite immediately at every step (Tier 1: immediately after `-ts` snippet batch for clear entities; Tier 2: immediately after `-t` transcript for escalated threads), never accumulating or postponing registrations to the end of the batch:
  - Staging command:
  ```bash
  python3 project/scripts/query_chat.py -C <chat_id> \
    --stage-entity "<Canonical_Name>" --role "<Role>" \
    --desc "<Anchors & Context>" --source-thread <tid>
  ```
- **Database-First IPC & Ultra-Compact Handshake Protocol:**
  Workers are **strictly forbidden** from returning multi-page narrative essays, raw quote dumps, or verbose reasoning in conversational messages back to the Supervisor. All analytical substance must be recorded in SQLite (`staging_entities` and `inspected_threads`). The completion message via `send_message` or turn completion MUST be an ultra-compact status handshake ($\le 5$ lines, $\le 150$ tokens):
  ```text
  AUDIT COMPLETE: cluster <Cluster_Name> (threads: <tid1>, <tid2>, ...).
  SQLITE PERSISTED: <N> entities staged in staging_entities, <M> threads audited in inspected_threads.
  UNRESOLVED / PRONOUN GAPS: None (or specific unresolved antecedent).
  READY FOR REVIEW.
  ```

### Step 4: Wave-1 Barrier, Batch Staging Review & Consolidated Anti-Conflation Audit
1. **Wave-1 Synchronization Barrier & Supervisor Batch Staging Review (Max 10 per Call):**
   Wait until **ALL** dispatched Wave-1 `entity-investigator` workers have returned their $\le 5$-line handshakes before querying staging. Then inspect pending proposals directly from SQLite (`python3 project/scripts/query_chat.py -C <chat_id> --pending-entities` returning a compact ~300-token table) and resolve them in batches of **at most 10 entities per call** via `--resolve-entities-batch`:
   ```bash
   python3 project/scripts/query_chat.py -C <chat_id> --resolve-entities-batch '[
     {"staging_id": 1, "action": "approve", "canonical_name": "<Name>", "role": "<Role>"},
     {"staging_id": 2, "action": "merge", "into_entity": "<Target_Name>", "reason": "<reason>"},
     {"staging_id": 3, "action": "reject", "reason": "<explicit_reason>"}
   ]'
   ```
   *(Single-item flags `--approve-entity`, `--merge-entity`, `--reject-entity` remain available for 1–2 items. Workers persist thread audits via `--record-thread-audit` and incidental Subject facts directly via `--record-facts-batch`; the Supervisor never ingests worker JSONs).*
2. **🚨 Consolidated Anti-Conflation Audit & Disambiguation Scans:**
   Once initial staging review is completed, run the audit across the entire cast:
   ```bash
   python3 project/scripts/query_chat.py -C <chat_id> --conflation-audit
   ```
   If any collision risk is flagged (`HIGH_RISK`):
   - Dispatch an `entity-investigator` subagent for a **Disambiguation Scan** comparing the suspect pair.
   - **If confirmed DISTINCT individuals:**
     ```bash
     python3 project/scripts/query_chat.py -C <chat_id> \
       --record-distinct-pair "<EntityA>" "<EntityB>" --reason "<evidence anchors>"
     ```
     This automatically updates notes on both entities with negative boundaries (`NOT <Other>`), marks them as `GUARDED`, and caches the pair.
   - **If confirmed SAME individual:** Merge via `--merge-entity`.

### Step 5: Gate Clearance & Verification
Verify that the gatekeeper passes:
```bash
python3 project/scripts/query_chat.py -C <chat_id> --check-watchdog-gate
```
Exits with code 0 (`[✓] PASSED: Entity Discovery verified`) when 0 pending proposals remain in staging and 0 high-risk conflations exist.

---

### PHASE B: Deep Salient Entity Profiling & Relational Dossiers

Once the complete entity registry is established and the Watchdog Gate is resolved:
1. **Subject-Centric Salience Screening:** Retain all figures of psychological, attachment, familial, romantic (including suitors), or clinical significance to the **Subject** (the profiled individual).
   - **Strict Interlocutor Boundary in Phase B:** Profile the Interlocutor solely for the direct conversational dyad (`Interlocutor_Dyad.md`). Never spawn deep profilers for figures belonging *solely* to the Interlocutor's personal circle (parents, coworkers, local dates). However, **mutual acquaintances** connected to both the Subject and the Interlocutor (e.g. shared friends, mutual colleagues) ARE valid and qualified for profiling.
   - **Phase B Salience Gate (Batched Dispatch):** Deep-profile ONLY figures qualifying under the Salience Gate: (1) core family/caregivers with real impact, (2) key romantic figures (exes, current interests, serious suitors), or (3) recurring/high-impact figures ($\ge 2$ salient threads in `--entity-profile-map`, or 1 thread with clear conflict, trauma, authority pressure, or close confidant bond). Keep one-off anecdotal acquaintances/illustrative mentions strictly in `chat_entities` (Phase A) without spawning deep profilers. Pack qualifying figures into batched `entity-deep-profiler` workers (**up to 5 entities** and **$\le 15$ combined unique salient threads** per worker; dedicated worker only for heavy entities with $> 10$ salient threads).
2. **Negative Boundary Injection:** Provide deep profilers with explicit per-entity boundaries (`NOT <Other>`).
3. **Dynamic Parallel Profiling, Pre-Mapping & Dual-Module Protocol:**
   - **Central Dyad:** Dispatch `interlocutor-dyad-profiler` to execute unified macro-metrics and grounding (`--stats --gaps --timeline --burning-days --interlocutor-grounding --dyad-episodes`), synthesize `reports/<chat_id>_entities/Interlocutor_Dyad.md`, and persist structured behavioral facts (separation anxiety, initiative asymmetry, burning days) into `discovered_facts` with targeted downstream routing (`target_agent`).
   - **Third-Party Salient Figures:** Dispatch batched `entity-deep-profiler` subagents in parallel (up to 5 entities / $\le 15$ combined threads per worker; dedicated worker for heavy entities $> 10$ threads). Shared threads within a batch are read once.
     - **System-1 Pre-Mapping & Dual-Gate Filter:** Before querying, run `query_chat.py -C <chat_id> --entity-profile-map "<Name>"` to filter candidate threads via System-1 dual-gate (`relational_depth` and `biographical_salience` >= 0.8), eliminating noise threads and producing salience-ranked shards.
     - **Dual-Module Dossier Mandate:** Every dossier establishes both **Module A** (Biographical Factsheet: occupation, location, key traits/health markers) and **Module B** (Relational Impact: power balance, conflict axis, subject ego defenses, and self-esteem impact).
     - **Autonomous Helper Sharding via `entity-shard-auditor` ($N > 15$ threads):**
       When an entity has $> 15$ threads (exceeding the global researcher limit), the profiler self-scales by dispatching `entity-shard-auditor` subagents across pre-mapped shard packages (up to 15 threads each). Profiler waits for `send_message` returns and synthesizes findings into `reports/<chat_id>_entities/<Entity>.md`. Hacking `.jsonl` transcript logs or running `tail` is strictly prohibited.
   - **Noise-Gated Semantic Searches:** Semantic concept queries (`--semantic`) automatically apply a minimum similarity threshold (`--min-score 0.55`) to eliminate irrelevant vector noise.
4. **Dossier Consolidation:** Persist dossiers into `reports/<chat_id>_entities/<Entity>.md`.

---

## 3. CLI Command Reference

```bash
# Display extracted candidate entities from thread triage:
python3 project/scripts/query_chat.py -C <chat_id> --candidates
python3 project/scripts/query_chat.py -C <chat_id> --candidates --json

# Interlocutor Biographical Grounding & Dyadic Episode Matrix (System-1):
python3 project/scripts/query_chat.py -C <chat_id> --interlocutor-grounding
python3 project/scripts/query_chat.py -C <chat_id> --dyad-episodes

# Third-Party Entity Pre-Mapping & Batch Queue (System-1):
python3 project/scripts/query_chat.py -C <chat_id> --entity-profile-queue
python3 project/scripts/query_chat.py -C <chat_id> --entity-profile-map "<Canonical_Name>"

# Query dynamic candidate entity shard for screener subagents:
python3 project/scripts/query_chat.py -C <chat_id> --candidates --candidates-shard <X/Y> --json

# Register discovered recurring noise words (Supervisor ONLY):
python3 project/scripts/query_chat.py -C <chat_id> --add-noise-word "<word1>, <word2>"

# Stage a candidate entity into staging table (Workers):
python3 project/scripts/query_chat.py -C <chat_id> --stage-entity "<Name>" --role "<Role>" --desc "<Context>" --source-thread <tid>
python3 project/scripts/query_chat.py -C <chat_id> --stage-entities-batch '<json_array>' --source-thread <tid>

# Inspect pending candidate entities in staging (Supervisor ONLY):
python3 project/scripts/query_chat.py -C <chat_id> --pending-entities

# Approve, merge, or reject staged candidate entities (Supervisor ONLY; max 10 per batch call):
python3 project/scripts/query_chat.py -C <chat_id> --resolve-entities-batch '<json_array>'
python3 project/scripts/query_chat.py -C <chat_id> --approve-entity <staging_id> --canonical-name "<Canonical_Name>"
python3 project/scripts/query_chat.py -C <chat_id> --merge-entity <staging_id> --into-entity "<Target_Name>" --reason "<reason>"
python3 project/scripts/query_chat.py -C <chat_id> --reject-entity <staging_id> --reason "<explicit_reason>"

# Record an audited distinct entity pair with negative boundaries (Supervisor ONLY):
python3 project/scripts/query_chat.py -C <chat_id> --record-distinct-pair "<EntityA>" "<EntityB>" --reason "<anchors>"

# Run immediate anti-conflation and collision audit across registered entities:
python3 project/scripts/query_chat.py -C <chat_id> --conflation-audit
python3 project/scripts/query_chat.py -C <chat_id> --conflation-audit --json

# Verify hard-stop gate status (exit 0 on complete, 1 on fail):
python3 project/scripts/query_chat.py -C <chat_id> --check-watchdog-gate
```

---

## 4. Hard-Stop Blocking Gate & Downstream Prerequisites

The Entity Watchdog is a **strict programmatic prerequisite**:
1. `thread_checklist.py --init -C <chat_id>` and `checklist.py --init -C <chat_id>` verify the watchdog gate (`--check-watchdog-gate`).
2. Programmatically blocks (`exit 1`) if:
   - Any candidate entity proposals in `staging_entities` remain in `pending` status.
   - Any unresolved `HIGH_RISK` collisions exist in `--conflation-audit`.
3. Passes (`exit 0`) only when all candidate proposals are resolved (approved/merged/rejected), zero conflation risks remain, and handles 0-entity chats gracefully.
4. The Supervisor NEVER executes raw thread message dumps (`-t`) or legacy thread-by-thread scans (`--watchdog-scan`). Full character discovery is driven through candidate triage, dynamic screener sharding, parallel snippet investigators, and supervised staging resolution.
