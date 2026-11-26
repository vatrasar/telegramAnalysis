"""Deterministic Multi-Stage Analysis Pipeline Workflow (Stages 0-6).

Executed via Antigravity `run_workflow(ScriptPath=..., Args={...})`.
Replaces mechanical LLM supervisor loops with deterministic Python control flow,
calling narrow LLM decision agents (`entity-reconciler`, `dossier-editor`) and
specialized workers (`entity-investigator`, `interlocutor-dyad-profiler`,
`entity-deep-profiler`, `life-sphere-investigator`, `forensic-thread-investigator`,
`evidence-curator`, `chapter-drafter`, `portrait-prompter`) with strict JSON schemas.
"""

import json
import os
import sqlite3
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MAX_CONCURRENCY = 6
DB_PATH = Path(args.get("db_path", "chat.db"))
CHAT_ID: str = args.get("chat_id", "")
SUBJECT: str = args.get("subject", "")

RECEIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string"},
        "items_persisted": {"type": "integer"},
        "files_written": {"type": "array", "items": {"type": "string"}},
        "blockers": {"type": "string"},
    },
    "required": ["status", "blockers"],
}

RECONCILER_SCHEMA = {
    "type": "object",
    "properties": {
        "approved": {"type": "integer"},
        "merged": {"type": "integer"},
        "rejected": {"type": "integer"},
        "disambiguation_needed": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "entity_a": {"type": "string"},
                    "entity_b": {"type": "string"},
                    "thread_ids": {"type": "array", "items": {"type": "string"}},
                    "reason": {"type": "string"},
                },
                "required": ["entity_a", "entity_b", "thread_ids"],
            },
        },
        "batches": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "batch_name": {"type": "string"},
                    "entities": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "canonical_name": {"type": "string"},
                                "role": {"type": "string"},
                                "not_other": {"type": "string"},
                                "aliases": {"type": "array", "items": {"type": "string"}},
                                "thread_ids": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["canonical_name", "role", "thread_ids"],
                        },
                    },
                },
                "required": ["batch_name", "entities"],
            },
        },
    },
    "required": ["approved", "merged", "rejected", "disambiguation_needed", "batches"],
}

EDITOR_SCHEMA = {
    "type": "object",
    "properties": {
        "matrix_file": {"type": "string"},
        "qa_passed": {"type": "boolean"},
        "fixes_made": {"type": "array", "items": {"type": "string"}},
        "attachment_style": {"type": "string"},
        "ocean_summary": {"type": "string"},
        "core_thesis": {"type": "string"},
    },
    "required": ["matrix_file", "qa_passed", "attachment_style", "ocean_summary", "core_thesis"],
}


