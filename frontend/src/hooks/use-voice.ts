"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";

import { getVoiceStreamUrl } from "@/app/actions/voice";
import { canUseLocalVoice } from "@/lib/hud";
import type { VoiceCapabilities } from "@/lib/api";
import type { StreamEvent } from "@/lib/chat";
import { pauseAllowed, TalkOver } from "@/lib/end-of-speech";
import { SpeechPlayer } from "@/lib/speech-player";
import {
  DEFAULT_WAKE_WORDS,
  TranscriptWakeWordDetector,
  stripWakeWord,
  type WakeEvent,
} from "@/lib/wake-word";

/**
 * The browser end of the voice round trip (ADR-0009).
 *
 * Two independent browser APIs, deliberately kept behind one state machine whose
 * states are the pipeline's real states, so the local faster-whisper/Piper/
 * openWakeWord backends can replace them without the UI changing:
 *
 *   idle -> armed -> listening -> thinking -> speaking -> armed
 *
 * When the backend reports `local_ready` with `stt_backend=local` and
 * `tts_backend=local`, audio is sent to `/voice/stream` instead of the browser's
 * cloud speech APIs. That path is push-to-talk for now; continuous wake-word
 * streaming will land once openWakeWord client models are wired in.
 *
 * The local connection stays open between turns. Speech arrives sentence by sentence
 * while the answer is still being written, and it can be stopped (`hush`, or by
 * talking over it) without stopping the answer. Only `stop` closes the connection,
 * which abandons an answer that is not finished.
 *
 * Note that `RAY_STT_BACKEND=browser` is not local: Chrome sends the captured
 * audio to Google for transcription (docs/12). That is why the control shows
 * which backend is active instead of just a microphone icon.
 */

export type VoiceState = "idle" | "armed" | "listening" | "thinking" | "speaking";

/** Minimal shape of the Web Speech API, which TypeScript's DOM lib omits. */
interface SpeechRecognitionAlternative {
  transcript: string;
}
interface SpeechRecognitionResult {
  readonly isFinal: boolean;
  readonly length: number;
  [index: number]: SpeechRecognitionAlternative;
}
interface SpeechRecognitionEventLike {
  readonly resultIndex: number;
  readonly results: {
    readonly length: number;
    [index: number]: SpeechRecognitionResult;
  };
}
interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  start(): void;
  stop(): void;
  abort(): void;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
}
type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;

function recognitionConstructor(): SpeechRecognitionConstructor | null {
  if (typeof window === "undefined") return null;
  const candidate = window as unknown as {
    SpeechRecognition?: SpeechRecognitionConstructor;
    webkitSpeechRecognition?: SpeechRecognitionConstructor;
  };
  return candidate.SpeechRecognition ?? candidate.webkitSpeechRecognition ?? null;
}

export interface UseVoiceOptions {
  /** Called with the user's request, wake word already stripped. */
  onRequest: (text: string) => void;
  /** The local pipeline heard a request and has started on it. */
  onTurn?: (request: string) => void;
  /** What the local pipeline's turn is doing: the same events a typed turn streams. */
  onEvent?: (event: StreamEvent) => void;
  /** The local pipeline can no longer finish the turn it began. */
  onLost?: (message: string) => void;
  /** Sent when a local turn starts, so it continues the conversation on screen. */
  turnContext?: () => { conversation_id: string | null; provider: string | null };
  wakeWords?: readonly string[];
  wakeWordEnabled?: boolean;
  capabilities?: VoiceCapabilities | null;
}

export interface Voice {
  state: VoiceState;
  micStream: MediaStream | null;
  /** Ray's own voice as it plays, for measuring how loud it is. */
  playback: AnalyserNode | null;
  supported: boolean;
  /** Interim transcript, so the user can see they are being heard. */
  transcript: string;
  lastWake: WakeEvent | null;
  error: string | null;
  speechEnabled: boolean;
  /** True when the backend is running local STT/TTS and the browser can use it. */
  localReady: boolean;
  toggleSpeech: () => void;
  /** Arm wake-word listening, or disarm it. */
  toggleArmed: () => void;
  /** Listen for one utterance, no wake word needed. */
  pushToTalk: () => void;
  stop: () => void;
  /** Stop speaking. The answer carries on. */
  hush: () => void;
  /** Throw away what is being recorded. An answer still being written carries on. */
  cancelListening: () => void;
  /** The recording under way began by talking over Ray, so its speaker has been heard. */
  talkedOver: RefObject<boolean>;
  setThinking: (thinking: boolean) => void;
  speak: (text: string) => void;
  /** Rises on each word the browser speaks, whose audio cannot be measured. */
  wordPulse: RefObject<number>;
}

