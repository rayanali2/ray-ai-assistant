"use client";

import { useCallback, useReducer, useRef } from "react";

import {
  readEventStream,
  sendMessage,
  type Modality,
  type ProviderPhase,
  type StreamEvent,
  type TraceStage,
} from "@/lib/chat";

export interface TraceEntry {
  stage: TraceStage;
  detail: Record<string, unknown>;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  /** Present on assistant turns once `done` arrives; what TTS speaks (ADR-0009). */
  speechText?: string;
  agentName?: string;
  trace: TraceEntry[];
  /** True while tokens are still arriving, so the UI can show a caret. */
  streaming?: boolean;
  durationMs?: number;
  error?: string;
  retryable?: boolean;
  /** How the question was asked. A spoken question gets a spoken answer. */
  modality?: Modality;
}

/** What one provider did during the current turn, as it reported it. */
export interface ProviderActivity {
  label: string;
  phase: ProviderPhase;
  purpose: "agent" | "router" | "delegate";
  detail: string;
}

interface State {
  conversationId: string | null;
  messages: ChatMessage[];
  sending: boolean;
  /**
   * The assistant turn currently receiving events, or null.
   *
   * Every turn gets a unique id: a shared "pending" id makes a retry or a second
   * send collide with the turn before it, which renders as duplicated answers and
   * duplicate React keys.
   */
  pendingId: string | null;
  /** The turn that just finished, so voice output speaks each answer exactly once. */
  lastCompleted: ChatMessage | null;
  /** Providers this turn has used, by name. Kept after it ends, until the next one. */
  activity: Record<string, ProviderActivity>;
  /** The tool running right now. */
  tool: string | null;
  /** Titles of the notes this turn read. */
  notes: string[];
}

export type ChatAction = Action;

type Action =
  | { type: "send"; message: string; modality: Modality; turn: number }
  | { type: "stream"; event: StreamEvent; turnId: string }
  | { type: "failed"; message: string; turnId: string }
  | { type: "dropFailed" }
  | { type: "open"; conversationId: string; messages: ChatMessage[] }
  | { type: "reset" };

export const EMPTY_CHAT: ChatState = {
  conversationId: null,
  messages: [],
  sending: false,
  pendingId: null,
  lastCompleted: null,
  activity: {},
  tool: null,
  notes: [],
};

export type ChatState = State;

/** Exported for tests: turn bookkeeping is where duplicated answers come from. */
export function chatReducer(state: State, action: Action): State {
  switch (action.type) {
    case "send": {
      const pendingId = `assistant-${action.turn}`;
      return {
        ...state,
        sending: true,
        pendingId,
        lastCompleted: null,
        activity: {},
        tool: null,
        notes: [],
        messages: [
          // An abandoned turn stops streaming; its caret would otherwise blink forever.
          ...state.messages.map((message) =>
            message.streaming === true ? { ...message, streaming: false } : message,
          ),
          {
            id: `user-${action.turn}`,
            role: "user",
            content: action.message,
            trace: [],
          },
          {
            id: pendingId,
            role: "assistant",
            content: "",
            trace: [],
            streaming: true,
            modality: action.modality,
          },
        ],
      };
    }

    case "stream":
      // A superseded stream must not write into the current turn.
      if (action.turnId !== state.pendingId) return state;
      return applyEvent(state, action.event);

    case "failed":
      if (action.turnId !== state.pendingId) return state;
      return {
        ...patchPending(state, { streaming: false, error: action.message }),
        sending: false,
        pendingId: null,
        tool: null,
      };

    case "dropFailed": {
      // Retrying resends the question, so the failed pair is removed rather than
      // left above an identical one.
      const failedAt = state.messages.findIndex((message) => message.error !== undefined);
      if (failedAt === -1) return state;
      const from = state.messages[failedAt - 1]?.role === "user" ? failedAt - 1 : failedAt;
      return { ...state, messages: state.messages.slice(0, from), pendingId: null };
    }

    case "open":
      // Re-entering from a job can supply a snapshot taken halfway through the stream.
      if (state.sending || action.conversationId === state.conversationId) return state;
      return { ...EMPTY_CHAT, conversationId: action.conversationId, messages: action.messages };

    case "reset":
      return EMPTY_CHAT;
  }
}

/** Update the in-flight assistant turn; every event except `done` narrows to this. */
function patchPending(state: State, patch: Partial<ChatMessage>): State {
  return {
    ...state,
    messages: state.messages.map((message) =>
      message.id === state.pendingId ? { ...message, ...patch } : message,
    ),
  };
}

