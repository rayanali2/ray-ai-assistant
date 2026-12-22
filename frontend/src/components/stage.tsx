"use client";

import { AudioLines, ChartNoAxesColumn, Ellipsis, Keyboard, MessageSquareText, Mic, SendHorizontal, Square, Volume2, VolumeX, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ApprovalQueue } from "@/components/approval-queue";
import { useDashboard } from "@/components/dashboard-context";
import { LivingCore } from "@/components/living-core";
import { Inline, Markdown } from "@/components/markdown";
import { MessageList } from "@/components/message-list";
import { PlanCard, plansIn } from "@/components/plan-card";
import { Sheet } from "@/components/sheet";
import { AiOrchestrationOrbit, type OrbitNode } from "@/components/ui/ai-orchestration-orbit";
import { UsageSheet } from "@/components/usage-sheet";
import { useAudioLevel } from "@/hooks/use-audio-level";
import { useChat, type ProviderActivity } from "@/hooks/use-chat";
import { useDesktopListen } from "@/hooks/use-desktop-listen";
import { useKeyboardShortcuts } from "@/hooks/use-keyboard";
import { useProviders } from "@/hooks/use-providers";
import { useVoice } from "@/hooks/use-voice";
import type { RestoredConversation } from "@/lib/api";
import type { CoreState } from "@/lib/core/states";
import { EndOfSpeech } from "@/lib/end-of-speech";
import { greeting } from "@/lib/hud";
import { cannedWarning } from "@/lib/notices";
import { describeActivity, remaining, resetTime, STATE_TEXT, tightest, type Provider } from "@/lib/providers";

/** Left to right around the core, with the second brain at the top. */
const ORDER = ["grok_cli", "gemini", "claude_cli", "notes", "codex_cli", "devin_cli", "antigravity_cli", "ollama"];

const FLOW: Record<ProviderActivity["phase"], OrbitNode["flow"]> = {
  started: "out",
  answering: "back",
  finished: "done",
  failed: "failed",
};

/**
 * The whole of Ray on one screen: the core, who it can call on, and what is being said.
 *
 *   tap, wake word or typing → one turn → live events → the core, the orbit and the words
 *
 * Voice and text converge on the same chat state, so nothing here asks which one it was.
 */
