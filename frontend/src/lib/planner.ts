import type { components } from "@/lib/api-types";
import { listEvents, type CalendarEvent } from "@/lib/calendar";
import { listProjects, type Project } from "@/lib/projects";
import { listTasks, type Task } from "@/lib/tasks";

type Schemas = components["schemas"];
export type SavedPlan = Schemas["PlanRead"];
export type PlanUpdate = Schemas["PlanUpdateRequest"];
export type PlanReview = Schemas["PlanReviewRead"];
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
export type PlannerCourseUpdate = Schemas["PlannerCourseUpdate"];
export type PlannerStudySession = Schemas["PlannerStudySessionRead"];
export type PlannerStudySessionCreate = Schemas["PlannerStudySessionCreate"];
export type PlannerDaySummary = Schemas["PlannerDaySummary"];
export type PlannerState = Schemas["PlannerStateRead"];
export type PlannerGoal = Schemas["MemoryRead"];

export const DEFAULT_TIMEZONE = "America/Toronto";

export type PlannerSection =
  | "tasks"
  | "events"
  | "projects"
  | "jobs"
  | "plans"
  | "companion"
  | "state";

export type PlannerErrors = Partial<Record<PlannerSection, string>>;

const SECTION_FALLBACK_ERROR: Record<PlannerSection, string> = {
  tasks: "Tasks could not be loaded.",
  events: "Calendar could not be loaded.",
  projects: "Projects could not be loaded.",
  jobs: "Active work could not be loaded.",
  plans: "Plans could not be loaded.",
  companion: "Account status could not be loaded.",
  state: "Habits, routines, and school data could not be loaded.",
};

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, { cache: "no-store", ...init });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    throw new Error(
      typeof body?.detail === "string" && body.detail.trim()
        ? body.detail
        : "Ray did not answer. Try again.",
    );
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
  errors: PlannerErrors;
}

export function emptyPlannerState(now = new Date(), tz = DEFAULT_TIMEZONE): PlannerState {
  const today = dayKey(now, tz);
  return {
    today,
    timezone: tz,
    habits: [],
    routines: [],
    courses: [],
    study_sessions: [],
    goals: [],
    project_memories: [],
    days: Array.from({ length: 35 }, (_, idx) => ({
      day: addDaysToKey(today, idx - 34),
      tasks_done: 0,
      habits_done: 0,
      habits_total: 0,
      routines_done: 0,
      routines_total: 0,
      study_minutes: 0,
    })),
  };
}

export function plannerTimezone(data: Pick<PlannerData, "state"> | null | undefined): string {
  return data?.state?.timezone || DEFAULT_TIMEZONE;
}

function errorMessage(reason: unknown, section: PlannerSection): string {
  if (reason instanceof Error && reason.message.trim()) {
    return reason.message;
  }
  return SECTION_FALLBACK_ERROR[section];
}

export interface PlannerLoaders {
  tasks: () => Promise<Task[]>;
  events: () => Promise<CalendarEvent[]>;
  projects: () => Promise<Project[]>;
  jobs: () => Promise<Job[]>;
  plans: () => Promise<SavedPlan[]>;
  companion: () => Promise<Schemas["CompanionRead"]>;
  state: () => Promise<PlannerState>;
}

const DEFAULT_LOADERS: PlannerLoaders = {
  tasks: () => listTasks({ include_done: true }),
  events: () => listEvents(),
  projects: () => listProjects(),
  jobs: () => call<Job[]>("/jobs"),
  plans: () => call<SavedPlan[]>("/planner/plans"),
  companion: () => call<Schemas["CompanionRead"]>("/companion"),
  state: () => call<PlannerState>("/planner/state?days=35"),
};

/**
 * Load all planner sections independently. If one endpoint fails (e.g. calendar or
 * companion), the remaining sections still render and the failed section records its
 * own error so it can be retried in place.
 */
