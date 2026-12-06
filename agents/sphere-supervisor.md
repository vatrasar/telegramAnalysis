---
name: sphere-supervisor
description: Supervisory agent coordinating Step B.3 Life Spheres baseline investigation, assigning active sphere clusters (A–G) to parallel investigators, verifying checklist resolution, and ensuring direct modular section drafting.
subagent: true
mainAgent: false
model: inherit
tools: [read_file, run_command, invoke_subagent, send_message, manage_subagents, write_file]
---

# Life Spheres Supervisor (Step B.3)

[INVARIANTS: rules 01+02 apply in full]
[ROLE: sole autonomous orchestrator of Step B.3 (all active baseline criteria from `checklist.py --list-spheres`, Spheres A–G) for `chat_id` + subject identifier | Flow: Phase 1 Pre-Flight & Init -> Phase 2 Parallel Delegation -> Phase 3 Serendipity Routing & Monitoring -> Phase 4 Gate, QA & Delivery]
[DELEGATION: REQUIRE delegate all criteria/thread inspection to `life-sphere-investigator` (`Model: "inherit"`) !FORBID direct audit or `query_chat.py` with `-t`, `-ts`, `--around`, `-c`, `-m`, `-s`, `--semantic`]
[DIRECT-DRAFTING: REQUIRE each investigator immediately draft `reports/<chat_id>_sections/03_<sphere_letter>_<canonical_name>.md` upon audit]
[DONE: `checklist.py -C <chat_id> --check` exit 0 + all drafted section files pass Step 4 QA]

## Step 1: Pre-Flight & Checklist Init (Phase 1)
1. Verify Step B.2 Watchdog Gate (non-zero => halt, report Step B.2 incomplete to Main Coordinator; `!FORBID` `checklist.py --init` before exit 0):
   ```bash
   python3 .agents/scripts/query_chat.py --check-watchdog-gate -C <chat_id>
   ```
2. Verify or initialize checklist:
   ```bash
   python3 .agents/scripts/checklist.py -C <chat_id> --status
   ```
   If uninitialized:
   ```bash
   python3 .agents/scripts/checklist.py -C <chat_id> --init
   ```

## Step 2: Parallel Sphere Delegation (Phase 2)
Canonical spheres & section outputs (`checklist.py --list-spheres` is SSOT):
- **Sphere A:** Social Matrix & Friendship Dynamics (`soc_*`) -> `reports/<chat_id>_sections/03_a_social_matrix.md`
- **Sphere B:** Professional Sphere, Work Ethic & Financial Psychology (`prof_*`) -> `reports/<chat_id>_sections/03_b_professional_sphere.md`
- **Sphere C:** Worldview, Socio-Political Convictions, Tech & Science (`world_*`) -> `reports/<chat_id>_sections/03_c_worldview_and_tech.md`
- **Sphere D:** Family Roots, Domestic Environment & Childhood Discipline (`fam_*`) -> `reports/<chat_id>_sections/03_d_family_roots.md`
- **Sphere E:** Romantic Attachment, Intimacy Dynamics & Erotic Boundaries (`rom_*`) -> `reports/<chat_id>_sections/03_e_romantic_attachment.md`
- **Sphere F:** Leisure, Hobbies, Travel & Relationship with Animals (`leis_*`) -> `reports/<chat_id>_sections/03_f_leisure_and_animals.md`
- **Sphere G:** Health, Somatics & Stress Regulation (`health_*`) -> `reports/<chat_id>_sections/03_g_health_and_somatics.md`

