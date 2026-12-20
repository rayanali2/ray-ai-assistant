# Ray — Development Roadmap

## Purpose

This document defines the implementation order for Ray.

**This document is the canonical development order.** Where `docs/01` and `docs/14`
previously listed their own priority orders, they now defer to this file.

The goal is a working personal AI assistant as quickly as possible, on a structure that
allows future expansion. Each phase produces a usable improvement, and no phase breaks a
previous one.

---

# Development Strategy

* Build incrementally. One working component at a time.
* Every phase ends with: it runs, it is tested, its docs are updated, and it can be
  demonstrated.
* Do not build advanced features before the foundation exists.
* **Voice is architected from Phase 1 and implemented progressively** (ADR-0009). No
  phase blocks on voice quality, and no phase leaves voice impossible to add.

Technical decisions referenced below are recorded in `docs/adr/`.

## Current implementation summary

Phases below record the delivery sequence, not a promise that every original design
goal is verified on every platform. Main includes Electron (v0.2.1 release), Mac
user-local bootstrap/automatic provider selection, official Claude/Codex CLI
providers, ffmpeg decoding for local STT, live Google Calendar/Notion adapters,
and per-model Gemini quota cooldown/fallback. The main screen is now one voice-first
view around a WebGL core, and Ray asks, chooses and delegates across Claude, ChatGPT,
Grok, Devin and Gemini (ADR-0023). See README for current commands.
Docker installation and model/account setup still require user action.

---

# Phase 0 — Decisions and Scaffolding

## Goal

Resolve every open technical decision and stand up the development environment before
any feature code is written.

## Tasks

* Architecture Decision Records for all major choices (ADR-0001 … ADR-0014)
* Update `/docs` to match the decisions (schema, API, UI, integrations, security)
* `docker-compose.yml` with PostgreSQL + pgvector
* Backend and frontend project skeletons
* `.env.example` documenting every variable
* Linting, type checking, tests, and CI wired up
* Pre-commit hooks
* `README.md` with a working quickstart

## Completion Criteria

* every contradiction in the documentation is resolved and recorded
* `docker compose up` plus one dev command boots an empty frontend and backend
* CI is green on an empty project

---

# Phase 1 — Foundation

## Goal

Create the basic Ray application structure with the real data model in place.

## Tasks

* Full V1 database schema (`docs/06`) with the first Alembic migration
* Seed script creating the single local user
* FastAPI application with health, config, and the single-user auth dependency
  (ADR-0006)
* Typed frontend API client generated from OpenAPI
* Jarvis-style dashboard shell: status bar, conversation area, panel rail
* **Voice architecture stubs:** `ray/voice/` interfaces, modality-aware core contract,
  `speech_text` on the message model (ADR-0009)

## Completion Criteria

Ray can:

* run locally from a clean clone by following the README
* display the dashboard
* communicate between frontend and backend against real seeded data

---

# Phase 2 — Core AI Conversation

## Goal

Create the main Ray interaction system.

## Tasks

* `LLMProvider` abstraction with the Gemini and Ollama adapters, plus a `mock` provider
  that terminates the fallback chain (ADR-0001, ADR-0015). Groq remains deferred;
  routing now uses the configured provider chain, including subscription CLIs.
* Executive Agent in single-agent mode (no routing yet)
* `POST /chat/message` streaming over SSE (ADR-0007)
* Conversation and message persistence, conversation history
* Retrieval and embedding *interfaces* only — `NullRetriever` returns nothing and the
  `memory` trace event is emitted with `count: 0`, so Phase 3 is a swap rather than a
  change to the pipeline
* Chat UI with markdown, code formatting, and streaming rendering
* **Voice round trip using browser STT/TTS fallbacks** — low quality, but Ray can be
  spoken to and can speak back

## Completion Criteria

User can:

* open Ray, type or speak a message, and receive a streamed response
* continue and revisit conversations
* switch LLM provider with one environment variable
* run Ray with **nothing** configured and still get an answer that explains what to
  configure

---

# Phase 3 — Memory System

## Goal

Give Ray persistent knowledge that measurably changes its answers.

## Tasks

* Local embeddings (ADR-0003) and the `memories` table with an HNSW index, with a
  dependency-free hashing backend so CI exercises real similarity without torch
  (ADR-0016)
* Write path: extraction, importance scoring, dedupe and merge (ADR-0013), running
  **after** the response is streamed so learning never adds latency
