"use client";

import {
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
  Pill,
  Plus,
  Sparkles,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import { useState, type FormEvent } from "react";

import { Ring } from "@/components/planner/ring";
import {
  addDays,
  createHabit,
  createRoutine,
  dayKey,
  deleteHabit,
  deleteRoutine,
  habitLogOn,
  logHabit,
  logRoutine,
  routineDoneOn,
  type PlannerHabit,
  type PlannerRoutine,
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

function HabitIcon({ name }: { name: string }) {
  const found = HABIT_ICONS.find((item) => item.key === name) ?? HABIT_ICONS[HABIT_ICONS.length - 1];
  const Icon = found.Icon;
  return <Icon aria-hidden="true" />;
}

export function RoutinesCard({
  routines,
  date,
  reload,
}: {
  routines: PlannerRoutine[];
  date: Date;
  reload: () => Promise<void>;
}) {
  const [period, setPeriod] = useState<"morning" | "evening">(() => (date.getHours() >= 17 ? "evening" : "morning"));
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState("");
  const [minutes, setMinutes] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const key = dayKey(date);
  const items = routines.filter((item) => item.period === period);
  const doneCount = items.filter((item) => routineDoneOn(item, key)).length;
  const share = items.length > 0 ? doneCount / items.length : null;

  const toggle = async (item: PlannerRoutine) => {
    setBusyId(item.id);
    setError(null);
    try {
      await logRoutine(item.id, { log_date: key, completed: !routineDoneOn(item, key) });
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
        duration_minutes: Number.isFinite(dur) ? dur : null,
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

  const remove = async (id: string) => {
    setBusyId(id);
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
          <Ring share={share} size={46} label={items.length ? `${doneCount} of ${items.length} done` : "No routine steps yet"}>
            <small className="pl-mini-num">{items.length ? `${doneCount}/${items.length}` : "–"}</small>
          </Ring>
          <div>
            <h2 id="routines-title">Routines</h2>
            <p>{period === "morning" ? "Start the day steady" : "Close the day clean"}</p>
          </div>
        </div>
        <div className="pl-seg" role="tablist" aria-label="Routine period">
          <button type="button" role="tab" aria-selected={period === "morning"} onClick={() => setPeriod("morning")}>
            <Sun aria-hidden="true" /><span>Morning</span>
          </button>
          <button type="button" role="tab" aria-selected={period === "evening"} onClick={() => setPeriod("evening")}>
            <Moon aria-hidden="true" /><span>Evening</span>
          </button>
        </div>
      </header>

      {error && <p className="pl-inline-err" role="alert">{error}</p>}

      {items.length === 0 && !adding ? (
        <div className="pl-empty-box">
          <p>No {period} routine yet. Add the steps you actually want to keep.</p>
          <button type="button" className="pl-soft-btn" onClick={() => setAdding(true)}>
            <Plus aria-hidden="true" /> Add {period} step
          </button>
        </div>
      ) : (
        <ul className="pl-checklist">
          {items.map((item) => {
            const done = routineDoneOn(item, key);
            return (
              <li key={item.id} data-done={done || undefined}>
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
                  {item.duration_minutes ? <small>{item.duration_minutes} min</small> : null}
                </span>
                <button
                  type="button"
                  className="pl-icon-ghost"
                  aria-label={`Remove ${item.title}`}
                  disabled={busyId === item.id}
                  onClick={() => void remove(item.id)}
                >
                  <Trash2 aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {adding ? (
        <form className="pl-inline-form" onSubmit={(event) => void add(event)}>
          <input
            aria-label="Routine step"
            placeholder={period === "morning" ? "e.g. Water, sunlight, top 3 priorities" : "e.g. Clear desk, plan tomorrow"}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            autoFocus
          />
          <input
            type="number"
            min={1}
            max={240}
            aria-label="Minutes (optional)"
            placeholder="min"
            className="pl-input-sm"
            value={minutes}
            onChange={(event) => setMinutes(event.target.value)}
          />
          <button type="submit" className="pl-primary-sm" disabled={!title.trim()}>Save</button>
          <button type="button" className="pl-icon-ghost" aria-label="Cancel" onClick={() => setAdding(false)}>
            <X aria-hidden="true" />
          </button>
        </form>
      ) : items.length > 0 ? (
        <button type="button" className="pl-text-add" onClick={() => setAdding(true)}>
          <Plus aria-hidden="true" /> Add step
        </button>
      ) : null}
    </section>
  );
}

export function HabitsCard({
  habits,
  date,
  reload,
}: {
  habits: PlannerHabit[];
  date: Date;
  reload: () => Promise<void>;
}) {
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [icon, setIcon] = useState<string>("droplets");
  const [target, setTarget] = useState("1");
  const [unit, setUnit] = useState("");
  const [schedule, setSchedule] = useState<"daily" | "weekdays" | "weekends" | "weekly_3" | "weekly_5">("daily");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const key = dayKey(date);
  const last7 = Array.from({ length: 7 }, (_, i) => dayKey(addDays(date, i - 6)));
  const doneToday = habits.filter((h) => habitLogOn(h, key)?.completed).length;

  const updateCount = async (habit: PlannerHabit, nextCount: number) => {
    setBusyId(habit.id);
    setError(null);
    const clamped = Math.max(0, Math.min(500, nextCount));
    try {
      await logHabit(habit.id, {
        log_date: key,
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
      setAdding(false);
      await reload();
    } catch {
      setError("Could not create habit.");
    }
  };

  const remove = async (id: string) => {
    setBusyId(id);
    try {
      await deleteHabit(id);
      await reload();
    } catch {
      setError("Could not remove habit.");
    }
    setBusyId(null);
  };

  return (
    <section className="pl-card pl-habits" aria-labelledby="habits-title">
      <header className="pl-card-bar">
        <div>
          <h2 id="habits-title">Habits</h2>
          <p>{habits.length ? `${doneToday} of ${habits.length} hit` : "Track what matters to you"}</p>
        </div>
        <button type="button" className="pl-soft-btn" onClick={() => setAdding((v) => !v)}>
          {adding ? <><X aria-hidden="true" /> Close</> : <><Plus aria-hidden="true" /> New habit</>}
        </button>
      </header>

      {error && <p className="pl-inline-err" role="alert">{error}</p>}

      {adding && (
        <form className="pl-habit-form" onSubmit={(event) => void add(event)}>
          <div className="pl-form-grid">
            <input
              aria-label="Habit name"
              placeholder="Water, Reading, Supplements…"
              value={name}
              onChange={(event) => setName(event.target.value)}
              autoFocus
            />
            <div className="pl-form-pair">
              <input
                type="number"
                min={1}
                max={500}
                aria-label="Daily target"
                placeholder="Target"
                value={target}
                onChange={(event) => setTarget(event.target.value)}
              />
              <input
                aria-label="Unit (optional)"
                placeholder="unit (glasses, min…)"
                value={unit}
                onChange={(event) => setUnit(event.target.value)}
              />
            </div>
            <select
              aria-label="Schedule"
              value={schedule}
              onChange={(event) => setSchedule(event.target.value as typeof schedule)}
            >
              <option value="daily">Every day</option>
              <option value="weekdays">Weekdays</option>
              <option value="weekends">Weekends</option>
              <option value="weekly_5">5× per week</option>
              <option value="weekly_3">3× per week</option>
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
            <button type="submit" className="pl-primary-sm" disabled={!name.trim()}>Add habit</button>
          </div>
        </form>
      )}

      {habits.length === 0 && !adding ? (
        <div className="pl-empty-box">
          <p>No habits configured yet. Set up water, reading, supplements, workouts, or anything you want to build in 2027.</p>
          <button type="button" className="pl-soft-btn" onClick={() => setAdding(true)}>
            <Plus aria-hidden="true" /> Configure first habit
          </button>
        </div>
      ) : (
        <ul className="pl-habit-list">
          {habits.map((habit) => {
            const entry = habitLogOn(habit, key);
            const count = entry?.count ?? 0;
            const done = entry?.completed ?? false;
            const pct = Math.min(100, Math.round((count / Math.max(1, habit.target_count)) * 100));
            return (
              <li key={habit.id} className="pl-habit-item" data-done={done || undefined}>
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
                          ? "Done today"
                          : habit.unit || habit.schedule.replace("_", " ")}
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
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
