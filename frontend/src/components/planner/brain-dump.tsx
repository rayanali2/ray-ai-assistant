"use client";

import { Mic, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { createEvent } from "@/lib/calendar";
import {
  DEFAULT_TIMEZONE,
  fromField,
  hear,
  suggest,
  toField,
  type Proposal,
} from "@/lib/planner";
import { createTask } from "@/lib/tasks";

type Row = Proposal & { key: number; chosen: boolean };
type Doing = "recording" | "hearing" | "sorting" | "saving" | null;

const BUSY: Record<Exclude<Doing, null>, string> = {
  recording: "Listening. Press stop when done.",
  hearing: "Transcribing…",
  sorting: "Extracting items…",
  saving: "Saving…",
};

/** An event needs a start and a later end. A task needs only a name. */
function problem(row: Row, tz: string): string | null {
  if (!row.title.trim()) return "Give it a name.";
  if (row.kind === "task") return null;
  if (!row.start || !row.end) return "Events need a start and end time.";
  const startIso = row.start.includes("Z") || /[+-]\d\d:\d\d$/.test(row.start) ? row.start : fromField(row.start, tz);
  const endIso = row.end.includes("Z") || /[+-]\d\d:\d\d$/.test(row.end) ? row.end : fromField(row.end, tz);
  return new Date(endIso) > new Date(startIso) ? null : "End must be after start.";
}

function toIsoInZone(value: string | null | undefined, tz: string): string {
  const raw = String(value ?? "");
  if (raw.endsWith("Z") || /[+-]\d\d:\d\d$/.test(raw)) {
    return new Date(raw).toISOString();
  }
  return fromField(raw, tz);
}

export function BrainDump({
  onSaved,
  tz = DEFAULT_TIMEZONE,
}: {
  onSaved: () => Promise<void>;
  tz?: string;
}) {
  const [text, setText] = useState("");
  const [rows, setRows] = useState<Row[] | null>(null);
  const [doing, setDoing] = useState<Doing>(null);
  const [note, setNote] = useState<{ text: string; bad?: boolean } | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);

  useEffect(() => () => recorder.current?.stream.getTracks().forEach((track) => track.stop()), []);

  const attempt = async (kind: Exclude<Doing, null>, work: () => Promise<void>) => {
    setDoing(kind);
    setNote(null);
    try {
      await work();
    } catch (reason) {
      setNote({
        text: reason instanceof Error ? reason.message : "That did not work. Try again.",
        bad: true,
      });
    }
    setDoing(null);
  };

  const record = async () => {
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      setNote({ text: "Microphone unavailable here. Type instead.", bad: true });
      return;
    }
    const parts: Blob[] = [];
    const tape = new MediaRecorder(stream);
    recorder.current = tape;
    tape.ondataavailable = (event) => parts.push(event.data);
    tape.onstop = () => {
      stream.getTracks().forEach((track) => track.stop());
      void attempt("hearing", async () => {
        const said = await hear(new Blob(parts, { type: tape.mimeType }));
        if (!said) throw new Error("Nothing was heard. Try again.");
        setText((before) => (before.trim() ? `${before.trim()}\n${said}` : said));
      });
    };
    tape.start();
    setNote(null);
    setDoing("recording");
  };

  const sort = () =>
    attempt("sorting", async () => {
      const found = await suggest(text, tz);
      setRows(found.map((row, key) => ({ ...row, key, chosen: true })));
      if (found.length === 0) setNote({ text: "No tasks or events found in that text." });
    });

  const change = (key: number, update: Partial<Row>) =>
    setRows((current) => current?.map((row) => (row.key === key ? { ...row, ...update } : row)) ?? null);
  const chosen = rows?.filter((row) => row.chosen) ?? [];

  const save = () =>
    attempt("saving", async () => {
      let saved = 0;
      try {
        for (const row of chosen) {
          const title = row.title.trim();
          if (row.kind === "task") {
            await createTask({
              title,
              description: "",
              status: "todo",
              priority: "medium",
              deadline: row.start ? toIsoInZone(row.start, tz) : null,
            });
          } else {
            await createEvent({
              title,
              description: "",
              start_time: toIsoInZone(row.start, tz),
              end_time: toIsoInZone(row.end, tz),
            });
          }
          saved += 1;
          setRows((current) => current?.filter((other) => other.key !== row.key) ?? null);
        }
        setText("");
        setRows(null);
        setNote({ text: `Added ${saved} ${saved === 1 ? "item" : "items"}.` });
      } finally {
        await onSaved();
      }
    });

  return (
    <section className="pl-card pl-dump" aria-labelledby="dump-title">
      <header className="pl-card-bar">
        <h2 id="dump-title">Quick capture</h2>
      </header>
      <div className="pl-dump-field">
        <textarea
          id="brain-dump-text"
          name="brain_dump"
          aria-label="Quick capture"
          rows={3}
          value={text}
          disabled={doing === "hearing"}
          placeholder="Econ essay due Friday at 3, gym tomorrow at 6, email the registrar…"
          onChange={(event) => setText(event.target.value)}
        />
        {doing === "recording" ? (
          <button
            type="button"
            className="pl-mic"
            data-on
            aria-label="Stop recording"
            onClick={() => recorder.current?.stop()}
          >
            <Square />
          </button>
        ) : (
          <button
            type="button"
            className="pl-mic"
            aria-label="Speak"
            disabled={doing !== null}
            onClick={() => void record()}
          >
            <Mic />
          </button>
        )}
      </div>
      <div className="pl-row">
        <button
          type="button"
          className="pl-primary"
          disabled={!text.trim() || doing !== null}
          onClick={() => void sort()}
        >
          Extract items
        </button>
        <p role="status" data-bad={note?.bad || undefined}>
          {doing ? BUSY[doing] : note?.text}
        </p>
      </div>

      {rows && rows.length > 0 && (
        <div className="pl-proposals">
          <ul>
            {rows.map((row) => {
              const wrong = row.chosen ? problem(row, tz) : null;
              return (
                <li key={row.key} data-off={!row.chosen || undefined}>
                  <input
                    id={`proposal-keep-${row.key}`}
                    name={`proposal_keep_${row.key}`}
                    type="checkbox"
                    checked={row.chosen}
                    aria-label={`Keep ${row.title}`}
                    onChange={(event) => change(row.key, { chosen: event.target.checked })}
                  />
                  <div>
                    <input
                      id={`proposal-title-${row.key}`}
                      name={`proposal_title_${row.key}`}
                      className="pl-title"
                      value={row.title}
                      aria-label="Name"
                      onChange={(event) => change(row.key, { title: event.target.value })}
                    />
                    <div className="pl-when">
                      <select
                        id={`proposal-kind-${row.key}`}
                        name={`proposal_kind_${row.key}`}
                        value={row.kind}
                        aria-label="Kind"
                        onChange={(event) => change(row.key, { kind: event.target.value as Row["kind"] })}
                      >
                        <option value="task">Task</option>
                        <option value="event">Event</option>
                      </select>
                      <label htmlFor={`proposal-start-${row.key}`}>
                        {row.kind === "task" ? "Due" : "From"}
                        <input
                          id={`proposal-start-${row.key}`}
                          name={`proposal_start_${row.key}`}
                          type="datetime-local"
                          value={row.start && !row.start.includes("Z") && !/[+-]\d\d:\d\d$/.test(row.start) ? row.start : toField(row.start, tz)}
                          onChange={(event) => change(row.key, { start: event.target.value || null })}
                        />
                      </label>
                      {row.kind === "event" && (
                        <label htmlFor={`proposal-end-${row.key}`}>
                          To
                          <input
                            id={`proposal-end-${row.key}`}
                            name={`proposal_end_${row.key}`}
                            type="datetime-local"
                            value={row.end && !row.end.includes("Z") && !/[+-]\d\d:\d\d$/.test(row.end) ? row.end : toField(row.end, tz)}
                            onChange={(event) => change(row.key, { end: event.target.value || null })}
                          />
                        </label>
                      )}
                    </div>
                    <p data-bad={wrong !== null || undefined}>
                      {wrong ?? (row.when ? `From “${row.when}”` : "No date given")}
                    </p>
                  </div>
                </li>
              );
            })}
          </ul>
          <div className="pl-row">
            <button
              type="button"
              className="pl-primary"
              disabled={doing !== null || chosen.length === 0 || chosen.some((r) => problem(r, tz))}
              onClick={() => void save()}
            >
              Add {chosen.length} {chosen.length === 1 ? "item" : "items"}
            </button>
            <button type="button" className="pl-quiet" onClick={() => setRows(null)}>
              Discard
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
