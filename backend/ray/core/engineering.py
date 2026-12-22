"""Work that FirstMate or Codevisor does, followed from here.

They own it. Ray submits it once, under the job's own id, and afterwards only reads and
reports, so a restart of Ray changes nothing for them and cannot submit it twice.
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog

from ray.core.jobs import Outcome, Work
from ray.core.work import keep_private
from ray.db.session import get_sessionmaker
from ray.domain.work import FINISHED, JobAction
from ray.integrations.codevisor import Codevisor
from ray.integrations.firstmate import SESSION, FirstMate, Progress
from ray.services import job_service
from ray.services.errors import ServiceError

log = structlog.get_logger()

WATCH_SECONDS = 10
WAKES = 3
"""How often an idle FirstMate is reminded of one request before a person is asked to look."""
WAKE_GAP = 90
STOP_SECONDS = 1_800
MISSES = 5
"""How often in a row FirstMate may fail to answer before the owner is told."""
"""How long Ray makes sure that called-off work has really stopped."""
"""Seconds between reminders. Reading its inbox and starting workers takes a while."""
NOT_RUNNING = "firstmate"
"""In ``evidence.waiting_for``: the request is saved, and goes on by itself once
FirstMate runs."""


def prefix_for(job_id: uuid.UUID) -> str:
    return f"ray-{job_id.hex[:8]}"


def firstmate_brief(work: Work) -> str:
    """The note in FirstMate's inbox. Plain text, with the person's words kept whole."""
    contract = work.contract
    tasks = contract.get("tasks")
    parts = [f"Request from Ray: {work.title}"]
    if contract.get("project"):
        parts.append(f"Project: {contract['project']}")
    else:
        parts.append("This is a question for you. Answer it in your reply and start no worker.")
    if contract.get("project_path"):
        remote = contract.get("remote")
        parts.append(
            f"Where it is: {contract['project_path']} on this Mac, a git repository"
            + (f" with origin {remote}" if remote else " with no remote")
            + ". If it is not one of your registered projects yet, add it from there by your "
            "project-management procedure, as local-only unless you have a reason to choose "
            "otherwise, and then do this. Do not ask for the location: this is it. The owner "
            "approved this work in that one project, which includes registering it."
        )
    if contract.get("task"):
        parts.append(str(contract["task"]))
    if isinstance(tasks, list) and tasks:
        lines = []
        for task in tasks:
            after = ", ".join(task.get("depends_on") or [])
            lines.append(
                f"- {task['key']}: {task['title']}" + (f" (after {after})" if after else "")
            )
            if task.get("detail"):
                lines.append(f"  {task['detail']}")
        parts.append("The approved plan:\n" + "\n".join(lines))
    for key, title in (
        ("constraints", "Constraints"),
        ("acceptance", "It is done when"),
        ("context", "Background"),
    ):
        value = contract.get(key)
        if value:
            body = "\n".join(f"- {v}" for v in value) if isinstance(value, list) else str(value)
            parts.append(f"{title}:\n{body}")
    if contract.get("context"):
        parts.append(
            "The background is private to the owner. Use it to understand the task, and give each "
            "worker only what its part needs. None of it belongs in a commit, an issue or a pull "
            "request."
        )
    if work.request:
        parts.append(f"In the person's own words:\n{work.request}")
    parts.append(
        f"How Ray follows this: start every task id with {prefix_for(work.id)}- and end it with "
        "a word or two for its part, such as -planner. Reply to this note once, saying which "
        "tasks you made or, if it needs none, the answer. Use separate workers where parts are "
        "independent. Open pull requests only if the task asks for changes, never merge "
        "anything, and do not deploy or publish. Bring decisions back instead of guessing. The "
        "owner needs the same allowances for their own day, so give each worker the lightest model "
        "and effort that does its part well, and medium effort at most for reading and reviewing."
    )
    return "\n\n".join(parts)


def _record(evidence: dict[str, Any], progress: Progress) -> None:
    """Keep what FirstMate's own records show, and when they were read."""
    evidence["acknowledged"] = progress.acknowledged or bool(progress.tasks)
    evidence["seen_at"] = datetime.now(UTC).isoformat()
    evidence["said"] = progress.reply[:2_000]
    # What one worker found can be used while the others are still at it.
    evidence["reports"] = dict(progress.outcomes)
    evidence["tasks"] = [
        {
            "id": task.id, "state": task.state, "detail": task.detail, "by": task.harness,
            "branch": task.branch, "pull_request": task.pull_request, "about": task.about,
        }
        for task in progress.tasks
    ]  # fmt: skip


