"""Deterministic and semantic signal extractors for anti-conflation entity auditing."""

import re
import sqlite3
import urllib.error
from collections import Counter
from typing import Any, Dict, List, Optional, Set, Tuple

from common.config import get_api_key, load_config
from vector_engine.client import (
    DEFAULT_LOCAL_MODEL,
    DEFAULT_OPENROUTER_ENDPOINT,
    fetch_openrouter_embeddings,
    is_local_ml_available,
)
from .candidate_vectors import build_cosine_similarity_matrix

# Multilingual structural stopwords/prepositions only (zero hardcoded profession/nationality lists)
GENERIC_IGNORE_TOKENS = {
    "the", "and", "from", "with", "for", "about", "into", "over", "under", "near",
    "across", "after", "before", "who", "got", "met", "born", "one", "two",
    "dla", "pod", "nad", "przy", "przez", "oraz", "albo", "jego", "jej", "ich",
    "dari", "pada", "yang", "untuk", "dengan", "dalam",
}

BOUNDARY_CUTOFF_RE = re.compile(
    r"(?:\bBoundaries\s*:|\bDistinct\s+from\b|\bDo\s+not\s+confuse\b|\bDifferent\s+than\b|\bTo\s+nie\b|;\s*NOT\s+|\(Audited\s+distinct\s*:)",
    re.IGNORECASE,
)
MSG_ID_RE = re.compile(r"#(\d+)\b")
DATE_STR_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
RARE_TOKEN_RE = re.compile(r"\b[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{4,}\b")
NEGATIVE_BOUNDARY_PATTERNS = [
    re.compile(r"\bnot\b", re.IGNORECASE),
    re.compile(r"\bnie\b", re.IGNORECASE),
    re.compile(r"to\s+nie\b", re.IGNORECASE),
    re.compile(r"distinct\s+from", re.IGNORECASE),
    re.compile(r"different\s+than", re.IGNORECASE),
    re.compile(r"do\s+not\s+confuse", re.IGNORECASE),
    re.compile(r"odr[eę]bn[ay]", re.IGNORECASE),
]

RARE_STOPWORDS = {
    "context", "anchors", "anchor", "aliases", "alias", "attributes", "threads", "module", "subject",
    "interlocutor", "person", "people", "someone", "something", "unknown",
    "unspecified", "incidental", "discovery", "described", "mentioned", "called",
    "about", "with", "from", "that", "this", "they", "their", "them", "when",
    "where", "which", "while", "what", "were", "have", "been", "being", "also",
    "only", "into", "over", "after", "before", "never", "always", "many",
    "first", "second", "other", "another", "same", "different", "former",
    "past", "current", "online", "man", "woman", "male", "female", "guy",
    "girl", "friend", "suitor", "acquaintance", "partner", "ex-partner",
    "ex-suitor", "stalker", "harasser", "weirdo", "toxic", "aggressive",
    "manipulative", "persistent", "clarified", "discussed", "spoke", "told",
    "sent", "kept", "tried", "gave", "made", "used", "said",
}


def strip_boundary_sections(text: str) -> str:
    """Truncate text before negative boundary sections so 'Distinct from X' notes never trigger collisions."""
    if not text:
        return ""
    match = BOUNDARY_CUTOFF_RE.search(text)
    if match:
        return text[: match.start()].strip()
    return text.strip()


def extract_message_ids(text: str) -> Set[int]:
    """Extract integer message IDs from '#12345' or '[#12345 | YYYY-MM-DD]' anchors."""
    if not text:
        return set()
    return {int(m) for m in MSG_ID_RE.findall(text)}


def extract_dates(text: str) -> List[str]:
    """Extract sorted unique YYYY-MM-DD date strings from text."""
    if not text:
        return []
    return sorted(set(DATE_STR_RE.findall(text)))


def _existing_tables(cur: sqlite3.Cursor) -> Set[str]:
    """Return set of existing table names in the SQLite database."""
    cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
    return {r[0] for r in cur.fetchall()}


