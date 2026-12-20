# Handoff: Ray ecosystem, 2026-12-20

**Ray on this Mac runs this version**, with its existing messages, tasks and memories, and
Ray.app 0.3.0 is installed. Merged to `main` as `dd725c8` in
[#31](https://github.com/rayanali2/ray-ai-assistant/pull/31), with CI passing.

## Use it now

Say or type any of these to Ray.

| You want | Say |
|---|---|
| Empty your head | "Here is everything on my mind…" You get one plan and approve it once. Dates you give are kept |
| See the week | **Planner** in the "…" menu, where you can also type or speak a brain dump |
| A particular account | "Ask Waterloo Claude…", "Ask ChatGPT…", "Ask Neon…" |
| Code changed | "Have Codex fix … in ray-ai-assistant". It ends on its own branch |
| Ray changed | "Fix your own …", and once its checks pass, "activate it" |
| Mail | "Any email from …?", "Draft a reply saying …". It can only save drafts |
| Your notes | "What do my notes say about GMI?" The answer names the note |
| Background work | "What is running?", or the small companion window |
| Work before the Claude week resets | "Add this to the unattended backlog: …" |

## What was checked

| Part | Evidence |
|---|---|
| Tests | 782 backend, 93 web and 23 desktop tests, 19 companion window checks, lint, types and build |
| This Mac | Upgraded from the old `main` with a backup first. Same counts after: 37 messages, 3 tasks, 3 memories. Claude, Waterloo Claude and ChatGPT answered, as did notes and Gmail. Speech was transcribed correctly |
| Going back | Approved rollback inside a separate copy was healthy. A release killed at four points recovered each time |
| Self-repair | On the copy: Ray's request, Codex's fix on a branch, 9 checks, approved activation, approved rollback |
| Voice brain dump | Computer speech in, one saved plan with every item, nothing started |
| Codevisor 0.1.117 | Installed in Applications. An agent started from Ray fixed a test project on its own branch |
| Gmail | Search and read work, and one draft was really saved |
| SleepyToken | Its safety tests pass. A real 25-second run finished on its own branch, with no refused hosts. On a decoy folder, Claude's file tools were refused directly, by search and through a link |
| Independent review | Grok and Devin reviewed the code. Their findings were fixed except one, below |

## Settings now in force

- Unattended work is **on** for the main Claude account only: in the last 6 hours before its
  weekly reset, when you are away, keeping back 20% of the week at first and easing to 5% as
  the reset nears. **The backlog is empty, so nothing runs until you approve a task.** Codex
  also keeps 20%, and is refused for unattended work because it cannot be contained.
- Ray's FirstMate has a home of its own, `~/.local/share/ray/firstmate`. Yours and its three
  unfinished tasks were not touched.
- Ray may work only in `ray-ai-assistant`. Add folders to `RAY_PROJECT_ROOTS` in `.env`.

## Not proven

1. **A FirstMate worker finishing a task.** Starting, splitting into two worktrees, status and
   cancel work. Workers then stop at Codex's or Claude's "do you trust this folder?" question,
   which is yours to answer.
2. **Clicking in other Mac apps.** Opening and reading work. The Mac was locked all night.
3. **Your own voice through the microphone**, and the companion over full-screen apps.

## Only you can do

- FirstMate: open `codex` once in each project it should work in, and answer the question.
- Mac control: if Ray.app asks for Accessibility or Screen Recording, allow it.
- Instinct: put `RAY_INSTINCT_CONTACT=<number>` in `.env`. Until then the message opens with no
  recipient.
- Stand-in: if Gemini's free allowance runs out, Ray says so and stops. Choose who may take
  over in **Settings → Who does what**.
- Claude: if paid extra usage is on in your Claude account, turn it off. Ray cannot.

## Worth knowing

- While testing FirstMate, the agent answered "yes" to Claude's folder-trust question in two
  worker windows, for one throwaway test folder each. That was not its decision to make. Both sessions
  were ended, which ended the trust, and it answered no more.
- A draft titled "Ray draft test" to `nobody@example.com` is in your Gmail. Delete it.
- If you choose "always allow" for project changes or repairs, it covers later ones too.

## Undo

    cd ~/ray-ai-assistant && python3 .ray/recover rollback

That goes back **one activation** and works even if Ray will not open. The last activation only
added the stand-in setting, so this keeps everything else. Yesterday's Ray was `fc12daf`. Going
all the way back also needs the older database: the backup is in
`~/.local/share/ray/manual-backup-20261220/` (`ray.dump`, `env.backup` and the old Ray.app).
Anything added since would be lost, so ask an agent to do it.

## Next phase, not started

Agents away from this Mac: see the end of `docs/10 Development Roadmap.md`.

Code to read first: `backend/ray/core/` (`routing.py`, `jobs.py`, `plans.py`, `engineering.py`,
`night.py`), then `backend/ray/tools/work_tools.py`. Never run tests against the real database.
