"""Deterministic neighbor collision enrichment for staging_entities and registered entity merging."""

import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from .conflation_signals import (
    extract_dates,
    extract_message_ids,
    resolve_message_dates_and_threads,
    strip_boundary_sections,
)
from .entities import ensure_entities_tables, get_chat_entities


def _parse_iso_day(day_str: str) -> Optional[datetime]:
    """Parse YYYY-MM-DD into a naive UTC-midnight datetime for day-delta checks."""
    try:
        return datetime.strptime(day_str[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return None


def _dates_within_window(
    dates_a: List[str],
    dates_b: List[str],
    window_days: int = 2,
) -> Optional[int]:
    """Return minimum day distance if any date in dates_a is within window_days of dates_b."""
    if not dates_a or not dates_b:
        return None
    parsed_a = [d for d in (_parse_iso_day(s) for s in dates_a) if d is not None]
    parsed_b = [d for d in (_parse_iso_day(s) for s in dates_b) if d is not None]
    if not parsed_a or not parsed_b:
        return None
    min_delta: Optional[int] = None
    for da in parsed_a:
        for db in parsed_b:
            delta = abs((da - db).days)
            if delta <= window_days and (min_delta is None or delta < min_delta):
                min_delta = delta
    return min_delta


def _build_neighbor_reasons(
    anchors_a: Set[int],
    threads_a: Set[str],
    dates_a: List[str],
    anchors_b: Set[int],
    threads_b: Set[str],
    dates_b: List[str],
    window_days: int,
) -> List[str]:
    """Compute deterministic overlap reasons between two candidate/entity profiles."""
    reasons: List[str] = []
    shared_ids = sorted(anchors_a & anchors_b)
    if shared_ids:
        reasons.append(f"shared_anchor: {', '.join(f'#{m}' for m in shared_ids)}")
    shared_threads = sorted(t for t in (threads_a & threads_b) if t)
    if shared_threads:
        reasons.append(f"same_thread: {', '.join(shared_threads)}")
    day_delta = _dates_within_window(dates_a, dates_b, window_days=window_days)
    if day_delta is not None:
        reasons.append(f"date_proximity: +/-{day_delta}d")
    return reasons


def enrich_pending_entities(
    db_path: str,
    chat_id: str,
    pending: List[Dict[str, Any]],
    date_window_days: int = 2,
) -> List[Dict[str, Any]]:
    """Attach extracted_anchors, date_range, and suspected_neighbors to pending staging rows."""
    if not pending:
        return pending

    registered = get_chat_entities(db_path, chat_id=chat_id)

    all_msg_ids: Set[int] = set()
    pending_raw: List[Tuple[Set[int], Set[str], List[str]]] = []
    for p in pending:
        blob = f"{p.get('anchors') or ''} {p.get('context_notes') or ''}"
        mids = extract_message_ids(blob)
        all_msg_ids.update(mids)
        tids = {str(p["source_thread_id"]).strip()} if p.get("source_thread_id") else set()
        pending_raw.append((mids, tids, extract_dates(blob)))

    reg_raw: List[Tuple[Set[int], Set[str], List[str]]] = []
    for e in registered:
        blob = strip_boundary_sections(
            f"{e.get('associated_descriptors') or ''} {e.get('notes') or ''}"
        )
        mids = extract_message_ids(blob)
        all_msg_ids.update(mids)
        reg_raw.append((mids, set(), extract_dates(blob)))

    msg_dates, msg_threads = resolve_message_dates_and_threads(db_path, chat_id, all_msg_ids)

    def finalize_profile(mids: Set[int], tids: Set[str], inline_dates: List[str]) -> Tuple[Set[int], Set[str], List[str]]:
        full_tids = set(tids)
        full_dates = set(inline_dates)
        for mid in mids:
            if mid in msg_threads:
                full_tids.add(msg_threads[mid])
            if mid in msg_dates:
                full_dates.add(msg_dates[mid])
        return mids, full_tids, sorted(full_dates)

    p_profiles = [finalize_profile(*item) for item in pending_raw]
    r_profiles = [finalize_profile(*item) for item in reg_raw]

    for idx, p in enumerate(pending):
        mids_a, tids_a, dates_a = p_profiles[idx]
        neighbors: List[Dict[str, Any]] = []

        for jdx, other_p in enumerate(pending):
            if idx == jdx:
                continue
            reasons = _build_neighbor_reasons(
                mids_a, tids_a, dates_a, *p_profiles[jdx], window_days=date_window_days
            )
            if reasons:
                neighbors.append({
                    "kind": "pending",
                    "ref": f"staging #{other_p['staging_id']}",
                    "name": other_p["proposed_name"],
                    "reasons": reasons,
                })

        for rdx, reg_e in enumerate(registered):
            reasons = _build_neighbor_reasons(
                mids_a, tids_a, dates_a, *r_profiles[rdx], window_days=date_window_days
            )
            if reasons:
                neighbors.append({
                    "kind": "registered",
                    "ref": reg_e["entity_id"],
                    "name": reg_e["name_or_alias"],
                    "reasons": reasons,
                })

        p["extracted_anchors"] = sorted(mids_a)
        p["date_range"] = {"min": dates_a[0], "max": dates_a[-1]} if dates_a else None
        p["suspected_neighbors"] = neighbors

    return pending


def _merge_text_field(target_val: str, source_val: str) -> str:
    """Append source_val into target_val without duplicating identical segments."""
    t_clean = (target_val or "").strip()
    s_clean = (source_val or "").strip()
    if not s_clean:
        return t_clean
    if not t_clean:
        return s_clean
    if s_clean.lower() in t_clean.lower():
        return t_clean
    return f"{t_clean}; {s_clean}"


def _lookup_registered_entity(
    cur: sqlite3.Cursor,
    chat_id: str,
    identifier: str,
) -> Optional[Tuple[str, str, str, str, str]]:
    """Find a registered entity row by entity_id or case-insensitive name_or_alias."""
    key = identifier.strip()
    cur.execute(
        "SELECT entity_id, name_or_alias, verified_role, associated_descriptors, notes "
        "FROM chat_entities WHERE chat_id = ? AND (entity_id = ? OR lower(name_or_alias) = lower(?));",
        (chat_id, key, key),
    )
    return cur.fetchone()


def merge_registered_entity(
    db_path: str,
    chat_id: str,
    source_entity: str,
    target_entity: str,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Merge an already-registered source entity in chat_entities into a target entity."""
    if not source_entity or not target_entity:
        return {"error": "Both source_entity and target_entity are required."}

    conn = sqlite3.connect(db_path)
    try:
        ensure_entities_tables(conn)
        cur = conn.cursor()

        src_row = _lookup_registered_entity(cur, chat_id, source_entity)
        if not src_row:
            return {"error": f"Source entity '{source_entity}' not found in chat_entities for chat '{chat_id}'."}

        tgt_row = _lookup_registered_entity(cur, chat_id, target_entity)
        if not tgt_row:
            return {"error": f"Target entity '{target_entity}' not found in chat_entities for chat '{chat_id}'."}

        src_id, src_name, _, src_desc, src_notes = src_row
        tgt_id, tgt_name, _, tgt_desc, tgt_notes = tgt_row
        if src_id == tgt_id:
            return {"error": f"Cannot merge entity '{src_name}' into itself."}

        now_iso = datetime.now(timezone.utc).isoformat()
        alias_tag = f"Alias: {src_name}"
        merged_desc = _merge_text_field(tgt_desc or "", alias_tag)
        merged_desc = _merge_text_field(merged_desc, src_desc or "")
        merged_notes = _merge_text_field(tgt_notes or "", src_notes or "")
        if reason and reason.strip():
            merged_notes = _merge_text_field(merged_notes, f"Merged '{src_name}': {reason.strip()}")

        cur.execute(
            "UPDATE chat_entities SET associated_descriptors = ?, notes = ?, updated_at = ? "
            "WHERE chat_id = ? AND entity_id = ?;",
            (merged_desc, merged_notes, now_iso, chat_id, tgt_id),
        )

        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='entity_disambiguation_pairs';")
        if cur.fetchone():
            p_self_1, p_self_2 = sorted([src_name, tgt_name])
            cur.execute(
                "DELETE FROM entity_disambiguation_pairs WHERE chat_id = ? AND lower(entity_a) = lower(?) AND lower(entity_b) = lower(?);",
                (chat_id, p_self_1, p_self_2),
            )
            cur.execute(
                "SELECT entity_a, entity_b, status, audited_at, reason FROM entity_disambiguation_pairs "
                "WHERE chat_id = ? AND (lower(entity_a) = lower(?) OR lower(entity_b) = lower(?));",
                (chat_id, src_name, src_name),
            )
            repoint_rows = cur.fetchall()
            for ea, eb, st, aud, rsn in repoint_rows:
                other = eb if ea.lower() == src_name.lower() else ea
                if other.lower() == tgt_name.lower():
                    continue
                na, nb = sorted([tgt_name, other])
                cur.execute(
                    "INSERT OR IGNORE INTO entity_disambiguation_pairs "
                    "(chat_id, entity_a, entity_b, status, audited_at, reason) VALUES (?, ?, ?, ?, ?, ?);",
                    (chat_id, na, nb, st, aud, rsn),
                )
            cur.execute(
                "DELETE FROM entity_disambiguation_pairs WHERE chat_id = ? AND (lower(entity_a) = lower(?) OR lower(entity_b) = lower(?));",
                (chat_id, src_name, src_name),
            )

        cur.execute("DELETE FROM chat_entities WHERE chat_id = ? AND entity_id = ?;", (chat_id, src_id))
        conn.commit()
        return {
            "status": "merged_registered",
            "chat_id": chat_id,
            "source_entity_id": src_id,
            "source_name": src_name,
            "target_entity_id": tgt_id,
            "target_name": tgt_name,
            "resolution": f"Merged registered entity '{src_name}' ({src_id}) into '{tgt_name}' ({tgt_id}).",
        }
    finally:
        conn.close()
