"""Has a coding provider change a project, and finds out whether it worked.

One provider does a job from start to end. It gets a separate checkout and no say over
the result: Ray runs the project's checks, scans what was added for credentials, and
commits to the job's own branch. Nothing is pushed or merged.
"""

import asyncio
import shutil
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from ray.config import get_settings
from ray.core.jobs import Outcome, Work
from ray.db.session import get_sessionmaker
from ray.domain.work import Policy, RouteDecision
from ray.integrations import checks, mesh, sandbox
from ray.llm.base import CompletionRequest, LLMError, LLMMessage, RateLimitedError
from ray.llm.catalog import BY_NAME, label_for
from ray.llm.registry import get_registry, pinned_to
from ray.services import policy_service, provider_service, secret_scan, workspace_service

FIX_ROUNDS = 2
"""How often a worker may try to mend what the checks found. Then a person decides."""

_SYSTEM = (
    "You are working for Ray, a personal assistant, on one task in a separate checkout of a "
    "project, which is your working directory. Read the code first and follow its "
    "conventions and any AGENTS.md or CLAUDE.md in it. Make the smallest change that does "
    "the task well, and add or update a test that would fail without it. Do not commit, "
    "push, or touch anything outside this folder. You may not be able to run commands; Ray "
    "runs the project's checks when you finish and will show you any failure. Finish with a "
    "short summary: what was wrong or missing, what you changed, and any risk or anything "
    "you could not check. Never claim to have run something you did not run."
)


class Waiting(Exception):
    """The allowance is spent. The job keeps its place and goes on when it refills."""

    def __init__(self, reason: str, until: datetime | None) -> None:
        super().__init__(reason)
        self.until = until


async def change_project(work: Work) -> Outcome:
    contract, route = work.contract, RouteDecision.model_validate(work.route)
    await keep_private(work)
    repository = await asyncio.to_thread(workspace_service.find, str(contract["project"]))
    checkout = await workspace_service.open_checkout(
        repository,
        directory=work.directory,
        branch=work.branch,
        base=str(work.evidence.get("base") or contract.get("base") or ""),
    )
    after = work.evidence.get("after")
    if after and not work.directory:
        checkout = await workspace_service.build_on(checkout, [str(commit) for commit in after])
    evidence: dict[str, Any] = {**work.evidence, "base": checkout.base}
    evidence.pop("resume_at", None)
    await work.say(
        "Getting the project ready",
        directory=str(checkout.directory),
        branch=checkout.branch,
        evidence=evidence,
    )
    plan = await asyncio.to_thread(checks.plan, checkout.directory)
    if not sandbox.available():
        plan = checks.Plan()
    elif not work.resuming:
        # Only on a fresh copy, which holds nothing but what the person committed.
        evidence["setup"] = [
            {"name": step.name, "ok": step.ok, "seconds": step.seconds}
            for step in await checks.install(checkout.directory, plan)
        ]

    home = get_settings().data_dir / "jobs" / str(work.id)
    task = _task(work)
    if work.resuming:
        task += (
            "\n\nEarlier work on this is already in the folder. Look at what is there and go "
            "on from it. Do not start again."
        )
    results: list[checks.Outcome] = []
    answer = ""
    try:
        for round_number in range(FIX_ROUNDS + 1):
            await work.say(
                f"{label_for(route.provider)} is working"
                if not round_number
                else f"{label_for(route.provider)} is fixing what the checks found "
                f"({round_number} of {FIX_ROUNDS})"
            )
            route, answer = await _ask(work, route, task, checkout.directory)
            if not (await workspace_service.diff(checkout, "--stat")).strip():
                break
            if not plan.checks:
                break
            await work.say("Running the project's checks")
            results = await checks.run(checkout.directory, plan, home)
            if all(result.ok for result in results):
                break
            task = (
                f"{_task(work)}\n\nYour change is in the folder. These checks fail. Fix the "
                "cause, without weakening a check or a test. If a failure has nothing to do "
                f"with your change, say so and leave it.\n\n{checks.failures(results)}"
            )
    except Waiting as exc:
        if exc.until is not None:
            evidence["resume_at"] = exc.until.isoformat()
        return Outcome("paused", str(exc), evidence=evidence)
    except LLMError as exc:
        return Outcome(
            "failed",
            f"{label_for(exc.provider)} stopped: {exc}",
            error=str(exc),
            evidence=evidence | await _facts(checkout, results, route),
        )
    finally:
        await asyncio.to_thread(shutil.rmtree, home, ignore_errors=True)

    evidence |= await _facts(checkout, results, route)
    if not evidence["files"]:
        await workspace_service.discard(checkout)
        return Outcome("done", "Finished without changing any files", answer, evidence)
    found = secret_scan.find(
        secret_scan.added_lines(await workspace_service.diff(checkout)),
        workspace_service.own_secrets(),
    )
    if found:
        evidence["secrets"] = found
        return Outcome(
            "needs_you",
            f"Not saved: the change contains what looks like {' and '.join(found)}",
            answer,
            evidence,
        )
    evidence["commit"] = await workspace_service.commit(
        checkout, f"{work.title}\n\nMade by {label_for(route.provider)} for Ray, job {work.id}."
    )
    failing = [result.name for result in results if not result.ok]
    if failing:
        return Outcome("needs_you", f"Still failing: {', '.join(failing)}", answer, evidence)
    checked = f"{len(results)} checks pass" if results else "no checks could be run"
    return Outcome("done", f"Ready for you to review; {checked}", answer, evidence)