type LocalMsg =
  | { type: "state"; state: VoiceState }
  | { type: "partial"; bytes: number }
  | { type: "transcript"; text: string; language: string }
  | { type: "event"; event: StreamEvent }
  | { type: "audio"; data?: string; sample_rate?: number; is_final?: boolean; error?: string }
  | { type: "wake"; phrase: string; confidence: number; detected_at: string }
  | { type: "error"; message: string; lost?: boolean };

function base64ToUint8Array(base64: string): Uint8Array {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

const SPEECH_KEY = "ray:speech";
/** Small enough that an hour of talking fits in one message to Ray. */
const RECORDING = { audioBitsPerSecond: 32_000 };
/** How much sound from before an interruption is noticed may be kept with it. */
const PRE_ROLL_MS = 700;
/** How often to try again to send what was said, when Ray is restarting. */
const SEND_TRIES = 12;
const SEND_WAIT_MS = 1500;
const LOST = "The connection to Ray was lost before this was finished. Try again.";

/** A recording that is under way: the microphone, and what it has heard so far. */
interface Take {
  stream: MediaStream;
  recorder: MediaRecorder;
  chunks: Blob[];
}

function record(stream: MediaStream): Take {
  const chunks: Blob[] = [];
  const recorder = new MediaRecorder(stream, RECORDING);
  recorder.ondataavailable = (event) => {
    if (event.data.size > 0) chunks.push(event.data);
  };
  // 100 ms slices, so very little is lost if the recording is cut short.
  recorder.start(100);
  return { stream, recorder, chunks };
}

function discard(take: Take): void {
  take.recorder.onstop = null;
  if (take.recorder.state !== "inactive") take.recorder.stop();
  take.stream.getTracks().forEach((track) => track.stop());
}

export function useVoice({
  onRequest,
  onTurn,
  onEvent,
  onLost,
  turnContext,
  wakeWords = DEFAULT_WAKE_WORDS,
  wakeWordEnabled = false,
  capabilities,
}: UseVoiceOptions): Voice {
  const [state, setState] = useState<VoiceState>("idle");
  const [transcript, setTranscript] = useState("");
  const [lastWake, setLastWake] = useState<WakeEvent | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [speechEnabled, setSpeechEnabled] = useState(true);
  const [micStream, setMicStream] = useState<MediaStream | null>(null);
  const [playback, setPlayback] = useState<AnalyserNode | null>(null);
  const speechEnabledRef = useRef(speechEnabled);
  speechEnabledRef.current = speechEnabled;
  const localTurnRef = useRef(0);

  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const detector = useMemo(() => new TranscriptWakeWordDetector(wakeWords), [wakeWords]);
  const modeRef = useRef<"wake" | "push">("wake");
  const armedRef = useRef(false);
  const requestRef = useRef(onRequest);
  requestRef.current = onRequest;
  const localRef = useRef({ onTurn, onEvent, onLost, turnContext });
  localRef.current = { onTurn, onEvent, onLost, turnContext };
  const wordPulse = useRef(0);
  const utteranceRef = useRef<SpeechSynthesisUtterance | null>(null);
  const startRef = useRef<(mode: "wake" | "push") => void>(() => {});

  // Capability is browser-only, so it cannot be read during render: the server
  // renders "unsupported" and the client would disagree, which is a hydration
  // mismatch. It resolves in an effect, after hydration.
  const [supported, setSupported] = useState(false);
  const [speechSupported, setSpeechSupported] = useState(false);
  const [localReady, setLocalReady] = useState(false);

  useEffect(() => {
    setSupported(recognitionConstructor() !== null);
    setSpeechSupported(typeof window.speechSynthesis !== "undefined");
    setSpeechEnabled(window.localStorage.getItem(SPEECH_KEY) !== "off");
  }, []);

  useEffect(() => {
    // One health check that failed says nothing about the voice, and must not end a talk.
    if (!capabilities) return;
    const ready =
      capabilities.local_ready === true &&
      capabilities.stt_backend === "local" &&
      capabilities.tts_backend === "local";
    setLocalReady(ready);
  }, [capabilities]);

  // --- browser speech synthesis ------------------------------------------------
  const silence = useCallback(() => {
    // Forget the utterance first: cancelling it reports an end, which must not put the
    // state back to idle after a new recording has begun.
    utteranceRef.current = null;
    window.speechSynthesis?.cancel();
  }, []);

  const speak = useCallback(
    (text: string) => {
      if (localReady || !speechEnabled || !speechSupported || text.trim() === "") return;

      silence();
      // An armed microphone would hear Ray's own answer, so it rests until Ray is done.
      const rearm = armedRef.current && modeRef.current === "wake";
      armedRef.current = false;
      recognitionRef.current?.abort();

      const utterance = new SpeechSynthesisUtterance(text);
      utterance.rate = 1.05;
      utterance.onstart = () => setState("speaking");
      utterance.onboundary = () => { wordPulse.current += 1; };
      const finish = () => {
        if (utteranceRef.current !== utterance) return;
        utteranceRef.current = null;
        setState("idle");
        if (rearm) startRef.current("wake");
      };
      utterance.onend = finish;
      utterance.onerror = finish;
      utteranceRef.current = utterance;
      window.speechSynthesis.speak(utterance);
    },
    [speechEnabled, speechSupported, localReady, silence],
  );

  // --- browser speech recognition ----------------------------------------------
  /** What push-to-talk has heard so far, and the wait that decides it is over. */
  const heardRef = useRef({ final: "", interim: "", since: 0 });
  const pauseRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const stopRecognition = useCallback(() => {
    clearTimeout(pauseRef.current);
    heardRef.current = { final: "", interim: "", since: 0 };
    armedRef.current = false;
    recognitionRef.current?.abort();
    recognitionRef.current = null;
    detector.reset();
    setTranscript("");
    setState("idle");
  }, [detector]);

  /** Send everything push-to-talk heard, as one request. */
  const finishPush = useCallback(() => {
    const { final, interim } = heardRef.current;
    const said = `${final} ${interim}`.replace(/\s+/g, " ").trim();
    stopRecognition();
    if (said === "") return;
    setState("thinking");
    requestRef.current(said);
  }, [stopRecognition]);

  const startRecognition = useCallback(
    (mode: "wake" | "push") => {
      const Recognition = recognitionConstructor();
      if (Recognition === null) {
        setError("This browser has no speech recognition. Type instead.");
        return;
      }

      clearTimeout(pauseRef.current);
      heardRef.current = { final: "", interim: "", since: 0 };
      recognitionRef.current?.abort();
      detector.reset();
      modeRef.current = mode;
      armedRef.current = true;
      setError(null);
      setTranscript("");

      const recognition = new Recognition();
      // Push-to-talk listens on through pauses too, and decides for itself when to send.
      recognition.continuous = true;
      recognition.interimResults = true;
      recognition.lang = "en-US";

      recognition.onresult = (event) => {
        if (recognitionRef.current !== recognition) return;
        let interim = "";
        let final = "";
        for (let index = event.resultIndex; index < event.results.length; index += 1) {
          const result = event.results[index];
          if (result.isFinal) final += result[0].transcript;
          else interim += result[0].transcript;
        }
        if (modeRef.current === "push") {
          const heard = heardRef.current;
          heard.since ||= Date.now();
          heard.final = `${heard.final} ${final}`;
          heard.interim = interim;
          setTranscript(`${heard.final} ${interim}`.trim());
          clearTimeout(pauseRef.current);
          pauseRef.current = setTimeout(finishPush, pauseAllowed(Date.now() - heard.since));
          return;
        }

        const heard = `${final}${interim}`;
        setTranscript(heard);

        if (modeRef.current === "wake") {
          const wake = detector.feed(heard);
          if (wake !== null) {
            setLastWake(wake);
            setState("listening");
          }
        }

        if (final.trim() === "") return;

        const spoken = stripWakeWord(final, detector.keywords);

        // In wake mode the keyword alone is an activation, not a request: keep
        // listening for what the user actually wants.
        if (spoken === "") {
          detector.reset();
          return;
        }

        setTranscript("");
        detector.reset();
        setState("thinking");
        requestRef.current(spoken);
      };

      recognition.onerror = (event) => {
        if (event.error === "no-speech" || event.error === "aborted") return;
        setError(
          event.error === "not-allowed"
            ? "Microphone permission denied. Allow it in the browser to talk to Ray."
            : `Speech recognition failed (${event.error}).`,
        );
        clearTimeout(pauseRef.current);
        armedRef.current = false;
        setState("idle");
      };

      recognition.onend = () => {
        if (recognitionRef.current !== recognition) return;
        // Chrome ends the session after a pause; wake mode must stay armed, and a
        // request that is half said must not be cut off.
        const unfinished = modeRef.current === "wake" || heardRef.current.since > 0;
        if (armedRef.current && unfinished) {
          try {
            recognition.start();
            return;
          } catch {
            // Restarting too quickly throws; fall through and disarm.
          }
        }
        armedRef.current = false;
        setState((current) => (current === "thinking" ? current : "idle"));
      };

      recognitionRef.current = recognition;
      try {
        recognition.start();
        setState(mode === "wake" ? "armed" : "listening");
      } catch {
        setError("Could not start the microphone.");
        setState("idle");
      }
    },
    [detector, finishPush],
  );

  startRef.current = startRecognition;

  // --- local WebSocket voice pipeline ------------------------------------------
  const wsRef = useRef<WebSocket | null>(null);
  /** Resolves once the connection is open. */
  const openRef = useRef<Promise<WebSocket> | null>(null);
  const urlRef = useRef<Promise<string> | null>(null);
  const takeRef = useRef<Take | null>(null);
  /** Between the tap that starts a request and the one that sends it. */
  const recordingRef = useRef(false);
  /** Said and sent, but not yet turned into words. */
  const awaitingRef = useRef(false);
  /** The last recording Ray was told about, and on which connection. */
  const announcedRef = useRef<{ socket: WebSocket; turn: number } | null>(null);
  /** Goes up when everything is stopped, so nothing is sent after that. */
  const epochRef = useRef(0);
  const talkedOver = useRef(false);
  /** Set when the voice is stopped, so what is already on its way stays unheard. */
  const mutedRef = useRef(false);
  const playerRef = useRef<SpeechPlayer | null>(null);

  const rest = useCallback((): VoiceState => (armedRef.current ? "armed" : "idle"), []);

  const player = useCallback((): SpeechPlayer => {
    playerRef.current ??= new SpeechPlayer({
      onStart: () => {
        if (!recordingRef.current) setState("speaking");
      },
      onDone: () => {
        if (!recordingRef.current) setState(rest());
      },
      onBlocked: () => {
        if (!recordingRef.current) setState(rest());
        setError("Audio playback was blocked. Click in the window and try again.");
      },
    });
    return playerRef.current;
  }, [rest]);

  const dropTake = useCallback(() => {
    recordingRef.current = false;
    if (takeRef.current) discard(takeRef.current);
    takeRef.current = null;
    setMicStream(null);
  }, []);

  /** Close the connection. An answer that is not finished is abandoned. */
  const resetLocal = useCallback(() => {
    localTurnRef.current += 1;
    epochRef.current += 1;
    awaitingRef.current = false;
    dropTake();
    playerRef.current?.stop();
    const socket = wsRef.current;
    wsRef.current = null;
    openRef.current = null;
    if (socket) {
      socket.onclose = null;
      socket.onerror = null;
      socket.onmessage = null;
      socket.close();
    }
    localRef.current.onLost?.("Stopped.");
  }, [dropTake]);

  const hush = useCallback(() => {
    silence();
    mutedRef.current = true;
    playerRef.current?.stop();
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "hush" }));
    }
    setState((current) => (current === "speaking" ? rest() : current));
  }, [rest, silence]);

  const toggleSpeech = useCallback(() => {
    if (speechEnabledRef.current) hush();
    setSpeechEnabled((enabled) => {
      window.localStorage.setItem(SPEECH_KEY, enabled ? "off" : "on");
      return !enabled;
    });
  }, [hush]);

  const handleLocalMessage = useCallback((message: LocalMsg) => {
    switch (message.type) {
      case "state":
        // While the person is talking, news about the answer before it changes nothing.
        if (recordingRef.current) break;
        // What was said is being sent again over a new connection.
        if (message.state === "listening") break;
        // The server is done before its audio has finished playing here.
        if (playerRef.current?.busy && (message.state === "idle" || message.state === "armed")) break;
        if (message.state === "speaking" && mutedRef.current) break;
        setState(message.state);
        break;
      case "transcript":
        setTranscript("");
        awaitingRef.current = false;
        mutedRef.current = false;
        if (message.text.trim() !== "") localRef.current.onTurn?.(message.text);
        else if (!recordingRef.current) setError("I didn\u2019t catch that.");
        break;
      case "event":
        localRef.current.onEvent?.(message.event);
        break;
      case "audio":
        if (mutedRef.current || recordingRef.current) break;
        if (message.error) setError(message.error);
        if (message.data && speechEnabledRef.current) {
          player().play(base64ToUint8Array(message.data), message.sample_rate ?? 24_000);
          setPlayback(player().analyser);
        }
        if (message.is_final) player().finish();
        break;
      case "wake": {
        setLastWake({
          keyword: message.phrase,
          confidence: message.confidence,
          at: new Date(message.detected_at).getTime(),
        });
        setState("listening");
        break;
      }
      case "error":
        awaitingRef.current = false;
        setError(message.message);
        if (message.lost) localRef.current.onLost?.(message.message);
        break;
      default:
        break;
    }
  }, [player]);

  /** The address holds the token, so only the server can give it out. Asked once. */
  const streamUrl = useCallback((): Promise<string> => {
    urlRef.current ??= getVoiceStreamUrl().then(
      (url) => {
        if (url) return url;
        urlRef.current = null;
        throw new Error("Voice stream is not configured.");
      },
      () => {
        urlRef.current = null;
        throw new Error("Could not get a voice stream token.");
      },
    );
    return urlRef.current;
  }, []);

  useEffect(() => {
    if (localReady) streamUrl().catch(() => undefined);
  }, [localReady, streamUrl]);

  /** The open connection to Ray, made now if there is none. */
  const connect = useCallback((): Promise<WebSocket> => {
    if (openRef.current && (wsRef.current === null || wsRef.current.readyState <= WebSocket.OPEN)) {
      return openRef.current;
    }
    const opening = streamUrl().then(
      (url) =>
        new Promise<WebSocket>((resolve, reject) => {
          if (openRef.current !== opening) {
            reject(new Error(""));
            return;
          }
          const socket = new WebSocket(url);
          socket.binaryType = "arraybuffer";
          wsRef.current = socket;
          let opened = false;
          socket.onopen = () => {
            opened = true;
            resolve(socket);
          };
          socket.onmessage = (event) => {
            try {
              handleLocalMessage(JSON.parse(event.data as string) as LocalMsg);
            } catch {
              // Ignore binary or malformed frames.
            }
          };
          socket.onclose = () => {
            if (wsRef.current !== socket) return;
            wsRef.current = null;
            openRef.current = null;
            reject(new Error("Ray\u2019s voice could not be reached. Try again."));
            if (!opened) return; // Whoever asked for the connection says so.
            playerRef.current?.stop();
            localRef.current.onLost?.(LOST);
            if (awaitingRef.current) setError(LOST);
            awaitingRef.current = false;
            // What is being recorded is kept, and sent over a new connection.
            if (!recordingRef.current) setState(rest());
          };
        }),
    );
    openRef.current = opening;
    opening.catch(() => {
      if (openRef.current === opening) openRef.current = null;
    });
    return opening;
  }, [streamUrl, handleLocalMessage, rest]);

  /** Record a request. `already` is a recording begun by talking over Ray. */
  const startLocalTurn = useCallback(async (already?: Take) => {
    if (typeof window === "undefined") return;
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("This browser cannot record microphone audio.");
      return;
    }

    // Stop talking first, and allow sound for the answer while this is still the tap.
    mutedRef.current = true;
    player().stop();
    player().unlock();
    dropTake();
    localTurnRef.current += 1;
    const turn = localTurnRef.current;
    const epoch = epochRef.current;
    recordingRef.current = true;
    talkedOver.current = already !== undefined;
    setError(null);
    setTranscript("");

    // The connection is made alongside the microphone; recording waits only for the
    // microphone.
    const request = {
      type: "start",
      ...localRef.current.turnContext?.(),
      speak: speechEnabledRef.current,
    };
    const announce = (socket: WebSocket) => {
      socket.send(JSON.stringify(request));
      announcedRef.current = { socket, turn };
    };
    const gaveUp = (problem: unknown) => {
      // Once everything is said, sending it is tried again below.
      if (turn !== localTurnRef.current || !recordingRef.current) return;
      localTurnRef.current += 1;
      dropTake();
      if (problem instanceof Error && problem.message) setError(problem.message);
      setState(rest());
    };
    connect().then(announce).catch(gaveUp);

    let take = already;
    if (!take) {
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      } catch {
        gaveUp(new Error("Microphone permission denied."));
        return;
      }
      if (turn !== localTurnRef.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      take = record(stream);
    }
    takeRef.current = take;
    setMicStream(take.stream);
    setState("listening");

    const { recorder, chunks, stream } = take;
    recorder.onstop = async () => {
      stream.getTracks().forEach((track) => track.stop());
      setMicStream((current) => (current === stream ? null : current));
      const audio = await new Blob(chunks, { type: recorder.mimeType }).arrayBuffer();
      let problem: unknown;
      for (let attempt = 0; attempt < SEND_TRIES && epoch === epochRef.current; attempt += 1) {
        if (attempt > 0) await new Promise((resolve) => setTimeout(resolve, SEND_WAIT_MS));
        try {
          const socket = await connect();
          if (epoch !== epochRef.current) return;
          if (socket.readyState !== WebSocket.OPEN) continue;
          const told = announcedRef.current;
          if (told?.socket !== socket || told.turn !== turn) announce(socket);
          socket.send(audio);
          socket.send(JSON.stringify({ type: "stop" }));
          awaitingRef.current = true;
          return;
        } catch (failed) {
          problem = failed;
        }
      }
      if (epoch !== epochRef.current) return;
      setError(problem instanceof Error && problem.message ? problem.message : LOST);
      if (!recordingRef.current) setState(rest());
    };
  }, [connect, dropTake, player, rest]);

  /** Send what has been said. */
  const stopLocalTurn = useCallback(() => {
    recordingRef.current = false;
    const take = takeRef.current;
    takeRef.current = null;
    if (take?.recorder.state === "recording") {
      take.recorder.stop();
      setState("thinking");
    } else {
      // Done before the microphone was ready: there is nothing to send.
      localTurnRef.current += 1;
      setState(rest());
    }
  }, [rest]);

  const cancelListening = useCallback(() => {
    if (!localReady) {
      stopRecognition();
      return;
    }
    localTurnRef.current += 1;
    dropTake();
    void openRef.current?.then((socket) => socket.send(JSON.stringify({ type: "cancel" }))).catch(() => undefined);
    setState(rest());
  }, [localReady, stopRecognition, dropTake, rest]);

  // Talking while Ray speaks stops Ray and is heard as the next request.
  useEffect(() => {
    if (!localReady || state !== "speaking") return;
    const talk = new TalkOver();
    let done = false;
    let stream: MediaStream | null = null;
    let take: Take | null = null;
    let since = 0;
    let timer: ReturnType<typeof setInterval> | undefined;

    const watch = async () => {
      try {
        const input = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true },
        });
        if (done) {
          input.getTracks().forEach((track) => track.stop());
          return;
        }
        stream = input;
        const context = player().unlock();
        const meter = context.createAnalyser();
        meter.fftSize = 2048;
        context.createMediaStreamSource(input).connect(meter);
        const data = new Uint8Array(meter.fftSize);
        const own = new Uint8Array(256);
        const audible = () => {
          const voice = player().analyser;
          if (!voice) return false;
          voice.getByteTimeDomainData(own);
          return own.some((value) => Math.abs(value - 128) > 2);
        };
        timer = setInterval(() => {
          meter.getByteTimeDomainData(data);
          const level = Math.min(1, Math.sqrt(data.reduce((sum, value) => sum + ((value - 128) / 128) ** 2, 0) / data.length) * 4);
          const now = performance.now();
          const heard = talk.feed(level, now, audible());
          // Always recording, started afresh while nothing is happening, so the soft
          // start of a sentence is already there when the person turns out to be talking.
          if (take && heard === "quiet" && now - since > PRE_ROLL_MS) {
            take.recorder.ondataavailable = null;
            take.recorder.stop();
            take = null;
          }
          if (!take) {
            take = record(input);
            since = now;
          }
          if (heard === "talking") {
            done = true;
            clearInterval(timer);
            void startLocalTurn(take);
          }
        }, 30);
      } catch {
        // Without the microphone the button still stops Ray.
      }
    };
    void watch();

    return () => {
      clearInterval(timer);
      // A recording that became the next request keeps its microphone.
      if (!done) {
        if (take) discard(take);
        stream?.getTracks().forEach((track) => track.stop());
      }
      done = true;
    };
  }, [localReady, state, player, startLocalTurn]);

  // --- public controls ---------------------------------------------------------
  const stop = useCallback(() => {
    silence();
    if (localReady) {
      resetLocal();
      setState("idle");
    } else {
      stopRecognition();
    }
  }, [localReady, resetLocal, stopRecognition, silence]);

  const toggleArmed = useCallback(() => {
    silence();
    if (localReady) {
      if (state === "listening") stopLocalTurn();
      else void startLocalTurn();
      return;
    }
    if (state === "idle") startRecognition("wake");
    else stopRecognition();
  }, [localReady, startLocalTurn, stopLocalTurn, startRecognition, stopRecognition, state, silence]);

  const pushToTalk = useCallback(() => {
    silence();
    if (localReady) {
      // While Ray is speaking or thinking, a tap starts the next request; the answer
      // being written is finished and kept.
      if (state === "listening") stopLocalTurn();
      else void startLocalTurn();
      return;
    }
    if (state === "speaking") {
      // Barge in on a spoken reply and start a fresh push-to-talk turn.
      setState("idle");
      startRecognition("push");
    } else if (state === "listening") {
      if (modeRef.current === "push") finishPush();
      else stopRecognition();
    } else {
      startRecognition("push");
    }
  }, [localReady, stopLocalTurn, startLocalTurn, startRecognition, stopRecognition, finishPush, state, silence]);

  const setThinking = useCallback((thinking: boolean) => {
    if (thinking) {
      setState("thinking");
    } else {
      setState((current) => {
        if (current === "thinking") return armedRef.current ? "armed" : "idle";
        return current;
      });
    }
  }, []);

  // Arming needs a user gesture for microphone permission, so a backend that
  // reports wake word enabled cannot auto-arm; it only makes the affordance the
  // primary one.
  useEffect(() => {
    if (!wakeWordEnabled) return;
    setError(null);
  }, [wakeWordEnabled]);

  useEffect(() => stop, [stop]);
  useEffect(() => () => playerRef.current?.close(), []);

  return {
    state,
    micStream,
    playback,
    supported: supported || canUseLocalVoice(localReady, typeof MediaRecorder !== "undefined", typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia),
    transcript,
    lastWake,
    error,
    speechEnabled: speechEnabled && (speechSupported || localReady),
    localReady,
    toggleSpeech,
    toggleArmed,
    pushToTalk,
    stop,
    hush,
    cancelListening,
    talkedOver,
    setThinking,
    speak,
    wordPulse,
  };
}
