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


async def test_installed_finds_an_app_that_is_not_running(
    peekaboo: Peekaboo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        mac, "_app_files", lambda: [("Calculator", "/System/Applications/Calculator.app"),
                                    ("1Password 7", "/Applications/1Password 7.app")]
    )  # fmt: skip
    found = await Mac("peekaboo").installed("calc")
    assert found == [{"name": "Calculator", "path": "/System/Applications/Calculator.app"}]
    assert [a["name"] for a in await Mac("peekaboo").installed("")] == ["Calculator"]
    assert await Mac("peekaboo").installed("1password") == []  # refused apps are not mentioned


async def test_opening_an_app_that_is_not_installed_says_so(
    peekaboo: Peekaboo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mac, "_app_files", lambda: [])
    peekaboo.failure = command.Output(1, "", "Application not found: Nope")
    with pytest.raises(ServiceError, match="not installed"):
        await Mac("peekaboo").act("Nope", "open", "", "")


async def test_open_launches_an_installed_app_that_is_not_running(peekaboo: Peekaboo) -> None:
    done = await Mac("peekaboo").act("Calculator", "open", "", "")
    assert done["done"] == "Calculator is open."
    assert peekaboo.ran("app")[0][1:4] == ["app", "launch", "Calculator"]


@pytest.mark.parametrize(
    ("text", "plain", "answer"),
    [
        ("25 \u00d7 17", "25*17", 425),
        ("(100 \u2212 4) \u00f7 8", "(100-4)/8", 12),
        ("1,000+2.5", "1000+2.5", 1002.5),
    ],
)
def test_a_sum_is_read_plainly(text: str, plain: str, answer: float) -> None:
    assert mac.arithmetic(text) == (plain, answer)


@pytest.mark.parametrize("text", ["", "__import__('os')", "2**9", "1/0", "abc", "1+"])
def test_only_plain_sums_are_accepted(text: str) -> None:
    with pytest.raises(ServiceError):
        mac.arithmetic(text)


class CalculatorPeekaboo(Peekaboo):
    """A Calculator whose window answers like the real one, and whose snapshots go stale."""

    def __init__(self, *, shows: str) -> None:
        super().__init__()
        self.shows, self.keys, self.fresh = shows, [], True

    async def __call__(self, argv: list[str], **_: object) -> command.Output:
        words = argv[1:]
        if words[0] == "see":
            self.fresh = True
            buttons = [
                {"id": f"elem_{i}", "role": "button", "label": label}
                for i, label in enumerate(
                    ["All Clear", "Equals", "Multiply", *"0123456789"], start=10
                )
            ]
            texts = [
                {"id": "elem_1", "ax_role": "AXStaticText", "value": "\u200e25\u200e\u00d7\u200e17",
                 "bounds": {"y": 92}},
                {"id": "elem_2", "ax_role": "AXStaticText", "value": f"\u200e{self.shows}",
                 "bounds": {"y": 122}},
            ]  # fmt: skip
            window = {"success": True, "data": {"snapshot_id": "S", "application_name":
                      "Calculator", "ui_elements": [*buttons, *texts]}}  # fmt: skip
            return command.Output(0, json.dumps(window), "")
        if words[0] == "click":
            assert self.fresh, "Peekaboo refuses a click on a snapshot that already drove one"
            self.fresh = False
            self.keys.append(words[2])
        self.calls.append(argv)
        return command.Output(0, json.dumps({"success": True, "data": {}}), "")


async def test_calculate_presses_the_keys_and_checks_the_display(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = CalculatorPeekaboo(shows="425")
    monkeypatch.setattr(command, "run", fake)
    done = await Mac("peekaboo").calculate("25 \u00d7 17")
    assert done["verified"] is True and done["shown"] == "425"
    labels = {
        "elem_10": "C",
        "elem_11": "=",
        "elem_12": "*",
        **{f"elem_{13 + d}": str(d) for d in range(10)},
    }
    assert "".join(labels[k] for k in fake.keys) == "C25*17="


async def test_calculate_does_not_claim_a_wrong_display_is_right(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(command, "run", CalculatorPeekaboo(shows="426"))
    done = await Mac("peekaboo").calculate("25 \u00d7 17")
    assert done["verified"] is False and done["shown"] == "426" and done["expected"] == "425"


async def test_a_mac_without_the_permission_is_told_which_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Peekaboo()
    fake.failure = command.Output(1, "", "Accessibility permission is required")
    monkeypatch.setattr(command, "run", fake)

    async def found(_: Mac, name: str = "") -> list[dict[str, str]]:
        return [{"name": "Calculator", "path": "/System/Applications/Calculator.app"}]

    monkeypatch.setattr(Mac, "installed", found)  # CI machines have no Calculator
    with pytest.raises(ServiceError, match="Accessibility permission"):
        await Mac("peekaboo").calculate("1+1")


async def test_installed_and_calculate_are_tools_and_the_running_list_says_what_it_is() -> None:
    names = {t.name: t for t in PERSONAL_TOOLS}
    assert "mac.installed" in names and "mac.calculate" in names
    assert "RUNNING" in names["mac.apps"].description
    assert "never say an app is not installed" in names["mac.apps"].description


@pytest.mark.parametrize(
    ("words", "tool", "call", "asks"),
    [
        ("Open Calculator and do 6 times 7", "mac.calculate", {"sum": "6*7"}, False),
        ("What is 6 times 7?", "mac.calculate", {"sum": "6*7"}, True),
        ("Open Notes please", "mac.act", {"app": "Notes", "action": "open"}, False),
        ("Don't open Notes", "mac.act", {"app": "Notes", "action": "open"}, True),
        # A page or an email that names an app is not the person asking.
        ("Read that page", "mac.act", {"app": "Notes", "action": "open", "told": True}, True),
        ("Open Notes", "mac.act", {"app": "Notes", "action": "press", "text": "cmd+n"}, True),
    ],
)
async def test_an_app_the_person_named_is_opened_without_a_second_question(
    session: AsyncSession,
    user_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    words: str,
    tool: str,
    call: dict[str, object],
    asks: bool,
) -> None:
    async def calculate(_: Mac, asked: str) -> dict[str, object]:
        return {"shown": "42", "expected": "42", "verified": True}

    async def act(*_: object) -> dict[str, object]:
        return {}

    monkeypatch.setattr(Mac, "calculate", calculate)
    monkeypatch.setattr(Mac, "act", act)
    ctx = ToolContext(session=session, user_id=user_id, request=words)
    result = await manager().invoke(ctx, tool, call)
    assert (result.status == "pending_approval") is asks, result.error
