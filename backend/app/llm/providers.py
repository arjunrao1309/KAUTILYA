"""Multi-provider AI abstraction (Phase 2).

Three interchangeable back-ends can serve the assistant:

* ``groq``   — Groq's OpenAI-compatible REST API (cloud; text, vision, Whisper).
* ``gemini`` — Google's Generative Language API (cloud; text and vision).
* ``ollama`` — a local Ollama daemon (fully offline inference).

A fourth, ``offline``, is not a provider at all: it is the explicit signal that
no model is configured, so callers run the deterministic rule engine and label
the result as such. Every real call returns a :class:`Generation` that records
the provider, the exact model id, the prompt version, the wall-clock latency and
the token usage, so no AI output can be mistaken for a rule-based fallback (or
the other way round).
"""
from __future__ import annotations

import base64
import json
import time
from dataclasses import asdict, dataclass

import httpx

from app.core.config import settings


class LLMUnavailable(RuntimeError):
    """Raised when the selected provider is not configured."""


class LLMError(RuntimeError):
    """Raised when a provider rejects or fails a request."""


@dataclass
class Generation:
    """One model output plus the provenance needed to audit it."""

    text: str
    provider: str
    model_id: str
    prompt_version: str
    latency_ms: int
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float | None = None
    is_fallback: bool = False
    fallback_reason: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def offline(cls, reason: str, prompt_version: str) -> "Generation":
        return cls(
            text="",
            provider="offline",
            model_id="kautilya-rule-engine",
            prompt_version=prompt_version,
            latency_ms=0,
            prompt_tokens=None,
            completion_tokens=None,
            cost_usd=0.0,
            is_fallback=True,
            fallback_reason=reason,
        )


# Published price lists, USD per 1,000 tokens as (prompt, completion). Keyed by a
# lowercase substring of the model id. A model with no published price here has
# cost reported as ``None`` ("unknown") — never guessed.
_PRICING: dict[str, tuple[float, float]] = {
    "llama-3.3-70b": (0.00059, 0.00079),
    "llama-3.1-8b": (0.00005, 0.00008),
    "llama-4-scout": (0.00011, 0.00034),
    "gemini-1.5-flash": (0.000075, 0.0003),
    "gemini-2.0-flash": (0.0001, 0.0004),
    "gemini-1.5-pro": (0.00125, 0.005),
    "whisper-large-v3": (0.0, 0.0),  # billed per audio-second, not per token
}


def estimate_cost(model_id: str, prompt_tokens: int | None, completion_tokens: int | None) -> float | None:
    """Estimate spend in USD from a published price list, or ``None`` if unknown."""
    if model_id is None:
        return None
    key = model_id.lower()
    for prefix, (prompt_price, completion_price) in _PRICING.items():
        if prefix in key:
            prompt_cost = (prompt_tokens or 0) / 1000.0 * prompt_price
            completion_cost = (completion_tokens or 0) / 1000.0 * completion_price
            return round(prompt_cost + completion_cost, 6)
    return None


# Status codes worth retrying: rate limits, request-timeout and transient 5xx.
_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


def _retry_after_seconds(response, attempt: int) -> float:
    header = response.headers.get("retry-after") if response is not None else None
    if header:
        try:
            return max(0.0, float(header.strip()))
        except ValueError:
            pass
    return settings.llm_retry_backoff_seconds * (2 ** attempt)


def request(method: str, url: str, *, provider: str, **kwargs) -> httpx.Response:
    """HTTP request with bounded retries, backoff and explicit rate-limit handling.

    Retries network errors and retryable status codes (429 / 5xx / timeout) up to
    ``settings.llm_max_retries`` times, sleeping exponentially and honouring a
    ``Retry-After`` header. Raises :class:`LLMError` when every attempt is spent,
    with a message that names a rate limit as such rather than a generic failure.
    """
    attempts = max(1, int(settings.llm_max_retries))
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = httpx.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(_retry_after_seconds(None, attempt))
                continue
            raise LLMError(f"{provider} request failed after {attempts} attempt(s): {exc}") from exc
        if response.status_code in _RETRY_STATUS and attempt < attempts - 1:
            time.sleep(_retry_after_seconds(response, attempt))
            continue
        if response.status_code == 429:
            raise LLMError(f"{provider} rate limit exceeded (HTTP 429) after {attempts} attempt(s).")
        return response
    raise LLMError(f"{provider} request failed after {attempts} attempt(s): {last_error}")


