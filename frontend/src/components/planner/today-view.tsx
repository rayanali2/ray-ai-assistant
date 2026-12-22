"use client";

import { ArrowLeft, ArrowRight, CalendarClock, CalendarPlus, Plus, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { BrainDump } from "@/components/planner/brain-dump";
import { Ring } from "@/components/planner/ring";
import { RoutinesCard, TodayHabitsCard } from "@/components/planner/routines-habits";
import { SectionError } from "@/components/planner/section-error";
import { TaskList, type TaskRowActions } from "@/components/planner/task-list";
import { WeekMatrix } from "@/components/planner/week-matrix";
import { createEvent, type CalendarEvent } from "@/lib/calendar";
import { describeJob } from "@/lib/jobs";
import {
  activeAgentJobs,
  addDaysToKey,
  clock,
  dateFromDayKey,
  dayKey,
  DEFAULT_TIMEZONE,
  eventsOn,
  formatDayKey,
  habitLogOn,
  inOrder,
  isDueOn,
  routineDoneOn,
  taskCountsForDay,
  timePartsInZone,
  zonedDateTimeToIso,
  type PlannerData,
  type PlannerSection,
} from "@/lib/planner";
import { createTask } from "@/lib/tasks";

export { TaskList } from "@/components/planner/task-list";

export function TodayView({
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
  onOpenHabits,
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
  onOpenHabits: () => void;
}) {
  const [dayOffset, setDayOffset] = useState(0);
  const todayKey = dayKey(now, tz);
  const selectedKey = addDaysToKey(todayKey, dayOffset);
  const selectedDay = dateFromDayKey(selectedKey, tz);
  const isToday = dayOffset === 0;
  const nowParts = timePartsInZone(now, tz);

  const taskProg = taskCountsForDay(data.tasks, selectedKey, tz);
  const habitsDone = data.state.habits.filter((h) => habitLogOn(h, selectedKey)?.completed).length;
  const habitsTotal = data.state.habits.length;
  const routinesDone = data.state.routines.filter((r) => routineDoneOn(r, selectedKey)).length;
  const routinesTotal = data.state.routines.length;

  const totalUnits = taskProg.total + habitsTotal + routinesTotal;
  const doneUnits = taskProg.done + habitsDone + routinesDone;
  const remainingUnits = totalUnits - doneUnits;

  const events = eventsOn(data.events, selectedKey, tz);
  const next = isToday ? events.find((event) => new Date(event.end_time) > now) : events[0];
  const jobs = activeAgentJobs(data.jobs);

  // Quick add task
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("personal");
  const [taskError, setTaskError] = useState<string | null>(null);
  const addTask = async (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return;
    setTaskError(null);
    const deadline = zonedDateTimeToIso(selectedKey, 23, 59, tz);
    try {
      await createTask({
        title: title.trim(),
        description: "",
        status: "todo",
        priority: "medium",
        category: category === "personal" ? null : category,
        deadline,
      });
      setTitle("");
      await reload();
    } catch {
      setTaskError("Could not save task. Try again.");
    }
  };

  // Quick add / move event
  const [addingEvent, setAddingEvent] = useState(false);
  const [evTitle, setEvTitle] = useState("");
  const [evStart, setEvStart] = useState("09:00");
  const [evEnd, setEvEnd] = useState("10:00");
  const [evLocation, setEvLocation] = useState("");
  const [evError, setEvError] = useState<string | null>(null);
  const [movingEventId, setMovingEventId] = useState<string | null>(null);
  const [moveEventDay, setMoveEventDay] = useState(selectedKey);

  const addEvent = async (event: FormEvent) => {
    event.preventDefault();
    if (!evTitle.trim()) return;
    setEvError(null);
    const [sh, sm] = evStart.split(":").map(Number);
    const [eh, em] = evEnd.split(":").map(Number);
    const startIso = zonedDateTimeToIso(selectedKey, sh || 0, sm || 0, tz);
    const endIso = zonedDateTimeToIso(selectedKey, eh || 0, em || 0, tz);
    if (!(new Date(endIso) > new Date(startIso))) {
      setEvError("End time must be after start time.");
      return;
    }
    try {
      await createEvent({
        title: evTitle.trim(),
        description: "",
        start_time: startIso,
        end_time: endIso,
        location: evLocation.trim() || null,
      });
      setEvTitle("");
      setEvLocation("");
      setAddingEvent(false);
      await reload();
    } catch {
      setEvError("Could not save event.");
    }
  };

  const orderedTasks = isToday
    ? inOrder(data.tasks).slice(0, 10)
    : inOrder(data.tasks).filter((t) => isDueOn(t, selectedKey, tz));

  const dateHeading = formatDayKey(selectedKey, { weekday: "long", month: "long", day: "numeric" }, tz);
  const relativeTag = isToday
    ? null
    : dayOffset === 1
      ? "Tomorrow"
      : dayOffset === -1
        ? "Yesterday"
        : formatDayKey(selectedKey, { year: "numeric" }, tz);

  return (
    <>
      <header className="pl-heading">
        <div>
          {relativeTag && <span className="pl-eyebrow">{relativeTag}</span>}
          <h1>{dateHeading}</h1>
        </div>
        <div className="pl-steps">
          <button type="button" aria-label="Previous day" onClick={() => setDayOffset((d) => d - 1)}>
            <ArrowLeft aria-hidden="true" />
          </button>
          {!isToday && (
            <button type="button" className="pl-quiet" onClick={() => setDayOffset(0)}>
              Today
            </button>
          )}
          <button type="button" aria-label="Next day" onClick={() => setDayOffset((d) => d + 1)}>
            <ArrowRight aria-hidden="true" />
          </button>
        </div>
      </header>

      <div className="pl-grid">
        <section className="pl-card pl-lead" aria-label="Daily progress">
          <Ring
            share={totalUnits ? doneUnits / totalUnits : null}
            label={totalUnits ? `${doneUnits} of ${totalUnits} completed` : "Nothing due today"}
            size={140}
          >
            <strong>{totalUnits ? `${Math.round((doneUnits / totalUnits) * 100)}%` : "–"}</strong>
          </Ring>
          <div className="pl-lead-copy">
            <h2>
              {totalUnits === 0
                ? "Nothing due on this day"
                : remainingUnits === 0
                  ? "Done for the day"
                  : `${remainingUnits} left ${isToday ? "today" : "on this day"}`}
            </h2>
            <p>
              {taskProg.overdue > 0 ? (
                <>
                  Includes <b>{taskProg.overdue} overdue</b> from earlier.{" "}
                </>
              ) : null}
              {data.errors.events ? (
                "Calendar unavailable."
              ) : next ? (
                <>
                  {isToday && new Date(next.start_time) <= now ? "Now" : `Next, ${clock(next.start_time, tz)}`}:{" "}
                  <b>{next.title}</b>
                </>
              ) : (
                "No events left on the schedule."
              )}
            </p>
            <div className="pl-lead-pills">
              <span>
                Tasks {taskProg.done}/{taskProg.total}
                {taskProg.overdue > 0 ? ` (${taskProg.overdue} late)` : ""}
              </span>
              {habitsTotal > 0 && (
                <span>
                  Habits {habitsDone}/{habitsTotal}
                </span>
              )}
              {routinesTotal > 0 && (
                <span>
                  Routines {routinesDone}/{routinesTotal}
                </span>
              )}
            </div>
          </div>
        </section>

        <section className="pl-card pl-week-card" aria-label="This week">
          {data.errors.tasks ? (
            <SectionError
              message={data.errors.tasks}
              onRetry={() => void retrySection("tasks")}
              busy={retrying === "tasks"}
            />
          ) : (
            <WeekMatrix tasks={data.tasks} now={selectedDay} tz={tz} />
          )}
        </section>
      </div>

      {/* Two balanced vertical columns eliminate empty row gaps on Today */}
      <div className="pl-today-cols">
        <div className="pl-today-col">
          <section className="pl-card" aria-labelledby="priorities">
            <header className="pl-card-bar">
              <div>
                <h2 id="priorities">{isToday ? "What matters first" : "Due on this day"}</h2>
                {orderedTasks.length > 0 && (
                  <p>
                    {taskProg.overdue > 0 && isToday
                      ? `${taskProg.overdue} overdue · ${orderedTasks.length} open`
                      : `${orderedTasks.length} open`}
                  </p>
                )}
              </div>
            </header>
            {data.errors.tasks && (
              <SectionError
                message={data.errors.tasks}
                onRetry={() => void retrySection("tasks")}
                busy={retrying === "tasks"}
              />
            )}
            {taskError && (
              <p className="pl-inline-err" role="alert">
                {taskError}
              </p>
            )}
            {!data.errors.tasks && (
              <TaskList
                tasks={orderedTasks}
                now={now}
                tz={tz}
                actions={taskActions}
                busy={busy}
                empty={isToday ? "No open tasks." : "Nothing due on this day."}
              />
            )}
            <form className="pl-add" onSubmit={(event) => void addTask(event)}>
              <input
                id="today-new-task"
                name="task_title"
                aria-label="New task"
                placeholder="Add a task or deadline"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
              />
              <select
                id="today-new-task-cat"
                name="task_category"
                aria-label="Category"
                className="pl-cat-select"
                value={category}
                onChange={(event) => setCategory(event.target.value)}
              >
                <option value="personal">Personal</option>
                <option value="school">School</option>
                <option value="gmi">GMI</option>
              </select>
              <button type="submit" aria-label="Add task" disabled={!title.trim()}>
                <Plus aria-hidden="true" />
              </button>
            </form>
          </section>

          <BrainDump onSaved={reload} tz={tz} />
        </div>

        <div className="pl-today-col">
          <section className="pl-card" aria-labelledby="schedule">
            <header className="pl-card-bar">
              <div>
                <h2 id="schedule">Schedule</h2>
                <p>
                  {data.errors.events
                    ? "Unavailable"
                    : events.length
                      ? `${events.length} scheduled`
                      : "Open schedule"}
                </p>
              </div>
              <button
                type="button"
                className="pl-soft-btn"
                onClick={() => setAddingEvent((v) => !v)}
              >
                {addingEvent ? (
                  <>
                    <X aria-hidden="true" /> Close
                  </>
                ) : (
                  <>
                    <CalendarPlus aria-hidden="true" /> Event
                  </>
                )}
              </button>
            </header>

            {data.errors.events && (
              <SectionError
                message={data.errors.events}
                onRetry={() => void retrySection("events")}
                busy={retrying === "events"}
              />
            )}

            {addingEvent && (
              <form
                className="pl-event-form"
                onSubmit={(event) => void addEvent(event)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") setAddingEvent(false);
                }}
              >
                <input
                  id="today-event-title"
                  name="event_title"
                  aria-label="Event title"
                  placeholder="Lecture, study block, GMI sync…"
                  value={evTitle}
                  onChange={(event) => setEvTitle(event.target.value)}
                  autoFocus
                />
                <div className="pl-form-pair">
                  <input
                    id="today-event-start"
                    name="event_start"
                    type="time"
                    aria-label="Start time"
                    value={evStart}
                    onChange={(e) => setEvStart(e.target.value)}
                  />
                  <input
                    id="today-event-end"
                    name="event_end"
                    type="time"
                    aria-label="End time"
                    value={evEnd}
                    onChange={(e) => setEvEnd(e.target.value)}
                  />
                </div>
                <input
                  id="today-event-location"
                  name="event_location"
                  aria-label="Location (optional)"
                  placeholder="Location (optional)"
                  value={evLocation}
                  onChange={(e) => setEvLocation(e.target.value)}
                />
                {evError && (
                  <p className="pl-inline-err" role="alert">
                    {evError}
                  </p>
                )}
                <button type="submit" className="pl-primary-sm" disabled={!evTitle.trim()}>
                  Add to calendar
                </button>
              </form>
            )}

            {!data.errors.events &&
              (events.length === 0 ? (
                <p className="pl-empty">No events scheduled for this day.</p>
              ) : (
                <ol className="pl-schedule">
                  {events.map((event) => (
                    <li
                      key={event.id}
                      data-past={(isToday && new Date(event.end_time) < now) || undefined}
                    >
                      <time>{clock(event.start_time, tz)}</time>
                      <div>
                        <b>{event.title}</b>
                        <small>
                          until {clock(event.end_time, tz)}
                          {event.location ? `, ${event.location}` : ""}
                        </small>
                        {movingEventId === event.id && (
                          <form
                            className="pl-inline-move"
                            onSubmit={(e) => {
                              e.preventDefault();
                              if (!moveEventDay) return;
                              void onMoveEvent(event, moveEventDay).then(() =>
                                setMovingEventId(null),
                              );
                            }}
                          >
                            <input
                              id={`move-event-${event.id}`}
                              name="move_event_day"
                              type="date"
                              aria-label="Move event to day"
                              value={moveEventDay}
                              onChange={(e) => setMoveEventDay(e.target.value)}
                            />
                            <button type="submit" className="pl-primary-sm">
                              Move
                            </button>
                            <button
                              type="button"
                              className="pl-quiet"
                              onClick={() => setMovingEventId(null)}
                            >
                              Cancel
                            </button>
                          </form>
                        )}
                      </div>
                      <div className="pl-row-actions">
                        <button
                          type="button"
                          className="pl-icon-ghost"
                          title="Move to another day"
                          aria-label={`Move ${event.title} to another day`}
                          onClick={() => {
                            setMovingEventId(movingEventId === event.id ? null : event.id);
                            setMoveEventDay(addDaysToKey(selectedKey, 1));
                          }}
                        >
                          <CalendarClock aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          className="pl-icon-ghost"
                          aria-label={`Delete ${event.title}`}
                          onClick={() => void onDeleteEvent(event)}
                        >
                          <Trash2 aria-hidden="true" />
                        </button>
                      </div>
                    </li>
                  ))}
                </ol>
              ))}
          </section>

          <RoutinesCard
            routines={data.state.routines}
            dateKey={selectedKey}
            hourInZone={nowParts.hour}
            stateError={data.errors.state}
            onRetryState={() => void retrySection("state")}
            retryingState={retrying === "state"}
            reload={reload}
          />

          <TodayHabitsCard
            habits={data.state.habits}
            dateKey={selectedKey}
            stateError={data.errors.state}
            onRetryState={() => void retrySection("state")}
            retryingState={retrying === "state"}
            onManage={onOpenHabits}
            reload={reload}
          />

          <section className="pl-card pl-work-card" aria-labelledby="working">
            <header className="pl-card-bar">
              <div>
                <h2 id="working">Ray at work</h2>
              </div>
              {jobs.length > 0 && <span className="pl-tag">{jobs.length} active</span>}
            </header>
            {data.errors.jobs && (
              <SectionError
                message={data.errors.jobs}
                onRetry={() => void retrySection("jobs")}
                busy={retrying === "jobs"}
              />
            )}
            {!data.errors.jobs &&
              (jobs.length === 0 ? (
                <p className="pl-empty">No active jobs right now.</p>
              ) : (
                <ul className="pl-jobs">
                  {jobs.slice(0, 5).map((job) => (
                    <li key={job.id} data-state={job.state}>
                      <Link
                        href={job.conversation_id ? `/?conversation=${job.conversation_id}` : "/"}
                      >
                        <b>{job.title}</b>
                        <small>{job.activity || describeJob(job).state}</small>
                      </Link>
                    </li>
                  ))}
                </ul>
              ))}
            {data.approvals > 0 && (
              <Link className="pl-link" href="/">
                {data.approvals}{" "}
                {data.approvals === 1 ? "approval needs" : "approvals need"} your answer
              </Link>
            )}
          </section>
        </div>
      </div>
    </>
  );
}
