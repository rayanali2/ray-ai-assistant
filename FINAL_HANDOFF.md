# Handoff: Ray ecosystem, 2026-12-20

**Ray on this Mac runs this version**, with its existing messages, tasks and memories, and
Ray.app 0.3.0 is installed. Merged to `main` as `dd725c8` in
[#31](https://github.com/rayanali2/ray-ai-assistant/pull/31), with CI passing.

## Fixes from your testing, 2026-12-20 evening

Every failure you hit was reproduced on the live Ray, fixed, and tried again there.

| You saw | Now, checked on the live Ray |
|---|---|
| Gemini's free model answered everything | Each kind of work has its own account and model: conversation on ChatGPT (Astra, low effort), Mac actions on Astra, hard design on Claude Opus, research on Grok. Gemini only does small background jobs. When an allowance is spent, a stand-in takes over by itself: Claude for ChatGPT, Waterloo Claude for Claude, then Neon |
| "Plan saved", but no plan | Saved on the first try and shown as a card. "Where is my plan?" answers at once. "Change the … task to Tuesday" asks which task when two match. "Approve it" works. Plans are in **Planner → Plans**. Ray can no longer claim a save that failed |
| Waterloo Claude reviewed nothing | It gets the saved plan, and its review quoted your real tasks and dates |
| "Calculator is not installed" | Ray opened Calculator, typed 25 × 17, and read **425** from its display before answering |
| FirstMate never started | Ray woke the open FirstMate. Two workers each reported one real improvement, back in Ray, in about 2½ minutes. Nothing was changed |
| Leaving the main screen cut replies off | The conversation lives above every screen and comes back after a reload |
| Deep, generic voice | Five Kokoro voices (local, free, Apache-2.0). Emma is the default. Choose one under **Settings → Voice**. Samples are in `~/.local/share/ray-dev/voice-samples/` |
| Planner incomplete | Today, Week, Month, Plans, School, Projects and Analytics. Routines and habits you set up yourself. No made-up data |
| Companion ugly | Redesigned: account logos, small usage rings, Claude and Waterloo told apart, one microphone button |

**For now, Ray uses Claude instead of ChatGPT,** to leave ChatGPT for your studying. To go
back once its limit resets, choose ChatGPT under **Settings → Who does what** for
Conversation, Using apps on this Mac, Planning, Implementation and Fixing Ray. ChatGPT
remains the built-in default.

Still not right:
- ChatGPT through Codex sends its answer all at once, not word by word: about 5 seconds, or 12
  with a tool. Claude starts in about 1 second.
- Mac control works because Ray was started from a terminal that has Accessibility and Screen
  Recording. Started from Ray.app, those permissions must be given to Ray.app.
- If FirstMate is in the middle of a turn, Ray waits and then asks you, instead of waking it.
- The new voice and the planner were not tried with your own microphone.
- Instinct still needs its number in `.env` as `RAY_INSTINCT_CONTACT`.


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

1. Your own voice through the microphone, with the new voices.
2. Mac control when Ray is started from Ray.app rather than from a terminal.
3. The companion's new look in its real window. Its tests pass.
4. A FirstMate that is busy mid-turn when work arrives. Ray then waits and asks you.

## Left for you

None of these block using Ray now.

- **ChatGPT:** when its limit resets, choose ChatGPT again under **Settings → Who does what**
  for Conversation, Using apps on this Mac, Planning, Implementation and Fixing Ray.
- **Instinct:** add `RAY_INSTINCT_CONTACT=<number>` to `.env`. Until then the message opens with
  no recipient.
- **Ray.app:** if it asks for Accessibility or Screen Recording, allow it, or Mac control will
  stop working when Ray is started from the app.
- **Voice:** listen to the samples in `~/.local/share/ray-dev/voice-samples/` and pick one
  under **Settings → Voice**.
- **Memory:** testing added 3 memories. Look at them under Memory and delete any you don't want.
- **Claude:** if paid extra usage is on in your Claude account, turn it off. Ray cannot.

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
