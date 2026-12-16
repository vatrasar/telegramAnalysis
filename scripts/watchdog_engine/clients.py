"""OpenRouter System-1 Decisions API and structured Extraction clients for Watchdog v2."""

import json
from typing import Any, Dict, List, Tuple

from common.config import _parse_bool, get_api_key, load_config
from common.http_retry import post_json_with_retry


def load_watchdog_models() -> Tuple[str, str, str]:
    """Load (api_key, triage_model, extraction_model) strictly from config without fallbacks."""
    cfg = load_config()
    api_key = get_api_key(cfg)
    if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key or api_key.startswith("YOUR_"):
        raise ValueError("Missing or placeholder OpenRouter api_key in config/embeddings_config.json")
    triage_model = str(cfg.get("triage_model") or "").strip()
    if not triage_model:
        raise ValueError("Missing triage_model in config/embeddings_config.json")
    extraction_model = str(cfg.get("extraction_model") or "").strip()
    if not extraction_model:
        raise ValueError("Missing extraction_model in config/embeddings_config.json")
    return api_key, triage_model, extraction_model


def load_watchdog_fast_model(default_model: str = "") -> str:
    """Load weak/fast System-1 model (`triage_fast_model`) for Gate/Verify, defaulting to `triage_model`."""
    try:
        cfg = load_config()
    except FileNotFoundError:
        return default_model
    fast = str(cfg.get("triage_fast_model") or "").strip()
    if fast and not fast.startswith("YOUR_"):
        return fast
    return default_model or str(cfg.get("triage_model") or "").strip()


def load_normalization_model() -> Tuple[str, str]:
    """Load (api_key, normalization_model) strictly from config without fallback models."""
    cfg = load_config()
    api_key = get_api_key(cfg)
    if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key or api_key.startswith("YOUR_"):
        raise ValueError("Missing or placeholder OpenRouter api_key in config/embeddings_config.json")
    norm_model = str(cfg.get("normalization_model") or cfg.get("system3_model") or "").strip()
    if not norm_model or norm_model.startswith("YOUR_"):
        raise ValueError(
            "Missing normalization_model / system3_model in config/embeddings_config.json — "
            "configure a lightweight non-reasoning model slug"
        )
    return api_key, norm_model


def get_normalization_reasoning() -> bool:
    """Return whether reasoning is enabled for normalization_model (defaults to False)."""
    try:
        cfg = load_config()
        return _parse_bool(cfg.get("normalization_reasoning", False))
    except FileNotFoundError:
        return False


def call_decisions_api(
    state: str,
    questions: Dict[str, Any],
    api_key: str,
    model: str,
    title: str = "Watchdog System-1",
    max_retries: int = 5,
) -> Dict[str, Any]:
    """Call OpenRouter Decisions API (/api/alpha/decisions) preserving exact model string."""
    url = "https://openrouter.ai/api/alpha/decisions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": title,
    }
    payload = {
        "model": model.strip(),
        "state": state,
        "questions": questions,
    }
    data = post_json_with_retry(
        url, headers, payload, api_label="OpenRouter Decisions API", timeout=35, max_retries=max_retries
    )
    return data.get("answers", {})


def extract_noul_prob(ans: Any) -> float:
    """Extract float probability from a Decisions API noul answer."""
    if isinstance(ans, dict):
        for key in ("noul", "probability", "score", "value"):
            if key in ans and ans[key] is not None:
                return float(ans[key])
        if "answer" in ans and ans["answer"] is not None:
            val = ans["answer"]
            if isinstance(val, bool):
                return 1.0 if val else 0.0
            try:
                return float(val)
            except (TypeError, ValueError) as exc:
                raise RuntimeError(f"Unexpected Decisions API noul answer value: {ans!r}") from exc
        if ans:
            raise RuntimeError(f"Unexpected Decisions API noul payload: {ans!r}")
        return 0.0
    if isinstance(ans, bool):
        return 1.0 if ans else 0.0
    if isinstance(ans, (int, float)):
        return float(ans)
    return 0.0


def extract_choice_with_prob(ans: Any) -> Tuple[str, float]:
    """Extract (chosen_key, confidence_probability) from a Decisions API choice answer."""
    if isinstance(ans, dict):
        chosen = str(ans.get("choice") or ans.get("answer") or ans.get("value") or "").strip()
        probs = ans.get("probabilities") or ans.get("distribution")
        if isinstance(probs, dict) and probs:
            if chosen and chosen in probs:
                return chosen, float(probs[chosen])
            best_k = max(probs.keys(), key=lambda k: float(probs[k]))
            return str(best_k), float(probs[best_k])
        for key in ("probability", "confidence"):
            if key in ans and ans[key] is not None:
                return chosen, float(ans[key])
        return chosen, 0.0
    if isinstance(ans, str):
        val = ans.strip()
        return val, 1.0 if val else 0.0
    return "", 0.0


