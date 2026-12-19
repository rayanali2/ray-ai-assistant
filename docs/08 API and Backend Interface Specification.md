# `/docs/08 API and Backend Interface Specification.md`

# Ray — API and Backend Interface Specification

## Purpose

This document defines how Ray's internal systems communicate.

The backend is responsible for:

* receiving user requests
* managing conversations
* coordinating agents
* accessing memory
* managing projects/tasks
* connecting external tools

The API should be modular so new agents and integrations can be added without rebuilding the system.

---

# Backend Architecture

High-level flow:

```
Frontend Dashboard

        ↓

Backend API

        ↓

Ray Core

        ↓

Executive Agent

        ↓

Specialized Agents

        ↓

Tools / Database / Memory
```

---

# API Design Principles

The API should be:

* modular
* documented
* secure
* easy to extend
* free from unnecessary complexity

Approach (ADR-0007):

* **REST for everything.**
* **Server-Sent Events** for streaming chat responses, agent trace events, and approval
  requests. SSE rather than WebSockets because the flow is one-directional and SSE is
  plain HTTP, so it reuses the existing auth and needs no separate connection lifecycle.
* **One WebSocket exception:** `/voice/stream`, which carries microphone audio after
  wake-word activation and is genuinely bidirectional (ADR-0009).

---

# Core API Sections

## 1. Authentication

**V1: single local user, static bearer token (ADR-0006).**

