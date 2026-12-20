# Ray, a personal AI assistant

![Ray's main screen: a glowing brain with each connected AI account in orbit around it](docs/images/ray.jpg)

Ray is one voice assistant for every AI account you already have. Ask it something and it
answers, hands the work to Claude, ChatGPT, Grok, Devin or Gemini, or asks several at
once. It knows your tasks, calendar, memories and Obsidian notes, and it shows who
answered and what that used.

It is built for one person and runs on your own computer. It uses the sign-ins and plans
you already have, and their limits still apply.

> **Where it stands:** the Mac app is unsigned and manages a separate checkout. Docker is
> required. In the app, voice is push-to-talk through local speech models. See the
> [changelog](CHANGELOG.md), the [roadmap](docs/10%20Development%20Roadmap.md) and the
> [decision records](docs/adr/).

---

## What Ray does

| Capability | Description |
|---|---|
| **Conversation** | Voice first, with typing always available |
| **Delegation** | Asks the AI account you name, or picks one. Can ask several at once and hand coding work over on a separate branch |
| **Second brain** | Searches your Obsidian vault on this machine and sends only the few matching lines |
| **Usage** | Records calls and tokens, and shows the allowance left where an account reports it |
| **Memory** | Remembers projects, goals, preferences, and learning progress, and uses them automatically |
| **Planning** | Tasks, deadlines, priorities, scheduling, and time blocking |
| **Coding mentorship** | Understands active projects and teaches rather than replacing the user's work |
| **Learning** | Explains, quizzes, tracks proficiency, and adapts depth accordingly |
| **Research** | Turns open-ended curiosity into structured, actionable plans |
| **Fitness** | Logs workouts, tracks progress, and flags recovery notes |
| **Content** | Captures ideas, drafts posts, and repurposes across formats |
| **Finance** | Tracks income/expenses and summarises spending locally |
| **Transparency** | Always reports which agent, tools, and memories produced an answer |

---

## Architecture at a glance

```
        Voice / Text
             │
   Next.js, one screen
             │  REST + SSE
       FastAPI backend
             │
          Ray Core            context assembly, orchestration, trace
             │
      Executive Agent         answers, or hands over
             ├── AI accounts  Claude, ChatGPT, Grok, Devin, Gemini, Antigravity, Ollama
             │
  ┌──────────┼──────────┼──────────┬──────────┬──────────┬──────────┐
Planning  Coding  Learning  Research  Fitness  Content  Finance  (code modules)
             │
       Tool Manager           permissions, approval gate, error handling
             │
  Adapters → Integrations     GitHub, calendar, Obsidian, local files
             │
  Memory service  ←→  PostgreSQL + pgvector
```

Three rules hold the design together, and are enforced structurally by import rules in
CI:

1. Agents never touch the database — only services do.
2. Agents never touch external services — only the Tool Manager does.
3. Nothing that changes state runs without explicit user approval.

---

## Technology

| Layer | Choice | Why |
|---|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic | Best AI ecosystem; async suits streaming and tool calls ([ADR-0012](docs/adr/0012-backend-stack.md)) |
| Database | PostgreSQL 16 + pgvector | One store for relational data *and* semantic memory ([ADR-0002](docs/adr/0002-postgres-pgvector.md)) |
| AI accounts | The official Claude, Codex, Grok, Devin and Antigravity programs, the Gemini API, Ollama | Your own sign-ins, no extracted credentials ([ADR-0019](docs/adr/0019-subscription-cli-providers.md), [ADR-0023](docs/adr/0023-orchestrating-real-ai-accounts.md)) |
| Embeddings | Local `sentence-transformers` (`all-MiniLM-L6-v2`), with a dependency-free hashing backend | Free, fast, and the memory corpus never leaves the machine ([ADR-0003](docs/adr/0003-local-embeddings.md), [ADR-0016](docs/adr/0016-embedding-backend-fallback.md)) |
| Frontend | Next.js 15, React 19, TypeScript, Tailwind v4, WebGL2 | The brain is drawn directly on the GPU, with no 3D library ([ADR-0011](docs/adr/0011-frontend-stack.md)) |
| Streaming | Server-Sent Events | One-directional flow; plain HTTP, reuses existing auth ([ADR-0007](docs/adr/0007-sse-streaming.md)) |
| Voice | faster-whisper and Piper locally, or the browser's own speech | Voice-first from Phase 1, free, private ([ADR-0009](docs/adr/0009-voice-first-architecture.md)) |

Hosted models and browser speech may send data to external services. For local-only
generation use Ollama with no hosted fallbacks and configure local voice if needed.

---

## Connect your AI accounts

Install the official program for each account you want and sign in once. Ray finds them.

| Account | Install | Sign in | Allowance shown | Notes |
|---|---|---|---|---|
| Claude | `npm i -g @anthropic-ai/claude-code` | `claude auth login` | Read from Claude | Can work in projects |
| ChatGPT | `npm i -g @openai/codex` | `codex login` | Read from Codex | Can work in projects |
| Grok | Grok Build (`grok`) | `grok login` | Enter it yourself | Searches the web and X |
| Devin | Devin CLI (`devin`) | `devin auth login` | Enter it yourself | Reports no token counts |
| Gemini | None | `RAY_GEMINI_API_KEY` in `.env` | Enter it yourself | An API key is separate from Google AI Pro |
| Antigravity | `brew install --cask antigravity-cli` | `agy login` | Read from Antigravity | Gemini Neon, on a Google AI Pro plan. Say "Ask Neon" |
| Ollama | [ollama.com](https://ollama.com) | None | None | Runs on this computer |

An account reads **Connected** only after a real request to it has succeeded. Before that
it says "Signed in, not tested yet". Click its symbol beside the brain and press **Test** to check one.

A subscription is not API credit. Ray uses each vendor's own program, never reads its
stored credentials, and does not get around its limits.

### Asking a particular one

* Say its name: "Ask Grok what happened today", "Claude, read this", "Ask Claude and
  ChatGPT which is better".
* Or click its symbol on the ring. It then gets your questions until you close it. A name
  in the sentence still wins.

An account you named is never replaced. If it fails, Ray says so. If you named nobody and
the allowance is spent or the sign-in is missing, only the stand-in you chose under
**Settings → Who does what** (or in `.env`) takes over, and the screen shows both.

### Working on your code

Set `RAY_PROJECT_ROOTS` to the folders that hold your git repositories, then ask "have
Codex fix the failing test in my-project". Ray shows the project and the exact task and
waits for you. Claude or ChatGPT then works in a separate copy of your last commit, and
its changes are left on a new `ray/…` branch for you to read. Ray never merges. Reading a
project needs no approval.

### Plans, background work and repairs

* "Here is everything on my mind…" becomes one saved plan. Nothing starts until you approve.
* Long work runs in the background and survives a restart. Ask "what is running?", or open
  Workflows. Each job ends on its own branch with its checks listed.
* "Fix your own …" makes Ray draft a repair of itself. Once the checks pass you can ask it to
  activate the repair. To go back, ask Ray, or run `python3 .ray/recover rollback` in Ray's
  folder if it will not open.
* The **Planner** is in the "…" menu.

| To use | Set in `.env` |
|---|---|
| A second Claude account | Sign in with `CLAUDE_CONFIG_DIR=<folder> claude auth login`, then `RAY_CLAUDE_PROFILES=<name>=<folder>` |
| FirstMate | `RAY_FIRSTMATE_DIR=<its folder>`, and `RAY_FIRSTMATE_HOME` for a home of its own |
| Codevisor | Nothing. Ray finds the installed app |
| Gmail | Nothing. Connect Gmail in ChatGPT and sign in to Codex with that account |
| Instinct | `RAY_INSTINCT_CONTACT=<number>`. Ray opens the message and you send it |

Codex and Claude each ask once whether you trust a new project. Ray does not answer for you:
open the program in that project once and decide.

### Your notes

Set `RAY_OBSIDIAN_VAULT` to your vault. Ray searches it on this computer and adds a section
to a question only when it clearly matches, up to `RAY_OBSIDIAN_CONTEXT_CHARS` (1,600
characters). Anything shaped like a credential is removed. The answer lists the notes it
used. Those lines do go to the account that answers.

### Usage and limits

The **Usage** button shows calls and tokens for the last week by account, and the
allowance left with its reset time. Figures are either read from the account, entered by
you, or missing, and each is labelled. Ray does not estimate. Its totals cover what went
through Ray, not what you used elsewhere.

To spend less, Ray uses each account's lighter settings for conversation, makes no
separate routing call, and skips an account whose allowance is used up.

### Choosing the order

`RAY_LLM_PROVIDER` answers, unless **Settings → Who does what** gives that kind of work to
someone else. The stand-in you chose there comes next, or `RAY_LLM_FALLBACK_PROVIDER` if you
chose none. With nothing connected, Ray says it cannot answer. It does not make up replies.

## Quickstart

**Mac users:** [download the v0.2.1 DMG](https://github.com/rayanali2/ray-ai-assistant/releases/tag/v0.2.1)
→ install/open **Docker Desktop** and finish its setup → drag Ray to Applications
→ open Ray → **Install Ray**. No Homebrew is required. Read the unsigned-app and
model-setup notes below. Ray needs a key, a signed-in account or a local model to answer.

### Terminal quickstart (macOS / Linux)

The bootstrap installs user-local uv/Python 3.12 and pnpm/Node 22 as needed. Install
Git and Docker first (Linux also needs curl); macOS can prompt for Apple's Command
Line Tools. Docker must be running. From an existing checkout:

```bash
git clone https://github.com/rayanali2/ray-ai-assistant.git
cd ray-ai-assistant

./scripts/install.sh                # auto-selects a provider only when creating .env
```

If prerequisites are already installed, the equivalent manual flow is:

```bash
./scripts/ray init --preset auto    # gemini key → authenticated CLI → local
./scripts/ray install
./scripts/ray start                 # opens http://localhost:3000
```

One-line installer (macOS / Linux):

```bash
curl -fsSL https://raw.githubusercontent.com/rayanali2/ray-ai-assistant/main/scripts/install.sh | bash
```

Open http://localhost:3000. Tasks, memory, workflows and settings are in the menu at the
top right. `start` also updates the database to match the version you are running. Control the running services with `status`, `stop`, and `logs`.
Run `./scripts/ray doctor` to verify your local setup.

### Install the Mac app

Download the matching **arm64** (Apple Silicon) or **x64** (Intel) `.dmg` from
GitHub **Releases**, or the **Ray-macOS** artifact in the **Desktop** Actions workflow.
Open the disk image and drag **Ray.app** to **Applications**.
Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and finish
its first-run setup before clicking **Install Ray**. Docker is not bundled.

The app is currently unsigned: right-click → **Open** on first launch. If macOS
says it is blocked or **damaged**, check that you downloaded it from this repository,
then run:

```sh
xattr -dr com.apple.quarantine /Applications/Ray.app
codesign --force --deep --sign - /Applications/Ray.app
```

Click **Install Ray** to bootstrap without Homebrew or terminal commands. Ray
installs missing uv/Python 3.12 and standalone pnpm/Node 22 into your home directory
(no sudo), preserving existing compatible tools. If Git/Python is missing on macOS,
accept Apple's Command Line Tools dialog and click Install Ray again when it finishes.
Docker Desktop still requires its own installation/first-run setup: Ray opens its
download page if missing, or starts it and waits when installed.
The desktop download manages a separate checkout rather than bundling the database/runtime.
On launch Ray checks `RAY_HOME`, then `~/Library/Application Support/Ray/config.json`
(`repoPath`), then `~/ray-ai-assistant` and `~/Ray`. If none exists, choose an existing
folder containing `scripts/ray` or click **Install Ray** to run the existing installer
into `~/ray-ai-assistant`. Installation output is displayed in the window; existing
checkouts and configuration are preserved on retry. Desktop installation does not
open a separate browser.

For **real AI chat**, paste an optional **Gemini API key** from
[Google AI Studio](https://aistudio.google.com/) before installing. It is passed to
the installer privately and saved only in the checkout's gitignored `.env` (owner-only
permissions), never in desktop config or logs. Selection order for a fresh install:
Gemini key → signed-in Claude/Codex CLI → local Ollama. Only installed **and logged-in**
CLIs are selected. With neither a key, a signed-in CLI nor a running Ollama/model,
Ray cannot answer and says so; add a key later through
**Preferences → Save key and restart**, or install Ollama and pull `llama3.2`.
The answer shows which account gave it.
No cloud account, subscription login or Ollama model is created automatically.

To use an existing subscription, install/sign in to the official `claude` or
`codex` CLI and use `./scripts/ray init --preset subscriptions` **before** creating
`.env`. On an existing install, edit `.env` instead: `init --force` replaces it.
For Claude-first with Gemini fallback, edit the existing `.env` as shown under
[Gemini quota](#gemini-quota-and-model-fallback), then restart services from the tray.

The tray and normal application menu offer Show, Start/Stop/Restart, logs, doctor
and Preferences (change checkout or Gemini key). **Cmd+Shift+Space** focuses Ray and invokes the
same action as the microphone button; local voice must be configured if Electron
does not provide browser speech recognition. **Cmd+Q** quits the app **without
stopping services**; choose **Quit and stop services** for an explicit shutdown.
Stop uses `scripts/ray stop`: backend/frontend stop, but the PostgreSQL container
remains running. Closing the main window hides it to the tray. Window bounds and
checkout choice are remembered; `RAY_HOME` overrides the saved checkout on launch.
Switching checkouts asks before stopping the previous checkout's services.
Logs live in `~/Library/Application Support/Ray/logs` (service logs in `<checkout>/.ray`).

To build locally on macOS:

```sh
cd desktop
pnpm install
pnpm dist:mac  # unsigned DMG + ZIP, arm64 and x64, in desktop/dist/
```

Linux verification: `cd desktop && pnpm install && pnpm dist:linux`, then run the
AppImage (or `pnpm dev`). Linux uses Ctrl+Shift+Space and stores desktop config/logs
under `~/.config/Ray`. No auto-update, signing or notarization is configured yet.
Tagged builds derive their app/artifact version from `v*` tags (v0.2.1 yields
`Ray-0.2.1-arm64.dmg` / `Ray-0.2.1-x64.dmg`). Local untagged builds currently use
`desktop/package.json`'s 0.2.0; a DMG version is not the backend API version.

### Command reference and troubleshooting

Run these from the checkout containing `scripts/ray`:

| Command | Behavior |
|---|---|
| `./scripts/ray init --preset auto` | Create `.env`; presets: `auto`, `local` (CLI default), `gemini`, `fast`, `subscriptions`; optional `--name`, destructive `--force` |
| `./scripts/ray install [--voice]` | Dependencies, PostgreSQL, migrations and seed; `--voice` adds voice dependencies/models, not ffmpeg |
| `./scripts/ray start [--no-browser]` | Start backend and frontend (Next.js dev server); normal start opens the browser |
| `./scripts/ray stop [--postgres]` | Stop services; optionally stop PostgreSQL too |
| `./scripts/ray status` | Check local ports and backend health |
| `./scripts/ray logs --lines 80` | Print the last service-log lines (not a live follow) |
| `./scripts/ray doctor` | Prerequisite, service, CLI-login, ffmpeg and integration configuration checks |
| `./scripts/ray configure-key` | Save a supplied `RAY_GEMINI_API_KEY` environment value privately; selects Gemini; restart afterward |
| `./scripts/ray connect google` | Start Google consent; requires configured client and local backend on port 8000 |

* Unsigned app blocked: verify the download, then use right-click → Open or the
  `xattr` command above. Signing/notarization are not implemented.
* Install/start fails: complete Docker/Command Line Tools setup, then Retry; use
  tray **Run doctor** / **Open logs folder**. Do not paste keys into logs or tickets.
* No answer: click the account's symbol and press **Test**. It makes one real request
  and shows the reason if that fails.
* Local voice cannot decode a browser recording: install ffmpeg on the service PATH,
  install optional voice models/dependencies, then restart. See local voice below.

### Lightweight macOS launcher alternative

The `.app` wrapper is built after you have run the terminal quickstart once:

```bash
./scripts/build-macos-app.sh     # copies macos/Ray.app to /Applications
```

Run it from Launchpad or Finder; it starts the backend and opens Ray. `Ray.app`
wraps `./scripts/ray start` and references this checkout, so keep the repo in place
or rebuild the app after moving it. If you have not run `./scripts/ray install` yet,
the app will fail to start because dependencies and the database are not initialized.

### Linux desktop entry

```bash
./scripts/build-linux-desktop.sh
```

### Talking to Ray

Press the microphone (or **Cmd+Shift+Space** in the Mac app) and speak. Ray notices when
you stop. The brain shows what is happening: green and moving with your voice while it
listens, pulses along the line to whichever account is working, and movement with each
word while it speaks. It turns amber when something needs your approval.

Spoken questions get spoken answers. The speaker button turns that off. Press the
microphone or Escape to interrupt. Press any letter to type instead.

Browser speech needs a Chromium browser and, in Chrome, sends audio to Google. The Mac app
cannot use it, so **set up local voice for the Mac app**, as below. Nothing leaves your computer with
local voice except the words you said, which go to the account that answers.

#### Running voice locally (no cloud STT/TTS)

Local browser recordings (WebM/Ogg/MP4) also require **ffmpeg** on the service PATH.
On macOS, use a macOS binary linked from [ffmpeg.org](https://ffmpeg.org/download.html)
and place the `ffmpeg` executable in `~/.local/bin` (no Homebrew required), or use
`brew install ffmpeg` if you already use Homebrew. On Debian/Ubuntu, install it with
`sudo apt install ffmpeg`. Restart Ray afterward; `./scripts/ray doctor` reports
whether it is found. The bootstrap installer does not download third-party ffmpeg
binaries automatically. Missing ffmpeg produces a clear voice error, not a bogus
transcription. Raw PCM and WAV input do not require ffmpeg.

Install the optional voice dependencies and download the models once:

```bash
cd backend
uv sync --group voice
uv run python scripts/download_voice_models.py   # caches ~/.local/share/ray/voices
```

Then set in `.env`:

```bash
RAY_STT_BACKEND=local
RAY_TTS_BACKEND=local
RAY_STT_MODEL=small.en    # English. base is a second faster and mishears more
```

`download_voice_models.py` fetches a small Piper voice model and pre-loads the Whisper
`tiny` model so first use is fast. Server-side wake word works without `openwakeword`:
the backend has a faster-whisper keyword spotter when no dedicated `.tflite` model
is installed. However, Ray's own screen is push-to-talk with local voice;
it does not continuously upload local wake-word audio. Browser wake mode uses Web
Speech recognition and may send audio to the browser vendor before activation.
`RAY_WAKE_WORD_MODEL` can select a real openWakeWord model for clients that stream
continuous audio to the local backend.

In **Conversation**, each answer can be opened to show what actually happened: which
account answered, which notes and memories were used, and whether another account failed
first. Every line is recorded by the code that ran the step, so it cannot
be a story the model told.

### What Ray remembers

Ray learns from a conversation *after* it answers, so remembering never costs latency,
and it stores a fact only if it is durable and would change a future answer. Saying
**"Ray, remember that…"** stores something verbatim, no judgement applied.

Everything Ray knows is under **Memory** in the menu: search it
by keyword or semantically with the retrieval scores shown, edit or delete any row, see
where each memory came from and how often it has been used, and switch whole categories
off. Disabling a category stops both retrieval and future writes without deleting
anything; deleting takes effect on Ray's very next answer.

Embeddings run locally. Install the model backend with `uv sync --group embeddings`
(~2 GB of torch); without it Ray falls back to a dependency-free hashing embedder that
matches on shared words rather than meaning ([ADR-0016](docs/adr/0016-embedding-backend-fallback.md)).

### Gemini quota and model fallback

Gemini's free tier has small, model/project-specific limits. For example, a
`gemini-3.6-flash` free-tier project may have only **20 requests/day**. Routing,
tool selection and answer generation can each consume a request; chat turns are
not necessarily one API call. Check AI Studio for your current limits.

On HTTP 429, Ray reads Google's RetryInfo and “retry in” duration and distinguishes
daily from per-minute quota exhaustion. The exhausted model is skipped until its
cooldown expires, without sleeping or making repeated doomed requests. If Google
omits a retry time, daily quota waits until the next midnight Pacific; other rate
limits default to 60 seconds. Cooldowns are in memory and reset on backend restart.

`RAY_GEMINI_FALLBACK_MODELS=gemini-flash-lite-latest` is an ordered, comma-separated
list of cheaper Gemini models tried **only on quota exhaustion**, before leaving
Gemini for `RAY_LLM_FALLBACK_PROVIDER`. Set it to an empty value to disable this
extra attempt. An overloaded model is rested for 5, then 15, then 60 minutes. Flash Lite is an alias like `gemini-flash-latest`; availability and
higher quotas are not guaranteed for every project. Each model has its own
cooldown, and the primary is tried again after its cooldown expires. Once streamed
text has been emitted, Ray never switches models/providers mid-answer.

Health diagnostics (`gemini_quota`) and the Usage screen show the quota/reset reason.

**Subscription users:** prefer the authenticated official Claude CLI as primary,
with Gemini as a fallback, rather than spending the free Gemini quota on every turn:

```dotenv
RAY_LLM_PROVIDER=claude_cli
RAY_LLM_FALLBACK_PROVIDER=gemini,ollama
RAY_GEMINI_FALLBACK_MODELS=gemini-flash-lite-latest
```

Install/sign in to `claude` separately (see subscription-provider setup). No API
key is required for Claude CLI; the Gemini fallback still requires
`RAY_GEMINI_API_KEY`.

### Google Calendar and Notion integrations

Local calendar/ICS and Obsidian remain available without cloud credentials. Cloud
reads go to the selected service; writes always require explicit approval in Ray,
even if a tool has an "always allow" permission.

**Google Calendar**

1. Create a project in [Google Cloud Console](https://console.cloud.google.com/),
   enable **Google Calendar API**, and configure the OAuth consent screen: choose
   **External**, add yourself as a **test user** while the app is in testing.
2. Create an OAuth client ID of type **Desktop app**. Set these values in the
   checkout's gitignored `.env` (not in the credentials-reference field in Settings):
   ```dotenv
   RAY_GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com
   RAY_GOOGLE_CLIENT_SECRET=your-client-secret
   ```
3. Restart Ray, then run **`./scripts/ray connect google`**, or open
   **Settings → Integrations → Connect Google Calendar**. Consent opens in your
   browser and redirects to `http://127.0.0.1:8000/integrations/google/callback`.
   Keep the local backend running during this step; return to Ray and refresh
   Settings after the success message. Remote-only deployments are not supported
   by this installed-app loopback flow.
4. Ray requests only `https://www.googleapis.com/auth/calendar.events`, uses
   single-use state and PKCE, and saves refresh/access tokens in
   `~/.local/share/ray/google-calendar.json` with mode **0600** (override the data
   directory with **`RAY_DATA_DIR`**). Tokens are not returned to the browser or agents.
   Access tokens refresh automatically. Re-run the connect command if access is
   revoked; Google testing-mode refresh tokens can expire after seven days.

Upcoming Google events appear beside local events in the dashboard schedule.
The Planning agent has `google_calendar.list`, `.create`, `.update`, and `.delete`
tools. The default calendar is `primary`; an integration's optional
`config.calendar_id` selects another calendar. This is live access, not a
background/bidirectional database sync. Google failures leave local events intact.
To disconnect, revoke Ray in your Google account and remove its local token file;
you can also disable the integration in Settings.

**Notion**

1. Visit [notion.so/profile/integrations](https://www.notion.so/profile/integrations),
   create an **internal integration**, and give it read/insert/update capabilities.
2. Set **`RAY_NOTION_TOKEN`** in `.env` to its internal integration secret and
   restart Ray. For each target page/database, use **••• → Connections** to share
   it with the integration. An API token alone does not grant page access.
3. In **Settings → Integrations**, add **Knowledge → Notion**, then **Check**.
   Leave the credentials reference empty to use `RAY_NOTION_TOKEN`, or supply an
   environment-variable reference (never paste the secret into that field).
4. Ask the Research agent to search/read shared pages/databases, create a page, or
   append text. Tools are `notion.search`, `.read`, `.create`, and `.append`.
   Creation takes a parent page/database ID; for a database, provide its title
   column name with `title_property` (default `Name`). Database templates/required
   custom properties are not inferred. Reading converts paginated/nested blocks
   to Markdown; writes insert plain-text paragraphs, not a Markdown parser.

Notion uses API version `2022-06-28`, follows pagination, and honors `Retry-After`
on 429s with bounded retries. Long throttling reports an error rather than hanging.
`ray doctor`, `/health` diagnostics, and Settings expose local configuration
status; **Check** verifies live credentials/access. No credentials are bundled.

### Health, export, and releases

* `GET /health` returns a compact diagnostics map (database, LLM, voice, integrations).
* `GET /system/diagnostics` gives a detailed self-diagnosis with actionable suggestions.
* `GET /system/export` returns a complete, user-owned JSON snapshot of all Ray data.
* `backend/scripts/release.py` bumps the version across `pyproject.toml`, `ray/version.py`,
  and `frontend/package.json`, prepends the changelog, and optionally tags the release.

Streaming can also be watched from the terminal:

```bash
curl -N -H "Authorization: Bearer $RAY_API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"message":"Hello"}' http://127.0.0.1:8000/chat/message
```

### Development

```bash
# From repo root; tests drop every table, so they refuse any database not named *_test.
(cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy ray scripts && uv run lint-imports)
(cd backend && RAY_TEST_DATABASE_URL=postgresql+asyncpg://ray:ray@localhost:5433/ray_test uv run pytest -q)

# Behavioural evaluation: does memory actually change Ray's answers? (docs/15)
(cd backend && RAY_TEST_DATABASE_URL=postgresql+asyncpg://ray:ray@localhost:5433/ray_test uv run pytest tests/eval)

# Frontend: regenerate the API types after changing a response shape
(cd frontend && pnpm generate:api && pnpm lint && pnpm typecheck && pnpm test)

# Optional: run the same checks on every commit
pre-commit install
```

The import boundaries from ADR-0012 (`agents/` may not import `db/`; only `services/`
touches the database) are checked by `lint-imports` in CI, so the layering cannot rot
quietly.

---

## Privacy

* Memory, notes and their search stay on this machine. The memories, note excerpts and tool
  results that match a question are sent with it to the account that answers.
* To keep everything here, use `RAY_LLM_PROVIDER=ollama`, `RAY_ORCHESTRATION=fixed` and no
  fallback; browser speech and cloud integrations are separate
  network paths. Browser speech may send audio before wake activation; local STT/TTS
  stays on the machine.
* The API binds to `127.0.0.1` by default. `/health` is public; Google OAuth callback
  is bearer-exempt but protected by expiring state and PKCE. Other application routes
  require a bearer token (FastAPI also exposes its generated API docs).
* No secret is ever stored in the database — only a reference to where it lives.

Details in [`docs/12 Security and Privacy`](docs/12%20Security%20and%20Privacy.md).

---

## Documentation

`/docs` is the source of truth for *what* Ray is. `/docs/adr` is the source of truth for
*how* it is built and *why*.

| | |
|---|---|
| [00 Vision](docs/00%20Vision.md) | What Ray is for |
| [01 Product Requirements](docs/01%20Product%20Requirements.md) | Functional requirements and MVP criteria |
| [02 Technical Architecture](docs/02%20Technical%20Architecture.md) | System structure |
| [03 Agent Specifications](docs/03%20Agent%20Specifications.md) | Each agent's purpose, tools, and limits |
| [04 Integrations and Tool System](docs/04%20Integrations%20and%20Tool%20System.md) | Tool Manager, adapters, priority |
| [05 Memory System](docs/05%20Memory%20System.md) | Memory model and behaviour |
| [06 Database and Data Model](docs/06%20Database%20and%20Data%20Model.md) | Schema |
| [07 Learning and Teaching System](docs/07%20Learning%20and%20Teaching%20System.md) | How Ray teaches |
| [08 API Specification](docs/08%20API%20and%20Backend%20Interface%20Specification.md) | Endpoints and streaming contract |
| [09 UI and UX Specification](docs/09%20UI%20and%20UX%20Specification.md) | Dashboard and components |
| [10 Development Roadmap](docs/10%20Development%20Roadmap.md) | **Canonical phase order** |
| [12 Security and Privacy](docs/12%20Security%20and%20Privacy.md) | Data handling and approval model |
| [13 Testing and Deployment](docs/13%20Testing%20and%20Deployment.md) | Testing strategy and release process |
| [15 Evaluation](docs/15%20Evaluation.md) | How AI behaviour is measured |
| [ADRs](docs/adr/) | Every resolved technical decision |