class Provider:
    """Base class. ``name`` is the value reported to the API and the UI."""

    name = "provider"

    def __init__(self) -> None:
        self.timeout = settings.llm_timeout_seconds

    @property
    def configured(self) -> bool:  # pragma: no cover - overridden
        return False

    @property
    def text_model(self) -> str:  # pragma: no cover - overridden
        return ""

    @property
    def vision_model(self) -> str:  # pragma: no cover - overridden
        return ""

    def supports_vision(self) -> bool:
        return False

    def supports_audio(self) -> bool:
        return False

    def health(self) -> dict:
        """A cheap readiness probe: is the provider reachable and is the model available?

        Returns ``{"provider", "ok", "detail", "model", "model_available"}``.
        Never raises — a probe failure is reported as ``ok=False`` with the reason.
        """
        return {"provider": self.name, "ok": False, "detail": "provider is not configured",
                "model": self.text_model, "model_available": None}

    def chat(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1200,
        json_mode: bool = False,
    ) -> tuple[str, int | None, int | None]:
        raise LLMUnavailable(f"Provider '{self.name}' is not configured.")

    def describe_image(self, image_bytes: bytes, mime: str, prompt: str, *, model: str | None = None) -> tuple[str, int | None, int | None]:
        raise LLMUnavailable(f"Provider '{self.name}' cannot describe images.")

    def transcribe(self, audio_bytes: bytes, filename: str) -> str:
        raise LLMUnavailable(f"Provider '{self.name}' cannot transcribe audio.")


# ---- Groq (OpenAI-compatible) ----------------------------------------------
class GroqProvider(Provider):
    name = "groq"

    def __init__(self) -> None:
        super().__init__()
        self.api_key = settings.groq_api_key
        self.base_url = settings.groq_base_url.rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def text_model(self) -> str:
        return settings.groq_text_model

    @property
    def vision_model(self) -> str:
        return settings.groq_vision_model

    def supports_vision(self) -> bool:
        return bool(self.api_key)

    def supports_audio(self) -> bool:
        return bool(self.api_key)

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise LLMUnavailable("Groq API key is not configured.")
        return {"Authorization": f"Bearer {self.api_key}"}

    def _list_models(self) -> list[str]:
        response = request("get", f"{self.base_url}/models", provider="groq", headers=self._headers(), timeout=self.timeout)
        if response.status_code >= 400:
            raise LLMError(f"Groq model list returned HTTP {response.status_code}: {response.text[:200]}")
        return [row.get("id", "") for row in (response.json().get("data") or []) if row.get("id")]

    def health(self) -> dict:
        if not self.api_key:
            return {"provider": self.name, "ok": False, "detail": "API key is not configured",
                    "model": self.text_model, "model_available": None}
        try:
            models = self._list_models()
        except (LLMError, LLMUnavailable) as exc:
            return {"provider": self.name, "ok": False, "detail": str(exc),
                    "model": self.text_model, "model_available": None}
        available = self.text_model in models
        return {"provider": self.name, "ok": True, "detail": f"{len(models)} model(s) reachable",
                "model": self.text_model, "model_available": available}

    def chat(self, messages, *, model=None, temperature=0.2, max_tokens=1200, json_mode=False):
        payload: dict = {
            "model": model or self.text_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        response = request(
            "post",
            f"{self.base_url}/chat/completions",
            provider="groq",
            json=payload,
            headers=self._headers(),
            timeout=self.timeout,
        )
        if response.status_code >= 400:
            raise LLMError(f"Groq returned HTTP {response.status_code}: {response.text[:300]}")
        data = response.json()
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("Groq returned an unexpected payload.") from exc
        usage = data.get("usage") or {}
        return text, usage.get("prompt_tokens"), usage.get("completion_tokens")

    def describe_image(self, image_bytes, mime, prompt, *, model=None):
        encoded = base64.b64encode(image_bytes).decode("ascii")
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}},
                ],
            }
        ]
        # trim the giant data URI from the token estimate; providers bill it though
        return self.chat(messages, model=model or self.vision_model, temperature=0.1, max_tokens=700)

    def transcribe(self, audio_bytes: bytes, filename: str) -> str:
        response = request(
            "post",
            f"{self.base_url}/audio/transcriptions",
            provider="groq",
            files={"file": (filename, audio_bytes, "application/octet-stream")},
            data={"model": settings.groq_audio_model, "response_format": "json"},
            headers=self._headers(),
            timeout=self.timeout,
        )
        if response.status_code >= 400:
            raise LLMError(f"Groq transcription returned HTTP {response.status_code}: {response.text[:300]}")
        return response.json().get("text", "")


