"use client";

import { ArrowLeft, ArrowRight, Plus, X } from "lucide-react";
import { useState, type FormEvent } from "react";

import { TaskList } from "@/components/planner/today-view";
import {
  clock,
  dayKey,
  eventsOn,
  habitLogOn,
  inOrder,
  isDueOn,
  weekOf,
  type PlannerData,
} from "@/lib/planner";
import { createTask, type Task } from "@/lib/tasks";

export function WeekView({
  data,
  now,
  finish,
  busy,
  reload,
}: {
  data: PlannerData;
  now: Date;
  finish: (task: Task) => void;
  busy: string | null;
  reload: () => Promise<void>;
}) {
  const [offset, setOffset] = useState(0);
  const [addingDay, setAddingDay] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [draftCat, setDraftCat] = useState("personal");

  const days = weekOf(now, offset);
  const keys = new Set(days.map(dayKey));
  const short: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" };

  const eventsCount = data.events.filter((e) => keys.has(dayKey(new Date(e.start_time)))).length;
  const dueCount = data.tasks.filter((t) => t.deadline && keys.has(dayKey(new Date(t.deadline)))).length;
  const doneCount = data.tasks.filter(
    (t) => t.status === "done" && t.completed_at && keys.has(dayKey(new Date(t.completed_at))),
  ).length;
  const studyMinutes = data.state.study_sessions
    .filter((s) => keys.has(s.session_date))
    .reduce((acc, s) => acc + s.duration_minutes, 0);

  const jumpTo2027 = () => {
    const start2027 = new Date(2027, 0, 4); // First full Monday of 2027
    const thisMon = weekOf(now, 0)[0];
    const diffWeeks = Math.round((start2027.getTime() - thisMon.getTime()) / (7 * 86_400_000));
    setOffset(diffWeeks);
  };

  const addForDay = async (event: FormEvent, targetDay: Date) => {
    event.preventDefault();
    if (!draft.trim()) return;
    const deadline = new Date(
      targetDay.getFullYear(),
      targetDay.getMonth(),
      targetDay.getDate(),
      23,
      59,
    ).toISOString();
    await createTask({
      title: draft.trim(),
      description: "",
      status: "todo",
      priority: "medium",
      category: draftCat === "personal" ? null : draftCat,
      deadline,
    }).catch(() => undefined);
    setDraft("");
    setAddingDay(null);
    await reload();
  };

  const headingTitle =
    offset === 0
      ? "This week"
      : offset === 1
        ? "Next week"
        : offset === -1
          ? "Last week"
          : `${days[0].toLocaleDateString(undefined, short)} – ${days[6].toLocaleDateString(undefined, short)}`;

  return (
    <>
      <header className="pl-heading">
        <div>
          <span className="pl-eyebrow">
            Weekly plan · {days[0].getFullYear() === days[6].getFullYear() ? days[0].getFullYear() : `${days[0].getFullYear()}–${days[6].getFullYear()}`}
          </span>
          <h1>{headingTitle}</h1>
        </div>
        <div className="pl-steps">
          {days[0].getFullYear() < 2027 && (
            <button type="button" className="pl-soft-btn" onClick={jumpTo2027}>
              Jan 2027
            </button>
          )}
          <button type="button" aria-label="Previous week" onClick={() => setOffset((o) => o - 1)}>
            <ArrowLeft aria-hidden="true" />
          </button>
          {offset !== 0 && (
            <button type="button" className="pl-quiet" onClick={() => setOffset(0)}>
              This week
            </button>
          )}
          <button type="button" aria-label="Next week" onClick={() => setOffset((o) => o + 1)}>
            <ArrowRight aria-hidden="true" />
          </button>
        </div>
      </header>

      <div className="pl-strip" aria-label="Week summary">
        <div><small>Scheduled</small><strong>{eventsCount}</strong></div>
        <div><small>Due this week</small><strong>{dueCount}</strong></div>
        <div><small>Finished</small><strong>{doneCount}</strong></div>
        <div><small>Study focus</small><strong>{(studyMinutes / 60).toFixed(1)}h</strong></div>
      </div>

      <div className="pl-week">
        {days.map((day) => {
          const key = dayKey(day);
          const events = eventsOn(data.events, key);
          const due = inOrder(data.tasks).filter((task) => isDueOn(task, key));
          const habitsHit = data.state.habits.filter((h) => habitLogOn(h, key)?.completed).length;
          const habitsTotal = data.state.habits.length;
          return (
            <section
              key={key}
              data-today={key === dayKey(now) || undefined}
              aria-label={day.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}
            >
              <div className="pl-week-day-head">
                <h2>
                  {day.toLocaleDateString(undefined, { weekday: "short" })} <b>{day.getDate()}</b>
                </h2>
                <div className="pl-week-day-right">
                  {habitsTotal > 0 && (
                    <span className="pl-habit-chip" title={`${habitsHit}/${habitsTotal} habits`}>
                      {habitsHit}/{habitsTotal}
                    </span>
                  )}
                  <button
                    type="button"
                    className="pl-icon-ghost"
                    aria-label={`Add task for ${key}`}
                    onClick={() => setAddingDay(addingDay === key ? null : key)}
                  >
                    {addingDay === key ? <X aria-hidden="true" /> : <Plus aria-hidden="true" />}
                  </button>
                </div>
              </div>

              {addingDay === key && (
                <form className="pl-day-quick" onSubmit={(e) => void addForDay(e, day)}>
                  <input
                    aria-label="Task title"
                    placeholder="Add task…"
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    autoFocus
                  />
                  <div className="pl-day-quick-row">
                    <select aria-label="Category" value={draftCat} onChange={(e) => setDraftCat(e.target.value)}>
                      <option value="personal">Personal</option>
                      <option value="school">School</option>
                      <option value="gmi">GMI</option>
                    </select>
                    <button type="submit" className="pl-primary-sm" disabled={!draft.trim()}>Add</button>
                  </div>
                </form>
              )}

              {events.map((event) => (
                <p key={event.id} className="pl-event">
                  <small>{clock(event.start_time)}</small>
                  {event.title}
                </p>
              ))}
              {due.length > 0 && <TaskList tasks={due} now={now} finish={finish} busy={busy} empty="" />}
              {events.length + due.length === 0 && addingDay !== key && <p className="pl-empty">Open day</p>}
            </section>
          );
        })}
      </div>
    </>
  );
}
