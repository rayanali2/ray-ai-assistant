import type { components } from "@/lib/api-types";
import { listEvents, type CalendarEvent } from "@/lib/calendar";
import { listProjects, type Project } from "@/lib/projects";
import { listTasks, type Task } from "@/lib/tasks";

type Schemas = components["schemas"];
export type SavedPlan = Schemas["PlanRead"];
export type Proposal = Schemas["Proposal"];
export type Job = Schemas["JobRead"];
export type Account = Schemas["CompanionAccount"];
export type PlannerHabit = Schemas["PlannerHabitRead"];
export type PlannerHabitCreate = Schemas["PlannerHabitCreate"];
export type PlannerHabitUpdate = Schemas["PlannerHabitUpdate"];
export type PlannerHabitLog = Schemas["PlannerHabitLogRead"];
export type PlannerRoutine = Schemas["PlannerRoutineRead"];
export type PlannerRoutineCreate = Schemas["PlannerRoutineCreate"];
export type PlannerRoutineUpdate = Schemas["PlannerRoutineUpdate"];
export type PlannerCourse = Schemas["PlannerCourseRead"];
export type PlannerCourseCreate = Schemas["PlannerCourseCreate"];
export type PlannerStudySession = Schemas["PlannerStudySessionRead"];
export type PlannerStudySessionCreate = Schemas["PlannerStudySessionCreate"];
export type PlannerDaySummary = Schemas["PlannerDaySummary"];
export type PlannerState = Schemas["PlannerStateRead"];
export type PlannerGoal = Schemas["MemoryRead"];

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, { cache: "no-store", ...init });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    throw new Error(typeof body?.detail === "string" ? body.detail : "Ray did not answer. Try again.");
  }
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

const jsonInit = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
});

export interface PlannerData {
  tasks: Task[];
  events: CalendarEvent[];
  projects: Project[];
  jobs: Job[];
  plans: SavedPlan[];
  accounts: Account[];
  approvals: number;
  state: PlannerState;
}

export async function loadPlanner(): Promise<PlannerData> {
  const [tasks, events, projects, jobs, plans, companion, state] = await Promise.all([
    listTasks({ include_done: true }),
    listEvents(),
    listProjects(),
    call<Job[]>("/jobs"),
    call<SavedPlan[]>("/planner/plans"),
    call<Schemas["CompanionRead"]>("/companion"),
    call<PlannerState>("/planner/state?days=35"),
  ]);
  return {
    tasks,
    events,
    projects,
    jobs,
    plans,
    accounts: companion.accounts,
    approvals: companion.approvals.length,
    state,
  };
}

// -- brain dump ---------------------------------------------------------------

export const suggest = (text: string) =>
  call<{ proposals: Proposal[] }>("/planner/extract", jsonInit("POST", {
    text,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  })).then((found) => found.proposals);

export const hear = (audio: Blob) =>
  call<{ text: string }>("/planner/hear", {
    method: "POST",
    headers: { "Content-Type": audio.type || "audio/webm" },
    body: audio,
  }).then((heard) => heard.text);

// -- habits, routines, courses, study, goals ----------------------------------

export const createHabit = (body: PlannerHabitCreate) =>
  call<PlannerHabit>("/planner/habits", jsonInit("POST", body));

export const updateHabit = (id: string, body: PlannerHabitUpdate) =>
  call<PlannerHabit>(`/planner/habits/${id}`, jsonInit("PATCH", body));

export const deleteHabit = (id: string) =>
  call<void>(`/planner/habits/${id}`, { method: "DELETE" });

export const logHabit = (id: string, body: { log_date: string; count: number; completed?: boolean; note?: string }) =>
  call<PlannerHabitLog>(`/planner/habits/${id}/log`, jsonInit("PUT", body));

export const createRoutine = (body: PlannerRoutineCreate) =>
  call<PlannerRoutine>("/planner/routines", jsonInit("POST", body));

export const deleteRoutine = (id: string) =>
  call<void>(`/planner/routines/${id}`, { method: "DELETE" });

export const logRoutine = (id: string, body: { log_date: string; completed: boolean }) =>
  call<Schemas["PlannerRoutineLogRead"]>(`/planner/routines/${id}/log`, jsonInit("PUT", body));

export const createCourse = (body: PlannerCourseCreate) =>
  call<PlannerCourse>("/planner/courses", jsonInit("POST", body));

export const deleteCourse = (id: string) =>
  call<void>(`/planner/courses/${id}`, { method: "DELETE" });

export const createStudySession = (body: PlannerStudySessionCreate) =>
  call<PlannerStudySession>("/planner/study-sessions", jsonInit("POST", body));

export const deleteStudySession = (id: string) =>
  call<void>(`/planner/study-sessions/${id}`, { method: "DELETE" });