* Retrieval: hybrid similarity + importance + recency + usage scoring, ranked in SQL
* Context assembly with a token budget, dropping whole memories rather than truncating
* Memory API and Memory view: search, edit, delete, disable categories, view provenance
* `docs/15` evaluation set covering memory behaviour, run through the real pipeline

## Completion Criteria

* in a brand-new conversation Ray correctly answers "what am I working on?"
* deleting a memory immediately stops Ray using it
* the evaluation set passes

---

# Phase 4 — Agent System and Tool Manager

## Goal

Create specialized Ray capabilities behind one conversational surface.

## Tasks

* Agent base class and registry (ADR-0005)
* Planning, Coding, Learning, and Research agents; memory exposed as a service and a
  tool rather than an agent
* Executive routing via function calling, single-agent by default, explicit fan-out for
  cross-domain requests (ADR-0008)
* Tool Manager: registry, permissions, timeouts, error normalisation, activity logging
* Approval gate and approval cards for side-effecting tools (ADR-0014)
* Internal tools: tasks, projects, calendar, memory
* Agent Status panel and agent trace visualization

## Completion Criteria

* Ray routes requests to the appropriate agent and says which one it used
* the "Plan my week" user flow from `docs/13` works end to end
* no side-effecting tool can run without explicit approval
* the agent, tool, and approval test suites pass (ADR-0017)

## Status

Complete. The routing, specialist agents, Tool Manager, approval gate, and trace/approval UI are wired into the conversation and memory pipeline.

---

# Phase 5 — Productivity Surfaces and Integrations

**Status: complete.** Google Calendar now supports installed-app OAuth/PKCE,
live schedule reads and approved create/update/delete; Notion supports paginated
search/read and approved create/append. Local calendar/ICS and Obsidian remain the
local-first defaults. Live account verification requires user-supplied credentials.

## Goal

Connect Ray with the user's existing tools, in priority order (ADR-0010).

## Tasks

* Task, Project, and Calendar views; project dashboards with progress
* **GitHub (priority 1):** read-only repository tree, file contents, commits, issues
* **Calendar (priority 2):** local calendar as default, ICS import/export, optional
  live Google Calendar OAuth reads and approved create/update/delete (not background sync)
* **Knowledge (priority 3):** Obsidian vault read/create/link; implemented optional Notion search/read/create/append
* **Local files (priority 4):** read and summarise within allow-listed directories
* Integration API and a settings page with per-integration permission controls

## Completion Criteria

* Ray answers "what should I work on next in Starfall Sprint?" using the real repository
* Ray can view and create calendar events, with creation gated by approval
* integrations fail loudly and explain themselves

---

# Phase 6 — Voice Interaction

## Goal

Deliver the voice-first experience properly.

## Status

**Merged.** Optional local STT/TTS and backend wake detection are implemented.
Compressed recordings are decoded by ffmpeg; missing ffmpeg reports a clear error.
The HUD's local path is push-to-talk; browser wake mode uses Web Speech and may send
audio to the browser vendor. Continuous local HUD wake capture remains backlog.

## Tasks

* [x] Local speech-to-text with `faster-whisper`
* [x] Local text-to-speech with Piper
* [x] `/voice/stream` WebSocket for post-activation audio
* [x] Listening / Processing / Responding states in the UI
* [x] Latency tuning on the spoken path
* [x] `scripts/download_voice_models.py` to fetch Piper and pre-load Whisper
* [x] `voice_models_dir` setting so relative `tts_voice` paths resolve correctly
* [x] Wake-word keyword fallback using faster-whisper when `openwakeword` is unavailable

## Sub-phase 6b — Wake Word

* [x] Wake-word detection running in the client (browser `SpeechRecognition` for V1;
  server-side `openWakeWord` is wired behind the same interface)
* [x] Support both "Ray" and "Jarvis" as wake-word aliases (`WakeEvent` records which
  phrase fired); the spoken persona stays "Ray"
* [x] Always-listening indicator and a revocable microphone permission
* [x] Barge-in (interrupting Ray while it speaks)
* [x] Usable server-side keyword fallback without a dedicated wake-word model

## Completion Criteria

* [x] `uv run python scripts/download_voice_models.py` downloads the required voice model(s)
  and the local STT/TTS pipeline runs
* [x] the user says "Ray" or "Jarvis", speaks a request, and hears a natural spoken answer
* [ ] Continuous local HUD wake capture with no vendor audio upload before activation

---

# Phase 7 — Advanced Dashboard

## Goal

Complete the Jarvis-style experience.

## Status

Completed. The dashboard now acts as a live HUD: voice state, pending approvals,
active agent, and agent pipeline are visible at a glance.

