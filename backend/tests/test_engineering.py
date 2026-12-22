"""Plans, and work that FirstMate or Codevisor does."""

import asyncio
import json
import subprocess
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import Settings
from ray.core import engineering, plans, situation
from ray.core.jobs import Handler, JobRunner, Outcome, Work
from ray.core.work import keep_private
from ray.db.session import get_sessionmaker
from ray.domain.enums import MessageRole
from ray.integrations import inventory
from ray.integrations.codevisor import Codevisor, Status
from ray.integrations.firstmate import FirstMate, read_screen
from ray.services import conversation_service, job_service, space_service, task_service
from ray.services.errors import ServiceError
from ray.tools import work_tools
from ray.tools.manager import ToolContext, get_manager


class Mate:
    """A FirstMate folder whose commands answer from files a test writes."""

    def __init__(self, root: Path, patch: pytest.MonkeyPatch) -> None:
        self.root = root
        (root / "bin").mkdir(parents=True)
        self.tell(ready=False)
        self.tasks()
        self._script(
            "fm-inbox.sh",
            """case "$1" in
ready) cat "$FM_HOME/ready" ;;
receipts) cat "$FM_HOME/receipts" ;;
note) cat > /dev/null; echo "$3" >> "$FM_HOME/asked"
  echo "{\\"id\\": \\"note-$3\\"}"; exit 3 ;;
esac""",
        )
        self._script("fm-fleet-snapshot.sh", 'cat "$FM_HOME/fleet"')
        self._script("fm-control.sh", 'echo "$1 $2" >> "$FM_HOME/controlled"')
        patch.setattr(engineering, "FirstMate", lambda: FirstMate(root, root))
        patch.setattr("ray.tools.work_tools.FirstMate", lambda: FirstMate(root, root))
        patch.setattr(engineering, "WATCH_SECONDS", 0.02)
        self.woken: list[str] = []

        async def wake(_: FirstMate, note: str, about: str = "") -> bool:
            self.woken.append(note)
            return self.can_wake

        self.can_wake = False  # a test must never type into a real tmux session
        patch.setattr(FirstMate, "wake", wake)
        self.at = "closed"

        async def session(_: FirstMate) -> str:
            return self.at

        patch.setattr(FirstMate, "session", session)

    def _script(self, name: str, body: str) -> None:
        path = self.root / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def tell(self, *, ready: bool, reply: str = "", note: str = "") -> None:
        (self.root / "ready").write_text(
            json.dumps({"schema": "fm-primary-ready.v1", "can_receive": ready})
        )
        (self.root / "receipts").write_text(
            json.dumps(
                {
                    "schema": "fm-inbox-receipts.v1",
                    "pending": [],
                    "handled": [{"id": note}] if note else [],
                    "replies": [{"id": note, "body": reply}] if reply else [],
                }
            )
        )

    def tasks(self, **states: str) -> None:
        rows = [
            {"id": name.replace("_", "-"), "current_state": {"state": state, "detail": state},
             "pr": {"url": f"https://example.com/{name}" if state == "done" else None}}
            for name, state in states.items()
        ]  # fmt: skip
        (self.root / "fleet").write_text(
            json.dumps({"schema": "fm-fleet-snapshot.v1", "tasks": rows})
        )

    def lines(self, name: str) -> list[str]:
        path = self.root / name
        return path.read_text().splitlines() if path.exists() else []


@pytest.fixture
def mate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mate:
    return Mate(tmp_path / "firstmate", monkeypatch)


async def handed(session: AsyncSession, user_id: uuid.UUID) -> Any:
    job, _ = await job_service.create(
        session,
        user_id,
        kind="firstmate",
        title="Add search",
        request="add search please",
        key=uuid.uuid4().hex,
        contract={"project": "demo", "task": "Add search"},
        external_system="firstmate",
    )
    return job


def following() -> JobRunner:
    runner = JobRunner()
    runner.register(
        "firstmate",
        Handler(engineering.follow_firstmate, engineering.stop_firstmate, engineering.see_it_stop),
    )
    return runner


async def until(true: Callable[[Any], bool], job_id: uuid.UUID) -> None:
    for _ in range(500):
        if true(await reread(job_id)):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it never came true")


async def reread(job_id: uuid.UUID) -> Any:
    async with get_sessionmaker()() as own:
        return await job_service.get(own, job_id)