export async function loadPlanner(
  previous?: PlannerData | null,
  loaders: PlannerLoaders = DEFAULT_LOADERS,
): Promise<PlannerData> {
  const [tasksRes, eventsRes, projectsRes, jobsRes, plansRes, companionRes, stateRes] =
    await Promise.allSettled([
      loaders.tasks(),
      loaders.events(),
      loaders.projects(),
      loaders.jobs(),
      loaders.plans(),
      loaders.companion(),
      loaders.state(),
    ]);

  const errors: PlannerErrors = {};
  const tasks =
    tasksRes.status === "fulfilled"
      ? tasksRes.value
      : ((errors.tasks = errorMessage(tasksRes.reason, "tasks")), previous?.tasks ?? []);
  const events =
    eventsRes.status === "fulfilled"
      ? eventsRes.value
      : ((errors.events = errorMessage(eventsRes.reason, "events")), previous?.events ?? []);
  const projects =
    projectsRes.status === "fulfilled"
      ? projectsRes.value
      : ((errors.projects = errorMessage(projectsRes.reason, "projects")),
        previous?.projects ?? []);
  const jobs =
    jobsRes.status === "fulfilled"
      ? jobsRes.value
      : ((errors.jobs = errorMessage(jobsRes.reason, "jobs")), previous?.jobs ?? []);
  const plans =
    plansRes.status === "fulfilled"
      ? plansRes.value
      : ((errors.plans = errorMessage(plansRes.reason, "plans")), previous?.plans ?? []);

  let accounts = previous?.accounts ?? [];
  let approvals = previous?.approvals ?? 0;
  if (companionRes.status === "fulfilled") {
    accounts = companionRes.value.accounts;
    approvals = companionRes.value.approvals.length;
  } else {
    errors.companion = errorMessage(companionRes.reason, "companion");
  }

  const state =
    stateRes.status === "fulfilled"
      ? stateRes.value
      : ((errors.state = errorMessage(stateRes.reason, "state")),
        previous?.state ?? emptyPlannerState());

  return {
    tasks,
    events,
    projects,
    jobs,
    plans,
    accounts,
    approvals,
    state,
    errors,
  };
}

/** Retry a single failed section without disturbing the rest of the planner. */
export async function reloadPlannerSection(
  section: PlannerSection,
  current: PlannerData,
  loaders: PlannerLoaders = DEFAULT_LOADERS,
): Promise<PlannerData> {
  const nextErrors: PlannerErrors = { ...current.errors };
  try {
    if (section === "tasks") {
      const tasks = await loaders.tasks();
      delete nextErrors.tasks;
      return { ...current, tasks, errors: nextErrors };
    }
    if (section === "events") {
      const events = await loaders.events();
      delete nextErrors.events;
      return { ...current, events, errors: nextErrors };
    }
    if (section === "projects") {
      const projects = await loaders.projects();
      delete nextErrors.projects;
      return { ...current, projects, errors: nextErrors };
    }
    if (section === "jobs") {
      const jobs = await loaders.jobs();
      delete nextErrors.jobs;
      return { ...current, jobs, errors: nextErrors };
    }
    if (section === "plans") {
      const plans = await loaders.plans();
      delete nextErrors.plans;
      return { ...current, plans, errors: nextErrors };
    }
    if (section === "companion") {
      const companion = await loaders.companion();
      delete nextErrors.companion;
      return {
        ...current,
        accounts: companion.accounts,
        approvals: companion.approvals.length,
        errors: nextErrors,
      };
    }
    const state = await loaders.state();
    delete nextErrors.state;
    return { ...current, state, errors: nextErrors };
  } catch (reason) {
    nextErrors[section] = errorMessage(reason, section);
    return { ...current, errors: nextErrors };
  }
}

// -- brain dump ---------------------------------------------------------------

export const suggest = (text: string, timezone = DEFAULT_TIMEZONE) =>
  call<{ proposals: Proposal[] }>(
    "/planner/extract",
    jsonInit("POST", { text, timezone }),
  ).then((found) => found.proposals);

export const hear = (audio: Blob) =>
  call<{ text: string }>("/planner/hear", {
    method: "POST",
    headers: { "Content-Type": audio.type || "audio/webm" },
    body: audio,
  }).then((heard) => heard.text);

// -- plans --------------------------------------------------------------------

