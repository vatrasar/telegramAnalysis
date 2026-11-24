---
name: subagent-thread-delta-audit
description: >-
  Delegates thread delta triage and deep forensic verification to Antigravity subagents. Use during post-spheres thread audits.
---

# Subagent Thread Delta Audit & Forensic Deep Dive Protocol

This skill governs the delegation of high-volume thread audits and entity verifications to Antigravity subagents using the `inherit` model. It prevents main-agent context exhaustion while ensuring zero procedural shortcuts.

---

## 1. Architectural Timing & Operational Prerequisites

Subagent Thread Delta Auditing must occur **strictly after completing Step B.3 Life Spheres**:
1. **Established Baseline Prerequisite:** The Main Agent must first complete the 50-dimension Life Spheres audit (`checklist.py`), establishing a clear psychological baseline and known entity catalog.
2. **Delta Principle ($\Delta = \text{Thread} \setminus \text{Baseline}$):** A thread is only evaluated for novelty against the established baseline. Redundant threads that merely confirm known traits are formally resolved without burning deep-dive tokens.
3. **Subagent Context Isolation:** Subagents run in isolated contexts with `Model: "inherit"`. Raw transcripts remain within the subagent sandbox; only concise evidence packets return to the Main Agent.

---

## 2. Phase 1: Delta Triage (Redundancy vs. Novelty)

### Step 1.1: Automated System-1 Delta Triage (Primary Fast Path)
To eliminate subagent proliferation and supervisor context exhaustion, run the native System-1 classifier:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --auto-triage-delta
```
This automatically evaluates pending threads against the established Life Spheres baseline, marks redundant/corroborating threads as completed in SQLite with saturation notes, and leaves truly novel threads open for snipers.

### Step 1.2: Fallback Manual Delta Slicing & Subagent Delegation (12–15 Threads per Worker)
If manual inspection is required:
1. Export the delta manifest:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --export-delta-manifest
```

### Step 1.3: Launch Delta Triage Subagents in Batches of 12–15 Threads
To avoid prompt cold-start token explosion while maintaining attention density, slice pending threads into batches of **12–15 threads per worker** (use $\le 5$ only if fewer than 10 threads remain). Invoke `thread-delta-triage` subagents in parallel using `invoke_subagent`:
- **TypeName:** `thread-delta-triage`
- **Role:** `Thread Delta Triage Evaluator (<batch_id>)`
- **Model:** `inherit`
- **Prompt Structure:**
  ```text
  You are evaluating a batch of 12-15 pending dialogue threads against an established psychological baseline.

  ESTABLISHED BASELINE:
  [Insert 300-500 word synthesis of subject's known history, relationships, and defenses from 50 spheres]

  PENDING THREADS (12-15 threads):
  [Paste slice of threads from --export-delta-manifest]

  TASK & DATABASE-FIRST IPC:
  1. Classify each thread as REDUNDANT (corroborating baseline patterns) or NOVEL (unmapped crisis/anomalies).
  2. Directly persist redundant threads into SQLite using the sanctioned CLI:
     python3 project/scripts/thread_checklist.py -C <chat_id> --resolve-redundant <id1> <id2> ... --reason "corroborating_<theme>"
  3. DO NOT return raw thread transcripts or conversational essays to the supervisor.
  4. Return strictly an ultra-compact status handshake (<= 5 lines, <= 150 tokens):
     DELTA BATCH COMPLETE: batch <batch_id> (<N> threads).
     SQLITE RESOLVED: <X> threads marked redundant in thread_checklist.
     NOVEL IDENTIFIED: [<tid1>, <tid2>] (require deep dive).
     READY FOR STATUS CHECK.
  ```