export const createGoal = (body: { content: string; importance?: number; project_id?: string | null }) =>
  call<PlannerGoal>("/planner/goals", jsonInit("POST", body));

// -- days & calendars ---------------------------------------------------------

export function dayKey(date: Date): string {
  const two = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}

export function addDays(date: Date, delta: number): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + delta);
}

/** Monday to Sunday of the week this many weeks from now. */
export function weekOf(now: Date, offset = 0): Date[] {
  const monday = now.getDate() - ((now.getDay() + 6) % 7) + offset * 7;
  return Array.from({ length: 7 }, (_, day) => new Date(now.getFullYear(), now.getMonth(), monday + day));
}

/** Monday-first 42-day calendar grid for a month (month is 0-indexed). */
export function monthGridOf(year: number, month: number): Date[] {
  const first = new Date(year, month, 1);
  const lead = (first.getDay() + 6) % 7;
  return Array.from({ length: 42 }, (_, idx) => new Date(year, month, 1 - lead + idx));
}

export const isOpen = (task: Task) => task.status !== "done" && task.status !== "cancelled";
export const isDueOn = (task: Task, key: string) => !!task.deadline && dayKey(new Date(task.deadline)) === key;
export const isOverdue = (task: Task, now: Date) => isOpen(task) && !!task.deadline && new Date(task.deadline) < now;

const WEIGHT: Record<Task["priority"], number> = { urgent: 0, high: 1, medium: 2, low: 3 };

