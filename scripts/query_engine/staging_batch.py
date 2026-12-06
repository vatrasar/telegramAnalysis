"""Batch resolution helper for staged candidate entities (max 10 per call)."""

import json
import os
from typing import Any, Dict, List

from .staging_entities import (
    approve_staging_entity,
    merge_staging_entity,
    reject_staging_entity,
)

MAX_RESOLVE_BATCH_SIZE = 10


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
    max_batch: int = MAX_RESOLVE_BATCH_SIZE,
) -> Dict[str, Any]:
    """Resolve up to max_batch (default 10) staged entities in a single call.

    Each item in the JSON array must specify:
      - staging_id (int)
      - action: 'approve' | 'merge' | 'reject'
      - approve fields: canonical_name (opt), role (opt), desc (opt), is_ex (opt), is_romantic (opt)
      - merge fields: into_entity (req), reason (opt)
      - reject fields: reason (req)
    """
    try:
        data = _load_payload(raw_payload)
    except Exception as e:
        return {"error": f"Invalid JSON payload for --resolve-entities-batch: {e}"}

    if isinstance(data, dict):
        items = data.get("resolutions") or data.get("entities") or []
    elif isinstance(data, list):
        items = data
    else:
        return {"error": "Payload must be a JSON array or an object with 'resolutions' array."}

    if not items:
        return {"error": "Empty resolution batch provided."}

    if len(items) > max_batch:
        return {
            "error": (
                f"Batch size {len(items)} exceeds maximum allowed limit of {max_batch} "
                f"entities per call. Split into chunks of <= {max_batch}."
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
                social_circle=item.get("circle") or item.get("social_circle"),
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
        else:
            errors.append({"index": idx, "staging_id": staging_id, "error": f"Unknown action '{action}'. Use approve, merge, or reject."})
            continue

        if "error" in res:
            errors.append({"index": idx, "staging_id": staging_id, "error": res["error"]})
        else:
            results.append(res)

    return {
        "status": "resolved_batch" if not errors else "resolved_batch_partial",
        "chat_id": chat_id,
        "resolved_count": len(results),
        "error_count": len(errors),
        "results": results,
        "errors": errors,
    }
