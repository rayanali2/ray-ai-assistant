"""The MCP servers and skills already set up on this computer.

Names and descriptions only. How a server is started can contain keys, so nothing from
its command, address or environment is read out, beyond which program it runs.
"""

import json
import tomllib
from pathlib import Path
from typing import Any

MAX_SKILLS = 60

_SERVERS = (
    ("Claude Code", "~/.claude.json", "mcpServers"),
    ("Codex", "~/.codex/config.toml", "mcp_servers"),
    ("Antigravity", "~/.gemini/antigravity/mcp_config.json", "mcpServers"),
    ("Gemini CLI", "~/.gemini/settings.json", "mcpServers"),
    ("Claude", "~/Library/Application Support/Claude/claude_desktop_config.json", "mcpServers"),
)
_SKILLS = (
    ("Claude Code", "~/.claude/skills"),
    ("Claude Code", "~/.claude/plugins/cache"),
    ("Codex", "~/.codex/skills"),
    ("shared", "~/.agents/skills"),
)


def find(query: str = "", home: Path | None = None) -> dict[str, object]:
    words = query.lower().split()
    servers: dict[str, dict[str, Any]] = {}
    for app, file, key in _SERVERS:
        for name, runs in _configured(_at(file, home), key).items():
            servers.setdefault(name, {"name": name, "runs": runs, "in": []})["in"].append(app)
    skills: dict[str, dict[str, Any]] = {}
    for app, folder in _SKILLS:
        for name, description in _skills(_at(folder, home)):
            known = skills.setdefault(name, {"name": name, "about": description, "in": []})
            if app not in known["in"]:
                known["in"].append(app)

    def wanted(item: dict[str, Any]) -> bool:
        text = f"{item['name']} {item.get('about', '')}".lower()
        return all(word in text for word in words)

    chosen = [skill for skill in skills.values() if wanted(skill)]
    return {
        "servers": [server for server in servers.values() if wanted(server)],
        # Descriptions only when something in particular is looked for.
        "skills": chosen[:MAX_SKILLS] if words else sorted(skills),
        "skill_count": len(chosen),
    }


def _at(path: str, home: Path | None) -> Path:
    return Path(path.replace("~", str(home or Path.home()), 1))


def _configured(file: Path, key: str) -> dict[str, str]:
    try:
        text = file.read_text()
        config = tomllib.loads(text) if file.suffix == ".toml" else json.loads(text)
    except (OSError, ValueError):
        return {}
    servers = config.get(key) if isinstance(config, dict) else None
    if not isinstance(servers, dict):
        return {}
    return {
        name: Path(str(entry.get("command"))).name if entry.get("command") else "a web address"
        for name, entry in servers.items()
        if isinstance(entry, dict)
    }


def _skills(folder: Path) -> list[tuple[str, str]]:
    found = []
    for file in sorted(folder.rglob("SKILL.md")) if folder.is_dir() else []:
        if any(part == ".trash" for part in file.parts):
            continue
        try:
            head = file.read_text(errors="replace")[:3_000]
        except OSError:
            continue
        name, about = file.parent.name, ""
        for line in head.splitlines()[:30]:
            label, _, value = line.partition(":")
            if label == "name" and value.strip():
                name = value.strip().strip("\"'")
            elif label == "description":
                about = value.strip().strip("\"'>|")[:200]
        found.append((name, about))
    return found