def resolve_message_dates_and_threads(
    db_path: str,
    chat_id: str,
    msg_ids: Set[int],
) -> Tuple[Dict[int, str], Dict[int, str]]:
    """Resolve message dates (YYYY-MM-DD) and thread_ids from SQLite messages table."""
    if not msg_ids:
        return {}, {}
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        if "messages" not in _existing_tables(cur):
            return {}, {}
        id_list = sorted(msg_ids)
        dates_map: Dict[int, str] = {}
        threads_map: Dict[int, str] = {}
        for start in range(0, len(id_list), 200):
            chunk = id_list[start : start + 200]
            placeholders = ",".join("?" for _ in chunk)
            cur.execute(
                f"SELECT id, substr(date, 1, 10), thread_id FROM messages WHERE chat_id = ? AND id IN ({placeholders});",
                (chat_id, *chunk),
            )
            for mid, d_str, tid in cur.fetchall():
                if d_str:
                    dates_map[int(mid)] = str(d_str)
                if tid:
                    threads_map[int(mid)] = str(tid)
        return dates_map, threads_map
    finally:
        conn.close()


def collect_entity_anchors(
    db_path: str,
    chat_id: str,
    entities: List[Dict[str, Any]],
) -> Dict[str, Set[int]]:
    """Collect all #msg_id anchors per entity_id from descriptors, notes, and discovered_facts."""
    anchors_by_eid: Dict[str, Set[int]] = {}
    entity_matchers: List[Tuple[str, List[str]]] = []

    for e in entities:
        eid = str(e.get("entity_id", ""))
        name = str(e.get("name_or_alias", "")).strip()
        desc = strip_boundary_sections(str(e.get("associated_descriptors") or ""))
        notes = strip_boundary_sections(str(e.get("notes") or ""))
        found = extract_message_ids(desc) | extract_message_ids(notes)
        anchors_by_eid[eid] = found

        terms = [t.lower() for t in (eid, name) if t and len(t) >= 3]
        if terms:
            entity_matchers.append((eid, terms))

    if not entity_matchers:
        return anchors_by_eid

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        tables = _existing_tables(cur)
        if "discovered_facts" not in tables:
            return anchors_by_eid

        cur.execute("PRAGMA table_info(discovered_facts);")
        fact_cols = {r[1] for r in cur.fetchall()}
        id_col = "fact_id" if "fact_id" in fact_cols else ("id" if "id" in fact_cols else "rowid")
        find_col = "findings" if "findings" in fact_cols else ("fact_text" if "fact_text" in fact_cols else "''")
        quote_col = "quote_text" if "quote_text" in fact_cols else "''"

        cur.execute(
            f"SELECT {id_col}, {find_col}, {quote_col} FROM discovered_facts WHERE chat_id = ?;",
            (chat_id,),
        )
        fact_rows = cur.fetchall()

        quotes_by_fact: Dict[int, List[str]] = {}
        if "fact_quotes" in tables and "fact_id" in fact_cols:
            cur.execute("PRAGMA table_info(fact_quotes);")
            fq_cols = {r[1] for r in cur.fetchall()}
            fq_text_col = "quote_text" if "quote_text" in fq_cols else ("quote" if "quote" in fq_cols else None)
            if fq_text_col and "fact_id" in fq_cols:
                cur.execute(
                    f"SELECT fq.fact_id, fq.{fq_text_col} FROM fact_quotes fq "
                    "JOIN discovered_facts df ON fq.fact_id = df.fact_id WHERE df.chat_id = ?;",
                    (chat_id,),
                )
                for fid, qtxt in cur.fetchall():
                    if qtxt:
                        quotes_by_fact.setdefault(int(fid), []).append(str(qtxt))

        for fid, findings, qtext in fact_rows:
            combined_parts = [str(findings or ""), str(qtext or "")]
            combined_parts.extend(quotes_by_fact.get(int(fid), []))
            combined = " ".join(combined_parts)
            combined_low = combined.lower()
            fact_ids = extract_message_ids(combined)
            if not fact_ids:
                continue
            for eid, terms in entity_matchers:
                if any(term in combined_low for term in terms):
                    anchors_by_eid[eid].update(fact_ids)
    finally:
        conn.close()

    return anchors_by_eid


def compute_rare_idf_tokens(
    entities: List[Dict[str, Any]],
    exclude_tokens: Set[str],
    max_df: int = 3,
) -> Dict[str, Set[str]]:
    """Extract boundary-stripped descriptor/notes tokens appearing in 2..max_df entities."""
    noise = exclude_tokens | RARE_STOPWORDS
    doc_tokens: Dict[str, Set[str]] = {}
    df_counts: Counter = Counter()

    for e in entities:
        eid = str(e.get("entity_id", ""))
        desc = strip_boundary_sections(str(e.get("associated_descriptors") or ""))
        notes = strip_boundary_sections(str(e.get("notes") or ""))
        raw = f"{desc} {notes}".lower()
        tokens = {
            w for w in RARE_TOKEN_RE.findall(raw)
            if w not in noise
        }
        doc_tokens[eid] = tokens
        for tok in tokens:
            df_counts[tok] += 1

    rare_vocab = {tok for tok, cnt in df_counts.items() if 2 <= cnt <= max_df}
    return {eid: (toks & rare_vocab) for eid, toks in doc_tokens.items()}


