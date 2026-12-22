import type { Job } from "@/lib/api";
import { labelOf } from "@/lib/approvals";

/** Worked out by the server from what was really seen, so "Working" always means a worker runs. */
const STAGES: Record<NonNullable<Job["stage"]>, string> = {
  draft: "Not started",
  approved: "Approved, not started",
  queued: "Waiting to start",
  submitted: "Sent, not read yet",
  acknowledged: "Read, no worker yet",
  working: "Working",
  waiting: "Needs you",
  paused: "Paused",
  interrupted: "Interrupted",
  done: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function isMoving(job: Job): boolean {
  return job.state === "running" || job.state === "queued";
}

/** Only what Ray itself measured: the branch, the checks it ran, and the files git lists. */
export function describeJob(job: Job): { state: string; standing: string; facts: string; checks: string[]; files: string[] } {
  const evidence = job.evidence as {
    files?: string[];
    checks?: { name?: string; command?: string; ok?: boolean; outcome?: string }[];
  };
  const by = job.route.provider ? labelOf(job.route.provider) : job.external_system === "firstmate" ? "FirstMate" : job.external_system === "codevisor" ? "Codevisor" : "";
  const effort = job.route.effort ? `${String(job.route.effort)} effort` : "";
  return {
    state: STAGES[job.stage ?? "queued"],
    standing: job.standing || job.activity,
    facts: [by, String(job.route.model ?? ""), effort, job.branch && `branch ${job.branch}`].filter(Boolean).join(", "),
    checks: (evidence.checks ?? []).map((check) => `${check.name ?? check.command}: ${check.ok ?? check.outcome === "passed" ? "passed" : "failed"}`),
    files: evidence.files ?? [],
  };
}
