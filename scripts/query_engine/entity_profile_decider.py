"""System-1 Third-Party Entity Full-Archive Scanner and Grounding Decider.

Scans ALL threads of a chat via OpenRouter Decisions API (no FTS5/metadata pre-filter
that could miss indirect references, pronouns, or aliases), evaluating:
  - Presence probability (`is_entity_present` >= 0.45) with negative boundaries
  - Module A: Biographical Salience (`biographical_salience`, score 0-4)
  - Module B: Relational Depth (`relational_depth`, score 0-4)
For multi-entity queues (`--entity-profile-queue`), runs a fast parallel multi-entity
System-1 presence sweep across all threads first, then scores only matched threads.
"""

import json
import sqlite3
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple, Set

from common.config import load_config, get_api_key
from .sharding import _extract_clean_aliases
from .entity_profile_data import (
    _extract_negative_boundaries,
    _load_entity_metadata,
    _load_entity_profile_context,
    _load_thread_transcripts,
    _format_transcript,
)
from .entity_profile_formatters import (
    print_entity_profile_map_report,
    print_entity_profile_queue_report,
)
from .profiler_batching import (
    build_balanced_shards,
    load_entity_profile_queue_cache,
    save_entity_profile_queue_cache,
    split_cached_queue_entities,
)

DEFAULT_CONCURRENCY = 6
MULTI_ENTITY_CHUNK_SIZE = 25


def _resolve_triage_model(cfg: Dict[str, Any]) -> str:
    """Resolve mandatory System-1 decider model from config without silent fallbacks."""
    model = (cfg.get("triage_model") or "").strip()
    if not model:
        raise ValueError("Missing 'triage_model' in config/embeddings_config.json.")
    return model