## Tasks

* [x] HUD design pass: dark theme, glow, system panels
* [x] `DashboardContext` sharing health, voice state, active agent, and pending approvals
      across the dashboard without prop drilling
* [x] Cinematic reactor-inspired ambient visuals (`Reactor`) driven by voice/trace state
      (`idle`, `armed`, `listening`, `thinking`, `speaking`, `approval`) with
      `prefers-reduced-motion` support
* [x] Agent flow visualization (`AgentFlow`) inside `AgentTrace` showing routing,
      recall, agent, tools, and reply stages
* [x] Richer status bar with live voice state, active agent, pending approvals, DB, and
      provider indicators
* [x] Project, memory, and learning panels with progress, categories, and deadlines
* [x] Purposeful motion only; empty states on every panel
* [x] Keyboard-first navigation (`/` or `Ctrl/Cmd+K` to focus composer, `Escape` to stop,
      `Ctrl/Cmd+Shift+L` to toggle armed)

## Completion Criteria

* [x] voice state, pending approvals, and active agent are visible in the status bar
* [x] the reactor reflects Ray's current state with reduced-motion support
* [x] the agent trace shows a clickable pipeline diagram for every assistant turn
* [x] the dashboard is portfolio quality and `docs/09` completion criteria are met

---

# Phase 8 — Self Improvement and Hardening

## Goal

Make Ray easy to keep improving, and safe to rely on.

## Tasks

* [x] Structured logging, error taxonomy, and secret redaction (`ray/logging_config.py`, `ray/services/errors.py`)
* [x] Integration health checks with self-diagnosis messaging (`/health` diagnostics map, `/system/diagnostics`)
* [x] "Ray, this workflow is annoying" → improvement task flow (`feedback.create_improvement_task`, `docs/04`)
* [x] Configuration management UI (`/settings` profile, preferences, and settings editor)
* [x] Full data export and backup (`/system/export`, download JSON from `/settings`)
* [x] Release tagging and changelog per `docs/13` (`backend/scripts/release.py`, `CHANGELOG.md`, `ray/version.py`)

## Completion Criteria

* [x] all backend checks pass (ruff, mypy, lint-imports, pytest)
* [x] all frontend checks pass (lint, typecheck, vitest, build)
* [x] OpenAPI and API types regenerated from the updated schema
* [x] README/setup docs cover the new voice setup and export/diagnostics paths where relevant

---

# Development Priorities

1. Working application
2. AI conversation
3. Memory
4. Agents
5. Integrations
6. Voice quality and wake word
7. Visual polish
8. Advanced automation

Voice *architecture* is not in this priority list because it is a Phase 1 constraint,
not a later feature.

---

# Testing Requirements

Every major feature ships with:

* functionality tests
* error-handling tests
* updated documentation
* additions to the evaluation set in `docs/15` where AI behaviour is involved

Do not add features that break existing functionality.

---

# Free Technology Requirement

Prefer free APIs, open-source tools, local solutions, and free hosting tiers. Avoid paid
dependencies, subscriptions, and vendor lock-in. Any unavoidable paid dependency must be
identified, justified, and approved before adoption.

---

# Definition of Complete Version 1

Ray V1 is complete when:

* the user can interact through text and voice
* Ray remembers user context and uses it
* Ray manages tasks, schedules, and projects
* Ray assists with coding, teaching, and research
* Ray connects to external tools through the Tool Manager
* Ray explains which agent, tool, and memories it used
* Ray has a polished Jarvis-inspired dashboard
* Ray runs locally with no paid services

---

# Phase 9 — Specialized Agents

## Goal

Add new domains once routing and the existing agent/tool model are solid.

## Status

Complete. Fitness, content, and finance agents are code modules with their own tools.
Each domain reuses the `Task` table as a lightweight local journal, so no new migration
was required for Phase 9.

## Tasks

* [x] `fitness` agent with `fitness.log_workout`, `fitness.list_workouts`, `fitness.get_progress`
* [x] `content` agent with `content.create_idea`, `content.list_ideas`, `content.create_draft`, `content.list_drafts`
* [x] `finance` agent with `finance.record_transaction`, `finance.list_transactions`, `finance.get_summary`
* [x] Domain tools registered in `ToolManager` and routed through the approval gate
* [x] Specialist agents added to orchestrator constructor map and executive delegation prompt
* [x] Router keyword rules for workout, content, budget/spending triggers
* [x] Tests covering each domain tool and routing

## Completion Criteria

