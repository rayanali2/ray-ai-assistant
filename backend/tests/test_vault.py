"""What leaves the vault, and what never does."""

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import Settings
from ray.core.contracts import RayRequest
from ray.core.events import TraceStreamEvent
from ray.core.orchestrator import Orchestrator
from ray.integrations.knowledge import ObsidianAdapter
from ray.integrations.vault import VaultIndex, redact
from ray.llm.registry import ProviderRegistry
from ray.services import integration_service, knowledge_service
from ray.tools.manager import ToolContext, get_manager
from tests.fakes import FakeProvider


@pytest.fixture
def root(tmp_path: Path) -> Path:
    notes = {
        "Projects/Greenhouse.md": "---\nstatus: open\n---\n# Greenhouse\n\nA sensor project.\n\n"
        "## Deadlines\n\nThe irrigation controller ships on 4 March.\n\n"
        "## Budget\n\nParts cost $220 so far.\n",
        "Projects/Other.md": "# Other\n\nUnrelated text about bread and baking.\n",
        "Inbox/Secret draft.md": "# Draft\n\nGreenhouse irrigation rumours.\n",
        ".trash/Old.md": "# Old\n\nGreenhouse irrigation, deleted.\n",
    }
    for name, text in notes.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


def _index(root: Path) -> VaultIndex:
    index = VaultIndex(root, exclude=["Inbox"])
    index.refresh()
    return index


def test_returns_the_matching_section_and_not_the_whole_note(root: Path) -> None:
    best = _index(root).search("When does the greenhouse irrigation controller ship?")[0]
    assert (best.path, best.heading) == ("Projects/Greenhouse.md", "Deadlines")
    assert "4 March" in best.text
    assert "$220" not in best.text and "status: open" not in best.text


def test_excluded_and_hidden_folders_are_never_searched(root: Path) -> None:
    paths = {found.path for found in _index(root).search("greenhouse irrigation", limit=20)}
    assert paths == {"Projects/Greenhouse.md"}


async def test_excluded_folders_cannot_be_read_by_path_either(root: Path) -> None:
    adapter = ObsidianAdapter(str(root), exclude=["Inbox"])
    assert not (await adapter.get_note("Inbox/Secret draft.md")).ok
    assert not (await adapter.get_note("Projects/../Inbox/Secret draft.md")).ok
    assert (await adapter.get_note("Projects/Other.md")).ok


async def test_a_sibling_folder_with_the_same_prefix_is_outside_the_vault(root: Path) -> None:
    sibling = root.parent / f"{root.name}-private"
    sibling.mkdir()
    (sibling / "note.md").write_text("private")
    assert not (await ObsidianAdapter(str(root)).get_note(f"../{sibling.name}/note.md")).ok


def test_bare_numbers_do_not_make_a_note_relevant(root: Path) -> None:
    (root / "Projects" / "Terms.md").write_text("# Terms\n\nStarts 17 January, ends 23 April.\n")
    found = _index(root).search("What is 17 times 23?")
    assert all(excerpt.matched < 2 for excerpt in found)
    assert _index(root).search("When do the 17 January terms start?")[0].matched >= 2


def test_changes_on_disk_are_picked_up(root: Path) -> None:
    index = _index(root)
    (root / "Projects/Other.md").unlink()
    (root / "Projects/New.md").write_text("# New\n\nTelescope mirror grinding.")
    index.refresh()
    assert not index.search("bread baking")
    assert index.search("telescope")[0].path == "Projects/New.md"


@pytest.mark.parametrize(
    "secret",
    [
        "sk-abcdefghijklmnop1234",
        "ghp_abcdefghijklmnop1234",
        "AIzaSyA1234567890abcdefghijklmnopqrstuv",
        "password: hunter2",
        "API key = abc123",
        "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
    ],
)
def test_credentials_are_removed(secret: str) -> None:
    cleaned = redact(f"before {secret} after")
    assert secret not in cleaned and "hunter2" not in cleaned and "abc123" not in cleaned
    assert cleaned.startswith("before") and cleaned.endswith("after")


