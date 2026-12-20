"use client";

import { Mic, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { createEvent } from "@/lib/calendar";
import { hear, suggest, toField, type Proposal } from "@/lib/planner";
import { createTask } from "@/lib/tasks";

type Row = Proposal & { key: number; chosen: boolean };
type Doing = "recording" | "hearing" | "sorting" | "saving" | null;

const BUSY: Record<Exclude<Doing, null>, string> = {
  recording: "Listening. Press stop when you are finished.",
  hearing: "Writing down what you said",
  sorting: "Sorting it out",
  saving: "Adding",
};

/** An event needs a start and a later end. A task needs only a name. */
function problem(row: Row): string | null {
  if (!row.title.trim()) return "Give it a name.";
  if (row.kind === "task") return null;
  if (!row.start || !row.end) return "An event needs a start and an end.";
  return new Date(row.end) > new Date(row.start) ? null : "The end has to be after the start.";
}

export function BrainDump({ onSaved }: { onSaved: () => Promise<void> }) {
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
      setNote({ text: reason instanceof Error ? reason.message : "That did not work. Try again.", bad: true });
    }
    setDoing(null);
  };

  const record = async () => {
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      setNote({ text: "The microphone is not allowed here. You can type instead.", bad: true });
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
        if (!said) throw new Error("Nothing was heard. Try again a little closer.");
        setText((before) => (before.trim() ? `${before.trim()}\n${said}` : said));
      });
    };
    tape.start();
    setNote(null);
    setDoing("recording");
  };

  const sort = () => attempt("sorting", async () => {
    const found = await suggest(text);
    setRows(found.map((row, key) => ({ ...row, key, chosen: true })));
    if (found.length === 0) setNote({ text: "There was nothing to do or attend in that." });
  });

  const change = (key: number, update: Partial<Row>) =>
    setRows((current) => current?.map((row) => (row.key === key ? { ...row, ...update } : row)) ?? null);
  const chosen = rows?.filter((row) => row.chosen) ?? [];

  const save = () => attempt("saving", async () => {
    let saved = 0;
    try {
      for (const row of chosen) {
        const title = row.title.trim();
        const iso = (value: string | null | undefined) => new Date(value as string).toISOString();
        if (row.kind === "task") await createTask({ title, description: "", status: "todo", priority: "medium", deadline: row.start ? iso(row.start) : null });
        else await createEvent({ title, description: "", start_time: iso(row.start), end_time: iso(row.end) });
        saved += 1;
        // Gone as soon as it is saved, so trying again cannot add it twice.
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
      <header><h2 id="dump-title">Clear your head</h2><p>Say or type everything. You choose what is kept.</p></header>
      <div className="pl-dump-field">
        <textarea aria-label="Everything on your mind" rows={4} value={text} disabled={doing === "hearing"}
          placeholder="Econ essay due Friday at 3, gym with Sam tomorrow at 6, email the registrar…" onChange={(event) => setText(event.target.value)} />
        {doing === "recording"
          ? <button type="button" className="pl-mic" data-on aria-label="Stop recording" onClick={() => recorder.current?.stop()}><Square /></button>
          : <button type="button" className="pl-mic" aria-label="Speak" disabled={doing !== null} onClick={() => void record()}><Mic /></button>}
      </div>
      <div className="pl-row">
        <button type="button" className="pl-primary" disabled={!text.trim() || doing !== null} onClick={() => void sort()}>Sort it out</button>
        <p role="status" data-bad={note?.bad || undefined}>{doing ? BUSY[doing] : note?.text}</p>
      </div>

      {rows && rows.length > 0 && (
        <div className="pl-proposals">
          <ul>
            {rows.map((row) => {
              const wrong = row.chosen ? problem(row) : null;
              return (
                <li key={row.key} data-off={!row.chosen || undefined}>
                  <input type="checkbox" checked={row.chosen} aria-label={`Keep ${row.title}`} onChange={(event) => change(row.key, { chosen: event.target.checked })} />
                  <div>
                    <input className="pl-title" value={row.title} aria-label="Name" onChange={(event) => change(row.key, { title: event.target.value })} />
                    <div className="pl-when">
                      <select value={row.kind} aria-label="Kind" onChange={(event) => change(row.key, { kind: event.target.value as Row["kind"] })}>
                        <option value="task">Task</option><option value="event">Event</option>
                      </select>
                      <label>{row.kind === "task" ? "Due" : "From"}
                        <input type="datetime-local" value={toField(row.start)} onChange={(event) => change(row.key, { start: event.target.value || null })} /></label>
                      {row.kind === "event" && (
                        <label>To<input type="datetime-local" value={toField(row.end)} onChange={(event) => change(row.key, { end: event.target.value || null })} /></label>
                      )}
                    </div>
                    <p data-bad={wrong !== null || undefined}>{wrong ?? (row.when ? `You said “${row.when}”` : "No date was said")}</p>
                  </div>
                </li>
              );
            })}
          </ul>
          <div className="pl-row">
            <button type="button" className="pl-primary" disabled={doing !== null || chosen.length === 0 || chosen.some(problem)} onClick={() => void save()}>
              Add {chosen.length} {chosen.length === 1 ? "item" : "items"}
            </button>
            <button type="button" className="pl-quiet" onClick={() => setRows(null)}>Discard</button>
          </div>
        </div>
      )}
    </section>
  );
}
