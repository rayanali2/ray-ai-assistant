"""Gmail through the connector the person already linked to their Codex (ChatGPT) account.

``codex app-server`` can call one connector tool directly, with no model involved. Ray
asks it for exactly three: search, read, and create a draft. ``ALLOWED`` is the whole
list, and it is checked in the one place that sends a tool call, so sending, deleting,
forwarding and labelling mail are not things Ray can ask for, whatever a prompt says.
"""

import asyncio
import contextlib
import json
import tempfile
from types import TracebackType
from typing import Any, Self

from ray.config import get_settings
from ray.integrations import command
from ray.integrations.outside import scrub
from ray.services.errors import ServiceError

SERVER = "codex_apps"
SEARCH, READ, DRAFT = "gmail.search_emails", "gmail.read_email", "gmail.create_draft"
ALLOWED = frozenset({SEARCH, READ, DRAFT})

MAX_RESULTS = 10
MAX_BODY_CHARS = 6_000
_SNIPPET_CHARS = 200
_SECONDS = 60

# The connector's own names for the same thing. Its input schema is read each time, so a
# renamed field is found, and a missing one is reported and not guessed.
_FIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    SEARCH: {
        "query": ("query", "q", "search_query", "search"),
        "limit": ("max_results", "maxResults", "limit", "page_size", "count"),
    },
    READ: {"id": ("message_id", "messageId", "email_id", "emailId", "id")},
    DRAFT: {
        "to": ("to", "recipients", "recipient", "to_addresses"),
        "subject": ("subject",),
        "body": ("payload", "body", "content", "text", "message"),
        "reply_to": ("reply_message_id",),
    },
}
_OPTIONAL = {"limit"}

NOT_INSTALLED = "Codex is not installed. Run `npm install -g @openai/codex`, then `codex login`."
SIGNED_OUT = "Codex is signed out. Run `codex login` in a terminal and choose ChatGPT."
NOT_CONNECTED = (
    "Gmail is not connected to your Codex account. Connect Gmail under Apps in ChatGPT "
    "(the same account Codex is signed in with), then try again."
)


# -- what the connector said ---------------------------------------------------


def _payload(reply: dict[str, Any]) -> Any:
    if reply.get("structuredContent") is not None:
        return reply["structuredContent"]
    texts = [
        str(part.get("text") or "")
        for part in reply.get("content") or []
        if isinstance(part, dict) and part.get("type") in (None, "text")
    ]
    text = "\n".join(texts).strip()
    with contextlib.suppress(ValueError):
        return json.loads(text)
    return text


def _rows(data: Any, depth: int = 0) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict) and depth < 2:
        for value in data.values():
            if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
                return list(value)
        for value in data.values():
            if isinstance(value, dict) and (found := _rows(value, depth + 1)):
                return found
    return []


def _pick(row: dict[str, Any], *names: str) -> str:
    for name in names:
        value = row.get(name)
        if isinstance(value, dict):
            value = " ".join(str(value[k]) for k in ("name", "email", "address") if value.get(k))
        elif isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        if value not in (None, ""):
            return str(value)
    return ""


def _headers(row: dict[str, Any]) -> dict[str, Any]:
    """A whole message keeps from, subject and date in a list of name and value pairs."""
    inside = row.get("payload")
    pairs = row.get("headers") or (inside.get("headers") if isinstance(inside, dict) else None)
    if not isinstance(pairs, list):
        return row
    named = {str(p.get("name", "")).lower(): p.get("value") for p in pairs if isinstance(p, dict)}
    return {**named, **row}


def summary(row: dict[str, Any]) -> dict[str, str]:
    row = _headers(row)
    return {
        "id": _pick(row, "id", "message_id", "messageId", "email_id"),
        "from": scrub(_pick(row, "from", "from_", "sender", "from_address"), 120),
        "subject": scrub(_pick(row, "subject", "title"), 160),
        "date": _pick(
            row, "date", "email_ts", "internal_date", "internalDate", "received_at", "timestamp"
        ),
        "snippet": scrub(
            _pick(row, "snippet", "preview", "summary", "body_preview"), _SNIPPET_CHARS
        ),
    }