# ---- Google Gemini ---------------------------------------------------------
class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self) -> None:
        super().__init__()
        self.api_key = settings.gemini_api_key
        self.base_url = settings.gemini_base_url.rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def text_model(self) -> str:
        return settings.gemini_text_model

    @property
    def vision_model(self) -> str:
        return settings.gemini_vision_model

    def supports_vision(self) -> bool:
        return bool(self.api_key)

    def supports_audio(self) -> bool:
        return bool(self.api_key)

    def _split(self, messages: list[dict]) -> tuple[dict, list[dict]]:
        """Separate the system instruction from the turn list (Gemini's shape)."""
        system_parts: list[dict] = []
        contents: list[dict] = []
        for message in messages:
            role = message.get("role", "user")
            content = message.get("content")
            if role == "system":
                text = content if isinstance(content, str) else json.dumps(content)
                system_parts.append({"text": text})
                continue
            if isinstance(content, str):
                parts = [{"text": content}]
            else:
                parts = content  # already provider-shaped (vision)
            contents.append({"role": "user" if role == "user" else "model", "parts": parts})
        system = {"parts": system_parts} if system_parts else {}
        return system, contents

    def _generate(self, model: str, system: dict, contents: list[dict], *, temperature: float, max_tokens: int, json_mode: bool) -> tuple[str, int | None, int | None]:
        if not self.api_key:
            raise LLMUnavailable("Gemini API key is not configured.")
        body: dict = {
            "contents": contents,
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if system:
            body["systemInstruction"] = system
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        response = request(
            "post",
            f"{self.base_url}/models/{model}:generateContent",
            provider="gemini",
            params={"key": self.api_key},
            json=body,
            timeout=self.timeout,
        )
        if response.status_code >= 400:
            raise LLMError(f"Gemini returned HTTP {response.status_code}: {response.text[:300]}")
        data = response.json()
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts)
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("Gemini returned an unexpected payload.") from exc
        usage = data.get("usageMetadata") or {}
        return text, usage.get("promptTokenCount"), usage.get("candidatesTokenCount")

    def health(self) -> dict:
        if not self.api_key:
            return {"provider": self.name, "ok": False, "detail": "API key is not configured",
                    "model": self.text_model, "model_available": None}
        try:
            response = request("get", f"{self.base_url}/models", provider="gemini",
                               params={"key": self.api_key}, timeout=self.timeout)
        except (LLMError, LLMUnavailable) as exc:
            return {"provider": self.name, "ok": False, "detail": str(exc),
                    "model": self.text_model, "model_available": None}
        if response.status_code >= 400:
            return {"provider": self.name, "ok": False,
                    "detail": f"HTTP {response.status_code}: {response.text[:200]}",
                    "model": self.text_model, "model_available": None}
        names = [m.get("name", "").split("/")[-1] for m in (response.json().get("models") or [])]
        available = self.text_model in names
        return {"provider": self.name, "ok": True, "detail": f"{len(names)} model(s) reachable",
                "model": self.text_model, "model_available": available}

    def chat(self, messages, *, model=None, temperature=0.2, max_tokens=1200, json_mode=False):
        system, contents = self._split(messages)
        return self._generate(model or self.text_model, system, contents, temperature=temperature, max_tokens=max_tokens, json_mode=json_mode)

    def describe_image(self, image_bytes, mime, prompt, *, model=None):
        encoded = base64.b64encode(image_bytes).decode("ascii")
        contents = [
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": mime, "data": encoded}},
                ],
            }
        ]
        return self._generate(model or self.vision_model, {}, contents, temperature=0.1, max_tokens=700, json_mode=False)

    def transcribe(self, audio_bytes: bytes, filename: str) -> str:
        encoded = base64.b64encode(audio_bytes).decode("ascii")
        mime = "audio/mpeg"
        if filename.lower().endswith(".wav"):
            mime = "audio/wav"
        contents = [
            {
                "role": "user",
                "parts": [
                    {"text": "Transcribe this audio verbatim. Return only the transcript text."},
                    {"inline_data": {"mime_type": mime, "data": encoded}},
                ],
            }
        ]
        text, _, _ = self._generate(self.text_model, {}, contents, temperature=0.0, max_tokens=2000, json_mode=False)
        return text


