"use client";

import { useState, type CSSProperties } from "react";

import { compact, weekOverWeek, type Usage } from "@/lib/providers";
import { cn } from "@/lib/utils";

/*
 * Adapted from the analytic card dashboard. Its dot matrix, the metrics you switch
 * between and the wave on a changing number are kept. The sample metrics and the cards
 * are gone: every figure is summed from requests Ray actually made.
 */

const ROWS = 8;

type Metric = "tokens" | "calls";

function WaveText({ text }: { text: string }) {
  return (
    <span className="wave" key={text} aria-label={text} role="text">
      {[...text].map((character, index) => (
        <span key={index} aria-hidden="true" style={{ "--i": index } as CSSProperties}>{character}</span>
      ))}
    </span>
  );
}

/** Any use at all lights one dot, so a quiet day is not mistaken for an empty one. */
export function dotLevel(value: number, highest: number): number {
  if (value <= 0 || highest <= 0) return 0;
  return Math.max(1, Math.round((value / highest) * ROWS));
}

export function CardDashboardAnalytic({ usage, labels, className }: {
  /** Fourteen days: the last seven are shown and the rest are what they compare with. */
  usage: Usage;
  labels: Record<string, string>;
  className?: string;
}) {
  const [metric, setMetric] = useState<Metric>("tokens");
  const [only, setOnly] = useState<string | null>(null);
  const [hovered, setHovered] = useState<number | null>(null);

  const total = (counts: Record<string, number>) =>
    only !== null ? counts[only] ?? 0 : Object.values(counts).reduce((sum, value) => sum + value, 0);
  const series = (kind: Metric) => usage.days.map((day) => total(day[kind]));
  const sum = (values: number[]) => values.slice(-7).reduce((a, b) => a + b, 0);

  const values = series(metric).slice(-7);
  const highest = Math.max(...values);
  const week = usage.days.slice(-7);
  const change = weekOverWeek(series(metric));
  const used = usage.providers.filter((provider) => provider.calls > 0);
  const focus = hovered ?? values.length - 1;
  const name = (day: string, format: Intl.DateTimeFormatOptions) =>
    new Date(`${day}T12:00:00`).toLocaleDateString(undefined, format);

  return (
    <div className={cn("analytic", className)}>
      <div className="analytic-metrics" role="group" aria-label="What to count">
        {(["tokens", "calls"] as const).map((kind) => (
          <button key={kind} type="button" aria-pressed={metric === kind} onClick={() => setMetric(kind)}>
            <strong><WaveText text={compact(sum(series(kind)))} /></strong>
            {kind === "tokens" ? "tokens" : "requests"}
          </button>
        ))}
      </div>

      <div className="analytic-matrix" role="img"
        aria-label={`${metric === "tokens" ? "Tokens" : "Requests"} per day: ${week.map((day, i) => `${name(day.day, { weekday: "long" })} ${values[i]}`).join(", ")}`}
        onMouseLeave={() => setHovered(null)}>
        {week.map((day, column) => {
          const level = dotLevel(values[column], highest);
          return (
            <div key={day.day} className="analytic-day" data-focus={focus === column || undefined} onMouseEnter={() => setHovered(column)}>
              {Array.from({ length: ROWS }, (_, row) => (
                <i key={row} data-on={ROWS - row <= level || undefined} style={{ "--i": ROWS - row + column } as CSSProperties} />
              ))}
              <span>{name(day.day, { weekday: "narrow" })}</span>
            </div>
          );
        })}
      </div>
      <p className="analytic-caption">
        {week[focus] && <span><b>{values[focus].toLocaleString()}</b> {metric === "tokens" ? "tokens" : "requests"} on {name(week[focus].day, { weekday: "long", month: "short", day: "numeric" })}</span>}
        {change !== null && <span>{change >= 0 ? "Up" : "Down"} {Math.abs(change)}% on the week before</span>}
      </p>

      {used.length > 0 && (
        <table className="analytic-table">
          <thead><tr><th scope="col">Last 14 days</th><th scope="col">Requests</th><th scope="col">Tokens</th><th scope="col">Reused</th></tr></thead>
          <tbody>
            {used.map((provider) => {
              const tokens = provider.input_tokens + provider.output_tokens;
              const counted = tokens > 0;
              return (
                <tr key={provider.provider} data-selected={only === provider.provider || undefined}>
                  <th scope="row">
                    <button type="button" aria-pressed={only === provider.provider} onClick={() => setOnly(only === provider.provider ? null : provider.provider)}>
                      {labels[provider.provider] ?? provider.label}
                    </button>
                  </th>
                  <td>{provider.calls}{provider.failed > 0 && <small> {provider.failed} failed</small>}</td>
                  <td>{counted ? compact(tokens) : <small>{provider.calls > provider.failed ? "not reported" : "–"}</small>}</td>
                  <td>{counted && provider.input_tokens > 0 ? `${Math.round((provider.cached_tokens / provider.input_tokens) * 100)}%` : <small>–</small>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