/** What to look at first: the earliest deadline, then what matters most. */
export function inOrder(tasks: Task[]): Task[] {
  return tasks.filter(isOpen).sort((a, b) =>
    (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999") || WEIGHT[a.priority] - WEIGHT[b.priority]);
}

/** How today is going: what was finished today, against that and what is still due. */
export function progressOf(tasks: Task[], now: Date): { done: number; total: number } {
  const today = dayKey(now);
  const done = tasks.filter((task) => task.status === "done" && task.completed_at && dayKey(new Date(task.completed_at)) === today).length;
  const left = tasks.filter((task) => isOpen(task) && task.deadline && dayKey(new Date(task.deadline)) <= today).length;
  return { done, total: done + left };
}

export function eventsOn(events: CalendarEvent[], key: string): CalendarEvent[] {
  return events.filter((event) => dayKey(new Date(event.start_time)) === key).sort((a, b) => a.start_time.localeCompare(b.start_time));
}

export const clock = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

export function dueText(iso: string, now: Date): string {
  const at = new Date(iso);
  const days = Math.round((new Date(dayKey(at)).getTime() - new Date(dayKey(now)).getTime()) / 86_400_000);
  const time = at.getHours() === 23 && at.getMinutes() === 59 ? "" : ` ${clock(iso)}`;
  if (days === 0) return `Today${time}`;
  if (days === 1) return `Tomorrow${time}`;
  if (days === -1) return `Yesterday${time}`;
  if (days > 1 && days < 7) return `${at.toLocaleDateString(undefined, { weekday: "long" })}${time}`;
  return at.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + time;
}

/** For a datetime-local field, which knows no time zone. */
export function toField(iso: string | null | undefined): string {
  if (!iso) return "";
  const at = new Date(iso);
  return `${dayKey(at)}T${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}`;
}

export function habitLogOn(habit: PlannerHabit, key: string): PlannerHabitLog | undefined {
  return habit.logs?.find((entry) => entry.log_date === key);
}

export function routineDoneOn(routine: PlannerRoutine, key: string): boolean {
  return routine.logs?.some((entry) => entry.log_date === key && entry.completed) ?? false;
}

export function dayMomentum(day: PlannerDaySummary): number {
  const habitShare = day.habits_total > 0 ? day.habits_done / day.habits_total : 0;
  const routineShare = day.routines_total > 0 ? day.routines_done / day.routines_total : 0;
  const taskScore = Math.min(1, day.tasks_done / 3);
  const studyScore = Math.min(1, day.study_minutes / 90);
  const weights = [
    day.habits_total > 0 ? habitShare : null,
    day.routines_total > 0 ? routineShare : null,
    day.tasks_done > 0 ? taskScore : null,
    day.study_minutes > 0 ? studyScore : null,
  ].filter((v): v is number => v !== null);
  if (weights.length === 0) return 0;
  return Math.min(1, weights.reduce((a, b) => a + b, 0) / weights.length);
}

export interface AnalyticBalanceCard {
  id: string;
  label: string;
  value: string;
  suffix?: string;
  trend: string;
  status: "up" | "down" | "flat";
  comparison: string;
  balanceTitle: string;
  periods: string[];
  balanceItems: { level: number; number: string }[];
}

function trendOf(
  current: number,
  previous: number,
  unit = "",
  formatValue?: (val: number) => string,
): { trend: string; status: "up" | "down" | "flat" } {
  if (current === 0 && previous === 0) return { trend: `0${unit || "%"}`, status: "flat" };
  if (previous === 0) return { trend: `+${formatValue ? formatValue(current) : current}${unit}`, status: "up" };
  const pct = Math.round(((current - previous) / previous) * 100);
  if (pct > 0) return { trend: `+${pct}%`, status: "up" };
  if (pct < 0) return { trend: `${pct}%`, status: "down" };
  return { trend: "0%", status: "flat" };
}

function toLevel(delta: number, scale: number): number {
  if (scale <= 0 || delta === 0) return 0;
  const raw = Math.round((delta / scale) * 4);
  return Math.max(-4, Math.min(4, raw === 0 ? (delta > 0 ? 1 : -1) : raw));
}

/** Build the 3 real data-driven analytics cards for the 21st.dev Statistical Balance deck. */
export function buildAnalyticCards(days: PlannerDaySummary[]): AnalyticBalanceCard[] {
  const recent = days.slice(-7);
  const prev = days.slice(-14, -7);
  const periods = recent.map((entry) =>
    new Date(`${entry.day}T12:00:00`).toLocaleDateString(undefined, { weekday: "short" }).toUpperCase(),
  );

  // 1. Habits & Routines adherence
  const consistencyOf = (slice: PlannerDaySummary[]) => {
    const possible = slice.reduce((acc, d) => acc + d.habits_total + d.routines_total, 0);
    const hit = slice.reduce((acc, d) => acc + d.habits_done + d.routines_done, 0);
    return possible > 0 ? Math.round((hit / possible) * 100) : 0;
  };
  const consNow = consistencyOf(recent);
  const consPrev = consistencyOf(prev);
  const consTrend = trendOf(consNow, consPrev, "%");
  const consBalance = recent.map((d) => {
    const total = d.habits_total + d.routines_total;
    if (total === 0) return { level: 0, number: "0%" };
    const pct = Math.round(((d.habits_done + d.routines_done) / total) * 100);
    const delta = pct - 50;
    return { level: toLevel(delta, 50), number: `${pct}%` };
  });

  // 2. Tasks shipped
  const tasksNow = recent.reduce((acc, d) => acc + d.tasks_done, 0);
  const tasksPrev = prev.reduce((acc, d) => acc + d.tasks_done, 0);
  const tasksAvg = tasksNow / Math.max(1, recent.length);
  const tasksMax = Math.max(1, ...recent.map((d) => d.tasks_done));
  const tasksBalance = recent.map((d) => {
    const diff = d.tasks_done - tasksAvg;
    const level = d.tasks_done === 0 && tasksNow === 0 ? 0 : toLevel(diff, Math.max(1, tasksMax - tasksAvg));
    return { level, number: `${d.tasks_done}` };
  });

  // 3. Study & deep focus hours
  const studyNow = recent.reduce((acc, d) => acc + d.study_minutes, 0);
  const studyPrev = prev.reduce((acc, d) => acc + d.study_minutes, 0);
  const studyHours = (studyNow / 60).toFixed(1);
  const studyAvg = studyNow / Math.max(1, recent.length);
  const studyMax = Math.max(30, ...recent.map((d) => d.study_minutes));
  const studyBalance = recent.map((d) => {
    const diff = d.study_minutes - studyAvg;
    const level = d.study_minutes === 0 && studyNow === 0 ? 0 : toLevel(diff, Math.max(30, studyMax - studyAvg));
    return { level, number: d.study_minutes >= 60 ? `${(d.study_minutes / 60).toFixed(1)}h` : `${d.study_minutes}m` };
  });

  return [
    {
      id: "consistency",
      label: "Habits & Routines",
      value: String(consNow),
      suffix: "%",
      ...consTrend,
      comparison: "vs prior 7d",
      balanceTitle: "STATISTICAL BALANCE — DAILY ADHERENCE",
      periods,
      balanceItems: consBalance,
    },
    {
      id: "tasks",
      label: "Tasks Shipped",
      value: String(tasksNow),
      ...trendOf(tasksNow, tasksPrev),
      comparison: "vs prior 7d",
      balanceTitle: "STATISTICAL BALANCE — TASKS COMPLETED",
      periods,
      balanceItems: tasksBalance,
    },
    {
      id: "study",
      label: "Study & Focus",
      value: studyHours,
      suffix: "h",
      ...trendOf(studyNow, studyPrev, "h", (mins) => (mins / 60).toFixed(1)),
      comparison: "vs prior 7d",
      balanceTitle: "STATISTICAL BALANCE — FOCUS TIME",
      periods,
      balanceItems: studyBalance,
    },
  ];
}
