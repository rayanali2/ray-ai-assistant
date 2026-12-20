"use client";

import { useState, type CSSProperties } from "react";

import { dayKey, isDueOn, isOpen, weekOf } from "@/lib/planner";
import type { Task } from "@/lib/tasks";

/*
 * From the same analytics card as Ray's usage view: its dot matrix, the metrics you switch
 * between and the wave on a changing number. One dot is one task.
 */

const ROWS = 6;
const METRICS = { due: "still due", done: "finished" } as const;
type Metric = keyof typeof METRICS;

export function WeekMatrix({ tasks, now }: { tasks: Task[]; now: Date }) {
  const [metric, setMetric] = useState<Metric>("due");
  const week = weekOf(now);
  const count = (kind: Metric) => week.map((day) => {
    const key = dayKey(day);
    return tasks.filter((task) => kind === "due"
      ? isOpen(task) && isDueOn(task, key)
      : task.status === "done" && !!task.completed_at && dayKey(new Date(task.completed_at)) === key).length;
  });
  const values = count(metric);
  const sum = (kind: Metric) => String(count(kind).reduce((a, b) => a + b, 0));

  return (
    <div className="pl-matrix-card">
      <div className="pl-metrics" role="group" aria-label="What to count">
        {(Object.keys(METRICS) as Metric[]).map((kind) => (
          <button key={kind} type="button" aria-pressed={metric === kind} onClick={() => setMetric(kind)}>
            <strong key={sum(kind)} className="wave">
              {[...sum(kind)].map((digit, i) => <span key={i} style={{ "--i": i } as CSSProperties}>{digit}</span>)}
            </strong>
            {METRICS[kind]}
          </button>
        ))}
      </div>
      <div className="pl-matrix" role="img" aria-label={week.map((day, i) => `${day.toLocaleDateString(undefined, { weekday: "long" })} ${values[i]} ${METRICS[metric]}`).join(", ")}>
        {week.map((day, column) => (
          <div key={dayKey(day)} data-today={dayKey(day) === dayKey(now) || undefined}>
            <small>{values[column] > ROWS ? values[column] : ""}</small>
            {Array.from({ length: ROWS }, (_, row) => (
              <i key={`${metric}${row}`} data-on={ROWS - row <= values[column] || undefined} style={{ "--i": ROWS - row + column } as CSSProperties} />
            ))}
            <span>{day.toLocaleDateString(undefined, { weekday: "narrow" })}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
