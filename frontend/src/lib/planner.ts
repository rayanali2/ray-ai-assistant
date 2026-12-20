import type { components } from "@/lib/api-types";
import { listEvents, type CalendarEvent } from "@/lib/calendar";
import { listProjects, type Project } from "@/lib/projects";
import { listTasks, type Task } from "@/lib/tasks";

type Schemas = components["schemas"];
export type SavedPlan = Schemas["PlanRead"];
export type Proposal = Schemas["Proposal"];
export type Job = Schemas["JobRead"];
export type Account = Schemas["CompanionAccount"];

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, { cache: "no-store", ...init });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    throw new Error(typeof body?.detail === "string" ? body.detail : "Ray did not answer. Try again.");
  }
  return (await response.json()) as T;
}

export interface PlannerData {
  tasks: Task[];
  events: CalendarEvent[];
  projects: Project[];
  jobs: Job[];
  plans: SavedPlan[];
  accounts: Account[];
  approvals: number;
}

export async function loadPlanner(): Promise<PlannerData> {
  const [tasks, events, projects, jobs, plans, companion] = await Promise.all([
    listTasks({ include_done: true }),
    listEvents(),
    listProjects(),
    call<Job[]>("/jobs"),
    call<SavedPlan[]>("/planner/plans"),
    call<Schemas["CompanionRead"]>("/companion"),
  ]);
  return { tasks, events, projects, jobs, plans, accounts: companion.accounts, approvals: companion.approvals.length };
}

export const suggest = (text: string) =>
  call<{ proposals: Proposal[] }>("/planner/extract", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }),
  }).then((found) => found.proposals);

export const hear = (audio: Blob) =>
  call<{ text: string }>("/planner/hear", {
    method: "POST",
    headers: { "Content-Type": audio.type || "audio/webm" },
    body: audio,
  }).then((heard) => heard.text);

// -- days ---------------------------------------------------------------------

export function dayKey(date: Date): string {
  const two = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}

/** Monday to Sunday of the week this many weeks from now. */
export function weekOf(now: Date, offset = 0): Date[] {
  const monday = now.getDate() - ((now.getDay() + 6) % 7) + offset * 7;
  return Array.from({ length: 7 }, (_, day) => new Date(now.getFullYear(), now.getMonth(), monday + day));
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