export function Stage({ restored, reading, visible }: {
  restored: RestoredConversation | null;
  reading: boolean;
  visible: boolean;
}) {
  const chat = useChat(restored ?? undefined);
  const { health, user, approvals, refreshApprovals, delegate, outcome, setOutcome } = useDashboard();
  const accounts = useProviders();
  const anchor = useRef<HTMLDivElement>(null);
  const [picked, setPicked] = useState<string | null>(() => sessionStorage.getItem("ray.account"));
  const [typing, setTyping] = useState(() => sessionStorage.getItem("ray.typing") === "true");
  const [sheet, setSheet] = useState<"conversation" | "usage" | null>(reading ? "conversation" : null);
  const [menu, setMenu] = useState(false);
  const [draft, setDraft] = useState("");
  const { open, conversationId } = chat;

  // A plain return keeps the live session. A job's explicit link opens its transcript.
  useEffect(() => {
    if (!visible || !reading || !restored) return;
    open(restored);
    setSheet("conversation");
  }, [visible, reading, restored, open]);

  // Keep only the id in this tab's URL. A reload gets the transcript from the backend.
  useEffect(() => {
    if (!visible) return;
    const url = new URL(window.location.href);
    url.searchParams.delete("conversation");
    url.searchParams.set("resume", conversationId ?? "new");
    window.history.replaceState(null, "", url);
  }, [visible, conversationId]);

  useEffect(() => {
    if (picked) sessionStorage.setItem("ray.account", picked);
    else sessionStorage.removeItem("ray.account");
    sessionStorage.setItem("ray.typing", String(typing));
  }, [picked, typing]);

  // A request left unanswered steps back when the next question is asked, so it never
  // covers a new answer. It stays one tap away.
  const [aside, setAside] = useState<string[]>([]);
  const facing = approvals.filter((item) => !aside.includes(item.id));
  const begin = useCallback(() => {
    setOutcome(null);
    setAside(approvals.map((item) => item.id));
  }, [approvals, setOutcome]);

  const asked = picked === "notes" ? null : picked;
  const { send } = chat;
  const say = useCallback(
    (message: string, spoken = false) => {
      begin();
      void send(message, spoken ? "voice" : "text", asked);
    },
    [send, asked, begin],
  );

  const context = useRef({ conversation_id: chat.conversationId, provider: asked });
  context.current = { conversation_id: chat.conversationId, provider: asked };
  const voice = useVoice({
    onRequest: (text) => say(text, true),
    onTurn: (text) => { begin(); chat.beginVoiceTurn(text, asked); },
    onEvent: chat.receiveVoiceEvent,
    onLost: chat.failVoiceTurn,
    turnContext: () => context.current,
    wakeWordEnabled: health?.voice?.wake_word_enabled ?? false,
    capabilities: health?.voice ?? null,
  });
  const { level, measured } = useAudioLevel(voice);
  useDesktopListen(voice.pushToTalk);

  // The core follows the request, not just the microphone. A local turn reports its own
  // state over the socket.
  const { localReady, setThinking, speak, pushToTalk, stop, hush, cancelListening, talkedOver, state: voiceState } = voice;
  useEffect(() => {
    if (!localReady) setThinking(chat.sending);
  }, [chat.sending, localReady, setThinking]);

  // Say each answer once, in its spoken form, and only if the question was spoken.
  const spokenId = useRef<string | null>(null);
  useEffect(() => {
    const completed = chat.lastCompleted;
    if (completed === null || spokenId.current === completed.id) return;
    spokenId.current = completed.id;
    if (completed.modality === "voice") speak(completed.speechText ?? completed.content);
  }, [chat.lastCompleted, speak]);

  // One tap is enough: a local recording ends when the person stops talking.
  useEffect(() => {
    if (!localReady || voiceState !== "listening") return;
    const ending = new EndOfSpeech(talkedOver.current);
    const timer = setInterval(() => {
      if (!measured.current) return;
      const heard = ending.feed(level.current, performance.now());
      if (heard === "finished") pushToTalk();
      if (heard === "nobody") cancelListening();
    }, 50);
    return () => clearInterval(timer);
  }, [localReady, voiceState, level, measured, talkedOver, pushToTalk, cancelListening]);

  // Allowances and approvals move when a turn ends.
  const { refresh } = accounts;
  useEffect(() => {
    if (chat.sending) return;
    void refresh();
    void refreshApprovals();
  }, [chat.sending, refresh, refreshApprovals]);

  const halt = useCallback(() => {
    stop();
    if (chat.sending) chat.cancel();
  }, [stop, chat]);

  useKeyboardShortcuts({
    enabled: visible,
    onFocus: () => setTyping(true),
    onStop: () => {
      if (menu) setMenu(false);
      else if (voiceState === "speaking") hush();
      // Only the recording: an answer still being written carries on.
      else if (voiceState === "listening") cancelListening();
      else if (chat.sending || (voiceState !== "idle" && voiceState !== "armed")) halt();
      else if (typing) setTyping(false);
      else if (picked !== null) setPicked(null);
      else stop();
    },
    onToggleArmed: voice.toggleArmed,
  });

  const busy = chat.sending || delegate !== null;
  const state: CoreState =
    health?.status !== "ok" ? "offline"
    : voiceState === "listening" || voiceState === "speaking" ? voiceState
    : busy ? "thinking"
    : facing.length > 0 ? "approval"
    : voiceState;

  const notesReady = health?.diagnostics?.notes === "connected";
  const { activity, notes } = chat;
  const nodes = useMemo(() => {
    const doing = delegate === null ? activity
      : { [delegate]: { label: "", phase: "started", purpose: "delegate", detail: "" } as const };
    return orbitNodes(accounts.providers, doing, notesReady, busy, notes);
  }, [accounts.providers, activity, notesReady, busy, notes, delegate]);
  const pickedProvider = accounts.providers.find((provider) => provider.name === picked);
  const active = voiceState !== "idle" && voiceState !== "armed";

  // Leave the connections above alive, but release the canvas and modal focus.
  if (!visible) return null;

  return (
    <main className="stage" data-state={state} data-typing={typing || undefined}>
      <LivingCore state={state} level={level} anchor={anchor} />

      <header className="stage-head">
        <span className="wordmark">Ray</span>
        <nav aria-label="Ray">
          <button type="button" className="icon-button" onClick={() => setSheet("conversation")} aria-label="Conversation"><MessageSquareText /></button>
          <button type="button" className="icon-button" onClick={() => setSheet("usage")} aria-label="Usage"><ChartNoAxesColumn /></button>
          <button type="button" className="icon-button" onClick={() => setMenu(!menu)} aria-expanded={menu} aria-controls="ray-menu" aria-label="Menu"><Ellipsis /></button>
        </nav>
        {menu && (
          <Menu
            onClose={() => setMenu(false)}
            onNew={chat.messages.length > 0 ? chat.reset : undefined}
            armed={voiceState === "armed"}
            onArm={localReady || !voice.supported ? undefined : voice.toggleArmed}
            wakeWord={health?.voice?.wake_words?.[0] ?? "Ray"}
            local={localReady}
          />
        )}
      </header>

      <AiOrchestrationOrbit className="stage-orbit" nodes={nodes} selected={picked} onSelect={setPicked} anchor={anchor} />

      <section className="stage-words" aria-live="polite">
        {facing.length > 0 && !chat.sending ? <ApprovalQueue items={facing} /> : (
          <Words
            chat={chat}
            heard={voice.transcript}
            state={state}
            name={user?.name ?? ""}
            outcome={outcome}
            problem={voice.error ?? cannedWarning(health)}
          />
        )}
        {approvals.length > facing.length && !busy && !active && (
          <button type="button" className="text-button words-waiting" onClick={() => setAside([])}>
            {facing.length > 0 ? `Show ${approvals.length - facing.length} earlier` : approvals.length === 1 ? "1 request is waiting for you" : `${approvals.length} requests are waiting for you`}
          </button>
        )}
      </section>

      <footer className="stage-controls">
        {picked !== null && (
          <Picked
            provider={pickedProvider}
            notesReady={notesReady}
            testing={accounts.busy === picked}
            error={accounts.error}
            onTest={() => void accounts.verify(picked)}
            onClear={() => setPicked(null)}
          />
        )}
        {typing ? (
          <TypeBox
            busy={busy}
            stoppable={delegate === null}
            value={draft}
            setValue={setDraft}
            placeholder={pickedProvider ? `Ask ${pickedProvider.label}` : "Ask Ray"}
            onSend={(text) => say(text)}
            onStop={halt}
            onClose={() => setTyping(false)}
          />
        ) : (
          <div className="control-row">
            <button type="button" className="icon-button" onClick={() => setTyping(true)} aria-label="Type instead"><Keyboard /></button>
            <button
              type="button"
              className="mic"
              data-state={state}
              onClick={() => {
                // Tapping while Ray speaks, or while you talk, never drops the answer.
                if (voiceState === "speaking" || voiceState === "listening") pushToTalk();
                else if (voiceState === "thinking" || chat.sending) halt();
                else pushToTalk();
              }}
              disabled={(!voice.supported && !chat.sending) || delegate !== null}
              aria-label={voiceState === "listening" ? "Done talking" : active || busy ? "Stop" : "Talk to Ray"}
            >
              {voiceState === "listening" ? <AudioLines /> : active || busy ? <Square /> : <Mic />}
            </button>
            <button type="button" className="icon-button" onClick={voice.toggleSpeech} aria-pressed={voice.speechEnabled} aria-label="Spoken replies">
              {voice.speechEnabled ? <Volume2 /> : <VolumeX />}
            </button>
          </div>
        )}
      </footer>

      {sheet === "conversation" && (
        <Sheet
          title="Conversation"
          onClose={() => setSheet(null)}
          actions={chat.messages.length > 0 && <button type="button" className="text-button" onClick={chat.reset}>New conversation</button>}
        >
          <MessageList messages={chat.messages} onRetry={chat.retry} />
        </Sheet>
      )}
      {sheet === "usage" && <UsageSheet accounts={accounts} onClose={() => setSheet(null)} />}
    </main>
  );
}

