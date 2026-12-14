"""Shared OpenRouter HTTP POST helper with Keep-Alive pooling, exponential backoff, jitter, and transient 429/5xx retries."""

import json
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, FrozenSet, Optional

try:
    import requests
    from requests.adapters import HTTPAdapter
except ImportError:  # pragma: no cover - optional dependency fallback
    requests = None  # type: ignore[assignment]
    HTTPAdapter = None  # type: ignore[assignment,misc]

RETRYABLE_HTTP_CODES: FrozenSet[int] = frozenset({429, 500, 502, 503, 504})

_SESSION_LOCK = threading.Lock()
_HTTP_SESSION: Optional[Any] = None


def _get_http_session() -> Optional[Any]:
    """Return a shared thread-safe requests.Session with Keep-Alive connection pooling, or None."""
    global _HTTP_SESSION
    if requests is None or HTTPAdapter is None:
        return None
    if _HTTP_SESSION is not None:
        return _HTTP_SESSION
    with _SESSION_LOCK:
        if _HTTP_SESSION is None:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=32, pool_maxsize=32)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            _HTTP_SESSION = sess
    return _HTTP_SESSION


def _log_retry(message: str) -> None:
    """Emit retry/rate-limit diagnostics to stderr without polluting JSON stdout."""
    sys.stderr.write(f"{message}\n")
    sys.stderr.flush()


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
    session = _get_http_session()

    for attempt in range(attempts):
        try:
            if session is not None:
                resp = session.post(url, data=req_data, headers=headers, timeout=timeout)
                code = int(resp.status_code)
                if code in RETRYABLE_HTTP_CODES and attempt < attempts - 1:
                    retry_after = _parse_retry_after(resp.headers)
                    exp_delay = min(max_delay, base_delay * (2 ** attempt))
                    sleep_s = max(retry_after, exp_delay) + random.uniform(0.2, 1.4)
                    _log_retry(
                        f"[HTTP Retry] {api_label} HTTP {code} -> backoff {sleep_s:.1f}s "
                        f"(attempt {attempt + 1}/{attempts})"
                    )
                    time.sleep(sleep_s)
                    continue
                if code >= 400:
                    raise RuntimeError(f"{api_label} HTTP {code}: {resp.text}")
                return resp.json()

            req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="ignore")
            if e.code in RETRYABLE_HTTP_CODES and attempt < attempts - 1:
                retry_after = _parse_retry_after(getattr(e, "headers", None))
                exp_delay = min(max_delay, base_delay * (2 ** attempt))
                sleep_s = max(retry_after, exp_delay) + random.uniform(0.2, 1.4)
                _log_retry(
                    f"[HTTP Retry] {api_label} HTTP {e.code} -> backoff {sleep_s:.1f}s "
                    f"(attempt {attempt + 1}/{attempts})"
                )
                time.sleep(sleep_s)
                continue
            raise RuntimeError(f"{api_label} HTTP {e.code}: {err_msg}")
        except RuntimeError:
            raise
        except Exception as e:
            if attempt < attempts - 1:
                exp_delay = min(max_delay, 1.5 * (2 ** attempt))
                sleep_s = exp_delay + random.uniform(0.1, 0.8)
                _log_retry(
                    f"[HTTP Retry] {api_label} network error ({e}) -> backoff {sleep_s:.1f}s "
                    f"(attempt {attempt + 1}/{attempts})"
                )
                time.sleep(sleep_s)
                continue
            raise RuntimeError(f"{api_label} request failed: {e}") from e

    raise RuntimeError(f"{api_label} failed after {attempts} attempts.")
