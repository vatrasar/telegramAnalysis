"""Batch resolution and deterministic exact-name consolidation for staged candidate entities."""

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .reconcile_groups import defer_staging_to_investigator
from .staging_entities import (
    approve_staging_entity,
    ensure_staging_tables,
    merge_staging_entity,
    reject_staging_entity,
)

MAX_RESOLVE_BATCH_SIZE = 10
MAX_FILE_BATCH_SIZE = 200


def _load_payload(raw_payload: str) -> Any:
    """Load JSON payload from a raw JSON string or a file path."""
    if os.path.isfile(raw_payload):
        with open(raw_payload, "r", encoding="utf-8") as f:
            return json.load(f)
    return json.loads(raw_payload)


def resolve_entities_batch(
    db_path: str,
    chat_id: str,
    raw_payload: str,
    max_batch: Optional[int] = None,
) -> Dict[str, Any]:
    """Resolve staged entities in batch (max 10 inline JSON, max 200 via JSON file path).

    Each item in the JSON array must specify:
      - staging_id (int)
      - action: 'approve' | 'merge' | 'reject'
      - approve fields: canonical_name (opt), role (opt), desc (opt), is_ex (opt), is_romantic (opt)
      - merge fields: into_entity (req), reason (opt)
      - reject fields: reason (req)
    """
    is_file = os.path.isfile(raw_payload)
    effective_max = max_batch if max_batch is not None else (
        MAX_FILE_BATCH_SIZE if is_file else MAX_RESOLVE_BATCH_SIZE
    )
    try:
        data = _load_payload(raw_payload)
    except Exception as e:
        return {"error": f"Invalid JSON payload for --resolve-entities-batch: {e}"}

    approve_remaining = False
    exclude_ids: set = set()
    if isinstance(data, dict):
        items = data.get("resolutions") or data.get("entities") or []
        raw_rem = data.get("approve_remaining", False)
        if isinstance(raw_rem, dict):
            approve_remaining = True
            exclude_ids = {int(x) for x in (raw_rem.get("exclude_ids") or [])}
        else:
            approve_remaining = bool(raw_rem)
    elif isinstance(data, list):
        items = data
    else:
        return {"error": "Payload must be a JSON array or an object with 'resolutions' array."}

    if not items and not approve_remaining:
        return {"error": "Empty resolution batch provided."}

    if len(items) > effective_max:
        return {
            "error": (
                f"Batch size {len(items)} exceeds maximum allowed limit of {effective_max} "
                f"entities per call. Split into chunks of <= {effective_max}."
            )
        }

    results: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append({"index": idx, "error": "Item must be a JSON object."})
            continue

        staging_id = item.get("staging_id")
        action = str(item.get("action", "")).strip().lower()

        if staging_id is None:
            errors.append({"index": idx, "error": "Missing 'staging_id'."})
            continue

        if action == "approve":
            res = approve_staging_entity(
                db_path=db_path,
                chat_id=chat_id,
                staging_id=int(staging_id),
                canonical_name=item.get("canonical_name"),
                role=item.get("role"),
                desc=item.get("desc"),
                is_ex=bool(item.get("is_ex", False)),
                is_romantic=bool(item.get("is_romantic", False)),
            )
        elif action == "merge":
            into_entity = item.get("into_entity")
            if not into_entity:
                errors.append({"index": idx, "staging_id": staging_id, "error": "Merge requires 'into_entity'."})
                continue
            res = merge_staging_entity(
                db_path=db_path,
                chat_id=chat_id,
                staging_id=int(staging_id),
                into_entity=str(into_entity),
                reason=item.get("reason"),
            )
        elif action == "reject":
            reason = item.get("reason")
            if not reason:
                errors.append({"index": idx, "staging_id": staging_id, "error": "Reject requires 'reason'."})
                continue
            res = reject_staging_entity(
                db_path=db_path,
                chat_id=chat_id,
                staging_id=int(staging_id),
                reason=str(reason),
            )
        elif action == "investigate":
            res = defer_staging_to_investigator(
                db_path=db_path,
                chat_id=chat_id,
                staging_id=int(staging_id),
                group_id=item.get("group_id"),
                reason=str(item.get("reason") or "Uncertain from Watchdog data alone"),
                candidate_targets=item.get("candidate_targets") or [],
            )
        else:
            errors.append({"index": idx, "staging_id": staging_id, "error": f"Unknown action '{action}'. Use approve, merge, reject, or investigate."})
            continue

        if "error" in res:
            errors.append({"index": idx, "staging_id": staging_id, "error": res["error"]})
        else:
            results.append(res)

    approved_remaining_count = 0
    if approve_remaining:
        conn = sqlite3.connect(db_path)
        ensure_staging_tables(conn)
        rem_rows = conn.execute(
            "SELECT staging_id FROM staging_entities WHERE chat_id = ? AND status = 'pending' ORDER BY staging_id ASC;",
            (chat_id,),
        ).fetchall()
        conn.close()
        for (rem_sid,) in rem_rows:
            if int(rem_sid) in exclude_ids:
                continue
            rem_res = approve_staging_entity(
                db_path=db_path,
                chat_id=chat_id,
                staging_id=int(rem_sid),
            )
            if "error" in rem_res:
                errors.append({"index": -1, "staging_id": int(rem_sid), "error": rem_res["error"]})
            else:
                results.append(rem_res)
                approved_remaining_count += 1

    if results:
        from .entity_cast import (
            detect_and_record_confusable_distinct,
            recompute_cast_tiers,
            sync_thread_entities_for_chat,
        )
        conn = sqlite3.connect(db_path)
        sync_thread_entities_for_chat(conn, chat_id)
        recompute_cast_tiers(conn, chat_id)
        detect_and_record_confusable_distinct(conn, chat_id)
        conn.close()

    return {
        "status": "resolved_batch" if not errors else "resolved_batch_partial",
        "chat_id": chat_id,
        "resolved_count": len(results),
        "approved_remaining_count": approved_remaining_count,
        "error_count": len(errors),
        "results": results,
        "errors": errors,
    }


