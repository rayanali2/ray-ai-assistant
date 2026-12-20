"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import type { Job } from "@/lib/api";
import { describeJob, isMoving } from "@/lib/jobs";

/** Work that goes on in the background, with what it really produced. */
export function JobsView({ jobs: initial }: { jobs: Job[] }) {
  const [jobs, setJobs] = useState(initial);
  const [acting, setActing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const response = await fetch("/api/jobs", { cache: "no-store" }).catch(() => null);
    if (response?.ok) setJobs((await response.json()) as Job[]);
  }, []);

  const moving = jobs.some(isMoving);
  useEffect(() => {
    if (!moving) return;
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, 5_000);
    return () => clearInterval(timer);
  }, [moving, refresh]);

  async function act(job: Job, action: string) {
    setActing(job.id);
    setError(null);
    const response = await fetch(`/api/jobs/${job.id}/${action}`, { method: "POST" }).catch(() => null);
    if (!response?.ok) {
      const problem = (await response?.json().catch(() => null)) as { detail?: string } | null;
      setError(problem?.detail ?? "Ray did not answer.");
    }
    await refresh();
    setActing(null);
  }

  if (jobs.length === 0) return null;
  return (
    <section className="mb-8 max-w-3xl" aria-labelledby="work-heading">
      <h2 id="work-heading" className="mb-3 text-base font-semibold text-hud-text">Background work</h2>
      {error !== null && <p role="alert" className="note-error">{error}</p>}
      <ul className="divide-y divide-hud-border">
        {jobs.map((job) => {
          const { state, facts, checks, files } = describeJob(job);
          return (
            <li key={job.id} className="py-4">
              <div className="flex flex-wrap items-baseline justify-between gap-x-4">
                <h3 className="font-medium text-hud-text">{job.title}</h3>
                <span className="text-sm text-hud-muted">{state}</span>
              </div>
              <p className="mt-1 text-sm text-hud-text">{job.activity}</p>
              {facts !== "" && <p className="mt-1 text-sm text-hud-muted">{facts}</p>}
              {(job.result !== "" || files.length > 0 || checks.length > 0) && (
                <details className="mt-2 text-sm">
                  <summary className="cursor-pointer text-hud-accent">What it did</summary>
                  {job.result !== "" && <p className="mt-2 whitespace-pre-wrap text-hud-text">{job.result}</p>}
                  {checks.length > 0 && <ul className="mt-2 text-hud-muted">{checks.map((line) => <li key={line}>{line}</li>)}</ul>}
                  {files.length > 0 && <ul className="mt-2 font-mono text-xs text-hud-muted">{files.map((file) => <li key={file}>{file}</li>)}</ul>}
                </details>
              )}
              <div className="mt-2 flex gap-4">
                {job.actions?.map((action) => (
                  <button key={action} type="button" className="text-button" disabled={acting === job.id} onClick={() => void act(job, action)}>
                    {action.charAt(0).toUpperCase() + action.slice(1)}
                  </button>
                ))}
                {job.kind === "plan" && <Link className="text-button" href={`/planner?plan=${job.id}`}>Open plan</Link>}
                {job.conversation_id && <Link className="text-button" href={`/?conversation=${job.conversation_id}`}>Open conversation</Link>}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