_ANCHOR_HEADER_RE = re.compile(r"Anchors:\s*(?:\[#\d+[^\]]*\]\s*,?\s*)+;?\s*", re.IGNORECASE)
_INLINE_ANCHOR_RE = re.compile(r"\[#\d+(?:\s*\|\s*[^\]]+)?\]")
_PAREN_ANCHOR_RE = re.compile(r"\(#\d+(?:\s*,\s*#\d+)*\)")
_CONTEXT_PREFIX_RE = re.compile(r"(?:\bContext:\s*)+", re.IGNORECASE)


def collect_entity_source_labels(
    db_path: str,
    chat_id: str,
    entities: List[Dict[str, Any]],
) -> Dict[str, Set[str]]:
    """Collect normalized chat-origin shorthand labels per entity_id (from source_labels & chat_descriptors)."""
    labels_by_eid: Dict[str, Set[str]] = {}
    for e in entities:
        eid = str(e.get("entity_id", ""))
        raw = str(e.get("source_labels") or "")
        labels_by_eid[eid] = {
            seg.strip().lower()
            for seg in re.split(r"[,;]+", raw)
            if seg.strip()
        }

    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        if "chat_descriptors" in _existing_tables(cur):
            cur.execute(
                "SELECT descriptor, mapped_entity_ids FROM chat_descriptors WHERE chat_id = ?;",
                (chat_id,),
            )
            for desc, mapped_str in cur.fetchall():
                d_clean = (desc or "").strip().lower()
                if not d_clean or not mapped_str:
                    continue
                for mid in re.split(r"[,;]+", str(mapped_str)):
                    eid = mid.strip()
                    if eid in labels_by_eid:
                        labels_by_eid[eid].add(d_clean)
        conn.close()
    except sqlite3.Error:
        pass
    return labels_by_eid


def compute_rare_name_tokens(
    entities: List[Dict[str, Any]],
    exclude_tokens: Set[str],
    max_df: int = 4,
) -> Dict[str, Set[str]]:
    """Statistical DF filter on name_or_alias tokens (2 <= df <= max_df), zero hardcoded lists."""
    tok_re = re.compile(r"\b[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{3,}\b")
    doc_tokens: Dict[str, Set[str]] = {}
    df_counts: Counter = Counter()
    for e in entities:
        eid = str(e.get("entity_id", ""))
        cleaned = re.sub(r"['’]s\b", "", str(e.get("name_or_alias") or "").lower())
        toks = {w for w in tok_re.findall(cleaned) if w not in exclude_tokens}
        doc_tokens[eid] = toks
        for tok in toks:
            df_counts[tok] += 1
    rare_vocab = {tok for tok, cnt in df_counts.items() if 2 <= cnt <= max_df}
    return {eid: (toks & rare_vocab) for eid, toks in doc_tokens.items()}


def format_entity_embedding_text(entity: Dict[str, Any]) -> str:
    """Format anchor-free, boundary-stripped identity, role, and context for multilingual embedding."""
    name = str(entity.get("name_or_alias", "")).strip()
    role = str(entity.get("verified_role") or "").strip()
    desc = strip_boundary_sections(str(entity.get("associated_descriptors") or ""))
    notes = strip_boundary_sections(str(entity.get("notes") or ""))
    body = " ".join(p for p in (desc, notes) if p).strip()
    body = _ANCHOR_HEADER_RE.sub("", body)
    body = _INLINE_ANCHOR_RE.sub("", body)
    body = _PAREN_ANCHOR_RE.sub("", body)
    body = _CONTEXT_PREFIX_RE.sub("", body)
    body = re.sub(r"\s*;\s*(?:;\s*)+", "; ", body)
    body = re.sub(r"\s{2,}", " ", body).strip(" ;,")
    header = f"{name} ({role})" if role else name
    return f"{header}: {body}" if body else header


