"""Runs a program that must not be able to reach the rest of this computer.

Enforced by macOS itself (``sandbox-exec``), not by asking. The program may write only
where it is told, cannot read the person's credentials or notes, and has no network
beyond named ports on this machine. Where that cannot be enforced, nothing is run.
"""

import os
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from ray.services.errors import ServiceError

_PRIVATE = (
    ".ssh", ".aws", ".gnupg", ".netrc", ".kube", ".docker", ".config/gh", ".config/devin",
    ".claude", ".claude.json", ".codex", ".grok", ".gemini", ".cursor", ".codevisor",
    ".local/share/ray", "Library/Keychains", "Library/Messages", "Library/Mail",
    "Library/Cookies", "Library/Safari", "Library/Application Support", "Library/Containers",
    "Library/Group Containers", "Documents", "Desktop", "Downloads",
)  # fmt: skip
"""Under the home folder. Reading them is never part of building or testing code."""

_EXECUTABLES = (
    "/usr/bin/security",
    "/usr/bin/osascript",
    "/usr/bin/open",
    "/usr/sbin/screencapture",
)


NESTED = "RAY_ISOLATED"
"""Set for everything that runs inside. macOS cannot put one sandbox in another."""


def available() -> bool:
    if os.environ.get(NESTED):
        return False
    return sys.platform == "darwin" and shutil.which("sandbox-exec") is not None


def _quoted(path: str | Path) -> str:
    text = str(path)
    if any(ord(char) < 32 for char in text):
        raise ServiceError("That path cannot be used in a sandbox.")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def profile(
    *,
    write: Sequence[Path],
    read: Sequence[Path] = (),
    private: Sequence[Path] = (),
    ports: Sequence[int] = (),
    listen: bool = False,
    run: Sequence[str] = (),
    home: Path | None = None,
) -> str:
    """Seatbelt rules. The last matching rule wins, so exceptions come after refusals.

    ``read`` re-allows folders inside a private one. ``run`` re-allows a program that is
    normally refused, for a CLI that needs the keychain to sign in to its own account.
    ``home`` is the empty home made for the run, where even a .env is the run's own.
    """
    person = Path.home()
    hidden = [person / name for name in _PRIVATE] + [Path(p).expanduser() for p in private]
    opened = [Path(p).resolve() for p in (*write, *read)]
    rules = ["(version 1)", "(allow default)", "(deny file-write*)"]
    rules += [f"(deny file-read* (subpath {_quoted(path)}))" for path in hidden]
    rules += [f"(allow file-read* (subpath {_quoted(path)}))" for path in opened]
    rules += [f"(allow file-write* (subpath {_quoted(Path(p).resolve())}))" for p in write]
    # Moving through a private folder to reach an allowed one needs its names only.
    rules.append("(allow file-read-metadata)")
    rules.append(
        '(allow file-write* (literal "/dev/null") (literal "/dev/tty") (regex #"^/dev/fd/"))'
    )
    rules.append('(deny file-read* (regex #"/\\.[eE][nN][vV](rc|RC)?(\\.[^/]+)?$"))')
    rules.append('(allow file-read* (regex #"/\\.env\\.example$"))')
    if home is not None:
        rules.append(f"(allow file-read* (subpath {_quoted(home.resolve())}))")
    rules += ["(deny network*)", "(deny appleevent-send)", "(deny job-creation)"]
    rules += ["(deny signal)", "(allow signal (target same-sandbox))"]
    rules += [f'(allow network-outbound (remote ip "localhost:{int(port)}"))' for port in ports]
    if listen:
        rules.append('(allow network-bind (local ip "localhost:*"))')
        rules.append('(allow network-inbound (local ip "localhost:*"))')
    refused = [path for path in _EXECUTABLES if path not in run]
    rules.append(f"(deny process-exec {' '.join(f'(literal {_quoted(p)})' for p in refused)})")
    return "\n".join(rules)


def command(arguments: Sequence[str], rules: str) -> list[str]:
    if not available():
        raise ServiceError("This computer cannot isolate that program, so it was not run.")
    return ["/usr/bin/sandbox-exec", "-p", rules, *arguments]


def environment(home: Path, *, path: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Only what a build needs. Nothing is inherited, so nothing can leak by accident."""
    return {
        "HOME": str(home),
        "TMPDIR": str(home),
        "PATH": path,
        "LANG": "en_CA.UTF-8",
        "TERM": "dumb",
        "CI": "1",
        NESTED: "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        **(extra or {}),
    }
