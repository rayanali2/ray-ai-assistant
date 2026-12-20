"""Other Mac apps through peekaboo: what is refused, what asks, and no real command run."""

import json
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.domain.enums import PermissionMode
from ray.integrations import command, mac
from ray.integrations.mac import Mac, refuse
from ray.services import tool_service
from ray.services.errors import ServiceError
from ray.tools.manager import ToolContext, ToolManager
from ray.tools.personal_tools import PERSONAL_TOOLS

APPS = {
    "success": True,
    "data": {
        "count": 4,
        "apps": [
            {"name": "Notes", "bundle_id": "com.apple.Notes"},
            {"name": "1Password", "bundle_id": "com.1password.1password"},
            {"name": "Terminal", "bundle_id": "com.apple.Terminal"},
            {"name": "Mail", "bundle_id": "com.apple.mail"},
        ],
    },
}
WINDOW = {
    "success": True,
    "data": {
        "snapshot_id": "S1",
        "application_name": "Notes",
        "ui_elements": [
            {"id": "T1", "role": "AXTextField", "label": "Title"},
            {"id": "P1", "role": "AXTextField", "subrole": "AXSecureTextField", "label": "Pass"},
            {"id": "B1", "role": "AXButton", "title": "Save"},
            {
                "id": "S2",
                "role": "AXStaticText",
                "value": "Your code is 482913. api_key: abcdef123456",
            },
        ],
    },
}


