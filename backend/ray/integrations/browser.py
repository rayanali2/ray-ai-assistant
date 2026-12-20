"""A browser of Ray's own, through ``chrome-devtools-axi``.

It runs under its own session name, in a fresh profile, and never attaches to the browser
the person uses: it has none of their sign-ins or cookies. A page is only opened if its
address is public, before and after any redirect, and the session is stopped afterwards.
"""

import asyncio
import ipaddress
import json
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from ray.integrations import command
from ray.integrations.outside import scrub, untrusted
from ray.services.errors import ServiceError

SESSION = "ray"
MAX_PAGE_CHARS = 8_000
_REDIRECTS = 6
# Without these it would attach to the person's own Chrome or reuse their profile.
_THEIRS = (
    "AUTO_CONNECT",
    "BROWSER_URL",
    "WS_HEADERS",
    "USER_DATA_DIR",
    "MCP_SERVER_URL",
    "CHROME_ARGS",
    "HEADED",
    "PORT",
)
_READ = (
    "JSON.stringify({url: location.href, title: document.title, "
    "text: document.body ? document.body.innerText : ''})"
)
_FENCE = re.compile(r"```[a-z]*\s*\n(.*?)\n\s*```", re.DOTALL)
_UID = re.compile(r"^@?(\w[\w.:-]{0,39})$")
_INTERNAL_NAMES = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".home.arpa")


async def _addresses(host: str, port: int) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=1)
    return [str(item[4][0]) for item in found]


async def check_url(url: str) -> str:
    """The address, if it is a public web page. Anything on this machine or network is not."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ServiceError("Only http:// and https:// addresses can be opened.")
    if parts.username or parts.password:
        raise ServiceError("Addresses with a name or password in them are not opened.")
    host = parts.hostname.lower().rstrip(".")
    if (
        host == "localhost"
        or host.endswith(_INTERNAL_NAMES)
        or ("." not in host and ":" not in host)
    ):
        raise ServiceError(f"{host} is on this machine or network, so Ray will not open it.")
    try:
        addresses = await _addresses(host, parts.port or (443 if parts.scheme == "https" else 80))
    except OSError as exc:
        raise ServiceError(f"{host} could not be found.") from exc
    for text in addresses:
        address = ipaddress.ip_address(text.split("%")[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if not address.is_global:
            raise ServiceError(f"{host} is a private or local address, so Ray will not open it.")
    return url.strip()


async def follow(url: str) -> str:
    """Where the address leads, checking every step. The page itself is not downloaded."""
    async with httpx.AsyncClient(follow_redirects=False, timeout=10) as client:
        for _ in range(_REDIRECTS):
            await check_url(url)
            try:
                async with client.stream("GET", url) as reply:
                    place = reply.headers.get("location")
                    if not (reply.is_redirect and place):
                        return url
            except httpx.HTTPError:
                return url  # The browser will say what is wrong with it.
            url = urljoin(url, place)
    raise ServiceError("That address redirects too many times.")


def _object(text: str) -> dict[str, Any] | None:
    """The object the page script printed, whatever the command wrapped around it."""
    first, last = text.find("{"), text.rfind("}")
    fenced = _FENCE.findall(text)
    for candidate in (text.strip(), *fenced, text[first : last + 1] if 0 <= first < last else ""):
        try:
            value = json.loads(candidate)
            if isinstance(value, str):
                value = json.loads(value)
        except ValueError:
            continue
        if isinstance(value, dict) and "url" in value:
            return value
    return None


class Browser:
    def __init__(self, binary: str | None = None) -> None:
        self.binary = binary or command.find("chrome-devtools-axi")

    def _environment(self) -> dict[str, str]:
        kept = {
            k: v
            for k, v in command.environment().items()
            if not (
                k.startswith("CHROME_DEVTOOLS_AXI_")
                and k.removeprefix("CHROME_DEVTOOLS_AXI_") in _THEIRS
            )
        }
        # It stops itself if Ray forgets to.
        return kept | {
            "CHROME_DEVTOOLS_AXI_SESSION": SESSION,
            "CHROME_DEVTOOLS_AXI_IDLE_TIMEOUT_MS": "120000",
        }

    async def _axi(self, *arguments: str, seconds: float = 60) -> str:
        if self.binary is None:
            raise ServiceError(
                "The browser tool is not installed. Run `npm install -g chrome-devtools-axi`."
            )
        done = await command.run(
            [self.binary, *arguments], env=self._environment(), seconds=seconds
        )
        if done.code != 0:
            raise ServiceError(f"Browser: {(done.err or done.out).strip()[:300] or 'it failed'}")
        return done.out

    async def stop(self) -> None:
        try:
            await self._axi("stop", seconds=20)
        except ServiceError:
            pass  # Nothing was running, or it already stopped itself.

    async def _page(self) -> dict[str, Any]:
        """The page that is open: its address, title and visible text. Checked again here,
        because a redirect or a script may have taken it somewhere else."""
        page = None
        for script in (_READ, f"() => {_READ}"):  # whichever form the command takes
            try:
                page = _object(await self._axi("eval", script))
            except ServiceError:
                continue
            if page is not None:
                break
        if page is None:
            raise ServiceError("The page was opened but its text could not be read.")
        await check_url(str(page["url"]))
        return page

    async def read(self, url: str, keep_open: bool = False) -> dict[str, object]:
        start = await follow(await check_url(url))
        try:
            await self._axi("open", start)
            page = await self._page()
            elements = (await self._axi("snapshot")) if keep_open else ""
        except BaseException:
            await self.stop()
            raise
        if not keep_open:
            await self.stop()
        return untrusted(
            str(page["url"]),
            url=str(page["url"]),
            title=scrub(str(page.get("title") or ""), 200, markup=False),
            text=scrub(str(page.get("text") or ""), MAX_PAGE_CHARS, markup=False),
            **(
                {"elements": scrub(elements, MAX_PAGE_CHARS, markup=False), "still_open": True}
                if keep_open
                else {}
            ),
        )

    async def label(self, target: str) -> str:
        """What the element looks like in the page that is open, so a person can approve it."""
        uid = _uid(target)
        shown = await self._axi("snapshot")
        for line in shown.splitlines():
            if re.search(rf"(?<![\w.:-]){re.escape(uid)}(?![\w.:-])", line):
                return line.strip()[:120]
        raise ServiceError(f"{target} is not on the page that is open. Read the page again.")

    async def act(
        self, action: str, target: str, text: str, close: bool = False
    ) -> dict[str, object]:
        uid = _uid(target)
        if action not in ("click", "fill"):
            raise ServiceError("action must be click or fill.")
        if action == "fill" and not text:
            raise ServiceError("fill needs the text to put in.")
        try:
            await self._axi(action, f"@{uid}", *([text] if action == "fill" else []))
            page = await self._page()
            elements = await self._axi("snapshot")
        except BaseException:
            await self.stop()
            raise
        if close:
            await self.stop()
        return untrusted(
            str(page["url"]),
            url=str(page["url"]),
            title=scrub(str(page.get("title") or ""), 200, markup=False),
            elements=scrub(elements, MAX_PAGE_CHARS, markup=False),
            still_open=not close,
        )


def _uid(target: str) -> str:
    found = _UID.match(target.strip())
    if not found:
        raise ServiceError("target is an element id from browser.read, such as 3_12.")
    return found.group(1)
