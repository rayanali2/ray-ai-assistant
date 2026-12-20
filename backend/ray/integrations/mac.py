"""Looking at and using one Mac app at a time, through the ``peekaboo`` command.

What is kept out of reach is decided here and not by the model: password managers,
Keychain, System Settings, terminals and security dialogs are refused by name before any
command runs; a secure text field is never typed into; and there are no screen
coordinates and no whole-screen capture, only one named app's window and its elements.
"""

import ast
import asyncio
import contextlib
import json
import operator
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ray.integrations import command
from ray.integrations.outside import scrub, untrusted
from ray.services.errors import ServiceError

ACTIONS = ("open", "click", "type", "press", "menu")
MAX_TEXT_CHARS = 5_000
MAX_ELEMENTS = 120

# Substrings of an app's name or bundle id. Over-refusing is the safe mistake.
_NEVER = (
    "1password", "agilebits", "bitwarden", "lastpass", "dashlane", "keepass", "keeper",
    "enpass", "nordpass", "proton pass", "roboform", "authy", "authenticator",
    "keychain", "passwords", "system settings", "system preferences", "systempreferences",
    "terminal", "iterm", "ghostty", "alacritty", "wezterm", "warp", "kitty", "hyper", "tabby",
    "securityagent", "security agent", "coreauth", "authenticationservices",
    "usernotificationcenter", "uiagent", "universalaccess",
)  # fmt: skip
_SPECIAL = {"frontmost", "menubar", "all", "screen"}  # peekaboo's own words, not apps
_ELEMENT_ID = re.compile(r"^(?:[A-Za-z]{1,4}\d{1,5}|elem_\d{1,5})$")  # T3, or elem_7
_COORDINATES = re.compile(r"^\s*\(?\s*-?\d+(?:\.\d+)?\s*[, ]\s*-?\d+(?:\.\d+)?\s*\)?\s*$")
_CHORD = re.compile(r"^[A-Za-z0-9_+]+(?: [A-Za-z0-9_+]+)*$")
_MODIFIERS = {"cmd", "command", "shift", "option", "alt", "ctrl", "control", "fn"}


def refuse(app: str) -> str:
    """The app's name, or why Ray will not touch it."""
    name = app.strip()
    if not name or len(name) > 100 or name.startswith("-") or not name.isprintable():
        raise ServiceError("Name one app, as it appears in mac.apps.")
    if name.lower() in _SPECIAL or "/" in name:
        raise ServiceError("Name one app, as it appears in mac.apps.")
    lowered = name.lower()
    if any(word in lowered for word in _NEVER):
        raise ServiceError(
            f"Ray will not look at or use {name}: password managers, Keychain, System Settings, "
            "terminals and security prompts are off limits."
        )
    return name


def _json(output: command.Output) -> dict[str, Any]:
    try:
        report = json.loads(output.out)
    except ValueError:
        report = None
    if isinstance(report, dict) and report.get("success") is not False and output.code == 0:
        return report
    raise ServiceError(_why(output, report))


def _why(output: command.Output, report: object) -> str:
    said = ""
    if isinstance(report, dict):
        error = report.get("error")
        said = str(error.get("message") if isinstance(error, dict) else error or "")
    said = said or output.err.strip() or output.out.strip() or f"peekaboo exited {output.code}"
    lowered = said.lower()
    if "is locked" in lowered:
        return "This Mac is locked, so its apps cannot be seen or used. Unlock it and try again."
    missing = [
        label
        for label, words in (
            ("Accessibility", ("accessibility",)),
            ("Screen Recording", ("screen recording", "screen capture")),
        )
        if any(word in lowered for word in words)
    ]
    if missing or "permission" in lowered or "not authorized" in lowered:
        which = " and ".join(missing) or "Accessibility and Screen Recording"
        return (
            f"macOS has not given Peekaboo the {which} permission. In System Settings, under "
            "Privacy & Security, turn it on for the app that runs it, then try again. "
            f"({said[:150]})"
        )
    return f"Peekaboo: {said[:300]}"


def _data(report: dict[str, Any]) -> dict[str, Any]:
    data = report.get("data")
    return data if isinstance(data, dict) else report


