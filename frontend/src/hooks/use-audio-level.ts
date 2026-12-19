"use client";

import { useEffect, useRef, type RefObject } from "react";

import type { Voice } from "@/hooks/use-voice";
import { smoothLevel } from "@/lib/hud";

/**
 * How loud the current speaker is, 0 to 1, measured from the real audio.
 *
 * It is a ref and not state because it changes every frame and only the canvas reads
 * it. The browser does not expose the audio of its own speech synthesis, so there the
 * level follows the words as they are spoken.
 */
export function useAudioLevel(voice: Voice): RefObject<number> {
  const { state, micStream, playbackAudio, wordPulse, localReady } = voice;
  const level = useRef(0);
  const contextRef = useRef<AudioContext | null>(null);
  const sources = useRef(new WeakMap<HTMLAudioElement, MediaElementAudioSourceNode>());

  useEffect(() => {
    if (state !== "armed" && state !== "listening" && state !== "speaking") {
      level.current = 0;
      return;
    }
    let disposed = false;
    let frame = 0;
    let ownedStream: MediaStream | null = null;
    let source: AudioNode | null = null;
    let analyser: AnalyserNode | null = null;
    let words = wordPulse.current;
    let wordAt = 0;

    const connect = async () => {
      try {
        // Local recording shares its own stream; only browser recognition needs another.
        const input =
          state === "speaking" ? null
          : micStream ?? (localReady ? null : await navigator.mediaDevices.getUserMedia({ audio: true }));
        if (!micStream) ownedStream = input;
        if (disposed) { ownedStream?.getTracks().forEach((track) => track.stop()); return; }
        if (!input && !playbackAudio) return;
        const context = contextRef.current ?? new AudioContext();
        contextRef.current = context;
        await context.resume();
        if (disposed) return;
        analyser = context.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = .7;
        if (input) source = context.createMediaStreamSource(input);
        else if (playbackAudio) {
          source = sources.current.get(playbackAudio) ?? context.createMediaElementSource(playbackAudio);
          sources.current.set(playbackAudio, source as MediaElementAudioSourceNode);
          source.connect(context.destination);
        }
        source?.connect(analyser);
      } catch {
        // Metering must never prevent voice use if Web Audio or permission fails.
      }
    };
    void connect();

    const data = new Uint8Array(256);
    const tick = (time: number) => {
      let target = 0;
      if (analyser) {
        analyser.getByteTimeDomainData(data);
        target = Math.min(1, Math.sqrt(data.reduce((sum, value) => sum + ((value - 128) / 128) ** 2, 0) / data.length) * 4);
      } else if (state === "speaking") {
        if (wordPulse.current !== words) { words = wordPulse.current; wordAt = time; }
        target = wordAt === 0 ? 0 : .75 * Math.exp(-(time - wordAt) / 170);
      }
      level.current = smoothLevel(level.current, target);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      disposed = true;
      cancelAnimationFrame(frame);
      source?.disconnect();
      analyser?.disconnect();
      ownedStream?.getTracks().forEach((track) => track.stop());
    };
  }, [state, micStream, playbackAudio, wordPulse, localReady]);

  useEffect(() => () => { void contextRef.current?.close(); contextRef.current = null; }, []);
  return level;
}
