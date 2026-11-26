---
name: subagent-thread-delta-audit
description: >-
  Delegates thread delta triage and deep forensic verification to Antigravity subagents. Use during post-spheres thread audits.
---

# Subagent Thread Delta Audit & Forensic Deep Dive Protocol

[INVARIANTS: rules 01+02 apply in full (N-5..N+5 audit, anti-snippet, System-1/SLM candidate-only, single-audit, late-entity `--stage-entity`, DB-first IPC, <=5 line / <=150 token handshake, no ad-hoc SQL, DELTA-TRIAGE/FRAUD).]

## 1. Prerequisites & Timing
- [TIMING: REQUIRE run strictly after Step B.3 Life Spheres (`checklist.py` 50-dimension baseline + entity catalog complete)]
- [DELTA: $\Delta = \text{Thread} \setminus \text{Baseline}$; resolve baseline-corroborating threads as redundant; deep-dive novel only]
- [ISOLATION: subagents run with `Model: "inherit"`; raw transcripts stay in subagent sandbox]

## 2. Phase 1: Delta Triage (Redundancy vs. Novelty)

### Step 1.1: Automated System-1 Delta Triage (Primary Fast Path)
Evaluates pending threads vs. Life Spheres baseline, resolves redundant/corroborating threads in SQLite, leaves novel threads open:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --auto-triage-delta
```

### Step 1.2: Fallback Manual Delta Slicing (12–15 Threads/Worker)
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --export-delta-manifest
```

### Step 1.3: Launch Delta Triage Subagents (12–15 Threads/Worker)
- Slice: 12–15 threads/worker ($\le 5$ only if $< 10$ remain). Launch in parallel via `invoke_subagent`:
  - `TypeName`: `thread-delta-triage` | `Role`: `Thread Delta Triage Evaluator (<batch_id>)` | `Model: "inherit"`
- **Prompt Structure:**
  ```text
  Evaluate 12-15 pending threads vs. established baseline.

  ESTABLISHED BASELINE:
  [300-500 word synthesis of known history, relationships, defenses from 50 spheres]

  PENDING THREADS (12-15):
  [Slice from --export-delta-manifest]

  TASK (DB-FIRST IPC):
  1. Classify each thread: REDUNDANT (corroborates baseline) or NOVEL (unmapped crisis/anomaly).
  2. Persist redundant threads in SQLite:
     python3 project/scripts/thread_checklist.py -C <chat_id> --resolve-redundant <id1> <id2> ... --reason "corroborating_<theme>"
  3. Return ONLY handshake (<= 5 lines, <= 150 tokens; !FORBID transcripts/essays):
     DELTA BATCH COMPLETE: batch <batch_id> (<N> threads).
     SQLITE RESOLVED: <X> threads marked redundant in thread_checklist.
     NOVEL IDENTIFIED: [<tid1>, <tid2>] (require deep dive).
     READY FOR STATUS CHECK.
  ```

