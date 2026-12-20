# ADR-0023: Orchestrating real AI accounts

## Status

Accepted. Amends 0001, 0015 and 0019.

## Context

Ray answered with one configured model and used the others only when it failed. The goal is
one place that can use every AI account its owner already has, knows their notes, and says
truthfully who answered and what it used.

The accounts differ. Claude and ChatGPT report a remaining allowance. Grok, Devin and
Gemini do not. Devin does not even report tokens. A subscription is not API credit. Some
of these tools are full coding agents that read and write files by default.

## Decision

**Every account is called through its vendor's own program, signed in by the owner.**
`claude`, `codex`, `grok`, `devin` and `agy` run as child processes. Gemini uses an API
key and Ollama its local server. Ray never reads a vendor's stored credentials.

**The model that is answering chooses.** With `RAY_ORCHESTRATION=auto` the answering model
gets a short description of each available account (strengths, remaining allowance) and
three tools. No separate routing call is paid for.

| Tool | Does | Needs approval |
|---|---|---|
| `providers.ask` | Puts a question to one or several accounts at once | No |
| `providers.review_project` | Has Claude or ChatGPT read a project | No |
| `providers.change_project` | Has Claude or ChatGPT change a project | Yes, every time |

**A provider asked for by name is pinned.** It is recognised from the sentence ("ask
Grok…") or picked on screen, and the sentence wins. If it fails, the turn fails and says
why. Nobody answers in its place.

**A provider nobody named may be replaced, visibly.** The next account answers, and a
`provider` event reports both the failure and who took over. After a failure an account
rests for 1, then 5, then 15 minutes. An account with no allowance left is passed over.
Canned (`mock`) replies are never a fallback. They exist only when chosen outright.

**"Connected" means a real request succeeded.** An installed, signed-in program reads
"Signed in, not tested yet" until then.

**Usage is recorded, not guessed.** Each call is stored with the tokens the provider
reported. Where it reports none, the call is counted without tokens. Allowances come from
the provider or are typed in by the owner, and are labelled as one or the other.

**Coding work happens away from the owner's files.** The provider gets a git worktree of
the last commit, so uncommitted files and ignored secrets are not in it. Changes are left
uncommitted on their own `ray/…` branch for the owner to read. Ray never merges. The
approval shows the actual provider, project and task, and those are what run.

**Notes are searched here, and only matches are sent.** Sections of an Obsidian vault are
ranked on this machine. A section goes with a question only if it contains at least 60% of
the question's distinctive words and at least two of them. The total is capped (1,600
characters by default) and anything that looks like a credential is removed first.

**Chat calls are contained.** Each program starts in an empty temporary folder, with the
owner's personal agent instructions kept out and file and shell access turned off or read-only
as far as the program allows.

## Alternatives considered

* **A routing model in front.** An extra call on every turn, for a choice the answering
  model makes well with a short list.
* **An orchestration framework.** Still rejected, for the reasons in 0008. The whole
  mechanism is one registry, one tool file and one record of calls.
* **Estimating tokens or allowances where none are reported.** It would look like data. An
  empty value is more useful.
* **Reading web sessions or private endpoints for limits.** Not authorised, and fragile.

## Consequences

* Ray's speed is the speed of these programs. Starting one takes a second or more.
* Codex always loads the global `~/.codex/AGENTS.md`. Ray tells it to set those
  instructions aside, which is weaker than not loading them.
* Codex in chat is read-only, not blind: its sandbox can still read files elsewhere on the
  machine.
* Antigravity always loads the global `~/.gemini/GEMINI.md` too. Ray tells it to set that
  aside, and denies it every file, command, web and MCP tool for the run. It also turns off
  paid AI credits for the run, so a used-up plan is an error and never a charge.
* A flag change in a vendor's program can break its adapter. The failure is shown, and the
  Test button confirms a fix.