class Peekaboo:
    """Stands in for ``command.run``, and remembers what it was asked."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.window: dict[str, object] = WINDOW
        self.failure: command.Output | None = None

    async def __call__(self, argv: list[str], **_: object) -> command.Output:
        self.calls.append(argv)
        if self.failure is not None:
            return self.failure
        words = argv[1:]
        if words[:2] == ["app", "list"]:
            return command.Output(0, json.dumps(APPS), "")
        if words[0] == "see":
            return command.Output(0, json.dumps(self.window), "")
        return command.Output(0, json.dumps({"success": True, "data": {}}), "")

    def ran(self, name: str) -> list[list[str]]:
        return [c for c in self.calls if c[1] == name]


@pytest.fixture
def peekaboo(monkeypatch: pytest.MonkeyPatch) -> Peekaboo:
    fake = Peekaboo()
    monkeypatch.setattr(command, "run", fake)
    return fake


@pytest.mark.parametrize(
    "app",
    [
        "1Password",
        "1Password 7",
        "Bitwarden",
        "Keychain Access",
        "Passwords",
        "System Settings",
        "System Preferences",
        "Terminal",
        "iTerm2",
        "Ghostty",
        "Warp",
        "SecurityAgent",
        "com.apple.keychainaccess",
        "com.apple.Terminal",
        "com.1password.1password",
        "frontmost",
        "menubar",
        "--help",
        "",
        "/Applications/Notes.app",
    ],
)
async def test_these_apps_are_refused_before_anything_runs(peekaboo: Peekaboo, app: str) -> None:
    mac = Mac("peekaboo")
    with pytest.raises(ServiceError):
        refuse(app)
    with pytest.raises(ServiceError):
        await mac.look(app)
    with pytest.raises(ServiceError):
        await mac.act(app, "click", "B1", "")
    assert peekaboo.calls == []


async def test_a_look_that_turns_out_to_be_a_refused_app_is_dropped(peekaboo: Peekaboo) -> None:
    peekaboo.window = {"success": True, "data": {"application_name": "Terminal", "ui_elements": []}}
    with pytest.raises(ServiceError, match="will not"):
        await Mac("peekaboo").look("Notes")


async def test_apps_leaves_out_the_refused_ones(peekaboo: Peekaboo) -> None:
    apps = await Mac("peekaboo").apps()
    assert [a["name"] for a in apps] == ["Notes", "Mail"]


async def test_look_is_one_window_with_secrets_removed_and_marked_untrusted(
    peekaboo: Peekaboo,
) -> None:
    seen = await Mac("peekaboo").look("Notes")
    assert seen["untrusted"] is True
    text = str(seen["text"])
    assert "482913" not in text and "abcdef123456" not in text
    assert "Pass" not in text and "(secure field)" in text
    assert {"id": "B1", "role": "AXButton", "text": "Save"} in seen["elements"]  # type: ignore[operator]
    (call,) = peekaboo.calls
    assert call[1:6] == ["see", "--app", "Notes", "--mode", "window"]
    assert "screen" not in call and "--region" not in call and "--at" not in call
    assert call[-1] == "--json"


@pytest.mark.parametrize("target", ["100,200", "(10, 20)", "12 34", "-1,5", "--at"])
async def test_nothing_is_clicked_by_position(peekaboo: Peekaboo, target: str) -> None:
    with pytest.raises(ServiceError, match="screen positions"):
        await Mac("peekaboo").act("Notes", "click", target, "")
    assert peekaboo.calls == []


async def test_click_uses_an_element_id_from_a_fresh_look(peekaboo: Peekaboo) -> None:
    await Mac("peekaboo").act("Notes", "click", "B1", "")
    (click,) = peekaboo.ran("click")
    assert click[1:] == ["click", "--on", "B1", "--snapshot", "S1", "--app", "Notes", "--json"]
    with pytest.raises(ServiceError, match="Look again"):
        await Mac("peekaboo").act("Notes", "click", "B9", "")


async def test_typing_goes_into_a_plain_field_only(peekaboo: Peekaboo) -> None:
    await Mac("peekaboo").act("Notes", "type", "T1", "hello -x")
    (typed,) = peekaboo.ran("type")
    assert "--text=hello -x" in typed
    assert peekaboo.ran("click")[0][3] == "T1"  # the field is focused first


async def test_a_password_field_is_never_typed_into(peekaboo: Peekaboo) -> None:
    with pytest.raises(ServiceError, match="password field"):
        await Mac("peekaboo").act("Notes", "type", "P1", "hunter2")
    assert peekaboo.ran("type") == [] and peekaboo.ran("click") == []


async def test_type_needs_a_field_id_not_a_guess(peekaboo: Peekaboo) -> None:
    with pytest.raises(ServiceError, match="id of the field"):
        await Mac("peekaboo").act("Notes", "type", "", "hello")
    with pytest.raises(ServiceError, match="id of the field"):
        await Mac("peekaboo").act("Notes", "type", "Title", "hello")


@pytest.mark.parametrize("keys", ["a", "7", "x y", "foo+a", "-a", "cmd+;", ""])
async def test_press_is_for_shortcuts_not_for_typing(peekaboo: Peekaboo, keys: str) -> None:
    with pytest.raises(ServiceError):
        await Mac("peekaboo").act("Notes", "press", "", keys)
    assert peekaboo.ran("press") == []


async def test_press_a_shortcut_and_choose_a_menu_item(peekaboo: Peekaboo) -> None:
    await Mac("peekaboo").act("Notes", "press", "", "cmd+s")
    assert peekaboo.ran("press")[0][1:3] == ["press", "cmd+s"]
    await Mac("peekaboo").act("Notes", "menu", "File > New Note", "")
    assert peekaboo.ran("menu")[0][1:] == [
        "menu", "click", "--app", "Notes", "--path=File > New Note", "--json",
    ]  # fmt: skip


async def test_open_only_opens(peekaboo: Peekaboo) -> None:
    await Mac("peekaboo").act("Notes", "open", "", "")
    assert peekaboo.ran("app")[0][1:4] == ["app", "launch", "Notes"]
    with pytest.raises(ServiceError, match="only starts"):
        await Mac("peekaboo").act("Notes", "open", "", "type this")


async def test_an_unknown_action_is_refused(peekaboo: Peekaboo) -> None:
    with pytest.raises(ServiceError, match="action must be"):
        await Mac("peekaboo").act("Notes", "quit", "", "")


@pytest.mark.parametrize(
    ("said", "needle"),
    [
        ("Screen Recording permission is required", "Screen Recording"),
        ("Accessibility access denied", "Accessibility"),
        ("not authorized", "Accessibility and Screen Recording"),
    ],
)
async def test_a_missing_macos_permission_is_named(
    peekaboo: Peekaboo, said: str, needle: str
) -> None:
    peekaboo.failure = command.Output(
        1, json.dumps({"success": False, "error": {"message": said}}), ""
    )
    with pytest.raises(ServiceError, match=needle) as caught:
        await Mac("peekaboo").look("Notes")
    assert "Privacy & Security" in str(caught.value)


async def test_other_failures_are_reported_as_they_are(peekaboo: Peekaboo) -> None:
    peekaboo.failure = command.Output(2, "", "no window found for Notes")
    with pytest.raises(ServiceError, match="no window found"):
        await Mac("peekaboo").look("Notes")


async def test_peekaboo_missing_is_said_plainly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command, "find", lambda name: None)
    with pytest.raises(ServiceError, match="not installed"):
        await Mac().apps()


# -- the tools ----------------------------------------------------------------


def manager() -> ToolManager:
    manager = ToolManager()
    for tool in PERSONAL_TOOLS:
        manager.register(tool)
    return manager


async def test_mac_apps_lists_without_asking(
    peekaboo: Peekaboo, monkeypatch: pytest.MonkeyPatch, session: AsyncSession, user_id: uuid.UUID
) -> None:
    monkeypatch.setattr(command, "find", lambda name: "peekaboo")
    result = await manager().invoke(ToolContext(session=session, user_id=user_id), "mac.apps", {})
    assert result.status == "executed"
    assert result.data["count"] == 2


async def test_looking_asks_first(session: AsyncSession, user_id: uuid.UUID) -> None:
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id), "mac.look", {"app": "Notes"}
    )
    assert result.status == "pending_approval"
    assert result.data["summary"] == "Read the window of Notes"


async def test_acting_always_asks_and_names_app_action_and_text(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    await tool_service.set_permission(session, user_id, "mac.act", PermissionMode.ALWAYS_ALLOW)
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "mac.act",
        {"app": "Notes", "action": "type", "target": "T1", "text": "Buy milk"},
    )
    assert result.status == "pending_approval"
    assert result.data["payload"] == {
        "app": "Notes",
        "action": "type",
        "target": "T1",
        "text": "Buy milk",
    }
    assert "Notes" in str(result.data["summary"]) and "Buy milk" in str(result.data["summary"])
    tool = manager().get("mac.act")
    assert tool is not None and not tool.standing_allow_eligible


@pytest.mark.parametrize("name", ["mac.look", "mac.act"])
async def test_a_refused_app_never_reaches_an_approval_card(
    session: AsyncSession, user_id: uuid.UUID, name: str
) -> None:
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id),
        name,
        {"app": "1Password", "action": "click", "target": "B1"},
    )
    assert result.status == "failed"
    assert "off limits" in result.error


def test_a_locked_mac_is_not_called_a_missing_permission() -> None:
    said = "Capture failed: Screen capture is unavailable while the macOS GUI session is locked."
    why = mac._why(command.Output(1, "", ""), {"error": {"message": said}})
    assert "locked" in why and "permission" not in why
