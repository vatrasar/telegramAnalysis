"""Universal, language-agnostic online entity resolution, 2-tier multi-noul verification, and transitive linking."""

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from common.config import load_config
from vector_engine import dot_product, fetch_openrouter_embeddings

from .clients import _unwrap_structured_json, call_decisions_api, extract_noul_prob
from .schema import log_progress, normalize_label
from .transitive_links import MERGE_SAFEGUARD_GRAY, TRANSITIVE_MIN_PROB, propagate_transitive_links

MERGE_SAFEGUARD_ACCEPT = 0.85
MERGE_MIN_EVIDENCE_FLOOR = 0.20
MERGE_HIGH_PLAUSIBLE_FLOOR = 0.12
MAX_CAND_SUMMARIES = 3
MAX_CAND_CONTEXT_CHARS = 1200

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
    """Fetch embeddings for uncached strings via OpenRouter (or injected embed_fn)."""
    missing = [t for t in dict.fromkeys(texts) if t and t not in cache]
    if missing:
        fn = embed_fn or fetch_openrouter_embeddings
        vecs = fn(missing, embed_model, api_key, endpoint)
        for t, v in zip(missing, vecs):
            cache[t] = v
    return [cache.get(t, []) for t in texts]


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
) -> List[Tuple[str, Dict[str, Any], float]]:
    """Universal shortlist combining entity-profile embeddings, thread vectors, lexical overlap, and temporal proximity."""
    p_norm = normalize_label(p_name)
    p_bag = token_bag(" ".join([p_name, p_role] + p_attrs), extra_stopwords=extra_stopwords)
    cur_vec = thread_vecs.get(tid)

    scored: List[Tuple[str, Dict[str, Any], float]] = []
    for nk, kp in known_people.items():
        if nk == p_norm or tid in (kp.get("seen_threads") or []):
            continue
        k_name = kp["name"]
        k_role = kp.get("role", "")
        k_attrs = list(kp.get("attributes") or [a["text"] for a in (kp.get("attributes_map") or {}).values()])
        k_bag = token_bag(" ".join([k_name, k_role] + k_attrs + kp.get("aliases", [])), extra_stopwords=extra_stopwords)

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
            prof_sim = dot_product(cur_person_vec, k_pvec)
            if prof_sim >= 0.35:
                score += prof_sim * 10.0

        max_vec_sim = 0.0
        if cur_vec is not None:
            for stid in kp.get("seen_threads") or []:
                svec = thread_vecs.get(stid)
                if svec is not None:
                    sim = dot_product(cur_vec, svec)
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
        k_role = kp.get("role", "")
        k_attrs = list(kp.get("attributes") or [a["text"] for a in (kp.get("attributes_map") or {}).values()])
        k_bag = token_bag(" ".join([k_name, k_role] + k_attrs + kp.get("aliases", [])), extra_stopwords=extra_stopwords)

        prof_sim = 0.0
        k_pvec = kp.get("profile_vec")
        if cur_person_vec and k_pvec:
            prof_sim = dot_product(cur_person_vec, k_pvec)

        max_vec_sim = 0.0
        if cur_vec is not None:
            for stid in kp.get("seen_threads") or []:
                svec = thread_vecs.get(stid)
                if svec is not None:
                    sim = dot_product(cur_vec, svec)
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
    """Build strictly bounded context packet (<=1200 chars): quotes + max 3 vector-selected summaries + temporal span."""
    k_attrs = list(kp.get("attributes") or [a["text"] for a in (kp.get("attributes_map") or {}).values()])[:6]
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
                f"PLAUSIBLE SAME-PERSON SUSPICION: Could {cid} ('{kp['name']}') and '{p_name}' in CURRENT THREAD "
                "plausibly refer to the SAME real-world individual (matching nationality/role/context/traits and NO clear contradiction), "
                "even if not yet 100% proven? Answer NO if ANY biographical fact contradicts (e.g. different nationality, profession, or distinct numbered suitors), "
                "if they belong to different chat participants' circles, OR if they have zero concrete overlapping traits/events."
            ),
        }

    cur_dt = str(item.get("start_date") or "")[:10]
    state_str = (
        "CANDIDATE EXISTING PEOPLE (with verbatim quotes, dates, & up to 3 thread summaries):\n"
        + "\n\n".join(cand_blocks)
        + f"\n\nNEW MENTION IN CURRENT THREAD ({item['thread_id']}, date={cur_dt or '?'}):\n"
        f"Name='{p_name}', Role='{p_role or '?'}', Traits={p_attrs[:5]}\n"
        f"Current Quote: {p_quote}\n"
        f"Current Thread Summary: {thread_summaries.get(item['thread_id']) or '(none)'}\n"
        f"Current Dialogue:\n{str(item.get('context') or '')[:4000]}"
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


def load_system3_and_embed_models() -> Tuple[str, str]:
    """Load configured (system3_model, embedding_model) from config/embeddings_config.json without fallback."""
    cfg = load_config()
    sys3 = str(cfg.get("system3_model") or cfg.get("normalization_model") or "").strip()
    if not sys3:
        raise ValueError("Missing 'system3_model' in config/embeddings_config.json")
    emb = str(cfg.get("model") or "").strip()
    if not emb:
        raise ValueError("Missing 'model' (embedding model) in config/embeddings_config.json")
    return sys3, emb


def _post_system3_json(url: str, headers: Dict[str, str], payload: Dict[str, Any], max_retries: int = 3) -> Dict[str, Any]:
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code in (429, 500, 502, 503, 504) and attempt < max_retries - 1:
                time.sleep(1.0 * (2 ** attempt))
                continue
            raise RuntimeError(f"System 3 HTTP {e.code} Error: {err_msg}")
    raise RuntimeError("System 3 request exhausted retries.")

def generate_canonical_label_system3(
    names_or_aliases: List[str],
    role: str,
    attrs: List[str],
    thread_summary: str,
    api_key: str,
    system3_model: str,
    forbidden_participants: Optional[List[str]] = None,
    existing_labels: Optional[List[str]] = None,
    thread_people_labels: Optional[List[str]] = None,
) -> str:
    """Use System 3 (non-reasoning Flash LLM) to produce a distinct, language-locked canonical label."""
    if not names_or_aliases:
        return ""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json", "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis", "X-Title": "System 3 Canonical Label"}
    sys_prompt = (
        "Generate the single best, ultra-short (1 to 5 words) canonical identifier label for a third-party person.\n"
        "Rules:\n"
        "1. NEVER output a chat participant's own bare name (listed in `forbidden_participants`) as the label.\n"
        "2. UNIQUENESS: If `existing_labels` is provided and this is a distinct person, NEVER reuse an existing label "
        "(generic OR same proper name — e.g. if 'Alex' already exists for a different person, output 'Alex (Osaka chef)' or 'Alex (doctor)'). "
        "Keep the distinctive trait/profession/nationality in the label.\n"
        "3. If a real third-party proper name exists in the inputs (e.g. 'Alex', 'Dr. Smith'), ALWAYS use that proper name.\n"
        "4. RELATIONAL ANCHORING: If this person is defined by a relation to another third party (e.g. X's mother, X's friend), "
        "ALWAYS anchor X using the exact resolved label from `thread_people_labels`. "
        "If that anchor person is unknown/unidentified in the thread, explicitly mark it as unidentified "
        "(e.g. 'unidentified candidate's mother', translated into the input language if the inputs are not in English).\n"
        "5. If no proper name exists, synthesize the clearest short descriptive label from role/traits, "
        "preserving the owner prefix if relational (e.g. 'ParticipantA's mom', 'ParticipantA's police suitor').\n"
        "6. LANGUAGE LOCK: ALWAYS match the exact language of `observed_labels`, `key_traits`, and `thread_summary`. "
        "NEVER translate labels into another language. Return ONLY JSON: {\"canonical_label\": \"...\"}."
    )
    user_payload = {
        "forbidden_participants": list(forbidden_participants or []),
        "existing_labels": list(existing_labels or [])[:15],
        "thread_people_labels": list(thread_people_labels or [])[:10],
        "observed_labels": names_or_aliases[:6],
        "role": role,
        "key_traits": attrs[:6],
        "thread_summary": (thread_summary or "")[:320],
    }
    payload = {
        "model": system3_model.strip(),
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        "temperature": 0.0,
        "reasoning": {"enabled": False},
        "response_format": {"type": "json_object"},
        "max_tokens": 50,
    }
    resp_data = _post_system3_json(url, headers, payload, max_retries=3)
    parsed = _unwrap_structured_json(resp_data["choices"][0]["message"]["content"])
    lbl = str(parsed.get("canonical_label") or "").strip()
    if lbl and len(lbl) <= 60:
        return lbl
    log_progress(f"[System 3] Empty/oversized canonical_label returned; keeping '{names_or_aliases[0]}'.")
    return names_or_aliases[0]