### Step 1.4: Verification of Redundant Threads
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --status
```

## 3. Phase 2: Forensic Deep Dive Subagents (Up to 10 Novel Threads/Worker)
Partition `novel` threads into batches of $\le 10$/worker (1 worker if $\le 10$; parallel if $> 10$).

### Step 2.1: Launch Deep Dive Subagent(s)
Launch in parallel via `invoke_subagent`:
- `TypeName`: `forensic-thread-investigator` | `Role`: `Forensic Thread Investigator (<batch_id>)` | `Model: "inherit"`
- **Prompt Structure:**
  ```text
  Forensic audit on novel thread batch (<= 10) for chat <chat_id>:
  <thread_list with Spotter Epicenter Anchors (#<anchor_id>) if present>

  PER THREAD:
  1. Sniper recon & escalation:
     - If Spotter Epicenter Anchor (#<anchor_id>) present:
       python3 project/scripts/query_chat.py -C <chat_id> --around <anchor_id> -n 5
     - Topical/cohort snippets:
       python3 project/scripts/query_chat.py -C <chat_id> -ts <thread_ids...> --anomaly
       python3 project/scripts/query_chat.py -C <chat_id> -ts <thread_ids...> --semantic "<theme/topic>"
     - Conflict/turning point/subtext NOT covered by snippet or cached facts (`rules/01` `[CACHED-ANCHORS]`) -> escalate: `query_chat.py -t <thread_id> --force` or `query_chat.py -t <thread_id> --backward`.
  2. Verify Scaledown summary claims against verbatim text (!FORBID trusting unverified summaries).
  3. Extract 2-4 anchored quotes: `[#ID | YYYY-MM-DD]`.
  4. Adversarial post-check:
     python3 project/scripts/query_chat.py -C <chat_id> --anomaly-check <thread_id> --identified "<primary_finding>"
  5. Unmapped third party -> stage to `staging_entities` (!FORBID `--register-entity`):
     python3 project/scripts/query_chat.py -C <chat_id> --stage-entity "<Name/Role>" --role "<Role>" --desc "<Context>" --source-thread <thread_id>
  6. Persist thread audit to SQLite:
     python3 project/scripts/thread_checklist.py -C <chat_id> --update <thread_id> --set-status completed --findings "<Dynamics>" --quotes "<Anchored quotes>" --tags "<Tags>"
  7. Handshake (<= 5 lines, <= 150 tokens): thread_id, findings summary, `NEW ENTITIES STAGED: <N or None>`, status (!FORBID essays/transcripts).
  ```

## 4. Phase 3: Evidence Curation & Chapter Routing (`evidence-curator`)
After all novel threads are `completed`, dispatch via `invoke_subagent`:
- `TypeName`: `evidence-curator` | `Role`: `Forensic Evidence Curator` | `Model: "inherit"`

### Step 4.1: Automated System-1 Evidence Triage
Screen completed items, drop low-salience noise, auto-route to chapters in SQLite:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --auto-triage-evidence
```
Batch ingestion for pre-compiled routing lists:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --batch-route <routings.json>
```

### Step 4.2: Manual Evidence Valuation & Chapter Routing (Ad-Hoc $\le 5$ Items)
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --route-evidence <thread_id> \
  --target-agent "chapter-drafter" \
  --target-chapter "<family|career|worldview|romantic|lifestyle|playbook_tactics|reliability_defenses>" \
  --significance "<Significance note>"
```

### Step 4.3: Dynamic Custom Section Proposal & System-1 Corroboration
For high-salience anomalies outside standard chapters (e.g., secret gambling addiction, unmapped crisis, radical break):
1. **Propose Custom Section:**
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --propose-custom-section \
     --section-title "<Title>" \
     --section-filename "03_custom_<slug>.md" \
     --section-rationale "<Rationale>" \
     --section-threads "<initial_threads>" \
     --target-agent "chapter-drafter"
   ```
2. **System-1 Multi-Theme Corroboration Scan** (populates `custom_report_sections.associated_threads`; candidate pointers only — see rule 01 `[SYSTEM-1/SLM]`):
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --scan-custom-sections-system1
   ```
3. **Dispatch Scoped `forensic-thread-investigator` (`Model: "inherit"`)** per custom section:
   - [CUSTOM-SCOPE: REQUIRE restrict to `--section-threads` + immediate boundary seams ($T_{n-1} \leftrightarrow T_n \leftrightarrow T_{n+1}$) !FORBID global `--semantic` or unconstrained `-s`]
   - [CUSTOM-AUDIT: REQUIRE snippet audit (`query_chat.py -C <chat_id> -ts <threads...> --semantic "<theme>" / --anomaly`) -> verify -> persist to `discovered_facts` (`query_chat.py -C <chat_id> --record-fact ...`) before Stage 6]

## 5. Invariants & Prohibitions
- [INVARIANTS: rules 01+02 apply in full — incl. `[SYSTEM-1/SLM]`, `[TOOLCHAIN]` (no `sqlite3 "UPDATE..."`), `[DELTA-TRIAGE]` / `[FRAUD]` (closing redundant without `thread-delta-triage` = fraud; all-redundant finding = valid)]
- [CONTEXT-FLOOD: Main Coordinator delegates entire Step B.4 to `thread-supervisor` !FORBID dumping 50+ raw transcripts into main context]
- [SUMMARIES: Scaledown summaries = routing metadata only !FORBID report claims without verbatim `[#ID | YYYY-MM-DD]` anchors]
