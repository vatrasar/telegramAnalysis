"""Deterministic Multi-Stage Analysis Pipeline Workflow (Stages 0-6).

Executed via Antigravity `run_workflow(ScriptPath=..., Args={...})`.
Replaces mechanical LLM supervisor loops with deterministic Python control flow,
calling narrow LLM decision agents (`entity-reconciler`, `dossier-editor`) and
specialized workers (`entity-investigator`, `interlocutor-dyad-profiler`,
`entity-deep-profiler`, `life-sphere-investigator`, `forensic-thread-investigator`,
`evidence-curator`, `chapter-drafter`, `portrait-prompter`) with strict JSON schemas.
"""

import json
import math
import re
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PIPELINE_START = time.monotonic()
MAX_CONCURRENCY = 6
DB_PATH = Path(args.get("db_path", "chat.db"))
CHAT_ID: str = args.get("chat_id", "")
SUBJECT: str = args.get("subject", "")
MODE: str = str(args.get("mode", "full")).strip().lower()
if MODE not in ("full", "vextra", "atena"):
    raise ValueError(f"Unknown pipeline mode '{MODE}'. Expected 'full', 'vextra', or 'atena'.")
def _parse_bool(value: Any) -> bool:
    """Parse boolean configuration values safely (handling strings like 'true'/'false')."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _resolve_dev_feedback(workflow_args: Dict[str, Any], db_path: Path) -> Tuple[bool, str]:
    """Resolve dev_feedback flag: explicit workflow args -> config/embeddings_config.json -> False."""
    if "dev_feedback" in workflow_args and workflow_args["dev_feedback"] is not None:
        return _parse_bool(workflow_args["dev_feedback"]), "args"

    explicit_cfg = workflow_args.get("config_path")
    if explicit_cfg:
        candidates = [Path(str(explicit_cfg))]
    else:
        candidates = [Path("config/embeddings_config.json"), db_path.parent / "config" / "embeddings_config.json"]

    for cfg_path in candidates:
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                return _parse_bool(cfg.get("dev_feedback", False)), str(cfg_path)
            except (OSError, json.JSONDecodeError) as exc:
                sys.stderr.write(
                    f"[WARNING] Failed to read dev_feedback from {cfg_path}: {exc}; defaulting to False.\n"
                )
                return False, "default_error"

    return False, "default"


DEV_FEEDBACK, DEV_FEEDBACK_SOURCE = _resolve_dev_feedback(args, DB_PATH)
RESUME: bool = bool(args.get("resume", True))
START_STAGE: int = int(args.get("start_stage", 0) or 0)
if not 0 <= START_STAGE <= 6:
    raise ValueError(f"Invalid start_stage '{START_STAGE}'. Expected 0..6.")
STAGE2_SUBSTAGES = (
    "2a_watchdog",
    "2a_audit",
    "2a_reconcile",
    "2b_dyad",
    "2c_disambiguate",
    "2_gate1",
)
STAGE5_SUBSTAGES = (
    "5a_late_reconcile",
    "5b_deep_profile",
    "5_gates",
)
VALID_SUBSTAGES = (
    *STAGE2_SUBSTAGES,
    "3a_extract",
    "3b_synthesize",
    "3_spheres",
    "4a_triage",
    "4b_forensic",
    "4c_curate",
    *STAGE5_SUBSTAGES,
    "6_chapters",
    "6_matrix",
    "6_assemble",
)
START_SUBSTAGE: str = str(args.get("start_substage", "") or "").strip().lower()
if START_SUBSTAGE and START_SUBSTAGE not in VALID_SUBSTAGES:
    raise ValueError(f"Invalid start_substage '{START_SUBSTAGE}'. Expected one of: {', '.join(VALID_SUBSTAGES)}.")
if START_SUBSTAGE:
    START_STAGE = max(START_STAGE, int(START_SUBSTAGE[0]))
RUN_ID: str = str(args.get("run_id") or time.strftime("run_%Y%m%d_%H%M%S"))

STR, INT, BOOL = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
STR_ARR = {"type": "array", "items": STR}

FEEDBACK_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["friction", "optimization"]},
        "category": {
            "type": "string",
            "enum": [
                "cli_error", "output_bloat", "missing_flag", "prompt_contradiction",
                "redundant_work", "batching", "context_reduction", "sharding", "workflow_shortcut",
            ],
        },
        "observed_trigger": STR,
        "suggestion": STR,
    },
    "required": ["kind", "category", "observed_trigger", "suggestion"],
}

DEV_FEEDBACK_PROMPT_SUFFIX = (
    "\n\n[DEV-FEEDBACK (OPTIONAL, MAX 2 ITEMS): Only if during THIS run you hit real tool/prompt friction "
    "(kind='friction') OR spotted a concrete optimization grounded in a specific command/step you actually executed "
    "(kind='optimization'), include it in `feedback` with exact `observed_trigger` + 1-sentence `suggestion`. "
    "Zero praise, zero generic advice — return `[]` if nothing concrete.]"
)

RECEIPT_SCHEMA = {
    "type": "object",
    "properties": {"status": STR, "items_persisted": INT, "files_written": STR_ARR, "blockers": STR},
    "required": ["status", "blockers"],
}

PROFILER_RECEIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": STR,
        "items_persisted": INT,
        "files_written": STR_ARR,
        "blockers": STR,
        "suspected_duplicates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"entity_a": STR, "entity_b": STR, "evidence_anchors": STR_ARR, "reason": STR},
                "required": ["entity_a", "entity_b", "reason"],
            },
        },
    },
    "required": ["status", "blockers"],
}

STAGE2_RECONCILER_SCHEMA = {
    "type": "object",
    "properties": {
        "approved": INT,
        "merged": INT,
        "rejected": INT,
        "deferred_to_investigator": INT,
        "notes": STR,
    },
    "required": ["approved", "merged", "rejected"],
}

WATCHDOG_SUPERVISOR_SCHEMA = {
    "type": "object",
    "properties": {
        "status": STR,
        "escalations_resolved": INT,
        "notes": STR,
    },
    "required": ["status", "escalations_resolved"],
}

STAGE5_RECONCILER_SCHEMA = {
    "type": "object",
    "properties": {
        "approved": INT,
        "merged": INT,
        "rejected": INT,
        "qualified_entities": STR_ARR,
    },
    "required": ["approved", "merged", "rejected", "qualified_entities"],
}

RECONCILER_SCHEMA = STAGE5_RECONCILER_SCHEMA

EDITOR_SCHEMA = {
    "type": "object",
    "properties": {"dossier_file": STR, "matrix_file": STR, "qa_passed": BOOL, "fixes_made": STR_ARR, "attachment_style": STR, "ocean_summary": STR, "core_thesis": STR},
    "required": ["dossier_file", "matrix_file", "qa_passed", "attachment_style", "ocean_summary", "core_thesis"],
}


def run_cli(cmd: List[str], check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(
            f"CLI failed (rc={res.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{res.stdout[-1500:]}\nSTDERR:\n{res.stderr[-1500:]}"
        )
    return res


def run_cli_streaming(cmd: List[str], check: bool = True) -> subprocess.CompletedProcess:
    """Run CLI forwarding stderr progress lines to workflow log() in real time while capturing stdout."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    stdout_chunks: List[str] = []
    stderr_lines: List[str] = []

    def _read_stdout() -> None:
        assert proc.stdout is not None
        stdout_chunks.append(proc.stdout.read())

    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_out.start()
    _log = globals().get("log")
    assert proc.stderr is not None
    for raw_line in proc.stderr:
        line = raw_line.rstrip("\r\n")
        if line:
            stderr_lines.append(line)
            if callable(_log):
                _log(f"   {line}")
    proc.wait()
    t_out.join(timeout=5.0)
    stdout_str = "".join(stdout_chunks)
    stderr_str = "\n".join(stderr_lines)
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"CLI failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{stdout_str[-1500:]}\nSTDERR:\n{stderr_str[-1500:]}"
        )
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout=stdout_str, stderr=stderr_str)


def db_query(sql: str, params: Tuple[Any, ...] = ()) -> List[Tuple[Any, ...]]:
    conn = sqlite3.connect(str(DB_PATH))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def chunked(items: List[Any], size: int) -> List[List[Any]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def balanced_chunks(items: List[Any], max_size: int) -> List[List[Any]]:
    if not items:
        return []
    n_batches = max(1, math.ceil(len(items) / max(1, max_size)))
    base, rem = divmod(len(items), n_batches)
    out: List[List[Any]] = []
    idx = 0
    for b in range(n_batches):
        sz = base + (1 if b < rem else 0)
        out.append(items[idx:idx + sz])
        idx += sz
    return out


async def run_batched(items: List[Any], fn, batch_size: int = MAX_CONCURRENCY) -> List[Any]:
    if not items:
        return []
    nested = await pipeline(chunked(items, batch_size), lambda c: parallel(c, fn))
    return [r for sub in nested for r in sub]


def fmt_time(t0: float) -> str:
    sec = int(time.monotonic() - t0)
    return f"{sec // 60}m {sec % 60:02d}s" if sec >= 60 else f"{sec}s"


def with_feedback_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Attach optional `feedback` array to JSON schema ONLY when DEV_FEEDBACK is enabled."""
    if not DEV_FEEDBACK:
        return schema
    props = dict(schema.get("properties", {}))
    props["feedback"] = {"type": "array", "items": FEEDBACK_ITEM_SCHEMA}
    return {**schema, "properties": props}


def with_feedback_prompt(prompt: str) -> str:
    """Append concise dev-feedback directive ONLY when DEV_FEEDBACK is enabled."""
    return prompt + DEV_FEEDBACK_PROMPT_SUFFIX if DEV_FEEDBACK else prompt


def record_agent_feedback(stage: str, agent_role: str, result: Any) -> int:
    """Persist structured friction/optimization items into SQLite `agent_feedback` (no-op when DEV_FEEDBACK=False)."""
    if not DEV_FEEDBACK or not isinstance(result, dict):
        return 0
    items = result.get("feedback") or []
    if not isinstance(items, list) or not items:
        return 0
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_feedback (
                feedback_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                stage TEXT NOT NULL,
                agent_role TEXT NOT NULL,
                kind TEXT NOT NULL,
                category TEXT NOT NULL,
                observed_trigger TEXT NOT NULL,
                suggestion TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        inserted = 0
        for item in items[:2]:
            if not isinstance(item, dict):
                continue
            trig = str(item.get("observed_trigger", "")).strip()
            sugg = str(item.get("suggestion", "")).strip()
            if not trig or not sugg:
                continue
            conn.execute(
                """
                INSERT INTO agent_feedback
                    (run_id, chat_id, stage, agent_role, kind, category, observed_trigger, suggestion, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    RUN_ID,
                    CHAT_ID,
                    stage,
                    agent_role,
                    str(item.get("kind", "friction")),
                    str(item.get("category", "redundant_work")),
                    trig,
                    sugg,
                    now_iso,
                ),
            )
            inserted += 1
        conn.commit()
        return inserted
    finally:
        conn.close()


async def tracked_agent(
    stage: str,
    prompt: str,
    schema: Dict[str, Any],
    *,
    role: str,
    type_name: str,
    max_finish_retries: int = 1,
) -> Dict[str, Any]:
    """Run a single-turn subagent, auto-retrying once if it ends without calling `finish`."""
    attempt_prompt = prompt
    for attempt in range(max_finish_retries + 1):
        try:
            res = await agent(with_feedback_prompt(attempt_prompt), with_feedback_schema(schema), role=role, type_name=type_name)
            record_agent_feedback(stage, role, res)
            return res
        except Exception as exc:
            if attempt < max_finish_retries and "without calling finish" in str(exc).lower():
                _log = globals().get("log")
                if callable(_log):
                    _log(f"⚠️ `{role}` ended without calling `finish` — retrying once ({attempt + 2}/{max_finish_retries + 1})...")
                attempt_prompt = (
                    "[RECOVERY RETRY — previous attempt ended without calling `finish`]\n"
                    "First inspect SQLite/filesystem for work already persisted by the previous attempt; do NOT redo completed writes. "
                    "Complete any remaining items and MUST call `finish` with the required JSON schema.\n\n"
                    + prompt
                )
                continue
            raise


def db_count(table: str, where: str = "", params: Tuple[Any, ...] = ()) -> int:
    try:
        q = f"SELECT COUNT(*) FROM {table}" + (f" WHERE {where}" if where else "")
        return db_query(q, params)[0][0]
    except sqlite3.OperationalError:
        return 0


def ensure_checkpoints_table(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create `pipeline_checkpoints` table if it does not already exist."""
    own = conn is None
    c = conn or sqlite3.connect(str(DB_PATH), timeout=15.0)
    try:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS pipeline_checkpoints (
                chat_id TEXT NOT NULL,
                subject TEXT NOT NULL,
                substage TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (chat_id, subject, substage)
            );
            """
        )
        if own:
            c.commit()
    finally:
        if own:
            c.close()


def save_checkpoint(
    chat_id: str,
    subject: str,
    substage: str,
    payload: Any = None,
    status: str = "done",
) -> None:
    """Upsert a sub-stage checkpoint with optional JSON payload into SQLite."""
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    payload_str = json.dumps(payload, ensure_ascii=False) if payload is not None else None
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
    try:
        ensure_checkpoints_table(conn)
        conn.execute(
            """
            INSERT INTO pipeline_checkpoints (chat_id, subject, substage, status, payload_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, subject, substage) DO UPDATE SET
                status = excluded.status,
                payload_json = COALESCE(excluded.payload_json, pipeline_checkpoints.payload_json),
                updated_at = excluded.updated_at;
            """,
            (chat_id, subject, substage, status, payload_str, now_iso),
        )
        conn.commit()
    finally:
        conn.close()


