import { describe, expect, it } from "vitest";
import { EndOfSpeech } from "./end-of-speech";

function run(levels: [number, number][]) {
  const detector = new EndOfSpeech();
  let now = 0;
  for (const [level, ms] of levels) {
    for (let elapsed = 0; elapsed < ms; elapsed += 50, now += 50) {
      const result = detector.feed(level, now);
      if (result !== "waiting") return { result, now };
    }
  }
  return { result: "waiting", now };
}

describe("end of speech", () => {
  it("finishes shortly after someone stops talking", () => {
    const { result, now } = run([[0.02, 500], [0.4, 2000], [0.02, 3000]]);
    expect(result).toBe("finished");
    expect(now).toBeGreaterThan(3700);
    expect(now).toBeLessThan(4000);
  });
  it("waits through a short pause for breath", () => {
    expect(run([[0.02, 300], [0.4, 800], [0.03, 900], [0.4, 800]]).result).toBe("waiting");
  });
  it("does not take a noisy room for a voice", () => {
    expect(run([[0.25, 500], [0.6, 1000], [0.25, 3000]]).result).toBe("finished");
    expect(run([[0.25, 9000]]).result).toBe("nobody");
  });
  it("gives up when nobody speaks", () => {
    expect(run([[0.01, 9000]])).toEqual({ result: "nobody", now: 8050 });
  });
});