async def follow_firstmate(work: Work) -> Outcome:
    mate = FirstMate()
    note = work.external_id
    evidence = {k: v for k, v in work.evidence.items() if k != "waiting_for"}
    await keep_private(work)
    if not note:
        try:
            note = await mate.submit(f"ray-{work.id}", firstmate_brief(work))
        except ServiceError as exc:
            # It may have been saved all the same. The same id never makes a second note.
            return Outcome("needs_you", str(exc), evidence={**evidence, "waiting_for": NOT_RUNNING})
        await work.say("Saved in FirstMate's inbox", external_id=note)
    elif work.resuming and evidence.pop("paused", None):
        await mate.submit(
            f"ray-{work.id}-go-{uuid.uuid4().hex[:6]}",
            f"Go on with the tasks "
            f"that start with {prefix_for(work.id)}-. They were paused from Ray.",
        )
        evidence["wakes"] = 0
    missed = 0
    while True:
        try:
            progress = await mate.progress(note, prefix_for(work.id))
        except ServiceError as exc:
            # Its workers go on whether or not Ray can look, so this is not a failure of the work.
            missed += 1
            if missed >= MISSES:
                why = f"Ray cannot see how it stands: {exc}"
                return Outcome("needs_you", why, evidence={**evidence, "waiting_for": NOT_RUNNING})
            await asyncio.sleep(WATCH_SECONDS)
            continue
        missed = 0
        await _heard(work.id, evidence)
        _record(evidence, progress)
        ended = _ended(progress, evidence)
        if ended:
            planned = len(work.contract.get("tasks") or [])
            # A task that waits for another gets its worker only when that one has ended.
            if not (len(progress.tasks) < planned and await mate.session() == "busy"):
                return ended
        activity = _activity(progress)
        stuck = [task for task in progress.tasks if task.state == "needs_you"]
        if stuck and not any(task.state == "working" for task in progress.tasks):
            # Looked at again every minute, so it goes on by itself once that is answered.
            evidence["waiting_for"] = NOT_RUNNING
            who = "Its worker" if len(stuck) == 1 else f"{len(stuck)} workers"
            why = f"{who} cannot begin: {stuck[0].id} {stuck[0].detail}"
            return Outcome("needs_you", why, evidence=evidence)
        if not any(task.state == "working" for task in progress.tasks):
            reached = await _reach(mate, work, note, progress, evidence)
            if isinstance(reached, Outcome):
                return reached
            activity = reached or activity
        await work.say(activity, evidence=evidence)
        await asyncio.sleep(WATCH_SECONDS)


async def _heard(job_id: uuid.UUID, evidence: dict[str, Any]) -> None:
    """Take in that the person said something about this work since it was last looked at."""
    async with get_sessionmaker()() as session:
        now = (await job_service.get(session, job_id)).evidence
    if now.get("told_at") != evidence.get("told_at"):
        evidence |= {key: now.get(key) for key in ("told_at", "wakes", "woken_at")}


