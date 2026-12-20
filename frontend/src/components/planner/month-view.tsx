"use client";

import { ArrowLeft, ArrowRight, CalendarPlus, Plus, X } from "lucide-react";
import { useState, type FormEvent } from "react";

import { TaskList } from "@/components/planner/today-view";
import { createEvent } from "@/lib/calendar";
import {
  clock,
  dayKey,
  eventsOn,
  habitLogOn,
  inOrder,
  isDueOn,
  monthGridOf,
  routineDoneOn,
  type PlannerData,
} from "@/lib/planner";
import { createTask, type Task } from "@/lib/tasks";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const QUARTERS_2027 = [
  { label: "Q1 2027", month: 0 },
  { label: "Q2 2027", month: 3 },
  { label: "Q3 2027", month: 6 },
  { label: "Q4 2027", month: 9 },
];

export function MonthView({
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
  const [cursor, setCursor] = useState(() => ({ year: now.getFullYear(), month: now.getMonth() }));
  const [selectedKey, setSelectedKey] = useState(() => dayKey(now));
  const [quickKind, setQuickKind] = useState<"none" | "task" | "event">("none");
  const [title, setTitle] = useState("");
  const [startTime, setStartTime] = useState("10:00");
  const [endTime, setEndTime] = useState("11:00");
  const [category, setCategory] = useState("school");

  const cells = monthGridOf(cursor.year, cursor.month);
  const todayKey = dayKey(now);
  const monthLabel = new Date(cursor.year, cursor.month, 1).toLocaleDateString(undefined, {
    month: "long",
    year: "numeric",
  });

  const stepMonth = (delta: number) => {
    const next = new Date(cursor.year, cursor.month + delta, 1);
    setCursor({ year: next.getFullYear(), month: next.getMonth() });
  };

  const selectedDate = new Date(`${selectedKey}T12:00:00`);
  const selectedEvents = eventsOn(data.events, selectedKey);
  const selectedDue = inOrder(data.tasks).filter((task) => isDueOn(task, selectedKey));
  const selectedHabitsDone = data.state.habits.filter((h) => habitLogOn(h, selectedKey)?.completed).length;
  const selectedRoutinesDone = data.state.routines.filter((r) => routineDoneOn(r, selectedKey)).length;
  const selectedStudy = data.state.study_sessions
    .filter((s) => s.session_date === selectedKey)
    .reduce((acc, s) => acc + s.duration_minutes, 0);

  const submitQuick = async (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return;
    if (quickKind === "task") {
      await createTask({
        title: title.trim(),
        description: "",
        status: "todo",
        priority: "medium",
        category: category === "personal" ? null : category,
        deadline: new Date(`${selectedKey}T23:59:00`).toISOString(),
      }).catch(() => undefined);
    } else if (quickKind === "event") {
      const startDt = new Date(`${selectedKey}T${startTime}:00`);
      const endDt = new Date(`${selectedKey}T${endTime}:00`);
      if (endDt > startDt) {
        await createEvent({
          title: title.trim(),
          description: "",
          start_time: startDt.toISOString(),
          end_time: endDt.toISOString(),
        }).catch(() => undefined);
      }
    }
    setTitle("");
    setQuickKind("none");
    await reload();
  };

  return (
    <>
      <header className="pl-heading">
        <div>
          <span className="pl-eyebrow">Monthly calendar & consistency</span>
          <h1>{monthLabel}</h1>
        </div>
        <div className="pl-steps">
          <div className="pl-quarters" role="group" aria-label="Jump to 2027 quarters">
            {QUARTERS_2027.map((q) => (
              <button
                key={q.label}
                type="button"
                className="pl-chip-btn"
                data-active={(cursor.year === 2027 && cursor.month === q.month) || undefined}
                onClick={() => setCursor({ year: 2027, month: q.month })}
              >
                {q.label}
              </button>
            ))}
          </div>
          <button type="button" aria-label="Previous month" onClick={() => stepMonth(-1)}>
            <ArrowLeft aria-hidden="true" />
          </button>
          <button
            type="button"
            className="pl-quiet"
            onClick={() => {
              setCursor({ year: now.getFullYear(), month: now.getMonth() });
              setSelectedKey(todayKey);
            }}
          >
            Today
          </button>
          <button type="button" aria-label="Next month" onClick={() => stepMonth(1)}>
            <ArrowRight aria-hidden="true" />
          </button>
        </div>
      </header>

      <div className="pl-month-layout">
        <section className="pl-card pl-month-card" aria-label={monthLabel}>
          <div className="pl-month-dow" aria-hidden="true">
            {WEEKDAYS.map((day) => <span key={day}>{day}</span>)}
          </div>
          <div className="pl-month-grid">
            {cells.map((cell) => {
              const key = dayKey(cell);
              const inMonth = cell.getMonth() === cursor.month;
              const events = eventsOn(data.events, key);
              const due = data.tasks.filter((t) => t.status !== "cancelled" && isDueOn(t, key));
              const openDue = due.filter((t) => t.status !== "done");
              const habitsTotal = data.state.habits.length;
              const habitsDone = data.state.habits.filter((h) => habitLogOn(h, key)?.completed).length;
              const level =
                habitsTotal > 0 && habitsDone > 0
                  ? Math.min(3, Math.ceil((habitsDone / habitsTotal) * 3))
                  : 0;

              return (
                <button
                  key={key}
                  type="button"
                  className="pl-month-cell"
                  data-outside={!inMonth || undefined}
                  data-today={key === todayKey || undefined}
                  data-selected={key === selectedKey || undefined}
                  data-heat={level || undefined}
                  onClick={() => setSelectedKey(key)}
                >
                  <span className="pl-month-num">{cell.getDate()}</span>
                  <div className="pl-month-items">
                    {events.slice(0, 2).map((ev) => (
                      <span key={ev.id} className="pl-month-pill">{ev.title}</span>
                    ))}
                    {openDue.length > 0 && (
                      <span className="pl-month-due">{openDue.length} due</span>
                    )}
                    {events.length > 2 && <small>+{events.length - 2}</small>}
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        <aside className="pl-card pl-day-detail" aria-label="Selected day details">
          <header className="pl-card-bar">
            <div>
              <h2>{selectedDate.toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" })}</h2>
              <p>{selectedDate.getFullYear()}</p>
            </div>
            <div className="pl-btn-group">
              <button
                type="button"
                className="pl-soft-btn"
                onClick={() => setQuickKind(quickKind === "task" ? "none" : "task")}
              >
                <Plus aria-hidden="true" /> Task
              </button>
              <button
                type="button"
                className="pl-soft-btn"
                onClick={() => setQuickKind(quickKind === "event" ? "none" : "event")}
              >
                <CalendarPlus aria-hidden="true" /> Event
              </button>
            </div>
          </header>

          {quickKind !== "none" && (
            <form className="pl-event-form" onSubmit={(e) => void submitQuick(e)}>
              <div className="pl-card-bar">
                <small>{quickKind === "task" ? "New deadline" : "New event"}</small>
                <button type="button" className="pl-icon-ghost" aria-label="Close" onClick={() => setQuickKind("none")}>
                  <X aria-hidden="true" />
                </button>
              </div>
              <input
                aria-label="Title"
                placeholder={quickKind === "task" ? "Assignment or task…" : "Event title…"}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                autoFocus
              />
              {quickKind === "task" ? (
                <select aria-label="Category" value={category} onChange={(e) => setCategory(e.target.value)}>
                  <option value="school">School</option>
                  <option value="gmi">GMI</option>
                  <option value="personal">Personal</option>
                </select>
              ) : (
                <div className="pl-form-pair">
                  <input type="time" aria-label="Start" value={startTime} onChange={(e) => setStartTime(e.target.value)} />
                  <input type="time" aria-label="End" value={endTime} onChange={(e) => setEndTime(e.target.value)} />
                </div>
              )}
              <button type="submit" className="pl-primary-sm" disabled={!title.trim()}>Save</button>
            </form>
          )}

          <div className="pl-day-metrics">
            <div><small>Habits</small><b>{selectedHabitsDone}/{data.state.habits.length}</b></div>
            <div><small>Routines</small><b>{selectedRoutinesDone}/{data.state.routines.length}</b></div>
            <div><small>Study</small><b>{selectedStudy}m</b></div>
          </div>

          <div className="pl-detail-section">
            <h3>Events</h3>
            {selectedEvents.length === 0 ? (
              <p className="pl-empty">No events on this day.</p>
            ) : (
              <ol className="pl-schedule">
                {selectedEvents.map((ev) => (
                  <li key={ev.id}>
                    <time>{clock(ev.start_time)}</time>
                    <div>
                      <b>{ev.title}</b>
                      <small>until {clock(ev.end_time)}{ev.location ? `, ${ev.location}` : ""}</small>
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </div>

          <div className="pl-detail-section">
            <h3>Deadlines</h3>
            <TaskList tasks={selectedDue} now={now} finish={finish} busy={busy} empty="No deadlines on this day." />
          </div>
        </aside>
      </div>
    </>
  );
}