def _parts(part: object, kind: str) -> list[str]:
    """The text of every part of one kind, in order. Attachments have a file name."""
    if not isinstance(part, dict):
        return []
    body = part.get("body")
    text = body.get("content") if isinstance(body, dict) else None
    mine = (
        [text]
        if isinstance(text, str) and part.get("mime_type") == kind and not part.get("filename")
        else []
    )
    return [*mine, *(t for inner in part.get("parts") or [] for t in _parts(inner, kind))]


def message(data: Any) -> dict[str, str]:
    row = data if isinstance(data, dict) else {}
    if not _pick(row, "id", "subject", "body", "text") and (rows := _rows(data)):
        row = rows[0]
    row = _headers(row)
    whole = row.get("payload")
    body = (
        "\n".join(_parts(whole, "text/plain") or _parts(whole, "text/html"))
        or _pick(row, "body", "text", "plain_text", "body_text", "content", "snippet")
    )  # fmt: skip
    if not body and not row:
        body = str(data)
    return {**summary(row), "text": scrub(body, MAX_BODY_CHARS)}


def _explain(error: object) -> str:
    text = str(error.get("message") if isinstance(error, dict) else error)
    lowered = text.lower()
    if any(w in lowered for w in ("not logged in", "sign in", "signed out", "unauthorized", "401")):
        return SIGNED_OUT
    if any(w in lowered for w in ("not connected", "not linked", "no such tool", "unknown tool")):
        return NOT_CONNECTED
    return f"Gmail said: {text[:300]}"


# -- the connection to codex app-server -----------------------------------------


