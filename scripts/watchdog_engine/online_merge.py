"""Universal, language-agnostic online entity resolution, 2-tier multi-noul verification, and transitive linking."""

import json
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from vector_engine import dot_product, fetch_openrouter_embeddings, normalize_vector

from .clients import (
    call_decisions_api,
    extract_noul_prob,
    generate_canonical_label_system3,
    load_system3_and_embed_models,
)
from .schema import normalize_label
from .transitive_links import MERGE_SAFEGUARD_GRAY, TRANSITIVE_MIN_PROB, propagate_transitive_links

MERGE_SAFEGUARD_ACCEPT = 0.85
MERGE_MIN_EVIDENCE_FLOOR = 0.45
MERGE_HIGH_PLAUSIBLE_FLOOR = 0.35
MAX_CAND_SUMMARIES = 3
MAX_CAND_CONTEXT_CHARS = 1400

_STOPWORDS: Set[str] = {
    "with", "from", "that", "this", "have", "been", "were", "they", "their", "about", "into", "very", "just",
    "also", "more", "some", "the", "and", "for", "are", "but", "not", "was", "all", "can", "had", "has", "one",
    "out", "two", "you", "your", "who", "what", "when", "she", "her", "his", "him", "did", "bad", "guy", "man",
    "woman", "girl", "boy", "person", "someone", "is", "in", "on", "at", "to", "of", "he", "it", "my", "by", "or",
    "as", "an", "be", "we", "do", "no", "so", "go", "up", "if", "me",
}
_TOKEN_2PLUS_RE = re.compile(r"[a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]{2,}")
_MSG_LINE_RE_CACHE: Dict[str, re.Pattern] = {}


def clean_sender_possessive(text: str) -> str:
    """Normalize awkward display-name possessives like 'Name .'s father' -> 'Name's father'."""
    if not text:
        return text
    cleaned = re.sub(r"\s+\.\s*'s\b", "'s", text)
    cleaned = re.sub(r"\s+\.\s*’s\b", "'s", cleaned)
    return cleaned.strip()


def token_bag(text: str, extra_stopwords: Optional[Set[str]] = None) -> Set[str]:
    """Extract lowercase 2+ char tokens excluding universal stopwords and optional participant norms."""
    sw = (_STOPWORDS | extra_stopwords) if extra_stopwords else _STOPWORDS
    return {t for t in _TOKEN_2PLUS_RE.findall(str(text or "").lower()) if t not in sw}


def extract_verbatim_quote(context_text: str, msg_id: Any, window: int = 2, max_chars: int = 360) -> str:
    """Extract +-window dialogue lines around [#msg_id] from thread context, skipping metadata headers."""
    lines = [
        ln.strip()
        for ln in (context_text or "").splitlines()
        if ln.strip()
        and not ln.strip().startswith(("THREAD_ID:", "START_DATE:", "CHAT_PARTICIPANTS:", "THREAD DIALOGUE:", "[THREAD ", "==="))
    ]
    if not lines:
        return ""
    mid_str = str(msg_id or "").strip().lstrip("#")
    hit_idx = 0
    if mid_str:
        pat = _MSG_LINE_RE_CACHE.get(mid_str)
        if pat is None:
            pat = re.compile(rf"\[#{re.escape(mid_str)}(?:\s|\||\]|$)")
            _MSG_LINE_RE_CACHE[mid_str] = pat
        for i, ln in enumerate(lines):
            if pat.search(ln):
                hit_idx = i
                break
    lo = max(0, hit_idx - window)
    hi = min(len(lines), hit_idx + window + 1)
    snippet = " | ".join(lines[lo:hi])
    return snippet[:max_chars] + ("..." if len(snippet) > max_chars else "")