async def keep_private(work: Work) -> None:
    """For a project that other founders read, only the task goes along, not the person's words."""
    contract = work.contract
    if await mesh.shared(str(contract.get("project") or ""), str(contract.get("project_path"))):
        work.request = ""
        contract.pop("context", None)
        if contract.get("tasks"):
            contract.pop("constraints", None)  # They come from the whole plan.


def _task(work: Work) -> str:
    contract = work.contract
    parts = [str(contract.get("task") or work.request)]
    if work.request and work.request != parts[0]:
        parts.append(f"The request, in the person's own words:\n{work.request}")
    for key, title in (
        ("context", "Background"),
        ("constraints", "Constraints"),
        ("acceptance", "It is done when"),
        ("errors", "Recent errors from Ray's own log that may bear on this"),
    ):
        value = contract.get(key)
        if value:
            body = "\n".join(f"- {v}" for v in value) if isinstance(value, list) else str(value)
            parts.append(f"{title}:\n{body}")
    return "\n\n".join(parts)


async def _ask(
    work: Work, route: RouteDecision, task: str, directory: Any
) -> tuple[RouteDecision, str]:
    """The answer, and who gave it: an alternate only where the person allowed one."""
    async with get_sessionmaker()() as session:
        policy = await policy_service.read(session, work.user_id)
    request = CompletionRequest(
        messages=[LLMMessage(role="user", content=task)],
        system=_SYSTEM,
        effort="thorough",
        workspace=directory,
        can_edit=True,
        timeout_seconds=get_settings().job_timeout_seconds,
    )
    reason, until = await _reserved(policy, route)
    while True:
        if not reason:
            try:
                with pinned_to(BY_NAME[route.provider].name, route.model, route.effort):
                    done = await get_registry().complete(request, role="delegate")
                return route, done.text.strip()
            except RateLimitedError as exc:
                reason, until = str(exc), await _refills(route.provider)
        other = None if route.pinned else await _alternate(policy, route)
        if other is None:
            raise Waiting(f"Waiting for {label_for(route.provider)}: {reason}", until)
        await work.say(
            f"{label_for(route.provider)} has no allowance to spare; {label_for(other.provider)} "
            "goes on",
            route=other.model_dump(mode="json"),
        )
        route, reason = other, ""


async def _reserved(policy: Policy, route: RouteDecision) -> tuple[str, datetime | None]:
    """Work the person gave to someone by name may use what is kept for them."""
    if route.pinned:
        return "", None
    async with get_sessionmaker()() as session:
        limits = await provider_service.limits_of(session, route.provider)
    return policy_service.shortfall(policy, route.provider, limits)


async def _alternate(policy: Policy, route: RouteDecision) -> RouteDecision | None:
    for name in policy.alternates.get(route.provider, []):
        if name in BY_NAME and BY_NAME[name].projects == "edit" and name != route.provider:
            other = route.model_copy(
                update={"provider": name, "model": "", "reason": "Your alternate took over."}
            )
            if not (await _reserved(policy, other))[0]:
                return other
    return None


async def _refills(provider: str) -> datetime | None:
    async with get_sessionmaker()() as session:
        limits = await provider_service.limits_of(session, provider)
    spent = [w.resets_at for w in limits if not w.expired and w.used_percent >= 95 and w.resets_at]
    return max(spent) + timedelta(minutes=2) if spent else None


async def _facts(
    checkout: workspace_service.Checkout, results: list[checks.Outcome], route: RouteDecision
) -> dict[str, Any]:
    changed = (await workspace_service.diff(checkout, "--name-only")).split("\n")
    files = [name for name in changed if name]
    return {
        "files": files,
        "diff": (await workspace_service.diff(checkout, "--stat")).strip(),
        "checks": [
            replace(result, output="" if result.ok else result.output[-1_500:]).as_dict()
            for result in results
        ],
        "provider": route.provider,
        "model": route.model,
        "lock_changed": [
            name for name in files if name.endswith(("lock", "lock.yaml", "lock.json"))
        ],
    }
