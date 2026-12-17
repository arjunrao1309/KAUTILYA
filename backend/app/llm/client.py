"""LLM access layer (Phase 2).

A single ``LLM`` facade fronts the provider registry in
:mod:`app.llm.providers`. It keeps the original call surface (``chat``,
``chat_json``, ``describe_image``, ``transcribe``) for existing callers and adds
``*_traced`` variants that return a :class:`Generation` carrying the provider,
model id, prompt version, latency and token usage — the provenance every AI
output is required to record.

When no provider is configured the facade reports ``provider == "offline"`` and
every call raises ``LLMUnavailable`` so callers fall back to the deterministic
rule engine. Nothing here ever pretends a rule-based answer came from a model.
"""
from __future__ import annotations

import json
import time

from app.core.config import settings
from app.llm import providers
from app.llm.providers import Generation, LLMError, LLMUnavailable, inventory  # noqa: F401
from app.observability import metrics

# Fraction of characters used to approximate token usage when a provider does
# not return counts (Gemini/Ollama sometimes omit them). Clearly an estimate.
_CHARS_PER_TOKEN = 4


def _estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // _CHARS_PER_TOKEN)


class LLM:
    def __init__(self) -> None:
        self.prompt_version = settings.llm_prompt_version

    # ---- status ------------------------------------------------------------
    def _provider(self) -> providers.Provider | None:
        return providers.resolve()

    @property
    def available(self) -> bool:
        return self._provider() is not None

    @property
    def provider(self) -> str:
        provider = self._provider()
        return provider.name if provider else "offline"

    @property
    def text_model(self) -> str:
        provider = self._provider()
        return provider.text_model if provider else "kautilya-rule-engine"

    @property
    def vision_model(self) -> str:
        provider = self._provider()
        return provider.vision_model if provider else "kautilya-rule-engine"

    @property
    def audio_model(self) -> str:
        provider = self._provider()
        if provider and provider.supports_audio():
            return settings.groq_audio_model if provider.name == "groq" else f"{provider.name}-audio"
        return "kautilya-offline-mock"

    def supports_vision(self) -> bool:
        provider = self._provider()
        return bool(provider and provider.supports_vision())

    def supports_audio(self) -> bool:
        provider = self._provider()
        return bool(provider and provider.supports_audio())

    def status(self) -> dict:
        provider = self._provider()
        return {
            "provider": provider.name if provider else "offline",
            "model_id": provider.text_model if provider else "kautilya-rule-engine",
            "vision_model": provider.vision_model if provider else None,
            "available": provider is not None,
            "prompt_version": self.prompt_version,
            "requested": settings.llm_provider,
            "providers": inventory(),
        }

    def health(self, *, probe: bool = True) -> dict:
        """Report the active provider and, when ``probe``, a live reachability check."""
        provider = self._provider()
        return {
            "provider": provider.name if provider else "offline",
            "available": provider is not None,
            "prompt_version": self.prompt_version,
            "providers": inventory(probe=probe),
        }

    # ---- traced generation -------------------------------------------------
    def _run(self, fn, *args, **kwargs) -> Generation:
        provider = self._provider()
        if provider is None:
            raise LLMUnavailable("No AI provider is configured; using the deterministic rule engine.")
        start = time.perf_counter()
        text, prompt_tokens, completion_tokens = fn(*args, **kwargs)
        return Generation(
            text=text,
            provider=provider.name,
            model_id=kwargs.get("model") or getattr(provider, "text_model", "") or "",
            prompt_version=self.prompt_version,
            latency_ms=providers.clock_ms(start),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=providers.estimate_cost(
                kwargs.get("model") or getattr(provider, "text_model", ""), prompt_tokens, completion_tokens
            ),
        )

    def chat_traced(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1200,
        json_mode: bool = False,
    ) -> Generation:
        provider = self._provider()
        if provider is None:
            raise LLMUnavailable("No AI provider is configured.")
        start = time.perf_counter()
        try:
            text, prompt_tokens, completion_tokens = provider.chat(
                messages, model=model, temperature=temperature, max_tokens=max_tokens, json_mode=json_mode
            )
        except Exception:
            metrics.observe_llm_failure(provider.name, model or provider.text_model)
            raise
        if prompt_tokens is None:
            prompt_tokens = sum(_estimate_tokens(m.get("content") if isinstance(m.get("content"), str) else "") for m in messages)
        if completion_tokens is None:
            completion_tokens = _estimate_tokens(text)
        model_id = model or provider.text_model
        generation = Generation(
            text=text,
            provider=provider.name,
            model_id=model_id,
            prompt_version=self.prompt_version,
            latency_ms=providers.clock_ms(start),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=providers.estimate_cost(model_id, prompt_tokens, completion_tokens),
        )
        metrics.observe_llm_generation(generation)
        return generation

    def describe_image_traced(self, image_bytes: bytes, mime: str, prompt: str, *, model: str | None = None) -> Generation:
        provider = self._provider()
        if provider is None or not provider.supports_vision():
            raise LLMUnavailable("No vision-capable AI provider is configured.")
        start = time.perf_counter()
        try:
            text, prompt_tokens, completion_tokens = provider.describe_image(image_bytes, mime, prompt, model=model)
        except Exception:
            metrics.observe_llm_failure(provider.name, model or provider.vision_model)
            raise
        model_id = model or provider.vision_model
        generation = Generation(
            text=text,
            provider=provider.name,
            model_id=model_id,
            prompt_version=self.prompt_version,
            latency_ms=providers.clock_ms(start),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=providers.estimate_cost(model_id, prompt_tokens, completion_tokens),
        )
        metrics.observe_llm_generation(generation)
        return generation

    def transcribe_traced(self, audio_bytes: bytes, filename: str) -> Generation:
        provider = self._provider()
        if provider is None or not provider.supports_audio():
            raise LLMUnavailable("No audio-capable AI provider is configured.")
        start = time.perf_counter()
        try:
            text = provider.transcribe(audio_bytes, filename)
        except Exception:
            metrics.observe_llm_failure(provider.name, "audio")
            raise
        model_id = settings.groq_audio_model if provider.name == "groq" else f"{provider.name}-audio"
        completion_tokens = _estimate_tokens(text)
        generation = Generation(
            text=text,
            provider=provider.name,
            model_id=model_id,
            prompt_version=self.prompt_version,
            latency_ms=providers.clock_ms(start),
            prompt_tokens=None,
            completion_tokens=completion_tokens,
            cost_usd=providers.estimate_cost(model_id, None, completion_tokens),
        )
        metrics.observe_llm_generation(generation)
        return generation

    # ---- back-compat string API -------------------------------------------
    def chat(self, messages, *, model=None, temperature=0.2, max_tokens=1200, json_mode=False) -> str:
        return self.chat_traced(
            messages, model=model, temperature=temperature, max_tokens=max_tokens, json_mode=json_mode
        ).text

    def chat_json(self, messages, *, model=None, temperature=0.1, max_tokens=1500) -> object:
        """Ask for JSON and parse it, tolerating markdown code fences."""
        text = self.chat(messages, model=model, temperature=temperature, max_tokens=max_tokens, json_mode=True)
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("```", 2)[1] if cleaned.count("```") >= 2 else cleaned
            cleaned = cleaned.removeprefix("json").strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise LLMError("LLM did not return valid JSON.") from exc

    def describe_image(self, image_bytes: bytes, mime: str, prompt: str) -> str:
        return self.describe_image_traced(image_bytes, mime, prompt).text

    def transcribe(self, audio_bytes: bytes, filename: str) -> str:
        return self.transcribe_traced(audio_bytes, filename).text


llm = LLM()
