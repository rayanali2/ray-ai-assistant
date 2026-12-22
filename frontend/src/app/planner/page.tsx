"use client";

import {
  ArrowLeft,
  BarChart3,
  Calendar,
  CalendarDays,
  Flame,
  FolderKanban,
  GraduationCap,
  ListChecks,
  Sun,
} from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AnalyticsView } from "@/components/planner/analytics-view";
import { MonthView } from "@/components/planner/month-view";
import { PlansView } from "@/components/planner/plans-view";
import { ProjectsGoalsView } from "@/components/planner/projects-goals-view";
import { HabitsView } from "@/components/planner/routines-habits";
import { SchoolView } from "@/components/planner/school-view";
import type { TaskRowActions } from "@/components/planner/task-list";
import { TodayView } from "@/components/planner/today-view";
import { WeekView } from "@/components/planner/week-view";
import { deleteEvent, updateEvent, type CalendarEvent } from "@/lib/calendar";
import {
  isOpen,
  loadPlanner,
  moveDeadlineToDay,
  moveEventToDay,
  plannerTimezone,
  reloadPlannerSection,
  type PlannerData,
  type PlannerSection,
} from "@/lib/planner";
import { deleteTask, updateTask, type Task } from "@/lib/tasks";

const VIEWS = [
  { name: "Today", icon: Sun },
  { name: "Week", icon: CalendarDays },
  { name: "Month", icon: Calendar },
  { name: "Habits", icon: Flame },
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
  const initialPlanId = useSearchParams().get("plan");
  const [selectedPlanId, setSelectedPlanId] = useState<string | null>(initialPlanId);
  const [tab, setTab] = useState<View>(initialPlanId ? "Plans" : "Today");

  const selectPlan = useCallback((id: string | null) => {
    setSelectedPlanId(id);
    if (id) {
      window.history.replaceState(null, "", `/planner?plan=${encodeURIComponent(id)}`);
      setTab("Plans");
    } else {
      window.history.replaceState(null, "", "/planner");
    }
  }, []);

  const setView = useCallback((name: View) => {
    if (name !== "Plans") {
      setSelectedPlanId(null);
      if (window.location.search.includes("plan=")) {
        window.history.replaceState(null, "", "/planner");
      }
    }
    setTab(name);
  }, []);

  const [data, setData] = useState<PlannerData | null>(null);
  const dataRef = useRef<PlannerData | null>(null);
  dataRef.current = data;

  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<PlannerSection | null>(null);
  const [now, setNow] = useState<Date | null>(null);

  const load = useCallback(async () => {
    const next = await loadPlanner(dataRef.current);
    setData(next);
    setNow(new Date());
  }, []);

  const retrySection = useCallback(async (section: PlannerSection) => {
    const current = dataRef.current;
    if (!current) {
      await load();
      return;
    }
    setRetrying(section);
    const updated = await reloadPlannerSection(section, current);
    setData(updated);
    setNow(new Date());
    setRetrying(null);
  }, [load]);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {
      if (!document.hidden) void load();
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [load]);

  const tz = plannerTimezone(data);

  const taskActions: TaskRowActions = useMemo(
    () => ({
      finish: (task: Task) => {
        void (async () => {
          setBusy(task.id);
          setActionError(null);
          try {
            const updated = await updateTask(task.id, {
              status: isOpen(task) ? "done" : "todo",
            });
            setData((cur) =>
              cur
                ? { ...cur, tasks: cur.tasks.map((t) => (t.id === updated.id ? updated : t)) }
                : cur,
            );
            setNow(new Date());
            // Reconcile backend state & plan completion status in background
            void load();
          } catch {
            setActionError("Could not update that task. Try again.");
          }
          setBusy(null);
        })();
      },
      rename: async (task: Task, title: string) => {
        setBusy(task.id);
        setActionError(null);
        try {
          const updated = await updateTask(task.id, { title });
          setData((cur) =>
            cur
              ? { ...cur, tasks: cur.tasks.map((t) => (t.id === updated.id ? updated : t)) }
              : cur,
          );
          setNow(new Date());
        } catch (reason) {
          setActionError("Could not rename that task. Try again.");
          throw reason;
        } finally {
          setBusy(null);
        }
      },
      reschedule: async (task: Task, targetDayKey: string) => {
        setBusy(task.id);
        setActionError(null);
        try {
          const deadline = moveDeadlineToDay(task.deadline, targetDayKey, tz);
          const updated = await updateTask(task.id, { deadline });
          setData((cur) =>
            cur
              ? { ...cur, tasks: cur.tasks.map((t) => (t.id === updated.id ? updated : t)) }
              : cur,
          );
          setNow(new Date());
        } catch (reason) {
          setActionError("Could not reschedule that task. Try again.");
          throw reason;
        } finally {
          setBusy(null);
        }
      },
      remove: async (task: Task) => {
        setBusy(task.id);
        setActionError(null);
        try {
          await deleteTask(task.id);
          setData((cur) =>
            cur ? { ...cur, tasks: cur.tasks.filter((t) => t.id !== task.id) } : cur,
          );
          setNow(new Date());
        } catch (reason) {
          setActionError("Could not delete that task. Try again.");
          throw reason;
        } finally {
          setBusy(null);
        }
      },
    }),
    [tz, load],
  );

  const onMoveEvent = useCallback(
    async (event: CalendarEvent, targetDayKey: string) => {
      setBusy(event.id);
      setActionError(null);
      try {
        const shifted = moveEventToDay(event, targetDayKey, tz);
        const updated = await updateEvent(event.id, shifted);
        setData((cur) =>
          cur
            ? { ...cur, events: cur.events.map((ev) => (ev.id === updated.id ? updated : ev)) }
            : cur,
        );
        setNow(new Date());
      } catch {
        setActionError("Could not move that event. Try again.");
      }
      setBusy(null);
    },
    [tz],
  );

  const onDeleteEvent = useCallback(async (event: CalendarEvent) => {
    setBusy(event.id);
    setActionError(null);
    try {
      await deleteEvent(event.id);
      setData((cur) =>
        cur ? { ...cur, events: cur.events.filter((ev) => ev.id !== event.id) } : cur,
      );
      setNow(new Date());
    } catch {
      setActionError("Could not delete that event. Try again.");
    }
    setBusy(null);
  }, []);

  const allFailed = data ? Object.keys(data.errors).length === 7 : false;

  return (
    <div className="pl">
      <nav className="pl-rail" aria-label="Planner">
        <Link href="/" className="pl-back" aria-label="Back to Ray">
          <ArrowLeft aria-hidden="true" />
          <span>Ray</span>
        </Link>
        {VIEWS.map(({ name, icon: Icon }) => (
          <button
            key={name}
            type="button"
            aria-label={name}
            aria-current={tab === name ? "page" : undefined}
            onClick={() => setView(name)}
          >
            <Icon aria-hidden="true" />
            <span>{name}</span>
          </button>
        ))}
      </nav>

      <main key={tab}>
        <div className="pl-mobile-top">
          <Link href="/" className="pl-mobile-back">
            <ArrowLeft aria-hidden="true" />
            <span>Ray</span>
          </Link>
        </div>

        {allFailed && (
          <p className="pl-problem" role="alert">
            Ray did not answer.{" "}
            <button type="button" onClick={() => void load()}>
              Try again
            </button>
          </p>
        )}

        {actionError && (
          <p className="pl-problem" role="alert">
            {actionError}{" "}
            <button type="button" onClick={() => setActionError(null)}>
              Dismiss
            </button>
          </p>
        )}

        {!data || !now ? (
          <p className="pl-loading" role="status">
            Loading planner…
          </p>
        ) : (
          <>
            {tab === "Today" && (
              <TodayView
                data={data}
                now={now}
                tz={tz}
                taskActions={taskActions}
                onMoveEvent={onMoveEvent}
                onDeleteEvent={onDeleteEvent}
                busy={busy}
                reload={load}
                retrySection={retrySection}
                retrying={retrying}
                onOpenHabits={() => setView("Habits")}
              />
            )}
            {tab === "Week" && (
              <WeekView
                data={data}
                now={now}
                tz={tz}
                taskActions={taskActions}
                onMoveEvent={onMoveEvent}
                onDeleteEvent={onDeleteEvent}
                busy={busy}
                reload={load}
                retrySection={retrySection}
                retrying={retrying}
              />
            )}
            {tab === "Month" && (
              <MonthView
                data={data}
                now={now}
                tz={tz}
                taskActions={taskActions}
                onMoveEvent={onMoveEvent}
                onDeleteEvent={onDeleteEvent}
                busy={busy}
                reload={load}
                retrySection={retrySection}
                retrying={retrying}
              />
            )}
            {tab === "Habits" && (
              <HabitsView
                data={data}
                now={now}
                tz={tz}
                reload={load}
                retrySection={retrySection}
                retrying={retrying}
              />
            )}
            {tab === "Plans" && (
              <PlansView
                data={data}
                tz={tz}
                selectedPlanId={selectedPlanId}
                onSelectPlan={selectPlan}
                reload={load}
                retrySection={retrySection}
                retrying={retrying}
              />
            )}
            {tab === "School" && (
              <SchoolView
                data={data}
                now={now}
                tz={tz}
                taskActions={taskActions}
                busy={busy}
                reload={load}
                retrySection={retrySection}
                retrying={retrying}
              />
            )}
            {tab === "Projects" && (
              <ProjectsGoalsView
                data={data}
                now={now}
                tz={tz}
                taskActions={taskActions}
                busy={busy}
                reload={load}
                retrySection={retrySection}
                retrying={retrying}
              />
            )}
            {tab === "Analytics" && (
              <AnalyticsView
                data={data}
                now={now}
                tz={tz}
                retrySection={retrySection}
                retrying={retrying}
              />
            )}
          </>
        )}
      </main>
    </div>
  );
}
