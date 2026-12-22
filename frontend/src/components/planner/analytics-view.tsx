"use client";

import { Flame } from "lucide-react";

import { Ring } from "@/components/planner/ring";
import { SectionError } from "@/components/planner/section-error";
import { AnalyticBalanceDeck } from "@/components/ui/card-dashboard-analytic";
import {
  analyticsHistoryStatus,
  buildAnalyticCards,
  dayMomentum,
  DEFAULT_TIMEZONE,
  isOpen,
  isOverdue,
  isSchoolTask,
  liveDaySummaries,
  weekTaskSummary,
  type PlannerData,
  type PlannerSection,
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

export function AnalyticsView({
  data,
  now,
  tz = DEFAULT_TIMEZONE,
  retrySection,
  retrying,
}: {
  data: PlannerData;
  now: Date;
  tz?: string;
  retrySection: (section: PlannerSection) => Promise<void>;
  retrying: PlannerSection | null;
}) {
  const liveDays = liveDaySummaries(data, tz);
  const history = analyticsHistoryStatus(liveDays, 3);
  const week = weekTaskSummary(data.tasks, now, 0, tz);
  const open = data.tasks.filter(isOpen);
  const late = open.filter((task) => isOverdue(task, now)).length;

  const doneTasks = data.tasks.filter((t) => t.status === "done");
  const doneByCat = {
    school: doneTasks.filter((t) => isSchoolTask(t, data.state.courses)).length,
    gmi: doneTasks.filter(
      (t) =>
        !isSchoolTask(t, data.state.courses) &&
        ((t.category ?? "").toLowerCase() === "gmi" || t.project_id !== null),
    ).length,
    personal: doneTasks.filter(
      (t) =>
        !isSchoolTask(t, data.state.courses) &&
        (t.category ?? "").toLowerCase() !== "gmi" &&
        t.project_id === null,
    ).length,
  };
  const totalDone = doneByCat.school + doneByCat.gmi + doneByCat.personal;

  const recent7 = liveDays.slice(-7);
  const routinePossible = recent7.reduce((acc, d) => acc + d.routines_total, 0);
  const routineDone = recent7.reduce((acc, d) => acc + d.routines_done, 0);
  const routineShare = routinePossible > 0 ? routineDone / routinePossible : null;

  return (
    <>
      <header className="pl-heading">
        <div>
          <h1>Analytics</h1>
        </div>
      </header>

      {(data.errors.state || data.errors.tasks) && (
        <div className="pl-err-stack">
          {data.errors.state && (
            <SectionError
              message={data.errors.state}
              onRetry={() => void retrySection("state")}
              busy={retrying === "state"}
            />
          )}
          {data.errors.tasks && (
            <SectionError
              message={data.errors.tasks}
              onRetry={() => void retrySection("tasks")}
              busy={retrying === "tasks"}
            />
          )}
        </div>
      )}

      <div className="pl-strip" aria-label="Current totals">
        <div>
          <small>Finished this week</small>
          <strong>{week.doneThisWeek}</strong>
        </div>
        <div>
          <small>Open tasks</small>
          <strong>{open.length}</strong>
        </div>
        <div data-late={late > 0 || undefined}>
          <small>Overdue</small>
          <strong>{late}</strong>
        </div>
        <div>
          <small>Study (35d)</small>
          <strong>{(history.studyMinutes / 60).toFixed(1)}h</strong>
        </div>
      </div>

      {!history.ready ? (
        <section className="pl-card pl-history-empty" aria-labelledby="history-heading">
          <h2 id="history-heading">Not enough history for charts yet</h2>
          <p>
            {history.activeDays === 0
              ? "No completed tasks, habit logs, routines, or study sessions are recorded in the last 35 days."
              : `Recorded activity on ${history.activeDays} of the ${history.minDays} days needed to show real trends.`}
          </p>
          <p className="pl-empty">
            Complete tasks, check off routines or habits, or log study sessions over at least{" "}
            {history.minDays} days and your adherence balance and 35-day momentum chart will appear here.
          </p>
        </section>
      ) : (
        <>
          <section aria-label="Key trends">
            <AnalyticBalanceDeck cards={buildAnalyticCards(liveDays, tz)} />
          </section>

          <div className="pl-grid pl-analytics-grid">
            <section className="pl-card pl-span-7" aria-labelledby="heatmap-heading">
              <header className="pl-card-bar">
                <div>
                  <h2 id="heatmap-heading">Last 35 days</h2>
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
                {liveDays.map((day) => {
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
            </section>

            <section className="pl-card pl-span-5" aria-labelledby="breakdown-heading">
              <header className="pl-card-bar">
                <div>
                  <h2 id="breakdown-heading">Breakdown</h2>
                </div>
                {routineShare !== null && (
                  <Ring
                    share={routineShare}
                    size={58}
                    label={`${Math.round(routineShare * 100)}% weekly routine completion`}
                  >
                    <span className="pl-mini-num">{Math.round(routineShare * 100)}%</span>
                  </Ring>
                )}
              </header>

              {totalDone > 0 ? (
                <div className="pl-bars">
                  {[
                    { label: "School", count: doneByCat.school },
                    { label: "GMI & Projects", count: doneByCat.gmi },
                    { label: "Personal", count: doneByCat.personal },
                  ].map((row) => (
                    <div key={row.label} className="pl-bar-row">
                      <div className="pl-bar-meta">
                        <span>{row.label}</span>
                        <b>{row.count}</b>
                      </div>
                      <div className="pl-bar-track">
                        <span
                          style={{
                            width: `${row.count ? Math.max(6, Math.round((row.count / totalDone) * 100)) : 0}%`,
                          }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="pl-empty">No finished tasks recorded yet.</p>
              )}

              {data.state.habits.length > 0 && (
                <div className="pl-streaks-block">
                  <h3>Habit streaks</h3>
                  <ul className="pl-streak-list">
                    {data.state.habits.map((habit) => (
                      <li key={habit.id}>
                        <span>{habit.name}</span>
                        <div>
                          <b className="pl-streak">
                            <Flame aria-hidden="true" /> {habit.current_streak}d
                          </b>
                          <small>best {habit.best_streak}d</small>
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </section>
          </div>
        </>
      )}

      {data.errors.companion ? (
        <section className="pl-card pl-sub-card" aria-label="AI accounts">
          <SectionError
            message={data.errors.companion}
            onRetry={() => void retrySection("companion")}
            busy={retrying === "companion"}
          />
        </section>
      ) : data.accounts.length > 0 ? (
        <>
          <h2 className="pl-sub">AI accounts</h2>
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
                  <p className="pl-empty">Allowance not reported.</p>
                )}
              </section>
            ))}
          </div>
        </>
      ) : null}
    </>
  );
}
