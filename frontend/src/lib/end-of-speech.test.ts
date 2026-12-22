import { describe, expect, it } from "vitest";
import { EndOfSpeech, pauseAllowed, TalkOver } from "./end-of-speech";

/** Feeds `[level, milliseconds]` stretches and reports the first decision, and when. */
function run(levels: [number, number][], every = 50) {
  const detector = new EndOfSpeech();
  let now = 0;
  for (const [level, ms] of levels) {
    for (let elapsed = 0; elapsed < ms; elapsed += every, now += every) {
      const result = detector.feed(level, now);
      if (result !== "waiting") return { result, now };
    }
  }
  return { result: "waiting", now };
}

/** Talking as it really sounds: words with short dips between them. */
function talking(ms: number): [number, number][] {
  return Array.from({ length: Math.round(ms / 400) }, (): [number, number][] => [[0.4, 300], [0.02, 100]]).flat();
}

describe("end of speech", () => {
  it("sends a short interruption that never rises above its own start", () => {
    const detector = new EndOfSpeech(true);
    let result = "waiting";
    for (let now = 0; now < 2000 && result === "waiting"; now += 50) result = detector.feed(0.02, now);
    expect(result).toBe("finished");
  });
  it("finishes shortly after a quick question", () => {
    const { result, now } = run([[0.02, 500], [0.4, 2000], [0.02, 3000]]);
    expect(result).toBe("finished");
    expect(now).toBeGreaterThan(3700);
    expect(now).toBeLessThan(4000);
  });
  it("waits through a short pause for breath", () => {
    expect(run([[0.02, 300], [0.4, 800], [0.03, 900], [0.4, 800]]).result).toBe("waiting");
  });
  it("waits through thinking pauses once someone has been talking a while", () => {
    expect(run([[0.02, 300], ...talking(4000), [0.02, 2500], ...talking(2000)]).result).toBe("waiting");
    expect(run([[0.02, 300], ...talking(20000), [0.02, 4500], ...talking(2000)]).result).toBe("waiting");
  });
  it("keeps several minutes of rambling in one piece", () => {
    const ramble = Array.from({ length: 30 }, (): [number, number][] => [...talking(8000), [0.02, 3500]]).flat();
    expect(run([[0.02, 300], ...ramble]).result).toBe("waiting");
    expect(run([[0.02, 300], ...ramble, [0.02, 6000]]).result).toBe("finished");
  });
  it("still ends after a long dictation", () => {
    const { result, now } = run([[0.02, 300], ...talking(20000), [0.02, 8000]]);
    expect(result).toBe("finished");
    expect(now).toBeLessThan(20300 + 5500);
  });
  it("does not take a slowed-down page for silence", () => {
    // In the background a timer may run once a second.
    expect(run([[0.02, 1000], [0.4, 3000], [0.02, 4000]], 1000).result).toBe("waiting");
  });
  it("does not take a noisy room for a voice", () => {
    expect(run([[0.25, 500], [0.6, 1000], [0.25, 3000]]).result).toBe("finished");
    expect(run([[0.25, 13000]]).result).toBe("nobody");
  });
  it("gives up when nobody speaks", () => {
    const { result, now } = run([[0.01, 14000]]);
    expect(result).toBe("nobody");
    expect(now).toBeGreaterThan(11900);
    expect(now).toBeLessThan(12200);
  });
  it("allows longer pauses the longer someone has talked", () => {
    expect(pauseAllowed(1000)).toBeLessThan(pauseAllowed(5000));
    expect(pauseAllowed(5000)).toBeLessThan(pauseAllowed(60000));
  });
});

describe("talking over Ray", () => {
  function heard(levels: [number, number][]) {
    const talk = new TalkOver();
    const seen = new Set<string>();
    let now = 0;
    for (const [level, ms] of levels) {
      for (let elapsed = 0; elapsed < ms; elapsed += 30, now += 30) seen.add(talk.feed(level, now));
    }
    return seen;
  }

  it("learns Ray's echo only while Ray is heard, and when Ray gets louder", () => {
    const talk = new TalkOver();
    const seen = new Set<string>();
    let now = 0;
    const play = (level: number, ms: number, audible: boolean) => {
      for (const end = now + ms; now < end; now += 30) seen.add(talk.feed(level, now, audible));
    };
    play(0.05, 300, true); // "Sure."
    play(0.01, 1000, false);
    play(0.18, 3000, true);
    play(0.28, 3000, true);
    expect(seen.has("talking")).toBe(false);
    play(0.6, 400, true);
    expect(seen.has("talking")).toBe(true);
  });
  it("hears someone who keeps talking", () => {
    expect(heard([[0.02, 800], [0.4, 600]]).has("talking")).toBe(true);
  });
  it("allows the small gaps between words", () => {
    expect(heard([[0.02, 800], [0.4, 180], [0.02, 90], [0.4, 180]]).has("talking")).toBe(true);
  });
  it("hears a voice that echo cancellation lets through only in bursts", () => {
    expect(heard([[0.02, 800], [0.9, 150], [0.02, 600], [0.9, 150]]).has("talking")).toBe(true);
  });
  it("ignores a cough or a key press", () => {
    const seen = heard([[0.02, 800], [0.6, 150], [0.02, 600]]);
    expect(seen.has("talking")).toBe(false);
    expect(seen.has("maybe")).toBe(true);
  });
  it("keeps a recording through a soft word or a short gap before the sentence gets going", () => {
    const talk = new TalkOver();
    for (let now = 0; now < 800; now += 30) talk.feed(0.02, now);
    expect(talk.feed(0.4, 810)).toBe("maybe");
    expect(talk.feed(0.05, 1200)).toBe("maybe");
    expect(talk.feed(0.02, 1700)).toBe("quiet");
  });
  it("is not set off by what is left of Ray's own voice", () => {
    expect(heard([[0.15, 800], [0.2, 2000]]).has("talking")).toBe(false);
  });
});
