const PROVIDER: Record<string, string> = {
  claude_cli: "Claude",
  codex_cli: "ChatGPT",
  grok_cli: "Grok",
  devin_cli: "Devin",
  antigravity_cli: "Antigravity",
};

function words(name: string): string {
  const text = name.replace(/[._]/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "tasks.create" is "Create task", "content.create_idea" is "Create idea". */
function action(tool: string): string {
  const [area = "", verb = ""] = tool.replace("calendar.", "events.").split(".");
  if (verb === "") return words(tool);
  return verb.includes("_") ? words(verb) : `${words(verb)} ${area.replace(/s$/, "")}`;
}

/** A timestamp as the person would say it, in their own time zone. */
function readable(value: unknown): string {
  if (typeof value !== "string") return JSON.stringify(value);
  if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(value) || Number.isNaN(Date.parse(value))) return value;
  return new Date(value).toLocaleString("en-CA", { weekday: "long", month: "long", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" });
}

/** The database returns the values in no useful order. */
const FIRST = ["title", "task_id", "project", "start_time", "end_time"];
function place(name: string): number {
  const index = FIRST.indexOf(name);
  return index < 0 ? FIRST.length : index;
}

export function labelOf(provider: unknown): string {
  const name = String(provider ?? "");
  const second = /^claude_(\w+)_cli$/.exec(name)?.[1];
  return PROVIDER[name] ?? (second ? `Claude (${words(second)})` : name || "a coding agent");
}

/** A list as lines, so a plan or a set of checks can be read and not decoded. */
function plain(value: unknown): string {
  if (Array.isArray(value) && value.every((item) => typeof item === "string")) return value.join("\n");
  return readable(value);
}

/** Who would work, on what and how hard, from the route that will be followed. */
function worker(payload: Record<string, unknown>): string {
  const route = (payload.route ?? {}) as { model?: string; effort?: string; budget?: string; reason?: string };
  const how = [route.model, route.effort && `${route.effort} effort`, route.budget].filter(Boolean).join(", ");
  return [`${labelOf(payload.provider)}${how ? ` (${how})` : ""}.`, route.reason].filter(Boolean).join(" ");
}

const TITLES: Record<string, ((payload: Record<string, unknown>) => string) | undefined> = {
  "providers.change_project": (p) => `Let ${labelOf(p.provider)} change ${String(p.project)} on a new branch?`,
  "ray.repair": (p) => `Let ${labelOf(p.provider)} work on Ray in a separate copy?`,
  "ray.activate": (p) => `Restart Ray on “${String(p.title)}”?`,
  "ray.rollback": () => "Return Ray to the version before?",
  "plans.start": (p) => `Start “${String(p.title)}”?`,
  "engineering.delegate": (p) => `Give ${p.to === "codevisor" ? "Codevisor" : "FirstMate"} this work in ${String(p.project)}?`,
  "engineering.start_firstmate": () => "Start FirstMate in the background?",
  "night.add": (p) => `Let this run unattended in ${String(p.project)}?`,
  "night.run": (p) => `Start “${String(p.title)}” now, unattended?`,
  "email.draft": (p) => `Save a draft to ${String(p.to)} in Gmail? It will not be sent.`,
  "mac.look": (p) => `Read the window of ${String(p.app)}?`,
  "mac.act": (p) => (p.action === "open" ? `Open ${String(p.app)}?` : `${words(String(p.action))} in ${String(p.app)}?`),
  "browser.act": (p) => `${words(String(p.action))} “${String(p.label ?? p.target)}” on the open page?`,
  "instinct.handoff": (p) => `Open a message to Instinct about ${String(p.role)} at ${String(p.company)}? You send it.`,
};
/** Shown another way, or an id that means nothing to a person. */
const ELSEWHERE = new Set(["route", "provider", "workspace_id", "project", "plan", "job", "to", "base", "version"]);

/** What is being asked for, and every value it would run with. */
export function describeRequest(tool: string, payload: Record<string, unknown>, names: Record<string, string> = {}): { title: string; details: [string, string][] } {
  const title = TITLES[tool];
  const details = Object.entries(payload)
    .filter(([name, value]) => value !== null && value !== "" && !(Array.isArray(value) && value.length === 0) && !(title && ELSEWHERE.has(name)))
    .sort(([a], [b]) => place(a) - place(b))
    .map(([name, value]): [string, string] => [words(name.replace(/_id$/, "")), names[name] ?? (title ? plain(value) : readable(value))]);
  if (title && payload.route) details.push(["By", worker(payload)]);
  return { title: title ? title(payload) : `${action(tool)}?`, details };
}

/** What an approved action did. Work that goes on is said to go on, not to be done. */
export function describeOutcome(response: unknown): string {
  const { message, invocation } = (response ?? {}) as {
    message?: string;
    invocation?: { result?: { job?: string; title?: string; state?: string; restarting?: boolean; say?: string } | null };
  };
  const result = invocation?.result;
  // A tool can say plainly what happened. "That's done" would be wrong for a message that is only prepared.
  if (typeof result?.say === "string" && result.say) return result.say;
  if (result?.restarting) return "Ray is restarting. This window comes back by itself when it is ready.";
  if (result?.job && result.state === "running") return `Started “${result.title}”. It goes on in the background. Ask how it is going, or open Workflows.`;
  return message ?? "That's done.";
}
