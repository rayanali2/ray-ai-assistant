import { getCurrentUser, updateCurrentUser } from "@/lib/user";

export type VoiceOption = { id: string; label: string; description: string; ready: boolean };

export const listVoices = async (): Promise<VoiceOption[]> => {
  const response = await fetch("/api/voice/voices", { cache: "no-store" });
  if (!response.ok) throw new Error("Could not load the voices.");
  return (await response.json()) as VoiceOption[];
};

/** A few seconds of the voice, as a sound the browser can play. */
export const previewVoice = async (voice: string): Promise<Blob> => {
  const response = await fetch("/api/voice/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ voice }),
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

/** Saves the choice and leaves every other preference as it was. */
export const chooseVoice = async (voice: string): Promise<void> => {
  const user = await getCurrentUser();
  await updateCurrentUser({ preferences: { ...user.preferences, tts_voice: voice } });
};