@dataclass(frozen=True)
class Seen:
    snapshot: str
    app: str
    elements: list[dict[str, Any]]

    def to(self) -> tuple[str, ...]:
        """Aim a command at the window that was just looked at."""
        return (
            ("--snapshot", self.snapshot, "--app", self.app)
            if self.snapshot
            else ("--app", self.app)
        )


def _find(seen: Seen, target: str) -> dict[str, Any]:
    element = next((e for e in seen.elements if str(e.get("id")) == target), None)
    if element is None:
        raise ServiceError(f"{target} is not in the window now. Look again first.")
    return element


def _label(element: dict[str, Any]) -> str:
    """What it is called, and what it holds when that is something else."""
    name, value = "", element.get("value")
    for key in ("label", "title", "description", "placeholder", "text"):
        if isinstance(found := element.get(key), str) and found.strip():
            name = found.strip()
            break
    held = value.strip() if isinstance(value, str) else ""
    return f"{name}: {held}" if name and held and held != name else name or held


def secure(element: dict[str, Any]) -> bool:
    """A password box, by anything the element says about itself."""
    if element.get("is_secure") or element.get("secure"):
        return True
    return any(
        isinstance(value, str) and ("secure" in value.lower() or "password" in value.lower())
        for key, value in element.items()
        if key
        in ("role", "subrole", "role_description", "label", "title", "description", "placeholder")
    )


_APP_FOLDERS = (
    "/Applications",
    "/Applications/Utilities",
    "/System/Applications",
    "/System/Applications/Utilities",
    "~/Applications",
)
_LIMIT_FOUND = 40


def _app_files() -> list[tuple[str, str]]:
    """Every app in the usual folders, as (name, path)."""
    found: list[tuple[str, str]] = []
    for folder in _APP_FOLDERS:
        base = Path(folder).expanduser()
        if base.is_dir():
            found += [(p.stem, str(p)) for p in sorted(base.glob("*.app"))]
    return found


def _same(query: str, name: str) -> bool:
    wanted, other = re.sub(r"\W", "", query.lower()), re.sub(r"\W", "", name.lower())
    return not wanted or wanted in other


_KEYS = {
    **{d: d for d in "0123456789"},
    "+": "Add", "-": "Subtract", "*": "Multiply", "/": "Divide", ".": "Point",
    "(": "Open Parenthesis", ")": "Close Parenthesis", "=": "Equals",
}  # fmt: skip
_OPERATIONS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
}  # fmt: skip