function orbitNodes(
  providers: Provider[],
  activity: Record<string, ProviderActivity>,
  notesReady: boolean,
  busy: boolean,
  notes: string[],
): OrbitNode[] {
  if (providers.length === 0) return [];
  const nodes = providers
    // Ollama is optional and local; it joins the orbit once it has answered.
    .filter((provider) => provider.name !== "ollama" || provider.state === "connected")
    .map((provider): OrbitNode => {
      const limit = tightest(provider.limits);
      const doing = activity[provider.name];
      return {
        name: provider.name,
        label: provider.label,
        status: provider.state === "connected" ? "ready" : provider.state === "failing" ? "failing" : provider.state === "untested" ? "untested" : "off",
        remaining: limit === null ? null : remaining(limit),
        estimated: limit?.source === "manual",
        flow: busy && doing ? FLOW[doing.phase] : undefined,
        hint: provider.state === "connected" && limit !== null ? `${remaining(limit)}% left` : STATE_TEXT[provider.state],
      };
    });
  nodes.push({
    name: "notes",
    label: "Your notes",
    status: notesReady ? "ready" : "off",
    remaining: null,
    flow: busy && notes.length > 0 ? "done" : undefined,
    hint: notesReady ? "Connected" : "Not set up",
  });
  // A second account with the same vendor sits next to the first.
  const place = (name: string) => ORDER.indexOf(name.startsWith("claude_") ? "claude_cli" : name);
  return nodes.sort((a, b) => place(a.name) - place(b.name));
}