async def test_a_turn_carries_only_notes_that_match_within_the_budget(
    root: Path, session: AsyncSession, user_id: uuid.UUID
) -> None:
    settings = Settings(llm_provider="mock", obsidian_vault=str(root))
    relevant = knowledge_service.relevant

    async def ask(question: str, **overrides: object) -> knowledge_service.Notes:
        return await relevant(session, user_id, question, settings.model_copy(update=overrides))

    import ray.services.integration_service as integrations

    original = integrations.get_settings
    integrations.get_settings = lambda: settings  # type: ignore[assignment]
    try:
        found = await ask("Ray, when does the greenhouse irrigation controller ship?")
        assert "4 March" in found.text
        assert found.sources[0] == "Projects/Greenhouse.md"
        assert await ask("Good morning") == knowledge_service.Notes()
        assert await ask("What is the capital of France?") == knowledge_service.Notes()
        question = "greenhouse irrigation deadlines"
        assert await ask(question, obsidian_context_chars=0) == knowledge_service.Notes()
        assert len((await ask(question, obsidian_context_chars=90)).text) <= 90

        provider = FakeProvider(["ok"])
        registry = ProviderRegistry(settings)
        registry.register("mock", provider)
        turn = Orchestrator(providers=registry, settings=settings).run(
            session, RayRequest(user_id=user_id, message=question), "Rayan"
        )
        events = [event async for event in turn]
    finally:
        integrations.get_settings = original
    assert "4 March" in provider.calls[-1].system
    traced = next(e for e in events if isinstance(e, TraceStreamEvent) and e.stage == "notes")
    assert traced.detail["sources"] == ["Projects/Greenhouse.md"]
    assert "March" not in str(traced.detail)


async def test_a_deliberate_search_uses_the_vault_from_the_settings(
    session: AsyncSession, user_id: uuid.UUID, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(obsidian_vault=str(root), obsidian_exclude=["Inbox"])
    monkeypatch.setattr(integration_service, "get_settings", lambda: settings)
    ctx = ToolContext(session=session, user_id=user_id)

    async def call(name: str, arguments: dict[str, object]) -> dict[str, Any]:
        return dict((await get_manager().invoke(ctx, name, arguments, allowed=(name,))).data)

    found = await call("knowledge.search", {"query": "irrigation deadline"})
    assert found["matches"][0]["path"] == "Projects/Greenhouse.md"
    note = await call("knowledge.read", {"path": "Projects/Greenhouse.md"})
    assert "4 March" in note["content"]


async def test_what_was_told_before_is_found_through_the_vaults_own_index(
    session: AsyncSession, user_id: uuid.UUID, tmp_path: Path
) -> None:
    (tmp_path / "AI Context.md").write_text(
        "| If the task needs | Read |\n| --- | --- |\n"
        "| What is active, shipped or paused | [[Now/Status]] |\n"
        "| Any ACME project or roadmap | [[Acme/Roadmap]] and [[Acme/Sources]] |\n"
        "| University context | [[Study]] |\n| Gone | [[Missing roadmap]] |\n"
    )
    for name, text in (
        ("Now/Status", "Two things are under way."),
        ("Acme/Roadmap", "Ship the menu first."),
        ("Acme/Sources", "Old papers."),
        ("Study", "Six courses."),
    ):
        path = tmp_path / f"{name}.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
    settings = Settings(llm_provider="mock", obsidian_vault=str(tmp_path))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("ray.services.integration_service.get_settings", lambda: settings)

        async def ask(question: str) -> tuple[str, ...]:
            found = await knowledge_service.recalled(session, user_id, question, settings)
            return found.sources

        assert (await ask("What do you remember about my ACME project?"))[0] == "Acme/Roadmap.md"
        assert (await ask("Where did we leave off?"))[0] == "Now/Status.md"
        assert (await ask("What are my classes this semester?"))[0] == "Study.md"
