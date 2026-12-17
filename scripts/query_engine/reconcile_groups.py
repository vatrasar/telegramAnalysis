"""Logical clustering and investigator handoff helpers for Stage 2 entity reconciliation."""

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

from .entities import ensure_entities_tables, get_chat_entities
from .staging_entities import ensure_staging_tables
from .staging_neighbors import _get_participant_ignore_tokens, _shared_meaningful_name_tokens

_MSG_ID_RE = re.compile(r"#(\d+)")


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").strip().lower()).strip()


def _extract_msg_ids(quotes: List[str]) -> List[str]:
    seen: Set[str] = set()
    out: List[str] = []
    for q in quotes:
        for m in _MSG_ID_RE.findall(str(q or "")):
            if m not in seen:
                seen.add(m)
                out.append(m)
    return out


def _load_staging_rows(conn: sqlite3.Connection, chat_id: str, status: str) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT staging_id, proposed_name, proposed_role, COALESCE(proposed_circle, 'unknown'), "
        "COALESCE(source_labels, ''), COALESCE(possible_same_as_json, '[]'), "
        "COALESCE(quotes_json, '[]'), COALESCE(seen_threads_json, '[]'), "
        "context_notes, source_thread_id, COALESCE(resolution_notes, '') "
        "FROM staging_entities WHERE chat_id = ? AND status = ? ORDER BY staging_id ASC;",
        (chat_id, status),
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        quotes = json.loads(r[6] or "[]")
        out.append({
            "staging_id": int(r[0]),
            "name": r[1] or "",
            "role": r[2] or "",
            "circle": r[3] or "unknown",
            "attributes": [x.strip() for x in str(r[4] or "").split(",") if x.strip()],
            "possible_same_as": json.loads(r[5] or "[]"),
            "quotes": quotes,
            "msg_anchors": _extract_msg_ids(quotes),
            "seen_threads": json.loads(r[7] or "[]") or ([r[9]] if r[9] else []),
            "context_notes": r[8] or "",
            "resolution_notes": r[10] or "",
        })
    return out


def build_reconcile_groups(db_path: str, chat_id: str) -> Dict[str, Any]:
    """Group pending staging_entities into logical clusters (possible_same_as + repeated roles/tokens)."""
    conn = sqlite3.connect(db_path)
    ensure_entities_tables(conn)
    ensure_staging_tables(conn)
    pending = _load_staging_rows(conn, chat_id, "pending")
    needs_inv = _load_staging_rows(conn, chat_id, "needs_investigation")
    conn.close()

    registered = get_chat_entities(db_path, chat_id)
    reg_by_norm = {_norm_key(e["name_or_alias"]): e["name_or_alias"] for e in registered}
    part_ignore = _get_participant_ignore_tokens(db_path, chat_id)

    n = len(pending)
    parent = list(range(n))
    reasons: Dict[int, Set[str]] = {i: set() for i in range(n)}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int, reason: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
            reasons[ra] |= reasons[rb]
        reasons[find(a)].add(reason)

    norm_to_idx: Dict[str, List[int]] = {}
    role_to_idx: Dict[str, List[int]] = {}
    for idx, item in enumerate(pending):
        nk = _norm_key(item["name"])
        if nk:
            norm_to_idx.setdefault(nk, []).append(idx)
        rk = _norm_key(item["role"])
        if rk and len(rk) >= 4:
            role_to_idx.setdefault(rk, []).append(idx)

    for idx, item in enumerate(pending):
        for lnk in item["possible_same_as"]:
            tgt_nk = _norm_key(str(lnk.get("name") or lnk.get("target") or ""))
            for j in norm_to_idx.get(tgt_nk, ()):
                if j != idx:
                    union(idx, j, "possible_same_as")
    for rk, idxs in role_to_idx.items():
        if len(idxs) >= 2:
            for j in idxs[1:]:
                union(idxs[0], j, f"shared_role:{rk}")
    for i in range(n):
        for j in range(i + 1, n):
            shared = _shared_meaningful_name_tokens(pending[i]["name"], pending[j]["name"], extra_ignore=part_ignore)
            if shared:
                union(i, j, f"shared_token:{','.join(shared)}")

    comp_map: Dict[int, List[int]] = {}
    for i in range(n):
        comp_map.setdefault(find(i), []).append(i)

    logical_groups: List[Dict[str, Any]] = []
    singletons: List[Dict[str, Any]] = []
    gid_counter = 1
    for root, idxs in comp_map.items():
        members = [pending[i] for i in idxs]
        linked_reg: Set[str] = set()
        for m in members:
            for lnk in m["possible_same_as"]:
                tnk = _norm_key(str(lnk.get("name") or lnk.get("target") or ""))
                if tnk in reg_by_norm:
                    linked_reg.add(reg_by_norm[tnk])
            for e in registered:
                if _shared_meaningful_name_tokens(m["name"], e["name_or_alias"], extra_ignore=part_ignore):
                    linked_reg.add(e["name_or_alias"])
        has_links = any(m["possible_same_as"] for m in members)
        if len(members) >= 2 or linked_reg or has_links:
            logical_groups.append({
                "group_id": f"grp_{gid_counter}",
                "link_reasons": sorted(reasons[root]) or (["registered_link"] if linked_reg else ["possible_same_as"]),
                "linked_registered_entities": sorted(linked_reg),
                "members": members,
            })
            gid_counter += 1
        else:
            singletons.extend(members)

    inv_groups_map: Dict[str, List[Dict[str, Any]]] = {}
    for item in needs_inv:
        gid = f"inv_{item['staging_id']}"
        try:
            meta = json.loads(item["resolution_notes"] or "{}")
            if isinstance(meta, dict) and meta.get("group_id"):
                gid = str(meta["group_id"])
            item["investigation_meta"] = meta
        except Exception:
            item["investigation_meta"] = {"reason": item["resolution_notes"]}
        inv_groups_map.setdefault(gid, []).append(item)

    return {
        "chat_id": chat_id,
        "total_pending": len(pending),
        "logical_groups": logical_groups,
        "singletons": singletons,
        "needs_investigation_groups": [
            {"group_id": gid, "members": mems} for gid, mems in inv_groups_map.items()
        ],
    }


