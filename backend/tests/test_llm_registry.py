"""Provider selection and degradation (ADR-0001)."""

import json
from collections.abc import AsyncIterator
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pytest

from ray.config import Settings
from ray.llm.base import (
    Chunk,
    CompletionRequest,
    LimitWindow,
    LLMMessage,
    ProviderRequestError,
    ProviderUnavailableError,
    RateLimitedError,
    StreamAccumulator,
    Usage,
)
from ray.llm.providers.mock import MockProvider
from ray.llm.registry import CallRecord, Degradation, ProviderRegistry, pinned_to
from tests.fakes import FakeProvider

REQUEST = CompletionRequest(messages=[LLMMessage(role="user", content="hi")])


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "llm_provider": "gemini",
        "llm_fallback_provider": "ollama",
        "gemini_api_key": "",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_mock_is_only_used_when_chosen_outright() -> None:
    """A canned reply must never stand in for a model that failed."""
    assert ProviderRegistry(_settings()).chain() == ("gemini", "ollama")
    assert ProviderRegistry(_settings(llm_fallback_provider="mock")).chain() == ("gemini",)
    assert ProviderRegistry(_settings(llm_provider="mock")).chain() == ("mock",)


def test_router_role_may_prefer_another_provider() -> None:
    registry = ProviderRegistry(_settings(llm_router_provider="ollama"))
    assert registry.chain("router") == ("ollama",)


def test_auto_mode_starts_with_the_preferred_provider_and_offers_the_rest() -> None:
    chain = ProviderRegistry(
        _settings(orchestration="auto", llm_provider="codex_cli", llm_fallback_provider="")
    ).chain()
    assert chain[0] == "codex_cli"
    assert {"claude_cli", "grok_cli", "devin_cli", "gemini", "antigravity_cli"} <= set(chain)
    assert "mock" not in chain and "ollama" not in chain


async def test_unconfigured_gemini_is_skipped_not_fatal() -> None:
    """A missing API key is a configuration state, not an error."""
    registry = ProviderRegistry(_settings())
    registry.register("ollama", FakeProvider(name="ollama"))
    assert (await registry.complete(REQUEST)).provider == "ollama"


async def test_active_provider_tracks_answers_not_router() -> None:
    registry = ProviderRegistry(_settings())
    registry.register("ollama", FakeProvider(name="ollama"))
    await registry.complete(REQUEST, role="router")
    assert registry.active_provider is None
    await registry.complete(REQUEST)
    assert registry.active_provider == "ollama"


async def test_rate_limited_provider_falls_back_and_reports_degradation() -> None:
    registry = ProviderRegistry(_settings(gemini_api_key="set"))
    failing = FakeProvider(name="gemini", fail_with=RateLimitedError("quota", provider="gemini"))
    registry.register("gemini", failing)
    registry.register("ollama", FakeProvider(["real"], name="ollama"))

    degradations: list[Degradation] = []
    for _ in range(2):
        accumulator = StreamAccumulator()
        async for chunk in registry.stream(REQUEST, on_degrade=degradations.append):
            accumulator.add(chunk)
        assert accumulator.text == "real"

    assert [d.failed_provider for d in degradations] == ["gemini", "gemini"]
    # The second turn did not pay for the same failure again.
    assert len(failing.calls) == 1


async def test_a_pinned_provider_is_tried_even_after_a_failure_and_never_replaced() -> None:
    registry = ProviderRegistry(_settings())
    failure = ProviderUnavailableError("down", provider="grok_cli")
    grok = FakeProvider(name="grok_cli", fail_with=failure)
    registry.register("grok_cli", grok)
    registry.register("ollama", FakeProvider(name="ollama"))
    with pinned_to("grok_cli"):
        for _ in range(2):
            with pytest.raises(ProviderUnavailableError, match="down"):
                await registry.complete(REQUEST)
    assert len(grok.calls) == 2


async def test_a_provider_known_to_be_out_of_allowance_is_not_tried() -> None:
    registry = ProviderRegistry(_settings())
    gemini = FakeProvider(name="gemini")
    registry.register("gemini", gemini)
    registry.register("ollama", FakeProvider(name="ollama"))
    later = datetime.now(UTC) + timedelta(hours=1)
    registry.note_limits("gemini", [LimitWindow("week", "Week", 100, later)])
    assert (await registry.complete(REQUEST)).provider == "ollama"
    registry.note_limits("gemini", [LimitWindow("week", "Week", 100, later - timedelta(hours=2))])
    assert (await registry.complete(REQUEST)).provider == "gemini"


async def test_every_call_reaches_the_ledger_once_with_reported_usage() -> None:
    class Metered(FakeProvider):
        async def stream(self, request: CompletionRequest) -> AsyncIterator[Chunk]:
            yield Chunk(text="hi")
            yield Chunk(is_final=True, usage=Usage(10, 4, 2, "m"))

    registry = ProviderRegistry(_settings())
    failure = ProviderUnavailableError("down", provider="gemini")
    registry.register("gemini", FakeProvider(name="gemini", fail_with=failure))
    registry.register("ollama", Metered(name="ollama"))
    records: list[CallRecord] = []
    registry.on_call = records.append
    _ = [chunk async for chunk in registry.stream(REQUEST)]
    assert [(r.provider, r.ok, r.error) for r in records] == [
        ("gemini", False, "down"),
        ("ollama", True, ""),
    ]
    assert records[0].usage is None
    assert records[1].usage == Usage(10, 4, 2, "m")


async def test_non_retryable_error_is_not_retried_elsewhere() -> None:
    """A malformed request would fail identically on the fallback."""
    registry = ProviderRegistry(_settings(llm_provider="mock"))
    registry.register(
        "mock",
        FakeProvider(name="mock", fail_with=ProviderRequestError("bad request", provider="mock")),
    )
    with pytest.raises(ProviderRequestError):
        await registry.complete(REQUEST)


async def test_failure_after_first_chunk_is_not_retried() -> None:
    """Restarting mid-stream would duplicate tokens the user has already read."""
    registry = ProviderRegistry(_settings(llm_provider="mock"))
    registry.register(
        "mock",
        FakeProvider(
            ["one", "two", "three"],
            name="mock",
            fail_with=ProviderUnavailableError("died", provider="mock"),
            fail_after_chunks=2,
        ),
    )

    seen: list[str] = []
    with pytest.raises(ProviderUnavailableError):
        async for chunk in registry.stream(REQUEST):
            seen.append(chunk.text)
    assert seen == ["one", "two"]


def test_describe_explains_why_a_provider_is_unusable() -> None:
    registry = ProviderRegistry(_settings(llm_provider="gemini", gemini_api_key=""))
    described = {info.name: info for info in registry.describe()}
    assert described["gemini"].configured is False
    assert "RAY_GEMINI_API_KEY" in described["gemini"].detail
    assert "mock" not in described


async def test_mock_provider_streams_in_fragments() -> None:
    """Consumers must exercise accumulation, not receive one big chunk."""
    provider = MockProvider()
    chunks = [chunk async for chunk in provider.stream(REQUEST)]
    assert len([c for c in chunks if c.text]) > 1
    assert chunks[-1].is_final
    assert "hi" in "".join(c.text for c in chunks)


async def test_describe_never_returns_the_credential() -> None:
    """A leaked key would leak to the browser: `/chat/providers` is client-visible."""
    sentinel = "sk-do-not-leak-me"
    registry = ProviderRegistry(_settings(gemini_api_key=sentinel))

    blob = json.dumps([asdict(info) for info in registry.describe()])

    assert sentinel not in blob
    assert "gemini" in blob
