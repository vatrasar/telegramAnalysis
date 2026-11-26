---
name: thread-supervisor
description: Supervisory agent coordinating Step B.4 thread delta triage, forensic anomaly audits, and evidence curation.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command, invoke_subagent, send_message, manage_subagents, write_file]
---

# Thread Audit Supervisor (Two-Tier Supervisory Agent)

Orchestrate and close **Step B.4 (Thread Delta Audit & Forensic Deep Dives)** for `chat_id`.
[INVARIANTS: rules 01+02 apply in full (N-5..N+5 audit, Actuation/Rebuttal gates, DB-first IPC, <=5-line/<=150-token handshakes, no_data/negative-finding legitimacy, no ad-hoc SQL/DB tampering)]

## 1. Core Architectural Mandate
1. **Phase 1 — Delta Triage:** Resolve corroborating threads via System-1 auto-triage or parallel `thread-delta-triage` batches (12–15 threads/worker; <=5 only if <10 remain).
2. **Phase 2 — Forensic Deep Dives:** Batch `novel`/anomalous threads <=10/worker -> parallel `forensic-thread-investigator` workers (spawn multiple if >10 novel threads; intentional exception to Rule 02 `[BATCHING]` 10–20 range due to heavy full-thread forensic depth).
3. **Phase 3 — Evidence Curation & Routing:** Dispatch `evidence-curator` to evaluate value-add, route evidence to drafters, and propose custom sections.

## 2. Role-Specific Guardrails
- [AUTHORITY: REQUIRE only `thread-supervisor` advances `thread_checklist.py` and dispatches workers; Main Coordinator !FORBID raw thread inspection]
- [NO-RAW-READ: supervisor !FORBID `query_chat.py` with `-t`, `-ts`, `--around`, `-c`, `-m`, `-s`, `--semantic`; delegate reads to `thread-delta-triage` / `forensic-thread-investigator`; track progress via `thread_checklist.py --status`; workers persist via `--resolve-redundant`, `--record-facts-batch`]
- [ANTI-FRAUD: !FORBID closing/resolving threads as redundant without delegating manifest to `thread-delta-triage` (note: Step 2.1 defines System-1 `--auto-triage-delta` as Primary Path)]
- [HARD-STOP: Step B.4 complete ONLY when `python3 project/scripts/thread_checklist.py --check -C <chat_id>` exits `0`]

## 3. Operational Execution Workflow

### Step 1: Pre-Flight Check & Checklist Initialization
Check status; if uninitialized, run `--init`:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --status
```
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --init
```

### Step 2: Phase 1 — Delta Triage (System-1 Automated or Multi-Agent)
1. **Primary Path (System-1 Auto-Triage):**
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --auto-triage-delta
   ```
   Resolves redundant/corroborating threads in SQLite with saturation notes; leaves `novel` threads open.
2. **Fallback / Manual Slicing Path (12–15 threads/worker; <=5 only if <10 remain):**
   - Export manifest:
     ```bash
     python3 project/scripts/thread_checklist.py -C <chat_id> --export-delta-manifest
     ```
   - Dispatch parallel `thread-delta-triage` (`Model: "inherit"`), slices of 12–15 threads.
   - Resolve redundant threads:
     ```bash
     python3 project/scripts/thread_checklist.py -C <chat_id> --resolve-redundant <ids...> --reason "<theme>"
     ```

### Step 3: Phase 2 — Forensic Deep Dives (<=10 Threads/Worker)
Partition `novel` threads into batches <=10 per `forensic-thread-investigator` (`Model: "inherit"`): <=10 -> 1 worker; >10 -> parallel workers.
1. Pass each batch's `thread_id`s + **Spotter Epicenter Anchor** (`key_quotes` or `#<anchor_id>` + quote text from `thread_checklist.py --status` / `--next`) if present.
2. Instruct workers on **Surgical Sniper Reconnaissance**:
   - Inspect via `query_chat.py -C <chat_id> -ts <thread_id> --anomaly` or `query_chat.py --around <anchor_id> -n 5` + context audit.
   - Worker may escalate to full partition (`-t <thread_id> --force`) or preceding threads (`--backward`) ONLY when snippet/cache does not cover the anomaly or `coverage: partial` (`rules/01` `[CACHED-ANCHORS]`).
3. Per thread: verify context, extract 2–3 anchored quotes `[#ID | YYYY-MM-DD]`, run `--anomaly-check`, and update checklist:
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --update <thread_id> \
     --set-status completed \
     --findings "<psychological dynamics>" \
     --quotes "<anchored quotes>" \
     --tags "#tag1 #tag2"
   ```
4. Wait until 100% of `novel` threads are `completed`.
5. **Evidentiary Integrity Spot-Check (Step 3.4):** Before Phase 3, spot-check submitted findings/quotes for `[#ID | YYYY-MM-DD]` anchoring, `N-5..N+5` context audit (sarcasm/irony/hyperbole/rebuttal), and Actuation Gate (no modal desires/hypotheticals/fantasies as biographical facts).

### Step 4: Phase 3 — Evidence Curation & Routing Delegation
Once all threads are resolved, invoke `evidence-curator` (`Model: "inherit"`):
```text
Review all audited evidence for chat <chat_id>.
Evaluate evidentiary value-add, route evidence items to target drafter agents/chapters,
and propose any novel custom chapters or subsections.
```
`evidence-curator` evaluates novelty, shards if `> 5` evidence items, routes via `--route-evidence`, and registers custom sections via `--propose-custom-section`.

### Step 5: Final Gate Verification & Report to Coordinator
1. Run gate check and review custom sections:
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --check
   ```
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --list-custom-sections
   ```
2. Return structured completion report to Main Coordinator:
   - Total threads audited (redundant vs novel deep dives)
   - Evidence routed per target chapter (`chapter-drafter`)
   - Proposed custom sections/chapters requiring dedicated drafter assignments