def _call_decisions_api(payload: Dict[str, Any], api_key: str, max_retries: int = 5) -> Dict[str, Any]:
    """Execute POST request to OpenRouter Decisions API with retry backoff."""
    url = "https://openrouter.ai/api/alpha/decisions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "System-1 Entity Profile Decider"
    }
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(3.0 * (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Decisions API HTTP {e.code}: {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.2 ** attempt)
                continue
            raise e
    raise RuntimeError(f"OpenRouter Decisions API failed after {max_retries} attempts.")


def evaluate_entity_thread_system1(
    conn: Optional[sqlite3.Connection],
    chat_id: str,
    thread_id: str,
    entity_name: str,
    aliases: Set[str],
    api_key: str,
    model: str,
    min_salience: float = 0.8,
    role: str = "",
    negative_boundaries: Optional[List[str]] = None,
    rows: Optional[List[Tuple[Any, ...]]] = None,
    context: str = "",
) -> Optional[Dict[str, Any]]:
    """Evaluate a thread for an entity using System-1 dual-gate filtering.

    A thread qualifies only if:
      P(is_entity_present) >= 0.45 AND max(relational_depth, biographical_salience) >= min_salience
    """
    if rows is None:
        if conn is None:
            return None
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, date, sender, text FROM messages
            WHERE chat_id = ? AND thread_id = ?
            ORDER BY date ASC LIMIT 80;
            """,
            (chat_id, thread_id),
        )
        rows = cur.fetchall()
    if not rows:
        return None

    state_text = _format_transcript(rows)
    alias_str = ", ".join([f"'{a}'" for a in sorted(aliases) if len(a) >= 2])
    header_parts = [f"TARGET ENTITY: '{entity_name}'"]
    if role:
        header_parts.append(f"Verified Role: {role}")
    if alias_str:
        header_parts.append(f"Known Aliases/Patterns: {alias_str}")
    if context:
        header_parts.append(f"Context: {context}")
    if negative_boundaries:
        header_parts.append(f"Negative Boundaries (DO NOT conflate): {'; '.join(negative_boundaries)}")

    state_payload = (
        " | ".join(header_parts)
        + f"\n\nCONVERSATION TRANSCRIPT (Thread {thread_id}):\n{state_text}"
    )

    payload = {
        "model": model,
        "state": state_payload,
        "questions": {
            "is_entity_present": {
                "type": "noul",
                "instructions": (
                    f"Is target entity '{entity_name}' (including indirect references, pronouns, or role mentions, "
                    "while respecting any Negative Boundaries) discussed or present in this exchange?"
                )
            },
            "relational_depth": {
                "type": "score",
                "instructions": (
                    "Rate the psychological and interpersonal salience of this entity to the subject "
                    "(0: passing mention/tangential, 2: personal interaction/disclosure, "
                    "4: pivotal turning point/trauma/major conflict)."
                ),
                "criteria": [
                    "Passing mention / tangential reference / casual background presence",
                    "Casual discussion or minor anecdote without emotional stakes",
                    "Personal interaction, disclosure, or emotional reflection",
                    "Significant conflict, attachment dynamic, or authority struggle",
                    "Pivotal turning point, major rupture, or trauma"
                ]
            },
            "biographical_salience": {
                "type": "score",
                "instructions": (
                    f"Rate whether this thread reveals substantive biographical facts, life milestones, "
                    f"health, or socio-economic circumstances of '{entity_name}'."
                ),
                "criteria": [
                    "Pure daily noise, trivial routine chores, or passing greetings",
                    "Minor habit, hobby, or temporary mundane detail",
                    "Substantive personal fact (profession, residence, lifestyle, relationship status)",
                    "Major life fact (serious illness/health, retirement, relocation, job change)",
                    "Foundational biographical milestone or life-altering event"
                ]
            }
        }
    }

    res = _call_decisions_api(payload, api_key)
    decisions = res.get("decisions") or res.get("answers") or {}

    present_data = decisions.get("is_entity_present", {})
    p_present = float(present_data.get("probability", present_data.get("noul", 0.0)))
    rel_score = float(decisions.get("relational_depth", {}).get("score", 0.0))
    bio_score = float(decisions.get("biographical_salience", {}).get("score", 0.0))
    max_salience = max(rel_score, bio_score)

    if p_present < 0.45 or max_salience < min_salience:
        return None

    quote_preview = ""
    for r in rows:
        msg_text = r[3] or ""
        lower_t = msg_text.lower()
        if any(a.lower() in lower_t for a in aliases if len(a) >= 2) or entity_name.lower() in lower_t:
            quote_preview = f"[#{r[0]} | {r[1]}]: {msg_text[:120].strip()}"
            break
    if not quote_preview and rows:
        quote_preview = f"[#{rows[0][0]} | {rows[0][1]}]: {(rows[0][3] or '')[:120].strip()}"

    def _extract_locate_text(key: str) -> str:
        obj = decisions.get(key)
        return (obj.get("text") or "").strip() if isinstance(obj, dict) else ""

    return {
        "thread_id": thread_id,
        "confidence": round(p_present, 3),
        "relational_depth": round(rel_score, 2),
        "biographical_salience": round(bio_score, 2),
        "max_salience": round(max_salience, 2),
        "quote_preview": quote_preview,
        "module_a_bio": {
            "occupation": _extract_locate_text("occupation_job"),
            "location": _extract_locate_text("geographic_origin"),
            "markers": _extract_locate_text("biographical_markers")
        },
        "module_b_relational": {
            "anchor_quote": _extract_locate_text("relational_anchor_quote")
        }
    }


def _sweep_all_threads_multi_entity_system1(
    transcripts: List[Tuple[str, List[Tuple[Any, ...]]]],
    entity_specs: List[Dict[str, Any]],
    api_key: str,
    model: str,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> Dict[str, List[str]]:
    """Pass-1 full-archive System-1 sweep: test all entities per thread in parallel."""
    hits_by_entity: Dict[str, List[str]] = {e["name"]: [] for e in entity_specs}
    if not transcripts or not entity_specs:
        return hits_by_entity

    chunks = [
        entity_specs[i : i + MULTI_ENTITY_CHUNK_SIZE]
        for i in range(0, len(entity_specs), MULTI_ENTITY_CHUNK_SIZE)
    ]

    def _eval_chunk(tid: str, rows: List[Tuple[Any, ...]], chunk: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
        dir_lines = []
        questions: Dict[str, Any] = {}
        for idx, spec in enumerate(chunk):
            alias_s = ", ".join(sorted(spec["aliases"]))
            ctx_s = f" | Context: {spec['context'][:160]}" if spec.get("context") else ""
            bounds_s = f" | Boundaries: {'; '.join(spec['boundaries'])}" if spec["boundaries"] else ""
            dir_lines.append(f"- e_{idx}: '{spec['name']}' (Role: {spec['role'] or 'unknown'} | Aliases: {alias_s}{ctx_s}{bounds_s})")
            questions[f"e_{idx}"] = {
                "type": "noul",
                "instructions": (
                    f"Is entity '{spec['name']}' (Role: {spec['role'] or 'unknown'}, including indirect/pronoun "
                    "references while respecting any Boundaries) discussed or present in this thread?"
                ),
            }

        state_payload = (
            "REGISTERED ENTITIES DIRECTORY:\n"
            + "\n".join(dir_lines)
            + f"\n\nCONVERSATION TRANSCRIPT (Thread {tid}):\n{_format_transcript(rows)}"
        )
        res = _call_decisions_api({"model": model, "state": state_payload, "questions": questions}, api_key)
        decisions = res.get("decisions") or res.get("answers") or {}
        matched: List[str] = []
        for idx, spec in enumerate(chunk):
            ans = decisions.get(f"e_{idx}", {})
            prob = float(ans.get("probability", ans.get("noul", 0.0)))
            if prob >= 0.45:
                matched.append(spec["name"])
        return tid, matched

    tasks = [(tid, rows, chunk) for tid, rows in transcripts for chunk in chunks]
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as executor:
        futures = [executor.submit(_eval_chunk, tid, rows, chunk) for tid, rows, chunk in tasks]
        for fut in as_completed(futures):
            tid, matched_names = fut.result()
            for name in matched_names:
                hits_by_entity[name].append(tid)

    # Preserve chronological order matching `transcripts`
    order_idx = {tid: i for i, (tid, _) in enumerate(transcripts)}
    for name in hits_by_entity:
        hits_by_entity[name] = sorted(set(hits_by_entity[name]), key=lambda t: order_idx.get(t, 0))
    return hits_by_entity


def map_entity_profile_system1(
    conn: sqlite3.Connection,
    chat_id: str,
    entity_name: str,
    batch_size: int = 25,
    min_salience: float = 0.8,
    concurrency: int = DEFAULT_CONCURRENCY,
    candidate_thread_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Execute full-archive System-1 entity thread scanning and dual-gate filtering.

    When `candidate_thread_ids` is None (default), scans EVERY thread in `chat_id`
    via System 1 in parallel without FTS5 or metadata pre-filtering.
    """
    cfg = load_config()
    api_key = get_api_key(cfg)
    model = _resolve_triage_model(cfg)

    aliases = _extract_clean_aliases(conn, chat_id, entity_name)
    profile_ctx = _load_entity_profile_context(conn, chat_id, entity_name)
    role = profile_ctx["role"]
    boundaries = profile_ctx["boundaries"]
    context = profile_ctx["context"]
    anchor_thread_ids = profile_ctx["anchor_thread_ids"]
    transcripts = _load_thread_transcripts(conn, chat_id, thread_ids=candidate_thread_ids)

    evaluated_threads: List[Dict[str, Any]] = []
    bio_accum: Dict[str, Set[str]] = {"occupations": set(), "locations": set(), "markers": set()}

    if transcripts:
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as executor:
            futures = [
                executor.submit(
                    evaluate_entity_thread_system1,
                    None,
                    chat_id,
                    tid,
                    entity_name,
                    aliases,
                    api_key,
                    model,
                    min_salience,
                    role,
                    boundaries,
                    rows,
                    context,
                )
                for tid, rows in transcripts
            ]
            for fut in as_completed(futures):
                eval_res = fut.result()
                if eval_res:
                    evaluated_threads.append(eval_res)
                    bio = eval_res["module_a_bio"]
                    if bio["occupation"]:
                        bio_accum["occupations"].add(bio["occupation"])
                    if bio["location"]:
                        bio_accum["locations"].add(bio["location"])
                    if bio["markers"]:
                        bio_accum["markers"].add(bio["markers"])

    found_tids = {t["thread_id"] for t in evaluated_threads}
    for anchor_tid in anchor_thread_ids:
        if anchor_tid not in found_tids:
            evaluated_threads.append({
                "thread_id": anchor_tid,
                "confidence": 1.0,
                "relational_depth": round(min_salience, 2),
                "biographical_salience": round(min_salience, 2),
                "max_salience": round(min_salience, 2),
                "quote_preview": "",
                "anchor_guaranteed": True,
                "module_a_bio": {"occupation": "", "location": "", "markers": ""},
                "module_b_relational": {"anchor_quote": ""},
            })
            found_tids.add(anchor_tid)

    sorted_threads = sorted(
        evaluated_threads,
        key=lambda x: (x.get("max_salience", 0.0), x.get("relational_depth", 0.0)),
        reverse=True,
    )

    shards = []
    if len(sorted_threads) > batch_size:
        for idx, chunk in enumerate(build_balanced_shards(sorted_threads, max_shard_size=batch_size), 1):
            shards.append({
                "shard_id": idx,
                "thread_ids": [t["thread_id"] for t in chunk],
                "avg_salience": round(sum(t.get("max_salience", 0.0) for t in chunk) / len(chunk), 2),
                "avg_depth": round(sum(t.get("relational_depth", 0.0) for t in chunk) / len(chunk), 2),
            })

    return {
        "chat_id": chat_id,
        "entity_name": entity_name,
        "aliases": sorted(list(aliases)),
        "scan_mode": "full_archive_system1" if candidate_thread_ids is None else "pre_screened_system1",
        "total_candidates_scanned": len(transcripts),
        "total_threads_found": len(sorted_threads),
        "min_salience_threshold": min_salience,
        "module_a_factsheet": {
            "occupations": list(bio_accum["occupations"]),
            "locations": list(bio_accum["locations"]),
            "biographical_markers": list(bio_accum["markers"]),
        },
        "threads": sorted_threads,
        "shards": shards,
        "sharding_recommended": len(sorted_threads) > batch_size,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def build_entity_profile_queue(
    conn: sqlite3.Connection,
    chat_id: str,
    batch_size: int = 25,
    min_salience: float = 0.8,
    concurrency: int = DEFAULT_CONCURRENCY,
    include_interlocutor: bool = False,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Batch full-archive System-1 scan of registered third-party entities into a Phase B queue."""
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(chat_entities);")
    ce_cols = {r[1] for r in cur.fetchall()}
    has_circle = "social_circle" in ce_cols
    circle_select = "COALESCE(social_circle, 'subject')" if has_circle else "'subject'"
    circle_filter = (
        "AND LOWER(COALESCE(social_circle, 'subject')) NOT IN ('interlocutor', 'participant')"
        if (has_circle and not include_interlocutor)
        else ""
    )
    cur.execute(
        f"""
        SELECT entity_id, name_or_alias, verified_role, notes, {circle_select}
        FROM chat_entities
        WHERE chat_id = ? AND LOWER(name_or_alias) != 'interlocutor_dyad'
          AND LOWER(COALESCE(verified_role, '')) NOT IN ('chat subject', 'primary interlocutor', 'primary interlocutor dyad')
          {circle_filter}
        ORDER BY name_or_alias ASC;
        """,
        (chat_id,),
    )
    rows = cur.fetchall()
    profile_contexts = {name: _load_entity_profile_context(conn, chat_id, name) for _, name, _, _, _ in rows}
    cached = None if force_refresh else load_entity_profile_queue_cache(conn, chat_id)
    reused_items, scan_rows = split_cached_queue_entities(cached, rows, min_salience, profile_contexts)

    hits_by_entity: Optional[Dict[str, List[str]]] = None
    if len(scan_rows) > 1:
        cfg = load_config()
        api_key = get_api_key(cfg)
        model = _resolve_triage_model(cfg)
        transcripts = _load_thread_transcripts(conn, chat_id)
        entity_specs = [
            {
                "name": name,
                "role": profile_contexts[name]["role"] or (role or "").strip(),
                "aliases": _extract_clean_aliases(conn, chat_id, name),
                "context": profile_contexts[name]["context"],
                "boundaries": profile_contexts[name]["boundaries"],
            }
            for _, name, role, _, _ in scan_rows
        ]
        hits_by_entity = _sweep_all_threads_multi_entity_system1(
            transcripts, entity_specs, api_key, model, concurrency=concurrency
        )

    scanned_items: List[Dict[str, Any]] = []
    for entity_id, name, role, notes, circle in scan_rows:
        anchor_tids = profile_contexts[name]["anchor_thread_ids"]
        if hits_by_entity is not None:
            matched_tids = list(dict.fromkeys(hits_by_entity.get(name, []) + anchor_tids))
            if matched_tids:
                pm = map_entity_profile_system1(
                    conn, chat_id, name, batch_size=batch_size, min_salience=min_salience,
                    concurrency=concurrency, candidate_thread_ids=matched_tids,
                )
            else:
                pm = {"aliases": sorted(list(_extract_clean_aliases(conn, chat_id, name))), "threads": []}
        else:
            pm = map_entity_profile_system1(conn, chat_id, name, batch_size=batch_size, min_salience=min_salience)
        tids = [t["thread_id"] for t in pm.get("threads", [])]
        scanned_items.append({
            "entity_id": entity_id,
            "name": name,
            "role": role or "unknown",
            "circle": (circle or "subject").strip().lower(),
            "salient_count": len(tids),
            "salient_thread_ids": tids,
            "aliases": pm.get("aliases", []),
            "negative_boundaries": profile_contexts[name]["boundaries"],
        })

    queue = sorted(reused_items + scanned_items, key=lambda x: x["name"].lower())
    result = {
        "chat_id": chat_id,
        "min_salience_threshold": min_salience,
        "entity_count": len(queue),
        "cache_reused": len(reused_items),
        "newly_scanned": len(scan_rows),
        "queue": queue,
    }
    save_entity_profile_queue_cache(conn, chat_id, result)
    return result