export const getPlan = (planId: string) => call<SavedPlan>(`/planner/plans/${planId}`);

export const editPlan = (planId: string, body: PlanUpdate) =>
  call<SavedPlan>(`/planner/plans/${planId}`, jsonInit("PATCH", body));

export const reviewPlan = (planId: string, prompt?: string) =>
  call<PlanReview>(
    `/planner/plans/${planId}/review`,
    jsonInit("POST", prompt ? { prompt } : {}),
  );

export const approvePlan = (planId: string) =>
  call<SavedPlan>(`/planner/plans/${planId}/approve`, jsonInit("POST"));

/** Puts a draft away. It stays in Workflows as cancelled. */
export const discardPlan = (planId: string) =>
  call<unknown>(`/jobs/${planId}/cancel`, jsonInit("POST"));

export const startPlan = (planId: string, version: number) =>
  call<SavedPlan>(`/planner/plans/${planId}/start`, jsonInit("POST", { version }));

// -- habits, routines, courses, study, goals ----------------------------------

export const createHabit = (body: PlannerHabitCreate) =>
  call<PlannerHabit>("/planner/habits", jsonInit("POST", body));

export const updateHabit = (id: string, body: PlannerHabitUpdate) =>
  call<PlannerHabit>(`/planner/habits/${id}`, jsonInit("PATCH", body));

export const deleteHabit = (id: string) =>
  call<void>(`/planner/habits/${id}`, { method: "DELETE" });

export const reorderHabits = (habit_ids: string[]) =>
  call<PlannerHabit[]>("/planner/habits/reorder", jsonInit("PUT", { habit_ids }));

export const logHabit = (
  id: string,
  body: { log_date: string; count: number; completed?: boolean; note?: string },
) => call<PlannerHabitLog>(`/planner/habits/${id}/log`, jsonInit("PUT", body));

export const createRoutine = (body: PlannerRoutineCreate) =>
  call<PlannerRoutine>("/planner/routines", jsonInit("POST", body));

export const updateRoutine = (id: string, body: PlannerRoutineUpdate) =>
  call<PlannerRoutine>(`/planner/routines/${id}`, jsonInit("PATCH", body));

export const deleteRoutine = (id: string) =>
  call<void>(`/planner/routines/${id}`, { method: "DELETE" });

export const reorderRoutines = (period: "morning" | "evening", routine_ids: string[]) =>
  call<PlannerRoutine[]>("/planner/routines/reorder", jsonInit("PUT", { period, routine_ids }));

export const logRoutine = (id: string, body: { log_date: string; completed: boolean }) =>
  call<Schemas["PlannerRoutineLogRead"]>(`/planner/routines/${id}/log`, jsonInit("PUT", body));

export const createCourse = (body: PlannerCourseCreate) =>
  call<PlannerCourse>("/planner/courses", jsonInit("POST", body));

export const updateCourse = (id: string, body: PlannerCourseUpdate) =>
  call<PlannerCourse>(`/planner/courses/${id}`, jsonInit("PATCH", body));

export const deleteCourse = (id: string) =>
  call<void>(`/planner/courses/${id}`, { method: "DELETE" });

export const createStudySession = (body: PlannerStudySessionCreate) =>
  call<PlannerStudySession>("/planner/study-sessions", jsonInit("POST", body));

export const deleteStudySession = (id: string) =>
  call<void>(`/planner/study-sessions/${id}`, { method: "DELETE" });

export const createGoal = (body: {
  content: string;
  importance?: number;
  project_id?: string | null;
}) => call<PlannerGoal>("/planner/goals", jsonInit("POST", body));

// -- America/Toronto (user_timezone) date helpers -----------------------------

const WEEKDAY_INDEX: Record<string, number> = {
  Mon: 0,
  Tue: 1,
  Wed: 2,
  Thu: 3,
  Fri: 4,
  Sat: 5,
  Sun: 6,
};

export interface ZonedParts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
  /** Monday = 0 .. Sunday = 6 */
  weekday: number;
}

const partsFormatters = new Map<string, Intl.DateTimeFormat>();

