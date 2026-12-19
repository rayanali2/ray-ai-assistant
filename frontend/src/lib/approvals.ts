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

/** What is being asked for, and every value it would run with. */
export function describeRequest(tool: string, payload: Record<string, unknown>): { title: string; details: [string, string][] } {
  const details = Object.entries(payload)
    .filter(([, value]) => value !== null && value !== "")
    .map(([name, value]): [string, string] => [words(name), typeof value === "string" ? value : JSON.stringify(value)]);
  if (tool === "providers.change_project") {
    const who = PROVIDER[String(payload.provider)] ?? String(payload.provider ?? "a coding agent");
    return {
      title: `Let ${who} change ${String(payload.project)} on a new branch?`,
      details: details.filter(([name]) => name === "Task"),
    };
  }
  return { title: `${words(tool)}?`, details };
}

/** What an approved action did. For a project that is the provider's own report. */
export function describeOutcome(response: unknown): string {
  const { message, invocation } = (response ?? {}) as {
    message?: string;
    invocation?: { result?: { answer?: string; branch?: string; folder?: string } | null };
  };
  const result = invocation?.result;
  if (!result?.answer) return message ?? "Done.";
  const where = result.branch
    ? `The change is on branch \`${result.branch}\` in \`${result.folder}\`. Nothing is committed or merged.`
    : "No files were changed.";
  return `${result.answer}\n\n${where}`;
}