def get_checkpoint(chat_id: str, subject: str, substage: str) -> Optional[Dict[str, Any]]:
    """Fetch a single sub-stage checkpoint, returning None if absent."""
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
    try:
        row = conn.execute(
            "SELECT status, payload_json, updated_at FROM pipeline_checkpoints "
            "WHERE chat_id = ? AND subject = ? AND substage = ?;",
            (chat_id, subject, substage),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    finally:
        conn.close()
    if not row:
        return None
    payload = None
    if row[1]:
        try:
            payload = json.loads(row[1])
        except ValueError:
            payload = None
    return {"status": row[0], "payload": payload, "updated_at": row[2]}


def is_checkpoint_done(chat_id: str, subject: str, substage: str) -> bool:
    """Return True when RESUME is enabled and the checkpoint is marked `done`."""
    if not RESUME:
        return False
    cp = get_checkpoint(chat_id, subject, substage)
    return bool(cp and cp.get("status") == "done")


def list_checkpoints(chat_id: str, subject: str) -> Dict[str, str]:
    """Return `{substage: status}` for `(chat_id, subject)`."""
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
    try:
        rows = conn.execute(
            "SELECT substage, status FROM pipeline_checkpoints WHERE chat_id = ? AND subject = ?;",
            (chat_id, subject),
        ).fetchall()
        return {str(r[0]): str(r[1]) for r in rows}
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()


def substage_at_or_after(start_substage: str, target: str, order: Tuple[str, ...]) -> bool:
    """Return True if `target` should run given `start_substage` within `order`."""
    if not start_substage or start_substage not in order or target not in order:
        return True
    return order.index(target) >= order.index(start_substage)


def plan_stage2_resume(
    *,
    resume: bool,
    start_stage: int,
    start_substage: str,
    gate1_passed: bool,
    pending_disambig_cnt: int,
    checkpoints: Dict[str, str],
    staging_total: int,
    staging_pending: int,
    entities_cnt: int,
    has_dyad: bool,
    life_spheres_cnt: int,
) -> Dict[str, Any]:
    """Compute granular Stage 2 sub-stage execution plan from checkpoints and DB state."""
    def _res(
        *,
        skip_stage2: bool = False,
        run_2a_watchdog: bool = False,
        run_2a_audit: bool = False,
        run_2a_reconcile: bool = False,
        run_2b_dyad: bool = False,
        run_2c_disambiguate: bool = False,
        run_2_gate1: bool = False,
        reason: str = "",
    ) -> Dict[str, Any]:
        return {
            "skip_stage2": skip_stage2,
            "run_2a_watchdog": run_2a_watchdog,
            "run_2a_audit": run_2a_audit,
            "run_2a_reconcile": run_2a_reconcile,
            "run_2b_dyad": run_2b_dyad,
            "run_2c_disambiguate": run_2c_disambiguate,
            "run_2_gate1": run_2_gate1,
            "reason": reason,
        }

    if resume and start_stage > 2:
        return _res(skip_stage2=True, reason=f"start_stage={start_stage}")

    if not resume:
        return _res(
            run_2a_watchdog=True,
            run_2a_audit=True,
            run_2a_reconcile=True,
            run_2b_dyad=True,
            run_2c_disambiguate=True,
            run_2_gate1=True,
            reason="resume=False",
        )

    explicit = start_substage if start_substage in STAGE2_SUBSTAGES else ""

    if not explicit:
        if entities_cnt > 0 and gate1_passed:
            return _res(skip_stage2=True, reason="Gate #1 PASSED")
        if entities_cnt > 0 and life_spheres_cnt > 0 and pending_disambig_cnt == 0:
            return _res(skip_stage2=True, reason="Stage 3+ active; late-staged entities deferred to Stage 5")
        if entities_cnt > 0 and life_spheres_cnt > 0 and pending_disambig_cnt > 0:
            return _res(run_2c_disambiguate=True, run_2_gate1=True, reason=f"{pending_disambig_cnt} disambiguation(s) remain")

    wd_done = (checkpoints.get("2a_watchdog") == "done") or (
        checkpoints.get("2a_watchdog", "") == "" and (staging_total > 0 or entities_cnt > 0)
    )
    run_2a_watchdog = (
        substage_at_or_after(explicit, "2a_watchdog", STAGE2_SUBSTAGES)
        and (explicit == "2a_watchdog" or not wd_done)
    )

    audit_done = (checkpoints.get("2a_audit") == "done") or (
        checkpoints.get("2a_audit", "") == "" and (staging_total > 0 or entities_cnt > 0)
    )
    run_2a_audit = (
        substage_at_or_after(explicit, "2a_audit", STAGE2_SUBSTAGES)
        and (explicit == "2a_audit" or not audit_done)
    )

    rec_done = (checkpoints.get("2a_reconcile") == "done" and staging_pending == 0) or (
        checkpoints.get("2a_reconcile", "") == "" and entities_cnt > 0 and staging_pending == 0
    )
    run_2a_reconcile = (
        substage_at_or_after(explicit, "2a_reconcile", STAGE2_SUBSTAGES)
        and (explicit == "2a_reconcile" or not rec_done)
    )

    run_2b_dyad = (
        substage_at_or_after(explicit, "2b_dyad", STAGE2_SUBSTAGES)
        and (explicit == "2b_dyad" or (checkpoints.get("2b_dyad") != "done" and not has_dyad))
    )

    run_2c_disambiguate = (
        substage_at_or_after(explicit, "2c_disambiguate", STAGE2_SUBSTAGES)
        and (explicit == "2c_disambiguate" or checkpoints.get("2c_disambiguate") != "done" or pending_disambig_cnt > 0)
    )
    run_2_gate1 = True

    skipped = [
        name
        for name, flag in (
            ("2a_watchdog", run_2a_watchdog),
            ("2a_audit", run_2a_audit),
            ("2a_reconcile", run_2a_reconcile),
            ("2b_dyad", run_2b_dyad),
            ("2c_disambiguate", run_2c_disambiguate),
        )
        if not flag
    ]
    reason = f"explicit={explicit}" if explicit else (f"resuming (skipped {', '.join(skipped)})" if skipped else "fresh Stage 2")
    return _res(
        skip_stage2=False,
        run_2a_watchdog=run_2a_watchdog,
        run_2a_audit=run_2a_audit,
        run_2a_reconcile=run_2a_reconcile,
        run_2b_dyad=run_2b_dyad,
        run_2c_disambiguate=run_2c_disambiguate,
        run_2_gate1=run_2_gate1,
        reason=reason,
    )


def evaluate_watchdog_shift(
    total_threads: int,
    a_done: int,
    b_done: int,
    pending_esc: int,
    resolved_esc: int,
    prev_progress: Tuple[int, int, int],
    supervisor_status: str,
) -> Dict[str, Any]:
    """Evaluate Watchdog v2 supervisor shift outcome for 8-escalation rotation & stall detection.

    Note: Process B is disabled in ``watchdog_engine/staging_prep.py`` in favor of
    Process A + Wave Consolidation, so ``b_done`` remains 0 and must not gate completion.
    """
    complete = (
        total_threads == 0
        or (a_done >= total_threads and pending_esc == 0)
    )
    needs_final_normalize = bool(
        complete and str(supervisor_status or "").strip().upper() == "ROTATE"
    )
    cur_progress = (int(a_done), int(b_done), int(resolved_esc))
    stalled = (not complete) and (cur_progress == prev_progress)
    return {
        "complete": complete,
        "needs_final_normalize": needs_final_normalize,
        "stalled": stalled,
        "next_progress": cur_progress,
    }


# =============================================================================
# STAGE 0: PRE-FLIGHT & CHAT DISCOVERY
# =============================================================================
import re

def load_spheres_manifest() -> Tuple[List[Tuple[str, str, str]], str, int, str]:
    """Load active life spheres dynamically from checklist.py (Single Source of Truth)."""
    script_candidates = (
        Path(".agents/scripts/checklist.py"),
        Path("project/scripts/checklist.py"),
    )
    script_path = next((p for p in script_candidates if p.is_file()), None)
    if script_path is None:
        raise FileNotFoundError("Cannot locate checklist.py (.agents/scripts/checklist.py) to load spheres manifest.")
    res = run_cli(["python3", str(script_path), "--list-spheres", "--json"])
    data = json.loads(res.stdout)
    spheres = [(sp["letter"], sp["slug"], sp["english_name"]) for sp in data["spheres"]]
    letters_str = "".join(sp[0] for sp in spheres)
    total_criteria = int(data["total_criteria"])
    range_label = str(data.get("range_label") or letters_str)
    return spheres, letters_str, total_criteria, range_label


SPHERES, VALID_SPHERE_LETTERS, TOTAL_SPHERE_CRITERIA, SPHERE_RANGE_LABEL = load_spheres_manifest()


def discover_subject_chats(subject: str) -> List[str]:
    """Discover all raw chat_ids that have analyzed data for `subject`."""
    slug = re.sub(r"[^a-z0-9]+", "_", subject.strip().lower()).strip("_")
    subj_lower = subject.strip().lower()
    conn = sqlite3.connect(str(DB_PATH))
    try:
        cur = conn.cursor()
        found = set()
        for tbl, sql, param in (
            ("discovered_facts", "SELECT DISTINCT chat_id FROM discovered_facts WHERE lower(coalesce(subject, '')) = ?", subj_lower),
            ("life_spheres_checklist", "SELECT DISTINCT chat_id FROM life_spheres_checklist WHERE lower(chat_id) LIKE ?", f"%::{slug}"),
            ("thread_audit_checklist", "SELECT DISTINCT chat_id FROM thread_audit_checklist WHERE lower(chat_id) LIKE ?", f"%::{slug}"),
        ):
            cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (tbl,))
            if cur.fetchone():
                for (cid,) in cur.execute(sql, (param,)).fetchall():
                    if cid:
                        found.add(str(cid).split("::", 1)[0])
        return sorted(found)
    finally:
        conn.close()


t_s = time.monotonic()
phase(f"⚙️ Stage 0 · Pre-Flight & Database Discovery (mode={MODE})")
pf = run_cli(["python3", ".agents/scripts/setup_config.py"], check=False)
if pf.returncode != 0:
    log(f"❌ Pre-flight config check FAILED (rc={pf.returncode})")
    raise RuntimeError(f"Pre-flight failed (rc={pf.returncode}):\n{pf.stdout}\n{pf.stderr}")
log("✅ Pre-flight config & OpenRouter connectivity verified")
if DEV_FEEDBACK:
    log(f"📝 Active dev_feedback ENABLED (source={DEV_FEEDBACK_SOURCE}, run_id={RUN_ID})")

if not DB_PATH.exists():
    raise RuntimeError(f"Database not found at {DB_PATH}. Run db_builder.py + vector_indexer.py first.")

SUBJECT_CHATS: List[str] = []
MULTI_CHAT = False
STAGE6_CHAT_ARG = ""

if MODE == "atena":
    if not SUBJECT or not SUBJECT.strip():
        raise ValueError("`subject` is required when running in `atena` mode.")
    SUBJECT_CHATS = discover_subject_chats(SUBJECT)
    if not SUBJECT_CHATS:
        raise RuntimeError(f"No analyzed chats found for subject '{SUBJECT}'. Run mode='vextra' on at least one chat first.")
    SUBJECT_SLUG = re.sub(r"[^a-z0-9]+", "_", SUBJECT.strip().lower()).strip("_")
    SUBJ_CLI = ["--subject", SUBJECT]
    SUBJ_CLI_STR = f' --subject "{SUBJECT}"'
    MULTI_CHAT = len(SUBJECT_CHATS) > 1
    STAGE6_CHAT_ARG = "all" if MULTI_CHAT else SUBJECT_CHATS[0]
    CHAT_ID = STAGE6_CHAT_ARG
    SECTIONS_DIR = Path(
        f"reports/subject_{SUBJECT_SLUG}_sections" if MULTI_CHAT
        else (f"reports/{SUBJECT_CHATS[0]}_{SUBJECT_SLUG}_sections" if SUBJECT_SLUG else f"reports/{SUBJECT_CHATS[0]}_sections")
    ).resolve()
    SECTIONS_DIR.mkdir(parents=True, exist_ok=True)
    FINAL_REPORT = str(Path(
        f"reports/subject_{SUBJECT_SLUG}_personality_analysis.md" if MULTI_CHAT
        else (f"reports/{SUBJECT_CHATS[0]}_{SUBJECT_SLUG}_personality_analysis.md" if SUBJECT_SLUG else f"reports/{SUBJECT_CHATS[0]}_personality_analysis.md")
    ).resolve())
    log(f"🦉 Atena Synthesis Mode · Subject: `{SUBJECT}` · {len(SUBJECT_CHATS)} chat(s): {SUBJECT_CHATS} [{fmt_time(t_s)}]")