function getPartsFormatter(tz: string): Intl.DateTimeFormat {
  let fmt = partsFormatters.get(tz);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat("en-US", {
      timeZone: tz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      weekday: "short",
      hourCycle: "h23",
    });
    partsFormatters.set(tz, fmt);
  }
  return fmt;
}

export function timePartsInZone(date: Date, tz = DEFAULT_TIMEZONE): ZonedParts {
  const parts = getPartsFormatter(tz).formatToParts(date);
  let year = 0;
  let month = 1;
  let day = 1;
  let hour = 0;
  let minute = 0;
  let second = 0;
  let weekday = 0;
  for (const p of parts) {
    if (p.type === "year") year = Number(p.value);
    else if (p.type === "month") month = Number(p.value);
    else if (p.type === "day") day = Number(p.value);
    else if (p.type === "hour") hour = Number(p.value) % 24;
    else if (p.type === "minute") minute = Number(p.value);
    else if (p.type === "second") second = Number(p.value);
    else if (p.type === "weekday") weekday = WEEKDAY_INDEX[p.value] ?? 0;
  }
  return { year, month, day, hour, minute, second, weekday };
}

const two = (value: number) => String(value).padStart(2, "0");

/** Calendar date YYYY-MM-DD in user_timezone (defaults to America/Toronto). */
export function dayKey(date: Date, tz = DEFAULT_TIMEZONE): string {
  const { year, month, day } = timePartsInZone(date, tz);
  return `${year}-${two(month)}-${two(day)}`;
}

export function parseDayKey(key: string): { year: number; month: number; day: number } {
  const [y, m, d] = key.split("-").map(Number);
  return { year: y, month: m, day: d };
}

/** Pure calendar-day addition on YYYY-MM-DD (DST-proof, timezone-independent). */
export function addDaysToKey(key: string, delta: number): string {
  const { year, month, day } = parseDayKey(key);
  const utc = new Date(Date.UTC(year, month - 1, day + delta));
  return `${utc.getUTCFullYear()}-${two(utc.getUTCMonth() + 1)}-${two(utc.getUTCDate())}`;
}

/** Exact integer calendar-day difference (a - b) on YYYY-MM-DD keys. */
export function diffDayKeys(a: string, b: string): number {
  const pa = parseDayKey(a);
  const pb = parseDayKey(b);
  const msA = Date.UTC(pa.year, pa.month - 1, pa.day);
  const msB = Date.UTC(pb.year, pb.month - 1, pb.day);
  return Math.round((msA - msB) / 86_400_000);
}

/**
 * Convert a wall-clock YYYY-MM-DD + HH:MM in ``tz`` to a UTC ISO timestamp.
 * Handles America/Toronto spring-forward and fall-back transitions cleanly.
 */
export function zonedDateTimeToIso(
  key: string,
  hour: number,
  minute: number,
  tz = DEFAULT_TIMEZONE,
): string {
  const { year, month, day } = parseDayKey(key);
  const targetUtc = Date.UTC(year, month - 1, day, hour, minute, 0, 0);
  const offsetAt = (ms: number) => {
    const p = timePartsInZone(new Date(ms), tz);
    return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second, 0) - ms;
  };
  const pass1 = targetUtc - offsetAt(targetUtc);
  const pass2 = targetUtc - offsetAt(pass1);
  return new Date(pass2).toISOString();
}

/** Representative midday Date for a YYYY-MM-DD key in ``tz``. */
export function dateFromDayKey(key: string, tz = DEFAULT_TIMEZONE): Date {
  return new Date(zonedDateTimeToIso(key, 12, 0, tz));
}

export function addDays(date: Date, delta: number, tz = DEFAULT_TIMEZONE): Date {
  return dateFromDayKey(addDaysToKey(dayKey(date, tz), delta), tz);
}

/** Monday-to-Sunday YYYY-MM-DD keys for the week ``offset`` weeks from ``now`` in ``tz``. */
export function weekKeysOf(now: Date, offset = 0, tz = DEFAULT_TIMEZONE): string[] {
  const p = timePartsInZone(now, tz);
  const todayKey = `${p.year}-${two(p.month)}-${two(p.day)}`;
  const mondayKey = addDaysToKey(todayKey, -p.weekday + offset * 7);
  return Array.from({ length: 7 }, (_, i) => addDaysToKey(mondayKey, i));
}

