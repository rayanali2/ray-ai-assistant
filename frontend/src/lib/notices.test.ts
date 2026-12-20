import { describe, expect, it } from "vitest";
import { cannedWarning } from "./notices";

describe("canned reply warning", () => {
  it("warns whenever the practice provider is answering", () => {
    expect(cannedWarning({ llm_provider: "mock" })).toContain("canned replies");
  });
  it("gives the real reason when a quota ran out", () => {
    expect(cannedWarning({ llm_provider: "mock", diagnostics: { gemini_quota: "Gemini daily quota used up, resets in 11h" } })).toContain("resets in 11h");
  });
  it("stays quiet for real providers, even while one of their models rests", () => {
    expect(cannedWarning({ llm_provider: "gemini", diagnostics: { gemini_quota: "busy" } })).toBeNull();
    expect(cannedWarning(null)).toBeNull();
  });
});