def run_cli(cmd: List[str], check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(
            f"CLI failed (rc={res.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{res.stdout[-1500:]}\nSTDERR:\n{res.stderr[-1500:]}"
        )
    return res


def db_query(sql: str, params: Tuple[Any, ...] = ()) -> List[Tuple[Any, ...]]:
    conn = sqlite3.connect(str(DB_PATH))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def chunked(items: List[Any], size: int) -> List[List[Any]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


async def run_batched(items: List[Any], fn, batch_size: int = MAX_CONCURRENCY) -> List[Any]:
    if not items:
        return []
    nested = await pipeline(chunked(items, batch_size), lambda c: parallel(c, fn))
    return [r for sub in nested for r in sub]


# =============================================================================
# STAGE 0: PRE-FLIGHT & CHAT DISCOVERY
# =============================================================================
phase("Stage 0: Pre-Flight & Database Discovery")
pf = run_cli(["python3", "project/scripts/setup_config.py"], check=False)
if pf.returncode != 0:
    raise RuntimeError(f"Pre-flight failed (rc={pf.returncode}):\n{pf.stdout}\n{pf.stderr}")
log("Pre-flight config verified (rc=0).")

if not DB_PATH.exists():
    raise RuntimeError(f"Database not found at {DB_PATH}. Run db_builder.py + vector_indexer.py first.")

rows = db_query("SELECT chat_id, chat_name, total_threads FROM chats ORDER BY total_messages DESC")
if not rows:
    raise RuntimeError("No chats found in chat.db.")
if not CHAT_ID:
    CHAT_ID = rows[0][0]
if not SUBJECT:
    SUBJECT = next((r[1] for r in rows if r[0] == CHAT_ID), rows[0][1])

thread_cnt = db_query("SELECT COUNT(*) FROM threads WHERE chat_id = ?", (CHAT_ID,))[0][0]
if thread_cnt == 0:
    raise RuntimeError(f"Chat {CHAT_ID} has 0 segmented threads. Run db_builder.py first.")
log(f"Target chat: {CHAT_ID} | Subject: {SUBJECT} | Threads: {thread_cnt}")

SECTIONS_DIR = Path(f"reports/{CHAT_ID}_sections")
ENTITIES_DIR = Path(f"reports/{CHAT_ID}_entities")
SECTIONS_DIR.mkdir(parents=True, exist_ok=True)
ENTITIES_DIR.mkdir(parents=True, exist_ok=True)

# =============================================================================
# STAGE 1: MACRO-RECONNAISSANCE, SYSTEM-1 TRIAGE & ENRICHMENT
# =============================================================================
phase("Stage 1: System-1 Triage & Scaledown Enrichment")
triaged_cnt = 0
try:
    triaged_cnt = db_query("SELECT COUNT(*) FROM thread_triage WHERE chat_id = ?", (CHAT_ID,))[0][0]
except sqlite3.OperationalError:
    triaged_cnt = 0

if triaged_cnt < thread_cnt:
    log(f"Running System-1 triage ({triaged_cnt}/{thread_cnt} triaged)...")
    run_cli(["python3", "project/scripts/triage_threads.py", "-C", CHAT_ID])
run_cli(["python3", "project/scripts/triage_threads.py", "-C", CHAT_ID, "--enrich"])
log("Stage 1 triage & enrichment complete.")

# =============================================================================
# STAGE 2: ENTITY WATCHDOG & DEEP RELATIONAL PROFILING
# =============================================================================
phase("Stage 2: Entity Discovery, Reconciliation & Relational Profiling")
run_cli(["python3", "project/scripts/query_chat.py", "-C", CHAT_ID, "--triage-candidates-system1"])
cl_res = run_cli(["python3", "project/scripts/query_chat.py", "-C", CHAT_ID, "--suggest-clusters", "--json"], check=False)
clusters: List[Dict[str, Any]] = []
high_risks: List[Any] = []
if cl_res.returncode == 0 and cl_res.stdout.strip():
    try:
        parsed = json.loads(cl_res.stdout[cl_res.stdout.index("{"):])
        clusters = parsed.get("clusters", [])
        high_risks = parsed.get("high_conflation_risks", [])
    except (ValueError, KeyError):
        log("Warning: could not parse --suggest-clusters JSON; proceeding with empty cluster list.")

log(f"Candidate clusters to investigate: {len(clusters)}")
if clusters:
    def make_inv_agent(cl: Dict[str, Any]):
        cname = cl.get("cluster_name") or cl.get("name") or str(cl.get("cluster_id", "cluster"))
        prompt = (
            f"Investigate entity cluster `{cname}` for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
            f"CLUSTER DATA:\n{json.dumps(cl, ensure_ascii=False, indent=1)}\n"
            f"HIGH CONFLATION RISKS:\n{json.dumps(high_risks, ensure_ascii=False)}\n"
            "Use ONLY assigned canonical thread IDs (`-ts <tids> --mentions ...`). "
            "Stage verified entities immediately via `--stage-entity` / `--stage-entities-batch`, "
            "record thread audits (`--record-thread-audit`) and incidental Subject facts (`--record-facts-batch`). "
            "Return compact JSON receipt."
        )
        return agent(prompt, RECEIPT_SCHEMA, role=f"Entity Investigator - {cname}", type_name="entity-investigator")

    await run_batched(clusters, make_inv_agent)


async def run_entity_reconciliation(mode: str = "stage2") -> Dict[str, Any]:
    prompt = (
        f"Execute Entity Reconciliation in `{mode}` mode for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
        "1. Inspect `--pending-entities` and `--entities`, resolve all pending staging items via `--resolve-entities-batch`.\n"
        "2. Run `--conflation-audit` and clear HIGH_RISK collisions (`--auto-triage-conflation` or `--record-distinct-pair`).\n"
        "3. Run `--entity-profile-queue` (stage2) or `--entity-profile-map` for newly approved entities only (late_discovery).\n"
        "4. Apply PHASE-B-SALIENCE-GATE & PHASE-B-BATCHING and return structured JSON."
    )
    rec = await agent(prompt, RECONCILER_SCHEMA, role=f"Entity Reconciler ({mode})", type_name="entity-reconciler")
    if rec.get("disambiguation_needed"):
        def make_disambig(pair: Dict[str, Any]):
            p = (
                f"Disambiguation Scan for chat `{CHAT_ID}`: determine whether `{pair['entity_a']}` and `{pair['entity_b']}` "
                f"are the SAME person or DISTINCT.\nAssigned threads: {pair['thread_ids']}\nReason: {pair.get('reason', '')}\n"
                "Record findings in SQLite and return verdict in compact JSON receipt."
            )
            return agent(p, RECEIPT_SCHEMA, role=f"Disambiguate {pair['entity_a']} vs {pair['entity_b']}", type_name="entity-investigator")
        await run_batched(rec["disambiguation_needed"], make_disambig)
        rec = await agent(
            f"Finalize conflation audit & Phase B queue for chat `{CHAT_ID}` after disambiguation scans.",
            RECONCILER_SCHEMA,
            role=f"Entity Reconciler Finalize ({mode})",
            type_name="entity-reconciler",
        )
    return rec


rec_stage2 = await run_entity_reconciliation("stage2")
log(f"Stage 2 reconciliation: approved={rec_stage2['approved']} merged={rec_stage2['merged']} rejected={rec_stage2['rejected']} batches={len(rec_stage2['batches'])}")

dyad_task = agent(
    f"Profile the central Interlocutor Dyad for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
    f"Run `--stats --gaps --timeline --burning-days --interlocutor-grounding --dyad-episodes`, "
    f"write `reports/{CHAT_ID}_entities/Interlocutor_Dyad.md`, persist macro-behavioral facts to SQLite, and return JSON receipt.",
    RECEIPT_SCHEMA,
    role=f"Interlocutor Dyad Profiler - {CHAT_ID}",
    type_name="interlocutor-dyad-profiler",
)


def make_profiler_agent(batch: Dict[str, Any]):
    bname = batch["batch_name"]
    prompt = (
        f"Deep-profile assigned entity batch `{bname}` for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
        f"ENTITIES & PRE-MAPPED THREADS:\n{json.dumps(batch['entities'], ensure_ascii=False, indent=1)}\n"
        f"Write 1 separate dossier per entity at `reports/{CHAT_ID}_entities/<Entity_Name>.md`, "
        "update `--update-entity-notes`, persist atomic facts to `discovered_facts`, and return JSON receipt."
    )
    return agent(prompt, RECEIPT_SCHEMA, role=f"Entity Deep Profiler - {bname}", type_name="entity-deep-profiler")


wave2_tasks = [dyad_task] + [make_profiler_agent(b) for b in rec_stage2.get("batches", [])]
await run_batched(wave2_tasks, lambda t: t)

gate1 = run_cli(["python3", "project/scripts/query_chat.py", "-C", CHAT_ID, "--check-watchdog-gate"], check=False)
if gate1.returncode != 0:
    log("Gate #1 did not pass on first check; invoking reconciler retry...")
    await run_entity_reconciliation("stage2_retry")
    run_cli(["python3", "project/scripts/query_chat.py", "-C", CHAT_ID, "--check-watchdog-gate"], check=True)
log("Gate #1 PASSED.")

# =============================================================================
# STAGE 3: 50 LIFE SPHERES (A-F PARALLEL)
# =============================================================================
phase("Stage 3: 50 Life Spheres Investigation (A-F)")
run_cli(["python3", "project/scripts/checklist.py", "-C", CHAT_ID, "--init"])

SPHERES = [
    ("A", "social_matrix", "Social Matrix & Friendship Dynamics"),
    ("B", "professional_sphere", "Professional Sphere, Ambitions & Financial Psychology"),
    ("C", "worldview_and_tech", "Worldview, Politics, Technology & Socio-Economic Philosophy"),
    ("D", "family_roots", "Family Roots, Parental Imprints & Domestic Environment"),
    ("E", "romantic_attachment", "Romantic Attachment, Courtship & Relational Patterns"),
    ("F", "leisure_and_animals", "Health, Somatics, Traumatic Stress, Leisure & Animals"),
]


def make_sphere_agent(sp: Tuple[str, str, str]):
    letter, slug, title = sp
    prompt = (
        f"Investigate Life Sphere `{letter}` ({title}) for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
        f"1. Pull `--facts-for-sphere {letter}`, `--inspected-threads --sphere {letter}`, and `--shard-sphere {letter} --batch-size 15`.\n"
        f"2. Audit assigned threads via `-ts <tids> --sphere {letter}` (adaptive scaling U<=20 vs U>20).\n"
        f"3. Stage any unmapped third parties via `--stage-entity`; persist atomic facts via `--record-facts-batch`; update `checklist.py` (`completed` or `--batch-update ... --set-status no_data`).\n"
        f"4. If any criteria are `completed`, draft `reports/{CHAT_ID}_sections/03_{letter.lower()}_{slug}.md` in Polish (omit `no_data` items; skip file only if 100% `no_data`).\n"
        "Return compact JSON receipt."
    )
    return agent(prompt, RECEIPT_SCHEMA, role=f"Life Sphere {letter} ({slug})", type_name="life-sphere-investigator")


await parallel(SPHERES, make_sphere_agent)

gate2 = run_cli(["python3", "project/scripts/checklist.py", "-C", CHAT_ID, "--check"], check=False)
if gate2.returncode != 0:
    pending_spheres = {
        r[0] for r in db_query(
            "SELECT DISTINCT sphere_id FROM life_spheres_checklist WHERE chat_id = ? AND status = 'pending'",
            (CHAT_ID,),
        )
    }
    log(f"Gate #2 retry for incomplete spheres: {sorted(pending_spheres)}")
    retry_list = [sp for sp in SPHERES if sp[0] in pending_spheres]
    await parallel(retry_list, make_sphere_agent)
    run_cli(["python3", "project/scripts/checklist.py", "-C", CHAT_ID, "--check"], check=True)
log("Gate #2 PASSED (50/50 life spheres verified).")

# =============================================================================
# STAGE 4: THREAD DELTA AUDIT & EVIDENCE CURATION
# =============================================================================
phase("Stage 4: Thread Delta Audit & Evidence Curation")
run_cli(["python3", "project/scripts/thread_checklist.py", "-C", CHAT_ID, "--init"])
run_cli(["python3", "project/scripts/thread_checklist.py", "-C", CHAT_ID, "--auto-triage-delta"])

novel_threads = [
    r[0] for r in db_query(
        "SELECT thread_id FROM thread_audit_checklist WHERE chat_id = ? "
        "AND status NOT IN ('completed', 'redundant', 'resolved', 'skipped') ORDER BY salience_score DESC",
        (CHAT_ID,),
    )
]
log(f"Residual novel threads for forensic deep dive: {len(novel_threads)}")

if novel_threads:
    # Intentional exception to 10-20 batching: <=10 threads per forensic-thread-investigator
    novel_batches = chunked(novel_threads, 10)

    def make_forensic_agent(batch_tids: List[str]):
        prompt = (
            f"Audit assigned novel threads for chat `{CHAT_ID}` (Subject: `{SUBJECT}`): {batch_tids}\n"
            "Use `-ts <tid> --anomaly` / `--around <id> -n 5` (escalate to `-t` only if needed), "
            "run adversarial anomaly post-check, persist atomic facts (`--record-facts-batch`), "
            "stage any unmapped third parties (`--stage-entity`), and update `thread_checklist.py`.\n"
            "Return compact JSON receipt."
        )
        return agent(prompt, RECEIPT_SCHEMA, role=f"Forensic Thread Audit ({len(batch_tids)} threads)", type_name="forensic-thread-investigator")

    await run_batched(novel_batches, make_forensic_agent)

    await agent(
        f"Curate and route Stage 4 evidence for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
        "Run `--auto-triage-evidence` / `--route-evidence`, propose dynamic custom sections (`--propose-custom-section`) "
        "only for truly novel cross-cutting themes, and run `--scan-custom-sections-system1` if proposed. Return JSON receipt.",
        RECEIPT_SCHEMA,
        role="Evidence Curator",
        type_name="evidence-curator",
    )

run_cli(["python3", "project/scripts/thread_checklist.py", "-C", CHAT_ID, "--check"], check=True)
log("Gate #3 PASSED.")

# =============================================================================
# STAGE 5: TRIPLE HARD-STOP GATE & LATE-DISCOVERY RECONCILIATION
# =============================================================================
phase("Stage 5: Triple Hard-Stop Gate & Late-Discovery Reconciliation")
late_pending = db_query(
    "SELECT COUNT(*) FROM staging_entities WHERE chat_id = ? AND status = 'pending'", (CHAT_ID,)
)[0][0]
wd_check = run_cli(["python3", "project/scripts/query_chat.py", "-C", CHAT_ID, "--check-watchdog-gate"], check=False)

if late_pending > 0 or wd_check.returncode != 0:
    log(f"Late-Discovery Reconciliation triggered ({late_pending} pending in staging_entities).")
    rec_late = await run_entity_reconciliation("late_discovery")
    if rec_late.get("batches"):
        await run_batched(rec_late["batches"], make_profiler_agent)

run_cli(["python3", "project/scripts/query_chat.py", "-C", CHAT_ID, "--check-watchdog-gate"], check=True)
run_cli(["python3", "project/scripts/checklist.py", "-C", CHAT_ID, "--check"], check=True)
run_cli(["python3", "project/scripts/thread_checklist.py", "-C", CHAT_ID, "--check"], check=True)
log("All 3 Hard-Stop Gates PASSED.")

custom_sections = []
try:
    custom_sections = [
        {"title": r[0], "filename": r[1], "rationale": r[2]}
        for r in db_query(
            "SELECT section_title, target_filename, rationale FROM custom_report_sections "
            "WHERE chat_id = ? AND status IN ('approved', 'pending')",
            (CHAT_ID,),
        )
    ]
except sqlite3.OperationalError:
    custom_sections = []

# =============================================================================
# STAGE 6: MODULAR CHAPTER DRAFTING, SELF-HEALING AUDIT & ASSEMBLY
# =============================================================================
phase("Stage 6: Chapter Drafting, Self-Healing Epistemic Audit & Assembly")
CHAPTER_SPECS = [
    ("01_dossier.md", "Chapter 1 — Executive Summary & Biographical Timeline (opening motto, header, executive summary, chronological life timeline)", True),
    ("02_cast.md", "Chapter 2 — Cast of Characters Relational Constellation Table (MANDATORY: cast_table.py --upsert-batch -> --verify -> --render; never hand-write Markdown table)", False),
    ("04_attachment_ocean.md", "Chapter 4 — Attachment Style Diagnosis, all 5 Big Five (OCEAN) dimensions, triangulation/archetypes", True),
    ("05_tactical_playbook.md", "Chapter 7 — Tactical Communication & De-escalation Playbook (triggers, acute de-escalation, Do's & Don'ts case studies, boundary enforcement)", True),
    ("06_reliability_and_defenses.md", "Chapter 8 — Statement Reliability Index, Blind Spots & Defenses (reliability index, blind spots, unspoken core need, defusing distortions)", True),
]
for cs in custom_sections:
    CHAPTER_SPECS.append((cs["filename"], f"Custom Section — {cs['title']}: {cs['rationale']}", True))


async def draft_and_audit_chapter(spec: Tuple[str, str, bool]) -> Dict[str, Any]:
    fname, desc, run_audit = spec
    out_path = f"reports/{CHAT_ID}_sections/{fname}"
    drafter = agent(role=f"Chapter Drafter - {fname}", type_name="chapter-drafter")
    res = await drafter(
        f"Draft `{out_path}` for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
        f"SCOPE: {desc}\n"
        "Operate strictly in Stage 6 Closed Synthesis (SQLite facts ONLY: `--entity-briefs`, `--conclusions`, "
        "`--export-chapter-evidence`, `cluster_facts.py`). High-register Polish prose, `[#ID | YYYY-MM-DD]` anchors, "
        "4-part thesis-first structure, zero pop-psychology, zero placeholders. Return JSON receipt.",
        RECEIPT_SCHEMA,
    )
    if run_audit and Path(out_path).exists():
        aud = run_cli(
            ["python3", "project/scripts/audit_epistemic.py", "-f", out_path, "--strict", "--json"],
            check=False,
        )
        if aud.returncode != 0:
            log(f"Epistemic audit flagged `{fname}`; sending targeted fix turn to same drafter...")
            res = await drafter(
                f"`audit_epistemic.py --strict` flagged epistemic breaches in `{out_path}`:\n"
                f"{aud.stdout[-2500:]}\n"
                f"Fix every flagged breach in `{out_path}` while keeping verified SQLite anchors. Return JSON receipt.",
                RECEIPT_SCHEMA,
            )
    del drafter
    return {"file": out_path, **res}


portrait_task = agent(
    f"Generate `reports/{CHAT_ID}_sections/08_portrait_prompt.md` for chat `{CHAT_ID}` (Subject: `{SUBJECT}`) "
    "using `portrait_context.py` adaptive retrieval and an English painterly image-generation prompt. Return JSON receipt.",
    RECEIPT_SCHEMA,
    role="Symbolic Portrait Prompter",
    type_name="portrait-prompter",
)

draft_results = await parallel(CHAPTER_SPECS, draft_and_audit_chapter)
portrait_res = await portrait_task

editor_res = await agent(
    f"Synthesize `reports/{CHAT_ID}_sections/07_matrix.md` and run final Editorial QA across "
    f"`reports/{CHAT_ID}_sections/` for chat `{CHAT_ID}` (Subject: `{SUBJECT}`). Return structured JSON.",
    EDITOR_SCHEMA,
    role="Dossier Editor & QA",
    type_name="dossier-editor",
)

final_report = f"reports/{CHAT_ID}_personality_analysis.md"
run_cli([
    "python3", "project/scripts/assemble_report.py",
    "--sections-dir", str(SECTIONS_DIR),
    "-o", final_report,
    "--db", str(DB_PATH),
    "--check-gates",
])
log(f"Final dossier assembled: {final_report}")

summary = {
    "chat_id": CHAT_ID,
    "subject": SUBJECT,
    "final_report": final_report,
    "drafted_chapters": [r["file"] for r in draft_results] + [editor_res["matrix_file"], f"reports/{CHAT_ID}_sections/08_portrait_prompt.md"],
    "qa_passed": editor_res["qa_passed"],
    "attachment_style": editor_res["attachment_style"],
    "ocean_summary": editor_res["ocean_summary"],
    "core_thesis": editor_res["core_thesis"],
}
print(json.dumps(summary, indent=2, ensure_ascii=False))