function applyEvent(state: State, event: StreamEvent): State {
  const pending = state.messages.find((message) => message.id === state.pendingId);
  if (pending === undefined) return state;

  switch (event.event) {
    case "token":
      return patchPending(state, { content: pending.content + event.text });

    case "trace":
      return {
        ...patchPending(state, {
          trace: [...pending.trace, { stage: event.stage, detail: event.detail }],
        }),
        conversationId: event.stage === "memory" && typeof event.detail.conversation_id === "string"
          ? event.detail.conversation_id : state.conversationId,
        notes:
          event.stage === "notes" && Array.isArray(event.detail.sources)
            ? event.detail.sources.map(String)
            : state.notes,
      };

    case "tool":
      // The trace carries the tool once it has finished, with its result.
      return { ...state, tool: event.status === "running" ? event.tool : null };

    case "provider":
      return {
        ...state,
        activity: {
          ...state.activity,
          [event.provider]: {
            label: event.label,
            phase: event.status,
            purpose: event.purpose,
            detail: event.detail,
          },
        },
      };

    case "approval":
      return patchPending(state, {
        trace: [...pending.trace, { stage: "tool", detail: { tool: event.tool } }],
      });

    case "error":
      return {
        ...patchPending(state, {
          streaming: false,
          error: event.message,
          retryable: event.retryable,
        }),
        sending: false,
        pendingId: null,
        tool: null,
      };

    case "done": {
      const completed: ChatMessage = {
        ...pending,
        id: event.message_id,
        streaming: false,
        speechText: event.speech_text,
        agentName: event.agent_name,
        durationMs: event.duration_ms,
      };
      return {
        ...state,
        conversationId: event.conversation_id,
        sending: false,
        pendingId: null,
        tool: null,
        lastCompleted: completed,
        messages: state.messages.map((message) =>
          message.id === state.pendingId ? completed : message,
        ),
      };
    }
  }
}

export function useChat(initial?: { conversationId: string | null; messages: ChatMessage[] }) {
  const [state, dispatch] = useReducer(chatReducer, {
    ...EMPTY_CHAT,
    conversationId: initial?.conversationId ?? null,
    messages: initial?.messages ?? [],
  });

  const abortRef = useRef<AbortController | null>(null);
  const turnRef = useRef(0);
  /** The turn the voice socket runs, which a typed one may have overtaken. */
  const voiceTurnRef = useRef(0);
  const lastSentRef = useRef<Parameters<typeof send> | null>(null);
  // Read inside `send` so a stale closure cannot post to the wrong conversation.
  const conversationRef = useRef(state.conversationId);
  conversationRef.current = state.conversationId;

  const send = useCallback(async (
    message: string,
    modality: Modality = "text",
    provider: string | null = null,
  ): Promise<void> => {
    const text = message.trim();
    if (text === "") return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    turnRef.current += 1;
    const turn = turnRef.current;
    const turnId = `assistant-${turn}`;
    lastSentRef.current = [text, modality, provider];

    dispatch({ type: "send", message: text, modality, turn });

    try {
      const body = await sendMessage({
        message: text,
        conversationId: conversationRef.current,
        inputModality: modality,
        // A voice question gets a spoken answer: the prompt differs, not just the
        // rendering (ADR-0009).
        outputModality: modality,
        provider,
        signal: controller.signal,
      });
      let ended = false;
      for await (const event of readEventStream(body, controller.signal)) {
        ended ||= event.event === "done" || event.event === "error";
        dispatch({ type: "stream", event, turnId });
      }
      // A restart closes the stream without an error, and the turn would look unfinished for ever.
      if (!ended && !controller.signal.aborted) throw new Error("Ray stopped before the answer was finished.");
    } catch (error) {
      if (controller.signal.aborted) return;
      dispatch({
        type: "failed",
        turnId,
        message: error instanceof Error ? error.message : "Something went wrong.",
      });
    }
  }, []);

  const retry = useCallback(() => {
    const last = lastSentRef.current;
    if (last === null) return;
    dispatch({ type: "dropFailed" });
    void send(...last);
  }, [send]);

  const open = useCallback((conversation: { conversationId: string; messages: ChatMessage[] }) => {
    dispatch({ type: "open", ...conversation });
  }, []);

  const reset = useCallback(() => {
    abortRef.current?.abort();
    dispatch({ type: "reset" });
  }, []);

  /**
   * A turn the voice socket is running. It carries the same events as the typed path,
   * so everything on screen works the same way for both.
   */
  const beginVoiceTurn = useCallback((message: string, provider: string | null) => {
    abortRef.current?.abort();
    lastSentRef.current = [message, "voice", provider];
    turnRef.current += 1;
    voiceTurnRef.current = turnRef.current;
    dispatch({ type: "send", message, modality: "voice", turn: turnRef.current });
  }, []);

  const receiveVoiceEvent = useCallback((event: StreamEvent) => {
    dispatch({ type: "stream", event, turnId: `assistant-${voiceTurnRef.current}` });
  }, []);

  /** The connection a voice turn ran on is gone. Does nothing if that turn had ended. */
  const failVoiceTurn = useCallback((message: string) => {
    dispatch({ type: "failed", message, turnId: `assistant-${voiceTurnRef.current}` });
  }, []);

  const cancel = useCallback(() => {
    abortRef.current?.abort();
    dispatch({ type: "failed", message: "Stopped.", turnId: `assistant-${turnRef.current}` });
  }, []);

  return { ...state, send, retry, open, reset, cancel, beginVoiceTurn, receiveVoiceEvent, failVoiceTurn };
}
