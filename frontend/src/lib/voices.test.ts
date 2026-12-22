import { describe, expect, it } from "vitest";

import { chosenVoice, groupedVoices, voiceInUse, type VoiceOption } from "@/lib/voices";

const voice = (id: string, more: Partial<VoiceOption> = {}): VoiceOption => ({
  id,
  label: id,
  description: "",
  ready: true,
  default: false,
  ...more,
});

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

describe("the list of voices", () => {
  const all = [voice("pocket:fantine", { default: true }), voice("kokoro:bf_emma")];
  it("is grouped by engine", () => {
    expect(groupedVoices(all).map((group) => group.title)).toEqual(["New voices", "Kokoro voices"]);
    expect(groupedVoices([all[1]])).toHaveLength(1);
  });
  it("marks the choice, or the default when there is no usable choice", () => {
    expect(voiceInUse(all, "kokoro:bf_emma")).toBe("kokoro:bf_emma");
    expect(voiceInUse(all, null)).toBe("pocket:fantine");
    expect(voiceInUse(all, "pocket:gone")).toBe("pocket:fantine");
  });
});