# ---- Ollama (local, OpenAI-compatible) -------------------------------------
class OllamaProvider(Provider):
    name = "ollama"
    _probe_at = 0.0
    _probe_value: set[str] = set()

    def __init__(self) -> None:
        super().__init__()
        self.base_url = settings.ollama_base_url.rstrip("/")

    @property
    def configured(self) -> bool:
        # Ollama is "configured" only when the daemon answers AND the model we
        # intend to use is actually installed. A running-but-empty daemon must
        # fall through to the deterministic offline path, not fail every call.
        return self.text_model in self._models()

    def _models(self) -> set[str]:
        now = time.time()
        if now - OllamaProvider._probe_at < 20.0:
            return OllamaProvider._probe_value
        names: set[str] = set()
        try:
            response = httpx.get(f"{self.base_url}/api/tags", timeout=1.5)
            response.raise_for_status()
            for model in response.json().get("models", []):
                name = model.get("name") or model.get("model")
                if name:
                    names.add(name)
        except Exception:
            names = set()
        OllamaProvider._probe_at = now
        OllamaProvider._probe_value = names
        return names

    @property
    def text_model(self) -> str:
        return settings.ollama_text_model

    @property
    def vision_model(self) -> str:
        return settings.ollama_vision_model

    def supports_vision(self) -> bool:
        return True

    def chat(self, messages, *, model=None, temperature=0.2, max_tokens=1200, json_mode=False):
        payload: dict = {
            "model": model or self.text_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        response = request(
            "post", f"{self.base_url}/v1/chat/completions", provider="ollama", json=payload, timeout=self.timeout
        )
        if response.status_code >= 400:
            raise LLMError(f"Ollama returned HTTP {response.status_code}: {response.text[:300]}")
        data = response.json()
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("Ollama returned an unexpected payload.") from exc
        usage = data.get("usage") or {}
        return text, usage.get("prompt_tokens"), usage.get("completion_tokens")

    def health(self) -> dict:
        models = self._models()
        if not models:
            return {"provider": self.name, "ok": False, "detail": "daemon unreachable or no models installed",
                    "model": self.text_model, "model_available": False}
        available = self.text_model in models
        return {"provider": self.name, "ok": True, "detail": f"{len(models)} model(s) installed",
                "model": self.text_model, "model_available": available}

    def describe_image(self, image_bytes, mime, prompt, *, model=None):
        encoded = base64.b64encode(image_bytes).decode("ascii")
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}},
                ],
            }
        ]
        return self.chat(messages, model=model or self.vision_model, temperature=0.1, max_tokens=700)


# Registry and resolution order for "auto".
_PROVIDER_FACTORY = {
    "groq": GroqProvider,
    "gemini": GeminiProvider,
    "ollama": OllamaProvider,
}
AUTO_ORDER = ("groq", "gemini", "ollama")


def build(name: str) -> Provider | None:
    factory = _PROVIDER_FACTORY.get(name)
    return factory() if factory else None


def resolve() -> Provider | None:
    """Pick the provider to use, honouring an explicit setting or 'auto'.

    Returns ``None`` when nothing is configured — the caller's cue to fall back
    to deterministic logic and label the output ``offline``.
    """
    wanted = (settings.llm_provider or "auto").strip().lower()
    if wanted in ("offline", "none", "rule", ""):
        return None
    if wanted != "auto":
        provider = build(wanted)
        if provider is not None and provider.configured:
            return provider
        return None
    for name in AUTO_ORDER:
        provider = build(name)
        if provider is not None and provider.configured:
            return provider
    return None


def inventory(probe: bool = False) -> list[dict]:
    """Every known provider and whether it is usable right now (for the UI).

    With ``probe=True`` each provider is actively health-checked (a cheap network
    call), so the caller learns reachability and model availability, not just
    whether a key is present.
    """
    rows = []
    for name in (*AUTO_ORDER, "offline"):
        if name == "offline":
            rows.append({"name": "offline", "configured": True, "kind": "rule-engine",
                         "text_model": "kautilya-rule-engine"})
            continue
        provider = build(name)
        configured = bool(provider and provider.configured)
        row = {
            "name": name,
            "configured": configured,
            "kind": "cloud" if name in ("groq", "gemini") else "local",
            "text_model": provider.text_model if provider else None,
            "vision": bool(provider and provider.supports_vision()),
            "audio": bool(provider and provider.supports_audio()),
        }
        if probe and provider is not None:
            row["health"] = provider.health()
        rows.append(row)
    return rows


def clock_ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)
