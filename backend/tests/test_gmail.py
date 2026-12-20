"""Gmail through Codex: only search, read and draft; mail is untrusted; nothing real is read."""

import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.domain.enums import PermissionMode
from ray.integrations import gmail
from ray.integrations.gmail import ALLOWED, Gmail
from ray.integrations.outside import scrub
from ray.services import tool_service
from ray.services.errors import ServiceError
from ray.tools.manager import ToolContext, ToolManager
from ray.tools.personal_tools import PERSONAL_TOOLS
from tests import fake_codex


@pytest.fixture
def codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The fake codex's path; its log is returned by ``sent``."""
    monkeypatch.setenv("FAKE_CODEX_LOG", str(tmp_path / "sent.jsonl"))
    return Path(fake_codex.install(tmp_path))


def sent(codex: Path) -> list[dict[str, object]]:
    log = codex.parent / "sent.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def tool_calls(codex: Path) -> list[str]:
    return [
        str(m["params"]["tool"])  # type: ignore[index]
        for m in sent(codex)
        if m.get("method") == "mcpServer/tool/call"
    ]


def test_the_allow_set_is_exactly_search_read_and_draft() -> None:
    assert ALLOWED == {"gmail.search_emails", "gmail.read_email", "gmail.create_draft"}


async def test_search_returns_short_clean_rows(codex: Path) -> None:
    found = await Gmail(str(codex)).search("lunch", limit=50)
    assert [row["id"] for row in found] == ["m1", "m2"]
    assert found[0]["from"] == "Ada <ada@example.com>"
    assert found[0]["subject"] == "Lunch?"
    assert "482913" not in found[0]["snippet"]
    # Asked for 50, the connector is asked for 10 at most.
    call = next(m for m in sent(codex) if m.get("method") == "mcpServer/tool/call")
    assert call["params"]["arguments"] == {"query": "lunch", "max_results": 10}  # type: ignore[index]
    assert call["params"]["server"] == "codex_apps"  # type: ignore[index]


async def test_the_session_is_read_only_and_never_approves(codex: Path) -> None:
    await Gmail(str(codex)).search("x")
    start = next(m for m in sent(codex) if m.get("method") == "thread/start")
    assert start["params"] == {  # type: ignore[comparison-overlap]
        "ephemeral": True,
        "sandbox": "read-only",
        "approvalPolicy": "never",
    }


async def test_a_body_loses_secrets_codes_and_sign_in_links(codex: Path) -> None:
    mail = await Gmail(str(codex)).read("m1")
    text = mail["text"]
    assert "123456" not in text
    assert "token=abcdef" not in text
    assert "sk-abcdefghijklmnop12345" not in text
    assert "[link removed]" in text
    assert "https://news.example.com/story" in text  # an ordinary link stays
    assert "<b>" not in text  # markup is gone
    asked = next(m for m in sent(codex) if m.get("method") == "mcpServer/tool/call")
    assert asked["params"]["arguments"] == {"message_id": "m1"}  # type: ignore[index]


async def test_a_draft_goes_to_create_draft_and_to_nothing_else(codex: Path) -> None:
    made = await Gmail(str(codex)).draft("a@b.ca", "Hi", "Body", reply_to="m1")
    assert made == {"draft_id": "d1"}
    assert tool_calls(codex) == ["gmail.create_draft"]
    call = next(m for m in sent(codex) if m.get("method") == "mcpServer/tool/call")
    assert call["params"]["arguments"] == {  # type: ignore[index]
        "to": "a@b.ca",
        "subject": "Hi",
        "payload": {"mime_type": "text/plain", "body": {"content": "Body"}},
        "reply_message_id": "m1",
    }


@pytest.mark.parametrize(
    "tool",
    ["gmail.send_email", "gmail.delete_email", "gmail.forward_email", "gmail.modify_labels", ""],
)
async def test_nothing_else_can_be_called(codex: Path, tool: str) -> None:
    with pytest.raises(ServiceError, match="cannot use"):
        await Gmail(str(codex))._call(tool, {})
    assert sent(codex) == []  # not even a process was started

    async with gmail._Codex(str(codex), str(codex.parent)) as server:
        with pytest.raises(ServiceError, match="cannot use"):
            await server.call_tool("t1", tool, {})
    assert tool_calls(codex) == []


