"""OpenRouter System-1 Decisions API and Scaledown Extraction clients for Watchdog v2."""

import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Tuple

from common.config import _parse_bool, get_api_key, load_config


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


def load_normalization_model() -> Tuple[str, str]:
    """Load (api_key, normalization_model) strictly from config without fallback models."""
    cfg = load_config()
    api_key = get_api_key(cfg)
    if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key or api_key.startswith("YOUR_"):
        raise ValueError("Missing or placeholder OpenRouter api_key in config/embeddings_config.json")
    norm_model = str(cfg.get("normalization_model") or "").strip()
    if not norm_model or norm_model.startswith("YOUR_"):
        raise ValueError(
            "Missing normalization_model in config/embeddings_config.json — "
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
    max_retries: int = 3,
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
    req_data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=35) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("answers", {})
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(2.0 ** (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Decisions API HTTP {e.code}: {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.5 ** (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Decisions API request failed: {e}") from e
    raise RuntimeError(f"Decisions API request failed after {max_retries} attempts.")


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
    max_retries: int = 3,
    timeout: int = 60,
    max_tokens: int = 1200,
) -> Dict[str, Any]:
    """Call OpenRouter Chat Completions / Scaledown Extract with strict json_schema."""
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
            {"role": "user", "content": dialogue_text[:18000]},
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
        payload["response_format"] = {"type": "json_object"}

    req_data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
            content = resp_data["choices"][0]["message"]["content"]
            return _unwrap_structured_json(content)
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(3.0 * (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Extraction API HTTP {e.code}: {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.5 ** (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Extraction API failed: {e}") from e
    raise RuntimeError(f"Extraction API failed after {max_retries} attempts.")


def call_normalization_llm(
    labels: List[str],
    system_prompt: str,
    api_key: str,
    model: str,
    max_retries: int = 3,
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
        "max_tokens": 1200,
    }
    req_data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
            content = resp_data["choices"][0]["message"]["content"]
            parsed = _unwrap_structured_json(content)
            raw_map = parsed.get("canonical_map") if isinstance(parsed.get("canonical_map"), dict) else parsed
            out: Dict[str, str] = {}
            if isinstance(raw_map, dict):
                for k, v in raw_map.items():
                    if isinstance(v, str) and v.strip():
                        out[str(k)] = v.strip()
            return out
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(2.0 ** (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Normalization API HTTP {e.code}: {err_msg}")
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(1.5 ** (attempt + 1))
                continue
            raise RuntimeError(f"OpenRouter Normalization API failed: {e}") from e
    raise RuntimeError(f"Normalization API failed after {max_retries} attempts.")
