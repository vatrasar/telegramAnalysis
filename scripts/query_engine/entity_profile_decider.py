"""System-1 Third-Party Entity Pre-Mapping and Grounding Decider.

Pre-maps candidate threads for a third-party entity using clean aliases,
evaluating both:
  - Module A: Biographical Factsheet (occupation, location, age/health markers, status)
  - Module B: Relational Dynamic with Subject (relational depth 1-5, conflict axis, quote)
Partitions verified threads into structured shard packages for entity-shard-auditor subagents.
"""

import json
import re
import sqlite3
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple, Set

from common.config import load_config, get_api_key
from .sharding import _extract_clean_aliases, find_entity_threads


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
    return {}


def evaluate_entity_thread_system1(
    conn: sqlite3.Connection,
    chat_id: str,
    thread_id: str,
    entity_name: str,
    aliases: Set[str],
    api_key: str,
    model: str,
    min_salience: float = 0.8
) -> Optional[Dict[str, Any]]:
    """Evaluate a candidate thread for an entity using System-1 dual-gate filtering.
    
    Evaluates:
      1. is_entity_present (calibrated probability)
      2. relational_depth (score 0-4: psychological / interpersonal stakes)
      3. biographical_salience (score 0-4: persistent life milestones vs daily noise)
    
    A thread is qualified only if:
      P(is_entity_present) >= 0.45 AND max(relational_depth, biographical_salience) >= min_salience
    """
    cur = conn.cursor()
    cur.execute("""
    SELECT id, date, sender, text FROM messages
    WHERE chat_id = ? AND thread_id = ?
    ORDER BY date ASC LIMIT 80;
    """, (chat_id, thread_id))
    rows = cur.fetchall()
    if not rows:
        return None

    transcript_lines = [f"[#{r[0]} | {r[1]} | {r[2]}]: {r[3][:250]}" for r in rows if r[3]]
    state_text = "\n".join(transcript_lines)[:24000]

    alias_str = ", ".join([f"'{a}'" for a in aliases if len(a) >= 2])
    state_payload = (
        f"TARGET ENTITY: '{entity_name}' (Known Aliases/Patterns: {alias_str})\n\n"
        f"CONVERSATION TRANSCRIPT (Thread {thread_id}):\n{state_text}"
    )

    payload = {
        "model": model,
        "state": state_payload,
        "questions": {
            "is_entity_present": {
                "type": "noul",
                "instructions": f"Is target entity '{entity_name}' or their relationship with the subject discussed or present in this exchange?"
            },
            "relational_depth": {
                "type": "score",
                "instructions": "Rate the psychological and interpersonal salience of this entity to the subject (0: passing mention/tangential, 2: personal interaction/disclosure, 4: pivotal turning point/trauma/major conflict).",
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
                "instructions": f"Rate whether this thread reveals substantive biographical facts, life milestones, health, or socio-economic circumstances of '{entity_name}'.",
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
    
    # Extract calibrated probability and rubric scores
    present_data = decisions.get("is_entity_present", {})
    p_present = float(present_data.get("probability", present_data.get("noul", 0.0)))
    rel_score = float(decisions.get("relational_depth", {}).get("score", 0.0))
    bio_score = float(decisions.get("biographical_salience", {}).get("score", 0.0))
    max_salience = max(rel_score, bio_score)

    # Dual-gate filter: must be verified present AND exceed minimum salience threshold
    if p_present < 0.45 or max_salience < min_salience:
        return None

    # Find earliest dialogue mention preview for reporting
    quote_preview = ""
    for r in rows:
        msg_text = r[3] or ""
        lower_t = msg_text.lower()
        if any(a.lower() in lower_t for a in aliases if len(a) >= 2) or entity_name.lower() in lower_t:
            quote_preview = f"[#{r[0]} | {r[1]}]: {msg_text[:120].strip()}"
            break
    if not quote_preview and rows:
        quote_preview = f"[#{rows[0][0]} | {rows[0][1]}]: {rows[0][3][:120].strip()}"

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


def map_entity_profile_system1(
    conn: sqlite3.Connection,
    chat_id: str,
    entity_name: str,
    batch_size: int = 15,
    min_salience: float = 0.8
) -> Dict[str, Any]:
    """Execute complete automated System-1 entity thread pre-mapping and dual-gate filtering."""
    cfg = load_config()
    api_key = get_api_key(cfg)
    model = (
        cfg.get("triage_model")
        or cfg.get("models", {}).get("system1_decider")
        or "~perplexity/pplx-decider-latest"
    )

    aliases = _extract_clean_aliases(conn, chat_id, entity_name)
    raw_threads = find_entity_threads(conn, chat_id, entity_name)

    evaluated_threads: List[Dict[str, Any]] = []
    bio_accum = {"occupations": set(), "locations": set(), "markers": set()}

    for t_item in raw_threads:
        tid = t_item.get("thread_id") if isinstance(t_item, dict) else str(t_item)
        eval_res = evaluate_entity_thread_system1(
            conn, chat_id, tid, entity_name, aliases, api_key, model, min_salience=min_salience
        )
        time.sleep(0.8)
        if eval_res:
            evaluated_threads.append(eval_res)
            bio = eval_res["module_a_bio"]
            if bio["occupation"]: bio_accum["occupations"].add(bio["occupation"])
            if bio["location"]: bio_accum["locations"].add(bio["location"])
            if bio["markers"]: bio_accum["markers"].add(bio["markers"])

    # Sort threads descending by max_salience (primary) and relational_depth (secondary)
    sorted_threads = sorted(
        evaluated_threads,
        key=lambda x: (x.get("max_salience", 0.0), x.get("relational_depth", 0.0)),
        reverse=True
    )

    # Shard packaging if thread volume exceeds batch_size
    shards = []
    if len(sorted_threads) > batch_size:
        for i in range(0, len(sorted_threads), batch_size):
            chunk = sorted_threads[i : i + batch_size]
            shards.append({
                "shard_id": (i // batch_size) + 1,
                "thread_ids": [t["thread_id"] for t in chunk],
                "avg_salience": round(sum(t.get("max_salience", 0.0) for t in chunk) / len(chunk), 2),
                "avg_depth": round(sum(t.get("relational_depth", 0.0) for t in chunk) / len(chunk), 2)
            })

    return {
        "chat_id": chat_id,
        "entity_name": entity_name,
        "aliases": sorted(list(aliases)),
        "total_candidates_scanned": len(raw_threads),
        "total_threads_found": len(sorted_threads),
        "min_salience_threshold": min_salience,
        "module_a_factsheet": {
            "occupations": list(bio_accum["occupations"]),
            "locations": list(bio_accum["locations"]),
            "biographical_markers": list(bio_accum["markers"])
        },
        "threads": sorted_threads,
        "shards": shards,
        "sharding_recommended": len(sorted_threads) > batch_size,
        "generated_at": datetime.now(timezone.utc).isoformat()
    }


def print_entity_profile_map_report(profile_map: Dict[str, Any]) -> None:
    """Print readable terminal report of entity pre-mapping and dual-gate salience filtering."""
    entity = profile_map["entity_name"]
    min_sal = profile_map.get("min_salience_threshold", 0.8)
    print("\n" + "=" * 95)
    print(f"🎯 SYSTEM-1 ENTITY PRE-MAPPING & GROUNDING: {entity.upper()} [Chat: {profile_map['chat_id']}]")
    print("=" * 95)
    print(f"Aliases / Search Patterns:   {', '.join(profile_map['aliases'])}")
    print(f"Total Candidates Scanned:    {profile_map.get('total_candidates_scanned', profile_map.get('total_threads_found', 0))}")
    print(f"Verified Salient Threads:    {profile_map['total_threads_found']} (Threshold >= {min_sal})")
    print("-" * 95)

    print("📋 MODULE A: BIOGRAPHICAL FACTSHEET (GROUNDING)")
    bio = profile_map.get("module_a_factsheet", {})
    occ = ", ".join(bio.get("occupations", [])) or "None detected"
    loc = ", ".join(bio.get("locations", [])) or "None detected"
    mar = ", ".join(bio.get("biographical_markers", [])) or "None detected"
    print(f"  • Occupation / Work: {occ}")
    print(f"  • Location / Origin: {loc}")
    print(f"  • Traits / Markers:  {mar}")
    print("-" * 95)

    print("🔍 MODULE B: VERIFIED RELATIONAL & BIOGRAPHICAL THREADS (SORTED BY SALIENCE)")
    print(f"{'Thread ID':<24} | {'RelDepth':<8} | {'BioSal':<7} | {'MaxSal':<7} | {'Conf':<5} | {'Preview'}")
    print("-" * 95)
    for t in profile_map.get("threads", []):
        tid = t["thread_id"]
        rel = f"{t.get('relational_depth', 0.0):.1f}"
        bio = f"{t.get('biographical_salience', 0.0):.1f}"
        mx = f"{t.get('max_salience', 0.0):.1f}"
        conf = f"{t.get('confidence', 0.0):.2f}"
        q = (t.get("quote_preview") or "").replace("\n", " ")
        if len(q) > 38:
            q = q[:35] + "..."
        print(f"{tid:<24} | {rel:<8} | {bio:<7} | {mx:<7} | {conf:<5} | {q}")

    shards = profile_map.get("shards", [])
    if shards:
        print("-" * 95)
        print(f"📦 RECOMMENDED SHARD PACKAGES FOR 'entity-shard-auditor' ({len(shards)} shards):")
        for s in shards:
            tids = ", ".join(s["thread_ids"])
            avg_s = s.get("avg_salience", s.get("avg_depth", 0.0))
            print(f"  • Shard {s['shard_id']} (Avg Salience: {avg_s}): {tids}")

    print("=" * 95 + "\n")


def _extract_negative_boundaries(notes: Optional[str]) -> List[str]:
    """Extract 'NOT <Other>' disambiguation boundaries from entity notes."""
    if not notes:
        return []
    return re.findall(r"NOT\s+[^;(]+", notes)


def build_entity_profile_queue(
    conn: sqlite3.Connection,
    chat_id: str,
    batch_size: int = 15,
    min_salience: float = 0.8
) -> Dict[str, Any]:
    """Batch pre-map all registered third-party entities into a compact Phase B dispatch queue."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT entity_id, name_or_alias, verified_role, notes
        FROM chat_entities
        WHERE chat_id = ? AND LOWER(name_or_alias) != 'interlocutor_dyad'
        ORDER BY name_or_alias ASC;
        """,
        (chat_id,),
    )
    rows = cur.fetchall()

    queue: List[Dict[str, Any]] = []
    for entity_id, name, role, notes in rows:
        pm = map_entity_profile_system1(
            conn, chat_id, name, batch_size=batch_size, min_salience=min_salience
        )
        tids = [t["thread_id"] for t in pm.get("threads", [])]
        queue.append({
            "entity_id": entity_id,
            "name": name,
            "role": role or "unknown",
            "salient_count": len(tids),
            "salient_thread_ids": tids,
            "aliases": pm.get("aliases", []),
            "negative_boundaries": _extract_negative_boundaries(notes),
        })

    return {
        "chat_id": chat_id,
        "min_salience_threshold": min_salience,
        "entity_count": len(queue),
        "queue": queue,
    }


def print_entity_profile_queue_report(queue_data: Dict[str, Any]) -> None:
    """Print a compact Phase B dispatch queue table for entity-supervisor."""
    items = queue_data.get("queue", [])
    print(f"\n📋 PHASE B SALIENCE QUEUE [Chat: {queue_data['chat_id']} | Entities: {len(items)} | MinSalience: {queue_data.get('min_salience_threshold', 0.8)}]")
    print("-" * 100)
    if not items:
        print("  (No registered third-party entities found.)")
    for item in items:
        tids = ", ".join(item["salient_thread_ids"]) if item["salient_thread_ids"] else "NONE"
        aliases = ", ".join(item["aliases"]) if item["aliases"] else "-"
        bounds = "; ".join(item["negative_boundaries"]) if item["negative_boundaries"] else "None"
        print(f"• {item['name']} [id={item['entity_id']} | role={item['role']}] -> {item['salient_count']} salient threads: [{tids}]")
        print(f"  aliases: [{aliases}] | boundaries: {bounds}")
    print("-" * 100 + "\n")