def arithmetic(text: str) -> tuple[str, float]:
    """The sum written plainly (25*17) and its answer, or why it cannot be one."""
    plain = re.sub(r"\s+", "", text.replace("\u00d7", "*").replace("x", "*").replace("\u00f7", "/"))
    plain = plain.replace("\u2212", "-").replace(",", "")
    if not plain or len(plain) > 60 or not re.fullmatch(r"[0-9+\-*/().]+", plain):
        raise ServiceError("Give a sum of numbers with + - x and / with brackets, such as 25 x 17.")

    def value(node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATIONS:
            return float(_OPERATIONS[type(node.op)](value(node.left), value(node.right)))
        raise ServiceError("That is not a plain sum.")

    try:
        return plain, value(ast.parse(plain, mode="eval").body)
    except (SyntaxError, ZeroDivisionError) as exc:
        raise ServiceError("That is not a sum Ray can work out.") from exc


def shown(value: str) -> str:
    """A calculator's display without its invisible direction marks, spaces and commas."""
    return re.sub(r"[\u200e\u200f\u202a-\u202e\s,]", "", value)


class Mac:
    def __init__(self, binary: str | None = None) -> None:
        self.binary = binary or command.find("peekaboo")

    async def _peekaboo(self, *arguments: str, seconds: float = 40) -> dict[str, Any]:
        if self.binary is None:
            raise ServiceError("Peekaboo is not installed. Run `brew install peekaboo`.")
        return _json(await command.run([self.binary, *arguments, "--json"], seconds=seconds))

    async def apps(self) -> list[dict[str, str]]:
        data = _data(await self._peekaboo("app", "list"))
        found: list[dict[str, str]] = []
        for row in data.get("apps") or data.get("applications") or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "")
            bundle = str(
                row.get("bundle_id") or row.get("bundleIdentifier") or row.get("bundle") or ""
            )
            try:
                refuse(name)
                refuse(bundle or name)
            except ServiceError:
                continue  # Not mentioned at all, so there is nothing to be tempted by.
            found.append({"name": name, "bundle_id": bundle})
        return found

    async def installed(self, query: str = "") -> list[dict[str, str]]:
        """Apps that are on this Mac, running or not. ``apps`` lists only the running ones."""
        found = {name.lower(): (name, path) for name, path in await asyncio.to_thread(_app_files)}
        if query.strip():
            with contextlib.suppress(ServiceError):
                out = await command.run(
                    [command.find("mdfind") or "/usr/bin/mdfind", "-name", query.strip()],
                    seconds=10,
                )
                for line in out.out.splitlines():
                    app = Path(line.strip())
                    if app.suffix == ".app" and "/Contents/" not in line:
                        found.setdefault(app.stem.lower(), (app.stem, str(app)))
        rows: list[dict[str, str]] = []
        for name, path in sorted(found.values()):
            if not _same(query, name):
                continue
            try:
                refuse(name)
            except ServiceError:
                continue  # Not mentioned at all, as in ``apps``.
            rows.append({"name": name, "path": path})
        return rows[:_LIMIT_FOUND]

    async def _see(self, app: str) -> Seen:
        """One app's window and its elements. The picture is deleted at once."""
        name = refuse(app)
        with tempfile.TemporaryDirectory() as folder:
            report = await self._peekaboo(
                "see", "--app", name, "--mode", "window", "--path", f"{folder}/window.png"
            )
        data = _data(report)
        seen = str(data.get("application_name") or data.get("app_name") or data.get("app") or name)
        refuse(seen)  # The name that was asked for may have meant something else.
        elements = data.get("ui_elements") or data.get("elements") or []
        return Seen(
            snapshot=str(data.get("snapshot_id") or data.get("snapshotId") or ""),
            app=seen,
            elements=[e for e in elements if isinstance(e, dict)],
        )

    async def look(self, app: str) -> dict[str, object]:
        seen = await self._see(app)
        lines: list[str] = []
        elements: list[dict[str, str]] = []
        for element in seen.elements:
            text = "(secure field)" if secure(element) else scrub(_label(element), 200)
            if not text or text in lines:
                continue
            lines.append(text)
            if len(elements) < MAX_ELEMENTS and element.get("id"):
                elements.append(
                    {"id": str(element["id"]), "role": str(element.get("role") or ""), "text": text}
                )
        return untrusted(
            f"the window of {seen.app}",
            app=seen.app,
            text=scrub("\n".join(lines), MAX_TEXT_CHARS),
            elements=elements,
        )

    async def act(self, app: str, action: str, target: str, text: str) -> dict[str, object]:
        name = refuse(app)
        if action not in ACTIONS:
            raise ServiceError(f"action must be one of {', '.join(ACTIONS)}.")
        done = await getattr(self, f"_{action}")(name, target.strip(), text)
        return {"app": name, "action": action, "done": done}

    async def _open(self, app: str, target: str, text: str) -> str:
        if target or text:
            raise ServiceError("open only starts the app. Use click, type, press or menu next.")
        try:
            await self._peekaboo("app", "launch", app, "--foreground", "--wait-ready")
        except ServiceError:
            # A slow app can be open without Peekaboo having seen its window yet.
            with contextlib.suppress(ServiceError):
                if app.lower() in {known["name"].lower() for known in await self.apps()}:
                    return f"{app} is open."
            if not any(a["name"].lower() == app.lower() for a in await self.installed(app)):
                raise ServiceError(
                    f"{app} is not installed on this Mac: it is in none of /Applications, "
                    "/System/Applications or ~/Applications, and Spotlight does not know it."
                ) from None
            raise
        return f"{app} is open."

    async def _click(self, app: str, target: str, text: str) -> str:
        if not target:
            raise ServiceError("click needs a target: an element id from mac.look, or its label.")
        if _COORDINATES.match(target) or target.startswith("-"):
            raise ServiceError("Ray does not click screen positions. Use an element id or label.")
        seen = await self._see(app)
        if _ELEMENT_ID.match(target):
            _find(seen, target)
            await self._peekaboo("click", "--on", target, *seen.to())
        else:
            await self._peekaboo("click", target, *seen.to())
        return f"Clicked {target}."

    async def _type(self, app: str, target: str, text: str) -> str:
        if not text:
            raise ServiceError("type needs the text to type.")
        if not _ELEMENT_ID.match(target):
            raise ServiceError("type needs the id of the field, from mac.look.")
        seen = await self._see(app)
        if secure(_find(seen, target)):
            raise ServiceError("That is a password field. Ray never types into one.")
        await self._peekaboo("click", "--on", target, *seen.to())
        await self._peekaboo("type", f"--text={text}", *seen.to())
        return f"Typed {len(text)} characters into {target}."

    async def _press(self, app: str, target: str, text: str) -> str:
        chords = text.strip()
        if not _CHORD.match(chords):
            raise ServiceError("press needs keys such as “return”, “tab” or “cmd+s” in text.")
        for chord in chords.split():
            keys = chord.lower().split("+")
            if len(keys) == 1 and len(keys[0]) == 1:
                raise ServiceError("press is for keys and shortcuts. Letters are typed with type.")
            if len(keys) > 1 and not set(keys[:-1]) <= _MODIFIERS:
                raise ServiceError(f"{chord} is not a key combination.")
        seen = await self._see(app)
        await self._peekaboo("press", *chords.split(), *seen.to())
        return f"Pressed {chords}."

    async def _menu(self, app: str, target: str, text: str) -> str:
        if not target or target.startswith("-"):
            raise ServiceError("menu needs a target such as “File > New Window”.")
        flag = "--path" if ">" in target else "--item"
        await self._peekaboo("menu", "click", "--app", app, f"{flag}={target}")
        return f"Chose {target}."

    async def calculate(self, expression: str) -> dict[str, object]:
        """Work a sum out in the Calculator app, press by press, and read what it shows."""
        plain, expected = arithmetic(expression)
        await self._open("Calculator", "", "")
        try:
            steps = [_KEYS[c] for c in plain] + ["Equals"]
        except KeyError as exc:
            raise ServiceError(f"Calculator has no button for {exc.args[0]}.") from exc
        seen = await self._settled("Calculator")
        for step in ["All Clear", *steps]:
            # Each press changes the window, and Peekaboo wants a fresh look before the next.
            buttons = {
                str(e.get("label") or e.get("description")): str(e["id"])
                for e in seen.elements
                if e.get("role") == "button" and e.get("id")
            }
            name = "Clear" if step == "All Clear" and step not in buttons else step
            if name not in buttons:
                if step == "All Clear":
                    continue
                raise ServiceError(f"Calculator has no button called {step}.")
            await self._peekaboo("click", "--on", buttons[name], *seen.to())
            if step != "Equals":
                seen = await self._settled("Calculator")
        await asyncio.sleep(0.4)
        display = await self._display()
        want = f"{expected:.10g}"
        return {
            "app": "Calculator",
            "expression": plain,
            "shown": display,
            "expected": want,
            "verified": display == want,
        }

    async def _settled(self, app: str) -> Seen:
        """The window, once a freshly opened app has one that can be looked at."""
        for attempt in range(5):
            try:
                return await self._see(app)
            except ServiceError as exc:
                if attempt == 4 or not any(w in str(exc) for w in ("not found", "stale")):
                    raise
                await asyncio.sleep(1)
        raise AssertionError("unreachable")

    async def _display(self) -> str:
        """The number the Calculator window shows now."""
        seen = await self._settled("Calculator")
        texts = [
            (float((e.get("bounds") or {}).get("y") or 0), shown(str(e["value"])))
            for e in seen.elements
            if e.get("ax_role") == "AXStaticText" and e.get("value")
        ]
        if texts:
            return max(texts)[1]  # The result is the lower line, under the sum as typed.
        raise ServiceError("Calculator is open, but its number could not be read from the window.")
