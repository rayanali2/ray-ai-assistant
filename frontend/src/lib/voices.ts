import { getCurrentUser, updateCurrentUser } from "@/lib/user";

import type { components } from "@/lib/api-types";

export type VoiceOption = components["schemas"]["VoiceOption"];
export type Passage = components["schemas"]["PreviewRequest"]["passage"];

export const listVoices = async (): Promise<VoiceOption[]> => {
  const response = await fetch("/api/voice/voices", { cache: "no-store" });
  if (!response.ok) throw new Error("Could not load the voices.");
  return (await response.json()) as VoiceOption[];
};

/** A short or a longer passage in the voice, as a sound the browser can play. */
export const previewVoice = async (voice: string, passage: Passage): Promise<Blob> => {
  const response = await fetch("/api/voice/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ voice, passage }),
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => null)) as { detail?: string } | null;
    throw new Error(detail?.detail ?? "That voice could not speak.");
  }
  return response.blob();
};

/** The voice chosen so far, if any. It lives with the other preferences. */
export const chosenVoice = (preferences: Record<string, unknown> | undefined): string | null => {
  const value = preferences?.tts_voice;
  return typeof value === "string" && value !== "" ? value : null;
};

/** The two engines, newest first, for listing them apart. */
export const groupedVoices = (voices: VoiceOption[]) =>
  [
    { title: "New voices", voices: voices.filter((voice) => voice.id.startsWith("pocket:")) },
    { title: "Kokoro voices", voices: voices.filter((voice) => voice.id.startsWith("kokoro:")) },
  ].filter((group) => group.voices.length > 0);

/** The voice Ray speaks with: the choice if it can speak, otherwise the default. */
export const voiceInUse = (voices: VoiceOption[], chosen: string | null): string | null => {
  const picked = voices.find((voice) => voice.id === chosen && voice.ready);
  return (picked ?? voices.find((voice) => voice.default))?.id ?? null;
};

/** Saves the choice and leaves every other preference as it was. */
export const chooseVoice = async (voice: string): Promise<void> => {
  const user = await getCurrentUser();
  await updateCurrentUser({ preferences: { ...user.preferences, tts_voice: voice } });
};
