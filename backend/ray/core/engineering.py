"""Work that FirstMate or Codevisor does, followed from here.

They own it. Ray submits it once, under the job's own id, and afterwards only reads and
reports, so a restart of Ray changes nothing for them and cannot submit it twice.
"""

import asyncio
import uuid
from typing import Any

import structlog

from ray.core.jobs import Outcome, Work
from ray.db.session import get_sessionmaker
from ray.domain.work import JobAction
from ray.integrations.codevisor import Codevisor
from ray.integrations.firstmate import FirstMate, Progress
from ray.services import job_service
from ray.services.errors import ServiceError

log = structlog.get_logger()

WATCH_SECONDS = 20
WAKE_POLLS = 9
"""How many looks to wait for a woken FirstMate to read the note."""
NOT_RUNNING = "firstmate"
"""In ``evidence.waiting_for``: the request is saved, and goes on by itself once
FirstMate runs."""


def prefix_for(job_id: uuid.UUID) -> str:
    return f"ray-{job_id.hex[:8]}"


def firstmate_brief(work: Work) -> str:
    """The note in FirstMate's inbox. Plain text, with the person's words kept whole."""
    contract = work.contract
    tasks = contract.get("tasks")
    parts = [f"Request from Ray: {work.title}", f"Project: {contract.get('project') or 'not set'}"]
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
    if work.request:
        parts.append(f"In the person's own words:\n{work.request}")
    parts.append(
        f"How Ray follows this: start every task id with {prefix_for(work.id)}- and reply to "
        "this note once, saying which tasks you made or, if it needs none, the answer. Use "
        "separate workers where parts are independent. Open pull requests only if the task asks "
        "for changes, never merge anything, and do not deploy or publish. Bring decisions back "
        "instead of guessing."
    )
    return "\n\n".join(parts)


async def follow_firstmate(work: Work) -> Outcome:
    mate = FirstMate()
    note = work.external_id
    evidence = {k: v for k, v in work.evidence.items() if k != "waiting_for"}
    if not note:
        note = await mate.submit(f"ray-{work.id}", firstmate_brief(work))
        await work.say("Saved in FirstMate's inbox", external_id=note)
    elif work.resuming and evidence.pop("paused", None):
        await mate.submit(
            f"ray-{work.id}-go-{uuid.uuid4().hex[:6]}",
            f"Go on with the tasks "
            f"that start with {prefix_for(work.id)}-. They were paused from Ray.",
        )
    last, waited = "", 0
    while True:
        progress = await mate.progress(note, prefix_for(work.id))
        evidence["tasks"] = [
            {
                "id": task.id, "state": task.state, "detail": task.detail, "by": task.harness,
                "branch": task.branch, "pull_request": task.pull_request,
            }
            for task in progress.tasks
        ]  # fmt: skip
        ended = _ended(progress, evidence)
        if ended:
            return ended
        ready = await mate.ready()
        if not ready.receiving and not any(t.state == "working" for t in progress.tasks):
            if not progress.acknowledged and "woken" not in evidence:
                # Idle at its prompt, FirstMate does not look at its inbox until it has a turn.
                evidence["woken"] = await mate.wake(note)
                await work.say(
                    "Woke FirstMate's session to read it" if evidence["woken"]
                    else "FirstMate is not waiting for input, so Ray could not wake it",
                    evidence=evidence,
                )  # fmt: skip
            if evidence.get("woken") and not progress.acknowledged and waited < WAKE_POLLS:
                waited += 1
                await asyncio.sleep(WATCH_SECONDS)
                continue
            evidence["waiting_for"] = NOT_RUNNING
            said = (
                "FirstMate was woken but has not read it yet"
                if evidence.get("woken") and not progress.acknowledged
                else "Saved for FirstMate"
            )
            return Outcome("needs_you", f"{said}. {ready.detail}", evidence=evidence)
        activity = _activity(progress)
        if activity != last:
            await work.say(activity, evidence=evidence)
            last = activity
        await asyncio.sleep(WATCH_SECONDS)


def _activity(progress: Progress) -> str:
    if not progress.tasks:
        return "FirstMate has read it" if progress.acknowledged else "In FirstMate's inbox"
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
    live = [
        task.id
        for task in progress.tasks
        # A worker whose window is gone has nothing left to stop.
        if task.state not in ("done", "failed") and "target gone" not in task.detail
    ]
    stopped = [task for task in live if await mate.control(task, verb)]
    word = "Pause" if action == "pause" else "Cancel"
    await mate.submit(
        f"ray-{job_id}-{action}-{uuid.uuid4().hex[:6]}",
        f"{word} the request in note {note}. Start no new task for it, and leave any "
        f"worktree of {prefix_for(job_id)} as it is.",
    )
    unstopped = sorted(set(live) - set(stopped))
    async with get_sessionmaker()() as session:
        await job_service.note(session, job_id, evidence={**evidence, "paused": action == "pause"})
    if unstopped:
        raise ServiceError(
            f"FirstMate could not confirm that {', '.join(unstopped)} stopped. It was told to."
        )


async def follow_codevisor(work: Work) -> Outcome:
    visor = Codevisor()
    agent = work.external_id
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
        if state == "waitingForUser":
            return Outcome("needs_you", "Its agent has a question for you in Codevisor", reply)
        if state == "errored":
            return Outcome("failed", "Its agent stopped with an error in Codevisor", reply)
        if state == "idle":
            return Outcome("done", "Finished in Codevisor", reply)
        await asyncio.sleep(WATCH_SECONDS)


async def stop_codevisor(job_id: uuid.UUID, action: JobAction) -> None:
    async with get_sessionmaker()() as session:
        agent = (await job_service.get(session, job_id)).external_id
    if agent:
        await Codevisor().cancel(agent)