async def _reach(
    mate: FirstMate, work: Work, note: str, progress: Progress, evidence: dict[str, Any]
) -> str | Outcome:
    """No worker is running. See that FirstMate can get to the request, or say why not.

    The note is saved once. Everything here only opens or reminds the session, so nothing
    it does can make the same work twice.
    """
    at = await mate.session()

    def wait(why: str) -> Outcome:
        evidence["waiting_for"] = NOT_RUNNING
        return Outcome("needs_you", why, evidence=evidence)

    if at == "closed":
        if (await mate.ready()).receiving:
            return ""  # It runs in a window of its own and reads its inbox there.
        if work.contract.get("open") and not evidence.get("opened"):
            chosen = work.contract["open"]
            await mate.start(**{key: str(value) for key, value in chosen.items()})
            evidence["opened"] = datetime.now(UTC).isoformat()
            return "Opening FirstMate"
        return wait("FirstMate is not open. The request is saved. Say “start FirstMate”.")
    if at == "trust":
        return wait(
            f"FirstMate asks whether it may work in a folder. Answer it with: tmux attach -t "
            f"{SESSION}"
        )
    if at == "asking":
        return wait(
            f"FirstMate has a question on its screen. See it with: tmux attach -t {SESSION}"
        )
    if at == "typing":
        return "Someone is typing in FirstMate's window, so Ray is leaving it alone"
    if at != "idle":
        return (
            ""
            if progress.acknowledged
            else "FirstMate has been given it and is reading"
            if evidence.get("wakes")
            else "FirstMate is busy. This is saved in its inbox and comes next"
        )
    # Idle at its prompt, FirstMate does not look at its inbox until it has a turn.
    now = datetime.now(UTC)
    before = evidence.get("woken_at")
    if before and (now - datetime.fromisoformat(str(before))).total_seconds() < WAKE_GAP:
        return ""
    names = ", ".join(task.id for task in progress.tasks if task.state not in ("done", "failed"))
    if int(evidence.get("wakes") or 0) >= WAKES and names:
        return wait(
            f"{names} stopped before finishing, and FirstMate did not go on. See: tmux attach -t "
            f"{SESSION}"
        )
    if int(evidence.get("wakes") or 0) >= WAKES:
        return wait(
            f"FirstMate is open but did nothing with it after {WAKES} reminders. See its window "
            f"with: tmux attach -t {SESSION}"
        )
    evidence["wakes"] = int(evidence.get("wakes") or 0) + 1
    evidence["woken_at"] = now.isoformat()
    about = (
        f"{names} of Ray's request {note} stopped at the prompt with the task still open. Look at "
        "what each one says, get it finished or say what the owner must decide."
        if names
        else ""
    )
    if await mate.wake(note, about):
        if names:
            return f"{names} stopped, so Ray asked FirstMate to look at it"
        return "FirstMate was idle. Ray gave it the request and it is reading"
    return "FirstMate was idle and did not react to a reminder yet"


async def tell(job_id: uuid.UUID, words: str) -> None:
    """Pass on what the person says about work that FirstMate already has.

    It is a note about the same tasks, so nothing is asked for twice.
    """
    async with get_sessionmaker()() as session:
        job = await job_service.get(session, job_id)
        kind, ended = job.external_system, job.state in FINISHED
    if kind != "firstmate" or ended:
        raise ServiceError(
            "That work has ended. Ask for something new."
            if ended
            else "Only FirstMate can be told something while it works."
        )
    mate = FirstMate()
    note = await mate.submit(
        f"ray-{job_id}-say-{uuid.uuid4().hex[:6]}",
        f"About the tasks that start with {prefix_for(job_id)}-, the owner says:\n\n{words}\n\n"
        f"New workers for the same request keep that beginning, so that Ray can follow them.",
    )
    now = datetime.now(UTC).isoformat()
    heard: dict[str, Any] = {"told_at": now, "wakes": 0, "woken_at": None}
    if await mate.session() == "idle" and await mate.wake(note):
        heard.update(wakes=1, woken_at=now)
    async with get_sessionmaker()() as session:
        await job_service.observe(session, job_id, heard)


