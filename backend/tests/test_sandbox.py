"""What an isolated program can and cannot reach, tried for real."""

import asyncio
import socket
from pathlib import Path

import pytest

from ray.integrations import sandbox
from ray.services.errors import ServiceError

mac = pytest.mark.skipif(not sandbox.available(), reason="needs macOS sandbox-exec")
PATH = "/usr/bin:/bin"


async def attempt(script: str, work: Path, **rules: object) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        *sandbox.command(
            ["/bin/sh", "-c", script],
            sandbox.profile(write=[work], **rules),  # type: ignore[arg-type]
        ),
        cwd=work,
        env=sandbox.environment(work, path=PATH),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await process.communicate()
    return process.returncode or 0, output.decode()


@pytest.fixture
def work(tmp_path: Path) -> Path:
    (tmp_path / "work").mkdir()
    return tmp_path / "work"


@mac
async def test_it_can_work_in_its_own_folder(work: Path) -> None:
    assert await attempt("echo hi > a && mkdir b && mv a b/ && cat b/a", work) == (0, "hi\n")


@mac
async def test_it_cannot_write_anywhere_else(work: Path) -> None:
    outside = work.parent / "outside"
    for script in (
        f"echo no > '{outside}'",
        f"ln -s '{work.parent}' link && echo no > link/outside",
        f"cd .. && echo no > '{outside.name}'",
        f"/usr/bin/python3 -c \"open('{outside}','w')\"",
    ):
        code, _ = await attempt(script, work)
        assert code != 0, script
    assert not outside.exists()


@mac
async def test_it_cannot_read_what_is_private(work: Path) -> None:
    vault = work.parent / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("hunter2")
    (work.parent / ".env").write_text("TOKEN=hunter2")
    for script in (
        f"cat '{vault}/note.md'",
        f"ls '{vault}'",
        f"ln -s '{vault}' v && cat v/note.md",
        "cat ../.env",
        "ls ~root/ ; ls /Users/*/Documents",
        "/usr/bin/security list-keychains",
        "/usr/bin/osascript -e 'return 1'",
    ):
        code, output = await attempt(script, work, private=[vault])
        assert code != 0, script
        assert "hunter2" not in output


@mac
async def test_it_has_no_network_but_the_ports_it_was_given(work: Path) -> None:
    with (
        socket.create_server(("127.0.0.1", 0)) as given,
        socket.create_server(("127.0.0.1", 0)) as other,
    ):
        allowed, refused = given.getsockname()[1], other.getsockname()[1]
        reach = "/usr/bin/nc -z -w 2 {} {}"
        assert (await attempt(reach.format("127.0.0.1", allowed), work, ports=[allowed]))[0] == 0
        for host, port in (("127.0.0.1", refused), ("1.1.1.1", 443), ("example.com", 443)):
            assert (await attempt(reach.format(host, port), work, ports=[allowed]))[0] != 0


@mac
async def test_nothing_is_inherited_from_ray(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAY_API_TOKEN", "leak")
    monkeypatch.setenv("SOME_SECRET", "leak")
    _, output = await attempt("env", work)
    assert "leak" not in output


async def test_without_isolation_nothing_runs(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sandbox, "available", lambda: False)
    with pytest.raises(ServiceError):
        sandbox.command(["/bin/echo"], "")


def test_a_path_cannot_add_rules() -> None:
    rules = sandbox.profile(write=[Path('/tmp/a")) (allow network*) (x "')])
    assert "\n(allow network*)" not in rules
    assert '\\"' in rules


@mac
async def test_a_run_may_use_an_env_file_in_its_own_home_only(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    (home / ".env").write_text("mine")
    (work / ".env").write_text("theirs")
    rules = sandbox.profile(write=[work, home], home=home)
    for folder, readable in ((home, True), (work, False)):
        process = await asyncio.create_subprocess_exec(
            *sandbox.command(["/bin/cat", str(folder / ".env")], rules),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        assert (await process.wait() == 0) is readable