function Words({ chat, heard, state, name, outcome, problem }: {
  chat: ReturnType<typeof useChat>;
  heard: string;
  state: CoreState;
  name: string;
  outcome: string | null;
  problem: string | null;
}) {
  const last = chat.messages[chat.messages.length - 1];
  // Set after mount: the server does not know what time it is where the person is.
  const [hour, setHour] = useState<number | null>(null);

  useEffect(() => setHour(new Date().getHours()), []);

  if (state === "offline") return <p className="words-line">Ray is starting, or its backend has stopped.</p>;
  if (state === "listening") return <p className="words-line" data-quiet={heard === "" || undefined}>{heard === "" ? "Listening" : heard}</p>;
  // Recorded, and being turned into words.
  if (state === "thinking" && !chat.sending) return <p className="words-line" data-quiet="">One moment</p>;
  if (chat.sending && last?.content === "") {
    return (
      <>
        <p className="words-asked">{chat.messages[chat.messages.length - 2]?.content}</p>
        <p className="words-line words-doing">{describeActivity(chat.activity, chat.tool)}</p>
      </>
    );
  }
  if (outcome !== null) return <div className="words-answer" tabIndex={0}><Markdown content={outcome} /></div>;
  if (last?.role === "assistant" && last.error !== undefined) {
    return (
      <p role="alert" className="words-line words-problem">
        <Inline text={last.error} />{" "}
        {last.retryable !== false && <button type="button" className="text-button" onClick={chat.retry}>Try again</button>}
      </p>
    );
  }
  if (last?.role === "assistant") {
    const plans = plansIn(last.trace);
    const short = !plans.length && !problem && last.content.length < 260 && !last.content.includes("\n");
    return (
      <div key={last.id} className="words-answer" data-short={short || undefined} tabIndex={short ? undefined : 0}>
        <Markdown content={last.content} />
        {plans.map((plan) => <PlanCard key={plan.plan} plan={plan} />)}
        {problem && <small className="quiet"><Inline text={problem} /></small>}
      </div>
    );
  }
  if (problem !== null && !chat.sending) return <p role="alert" className="words-line words-problem"><Inline text={problem} /></p>;
  return <p className="words-line">{hour === null ? "\u00a0" : greeting(hour, name)}</p>;
}

