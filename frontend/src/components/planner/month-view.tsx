"use client";

import { ArrowLeft, ArrowRight, CalendarClock, CalendarPlus, Plus, Trash2, X } from "lucide-react";
import { useState, type FormEvent } from "react";

import { SectionError } from "@/components/planner/section-error";
import { TaskList, type TaskRowActions } from "@/components/planner/task-list";
import { createEvent, type CalendarEvent } from "@/lib/calendar";
import {
  addDaysToKey,
  clock,
  dayKey,
  DEFAULT_TIMEZONE,
  eventsOn,
  formatDayKey,
  habitLogOn,
  inOrder,
  isDueOn,
  monthGridKeysOf,
  parseDayKey,
  routineDoneOn,
  zonedDateTimeToIso,
  type PlannerData,
  type PlannerSection,
} from "@/lib/planner";
import { createTask } from "@/lib/tasks";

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
  tz = DEFAULT_TIMEZONE,
  taskActions,
  onMoveEvent,
  onDeleteEvent,
  busy,
  reload,
  retrySection,
  retrying,
}: {
  data: PlannerData;
  now: Date;
  tz?: string;
  taskActions: TaskRowActions;
  onMoveEvent: (event: CalendarEvent, targetDayKey: string) => Promise<void>;
  onDeleteEvent: (event: CalendarEvent) => Promise<void>;
  busy: string | null;
  reload: () => Promise<void>;
  retrySection: (section: PlannerSection) => Promise<void>;
  retrying: PlannerSection | null;
}) {
  const todayKey = dayKey(now, tz);
  const todayParts = parseDayKey(todayKey);
  const [cursor, setCursor] = useState(() => ({ year: todayParts.year, month: todayParts.month - 1 }));
  const [selectedKey, setSelectedKey] = useState(() => todayKey);
  const [quickKind, setQuickKind] = useState<"none" | "task" | "event">("none");
  const [title, setTitle] = useState("");
  const [startTime, setStartTime] = useState("10:00");
  const [endTime, setEndTime] = useState("11:00");
  const [category, setCategory] = useState("school");
  const [formError, setFormError] = useState<string | null>(null);
  const [movingEventId, setMovingEventId] = useState<string | null>(null);
  const [moveEventDay, setMoveEventDay] = useState("");

  const cellKeys = monthGridKeysOf(cursor.year, cursor.month);
  const monthKey = `${cursor.year}-${String(cursor.month + 1).padStart(2, "0")}-01`;
  const monthLabel = formatDayKey(monthKey, { month: "long", year: "numeric" }, tz);

  const stepMonth = (delta: number) => {
    const next = new Date(Date.UTC(cursor.year, cursor.month + delta, 1));
    setCursor({ year: next.getUTCFullYear(), month: next.getUTCMonth() });
  };

  const selectedEvents = eventsOn(data.events, selectedKey, tz);
  const selectedDue = inOrder(data.tasks).filter((task) => isDueOn(task, selectedKey, tz));
  const selectedHabitsDone = data.state.habits.filter((h) => habitLogOn(h, selectedKey)?.completed).length;
  const selectedRoutinesDone = data.state.routines.filter((r) => routineDoneOn(r, selectedKey)).length;
  const selectedStudy = data.state.study_sessions
    .filter((s) => s.session_date === selectedKey)
    .reduce((acc, s) => acc + s.duration_minutes, 0);

  const submitQuick = async (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return;
    setFormError(null);
    try {
      if (quickKind === "task") {
        await createTask({
          title: title.trim(),
          description: "",
          status: "todo",
          priority: "medium",
          category: category === "personal" ? null : category,
          deadline: zonedDateTimeToIso(selectedKey, 23, 59, tz),
        });
      } else if (quickKind === "event") {
        const [sh, sm] = startTime.split(":").map(Number);
        const [eh, em] = endTime.split(":").map(Number);
        const startIso = zonedDateTimeToIso(selectedKey, sh || 0, sm || 0, tz);
        const endIso = zonedDateTimeToIso(selectedKey, eh || 0, em || 0, tz);
        if (!(new Date(endIso) > new Date(startIso))) {
          setFormError("End time must be after start time.");
          return;
        }
        await createEvent({
          title: title.trim(),
          description: "",
          start_time: startIso,
          end_time: endIso,
        });
      }
      setTitle("");
      setQuickKind("none");
      await reload();
    } catch {
      setFormError("Could not save item. Try again.");
    }
  };

  return (
    <>
      <header className="pl-heading">
        <div>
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
              setCursor({ year: todayParts.year, month: todayParts.month - 1 });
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

      {(data.errors.tasks || data.errors.events) && (
        <div className="pl-err-stack">
          {data.errors.tasks && (
            <SectionError
              message={data.errors.tasks}
              onRetry={() => void retrySection("tasks")}
              busy={retrying === "tasks"}
            />
          )}
          {data.errors.events && (
            <SectionError
              message={data.errors.events}
              onRetry={() => void retrySection("events")}
              busy={retrying === "events"}
            />
          )}
        </div>
      )}

      <div className="pl-month-layout">
        <section className="pl-card pl-month-card" aria-label={monthLabel}>
          <div className="pl-month-dow" aria-hidden="true">
            {WEEKDAYS.map((day) => (
              <span key={day}>{day}</span>
            ))}
          </div>
          <div className="pl-month-grid">
            {cellKeys.map((key) => {
              const parts = parseDayKey(key);
              const inMonth = parts.month - 1 === cursor.month;
              const events = eventsOn(data.events, key, tz);
              const openDue = data.tasks.filter(
                (t) => t.status !== "cancelled" && t.status !== "done" && isDueOn(t, key, tz),
              );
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
                  aria-label={`${formatDayKey(key, { weekday: "long", month: "long", day: "numeric" }, tz)}${events.length ? `, ${events.length} events` : ""}${openDue.length ? `, ${openDue.length} due` : ""}`}
                  onClick={() => setSelectedKey(key)}
                >
                  <span className="pl-month-num">{parts.day}</span>
                  <div className="pl-month-items">
                    {events.slice(0, 2).map((ev) => (
                      <span key={ev.id} className="pl-month-pill">
                        {ev.title}
                      </span>
                    ))}
                    {openDue.length > 0 && <span className="pl-month-due">{openDue.length} due</span>}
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
              <h2>{formatDayKey(selectedKey, { weekday: "long", month: "short", day: "numeric" }, tz)}</h2>
              <p>{parseDayKey(selectedKey).year}</p>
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
            <form
              className="pl-event-form"
              onSubmit={(e) => void submitQuick(e)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setQuickKind("none");
              }}
            >
              <div className="pl-card-bar">
                <small>{quickKind === "task" ? "New deadline" : "New event"}</small>
                <button
                  type="button"
                  className="pl-icon-ghost"
                  aria-label="Close"
                  onClick={() => setQuickKind("none")}
                >
                  <X aria-hidden="true" />
                </button>
              </div>
              <input
                id="month-quick-title"
                name="quick_title"
                aria-label="Title"
                placeholder={quickKind === "task" ? "Assignment or task…" : "Event title…"}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                autoFocus
              />
              {quickKind === "task" ? (
                <select
                  id="month-quick-category"
                  name="quick_category"
                  aria-label="Category"
                  value={category}
                  onChange={(e) => setCategory(e.target.value)}
                >
                  <option value="school">School</option>
                  <option value="gmi">GMI</option>
                  <option value="personal">Personal</option>
                </select>
              ) : (
                <div className="pl-form-pair">
                  <input
                    id="month-quick-start"
                    name="event_start"
                    type="time"
                    aria-label="Start"
                    value={startTime}
                    onChange={(e) => setStartTime(e.target.value)}
                  />
                  <input
                    id="month-quick-end"
                    name="event_end"
                    type="time"
                    aria-label="End"
                    value={endTime}
                    onChange={(e) => setEndTime(e.target.value)}
                  />
                </div>
              )}
              {formError && (
                <p className="pl-inline-err" role="alert">
                  {formError}
                </p>
              )}
              <button type="submit" className="pl-primary-sm" disabled={!title.trim()}>
                Save
              </button>
            </form>
          )}

          {(data.state.habits.length > 0 || data.state.routines.length > 0 || selectedStudy > 0) && (
            <div className="pl-day-metrics">
              <div>
                <small>Habits</small>
                <b>
                  {selectedHabitsDone}/{data.state.habits.length}
                </b>
              </div>
              <div>
                <small>Routines</small>
                <b>
                  {selectedRoutinesDone}/{data.state.routines.length}
                </b>
              </div>
              <div>
                <small>Study</small>
                <b>{selectedStudy}m</b>
              </div>
            </div>
          )}

          <div className="pl-detail-section">
            <h3>Events</h3>
            {selectedEvents.length === 0 ? (
              <p className="pl-empty">No events on this day.</p>
            ) : (
              <ol className="pl-schedule">
                {selectedEvents.map((ev) => (
                  <li key={ev.id}>
                    <time>{clock(ev.start_time, tz)}</time>
                    <div>
                      <b>{ev.title}</b>
                      <small>
                        until {clock(ev.end_time, tz)}
                        {ev.location ? `, ${ev.location}` : ""}
                      </small>
                      {movingEventId === ev.id && (
                        <form
                          className="pl-inline-move"
                          onSubmit={(e) => {
                            e.preventDefault();
                            if (!moveEventDay) return;
                            void onMoveEvent(ev, moveEventDay).then(() => setMovingEventId(null));
                          }}
                        >
                          <input
                            id={`month-move-ev-${ev.id}`}
                            name="move_event_day"
                            type="date"
                            aria-label="Move event to day"
                            value={moveEventDay}
                            onChange={(e) => setMoveEventDay(e.target.value)}
                          />
                          <button type="submit" className="pl-primary-sm">
                            Move
                          </button>
                        </form>
                      )}
                    </div>
                    <div className="pl-row-actions">
                      <button
                        type="button"
                        className="pl-icon-ghost"
                        title="Move to another day"
                        aria-label={`Move ${ev.title} to another day`}
                        onClick={() => {
                          setMovingEventId(movingEventId === ev.id ? null : ev.id);
                          setMoveEventDay(addDaysToKey(selectedKey, 1));
                        }}
                      >
                        <CalendarClock aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className="pl-icon-ghost"
                        aria-label={`Delete ${ev.title}`}
                        onClick={() => void onDeleteEvent(ev)}
                      >
                        <Trash2 aria-hidden="true" />
                      </button>
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </div>

          <div className="pl-detail-section">
            <h3>Deadlines</h3>
            <TaskList
              tasks={selectedDue}
              now={now}
              tz={tz}
              actions={taskActions}
              busy={busy}
              empty="No deadlines on this day."
              compact
            />
          </div>
        </aside>
      </div>
    </>
  );
}
