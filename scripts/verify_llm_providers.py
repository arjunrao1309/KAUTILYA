"""LLM provider verification (Phase 2 §6) — retries, rate limits, cost, health.

Exercises the real ``app.llm.providers`` code with a stubbed HTTP transport, so
no network or API key is needed. Verifies that transient failures are retried,
that a persistent rate limit is reported as such, that usage is costed from a
published price list (and reported unknown otherwise), and that every
``Generation`` carries its provenance.

Run from the repo root:  python scripts/verify_llm_providers.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import httpx  # noqa: E402

from app.llm import providers  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


class Stub:
    """A scripted httpx.request replacement. Each entry is status code | Exception."""

    def __init__(self, script: list) -> None:
        self.script = script
        self.calls = 0

    def __call__(self, method, url, **kwargs):
        self.calls += 1
        item = self.script[min(self.calls - 1, len(self.script) - 1)]
        if isinstance(item, Exception):
            raise item
        request = httpx.Request(method, url)
        if item == 429:
            return httpx.Response(429, headers={"retry-after": "0"}, json={"error": "rate"}, request=request)
        return httpx.Response(item, json={"ok": True}, request=request)


def with_stub(script: list):
    stub = Stub(script)
    original_request = providers.httpx.request
    original_backoff = providers.settings.llm_retry_backoff_seconds
    original_retries = providers.settings.llm_max_retries
    providers.httpx.request = stub
    providers.settings.llm_retry_backoff_seconds = 0.0
    providers.settings.llm_max_retries = 3
    return stub, (original_request, original_backoff, original_retries)


def restore(saved) -> None:
    original_request, original_backoff, original_retries = saved
    providers.httpx.request = original_request
    providers.settings.llm_retry_backoff_seconds = original_backoff
    providers.settings.llm_max_retries = original_retries


def test_retry_and_rate_limit() -> None:
    print("\n[§6 retries, backoff and rate-limit handling]")

    stub, saved = with_stub([429, 429, 200])
    try:
        response = providers.request("post", "http://x", provider="stub")
        check("recovers after transient 429s", response.status_code == 200, str(response.status_code))
        check("retried the expected number of times", stub.calls == 3, str(stub.calls))
    finally:
        restore(saved)

    stub, saved = with_stub([429])
    try:
        raised = ""
        try:
            providers.request("post", "http://x", provider="stub")
        except providers.LLMError as exc:
            raised = str(exc)
        check("persistent 429 raises LLMError", bool(raised), raised)
        check("rate limit named explicitly", "rate limit" in raised.lower(), raised)
        check("gave up after max retries", stub.calls == 3, str(stub.calls))
    finally:
        restore(saved)

    stub, saved = with_stub([httpx.ConnectError("boom"), 200])
    try:
        response = providers.request("post", "http://x", provider="stub")
        check("retries a network error", response.status_code == 200, str(response.status_code))
    finally:
        restore(saved)

    stub, saved = with_stub([503, 200])
    try:
        response = providers.request("post", "http://x", provider="stub")
        check("retries a 5xx", response.status_code == 200, str(response.status_code))
    finally:
        restore(saved)


def test_cost_and_provenance() -> None:
    print("\n[§6 cost tracking and provenance]")
    cost = providers.estimate_cost("llama-3.3-70b-versatile", 1000, 1000)
    check("known model is costed from the price list", cost == round(0.00059 + 0.00079, 6), str(cost))
    check("unknown model reports cost as unknown", providers.estimate_cost("mystery-model-9000", 100, 100) is None)

    generation = providers.Generation(
        text="hello", provider="groq", model_id="llama-3.3-70b-versatile",
        prompt_version="kautilya-prompt-v2", latency_ms=12,
        prompt_tokens=1000, completion_tokens=1000, cost_usd=cost,
    )
    payload = generation.as_dict()
    for field in ("provider", "model_id", "prompt_version", "latency_ms", "prompt_tokens", "completion_tokens", "cost_usd"):
        check(f"generation records {field}", field in payload and payload[field] is not None, str(payload))

    offline = providers.Generation.offline("no key", "kautilya-prompt-v2")
    check("offline fallback is labelled as fallback", offline.is_fallback and offline.provider == "offline")
    check("offline fallback costs zero", offline.cost_usd == 0.0, str(offline.cost_usd))


def test_health_shape() -> None:
    print("\n[§6 health check shape]")
    for name in ("groq", "gemini", "ollama"):
        provider = providers.build(name)
        health = provider.health()
        keys = {"provider", "ok", "detail", "model", "model_available"}
        check(f"{name}.health() returns the expected shape", keys <= set(health), str(health))
        check(f"{name}.health() never raises and reports ok:bool", isinstance(health["ok"], bool), str(health))

    inventory = providers.inventory(probe=False)
    check("inventory lists all providers plus offline",
          {row["name"] for row in inventory} == {"groq", "gemini", "ollama", "offline"}, str(inventory))


def main() -> int:
    print("KAUTILYA LLM provider verification (Phase 2 §6)")
    test_retry_and_rate_limit()
    test_cost_and_provenance()
    test_health_shape()
    print(f"\nRESULT: {'OK' if FAIL == 0 else str(FAIL) + ' FAILURES'}  (pass={PASS} fail={FAIL})")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
