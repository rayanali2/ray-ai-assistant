"""Ray's own browser: only public pages, before and after redirects, nothing real opened."""

import ipaddress
import json
import uuid
from collections.abc import Callable

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.domain.enums import PermissionMode
from ray.integrations import browser as browser_module
from ray.integrations import command
from ray.integrations.browser import Browser, check_url
from ray.services import tool_service
from ray.services.errors import ServiceError
from ray.tools.manager import ToolContext, ToolManager
from ray.tools.personal_tools import PERSONAL_TOOLS

HOSTS = {
    "example.com": ["93.184.216.34"],
    "www.example.org": ["2606:2800:21f:cb07:6820:80da:af6b:8b2c"],
    "intranet.example.com": ["10.0.0.5"],
    "rebind.example.com": ["93.184.216.34", "127.0.0.1"],
}
SNAPSHOT = 'uid=3_1 textbox "Name"\nuid=3_2 button "Send"\nuid=3_3 textbox "Password"\n'


@pytest.fixture(autouse=True)
def _dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def addresses(host: str, port: int) -> list[str]:
        try:
            ipaddress.ip_address(host)
            return [host]
        except ValueError:
            pass
        if host in HOSTS:
            return HOSTS[host]
        raise OSError("not found")

    monkeypatch.setattr(browser_module, "_addresses", addresses)


