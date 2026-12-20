# Handoff: Ray ecosystem, 2026-12-20

Branch `claude/ecosystem`, from `main` at `fc12daf`. Not merged, and **the Ray you use is
unchanged**. Stopped early because the allowance was nearly spent, so this is partly done.

## What works, and how it was checked

599 backend, 84 frontend and 23 desktop tests pass, with lint, types and the frontend build.

| Part | Evidence |
|---|---|
| Routing by intent, named provider, model, effort and workspace. A fault is shown. Only a spent allowance or a missing sign-in moves work, and only to an approved alternate | Tests with stand-in providers. Model lists were read from the real CLIs |
| Background jobs that survive restarts, each on its own branch, with checks and a secret scan | Tests, real `sandbox-exec` |
| Plans: saved without starting, revised as versions, started by one approval | Tests |
| FirstMate hand-off: one note per job, followed after a restart, cancel stops only its own tasks | Tests with stand-in scripts. Submit and read ran against real FirstMate in a lab home |
| Codevisor bridge | Status and agent list ran against a real throwaway server. Starting an agent did not |
| Release, rollback and recovery (`scripts/ray-release`) | Drill on a separate copy: good change, undo, a version that will not start, and one that deletes data. All recovered |
| SleepyToken, hardened. Off by default, Claude only | Real 24-second run in a throwaway project. See `docs/sleepytoken.md` |
| Desktop companion | 19 end-to-end steps in real Electron against a stand-in backend |
| Tool and skill inventory, workspaces, background work on Workflows, "Who does what" in Settings | Tests and build. Not looked at in a browser |

## Not done

1. No live end-to-end run: no microphone brain dump, and no real provider answered through the new routing.
2. FirstMate with two real workers on separate worktrees.
3. `ray.repair` with a real coding provider. The tool is written but has never been run. The release step it ends in was tested separately.
4. Killing a release halfway. The drill's kill came too late both times, so this is **untested**.
5. Switching from the old `main` to this branch. Both drill versions were already on this branch.
6. Email, native Mac control and browser actions, the Instinct hand-off, and a cited note lookup on the real vault.
7. The independent review by other models, and the separate planner.
8. Companion over full-screen apps, click-away, and its new "Open" button for a job.

## Only you can do

- Second Claude account: `CLAUDE_CONFIG_DIR=<folder> claude auth login`, then `RAY_CLAUDE_PROFILES=<name>=<folder>`. Only one login exists today, so two were never tested together.
- FirstMate: set `RAY_FIRSTMATE_DIR`. It has unfinished tasks of its own, which go on when it starts.
- Codevisor: move it from its disk image to Applications. Its command is broken until then.
- Email: create a Google OAuth client. None is set up.
- Unattended work: read `docs/sleepytoken.md` before turning it on.

## Try it, and undo it

From the folder Ray normally runs in, with Ray's window closed:

    RAY_CHECKOUT="$PWD" python3 ~/.local/share/ray-dev/ecosystem/scripts/ray-release activate claude/ecosystem
    python3 .ray/recover rollback     # back to the version before, even if Ray will not open

It backs up the database first and goes back by itself if the new version is unhealthy.
Because of points 4 and 5, watch the first one. Last known good: `fc12daf`. A verified manual
backup is in `~/.local/share/ray-backup-2026-12-19-before-ecosystem/`.

Tests, in `backend/` (never point this at the real database):

    RAY_TEST_DATABASE_URL=postgresql+asyncpg://ray:ray@localhost:5433/ray_eco_test uv run pytest -q

## Prompt for the next agent

> Work in `~/.local/share/ray-dev/ecosystem`, branch `claude/ecosystem`. Read `FINAL_HANDOFF.md`
> and then `~/Downloads/RAY_MASTER_EXECUTION_BRIEF.md`. Do "Not done" in order, starting with a
> separate copy of Ray on its own ports and database (`RAY_PORT`, `RAY_WEB_PORT`, `RAY_DB_PORT`,
> `RAY_DB_CONTAINER`, `RAY_DATA_DIR`). Use a FirstMate lab home (`bin/fm-lab-home.sh`), never the
> active one. Do not merge to main, activate the live Ray, send or publish anything, or put
> private notes in the repository. Commit as you go and keep this file true.

Start reading at `backend/ray/core/`: `routing.py`, `jobs.py`, `work.py`, `plans.py`,
`engineering.py`, `night.py`. The tools are in `backend/ray/tools/work_tools.py`.