def order_thread_people_universally(
    people: List[Dict[str, Any]],
    participant_norms: Set[str],
) -> List[Dict[str, Any]]:
    """Language-agnostic topological ordering so base mentions are resolved before relational dependents."""
    if len(people) <= 1:
        return list(people)

    def _stems(name: str) -> Set[str]:
        toks = token_bag(clean_sender_possessive(name), extra_stopwords=participant_norms)
        out: Set[str] = set()
        for t in toks:
            if t in participant_norms:
                continue
            out.add(t[:4] if len(t) >= 4 else t)
        return out

    n = len(people)
    stems = [_stems(str(p.get("name") or "")) for p in people]
    names_len = [len(clean_sender_possessive(str(p.get("name") or ""))) for p in people]
    deps: List[Set[int]] = [set() for _ in range(n)]
    rdeps: List[List[int]] = [[] for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i == j or not stems[j]:
                continue
            if names_len[i] > names_len[j] and (stems[j] & stems[i]) == stems[j]:
                deps[i].add(j)
                rdeps[j].append(i)

    ready = sorted([i for i in range(n) if not deps[i]], key=lambda idx: (people[idx].get("msg_id") or 0, idx))
    ordered_idx: List[int] = []
    visited: Set[int] = set()
    while ready:
        cur = ready.pop(0)
        if cur in visited:
            continue
        visited.add(cur)
        ordered_idx.append(cur)
        for nxt in rdeps[cur]:
            deps[nxt].discard(cur)
            if not deps[nxt] and nxt not in visited:
                ready.append(nxt)
        ready.sort(key=lambda idx: (people[idx].get("msg_id") or 0, idx))

    for i in range(n):
        if i not in visited:
            ordered_idx.append(i)
    return [people[i] for i in ordered_idx]


def format_person_embed_text(
    name: str,
    role: str,
    attrs: List[str],
    aliases: Optional[List[str]] = None,
) -> str:
    """Build compact, language-agnostic entity profile string for embedding."""
    parts = [name.strip()]
    if role and role.strip():
        parts.append(role.strip())
    if attrs:
        parts.append("; ".join(a.strip() for a in attrs[:6] if a and a.strip()))
    if aliases:
        parts.append("aliases: " + ", ".join(a.strip() for a in aliases[:4] if a and a.strip()))
    return " | ".join(p for p in parts if p)


def embed_texts_cached(
    texts: List[str],
    cache: Dict[str, List[float]],
    api_key: str,
    embed_model: str,
    endpoint: str = "https://openrouter.ai/api/v1/embeddings",
    embed_fn: Optional[Callable[[List[str], str, str, str], List[List[float]]]] = None,
) -> List[List[float]]:
    """Fetch embeddings for uncached strings via OpenRouter (or injected embed_fn), pre-normalized."""
    missing = [t for t in dict.fromkeys(texts) if t and t not in cache]
    if missing:
        fn = embed_fn or fetch_openrouter_embeddings
        vecs = fn(missing, embed_model, api_key, endpoint)
        for t, v in zip(missing, vecs):
            cache[t] = normalize_vector(v)
    return [cache.get(t, []) for t in texts]


def _get_person_bag(kp: Dict[str, Any]) -> Set[str]:
    """Return cached token_bag for kp, invalidated when _ver or attribute/alias counts change."""
    k_attrs = kp.get("attributes")
    if k_attrs is None:
        k_attrs = [a["text"] for a in (kp.get("attributes_map") or {}).values()]
    k_aliases = kp.get("aliases") or []
    desc = str(kp.get("desc") or "").strip()
    sig = (int(kp.get("_ver") or 0), kp.get("name", ""), len(k_attrs), len(k_aliases), len(desc))
    if kp.get("_bag_sig") == sig and isinstance(kp.get("_bag"), set):
        return kp["_bag"]
    bag = token_bag(" ".join([kp["name"], kp.get("role", ""), desc, *k_attrs, *k_aliases]))
    kp["_bag_sig"] = sig
    kp["_bag"] = bag
    return bag


def _thread_sim(
    tid_a: str,
    tid_b: str,
    vec_a: List[float],
    vec_b: List[float],
    sim_cache: Optional[Dict[Tuple[str, str], float]],
    prenormalized: bool,
) -> float:
    if tid_a == tid_b:
        return 1.0
    if sim_cache is not None:
        key = (tid_a, tid_b) if tid_a < tid_b else (tid_b, tid_a)
        cached = sim_cache.get(key)
        if cached is not None:
            return cached
        sim = dot_product(vec_a, vec_b, prenormalized=prenormalized)
        sim_cache[key] = sim
        return sim
    return dot_product(vec_a, vec_b, prenormalized=prenormalized)


def find_merge_shortlist(
    tid: str,
    p_name: str,
    p_role: str,
    p_attrs: List[str],
    known_people: Dict[str, Dict[str, Any]],
    thread_vecs: Dict[str, List[float]],
    cur_person_vec: Optional[List[float]] = None,
    extra_stopwords: Optional[Set[str]] = None,
    thread_meta: Optional[Dict[str, Tuple[int, str]]] = None,
    limit: int = 5,
    thread_sim_cache: Optional[Dict[Tuple[str, str], float]] = None,
    prenormalized: bool = False,
) -> List[Tuple[str, Dict[str, Any], float]]:
    """Universal shortlist combining entity-profile embeddings, thread vectors, lexical overlap, and temporal proximity."""
    p_norm = normalize_label(p_name)
    p_bag = token_bag(" ".join([p_name, p_role] + p_attrs), extra_stopwords=extra_stopwords)
    cur_vec = thread_vecs.get(tid)

    scored: List[Tuple[str, Dict[str, Any], float]] = []
    for nk, kp in known_people.items():
        if nk == p_norm or tid in (kp.get("seen_threads") or []):
            continue
        k_bag = _get_person_bag(kp)

        score = 0.0
        if p_norm in {normalize_label(a) for a in kp.get("aliases", [])}:
            score += 8.0
        if len(p_norm) >= 4 and (p_norm in nk or nk in p_norm):
            score += 3.0
        shared = p_bag & k_bag
        if shared:
            score += 1.5 * len(shared)

        prof_sim = 0.0
        k_pvec = kp.get("profile_vec")
        if cur_person_vec and k_pvec:
            prof_sim = dot_product(cur_person_vec, k_pvec, prenormalized=prenormalized)
            if prof_sim >= 0.35:
                score += prof_sim * 10.0

        max_vec_sim = 0.0
        if cur_vec is not None:
            for stid in kp.get("seen_threads") or []:
                svec = thread_vecs.get(stid)
                if svec is not None:
                    sim = _thread_sim(tid, stid, cur_vec, svec, thread_sim_cache, prenormalized)
                    if sim > max_vec_sim:
                        max_vec_sim = sim
            if max_vec_sim >= 0.45:
                score += max_vec_sim * 4.0

        if prof_sim >= 0.48 or max_vec_sim >= 0.55 or shared or score >= 3.0:
            if thread_meta and tid in thread_meta:
                cur_ts = thread_meta[tid][0]
                gaps = [
                    abs(cur_ts - thread_meta[st][0]) / 86400.0
                    for st in (kp.get("seen_threads") or [])
                    if st in thread_meta
                ]
                if gaps:
                    mg = min(gaps)
                    if mg <= 3.0:
                        score += 2.0
                    elif mg <= 14.0:
                        score += 1.0
                    elif mg <= 30.0:
                        score += 0.4
            scored.append((nk, kp, score))

    scored.sort(key=lambda x: x[2], reverse=True)
    return scored[:limit]


def select_top_similar_labels(
    tid: str,
    p_name: str,
    p_role: str,
    p_attrs: List[str],
    known_people: Dict[str, Dict[str, Any]],
    thread_vecs: Dict[str, List[float]],
    cur_person_vec: Optional[List[float]] = None,
    extra_stopwords: Optional[Set[str]] = None,
    exclude_key: str = "",
    limit: int = 10,
    thread_sim_cache: Optional[Dict[Tuple[str, str], float]] = None,
    prenormalized: bool = False,
) -> List[str]:
    """Select the top-K theoretically most similar existing labels using entity-profile + thread embeddings."""
    if not known_people:
        return []
    p_norm = normalize_label(p_name)
    p_bag = token_bag(" ".join([p_name, p_role] + p_attrs), extra_stopwords=extra_stopwords)
    cur_vec = thread_vecs.get(tid)

    scored: List[Tuple[float, float, str]] = []
    for nk, kp in known_people.items():
        if exclude_key and nk == exclude_key:
            continue
        k_name = kp["name"]
        k_bag = _get_person_bag(kp)

        prof_sim = 0.0
        k_pvec = kp.get("profile_vec")
        if cur_person_vec and k_pvec:
            prof_sim = dot_product(cur_person_vec, k_pvec, prenormalized=prenormalized)

        max_vec_sim = 0.0
        if cur_vec is not None:
            for stid in kp.get("seen_threads") or []:
                svec = thread_vecs.get(stid)
                if svec is not None:
                    sim = _thread_sim(tid, stid, cur_vec, svec, thread_sim_cache, prenormalized)
                    if sim > max_vec_sim:
                        max_vec_sim = sim

        score = prof_sim * 10.0 + max_vec_sim * 4.0
        shared = p_bag & k_bag
        if shared:
            score += 1.5 * len(shared)
        if len(p_norm) >= 4 and (p_norm in nk or nk in p_norm):
            score += 2.0
        scored.append((score, max(prof_sim, max_vec_sim), k_name))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [name for _, _, name in scored[:limit]]


def build_bounded_candidate_dossier(
    cid: str,
    kp: Dict[str, Any],
    cur_tid: str,
    thread_vecs: Dict[str, List[float]],
    thread_summaries: Dict[str, str],
    thread_meta: Optional[Dict[str, Tuple[int, str]]] = None,
) -> str:
    """Build strictly bounded context packet (<=1400 chars): earliest+latest traits, quotes, summaries, temporal span."""
    all_attrs = list(kp.get("attributes") or [a["text"] for a in (kp.get("attributes_map") or {}).values()])
    desc = str(kp.get("desc") or "").strip()
    if desc and desc not in all_attrs:
        all_attrs = [desc, *all_attrs]
    k_attrs = all_attrs if len(all_attrs) <= 12 else (all_attrs[:6] + all_attrs[-6:])
    aliases = kp.get("aliases", [])
    quotes = kp.get("quotes", [])[:2]
    seen = kp.get("seen_threads") or []
    first_tid = kp.get("first_thread_id") or (seen[0] if seen else "")

    chosen_tids: List[str] = [first_tid] if first_tid else []
    cur_vec = thread_vecs.get(cur_tid)
    other_tids = [t for t in seen if t != first_tid]
    if other_tids:
        if cur_vec is not None:
            other_tids.sort(
                key=lambda t: dot_product(cur_vec, thread_vecs[t]) if t in thread_vecs else 0.0,
                reverse=True,
            )
        chosen_tids.extend(other_tids[: MAX_CAND_SUMMARIES - len(chosen_tids)])

    sum_lines = []
    for stid in chosen_tids:
        s = (thread_summaries.get(stid) or "").strip()
        if s:
            dt_lbl = f" | {thread_meta[stid][1]}" if thread_meta and stid in thread_meta else ""
            sum_lines.append(f"[{stid}{dt_lbl}] {s[:220]}")

    time_info = ""
    if thread_meta and cur_tid in thread_meta:
        cur_ts = thread_meta[cur_tid][0]
        seen_meta = [thread_meta[st] for st in seen if st in thread_meta]
        if seen_meta:
            seen_meta.sort(key=lambda x: x[0])
            min_gap_d = min(abs(cur_ts - ts) / 86400.0 for ts, _ in seen_meta)
            time_info = f", active={seen_meta[0][1]}..{seen_meta[-1][1]}, closest_gap={min_gap_d:.0f}d"

    block = (
        f"=== {cid}: {kp['name']} (role={kp.get('role') or '?'}, aliases={aliases}, first={first_tid}, total_threads={len(seen)}{time_info}) ===\n"
        f"Traits: {'; '.join(k_attrs)}\n"
        f"Verbatim Quotes: {' || '.join(quotes) if quotes else '(none)'}\n"
        f"Thread Summaries (up to 3): {' | '.join(sum_lines) if sum_lines else '(none)'}"
    )
    return block[:MAX_CAND_CONTEXT_CHARS]


def extract_centered_dialogue(context_text: str, msg_id: Any, window: int = 18, max_chars: int = 4000) -> str:
    """Return compact context centered around [#msg_id] (preserving thread headers) to cut prompt bloat."""
    raw = str(context_text or "")
    if len(raw) <= max_chars:
        return raw
    all_lines = raw.splitlines()
    header_lines: List[str] = []
    body_lines: List[str] = []
    in_body = False
    for ln in all_lines:
        if not in_body and ln.strip().startswith("THREAD DIALOGUE:"):
            in_body = True
            header_lines.append(ln)
            continue
        (body_lines if in_body else header_lines).append(ln)
    if not body_lines:
        return raw[:max_chars]
    mid_str = str(msg_id or "").strip().lstrip("#")
    hit_idx = 0
    if mid_str:
        pat = _MSG_LINE_RE_CACHE.get(mid_str)
        if pat is None:
            pat = re.compile(rf"\[#{re.escape(mid_str)}(?:\s|\||\]|$)")
            _MSG_LINE_RE_CACHE[mid_str] = pat
        for i, ln in enumerate(body_lines):
            if pat.search(ln):
                hit_idx = i
                break
    lo = max(0, hit_idx - window)
    hi = min(len(body_lines), hit_idx + window + 1)
    head_txt = "\n".join(header_lines)[:600]
    win_txt = "\n".join(body_lines[lo:hi])
    combined = f"{head_txt}\n{win_txt}" if head_txt else win_txt
    return combined[:max_chars]


def evaluate_merge_candidates_multi_noul(
    item: Dict[str, Any],
    p_name: str,
    p_role: str,
    p_attrs: List[str],
    p_quote: str,
    shortlist: List[Tuple[str, Dict[str, Any], float]],
    thread_vecs: Dict[str, List[float]],
    thread_summaries: Dict[str, str],
    api_key: str,
    triage_model: str,
    decider_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    thread_meta: Optional[Dict[str, Tuple[int, str]]] = None,
    msg_id: Any = None,
    subject_dossier: Optional[str] = None,
) -> List[Tuple[str, float, float]]:
    """Single-call 2-tier multi-noul System-1 evaluation: strict merge (`same_i`) + uncertainty link (`plausible_i`)."""
    if not shortlist:
        return []
    cand_blocks = []
    qs: Dict[str, Dict[str, Any]] = {}
    for i, (nk, kp, _) in enumerate(shortlist, 1):
        cid = f"CAND_{i}"
        cand_blocks.append(
            build_bounded_candidate_dossier(cid, kp, item["thread_id"], thread_vecs, thread_summaries, thread_meta=thread_meta)
        )
        qs[f"same_{i}"] = {
            "type": "noul",
            "instructions": (
                f"STRICT MERGE CHECK: Comparing {cid} ('{kp['name']}') against '{p_name}' in CURRENT THREAD: "
                "is there concrete overlapping biographical or relational evidence with ZERO contradictions "
                "proving they are the EXACT SAME real-world individual? "
                "Use `closest_gap` as supporting context (close dates increase continuity for ongoing people; distant dates are still possible for recalled exes/family when facts match). "
                "Answer NO if: (1) ANY biographical fact differs (marital status, profession, nationality/city, age), "
                "(2) the thread compares multiple numbered/distinct suitors/candidates, OR (3) they merely share a generic category."
            ),
        }
        qs[f"plausible_{i}"] = {
            "type": "noul",
            "instructions": (
                f"PLAUSIBLE SAME-PERSON SUSPICION: Could {cid} ('{kp['name']}') and '{p_name}' "
                "plausibly refer to the SAME real-world individual (matching nationality/role/context/traits and NO clear contradiction), "
                "even if not yet 100% proven? Answer NO if: (1) ANY biographical fact contradicts (e.g. different nationality, profession, or distinct numbered suitors), "
                "(2) they belong to different chat participants' circles, (3) they only share a generic role/relationship label "
                "(e.g. colleague, friend, ex, sister, boss) in a vague thread with NO overlapping name, nationality, or specific biographical event, "
                "OR (4) they have zero concrete overlapping traits/events."
            ),
        }

    cur_dt = str(item.get("start_date") or "")[:10]
    dlg_slice = extract_centered_dialogue(str(item.get("context") or ""), msg_id, window=18, max_chars=4000)
    subj_block = f"TARGET PERSON FULL PROFILE:\n{subject_dossier}\n\n" if subject_dossier else ""
    attrs_preview = p_attrs if subject_dossier else p_attrs[:5]
    state_str = (
        "CANDIDATE EXISTING PEOPLE (with verbatim quotes, dates, & up to 3 thread summaries):\n"
        + "\n\n".join(cand_blocks)
        + "\n\n"
        + subj_block
        + f"NEW MENTION IN CURRENT THREAD ({item['thread_id']}, date={cur_dt or '?'}):\n"
        f"Name='{p_name}', Role='{p_role or '?'}', Traits={attrs_preview}\n"
        f"Current Quote: {p_quote}\n"
        f"Current Thread Summary: {thread_summaries.get(item['thread_id']) or '(none)'}\n"
        f"Current Dialogue:\n{dlg_slice}"
    )

    decider = decider_fn or call_decisions_api
    ans = decider(state_str, qs, api_key, triage_model, title="Multi-Noul Merge & Suspicion Audit")
    scored: List[Tuple[str, float, float]] = []
    for i, (nk, _, _) in enumerate(shortlist, 1):
        s_prob = extract_noul_prob(ans.get(f"same_{i}"))
        p_prob = extract_noul_prob(ans.get(f"plausible_{i}"))
        scored.append((nk, s_prob, p_prob))
    scored.sort(key=lambda x: (x[1], x[2]), reverse=True)
    return scored
