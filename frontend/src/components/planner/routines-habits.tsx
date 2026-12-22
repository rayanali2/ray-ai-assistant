"use client";

import {
  ArrowDown,
  ArrowUp,
  BookOpen,
  Brain,
  Check,
  Droplets,
  Dumbbell,
  Flame,
  Heart,
  Leaf,
  Minus,
  Moon,
  Pencil,
  Pill,
  Plus,
  Sparkles,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import { useState, type FormEvent } from "react";

import { Ring } from "@/components/planner/ring";
import { SectionError } from "@/components/planner/section-error";
import {
  addDaysToKey,
  createHabit,
  createRoutine,
  dayKey,
  DEFAULT_TIMEZONE,
  deleteHabit,
  deleteRoutine,
  habitLogOn,
  logHabit,
  logRoutine,
  reorderHabits,
  reorderRoutines,
  routineDoneOn,
  updateHabit,
  updateRoutine,
  type PlannerData,
  type PlannerHabit,
  type PlannerRoutine,
  type PlannerSection,
} from "@/lib/planner";

const HABIT_ICONS = [
  { key: "droplets", label: "Water", Icon: Droplets },
  { key: "book", label: "Reading", Icon: BookOpen },
  { key: "pill", label: "Supplements", Icon: Pill },
  { key: "dumbbell", label: "Training", Icon: Dumbbell },
  { key: "brain", label: "Deep work", Icon: Brain },
  { key: "moon", label: "Sleep", Icon: Moon },
  { key: "leaf", label: "Walk", Icon: Leaf },
  { key: "heart", label: "Health", Icon: Heart },
  { key: "sparkles", label: "Other", Icon: Sparkles },
] as const;

type HabitSchedule = "daily" | "weekdays" | "weekends" | "weekly_3" | "weekly_5";

const SCHEDULE_LABELS: Record<HabitSchedule, string> = {
  daily: "Every day",
  weekdays: "Weekdays",
  weekends: "Weekends",
  weekly_5: "5× per week",
  weekly_3: "3× per week",
};

function HabitIcon({ name }: { name: string }) {
  const found = HABIT_ICONS.find((item) => item.key === name) ?? HABIT_ICONS[HABIT_ICONS.length - 1];
  const Icon = found.Icon;
  return <Icon aria-hidden="true" />;
}

export function RoutinesCard({
  routines,
  dateKey,
  hourInZone,
  stateError,
  onRetryState,
  retryingState,
  reload,
}: {
  routines: PlannerRoutine[];
  dateKey: string;
  hourInZone: number;
  stateError?: string;
  onRetryState?: () => void;
  retryingState?: boolean;
  reload: () => Promise<void>;
}) {
  const [period, setPeriod] = useState<"morning" | "evening">(() =>
    hourInZone >= 17 ? "evening" : "morning",
  );
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState("");
  const [minutes, setMinutes] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editMinutes, setEditMinutes] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const items = routines.filter((item) => item.period === period);
  const doneCount = items.filter((item) => routineDoneOn(item, dateKey)).length;
  const share = items.length > 0 ? doneCount / items.length : null;

  const toggle = async (item: PlannerRoutine) => {
    setBusyId(item.id);
    setError(null);
    try {
      await logRoutine(item.id, { log_date: dateKey, completed: !routineDoneOn(item, dateKey) });
      await reload();
    } catch {
      setError("Could not save routine check.");
    }
    setBusyId(null);
  };

  const add = async (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return;
    setError(null);
    try {
      const dur = minutes.trim() ? Math.max(1, Math.min(480, Number(minutes))) : null;
      await createRoutine({
        period,
        title: title.trim(),
        duration_minutes: dur !== null && Number.isFinite(dur) ? dur : null,
        sort_order: items.length,
      });
      setTitle("");
      setMinutes("");
      setAdding(false);
      await reload();
    } catch {
      setError("Could not add routine step.");
    }
  };

  const saveEdit = async (event: FormEvent, id: string) => {
    event.preventDefault();
    if (!editTitle.trim()) return;
    setBusyId(id);
    setError(null);
    try {
      const dur = editMinutes.trim() ? Math.max(1, Math.min(480, Number(editMinutes))) : null;
      await updateRoutine(id, {
        title: editTitle.trim(),
        duration_minutes: dur !== null && Number.isFinite(dur) ? dur : null,
      });
      setEditingId(null);
      await reload();
    } catch {
      setError("Could not update routine step.");
    }
    setBusyId(null);
  };

  const move = async (index: number, delta: -1 | 1) => {
    const target = index + delta;
    if (target < 0 || target >= items.length) return;
    const ids = items.map((i) => i.id);
    [ids[index], ids[target]] = [ids[target], ids[index]];
    setBusyId(items[index].id);
    setError(null);
    try {
      await reorderRoutines(period, ids);
      await reload();
    } catch {
      setError("Could not reorder routine.");
    }
    setBusyId(null);
  };

  const remove = async (id: string) => {
    setBusyId(id);
    setError(null);
    try {
      await deleteRoutine(id);
      await reload();
    } catch {
      setError("Could not delete routine step.");
    }
    setBusyId(null);
  };

  return (
    <section className="pl-card pl-routines" aria-labelledby="routines-title">
      <header className="pl-card-bar">
        <div className="pl-card-title-group">
          <Ring
            share={share}
            size={44}
            label={items.length ? `${doneCount} of ${items.length} done` : "No routine steps yet"}
          >
            <small className="pl-mini-num">{items.length ? `${doneCount}/${items.length}` : "–"}</small>
          </Ring>
          <div>
            <h2 id="routines-title">Routines</h2>
            <p>{items.length ? `${doneCount} of ${items.length} done` : `No ${period} steps`}</p>
          </div>
        </div>
        <div className="pl-seg" role="tablist" aria-label="Routine period">
          <button
            type="button"
            role="tab"
            aria-selected={period === "morning"}
            onClick={() => setPeriod("morning")}
          >
            <Sun aria-hidden="true" />
            <span>Morning</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={period === "evening"}
            onClick={() => setPeriod("evening")}
          >
            <Moon aria-hidden="true" />
            <span>Evening</span>
          </button>
        </div>
      </header>

      {stateError && onRetryState && (
        <SectionError message={stateError} onRetry={onRetryState} busy={retryingState} />
      )}
      {error && (
        <p className="pl-inline-err" role="alert">
          {error}
        </p>
      )}

      {!stateError && items.length === 0 && !adding ? (
        <div className="pl-empty-box">
          <p>No {period} routine steps yet.</p>
          <button type="button" className="pl-soft-btn" onClick={() => setAdding(true)}>
            <Plus aria-hidden="true" /> Add {period} step
          </button>
        </div>
      ) : (
        <ul className="pl-checklist">
          {items.map((item, idx) => {
            const done = routineDoneOn(item, dateKey);
            const isEditing = editingId === item.id;
            return (
              <li key={item.id} data-done={done || undefined}>
                {isEditing ? (
                  <form
                    className="pl-inline-form pl-inline-form-tight"
                    onSubmit={(e) => void saveEdit(e, item.id)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") setEditingId(null);
                    }}
                  >
                    <input
                      id={`routine-edit-title-${item.id}`}
                      name="routine_title"
                      aria-label="Routine step title"
                      value={editTitle}
                      onChange={(e) => setEditTitle(e.target.value)}
                      autoFocus
                    />
                    <input
                      id={`routine-edit-min-${item.id}`}
                      name="routine_minutes"
                      type="number"
                      min={1}
                      max={480}
                      placeholder="min"
                      aria-label="Duration in minutes"
                      className="pl-input-sm"
                      value={editMinutes}
                      onChange={(e) => setEditMinutes(e.target.value)}
                    />
                    <button type="submit" className="pl-primary-sm" disabled={!editTitle.trim()}>
                      Save
                    </button>
                    <button
                      type="button"
                      className="pl-icon-ghost"
                      aria-label="Cancel edit"
                      onClick={() => setEditingId(null)}
                    >
                      <X aria-hidden="true" />
                    </button>
                  </form>
                ) : (
                  <>
                    <button
                      type="button"
                      role="checkbox"
                      aria-checked={done}
                      aria-label={item.title}
                      disabled={busyId === item.id}
                      onClick={() => void toggle(item)}
                      className="pl-check"
                    >
                      <Check aria-hidden="true" />
                    </button>
                    <span className="pl-check-label">
                      <b>{item.title}</b>
                      {item.duration_minutes ? <small>{item.duration_minutes}m</small> : null}
                    </span>
                    <div className="pl-row-actions">
                      {items.length > 1 && (
                        <>
                          <button
                            type="button"
                            className="pl-icon-ghost"
                            aria-label={`Move ${item.title} up`}
                            disabled={idx === 0 || busyId === item.id}
                            onClick={() => void move(idx, -1)}
                          >
                            <ArrowUp aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            className="pl-icon-ghost"
                            aria-label={`Move ${item.title} down`}
                            disabled={idx === items.length - 1 || busyId === item.id}
                            onClick={() => void move(idx, 1)}
                          >
                            <ArrowDown aria-hidden="true" />
                          </button>
                        </>
                      )}
                      <button
                        type="button"
                        className="pl-icon-ghost"
                        aria-label={`Edit ${item.title}`}
                        disabled={busyId === item.id}
                        onClick={() => {
                          setEditingId(item.id);
                          setEditTitle(item.title);
                          setEditMinutes(item.duration_minutes ? String(item.duration_minutes) : "");
                        }}
                      >
                        <Pencil aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className="pl-icon-ghost"
                        aria-label={`Remove ${item.title}`}
                        disabled={busyId === item.id}
                        onClick={() => void remove(item.id)}
                      >
                        <Trash2 aria-hidden="true" />
                      </button>
                    </div>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {adding ? (
        <form
          className="pl-inline-form"
          onSubmit={(event) => void add(event)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setAdding(false);
          }}
        >
          <input
            id="routine-new-title"
            name="routine_step"
            aria-label="Routine step"
            placeholder={period === "morning" ? "Water, sunlight, top 3…" : "Clear desk, plan tomorrow…"}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            autoFocus
          />
          <input
            id="routine-new-min"
            name="routine_minutes"
            type="number"
            min={1}
            max={480}
            aria-label="Minutes (optional)"
            placeholder="min"
            className="pl-input-sm"
            value={minutes}
            onChange={(event) => setMinutes(event.target.value)}
          />
          <button type="submit" className="pl-primary-sm" disabled={!title.trim()}>
            Save
          </button>
          <button
            type="button"
            className="pl-icon-ghost"
            aria-label="Cancel"
            onClick={() => setAdding(false)}
          >
            <X aria-hidden="true" />
          </button>
        </form>
      ) : !stateError && items.length > 0 ? (
        <button type="button" className="pl-text-add" onClick={() => setAdding(true)}>
          <Plus aria-hidden="true" /> Add step
        </button>
      ) : null}
    </section>
  );
}

/** Compact daily habit check-in card rendered on TodayView. */
export function TodayHabitsCard({
  habits,
  dateKey,
  stateError,
  onRetryState,
  retryingState,
  onManage,
  reload,
}: {
  habits: PlannerHabit[];
  dateKey: string;
  stateError?: string;
  onRetryState?: () => void;
  retryingState?: boolean;
  onManage: () => void;
  reload: () => Promise<void>;
}) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const doneToday = habits.filter((h) => habitLogOn(h, dateKey)?.completed).length;

  const updateCount = async (habit: PlannerHabit, nextCount: number) => {
    setBusyId(habit.id);
    setError(null);
    const clamped = Math.max(0, Math.min(500, nextCount));
    try {
      await logHabit(habit.id, {
        log_date: dateKey,
        count: clamped,
        completed: clamped >= habit.target_count,
      });
      await reload();
    } catch {
      setError("Could not update habit.");
    }
    setBusyId(null);
  };

  return (
    <section className="pl-card pl-habits-today" aria-labelledby="today-habits-title">
      <header className="pl-card-bar">
        <div>
          <h2 id="today-habits-title">Habits</h2>
          <p>{habits.length ? `${doneToday} of ${habits.length} hit` : "None configured"}</p>
        </div>
        <button type="button" className="pl-soft-btn" onClick={onManage}>
          Manage
        </button>
      </header>

      {stateError && onRetryState && (
        <SectionError message={stateError} onRetry={onRetryState} busy={retryingState} />
      )}
      {error && (
        <p className="pl-inline-err" role="alert">
          {error}
        </p>
      )}

      {!stateError && habits.length === 0 ? (
        <div className="pl-empty-box">
          <p>No habits yet. Add water, reading, supplements, or anything you track daily.</p>
          <button type="button" className="pl-soft-btn" onClick={onManage}>
            <Plus aria-hidden="true" /> Set up habits
          </button>
        </div>
      ) : (
        <ul className="pl-habit-compact-list">
          {habits.map((habit) => {
            const entry = habitLogOn(habit, dateKey);
            const count = entry?.count ?? 0;
            const done = entry?.completed ?? false;
            return (
              <li key={habit.id} data-done={done || undefined}>
                <span className="pl-habit-badge" data-done={done || undefined}>
                  <HabitIcon name={habit.icon} />
                </span>
                <div className="pl-habit-info">
                  <b>{habit.name}</b>
                  <small>
                    {habit.target_count > 1
                      ? `${count} / ${habit.target_count}${habit.unit ? ` ${habit.unit}` : ""}`
                      : done
                        ? "Done"
                        : habit.unit || SCHEDULE_LABELS[(habit.schedule as HabitSchedule) || "daily"] || habit.schedule}
                    {habit.current_streak > 0 ? ` · ${habit.current_streak}d streak` : ""}
                  </small>
                </div>
                {habit.target_count > 1 ? (
                  <div className="pl-stepper">
                    <button
                      type="button"
                      aria-label={`Decrease ${habit.name}`}
                      disabled={busyId === habit.id || count <= 0}
                      onClick={() => void updateCount(habit, count - 1)}
                    >
                      <Minus aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      aria-label={`Increase ${habit.name}`}
                      disabled={busyId === habit.id}
                      onClick={() => void updateCount(habit, count + 1)}
                    >
                      <Plus aria-hidden="true" />
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    role="checkbox"
                    aria-checked={done}
                    aria-label={`Complete ${habit.name}`}
                    disabled={busyId === habit.id}
                    className="pl-check"
                    onClick={() => void updateCount(habit, done ? 0 : 1)}
                  >
                    <Check aria-hidden="true" />
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** Dedicated Habits view: create, log, edit, reorder, and remove habits with targets and units. */
export function HabitsView({
  data,
  now,
  tz = DEFAULT_TIMEZONE,
  reload,
  retrySection,
  retrying,
}: {
  data: PlannerData;
  now: Date;
  tz?: string;
  reload: () => Promise<void>;
  retrySection: (section: PlannerSection) => Promise<void>;
  retrying: PlannerSection | null;
}) {
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [icon, setIcon] = useState<string>("droplets");
  const [target, setTarget] = useState("1");
  const [unit, setUnit] = useState("");
  const [schedule, setSchedule] = useState<HabitSchedule>("daily");

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editIcon, setEditIcon] = useState<string>("droplets");
  const [editTarget, setEditTarget] = useState("1");
  const [editUnit, setEditUnit] = useState("");
  const [editSchedule, setEditSchedule] = useState<HabitSchedule>("daily");

  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const todayKey = dayKey(now, tz);
  const last7 = Array.from({ length: 7 }, (_, i) => addDaysToKey(todayKey, i - 6));
  const habits = data.state.habits;
  const doneToday = habits.filter((h) => habitLogOn(h, todayKey)?.completed).length;
  const longestStreak = habits.reduce((best, h) => Math.max(best, h.current_streak), 0);

  const updateCount = async (habit: PlannerHabit, nextCount: number) => {
    setBusyId(habit.id);
    setError(null);
    const clamped = Math.max(0, Math.min(500, nextCount));
    try {
      await logHabit(habit.id, {
        log_date: todayKey,
        count: clamped,
        completed: clamped >= habit.target_count,
      });
      await reload();
    } catch {
      setError("Could not update habit.");
    }
    setBusyId(null);
  };

  const add = async (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim()) return;
    setError(null);
    try {
      const targetNum = Math.max(1, Math.min(500, Number(target) || 1));
      await createHabit({
        name: name.trim(),
        icon,
        unit: unit.trim(),
        target_count: targetNum,
        schedule,
        sort_order: habits.length,
      });
      setName("");
      setUnit("");
      setTarget("1");
      setSchedule("daily");
      setAdding(false);
      await reload();
    } catch {
      setError("Could not create habit.");
    }
  };

  const openEdit = (habit: PlannerHabit) => {
    setEditingId(habit.id);
    setEditName(habit.name);
    setEditIcon(habit.icon);
    setEditTarget(String(habit.target_count));
    setEditUnit(habit.unit);
    setEditSchedule((habit.schedule as HabitSchedule) || "daily");
    setError(null);
  };

  const saveEdit = async (event: FormEvent, id: string) => {
    event.preventDefault();
    if (!editName.trim()) return;
    setBusyId(id);
    setError(null);
    try {
      await updateHabit(id, {
        name: editName.trim(),
        icon: editIcon,
        unit: editUnit.trim(),
        target_count: Math.max(1, Math.min(500, Number(editTarget) || 1)),
        schedule: editSchedule,
      });
      setEditingId(null);
      await reload();
    } catch {
      setError("Could not save habit changes.");
    }
    setBusyId(null);
  };

  const move = async (index: number, delta: -1 | 1) => {
    const targetIdx = index + delta;
    if (targetIdx < 0 || targetIdx >= habits.length) return;
    const ids = habits.map((h) => h.id);
    [ids[index], ids[targetIdx]] = [ids[targetIdx], ids[index]];
    setBusyId(habits[index].id);
    setError(null);
    try {
      await reorderHabits(ids);
      await reload();
    } catch {
      setError("Could not reorder habits.");
    }
    setBusyId(null);
  };

  const remove = async (id: string) => {
    setBusyId(id);
    setError(null);
    try {
      await deleteHabit(id);
      if (editingId === id) setEditingId(null);
      await reload();
    } catch {
      setError("Could not remove habit.");
    }
    setBusyId(null);
  };

  return (
    <>
      <header className="pl-heading">
        <div>
          <h1>Habits</h1>
        </div>
        <div className="pl-btn-group">
          <button type="button" className="pl-primary-sm" onClick={() => setAdding((v) => !v)}>
            {adding ? (
              <>
                <X aria-hidden="true" /> Close
              </>
            ) : (
              <>
                <Plus aria-hidden="true" /> New habit
              </>
            )}
          </button>
        </div>
      </header>

      {data.errors.state && (
        <SectionError
          message={data.errors.state}
          onRetry={() => void retrySection("state")}
          busy={retrying === "state"}
        />
      )}

      {!data.errors.state && habits.length > 0 && (
        <div className="pl-strip pl-strip-3" aria-label="Habit summary">
          <div>
            <small>Done today</small>
            <strong>
              {doneToday}/{habits.length}
            </strong>
          </div>
          <div>
            <small>Active habits</small>
            <strong>{habits.length}</strong>
          </div>
          <div>
            <small>Top active streak</small>
            <strong>{longestStreak}d</strong>
          </div>
        </div>
      )}

      {error && (
        <p className="pl-inline-err" role="alert">
          {error}
        </p>
      )}

      {adding && (
        <form
          className="pl-card pl-form-banner"
          onSubmit={(event) => void add(event)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setAdding(false);
          }}
        >
          <div className="pl-card-bar">
            <h2>New habit</h2>
            <button
              type="button"
              className="pl-icon-ghost"
              aria-label="Close"
              onClick={() => setAdding(false)}
            >
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input
              id="habit-new-name"
              name="habit_name"
              aria-label="Habit name"
              placeholder="Water, Reading, Supplements…"
              value={name}
              onChange={(event) => setName(event.target.value)}
              autoFocus
            />
            <div className="pl-form-pair">
              <input
                id="habit-new-target"
                name="habit_target"
                type="number"
                min={1}
                max={500}
                aria-label="Daily target"
                placeholder="Target"
                value={target}
                onChange={(event) => setTarget(event.target.value)}
              />
              <input
                id="habit-new-unit"
                name="habit_unit"
                aria-label="Unit (optional)"
                placeholder="Unit (glasses, min…)"
                value={unit}
                onChange={(event) => setUnit(event.target.value)}
              />
            </div>
            <select
              id="habit-new-schedule"
              name="habit_schedule"
              aria-label="Schedule"
              value={schedule}
              onChange={(event) => setSchedule(event.target.value as HabitSchedule)}
            >
              {Object.entries(SCHEDULE_LABELS).map(([val, label]) => (
                <option key={val} value={val}>
                  {label}
                </option>
              ))}
            </select>
          </div>
          <div className="pl-icon-picker" role="group" aria-label="Choose icon">
            {HABIT_ICONS.map(({ key: iconKey, label, Icon }) => (
              <button
                key={iconKey}
                type="button"
                aria-label={label}
                aria-pressed={icon === iconKey}
                onClick={() => setIcon(iconKey)}
              >
                <Icon aria-hidden="true" />
              </button>
            ))}
          </div>
          <div className="pl-form-actions">
            <button type="submit" className="pl-primary-sm" disabled={!name.trim()}>
              Add habit
            </button>
          </div>
        </form>
      )}

      {!data.errors.state && habits.length === 0 && !adding ? (
        <div className="pl-card pl-empty-box">
          <p>Add your own habits — water, reading, supplements, training, or anything you want to track.</p>
          <button type="button" className="pl-soft-btn" onClick={() => setAdding(true)}>
            <Plus aria-hidden="true" /> Add first habit
          </button>
        </div>
      ) : (
        <ul className="pl-habit-list">
          {habits.map((habit, idx) => {
            const entry = habitLogOn(habit, todayKey);
            const count = entry?.count ?? 0;
            const done = entry?.completed ?? false;
            const pct = Math.min(100, Math.round((count / Math.max(1, habit.target_count)) * 100));
            const isEditing = editingId === habit.id;

            return (
              <li key={habit.id} className="pl-habit-item" data-done={done || undefined}>
                {isEditing ? (
                  <form
                    className="pl-habit-edit-form"
                    onSubmit={(e) => void saveEdit(e, habit.id)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") setEditingId(null);
                    }}
                  >
                    <div className="pl-form-grid">
                      <input
                        id={`habit-edit-name-${habit.id}`}
                        name="habit_name"
                        aria-label="Habit name"
                        value={editName}
                        onChange={(e) => setEditName(e.target.value)}
                        autoFocus
                      />
                      <div className="pl-form-pair">
                        <input
                          id={`habit-edit-target-${habit.id}`}
                          name="habit_target"
                          type="number"
                          min={1}
                          max={500}
                          aria-label="Daily target"
                          value={editTarget}
                          onChange={(e) => setEditTarget(e.target.value)}
                        />
                        <input
                          id={`habit-edit-unit-${habit.id}`}
                          name="habit_unit"
                          aria-label="Unit"
                          placeholder="Unit"
                          value={editUnit}
                          onChange={(e) => setEditUnit(e.target.value)}
                        />
                      </div>
                      <select
                        id={`habit-edit-schedule-${habit.id}`}
                        name="habit_schedule"
                        aria-label="Schedule"
                        value={editSchedule}
                        onChange={(e) => setEditSchedule(e.target.value as HabitSchedule)}
                      >
                        {Object.entries(SCHEDULE_LABELS).map(([val, label]) => (
                          <option key={val} value={val}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="pl-icon-picker" role="group" aria-label="Choose icon">
                      {HABIT_ICONS.map(({ key: iconKey, label, Icon }) => (
                        <button
                          key={iconKey}
                          type="button"
                          aria-label={label}
                          aria-pressed={editIcon === iconKey}
                          onClick={() => setEditIcon(iconKey)}
                        >
                          <Icon aria-hidden="true" />
                        </button>
                      ))}
                    </div>
                    <div className="pl-form-actions">
                      <div className="pl-btn-group">
                        <button type="submit" className="pl-primary-sm" disabled={!editName.trim() || busyId === habit.id}>
                          Save changes
                        </button>
                        <button type="button" className="pl-quiet" onClick={() => setEditingId(null)}>
                          Cancel
                        </button>
                      </div>
                    </div>
                  </form>
                ) : (
                  <>
                    <div className="pl-habit-head">
                      <span className="pl-habit-badge" data-done={done || undefined}>
                        <HabitIcon name={habit.icon} />
                      </span>
                      <div className="pl-habit-info">
                        <div className="pl-habit-top">
                          <b>{habit.name}</b>
                          {habit.current_streak > 0 && (
                            <span className="pl-streak" title={`Best streak: ${habit.best_streak} days`}>
                              <Flame aria-hidden="true" /> {habit.current_streak}d
                            </span>
                          )}
                        </div>
                        <small>
                          {habit.target_count > 1
                            ? `${count} / ${habit.target_count}${habit.unit ? ` ${habit.unit}` : ""}`
                            : done
                              ? `Done today${habit.unit ? ` · ${habit.unit}` : ""}`
                              : habit.unit || SCHEDULE_LABELS[(habit.schedule as HabitSchedule) || "daily"] || habit.schedule}
                          {" · "}
                          {SCHEDULE_LABELS[(habit.schedule as HabitSchedule) || "daily"] || habit.schedule}
                        </small>
                      </div>

                      <div className="pl-habit-ctrl">
                        {habit.target_count > 1 ? (
                          <div className="pl-stepper">
                            <button
                              type="button"
                              aria-label={`Decrease ${habit.name}`}
                              disabled={busyId === habit.id || count <= 0}
                              onClick={() => void updateCount(habit, count - 1)}
                            >
                              <Minus aria-hidden="true" />
                            </button>
                            <button
                              type="button"
                              aria-label={`Increase ${habit.name}`}
                              disabled={busyId === habit.id}
                              onClick={() => void updateCount(habit, count + 1)}
                            >
                              <Plus aria-hidden="true" />
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            role="checkbox"
                            aria-checked={done}
                            aria-label={`Complete ${habit.name}`}
                            disabled={busyId === habit.id}
                            className="pl-check"
                            onClick={() => void updateCount(habit, done ? 0 : 1)}
                          >
                            <Check aria-hidden="true" />
                          </button>
                        )}
                        {habits.length > 1 && (
                          <>
                            <button
                              type="button"
                              className="pl-icon-ghost"
                              aria-label={`Move ${habit.name} up`}
                              disabled={idx === 0 || busyId === habit.id}
                              onClick={() => void move(idx, -1)}
                            >
                              <ArrowUp aria-hidden="true" />
                            </button>
                            <button
                              type="button"
                              className="pl-icon-ghost"
                              aria-label={`Move ${habit.name} down`}
                              disabled={idx === habits.length - 1 || busyId === habit.id}
                              onClick={() => void move(idx, 1)}
                            >
                              <ArrowDown aria-hidden="true" />
                            </button>
                          </>
                        )}
                        <button
                          type="button"
                          className="pl-icon-ghost"
                          aria-label={`Edit ${habit.name}`}
                          disabled={busyId === habit.id}
                          onClick={() => openEdit(habit)}
                        >
                          <Pencil aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          className="pl-icon-ghost"
                          aria-label={`Remove ${habit.name}`}
                          disabled={busyId === habit.id}
                          onClick={() => void remove(habit.id)}
                        >
                          <Trash2 aria-hidden="true" />
                        </button>
                      </div>
                    </div>

                    <div className="pl-habit-foot">
                      {habit.target_count > 1 && (
                        <div className="pl-bar-track" aria-hidden="true">
                          <span style={{ width: `${pct}%` }} />
                        </div>
                      )}
                      <div className="pl-dot-trail" aria-label="Last 7 days">
                        {last7.map((dKey) => {
                          const hit = habitLogOn(habit, dKey)?.completed ?? false;
                          return <i key={dKey} title={dKey} data-hit={hit || undefined} />;
                        })}
                      </div>
                    </div>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}
