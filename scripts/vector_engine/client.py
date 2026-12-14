"""Embedding API client, vector serialization, and distance math."""

import math
import struct
from typing import List

from common.http_retry import post_json_with_retry

_SUMPROD = getattr(math, "sumprod", None)

DEFAULT_LOCAL_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DEFAULT_OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/embeddings"


def is_local_ml_available() -> bool:
    """Check if local sentence-transformers package is installed."""
    try:
        import sentence_transformers  # noqa: F401
        return True
    except ImportError:
        return False


def serialize_vector(vec: List[float]) -> bytes:
    """Pack float array into compact binary blob."""
    return struct.pack(f"{len(vec)}f", *vec)


def deserialize_vector(blob: bytes) -> List[float]:
    """Unpack binary blob back into float array."""
    count = len(blob) // 4
    return list(struct.unpack(f"{count}f", blob))


def normalize_vector(vec: List[float]) -> List[float]:
    """Return L2-normalized copy of vec (or original if zero-norm/empty)."""
    if not vec:
        return vec
    norm_sq = _SUMPROD(vec, vec) if _SUMPROD is not None else sum(x * x for x in vec)
    if norm_sq <= 0.0:
        return vec
    if abs(norm_sq - 1.0) <= 1e-6:
        return vec
    inv = 1.0 / math.sqrt(norm_sq)
    return [x * inv for x in vec]


def dot_product(v1: List[float], v2: List[float], *, prenormalized: bool = False) -> float:
    """Compute dot product / cosine similarity between vectors using C-accelerated sumprod."""
    if not v1 or not v2:
        return 0.0
    if _SUMPROD is not None:
        dot = _SUMPROD(v1, v2)
        if prenormalized:
            return dot
        n1_sq = _SUMPROD(v1, v1)
        n2_sq = _SUMPROD(v2, v2)
        if n1_sq > 0.0 and n2_sq > 0.0:
            return dot / math.sqrt(n1_sq * n2_sq)
        return dot
    dot = sum(x * y for x, y in zip(v1, v2))
    if prenormalized:
        return dot
    norm1 = sum(x * x for x in v1) ** 0.5
    norm2 = sum(y * y for y in v2) ** 0.5
    if norm1 > 0 and norm2 > 0:
        return dot / (norm1 * norm2)
    return dot


def fetch_openrouter_embeddings(
    texts: List[str],
    model: str,
    api_key: str,
    endpoint: str,
    max_retries: int = 5,
    initial_backoff: float = 2.0
) -> List[List[float]]:
    """Fetch embeddings from OpenRouter via standard urllib.request.

    Guaranteed zero external library dependencies and restricted purely to /embeddings.
    Includes exponential backoff with jitter and Retry-After handling for HTTP 429 rate limits.
    """
    if not api_key or "YOUR_OPENROUTER_API_KEY" in api_key:
        raise ValueError("Invalid or placeholder OpenRouter API key found in configuration.")

    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Telegram Psychological Analysis Agent"
    }

    payload = {
        "model": model,
        "input": texts
    }

    resp_body = post_json_with_retry(
        endpoint,
        headers,
        payload,
        api_label="OpenRouter Embeddings API",
        timeout=60,
        max_retries=max_retries,
        base_delay=initial_backoff,
    )
    data_items = resp_body.get("data", [])
    data_items.sort(key=lambda x: x.get("index", 0))
    return [item["embedding"] for item in data_items]