def compute_entity_semantic_matrix(
    entities: List[Dict[str, Any]],
    precomputed_vectors: Optional[List[List[float]]] = None,
    batch_size: int = 50,
) -> Tuple[Optional[List[List[float]]], Optional[str]]:
    """Compute NxN cosine similarity matrix for registered entities.

    Returns (similarity_matrix, fallback_reason). Never swallows errors silently.
    """
    n = len(entities)
    if n <= 1:
        return ([[1.0]] if n == 1 else []), None

    if precomputed_vectors is not None:
        if len(precomputed_vectors) != n:
            raise ValueError(
                f"precomputed_vectors length ({len(precomputed_vectors)}) != entities length ({n})"
            )
        return build_cosine_similarity_matrix(precomputed_vectors), None

    texts = [format_entity_embedding_text(e) for e in entities]

    try:
        cfg = load_config()
    except (FileNotFoundError, ValueError, OSError) as exc:
        return None, f"Embedding config unavailable ({exc})"

    provider = str(cfg.get("provider", "openrouter")).strip().lower()

    if provider == "local":
        if not is_local_ml_available():
            return None, "Local provider configured but sentence-transformers is not installed"
        try:
            from sentence_transformers import SentenceTransformer

            model_name = str(cfg.get("model", DEFAULT_LOCAL_MODEL))
            st_model = SentenceTransformer(model_name)
            encoded = st_model.encode(texts, normalize_embeddings=True)
            vectors = [vec.tolist() for vec in encoded]
            return build_cosine_similarity_matrix(vectors), None
        except (ImportError, RuntimeError, ValueError, OSError) as exc:
            return None, f"Local embedding encoding failed ({exc})"

    api_key = get_api_key(cfg)
    if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key:
        return None, "OpenRouter API key missing or placeholder in config/embeddings_config.json"

    model_name = str(cfg.get("model", "qwen/qwen3-embedding-8b"))
    endpoint = str(cfg.get("endpoint", DEFAULT_OPENROUTER_ENDPOINT))

    try:
        vectors: List[List[float]] = []
        for start in range(0, len(texts), max(1, batch_size)):
            batch = texts[start : start + batch_size]
            batch_vecs = fetch_openrouter_embeddings(
                texts=batch,
                model=model_name,
                api_key=api_key,
                endpoint=endpoint,
                max_retries=3,
            )
            vectors.extend(batch_vecs)
        if len(vectors) != n:
            return None, f"Embedding API returned {len(vectors)} vectors for {n} entities"
        return build_cosine_similarity_matrix(vectors), None
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        return None, f"OpenRouter embeddings request failed ({exc})"


def is_synthetic_dyad_entity(entity: Dict[str, Any]) -> bool:
    """Return True if entity is a synthetic dyadic relationship construct (never an individual person)."""
    name = (entity.get("name_or_alias") or "").strip().lower()
    role = (entity.get("verified_role") or "").strip().lower()
    return (
        name == "interlocutor_dyad"
        or name.endswith("_dyad")
        or "interlocutor dyad" in role
        or "relationship dyad" in role
    )


def _is_chat_subject_role(entity: Dict[str, Any]) -> bool:
    """Return True if entity's verified role identifies the Chat Subject."""
    role = (entity.get("verified_role") or "").strip().lower()
    return role == "subject" or "chat subject" in role


def _is_primary_interlocutor_role(entity: Dict[str, Any]) -> bool:
    """Return True if entity's verified role identifies the Primary Interlocutor (non-dyad)."""
    if is_synthetic_dyad_entity(entity):
        return False
    role = (entity.get("verified_role") or "").strip().lower()
    return role == "interlocutor" or "primary interlocutor" in role


def is_subject_interlocutor_pair(e1: Dict[str, Any], e2: Dict[str, Any]) -> bool:
    """Return True when one entity is Chat Subject and the other is Primary Interlocutor."""
    return (
        (_is_chat_subject_role(e1) and _is_primary_interlocutor_role(e2))
        or (_is_primary_interlocutor_role(e1) and _is_chat_subject_role(e2))
    )


def is_chat_participant_entity(entity: Dict[str, Any]) -> bool:
    """Return True if entity represents a chat participant (Chat Subject or Primary Interlocutor)."""
    circle = (entity.get("social_circle") or "").strip().lower()
    return (
        circle == "participant"
        or _is_chat_subject_role(entity)
        or _is_primary_interlocutor_role(entity)
    )