* [x] user can say "I ran 5 km" and the fitness agent logs it pending approval
* [x] user can create content ideas/drafts and the content agent lists them
* [x] user can record income/expenses and ask for a spending summary
* [x] routing reaches the right specialist from natural keywords
* [x] all backend checks pass

---

# Phase 10 — Desktop Packaging

## Goal

Hide the terminal/Docker/backend/frontend setup behind a one-click installable app.

## Status

Electron desktop packaging is implemented: unsigned arm64/x64 DMG/ZIP (v0.2.1),
tray/menu, checkout installer, global voice shortcut and managed-runtime PATH.
Docker Desktop/Apple tools can require user interaction; runtimes are not bundled.
The shell `.app` builder remains a lightweight alternative. Linux has AppImage
packaging; native macOS behavior still needs platform-specific verification.

## Tasks

* [x] `scripts/ray` CLI: `install`, `start`, `stop`, `status`, `logs`
* [x] `scripts/ray install` bootstraps Docker Postgres, `uv sync`, `alembic upgrade`, `seed.py`, `pnpm install`
* [x] `scripts/ray start` launches backend + frontend, waits for health, and opens the HUD
* [x] `scripts/build-macos-app.sh` creates a double-clickable `/Applications/Ray.app`
* [x] `scripts/build-linux-desktop.sh` installs a `.desktop` launcher entry
* [x] `scripts/Ray.bat` Windows launcher stub
* [x] README quickstart updated to the one-command flow
* [x] `scripts/ray doctor` and `scripts/ray init --preset` for quick onboarding
* [x] `install.sh` / `install.ps1` one-liner entry points

## Completion Criteria

* [x] one command installs deps, starts Postgres, migrates, seeds, and launches the HUD
* [x] macOS `.app` and Linux `.desktop` launchers are generated from the repo

---

# Phase 11 — JARVIS Finish

## Goal

Polish Ray into a cohesive personal assistant: JARVIS-style personality, broad free
built-in skills, autonomous scheduled workflows, and a refined install/desktop experience.

## Status

The delivered HUD, utilities, workflows and Electron shell are merged into `main`.
Remaining items and verification limits are listed below; this is not a claim that
all original voice/privacy or platform goals are complete.

## Tasks

* [x] JARVIS-style wit and sign-offs injected into the executive prompt
* [x] Built-in utility skills: time/date, weather, news, web search, Wikipedia, dictionary, calculator
* [x] Built-in system skills: system info, open URL with approval
* [x] Autonomous scheduled workflows (`Workflow`/`WorkflowRun`) with a background scheduler
* [x] Workflows UI for create/edit/run/inspect in the dashboard
* [x] `scripts/ray doctor` and `scripts/ray init --preset` onboarding commands
* [x] `install.sh` / `install.ps1` one-liner entry points
* [x] macOS `.app` icon resource and `CFBundleIconFile`
* [x] Electron desktop shell with checkout onboarding, menu-bar/tray presence, global voice shortcut and unsigned macOS DMG/ZIP packaging

## Backlog / Future

* Bundled PostgreSQL to remove the Docker dependency
* Desktop auto-update (menu-bar / tray presence is implemented)
* Signed, notarized macOS releases and Windows installer
* Linux Flatpak distribution (AppImage packaging is available for local verification)
* "Ray" and "Jarvis" wake-word aliases with per-alias confirmation tones
* Additional capabilities for the existing fitness, content and finance agents
* Continuous local HUD wake-word capture (browser wake currently uses Web Speech)

---

# Backlog Process

Directions that are not yet in a phase live as short notes in this repo's issue tracker
or as `## Future` subsections inside ADRs. A direction is only promoted into a phase when
it has clear entry criteria and does not destabilize the current phase.

## Next phase: agents away from this Mac

Not built, and nothing today depends on it. The goal is to start and follow work from a phone
or another computer while Ray stays the one place that plans, approves and remembers.

What it can build on: durable jobs with leases, the approval gate, per-job branches, and the
FirstMate and Codevisor hand-offs.

Order, each step useful alone:

1. **Read-only status from elsewhere.** Needs a signed-in, encrypted route to this Mac. Ray
   listens on this machine only, and that stays the default.
2. **Approvals from elsewhere**, for a named device that can be revoked, showing the same exact
   payload as here.
3. **Remote runners** that lease a job, receive one repository and a task, and return a branch.
   They never receive notes, memory, mail or sign-ins.
4. **Several runners** with limits on cost and count for each job.

To decide first: how a device proves who it is, what a lost device can do, and who pays for
remote machines. No public address, paid service or wider permission without the owner's say.
