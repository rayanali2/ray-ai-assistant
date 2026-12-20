"""Plans, and work that FirstMate or Codevisor does."""

import asyncio
import json
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import Settings
from ray.core import engineering, plans
from ray.core.jobs import Handler, JobRunner, Outcome, Work
from ray.db.session import get_sessionmaker
from ray.integrations import inventory
from ray.integrations.codevisor import Codevisor, Status
from ray.integrations.firstmate import FirstMate
from ray.services import job_service, task_service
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

        async def wake(_: FirstMate, note: str) -> bool:
            self.woken.append(note)
            return self.can_wake

        self.can_wake = False  # a test must never type into a real tmux session
        patch.setattr(FirstMate, "wake", wake)
        self.open = False

        async def session_open(_: FirstMate) -> bool:
            return self.open

        patch.setattr(FirstMate, "session_open", session_open)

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
    runner.register("firstmate", Handler(engineering.follow_firstmate, engineering.stop_firstmate))
    return runner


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
    assert mate.lines("controlled") == [f"ray-{job.id.hex[:8]}-api exit"], "only its own"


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


async def test_an_idle_firstmate_is_woken_once_and_the_job_says_what_happened(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID, monkeypatch
) -> None:
    monkeypatch.setattr(engineering, "WAKE_POLLS", 2)
    mate.can_wake = True
    job = await handed(session, user_id)
    runner = following()
    runner.start(job.id)
    await runner.wait(job.id)
    after = await reread(job.id)
    assert len(mate.woken) == 1 and mate.woken[0] == after.external_id
    assert after.state == "needs_you" and "woken but has not read it" in after.activity
    assert after.evidence["woken"] is True


async def test_a_firstmate_that_cannot_be_woken_is_not_called_started(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await handed(session, user_id)
    runner = following()
    runner.start(job.id)
    await runner.wait(job.id)
    after = await reread(job.id)
    assert after.evidence["woken"] is False and after.state == "needs_you"
    assert after.activity.startswith("Saved for FirstMate")


@pytest.mark.parametrize(
    ("pane", "typed"),
    [("done\n\u276f \n", True), ("working\nesc to interrupt", False), ("no prompt here", False)],
)
async def test_wake_types_only_into_ray_own_idle_session(
    monkeypatch: pytest.MonkeyPatch, pane: str, typed: bool
) -> None:
    from ray.integrations import firstmate

    calls: list[tuple[str, ...]] = []

    async def fake(_: str, *arguments: str) -> str | None:
        calls.append(arguments)
        return pane

    monkeypatch.setattr(firstmate, "_tmux", fake)
    monkeypatch.setattr(firstmate.shutil, "which", lambda _: "tmux")
    assert await FirstMate(Path("/x"), Path("/x")).wake("n1") is typed
    assert all(a[a.index("-t") + 1] == "ray-firstmate" for a in calls if "-t" in a)
    assert any(a[0] == "send-keys" for a in calls) is typed


async def test_an_open_idle_firstmate_is_given_work_not_started_again(
    mate: Mate, session: AsyncSession, user_id: uuid.UUID
) -> None:
    mate.open = True
    ctx = ToolContext(session=session, user_id=user_id)
    status = await get_manager().invoke(ctx, "engineering.status", {})
    assert status.data["firstmate"]["running"] is True
    assert "engineering.delegate" in status.data["firstmate"]["detail"]
    start = await get_manager().invoke(ctx, "engineering.start_firstmate", {})
    assert start.status == "failed" and "already open" in str(start.error)
