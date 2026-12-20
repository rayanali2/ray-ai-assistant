import type { Job } from "@/lib/api";
import { labelOf } from "@/lib/approvals";

const STATES: Record<Job["state"], string> = {
  queued: "Waiting to start",
  running: "Working",
  paused: "Paused",
  interrupted: "Interrupted",
  needs_you: "Needs you",
  done: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function isMoving(job: Job): boolean {
  return job.state === "running" || job.state === "queued";
}

/** Only what Ray itself measured: the branch, the checks it ran, and the files git lists. */
export function describeJob(job: Job): { state: string; facts: string; checks: string[]; files: string[] } {
  const evidence = job.evidence as {
    files?: string[];
    checks?: { name?: string; command?: string; ok?: boolean; outcome?: string }[];
  };
  const by = job.route.provider ? labelOf(job.route.provider) : job.external_system === "firstmate" ? "FirstMate" : job.external_system === "codevisor" ? "Codevisor" : "";
  const effort = job.route.effort ? `${String(job.route.effort)} effort` : "";
  return {
    state: STATES[job.state],
    facts: [by, String(job.route.model ?? ""), effort, job.branch && `branch ${job.branch}`].filter(Boolean).join(", "),
    checks: (evidence.checks ?? []).map((check) => `${check.name ?? check.command}: ${check.ok ?? check.outcome === "passed" ? "passed" : "failed"}`),
    files: evidence.files ?? [],
  };
}