There is no registration or login in V1. One user row is seeded at setup. Every request
outside `/health` and the state/PKCE-protected Google OAuth callback must carry
(FastAPI's generated API documentation is also public):

```
Authorization: Bearer $RAY_API_TOKEN
```

The backend binds to `127.0.0.1` by default. Identity is resolved in exactly one place,
the `get_current_user_id()` dependency, so real authentication is a single-file
replacement later.

Endpoints:

```
GET /auth/user      -- returns the current user profile and settings
```

### Future (not V1)

If Ray ever becomes multi-user or is exposed beyond localhost, add:

```
POST /auth/register
POST /auth/login
POST /auth/logout
```

backed by OIDC or session cookies. Every table already carries `user_id`, so no schema
change is required.

---

# 2. Conversation API

Purpose:

Handle communication with Ray.

Endpoints:

```
POST   /chat/message           # answers as an SSE stream
GET    /chat/history           # conversation list, most recently used first
GET    /chat/providers         # the resolved provider chain and its status
GET    /chat/{conversation_id} # one conversation with its full message history
DELETE /chat/{conversation_id}
```

Request example:

```json
{
  "message": "Help me plan my week",
  "conversation_id": "0f9a…",
  "input_modality": "text",
  "output_modality": "text",
  "project_id": null,
  "provider": null
}
```

`provider` pins an account (`claude_cli`, `codex_cli`, `grok_cli`, `devin_cli`, `gemini`,
`antigravity_cli`, `ollama`). A name in the message wins over it. A pinned account is never
replaced: if it fails, the turn ends in an `error` event.

`conversation_id` is optional; omitting it starts a new conversation, and an unknown id
also starts a new one rather than returning 404 — losing the user's message to a stale
id would be the worse failure. `output_modality: "voice"` changes the *prompt*, not just
the rendering (ADR-0009).

`POST /chat/message` responds as an **SSE stream** carrying typed events:

```
event: trace     data: {"event":"trace","stage":"memory","detail":{"count":0}}
event: trace     data: {"event":"trace","stage":"routing","detail":{"agent":"executive","mode":"single-agent"}}
event: trace     data: {"event":"trace","stage":"agent","detail":{"agent":"executive","provider":"gemini"}}
event: token     data: {"event":"token","text":"Next you should "}
event: provider  data: {"event":"provider","provider":"grok_cli","label":"Grok","status":"started","purpose":"delegate","detail":""}
event: tool      data: {"event":"tool","tool":"github.read_repo","status":"running"}
event: approval  data: {"event":"approval","invocation_id":"…","tool":"calendar.create_event","payload":{}}
event: trace     data: {"event":"trace","stage":"compose","detail":{"duration_ms":812}}
event: done      data: {"event":"done","conversation_id":"…","message_id":"…","agent_name":"executive","speech_text":"…","duration_ms":812}
event: error     data: {"event":"error","message":"gemini could not answer: …","retryable":true}
```

Notes that matter to a client implementation:

* The event name appears in both the SSE `event:` field and the JSON body. The former is
  what a parser dispatches on; the latter survives logging and replay of raw JSON.
* `provider` reports a real call: `started`, `answering`, `finished` or `failed`.
  `purpose` is `agent`, `router` or `delegate`. A `failed` followed by another account's
  `started` is a fallback, and a client should say so.
* **Failures after the stream opens arrive as an `error` event, not an HTTP status** —
  the status line was already sent. A non-200 from this endpoint therefore only ever
  means auth (401) or validation (422).
* `error` is terminal for the turn. `retryable: true` means a different provider could
  help, so offering "try again" is reasonable.
* Trace events are *recorded by the code that performed each step*, never generated by
  the model — an asked-for trace would be a plausible fiction (`docs/12`).
* The user's message is persisted **before** the model is called, so a provider outage
  never loses what was said.
* Streaming requires `fetch` + `ReadableStream` on the client, not `EventSource`:
  `EventSource` cannot issue a POST or attach a bearer token.

`GET /chat/providers` returns the chain in the order it will be tried, with the reason
anything unusable is unusable, e.g.:

```json
[
  {"name": "gemini", "model": "gemini-flash-latest", "configured": false,
   "detail": "RAY_GEMINI_API_KEY is not set"},
  {"name": "ollama", "model": "llama3.2", "configured": true, "detail": ""}
]
```

Backend process (as implemented in Phase 2):

1. Resolve or create the conversation; persist the user's message.
2. Load the recent history window.
3. Retrieve relevant memory (`NullRetriever` until Phase 3 — the trace event is emitted
   with `count: 0`).
4. Select an agent. Phase 2 always selects the Executive Agent; Phase 4 routes.
5. Stream from the provider chain, falling back before the first token if needed.
6. Persist the answer, its spoken variant, and the recorded trace, plus an agent
   activity row.

---

# 3. Agent API

Purpose:

Manage Ray's specialized agents.

Endpoints:

Agents are code modules (ADR-0005); this API exposes their runtime state and activity,
not their definitions.

```
GET  /agents                    -- registry entries with enabled state

GET  /agents/{name}

PUT  /agents/{name}             -- enable/disable, user overrides

GET  /agents/activity           -- audit log of what agents did

POST /agents/execute            -- direct invocation, for debugging and tests
```

Example:

Request:

```json
{
  "agent": "coding",
  "task": "Analyze my project"
}
```

In normal operation agents are never called directly by the frontend — the Executive
Agent routes to them (`docs/03`).

Response:

```json
{
  "result": "Project analysis completed"
}
```

---

# 4. Memory API

Purpose:

Manage Ray's memory system.

Endpoints (as implemented in Phase 3):

```
GET    /memory                 list; ?category=, ?q= (substring), ?limit=
GET    /memory/search          semantic search; ?q= (required), ?limit=, ?project_id=
GET    /memory/stats           counts per category, superseded, unembedded, disabled
GET    /memory/review          low-value, never-used memories flagged for the user
POST   /memory                 write a memory directly
PATCH  /memory/{id}            edit content, category, importance, or provenance note
PUT    /memory/categories      set which categories are disabled
DELETE /memory/{id}            hard delete
```

Create memory:

```json
{
  "category": "project",
  "content": "User is building Ray",
  "importance": 4
}
```

Two searches exist deliberately. `GET /memory?q=` matches substrings, for a user
hunting a memory they remember writing. `GET /memory/search` runs the same hybrid
ranking retrieval uses and returns the numbers behind it:

```json
[
  {
    "memory": { "id": "…", "category": "project", "content": "…", "why": "…" },
    "similarity": 0.71,
    "score": 0.63
  }
]
```

`PATCH` re-embeds when `content` changes, so search follows the edit rather than
matching the text the user just corrected. `PUT /memory/categories` disables a
category for **both** retrieval and future writes; the rows stay and remain editable.
`DELETE` is a hard delete and takes effect on the next request.

---

# 5. Project API

Purpose:

Manage user projects.

Endpoints:

```
GET /projects

POST /projects

GET /projects/{id}

PUT /projects/{id}

DELETE /projects/{id}
```

Project data includes:

* name
* description
* status
* tasks
* technologies
* notes

---

# 6. Task API

Purpose:

Manage tasks.

Endpoints:

```
GET /tasks

POST /tasks

PUT /tasks/{id}

DELETE /tasks/{id}
```

Task fields (one unified model, ADR-0004):

* title
* description
* priority
* deadline
* status
* `project_id` (optional — set means the task belongs to a project)

A project's tasks are fetched with `GET /tasks?project_id=...`. There is no separate
project-task resource.

---

# 7. Calendar API

Purpose:

Manage scheduling.

Endpoints:

```
GET /calendar

POST /calendar/event

PATCH /calendar/event/{id}

DELETE /calendar/event/{id}
```

Local calendar/ICS is implemented. Google Calendar tools read/write the remote
calendar; the dashboard merges remote and local events. Notion is a knowledge
integration, not a calendar sync provider. See ADR-0021 and README setup steps.

---

# 8. Integration API

Purpose:

Manage external services.

Endpoints:

```
GET /integrations

POST /integrations

GET /integrations/connections
GET /integrations/google/auth-url  -- authenticated; returns consent URL
GET /integrations/google/callback -- bearer-exempt, single-use state + PKCE
GET /integrations/{id}
PATCH /integrations/{id}

POST /integrations/{id}/check      -- health check, powers self-diagnosis

DELETE /integrations/{id}
```

Examples, in V1 priority order (ADR-0010):

1. GitHub (read-only in V1)
2. Calendar (local default, Google opt-in)
3. Knowledge (Obsidian vault; Notion optional)
4. Local files (allow-listed directories only)

Credentials are never sent to or returned by this API — only a reference to where the
secret is stored. The Google callback exchanges an authorization code and persists
tokens privately; it does not accept or return a refresh token in the HUD API.

---

# 9. Approvals API

Purpose:

Gate every side-effecting tool call behind explicit user consent (ADR-0014).

Endpoints:

```
GET  /approvals/pending

POST /approvals/{invocation_id}/approve

POST /approvals/{invocation_id}/reject

GET  /tool-permissions

PUT  /tool-permissions/{tool_name}     -- ask | always_allow | never
```

A pending approval is surfaced mid-stream as an `approval` SSE event; the orchestrator
suspends the tool loop until the decision arrives.

---

# Provider API

```
GET  /providers                  # every account: state, limits, last success and failure
GET  /providers/usage?days=7     # calls and tokens per account and per day
POST /providers/limits/refresh   # asks accounts that report an allowance; spends none
POST /providers/{name}/verify    # one small real request
PUT  /providers/{name}/limit     # an allowance the owner typed in
```

`state` becomes `connected` only after a real request succeeded. Each limit says whether it
was reported by the account or entered by hand.

---

# 10. Voice API

Purpose:

Support the voice-first pipeline (ADR-0009).

Endpoints:

```
POST /voice/stt          -- audio -> transcript (faster-whisper, local)

POST /voice/tts          -- text -> audio       (Piper, local)

WS   /voice/stream       -- streamed audio after wake-word activation
```

The first message on `/voice/stream` may carry `conversation_id` and `provider`. The same
events as `/chat/message` are forwarded over the socket while the turn runs.

Wake-word detection runs in the client and never streams audio before activation.

---

# Agent Communication

Agents should not directly modify the database.

Correct flow:

```
Agent

↓

Backend Service

↓

Database
```

This keeps data handling consistent.

---

# AI Request Pipeline

Example:

User:

"Help me continue my Processing game."

Process:

1. Frontend sends message.
2. Backend receives request.
3. Executive Agent analyzes intent.
4. Memory system retrieves:

   * project information
   * previous progress
   * user preferences
5. Coding Agent receives context.
6. Coding Agent generates response.
7. Response returns to frontend.
8. Conversation is stored.

---

# Error Handling

Every API should return clear errors.

Example:

```json
{
  "error": "Calendar integration unavailable",
  "reason": "Authentication expired"
}
```

Ray should explain failures instead of silently failing.

---

# Free Technology Requirement

Backend dependencies should prioritize:

* open-source libraries
* free APIs
* local solutions
* free hosting options

Avoid requiring paid services.

---

# Future API Expansion

Possible additions:

* voice endpoints
* GitHub automation
* browser tools
* file analysis
* automation workflows
* mobile application API

---

# Completion Criteria

The backend API system is complete when:

* frontend can communicate with backend
* agents can be called through the API
* memory can be stored and retrieved
* projects and tasks can be managed
* integrations have a common interface
* new features can be added without restructuring the system