function Picked({ provider, notesReady, testing, error, onTest, onClear }: {
  provider: Provider | undefined;
  notesReady: boolean;
  testing: boolean;
  error: string | null;
  onTest: () => void;
  onClear: () => void;
}) {
  if (provider === undefined) {
    return (
      <div className="picked">
        <p>
          <b>Your notes</b>{" "}
          {notesReady ? "Ray reads them for matches and passes on only the few lines a question needs." : "Set RAY_OBSIDIAN_VAULT in .env to your Obsidian folder."}
        </p>
        <button type="button" className="icon-button" onClick={onClear} aria-label="Close"><X /></button>
      </div>
    );
  }
  const ready = provider.state !== "not_set_up";
  const limit = tightest(provider.limits);
  return (
    <div className="picked">
      <p>
        <b>{provider.label}</b>{" "}
        {ready ? "answers until you close this." : <>is not set up. In a terminal: <code>{provider.connect}</code></>}
        <small>
          {STATE_TEXT[provider.state]}
          {limit !== null && `, ${remaining(limit)}% left${limit.resets_at ? ` until ${resetTime(limit.resets_at)}` : ""}`}
          {(error ?? provider.detail) !== "" && `. ${error ?? provider.detail}`}
        </small>
      </p>
      {ready && <button type="button" className="text-button" onClick={onTest} disabled={testing}>{testing ? "Testing…" : "Test"}</button>}
      <button type="button" className="icon-button" onClick={onClear} aria-label="Let Ray choose"><X /></button>
    </div>
  );
}

function TypeBox({ busy, stoppable, value, setValue, placeholder, onSend, onStop, onClose }: {
  value: string;
  setValue: (value: string) => void;
  busy: boolean;
  /** An approved action runs to its end. It is not offered a Stop that does nothing. */
  stoppable: boolean;
  placeholder: string;
  onSend: (text: string) => void;
  onStop: () => void;
  onClose: () => void;
}) {
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => input.current?.focus(), []);
  // Grow to fit a pasted paragraph instead of scrolling a one-line box.
  useEffect(() => {
    if (input.current === null) return;
    input.current.style.height = "auto";
    input.current.style.height = `${Math.min(input.current.scrollHeight, 150)}px`;
  }, [value]);

  const submit = () => {
    if (value.trim() === "" || busy) return;
    onSend(value);
    setValue("");
  };
  return (
    <form className="type-box" onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <button type="button" className="icon-button" onClick={onClose} aria-label="Use voice"><Mic /></button>
      <textarea
        ref={input}
        rows={1}
        value={value}
        placeholder={placeholder}
        aria-label="Message Ray"
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={(event) => {
          // Enter sends; Shift+Enter is a newline, as in every chat client.
          if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            submit();
          }
        }}
      />
      {busy && stoppable
        ? <button type="button" className="icon-button" onClick={onStop} aria-label="Stop"><Square /></button>
        : <button type="submit" className="icon-button" disabled={busy || value.trim() === ""} aria-label="Send"><SendHorizontal /></button>}
    </form>
  );
}

function Menu({ onClose, onNew, armed, onArm, wakeWord, local }: {
  onClose: () => void;
  onNew?: () => void;
  armed: boolean;
  onArm?: () => void;
  wakeWord: string;
  local: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const outside = (event: PointerEvent) => {
      const target = event.target as Element;
      if (!ref.current?.contains(target) && !target.closest("[aria-controls=ray-menu]")) onClose();
    };
    window.addEventListener("pointerdown", outside);
    return () => window.removeEventListener("pointerdown", outside);
  }, [onClose]);

  return (
    <div ref={ref} id="ray-menu" className="menu" onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
      {onNew && <button type="button" onClick={() => { onNew(); onClose(); }}>New conversation</button>}
      {onArm && (
        <button type="button" aria-pressed={armed} onClick={() => { onArm(); onClose(); }}>
          {armed ? `Stop listening for “${capital(wakeWord)}”` : `Listen for “${capital(wakeWord)}”`}
        </button>
      )}
      <hr />
      {["Planner", "Tasks", "Calendar", "Projects", "Memory", "Workflows", "Settings"].map((page) => (
        <Link key={page} onClick={onClose} href={`/${page.toLowerCase()}`}>{page}</Link>
      ))}
      <p>{local ? "Your voice is handled on this Mac." : "Your browser turns speech into text, and may send the audio to its maker to do it."}</p>
    </div>
  );
}

function capital(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1);
}
