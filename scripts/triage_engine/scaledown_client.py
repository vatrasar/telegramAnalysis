"""OpenRouter summarization (Scaledown) and structured candidate entity extraction clients."""

import json

from common.http_retry import post_json_with_retry


def call_openrouter_summary(
    dialogue_text: str,
    model: str,
    api_key: str,
    max_retries: int = 5
) -> str:
    """Generate a dense, factual 1-2 sentence summary of the dialogue thread."""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Thread Dialogue Summarization"
    }
    trimmed = dialogue_text[:16000]
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a concise conversation summarizer. Summarize what occurs in this conversation "
                    "in 1 to 2 factual sentences. Focus on interpersonal dynamics, emotional topics, conflicts, "
                    "or life events. Do not use filler introductions like 'In this conversation'."
                )
            },
            {"role": "user", "content": trimmed}
        ],
        "temperature": 0.2,
        "max_tokens": 120
    }
    resp_data = post_json_with_retry(
        url, headers, payload, api_label="OpenRouter Summary API", timeout=30, max_retries=max_retries, base_delay=3.0
    )
    return resp_data["choices"][0]["message"]["content"].strip()


def call_openrouter_extraction(
    dialogue_text: str,
    model: str,
    api_key: str,
    max_retries: int = 5
) -> str:
    """Extract candidate external individuals and relational entities from dialogue as JSON string."""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/vatrasar/telegramAnalysis",
        "X-Title": "Candidate Entity Extraction"
    }
    trimmed = dialogue_text[:60000]
    payload: dict = {
        "model": model.strip(),
        "messages": [
            {
                "role": "system",
                "content": (
                    "Extract all third-party human individuals mentioned or discussed in this dialogue who are "
                    "personal, social, romantic, familial, medical, or professional acquaintances/contacts of the participants. "
                    "STRICT EXCLUSIONS: Do NOT extract celebrities, musicians, singers, pop stars, actors, politicians, "
                    "historical or public figures, fictional characters, medications, drugs, apps, companies, or incidental "
                    "transactional bystanders (waiter, taxi driver, courier). "
                    "Include both personal names (e.g. 'Sarah', 'Ahmed') and relational/functional descriptions (e.g. 'my ex', 'boss', 'pediatrician', 'roommate'). "
                    "Respond ONLY with a valid JSON object: {\"people\": [{\"mention\": \"...\", \"role\": \"...\"}]}. "
                    "If no third-party individuals are mentioned, respond with {\"people\": []}."
                )
            },
            {"role": "user", "content": trimmed}
        ],
        "temperature": 0.0,
        "max_tokens": 800
    }

    if "extract" in model.lower():
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "person_entities",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "people": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "mention": {"type": "string", "description": "Name or relational mention"},
                                    "role": {"type": "string", "description": "Role or relationship"}
                                },
                                "required": ["mention", "role"],
                                "additionalProperties": False
                            }
                        }
                    },
                    "required": ["people"],
                    "additionalProperties": False
                }
            }
        }
    else:
        payload["reasoning"] = {"enabled": False}
        payload["response_format"] = {"type": "json_object"}

    resp_data = post_json_with_retry(
        url, headers, payload, api_label="OpenRouter Extraction API", timeout=45, max_retries=max_retries, base_delay=3.0
    )
    content = (resp_data["choices"][0]["message"].get("content") or "").strip()
    if content.startswith("```"):
        parts = content.split("```")
        if len(parts) >= 2:
            content = parts[1].strip()
            if content.lower().startswith("json"):
                content = content[4:].strip()
    try:
        parsed = json.loads(content)
        if isinstance(parsed, dict):
            sr = parsed.get("structured_result")
            if isinstance(sr, str):
                try:
                    sr = json.loads(sr)
                except json.JSONDecodeError:
                    pass
            if isinstance(sr, dict) and "people" in sr:
                parsed = sr["people"]
            elif isinstance(sr, list) and sr:
                parsed = sr
            elif "people" in parsed:
                parsed = parsed["people"]
            elif parsed.get("entities"):
                parsed = parsed["entities"]
            elif isinstance(sr, dict):
                # Any list inside structured_result
                for val in sr.values():
                    if isinstance(val, list):
                        parsed = val
                        break
        return json.dumps(parsed, ensure_ascii=False)
    except Exception:
        return json.dumps([{"mention": content[:80], "role": "unparsed"}], ensure_ascii=False)