/** Monday to Sunday of the week this many weeks from now, in ``tz``. */
export function weekOf(now: Date, offset = 0, tz = DEFAULT_TIMEZONE): Date[] {
  return weekKeysOf(now, offset, tz).map((key) => dateFromDayKey(key, tz));
}

/** Monday-first 42-day calendar grid keys for a month (month is 0-indexed). */
export function monthGridKeysOf(year: number, month: number): string[] {
  const firstUtc = new Date(Date.UTC(year, month, 1));
  const lead = (firstUtc.getUTCDay() + 6) % 7;
  const firstKey = `${year}-${two(month + 1)}-01`;
  return Array.from({ length: 42 }, (_, idx) => addDaysToKey(firstKey, idx - lead));
}

/** Monday-first 42-day calendar grid for a month (month is 0-indexed). */
export function monthGridOf(year: number, month: number, tz = DEFAULT_TIMEZONE): Date[] {
  return monthGridKeysOf(year, month).map((key) => dateFromDayKey(key, tz));
}

export function formatDayKey(
  key: string,
  options: Intl.DateTimeFormatOptions,
  tz = DEFAULT_TIMEZONE,
): string {
  return new Intl.DateTimeFormat(undefined, { ...options, timeZone: tz }).format(
    dateFromDayKey(key, tz),
  );
}

export function clock(iso: string, tz = DEFAULT_TIMEZONE): string {
  return new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
    timeZone: tz,
  }).format(new Date(iso));
}

export function dueText(iso: string, now: Date, tz = DEFAULT_TIMEZONE): string {
  const at = new Date(iso);
  const atKey = dayKey(at, tz);
  const nowKey = dayKey(now, tz);
  const days = diffDayKeys(atKey, nowKey);
  const parts = timePartsInZone(at, tz);
  const time = parts.hour === 23 && parts.minute === 59 ? "" : ` ${clock(iso, tz)}`;
  if (days === 0) return `Today${time}`;
  if (days === 1) return `Tomorrow${time}`;
  if (days === -1) return `Yesterday${time}`;
  if (days > 1 && days < 7) return `${formatDayKey(atKey, { weekday: "long" }, tz)}${time}`;
  return `${formatDayKey(atKey, { month: "short", day: "numeric" }, tz)}${time}`;
}

/** For a datetime-local field, rendered in ``tz`` (America/Toronto). */
export function toField(iso: string | null | undefined, tz = DEFAULT_TIMEZONE): string {
  if (!iso) return "";
  const p = timePartsInZone(new Date(iso), tz);
  return `${p.year}-${two(p.month)}-${two(p.day)}T${two(p.hour)}:${two(p.minute)}`;
}

/** Parse a datetime-local string ("YYYY-MM-DDTHH:MM") in ``tz`` to UTC ISO. */
export function fromField(value: string, tz = DEFAULT_TIMEZONE): string {
  const [datePart, timePart = "23:59"] = value.split("T");
  const [hStr, mStr] = timePart.split(":");
  return zonedDateTimeToIso(datePart, Number(hStr) || 0, Number(mStr) || 0, tz);
}

/** Move a task deadline to ``targetKey`` keeping its local wall-clock time in ``tz`` (or 23:59). */
export function moveDeadlineToDay(
  existingIso: string | null | undefined,
  targetKey: string,
  tz = DEFAULT_TIMEZONE,
): string {
  if (!existingIso) return zonedDateTimeToIso(targetKey, 23, 59, tz);
  const p = timePartsInZone(new Date(existingIso), tz);
  return zonedDateTimeToIso(targetKey, p.hour, p.minute, tz);
}

