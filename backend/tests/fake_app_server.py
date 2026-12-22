"""A stand-in for the ``codex`` binary as conversation uses it: its app server, its model
list, and ``exec`` as the way back. No account, no network.

What it does in a turn follows from the last message. A file named ``mode`` beside it
changes how it starts. Everything it is sent goes to ``log``, one JSON object per line.
"""

import json
import os
import stat
import sys
import time
from pathlib import Path
from typing import Any

_SCRIPT = r"""#!{python}
import itertools, json, os, sys, threading, time
from pathlib import Path

here = Path(__file__).parent
mode = (here / "mode").read_text() if (here / "mode").exists() else ""
lock = threading.Lock()


def note(what):
    with lock, open(here / "log", "a") as log:
        log.write(json.dumps(what) + "\n")


if sys.argv[1] == "exec":
    said = sys.stdin.read()
    note({{"exec": sys.argv[1:], "prompt": said}})
    item = {{"type": "agent_message", "text": "From exec"}}
    print(json.dumps({{"type": "item.completed", "item": item}}))
    sys.exit()
if sys.argv[1:] == ["debug", "models"]:
    if mode == "old":
        sys.exit(2)
    models = [
        {{"slug": "deep", "priority": 5, "visibility": "list", "default_reasoning_level": "medium",
          "tool_mode": "code_mode_only"}},
        {{"slug": "main", "priority": 1, "visibility": "list", "default_reasoning_level": "low",
          "tool_mode": "code_mode_only"}},
    ]
    print(json.dumps({{"models": models}}))
    sys.exit()

note({{"started": sys.argv[1:], "pid": os.getpid(), "cwd": os.getcwd(),
       "secrets": [k for k in os.environ if k.startswith("RAY_") or k == "OPENAI_API_KEY"],
       "models": json.loads((Path.cwd() / "models.json").read_text())["models"]}})
if mode == "broken":
    print("not json", flush=True)
numbers = itertools.count(1)
threads, answers, stopped = {{}}, {{}}, {{}}


def send(message):
    with lock:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


def ask(method, params):
    number = f"s{{next(numbers)}}"
    answers[number] = threading.Event(), []
    send({{"id": number, "method": method, "params": params}})
    return number


def answered(number, turn):
    done, value = answers[number]
    while not done.wait(0.02):
        if stopped[turn].is_set():
            return None
    return value[0]


def run(thread, turn, text):
    ids = {{"threadId": thread, "turnId": turn}}
    messages = itertools.count(1)

    def tell(method, **more):
        send({{"method": method, "params": ids | more}})

    def used():
        usage = {{"inputTokens": 100, "cachedInputTokens": 40, "outputTokens": 5}}
        tell("rawResponse/completed", usage=usage)

    def say(text, phase="final_answer", pause=0):
        name = f"m{{next(messages)}}"
        item = {{"type": "agentMessage", "id": name, "text": "", "phase": phase}}
        tell("item/started", item=item)
        for word in text.split(" "):
            if stopped[turn].is_set():
                return
            tell("item/agentMessage/delta", itemId=name, delta=word + " ")
            time.sleep(pause)
        tell("item/completed", item=item | {{"text": text}})

    def call(tool, arguments):
        return ask("item/tool/call", ids | {{"callId": "c", "tool": tool, "arguments": arguments}})

    def end(status="completed", error=None):
        send({{"method": "account/rateLimits/updated", "params": {{"rateLimits": {{
            "limitId": "codex", "primary": {{"usedPercent": 12, "windowDurationMins": 300}}}}}}}})
        tell("turn/completed", turn={{"id": turn, "status": status, "error": error}})

    def results(*calls):
        found = [answered(number, turn) or {{}} for number in calls]
        return " ".join(
            f["result"]["contentItems"][0]["text"] if "result" in f else "refused" for f in found
        )

    tell("turn/started", turn={{"id": turn}})
    if text == "tool":
        say("Let me look.", "commentary")
        number = call("tasks_list", {{"status": "open"}})
        used()
        say("Found " + results(number))
    elif text == "two tools":
        first, second = call("tasks_list", {{}}), call("plans_save", {{"n": 2}})
        used()
        say("Found " + results(first, second))
    elif text == "late tool":
        first = call("tasks_list", {{}})
        time.sleep(0.6)
        second = call("plans_save", {{}})
        used()
        say("Found " + results(first, second))
    elif text == "forbidden":
        asked = [ask("item/commandExecution/requestApproval", ids | {{"command": "ls"}}),
                 ask("item/tool/requestUserInput", ids), call("shell", {{}})]
        say("Got " + results(*asked))
    elif text == "endless":
        say("word " * 2000, pause=0.01)
        if stopped[turn].is_set():
            return end("interrupted")
    elif text == "silent":
        stopped[turn].wait(20)
        return end("interrupted")
    elif text == "die":
        os._exit(3)
    elif text == "die later":
        say("Some")
        os._exit(3)
    elif text == "spent":
        return end("failed", {{"message": "private words", "codexErrorInfo": "usageLimitExceeded"}})
    elif text == "broken":
        return end("failed", {{"message": "private words", "codexErrorInfo": "other"}})
    elif text in ("signed out", "hiccup", "cut off"):
        if text == "cut off":
            tell("item/agentMessage/delta", itemId="x", delta="Half an")
        info = {{"responseStreamDisconnected": {{"httpStatusCode": 401}}}}
        tell("error", willRetry=True, error={{"message": "Reconnecting", "codexErrorInfo": info}})
        if text == "signed out":
            stopped[turn].wait(20)
            return end("interrupted")
        say("Back again")
    elif text == "only a remark":
        say("Just this", "commentary")
    else:
        say(f"You said {{text}}", pause=0.01)
        used()
    end()


signed_out = mode == "signed out"
for line in sys.stdin:
    message = json.loads(line)
    note(message)
    method, number, params = message.get("method"), message.get("id"), message.get("params") or {{}}
    if method is None:
        done, value = answers[number]
        value.append(message)
        done.set()
        continue
    result = {{}}
    if method == "config/read":
        result = {{"config": {{"mcp_servers": {{"owners-server": {{"command": "x"}}}}}}}}
    elif method == "account/read":
        result = {{"account": None if signed_out else {{"type": "chatgpt"}}}}
    elif method == "thread/start":
        thread = f"t{{next(numbers)}}"
        result = {{"thread": {{"id": thread, "ephemeral": True, "environments": []}},
                   "approvalPolicy": "never",
                   "sandbox": {{"type": "workspaceWrite" if mode == "loose" else "readOnly"}}}}
    elif method == "turn/start":
        turn = f"u{{next(numbers)}}"
        stopped[turn] = threading.Event()
        result = {{"turn": {{"id": turn}}}}
        send({{"id": number, "result": result}})
        text = params["input"][0]["text"]
        threading.Thread(target=run, args=(params["threadId"], turn, text), daemon=True).start()
        continue
    elif method == "turn/interrupt":
        if params["turnId"] in stopped:
            stopped[params["turnId"]].set()
    if number is not None:
        send({{"id": number, "result": result}})
"""


class FakeCodex:
    def __init__(self, folder: Path, mode: str = "") -> None:
        self.folder = folder
        self.path = folder / "codex"
        self.path.write_text(_SCRIPT.format(python=sys.executable))
        self.path.chmod(self.path.stat().st_mode | stat.S_IXUSR)
        self.mode(mode)

    def mode(self, name: str) -> None:
        (self.folder / "mode").write_text(name)

    def log(self) -> list[dict[str, Any]]:
        path = self.folder / "log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def sent(self, method: str) -> list[dict[str, Any]]:
        return [entry["params"] for entry in self.log() if entry.get("method") == method]

    def starts(self) -> list[dict[str, Any]]:
        return [entry for entry in self.log() if "started" in entry]

    def execs(self) -> list[dict[str, Any]]:
        return [entry for entry in self.log() if "exec" in entry]


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def eventually(check: Any, seconds: float = 5) -> Any:
    until = time.monotonic() + seconds
    while not (value := check()) and time.monotonic() < until:
        time.sleep(0.02)
    return value
