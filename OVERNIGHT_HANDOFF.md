# Ray handoff, 19 December 2026

Everything from the overnight brief and the follow-up list, in its current state.

**Merged into `main`** through [pull request 29](https://github.com/rayanali2/ray-ai-assistant/pull/29),
with every GitHub check passing. After the merge, all six accounts answered again and the
original conversations, memories and tasks were all there.

## Try it

1. Open **Ray.app**, or http://localhost:3000. If Ray is not running, run
   `./scripts/ray start` in `~/ray-ai-assistant`.
2. Press the microphone and ask "What's on my task list?"
3. Try "Ask Neon to explain black holes simply", "Ask Grok what's in the news today", or
   "Ask Claude and ChatGPT which is better, tabs or spaces".
4. Say "Add a task called finish my essay". Ray shows it and waits for **Approve**.
5. Press the chart button for **Usage**.

On another machine: clone the repository, then `./scripts/ray install --voice` and
`./scripts/ray start`.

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

Each "yes" is a real question, asked by name in Ray and answered by that account.

| Account | Works | Plan | Allowance |
|---|---|---|---|
| Claude | Yes | Claude subscription | Read from Claude |
| ChatGPT (Codex) | Yes | ChatGPT subscription | Read from Codex |
| Antigravity, which runs **Gemini Neon** | Yes | Google AI Pro | Read from Antigravity |
| Grok | Yes | X Premium | Noted by hand |
| Devin | Yes | Devin Teams | No fixed limit on the free model Ray uses |
| Gemini | Yes | API key, separate from Google AI Pro | Not reported |
| Ollama | Not running | Runs on this Mac | None |

What the vendors publish, checked on 19 December:

* **Grok:** one weekly allowance shared by every Grok product. xAI gives no size. Grok's own
  `/usage` screen shows the percentage, but Ray cannot read that screen, so it is noted by
  hand under Usage.
* **Devin Teams:** no allowance per person. Paid models draw on the team's shared credits.
  Ray uses `swe-2-1-low`, which Devin lists as free on this account.
* **Google AI Pro:** refreshes every five hours up to a weekly limit. Google gives no
  figures, but Antigravity reports the percentage left and Ray reads it.

Nothing was bought. Ray turns off Antigravity's paid credits for every request it makes.

## Test results

| Check | Result |
|---|---|
| Backend tests | 467 passed |
| Frontend tests | 84 passed |
| Desktop tests | 7 passed |
| Lint, formatting, types, import rules | Clean |
| Production build, migration on an empty database | Pass |

**Voice, in Ray.app with the Mac's own microphone:** permission, listening and the spoken
answer worked. The first question was heard as German, because Ray guessed the language each
time. It now expects English and uses a stronger model, which got 8 of 8 noisy recordings
right. A person has not yet repeated the test since that fix.

## Your database is closed to your network

Ray's web page and its database used to be open to anyone on the same Wi-Fi. The page was
fixed overnight. The database was recreated on 19 December so that only this Mac can reach
it. Every table matched before and after, and a connection to the Mac's network address was
refused.

* `ray-postgres` is the live one. `ray-postgres-old` is the previous container, kept and
  stopped. They share the same data, so **never start both**.
* A backup from just before the change, restored and compared to prove it works, is in
  `~/.local/share/ray-backup-2026-12-19-before-port-change`.

## I damaged your Ray database overnight, and recovered it

Early in the night I ran the existing test suite. It used the database named in `.env`,
which is your real one, and it deletes every table when it finishes. Your conversations,
messages, memories and tasks were dropped.

I recovered them from the database's own write log. All 3 conversations, 21 messages, 3
memories, 3 tasks and 1 user are back, and their checksums match. Backups are in
`~/.local/share/ray-recovery-2026-12-19`. They are private. Delete them once you are happy.

The test suite now refuses to run against any database not named `*_test`.

## Changes on your Mac

* `.env`: six lines added for your vault, this project folder, and local voice. The previous
  file is in the recovery folder. To let Ray work in other projects, add their folders to
  `RAY_PROJECT_ROOTS`, separated by commas.
* Speech packages in `backend/.venv`, a voice in `~/.local/share/ray/voices`, and a speech
  recognition model in the Hugging Face cache.
* Docker Desktop and the `ray-postgres` container are running. Both were stopped before.
* Homebrew installed `antigravity-cli`, and you signed in to it.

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
* Antigravity always loads `~/.gemini/GEMINI.md` in the same way. Ray blocks every file,
  command and web tool for it, and in tests it could not read a private file when told to.
* macOS called Ray.app "damaged" because the download is unsigned. Your copy matched the
  0.2.2 release on GitHub exactly, so its download block was removed and it was signed
  locally. A new download will need the same two commands, which are in the README.
* Your uncommitted edit to `scripts/ray` was already there when I started. It is included in
  the first commit.
* The first answer after a restart can take about five seconds longer while Gemini's busy
  model is tried.
* No Ponytail or prompt-saving skill is installed, so none was used. I used the frontend
  design and data visualisation skills.
