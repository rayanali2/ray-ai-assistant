"use client";

import {
  ArrowLeft,
  BarChart3,
  Calendar,
  CalendarDays,
  FolderKanban,
  GraduationCap,
  ListChecks,
  Sun,
} from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import { PlanCard } from "@/components/plan-card";

import { AnalyticsView } from "@/components/planner/analytics-view";
import { MonthView } from "@/components/planner/month-view";
import { ProjectsGoalsView } from "@/components/planner/projects-goals-view";
import { SchoolView } from "@/components/planner/school-view";
import { TodayView } from "@/components/planner/today-view";
import { WeekView } from "@/components/planner/week-view";
import { isOpen, loadPlanner, type PlannerData } from "@/lib/planner";
import { updateTask, type Task } from "@/lib/tasks";

const VIEWS = [
  { name: "Today", icon: Sun },
  { name: "Week", icon: CalendarDays },
  { name: "Month", icon: Calendar },
  { name: "Plans", icon: ListChecks },
  { name: "School", icon: GraduationCap },
  { name: "Projects", icon: FolderKanban },
  { name: "Analytics", icon: BarChart3 },
] as const;
type View = (typeof VIEWS)[number]["name"];

export default function PlannerPage() {
  return (
    <Suspense>
      <Planner />
    </Suspense>
  );
}

function Planner() {
  const planId = useSearchParams().get("plan");
  const [tab, setTab] = useState<View>("Today");
  const view = planId ? "Plans" : tab;
  const setView = (name: View) => {
    if (planId) window.history.replaceState(null, "", "/planner");
    setTab(name);
  };
  const [data, setData] = useState<PlannerData | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [now, setNow] = useState<Date | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await loadPlanner());
      setProblem(null);
    } catch {
      setProblem("Ray did not answer, so this may be out of date.");
    }
    setNow(new Date());
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {
      if (!document.hidden) void load();
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [load]);

  const finish = async (task: Task) => {
    setBusy(task.id);
    try {
      await updateTask(task.id, { status: isOpen(task) ? "done" : "todo" });
      await load();
    } catch {
      setProblem("That change was not saved. Try again.");
    }
    setBusy(null);
  };

  const shared =
    data && now
      ? { data, now, finish: (task: Task) => void finish(task), busy, reload: load }
      : null;

  return (
    <div className="pl">
      <nav className="pl-rail" aria-label="Planner">
        <Link href="/" className="pl-back">
          <ArrowLeft aria-hidden="true" />
          <span>Ray</span>
        </Link>
        {VIEWS.map(({ name, icon: Icon }) => (
          <button
            key={name}
            type="button"
            aria-current={view === name ? "page" : undefined}
            onClick={() => setView(name)}
          >
            <Icon aria-hidden="true" />
            <span>{name}</span>
          </button>
        ))}
      </nav>
      <main key={view}>
        {problem && (
          <p className="pl-problem" role="alert">
            {problem}{" "}
            <button type="button" onClick={() => void load()}>
              Try again
            </button>
          </p>
        )}
        {!shared && !problem && (
          <p className="pl-loading" role="status">
            Getting your planner ready
          </p>
        )}
        {shared && view === "Today" && <TodayView {...shared} />}
        {shared && view === "Week" && <WeekView {...shared} />}
        {shared && view === "Month" && <MonthView {...shared} />}
        {shared && view === "Plans" && (
          <>
            <header className="pl-heading">
              <h1>Plans</h1>
              {planId && (
                <button type="button" className="pl-link" onClick={() => setView("Plans")}>
                  All plans
                </button>
              )}
            </header>
            {shared.data.plans.length === 0 && (
              <p className="pl-empty">Ask Ray to save a plan. It will appear here.</p>
            )}
            {planId && shared.data.plans.length > 0 && !shared.data.plans.some((p) => p.plan === planId) && (
              <p className="pl-empty">I couldn’t find that plan.</p>
            )}
            {shared.data.plans
              .filter((plan) => !planId || plan.plan === planId)
              .map((plan) => (
                <PlanCard key={plan.plan} plan={plan} full={!!planId} />
              ))}
          </>
        )}
        {shared && view === "School" && <SchoolView {...shared} />}
        {shared && view === "Projects" && <ProjectsGoalsView {...shared} />}
        {shared && view === "Analytics" && <AnalyticsView data={shared.data} now={shared.now} />}
      </main>
    </div>
  );
}