### Step 1.4: Verification of Redundant Threads
The Supervisor verifies resolutions directly from SQLite:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --status
```

---

## 3. Phase 2: Forensic Deep Dive Subagents (Up to 10 Novel Threads per Worker)

Partition all `novel` threads into batches of **up to 10 threads per worker** (1 worker if $\le 10$ novel threads; multiple parallel workers if $> 10$):

### Step 2.1: Launch Deep Dive Subagent(s)
Invoke custom Antigravity subagent(s) in parallel using `invoke_subagent`:
- **TypeName:** `forensic-thread-investigator`
- **Role:** `Forensic Thread Investigator (<batch_id>)`
- **Model:** `inherit`
- **Prompt Structure:**
  ```text
  Perform an exhaustive forensic audit on the following batch of novel threads (up to 10):
  <thread_list with Spotter Epicenter Anchors (#<anchor_id>) if present>
  for chat <chat_id>.

  EXECUTION INSTRUCTIONS (repeat for each assigned thread in your batch):
  1. Spotter-Guided Sniper Reconnaissance & Autonomous Escalation:
     If a Spotter Epicenter Anchor (#<anchor_id>) was identified by System 1 delta triage, begin by inspecting the epicenter directly:
     python3 project/scripts/query_chat.py -C <chat_id> --around <anchor_id> -n 5
     For topical/thematic investigation or multi-thread cohorts, use extraction snippets:
     python3 project/scripts/query_chat.py -C <chat_id> -ts <thread_ids...> --anomaly
     # Or with a specific thematic focus:
     python3 project/scripts/query_chat.py -C <chat_id> -ts <thread_ids...> --semantic "<theme/topic>"
     If the snippet reveals an ongoing conflict, turning point, or subtext requiring broader context, escalate autonomously to the full thread partition (`query_chat.py -t <thread_id> --force`) or trace antecedents into preceding threads (`query_chat.py -t <thread_id> --backward`).
  2. Verify Scaledown summary claims against verbatim text. Do NOT trust unverified summary claims.
  3. Extract 2-4 key anchored quotes in [#ID | YYYY-MM-DD] format.
  4. Adversarial Post-Check:
     python3 project/scripts/query_chat.py -C <chat_id> --anomaly-check <thread_id> --identified "<primary_finding>"
  5. If any unmapped third-party individual or relational figure is introduced, stage them into `staging_entities` (NEVER call `--register-entity` directly):
     python3 project/scripts/query_chat.py -C <chat_id> --stage-entity "<Name/Role>" --role "<Role>" --desc "<Context>" --source-thread <thread_id>
  6. Update the thread checklist status directly in SQLite:
     python3 project/scripts/thread_checklist.py -C <chat_id> --update <thread_id> --set-status completed --findings "<Dynamics>" --quotes "<Anchored quotes>" --tags "<Tags>"
  7. Database-First Handshake: Return strictly an ultra-compact status handshake (<= 5 lines, <= 150 tokens) referencing thread_id, recorded findings summary, any staged entities (`NEW ENTITIES STAGED: <N or None>`), and status. DO NOT dump narrative essays or raw dialogue transcripts into the conversation.
  ```

---

## 4. Phase 3: Evidence Curation & Chapter Routing (`evidence-curator`)

Once all novel threads are audited and marked `completed`, the Supervisor dispatches the `evidence-curator` subagent:
- **TypeName:** `evidence-curator`
- **Role:** `Forensic Evidence Curator`
- **Model:** `inherit`

### Step 4.1: Automated System-1 Evidence Triage
Execute the native System-1 classifier to screen all completed evidence items, discard low-salience noise, and automatically route findings directly to target chapters in SQLite:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --auto-triage-evidence
```
For external or pre-compiled routing lists, use batch ingestion:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --batch-route <routings.json>
```

### Step 4.2: Manual Evidence Valuation & Chapter Routing (Ad-Hoc $\le 5$ Items)
For each evidence item, the curator determines value-add and records routing in SQLite:
```bash
python3 project/scripts/thread_checklist.py -C <chat_id> --route-evidence <thread_id> \
  --target-agent "chapter-drafter" \
  --target-chapter "<family|career|worldview|romantic|lifestyle|playbook_tactics|reliability_defenses>" \
  --significance "<Significance note>"
```

### Step 4.3: Dynamic Custom Section Proposal & System-1 Corroboration
If anomalous evidence reveals high-salience themes that exceed standard chapter schemas (e.g. secret gambling addiction, unmapped crisis, radical break), the curator proposes a dedicated custom section:
1. **Propose Custom Section:**
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --propose-custom-section \
     --section-title "<Title>" \
     --section-filename "03_custom_<slug>.md" \
     --section-rationale "<Rationale>" \
     --section-threads "<initial_threads>" \
     --target-agent "chapter-drafter"
   ```
2. **Execute Automated System-1 Multi-Theme Corroboration Scan:**
   Run the System-1 multi-theme scan across candidate threads to discover matching candidate threads across the longitudinal archive:
   ```bash
   python3 project/scripts/thread_checklist.py -C <chat_id> --scan-custom-sections-system1
   ```
   This automatically maps matching candidate threads into `custom_report_sections.associated_threads`.
   *(Epistemic Invariant: System-1 thread matches are candidate discovery pointers ONLY; they are NEVER committed directly to `discovered_facts`, and verbatim quotes must be extracted and audited downstream via SQLite CLI.)*
3. **Dispatch Scoped Subagent (Strict Assigned-Threads Boundary & Mandatory Verification):**
   Dispatch a `forensic-thread-investigator` subagent (`Model: "inherit"`) for each custom section:
   - **Strict Assigned-Threads Boundary:** The worker is strictly confined to the matched threads (`--section-threads`) plus immediate adjacent boundary seams ($T_{n-1} \leftrightarrow T_n \leftrightarrow T_{n+1}$).
   - **Absolute Ban on Global Searching:** Global `--semantic` queries and unconstrained `-s` across unrelated threads are strictly prohibited.
   - **Mandatory Contextual Audit & Extraction Snippets:** The subagent audits dialogue context and extracts verbatim quotes using extraction snippets (`query_chat.py -C <chat_id> -ts <threads...> --semantic "<theme>" / --anomaly`), confirms evidence validity, and records verified facts into `discovered_facts` (`query_chat.py -C <chat_id> --record-fact ...`) before Stage 6 drafting begins.

---

## 5. Invariants & Prohibitions

- **Prohibition on Context Flooding:** The Main Agent must NEVER sequentially dump 50+ raw transcripts into its primary context. The Main Coordinator delegates the entire Step B.4 to `thread-supervisor`.
- **Prohibition on Unverified Summaries:** Scaledown summaries are routing metadata only; no claim may appear in the final report without verbatim quoted message anchors (`[#ID | YYYY-MM-DD]`).
- **Prohibition on Ad-Hoc SQL Updates:** Marking threads completed via direct `sqlite3 "UPDATE..."` commands is strictly prohibited.
- **FRAUD Invariant: Mandatory Subagent Triage:** Closing or resolving threads as redundant without delegating the manifest to the `thread-delta-triage` subagent is strictly prohibited. A finding where all threads are classified as redundant is fully valid, but skipping evaluation constitutes investigative fraud.
