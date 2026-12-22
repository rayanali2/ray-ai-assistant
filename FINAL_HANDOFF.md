# Handoff: Ray, 2026-12-22

Ray on this Mac runs this version once it is activated: `./scripts/ray-release status` says which
one is live.

## What changed for you

| Before | Now |
|---|---|
| "Running" was said as soon as work was handed over | Ray reads FirstMate's records and the workers' own screens. It says sent, read, working, waiting for you, stopped, done, failed or cancelled, and names each worker and what it is doing |
| A cancel could be overtaken: a worker opened after it | Ray stays with a cancel until FirstMate has read it and nothing runs, also after a restart |
| "It", "that plan" and "their changes" could mean another conversation's | They mean this conversation's work first, then this workspace's |
| Agents were sent a bare task | They get the plan, the earlier results and the constraints that matter. A project that other founders read gets only the task, never your notes or words |
| An answer came all at once after 5 to 12 seconds | It is shown as it is written |
| Speech waited for the whole answer | Ray starts on the first sentence. Talking over it stops the speech and keeps the answer |
| One voice engine | Pocket TTS voices (Fantine, Mary, Charles, Michael, Peter) beside the Kokoro ones, free and on this Mac |
| Ray asked again for things you had just asked for | Tasks, events, habits, a sum in Calculator and opening an app you name are simply done. Only your own words count for that, never a pasted email, a page or the model |
| Planner views disagreed, and one failing part broke the page | One calculation for all views, times in Toronto, and a failing part says so by itself |
| Habits and plans could only be read in parts | Create, edit, order, log and discard them in Planner or by talking |
| Devin's quota was unknown | Usage shows Devin's daily and weekly quota, read from its own `/usage` screen. Ray uses Devin's free model, so it still answers when that is used up |
| "Ask FirstMate…" told you to ask it yourself | It is passed on |
| Founder tasks were on GitHub only | "What's open on the founder mesh?" reads the queue. A post always shows its exact text first |

## Say this

| You want | Say |
|---|---|
| Empty your head | "Here is everything on my mind…" |
| Change the plan | "Move the coding to tomorrow and put the most important project first" |
| A second opinion | "Have Waterloo Claude review that plan", then "Apply the useful parts" |
| Work done by agents | "Have FirstMate give two agents…". You approve it once |
| The truth about it | "Did they actually start?", "What is each one doing?", "Why did it stop?" |
| Tell them something | "Tell them to…", "Continue that", "Cancel that" |
| Habits and days | "I drank two glasses", "Dentist tomorrow at three for an hour" |
| Pick up again | "Where did we leave off?" |

## Undo

    cd ~/ray-ai-assistant && python3 .ray/recover rollback

That goes back one activation and works even if Ray will not open. Each activation backs up the
database first.

## Worth knowing

- FirstMate's workers run on ChatGPT (Codex), because Claude asks once per new folder whether it
  is trusted, and only you may answer that. Two workers that only read used about a quarter of a
  five-hour ChatGPT allowance. Ray now asks for the lightest model that does the job.
- Names of your own that speech recognition should know go in `RAY_VOICE_NAMES` in `.env`, and
  projects that use the founder mesh in `RAY_MESH_PROJECTS`. Neither belongs in this public code.
- Ray reads Devin's settings but turns off its "bypass permissions" option for itself. In your own
  terminal it is still on.
- Unattended work is unchanged: only the main Claude account, only in the last hours before its
  weekly reset, and only tasks you approved.
- Agents away from this Mac are not started. See the end of `docs/10 Development Roadmap.md`.

Code to read first: `backend/ray/core/` (`situation.py`, `engineering.py`, `jobs.py`, `plans.py`,
`routing.py`), then `backend/ray/tools/`. Never run tests against the real database.
