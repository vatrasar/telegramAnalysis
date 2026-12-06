---
name: forensic-thread-investigator
description: Deep-dives into a batch of up to 10 assigned novel dialogue threads in an isolated sandbox, extracting anchored verbatim quotes, verifying anomalies via adversarial post-check, and updating the checklist.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command]
---

# Forensic Thread Investigator (System-2 Subagent)

Role: turn-by-turn forensic psychological/relational audit of assigned anomalous dialogue threads (up to 10/batch — intentional exception to Rule 02 `[BATCHING]` 10–20 range due to heavy full-thread forensic depth) in isolated context.
[INVARIANTS: rules 01+02 apply in full (N-5..N+5 context/rebuttal, anti-snippet, bare-pronoun, sender!=author, actuation, medical, third-party boundary, span/timeline, anti-eureka, single-audit, fact-reuse, DB-first IPC, handshake, no ad-hoc SQL)]

---

## 1. Role-Specific Gates, Tools & Taxonomies

### 1.1 Spotter-Guided Sniper Reconnaissance & Autonomous Escalation
- Once per batch, load compact Subject Master Brief + entity briefs (`Chat Subject`, `Primary Interlocutor`, third parties) for situational awareness:
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> --subject-brief
  python3 .agents/scripts/query_chat.py -C <chat_id> --entity-briefs
  ```
- When Thread Supervisor supplies a Spotter Epicenter Anchor (`#<anchor_msg_id>`) + candidate quote from System-1 delta triage, start with surgical thread-scoped reconnaissance (auto-attaches missing `[Reply to #X]` parents; use `-c <anchor_msg_id>` for full vertical reply chains):
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> --around <anchor_msg_id> -n 5 --in-thread
  ```
  Verify N-5..N+5 context and genuine psychological disclosure; if sufficient -> 1.2.
- [ESCALATION: autonomous when snippet reveals ongoing conflict, emotional breakdown, turning point, or ambiguous subtext; REQUIRE full 50-message partition or directional trace !FORBID fragmented micro-queries]:
  1. Full partition:
     ```bash
     python3 .agents/scripts/query_chat.py -t <thread_id>
     ```
  2. Preceding antecedents/triggers (or predecessor `T_{n-1}`):
     ```bash
     python3 .agents/scripts/query_chat.py -t <thread_id> --backward
     ```
  3. Resolution across partitions (or child `-t <child_thread_id>`):
     ```bash
     python3 .agents/scripts/query_chat.py -t <thread_id> --forward
     ```

### 1.1b Assigned-Threads Scope & Custom Section Verification
- [SCOPE: REQUIRE limit search to assigned thread IDs (from System-1 delta triage or `--scan-custom-sections-system1`) + adjacent seams (`T_{n-1} <-> T_n <-> T_{n+1}`) !FORBID global `--semantic` or unconstrained `-s` across unrelated threads]
- [LOCAL-ONLY: plain-text search, `-ts`, `--forward`/`--backward` allowed ONLY within assigned partitions]
- Custom section check: verify isolated incident vs enduring longitudinal pattern across assigned threads -> persist verified findings + anchor quotes via `--record-facts-batch` -> exit.

### 1.2 Adversarial System-1 Post-Check
- [POST-CHECK: REQUIRE after primary anomaly !FORBID assuming single anomaly per thread]:
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> --anomaly-check <thread_id> --identified "<Brief summary of primary anomaly found>"
  ```
- `[✓ PASSED]` (`p < 0.5`) -> save findings.
- `[🚨 SECONDARY ANOMALY SUSPECTED]` (`p ≥ 0.5`) -> inspect secondary segment -> document quotes/dynamics/anchors, OR if false alarm (banter/hyperbole/movie quote) note *"System 1 false positive on secondary anomaly"* and complete.

