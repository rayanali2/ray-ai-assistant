"use client";

import { useEffect, useRef, useState } from "react";

import { Panel } from "@/components/panel";
import { getCurrentUser } from "@/lib/user";
import { chooseVoice, chosenVoice, listVoices, previewVoice, type VoiceOption } from "@/lib/voices";

/** Which voice Ray speaks with. Listening to one does not change the choice. */
export function VoicePanel() {
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  const [chosen, setChosen] = useState<string | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const audio = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    void listVoices()
      .then(setVoices)
      .catch(() => setNote("The voices could not be loaded."));
    void getCurrentUser()
      .then((user) => setChosen(chosenVoice(user.preferences)))
      .catch(() => undefined);
    return () => audio.current?.pause();
  }, []);

  const stop = () => {
    audio.current?.pause();
    audio.current = null;
    setPlaying(null);
  };

  const listen = async (voice: VoiceOption) => {
    if (playing === voice.id) return stop();
    stop();
    setNote("");
    setPlaying(voice.id);
    try {
      const url = URL.createObjectURL(await previewVoice(voice.id));
      const sound = new Audio(url);
      audio.current = sound;
      const done = () => {
        URL.revokeObjectURL(url);
        if (audio.current === sound) stop();
      };
      sound.onended = done;
      sound.onerror = done;
      await sound.play();
    } catch (error) {
      setPlaying(null);
      setNote(error instanceof Error ? error.message : "That voice could not speak.");
    }
  };

  const choose = async (voice: VoiceOption) => {
    try {
      await chooseVoice(voice.id);
      setChosen(voice.id);
      setNote(`Ray will speak as ${voice.label} from the next reply.`);
    } catch {
      setNote("The choice could not be saved.");
    }
  };

  const current = chosen;

  return (
    <Panel title="Voice">
      {voices.length === 0 ? (
        <p className="text-sm text-hud-muted">{note || "Loading the voices..."}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {voices.map((voice) => (
            <li
              key={voice.id}
              className="flex items-center justify-between gap-3 rounded-md border border-hud-border px-3 py-2"
            >
              <div>
                <p className="text-sm font-medium text-hud-text">
                  {voice.label}
                  {current === voice.id && <span className="ml-2 text-xs text-hud-accent">In use</span>}
                </p>
                <p className="text-xs text-hud-muted">
                  {voice.ready ? voice.description : "Not installed on this computer"}
                </p>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={!voice.ready}
                  onClick={() => void listen(voice)}
                  className="rounded border border-hud-border px-3 py-1 text-sm text-hud-text disabled:opacity-40"
                >
                  {playing === voice.id ? "Stop" : "Listen"}
                </button>
                <button
                  type="button"
                  disabled={!voice.ready || current === voice.id}
                  onClick={() => void choose(voice)}
                  className="rounded bg-hud-accent px-3 py-1 text-sm font-medium text-black disabled:opacity-40"
                >
                  Use this voice
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {note && voices.length > 0 && <p className="mt-2 text-xs text-hud-muted">{note}</p>}
    </Panel>
  );
}
