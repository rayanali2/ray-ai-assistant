# Unattended work with SleepyToken

Ray can spend weekly allowance that is about to expire on tasks you approved earlier. It is
off until you turn it on. Ray decides when to run, and
[SleepyToken](https://github.com/erkamyaman/sleepytoken) (MIT, Erkam Yaman) carries out one
task.

Pinned source: v1.1.0, commit `8fe956732b9b8fd4f01bb099120e27cd9925b2bd`, unmodified.

## Set it up

1. Build it once: `scripts/build-sleepytoken /tmp/sleepytoken-build`. This keeps Rust inside
   that folder, compiles the pinned commit with no network, runs its tests and installs to
   `~/.local/share/ray/tools/sleepytoken-8fe9567/`. The folder you name can be deleted after.
2. Add tasks and approve them.
3. Look at the dry run. It shows real balances and every reason a run would not start.
4. Turn on `night.enabled` in the policy.

Keep Ray and the Mac awake. A sleeping Mac starts nothing.

## When a run starts

All of these must hold. Anything unknown counts as no.

- It is turned on, not paused, and the account is in `night.providers`.
- The provider itself reported the weekly window in the last `fresh_minutes`.
- The weekly reset is at most `lead_hours` away and more than `stop_minutes` away.
- On weekdays it is between `quiet_from` and `quiet_until`, in your timezone. At the weekend
  being away is enough.
- Nobody has touched the Mac or used Ray for `idle_minutes`.
- More of the week is left than is kept for you. That starts at your everyday reserve and
  falls steadily to `night.release` (5% unless set) as the reset gets closer.
- The five-hour window is above `short_reserve`. A five-hour window that has ended, with none
  reported since, counts as full. Its reset never counts as a weekly reset.
- An approved task is waiting and no other run is under way.

A run ends at the earliest of `max_minutes`, `stop_minutes` before the reset, and any of:
you come back, you pause it, a reserve is reached, the reset time moves, or the balance can
no longer be read. Its work is saved and the task waits for the next chance. After a reset
nothing starts until the last hours of the new week.

A run you start yourself skips the on switch, the lead window, quiet hours and idleness. It
keeps every other rule and needs a cutoff from you.

## What holds an agent in

| Boundary | Enforced by |
|---|---|
| Writes only in its own run folder | macOS sandbox |
| Cannot read your home folder, other projects, notes or `.env` files | macOS sandbox |
| Starts only SleepyToken, git, caffeinate, its own CLI and the keychain tool. No shell | macOS sandbox |
| Cannot change git settings or hooks, or signal other programs | macOS sandbox |
| Network only to one local port | macOS sandbox |
| From that port, only to `api.anthropic.com:443` | Ray's proxy, which logs refused host names |
| No secrets in its environment | Built from nothing, never inherited |
| Cannot touch your checkout or push | Works in a shallow clone with no remote |
| Claude has Read, Grep, Glob, Edit and Write only | Claude Code's `--tools` |
| Nothing left running | Ray kills the whole process tree |

Afterwards Ray rebuilds the work as one commit in a separate repository, scans what was added
for secrets, runs your checks on a fresh copy with no network or sign-in, and adds a
`ray/night-...` branch to your project. A secret, or a file outside the agreed paths, holds
the work back. Nothing is merged or pushed.

Claude cannot run commands, so it cannot run tests. The checks you list are what tests it.

## Why not upstream's defaults

Settings were enough, so there is no patch. Upstream gives Claude a shell and web access,
gives Codex the network, passes on the whole environment, reads sessions, Apple Notes and
issue trackers for ideas, and relies on prompts and command filters for safety. Ray turns off
every source, all built-in agents and notifications, and gives it one custom agent.

- The task goes in `TASK.md` in the run folder. Command lines hold only SleepyToken's fixed
  text and the folder's path. `SPEC.md` is written too, which skips its planning run.
- `--for` is used, not `--until`: a clock time has no date and can occur twice in a night.
- `--reserve` is not used: it has no effect on Claude. Ray checks the balance itself.
- SleepyToken commits without hooks. Those commits never leave the run folder.

## Accounts that are refused

- **Codex.** It needs a shell, and macOS does not let its own sandbox run inside Ray's. In
  Ray's alone, that shell could read `~/.codex/auth.json`.
- **Everyone else.** No enforced setup has been built or tested.

## Known limits

- The sandbox is `sandbox-exec`, which Apple has deprecated but still ships.
- Claude's process can open the login keychain, because it has to in order to sign in. The
  agent itself has no shell, and its file tools are refused everything in your Library folder.
  The keychain is read only and the sign-in host is blocked, so a run cannot renew the
  sign-in. One that expires mid-run ends the run and does not sign you out.
- The proxy sees host names, not contents.
- Checks run code the agent wrote. They have no network, home folder or sign-in, and a time
  limit (`RAY_NIGHT_CHECK_SECONDS`). Tools that need downloads will fail there. Checks use no
  allowance and may finish after the cutoff.
- If your Claude account allows paid extra usage, turn that off there. Ray stops at its
  reserves but cannot change the account.
- Only committed files are seen. Projects with their own `TASK.md`, `SPEC.md`, `GRILL.md`,
  `NOTES.md` or `DONE.md` at the top are refused.

## If something goes wrong

Each run keeps its files in `~/.local/share/ray/night/<job>/`: `checkout`, `run.log` and
`out/<date>/REPORT.md`. If Ray crashes, the agent loses its network at once, and Ray ends what
is left when it starts again. The job is then marked interrupted, and you decide whether it
goes on.