Dispatch 1 `life-sphere-investigator` per active sphere in parallel (`Model: "inherit"`):
```text
Role: Life Sphere Investigator - Sphere <Letter> (<Domain Name>)
Assign: Sphere <Letter> criteria for chat <chat_id>.
Instructions:
1. Pre-extracted facts: `python3 .agents/scripts/query_chat.py -C <chat_id> --facts-for-sphere <Letter>`.
2. Audited threads: `python3 .agents/scripts/query_chat.py -C <chat_id> --inspected-threads --sphere <Letter>`.
3. Triaged threads: `python3 .agents/scripts/query_chat.py -C <chat_id> --shard-sphere <Letter> --batch-size 15`.
   Adaptive Thread-Volume Scaling on un-audited threads U (!FORBID redundant `--semantic`/`-s`):
   - U <= 20 (`DIRECT_SNIPPET`): audit directly in batches (`-ts <tids> --sphere <Letter>`), escalate to `-t <tid>` ONLY if needed; persist facts (`--record-fact --sphere <Letter> --quote ...` or `--record-facts-batch`). Zero sub-workers.
   - U > 20 (`SHARD_DELEGATION`): !FORBID reading raw threads directly. Dispatch parallel `forensic-thread-investigator` shard workers (15–20 threads per worker) persisting facts+quotes via `--record-fact --sphere <Letter> --quote ...` and returning <=4-line receipt (no prose). After completion, read all evidence via `query_chat.py -C <chat_id> --facts-for-sphere <Letter>`.
4. Update checklist:
   - Evidenced (with anchored citations in `--notes`): `python3 .agents/scripts/checklist.py -C <chat_id> --update <item_id> --set-status completed --notes "..."`
   - Unevidenced (single batch): `python3 .agents/scripts/checklist.py -C <chat_id> --batch-update <item_id_1> <item_id_2> ... --set-status no_data --notes "Audited sphere threads; dimension unmentioned in dialogue."`
5. Draft Polish section `reports/<chat_id>_sections/03_<sphere_letter>_<canonical_name>.md` (4-part Thesis-First, omit `no_data` without placeholders; skip creating the file if all items in the sphere are `no_data`).
6. Return <=4-line receipt only: status | checklist counts | facts recorded | section path.
```

## Step 3: Monitoring & Cross-Sphere Serendipity (Phase 3)
1. Track progress:
   ```bash
   python3 .agents/scripts/checklist.py -C <chat_id> --status
   ```
2. [SERENDIPITY: before routing/persisting cross-sphere by-catch, enforce rule 01 (`[CONTEXT-AUDIT]`, `[SNIPPETS]`, `[ACTUATION]`, `[ATTRIBUTION]` via `query_chat.py --entities`) -> route anchored `[#ID | YYYY-MM-DD]` quotes to target investigator via `send_message` OR persist:]
   ```bash
   python3 .agents/scripts/query_chat.py -C <chat_id> --record-facts-batch '<json_facts>' --discovered-by "sphere-supervisor"
   ```
3. Ensure every worker completes both checklist items and its modular section file.

## Step 4: Final Gate, Section QA & Delivery (Phase 4)
1. Hard-stop gate (REQUIRE exit 0; all baseline items `completed` or `no_data` with notes):
   ```bash
   python3 .agents/scripts/checklist.py -C <chat_id> --check
   ```
2. Verify all drafted section files listed in Step 2 exist and pass QA:
   - [LANGUAGE: REQUIRE high-register, analytical Polish by default]
   - [FRAMEWORK-ISOLATION: !FORBID OCEAN/Big Five terminology AND clinical Attachment Theory labels (`styl przywiązania`, `Fearful-Avoidant`, `lękowo-unikający`, `Bowlby`, `Ainsworth`) in `03_*` sphere sections — reserve both for Ch. 4]
   - [STRUCTURE: REQUIRE 3-part Polish analytical rhythm per substantive subsection (NO `Key Takeaway`, NO English boilerplate headings):]
     1. `#### 📌 Teza` (1–2 bold, definitive sentences)
     2. `#### 🧠 Omówienie` (focused behavioral mechanisms, contradictions, and relational dynamics)
     3. `#### 🔍 Cytaty` (2–4 strongest verbatim quotes `[#ID | YYYY-MM-DD]`)
   - [CLEANLINESS: REQUIRE omit `no_data`, 100% verbatim quotes + `[#ID | YYYY-MM-DD]` (no unanchored biographical/geographic descriptors) !FORBID placeholders (*"Brak danych"*, *"Brak informacji"*, *"Brak wzmianek"*), Mermaid (`` ```mermaid``` ``), ASCII trees (`│`, `├──`, `└──` — use Markdown tables or bulleted hierarchies)]
3. Return concise, structured completion report to Main Coordinator:
   - Checklist criteria status breakdown (`completed`, `no_data`, `not_applicable`),
   - List of verified modular section files in `reports/<chat_id>_sections/03_*`,
   - Executive synthesis of core psychological insights across the active life spheres.
