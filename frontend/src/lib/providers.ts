import type { components } from "@/lib/api-types";
import type { ProviderActivity } from "@/hooks/use-chat";

type Schemas = components["schemas"];
export type Provider = Schemas["ProviderRead"];
export type Limit = Schemas["LimitRead"];
export type Usage = Schemas["UsageRead"];

/**
 * The allowance that will run out first. A window that has already reset says nothing
 * about what is left now, so it does not count.
 */
export function tightest(limits: Limit[]): Limit | null {
  return limits
    .filter((limit) => !limit.expired)
    .reduce<Limit | null>((worst, limit) => (worst === null || limit.used_percent > worst.used_percent ? limit : worst), null);
}

export function remaining(limit: Limit): number {
  return Math.max(0, Math.round(100 - limit.used_percent));
}

/** "6:50 AM" today, "Wed 2:01 PM" this week, "Jan 4" after that. */
export function resetTime(iso: string, now = new Date(), locale?: string): string {
  const at = new Date(iso);
  const time = at.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
  if (at.toDateString() === now.toDateString()) return time;
  const days = (at.getTime() - now.getTime()) / 86_400_000;
  return days < 7
    ? `${at.toLocaleDateString(locale, { weekday: "short" })} ${time}`
    : at.toLocaleDateString(locale, { month: "short", day: "numeric" });
}

export const STATE_TEXT: Record<Provider["state"], string> = {
  connected: "Connected",
  failing: "Last request failed",
  untested: "Signed in, not tested yet",
  not_set_up: "Not set up",
};

export function compact(value: number): string {
  if (value < 1000) return String(value);
  if (value < 999_500) return `${(value / 1000).toFixed(value < 9950 ? 1 : 0)}K`;
  return `${(value / 1_000_000).toFixed(1)}M`;
}

function list(names: string[]): string {
  if (names.length < 2) return names[0] ?? "";
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** One line on what is happening, made only from events the backend really sent. */
export function describeActivity(
  activity: Record<string, ProviderActivity>,
  tool: string | null,
): string {
  const entries = Object.values(activity);
  const busy = entries.filter((entry) => entry.phase === "started" || entry.phase === "answering");
  const asked = busy.filter((entry) => entry.purpose === "delegate").map((entry) => entry.label);
  if (asked.length > 0) {
    if (tool === "providers.review_project") return `${list(asked)} is reading the project`;
    return `Asking ${list(asked)}`;
  }
  if (tool !== null && !tool.startsWith("providers.")) return toolText(tool);
  const failed = entries.find((entry) => entry.phase === "failed");
  const next = busy.find((entry) => entry.purpose === "agent");
  if (failed && next) return `${failed.label} could not answer. Trying ${next.label}`;
  if (next) return `${next.label} is thinking`;
  return "Thinking";
}

const TOOL_AREA: Record<string, string> = {
  tasks: "your tasks",
  calendar: "your calendar",
  memory: "what Ray remembers",
  knowledge: "your notes",
  projects: "your projects",
  github: "GitHub",
  email: "your email",
  workflows: "your workflows",
};

function toolText(tool: string): string {
  const area = TOOL_AREA[tool.split(".")[0]];
  return area ? `Checking ${area}` : `Using ${tool}`;
}

/** Seven days against the seven before them. Null when there is nothing to compare. */
export function weekOverWeek(values: number[]): number | null {
  const sum = (part: number[]) => part.reduce((total, value) => total + value, 0);
  const before = sum(values.slice(0, -7));
  if (before === 0) return null;
  return Math.round(((sum(values.slice(-7)) - before) / before) * 100);
}