/** Move a calendar event to ``targetKey`` keeping its local start time and exact duration. */
export function moveEventToDay(
  event: Pick<CalendarEvent, "start_time" | "end_time">,
  targetKey: string,
  tz = DEFAULT_TIMEZONE,
): { start_time: string; end_time: string } {
  const durationMs = Math.max(
    15 * 60_000,
    new Date(event.end_time).getTime() - new Date(event.start_time).getTime(),
  );
  const startParts = timePartsInZone(new Date(event.start_time), tz);
  const newStartIso = zonedDateTimeToIso(targetKey, startParts.hour, startParts.minute, tz);
  const newEndIso = new Date(new Date(newStartIso).getTime() + durationMs).toISOString();
  return { start_time: newStartIso, end_time: newEndIso };
}

// -- One-truth task, event, job, school, project & analytics rules ------------

export const isOpen = (task: Task) => task.status !== "done" && task.status !== "cancelled";

export const isDueOn = (task: Task, key: string, tz = DEFAULT_TIMEZONE) =>
  !!task.deadline && dayKey(new Date(task.deadline), tz) === key;

export const isOverdueBeforeDay = (task: Task, key: string, tz = DEFAULT_TIMEZONE) =>
  isOpen(task) && !!task.deadline && dayKey(new Date(task.deadline), tz) < key;

export const isOverdue = (task: Task, now: Date) =>
  isOpen(task) && !!task.deadline && new Date(task.deadline) < now;

const WEIGHT: Record<Task["priority"], number> = { urgent: 0, high: 1, medium: 2, low: 3 };