async def test_firstmate_is_asked_once_and_followed_to_the_end(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await handed(session, user_id)
    runner = following()
    runner.start(job.id)
    await runner.wait(job.id)
    after = await reread(job.id)
    # Saved although FirstMate is not running, and said so rather than called started.
    assert (after.state, after.evidence["waiting_for"]) == ("needs_you", "firstmate")
    assert mate.lines("asked") == [f"ray-{job.id}"]

    name = f"ray_{job.id.hex[:8]}"
    mate.tell(ready=True, note=after.external_id, reply="Made two tasks.")
    mate.tasks(**{f"{name}_api": "done", f"{name}_ui": "done", "someone_else": "working"})
    restarted = following()
    await restarted.tick()
    await restarted.wait(job.id)
    after = await reread(job.id)
    assert (after.state, after.result) == ("done", "Made two tasks.")
    assert len(after.evidence["pull_requests"]) == 2
    assert [task["id"] for task in after.evidence["tasks"]] == [
        f"ray-{job.id.hex[:8]}-api", f"ray-{job.id.hex[:8]}-ui",
    ]  # fmt: skip
    assert mate.lines("asked") == [f"ray-{job.id}"], "a restart must not ask twice"


async def test_stopping_ray_leaves_firstmates_work_alone_and_cancelling_stops_it(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await handed(session, user_id)
    mate.tell(ready=True)
    mate.tasks(**{f"ray_{job.id.hex[:8]}_api": "working", "someone_else": "working"})
    runner = following()
    runner.start(job.id)
    while not (await reread(job.id)).external_id:
        pass
    await runner.drain()
    assert (await reread(job.id)).state == "queued"
    assert mate.lines("controlled") == []

    again = following()
    await again.tick()
    await again.act(user_id, job.id, "cancel")
    assert (await reread(job.id)).state == "cancelled"
    assert set(mate.lines("controlled")) == {f"ray-{job.id.hex[:8]}-api exit"}, "only its own"


async def test_a_worker_opened_after_the_cancel_is_stopped_too(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await handed(session, user_id)
    mate.at = "busy"
    runner = following()
    runner.start(job.id)
    while not (await reread(job.id)).external_id:
        pass
    await runner.act(user_id, job.id, "cancel")
    after = await reread(job.id)
    assert after.state == "cancelled" and mate.lines("controlled") == []
    assert "has not confirmed it yet" in job_service.standing(after)
    await runner.drain()

    # FirstMate was reading the request meanwhile. Ray restarted, and still sees to it.
    mate.tasks(**{f"ray_{job.id.hex[:8]}_api": "working"})
    again = following()
    await again.tick()
    await until(lambda job: "still stopping" in job_service.standing(job), job.id)
    assert mate.lines("controlled")
    mate.tasks()
    mate.tell(ready=True, note=after.evidence["stopping"]["note"])
    await until(lambda job: "stopping" not in job.evidence, job.id)
    assert job_service.standing(await reread(job.id)).startswith("Cancelled.")


# -- plans ----------------------------------------------------------------------------


def plan(**changes: Any) -> dict[str, object]:
    tasks = [
        {"key": "api", "title": "Write the API", "owner": "firstmate", "project": "demo"},
        {"key": "ui", "title": "Write the page", "owner": "firstmate", "project": "demo",
         "depends_on": ["api"]},
        {"key": "name", "title": "Choose a name", "owner": "you"},
    ]  # fmt: skip
    return {"title": "Launch the thing", "goals": ["Ship it"], "tasks": tasks, **changes}


async def kept(session: AsyncSession, user_id: uuid.UUID, **changes: Any) -> dict[str, Any]:
    return await plans.save(
        session, user_id, plans.parse(plan(**changes)), request="so I was thinking…",
        conversation_id=None, workspace_id=None,
    )  # fmt: skip


async def test_saving_a_plan_starts_nothing_and_keeps_the_words(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    saved = await kept(session, user_id)
    job = await reread(uuid.UUID(saved["plan"]))
    assert (job.state, job.request) == ("needs_you", "so I was thinking…")
    assert await job_service.children(session, job.id) == []
    assert await task_service.list_tasks(session, user_id) == []
    with pytest.raises(ServiceError, match="not been approved"):
        await JobRunner().act(user_id, job.id, "resume")


async def test_your_own_tasks_keep_the_deadline_you_gave(
    session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plans, "get_settings", lambda: Settings(user_timezone="America/Toronto"))
    tasks = [
        {"key": "essay", "title": "Write the essay", "due": "2026-12-25T15:00:00"},
        {"key": "gift", "title": "Buy a gift", "due": ""},
    ]
    saved = await kept(session, user_id, tasks=tasks)
    await plans.start(session, user_id, uuid.UUID(saved["plan"]))
    due = {task.title: task.deadline for task in await task_service.list_tasks(session, user_id)}
    assert due == {
        "Write the essay": datetime(2026, 12, 25, 20, tzinfo=UTC),
        "Buy a gift": None,
    }


def test_a_date_the_person_gave_is_not_dropped() -> None:
    said = "I must renew my passport by January 15 and buy shoes"
    task = {"key": "passport", "title": "Renew passport"}
    assert plans.lost_date(plans.parse(plan(tasks=[task])), said) == "by January 15"
    dated = {**task, "due": "2027-01-15T23:59:00"}
    assert plans.lost_date(plans.parse(plan(tasks=[dated])), said) == ""
    worded = {**task, "detail": "Must be done by January 15."}
    assert plans.lost_date(plans.parse(plan(tasks=[worded])), said) == ""
    assert plans.lost_date(plans.parse(plan()), "let's plan on it, maybe later") == ""


async def test_a_correction_is_a_new_version_of_the_same_plan(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    saved = await kept(session, user_id)
    changed = await plans.save(
        session, user_id, plans.parse(plan(constraints=["No new services"])),
        request="no new services though", conversation_id=None, workspace_id=None,
        replaces=saved["plan"],
    )  # fmt: skip
    job = await reread(uuid.UUID(saved["plan"]))
    assert (changed["plan"], changed["version"]) == (saved["plan"], 2)
    assert job.contract["constraints"] == ["No new services"]
    assert job.evidence["versions"][0]["version"] == 1


def test_a_plan_that_could_never_finish_is_refused() -> None:
    broken = plan()
    broken["tasks"][0]["depends_on"] = ["ui"]  # type: ignore[index]
    with pytest.raises(ServiceError, match="wait for each other"):
        plans.parse(broken)


def test_a_link_to_a_task_that_is_not_in_the_plan_is_dropped_not_fatal() -> None:
    stray = plan()
    stray["tasks"][0]["depends_on"] = ["nothing"]  # type: ignore[index]
    assert plans.parse(stray).tasks[0].depends_on == []


async def test_starting_a_plan_twice_makes_its_tasks_once(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    saved = await kept(session, user_id)
    plan_id = uuid.UUID(saved["plan"])
    first = await plans.start(session, user_id, plan_id)
    assert (await plans.start(session, user_id, plan_id))["started"] == first["started"]
    (child,) = await job_service.children(session, plan_id)
    assert child.kind == "firstmate" and child.contract["keys"] == ["api", "ui"]
    assert [task.title for task in await task_service.list_tasks(session, user_id)] == [
        "Choose a name"
    ]


async def test_each_task_starts_when_those_before_it_are_done(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    parent, _ = await job_service.create(
        session, user_id, kind="plan", title="P", request="p", key="p", contract={"started": {}}
    )
    for key, after in (("a", []), ("b", []), ("c", ["a", "b"])):
        await job_service.create(
            session, user_id, kind="project", title=key, request="", key=key,
            parent_id=parent.id, contract={"key": key, "depends_on": after, "project": "demo"},
        )  # fmt: skip
    order: list[str] = []

    async def work(work: Work) -> Outcome:
        order.append(work.title)
        if work.title == "c":
            assert sorted(work.evidence["after"]) == ["commit-a", "commit-b"]
        return Outcome("done", "ok", evidence={"commit": f"commit-{work.title}"})

    runner = JobRunner()
    runner.register("project", Handler(work))
    runner.register("plan", Handler(lambda job: plans.carry_out(job, runner)))
    runner.start(parent.id)
    await runner.wait(parent.id)
    assert (await reread(parent.id)).state == "done"
    assert sorted(order[:2]) == ["a", "b"] and order[2:] == ["c"]


# -- the tools ------------------------------------------------------------------------


async def test_a_plan_changed_after_it_was_shown_does_not_start(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    saved = await kept(session, user_id)
    context = ToolContext(session=session, user_id=user_id, request="do it")
    shown = await get_manager().invoke(context, "plans.start", {"plan": saved["plan"]})
    assert shown.status == "pending_approval" and shown.invocation_id
    assert "Write the API (FirstMate, in demo)" in str(shown.data["summary"])
    await plans.save(
        session, user_id, plans.parse(plan(title="Launch another thing")), request="",
        conversation_id=None, workspace_id=None, replaces=saved["plan"],
    )  # fmt: skip
    result = await get_manager().execute_approved(session, user_id, shown.invocation_id)
    assert result and not result.ok and "changed after this was shown" in result.error


async def test_work_is_not_offered_to_a_firstmate_that_is_not_there(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    asked = await get_manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "engineering.delegate",
        {"title": "x", "project": "demo", "task": "y"},
    )
    assert (asked.status, asked.error) == ("failed", "FirstMate is not set up.")


def test_the_inventory_gives_names_and_never_how_a_server_is_started(tmp_path: Path) -> None:
    (tmp_path / ".claude.json").write_text(
        json.dumps({"mcpServers": {"notes": {"command": "/usr/bin/npx", "args": ["--key", "s3cret"],
                                              "env": {"TOKEN": "s3cret"}}}})
    )  # fmt: skip
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex/config.toml").write_text('[mcp_servers.notes]\nurl = "https://s3cret"\n')
    skill = tmp_path / ".claude/skills/review"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: review\ndescription: Reads a diff\n---\n")
    found = inventory.find(home=tmp_path)
    assert found["servers"] == [{"name": "notes", "runs": "npx", "in": ["Claude Code", "Codex"]}]
    assert found["skills"] == ["review"]
    assert "s3cret" not in json.dumps(found)
    assert "Reads a diff" in json.dumps(inventory.find("diff", tmp_path))


async def test_firstmate_opens_with_the_permissions_its_home_says(tmp_path) -> None:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    mate = FirstMate(tmp_path, home)
    assert "--permission-mode" not in mate._claude("", "")
    (home / "config" / "claude-permission-mode").write_text("bypass\n")
    assert not any("permission" in part for part in mate._claude("sonnet", "medium"))
    (home / "config" / "claude-permission-mode").write_text("auto\n")
    command = mate._claude("sonnet", "medium")
    assert command[:7] == [
        "claude", "--permission-mode", "auto", "--model", "sonnet", "--effort", "medium",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("said", "harness"),
    [
        ("Have Codevisor fix quote-box, using Grok", "grok-build"),
        ("Have Codevisor fix quote-box", "codex"),
    ],
)
async def test_codevisor_is_told_which_agent(
    session: AsyncSession, user_id: uuid.UUID, monkeypatch, said: str, harness: str
) -> None:
    async def running(_: Codevisor) -> Status:
        return Status(True, True, "Codevisor is running.")

    monkeypatch.setattr(Codevisor, "status", running)
    ctx = ToolContext(session=session, user_id=user_id, request=said)
    shown = await work_tools._prepare_delegate(
        ctx,
        {"to": "codevisor", "title": "t", "project": "quote-box", "task": "x", "agent": "Grok"},
    )
    assert shown["harness"] == harness


def _git_repo(path: Path, remote: str) -> None:
    for step in (["init", "-q"], ["remote", "add", "origin", remote]):
        subprocess.run(["git", "-C", str(path), *step], check=True)


async def test_firstmate_is_given_the_projects_folder_and_remote(
    mate: Mate, tmp_path: Path, session: AsyncSession, user_id: uuid.UUID, monkeypatch
) -> None:
    repo = tmp_path / "repos" / "demo"
    repo.mkdir(parents=True)
    await asyncio.to_thread(_git_repo, repo, "https://example.com/demo.git")
    monkeypatch.setattr(
        "ray.services.workspace_service.projects", lambda settings=None: {"demo": repo}
    )
    mate.tell(ready=True)
    ctx = ToolContext(session=session, user_id=user_id, request="inspect demo, two workers")
    shown = await work_tools._prepare_delegate(
        ctx,
        {"to": "firstmate", "title": "Look", "project": "demo", "task": "Two workers, read only"},
    )
    assert shown["project_path"] == str(repo.resolve())
    assert shown["remote"] == "https://example.com/demo.git"
    job, _ = await job_service.create(
        session, user_id, kind="firstmate", title="Look", request="inspect demo", key="k1",
        contract={k: shown[k] for k in ("project", "project_path", "remote", "task")},
        external_system="firstmate",
    )  # fmt: skip
    brief = engineering.firstmate_brief(Work(job, False))
    assert str(repo.resolve()) in brief and "https://example.com/demo.git" in brief
    assert "Two workers, read only" in brief and "Do not ask for the location" in brief


def test_what_a_worker_reported_is_read_for_this_job_only_and_scrubbed(mate: Mate) -> None:
    rows = [
        {"seq": 1, "task": "ray-aaaa1111-a", "summary": "Fix x in a.py. api_key: abcdef123456"},
        {"seq": 2, "task": "ray-bbbb2222-a", "summary": "Someone else's work"},
        {"seq": 3, "task": "ray-aaaa1111-b", "summary": ""},
    ]
    state = mate.root / "state"
    state.mkdir()
    (state / "branch-outcomes.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\nnot json\n"
    )
    found = FirstMate(mate.root, mate.root)._outcomes("ray-aaaa1111")
    assert list(found) == ["ray-aaaa1111-a"]
    assert "abcdef123456" not in found["ray-aaaa1111-a"] and "Fix x" in found["ray-aaaa1111-a"]


async def test_the_findings_of_finished_workers_reach_the_result(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await handed(session, user_id)
    name = f"ray-{job.id.hex[:8]}"
    (mate.root / "state").mkdir()
    (mate.root / "state" / "branch-outcomes.jsonl").write_text(
        "".join(json.dumps({"task": f"{name}-{k}", "summary": f"Improve {k}"}) + "\n" for k in "ab")
    )
    mate.tell(ready=True, note="n1", reply="Made two scouts.")
    mate.tasks()  # the workers have gone from the fleet
    work = Work(job, False)
    work.external_id = "n1"
    done = await engineering.follow_firstmate(work)
    assert done.state == "done"
    assert "Improve a" in done.result and "Improve b" in done.result
    assert "Made two scouts." in done.result


# -- how far outside work really is ---------------------------------------------------


async def finished(runner: JobRunner, job_id: uuid.UUID) -> Any:
    runner.start(job_id)
    await runner.wait(job_id)
    return await reread(job_id)


async def test_an_idle_firstmate_is_reminded_and_then_a_person_is_asked(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engineering, "WAKE_GAP", 0)
    mate.at, mate.can_wake = "idle", True
    job = await handed(session, user_id)
    after = await finished(following(), job.id)
    assert mate.woken == [after.external_id] * engineering.WAKES
    assert after.state == "needs_you" and "did nothing with it" in after.activity
    assert job_service.stage(after) != "working"


@pytest.mark.parametrize(
    ("at", "says"),
    [("closed", "not open"), ("trust", "may work in a folder"), ("asking", "has a question")],
)
async def test_a_firstmate_that_cannot_get_to_it_is_not_called_started(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID, at: str, says: str
) -> None:
    mate.at = at
    job = await handed(session, user_id)
    after = await finished(following(), job.id)
    assert after.state == "needs_you" and says in after.activity and mate.woken == []
    assert job_service.stage(after) not in ("working", "acknowledged")
    async with get_sessionmaker()() as own:
        assert job.id in [getattr(j, "id", j) for j in await job_service.due(own)]


async def test_a_busy_firstmate_gets_it_when_it_is_free_and_only_once(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    async def seen(what: Callable[[Any], bool]) -> Any:
        for _ in range(1500):
            if what(now := await reread(job.id)):
                return now
            await asyncio.sleep(0.01)
        raise TimeoutError

    mate.at, mate.can_wake = "busy", True
    job = await handed(session, user_id)
    runner = following()
    runner.start(job.id)
    now = await seen(lambda j: "busy" in j.activity)
    assert (job_service.stage(now), mate.woken) == ("submitted", [])
    mate.at = "idle"
    await seen(lambda _: bool(mate.woken))
    name = f"ray_{job.id.hex[:8]}"
    mate.at = "busy"
    mate.tasks(**{f"{name}_api": "working", f"{name}_ui": "parked"})
    now = await seen(lambda j: job_service.stage(j) == "working")
    assert "api" in job_service.standing(now)
    mate.tell(ready=True, note=now.external_id, reply="Both done.")
    mate.tasks(**{f"{name}_api": "done", f"{name}_ui": "done"})
    await runner.wait(job.id)
    after = await reread(job.id)
    assert (job_service.stage(after), len(mate.woken)) == ("done", 1)


async def test_a_closed_firstmate_is_opened_once_when_that_was_approved(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[dict[str, str]] = []

    async def start(_: FirstMate, **chosen: str) -> None:
        opened.append(chosen)

    monkeypatch.setattr(FirstMate, "start", start)
    job = await handed(session, user_id)
    how = {"provider": "claude_cli", "model": "opus", "effort": "low"}
    await job_service.note(session, job.id, contract={**job.contract, "open": how})
    after = await finished(following(), job.id)
    assert opened == [how] and "not open" in after.activity
    await finished(following(), job.id)
    assert opened == [how], "a FirstMate that was closed again stays closed"


@pytest.mark.parametrize(
    ("screen", "at"),
    [
        ("done\n\u276f\xa0\x1b[2mRead your inbox\x1b[0m\n", "idle"),
        ("done\n\u276f \n", "idle"),
        ("done\n\x1b[39m\u276f\xa0fix the\n", "typing"),
        ("\u276f \nthinking (esc to interrupt)", "busy"),
        ("Do you trust the files in this folder?\n \u276f 1. Yes", "trust"),
        (
            "Is this a directory you created or one\n you trust?\n \u276f No, exit\n   Yes, add it",
            "trust",
        ),
        ("Do you want to proceed?\n \u276f 1. Yes\n   2. No", "asking"),
        ("no prompt here", "unclear"),
    ],
)
def test_what_firstmate_does_is_read_from_its_screen(screen: str, at: str) -> None:
    assert read_screen(screen) == at


@pytest.mark.parametrize(
    ("before", "after", "woken"),
    [
        ("\u276f \n", "\u276f \nesc to interrupt", True),
        ("\u276f \n", "\u276f \n", False),
        ("\u276f words\n", "", False),
        ("esc to interrupt", "", False),
    ],
)
async def test_wake_counts_only_if_the_session_begins_a_turn(
    monkeypatch: pytest.MonkeyPatch, before: str, after: str, woken: bool
) -> None:
    from ray.integrations import firstmate

    calls: list[tuple[str, ...]] = []

    async def fake(_: str, *arguments: str) -> str | None:
        calls.append(arguments)
        return after if any(call[0] == "send-keys" for call in calls) else before

    monkeypatch.setattr(firstmate, "_tmux", fake)
    monkeypatch.setattr(firstmate, "WAKE_WAIT", 0)
    monkeypatch.setattr(firstmate.shutil, "which", lambda _: "tmux")
    assert await FirstMate(Path("/x"), Path("/x")).wake("n1") is woken
    assert all(a[a.index("-t") + 1] == "=ray-firstmate:" for a in calls if "-t" in a)
    assert any(a[0] == "send-keys" for a in calls) is (before == "\u276f \n")


async def test_an_open_window_is_not_a_running_worker(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    mate.at = "idle"
    ctx = ToolContext(session=session, user_id=user_id)
    status = (await get_manager().invoke(ctx, "engineering.status", {})).data["firstmate"]
    assert status["session"] == "idle" and status["workers_running"] == []
    assert "not working on anything" in status["detail"] and "running" not in status
    start = await get_manager().invoke(ctx, "engineering.start_firstmate", {})
    assert start.status == "failed" and "does not need starting" in str(start.error)


# -- what "it" means ------------------------------------------------------------------


async def test_it_means_the_work_of_this_conversation(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    talks = [
        await conversation_service.get_or_create(session, user_id, None, first_message=words)
        for words in ("Look at the menu", "Something else")
    ]
    for talk, title in zip(talks, ("Fix the menu", "Newer work elsewhere"), strict=True):
        for kind, name in (("firstmate", title), ("plan", f"Plan: {title}")):
            await job_service.create(
                session, user_id, kind=kind, title=name, request=name, key=name,
                conversation_id=talk.id,
                external_system="firstmate" if kind == "firstmate" else "",
            )  # fmt: skip
    where = job_service.Here(talks[0].id)
    for words in ("", "it", "they", "that job", "the agents"):
        assert (await job_service.find(session, user_id, words, here=where)).title == "Fix the menu"
    for words in ("", "it", "the plan", "that plan", "the previous plan"):
        found = await job_service.find_plan(session, user_id, words, where)
        assert found.title == "Plan: Fix the menu"
    named = await job_service.find(session, user_id, "newer elsewhere", here=where)
    assert named.title == "Newer work elsewhere"


async def test_another_workspaces_plan_is_not_taken_for_this_one(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    one, other = (await space_service.listed(session, user_id))[:2]
    await job_service.create(
        session, user_id, kind="plan", title="Essay plan", request="", key="e",
        workspace_id=one.id,
    )  # fmt: skip
    with pytest.raises(ServiceError):
        await job_service.find_plan(
            session, user_id, "the plan", job_service.Here(uuid.uuid4(), other.id)
        )


async def test_the_same_work_is_not_asked_for_twice(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def place(_: str) -> dict[str, str]:
        return {"project": "demo", "path": "/demo", "remote": ""}

    monkeypatch.setattr(work_tools, "_project_place", place)
    ctx = ToolContext(session=session, user_id=user_id, request="have FirstMate look at demo")
    call = {"title": "Look at demo", "project": "demo", "task": "Look at it"}
    first = await get_manager().invoke(ctx, "engineering.delegate", call)
    assert first.status == "pending_approval"
    again = await get_manager().invoke(ctx, "engineering.delegate", call)
    assert again.status == "failed" and "already waiting" in str(again.error)


async def test_several_changes_to_a_plan_are_one_new_version(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    ctx = ToolContext(session=session, user_id=user_id)
    tasks = [
        {"key": "a", "title": "Write the code", "owner": "you"},
        {"key": "b", "title": "Tidy the desk", "owner": "you"},
        {"key": "c", "title": "Call the bank", "owner": "you"},
    ]
    saved = await get_manager().invoke(ctx, "plans.save", {"title": "Break", "tasks": tasks})
    assert saved.ok, saved.error
    result = await get_manager().invoke(
        ctx,
        "plans.revise",
        {
            "plan": saved.data["plan"],
            "changes": [
                {"task": "a", "due": "2027-01-04", "priority": "high"},
                {"task": "desk", "remove": True},
            ],
            "add": [{"key": "d", "title": "Book the dentist", "owner": "you"}],
        },
    )
    assert result.ok, result.error
    assert (result.data["plan"], result.data["version"]) == (saved.data["plan"], 2)
    after = {t["key"]: t for t in result.data["tasks"]}
    assert list(after) == ["a", "c", "d"] and after["a"]["priority"] == "high"
    assert after["a"]["due"].startswith("2027-01-04")


async def test_what_a_worker_is_told_comes_from_this_conversation(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    talk = await conversation_service.get_or_create(session, user_id, None, first_message="x")
    await conversation_service.add_message(
        session, talk.id, role=MessageRole.USER, content="The menu must stay green"
    )
    await session.commit()
    job, _ = await job_service.create(
        session, user_id, kind="project", title="Look at menus", request="", key="m",
        conversation_id=talk.id,
    )  # fmt: skip
    await job_service.settle(session, job.id, "done", result="Two menus overlap.")
    where = job_service.Here(talk.id)
    context, used = await situation.for_worker(session, user_id, where, "Fix the menu")
    assert "The menu must stay green" in context and "Two menus overlap." in context
    assert used[0] == "this conversation"
    shown = await situation.facts(session, user_id, where)
    assert "DONE" in shown and "Two menus overlap." in shown
    other = await situation.facts(session, user_id, job_service.Here(uuid.uuid4()))
    assert "Two menus overlap." not in other
    # One worker of two has reported. That can be reviewed before the other ends.
    later, _ = await job_service.create(
        session, user_id, kind="firstmate", title="Look again", request="", key="l",
        conversation_id=talk.id, external_system="firstmate",
    )  # fmt: skip
    await job_service.note(session, later.id, evidence={"reports": {"a": "The menu is too deep."}})
    context, _ = await situation.for_worker(session, user_id, where, "Review what they found")
    assert "The menu is too deep." in context and "Two menus overlap." in context
    assert "so far" in await situation.facts(session, user_id, where)


async def test_a_worker_at_a_question_is_not_called_working(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FirstMate calls a worker busy as soon as its window opens."""
    from ray.integrations import firstmate

    screens = {
        "a": "Is this one you created or one\n you trust?",
        "b": "\u2022 Explored\n  \u2514 Reading menu.py\n\u2022 Working (3s, esc to interrupt)",
    }

    async def fake(_: str, *arguments: str) -> str | None:
        return screens[arguments[-1][-1]]

    monkeypatch.setattr(firstmate, "_tmux", fake)
    monkeypatch.setattr(firstmate.shutil, "which", lambda _: "tmux")
    job = await handed(session, user_id)
    name = f"ray-{job.id.hex[:8]}"

    def fleet(*which: str) -> None:
        rows = [
            {"id": f"{name}-{k}", "harness": "claude" if k == "a" else "codex",
             "endpoint": {"target": f"s:fm-{k}"},
             "current_state": {"state": "working" if k == "a" else "unknown"}}
            for k in which
        ]  # fmt: skip
        (mate.root / "fleet").write_text(
            json.dumps({"schema": "fm-fleet-snapshot.v1", "tasks": rows})
        )

    fleet("a")
    after = await finished(following(), job.id)
    assert after.state == "needs_you" and job_service.stage(after) == "waiting"
    assert "may use a folder" in job_service.standing(after)
    fleet("a", "b")
    await engineering.look(job.id)
    after = await reread(job.id)
    said = job_service.standing(after)
    assert job_service.stage(after) == "working" and said.startswith("1 worker running: b")
    assert "Explored: Reading menu.py" in said and "a asks whether" in said
    # It answered on its screen and stands at its prompt. Nobody works, whoever says so.
    screens["b"] = "\u2022 Could not write the report\n\u203a Ask Codex to do anything"
    fleet("b")
    await engineering.look(job.id)
    after = await reread(job.id)
    assert job_service.stage(after) == "acknowledged"
    assert "b stopped. It says: Could not write the report" in job_service.standing(after)


async def test_firstmate_is_told_more_about_the_same_work_not_asked_again(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    acted: list[str] = []

    async def act(_: JobRunner, _user: uuid.UUID, job_id: uuid.UUID, action: str) -> None:
        acted.append(f"{action} {job_id}")

    monkeypatch.setattr(JobRunner, "act", act)
    mate.at, mate.can_wake = "idle", True
    job = await handed(session, user_id)
    await job_service.settle(session, job.id, "needs_you", activity="Stuck")
    for words, status in (
        ("Tell FirstMate to use Codex instead", "executed"),
        ("Read my latest email", "pending_approval"),
        ("Don't tell FirstMate anything yet. What did it ask?", "pending_approval"),
        ("What is this?\n> please have them use Codex", "pending_approval"),
    ):
        result = await get_manager().invoke(
            ToolContext(session=session, user_id=user_id, request=words),
            "jobs.reply",
            {"message": "Use Codex for both", "told": True},
        )
        assert result.status == status, result.error
    [asked] = mate.lines("asked")
    assert asked.startswith(f"ray-{job.id}-say-") and len(mate.woken) == 1
    assert acted == [f"resume {job.id}"]


# -- found in review ------------------------------------------------------------------


async def test_whoever_follows_work_stops_before_its_workers_are_stopped(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    """Otherwise it sees them stop, and has FirstMate send them on."""
    happened: list[str] = []

    async def follow(_: Any) -> Any:
        try:
            await asyncio.sleep(60)
        finally:
            happened.append("follower ended")

    async def stop(_: uuid.UUID, action: str) -> None:
        happened.append(action)
        if len(happened) < 3:
            raise ServiceError("no answer")

    job = await handed(session, user_id)
    runner = JobRunner()
    runner.register("firstmate", Handler(follow, stop))
    runner.start(job.id)
    await until(lambda job: job.state == "running", job.id)
    with pytest.raises(ServiceError, match="no answer"):
        await runner.act(user_id, job.id, "cancel")
    # It was not stopped, so it is not called stopped, and somebody watches it again.
    await until(lambda job: job.state == "running", job.id)
    await runner.act(user_id, job.id, "cancel")
    assert happened == ["follower ended", "cancel", "follower ended", "cancel"]
    assert (await reread(job.id)).state == "cancelled"


async def test_firstmate_not_answering_does_not_fail_the_work(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await handed(session, user_id)
    fleet = (mate.root / "fleet").read_text()
    (mate.root / "fleet").write_text("not json")
    runner = following()
    runner.start(job.id)
    await runner.wait(job.id)
    after = await reread(job.id)
    assert (after.state, after.evidence["waiting_for"]) == ("needs_you", "firstmate")
    assert "cannot see how it stands" in after.activity
    assert job.id in await job_service.due(session), "it is looked at again by itself"
    (mate.root / "fleet").write_text(fleet)


async def test_looking_never_undoes_a_cancel(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await handed(session, user_id)
    await job_service.note(session, job.id, external_id="n", evidence={"stopping": {"note": "x"}})
    await engineering.look(job.id)
    evidence = (await reread(job.id)).evidence
    assert evidence["stopping"] == {"note": "x"} and evidence["seen_at"]
    await job_service.settle(session, job.id, "cancelled")
    await job_service.observe(session, job.id, {"seen_at": "later"})
    assert (await reread(job.id)).evidence["seen_at"] != "later"


def test_a_worker_that_left_without_finishing_is_not_done() -> None:
    how = FirstMate._how
    assert how("The worker crashed and was removed.", False) == "failed"
    assert how("The cancelled count worker is stopped.", False) == "failed"
    assert how("Finished: 3 failed logins are now explained.", True) == "done"
    assert how("Opened the pull request.", False) == "done"


async def test_a_pause_ends_once_nobody_works(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    def worker(state: str) -> Any:
        return SimpleNamespace(tasks=[SimpleNamespace(id="a", state=state, detail="")])

    assert engineering._open(worker("working"), "interrupt") == ["a"]
    assert engineering._open(worker("paused"), "interrupt") == []
    assert engineering._open(worker("paused"), "exit") == ["a"]


async def test_two_pieces_of_work_in_one_message_are_two(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    words = "Fix the login bug and add dark mode in demo"

    async def open_work(title: str, before: datetime) -> Any:
        return await job_service.under_way(
            session, user_id, "firstmate", "demo", title, words, before
        )

    began = datetime.now(UTC)
    await job_service.create(
        session, user_id, kind="firstmate", title="Fix the login bug", request=words, key="1",
        contract={"project": "demo"}, external_system="firstmate",
    )  # fmt: skip
    assert await open_work("Add dark mode", began) is None
    assert await open_work("Fix the login bug", began) is not None
    assert await open_work("Repair login", datetime.now(UTC)) is not None, "sent a second time"


async def test_a_plan_that_was_put_away_cannot_be_started_or_changed(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    where = {"request": "", "conversation_id": None, "workspace_id": None}
    made = await plans.save(session, user_id, plans.parse(plan()), **where)
    key = str(made["plan"])
    await job_service.settle(session, uuid.UUID(key), "cancelled")
    with pytest.raises(ServiceError, match="put away"):
        await plans.start(session, user_id, uuid.UUID(key))
    with pytest.raises(ServiceError, match="put away"):
        await plans.approve(session, user_id, key)
    with pytest.raises(ServiceError, match="put away"):
        await plans.save(session, user_id, plans.parse(plan()), **where, replaces=key)


async def test_only_the_task_goes_to_a_project_that_others_read(
    session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def shared(name: str, path: str = "") -> bool:
        return name == "shared"

    monkeypatch.setattr("ray.core.work.mesh.shared", shared)
    for project, kept in (("shared", False), ("demo", True)):
        job, _ = await job_service.create(
            session, user_id, kind="firstmate", title="T", request="MY PRIVATE WORDS", key=project,
            contract={"project": project, "task": "Add search", "context": "MY NOTES"},
        )  # fmt: skip
        work = Work(job, False)
        await keep_private(work)
        brief = engineering.firstmate_brief(work)
        assert "Add search" in brief
        assert ("MY PRIVATE WORDS" in brief, "MY NOTES" in brief) == (kept, kept)
