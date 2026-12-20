"""Who does a piece of work, and what happens when they cannot."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import Settings, claude_profile_folders
from ray.core import routing
from ray.core.addressing import read
from ray.domain.work import Policy, Route
from ray.llm.base import (
    CompletionRequest,
    LimitWindow,
    LLMMessage,
    ModelInfo,
    NotSetUpError,
    ProviderUnavailableError,
    RateLimitedError,
)
from ray.llm.providers.claude_cli import ClaudeCLIProvider
from ray.llm.providers.grok_cli import parse_quota
from ray.llm.registry import Choice, ProviderRegistry, choosing
from ray.schemas import WorkspaceRead, WorkspaceWrite
from ray.services import space_service
from tests.fakes import FakeProvider

REQUEST = CompletionRequest(messages=[LLMMessage(role="user", content="hi")])
CODEX = [
    ModelInfo("gpt-6.3-astra", "", ("low", "medium", "high", "xhigh", "ultra"), True),
    ModelInfo("gpt-6.2-sol", "", ("low", "medium", "high")),
    ModelInfo("gpt-6.1-sol", "", ("low", "medium", "high")),
]
CLAUDE = [ModelInfo("opus", "", ()), ModelInfo("sonnet", "", ())]


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("What time is it?", "chat"),
        ("Thanks, that plan sounds good", "chat"),
        ("Okay, brain dump. I have three things on my mind", "plan"),
        ("Help me plan my week", "plan"),
        ("Can you make me a study plan for calculus", "plan"),
        ("Design a system for offline sync", "design"),
        ("There is a race condition in the importer", "design"),
        ("What are people saying about the new phone", "research"),
        ("x = 3 on the left side", "chat"),
        ("word " * 300, "plan"),
        ("Have First Mate fix the importer with two workers", "coordinate"),
        ("What is FirstMate doing?", "chat"),
        ("Ray, improve how you routed that", "repair"),
        ("There's a bug in you, the mic closes early", "repair"),
        ("Fix the bug in my parser", "chat"),
    ],
)
def test_wording_decides_the_kind_of_work(message: str, intent: str) -> None:
    assert routing.intent_of(message) == intent


def space(**preferences: str) -> WorkspaceRead:
    return WorkspaceRead.model_validate(
        {
            "id": uuid.uuid4(), "slug": "s", "name": "Study", "kind": "study", "aliases": [],
            "project": "", "note_folders": [], "guidance": "", "preferences": preferences,
            "archived": False, "created_at": datetime.now(UTC), "updated_at": datetime.now(UTC),
        }
    )  # fmt: skip


def test_what_was_said_beats_the_workspace_and_the_workspace_beats_the_policy() -> None:
    policy = Policy(routes={"plan": Route(provider="codex_cli", effort="medium")})
    study = space(provider="gemini")

    def who(message: str, **more: object) -> tuple[str, str, bool]:
        made = routing.decide(intent="plan", policy=policy, address=read(message), **more)  # type: ignore[arg-type]
        return made.provider, made.effort, made.pinned

    assert who("plan my week") == ("codex_cli", "medium", False)
    assert who("plan my week", workspace=study) == ("gemini", "medium", True)
    assert who("plan my week", workspace=study, selected="grok_cli")[0] == "grok_cli"
    assert who("Claude, with high effort, plan my week", workspace=study) == (
        "claude_cli",
        "high",
        True,
    )


@pytest.mark.parametrize(
    ("said", "models", "found"),
    [
        ("sol", CODEX, "gpt-6.2-sol"),
        ("6.1 sol", CODEX, "gpt-6.1-sol"),
        ("gpt-6.3-astra", CODEX, "gpt-6.3-astra"),
        ("opus", CLAUDE, "opus"),
        ("opus 5.5", CLAUDE, "claude-opus-5-5"),
        ("luna", CODEX, None),
        ("", CODEX, ""),
    ],
)
def test_a_spoken_model_becomes_a_real_one_or_none(
    said: str, models: list[ModelInfo], found: str | None
) -> None:
    assert routing.exact_model(said, models) == found


def test_an_effort_a_model_lacks_becomes_the_nearest_that_does_not_cost_more() -> None:
    assert routing.exact_effort("max", "gpt-6.2-sol", CODEX) == "high"
    assert routing.exact_effort("xhigh", "gpt-6.3-astra", CODEX) == "xhigh"
    assert routing.exact_effort("high", "opus", CLAUDE) == ""


async def test_a_model_the_account_lacks_is_an_answer_not_a_substitute() -> None:
    registry = ProviderRegistry(Settings())
    codex = FakeProvider(name="codex_cli")
    codex.list_models = lambda: _later(CODEX)  # type: ignore[method-assign]
    registry.register("codex_cli", codex)
    decision = routing.decide(intent="chat", policy=Policy(), address=read("Ask GPT 9 Sol: hi"))
    with pytest.raises(ProviderUnavailableError, match="has no model called"):
        await routing.settle(decision, [], registry)


async def _later(models: list[ModelInfo]) -> list[ModelInfo]:
    return models


def _pair(failure: Exception) -> tuple[ProviderRegistry, FakeProvider]:
    registry = ProviderRegistry(Settings(llm_provider="codex_cli", llm_fallback_provider=""))
    registry.register("codex_cli", FakeProvider(name="codex_cli", fail_with=failure))
    other = FakeProvider(["other"], name="claude_cli")
    registry.register("claude_cli", other)
    return registry, other


async def test_only_a_spent_allowance_hands_over_and_only_to_an_approved_alternate() -> None:
    spent = RateLimitedError("spent", provider="codex_cli")
    allowed = Choice("codex_cli", pinned=False, alternates=("claude_cli",))

    registry, other = _pair(spent)
    with choosing(allowed):
        assert (await registry.complete(REQUEST)).provider == "claude_cli"

    for failure, choice in (
        (ProviderUnavailableError("broke", provider="codex_cli"), allowed),
        (spent, Choice("codex_cli", pinned=False, alternates=())),
        (spent, Choice("codex_cli", pinned=True, alternates=("claude_cli",))),
    ):
        registry, other = _pair(failure)
        with choosing(choice), pytest.raises(type(failure)):
            await registry.complete(REQUEST)
        assert not other.calls


async def test_a_missing_sign_in_hands_over() -> None:
    registry, _ = _pair(NotSetUpError("not signed in", provider="codex_cli"))
    with choosing(Choice("codex_cli", pinned=False, alternates=("claude_cli",))):
        assert (await registry.complete(REQUEST)).provider == "claude_cli"


async def test_the_chosen_model_is_not_passed_to_someone_else() -> None:
    registry, other = _pair(RateLimitedError("spent", provider="codex_cli"))
    with choosing(
        Choice("codex_cli", "gpt-6.2-sol", "high", pinned=False, alternates=("claude_cli",))
    ):
        await registry.complete(REQUEST)
    assert (other.calls[0].model, other.calls[0].reasoning) == ("", "")


async def test_a_second_account_is_never_used_unasked() -> None:
    settings = Settings(
        llm_provider="claude_cli", llm_fallback_provider="", claude_profiles=["school=~/x"]
    )
    assert list(claude_profile_folders(settings.claude_profiles)) == ["claude_school_cli"]
    registry = ProviderRegistry(settings)
    first = RateLimitedError("spent", provider="claude_cli")
    registry.register("claude_cli", FakeProvider(name="claude_cli", fail_with=first))
    second = FakeProvider(name="claude_school_cli")
    registry.register("claude_school_cli", second)
    with pytest.raises(RateLimitedError):
        await registry.complete(REQUEST)
    assert not second.calls


async def test_each_claude_account_keeps_its_own_folder() -> None:
    plain = ClaudeCLIProvider(binary="claude")
    other = ClaudeCLIProvider(binary="claude", name="claude_school_cli", config_dir="/tmp/school")
    assert plain.name == "claude_cli" and other.name == "claude_school_cli"
    assert other.environment.get("CLAUDE_CONFIG_DIR") == "/tmp/school"
    assert "CLAUDE_CONFIG_DIR" not in plain.environment


def test_grok_reports_what_the_quota_tool_says_and_nothing_else() -> None:
    assert parse_quota("not json") == []


async def test_an_expired_reading_stops_nobody() -> None:
    registry, _ = _pair(RateLimitedError("x", provider="codex_cli"))
    fine = FakeProvider(["ok"], name="codex_cli")
    registry.register("codex_cli", fine)
    past = datetime.now(UTC) - timedelta(minutes=1)
    registry.note_limits("codex_cli", [LimitWindow("week", "Week", 100, past)])
    assert (await registry.complete(REQUEST)).text == "ok"


async def test_a_message_finds_its_workspace(session: AsyncSession, user_id: uuid.UUID) -> None:
    await space_service.listed(session, user_id)
    await space_service.write(
        session,
        user_id,
        WorkspaceWrite(name="Orchard", kind="project", aliases=["the orchard app"]),
    )
    spaces = await space_service.listed(session, user_id)

    def where(message: str) -> str:
        found = space_service.spoken_of(message, spaces)
        return found.name if found else ""

    assert where("How is Orchard going?") == "Orchard"
    assert where("in my school workspace, what is due?") == "School"
    assert where("I walked home from school") == ""
    with pytest.raises(Exception, match="Unknown provider"):
        await space_service.write(
            session, user_id, WorkspaceWrite(name="X", preferences={"provider": "hal"})
        )


@pytest.mark.parametrize(
    ("message", "provider"),
    [
        ("The balloon was filled with helium.", ""),
        ("He ended the poem with haiku", ""),
        ("Draft the essay with Opus", "claude_cli"),
        ("Review this with neon on high", "antigravity_cli"),
        ("Use neon to review this", "antigravity_cli"),
    ],
)
def test_an_ordinary_word_is_not_a_request_for_a_model(message: str, provider: str) -> None:
    named = read(message).named
    assert (named[0].entry.name if named else "") == provider


def test_an_effort_below_everything_a_model_has_is_left_to_the_model() -> None:
    high_only = [ModelInfo(id="m", label="m", efforts=("high", "xhigh"), default=True)]
    assert routing.exact_effort("low", "m", high_only) == ""
    assert routing.exact_effort("turbo", "m", high_only) == ""


async def test_a_default_model_the_account_does_not_list_falls_back_to_its_default() -> None:
    from ray.core.routing import settle
    from ray.domain.work import RouteDecision

    class Empty:
        async def models(self, name: str) -> list[object]:
            return []

    decision = RouteDecision(provider="codex_cli", model="astra", effort="low")
    settled = await settle(decision, [], Empty())  # type: ignore[arg-type]
    assert settled.model == "" and "default model" in settled.reason
    pinned = RouteDecision(provider="codex_cli", model="astra", effort="low", model_said=True)
    with pytest.raises(Exception, match="no model called astra"):
        await settle(pinned, [], Empty())  # type: ignore[arg-type]


def test_the_real_defaults_send_conversation_to_chatgpt_and_app_work_to_a_stronger_model() -> None:
    from ray.domain import work

    real = work.REAL_DEFAULT_ROUTES()  # type: ignore[attr-defined]
    assert (real["chat"].provider, real["chat"].model) == ("codex_cli", "astra")
    assert (real["act"].provider, real["act"].model) == ("codex_cli", "astra")
    assert work.Policy().alternates["codex_cli"][0] == "claude_cli"


@pytest.mark.parametrize(
    ("said", "intent"),
    [
        ("Open Calculator on my Mac and calculate 25 times 17", "act"),
        ("can you click the play button in Spotify", "act"),
        ("what's the capital of France", "chat"),
        ("open a pull request plan for me", "chat"),
        ("Make that into a plan but don't start anything", "plan"),
        ("can you turn all of this into a plan", "plan"),
    ],
)
def test_app_work_is_recognised(said: str, intent: str) -> None:
    from ray.core.routing import intent_of

    assert intent_of(said) == intent
