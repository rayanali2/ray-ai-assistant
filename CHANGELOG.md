# Changelog

All notable changes to Ray are documented in this file. Releases are tagged from
`main`. Backend/frontend version maintenance uses
`cd backend && uv run python scripts/release.py <version>`; desktop tag builds
derive their app version from the `v*` tag independently.

## Unreleased

* **Work that outlives a conversation.** Background jobs survive a restart, each on its own
  branch, with your project's checks and a secret scan before they count as finished.
* **Plans.** Say everything on your mind. Ray saves it as one plan, starts nothing until you
  approve, and keeps the dates you gave.
* **Planner** at `/planner`, in the "…" menu: the week, projects, your own tasks, and a brain
  dump you type or speak.
* **Ray repairs itself.** It drafts the change, has a coding account make it on a branch, runs
  the checks, and activates it only when you approve. `scripts/ray-release` backs up the
  database, goes back by itself if the new version is unhealthy, and can undo it later.
* **Desktop companion**: a small window beside your other work that shows jobs and approvals.
* Hand-offs to FirstMate and Codevisor, and several Claude accounts (`RAY_CLAUDE_PROFILES`).
* Gmail search, read and draft through the Gmail connection of your ChatGPT account. Ray
  cannot send.
* Reading and, with approval, using other Mac apps and the browser.
* Unattended work before a weekly allowance resets, off by default. See `docs/sleepytoken.md`.

* **A new main screen.** One animated brain, the AI accounts in orbit around it, and the
  words being said. Listening, thinking, speaking and approval follow the real pipeline.
  Usage and conversation open over it. The telemetry panels and status bar are gone.
* **Orchestration across real accounts** (ADR-0023): Claude, ChatGPT, Grok, Devin and
  Gemini, plus Gemini Neon through Antigravity on a Google AI Pro plan. Ask one by name, ask
  several at once, or let Ray choose. A named account is never replaced by another.
* Coding work for Claude or ChatGPT in a separate checkout, approved each time and left on
  its own branch.
* Obsidian notes: matching sections only, searched locally, capped and redacted.
* Usage ledger with calls, reported tokens and allowances, each labelled by source.
* `mock` replies are never a fallback.
* Ray stops listening when you stop talking, and local voice shares the conversation.
* `scripts/ray start` updates the database first.
* Fixed: the test suite could drop the tables of the configured database. It now refuses
  any database not named `*_test`.
* Google Calendar installed-app OAuth/PKCE, private token refresh, approved event
  writes and merged dashboard reads; Notion paginated search/read and approved writes.
* Gemini per-model quota cooldowns, configurable Flash Lite fallback, quota/reset
  diagnostics and explicit mock notices for agent replies only.
* Trace attribution uses the actual answering provider, not the configured primary.
* Documentation reconciled with current bootstrap, voice privacy and release behavior.
* Fixed: marking a task done, or changing one, always failed after you approved it.
* Fixed: spoken names such as "Claude" and "Grok" were misheard as "clock" and "Grock".
* Fixed: searching your notes on request ignored the vault set in `.env`.
* Ray may only say something is done when a tool did it. It can now also add
  events, workouts, spending and learning progress, after you approve.
* Security: the web page listened on every network interface and added Ray's token to any
  request. It now listens on this machine only and refuses requests made by other websites.
  New databases are limited to this machine too.
* Fixed: after Stop, the next answer also answered the question that was stopped.
* Long answers get more of the screen and start at their first line.
* Usage reads what is left on Antigravity. For accounts Ray cannot read, it says what the
  vendor publishes about the plan and where the real figure is shown.
* Fixed: days and times were counted in UTC unless a timezone was set, so evening requests
  appeared under tomorrow. Ray now uses this computer's timezone.
* Fixed: local speech recognition guessed the language each time and could hear a short
  English question as German. It now expects English, or the language in
  `RAY_STT_LANGUAGE`.
* Fixed: the launcher could mistake another container, such as a stopped copy named
  `ray-postgres-old`, for its own database.
* Fixed: the installer test failed on a Mac that has Docker Desktop.
* Approvals name the task and date in words, and no longer cover the answer to a newer question.

## [0.2.1]

* Desktop release app metadata and artifact names now derive from the release tag,
  avoiding DMGs named with an older static package version.
* The Mac app manages a local checkout with user-local runtime bootstrap, optional
  Gemini key onboarding, provider diagnostics and official subscription CLI support.
* Local STT decodes WebM/Ogg/MP4 using ffmpeg; Ollama streaming can fall back on
  retryable HTTP failures before any output.
