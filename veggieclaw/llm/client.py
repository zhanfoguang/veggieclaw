"""LLM client abstraction supporting Anthropic and OpenAI-compatible APIs.

Reads configuration from environment variables:
  ANTHROPIC_API_KEY   → use Anthropic Claude API
  OPENAI_API_KEY      → use OpenAI-compatible API
  LLM_BASE_URL        → override base URL (for OpenAI-compatible endpoints)
  LLM_API_KEY         → override API key when LLM_BASE_URL is set
  LLM_MODEL           → model name override (default: claude-sonnet-4-6)
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-6"
DEFAULT_OPENAI_MODEL = "gpt-4o"
ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
OPENAI_API_URL = "https://api.openai.com/v1/chat/completions"


@dataclass
class LLMMessage:
    role: str  # "user" or "assistant"
    content: str


@dataclass
class LLMResponse:
    content: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)


class LLMError(RuntimeError):
    pass


@dataclass
class LLMClient:
    provider: str  # "anthropic" or "openai"
    api_key: str
    model: str
    base_url: str
    timeout: int = 120

    def chat(
        self,
        messages: List[LLMMessage],
        *,
        system: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> LLMResponse:
        if self.provider == "anthropic":
            return self._call_anthropic(
                messages, system=system, max_tokens=max_tokens, temperature=temperature
            )
        return self._call_openai(
            messages, system=system, max_tokens=max_tokens, temperature=temperature
        )

    def _call_anthropic(
        self,
        messages: List[LLMMessage],
        *,
        system: Optional[str],
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }
        if system:
            payload["system"] = system

        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        raw = self._http_post(self.base_url, headers, payload)
        content_blocks = raw.get("content") or []
        text = "".join(b.get("text", "") for b in content_blocks if b.get("type") == "text")
        usage = raw.get("usage") or {}
        return LLMResponse(
            content=text,
            model=raw.get("model", self.model),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            raw=raw,
        )

    def _call_openai(
        self,
        messages: List[LLMMessage],
        *,
        system: Optional[str],
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        oai_messages: List[Dict[str, str]] = []
        if system:
            oai_messages.append({"role": "system", "content": system})
        oai_messages.extend({"role": m.role, "content": m.content} for m in messages)

        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": oai_messages,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "content-type": "application/json",
        }
        raw = self._http_post(self.base_url, headers, payload)
        choices = raw.get("choices") or []
        text = choices[0]["message"]["content"] if choices else ""
        usage = raw.get("usage") or {}
        return LLMResponse(
            content=text,
            model=raw.get("model", self.model),
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            raw=raw,
        )

    def _http_post(
        self, url: str, headers: Dict[str, str], payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8"))
            except Exception:
                detail = {}
            raise LLMError(f"LLM API error {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise LLMError(f"LLM network error: {exc.reason}") from exc


def get_default_client() -> LLMClient:
    """Build LLM client from environment variables."""
    model = os.environ.get("LLM_MODEL", "")

    # Explicit base_url + key (e.g., local Ollama or custom endpoint)
    custom_url = os.environ.get("LLM_BASE_URL", "")
    custom_key = os.environ.get("LLM_API_KEY", "")
    if custom_url and custom_key:
        return LLMClient(
            provider="openai",
            api_key=custom_key,
            model=model or DEFAULT_OPENAI_MODEL,
            base_url=custom_url.rstrip("/") + "/chat/completions",
        )

    # Anthropic
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if anthropic_key:
        return LLMClient(
            provider="anthropic",
            api_key=anthropic_key,
            model=model or DEFAULT_ANTHROPIC_MODEL,
            base_url=ANTHROPIC_API_URL,
        )

    # OpenAI
    openai_key = os.environ.get("OPENAI_API_KEY", "")
    if openai_key:
        return LLMClient(
            provider="openai",
            api_key=openai_key,
            model=model or DEFAULT_OPENAI_MODEL,
            base_url=OPENAI_API_URL,
        )

    raise LLMError(
        "No LLM API key found. Set ANTHROPIC_API_KEY, OPENAI_API_KEY, "
        "or LLM_BASE_URL + LLM_API_KEY environment variables."
    )
