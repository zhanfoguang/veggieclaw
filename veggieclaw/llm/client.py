"""LLM client abstraction supporting Anthropic and OpenAI-compatible APIs.

Reads configuration from environment variables:
  ANTHROPIC_API_KEY   → use Anthropic Claude API
  OPENAI_API_KEY      → use OpenAI-compatible API
  LLM_BASE_URL        → override base URL (for OpenAI-compatible endpoints)
  LLM_API_KEY         → override API key when LLM_BASE_URL is set
  LLM_MODEL           → model name override (default: claude-sonnet-4-6)
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-6"
DEFAULT_OPENAI_MODEL = "gpt-4o"
ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
OPENAI_API_URL = "https://api.openai.com/v1/chat/completions"

# Auto-load .env when python-dotenv is available, so CLI usage matches README.
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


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

    def vision(
        self,
        *,
        prompt: str,
        image_paths: List[str],
        system: Optional[str] = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> LLMResponse:
        if not image_paths:
            raise LLMError("vision() requires at least one image path")
        if self.provider == "anthropic":
            return self._call_anthropic_vision(
                prompt=prompt,
                image_paths=image_paths,
                system=system,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        return self._call_openai_vision(
            prompt=prompt,
            image_paths=image_paths,
            system=system,
            max_tokens=max_tokens,
            temperature=temperature,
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

    def _call_anthropic_vision(
        self,
        *,
        prompt: str,
        image_paths: List[str],
        system: Optional[str],
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        content: List[Dict[str, Any]] = []
        for image_path in image_paths:
            media_type, data = self._read_image_as_base64(image_path)
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": data,
                    },
                }
            )
        content.append({"type": "text", "text": prompt})

        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": "user", "content": content}],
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

    def _call_openai_vision(
        self,
        *,
        prompt: str,
        image_paths: List[str],
        system: Optional[str],
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        user_content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
        for image_path in image_paths:
            media_type, data = self._read_image_as_base64(image_path)
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{media_type};base64,{data}",
                    },
                }
            )

        oai_messages: List[Dict[str, Any]] = []
        if system:
            oai_messages.append({"role": "system", "content": system})
        oai_messages.append({"role": "user", "content": user_content})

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
        message = choices[0].get("message", {}) if choices else {}
        content = message.get("content", "")
        if isinstance(content, list):
            text = "".join(
                part.get("text", "") for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        else:
            text = str(content or "")
        usage = raw.get("usage") or {}
        return LLMResponse(
            content=text,
            model=raw.get("model", self.model),
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            raw=raw,
        )

    def _read_image_as_base64(self, image_path: str) -> tuple[str, str]:
        path = Path(image_path).expanduser()
        if not path.is_file():
            raise LLMError(f"image file not found: {image_path}")

        media_type, _ = mimetypes.guess_type(str(path))
        if media_type not in {"image/jpeg", "image/png", "image/gif", "image/webp"}:
            suffix = path.suffix.lower()
            if suffix in {".jpg", ".jpeg"}:
                media_type = "image/jpeg"
            elif suffix == ".png":
                media_type = "image/png"
            elif suffix == ".gif":
                media_type = "image/gif"
            elif suffix == ".webp":
                media_type = "image/webp"
            else:
                raise LLMError(
                    f"unsupported image type for vision input: {image_path} "
                    "(supported: jpg, jpeg, png, gif, webp)"
                )

        data = base64.b64encode(path.read_bytes()).decode("ascii")
        return media_type, data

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
