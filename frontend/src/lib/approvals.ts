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

/** What is being asked for, and every value it would run with. */
export function describeRequest(tool: string, payload: Record<string, unknown>, names: Record<string, string> = {}): { title: string; details: [string, string][] } {
  const details = Object.entries(payload)
    .filter(([, value]) => value !== null && value !== "")
    .sort(([a], [b]) => place(a) - place(b))
    .map(([name, value]): [string, string] => [words(name.replace(/_id$/, "")), names[name] ?? readable(value)]);
  if (tool === "providers.change_project") {
    const who = PROVIDER[String(payload.provider)] ?? String(payload.provider ?? "a coding agent");
    return {
      title: `Let ${who} change ${String(payload.project)} on a new branch?`,
      details: details.filter(([name]) => name === "Task"),
    };
  }
  return { title: `${action(tool)}?`, details };
}

/** What an approved action did. For a project that is the provider's own report. */
export function describeOutcome(response: unknown): string {
  const { message, invocation } = (response ?? {}) as {
    message?: string;
    invocation?: { result?: { answer?: string; branch?: string; folder?: string } | null };
  };
  const result = invocation?.result;
  if (!result?.answer) return message ?? "That's done.";
  const where = result.branch
    ? `The change is on branch \`${result.branch}\` in \`${result.folder}\`. Nothing is committed or merged.`
    : "No files were changed.";
  return `${result.answer}\n\n${where}`;
}
