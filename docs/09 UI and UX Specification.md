# `/docs/09 UI and UX Specification.md`

# Ray — UI and UX Specification

## Purpose

This document defines the user interface and experience requirements for Ray.

Ray should feel like a personal AI assistant, not a traditional productivity application.

The interface should combine:

* AI conversation
* personal dashboard
* project management
* memory visibility
* task organization
* futuristic Jarvis-inspired design

---

# Design Goal

The user should feel like they are interacting with an intelligent system.

The interface should communicate:

* awareness
* organization
* intelligence
* personalization

The design should be visually impressive while remaining practical and fast.

---

# Overall Layout

Ray is a voice assistant, not a dashboard. The main screen holds one thing to look at, the
core, and as little text as possible.

```
 Ray                              conversation  usage  menu

              Claude     notes     ChatGPT
        Gemini            (core)            Devin
              Grok                 Antigravity

                 one sentence, or the answer

                  type   microphone   sound
```

## The core

A brain drawn in WebGL2. Its folds are grown by a reaction-diffusion simulation when the
page loads. Its state is the pipeline's state, never a demo:

| State | Driven by | Looks like |
|---|---|---|
| Idle | Nothing is running | Slow cyan breathing |
| Listening | The microphone's level | Green, moving with the voice |
| Thinking | `provider` and `tool` events | Light travels to the account that is working |
| Speaking | The audio being played | Moves with each word |
| Needs approval | An `approval` event | Amber |
| Cannot reach Ray | A failed health check | Dim, with the reason in words |

Without WebGL2 a still image replaces it. With reduced motion the movement stops and the
colours still change.

## The ring

One symbol for each account, and one for notes. The arc around a symbol is the allowance
left, where the account reports it. Dotted and dim means not set up. Click one to send
your questions to it.

## Words

The greeting, what was heard, the answer, or the failure. Long answers scroll. The whole
thread is behind **Conversation**, where each answer can be opened to show its trace.

## Usage

Calls and tokens for the week, per account, and the allowance left. Each figure says
where it came from. Accounts that report nothing say so and accept a figure by hand.

## Approval

The exact action, in words, with Approve and Reject. Nothing else on screen competes
with it.

# Visual Design

* Near-black blue ground, ice cyan for Ray, green for the person's voice, amber for
  approval, coral for failure. Colours mean these things and are not decoration.
* One typeface, Mona Sans, with its width as the only display treatment. Sentence case.
* No cards on the main screen, no small caps labels, no figures that are not real.

---

# Voice Interface

**Voice is a primary interaction method, not a secondary one (ADR-0009).** The target
experience is: the user says "Ray", Ray activates, the user speaks, Ray answers aloud.
The interface is designed around that from the start, even while the underlying voice
implementation is still improving.

The interface should include:

## Voice Button

Allows:

* start listening
* stop listening
* indicate processing

---

## Voice State Indicators

Examples:

```
Idle (wake word armed)

Listening...

Processing...

Responding...
```

When wake-word detection is armed the interface must show a persistent, unmistakable
microphone indicator, and turning it off must always be one click away (`docs/12`).

The states are the pipeline's real states, not animation names:

```
idle → armed → listening → thinking → speaking → armed
```

`thinking` is driven by the request, not the microphone, so the indicator stays
truthful while the model is being waited on. Phase 2 fills these states with the
browser speech APIs behind one hook; replacing them with faster-whisper, Piper, and
openWakeWord changes nothing above the hook (ADR-0009).

Current behavior: local STT/TTS is implemented through `/voice/stream`, with ffmpeg
decoding for browser containers. The local HUD path is push-to-talk; continuous
local wake capture is not implemented. Browser wake mode is not a local-audio privacy
boundary because speech recognition may upload audio before the transcript filter.

Two constraints that are easy to get wrong:

* **Arming requires a user gesture.** Browsers only grant microphone permission from
  one, so Ray can never auto-arm on load even when the backend reports the wake word as
  enabled — that setting only makes the affordance primary.
* **The active STT backend must be named in the UI**, not implied by a microphone icon.
  `browser` recognition sends audio to Google (`docs/12`); a user who thinks "in the
  browser" means "on my machine" has been misled by the interface.

Push-to-talk is a peer of the wake word, not a fallback for broken wake-word detection:
it is the right input when speaking a long request or when the wake word would be
disruptive. A spoken question gets a spoken reply unless sound is turned off. Typed
questions are answered in text. Replies speak `speech_text` —
a variant written to be *said*, not the markdown with the syntax stripped out.

---

# Project View

Each project should have its own dashboard.

Example:

## Processing Game

Display:

```
Project Status

Progress: 65%

Current Goal:
Implement mouse aiming

Completed:
✓ Player movement
✓ Enemy spawning

Next:
Collision system
```

---

# Memory View

Users should be able to see and manage memories. Shipped in Phase 3 at `/memory`,
reachable from the HUD's Memory panel; the panel stays read-only so the HUD remains a
glance surface rather than an editor.

Features:

* search memories — substring by default, semantic when the query reads like a question,
  with the retrieval score shown so a surprising result can be explained
* view categories, with live counts, and switch any category off
* edit memories — content, importance, and category
* delete memories
* see provenance on every row: why Ray believes it, where it came from, and how often it
  has been used

Example:

```
Memory

Category:
Coding Preference

Content:
User prefers explanations before code.

Used By:
Coding Agent
Learning Agent
```

---

# Task View

Features:

* create tasks
* organize priorities
* mark completion
* connect tasks to projects

Example:

```
Ray Project

High Priority

Implement memory database

Due:
August 15
```

---

# Calendar View

Features:

* daily schedule
* weekly schedule
* upcoming events
* time blocks

Should integrate with external calendars where possible.

---

# Learning View

Displays:

* current topics
* progress
* recommended next steps

Example:

```
Learning Path

React

██████░░░░ 60%

Next:
State Management
```

---

# Responsive Design

The interface should work on:

* desktop first
* tablet
* mobile in future versions

Stack: Next.js 15 + React 19 + TypeScript, Tailwind CSS v4, shadcn/ui primitives,
TanStack Query, and Framer Motion used sparingly (ADR-0011). Streaming is consumed from
the SSE chat endpoint (ADR-0007).

The first version should prioritize desktop because development and usage will primarily occur there.

---

# Frontend Requirements

Preferred technologies:

* React
* Next.js
* TypeScript

Reason:

* strong ecosystem
* suitable for dynamic interfaces
* commonly used professionally

---

# UI Component Requirements

The main ones:

* `Stage`: the whole main screen and the only place its states are combined
* `LivingCore`: the WebGL2 brain
* `AiOrchestrationOrbit`: the ring of accounts
* `UsageSheet` with `CardDashboardAnalytic`: usage and allowances
* `ApprovalQueue`: the exact payload of a tool call, with Approve and Reject
* `MessageList` and `AgentTrace`: the conversation and how each answer was made

Avoid creating duplicate UI logic.

---

# User Experience Rules

Ray should:

* provide clear feedback
* explain actions
* avoid silent failures
* keep important information visible
* minimize unnecessary clicks

---

# Future UI Improvements

Possible additions:

* holographic-style visualizations
* customizable dashboard layouts
* desktop application
* mobile application
* custom themes
* animated AI avatar

---

# Completion Criteria

The UI system is complete when:

* user can interact with Ray through the dashboard
* text conversations work
* voice interaction works
* tasks/projects/calendar are visible
* memory is accessible
* agents and actions are understandable
* interface has a polished Jarvis-inspired appearance