async def look(job_id: uuid.UUID) -> None:
    """Read how outside work stands this moment, for a person who is asking.

    Following it writes the same facts every few seconds. This is for the moments between.
    """
    async with get_sessionmaker()() as session:
        job = await job_service.get(session, job_id)
        kind, note, ended = job.external_system, job.external_id, job.state in FINISHED
    seen: dict[str, Any] = {}
    if ended or not note:
        return
    if kind == "firstmate":
        _record(seen, await FirstMate().progress(note, prefix_for(job_id)))
    elif kind == "codevisor":
        _record_agent(seen, note, await Codevisor().agent_status(note))
    async with get_sessionmaker()() as session:
        await job_service.observe(session, job_id, seen)


def _activity(progress: Progress) -> str:
    if not progress.tasks:
        return (
            "FirstMate has read it and is preparing"
            if progress.acknowledged
            else "Saved in FirstMate's inbox"
        )
    states: dict[str, int] = {}
    for task in progress.tasks:
        states[task.state] = states.get(task.state, 0) + 1
    counts = ", ".join(f"{count} {state}" for state, count in states.items())
    newest = next((t.detail for t in progress.tasks if t.state == "working" and t.detail), "")
    return f"FirstMate: {counts}" + (f". {newest}" if newest else "")


def _ended(progress: Progress, evidence: dict[str, Any]) -> Outcome | None:
    asks = [task for task in progress.tasks if task.needs_decision]
    if asks:
        return Outcome(
            "needs_you", f"{asks[0].id} needs your decision: {asks[0].detail}", evidence=evidence
        )
    if not progress.tasks:
        if progress.reply:
            return Outcome("done", "FirstMate answered", progress.reply, evidence)
        return None
    if any(task.state not in ("done", "failed") for task in progress.tasks):
        return None
    failed = [task.id for task in progress.tasks if task.state == "failed"]
    links = [task.pull_request for task in progress.tasks if task.pull_request]
    evidence["pull_requests"] = links
    summary = progress.reply or "\n".join(f"{t.id}: {t.detail}" for t in progress.tasks)
    if progress.outcomes:
        found = "\n".join(f"{name}: {said}" for name, said in progress.outcomes)
        summary = f"{summary}\n\nWhat the workers reported:\n{found}" if progress.reply else found
    if failed:
        return Outcome("needs_you", f"Failed: {', '.join(failed)}", summary, evidence)
    said = f"{len(links)} pull requests to review" if links else "Finished, with no pull request"
    return Outcome("done", said, summary, evidence)


async def stop_firstmate(job_id: uuid.UUID, action: JobAction) -> None:
    """Stop the workers this request started. Their worktrees and changes stay."""
    async with get_sessionmaker()() as session:
        job = await job_service.get(session, job_id)
        note, evidence = job.external_id, dict(job.evidence)
    if not note:
        return
    mate = FirstMate()
    progress = await mate.progress(note, prefix_for(job_id))
    verb = "interrupt" if action == "pause" else "exit"
    for task in _open(progress, verb):
        await mate.control(task, verb)
    word = "Pause" if action == "pause" else "Cancel"
    told = await mate.submit(
        f"ray-{job_id}-{action}-{uuid.uuid4().hex[:6]}",
        f"{word} the request in note {note}. Start no new task for it, and leave any "
        f"worktree of {prefix_for(job_id)} as it is.",
    )
    evidence.pop("waiting_for", None)
    evidence |= {
        "paused": action == "pause",
        "stopping": {"note": told, "verb": verb, "since": datetime.now(UTC).isoformat()},
    }
    async with get_sessionmaker()() as session:
        await job_service.note(session, job_id, evidence=evidence)


def _open(progress: Progress, verb: str) -> list[str]:
    """Workers with something left to stop. One whose window is gone has nothing, and one that is
    only interrupted keeps its window, so there it is enough that it no longer works."""
    if verb == "interrupt":
        return [task.id for task in progress.tasks if task.state == "working"]
    return [
        task.id
        for task in progress.tasks
        if task.state not in ("done", "failed") and "target gone" not in task.detail
    ]


