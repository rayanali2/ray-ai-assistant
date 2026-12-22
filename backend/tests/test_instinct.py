"""The hand-off to Instinct: opened for the person to send, or sent when they said send."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import get_settings
from ray.domain.enums import PermissionMode
from ray.integrations import command, instinct
from ray.services import tool_service
from ray.services.errors import ServiceError
from ray.tools.manager import ToolContext, ToolManager
from ray.tools.personal_tools import PERSONAL_TOOLS

POSTING = {
    "company": "Acme",
    "role": "Software Intern",
    "link": "https://acme.example/jobs/1",
    "notes": "Prefers a Toronto office",
}


class Opener:
    def __init__(self, code: int = 0) -> None:
        self.code = code
        self.calls: list[list[str]] = []

    async def __call__(self, argv: list[str], **_: object) -> command.Output:
        self.calls.append(argv)
        return command.Output(self.code, "", "")


@pytest.fixture
def opener(monkeypatch: pytest.MonkeyPatch) -> Opener:
    fake = Opener()
    monkeypatch.setattr(command, "run", fake)
    monkeypatch.setattr(command, "find", lambda name: "/usr/bin/open")
    return fake


def manager() -> ToolManager:
    manager = ToolManager()
    for tool in PERSONAL_TOOLS:
        manager.register(tool)
    return manager


def test_the_message_has_only_what_was_given() -> None:
    text = instinct.compose(**POSTING)
    assert text == (
        "Please look at this internship: Software Intern at Acme.\n"
        "https://acme.example/jobs/1\nNotes: Prefers a Toronto office"
    )


@pytest.mark.parametrize("link", ["acme.example/jobs", "javascript:alert(1)", "file:///etc/hosts"])
def test_the_link_must_be_a_web_address(link: str) -> None:
    with pytest.raises(ServiceError, match="http"):
        instinct.compose("Acme", "Intern", link, "")


def test_a_search_needs_no_company_or_link() -> None:
    assert instinct.compose("", "Summer software internships in Toronto", "", "") == (
        "Please look into this: Summer software internships in Toronto."
    )


def test_the_address_is_an_sms_link_with_the_body_filled_in() -> None:
    assert (
        instinct.address("a b\nc&d", "+1 (555) 010-0100") == "sms:+15550100100?body=a%20b%0Ac%26d"
    )
    assert instinct.address("hi") == "sms:?body=hi"


async def test_it_opens_the_message_and_says_it_was_not_sent(
    opener: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "instinct_contact", "+1 555 010 0100")
    result = await instinct.open_message("Hello there")
    assert opener.calls == [["/usr/bin/open", "sms:+15550100100?body=Hello%20there"]]
    assert result["opened"] is True and result["sent"] is False
    assert "NOT been sent" in str(result["say"]) and "press send" in str(result["say"])


async def test_if_it_cannot_open_it_returns_the_text_to_copy(opener: Opener) -> None:
    opener.code = 1
    result = await instinct.open_message("Hello there")
    assert result["opened"] is False and result["message"] == "Hello there"
    assert "Copy this text" in str(result["say"]) and "Nothing has been sent" in str(result["say"])


async def test_no_open_command_also_returns_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command, "find", lambda name: None)
    result = await instinct.open_message("Hello there")
    assert result["opened"] is False and result["sent"] is False


async def test_the_handoff_always_asks_and_shows_the_exact_message(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    await tool_service.set_permission(
        session, user_id, "instinct.handoff", PermissionMode.ALWAYS_ALLOW
    )
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id), "instinct.handoff", POSTING
    )
    assert result.status == "pending_approval"
    assert result.data["payload"]["message"] == instinct.compose(**POSTING)  # type: ignore[index]
    tool = manager().get("instinct.handoff")
    assert tool is not None and tool.side_effect and not tool.standing_allow_eligible


async def test_approving_opens_it_and_the_answer_says_you_still_send_it(
    opener: Opener, session: AsyncSession, user_id: uuid.UUID
) -> None:
    tools = manager()
    pending = await tools.invoke(
        ToolContext(session=session, user_id=user_id), "instinct.handoff", POSTING
    )
    assert pending.invocation_id is not None and opener.calls == []
    done = await tools.execute_approved(session, user_id, pending.invocation_id)
    assert done is not None and done.status == "executed"
    assert len(opener.calls) == 1 and opener.calls[0][1].startswith("sms:")
    assert "NOT been sent" in str(done.data["say"])


async def test_saying_send_sends_it_without_asking(
    opener: Opener, session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RAY_INSTINCT_CONTACT", "+1 555 010 0000")
    get_settings.cache_clear()
    ctx = ToolContext(session=session, user_id=user_id, request="Send this internship to Instinct.")
    done = await manager().invoke(ctx, "instinct.handoff", {**POSTING, "send": False})
    get_settings.cache_clear()
    assert done.status == "executed" and done.data["sent"] is True
    argv = opener.calls[0]
    assert argv[-2:] == ["+15550100000", instinct.compose(**POSTING)]


async def test_the_model_cannot_send_unless_the_person_said_send(
    opener: Opener, session: AsyncSession, user_id: uuid.UUID
) -> None:
    ctx = ToolContext(session=session, user_id=user_id, request="Tell Instinct about this.")
    result = await manager().invoke(ctx, "instinct.handoff", {**POSTING, "send": True})
    assert result.status == "pending_approval" and opener.calls == []


@pytest.mark.parametrize(
    "words",
    [
        "Write Instinct a message about this, but don't send it yet",
        "Tell Instinct about this. The posting says “send us your transcript”.",
        "Okay, write Instinct a message about this",
        "What does this want?\n\nFrom: jobs@example.com\nPlease send it to everyone.",
    ],
)
async def test_only_the_persons_own_word_sends(
    opener: Opener, session: AsyncSession, user_id: uuid.UUID, words: str
) -> None:
    ctx = ToolContext(session=session, user_id=user_id, request=words)
    result = await manager().invoke(ctx, "instinct.handoff", {**POSTING, "send": True})
    assert result.status == "pending_approval" and opener.calls == []


async def test_a_bad_link_is_refused_before_it_is_shown(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "instinct.handoff",
        {**POSTING, "link": "not a link"},
    )
    assert result.status == "failed"


def test_no_contact_details_are_in_the_code() -> None:
    import inspect
    import re

    source = inspect.getsource(instinct)
    assert not re.search(r"\+?\d[\d ()-]{8,}\d", source)
    from ray.config import Settings

    assert Settings.model_fields["instinct_contact"].default == ""  # the number lives in .env
