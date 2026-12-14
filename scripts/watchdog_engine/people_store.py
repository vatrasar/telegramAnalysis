"""SQLite persistence and loader helpers for Process A extracted people and attribute evidence."""

import json
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from query_engine.entities import ensure_entities_tables

from .schema import load_json_list, log_progress, merge_unique_str_list, normalize_label
from .transitive_links import MERGE_SAFEGUARD_GRAY, TRANSITIVE_MIN_PROB, propagate_transitive_links


def upsert_extracted_person(
    conn: sqlite3.Connection,
    chat_id: str,
    name: str,
    role: str,
    attributes: List[str],
    thread_id: str,
    first_msg_id: Optional[int],
    now_iso: str,
    system1_prob: Optional[float] = None,
) -> None:
    """Insert or update a person row in `watchdog_extracted_people`."""
    nk = normalize_label(name)
    if not nk:
        return
    cur = conn.cursor()
    cur.execute(
        "SELECT person_id, role, attributes_json, seen_threads_json, system1_prob FROM watchdog_extracted_people "
        "WHERE chat_id = ? AND norm_key = ? LIMIT 1;",
        (chat_id, nk),
    )
    row = cur.fetchone()
    if row:
        pid, old_role, old_attrs_raw, old_threads_raw, old_prob = row
        merged_attrs = merge_unique_str_list(load_json_list(old_attrs_raw), attributes)
        merged_threads = merge_unique_str_list(load_json_list(old_threads_raw), [thread_id])
        final_role = old_role if (old_role and len(old_role) >= len(role)) else (role or old_role)
        final_prob = old_prob if old_prob is not None else system1_prob
        if old_prob is not None and system1_prob is not None:
            final_prob = max(float(old_prob), float(system1_prob))
        cur.execute(
            "UPDATE watchdog_extracted_people SET role = ?, attributes_json = ?, seen_threads_json = ?, "
            "system1_prob = ?, updated_at = ? WHERE person_id = ?;",
            (
                final_role,
                json.dumps(merged_attrs, ensure_ascii=False),
                json.dumps(merged_threads, ensure_ascii=False),
                final_prob,
                now_iso,
                pid,
            ),
        )
    else:
        cur.execute(
            "INSERT INTO watchdog_extracted_people "
            "(chat_id, name_or_alias, norm_key, role, attributes_json, first_thread_id, seen_threads_json, "
            "first_msg_id, status, system1_prob, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'raw', ?, ?, ?);",
            (
                chat_id,
                name.strip(),
                nk,
                (role or "").strip(),
                json.dumps(merge_unique_str_list([], attributes), ensure_ascii=False),
                thread_id,
                json.dumps([thread_id], ensure_ascii=False),
                first_msg_id,
                system1_prob,
                now_iso,
                now_iso,
            ),
        )


def record_attr_evidence(
    conn: sqlite3.Connection,
    chat_id: str,
    person_nk: str,
    attr: str,
    thread_id: str,
    msg_id: Optional[int],
    now_iso: str,
    system1_prob: Optional[float] = None,
) -> None:
    """Record or update thread-level attribute evidence in `watchdog_attribute_evidence`."""
    anorm = normalize_label(attr)
    if not person_nk or not anorm:
        return
    conn.execute(
        "INSERT INTO watchdog_attribute_evidence "
        "(chat_id, person_norm_key, attribute_text, attribute_norm, thread_id, msg_id, "
        "source_stage, audit_status, system1_prob, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'process_a', 'pending', ?, ?, ?) "
        "ON CONFLICT(chat_id, person_norm_key, attribute_norm, thread_id) DO UPDATE SET "
        "msg_id = COALESCE(excluded.msg_id, watchdog_attribute_evidence.msg_id), "
        "system1_prob = COALESCE(excluded.system1_prob, watchdog_attribute_evidence.system1_prob), "
        "updated_at = excluded.updated_at;",
        (chat_id, person_nk, attr.strip(), anorm, thread_id, msg_id, system1_prob, now_iso, now_iso),
    )


def _load_json_dict_list(raw: Any) -> List[Dict[str, Any]]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    except Exception:
        pass
    return []