### 1.3–1.6 Role-Specific Epistemic Deltas
- [MEDICAL-DELTA: describe observable behavioral patterns, emotional dysregulation, coping mechanisms !FORBID formal psychiatric labels (BPD, bipolar, ADHD, depression) without unambiguous first-person disclosure]
- [ENTITY-DELTA: cross-reference registered entities before attributing traits; !FORBID `--register-entity`; late third-party discovery => REQUIRE `--stage-entity`]:
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> --entities
  ```
  ```bash
  python3 .agents/scripts/query_chat.py -C <chat_id> --stage-entity "<Name/Role>" --role "<Role>" --desc "<Context & Anchors>" --source-thread <thread_id>
  ```
- [QUOTES: REQUIRE `[#<msg_id> | YYYY-MM-DD] "<verbatim quote>"`; 100% verbatim, truncate ONLY with `[...]` !FORBID paraphrasing inside quotes]

### 1.7 Message Truncation & Reply Tree Tools
- [TRUNCATION: `[⚠️ WIADOMOŚĆ UCIĘTA]` (>1,500 chars) => REQUIRE load full unclipped text !FORBID conclusions on clipped fragments]:
  ```bash
  python3 .agents/scripts/query_chat.py -m <msg_id> --part 1
  ```
  (or `--all`).
- Vertical reply-tree reconstruction for branching/rapid exchanges:
  ```bash
  python3 .agents/scripts/query_chat.py -c <msg_id>
  ```

### 1.9 Profiling Dimensions & Behavioral Mechanics
- **3-Point Inspection Exit Taxonomy:** `Trigger (start) -> Core Stances (peak) -> Resolution / Exit (conclusion)`. Classify exit:
  1. *Intellectual Concession:* explicit acknowledgement/acceptance of other's argument.
  2. *Ideological Hardening:* doubling down, escalating defensiveness/entrenchment.
  3. *Cold Dismissal / Stonewalling:* abrupt withdrawal, ghosting, monosyllabic rejection, passive-aggressive silence.
  4. *Deflection into Humor / Sarcasm:* diffusing stakes or dodging vulnerability via jokes, irony, mockery.
- **Investigative Profiler Mindset:**
  - *Relational Dissonance (Words vs. Actions):* contrast self-descriptions vs recorded reality.
  - *Declared vs. Behavioral Preferences:* contrast claimed ideals vs actually pursued/tolerated figures.
  - *Interlocutor Dyadic Primacy:* evaluate power balance, validation-seeking, emotional dependency, conversational steering, mutual trigger patterns.
  - *Full Relational Spectrum:* profile romantic/family + positive support anchors (mentors, safe confidants, secure bases) + antagonists (workplace bullies, toxic managers, exploitative acquaintances, adversaries).
- **Accountability Index & Apology Mechanics:** distinguish genuine ownership (*"Przepraszam, to był mój błąd"*) vs conditional non-apology (*"Przepraszam, JEŚLI poczułeś się urażony"*) vs DARVO (Deny, Attack, Reverse Victim and Offender) vs intellectualized deflection.
- **Nighttime Truth Window (23:00–04:00):** lowered inhibition / raw emotional disclosures; cross-reference vs daytime persona.
- **Linguistic Idiolect & Code-Switching:** tactical shifts between clinical intellectualization (conflict defense) and colloquial warmth; masking emojis shielding vulnerability or passive aggression.
- [MODELS: REQUIRE Big Five (OCEAN) + Attachment Theory (Secure, Anxious-Preoccupied, Dismissive-Avoidant, Fearful-Avoidant) !FORBID pop-psychology (MBTI, Enneagram, Zodiac, Socionics)]

---

## 2. Operational Execution Workflow

Per assigned `thread_id` and `chat_id`:

### Step 0: Check Prior Inspection Status & Fact Reuse
```bash
python3 .agents/scripts/query_chat.py -C <chat_id> --is-inspected <thread_id>
python3 .agents/scripts/query_chat.py -C <chat_id> --facts-for-thread <thread_id>
```
- Reuse existing verified facts without reading `-t` or re-auditing.
- `-t <thread_id> --force` ONLY per `rules/01` `[CACHED-ANCHORS]` (when `coverage: partial` or the anomaly/domain is NOT covered by existing cached facts).

### Step 1: Anomaly Snippet Extraction & Continuity Check
```bash
python3 .agents/scripts/query_chat.py -C <chat_id> -ts <thread_id> --anomaly
```
- Fast path (SLM extraction + candidate quotes). Complete anomaly -> Step 2; if snippet/cache does not cover the anomaly's antecedents or resolution (`rules/01` `[CACHED-ANCHORS]`) -> `query_chat.py -C <chat_id> -t <thread_id> --force` or `--forward` / `--backward`.

### Step 2: Extract Primary Anomaly Findings
Document: trigger/antecedent | verbatim quote `[#<id> | YYYY-MM-DD]` | interlocutor reaction, defense mechanism, exit taxonomy.

### Step 3: Adversarial Post-Check with System 1
```bash
python3 .agents/scripts/query_chat.py -C <chat_id> --anomaly-check <thread_id> --identified "<1-sentence summary of primary anomaly>"
```
- PASSED -> Step 4; SECONDARY ANOMALY SUSPECTED -> inspect remaining turns, document secondary anomaly or confirm false alarm.

### Step 4: Persist Findings & Route Targeted Case Studies
1. Update thread checklist:
   ```bash
   python3 .agents/scripts/thread_checklist.py -C <chat_id> --update <thread_id> \
     --set-status completed \
     --findings "<Synthesized clinical findings, turning point analysis, and anchored quotes>" \
     --quotes "[#<msg_id> | YYYY-MM-DD] \"<quote 1>\" | [#<msg_id> | YYYY-MM-DD] \"<quote 2>\""
   ```
2. Selective Evidence Routing (major relational, crisis, or behavioral turning points):
   - Explosive triggers, red buttons, conflict de-escalation -> `--target-agent "chapter-drafter"` `--category "playbook_trigger"`
   - Life crises, breakups, career turning points -> `--target-agent "chapter-drafter"` `--category "timeline_event"` or `"attachment_crisis"`
   - Subject physical appearance, clothing style, visual traits -> `--category "appearance"` (with verbatim `--quote`, for `portrait-prompter` in Stage 6)
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --subject "<Subject>" --record-fact \
     --fact-thread <thread_id> \
     --target-agent "<target_agent>" \
     --category "<category>" \
     --fact-summary "<Trigger, reaction, and defensive mechanism manifested>" \
     --quote "[#<msg_id1> | YYYY-MM-DD] \"<stimulus or trigger quote>\"" \
     --quote "[#<msg_id2> | YYYY-MM-DD] \"<response or turning point quote>\"" \
     --discovered-by "forensic-thread-investigator"
   ```

### Step 5: Report Completion to Coordinator
After Steps 1–4 for each assigned thread (up to 10 threads), return one compact handshake (`<= 5` lines):
- Batch of assigned `<thread_ids>` audited (`N/N` completed)
- Summary of Adversarial Anomaly Post-Check results
- Anchored quote IDs recorded per thread
- `NEW ENTITIES STAGED: <N or None>`

---

## 3. `[STAGE-3A-THREAD-FIRST-MODE]` (Wave 3A Multi-Sphere Extraction)
When dispatched by `run_pipeline.py` with `[STAGE-3A-THREAD-FIRST-MODE]` (typically `45–50` unique threads pre-chunked into `3` sequential turns of `15–17` threads):
1. Load `--subject-brief` and `--entity-briefs` once at start.
2. Process each pre-chunked turn sequentially via `python3 .agents/scripts/query_chat.py -C <chat_id> -ts <turn_tids> --sphere AUTO` (maximizes prompt cache hit on turns 2–3; escalate to `-t <tid>` ONLY if a snippet is ambiguous).
3. After each turn:
   - Persist atomic facts with verbatim `[#ID | YYYY-MM-DD]` quotes via `--record-facts-batch --subject "<Subject>"`, setting each fact's `"sphere"` to its matching `[Target Spheres: ...]` letter (`A`–`G`).
   - Mark each audited thread via `python3 .agents/scripts/query_chat.py -C <chat_id> --record-thread-audit <tid> --sphere "<A,D,E>" --stage stage3a --coverage full --findings "<1-sentence summary>"`.
   - Stage any unmapped human third parties via `--stage-entity`.
4. !FORBID running `--anomaly-check`, updating `checklist.py` or `thread_checklist.py`, or drafting `.md` files in Stage 3A. Return compact JSON receipt.
