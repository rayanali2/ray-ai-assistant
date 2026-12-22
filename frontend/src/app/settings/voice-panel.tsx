"use client";

import { useEffect, useRef, useState } from "react";

import { Panel } from "@/components/panel";
import { getCurrentUser } from "@/lib/user";
import {
  chooseVoice,
  chosenVoice,
  groupedVoices,
  listVoices,
  previewVoice,
  voiceInUse,
  type Passage,
  type VoiceOption,
} from "@/lib/voices";

const PASSAGES: { passage: Passage; label: string }[] = [
  { passage: "short", label: "Short" },
  { passage: "long", label: "Longer" },
];

/** Which voice Ray speaks with. Listening to one does not change the choice. */
export function VoicePanel() {
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  const [chosen, setChosen] = useState<string | null>(null);
  /** The sample being fetched or played, as "voice passage". */
  const [active, setActive] = useState<{ key: string; playing: boolean } | null>(null);
  const [note, setNote] = useState("");
  const audio = useRef<HTMLAudioElement | null>(null);
  /** Counts requests, so a sample that arrives late is not played over another. */
  const request = useRef(0);

  const stop = () => {
    request.current += 1;
    audio.current?.pause();
    audio.current = null;
    setActive(null);
  };

  useEffect(() => {
    void listVoices()
      .then(setVoices)
      .catch(() => setNote("The voices could not be loaded."));
    void getCurrentUser()
      .then((user) => setChosen(chosenVoice(user.preferences)))
      .catch(() => undefined);
    return () => {
      request.current += 1;
      audio.current?.pause();
    };
  }, []);

  const listen = async (voice: VoiceOption, passage: Passage) => {
    const key = `${voice.id} ${passage}`;
    const wasActive = active?.key === key;
    stop();
    if (wasActive) return;
    const mine = request.current;
    setNote("");
    setActive({ key, playing: false });
    try {
      const sample = await previewVoice(voice.id, passage);
      if (mine !== request.current) return;
      const url = URL.createObjectURL(sample);
      const sound = new Audio(url);
      audio.current = sound;
      const done = () => {
        URL.revokeObjectURL(url);
        if (audio.current === sound) stop();
      };
      sound.onended = done;
      sound.onerror = done;
      await sound.play();
      setActive({ key, playing: true });
    } catch (error) {
      if (mine !== request.current) return;
      setActive(null);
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

  const current = voiceInUse(voices, chosen);

  return (
    <Panel title="Voice">
      {voices.length === 0 ? (
        <p className="text-sm text-hud-muted">{note || "Loading the voices..."}</p>
      ) : (
        <div className="flex flex-col gap-4">
          {groupedVoices(voices).map((group) => (
            <section key={group.title} aria-label={group.title}>
              <h3 className="mb-2 text-sm font-medium text-hud-muted">{group.title}</h3>
              <ul className="flex flex-col gap-2">
                {group.voices.map((voice) => (
                  <li
                    key={voice.id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-hud-border px-3 py-2"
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
                    <div className="flex flex-wrap gap-2">
                      {PASSAGES.map(({ passage, label }) => {
                        const mine = active?.key === `${voice.id} ${passage}` ? active : null;
                        return (
                          <button
                            key={passage}
                            type="button"
                            disabled={!voice.ready}
                            onClick={() => void listen(voice, passage)}
                            aria-label={`${mine ? "Stop" : "Play"} ${label.toLowerCase()} sample of ${voice.label}`}
                            className="min-w-20 rounded border border-hud-border px-3 py-1 text-sm text-hud-text disabled:opacity-40"
                          >
                            {mine === null ? `\u25b6 ${label}` : mine.playing ? "Stop" : "Preparing\u2026"}
                          </button>
                        );
                      })}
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
            </section>
          ))}
          <p className="text-xs text-hud-muted">
            New voices: Pocket TTS by Kyutai, with voices from the CSTR VCTK Corpus (University of
            Edinburgh), both CC BY 4.0, and from Voice-Zero, CC0.
          </p>
        </div>
      )}
      {note && voices.length > 0 && <p className="mt-2 text-xs text-hud-muted" role="status">{note}</p>}
    </Panel>
  );
}