else:
    rows = db_query("SELECT chat_id, chat_name, total_messages, total_threads FROM chats ORDER BY total_messages DESC")
    if not rows:
        raise RuntimeError("No chats found in chat.db.")
    if not CHAT_ID:
        CHAT_ID = rows[0][0]
    if not SUBJECT:
        SUBJECT = next((r[1] for r in rows if r[0] == CHAT_ID), rows[0][1])

    msg_cnt = db_count("messages", "chat_id = ?", (CHAT_ID,))
    thread_cnt = db_count("threads", "chat_id = ?", (CHAT_ID,))
    if thread_cnt == 0:
        raise RuntimeError(f"Chat {CHAT_ID} has 0 segmented threads. Run db_builder.py first.")
    log(f"📂 Target: `{CHAT_ID}` ({SUBJECT}) · {msg_cnt:,} messages · {thread_cnt:,} threads [{fmt_time(t_s)}]")

    SUBJECT_SLUG = re.sub(r"[^a-z0-9]+", "_", SUBJECT.strip().lower()).strip("_") if SUBJECT and SUBJECT.strip() else ""
    SCOPED_CHAT_ID = f"{CHAT_ID}::{SUBJECT_SLUG}" if SUBJECT_SLUG else CHAT_ID
    SUBJ_CLI = ["--subject", SUBJECT] if SUBJECT and SUBJECT.strip() else []
    SUBJ_CLI_STR = f' --subject "{SUBJECT}"' if SUBJECT and SUBJECT.strip() else ""
    SUBJECT_CHATS = [CHAT_ID]
    STAGE6_CHAT_ARG = CHAT_ID

    SECTIONS_DIR = Path(f"reports/{CHAT_ID}_{SUBJECT_SLUG}_sections" if SUBJECT_SLUG else f"reports/{CHAT_ID}_sections").resolve()
    SECTIONS_DIR.mkdir(parents=True, exist_ok=True)
    FINAL_REPORT = str(Path(f"reports/{CHAT_ID}_{SUBJECT_SLUG}_personality_analysis.md" if SUBJECT_SLUG else f"reports/{CHAT_ID}_personality_analysis.md").resolve())