class _Codex:
    def __init__(self, binary: str, folder: str) -> None:
        self.binary = binary
        self.folder = folder
        self.declined: list[str] = []
        self._next = 0
        self._process: asyncio.subprocess.Process | None = None

    async def __aenter__(self) -> Self:
        try:
            self._process = await asyncio.create_subprocess_exec(
                self.binary,
                "app-server",
                cwd=self.folder,
                env=command.environment(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=8 * 1024 * 1024,
            )
        except OSError as exc:
            raise ServiceError(f"Could not start Codex: {exc.strerror or exc}.") from exc
        try:
            await self.request(
                "initialize",
                {
                    "clientInfo": {"name": "ray", "version": "1"},
                    "capabilities": {"experimentalApi": True},
                },
            )
        except BaseException:
            await self.__aexit__(None, None, None)  # `async with` does not when this fails
            raise
        self._write({"method": "initialized"})
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        process = self._process
        if process is not None and process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()

    def _write(self, message: dict[str, object]) -> None:
        assert self._process is not None and self._process.stdin is not None
        self._process.stdin.write(json.dumps(message).encode() + b"\n")

    async def request(self, method: str, params: dict[str, object]) -> dict[str, Any]:
        assert self._process is not None and self._process.stdout is not None
        self._next += 1
        number = self._next
        self._write({"id": number, "method": method, "params": params})
        await self._process.stdin.drain()  # type: ignore[union-attr]
        async for line in self._process.stdout:
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            if not isinstance(reply, dict):
                continue
            if "method" in reply and "id" in reply:
                self._decline(reply)
                await self._process.stdin.drain()  # type: ignore[union-attr]
            elif reply.get("id") == number:
                if "error" in reply:
                    raise ServiceError(_explain(reply["error"]))
                result = reply.get("result")
                return result if isinstance(result, dict) else {}
        raise ServiceError("Codex stopped without answering. Is it signed in? Run `codex login`.")

    def _decline(self, ask: dict[str, Any]) -> None:
        """Codex asked Ray to approve or answer something. Ray never says yes."""
        method = str(ask.get("method"))
        self.declined.append(method)
        if method == "mcpServer/elicitation/request":
            self._write({"id": ask["id"], "result": {"action": "decline"}})
        else:
            self._write(
                {"id": ask["id"], "error": {"code": -32601, "message": "Ray does not answer this."}}
            )

    async def call_tool(
        self, thread: str, tool: str, arguments: dict[str, object]
    ) -> dict[str, Any]:
        # The only place a connector tool is called, so the only place that is checked.
        if tool not in ALLOWED:
            raise ServiceError(f"Ray cannot use {tool}. It may only search, read and draft.")
        params: dict[str, object] = {
            "server": SERVER,
            "threadId": thread,
            "tool": tool,
            "arguments": arguments,
        }
        try:
            return await self.request("mcpServer/tool/call", params)
        except ServiceError as exc:
            if self.declined:
                raise ServiceError(
                    f"Codex asked for permission ({self.declined[0]}) and Ray declined. "
                    f"Nothing was done. {exc}"
                ) from exc
            raise


def _schema(status: dict[str, Any], tool: str) -> dict[str, Any]:
    for server in status.get("data") or []:
        if not isinstance(server, dict) or server.get("name") != SERVER:
            continue
        for key, entry in (server.get("tools") or {}).items():
            if key == tool or (isinstance(entry, dict) and entry.get("name") == tool):
                schema = entry.get("inputSchema") if isinstance(entry, dict) else None
                return schema if isinstance(schema, dict) else {}
    raise ServiceError(NOT_CONNECTED)


def fit(tool: str, wanted: dict[str, object], schema: dict[str, Any]) -> dict[str, object]:
    """Put each value under the name the connector uses for it, or say why it cannot."""
    properties = schema.get("properties") or {}
    arguments: dict[str, object] = {}
    for field, names in _FIELDS[tool].items():
        value = wanted.get(field)
        if value in (None, ""):
            continue
        name = next((n for n in names if n in properties), None)
        if name is None:
            if field in _OPTIONAL:
                continue
            raise ServiceError(
                f"The Gmail connector has no place for “{field}” in {tool}, so Ray cannot do this."
            )
        kind = properties[name].get("type") if isinstance(properties[name], dict) else None
        if name == "payload":
            # One part of a message, and here the only one.
            value = {"mime_type": "text/plain", "body": {"content": value}}
        arguments[name] = [value] if kind == "array" else value
    missing = [
        name
        for name in schema.get("required") or []
        if name not in arguments and not (properties.get(name) or {}).get("default")
    ]
    if missing:
        raise ServiceError(
            f"The Gmail connector wants {', '.join(missing)} for {tool}, "
            "which Ray does not give it."
        )
    return arguments


class Gmail:
    def __init__(self, binary: str | None = None) -> None:
        self.binary = binary or command.find(get_settings().codex_cli_binary)

    async def _call(self, tool: str, wanted: dict[str, object]) -> Any:
        if tool not in ALLOWED:
            raise ServiceError(f"Ray cannot use {tool}. It may only search, read and draft.")
        if self.binary is None:
            raise ServiceError(NOT_INSTALLED)
        try:
            with tempfile.TemporaryDirectory() as folder:
                async with asyncio.timeout(_SECONDS), _Codex(self.binary, folder) as codex:
                    account = (await codex.request("account/read", {})).get("account")
                    if not isinstance(account, dict):
                        raise ServiceError(SIGNED_OUT)
                    if account.get("type") != "chatgpt":
                        raise ServiceError(
                            "Codex is signed in with an API key, which has no Gmail. "
                            "Run `codex login` and choose ChatGPT."
                        )
                    thread = await codex.request(
                        "thread/start",
                        {"ephemeral": True, "sandbox": "read-only", "approvalPolicy": "never"},
                    )
                    schema = _schema(await codex.request("mcpServerStatus/list", {}), tool)
                    reply = await codex.call_tool(
                        str(thread["thread"]["id"]), tool, fit(tool, wanted, schema)
                    )
        except TimeoutError as exc:
            raise ServiceError("Codex did not answer in time.") from exc
        except (KeyError, TypeError) as exc:
            raise ServiceError("Codex answered in a way Ray does not understand.") from exc
        if reply.get("isError"):
            raise ServiceError(_explain(_payload(reply)))
        return _payload(reply)

    async def search(self, query: str, limit: int = 5) -> list[dict[str, str]]:
        limit = max(1, min(limit, MAX_RESULTS))
        data = await self._call(SEARCH, {"query": query, "limit": limit})
        return [summary(row) for row in _rows(data)][:limit]

    async def read(self, email_id: str) -> dict[str, str]:
        return message(await self._call(READ, {"id": email_id}))

    async def draft(self, to: str, subject: str, body: str, reply_to: str = "") -> dict[str, str]:
        """Makes a draft in Gmail. There is no code path here that sends it."""
        data = await self._call(
            DRAFT, {"to": to, "subject": subject, "body": body, "reply_to": reply_to}
        )
        row = data if isinstance(data, dict) else {}
        return {"draft_id": _pick(row, "draft_id", "draftId", "id")}
