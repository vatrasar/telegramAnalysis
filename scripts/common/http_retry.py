"""Shared OpenRouter HTTP POST helper with exponential backoff, jitter, and transient 429/5xx retries."""

import json
import random
import time
import urllib.error
import urllib.request
from typing import Any, Dict, FrozenSet

RETRYABLE_HTTP_CODES: FrozenSet[int] = frozenset({429, 500, 502, 503, 504})


def _parse_retry_after(headers: Any) -> float:
    """Parse numeric Retry-After header in seconds, returning 0.0 if absent or invalid."""
    if not headers:
        return 0.0
    raw = headers.get("Retry-After")
    if not raw:
        return 0.0
    try:
        return max(0.0, float(str(raw).strip()))
    except (TypeError, ValueError):
        return 0.0


def post_json_with_retry(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    *,
    api_label: str = "OpenRouter API",
    timeout: int = 45,
    max_retries: int = 5,
    base_delay: float = 2.0,
    max_delay: float = 30.0,
) -> Dict[str, Any]:
    """POST JSON payload and return parsed JSON response, retrying transient 429/5xx and network errors."""
    req_data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    attempts = max(1, int(max_retries))

    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code in RETRYABLE_HTTP_CODES and attempt < attempts - 1:
                retry_after = _parse_retry_after(getattr(e, "headers", None))
                exp_delay = min(max_delay, base_delay * (2 ** attempt))
                sleep_s = max(retry_after, exp_delay) + random.uniform(0.2, 1.4)
                time.sleep(sleep_s)
                continue
            raise RuntimeError(f"{api_label} HTTP {e.code}: {err_msg}")
        except Exception as e:
            if attempt < attempts - 1:
                exp_delay = min(max_delay, 1.5 * (2 ** attempt))
                time.sleep(exp_delay + random.uniform(0.1, 0.8))
                continue
            raise RuntimeError(f"{api_label} request failed: {e}") from e

    raise RuntimeError(f"{api_label} failed after {attempts} attempts.")
