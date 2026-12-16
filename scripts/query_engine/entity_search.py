"""Hybrid lexical + semantic vector search over chat_entities (including minor cast)."""

import json
import math
import re
import sqlite3
import struct
import sys
from typing import Any, Dict, List, Optional, Tuple

from common.config import get_api_key, load_config
from vector_engine.client import fetch_openrouter_embeddings

from .entity_cast import _first_sentence, ensure_entity_cast_schema


def _pack_vector(vec: List[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def _unpack_vector(blob: bytes) -> List[float]:
    if not blob:
        return []
    cnt = len(blob) // 4
    return list(struct.unpack(f"{cnt}f", blob))


def _cosine_sim(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _build_entity_text(row: Dict[str, Any]) -> str:
    parts = [row["name_or_alias"]]
    if row.get("aliases"):
        parts.append(f"aliases: {', '.join(row['aliases'])}")
    if row.get("verified_role"):
        parts.append(f"role: {row['verified_role']}")
    if row.get("social_circle") and row["social_circle"] != "unknown":
        parts.append(f"circle: {row['social_circle']}")
    if row.get("source_labels"):
        parts.append(f"labels: {row['source_labels']}")
    if row.get("associated_descriptors"):
        parts.append(f"descriptors: {row['associated_descriptors']}")
    if row.get("notes"):
        parts.append(f"notes: {row['notes'][:300]}")
    return " | ".join(parts)


def _load_entity_rows(conn: sqlite3.Connection, chat_id: str) -> List[Dict[str, Any]]:
    ensure_entity_cast_schema(conn)
    cur = conn.cursor()
    aliases_map: Dict[str, List[str]] = {}
    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='watchdog_extracted_people';")
    if cur.fetchone()[0] > 0:
        cur.execute(
            "SELECT name_or_alias, COALESCE(aliases_json, '[]') FROM watchdog_extracted_people WHERE chat_id = ?;",
            (chat_id,),
        )
        for pname, al_raw in cur.fetchall():
            try:
                als = [str(x).strip() for x in json.loads(al_raw or "[]") if str(x).strip()]
            except Exception:
                als = []
            if als:
                aliases_map[" ".join((pname or "").strip().lower().split())] = als

    cur.execute(
        "SELECT entity_id, name_or_alias, COALESCE(verified_role, ''), COALESCE(associated_descriptors, ''), "
        "COALESCE(social_circle, 'unknown'), COALESCE(source_labels, ''), COALESCE(notes, ''), "
        "COALESCE(cast_tier, 'core'), COALESCE(thread_count, 0), embedding, COALESCE(embedding_text, '') "
        "FROM chat_entities WHERE chat_id = ? AND LOWER(COALESCE(confidence, '')) != 'rejected' "
        "ORDER BY name_or_alias COLLATE NOCASE ASC;",
        (chat_id,),
    )
    out: List[Dict[str, Any]] = []
    for eid, name, role, desc, circle, labels, notes, tier, tcnt, emb_blob, emb_txt in cur.fetchall():
        key = " ".join((name or "").strip().lower().split())
        out.append({
            "entity_id": eid,
            "name_or_alias": name,
            "verified_role": role,
            "associated_descriptors": desc,
            "social_circle": circle,
            "source_labels": labels,
            "notes": notes,
            "cast_tier": tier,
            "thread_count": int(tcnt or 0),
            "aliases": aliases_map.get(key, []),
            "embedding": _unpack_vector(emb_blob) if emb_blob else None,
            "embedding_text": emb_txt,
        })
    return out


def index_entity_embeddings(
    db_path: str,
    chat_id: str,
    force: bool = False,
) -> Dict[str, Any]:
    """Generate and persist semantic embeddings for chat_entities via OpenRouter."""
    conn = sqlite3.connect(db_path)
    rows = _load_entity_rows(conn, chat_id)
    to_embed: List[Tuple[str, str]] = []
    for r in rows:
        txt = _build_entity_text(r)
        if force or not r["embedding"] or r["embedding_text"] != txt:
            to_embed.append((r["entity_id"], txt))

    if not to_embed:
        conn.close()
        return {"chat_id": chat_id, "indexed": 0, "total": len(rows), "status": "up_to_date"}

    cfg = load_config()
    api_key = get_api_key(cfg)
    model = cfg.get("embedding_model") or "openai/text-embedding-3-small"
    endpoint = cfg.get("api_endpoint") or "https://openrouter.ai/api/v1/embeddings"
    if not api_key:
        conn.close()
        return {
            "chat_id": chat_id,
            "indexed": 0,
            "total": len(rows),
            "error": "No OpenRouter API key configured in config/embeddings_config.json",
        }

    cur = conn.cursor()
    indexed = 0
    batch_size = 64
    try:
        for i in range(0, len(to_embed), batch_size):
            batch = to_embed[i : i + batch_size]
            vecs = fetch_openrouter_embeddings([t[1] for t in batch], model=model, api_key=api_key, endpoint=endpoint)
            for (eid, txt), vec in zip(batch, vecs):
                cur.execute(
                    "UPDATE chat_entities SET embedding = ?, embedding_text = ? WHERE chat_id = ? AND entity_id = ?;",
                    (_pack_vector(vec), txt, chat_id, eid),
                )
                indexed += 1
        conn.commit()
    except Exception as exc:
        conn.close()
        return {"chat_id": chat_id, "indexed": indexed, "total": len(rows), "error": str(exc)}

    conn.close()
    return {"chat_id": chat_id, "indexed": indexed, "total": len(rows), "model": model, "status": "ok"}


def _lexical_score(query: str, row: Dict[str, Any]) -> Tuple[float, bool]:
    q_low = " ".join((query or "").strip().lower().split())
    if not q_low:
        return 0.0, False
    name_low = (row["name_or_alias"] or "").strip().lower()
    aliases_low = [a.lower() for a in row.get("aliases") or []]
    exact = (q_low == name_low) or (q_low in aliases_low)
    haystack = _build_entity_text(row).lower()
    if q_low in haystack:
        base = 0.85 if (q_low in name_low or any(q_low in a for a in aliases_low)) else 0.55
        return (1.0 if exact else base), exact

    q_tokens = [t for t in re.findall(r"[^\W\d_]+", q_low) if len(t) >= 2]
    if not q_tokens:
        return 0.0, False
    hits = sum(1 for t in q_tokens if t in haystack)
    return (hits / len(q_tokens)) * 0.65, False


def search_entities_hybrid(
    db_path: str,
    chat_id: str,
    query: str,
    limit: int = 10,
) -> Dict[str, Any]:
    """Search chat_entities (core + minor) using hybrid semantic + lexical ranking."""
    conn = sqlite3.connect(db_path)
    rows = _load_entity_rows(conn, chat_id)
    conn.close()
    if not rows:
        return {"chat_id": chat_id, "query": query, "mode": "empty", "results": []}

    has_embs = any(r["embedding"] is not None for r in rows)
    query_vec: Optional[List[float]] = None
    fallback_reason: Optional[str] = None

    if not has_embs:
        idx_res = index_entity_embeddings(db_path, chat_id, force=False)
        if idx_res.get("error"):
            fallback_reason = f"Entity embeddings unavailable ({idx_res['error']}); using lexical fallback."
        else:
            conn = sqlite3.connect(db_path)
            rows = _load_entity_rows(conn, chat_id)
            conn.close()
            has_embs = any(r["embedding"] is not None for r in rows)

    if has_embs:
        cfg = load_config()
        api_key = get_api_key(cfg)
        model = cfg.get("embedding_model") or "openai/text-embedding-3-small"
        endpoint = cfg.get("api_endpoint") or "https://openrouter.ai/api/v1/embeddings"
        if not api_key:
            fallback_reason = "No OpenRouter API key configured; using lexical fallback."
        else:
            try:
                query_vec = fetch_openrouter_embeddings([query], model=model, api_key=api_key, endpoint=endpoint)[0]
            except Exception as exc:
                fallback_reason = f"Semantic query embedding failed ({exc}); using lexical fallback."

    mode = "hybrid" if query_vec is not None else "lexical_fallback"
    scored: List[Dict[str, Any]] = []
    for r in rows:
        lex, is_exact = _lexical_score(query, r)
        sem = _cosine_sim(query_vec, r["embedding"]) if (query_vec and r["embedding"]) else 0.0
        if mode == "hybrid":
            score = (0.65 * max(0.0, sem)) + (0.35 * lex) + (0.25 if is_exact else 0.0)
            keep = score >= 0.20 or lex > 0.0
        else:
            score = lex
            keep = lex > 0.0
        if not keep:
            continue
        match_kind = "exact" if is_exact else ("hybrid" if (lex > 0 and sem >= 0.30) else ("semantic" if sem >= 0.30 else "lexical"))
        scored.append({
            "entity_id": r["entity_id"],
            "name_or_alias": r["name_or_alias"],
            "cast_tier": r["cast_tier"],
            "verified_role": r["verified_role"],
            "social_circle": r["social_circle"],
            "thread_count": r["thread_count"],
            "one_liner": _first_sentence(r["verified_role"] if r["verified_role"] else r["notes"]),
            "score": round(score, 4),
            "semantic_sim": round(sem, 4) if query_vec else None,
            "lexical_score": round(lex, 4),
            "match_type": match_kind,
        })

    scored.sort(key=lambda x: (x["score"], x["thread_count"]), reverse=True)
    return {
        "chat_id": chat_id,
        "query": query,
        "mode": mode,
        "fallback_reason": fallback_reason,
        "total_entities_searched": len(rows),
        "results": scored[:limit],
    }


def print_entity_search_results(res: Dict[str, Any]) -> None:
    """Print ASCII search results for --search-entities with explicit fallback notice if degraded."""
    print("=" * 80)
    print(f"🔎 ENTITY SEARCH: \"{res['query']}\" | Mode: {res['mode']} | Chat: {res['chat_id']}")
    if res.get("fallback_reason"):
        print(f"⚠️  FALLBACK NOTICE: {res['fallback_reason']}", file=sys.stderr)
        print(f"⚠️  FALLBACK NOTICE: {res['fallback_reason']}")
    print("=" * 80)
    items = res.get("results") or []
    if not items:
        print("  (No matching entities found)")
    for item in items:
        sim_tag = f" | sem={item['semantic_sim']:.2f}" if item.get("semantic_sim") is not None else ""
        print(
            f"  • {item['entity_id']:<26} | {item['name_or_alias']} "
            f"[{item['cast_tier']}, circle:{item['social_circle']}, {item['match_type']}{sim_tag}] — {item['one_liner']}"
        )
    print("-" * 80)
    print("  Fetch full profile & confusable warnings: --entity-briefs --ids <id1,id2,...>")
    print("=" * 80)


def handle_entity_search_action(args: Any, resolved_chat_id: Optional[str]) -> bool:
    """Handle --search-entities and --index-entities CLI flags."""
    if getattr(args, "index_entities", False):
        if not resolved_chat_id:
            raise ValueError("Please specify chat using -C <chat_id> for --index-entities.")
        from .entity_cast import (
            detect_and_record_confusable_distinct,
            recompute_cast_tiers,
            sync_thread_entities_for_chat,
        )
        conn = sqlite3.connect(args.db)
        linked = sync_thread_entities_for_chat(conn, resolved_chat_id)
        tiers = recompute_cast_tiers(conn, resolved_chat_id)
        conf_cnt = detect_and_record_confusable_distinct(conn, resolved_chat_id)
        conn.close()
        emb_res = index_entity_embeddings(args.db, resolved_chat_id, force=bool(getattr(args, "force", False)))
        payload = {
            "chat_id": resolved_chat_id,
            "thread_links_added": linked,
            "cast_tiers": tiers,
            "confusable_pairs_marked": conf_cnt,
            "embeddings": emb_res,
        }
        if getattr(args, "json", False):
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(
                f"[✓] Indexed entities for {resolved_chat_id}: "
                f"core={tiers['core']}, minor={tiers['minor']}, "
                f"thread_links+={linked}, confusable_pairs={conf_cnt}, "
                f"embeddings={emb_res.get('indexed', 0)}/{emb_res.get('total', 0)}"
            )
            if emb_res.get("error"):
                print(f"⚠️  Embedding warning: {emb_res['error']}", file=sys.stderr)
        return True

    query = getattr(args, "search_entities", None)
    if query:
        if not resolved_chat_id:
            raise ValueError("Please specify chat using -C <chat_id> for --search-entities.")
        limit = int(getattr(args, "limit", None) or 10)
        res = search_entities_hybrid(args.db, resolved_chat_id, query, limit=limit)
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print_entity_search_results(res)
        return True

    return False
