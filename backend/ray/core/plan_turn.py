"""Keep spoken, streamed and stored plan confirmations tied to this turn's tools."""

import re
from collections.abc import AsyncIterator
from datetime import datetime

from ray.agents.base import AgentFinished, AgentToken
from ray.agents.speech import to_speech
from ray.core.events import TokenEvent
from ray.tools.types import ToolResult


def command(message: str) -> tuple[str, dict[str, object]] | None:
    """Unambiguous follow-ups work even with a provider that cannot call tools."""
    words = message.lower().strip().rstrip(".?!")
    words = re.sub(r"^(?:hey ray,? |ray,? )?(?:please )?", "", words)
    if re.fullmatch(
        r"(?:show(?: me)?|what(?:'s| is) (?:the )?status of|status of) "
        r"(?:my |the |our )?(?:latest |saved )?plan",
        words,
    ) or re.fullmatch(
        r"(?:and |so |okay,? |ok,? )?where (?:can i (?:find|see)|is|do i find) (?:the |my |that )?"
        r"plan(?: (?:you|that you) (?:just )?(?:made|saved|created|wrote))?",
        words,
    ):
        return "plans.show", {}
    action = re.fullmatch(r"(approve|start) (?:it|(?:the |my |this )?plan)", words)
    if action:
        return "plans." + action[1], {}
    change = re.fullmatch(
        r"(?:change|move) (?:the |my )?(.+?) task to "
        r"((?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|today|\d{4}-\d{2}-\d{2})",
        words,
    )
    if change:
        return "plans.revise", {"task": change[1], "due": change[2]}
    return None


_WRITES = {"plans.save", "plans.revise"}
_OTHER_WRITES = {"tasks.create", "tasks.update", "calendar.create"}
_PLAN = re.compile(r"\bplans?\b|\broadmap\b|\bbrain dump\b", re.I)
_SAVE_REQUEST = re.compile(
    r"\b(?:save|store|persist|keep|record|file|update|revise)\b[^.!?\n]{0,60}\bplan\b"
    r"|\bturn (?:that|this|it) into a plan\b",
    re.I,
)
# Only Ray claiming that it did the saving, now. "It is in your Planner" is not a claim.
_RECEIPT = re.compile(
    r"\bi(?:'ve| have)? (?:just |now )?(?:saved|stored|recorded|created|made|put|added|filed"
    r"|logged|updated|written)\b[^.!?\n]{0,60}\b(?:plan|planner)\b"
    r"|\bplan (?:is|was|has been) (?:now )?(?:saved|stored|created|recorded|updated)\b",
    re.I,
)


class Answer:
    """A turn owns its own buffer. A later correction cannot unsay a streamed claim."""

    def __init__(self, request: str, results: list[ToolResult]):
        self.results = results
        self.content = ""
        self.speech = ""
        self.save_requested = bool(_SAVE_REQUEST.search(request))
        self.planning = bool(_PLAN.search(request)) or self.save_requested
        self.sent = ""
        self.read_out = not re.search(r"\bstatus\b|\bwhere\b", request, re.I)

    async def stream(self, events: AsyncIterator[object]) -> AsyncIterator[TokenEvent]:
        hold = self.planning
        async for event in events:
            if isinstance(event, AgentToken):
                self.content += event.text
                # Keep ordinary replies streaming. Hold possible receipts even when
                # the model splits a word between chunks or calls the tool later.
                hold = (
                    hold
                    or any(r.tool.startswith("plans.") for r in self.results)
                    or bool(
                        re.search(
                            r"plan|sav|stor|persist|record|filed|logged|added|updated|created",
                            self.content[-len(event.text) - 16 :],
                            re.I,
                        )
                    )
                )
                # Once something was really written this turn, saying so is true.
                if not hold or self._kept():
                    text = self.content[len(self.sent) :]
                    self.sent = self.content
                    yield TokenEvent(text=text)
            elif isinstance(event, AgentFinished):
                self.content = event.content
                self.speech = event.speech_text

    def _kept(self) -> bool:
        """Whether what was asked to be kept was, and nothing that was tried since failed."""
        writes = [r for r in self.results if r.tool in _WRITES | _OTHER_WRITES]
        return bool(writes) and writes[-1].ok

    def finish(self) -> str:
        """Return only the unsent suffix. Failed calls never depend on model wording."""
        writes = [r for r in self.results if r.tool in _WRITES]
        plan_calls = [r for r in self.results if r.tool.startswith("plans.")]
        response = ""
        if writes:
            last = writes[-1]
            if last.ok and last.data.get("plan"):
                # Its own words say what changed. Without any, the record does.
                if not self.content.strip():
                    version = int(str(last.data.get("version") or 1))
                    response = f"I saved “{last.data['title']}” in Planner" + (
                        f", now version {version}." if version > 1 else "."
                    )
            else:
                response = (
                    str(last.error)
                    if last.tool == "plans.revise" and str(last.error).endswith("?")
                    else f"I couldn't save the plan. {last.error}"
                )
        elif plan_calls and not self.content:
            last = plan_calls[-1]
            if last.status == "pending_approval":
                response = "I need your confirmation to start this plan."
            elif last.ok:
                status = {"draft": "a draft", "started": "under way"}.get(
                    str(last.data["status"]), last.data["status"]
                )
                response = f"“{last.data['title']}” is {status}. It is in Planner, under Plans."
            else:
                response = last.error
        elif self._kept():
            pass
        elif self.save_requested and "?" in self.content and not _RECEIPT.search(self.content):
            pass  # It asks for what it needs first. That is the answer.
        elif self.save_requested:
            response = "I didn't save a plan this turn."
        elif (self.planning or plan_calls or _PLAN.search(self.content)) and (
            _RECEIPT.search(self.content) or _RECEIPT.search(self.speech)
        ):
            response = "I didn't save a plan this turn."
        if response:
            self.content = (self.sent + "\n\n" if self.sent else "") + response
            spoken = self.content
            shown = plan_calls[-1] if plan_calls else None
            if self.read_out and shown and shown.tool == "plans.show" and shown.ok:
                tasks = shown.data.get("tasks")
                if isinstance(tasks, list):
                    for task in tasks:
                        due = datetime.fromisoformat(task["due"]) if task.get("due") else None
                        spoken += f" {task['title']}" + (f", due {due:%A, %B %d}." if due else ".")
            self.speech = to_speech(spoken)
        return self.content[len(self.sent) :]
