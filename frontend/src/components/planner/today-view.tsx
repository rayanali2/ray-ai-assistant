"use client";

import { ArrowLeft, ArrowRight, CalendarPlus, Check, Plus, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { BrainDump } from "@/components/planner/brain-dump";
import { Ring } from "@/components/planner/ring";
import { HabitsCard, RoutinesCard } from "@/components/planner/routines-habits";
import { WeekMatrix } from "@/components/planner/week-matrix";
import { createEvent, deleteEvent } from "@/lib/calendar";
import { describeJob } from "@/lib/jobs";
import {
  addDays,
  clock,
  dayKey,
  dueText,
  eventsOn,
  habitLogOn,
  inOrder,
  isDueOn,
  isOpen,
  isOverdue,
  progressOf,
  routineDoneOn,
  type PlannerData,
} from "@/lib/planner";
import { createTask, type Task } from "@/lib/tasks";

export function TaskList({
  tasks,
  now,
  finish,
  busy,
  empty,
}: {
  tasks: Task[];
  now: Date;
  finish: (task: Task) => void;
  busy: string | null;
  empty: string;
}) {
  if (tasks.length === 0) return <p className="pl-empty">{empty}</p>;
  return (
    <ul className="pl-tasks">
      {tasks.map((task) => (
        <li key={task.id}>
          <button
            type="button"
            role="checkbox"
            aria-checked={!isOpen(task)}
            aria-label={`Finish ${task.title}`}
            disabled={busy === task.id}
            onClick={() => finish(task)}
          >
            <Check aria-hidden="true" />
          </button>
          <div>
            <b>{task.title}</b>
            <small>
              {task.category && (
                <span className="pl-tag">
                  {task.category.toLowerCase() === "gmi"
                    ? "GMI"
                    : task.category[0].toUpperCase() + task.category.slice(1)}
                </span>
              )}
              {task.deadline && (
                <span data-late={isOverdue(task, now) || undefined}>
                  {isOverdue(task, now) ? "Late, was due " : "Due "}
                  {dueText(task.deadline, now)}
                </span>
              )}
              {(task.priority === "high" || task.priority === "urgent") && (
                <span data-high>{task.priority === "urgent" ? "Urgent" : "Important"}</span>
              )}
              {task.status === "blocked" && <span>Blocked</span>}
            </small>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function TodayView({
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
  const [dayOffset, setDayOffset] = useState(0);
  const selectedDay = addDays(now, dayOffset);
  const selectedKey = dayKey(selectedDay);
  const isToday = dayOffset === 0;

  const taskProg = progressOf(data.tasks, selectedDay);
  const habitsDone = data.state.habits.filter((h) => habitLogOn(h, selectedKey)?.completed).length;
  const habitsTotal = data.state.habits.length;
  const routinesDone = data.state.routines.filter((r) => routineDoneOn(r, selectedKey)).length;
  const routinesTotal = data.state.routines.length;

  const totalUnits = taskProg.total + habitsTotal + routinesTotal;
  const doneUnits = taskProg.done + habitsDone + routinesDone;

  const events = eventsOn(data.events, selectedKey);
  const next = isToday ? events.find((event) => new Date(event.end_time) > now) : events[0];
  const jobs = data.jobs.filter((job) =>
    ["running", "queued", "needs_you", "paused", "interrupted"].includes(job.state),
  );

  // Quick add task
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("personal");
  const addTask = async (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return;
    const deadline = new Date(
      selectedDay.getFullYear(),
      selectedDay.getMonth(),
      selectedDay.getDate(),
      23,
      59,
    ).toISOString();
    await createTask({
      title: title.trim(),
      description: "",
      status: "todo",
      priority: "medium",
      category: category === "personal" ? null : category,
      deadline,
    }).then(() => setTitle(""), () => undefined);
    await reload();
  };

  // Quick add event
  const [addingEvent, setAddingEvent] = useState(false);
  const [evTitle, setEvTitle] = useState("");
  const [evStart, setEvStart] = useState("09:00");
  const [evEnd, setEvEnd] = useState("10:00");
  const [evLocation, setEvLocation] = useState("");
  const [evError, setEvError] = useState<string | null>(null);

  const addEvent = async (event: FormEvent) => {
    event.preventDefault();
    if (!evTitle.trim()) return;
    setEvError(null);
    const startDt = new Date(`${selectedKey}T${evStart}:00`);
    const endDt = new Date(`${selectedKey}T${evEnd}:00`);
    if (!(endDt > startDt)) {
      setEvError("End time must be after start time.");
      return;
    }
    try {
      await createEvent({
        title: evTitle.trim(),
        description: "",
        start_time: startDt.toISOString(),
        end_time: endDt.toISOString(),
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

  const removeEvent = async (id: string) => {
    await deleteEvent(id).catch(() => undefined);
    await reload();
  };

  const orderedTasks = isToday
    ? inOrder(data.tasks).slice(0, 8)
    : inOrder(data.tasks).filter((t) => isDueOn(t, selectedKey));

  const dateHeading = selectedDay.toLocaleDateString(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
  });

  return (
    <>
      <header className="pl-heading">
        <div>
          <span className="pl-eyebrow">
            {isToday ? "Today" : dayOffset === 1 ? "Tomorrow" : dayOffset === -1 ? "Yesterday" : selectedDay.getFullYear()}
            {" · "}
            {selectedDay.getFullYear()} Planner
          </span>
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
            label={totalUnits ? `${doneUnits} of ${totalUnits} completed` : "Ready to set up your day"}
            size={146}
          >
            <strong>{totalUnits ? `${Math.round((doneUnits / totalUnits) * 100)}%` : "–"}</strong>
          </Ring>
          <div className="pl-lead-copy">
            <h2>
              {totalUnits === 0
                ? "A clean slate for the day"
                : doneUnits === totalUnits
                  ? "Everything for today is done"
                  : `${totalUnits - doneUnits} left across today`}
            </h2>
            <p>
              {next ? (
                <>
                  {isToday && new Date(next.start_time) <= now ? "Now" : `Next, ${clock(next.start_time)}`}:{" "}
                  <b>{next.title}</b>
                </>
              ) : (
                "No scheduled events left."
              )}
            </p>
            <div className="pl-lead-pills">
              <span>Tasks {taskProg.done}/{taskProg.total}</span>
              <span>Habits {habitsDone}/{habitsTotal}</span>
              <span>Routines {routinesDone}/{routinesTotal}</span>
            </div>
          </div>
        </section>

        <section className="pl-card pl-week-card" aria-label="This week">
          <WeekMatrix tasks={data.tasks} now={selectedDay} />
        </section>

        <RoutinesCard routines={data.state.routines} date={selectedDay} reload={reload} />

        <HabitsCard habits={data.state.habits} date={selectedDay} reload={reload} />

        <section className="pl-card pl-priorities" aria-labelledby="priorities">
          <header className="pl-card-bar">
            <div>
              <h2 id="priorities">{isToday ? "What to do next" : "Due on this day"}</h2>
              <p>Connected to Ray tasks</p>
            </div>
          </header>
          <TaskList
            tasks={orderedTasks}
            now={now}
            finish={finish}
            busy={busy}
            empty={isToday ? "Your list is clear. Add a task below or speak a brain dump." : "Nothing due on this day."}
          />
          <form className="pl-add" onSubmit={(event) => void addTask(event)}>
            <input
              aria-label="New task"
              placeholder="Add a task or deadline"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
            />
            <select
              aria-label="Category"
              className="pl-cat-select"
              value={category}
              onChange={(event) => setCategory(event.target.value)}
            >
              <option value="personal">Personal</option>
              <option value="school">School</option>
              <option value="gmi">GMI</option>
            </select>
            <button type="submit" aria-label="Add" disabled={!title.trim()}>
              <Plus aria-hidden="true" />
            </button>
          </form>
        </section>

        <section className="pl-card pl-schedule-card" aria-labelledby="schedule">
          <header className="pl-card-bar">
            <div>
              <h2 id="schedule">Schedule</h2>
              <p>{events.length ? `${events.length} scheduled` : "Calendar & blocks"}</p>
            </div>
            <button type="button" className="pl-soft-btn" onClick={() => setAddingEvent((v) => !v)}>
              {addingEvent ? <><X aria-hidden="true" /> Close</> : <><CalendarPlus aria-hidden="true" /> Event</>}
            </button>
          </header>

          {addingEvent && (
            <form className="pl-event-form" onSubmit={(event) => void addEvent(event)}>
              <input
                aria-label="Event title"
                placeholder="Lecture, study block, GMI sync…"
                value={evTitle}
                onChange={(event) => setEvTitle(event.target.value)}
                autoFocus
              />
              <div className="pl-form-pair">
                <input type="time" aria-label="Start time" value={evStart} onChange={(e) => setEvStart(e.target.value)} />
                <input type="time" aria-label="End time" value={evEnd} onChange={(e) => setEvEnd(e.target.value)} />
              </div>
              <input
                aria-label="Location (optional)"
                placeholder="Location (optional)"
                value={evLocation}
                onChange={(e) => setEvLocation(e.target.value)}
              />
              {evError && <p className="pl-inline-err" role="alert">{evError}</p>}
              <button type="submit" className="pl-primary-sm" disabled={!evTitle.trim()}>Add to calendar</button>
            </form>
          )}

          {events.length === 0 ? (
            <p className="pl-empty">No events scheduled for this day.</p>
          ) : (
            <ol className="pl-schedule">
              {events.map((event) => (
                <li key={event.id} data-past={(isToday && new Date(event.end_time) < now) || undefined}>
                  <time>{clock(event.start_time)}</time>
                  <div>
                    <b>{event.title}</b>
                    <small>
                      until {clock(event.end_time)}
                      {event.location ? `, ${event.location}` : ""}
                    </small>
                  </div>
                  <button
                    type="button"
                    className="pl-icon-ghost"
                    aria-label={`Delete ${event.title}`}
                    onClick={() => void removeEvent(event.id)}
                  >
                    <Trash2 aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ol>
          )}
        </section>

        <BrainDump onSaved={reload} />

        <section className="pl-card pl-work-card" aria-labelledby="working">
          <header>
            <h2 id="working">Ray at work</h2>
            <p>Active agents & approvals</p>
          </header>
          {jobs.length === 0 ? (
            <p className="pl-empty">No work is under way.</p>
          ) : (
            <ul className="pl-jobs">
              {jobs.slice(0, 5).map((job) => (
                <li key={job.id} data-state={job.state}>
                  <Link href={job.conversation_id ? `/?conversation=${job.conversation_id}` : "/"}>
                    <b>{job.title}</b>
                    <small>{job.activity || describeJob(job).state}</small>
                  </Link>
                </li>
              ))}
            </ul>
          )}
          {data.approvals > 0 && (
            <Link className="pl-link" href="/">
              {data.approvals} {data.approvals === 1 ? "request needs" : "requests need"} your answer
            </Link>
          )}
        </section>
      </div>
    </>
  );
}
