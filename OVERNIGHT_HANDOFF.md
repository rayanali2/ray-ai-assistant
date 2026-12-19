# Overnight handoff, 19 December 2026

Branch: `claude/living-core-orchestrator`, pushed. Not merged, and no pull request opened.

## Start here

1. Open **Ray.app**, or run `./scripts/ray start` in `~/ray-ai-assistant`. The checkout is
   already on the new branch and set up, so there is nothing to install.
2. Press the microphone. The first time, macOS asks for microphone access.
3. Try "Ask Grok what's in the news today", or "Ask Claude and ChatGPT which is better, tabs
   or spaces".

On another machine: check out the branch, then `./scripts/ray install --voice` and
`./scripts/ray start`. Starting updates the database by itself.

To go back: `./scripts/ray stop`, `git checkout main`, start again. The database change only
adds two tables, which the old version ignores. Do not run `./scripts/ray install` there, because
the old version does not recognise the newer database.

## Please read: I damaged your Ray database, and recovered it

Early in the night I ran the existing test suite. It used the database named in `.env`,
which is your real one, and it deletes every table when it finishes. Your conversations,
messages, memories and tasks were dropped.

I recovered them from the database's own write log. All 3 conversations, 21 messages, 3
memories, 3 tasks and 1 user are back, and their checksums match. Backups are in
`~/.local/share/ray-recovery-2026-12-19`. They are private. Delete them once you are happy.

The test suite now refuses to run against any database not named `*_test`.

## Please do this: close your database to your network

Ray's web page and its database were both open to anyone on the same Wi-Fi, since before
tonight. The page passes on Ray's private token, so a visitor could have used your accounts
and read your notes. **The page is fixed:** it only answers this Mac, and only Ray's own page.

The database is fixed for new installs, but I left your existing one alone, because it holds
your real data. It still uses the default password. This closes it, and keeps the old
container so nothing can be lost. I tested the same steps on a throwaway database:

```bash
cd ~/ray-ai-assistant && ./scripts/ray stop
docker stop ray-postgres && docker rename ray-postgres ray-postgres-old
docker run -d --name ray-postgres --volumes-from ray-postgres-old \
  -p 127.0.0.1:5433:5432 pgvector/pgvector:pg16
./scripts/ray start
```

Keep `ray-postgres-old` stopped. Do not start both.

## What changed

**The screen.** One animated brain, your accounts in orbit around it, and the words being
said. It listens, thinks, speaks and asks for approval according to what is really
happening. A pulse on the ring is a real request. Usage, conversation and the menu open over
it. The old panels, status bar and boot sequence are gone. Both supplied components are in:
the orbit shows your real accounts and the analytics grid shows real usage, with every demo
value removed.

**Orchestration.** Ray uses each account through its vendor's own program. Name one and only
that one answers. If it fails, Ray says so and nobody stands in for it. If you name nobody,
Ray picks, and shows any switch. It can ask several at once.

**Coding work.** Claude or ChatGPT can change a project after you approve the exact task.
The work is left uncommitted on a new `ray/…` branch in a separate folder. Ray never merges.

**Second brain.** Ray searches your Obsidian vault on this Mac and sends only sections that
clearly match, at most 1,600 characters, with anything shaped like a credential removed.

**Usage.** Calls and tokens by account, and the allowance left with its reset time. Each
figure says whether it was reported or typed in. Nothing is estimated.

**Voice.** Local speech recognition and speech, so it works in Ray.app. It notices when you
stop talking. Spoken questions get spoken answers.

Details: [README](README.md), [ADR-0023](docs/adr/0023-orchestrating-real-ai-accounts.md),
[changelog](CHANGELOG.md).

## Which accounts work

Each "yes" is a real request answered through Ray on this Mac.

| Account | Answered | Also tested | Allowance |
|---|---|---|---|
| Claude | Yes | Asked by name, worked with Grok, made an approved code change | Read from Claude |
| ChatGPT (Codex) | Yes | Reviewed a project, made an approved code change | Read from Codex |
| Grok | Yes | Live web search, chosen by Ray without being named | Not reported. Enter it under Usage |
| Devin | Yes | | Not reported, and no token counts either |
| Gemini (API key) | Yes | Full voice round trip | Not reported |
| Antigravity | **No** | | |
| Ollama | Not running | | None |
| Neon | **No** | | |

* **Gemini:** `gemini-3.6-flash` was overloaded all night, so `gemini-flash-lite-latest`
  answered. Ray switches back by itself.
* **Antigravity, which is also the route to Google AI Pro:** the app and the IDE are
  installed, but the `agy` command Ray needs is not, and I was not permitted to download it.
  Run `brew install --cask antigravity-cli`, then `agy login`, then press **Test** under
  Usage. The connection was written from Google's documentation and has never run.
* **Neon:** I could not tell what this is. The only thing on this Mac with that name is a
  game project. Tell me what you meant and it can be added.

## Test results

| Check | Result |
|---|---|
| Backend tests | 446 passed, 1 failed |
| Frontend tests | 84 passed |
| Desktop tests | 7 passed |
| Lint, formatting, types, import rules | Clean |
| Production build, migration on an empty database | Pass |

The failure is `test_mac_missing_docker_opens_download_and_exits`. It failed before I
started: it assumes Docker is not installed, and on this Mac it is. GitHub's own checks have
not run, because they only run for `main` or a pull request.

**Not tested:** a person speaking into a real microphone. I played a recorded question into
the page instead, and that worked from speech to spoken answer. The new screen was checked
in Chrome and in a window set up like Ray.app's. Ray.app itself launched and loaded it, but
I could not take a picture of its window.

## Changes on your Mac

* `.env`: six lines added for your vault, this project folder, and local voice. The previous
  file is in the recovery folder. To let Ray work in other projects, add their folders to
  `RAY_PROJECT_ROOTS`, separated by commas.
* Speech packages in `backend/.venv`, a voice in `~/.local/share/ray/voices`, and a speech
  recognition model in the Hugging Face cache.
* Docker Desktop and the `ray-postgres` container are running. Both were stopped before.

## Worth knowing

* While testing, Ray once sent Grok an unrelated excerpt of about 840 characters from your
  notes, because matching was too loose. It is much stricter now. Grok and Devin were also
  loading your personal agent instructions, and that is closed off.
* The everyday model sometimes said "Done" without doing anything. It is now told never to,
  and ten test requests in a row were honest, but a model can still slip. Tasks, events and
  the like always ask for approval first. If you were not asked, it did not happen, unless
  you chose "Always allow" for it. Memories are the exception: Ray saves those by itself.
* Marking a task done through Ray had never worked, even before tonight. It does now.
* Grok can search the web but not open individual pages. Opening one asks for a permission
  nobody can give in the background, and that cancelled about a third of its answers.
* Codex cannot be fully closed off. It always loads `~/.codex/AGENTS.md`, and Ray can only
  tell it to set that aside. In chat it cannot change files, but it could read them.
* Your uncommitted edit to `scripts/ray` was already there when I started. It is included in
  the first commit.
* The first answer after a restart can take about five seconds longer while Gemini's busy
  model is tried.
* No Ponytail or prompt-saving skill is installed, so none was used. I used the frontend
  design and data visualisation skills.
