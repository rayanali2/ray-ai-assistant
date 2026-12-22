import { ArrowUpRight } from "lucide-react";
import Link from "next/link";

import type { TraceEntry } from "@/hooks/use-chat";
import { DEFAULT_TIMEZONE, type SavedPlan } from "@/lib/planner";

/** Only the tool trace can supply a receipt. The model's markdown is never a card. */
export function plansIn(trace: TraceEntry[]): SavedPlan[] {
  return trace.flatMap(({ stage, detail }) =>
    stage === "tool" && Array.isArray(detail.plans) ? (detail.plans as SavedPlan[]) : [],
  );
}

export function PlanCard({
  plan,
  full = false,
  tz = DEFAULT_TIMEZONE,
  onOpen,
}: {
  plan: SavedPlan;
  full?: boolean;
  tz?: string;
  onOpen?: () => void;
}) {
  const titles = new Map(plan.tasks.map((task) => [task.key, task.title]));
  const tasks = full ? plan.tasks : plan.tasks.slice(0, 4);
  return (
    <section className="plan-card" aria-label={plan.title}>
      <header>
        <h3>{plan.title}</h3>
        <span data-status={plan.status}>{plan.status}</span>
      </header>
      {full && <small>Version {plan.version}</small>}
      {full && plan.goals?.map((goal, i) => <p key={i}>{goal}</p>)}
      <ol>
        {tasks.map((task) => (
          <li key={task.key}>
            <b>{task.title}</b>
            <small>
              {task.due ? (
                <time dateTime={task.due}>
                  Due{" "}
                  {new Date(task.due).toLocaleString(undefined, {
                    weekday: "short",
                    month: "short",
                    day: "numeric",
                    year: full ? "numeric" : undefined,
                    hour: "numeric",
                    minute: "2-digit",
                    timeZone: tz,
                  })}
                </time>
              ) : (
                "No due date"
              )}
              {" · "}
              <span data-priority={task.priority}>{task.priority} priority</span>
              {full && (
                <>
                  {" · "}
                  {task.owner === "firstmate"
                    ? "FirstMate"
                    : task.provider || task.owner}
                  {task.project && ` in ${task.project}`}
                </>
              )}
            </small>
            {full && task.detail && <p>{task.detail}</p>}
            {full && !!task.depends_on?.length && (
              <small>
                After {task.depends_on.map((key) => titles.get(key) ?? key).join(", ")}
              </small>
            )}
            {full && task.acceptance?.map((item, i) => <small key={i}>{item}</small>)}
          </li>
        ))}
      </ol>
      {full ? (
        (["constraints", "decisions", "questions"] as const).map(
          (field) =>
            !!plan[field]?.length && (
              <div key={field}>
                <h4>{field}</h4>
                {plan[field].map((item, i) => (
                  <p key={i}>{item}</p>
                ))}
              </div>
            ),
        )
      ) : onOpen ? (
        <button type="button" className="pl-link" onClick={onOpen}>
          {plan.tasks.length > tasks.length ? `Open all ${plan.tasks.length} tasks` : "Open plan"}
        </button>
      ) : (
        <Link href={`/planner?plan=${encodeURIComponent(plan.plan)}`}>
          {plan.tasks.length > tasks.length
            ? `See all ${plan.tasks.length} tasks in Planner`
            : "Open in Planner"}
          <ArrowUpRight aria-hidden size={16} />
        </Link>
      )}
    </section>
  );
}
