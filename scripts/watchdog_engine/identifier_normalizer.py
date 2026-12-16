"""Lightweight LLM lemmatization/canonicalization for Watchdog identifiers and attributes."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from .clients import call_normalization_llm
from .schema import (
    connect_wal,
    ensure_watchdog_v2_tables,
    load_json_list,
    log_progress,
    merge_unique_str_list,
    normalize_label,
)

NORMALIZATION_SYSTEM_PROMPT = (
    "You normalize extracted person names, titles, and descriptive identifiers to their singular, "
    "nominative, dictionary base form in the ORIGINAL language.\n"
    "Rules:\n"
    "1. Fold grammatical declensions/inflections and plurals to singular nominative base form "
    "(e.g., Polish 'Szymona' / 'Szymonów' -> 'Szymon', 'szefa' / 'szefem' -> 'szef', 'lekarzowi' -> 'lekarz'; "
    "English 'US guys' -> 'US guy', 'bosses' -> 'boss').\n"
    "2. Strip redundant leading articles/demonstratives ('the US guy' -> 'US guy', 'ten szef' -> 'szef'), "
    "UNLESS a possessive is essential to a relational identifier ('Hilal's mom' stays 'Hilal's mom').\n"
    "3. Keep the original language (do NOT translate Polish to English or vice versa).\n"
    "4. Respond strictly as JSON: {\"canonical_map\": {\"<input_label>\": \"<base_form>\", ...}}."
)


def canonicalize_labels_batch(
    labels: List[str],
    api_key: str,
    model: str,
    batch_size: int = 40,
    normalize_fn: Optional[Callable[[List[str], str, str, str], Dict[str, str]]] = None,
) -> Dict[str, str]:
    """Map raw surface labels to canonical base forms in minimal batched LLM calls."""
    unique_labels = merge_unique_str_list([], labels)
    if not unique_labels:
        return {}

    caller = normalize_fn or call_normalization_llm
    step = max(1, int(batch_size))
    chunks = [unique_labels[idx : idx + step] for idx in range(0, len(unique_labels), step)]
    chunk_results: List[Dict[str, str]]
    if len(chunks) > 1:
        with ThreadPoolExecutor(max_workers=min(6, len(chunks))) as pool:
            chunk_results = list(pool.map(lambda c: caller(c, NORMALIZATION_SYSTEM_PROMPT, api_key, model), chunks))
    else:
        chunk_results = [caller(chunks[0], NORMALIZATION_SYSTEM_PROMPT, api_key, model)]

    out: Dict[str, str] = {}
    for chunk, res in zip(chunks, chunk_results):
        for raw in chunk:
            canon = str(res.get(raw) or "").strip()
            if not canon:
                # Try case-insensitive lookup if model altered casing slightly
                raw_low = raw.lower()
                for k, v in res.items():
                    if str(k).strip().lower() == raw_low and str(v).strip():
                        canon = str(v).strip()
                        break
            out[raw] = canon or raw
    return out


def _load_dict_list(raw: Any) -> List[Dict[str, Any]]:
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
    cmap: Dict[str, str],
    self_norm: str,
) -> List[Dict[str, Any]]:
    cmap_norm = {normalize_label(k): v for k, v in cmap.items() if normalize_label(k)}
    by_norm: Dict[str, Dict[str, Any]] = {}
    for item in [*existing, *additions]:
        raw_name = str(item.get("name") or "").strip()
        if not raw_name:
            continue
        mapped_name = cmap.get(raw_name) or cmap_norm.get(normalize_label(raw_name)) or raw_name
        mapped_name = str(mapped_name).strip() or raw_name
        nk = normalize_label(mapped_name)
        if not nk or nk == self_norm:
            continue
        prob = float(item.get("safeguard_prob") or 0.0)
        entry = {**item, "name": mapped_name}
        prev = by_norm.get(nk)
        if prev is None or prob > float(prev.get("safeguard_prob") or 0.0):
            by_norm[nk] = entry
    return list(by_norm.values())


def normalize_watchdog_outputs(
    db_path: str,
    chat_id: str,
    api_key: str,
    normalization_model: str,
    normalize_fn: Optional[Callable[[List[str], str, str, str], Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Canonicalize and fold inflected identifiers and people attributes in SQLite."""
    conn = connect_wal(db_path)
    ensure_watchdog_v2_tables(conn)
    cur = conn.cursor()

    cur.execute(
        "SELECT identifier_norm, display_label, kind, thread_ids_json, raw_variants_json, mention_count "
        "FROM watchdog_identifiers WHERE chat_id = ?;",
        (chat_id,),
    )
    ident_rows = cur.fetchall()

    cur.execute(
        "SELECT person_id, name_or_alias, norm_key, role, attributes_json, first_thread_id, "
        "seen_threads_json, first_msg_id, system1_prob, created_at, "
        "aliases_json, possible_same_as_json, quotes_json "
        "FROM watchdog_extracted_people WHERE chat_id = ? AND status = 'raw';",
        (chat_id,),
    )
    people_rows = cur.fetchall()

    cur.execute(
        "SELECT evidence_id, person_norm_key, attribute_text, attribute_norm, thread_id, msg_id, "
        "source_stage, audit_status, system1_prob, created_at "
        "FROM watchdog_attribute_evidence WHERE chat_id = ?;",
        (chat_id,),
    )
    attr_ev_rows = cur.fetchall()

    cur.execute(
        "SELECT evidence_id, identifier_norm, display_label, thread_id, msg_id, "
        "source_stage, audit_status, system1_prob, created_at "
        "FROM watchdog_identifier_evidence WHERE chat_id = ?;",
        (chat_id,),
    )
    ident_ev_rows = cur.fetchall()

    all_surface: List[str] = []
    for _, disp, _, _, _, _ in ident_rows:
        all_surface.append(disp)
    for _, name, _, _, attrs_raw, _, _, _, _, _, _, _, _ in people_rows:
        all_surface.append(name)
        all_surface.extend(load_json_list(attrs_raw))
    for _, _, atext, _, _, _, _, _, _, _ in attr_ev_rows:
        all_surface.append(atext)
    for _, _, dlabel, _, _, _, _, _, _ in ident_ev_rows:
        all_surface.append(dlabel)

    if not all_surface:
        conn.close()
        return {"identifiers_before": 0, "identifiers_after": 0, "people_before": 0, "people_after": 0}

    cmap = canonicalize_labels_batch(all_surface, api_key, normalization_model, normalize_fn=normalize_fn)
    now_iso = datetime.now(timezone.utc).isoformat()
    person_key_remap: Dict[str, str] = {}

    # 1. Fold watchdog_identifiers
    merged_idents: Dict[str, Dict[str, Any]] = {}
    for _, disp, kind, tids_raw, variants_raw, mcnt in ident_rows:
        canon_disp = cmap.get(disp, disp).strip() or disp
        cnorm = normalize_label(canon_disp)
        if not cnorm:
            continue
        tids = load_json_list(tids_raw)
        variants = merge_unique_str_list(load_json_list(variants_raw), [disp])
        if cnorm in merged_idents:
            ent = merged_idents[cnorm]
            ent["thread_ids"] = merge_unique_str_list(ent["thread_ids"], tids)
            ent["variants"] = merge_unique_str_list(ent["variants"], variants)
            ent["mention_count"] += int(mcnt or 0)
        else:
            merged_idents[cnorm] = {
                "display_label": canon_disp,
                "kind": kind or "descriptor",
                "thread_ids": tids,
                "variants": variants,
                "mention_count": int(mcnt or 0),
            }

    cur.execute("DELETE FROM watchdog_identifiers WHERE chat_id = ?;", (chat_id,))
    for cnorm, ent in merged_idents.items():
        cur.execute(
            "INSERT INTO watchdog_identifiers "
            "(chat_id, identifier_norm, display_label, kind, thread_ids_json, raw_variants_json, mention_count, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            (
                chat_id,
                cnorm,
                ent["display_label"],
                ent["kind"],
                json.dumps(ent["thread_ids"], ensure_ascii=False),
                json.dumps(ent["variants"], ensure_ascii=False),
                ent["mention_count"],
                now_iso,
            ),
        )

    # 2. Fold watchdog_extracted_people (status = 'raw') while preserving aliases, possible_same_as, and quotes
    merged_people: Dict[str, Dict[str, Any]] = {}
    for (
        pid, name, old_nk, role, attrs_raw, first_tid, seen_raw,
        first_mid, s1_prob, created_at, aliases_raw, links_raw, quotes_raw,
    ) in people_rows:
        canon_name = cmap.get(name, name).strip() or name
        cnorm = normalize_label(canon_name)
        orig_norm = normalize_label(name)
        if cnorm in merged_people and cnorm != orig_norm:
            # Never let context-free label canonicalization collapse distinct Stream-A entities (e.g. 'Kenji (single)' -> 'Kenji')
            canon_name = name
            cnorm = orig_norm
        if not cnorm:
            continue
        if old_nk:
            person_key_remap[str(old_nk)] = cnorm
        person_key_remap[normalize_label(name)] = cnorm
        canon_attrs = merge_unique_str_list([], [cmap.get(a, a) for a in load_json_list(attrs_raw)])
        seen_tids = load_json_list(seen_raw)
        raw_aliases = load_json_list(aliases_raw)
        if normalize_label(name) != cnorm:
            raw_aliases = merge_unique_str_list(raw_aliases, [name])
        links = _load_dict_list(links_raw)
        quotes = load_json_list(quotes_raw)[:3]
        if cnorm in merged_people:
            ent = merged_people[cnorm]
            ent["attributes"] = merge_unique_str_list(ent["attributes"], canon_attrs)
            ent["seen_threads"] = merge_unique_str_list(ent["seen_threads"], seen_tids)
            ent["aliases"] = merge_unique_str_list(ent["aliases"], raw_aliases)
            ent["quotes"] = merge_unique_str_list(ent["quotes"], quotes)[:3]
            ent["possible_same_as"] = _merge_possible_links(ent["possible_same_as"], links, cmap, cnorm)
            if not ent["role"] and role:
                ent["role"] = role
            if s1_prob is not None:
                ent["system1_prob"] = (
                    max(float(ent["system1_prob"]), float(s1_prob))
                    if ent["system1_prob"] is not None
                    else float(s1_prob)
                )
        else:
            merged_people[cnorm] = {
                "name": canon_name,
                "role": role or "",
                "attributes": canon_attrs,
                "first_thread_id": first_tid or "",
                "seen_threads": seen_tids,
                "first_msg_id": first_mid,
                "system1_prob": float(s1_prob) if s1_prob is not None else None,
                "created_at": created_at or now_iso,
                "aliases": raw_aliases,
                "possible_same_as": _merge_possible_links([], links, cmap, cnorm),
                "quotes": quotes,
            }

    cur.execute("DELETE FROM watchdog_extracted_people WHERE chat_id = ? AND status = 'raw';", (chat_id,))
    for cnorm, ent in merged_people.items():
        cur.execute(
            "INSERT INTO watchdog_extracted_people "
            "(chat_id, name_or_alias, norm_key, role, attributes_json, first_thread_id, seen_threads_json, "
            "first_msg_id, status, audit_status, system1_prob, aliases_json, possible_same_as_json, quotes_json, "
            "created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'raw', 'pending', ?, ?, ?, ?, ?, ?);",
            (
                chat_id,
                ent["name"],
                cnorm,
                ent["role"],
                json.dumps(ent["attributes"], ensure_ascii=False),
                ent["first_thread_id"],
                json.dumps(ent["seen_threads"], ensure_ascii=False),
                ent["first_msg_id"],
                ent["system1_prob"],
                json.dumps(ent["aliases"], ensure_ascii=False),
                json.dumps(ent["possible_same_as"], ensure_ascii=False),
                json.dumps(ent["quotes"], ensure_ascii=False),
                ent["created_at"],
                now_iso,
            ),
        )

    # 3. Fold watchdog_attribute_evidence preserving msg_id, thread_id, audit_status, and system1_prob
    if attr_ev_rows:
        merged_attr_ev: Dict[tuple, Dict[str, Any]] = {}
        for _, pnk, atext, _, tid, mid, src_stage, astatus, s1_prob, created_at in attr_ev_rows:
            new_pnk = person_key_remap.get(str(pnk), str(pnk))
            canon_attr = cmap.get(atext, atext).strip() or atext
            anorm = normalize_label(canon_attr)
            if not new_pnk or not anorm:
                continue
            key = (new_pnk, anorm, str(tid))
            if key not in merged_attr_ev:
                merged_attr_ev[key] = {
                    "attr_text": canon_attr,
                    "msg_id": mid,
                    "source_stage": src_stage or "process_a",
                    "audit_status": astatus or "pending",
                    "system1_prob": float(s1_prob) if s1_prob is not None else None,
                    "created_at": created_at or now_iso,
                }
            else:
                if merged_attr_ev[key]["msg_id"] is None and mid is not None:
                    merged_attr_ev[key]["msg_id"] = mid
                if s1_prob is not None:
                    cur_p = merged_attr_ev[key]["system1_prob"]
                    merged_attr_ev[key]["system1_prob"] = max(cur_p, float(s1_prob)) if cur_p is not None else float(s1_prob)
        cur.execute("DELETE FROM watchdog_attribute_evidence WHERE chat_id = ?;", (chat_id,))
        for (new_pnk, anorm, tid), ev in merged_attr_ev.items():
            cur.execute(
                "INSERT INTO watchdog_attribute_evidence "
                "(chat_id, person_norm_key, attribute_text, attribute_norm, thread_id, msg_id, "
                "source_stage, audit_status, system1_prob, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
                (
                    chat_id, new_pnk, ev["attr_text"], anorm, tid, ev["msg_id"],
                    ev["source_stage"], ev["audit_status"], ev["system1_prob"], ev["created_at"], now_iso,
                ),
            )

    # 4. Fold watchdog_identifier_evidence preserving msg_id, thread_id, audit_status, and system1_prob
    if ident_ev_rows:
        merged_ident_ev: Dict[tuple, Dict[str, Any]] = {}
        for _, _, dlabel, tid, mid, src_stage, astatus, s1_prob, created_at in ident_ev_rows:
            canon_disp = cmap.get(dlabel, dlabel).strip() or dlabel
            inorm = normalize_label(canon_disp)
            if not inorm:
                continue
            key = (inorm, str(tid))
            if key not in merged_ident_ev:
                merged_ident_ev[key] = {
                    "display_label": canon_disp,
                    "msg_id": mid,
                    "source_stage": src_stage or "process_b",
                    "audit_status": astatus or "pending",
                    "system1_prob": float(s1_prob) if s1_prob is not None else None,
                    "created_at": created_at or now_iso,
                }
            else:
                if merged_ident_ev[key]["msg_id"] is None and mid is not None:
                    merged_ident_ev[key]["msg_id"] = mid
                if s1_prob is not None:
                    cur_p = merged_ident_ev[key]["system1_prob"]
                    merged_ident_ev[key]["system1_prob"] = max(cur_p, float(s1_prob)) if cur_p is not None else float(s1_prob)
        cur.execute("DELETE FROM watchdog_identifier_evidence WHERE chat_id = ?;", (chat_id,))
        for (inorm, tid), ev in merged_ident_ev.items():
            cur.execute(
                "INSERT INTO watchdog_identifier_evidence "
                "(chat_id, identifier_norm, display_label, thread_id, msg_id, "
                "source_stage, audit_status, system1_prob, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
                (
                    chat_id, inorm, ev["display_label"], tid, ev["msg_id"],
                    ev["source_stage"], ev["audit_status"], ev["system1_prob"], ev["created_at"], now_iso,
                ),
            )

    conn.commit()
    conn.close()
    log_progress(
        f"[Watchdog Norm] Canonicalized {len(all_surface)} label(s) via {normalization_model}: "
        f"identifiers {len(ident_rows)}->{len(merged_idents)}, people {len(people_rows)}->{len(merged_people)}"
    )
    return {
        "identifiers_before": len(ident_rows),
        "identifiers_after": len(merged_idents),
        "people_before": len(people_rows),
        "people_after": len(merged_people),
    }
