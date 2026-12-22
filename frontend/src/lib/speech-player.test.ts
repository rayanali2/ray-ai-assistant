import { describe, expect, it, vi } from "vitest";
import { SpeechPlayer } from "./speech-player";

/** Just enough of Web Audio to see what was scheduled, and when. */
function setup(state: AudioContextState = "running") {
  const sources: { start: number | null; stopped: boolean; onended: (() => void) | null }[] = [];
  const context = {
    state,
    currentTime: 10,
    destination: {},
    resume: () => Promise.resolve(),
    close: () => Promise.resolve(),
    createAnalyser: () => ({ fftSize: 0, connect: () => undefined }),
    createBuffer: (_: number, length: number, rate: number) => ({
      duration: length / rate,
      getChannelData: () => new Float32Array(length),
    }),
    createBufferSource: () => {
      const source = {
        start: null as number | null,
        stopped: false,
        onended: null as (() => void) | null,
        buffer: null,
      };
      sources.push(source);
      return Object.assign(source, {
        connect: () => undefined,
        disconnect: () => undefined,
        start: (at: number) => { (source as { begun?: number }).begun = at; },
        stop: () => { source.stopped = true; },
      });
    },
  };
  const events = { onStart: vi.fn(), onDone: vi.fn(), onBlocked: vi.fn() };
  const player = new SpeechPlayer(events, () => context as unknown as AudioContext);
  const begun = () => sources.map((source) => (source as { begun?: number }).begun);
  return { player, events, sources, begun };
}

const second = new Uint8Array(48_000); // one second at 24 kHz

describe("speech player", () => {
  it("plays each piece exactly where the last one ends", () => {
    const { player, events, begun } = setup();
    player.play(second, 24_000);
    player.play(second, 24_000);
    expect(begun()[1]).toBeCloseTo((begun()[0] as number) + 1);
    expect(events.onStart).toHaveBeenCalledTimes(1);
  });
  it("is done only when everything has played and no more is coming", () => {
    const { player, events, sources } = setup();
    player.play(second, 24_000);
    sources[0].onended?.();
    expect(events.onDone).not.toHaveBeenCalled();
    player.play(second, 24_000);
    player.finish();
    expect(events.onDone).not.toHaveBeenCalled();
    sources[1].onended?.();
    expect(events.onDone).toHaveBeenCalledTimes(1);
  });
  it("is done at once when there was nothing to say", () => {
    const { player, events } = setup();
    player.finish();
    expect(events.onDone).toHaveBeenCalledTimes(1);
  });
  it("goes silent at once when stopped", () => {
    const { player, events, sources } = setup();
    player.play(second, 24_000);
    player.play(second, 24_000);
    player.stop();
    expect(sources.every((source) => source.stopped && source.onended === null)).toBe(true);
    expect(player.busy).toBe(false);
    expect(events.onDone).not.toHaveBeenCalled();
  });
  it("says so when the browser will not let sound out", () => {
    vi.useFakeTimers();
    const { player, events } = setup("suspended");
    player.play(second, 24_000);
    vi.advanceTimersByTime(1500);
    expect(events.onBlocked).toHaveBeenCalledTimes(1);
    expect(player.busy).toBe(false);
    vi.useRealTimers();
  });
});