def _unwrap_structured_json(raw_content: str) -> Dict[str, Any]:
    """Parse JSON object from Chat Completions / Scaledown structured_result."""
    content = (raw_content or "").strip()
    if content.startswith("```"):
        parts = content.split("```")
        if len(parts) >= 2:
            content = parts[1].strip()
            if content.lower().startswith("json"):
                content = content[4:].strip()
    parsed = json.loads(content)
    if isinstance(parsed, dict) and "structured_result" in parsed:
        sr = parsed["structured_result"]
        if isinstance(sr, str):
            sr = json.loads(sr)
        if isinstance(sr, dict):
            return sr
    if isinstance(parsed, dict):
        return parsed
    return {"items": parsed}


def call_extraction_schema(
    dialogue_text: str,
    system_prompt: str,
    json_schema: Dict[str, Any],
    schema_name: str,
    api_key: str,
    model: str,
    max_retries: int = 5,
    timeout: int = 45,
    max_tokens: int = 2000,
) -> Dict[str, Any]:
    """Call OpenRouter Chat Completions for structured extraction (non-reasoning Flash json_object or legacy Scaledown json_schema)."""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": f"Watchdog Extract: {schema_name}",
    }
    payload: Dict[str, Any] = {
        "model": model.strip(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": dialogue_text[:60000]},
        ],
        "temperature": 0.0,
        "max_tokens": max_tokens,
    }
    if "extract" in model.lower():
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": schema_name,
                "strict": True,
                "schema": json_schema,
            },
        }
    else:
        payload["reasoning"] = {"enabled": False}
        payload["response_format"] = {"type": "json_object"}

    from .schema import log_progress

    for parse_try in range(2):
        resp_data = post_json_with_retry(
            url, headers, payload, api_label="OpenRouter Extraction API", timeout=timeout, max_retries=max_retries, base_delay=1.5
        )
        content = resp_data["choices"][0]["message"].get("content") or ""
        try:
            return _unwrap_structured_json(content)
        except json.JSONDecodeError as exc:
            log_progress(
                f"[Watchdog Extract] Malformed/truncated JSON from {model} on {schema_name} (try {parse_try + 1}/2): {exc}"
            )
    return {}


def call_normalization_llm(
    labels: List[str],
    system_prompt: str,
    api_key: str,
    model: str,
    max_retries: int = 5,
    timeout: int = 45,
) -> Dict[str, str]:
    """Call lightweight non-reasoning LLM to map inflected/plural labels to canonical base forms."""
    if not labels:
        return {}
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Watchdog Identifier Normalization",
    }
    payload: Dict[str, Any] = {
        "model": model.strip(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps({"labels": labels}, ensure_ascii=False)},
        ],
        "temperature": 0.0,
        "reasoning": {"enabled": get_normalization_reasoning()},
        "response_format": {"type": "json_object"},
        "max_tokens": 4096,
    }
    from .schema import log_progress

    parsed: Dict[str, Any] = {}
    for parse_try in range(2):
        resp_data = post_json_with_retry(
            url, headers, payload, api_label="OpenRouter Normalization API", timeout=timeout, max_retries=max_retries
        )
        content = resp_data["choices"][0]["message"]["content"]
        try:
            parsed = _unwrap_structured_json(content)
            break
        except json.JSONDecodeError as exc:
            log_progress(
                f"[Watchdog Norm] Malformed/truncated JSON from {model} on {len(labels)} labels (try {parse_try + 1}/2): {exc}"
            )
            parsed = {}
    raw_map = parsed.get("canonical_map") if isinstance(parsed.get("canonical_map"), dict) else parsed
    out: Dict[str, str] = {}
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            if isinstance(v, str) and v.strip():
                out[str(k)] = v.strip()
    return out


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


def generate_canonical_label_system3(
    names_or_aliases: List[str],
    role: str,
    attrs: List[str],
    thread_summary: str,
    api_key: str,
    system3_model: str,
    forbidden_participants: Any = None,
    existing_labels: Any = None,
    thread_people_labels: Any = None,
) -> str:
    """Use System 3 (non-reasoning Flash LLM) to produce a distinct, language-locked canonical label."""
    if not names_or_aliases:
        return ""
    from .schema import log_progress

    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "System 3 Canonical Label",
    }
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
        "preserving the owner prefix if relational (e.g. 'ParticipantA's mom', 'ParticipantA's police suitor'), "
        "and NEVER embed fictional-character or celebrity comparison names into the label.\n"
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
    resp_data = post_json_with_retry(
        url, headers, payload, api_label="System 3 Label", timeout=20, max_retries=3, base_delay=1.0
    )
    parsed = _unwrap_structured_json(resp_data["choices"][0]["message"]["content"])
    lbl = str(parsed.get("canonical_label") or "").strip()
    if lbl and len(lbl) <= 60:
        return lbl
    log_progress(f"[System 3] Empty/oversized canonical_label returned; keeping '{names_or_aliases[0]}'.")
    return names_or_aliases[0]
