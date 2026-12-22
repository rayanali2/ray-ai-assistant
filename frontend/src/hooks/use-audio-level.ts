"use client";

import { useEffect, useRef, type RefObject } from "react";

import type { Voice } from "@/hooks/use-voice";
import { smoothLevel } from "@/lib/hud";

/**
 * How loud the current speaker is, 0 to 1, measured from the real audio.
 *
 * `measured` turns true with the first real reading of a recording: before that the level
 * is only a leftover, and would be mistaken for how quiet the room is.
 *
 * It is a ref and not state because it changes every frame and only the canvas reads
 * it. The browser does not expose the audio of its own speech synthesis, so there the
 * level follows the words as they are spoken.
 */
export function useAudioLevel(voice: Voice): { level: RefObject<number>; measured: RefObject<boolean> } {
  const { state, micStream, playback, wordPulse, localReady } = voice;
  const level = useRef(0);
  const measured = useRef(false);
  const contextRef = useRef<AudioContext | null>(null);

  useEffect(() => {
    measured.current = false;
    if (state !== "armed" && state !== "listening" && state !== "speaking") {
      level.current = 0;
      return;
    }
    let disposed = false;
    let ownedStream: MediaStream | null = null;
    let source: AudioNode | null = null;
    // Ray's own voice is already metered by what plays it.
    let analyser: AnalyserNode | null = state === "speaking" ? playback : null;
    let words = wordPulse.current;
    let wordAt = 0;
    let meteredAt = 0;

    const connect = async () => {
      if (state === "speaking") return;
      try {
        // Local recording shares its own stream; only browser recognition needs another.
        const input = micStream ?? (localReady ? null : await navigator.mediaDevices.getUserMedia({ audio: true }));
        if (!micStream) ownedStream = input;
        if (disposed) { ownedStream?.getTracks().forEach((track) => track.stop()); return; }
        if (!input) return;
        const context = contextRef.current ?? new AudioContext();
        contextRef.current = context;
        await context.resume();
        if (disposed) return;
        analyser = context.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = .7;
        source = context.createMediaStreamSource(input);
        source.connect(analyser);
      } catch {
        // Metering must never prevent voice use if Web Audio or permission fails.
      }
    };
    void connect();

    const data = new Uint8Array(256);
    // A timer and not animation frames: frames stop when the window is covered, and
    // the end of a sentence is judged from this level.
    const timer = setInterval(() => {
      const time = performance.now();
      let target = 0;
      if (analyser) {
        analyser.getByteTimeDomainData(data);
        target = Math.min(1, Math.sqrt(data.reduce((sum, value) => sum + ((value - 128) / 128) ** 2, 0) / data.length) * 4);
      } else if (state === "speaking") {
        if (wordPulse.current !== words) { words = wordPulse.current; wordAt = time; }
        target = wordAt === 0 ? 0 : .75 * Math.exp(-(time - wordAt) / 170);
      }
      if (analyser && !measured.current) {
        meteredAt ||= time;
        // A meter that has only just been connected reads exactly nothing.
        if (target === 0 && time - meteredAt < 500) return;
        measured.current = true;
        level.current = target;
        return;
      }
      level.current = smoothLevel(level.current, target);
    }, 25);
    return () => {
      disposed = true;
      clearInterval(timer);
      source?.disconnect();
      if (source) analyser?.disconnect();
      ownedStream?.getTracks().forEach((track) => track.stop());
    };
  }, [state, micStream, playback, wordPulse, localReady]);

  useEffect(() => () => { void contextRef.current?.close(); contextRef.current = null; }, []);
  return { level, measured };
}