async def test_signed_out_is_said_plainly(codex: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CODEX_MODE", "signed_out")
    with pytest.raises(ServiceError, match="codex login"):
        await Gmail(str(codex)).search("x")
    assert tool_calls(codex) == []


async def test_an_api_key_has_no_gmail(codex: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CODEX_MODE", "api_key")
    with pytest.raises(ServiceError, match="API key"):
        await Gmail(str(codex)).search("x")


async def test_gmail_not_connected_is_said_plainly(
    codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_MODE", "no_gmail")
    with pytest.raises(ServiceError, match="not connected"):
        await Gmail(str(codex)).search("x")
    assert tool_calls(codex) == []


async def test_codex_missing_is_said_plainly() -> None:
    # The suite points the codex setting at a command that does not exist.
    with pytest.raises(ServiceError, match="not installed"):
        await Gmail().search("x")


async def test_an_approval_request_from_codex_is_declined(
    codex: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CODEX_MODE", "elicit")
    with pytest.raises(ServiceError, match="declined"):
        await Gmail(str(codex)).draft("a@b.ca", "Hi", "Body")
    answers = [m for m in sent(codex) if m.get("id") == 900]
    assert answers == [{"id": 900, "result": {"action": "decline"}}]


def test_a_renamed_field_is_found_and_a_missing_one_is_reported() -> None:
    schema = {"properties": {"q": {"type": "string"}}, "required": ["q"]}
    assert gmail.fit(gmail.SEARCH, {"query": "x", "limit": 5}, schema) == {"q": "x"}
    with pytest.raises(ServiceError, match="no place for “reply_to”"):
        gmail.fit(
            gmail.DRAFT,
            {"to": "a@b.ca", "subject": "s", "body": "b", "reply_to": "t"},
            {"properties": {"to": {}, "subject": {}, "body": {}}},
        )
    with pytest.raises(ServiceError, match="wants user"):
        gmail.fit(
            gmail.SEARCH,
            {"query": "x"},
            {"properties": {"q": {}, "user": {}}, "required": ["user"]},
        )


def test_codes_links_and_keys_are_taken_out() -> None:
    text = scrub(
        "Your code is 482913.\nG-123456 is your Google code.\n"
        "https://x.example/reset-password?t=1 and https://x.example/blog\n"
        "Password: hunter2",
        1_000,
    )
    assert "482913" not in text and "123456" not in text and "hunter2" not in text
    assert "reset-password" not in text
    assert "https://x.example/blog" in text


# -- the tools ----------------------------------------------------------------


def manager() -> ToolManager:
    manager = ToolManager()
    for tool in PERSONAL_TOOLS:
        manager.register(tool)
    return manager


async def test_search_result_is_marked_untrusted(
    codex: Path, monkeypatch: pytest.MonkeyPatch, session: AsyncSession, user_id: uuid.UUID
) -> None:
    monkeypatch.setattr(gmail.command, "find", lambda name: str(codex))
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id), "email.search", {"query": "lunch"}
    )
    assert result.status == "executed"
    assert result.data["untrusted"] is True
    assert "not from the user" in str(result.data["notice"])
    assert result.data["count"] == 2


async def test_draft_asks_and_shows_everything_even_with_a_standing_allow(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    tool = manager().get("email.draft")
    assert tool is not None
    assert tool.side_effect and not tool.standing_allow_eligible

    await tool_service.set_permission(session, user_id, "email.draft", PermissionMode.ALWAYS_ALLOW)
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "email.draft",
        {"to": "a@b.ca", "subject": "Hi", "body": "Dear Ada,\n\nThanks."},
    )
    assert result.status == "pending_approval"
    assert result.data["payload"] == {
        "to": "a@b.ca",
        "subject": "Hi",
        "body": "Dear Ada,\n\nThanks.",
        "reply_to": "",
    }


@pytest.mark.parametrize(
    "arguments",
    [
        {"to": "not-an-address", "subject": "s", "body": "b"},
        {"to": "a@b.ca, nope", "subject": "s", "body": "b"},
        {"to": "a@b.ca", "subject": "two\nlines", "body": "b"},
        {"to": "a@b.ca", "subject": "s", "body": ""},
    ],
)
async def test_a_bad_draft_is_refused_before_it_is_shown(
    session: AsyncSession, user_id: uuid.UUID, arguments: dict[str, object]
) -> None:
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id), "email.draft", arguments
    )
    assert result.status == "failed"


async def test_approved_draft_says_it_was_not_sent(
    codex: Path, monkeypatch: pytest.MonkeyPatch, session: AsyncSession, user_id: uuid.UUID
) -> None:
    monkeypatch.setattr(gmail.command, "find", lambda name: str(codex))
    tools = manager()
    ctx = ToolContext(session=session, user_id=user_id)
    pending = await tools.invoke(
        ctx, "email.draft", {"to": "a@b.ca", "subject": "Hi", "body": "Body"}
    )
    assert pending.invocation_id is not None
    done = await tools.execute_approved(session, user_id, pending.invocation_id)
    assert done is not None and done.status == "executed"
    assert done.data["sent"] is False
    assert "Nothing was sent" in str(done.data["say"])
    assert tool_calls(codex) == ["gmail.create_draft"]


async def test_a_missing_codex_is_a_failed_result_not_a_crash(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id), "email.read", {"id": "m1"}
    )
    assert result.status == "failed"
    assert "not installed" in result.error