if MODE != "atena":
    # =============================================================================
    # STAGE 1: MACRO-RECONNAISSANCE, SYSTEM-1 TRIAGE & ENRICHMENT
    # =============================================================================
    t_s = time.monotonic()
    phase("🛰️ Stage 1 · System-1 Triage & Scaledown Enrichment")
    if RESUME and START_STAGE > 1:
        log(f"▸ Stage 1 skipped (start_stage={START_STAGE}) [{fmt_time(t_s)}]")
    else:
        triaged_cnt = db_count("thread_triage", "chat_id = ?", (CHAT_ID,))
        if triaged_cnt < thread_cnt:
            log(f"▸ Running System-1 triage ({triaged_cnt}/{thread_cnt} threads already triaged)...")
            run_cli(["python3", ".agents/scripts/triage_threads.py", "-C", CHAT_ID])
        else:
            log(f"▸ System-1 triage already complete ({triaged_cnt}/{thread_cnt} threads) — skipping")
        log("▸ Running Scaledown chain & thread summarization (`--summarize-only`)...")
        run_cli(["python3", ".agents/scripts/triage_threads.py", "-C", CHAT_ID, "--summarize-only"])
        log(f"✅ Stage 1 complete · {db_count('thread_triage', 'chat_id = ?', (CHAT_ID,))}/{thread_cnt} threads triaged & summarized [{fmt_time(t_s)}]")

    # =============================================================================
    # STAGE 2: WATCHDOG v2, CANONICALIZATION, DYAD & THREAD DISAMBIGUATION
    # =============================================================================
    t_s = time.monotonic()
    phase("👥 Stage 2 · Watchdog v2, Canonicalization & Identifier Disambiguation")

    async def run_stage2_canonicalization(mode: str = "stage2") -> Dict[str, Any]:
        if db_count("staging_entities", "chat_id = ? AND status = 'pending'", (CHAT_ID,)) > 1:
            cons = run_cli(
                ["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--consolidate-pending-duplicates", "--json"],
                check=False,
            )
            if cons.returncode == 0 and cons.stdout.strip():
                try:
                    cobj = json.loads(cons.stdout[cons.stdout.index("{"):])
                    if cobj.get("duplicates_merged", 0) > 0:
                        log(
                            f"♻️ Auto-consolidated {cobj['duplicates_merged']} exact-name staging duplicate(s) "
                            f"({cobj.get('remaining_pending', 0)} pending left)"
                        )
                except (ValueError, KeyError):
                    pass

        prompt = (
            f"Execute Logical-Cluster Entity Canonicalization in `{mode}` mode for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
            "1. Inspect `--pending-reconcile-groups --json` and `--entities` (DO NOT read raw threads and DO NOT run `--entity-profile-queue`).\n"
            "2. Resolve clear staging items/clusters immediately via `--resolve-entities-batch` (approve genuine third parties with "
            "`\"circle\": \"subject\"|\"interlocutor\"|\"mutual\"`, merge obvious aliases/nameless duplicates, or reject noise). "
            "If `investigator_verdict` is `unresolved_ambiguous`, approve with `\"ambiguity_status\": \"ambiguous_identity\"` and `\"possible_same_as\": [...]`.\n"
            "3. For any UNCERTAIN logical group (conflicting attributes/links, repeated roles like two mothers, unclear `possible_same_as`) -> "
            "DO NOT GUESS! Defer those `staging_id`s via `\"action\": \"investigate\"` (with `group_id`, `candidate_targets`, `reason`) so `entity-investigator` checks Watchdog snippets.\n"
            "If >10 items total, write `/tmp/reconcile_batch.json` (up to 200 items/file) and pass `--resolve-entities-batch /tmp/reconcile_batch.json`.\n"
            "4. Return compact JSON receipt (`approved`, `merged`, `rejected`, `deferred_to_investigator`, `notes`)."
        )
        res = await tracked_agent(mode, prompt, STAGE2_RECONCILER_SCHEMA, role=f"Entity Reconciler ({mode})", type_name="entity-reconciler")
        if mode == "stage2" and db_count("staging_entities", "chat_id = ? AND status = 'needs_investigation'", (CHAT_ID,)) > 0:
            grp_res = run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--pending-reconcile-groups", "--json"], check=False)
            inv_groups = []
            if grp_res.returncode == 0 and "{" in grp_res.stdout:
                try:
                    inv_groups = json.loads(grp_res.stdout[grp_res.stdout.index("{"):]).get("needs_investigation_groups", [])
                except (ValueError, KeyError):
                    inv_groups = []
            if inv_groups:
                log(f"🔎 Dispatching `entity-investigator` on {len(inv_groups)} uncertain logical group(s) (snippet-first around Watchdog anchors)...")
                def make_group_investigator(grp: Dict[str, Any]):
                    ip = (
                        f"Investigate uncertain Watchdog staging group `{grp['group_id']}` for chat `{CHAT_ID}` (Subject: `{SUBJECT}`):\n"
                        f"{json.dumps(grp['members'], ensure_ascii=False, indent=1)}\n"
                        "RULES:\n"
                        "1. Start with SNIPPETS around Watchdog-marked `msg_anchors` / `seen_threads` (`--around <msg_id> -n 5` or `-ts <tids> --mentions \"<Name>\"`). Escalate to `-t <tid>` ONLY if snippets are genuinely ambiguous. NEVER bulk-read all threads.\n"
                        "2. Determine whether members are the SAME person, DISTINCT people, or genuinely UNRESOLVED_AMBIGUOUS.\n"
                        f"3. Persist verdicts via `python3 .agents/scripts/query_chat.py -C {CHAT_ID} --submit-investigation-findings '<JSON>'` "
                        "(array of `{staging_id, verdict: resolved_approve|resolved_merge|resolved_reject|unresolved_ambiguous, target_entity, role, circle, candidate_targets, proof}`).\n"
                        "4. Return compact JSON receipt."
                    )
                    return tracked_agent("stage2_investigate", ip, RECEIPT_SCHEMA, role=f"Investigate Group {grp['group_id']}", type_name="entity-investigator")
                await run_batched(inv_groups, make_group_investigator)
                post_res = await run_stage2_canonicalization("stage2_post_investigate")
                for k in ("approved", "merged", "rejected"):
                    res[k] = int(res.get(k, 0)) + int(post_res.get(k, 0))
        return res

    async def run_system2_disambiguation(mode: str = "stage2") -> None:
        pend_res = run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--pending-disambiguations", "--json"], check=False)
        pending_items: List[Dict[str, Any]] = []
        if pend_res.returncode == 0 and pend_res.stdout.strip():
            try:
                pobj = json.loads(pend_res.stdout[pend_res.stdout.index("{"):])
                pending_items = pobj.get("pending", [])
            except (ValueError, KeyError):
                pending_items = []
        if not pending_items:
            return
        batches = chunked(pending_items, 10)
        log(f"⚠️ Escalating {len(pending_items)} ambiguous thread-identifier pair(s) to {len(batches)} System-2 investigator(s)...")

        def make_disambig_worker(items_batch: List[Dict[str, Any]]):
            p = (
                f"Thread Identifier Disambiguation Mode for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
                f"Resolve ONLY these uncertain `(thread_id, identifier)` pairs:\n"
                f"{json.dumps(items_batch, ensure_ascii=False, indent=1)}\n"
                "For each item: inspect the thread (`-t <tid>`) and wider chain context (`--backward` / adjacent threads if needed). "
                "If thread proof shows two candidates are the SAME physical person (e.g. name + nickname/alias), ALSO flag them via "
                f"`python3 .agents/scripts/query_chat.py -C {CHAT_ID} --flag-duplicate-entity \"<A>\" \"<B>\" --reason \"[#ID] <proof>\" --fact-thread <tid>`. "
                "Commit final verdicts via `python3 .agents/scripts/query_chat.py -C " + CHAT_ID + " --resolve-disambiguations-batch '<JSON>'` "
                "using status `resolved` (with `resolved_entity`), `neither_npc` (incidental random NPC), `multiple`, or `unresolved_ambiguous` "
                "(when genuinely impossible to tell). Return compact JSON receipt."
            )
            return tracked_agent(mode, p, RECEIPT_SCHEMA, role=f"Disambiguate Identifiers ({len(items_batch)})", type_name="entity-investigator")

        await run_batched(batches, make_disambig_worker)
        if db_count("entity_duplicate_flags", "chat_id = ? AND status = 'pending'", (CHAT_ID,)) > 0:
            dup_res = run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--pending-duplicate-flags", "--json"], check=False)
            dup_json = dup_res.stdout[dup_res.stdout.index("{"):] if (dup_res.returncode == 0 and "{" in dup_res.stdout) else "{}"
            log("♻️ Investigators flagged suspected duplicate registered entities — running lightweight `entity-reconciler`...")
            await tracked_agent(
                f"{mode}_dup_merge",
                f"Resolve pending suspected duplicate entity flags for chat `{CHAT_ID}`:\n{dup_json[:8000]}\n"
                "Merge confirmed duplicates via `--merge-registered-entity \"<Source>\" --into-entity \"<Target>\" --reason \"<evidence>\"` "
                "or refute via `--record-distinct-pair \"<A>\" \"<B>\" --reason \"<evidence>\"`. Return JSON receipt.",
                STAGE2_RECONCILER_SCHEMA,
                role="Entity Reconciler (Duplicate Flags)",
                type_name="entity-reconciler",
            )

    def make_profiler_agent(batch: Dict[str, Any]):
        bname = batch["batch_name"]
        bkey = batch.get("batch_key", bname)
        bmode = batch.get("mode", "db_first_plus_residual")
        shards = batch.get("shards") or []
        unaudited_tids = batch.get("union_unaudited_thread_ids") or []
        if shards:
            thread_directive = (
                f"RESIDUAL UNAUDITED THREAD SHARDS ({len(shards)} shards; >25 unaudited threads -> dispatch parallel `entity-shard-auditor` workers, "
                f"1 per shard, passing `batch_key=\"{bkey}\"`, `shard_id`, assigned `thread_ids`, and all cluster entities/aliases/boundaries):\n"
                f"{json.dumps(shards, ensure_ascii=False, indent=1)}\n"
                f"After shard `send_message` receipts arrive, run `python3 .agents/scripts/query_chat.py -C {CHAT_ID} --pending-staged-facts --batch-key {bkey}` "
                f"and resolve via `--resolve-staged-facts-batch`."
            )
        elif unaudited_tids:
            thread_directive = (
                f"RESIDUAL UNAUDITED THREADS ({len(unaudited_tids)} <= 25 -> inspect ONLY these unaudited threads via `-ts` snippets; no shard workers needed):\n"
                f"{json.dumps(unaudited_tids, ensure_ascii=False)}"
            )
        else:
            thread_directive = (
                "RESIDUAL UNAUDITED THREADS: 0 (100% of this cluster's threads were already audited in Stages 3A/4!). "
                "Operate in PURE DB-FIRST MODE: read pre-reduced `fact_index_file` (and `fact_toc_file` if any), "
                "zoom in with `--export-facts --fact-ids ...` / `--search-facts`, and synthesize `chat_entities.notes` WITHOUT reading raw chat threads."
            )
        prompt = (
            f"Deep-profile Stage 5 entity cluster `{bname}` (batch_key=`{bkey}`, mode=`{bmode}`) for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
            f"CLUSTER ENTITIES, FACT INDICES & CONFUSABLE LABELS:\n{json.dumps(batch['entities'], ensure_ascii=False, indent=1)}\n"
            "CRITICAL RULE: NEVER re-read threads already audited in Stages 3A/4 (`audited_thread_count`). "
            "First read each entity's `fact_index_file` via `read_file` and pull details via `--export-facts --fact-ids ...`.\n"
            f"{thread_directive}\n"
            "Persist any newly uncovered Module A & B facts to `discovered_facts` and concise synthesis per entity via `--update-entity-notes` "
            "(SQLite-only; do NOT write `.md` files). Report any confirmed `suspected_duplicates` in your JSON receipt."
        )
        return tracked_agent("stage5", prompt, PROFILER_RECEIPT_SCHEMA, role=f"Entity Deep Profiler - {bname}", type_name="entity-deep-profiler")

    entities_cnt = db_count("chat_entities", "chat_id = ?", (CHAT_ID,))
    staging_total = db_count("staging_entities", "chat_id = ?", (CHAT_ID,))
    staging_pending = db_count("staging_entities", "chat_id = ? AND status = 'pending'", (CHAT_ID,))
    has_dyad = db_count("chat_entities", "chat_id = ? AND lower(canonical_name) = 'interlocutor_dyad'", (CHAT_ID,)) > 0
    life_spheres_cnt = db_count("life_spheres_checklist", "chat_id = ?", (SCOPED_CHAT_ID,))

    gate1_passed = False
    pending_disambig_cnt = db_count("thread_identifier_resolutions", "chat_id = ? AND status = 'needs_system2'", (CHAT_ID,))
    if RESUME and entities_cnt > 0:
        gate1_pre = run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--check-watchdog-gate"], check=False)
        gate1_passed = gate1_pre.returncode == 0

    cp_map = list_checkpoints(CHAT_ID, "") if RESUME else {}
    s2_plan = plan_stage2_resume(
        resume=RESUME,
        start_stage=START_STAGE,
        start_substage=START_SUBSTAGE,
        gate1_passed=gate1_passed,
        pending_disambig_cnt=pending_disambig_cnt,
        checkpoints=cp_map,
        staging_total=staging_total,
        staging_pending=staging_pending,
        entities_cnt=entities_cnt,
        has_dyad=has_dyad,
        life_spheres_cnt=life_spheres_cnt,
    )

    if s2_plan["skip_stage2"]:
        log(f"✅ Stage 2 skipped ({s2_plan['reason']} · {entities_cnt} entities) [{fmt_time(t_s)}]")
    else:
        if s2_plan["reason"] != "fresh Stage 2":
            log(f"▸ Stage 2 resume plan: {s2_plan['reason']}")

        if s2_plan["run_2a_watchdog"]:
            WATCHDOG_SHIFT_QUOTA = 8
            total_resolved_shift = 0
            a_done_pre = db_count("watchdog_scan_progress", "chat_id = ? AND process_a_done = 1", (CHAT_ID,))
            b_done_pre = db_count("watchdog_scan_progress", "chat_id = ? AND process_b_done = 1", (CHAT_ID,))
            res_esc_pre = db_count("watchdog_escalations", "chat_id = ? AND status = 'resolved'", (CHAT_ID,))
            prev_prog: Tuple[int, int, int] = (a_done_pre, b_done_pre, res_esc_pre)
            wd_complete = False

            for shift_idx in range(1, 21):
                log(f"▸ Launching `watchdog-supervisor` Shift #{shift_idx} (quota={WATCHDOG_SHIFT_QUOTA} escalations/shift)...")
                sup_res = await tracked_agent(
                    "stage2",
                    f"Supervise Watchdog v2 for chat `{CHAT_ID}` (Subject: `{SUBJECT}`, Shift #{shift_idx}, max {WATCHDOG_SHIFT_QUOTA} escalations).\n"
                    f"1. Run `python3 .agents/scripts/query_chat.py -C {CHAT_ID} --run-entity-watchdog --pause-on-escalation --defer-staging`.\n"
                    "2. Whenever it outputs `STATUS: ESCALATION_REQUIRED`, resolve EVERY escalation printed in the batch using ONLY its isolated thread dialogue + multi-part chain summary, "
                    "committing each decision directly to SQLite via `--resolve-watchdog-escalation <ID> --resolution '<JSON>'` (or `--no-findings`).\n"
                    f"3. After resolving {WATCHDOG_SHIFT_QUOTA} escalations in this shift, DO NOT re-run `--run-entity-watchdog` — immediately return `status=\"ROTATE\"`. "
                    "Otherwise resume `--run-entity-watchdog --pause-on-escalation --defer-staging` until `READY_FOR_AUDIT`.\n"
                    "4. Never search other threads and never return extracted items in your final JSON receipt.",
                    WATCHDOG_SUPERVISOR_SCHEMA,
                    role=f"Watchdog Supervisor ({CHAT_ID} · Shift {shift_idx})",
                    type_name="watchdog-supervisor",
                )
                total_resolved_shift += int(sup_res.get("escalations_resolved") or 0)
                a_done = db_count("watchdog_scan_progress", "chat_id = ? AND process_a_done = 1", (CHAT_ID,))
                b_done = db_count("watchdog_scan_progress", "chat_id = ? AND process_b_done = 1", (CHAT_ID,))
                pend_esc = db_count("watchdog_escalations", "chat_id = ? AND status = 'pending'", (CHAT_ID,))
                res_esc = db_count("watchdog_escalations", "chat_id = ? AND status = 'resolved'", (CHAT_ID,))
                shift_eval = evaluate_watchdog_shift(
                    thread_cnt, a_done, b_done, pend_esc, res_esc, prev_prog, str(sup_res.get("status") or ""),
                )
                prev_prog = shift_eval["next_progress"]
                if shift_eval["complete"]:
                    if shift_eval["needs_final_normalize"]:
                        log("▸ Finalizing Watchdog normalization after shift rotation (0 LLM threads left)...")
                        run_cli_streaming(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--run-entity-watchdog", "--pause-on-escalation", "--defer-staging"])
                    wd_complete = True
                    break
                if shift_eval["stalled"]:
                    raise RuntimeError(
                        f"Watchdog Supervisor Shift #{shift_idx} stalled without progress "
                        f"(A={a_done}/{thread_cnt}, B={b_done}/{thread_cnt}, pending_esc={pend_esc})."
                    )
                log(
                    f"🔄 Watchdog Supervisor Shift #{shift_idx} rotated "
                    f"(A={a_done}/{thread_cnt}, B={b_done}/{thread_cnt}, resolved={res_esc}, pending={pend_esc})"
                )

            if not wd_complete:
                raise RuntimeError("Watchdog Supervisor exceeded 20 shifts without completing.")
            log(f"▸ Watchdog v2 scan complete (escalations resolved across shifts: {total_resolved_shift})")
            save_checkpoint(CHAT_ID, "", "2a_watchdog")

        if s2_plan["run_2a_audit"]:
            st_res = run_cli_streaming(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--finalize-watchdog-staging", "--json"])
            try:
                st_obj = json.loads(st_res.stdout[st_res.stdout.index("{"):]).get("staging", {})
                log(
                    f"▸ Watchdog staging finalized (direct Watchdog v2a -> staging_entities): staged={st_obj.get('staged_for_reconciler', 0)} "
                    f"(filtered {st_obj.get('filtered_noise', 0)} noise)"
                )
            except (ValueError, KeyError):
                pass
            save_checkpoint(CHAT_ID, "", "2a_audit")

        if s2_plan["run_2a_reconcile"]:
            rec_stage2 = await run_stage2_canonicalization("stage2")
            save_checkpoint(CHAT_ID, "", "2a_reconcile")
            log(f"⚖️ Reconciler: +{rec_stage2['approved']} approved · {rec_stage2['merged']} merged · {rec_stage2['rejected']} rejected")

        if s2_plan["run_2b_dyad"]:
            log(f"▸ Profiling central Interlocutor Dyad for `{CHAT_ID}`...")
            await tracked_agent(
                "stage2",
                f"Profile the central Interlocutor Dyad for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
                f"Run `--stats --gaps --timeline --burning-days --participant-grounding both{SUBJ_CLI_STR} --dyad-episodes`, "
                f"persist macro-behavioral & dyadic facts to SQLite (`discovered_facts`, via `--record-fact{SUBJ_CLI_STR}` / `--record-facts-batch{SUBJ_CLI_STR}`) and concise 6-vector bio cards "
                "for `Chat Subject`, `Primary Interlocutor`, and `Interlocutor_Dyad` into `chat_entities` "
                "(SQLite-only; do NOT write `.md` files), and return JSON receipt.",
                RECEIPT_SCHEMA,
                role=f"Interlocutor Dyad Profiler - {CHAT_ID}",
                type_name="interlocutor-dyad-profiler",
            )
            save_checkpoint(CHAT_ID, "", "2b_dyad")

        if s2_plan["run_2c_disambiguate"]:
            log("▸ Running System-1 identifier-to-entity mapping & per-thread disambiguation (`--disambiguate-identifiers`)...")
            dis_res = run_cli_streaming(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--disambiguate-identifiers", "--json"])
            try:
                dis_obj = json.loads(dis_res.stdout[dis_res.stdout.index("{"):])
                log(
                    f"▸ Disambiguator: {dis_obj.get('conflicting_identifiers', 0)} conflicting identifier(s) · "
                    f"resolved_s1={dis_obj.get('resolved_system1', 0)} · neither_npc={dis_obj.get('neither_npc', 0)} · "
                    f"multiple={dis_obj.get('multiple', 0)} · needs_system2={dis_obj.get('needs_system2', 0)}"
                )
            except (ValueError, KeyError):
                pass
            await run_system2_disambiguation("stage2")
            save_checkpoint(CHAT_ID, "", "2c_disambiguate")

        gate1 = run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--check-watchdog-gate"], check=False)
        if gate1.returncode != 0:
            log("⚠️ Gate #1 not clear on first pass — retrying reconciliation & disambiguation...")
            if db_count("staging_entities", "chat_id = ? AND status = 'pending'", (CHAT_ID,)) > 0:
                await run_stage2_canonicalization("stage2_retry")
            await run_system2_disambiguation("stage2_retry")
            run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--check-watchdog-gate"], check=True)
        save_checkpoint(CHAT_ID, "", "2_gate1")
        run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--index-entities"], check=False)
        log(f"✅ Gate #1 PASSED · {db_count('chat_entities', 'chat_id = ?', (CHAT_ID,))} entities registered · {db_count('discovered_facts', 'chat_id = ?', (CHAT_ID,))} facts [{fmt_time(t_s)}]")

    # =============================================================================
    # STAGE 3: THREAD-FIRST EXTRACTION (3A) + PURE SPHERE SYNTHESIS (3B)
    # =============================================================================
    t_s = time.monotonic()
    phase("🧭 Stage 3 · Thread-First Extraction (3A) & Life Spheres Synthesis (3B)")

    STAGE3A_WORKER_BATCH = 48
    STAGE3A_TURN_SIZE = 16

    def _parse_sphere_set(raw: Optional[str]) -> set:
        if not raw or not VALID_SPHERE_LETTERS:
            return set()
        tokens = re.findall(rf"\b([{re.escape(VALID_SPHERE_LETTERS)}])\b", str(raw).upper())
        if not tokens:
            tokens = [ch for ch in str(raw).upper() if ch in VALID_SPHERE_LETTERS]
        return set(tokens)

    def collect_pending_stage3a_threads() -> List[Tuple[str, str]]:
        has_triage = db_query("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_triage';")[0][0] > 0
        if not has_triage:
            return []
        tcols = {r[1] for r in db_query("PRAGMA table_info(thread_triage);")}
        if "covered_spheres" not in tcols:
            return []
        rows = db_query(
            """
            SELECT tt.thread_id, tt.covered_spheres
            FROM thread_triage tt
            JOIN threads t ON t.thread_id = tt.thread_id AND t.chat_id = tt.chat_id
            WHERE tt.chat_id = ? AND tt.covered_spheres IS NOT NULL AND trim(tt.covered_spheres) != ''
            ORDER BY t.start_date ASC, tt.thread_id ASC
            """,
            (CHAT_ID,),
        )
        audited_map: Dict[str, set] = {}
        has_insp = db_query("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='inspected_threads';")[0][0] > 0
        if has_insp:
            for tid, cov, csph in db_query(
                "SELECT thread_id, coalesce(coverage, 'full'), covered_spheres FROM inspected_threads WHERE chat_id = ?",
                (CHAT_ID,),
            ):
                if cov == "full":
                    audited_map[tid] = _parse_sphere_set(csph)

        pending: List[Tuple[str, str]] = []
        for tid, raw_sph in rows:
            target_set = _parse_sphere_set(raw_sph)
            if not target_set:
                continue
            done_set = audited_map.get(tid, set())
            if target_set.issubset(done_set):
                continue
            pending.append((tid, ",".join(sorted(target_set))))
        return pending

    def make_stage3a_extractor(worker_items: List[Tuple[str, str]]):
        turns = chunked(worker_items, STAGE3A_TURN_SIZE)
        turn_lines = []
        for idx, t_chunk in enumerate(turns, 1):
            tids_str = " ".join(tid for tid, _ in t_chunk)
            sph_hints = ", ".join(f"{tid}->[{sph}]" for tid, sph in t_chunk)
            turn_lines.append(
                f"  - Turn {idx}: `python3 .agents/scripts/query_chat.py -C {CHAT_ID} -ts {tids_str} --sphere AUTO`\n"
                f"    Target spheres: {sph_hints}"
            )
        turns_block = "\n".join(turn_lines)
        prompt = (
            f"[STAGE-3A-THREAD-FIRST-MODE] Extract sphere-tagged psychological facts across {len(worker_items)} unique threads "
            f"for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
            f"1. Load `--subject-brief` and `--entity-briefs` once at start.\n"
            f"2. Process these {len(turns)} sequential turns in order (to maximize prompt cache reuse; escalate to `-t <tid>` ONLY if a snippet is ambiguous):\n"
            f"{turns_block}\n"
            f"3. After each turn: persist atomic facts with verbatim quotes via `--record-facts-batch{SUBJ_CLI_STR}` "
            f"(provide `thread_id`, `summary`, and `quotes`; System-1 auto-assigns multi-label spheres and target agents on write); "
            f"stage any unmapped human third parties via `--stage-entity`; "
            f"and mark every audited thread via `python3 .agents/scripts/query_chat.py -C {CHAT_ID} --record-thread-audit <tid> --sphere \"<spheres>\" --stage stage3a --coverage full --findings \"<1-sentence summary>\"`.\n"
            "4. Do NOT run `--anomaly-check`, do NOT update `checklist.py` or `thread_checklist.py`, and do NOT draft `.md` files.\n"
            "Return compact JSON receipt."
        )
        return tracked_agent(
            "stage3a",
            prompt,
            RECEIPT_SCHEMA,
            role=f"Stage 3A Thread-First Extractor ({len(worker_items)} threads)",
            type_name="forensic-thread-investigator",
        )

    def make_sphere_agent(sp: Tuple[str, str, str]):
        letter, slug, title = sp
        draft_step = (
            f"4. [VEXTRA MODE — EXTRACTION ONLY]: Do NOT draft or write `{SECTIONS_DIR}/03_{letter.lower()}_{slug}.md` or any `.md` files. "
            "Persist atomic facts to SQLite and update `checklist.py` only.\n"
            if MODE == "vextra"
            else f"4. If any criteria are `completed`, draft `{SECTIONS_DIR}/03_{letter.lower()}_{slug}.md` in Polish (omit `no_data` items; skip file only if 100% `no_data`).\n"
        )
        prompt = (
            f"Synthesize Life Sphere `{letter}` ({title}) for chat `{CHAT_ID}` (Subject: `{SUBJECT}`) in Pure Synthesis Mode (0 sub-workers).\n"
            "Wave 3A Thread-First extraction has already persisted sphere-tagged facts into SQLite.\n"
            f"1. Pull sphere criteria via `python3 .agents/scripts/checklist.py -C {CHAT_ID}{SUBJ_CLI_STR} --list --sphere {letter} --detailed`, "
            f"`--facts-for-sphere {letter}{SUBJ_CLI_STR}`, and `--entity-briefs`.\n"
            f"2. DO NOT spawn subagents (`invoke_subagent` disabled). Wave 3A has already audited all triaged threads (`coverage='full'`); an absence of facts for a criterion means `no_data`, NOT an unexplained gap. Escalate to `-ts <tid> --sphere {letter}` or `-t <tid>` ONLY when an existing fact has a specific contradiction or truncated context — NEVER re-read all chat threads just to confirm `no_data` criteria.\n"
            f"3. Stage any newly discovered third parties via `--stage-entity`; persist any new synthesis-level facts via `--record-facts-batch{SUBJ_CLI_STR}`; "
            f"update `checklist.py -C {CHAT_ID}{SUBJ_CLI_STR}` (`completed` or `--batch-update ... --set-status no_data`).\n"
            + draft_step
            + "Return compact JSON receipt."
        )
        return tracked_agent("stage3", prompt, RECEIPT_SCHEMA, role=f"Life Sphere {letter} ({slug})", type_name="life-sphere-investigator")

    skip_stage3 = False
    if RESUME and START_STAGE > 3:
        skip_stage3 = True
        log(f"▸ Stage 3 skipped (start_stage={START_STAGE}) [{fmt_time(t_s)}]")
    elif RESUME and db_count("life_spheres_checklist", "chat_id = ?", (SCOPED_CHAT_ID,)) >= TOTAL_SPHERE_CRITERIA:
        gate2_pre = run_cli(["python3", ".agents/scripts/checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--check"], check=False)
        if gate2_pre.returncode == 0:
            skip_stage3 = True
            comp_cnt = db_count("life_spheres_checklist", "chat_id = ? AND status = 'completed'", (SCOPED_CHAT_ID,))
            nodata_cnt = db_count("life_spheres_checklist", "chat_id = ? AND status = 'no_data'", (SCOPED_CHAT_ID,))
            log(f"✅ Stage 3 already complete (Gate #2 PASSED · {comp_cnt} with evidence · {nodata_cnt} no_data) — skipping [{fmt_time(t_s)}]")

    if not skip_stage3:
        run_cli(["python3", ".agents/scripts/checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--init"])

        skip_3a = RESUME and START_SUBSTAGE == "3b_synthesize"
        if not skip_3a and RESUME and START_SUBSTAGE != "3a_extract" and is_checkpoint_done(CHAT_ID, SUBJECT_SLUG, "3a_extract"):
            skip_3a = True
            log("▸ Wave 3A Thread-First extraction (`3a_extract`) checkpoint done — skipping")

        if not skip_3a:
            pending_3a = collect_pending_stage3a_threads()
            if pending_3a:
                worker_batches = balanced_chunks(pending_3a, STAGE3A_WORKER_BATCH)
                log(f"▸ Wave 3A: dispatching {len(worker_batches)} parallel Thread-First extractor(s) across {len(pending_3a)} unique thread(s) (~{STAGE3A_WORKER_BATCH}/worker, {STAGE3A_TURN_SIZE}/turn)...")
                await parallel(worker_batches, make_stage3a_extractor)
            else:
                log("▸ Wave 3A: 0 un-audited sphere threads remaining — skipping extraction")
            save_checkpoint(CHAT_ID, SUBJECT_SLUG, "3a_extract")

        pending_spheres_pre = {
            r[0] for r in db_query(
                "SELECT DISTINCT sphere_id FROM life_spheres_checklist WHERE chat_id = ? AND status = 'pending'",
                (SCOPED_CHAT_ID,),
            )
        } if RESUME else {sp[0] for sp in SPHERES}
        if RESUME and MODE != "vextra":
            for letter, slug, _title in SPHERES:
                if letter not in pending_spheres_pre:
                    has_comp = db_count(
                        "life_spheres_checklist",
                        "chat_id = ? AND sphere_id = ? AND status = 'completed'",
                        (SCOPED_CHAT_ID, letter),
                    ) > 0
                    sec_path = SECTIONS_DIR / f"03_{letter.lower()}_{slug}.md"
                    if has_comp and not sec_path.exists():
                        pending_spheres_pre.add(letter)
        target_spheres = [sp for sp in SPHERES if sp[0] in pending_spheres_pre] or SPHERES
        skipped_spheres = [sp[0] for sp in SPHERES if sp not in target_spheres]
        if skipped_spheres:
            log(f"▸ Wave 3B resume: skipping completed sphere(s) {', '.join(skipped_spheres)}")

        # Fast-path: if Stage 1 triage ran and all triaged threads for a sphere were audited in Wave 3A
        # with 0 discovered_facts and 0 completed criteria, resolve all pending criteria as no_data deterministically.
        has_triage_3b = db_query("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='thread_triage';")[0][0] > 0
        if has_triage_3b and db_count("thread_triage", "chat_id = ?", (CHAT_ID,)) > 0:
            has_insp_3b = db_query("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='inspected_threads';")[0][0] > 0
            full_inspected_tids = set()
            if has_insp_3b:
                full_inspected_tids = {
                    r[0] for r in db_query(
                        "SELECT thread_id FROM inspected_threads WHERE chat_id = ? AND coalesce(coverage, 'full') = 'full'",
                        (CHAT_ID,),
                    )
                }
            triaged_by_sphere: Dict[str, set] = {sp[0]: set() for sp in SPHERES}
            tcols_3b = {r[1] for r in db_query("PRAGMA table_info(thread_triage);")}
            if "covered_spheres" in tcols_3b:
                for tid, raw_sph in db_query(
                    "SELECT thread_id, covered_spheres FROM thread_triage WHERE chat_id = ? AND covered_spheres IS NOT NULL AND trim(covered_spheres) != ''",
                    (CHAT_ID,),
                ):
                    for s_let in _parse_sphere_set(raw_sph):
                        if s_let in triaged_by_sphere:
                            triaged_by_sphere[s_let].add(tid)

            remaining_spheres = []
            auto_nodata_spheres = []
            for sp in target_spheres:
                letter = sp[0]
                facts_cnt = db_count("discovered_facts", "chat_id = ? AND upper(coalesce(sphere_id, '')) = ?", (CHAT_ID, letter))
                comp_cnt_sp = db_count("life_spheres_checklist", "chat_id = ? AND sphere_id = ? AND status = 'completed'", (SCOPED_CHAT_ID, letter))
                unaudited_tids = triaged_by_sphere.get(letter, set()) - full_inspected_tids
                if facts_cnt == 0 and comp_cnt_sp == 0 and not unaudited_tids:
                    pending_items = [
                        r[0] for r in db_query(
                            "SELECT item_id FROM life_spheres_checklist WHERE chat_id = ? AND sphere_id = ? AND status = 'pending'",
                            (SCOPED_CHAT_ID, letter),
                        )
                    ]
                    if pending_items:
                        run_cli([
                            "python3", ".agents/scripts/checklist.py", "-C", CHAT_ID, *SUBJ_CLI,
                            "--batch-update", *pending_items, "--set-status", "no_data",
                            "--notes", f"Auto-resolved by Wave 3B fast-path: 0 facts in discovered_facts for Sphere {letter} after full Stage 1 triage + Wave 3A coverage.",
                        ])
                    auto_nodata_spheres.append(letter)
                else:
                    remaining_spheres.append(sp)
            if auto_nodata_spheres:
                log(f"▸ Wave 3B fast-path: auto-resolved empty sphere(s) {', '.join(auto_nodata_spheres)} as no_data (0 facts after full Wave 3A coverage — 0 subagents spawned)")
            target_spheres = remaining_spheres

        if target_spheres:
            log(f"▸ Wave 3B: launching {len(target_spheres)} parallel Life Sphere synthesizer(s) ({', '.join(sp[0] for sp in target_spheres)}) [0 sub-workers]...")
            await parallel(target_spheres, make_sphere_agent)
        else:
            log("▸ Wave 3B: all spheres resolved via fast-path/resume — 0 subagents needed")

        gate2 = run_cli(["python3", ".agents/scripts/checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--check"], check=False)
        if gate2.returncode != 0:
            pending_spheres = {
                r[0] for r in db_query(
                    "SELECT DISTINCT sphere_id FROM life_spheres_checklist WHERE chat_id = ? AND status = 'pending'",
                    (SCOPED_CHAT_ID,),
                )
            }
            log(f"⚠️ Gate #2 retry — incomplete spheres: {', '.join(sorted(pending_spheres))}")
            retry_list = [sp for sp in SPHERES if sp[0] in pending_spheres]
            await parallel(retry_list, make_sphere_agent)
            run_cli(["python3", ".agents/scripts/checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--check"], check=True)
        comp_cnt = db_count("life_spheres_checklist", "chat_id = ? AND status = 'completed'", (SCOPED_CHAT_ID,))
        nodata_cnt = db_count("life_spheres_checklist", "chat_id = ? AND status = 'no_data'", (SCOPED_CHAT_ID,))
        log(f"✅ Gate #2 PASSED · {comp_cnt + nodata_cnt}/{TOTAL_SPHERE_CRITERIA} criteria ({comp_cnt} with evidence · {nodata_cnt} no_data) · {db_count('discovered_facts', 'chat_id = ?', (CHAT_ID,))} total facts [{fmt_time(t_s)}]")

        log("▸ Refreshing Subject Master Brief (post-Stage 3 synthesis via scaledown/summarize)...")
        sb3 = run_cli(
            ["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, *SUBJ_CLI, "--refresh-subject-brief", "--stage", "post_stage3", "--brief-mode", "profiling"],
            check=False,
        )
        log(sb3.stdout.strip().splitlines()[-1] if sb3.returncode == 0 and sb3.stdout.strip() else "⚠️ Subject Master Brief post_stage3 refresh skipped/non-zero")

    # =============================================================================
    # STAGE 4: THREAD DELTA AUDIT & EVIDENCE CURATION
    # =============================================================================
    t_s = time.monotonic()
    phase("🔎 Stage 4 · Thread Delta Audit & Evidence Curation")
    skip_stage4 = False
    if RESUME and START_STAGE > 4:
        skip_stage4 = True
        log(f"▸ Stage 4 skipped (start_stage={START_STAGE}) [{fmt_time(t_s)}]")
    elif RESUME and db_count("thread_audit_checklist", "chat_id = ?", (SCOPED_CHAT_ID,)) > 0:
        gate3_pre = run_cli(["python3", ".agents/scripts/thread_checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--check"], check=False)
        if gate3_pre.returncode == 0:
            skip_stage4 = True
            total_delta = db_count("thread_audit_checklist", "chat_id = ?", (SCOPED_CHAT_ID,))
            log(f"✅ Stage 4 already complete (Gate #3 PASSED · {total_delta} delta thread(s)) — skipping [{fmt_time(t_s)}]")

    if not skip_stage4:
        run_cli(["python3", ".agents/scripts/thread_checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--init"])
        stage4_order = ("4a_triage", "4b_forensic", "4c_curate")
        s4_sub = START_SUBSTAGE if START_SUBSTAGE in stage4_order else ""
        skip_s4_triage = RESUME and (
            not substage_at_or_after(s4_sub, "4a_triage", stage4_order)
            or (s4_sub != "4a_triage" and is_checkpoint_done(CHAT_ID, SUBJECT_SLUG, "4a_triage"))
        )
        if skip_s4_triage:
            log("▸ System-1 delta triage (`4a_triage`) already done — skipping")
        else:
            log("▸ Running System-1 delta triage (`--auto-triage-delta`)...")
            run_cli(["python3", ".agents/scripts/thread_checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--auto-triage-delta"])
            save_checkpoint(CHAT_ID, SUBJECT_SLUG, "4a_triage")

        novel_threads = [
            r[0] for r in db_query(
                "SELECT thread_id FROM thread_audit_checklist WHERE chat_id = ? "
                "AND status NOT IN ('completed', 'redundant', 'resolved', 'skipped') ORDER BY salience_score DESC",
                (SCOPED_CHAT_ID,),
            )
        ]
        total_delta = db_count("thread_audit_checklist", "chat_id = ?", (SCOPED_CHAT_ID,))
        log(f"▸ Delta triage: {total_delta - len(novel_threads)}/{total_delta} corroborating · {len(novel_threads)} novel thread(s) for forensic deep dive")

        if novel_threads and s4_sub != "4c_curate":
            # Intentional exception to 10-20 batching: <=10 threads per forensic-thread-investigator
            novel_batches = chunked(novel_threads, 10)
            log(f"▸ Dispatching {len(novel_batches)} forensic batch(es) (<=10 threads/worker)...")

            def make_forensic_agent(batch_tids: List[str]):
                prompt = (
                    f"Audit assigned novel threads for chat `{CHAT_ID}` (Subject: `{SUBJECT}`): {batch_tids}\n"
                    "Use `-ts <tid> --anomaly` / `--around <id> -n 5` (escalate to `-t` only if needed), "
                    f"run adversarial anomaly post-check, persist atomic facts (`--record-facts-batch{SUBJ_CLI_STR}`), "
                    "stage any unmapped third parties (`--stage-entity`), and update `thread_checklist.py`.\n"
                    "Return compact JSON receipt."
                )
                return tracked_agent("stage4", prompt, RECEIPT_SCHEMA, role=f"Forensic Thread Audit ({len(batch_tids)} threads)", type_name="forensic-thread-investigator")

            await run_batched(novel_batches, make_forensic_agent)

        if novel_threads and not (RESUME and s4_sub != "4c_curate" and is_checkpoint_done(CHAT_ID, SUBJECT_SLUG, "4c_curate")):
            log("▸ Running Evidence Curator (routing + custom section check)...")

            await tracked_agent(
                "stage4",
                f"Curate and route Stage 4 evidence for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
                "Run `--auto-triage-evidence` / `--route-evidence`, propose dynamic custom sections (`--propose-custom-section`) "
                "only for truly novel cross-cutting themes, and run `--scan-custom-sections-system1` if proposed. Return JSON receipt.",
                RECEIPT_SCHEMA,
                role="Evidence Curator",
                type_name="evidence-curator",
            )
            save_checkpoint(CHAT_ID, SUBJECT_SLUG, "4c_curate")

        run_cli(["python3", ".agents/scripts/thread_checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--check"], check=True)
        log(f"✅ Gate #3 PASSED · all {total_delta} delta thread(s) resolved [{fmt_time(t_s)}]")

    # =============================================================================
    # STAGE 5: LATE-DISCOVERY, POST-STAGE-4 DEEP PROFILING & TRIPLE HARD-STOP GATE
    # =============================================================================
    t_s = time.monotonic()
    phase("🛡️ Stage 5 · Late-Discovery, Salience Deep Profiling & Triple Gate")
    s5_sub = START_SUBSTAGE if START_SUBSTAGE in STAGE5_SUBSTAGES else ""

    # 5a: Late-Discovery Reconciliation + Entity Salience Gate
    qualified_s5: List[str] = []
    skip_5a = RESUME and (
        not substage_at_or_after(s5_sub, "5a_late_reconcile", STAGE5_SUBSTAGES)
        or (s5_sub != "5a_late_reconcile" and is_checkpoint_done(CHAT_ID, SUBJECT_SLUG, "5a_late_reconcile"))
    )
    if skip_5a:
        cp_5a = get_checkpoint(CHAT_ID, SUBJECT_SLUG, "5a_late_reconcile")
        if cp_5a and isinstance(cp_5a.get("payload"), dict):
            qualified_s5 = cp_5a["payload"].get("qualified_entities", [])
        log(f"▸ Stage 5A (`5a_late_reconcile`) checkpoint done · {len(qualified_s5)} qualified entity/entities")
    else:
        late_pending = db_count("staging_entities", "chat_id = ? AND status = 'pending'", (CHAT_ID,))
        pending_dup_flags = db_count("entity_duplicate_flags", "chat_id = ? AND status = 'pending'", (CHAT_ID,))
        if late_pending > 1:
            run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--consolidate-pending-duplicates", "--json"], check=False)
        dup_block = ""
        if pending_dup_flags > 0:
            dup_res = run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--pending-duplicate-flags", "--json"], check=False)
            dup_json = dup_res.stdout[dup_res.stdout.index("{"):] if (dup_res.returncode == 0 and "{" in dup_res.stdout) else "{}"
            dup_block = (
                f"\n- PENDING SUSPECTED DUPLICATE FLAGS ({pending_dup_flags}):\n{dup_json[:6000]}\n"
                "  Resolve EVERY flag BEFORE selecting `qualified_entities`: `--merge-registered-entity \"<Source>\" --into-entity \"<Target>\" --reason \"<proof>\"` "
                "or `--record-distinct-pair \"<A>\" \"<B>\" --reason \"<proof>\"`.\n"
            )
        sal_res = run_cli(
            ["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--entity-salience-report", *SUBJ_CLI, "--json"],
            check=False,
        )
        sal_summary = sal_res.stdout[sal_res.stdout.index("{"):] if (sal_res.returncode == 0 and "{" in sal_res.stdout) else "{}"
        s5_prompt = (
            f"Execute Stage 5 Late-Discovery, Duplicate Flag Resolution & Entity Salience Gate for chat `{CHAT_ID}` (Subject: `{SUBJECT}`).\n"
            f"1. Pending late-staged entities count: {late_pending}. If >0, inspect `--pending-entities` and resolve via `--resolve-entities-batch`.\n"
            f"{dup_block}"
            f"2. Review this deterministic post-Stage-4 SQLite Entity Salience Scorecard (top 30 candidates):\n{sal_summary[:12000]}\n"
            "3. Select `qualified_entities` (canonical names only, HARD CAP: AT MOST 20 most important entities; select fewer if fewer are genuinely important) "
            "for Deep Profiling ONLY for genuinely important Subject-circle/mutual figures "
            "(core family/caregivers, key romantic figures, or entities with `>=4` facts/threads or `>=2` hot conflict/trauma/authority threads).\n"
            "Do NOT include `circle == 'interlocutor'` or marginal/anecdotal figures. Return JSON matching schema."
        )
        rec_s5 = await tracked_agent("stage5", s5_prompt, STAGE5_RECONCILER_SCHEMA, role="Entity Reconciler (Stage 5 Salience Gate)", type_name="entity-reconciler")
        qualified_s5 = (rec_s5.get("qualified_entities") or [])[:20]
        if rec_s5.get("approved", 0) > 0:
            log(f"🔔 Late-Discovery approved +{rec_s5['approved']} entity/entities — running incremental identifier disambiguation...")
            run_cli_streaming(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--disambiguate-identifiers", "--json"], check=False)
            await run_system2_disambiguation("stage5")
        save_checkpoint(CHAT_ID, SUBJECT_SLUG, "5a_late_reconcile", payload={"qualified_entities": qualified_s5})
        log(f"⚖️ Stage 5A: late +{rec_s5['approved']} approved · {len(qualified_s5)} qualified for Deep Profiling")

    # 5b: DB-First + Residual Unaudited Threads Deep Profiling
    skip_5b = RESUME and (
        not substage_at_or_after(s5_sub, "5b_deep_profile", STAGE5_SUBSTAGES)
        or (s5_sub != "5b_deep_profile" and is_checkpoint_done(CHAT_ID, SUBJECT_SLUG, "5b_deep_profile"))
    )
    if not skip_5b and qualified_s5:
        plan_res = run_cli(
            [
                "python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID,
                "--plan-deep-profile-batches", "--qualified-entities", json.dumps(qualified_s5, ensure_ascii=False),
                *SUBJ_CLI, "--json",
            ],
            check=False,
        )
        s5_batches: List[Dict[str, Any]] = []
        if plan_res.returncode == 0 and "{" in plan_res.stdout:
            try:
                s5_batches = json.loads(plan_res.stdout[plan_res.stdout.index("{"):]).get("batches", [])
            except (ValueError, KeyError):
                s5_batches = []
        pending_s5_batches = [
            b for b in s5_batches
            if not (RESUME and is_checkpoint_done(CHAT_ID, SUBJECT_SLUG, f"5b_batch:{b['batch_name']}"))
        ]
        if pending_s5_batches:
            log(f"▸ Stage 5B: dispatching {len(pending_s5_batches)} DB-First/residual deep profiler(s)...")

            async def run_s5_profiler(batch: Dict[str, Any]):
                res = await make_profiler_agent(batch)
                save_checkpoint(
                    CHAT_ID,
                    SUBJECT_SLUG,
                    f"5b_batch:{batch['batch_name']}",
                    payload={"suspected_duplicates": res.get("suspected_duplicates", []) if isinstance(res, dict) else []},
                )
                return res

            s5_results = await run_batched(pending_s5_batches, run_s5_profiler)
            suspected_dups = [
                dup for r in s5_results if isinstance(r, dict)
                for dup in (r.get("suspected_duplicates") or [])
            ]
            if suspected_dups:
                log(f"⚠️ Stage 5B reported {len(suspected_dups)} suspected duplicate(s) — running `post_phase_b_dedup`...")
                await tracked_agent(
                    "stage5_dedup",
                    f"Execute `post_phase_b_dedup` for chat `{CHAT_ID}`.\nSuspected duplicates:\n{json.dumps(suspected_dups, ensure_ascii=False)}\n"
                    "Merge confirmed duplicates via `--merge-registered-entity` or record distinct pairs.",
                    STAGE2_RECONCILER_SCHEMA,
                    role="Entity Reconciler (Stage 5 Dedup)",
                    type_name="entity-reconciler",
                )
        save_checkpoint(CHAT_ID, SUBJECT_SLUG, "5b_deep_profile")
    elif not qualified_s5:
        log("▸ Stage 5B: 0 qualified entities for deep profiling — skipping")

    run_cli(["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, "--check-watchdog-gate"], check=True)
    run_cli(["python3", ".agents/scripts/checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--check"], check=True)
    run_cli(["python3", ".agents/scripts/thread_checklist.py", "-C", CHAT_ID, *SUBJ_CLI, "--check"], check=True)
    save_checkpoint(CHAT_ID, SUBJECT_SLUG, "5_gates")

    custom_sections = []
    try:
        custom_sections = [
            {"title": r[0], "filename": r[1], "rationale": r[2]}
            for r in db_query(
                "SELECT section_title, target_filename, rationale FROM custom_report_sections "
                "WHERE chat_id = ? AND status IN ('approved', 'pending')",
                (SCOPED_CHAT_ID,),
            )
        ]
    except sqlite3.OperationalError:
        custom_sections = []
    log(f"✅ Triple Hard-Stop Gate PASSED (Watchdog ✅ · Spheres ✅ · Delta ✅) · custom sections: {len(custom_sections)} [{fmt_time(t_s)}]")

    log("▸ Refreshing Subject Master Brief (pre-Stage 6 synthesis via scaledown/summarize)...")
    sb6 = run_cli(
        ["python3", ".agents/scripts/query_chat.py", "-C", CHAT_ID, *SUBJ_CLI, "--refresh-subject-brief", "--stage", "pre_stage6", "--brief-mode", "profiling"],
        check=False,
    )
    log(sb6.stdout.strip().splitlines()[-1] if sb6.returncode == 0 and sb6.stdout.strip() else "⚠️ Subject Master Brief pre_stage6 refresh skipped/non-zero")

# =============================================================================
# STAGE 6: MODULAR CHAPTER DRAFTING, SELF-HEALING AUDIT & ASSEMBLY
# =============================================================================
if MODE == "vextra":
    ent_cnt = db_count("chat_entities", "chat_id = ?", (CHAT_ID,))
    fact_cnt = db_count("discovered_facts", "chat_id = ?", (CHAT_ID,))
    comp_cnt = db_count("life_spheres_checklist", "chat_id = ? AND status = 'completed'", (SCOPED_CHAT_ID,))
    log(f"🏁 VEXTRA DONE · `{CHAT_ID}` ({SUBJECT}) · {ent_cnt} entities · {fact_cnt} facts · {comp_cnt} completed sphere items · total time: {fmt_time(PIPELINE_START)}")
    print(json.dumps({
        "mode": "vextra",
        "chat_id": CHAT_ID,
        "subject": SUBJECT,
        "entities_registered": ent_cnt,
        "facts_recorded": fact_cnt,
        "completed_sphere_items": comp_cnt,
        "ready_for_atena": True,
    }, indent=2, ensure_ascii=False))
else:
    if MODE == "atena":
        t_s = time.monotonic()
        phase(f"🦉 Atena Pre-Synthesis · Gate Verification & Cross-Chat Consolidation ({len(SUBJECT_CHATS)} chat(s))")
        for cid in SUBJECT_CHATS:
            s_cli = ["--subject", SUBJECT] if SUBJECT and SUBJECT.strip() else []
            run_cli(["python3", ".agents/scripts/query_chat.py", "-C", cid, "--check-watchdog-gate"], check=True)
            run_cli(["python3", ".agents/scripts/checklist.py", "-C", cid, *s_cli, "--check"], check=True)
            run_cli(["python3", ".agents/scripts/thread_checklist.py", "-C", cid, *s_cli, "--check"], check=True)
        log(f"✅ All investigative gates verified across {len(SUBJECT_CHATS)} chat(s)")

        if MULTI_CHAT:
            log("▸ Multi-chat detected — running cross-chat entity reconciliation (`entity-reconciler`)...")
            await tracked_agent(
                "atena_reconcile",
                f"Execute Cross-Chat Subject Entity Reconciliation for Subject `{SUBJECT}` across chats {SUBJECT_CHATS}.\n"
                f"1. Run `python3 .agents/scripts/query_chat.py -C all --subject \"{SUBJECT}\" --entity-briefs --json`.\n"
                "2. Identify duplicate third-party entities appearing across multiple chats (same person, different chat_id/entity_id).\n"
                "3. Persist merges via `python3 .agents/scripts/query_chat.py -C all --subject \"" + SUBJECT + "\" --merge-subject-entities '[{\"canonical_chat_id\":\"...\",\"canonical_entity_id\":\"...\",\"merged_chat_id\":\"...\",\"merged_entity_id\":\"...\",\"reason\":\"...\"}]'` (skip if zero duplicates).\n"
                "Return compact JSON receipt.",
                RECEIPT_SCHEMA,
                role=f"Cross-Chat Entity Reconciler ({SUBJECT})",
                type_name="entity-reconciler",
            )
            log("▸ Refreshing unified Subject Master Brief across all subject chats...")
            sb_all = run_cli(
                ["python3", ".agents/scripts/query_chat.py", "-C", "all", *SUBJ_CLI, "--refresh-subject-brief", "--stage", "pre_stage6", "--brief-mode", "profiling"],
                check=False,
            )
            log(sb_all.stdout.strip().splitlines()[-1] if sb_all.returncode == 0 and sb_all.stdout.strip() else "⚠️ Unified Subject Master Brief refresh skipped/non-zero")

        custom_sections = []
        try:
            for cid in SUBJECT_CHATS:
                sc_cid = f"{cid}::{SUBJECT_SLUG}" if SUBJECT_SLUG else cid
                for r in db_query(
                    "SELECT section_title, target_filename, rationale FROM custom_report_sections "
                    "WHERE chat_id = ? AND status IN ('approved', 'pending')",
                    (sc_cid,),
                ):
                    if not any(x["filename"] == r[1] for x in custom_sections):
                        custom_sections.append({"title": r[0], "filename": r[1], "rationale": r[2]})
        except sqlite3.OperationalError:
            custom_sections = []

    t_s = time.monotonic()
    phase("📝 Stage 6 · Chapter Drafting, Epistemic Audit & Final Assembly")
    CHAPTER_SPECS = [
        ("02_a_timeline.md", "Chapter 2.1 — Chronologiczna Oś Czasu (single unified chronological bullet list grouped by years/phases with [#ID | YYYY-MM-DD] anchors; NO OCEAN)", True),
        ("02_b_cast.md", "Chapter 2.2 — Obsada Postaci (Participants + Stage 5 Deep-Profiled Subject-circle/mutual entities ONLY; skip `[circle:interlocutor]` and non-deep-profiled minor figures; atomic `cast_table.py --commit-batch '<JSON>' --strict-coverage -o reports/.../02_b_cast.md`; never hand-write Markdown table)", False),
        ("04_attachment_ocean.md", "Chapter 4 — Profil Psychologiczny: Styl Przywiązania i Wielka Piątka OCEAN (ONLY chapter analyzing Big Five O/C/E/A/N — 1 cohesive subsection per trait + Attachment + Triangulation)", True),
        ("05_reliability_and_defenses.md", "Chapter 5 — Mechanizmy Obronne, Ślepe Plamki i Wiarygodność Deklaracji (reliability index table, blind spots, unspoken core need, defusing distortions; NO OCEAN)", True),
        ("06_tactical_playbook.md", "Chapter 6 — Praktyczny Playbook Komunikacyjny (tables and actionable lists ONLY: triggers, early warnings, de-escalation, Do's & Don'ts, boundaries; NO long essays, NO OCEAN)", True),
    ]
    if MODE == "atena":
        for letter, slug, title in SPHERES:
            sfname = f"03_{letter.lower()}_{slug}.md"
            if (SECTIONS_DIR / sfname).exists():
                continue
            has_comp = any(
                db_count(
                    "life_spheres_checklist",
                    "chat_id = ? AND sphere_id = ? AND status = 'completed'",
                    (f"{cid}::{SUBJECT_SLUG}" if SUBJECT_SLUG else cid, letter),
                ) > 0
                for cid in SUBJECT_CHATS
            )
            has_facts = any(
                db_count(
                    "discovered_facts",
                    "chat_id = ? AND upper(coalesce(sphere_id, '')) = ? AND lower(coalesce(subject, '')) = lower(?)",
                    (cid, letter, SUBJECT),
                ) > 0
                for cid in SUBJECT_CHATS
            )
            if has_comp or has_facts:
                CHAPTER_SPECS.append((
                    sfname,
                    f"Chapter 3 ({letter}) — {title}: synthesize from accumulated SQLite facts and sphere conclusions (`checklist.py -C {STAGE6_CHAT_ARG}{SUBJ_CLI_STR} --conclusions --sphere {letter}`); omit no_data items.",
                    True,
                ))
    for cs in custom_sections:
        CHAPTER_SPECS.append((cs["filename"], f"Custom Section — {cs['title']}: {cs['rationale']}", True))

    anchor_rule = (
        f"- MULTI-CHAT ANCHOR FORMAT: cite quotes with exact `[<ChatLabel> #<msg_id> | YYYY-MM-DD]` as shown in `--export-facts`; inspect cast via `cast_table.py -C {STAGE6_CHAT_ARG}{SUBJ_CLI_STR} --list`."
        if MULTI_CHAT
        else f"- ANCHOR FORMAT: `[#<msg_id> | YYYY-MM-DD]`; inspect cast via `cast_table.py -C {STAGE6_CHAT_ARG}{SUBJ_CLI_STR} --list`."
    )

    async def draft_and_audit_chapter(spec: Tuple[str, str, bool], extra_context: str = "") -> Dict[str, Any]:
        fname, desc, run_audit = spec
        out_path = f"{SECTIONS_DIR}/{fname}"
        if RESUME and Path(out_path).exists() and Path(out_path).stat().st_size > 0:
            eqa_pre = run_cli(["python3", ".agents/scripts/editorial_qa.py", "-f", out_path, "--strict", "--json"], check=False)
            aud_pre = (
                run_cli(
                    ["python3", ".agents/scripts/audit_epistemic.py", "-f", out_path, "--db", str(DB_PATH), "-C", STAGE6_CHAT_ARG, "--strict", "--json"],
                    check=False,
                )
                if run_audit
                else None
            )
            if eqa_pre.returncode == 0 and (aud_pre is None or aud_pre.returncode == 0):
                log(f"✅ `{fname}` already drafted & passed QA/audit — skipping")
                return {"file": out_path, "status": "skipped_existing", "blockers": ""}
        drafter_role = f"Chapter Drafter - {fname}"
        drafter = agent(role=drafter_role, type_name="chapter-drafter")
        if fname == "02_b_cast.md":
            eligible_ids: List[str] = []
            miss_res = run_cli(
                ["python3", ".agents/scripts/cast_table.py", "-C", STAGE6_CHAT_ARG, *SUBJ_CLI, "--missing", "--json"],
                check=False,
            )
            if miss_res.returncode == 0 and miss_res.stdout.strip():
                try:
                    eligible_ids.extend(
                        m["entity_id"] for m in json.loads(miss_res.stdout).get("missing", []) if m.get("entity_id")
                    )
                except ValueError:
                    pass
            list_res = run_cli(
                ["python3", ".agents/scripts/cast_table.py", "-C", STAGE6_CHAT_ARG, *SUBJ_CLI, "--list", "--json"],
                check=False,
            )
            if list_res.returncode == 0 and list_res.stdout.strip():
                try:
                    for row in json.loads(list_res.stdout).get("rows", []):
                        if row.get("entity_id") and row["entity_id"] not in eligible_ids:
                            eligible_ids.append(row["entity_id"])
                except ValueError:
                    pass
            brief_cmd = ["python3", ".agents/scripts/query_chat.py", "-C", STAGE6_CHAT_ARG, *SUBJ_CLI, "--entity-briefs"]
            if eligible_ids:
                brief_cmd.extend(["--ids", ",".join(eligible_ids)])
            briefs_res = run_cli(brief_cmd, check=False)
            pre_briefs = briefs_res.stdout.strip() if briefs_res.returncode == 0 else ""
            cast_prompt = (
                f"Draft `{out_path}` for chat `{STAGE6_CHAT_ARG}` (Subject: `{SUBJECT}`).\n"
                f"SCOPE: {desc}\n"
                f"{anchor_rule}\n"
                "PRE-INJECTED ELIGIBLE ENTITY BRIEFS (Participants + Stage 5 Deep-Profiled Subject-circle/mutual entities ONLY; `[circle:interlocutor]` & non-deep-profiled entities excluded):\n"
                f"{pre_briefs[:12000]}\n\n"
                "ATOMIC COMMIT WORKFLOW (1 COMMAND — DO NOT RUN `--help`, `--list`, `--missing`, `--entity-briefs`, `--export-facts`, `audit_epistemic.py`, `editorial_qa.py`, or `read_file`):\n"
                "1. Build a JSON array matching this exact 5-field schema per entity:\n"
                '   `[{"entity_id": "<id>", "display_name": "<Name>", "role_pl": "<Polish role>", "status_text": "<verified facts with [#ID | YYYY-MM-DD]>", "motifs_text": "<relational dynamics>", "msg_ids": [123, 456]}]`\n'
                "2. Execute this single atomic command (upserts + SQLite/System-1 verifies + renders markdown):\n"
                f"   `python3 .agents/scripts/cast_table.py -C {STAGE6_CHAT_ARG}{SUBJ_CLI_STR} --commit-batch '<JSON>' --strict-coverage -o {out_path}`\n"
                "3. Only if `--commit-batch` fails (e.g. `Interlocutor-Circle-Only`), fix/delete (`--delete --entity-id <id>`) and re-run `--verify` + `--render --strict-coverage -o "
                f"{out_path}`.\n"
                "Return JSON receipt."
            )
            res = await drafter(with_feedback_prompt(cast_prompt), with_feedback_schema(RECEIPT_SCHEMA))
        else:
            plan_res = run_cli(
                ["python3", ".agents/scripts/plan_chapter_draft.py", "-C", STAGE6_CHAT_ARG, *SUBJ_CLI, "--chapter", fname, "--json"],
                check=False,
            )
            plan_json = plan_res.stdout.strip() if plan_res.returncode == 0 and plan_res.stdout.strip() else "{}"
            try:
                plan_obj = json.loads(plan_json)
            except ValueError:
                plan_obj = {}

            if plan_obj.get("mode") == "TARGETED_INDEX_WITH_TOC":
                log(
                    f"📚 `{fname}`: {plan_obj.get('total_groups', 0)} groups -> "
                    f"Targeted Top-{plan_obj.get('selected_groups_count', 0)} + Global TOC "
                    f"({plan_obj.get('toc_clusters_count', 0)} clusters, 0 reducers)"
                )

            ocean_rule = (
                "- OCEAN & ATTACHMENT ALLOWED HERE ONLY: analyze Attachment Style + all 5 Big Five (OCEAN) dimensions cleanly (1 subsection per trait)."
                if fname == "04_attachment_ocean.md"
                else "- HARD OCEAN & ATTACHMENT ISOLATION: !FORBID Big Five / OCEAN terminology AND clinical Attachment Theory labels (`styl przywiązania`, `Fearful-Avoidant`, `Dismissive-Avoidant`, `lękowo-unikający`, `Bowlby`, `Ainsworth`) except a 1-row summary inside the Case File Header table in `01_dossier.md`. Describe concrete behaviors instead."
            )

            res = await drafter(
                with_feedback_prompt(
                    f"Draft `{out_path}` for chat `{STAGE6_CHAT_ARG}` (Subject: `{SUBJECT}`).\n"
                    f"SCOPE: {desc}\n"
                    f"PRE-COMPUTED DRAFTING PLAN (from `plan_chapter_draft.py` — do NOT re-run planner):\n{plan_json}\n"
                    "STRICT RULES:\n"
                    f"- If `mode == INDEX_SINGLE_PASS`: read `index_file` (100% of groups, ranked for this chapter) + `--subject-brief` + `--entity-briefs` (and `checklist.py -C {STAGE6_CHAT_ARG}{SUBJ_CLI_STR} --conclusions` for sphere/cross-sphere baseline), then zoom in on needed `fact_id`s via `--export-facts --fact-ids ...` and draft in 1 coherent pass.\n"
                    f"- If `mode == TARGETED_INDEX_WITH_TOC`: read `index_file` (Top-K chapter-targeted groups) + `toc_file` (Global Cluster TOC of all remaining groups) + `--subject-brief` + `--entity-briefs` + `checklist.py -C {STAGE6_CHAT_ARG}{SUBJ_CLI_STR} --conclusions`; drill down on demand into any cluster or cross-sphere topic via `--search-facts \"<query>\" --limit 25` or `--export-facts --fact-ids ...` and draft in 1 coherent pass.\n"
                    f"{anchor_rule}\n"
                    f"{ocean_rule}\n"
                    "- Polish 3-part rhythm (`#### 📌 Teza` -> `#### 🧠 Omówienie` -> `#### 🔍 Cytaty`, NO `Key Takeaway`) for analytical chapters; tables/lists for `06_tactical_playbook.md` and Reliability Index. Zero shard artifacts (`(Część A)`, `Part B:`), zero English boilerplate headings, zero pop-psychology, zero placeholders. Repeated `#ID` quotes are allowed when substantively relevant. Return JSON receipt."
                    + (f"\n{extra_context}" if extra_context else "")
                ),
                with_feedback_schema(RECEIPT_SCHEMA),
            )
        record_agent_feedback("stage6", drafter_role, res)
        if Path(out_path).exists():
            eqa = run_cli(
                ["python3", ".agents/scripts/editorial_qa.py", "-f", out_path, "--strict", "--json"],
                check=False,
            )
            aud = (
                run_cli(
                    ["python3", ".agents/scripts/audit_epistemic.py", "-f", out_path, "--db", str(DB_PATH), "-C", STAGE6_CHAT_ARG, "--strict", "--json"],
                    check=False,
                )
                if run_audit
                else None
            )
            ep_fail = aud is not None and aud.returncode != 0
            qa_fail = eqa.returncode != 0
            if ep_fail or qa_fail:
                reasons = []
                if ep_fail:
                    reasons.append(f"EPISTEMIC AUDIT:\n{aud.stdout[-2000:]}")
                if qa_fail:
                    reasons.append(f"EDITORIAL QA:\n{eqa.stdout[-1500:]}")
                log(f"⚠️ Audit/QA flagged `{fname}` — sending targeted fix turn to drafter...")
                res = await drafter(
                    with_feedback_prompt(
                        f"Automated checks flagged issues in `{out_path}`:\n"
                        + "\n\n".join(reasons)
                        + f"\nFix every flagged issue in `{out_path}` while keeping verified SQLite anchors. Return JSON receipt."
                    ),
                    with_feedback_schema(RECEIPT_SCHEMA),
                )
                record_agent_feedback("stage6_retry", drafter_role, res)
                log(f"🔧 `{fname}` revised after Audit/QA")
            elif run_audit:
                log(f"✅ `{fname}` passed epistemic & editorial QA cleanly")
            else:
                log(f"✅ `{fname}` passed editorial QA cleanly")
        del drafter
        return {"file": out_path, **res}

    portrait_path = SECTIONS_DIR / "08_portrait_prompt.md"
    if RESUME and portrait_path.exists() and portrait_path.stat().st_size > 0:
        log("✅ `08_portrait_prompt.md` already exists — skipping")
        portrait_task = None
    else:
        portrait_task = tracked_agent(
            "stage6",
            f"Generate `{SECTIONS_DIR}/08_portrait_prompt.md` for chat `{STAGE6_CHAT_ARG}` (Subject: `{SUBJECT}`) "
            f"using `portrait_context.py -C {STAGE6_CHAT_ARG}{SUBJ_CLI_STR} --sections-dir {SECTIONS_DIR}` and an English painterly image-generation prompt. Return JSON receipt.",
            RECEIPT_SCHEMA,
            role="Symbolic Portrait Prompter",
            type_name="portrait-prompter",
        )

    log(f"▸ Drafting {len(CHAPTER_SPECS)} chapter(s){' + portrait prompt' if portrait_task else ''} in parallel...")
    draft_results = await parallel(CHAPTER_SPECS, draft_and_audit_chapter)
    portrait_res = await portrait_task if portrait_task else {"status": "skipped_existing", "blockers": ""}

    any_chapter_drafted = any(r.get("status") != "skipped_existing" for r in draft_results)
    matrix_path = SECTIONS_DIR / "07_matrix.md"
    dossier_path = SECTIONS_DIR / "01_dossier.md"
    skip_editor = False
    if (
        RESUME
        and START_SUBSTAGE != "6_matrix"
        and not any_chapter_drafted
        and matrix_path.exists() and matrix_path.stat().st_size > 0
        and dossier_path.exists() and dossier_path.stat().st_size > 0
    ):
        eqa_ed = run_cli(["python3", ".agents/scripts/editorial_qa.py", "-f", str(dossier_path), "-f", str(matrix_path), "--strict", "--json"], check=False)
        aud_dos = run_cli(["python3", ".agents/scripts/audit_epistemic.py", "-f", str(dossier_path), "--db", str(DB_PATH), "-C", STAGE6_CHAT_ARG, "--strict", "--json"], check=False)
        aud_mat = run_cli(["python3", ".agents/scripts/audit_epistemic.py", "-f", str(matrix_path), "--db", str(DB_PATH), "-C", STAGE6_CHAT_ARG, "--strict", "--json"], check=False)
        if eqa_ed.returncode == 0 and aud_dos.returncode == 0 and aud_mat.returncode == 0:
            log("✅ `07_matrix.md` & `01_dossier.md` already exist & passed QA/audit — skipping Dossier Editor")
            skip_editor = True
            editor_res = {
                "dossier_file": str(dossier_path),
                "matrix_file": str(matrix_path),
                "qa_passed": True,
                "fixes_made": [],
                "attachment_style": "see 07_matrix.md",
                "ocean_summary": "see 07_matrix.md",
                "core_thesis": "see 07_matrix.md",
            }

    if not skip_editor:
        log("▸ Running Dossier Editor (synthesizing `07_matrix.md` + `01_dossier.md` from SQLite & `04_attachment_ocean.md`)...")
        stats_parts: List[str] = []
        for cid in SUBJECT_CHATS[:4]:
            st_res = run_cli(["python3", ".agents/scripts/query_chat.py", "-C", cid, "--stats"], check=False)
            if st_res.returncode == 0 and st_res.stdout.strip():
                stats_parts.append(f"[{cid}]\n{st_res.stdout.strip()[:1500]}")
        sb_res = run_cli(["python3", ".agents/scripts/query_chat.py", "-C", STAGE6_CHAT_ARG, *SUBJ_CLI, "--subject-brief"], check=False)
        sb_text = sb_res.stdout.strip()[:4500] if sb_res.returncode == 0 else ""
        ocean_path = SECTIONS_DIR / "04_attachment_ocean.md"
        ocean_snippet = ""
        if ocean_path.exists():
            ocean_lines = ocean_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            ocean_snippet = "\n".join(ocean_lines[:90])[:4000]

        editor_role = "Dossier Editor (Matrix + Dossier)"
        editor = agent(role=editor_role, type_name="dossier-editor")
        editor_res = await editor(
            with_feedback_prompt(
                f"Synthesize BOTH `{matrix_path}` (Ch. 7) AND `{dossier_path}` (Ch. 1) in one pass for chat `{STAGE6_CHAT_ARG}` (Subject: `{SUBJECT}`).\n"
                f"{anchor_rule}\n"
                "PRE-INJECTED BASELINES (do NOT re-run `--stats` or `--subject-brief`):\n"
                f"--- STATS ---\n{chr(10).join(stats_parts)}\n"
                f"--- SUBJECT BRIEF ---\n{sb_text}\n"
                f"--- 04_attachment_ocean.md (opening lines) ---\n{ocean_snippet}\n\n"
                f"Run `--entity-briefs` and `checklist.py -C {STAGE6_CHAT_ARG}{SUBJ_CLI_STR} --conclusions` (and read `04_attachment_ocean.md` summary table if needed), "
                "then write `07_matrix.md` and `01_dossier.md` with identical OCEAN/Attachment baselines (NO block quotes in 1.2). "
                "Do NOT read full chapters. Return structured JSON."
            ),
            with_feedback_schema(EDITOR_SCHEMA),
        )
        record_agent_feedback("stage6", editor_role, editor_res)

        editor_check_files = [
            ("01_dossier.md", dossier_path),
            ("07_matrix.md", matrix_path),
        ]
        ed_reasons: List[str] = []
        for ef_name, ef_path in editor_check_files:
            if not ef_path.exists():
                ed_reasons.append(f"MISSING FILE: `{ef_path}` was not written.")
                continue
            eqa_ef = run_cli(["python3", ".agents/scripts/editorial_qa.py", "-f", str(ef_path), "--strict", "--json"], check=False)
            aud_ef = run_cli(
                ["python3", ".agents/scripts/audit_epistemic.py", "-f", str(ef_path), "--db", str(DB_PATH), "-C", STAGE6_CHAT_ARG, "--strict", "--json"],
                check=False,
            )
            if aud_ef.returncode != 0:
                ed_reasons.append(f"EPISTEMIC AUDIT ({ef_name}):\n{aud_ef.stdout[-1500:]}")
            if eqa_ef.returncode != 0:
                ed_reasons.append(f"EDITORIAL QA ({ef_name}):\n{eqa_ef.stdout[-1000:]}")
        if ed_reasons:
            log("⚠️ Audit/QA flagged `01_dossier.md` / `07_matrix.md` — sending targeted fix turn to Dossier Editor...")
            editor_res = await editor(
                with_feedback_prompt(
                    "Automated checks flagged issues in `01_dossier.md` / `07_matrix.md`:\n"
                    + "\n\n".join(ed_reasons)
                    + "\nFix every flagged issue while keeping verified SQLite anchors and identical OCEAN/Attachment baselines. Return structured JSON."
                ),
                with_feedback_schema(EDITOR_SCHEMA),
            )
            record_agent_feedback("stage6_retry", editor_role, editor_res)
            log("🔧 `01_dossier.md` / `07_matrix.md` revised after Audit/QA")
        else:
            log("✅ `07_matrix.md` & `01_dossier.md` passed epistemic & editorial QA cleanly")
        del editor

    draft_results = [{"file": editor_res.get("dossier_file", str(dossier_path)), "status": "completed"}, *draft_results]
    qa_all = run_cli(
        ["python3", ".agents/scripts/editorial_qa.py", "--sections-dir", str(SECTIONS_DIR), "--strict", "--json"],
        check=False,
    )
    qa_passed = qa_all.returncode == 0
    qa_issues = 0
    if qa_all.stdout.strip():
        try:
            qa_issues = json.loads(qa_all.stdout).get("issue_count", 0)
        except ValueError:
            qa_issues = 0
    log(f"▸ Deterministic Editorial QA (`editorial_qa.py`): {'✅ PASSED' if qa_passed else f'⚠️ {qa_issues} issue(s) flagged'}")

    run_cli([
        "python3", ".agents/scripts/assemble_report.py",
        "-C", STAGE6_CHAT_ARG,
        *SUBJ_CLI,
        "--sections-dir", str(SECTIONS_DIR),
        "-o", FINAL_REPORT,
        "--db", str(DB_PATH),
        "--check-gates",
    ])
    word_cnt = len(Path(FINAL_REPORT).read_text(encoding="utf-8").split()) if Path(FINAL_REPORT).exists() else 0
    ent_cnt = sum(db_count("chat_entities", "chat_id = ?", (cid,)) for cid in SUBJECT_CHATS)
    fact_cnt = sum(db_count("discovered_facts", "chat_id = ? AND lower(coalesce(subject, '')) = lower(?)", (cid, SUBJECT)) for cid in SUBJECT_CHATS)
    quote_cnt = db_count("fact_quotes")
    fb_cnt = db_count("agent_feedback", "run_id = ?", (RUN_ID,)) if DEV_FEEDBACK else 0
    fb_note = f" · {fb_cnt} dev-feedback item(s) in agent_feedback" if DEV_FEEDBACK else ""
    log(f"🏁 DONE · `{FINAL_REPORT}` ({word_cnt:,} words) · {ent_cnt} entities · {fact_cnt} facts · {quote_cnt} quotes{fb_note} · total time: {fmt_time(PIPELINE_START)}")

    summary = {
        "mode": MODE,
        "chat_id": STAGE6_CHAT_ARG,
        "source_chats": SUBJECT_CHATS,
        "subject": SUBJECT,
        "drafted_chapters": [r["file"] for r in draft_results] + [editor_res["matrix_file"], f"{SECTIONS_DIR}/08_portrait_prompt.md"],
        "final_report": FINAL_REPORT,
        "qa_passed": qa_passed,
        "attachment_style": editor_res["attachment_style"],
        "ocean_summary": editor_res["ocean_summary"],
        "core_thesis": editor_res["core_thesis"],
        **({"dev_feedback": True, "run_id": RUN_ID, "feedback_recorded": fb_cnt} if DEV_FEEDBACK else {}),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
