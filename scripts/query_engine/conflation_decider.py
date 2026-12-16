"""System-1 automated decision module for anti-conflation and cohort disambiguation."""

import os
import re
import json
import time
import sqlite3
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from itertools import combinations
from typing import Dict, Any, List, Optional, Tuple, Set

try:
    from common.config import load_config, get_api_key
except ImportError:
    from scripts.common.config import load_config, get_api_key

from .entities import get_chat_entities
from .conflation_audit import run_conflation_audit, resolve_entity_cluster
from .conflation_formatting import (
    format_entity_context_for_system1,
    is_anonymous_descriptive_entity,
)

STANDARD_DISTINCT_NOUL_THRESHOLD = 0.50
ANONYMOUS_DISTINCT_NOUL_THRESHOLD = 0.15


def _is_decision_model(model: str) -> bool:
    """Check if model targets the native OpenRouter Decisions API."""
    return any(k in (model or "").lower() for k in ["decider", "decision", "jev", "systemone", "liquid/d"])


def _call_openrouter_decisions(
    state: str,
    questions: Dict[str, Any],
    api_key: str,
    model: str,
    max_retries: int = 3
) -> Dict[str, Any]:
    """Execute decision schema query via OpenRouter Decisions API."""
    url = "https://openrouter.ai/api/alpha/decisions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Conflation System-1 Decider"
    }
    payload = {
        "model": model,
        "state": state,
        "questions": questions
    }
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=35) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("answers", {})
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(2.0 ** attempt)
                continue
            raise RuntimeError(f"OpenRouter Decisions API HTTP {e.code}: {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.5 ** attempt)
                continue
            raise e
    return {}


def _call_openrouter_json(
    messages: List[Dict[str, str]],
    api_key: str,
    model: str,
    max_retries: int = 3
) -> Dict[str, Any]:
    """Execute structured JSON completion via OpenRouter API."""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Conflation System-1 Decider"
    }

    payload = {
        "model": model,
        "messages": messages,
        "response_format": {"type": "json_object"},
        "temperature": 0.0
    }

    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=35) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "{}")
                return json.loads(content)
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(2.0 ** attempt)
                continue
            raise RuntimeError(f"OpenRouter API HTTP {e.code}: {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.5 ** attempt)
                continue
            raise e
    return {}


def evaluate_cohort_system1(
    cohort_title: str,
    members: List[Dict[str, Any]],
    api_key: str,
    model: str
) -> Dict[str, Any]:
    """Evaluate an entire cohort of entities with System-1 to detect duplicates or confirm distinctness."""
    lines = [f"Cohort '{cohort_title}' candidate entities:\n"]
    anon_count = 0
    for idx, m in enumerate(members, 1):
        name = m.get("name_or_alias") or m.get("name", "Unknown")
        role = m.get("verified_role") or m.get("role", "unspecified")
        if is_anonymous_descriptive_entity(str(name), str(role)):
            anon_count += 1
        ctx = format_entity_context_for_system1(m)
        lines.append(f"{idx}. '{name}': Role: {role} | Context: {ctx}")

    noul_threshold = (
        ANONYMOUS_DISTINCT_NOUL_THRESHOLD
        if anon_count >= 2
        else STANDARD_DISTINCT_NOUL_THRESHOLD
    )
    state_text = "\n".join(lines)

    if _is_decision_model(model):
        questions = {
            "are_duplicates_present": {
                "type": "noul",
                "instructions": "Are any two or more entities in this cohort duplicate aliases of the exact same physical person?"
            },
            "cohort_status": {
                "type": "choice",
                "instructions": "Cohort classification",
                "criteria": {
                    "all_distinct": "All entities in this cohort are distinct individuals with unique roles, backgrounds, or contexts",
                    "duplicates_detected": "One or more entities in this cohort plausibly refer to the same person"
                }
            }
        }
        answers = _call_openrouter_decisions(state_text, questions, api_key, model=model)
        noul_prob = float(answers.get("are_duplicates_present", {}).get("noul", 0.0))
        choice_val = answers.get("cohort_status", {}).get("choice", "all_distinct")
        if choice_val == "all_distinct" and noul_prob < noul_threshold:
            return {
                "cohort_status": "all_distinct",
                "duplicates_to_merge": [],
                "noul": round(noul_prob, 3),
                "threshold_used": noul_threshold,
                "distinct_reason": f"System-1 Decider confirmed all distinct (noul={noul_prob:.3f}, threshold={noul_threshold:.2f})"
            }
        else:
            return {
                "cohort_status": "duplicates_detected",
                "duplicates_to_merge": [],
                "noul": round(noul_prob, 3),
                "threshold_used": noul_threshold,
                "distinct_reason": f"System-1 Decider flagged duplicate risk (noul={noul_prob:.3f}, threshold={noul_threshold:.2f})"
            }

    lines.append(
        "\nTASK:\n"
        "Determine:\n"
        "1. Are ANY two entities in this cohort suspected to be duplicate aliases of the exact same physical person?\n"
        "2. Or is the entire cohort confirmed to consist of distinct individuals?\n\n"
        "Respond strictly with JSON schema:\n"
        "{\n"
        '  "cohort_status": "all_distinct" | "duplicates_detected",\n'
        '  "duplicates_to_merge": [\n'
        '    {"source": string, "target": string, "reason": string}\n'
        "  ],\n"
        '  "distinct_reason": string (concise explanation of differentiating factors)\n'
        "}"
    )

    messages = [
        {"role": "system", "content": "You are a native System-1 entity conflation decider. Respond ONLY with valid JSON."},
        {"role": "user", "content": "\n".join(lines)}
    ]

    return _call_openrouter_json(messages, api_key, model=model)


def evaluate_pair_system1(
    e1: Dict[str, Any],
    e2: Dict[str, Any],
    api_key: str,
    model: str
) -> Dict[str, Any]:
    """Evaluate an isolated pair of entities with System-1."""
    name1 = e1.get('name') or e1.get('name_or_alias')
    role1 = e1.get('role') or e1.get('verified_role')
    desc1 = format_entity_context_for_system1(e1)

    name2 = e2.get('name') or e2.get('name_or_alias')
    role2 = e2.get('role') or e2.get('verified_role')
    desc2 = format_entity_context_for_system1(e2)

    is_anon = (
        is_anonymous_descriptive_entity(str(name1 or ""), str(role1 or ""))
        or is_anonymous_descriptive_entity(str(name2 or ""), str(role2 or ""))
    )
    noul_threshold = (
        ANONYMOUS_DISTINCT_NOUL_THRESHOLD if is_anon else STANDARD_DISTINCT_NOUL_THRESHOLD
    )

    state_text = (
        f"Entity 1:\nName: '{name1}'\nRole: {role1}\nContext: {desc1}\n\n"
        f"Entity 2:\nName: '{name2}'\nRole: {role2}\nContext: {desc2}"
    )

    if _is_decision_model(model):
        questions = {
            "are_same_person": {
                "type": "noul",
                "instructions": "Could Entity 1 and Entity 2 be the exact same human being / duplicate alias, or is there potential ambiguity?"
            },
            "verdict": {
                "type": "choice",
                "instructions": "Select the evaluation verdict",
                "criteria": {
                    "obviously_distinct": "Different people with clearly distinct identities, roles, or relationships",
                    "genuine_ambiguity": "Potential conflict, shared identity, or alias collision requiring investigation"
                }
            }
        }
        answers = _call_openrouter_decisions(state_text, questions, api_key, model=model)
        noul_prob = float(answers.get("are_same_person", {}).get("noul", 0.0))
        choice_obj = answers.get("verdict", {})
        verdict = choice_obj.get("choice", "obviously_distinct")
        confidence = float(choice_obj.get("confidence", 1.0 - noul_prob))

        if verdict == "obviously_distinct" and noul_prob < noul_threshold:
            return {
                "is_duplicate": False,
                "verdict": "obviously_distinct",
                "confidence": confidence,
                "noul": round(noul_prob, 3),
                "threshold_used": noul_threshold,
                "reason": f"System-1 Decider verified distinct identities (noul={noul_prob:.3f}, threshold={noul_threshold:.2f})"
            }
        else:
            return {
                "is_duplicate": noul_prob >= 0.8,
                "verdict": "genuine_ambiguity",
                "confidence": confidence,
                "noul": round(noul_prob, 3),
                "threshold_used": noul_threshold,
                "reason": f"System-1 Decider flagged genuine ambiguity (noul={noul_prob:.3f}, threshold={noul_threshold:.2f})"
            }

    prompt = (
        "You are a native System-1 entity conflation decider.\n"
        "Evaluate whether candidate entities could plausibly be the SAME physical human being "
        "(real conflation / duplicate alias risk), or are CLEARLY DISTINCT individuals.\n\n"
        f"{state_text}\n\n"
        "Respond strictly with JSON schema:\n"
        "{\n"
        '  "is_duplicate": boolean,\n'
        '  "verdict": "obviously_distinct" | "genuine_ambiguity",\n'
        '  "confidence": float,\n'
        '  "reason": string\n'
        "}"
    )

    messages = [
        {"role": "system", "content": "Respond ONLY with a valid JSON object matching the requested schema."},
        {"role": "user", "content": prompt}
    ]

    return _call_openrouter_json(messages, api_key, model=model)


def _record_distinct_pair_sqlite(
    db_path: str,
    chat_id: str,
    name_a: str,
    name_b: str,
    now_iso: str,
    reason: str,
) -> None:
    """Persist a verified_distinct entity pair in SQLite."""
    p1, p2 = sorted([name_a, name_b])
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO entity_disambiguation_pairs (chat_id, entity_a, entity_b, status, audited_at, reason)
        VALUES (?, ?, ?, 'verified_distinct', ?, ?)
        ON CONFLICT(chat_id, entity_a, entity_b) DO UPDATE SET
            status = 'verified_distinct', audited_at = ?, reason = ?;
        """, (chat_id, p1, p2, now_iso, reason, now_iso, reason))
        conn.commit()
    finally:
        conn.close()


def auto_triage_conflations(
    db_path: str,
    chat_id: str,
    model: Optional[str] = None,
    dry_run: bool = False
) -> Dict[str, Any]:
    """Automatically audit, evaluate, and resolve conflation risks via System 1."""
    config = load_config()
    api_key = get_api_key(config)
    if not api_key:
        return {"error": "OpenRouter API key missing. Configure in config/embeddings_config.json"}

    raw_model = model or config.get("triage_model")
    if not raw_model:
        return {"error": "No triage model specified via --conflation-model or configured in config/embeddings_config.json"}
    chosen_model = raw_model.strip()

    start_time = time.time()
    audit_res = run_conflation_audit(db_path, chat_id)
    clusters = audit_res.get("clusters", [])
    all_pairs = audit_res.get("collision_pairs", [])

    all_entities = get_chat_entities(db_path, chat_id=chat_id)
    entities_by_name = {e["name_or_alias"].lower(): e for e in all_entities}

    resolved_clusters = []
    drilled_down_clusters = []
    flagged_merges = []
    resolved_pairs_count = 0
    processed_cluster_pairs: Set[Tuple[str, str]] = set()
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Process clusters (cohort check -> pairwise drill-down on duplicate risk)
    for cl in clusters:
        cid = cl["cluster_id"]
        members_names = cl["members"]
        members_objs = [entities_by_name.get(m.lower(), {"name_or_alias": m}) for m in members_names]

        res = evaluate_cohort_system1(cl["title"], members_objs, api_key, model=chosen_model)
        status = res.get("cohort_status", "all_distinct")
        distinct_reason = res.get("distinct_reason", "System-1 verified distinct cohort members.")

        if status == "all_distinct":
            for p in cl.get("pairs", []):
                processed_cluster_pairs.add(tuple(sorted([p["entity_1"]["name"].lower(), p["entity_2"]["name"].lower()])))
            for n1, n2 in combinations(members_names, 2):
                processed_cluster_pairs.add(tuple(sorted([n1.lower(), n2.lower()])))
            if not dry_run:
                resolve_res = resolve_entity_cluster(db_path, chat_id, cid, distinct_reason)
                prs = resolve_res.get("pairs_recorded", cl.get("unresolved_pair_count", 0))
            else:
                prs = cl.get("unresolved_pair_count", 0)

            resolved_clusters.append({
                "cluster_id": cid,
                "title": cl["title"],
                "member_count": len(members_names),
                "pairs_resolved": prs,
                "reason": distinct_reason
            })
            resolved_pairs_count += prs
        else:
            raw_pairs = cl.get("pairs", [])
            pair_items: List[Tuple[str, str, Dict[str, Any], Dict[str, Any]]] = []
            if raw_pairs:
                for p in raw_pairs:
                    e1_raw = p["entity_1"]
                    e2_raw = p["entity_2"]
                    n1 = e1_raw["name"]
                    n2 = e2_raw["name"]
                    pair_items.append((
                        n1,
                        n2,
                        entities_by_name.get(n1.lower(), e1_raw),
                        entities_by_name.get(n2.lower(), e2_raw),
                    ))
            else:
                for n1, n2 in combinations(members_names, 2):
                    pair_items.append((
                        n1,
                        n2,
                        entities_by_name.get(n1.lower(), {"name_or_alias": n1}),
                        entities_by_name.get(n2.lower(), {"name_or_alias": n2}),
                    ))

            if len(pair_items) <= 1:
                pair_results = [
                    evaluate_pair_system1(e1_obj, e2_obj, api_key, model=chosen_model)
                    for _, _, e1_obj, e2_obj in pair_items
                ]
            else:
                with ThreadPoolExecutor(max_workers=6) as pool:
                    pair_results = list(pool.map(
                        lambda item: evaluate_pair_system1(item[2], item[3], api_key, model=chosen_model),
                        pair_items,
                    ))

            cluster_resolved_pairs = 0
            cluster_flagged_pairs = 0
            for (n1, n2, _, _), pair_res in zip(pair_items, pair_results):
                processed_cluster_pairs.add(tuple(sorted([n1.lower(), n2.lower()])))
                verdict = pair_res.get("verdict", "obviously_distinct")
                pair_reason = pair_res.get("reason", "System-1 pairwise evaluation.")
                if verdict == "obviously_distinct" and not pair_res.get("is_duplicate", False):
                    if not dry_run:
                        _record_distinct_pair_sqlite(db_path, chat_id, n1, n2, now_iso, pair_reason)
                    cluster_resolved_pairs += 1
                    resolved_pairs_count += 1
                else:
                    flagged_merges.append({
                        "source": n1,
                        "target": n2,
                        "reason": pair_reason,
                        "cluster": cid,
                        "noul": pair_res.get("noul"),
                    })
                    cluster_flagged_pairs += 1

            drilled_down_clusters.append({
                "cluster_id": cid,
                "title": cl["title"],
                "member_count": len(members_names),
                "cohort_reason": distinct_reason,
                "pairs_evaluated": len(pair_items),
                "pairs_resolved": cluster_resolved_pairs,
                "pairs_flagged": cluster_flagged_pairs,
            })

    # 2. Process isolated high-risk pairs not already covered by any cluster
    isolated_pairs = [
        p for p in all_pairs
        if p["risk_level"] == "HIGH_RISK"
        and tuple(sorted([p["entity_1"]["name"].lower(), p["entity_2"]["name"].lower()])) not in processed_cluster_pairs
    ]

    resolved_isolated = []
    iso_items = [
        (
            p["entity_1"]["name"],
            p["entity_2"]["name"],
            entities_by_name.get(p["entity_1"]["name"].lower(), p["entity_1"]),
            entities_by_name.get(p["entity_2"]["name"].lower(), p["entity_2"]),
        )
        for p in isolated_pairs
    ]
    if len(iso_items) <= 1:
        iso_results = [evaluate_pair_system1(e1_f, e2_f, api_key, model=chosen_model) for _, _, e1_f, e2_f in iso_items]
    else:
        with ThreadPoolExecutor(max_workers=6) as pool:
            iso_results = list(pool.map(lambda it: evaluate_pair_system1(it[2], it[3], api_key, model=chosen_model), iso_items))

    for (n1, n2, _, _), res in zip(iso_items, iso_results):
        verdict = res.get("verdict", "obviously_distinct")
        reason = res.get("reason", "System-1 verified distinct.")
        if verdict == "obviously_distinct" and not res.get("is_duplicate", False):
            if not dry_run:
                _record_distinct_pair_sqlite(db_path, chat_id, n1, n2, now_iso, reason)
            resolved_isolated.append({"entity_1": n1, "entity_2": n2, "reason": reason})
            resolved_pairs_count += 1
        else:
            flagged_merges.append({"source": n1, "target": n2, "reason": reason})

    elapsed = round(time.time() - start_time, 2)

    return {
        "status": "completed",
        "chat_id": chat_id,
        "model": chosen_model,
        "elapsed_seconds": elapsed,
        "resolved_clusters_count": len(resolved_clusters),
        "resolved_clusters": resolved_clusters,
        "drilled_down_clusters_count": len(drilled_down_clusters),
        "drilled_down_clusters": drilled_down_clusters,
        "resolved_isolated_pairs_count": len(resolved_isolated),
        "resolved_isolated_pairs": resolved_isolated,
        "total_pairs_recorded": resolved_pairs_count,
        "flagged_merges": flagged_merges,
        "dry_run": dry_run
    }
