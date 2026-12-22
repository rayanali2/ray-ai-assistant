"use client";

import { ArrowLeft, ArrowRight, CalendarClock, Plus, Trash2, X } from "lucide-react";
import { useState, type FormEvent } from "react";

import { SectionError } from "@/components/planner/section-error";
import { TaskList, type TaskRowActions } from "@/components/planner/task-list";
import type { CalendarEvent } from "@/lib/calendar";
import {
  addDaysToKey,
  clock,
  dayKey,
  DEFAULT_TIMEZONE,
  diffDayKeys,
  eventsOn,
  formatDayKey,
  habitLogOn,
  inOrder,
  isDueOn,
  parseDayKey,
  weekTaskSummary,
  zonedDateTimeToIso,
  type PlannerData,
  type PlannerSection,
} from "@/lib/planner";
import { createTask } from "@/lib/tasks";

export function WeekView({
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
  const [offset, setOffset] = useState(0);
  const [addingDay, setAddingDay] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [draftCat, setDraftCat] = useState("personal");
  const [formError, setFormError] = useState<string | null>(null);
  const [movingEventId, setMovingEventId] = useState<string | null>(null);
  const [moveEventDay, setMoveEventDay] = useState("");

  const todayKey = dayKey(now, tz);
  const summary = weekTaskSummary(data.tasks, now, offset, tz);
  const keys = summary.keys;
  const keySet = new Set(keys);
  const short: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" };

  const eventsCount = data.events.filter((e) => keySet.has(dayKey(new Date(e.start_time), tz))).length;
  const studyMinutes = data.state.study_sessions
    .filter((s) => keySet.has(s.session_date))
    .reduce((acc, s) => acc + s.duration_minutes, 0);

  const firstYear = parseDayKey(keys[0]).year;
  const lastYear = parseDayKey(keys[6]).year;

  const jumpTo2027 = () => {
    const thisMon = weekTaskSummary(data.tasks, now, 0, tz).keys[0];
    const diffWeeks = Math.round(diffDayKeys("2027-01-04", thisMon) / 7);
    setOffset(diffWeeks);
  };

  const addForDay = async (event: FormEvent, targetKey: string) => {
    event.preventDefault();
    if (!draft.trim()) return;
    setFormError(null);
    const deadline = zonedDateTimeToIso(targetKey, 23, 59, tz);
    try {
      await createTask({
        title: draft.trim(),
        description: "",
        status: "todo",
        priority: "medium",
        category: draftCat === "personal" ? null : draftCat,
        deadline,
      });
      setDraft("");
      setAddingDay(null);
      await reload();
    } catch {
      setFormError("Could not add task.");
    }
  };

  const headingTitle =
    offset === 0
      ? "This week"
      : offset === 1
        ? "Next week"
        : offset === -1
          ? "Last week"
          : `${formatDayKey(keys[0], short, tz)} – ${formatDayKey(keys[6], short, tz)}`;

  return (
    <>
      <header className="pl-heading">
        <div>
          <span className="pl-eyebrow">
            {firstYear === lastYear ? firstYear : `${firstYear}–${lastYear}`}
          </span>
          <h1>{headingTitle}</h1>
        </div>
        <div className="pl-steps">
          {firstYear < 2027 && (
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

      {formError && (
        <p className="pl-inline-err" role="alert">
          {formError}
        </p>
      )}

      <div className="pl-strip" aria-label="Week summary">
        <div>
          <small>Events</small>
          <strong>{eventsCount}</strong>
        </div>
        <div>
          <small>Due this week</small>
          <strong>{summary.dueThisWeek}</strong>
          {offset === 0 && summary.overdueBeforeWeek > 0 && (
            <small className="pl-strip-note">+{summary.overdueBeforeWeek} earlier overdue</small>
          )}
        </div>
        <div>
          <small>Finished</small>
          <strong>{summary.doneThisWeek}</strong>
        </div>
        <div>
          <small>Study</small>
          <strong>{(studyMinutes / 60).toFixed(1)}h</strong>
        </div>
      </div>

      <div className="pl-week">
        {keys.map((key) => {
          const events = eventsOn(data.events, key, tz);
          const due = inOrder(data.tasks).filter((task) => isDueOn(task, key, tz));
          const habitsHit = data.state.habits.filter((h) => habitLogOn(h, key)?.completed).length;
          const habitsTotal = data.state.habits.length;
          const dayNum = parseDayKey(key).day;

          return (
            <section
              key={key}
              data-today={key === todayKey || undefined}
              aria-label={formatDayKey(key, { weekday: "long", month: "long", day: "numeric" }, tz)}
            >
              <div className="pl-week-day-head">
                <h2>
                  {formatDayKey(key, { weekday: "short" }, tz)} <b>{dayNum}</b>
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
                <form
                  className="pl-day-quick"
                  onSubmit={(e) => void addForDay(e, key)}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") setAddingDay(null);
                  }}
                >
                  <input
                    id={`week-add-${key}`}
                    name="task_title"
                    aria-label="Task title"
                    placeholder="Add task…"
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    autoFocus
                  />
                  <div className="pl-day-quick-row">
                    <select
                      id={`week-cat-${key}`}
                      name="task_category"
                      aria-label="Category"
                      value={draftCat}
                      onChange={(e) => setDraftCat(e.target.value)}
                    >
                      <option value="personal">Personal</option>
                      <option value="school">School</option>
                      <option value="gmi">GMI</option>
                    </select>
                    <button type="submit" className="pl-primary-sm" disabled={!draft.trim()}>
                      Add
                    </button>
                  </div>
                </form>
              )}

              {events.map((event) => (
                <div key={event.id} className="pl-event">
                  <div className="pl-event-head">
                    <small>{clock(event.start_time, tz)}</small>
                    <div className="pl-event-btns">
                      <button
                        type="button"
                        className="pl-icon-mini"
                        title="Move to another day"
                        aria-label={`Move ${event.title} to another day`}
                        onClick={() => {
                          setMovingEventId(movingEventId === event.id ? null : event.id);
                          setMoveEventDay(addDaysToKey(key, 1));
                        }}
                      >
                        <CalendarClock aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className="pl-icon-mini"
                        title="Delete event"
                        aria-label={`Delete ${event.title}`}
                        onClick={() => void onDeleteEvent(event)}
                      >
                        <Trash2 aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                  <span>{event.title}</span>
                  {movingEventId === event.id && (
                    <form
                      className="pl-inline-move pl-inline-move-sm"
                      onSubmit={(e) => {
                        e.preventDefault();
                        if (!moveEventDay) return;
                        void onMoveEvent(event, moveEventDay).then(() => setMovingEventId(null));
                      }}
                    >
                      <input
                        id={`week-move-ev-${event.id}`}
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
              ))}
              {due.length > 0 && (
                <TaskList
                  tasks={due}
                  now={now}
                  tz={tz}
                  actions={taskActions}
                  busy={busy}
                  empty=""
                  compact
                />
              )}
              {events.length + due.length === 0 && addingDay !== key && (
                <p className="pl-empty">Open</p>
              )}
            </section>
          );
        })}
      </div>
    </>
  );
}