def _merge_possible_links(
    existing: List[Dict[str, Any]],
    additions: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    out = list(existing)
    seen = {normalize_label(str(x.get("name") or "")) for x in out if x.get("name")}
    for item in additions:
        nk = normalize_label(str(item.get("name") or ""))
        if nk and nk not in seen:
            seen.add(nk)
            out.append(item)
    return out


def load_initial_known_people(conn: sqlite3.Connection, chat_id: str) -> Dict[str, Dict[str, Any]]:
    """Seed chronological registry from existing chat_entities and watchdog_extracted_people."""
    known: Dict[str, Dict[str, Any]] = {}
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='chat_entities';")
    if cur.fetchone()[0] > 0:
        ensure_entities_tables(conn)
        cur.execute("PRAGMA table_info(chat_entities);")
        cols = {c[1] for c in cur.fetchall()}
        labels_sel = "COALESCE(source_labels, '')" if "source_labels" in cols else "''"
        desc_sel = "COALESCE(associated_descriptors, '')" if "associated_descriptors" in cols else "''"
        conf_clause = " AND LOWER(COALESCE(confidence, '')) != 'rejected'" if "confidence" in cols else ""
        cur.execute(
            f"SELECT name_or_alias, verified_role, {desc_sel}, {labels_sel} "
            f"FROM chat_entities WHERE chat_id = ?{conf_clause};",
            (chat_id,),
        )
        for name, role, desc, labels in cur.fetchall():
            nk = normalize_label(name)
            if not nk:
                continue
            attrs = [x.strip() for x in str(labels or "").split(",") if x.strip()]
            known[nk] = {
                "name": name,
                "role": role or "",
                "attributes": attrs,
                "desc": desc or "",
                "aliases": [],
                "seen_threads": [],
                "first_thread_id": "",
                "quotes": [],
                "possible_same_as": [],
            }

    cur.execute(
        "SELECT name_or_alias, norm_key, role, attributes_json, first_thread_id, "
        "seen_threads_json, aliases_json, possible_same_as_json, quotes_json "
        "FROM watchdog_extracted_people WHERE chat_id = ? AND status != 'filtered_noise';",
        (chat_id,),
    )
    for name, nk, role, attrs_raw, first_tid, seen_raw, aliases_raw, links_raw, quotes_raw in cur.fetchall():
        key = nk or normalize_label(name)
        if not key:
            continue
        attrs = load_json_list(attrs_raw)
        seen_tids = load_json_list(seen_raw)
        aliases = load_json_list(aliases_raw)
        links = _load_json_dict_list(links_raw)
        quotes = load_json_list(quotes_raw)[:3]
        if key in known:
            known[key]["attributes"] = merge_unique_str_list(known[key]["attributes"], attrs)
            known[key]["seen_threads"] = merge_unique_str_list(known[key]["seen_threads"], seen_tids)
            known[key]["aliases"] = merge_unique_str_list(known[key]["aliases"], aliases)
            known[key]["quotes"] = merge_unique_str_list(known[key]["quotes"], quotes)[:3]
            known[key]["possible_same_as"] = _merge_possible_links(known[key]["possible_same_as"], links)
            if not known[key]["first_thread_id"] and first_tid:
                known[key]["first_thread_id"] = str(first_tid)
            if not known[key]["role"] and role:
                known[key]["role"] = role
        else:
            known[key] = {
                "name": name,
                "role": role or "",
                "attributes": attrs,
                "desc": "",
                "aliases": aliases,
                "seen_threads": seen_tids,
                "first_thread_id": str(first_tid or ""),
                "quotes": quotes,
                "possible_same_as": links,
            }
    return known


def format_known_people_block(known: Dict[str, Dict[str, Any]], max_items: int = 200) -> str:
    """Format known people summary for legacy prompt/escalation snapshots."""
    if not known:
        return "(None yet)"
    lines: List[str] = []
    for item in list(known.values())[:max_items]:
        attrs = ", ".join(item.get("attributes") or [])
        role = item.get("role") or "unspecified"
        extra = f"; attributes: {attrs}" if attrs else ""
        lines.append(f"- {item['name']} (role: {role}{extra})")
    return "\n".join(lines)


def persist_thread_a_results(
    wconn: sqlite3.Connection,
    chat_id: str,
    tid: str,
    anchor_id: Any,
    tmsgs: List[Dict[str, Any]],
    ordered_new: List[Dict[str, Any]],
    parsed_upd: List[Dict[str, Any]],
    known: Dict[str, Dict[str, Any]],
    now_iso: str,
    clean_name_fn: Any,
    resolve_mid_fn: Any,
) -> tuple[int, int]:
    """Persist resolved Process A mentions & attribute updates for one thread and sync `known`."""
    new_cnt = 0
    upd_cnt = 0
    for p in ordered_new:
        pname = clean_name_fn(str(p.get("name") or "").strip())
        prole = str(p.get("role") or "").strip()
        pattrs = [str(a).strip() for a in (p.get("attributes") or []) if str(a).strip()]
        nk = p.get("norm_key") or normalize_label(pname)
        old_nk = p.get("old_norm_key")
        if not nk:
            continue
        if old_nk and old_nk != nk:
            wconn.execute(
                "UPDATE watchdog_extracted_people SET name_or_alias = ?, norm_key = ? WHERE chat_id = ? AND norm_key = ?;",
                (pname, nk, chat_id, old_nk),
            )
            wconn.execute(
                "UPDATE OR IGNORE watchdog_attribute_evidence SET person_norm_key = ? WHERE chat_id = ? AND person_norm_key = ?;",
                (nk, chat_id, old_nk),
            )
        pmid = resolve_mid_fn(tmsgs, p.get("msg_id"), [pname, *pattrs], fallback_msg_id=anchor_id)
        attr_probs = p.get("attr_probs") or {}
        upsert_extracted_person(
            wconn, chat_id, pname, prole, pattrs, tid, pmid, now_iso, system1_prob=p.get("system1_prob")
        )
        for attr in pattrs:
            amid = resolve_mid_fn(tmsgs, p.get("msg_id"), [attr, pname], fallback_msg_id=pmid)
            record_attr_evidence(wconn, chat_id, nk, attr, tid, amid, now_iso, system1_prob=attr_probs.get(attr))
        is_new_person = bool(p["_is_new"]) if "_is_new" in p else (nk not in known)
        if is_new_person:
            new_cnt += 1
        elif p.get("_enriched"):
            upd_cnt += 1
        if nk not in known:
            known[nk] = {"name": pname, "role": prole, "attributes": pattrs, "desc": ""}
        else:
            known[nk]["attributes"] = merge_unique_str_list(known[nk]["attributes"], pattrs)

    for u in parsed_upd:
        tname = str(u.get("target_name") or "").strip()
        nattrs = [str(a).strip() for a in (u.get("new_attributes") or []) if str(a).strip()]
        nk = normalize_label(tname)
        if not nk or not nattrs or nk not in known:
            continue
        known[nk]["attributes"] = merge_unique_str_list(known[nk]["attributes"], nattrs)
        upd_cnt += 1
        uattr_probs = u.get("attr_probs") or {}
        upsert_extracted_person(wconn, chat_id, known[nk]["name"], "", nattrs, tid, anchor_id, now_iso)
        for attr in nattrs:
            amid = resolve_mid_fn(tmsgs, u.get("msg_id"), [attr, tname], fallback_msg_id=anchor_id)
            record_attr_evidence(wconn, chat_id, nk, attr, tid, amid, now_iso, system1_prob=uattr_probs.get(attr))

    wconn.execute(
        "INSERT INTO watchdog_scan_progress (chat_id, thread_id, process_a_done, process_b_done, updated_at) "
        "VALUES (?, ?, 1, 0, ?) "
        "ON CONFLICT(chat_id, thread_id) DO UPDATE SET process_a_done = 1, updated_at = excluded.updated_at;",
        (chat_id, tid, now_iso),
    )
    return new_cnt, upd_cnt


def finalize_online_merges(
    conn: sqlite3.Connection,
    chat_id: str,
    state: Any,
    now_iso: str,
    renames: Optional[List[Tuple[str, str, str]]] = None,
) -> int:
    """Apply post-stream renames, propagate transitive possible_same_as links, and persist metadata to SQLite."""
    for old_nk, new_nk, new_name in (renames or []):
        if old_nk and new_nk and old_nk != new_nk:
            conn.execute(
                "UPDATE watchdog_extracted_people SET name_or_alias = ?, norm_key = ? WHERE chat_id = ? AND norm_key = ?;",
                (new_name, new_nk, chat_id, old_nk),
            )
            conn.execute(
                "UPDATE OR IGNORE watchdog_attribute_evidence SET person_norm_key = ? WHERE chat_id = ? AND person_norm_key = ?;",
                (new_nk, chat_id, old_nk),
            )
    added = propagate_transitive_links(
        state.known_people, min_path_prob=MERGE_SAFEGUARD_GRAY, min_transitive_prob=TRANSITIVE_MIN_PROB
    )
    for nk, kp in state.known_people.items():
        conn.execute(
            "UPDATE watchdog_extracted_people "
            "SET name_or_alias = ?, aliases_json = ?, possible_same_as_json = ?, quotes_json = ?, updated_at = ? "
            "WHERE chat_id = ? AND norm_key = ?;",
            (
                kp["name"],
                json.dumps(kp.get("aliases") or [], ensure_ascii=False),
                json.dumps(kp.get("possible_same_as") or [], ensure_ascii=False),
                json.dumps((kp.get("quotes") or [])[:3], ensure_ascii=False),
                now_iso,
                chat_id,
                nk,
            ),
        )
    if added:
        log_progress(f"[Watchdog A] Propagated +{added} transitive possible_same_as link(s).")
    return added