class Axi:
    """Stands in for ``command.run`` for chrome-devtools-axi."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []
        self.page = {"url": "https://example.com/", "title": "Example", "text": "Hello world"}
        self.fail: str | None = None

    async def __call__(
        self, argv: list[str], *, env: dict[str, str] | None = None, **_: object
    ) -> command.Output:
        self.calls.append(argv[1:])
        self.envs.append(env or {})
        verb = argv[1]
        if self.fail == verb:
            return command.Output(1, "", "browser did not start")
        if verb == "eval":
            return command.Output(0, "```json\n" + json.dumps(json.dumps(self.page)) + "\n```", "")
        if verb == "snapshot":
            return command.Output(0, SNAPSHOT, "")
        return command.Output(0, "ok", "")

    def verbs(self) -> list[str]:
        return [call[0] for call in self.calls]


@pytest.fixture
def axi(monkeypatch: pytest.MonkeyPatch) -> Axi:
    fake = Axi()
    monkeypatch.setattr(command, "run", fake)
    monkeypatch.setattr(command, "find", lambda name: "chrome-devtools-axi")
    return fake


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[str, str]], None]:
    """Call it with a table of redirects. Every GET answers from it, or with a plain 200."""
    real = httpx.AsyncClient

    def install(table: dict[str, str]) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            place = table.get(str(request.url))
            return (
                httpx.Response(302, headers={"location": place}) if place else httpx.Response(200)
            )

        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
        )

    install({})
    return install


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://LOCALHOST:8000/x",
        "http://foo.localhost/",
        "http://127.0.0.1:8000/",
        "http://127.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://169.254.169.254/latest/meta-data",
        "http://192.168.1.1/",
        "http://10.0.0.1/",
        "http://172.16.0.9/",
        "http://100.64.0.1/",
        "http://0.0.0.0/",
        "http://2130706433/",
        "http://0x7f.0.0.1/",
        "http://intranet/",
        "http://printer.local/",
        "http://intranet.example.com/",
        "http://rebind.example.com/",
        "ftp://example.com/",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "http://user:secret@example.com/",
        "https:///nohost",
        "",
    ],
)
async def test_private_and_odd_addresses_are_refused(url: str) -> None:
    with pytest.raises(ServiceError):
        await check_url(url)


async def test_a_public_address_passes() -> None:
    assert await check_url(" https://example.com/a?b=1 ") == "https://example.com/a?b=1"
    assert await check_url("https://www.example.org/") == "https://www.example.org/"


async def test_a_page_is_read_in_an_isolated_session_and_stopped(
    axi: Axi, web: Callable[[dict[str, str]], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHROME_DEVTOOLS_AXI_AUTO_CONNECT", "1")
    monkeypatch.setenv("CHROME_DEVTOOLS_AXI_USER_DATA_DIR", "/Users/someone/profile")
    monkeypatch.setenv("CHROME_DEVTOOLS_AXI_BROWSER_URL", "http://127.0.0.1:9222")
    monkeypatch.setenv("RAY_API_TOKEN", "secret")
    axi.page["text"] = "Hello world. Your code is 482913. Sign in: https://x.example.com/login?t=1"
    page = await Browser().read("https://example.com/")
    assert page["untrusted"] is True
    assert page["url"] == "https://example.com/" and page["title"] == "Example"
    assert "482913" not in str(page["text"]) and "login?t=1" not in str(page["text"])
    assert "Hello world" in str(page["text"])
    assert axi.verbs() == ["open", "eval", "stop"]
    for env in axi.envs:
        assert env["CHROME_DEVTOOLS_AXI_SESSION"] == "ray"
        assert not any(
            key in env
            for key in (
                "CHROME_DEVTOOLS_AXI_AUTO_CONNECT",
                "CHROME_DEVTOOLS_AXI_USER_DATA_DIR",
                "CHROME_DEVTOOLS_AXI_BROWSER_URL",
                "RAY_API_TOKEN",
            )
        )


async def test_a_redirect_to_a_private_address_is_refused_before_the_browser(
    axi: Axi, web: Callable[[dict[str, str]], None]
) -> None:
    web({"https://example.com/go": "http://intranet.example.com/admin"})
    with pytest.raises(ServiceError, match="private"):
        await Browser().read("https://example.com/go")
    assert axi.calls == []

    web({"https://example.com/go": "/next", "https://example.com/next": "http://127.0.0.1:9/x"})
    with pytest.raises(ServiceError):
        await Browser().read("https://example.com/go")
    assert axi.calls == []


async def test_a_redirect_to_a_public_address_opens_where_it_ends(
    axi: Axi, web: Callable[[dict[str, str]], None]
) -> None:
    web({"https://example.com/go": "https://www.example.org/b"})
    await Browser().read("https://example.com/go")
    assert axi.calls[0] == ["open", "https://www.example.org/b"]


async def test_endless_redirects_stop(web: Callable[[dict[str, str]], None]) -> None:
    web({f"https://example.com/{n}": f"https://example.com/{n + 1}" for n in range(20)})
    with pytest.raises(ServiceError, match="too many"):
        await browser_module.follow("https://example.com/0")


async def test_a_page_that_ends_somewhere_private_is_not_returned(
    axi: Axi, web: Callable[[dict[str, str]], None]
) -> None:
    axi.page = {"url": "http://127.0.0.1:8000/secret", "title": "Admin", "text": "keys"}
    with pytest.raises(ServiceError, match="private"):
        await Browser().read("https://example.com/")
    assert axi.verbs()[-1] == "stop"


async def test_a_failure_still_stops_the_session(
    axi: Axi, web: Callable[[dict[str, str]], None]
) -> None:
    axi.fail = "open"
    with pytest.raises(ServiceError, match="did not start"):
        await Browser().read("https://example.com/")
    assert axi.verbs() == ["open", "stop"]


async def test_the_browser_tool_missing_is_said_plainly(
    monkeypatch: pytest.MonkeyPatch, web: Callable[[dict[str, str]], None]
) -> None:
    monkeypatch.setattr(command, "find", lambda name: None)
    with pytest.raises(ServiceError, match="not installed"):
        await Browser().read("https://example.com/")


async def test_keeping_a_page_open_shows_its_elements(
    axi: Axi, web: Callable[[dict[str, str]], None]
) -> None:
    page = await Browser().read("https://example.com/", keep_open=True)
    assert page["still_open"] is True and "uid=3_2" in str(page["elements"])
    assert "stop" not in axi.verbs()


async def test_acting_clicks_or_fills_then_can_close(axi: Axi) -> None:
    done = await Browser().act("fill", "@3_1", "Sam", close=True)
    assert axi.calls[0] == ["fill", "@3_1", "Sam"]
    assert done["untrusted"] is True and done["still_open"] is False
    assert axi.verbs()[-1] == "stop"
    await Browser().act("click", "3_2", "")
    assert axi.calls[-3] == ["click", "@3_2"]


@pytest.mark.parametrize("target", ["", "3_1; rm -rf /", "--help", "a b", "@@1"])
async def test_a_target_must_be_an_element_id(axi: Axi, target: str) -> None:
    with pytest.raises(ServiceError, match="element id"):
        await Browser().act("click", target, "")
    assert axi.calls == []


async def test_an_action_that_lands_on_a_private_page_closes_it(axi: Axi) -> None:
    axi.page = {"url": "http://192.168.0.1/", "title": "Router", "text": ""}
    with pytest.raises(ServiceError, match="private"):
        await Browser().act("click", "3_2", "")
    assert axi.verbs()[-1] == "stop"


# -- the tools ----------------------------------------------------------------


def manager() -> ToolManager:
    manager = ToolManager()
    for tool in PERSONAL_TOOLS:
        manager.register(tool)
    return manager


async def test_reading_a_page_does_not_ask(
    axi: Axi, web: Callable[[dict[str, str]], None], session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "browser.read",
        {"url": "https://example.com/"},
    )
    assert result.status == "executed" and result.data["untrusted"] is True


async def test_reading_a_private_page_fails_cleanly(
    axi: Axi, session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "browser.read",
        {"url": "http://localhost:8000"},
    )
    assert result.status == "failed" and "will not open" in result.error
    assert axi.calls == []


async def test_acting_on_a_page_always_asks_and_shows_the_element(
    axi: Axi, session: AsyncSession, user_id: uuid.UUID
) -> None:
    await tool_service.set_permission(session, user_id, "browser.act", PermissionMode.ALWAYS_ALLOW)
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "browser.act",
        {"action": "fill", "target": "3_1", "text": "Sam"},
    )
    assert result.status == "pending_approval"
    assert result.data["payload"] == {
        "action": "fill",
        "target": "3_1",
        "label": 'uid=3_1 textbox "Name"',
        "text": "Sam",
    }
    assert [v for v in axi.verbs() if v != "snapshot"] == []  # nothing was done yet


async def test_filling_a_password_box_is_refused_before_it_is_shown(
    axi: Axi, session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "browser.act",
        {"action": "fill", "target": "3_3", "text": "hunter2"},
    )
    assert result.status == "failed" and "password" in result.error


async def test_an_element_that_is_not_on_the_page_is_refused(
    axi: Axi, session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "browser.act",
        {"action": "click", "target": "9_9"},
    )
    assert result.status == "failed" and "not on the page" in result.error
