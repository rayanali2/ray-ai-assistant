"""The only way out to the internet for a sandboxed program.

The sandbox allows one loopback port, and this listens there. It opens a tunnel to a
named host on port 443 and refuses everything else, so a program cannot reach a host
nobody chose. Contents stay encrypted end to end: only host names are seen.
"""

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import structlog

log = structlog.get_logger()

_CONNECT = re.compile(rb"^CONNECT ([A-Za-z0-9.-]{1,253}):(\d{1,5}) HTTP/1\.[01]\r\n")
_SECONDS_TO_CONNECT = 20
_MOST_REFUSED = 50


@dataclass
class Egress:
    """A running proxy and what it has turned away."""

    hosts: frozenset[str]
    port: int = 0
    refused: set[str] = field(default_factory=set)
    _open: set[asyncio.Task[None]] = field(default_factory=set)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def environment(self) -> dict[str, str]:
        names = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY")
        both = (*names, *(name.lower() for name in names))
        return dict.fromkeys(both, self.url) | {"NO_PROXY": "", "no_proxy": ""}

    def _refuse(self, host: str) -> None:
        if host not in self.refused and len(self.refused) < _MOST_REFUSED:
            self.refused.add(host)
            log.warning("egress.refused", host=host)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._open.add(task)
        try:
            await self._tunnel(reader, writer)
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            self._open.discard(task)
            writer.close()

    async def _tunnel(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async with asyncio.timeout(_SECONDS_TO_CONNECT):
            head = await reader.readuntil(b"\r\n\r\n")
        asked = _CONNECT.match(head)
        host = asked[1].decode().lower().rstrip(".") if asked else ""
        if asked is None or int(asked[2]) != 443 or host not in self.hosts:
            # A plain request can carry anything in its address, so it is not repeated.
            self._refuse(host or "(not a tunnel)")
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return
        async with asyncio.timeout(_SECONDS_TO_CONNECT):
            far_reader, far_writer = await _connect(host)
        try:
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            async with asyncio.TaskGroup() as both:
                both.create_task(_copy(reader, far_writer))
                both.create_task(_copy(far_reader, writer))
        except* OSError:
            pass
        finally:
            far_writer.close()


async def _connect(host: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection(host, 443)


async def _copy(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
    while data := await source.read(65_536):
        target.write(data)
        await target.drain()
    with contextlib.suppress(OSError):
        target.write_eof()


@asynccontextmanager
async def allowing(hosts: Collection[str]) -> AsyncIterator[Egress]:
    """A proxy for as long as the block runs. Open tunnels are cut when it ends."""
    egress = Egress(frozenset(host.lower() for host in hosts))
    server = await asyncio.start_server(egress._serve, "127.0.0.1", 0)
    egress.port = server.sockets[0].getsockname()[1]
    try:
        yield egress
    finally:
        server.close()
        for task in list(egress._open):
            task.cancel()
        await asyncio.gather(*egress._open, return_exceptions=True)