/** What to look at first: the earliest deadline, then what matters most. */
export function inOrder(tasks: Task[]): Task[] {
  return tasks
    .filter(isOpen)
    .sort(
      (a, b) =>
        (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999") ||
        WEIGHT[a.priority] - WEIGHT[b.priority],
    );
}

export interface DayTaskCounts {
  done: number;
  dueToday: number;
  overdue: number;
  left: number;
  total: number;
}

/**
 * Single source of truth for a day's task counts (matches backend planner_service.day_task_counts):
 * - done: completed on ``dayKeyStr`` in ``tz``
 * - dueToday: open and due on ``dayKeyStr``
 * - overdue: open and due strictly before ``dayKeyStr``
 * - left: overdue + dueToday
 * - total: done + left
 */
export function taskCountsForDay(
  tasks: Task[],
  dayKeyStr: string,
  tz = DEFAULT_TIMEZONE,
): DayTaskCounts {
  let done = 0;
  let dueToday = 0;
  let overdue = 0;
  for (const task of tasks) {
    if (task.status === "done" && task.completed_at) {
      if (dayKey(new Date(task.completed_at), tz) === dayKeyStr) done += 1;
    } else if (isOpen(task) && task.deadline) {
      const dKey = dayKey(new Date(task.deadline), tz);
      if (dKey < dayKeyStr) overdue += 1;
      else if (dKey === dayKeyStr) dueToday += 1;
    }
  }
  const left = overdue + dueToday;
  return { done, dueToday, overdue, left, total: done + left };
}

/** How today is going: what was finished today, against that and what is still due or overdue. */
export function progressOf(
  tasks: Task[],
  now: Date,
  tz = DEFAULT_TIMEZONE,
): DayTaskCounts {
  return taskCountsForDay(tasks, dayKey(now, tz), tz);
}

export interface WeekTaskSummary {
  keys: string[];
  dueByDay: number[];
  doneByDay: number[];
  dueThisWeek: number;
  doneThisWeek: number;
  overdueBeforeWeek: number;
  overdueBeforeSelected: number;
}

/** Single source of truth for the Week matrix and Week view summary counts. */
export function weekTaskSummary(
  tasks: Task[],
  anchor: Date,
  offset = 0,
  tz = DEFAULT_TIMEZONE,
): WeekTaskSummary {
  const keys = weekKeysOf(anchor, offset, tz);
  const selectedKey = dayKey(anchor, tz);
  const firstKey = keys[0];
  const dueByDay = keys.map(
    (key) => tasks.filter((task) => isOpen(task) && isDueOn(task, key, tz)).length,
  );
  const doneByDay = keys.map(
    (key) =>
      tasks.filter(
        (task) =>
          task.status === "done" &&
          !!task.completed_at &&
          dayKey(new Date(task.completed_at), tz) === key,
      ).length,
  );
  const overdueBeforeWeek = tasks.filter((task) => isOverdueBeforeDay(task, firstKey, tz)).length;
  const overdueBeforeSelected = tasks.filter((task) =>
    isOverdueBeforeDay(task, selectedKey, tz),
  ).length;
  return {
    keys,
    dueByDay,
    doneByDay,
    dueThisWeek: dueByDay.reduce((a, b) => a + b, 0),
    doneThisWeek: doneByDay.reduce((a, b) => a + b, 0),
    overdueBeforeWeek,
    overdueBeforeSelected,
  };
}

export function eventsOn(
  events: CalendarEvent[],
  key: string,
  tz = DEFAULT_TIMEZONE,
): CalendarEvent[] {
  return events
    .filter((event) => dayKey(new Date(event.start_time), tz) === key)
    .sort((a, b) => a.start_time.localeCompare(b.start_time));
}

export function habitLogOn(habit: PlannerHabit, key: string): PlannerHabitLog | undefined {
  return habit.logs?.find((entry) => entry.log_date === key);
}

export function routineDoneOn(routine: PlannerRoutine, key: string): boolean {
  return routine.logs?.some((entry) => entry.log_date === key && entry.completed) ?? false;
}

/** Draft/approved plans live in jobs with state="needs_you" before starting; they are NOT active work. */
export function isUnstartedPlanJob(job: Job): boolean {
  if (job.kind !== "plan") return false;
  const contract = job.contract as Record<string, unknown> | undefined;
  return !contract?.started && !contract?.making;
}

export function activeAgentJobs(jobs: Job[]): Job[] {
  return jobs.filter(
    (job) =>
      !isUnstartedPlanJob(job) &&
      ["running", "queued", "needs_you", "paused", "interrupted"].includes(job.state),
  );
}

export function deliveredAgentJobs(jobs: Job[]): Job[] {
  return jobs.filter((job) => !isUnstartedPlanJob(job) && job.state === "done");
}

export function isSchoolTask(task: Task, courses: PlannerCourse[]): boolean {
  const cat = (task.category ?? "").toLowerCase();
  return (
    cat === "school" ||
    cat === "study" ||
    cat === "university" ||
    courses.some((c) => task.title.toUpperCase().includes(c.code.toUpperCase()))
  );
}

export function isGmiProject(project: Pick<Project, "name" | "description" | "technology_stack">): boolean {
  return (
    /gmi/i.test(project.name) ||
    /gmi/i.test(project.description) ||
    project.technology_stack.some((s) => /gmi/i.test(s))
  );
}

/**
 * Recompute daily summaries directly from live PlannerData so mutating a task, habit,
 * routine, or study session updates Analytics immediately without waiting for a reload.
 */
export function liveDaySummaries(data: PlannerData, tz = DEFAULT_TIMEZONE): PlannerDaySummary[] {
  const baseDays = data.state.days;
  const tasksByDay = new Map<string, number>();
  for (const task of data.tasks) {
    if (task.status === "done" && task.completed_at) {
      const k = dayKey(new Date(task.completed_at), tz);
      tasksByDay.set(k, (tasksByDay.get(k) ?? 0) + 1);
    }
  }
  const studyByDay = new Map<string, number>();
  for (const session of data.state.study_sessions) {
    studyByDay.set(
      session.session_date,
      (studyByDay.get(session.session_date) ?? 0) + session.duration_minutes,
    );
  }
  const habitsTotal = data.state.habits.length;
  const routinesTotal = data.state.routines.length;
  return baseDays.map((entry) => {
    const k = entry.day;
    const habitsDone = data.state.habits.filter((h) => habitLogOn(h, k)?.completed).length;
    const routinesDone = data.state.routines.filter((r) => routineDoneOn(r, k)).length;
    return {
      day: k,
      tasks_done: tasksByDay.get(k) ?? 0,
      habits_done: habitsDone,
      habits_total: habitsTotal,
      routines_done: routinesDone,
      routines_total: routinesTotal,
      study_minutes: studyByDay.get(k) ?? 0,
    };
  });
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

export interface AnalyticsHistoryStatus {
  ready: boolean;
  activeDays: number;
  minDays: number;
  tasksDone: number;
  habitLogs: number;
  routineLogs: number;
  studyMinutes: number;
}

/** Require at least 3 distinct active days before rendering trend/balance charts. */
export function analyticsHistoryStatus(
  days: PlannerDaySummary[],
  minDays = 3,
): AnalyticsHistoryStatus {
  let activeDays = 0;
  let tasksDone = 0;
  let habitLogs = 0;
  let routineLogs = 0;
  let studyMinutes = 0;
  for (const d of days) {
    tasksDone += d.tasks_done;
    habitLogs += d.habits_done;
    routineLogs += d.routines_done;
    studyMinutes += d.study_minutes;
    if (d.tasks_done > 0 || d.habits_done > 0 || d.routines_done > 0 || d.study_minutes > 0) {
      activeDays += 1;
    }
  }
  return {
    ready: activeDays >= minDays,
    activeDays,
    minDays,
    tasksDone,
    habitLogs,
    routineLogs,
    studyMinutes,
  };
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
  if (previous === 0)
    return { trend: `+${formatValue ? formatValue(current) : current}${unit}`, status: "up" };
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

/** Build the 3 real data-driven analytics cards for the Statistical Balance deck. */
export function buildAnalyticCards(
  days: PlannerDaySummary[],
  tz = DEFAULT_TIMEZONE,
): AnalyticBalanceCard[] {
  const recent = days.slice(-7);
  const prev = days.slice(-14, -7);
  const periods = recent.map((entry) =>
    formatDayKey(entry.day, { weekday: "short" }, tz).toUpperCase(),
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

  // 2. Tasks finished
  const tasksNow = recent.reduce((acc, d) => acc + d.tasks_done, 0);
  const tasksPrev = prev.reduce((acc, d) => acc + d.tasks_done, 0);
  const tasksAvg = tasksNow / Math.max(1, recent.length);
  const tasksMax = Math.max(1, ...recent.map((d) => d.tasks_done));
  const tasksBalance = recent.map((d) => {
    const diff = d.tasks_done - tasksAvg;
    const level =
      d.tasks_done === 0 && tasksNow === 0
        ? 0
        : toLevel(diff, Math.max(1, tasksMax - tasksAvg));
    return { level, number: `${d.tasks_done}` };
  });

  // 3. Study & focus hours
  const studyNow = recent.reduce((acc, d) => acc + d.study_minutes, 0);
  const studyPrev = prev.reduce((acc, d) => acc + d.study_minutes, 0);
  const studyHours = (studyNow / 60).toFixed(1);
  const studyAvg = studyNow / Math.max(1, recent.length);
  const studyMax = Math.max(30, ...recent.map((d) => d.study_minutes));
  const studyBalance = recent.map((d) => {
    const diff = d.study_minutes - studyAvg;
    const level =
      d.study_minutes === 0 && studyNow === 0
        ? 0
        : toLevel(diff, Math.max(30, studyMax - studyAvg));
    return {
      level,
      number:
        d.study_minutes >= 60
          ? `${(d.study_minutes / 60).toFixed(1)}h`
          : `${d.study_minutes}m`,
    };
  });

  return [
    {
      id: "consistency",
      label: "Habits & Routines",
      value: String(consNow),
      suffix: "%",
      ...consTrend,
      comparison: "vs prior 7d",
      balanceTitle: "DAILY ADHERENCE",
      periods,
      balanceItems: consBalance,
    },
    {
      id: "tasks",
      label: "Tasks Done",
      value: String(tasksNow),
      ...trendOf(tasksNow, tasksPrev),
      comparison: "vs prior 7d",
      balanceTitle: "TASKS COMPLETED",
      periods,
      balanceItems: tasksBalance,
    },
    {
      id: "study",
      label: "Study Time",
      value: studyHours,
      suffix: "h",
      ...trendOf(studyNow, studyPrev, "h", (mins) => (mins / 60).toFixed(1)),
      comparison: "vs prior 7d",
      balanceTitle: "STUDY FOCUS",
      periods,
      balanceItems: studyBalance,
    },
  ];
}
