"""Chat client for an OpenAI-compatible server (vLLM or llama.cpp) with strict output validation."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

MAX_SENTENCES = 4
EXPLANATION_SCHEMA = {
    "type": "object",
    "properties": {
        # Small models can repeat themselves; the limit makes them close the JSON before the token limit.
        "explanation": {"type": "string", "maxLength": 800},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["explanation", "evidence_ids"],
}


class InvalidModelOutput(ValueError):
    pass


class VLLMClient:
    def __init__(self, base_url: str | None = None, model: str | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = (base_url or settings.vllm_base_url).rstrip("/")
        self.model = model or settings.vllm_model
        self.transport = transport

    async def explain(self, messages: list[dict[str, str]], valid_ids: set[str]) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": 400,
            # The server constrains decoding to this schema, so parsing failures are rare but still checked.
            "response_format": {"type": "json_schema", "json_schema": {"name": "explanation", "schema": EXPLANATION_SCHEMA}},
        }
        async with httpx.AsyncClient(timeout=settings.llm_timeout, transport=self.transport) as client:
            response = await client.post(f"{self.base_url}/chat/completions", json=payload)
            response.raise_for_status()
        body = response.json()
        try:
            result = json.loads(body["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise InvalidModelOutput(f"model did not return JSON: {exc}") from exc
        return validate_explanation(result, valid_ids) | {"usage": body.get("usage", {})}


def validate_explanation(result: Any, valid_ids: set[str]) -> dict[str, Any]:
    """Reject output that is malformed or cites evidence the application never produced."""
    if not isinstance(result, dict):
        raise InvalidModelOutput("explanation must be an object")
    explanation, cited = result.get("explanation"), result.get("evidence_ids")
    if not isinstance(explanation, str) or not explanation.strip():
        raise InvalidModelOutput("explanation must be a non-empty string")
    if not isinstance(cited, list) or not all(isinstance(item, str) for item in cited):
        raise InvalidModelOutput("evidence_ids must be a list of strings")
    unknown = set(cited) - valid_ids
    if unknown:
        raise InvalidModelOutput(f"model cited unknown evidence: {sorted(unknown)}")
    if not cited and valid_ids:
        raise InvalidModelOutput("model cited no evidence")
    return {"explanation": _shorten(explanation.strip()), "evidence_ids": cited}


def _shorten(text: str) -> str:
    """Keep the first few sentences, dropping one that was cut off by the length limit."""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) > 1 and sentences[-1][-1] not in ".!?\"'":
        sentences.pop()
    return " ".join(sentences[:MAX_SENTENCES])