async def see_it_stop(job_id: uuid.UUID) -> None:
    """Stay with a pause or cancel until it has taken effect.

    FirstMate may be in the middle of reading the request when it is called off, and open a
    worker afterwards. So this ends only when it has read the note and nothing runs.
    """
    mate = FirstMate()
    while True:
        async with get_sessionmaker()() as session:
            job = await job_service.get(session, job_id)
            evidence, note = dict(job.evidence), job.external_id
            stopping = evidence.get("stopping")
            if not stopping or job.state not in ("paused", "cancelled"):
                return  # Settled already, or it goes on again.
        progress = await mate.progress(note, prefix_for(job_id))
        called_off = await mate.progress(stopping["note"], prefix_for(job_id))
        live = _open(progress, str(stopping["verb"]))
        _record(evidence, progress)
        since = (datetime.now(UTC) - datetime.fromisoformat(stopping["since"])).total_seconds()
        at = await mate.session()
        if not live and (called_off.acknowledged or at == "closed"):
            evidence.pop("stopping")
        elif since > STOP_SECONDS:
            evidence["stopping"] = {**stopping, "gave_up": True}
        for task in live:
            await mate.control(task, str(stopping["verb"]))
        if at == "idle" and not called_off.acknowledged:
            await mate.wake(stopping["note"])
        async with get_sessionmaker()() as session:
            now = await job_service.get(session, job_id)
            if now.state in ("paused", "cancelled"):
                await job_service.note(session, job_id, evidence=evidence)
        if "stopping" not in evidence or evidence["stopping"].get("gave_up"):
            return
        await asyncio.sleep(WATCH_SECONDS)


def _record_agent(evidence: dict[str, Any], agent: str, status: dict[str, Any]) -> None:
    states = {"waitingForUser": "blocked", "errored": "failed", "idle": "done"}
    evidence["acknowledged"] = True
    evidence["seen_at"] = datetime.now(UTC).isoformat()
    evidence["tasks"] = [
        {
            "id": str(status.get("title") or "agent"),
            "state": states.get(str(status.get("state")), "working"),
            "detail": " ".join(str(status.get("lastReply") or "").split())[:200],
            "by": str(status.get("harness") or ""),
            "agent": agent,
        }
    ]


async def follow_codevisor(work: Work) -> Outcome:
    visor = Codevisor()
    agent = work.external_id
    evidence = dict(work.evidence)
    await keep_private(work)
    if not agent:
        agent = await visor.start_agent(
            title=work.title,
            prompt=firstmate_brief(work).partition("\n\nHow Ray follows this")[0]
            + "\n\nCommit to your branch, but do not push, merge or deploy.",
            project=str(work.contract.get("project")),
            harness=str(work.contract.get("harness") or ""),
            label=work.id.hex,
        )
        await work.say("Started in Codevisor", external_id=agent)
    while True:
        status = await visor.agent_status(agent)
        state = status.get("state")
        reply = str(status.get("lastReply") or status.get("reply") or "")
        _record_agent(evidence, agent, status)
        if state == "waitingForUser":
            asks = "Its agent has a question for you in Codevisor"
            return Outcome("needs_you", asks, reply, evidence)
        if state == "errored":
            stopped = "Its agent stopped with an error in Codevisor"
            return Outcome("failed", stopped, reply, evidence)
        if state == "idle":
            return Outcome("done", "Finished in Codevisor", reply, evidence)
        await work.say("Its agent is working in Codevisor", evidence=evidence)
        await asyncio.sleep(WATCH_SECONDS)


async def stop_codevisor(job_id: uuid.UUID, action: JobAction) -> None:
    async with get_sessionmaker()() as session:
        agent = (await job_service.get(session, job_id)).external_id
    if agent:
        await Codevisor().cancel(agent)