def defer_staging_to_investigator(
    db_path: str,
    chat_id: str,
    staging_id: int,
    group_id: Optional[str] = None,
    reason: str = "Uncertain from Watchdog data alone",
    candidate_targets: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Mark a pending staging entity as needing snippet-first entity-investigator review."""
    conn = sqlite3.connect(db_path)
    ensure_staging_tables(conn)
    cur = conn.cursor()
    cur.execute("SELECT status FROM staging_entities WHERE staging_id = ? AND chat_id = ?;", (int(staging_id), chat_id))
    row = cur.fetchone()
    if not row:
        conn.close()
        return {"error": f"Staging entity {staging_id} not found for chat {chat_id}."}
    now_iso = datetime.now(timezone.utc).isoformat()
    meta = json.dumps({
        "group_id": group_id or f"inv_{staging_id}",
        "reason": reason,
        "candidate_targets": candidate_targets or [],
    }, ensure_ascii=False)
    cur.execute(
        "UPDATE staging_entities SET status = 'needs_investigation', resolution_notes = ?, reviewed_at = ? "
        "WHERE staging_id = ? AND chat_id = ?;",
        (meta, now_iso, int(staging_id), chat_id),
    )
    conn.commit()
    conn.close()
    return {"status": "needs_investigation", "staging_id": int(staging_id), "group_id": group_id or f"inv_{staging_id}"}


def submit_investigation_findings(db_path: str, chat_id: str, raw_payload: str) -> Dict[str, Any]:
    """Persist entity-investigator snippet verdicts back to staging_entities for final reconciler commit."""
    data = json.loads(raw_payload)
    items = data.get("findings") or data.get("resolutions") or data if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        return {"error": "Payload must be a non-empty JSON array or object with 'findings'."}

    conn = sqlite3.connect(db_path)
    ensure_staging_tables(conn)
    cur = conn.cursor()
    now_iso = datetime.now(timezone.utc).isoformat()
    updated = 0
    for item in items:
        sid = item.get("staging_id")
        if sid is None:
            continue
        verdict = str(item.get("verdict") or "unresolved_ambiguous").strip()
        cand_links = item.get("candidate_targets") or item.get("possible_same_as") or []
        note = json.dumps({
            "investigator_verdict": verdict,
            "target_entity": item.get("target_entity") or item.get("canonical_name") or "",
            "role": item.get("role") or "",
            "circle": item.get("circle") or "",
            "proof": item.get("proof") or item.get("reason") or "",
            "candidate_targets": cand_links,
        }, ensure_ascii=False)
        if verdict == "unresolved_ambiguous" and cand_links:
            cur.execute(
                "UPDATE staging_entities SET status = 'pending', resolution_notes = ?, "
                "possible_same_as_json = ?, reviewed_at = ? WHERE staging_id = ? AND chat_id = ?;",
                (note, json.dumps(cand_links, ensure_ascii=False), now_iso, int(sid), chat_id),
            )
        else:
            cur.execute(
                "UPDATE staging_entities SET status = 'pending', resolution_notes = ?, reviewed_at = ? "
                "WHERE staging_id = ? AND chat_id = ?;",
                (note, now_iso, int(sid), chat_id),
            )
        updated += cur.rowcount
    conn.commit()
    conn.close()
    return {"status": "submitted", "updated_count": updated}


def print_reconcile_groups(report: Dict[str, Any]) -> None:
    """Print human-readable logical reconciliation groups."""
    print(f"=== LOGICAL RECONCILE GROUPS ({len(report['logical_groups'])} groups, {len(report['singletons'])} singletons) [{report['chat_id']}] ===")
    for g in report["logical_groups"]:
        reg_s = f" | registered_links={g['linked_registered_entities']}" if g["linked_registered_entities"] else ""
        print(f"\n[{g['group_id']}] reasons={g['link_reasons']}{reg_s}")
        for m in g["members"]:
            print(f"  - #{m['staging_id']} '{m['name']}' (role={m['role'] or '?'}) anchors={m['msg_anchors'][:5]} attrs={m['attributes'][:6]}")
    if report["singletons"]:
        print(f"\n[singletons: {len(report['singletons'])}]")
        for m in report["singletons"][:20]:
            print(f"  - #{m['staging_id']} '{m['name']}' (role={m['role'] or '?'})")
