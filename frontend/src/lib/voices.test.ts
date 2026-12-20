import { describe, expect, it } from "vitest";

import { chosenVoice } from "@/lib/voices";

describe("chosenVoice", () => {
  it("reads the saved voice", () => {
    expect(chosenVoice({ tts_voice: "kokoro:bf_emma", theme: "dark" })).toBe("kokoro:bf_emma");
  });
  it("is empty when nothing, or something odd, was saved", () => {
    expect(chosenVoice(undefined)).toBeNull();
    expect(chosenVoice({})).toBeNull();
    expect(chosenVoice({ tts_voice: "" })).toBeNull();
    expect(chosenVoice({ tts_voice: 3 })).toBeNull();
  });
});