def _norm_staging_name(name: str) -> str:
    return re.sub(r"[\s_\-]+", " ", (name or "").strip().lower()).strip()


def _merge_unique_csv(parts: List[str]) -> str:
    seen: set = set()
    out: List[str] = []
    for raw in parts:
        for seg in (raw or "").split(","):
            s = seg.strip()
            if s and s.lower() not in seen:
                seen.add(s.lower())
                out.append(s)
    return ", ".join(out)


def _merge_unique_notes(parts: List[str]) -> str:
    seen: set = set()
    out: List[str] = []
    for raw in parts:
        for seg in (raw or "").split(";"):
            s = seg.strip()
            if s and s.lower() not in seen:
                seen.add(s.lower())
                out.append(s)
    return "; ".join(out)


def consolidate_pending_duplicates(db_path: str, chat_id: str) -> Dict[str, Any]:
    """Deterministically collapse exact-name duplicate pending rows in staging_entities."""
    conn = sqlite3.connect(db_path)
    ensure_staging_tables(conn)
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(staging_entities);")
    has_circle = "proposed_circle" in {r[1] for r in cur.fetchall()}
    circle_expr = "COALESCE(proposed_circle, 'unknown')" if has_circle else "'unknown'"
    cur.execute(
        f"SELECT staging_id, proposed_name, proposed_role, {circle_expr}, "
        "anchors, context_notes FROM staging_entities WHERE chat_id = ? AND status = 'pending' ORDER BY staging_id ASC;",
        (chat_id,),
    )
    rows = cur.fetchall()

    by_name: Dict[str, List[Tuple[int, str, str, str, str, str]]] = {}
    for row in rows:
        key = _norm_staging_name(row[1])
        if key:
            by_name.setdefault(key, []).append(row)

    groups_collapsed = 0
    duplicates_merged = 0
    collapsed_details: List[Dict[str, Any]] = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for _, name_rows in by_name.items():
        if len(name_rows) < 2:
            continue
        inter_rows = [r for r in name_rows if (r[3] or "unknown").strip().lower() == "interlocutor"]
        other_rows = [r for r in name_rows if (r[3] or "unknown").strip().lower() != "interlocutor"]
        buckets = [b for b in (inter_rows, other_rows) if len(b) >= 2]
        for bucket in buckets:
            primary = bucket[0]
            p_id, p_name = primary[0], primary[1]
            merged_role = next((r[2] for r in bucket if r[2] and r[2].strip()), "")
            merged_circle = next(
                (r[3].strip().lower() for r in bucket if r[3] and r[3].strip().lower() != "unknown"),
                "unknown",
            )
            merged_anchors = _merge_unique_csv([r[4] or "" for r in bucket])
            merged_notes = _merge_unique_notes([r[5] or "" for r in bucket])

            if has_circle:
                cur.execute(
                    "UPDATE staging_entities SET proposed_role = ?, proposed_circle = ?, anchors = ?, context_notes = ? "
                    "WHERE chat_id = ? AND staging_id = ?;",
                    (merged_role, merged_circle, merged_anchors, merged_notes, chat_id, p_id),
                )
            else:
                cur.execute(
                    "UPDATE staging_entities SET proposed_role = ?, anchors = ?, context_notes = ? "
                    "WHERE chat_id = ? AND staging_id = ?;",
                    (merged_role, merged_anchors, merged_notes, chat_id, p_id),
                )
            dup_ids = [r[0] for r in bucket[1:]]
            note = f"Auto-consolidated exact-name duplicate into staging #{p_id}"
            for did in dup_ids:
                cur.execute(
                    "UPDATE staging_entities SET status = 'merged', resolution_notes = ?, reviewed_at = ? "
                    "WHERE chat_id = ? AND staging_id = ?;",
                    (note, now_iso, chat_id, did),
                )
            groups_collapsed += 1
            duplicates_merged += len(dup_ids)
            collapsed_details.append({"primary_id": p_id, "name": p_name, "merged_ids": dup_ids})

    conn.commit()
    cur.execute("SELECT COUNT(*) FROM staging_entities WHERE chat_id = ? AND status = 'pending';", (chat_id,))
    remaining = int(cur.fetchone()[0])
    conn.close()
    return {
        "status": "consolidated",
        "chat_id": chat_id,
        "groups_collapsed": groups_collapsed,
        "duplicates_merged": duplicates_merged,
        "remaining_pending": remaining,
        "groups": collapsed_details,
    }
