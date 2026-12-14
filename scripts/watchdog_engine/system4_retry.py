"""System 4 (minimal-reasoning Flash LLM) Retry #2 client for local Watchdog extraction repair."""

import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict

from common.config import load_config

from .clients import _unwrap_structured_json

RETRY_PROC_A_SYSTEM_PROMPT = (
    "You are a precision entity extraction & repair engine.\n"
    "You receive a single dialogue thread and RETRY FEEDBACK.\n"
    "Rules:\n"
    "1. Extract ONLY third-party human individuals genuinely mentioned in this dialogue, keeping their exact local name or descriptive phrase from the text (do NOT guess external names).\n"
    "2. Exclude chat participants (sender names/aliases), historical/fictional/religious figures, celebrities, and passive adjectives.\n"
    "3. OWNER ANCHORING: For ANY relational/role-based person without a proper name (ex, parent, sibling, friend, colleague, boss, doctor, suitor, etc.), "
    "ALWAYS attach the owner from the message sender prefix or context (e.g. '<Sender>'s ex', '<Sender>'s mom', '<Sender>'s colleague').\n"
    "4. ATTRIBUTES: Extract ONLY durable/meaningful biographical, relational, or behavioral facts actually stated. "
    "FORBID ephemeral messenger states, meta-comments, and NEVER turn hypotheticals/speculation into stated facts.\n"
    "5. NEVER copy instructions, probabilities, or feedback text into `descriptors` or `name`.\n"
    '6. Respond strictly as JSON: {"mentioned_people": [{"name": "...", "role": "...", "descriptors": "...", "msg_id": 123}]}.'
)


def load_system4_model() -> str:
    """Load configured `system4_model` from config/embeddings_config.json without fallback."""
    cfg = load_config()
    model = str(cfg.get("system4_model") or "").strip()
    if not model:
        raise ValueError("Missing 'system4_model' in config/embeddings_config.json")
    return model


def call_system4_retry(
    prompt_text: str,
    api_key: str,
    sys4_model: str,
    max_retries: int = 4,
    timeout: int = 40,
) -> Dict[str, Any]:
    """Call System 4 (`reasoning: {'effort': 'minimal'}`) for local Retry #2 extraction repair."""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Watchdog Retry #2 (System 4)",
    }
    payload: Dict[str, Any] = {
        "model": sys4_model.strip(),
        "messages": [
            {"role": "system", "content": RETRY_PROC_A_SYSTEM_PROMPT},
            {"role": "user", "content": prompt_text},
        ],
        "temperature": 0.0,
        "reasoning": {"effort": "minimal"},
        "response_format": {"type": "json_object"},
        "max_tokens": 2000,
    }
    req_data = json.dumps(payload).encode("utf-8")
    for attempt in range(max_retries):
        req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
                return _unwrap_structured_json(resp_data["choices"][0]["message"]["content"])
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code in (429, 500, 502, 503, 504) and attempt < max_retries - 1:
                time.sleep(1.5 * (2 ** attempt))
                continue
            raise RuntimeError(f"System 4 Retry HTTP {e.code} Error: {err_msg}")
    raise RuntimeError("System 4 Retry exhausted retries.")
