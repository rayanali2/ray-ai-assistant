"use client";

import { useState, type CSSProperties } from "react";

import {
  dayKey,
  DEFAULT_TIMEZONE,
  formatDayKey,
  weekTaskSummary,
} from "@/lib/planner";
import type { Task } from "@/lib/tasks";

/*
 * Dot-matrix week summary. One dot is one task on that day of the week.
 * Uses the same weekTaskSummary helper as WeekView and TodayView so counts never disagree.
 */

const ROWS = 6;
const METRICS = { due: "due this week", done: "finished" } as const;
type Metric = keyof typeof METRICS;

export function WeekMatrix({
  tasks,
  now,
  tz = DEFAULT_TIMEZONE,
}: {
  tasks: Task[];
  now: Date;
  tz?: string;
}) {
  const [metric, setMetric] = useState<Metric>("due");
  const summary = weekTaskSummary(tasks, now, 0, tz);
  const selectedKey = dayKey(now, tz);
  const values = metric === "due" ? summary.dueByDay : summary.doneByDay;
  const totals: Record<Metric, string> = {
    due: String(summary.dueThisWeek),
    done: String(summary.doneThisWeek),
  };

  return (
    <div className="pl-matrix-card">
      <div className="pl-matrix-top">
        <div className="pl-metrics" role="group" aria-label="This week counts">
          {(Object.keys(METRICS) as Metric[]).map((kind) => (
            <button
              key={kind}
              type="button"
              aria-pressed={metric === kind}
              onClick={() => setMetric(kind)}
            >
              <strong key={totals[kind]} className="wave">
                {[...totals[kind]].map((digit, i) => (
                  <span key={i} style={{ "--i": i } as CSSProperties}>
                    {digit}
                  </span>
                ))}
              </strong>
              {METRICS[kind]}
            </button>
          ))}
        </div>
        {summary.overdueBeforeWeek > 0 && (
          <span className="pl-late-pill" title="Open tasks with deadlines before Monday">
            +{summary.overdueBeforeWeek} earlier overdue
          </span>
        )}
      </div>
      <div
        className="pl-matrix"
        role="img"
        aria-label={summary.keys
          .map(
            (key, i) =>
              `${formatDayKey(key, { weekday: "long" }, tz)} ${values[i]} ${METRICS[metric]}`,
          )
          .join(", ")}
      >
        {summary.keys.map((key, column) => (
          <div key={key} data-today={key === selectedKey || undefined}>
            <small>{values[column] > ROWS ? values[column] : ""}</small>
            {Array.from({ length: ROWS }, (_, row) => (
              <i
                key={`${metric}${row}`}
                data-on={ROWS - row <= values[column] || undefined}
                style={{ "--i": ROWS - row + column } as CSSProperties}
              />
            ))}
            <span>{formatDayKey(key, { weekday: "narrow" }, tz)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
