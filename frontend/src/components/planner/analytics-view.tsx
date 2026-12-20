"use client";

import { Flame } from "lucide-react";

import { Ring } from "@/components/planner/ring";
import { AnalyticBalanceDeck } from "@/components/ui/card-dashboard-analytic";
import {
  buildAnalyticCards,
  dayKey,
  dayMomentum,
  isOpen,
  isOverdue,
  weekOf,
  type PlannerData,
} from "@/lib/planner";
import { remaining, resetTime, STATE_TEXT, type Limit } from "@/lib/providers";

function Allowance({ name, limit }: { name: string; limit: Limit | null | undefined }) {
  const known = limit && !limit.expired ? limit : null;
  const left = known ? remaining(known) : null;
  return (
    <div className="pl-allowance">
      <Ring
        share={left === null ? null : left / 100}
        size={88}
        label={left === null ? `${name}: not known` : `${name}: ${left} percent left`}
      >
        <strong>{left === null ? "–" : `${left}%`}</strong>
      </Ring>
      <p>
        {name}
        <small>{known?.resets_at ? `Resets ${resetTime(known.resets_at)}` : "Not reported"}</small>
      </p>
    </div>
  );
}

export function AnalyticsView({ data, now }: { data: PlannerData; now: Date }) {
  const cards = buildAnalyticCards(data.state.days);
  const week = weekOf(now).map(dayKey);
  const finishedWeek = data.tasks.filter(
    (task) => task.status === "done" && task.completed_at && week.includes(dayKey(new Date(task.completed_at))),
  );
  const open = data.tasks.filter(isOpen);
  const late = open.filter((task) => isOverdue(task, now)).length;

  const doneByCat = {
    school: data.tasks.filter((t) => t.status === "done" && (t.category ?? "").toLowerCase() === "school").length,
    gmi: data.tasks.filter(
      (t) => t.status === "done" && ((t.category ?? "").toLowerCase() === "gmi" || t.project_id !== null),
    ).length,
    personal: data.tasks.filter(
      (t) =>
        t.status === "done" &&
        (t.category ?? "").toLowerCase() !== "school" &&
        (t.category ?? "").toLowerCase() !== "gmi" &&
        t.project_id === null,
    ).length,
  };
  const totalDone = Math.max(1, doneByCat.school + doneByCat.gmi + doneByCat.personal);

  const recent7 = data.state.days.slice(-7);
  const routinePossible = recent7.reduce((acc, d) => acc + d.routines_total, 0);
  const routineDone = recent7.reduce((acc, d) => acc + d.routines_done, 0);
  const routineShare = routinePossible > 0 ? routineDone / routinePossible : null;

  return (
    <>
      <header className="pl-heading">
        <div>
          <span className="pl-eyebrow">Completion tracking & momentum</span>
          <h1>Progress & Analytics</h1>
        </div>
      </header>

      <section aria-label="Key analytics">
        <AnalyticBalanceDeck cards={cards} />
      </section>

      <div className="pl-grid pl-analytics-grid">
        <section className="pl-card pl-span-7" aria-labelledby="heatmap-heading">
          <header className="pl-card-bar">
            <div>
              <h2 id="heatmap-heading">35-Day Momentum</h2>
              <p>Daily blend of habits, routines, completed tasks, and study</p>
            </div>
            <div className="pl-heat-legend" aria-hidden="true">
              <small>Quiet</small>
              <i data-level="0" />
              <i data-level="1" />
              <i data-level="2" />
              <i data-level="3" />
              <i data-level="4" />
              <small>Strong</small>
            </div>
          </header>
          <div className="pl-heatmap" role="list" aria-label="Last 35 days activity">
            {data.state.days.map((day) => {
              const score = dayMomentum(day);
              const level = score === 0 ? 0 : Math.min(4, Math.ceil(score * 4));
              const label = `${day.day}: ${day.habits_done}/${day.habits_total} habits, ${day.routines_done}/${day.routines_total} routines, ${day.tasks_done} tasks, ${day.study_minutes}m study`;
              return (
                <div
                  key={day.day}
                  role="listitem"
                  className="pl-heat-cell"
                  data-level={level}
                  title={label}
                  aria-label={label}
                >
                  <span>{day.day.slice(-2)}</span>
                </div>
              );
            })}
          </div>
          <dl className="pl-figures pl-figures-compact">
            <div><dt>finished this week</dt><dd>{finishedWeek.length}</dd></div>
            <div><dt>still open</dt><dd>{open.length}</dd></div>
            <div data-late={late > 0 || undefined}><dt>late</dt><dd>{late}</dd></div>
          </dl>
        </section>

        <section className="pl-card pl-span-5" aria-labelledby="breakdown-heading">
          <header className="pl-card-bar">
            <div>
              <h2 id="breakdown-heading">Completion & Streaks</h2>
              <p>Routine adherence and habit consistency</p>
            </div>
            <Ring
              share={routineShare}
              size={64}
              label={routineShare === null ? "No routines yet" : `${Math.round(routineShare * 100)}% weekly routine completion`}
            >
              <span className="pl-mini-num">{routineShare === null ? "–" : `${Math.round(routineShare * 100)}%`}</span>
            </Ring>
          </header>

          <div className="pl-bars">
            {[
              { label: "School & Study", count: doneByCat.school },
              { label: "GMI & Projects", count: doneByCat.gmi },
              { label: "Personal", count: doneByCat.personal },
            ].map((row) => (
              <div key={row.label} className="pl-bar-row">
                <div className="pl-bar-meta">
                  <span>{row.label}</span>
                  <b>{row.count}</b>
                </div>
                <div className="pl-bar-track">
                  <span style={{ width: `${row.count ? Math.max(6, Math.round((row.count / totalDone) * 100)) : 0}%` }} />
                </div>
              </div>
            ))}
          </div>

          <div className="pl-streaks-block">
            <h3>Active habit streaks</h3>
            {data.state.habits.length === 0 ? (
              <p className="pl-empty">Add habits in Today to track your streaks here.</p>
            ) : (
              <ul className="pl-streak-list">
                {data.state.habits.map((habit) => (
                  <li key={habit.id}>
                    <span>{habit.name}</span>
                    <div>
                      <b className="pl-streak"><Flame aria-hidden="true" /> {habit.current_streak}d</b>
                      <small>best {habit.best_streak}d</small>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>

      <h2 className="pl-sub">What your AI accounts have left</h2>
      {data.accounts.length === 0 ? (
        <p className="pl-empty">No connected AI accounts reported yet.</p>
      ) : (
        <div className="pl-grid pl-accounts">
          {data.accounts.map((account) => (
            <section key={account.name} className="pl-card">
              <header>
                <h3>{account.label}</h3>
                <p>{STATE_TEXT[account.state]}</p>
              </header>
              {account.short || account.week ? (
                <div className="pl-allowances">
                  <Allowance name="Session" limit={account.short} />
                  <Allowance name="Week" limit={account.week} />
                </div>
              ) : (
                <p className="pl-empty">This account does not report what is left.</p>
              )}
            </section>
          ))}
        </div>
      )}
    </>
  );
}
