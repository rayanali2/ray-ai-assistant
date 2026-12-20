import { describe, expect, it } from "vitest";
import type { ProviderActivity } from "@/hooks/use-chat";
import { compact, describeActivity, remaining, resetTime, tightest, weekOverWeek, type Limit } from "./providers";

const limit = (used_percent: number, expired = false): Limit => ({
  key: "k", label: "Week", used_percent, resets_at: null, source: "reported", observed_at: "2026-12-19T00:00:00Z", expired,
});
const doing = (label: string, phase: ProviderActivity["phase"], purpose: ProviderActivity["purpose"] = "agent"): ProviderActivity =>
  ({ label, phase, purpose, detail: "" });

describe("allowances", () => {
  it("shows the window that will run out first", () => {
    expect(tightest([limit(20), limit(64), limit(50)])?.used_percent).toBe(64);
  });
  it("ignores a window that has already reset", () => {
    expect(tightest([limit(99, true), limit(10)])?.used_percent).toBe(10);
    expect(tightest([limit(99, true)])).toBeNull();
  });
  it("never shows less than nothing left", () => expect(remaining(limit(104))).toBe(0));
  it("says when a window resets, only as precisely as needed", () => {
    const now = new Date(2026, 11, 19, 6, 0);
    expect(resetTime(new Date(2026, 11, 19, 6, 50).toISOString(), now, "en-US")).toMatch(/^6:50\sAM$/);
    expect(resetTime(new Date(2026, 11, 23, 14, 1).toISOString(), now, "en-US")).toMatch(/^Wed 2:01\sPM$/);
    expect(resetTime(new Date(2027, 0, 4).toISOString(), now, "en-US")).toBe("Jan 4");
  });
});

describe("what Ray says it is doing", () => {
  it("names everyone who was asked", () => {
    expect(describeActivity({ a: doing("Claude", "started", "delegate"), b: doing("ChatGPT", "answering", "delegate") }, "providers.ask"))
      .toBe("Asking Claude and ChatGPT");
  });
  it("says so when a provider failed and another took over", () => {
    expect(describeActivity({ a: doing("Gemini", "failed"), b: doing("Claude", "started") }, null))
      .toBe("Gemini could not answer. Trying Claude");
  });
  it("names the tool in plain words", () => expect(describeActivity({}, "calendar.list")).toBe("Checking your calendar"));
  it("claims nothing it was not told", () => expect(describeActivity({}, null)).toBe("Thinking"));
});

describe("usage figures", () => {
  it("shortens large counts", () => {
    expect([999, 1516, 84145, 999_600].map(compact)).toEqual(["999", "1.5K", "84K", "1.0M"]);
  });
  it("compares with last week only when there was one", () => {
    expect(weekOverWeek([...Array(7).fill(0), 1, 2, 3, 4, 5, 6, 7])).toBeNull();
    expect(weekOverWeek([...Array(7).fill(10), ...Array(7).fill(15)])).toBe(50);
  });
});
