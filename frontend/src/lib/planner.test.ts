import { describe, expect, it } from "vitest";

import {
  activeAgentJobs,
  addDaysToKey,
  analyticsHistoryStatus,
  buildAnalyticCards,
  dayKey,
  dayMomentum,
  deliveredAgentJobs,
  dueText,
  emptyPlannerState,
  fromField,
  inOrder,
  liveDaySummaries,
  loadPlanner,
  monthGridOf,
  moveDeadlineToDay,
  moveEventToDay,
  progressOf,
  reloadPlannerSection,
  toField,
  weekOf,
  weekTaskSummary,
  zonedDateTimeToIso,
  type Job,
  type PlannerLoaders,
} from "@/lib/planner";
import type { Task } from "@/lib/tasks";

const TZ = "America/Toronto";
const now = new Date(zonedDateTimeToIso("2026-12-20", 10, 0, TZ)); // Sunday 10:00 AM Toronto.
const task = (over: Partial<Task>): Task => ({
  id: "1",
  project_id: null,
  title: "t",
  description: "",
  status: "todo",
  priority: "medium",
  category: null,
  deadline: null,
  completed_at: null,
  created_at: "",
  updated_at: "",
  ...over,
});
const at = (day: number, hour = 12) =>
  zonedDateTimeToIso(`2026-12-${String(day).padStart(2, "0")}`, hour, 0, TZ);

const makeJob = (over: Partial<Job>): Job => ({
  id: "j1",
  parent_id: null,
  conversation_id: null,
  workspace_id: null,
  kind: "project",
  title: "Build feature",
  request: "Build feature",
  contract: {},
  route: {},
  state: "running",
  stage: "working",
  standing: "Working",
  activity: "Working",
  attempts: 1,
  external_system: "",
  external_id: "",
  directory: "",
  branch: "",
  result: "",
  evidence: {},
  error: "",
  created_at: "2026-12-20T12:00:00Z",
  updated_at: "2026-12-20T12:00:00Z",
  started_at: "2026-12-20T12:00:00Z",
  finished_at: null,
  actions: [],
  ...over,
});

describe("planner", () => {
  it("starts the week on Monday, also on a Sunday and across a new year", () => {
    expect(weekOf(now, 0, TZ).map((d) => dayKey(d, TZ))).toEqual(
      ["14", "15", "16", "17", "18", "19", "20"].map((d) => `2026-12-${d}`),
    );
    expect(dayKey(weekOf(now, 2, TZ)[6], TZ)).toBe("2027-01-03");
  });

  it("puts the nearest deadline first, then what matters most, and leaves out what is finished", () => {
    const order = inOrder([
      task({ id: "someday" }),
      task({ id: "urgent", priority: "urgent" }),
      task({ id: "soon", deadline: at(21) }),
      task({ id: "done", status: "done", deadline: at(19) }),
    ]);
    expect(order.map((t) => t.id)).toEqual(["soon", "urgent", "someday"]);
  });

  it("counts today and this week consistently including overdue tasks from earlier weeks", () => {
    const tasks = [
      task({ id: "done-today", status: "done", completed_at: at(20, 9) }),
      task({ id: "done-yest", status: "done", completed_at: at(19) }),
      task({ id: "due-today", deadline: at(20, 18) }),
      task({ id: "overdue-week", deadline: at(18) }),
      task({ id: "overdue-prev-week", deadline: at(10) }),
      task({ id: "next-week", deadline: at(22) }),
      task({ id: "undated" }),
    ];
    expect(progressOf(tasks, now, TZ)).toEqual({
      done: 1,
      dueToday: 1,
      overdue: 2,
      left: 3,
      total: 4,
    });
    const week = weekTaskSummary(tasks, now, 0, TZ);
    expect(week.dueThisWeek).toBe(2); // Dec 18 + Dec 20
    expect(week.doneThisWeek).toBe(2); // Dec 19 + Dec 20
    expect(week.overdueBeforeWeek).toBe(1); // Dec 10 (before Mon Dec 14)
    expect(week.overdueBeforeSelected).toBe(2); // Dec 10 + Dec 18
  });

  it("handles America/Toronto late evening, midnight, month-end, year-end, and March/November DST", () => {
    // Late evening Jan 31 23:30 EST = Feb 1 04:30 UTC
    const lateJan31 = new Date("2027-02-01T04:30:00Z");
    expect(dayKey(lateJan31, TZ)).toBe("2027-01-31");
    expect(toField(lateJan31.toISOString(), TZ)).toBe("2027-01-31T23:30");

    // Exact midnight Feb 1 00:00 EST = Feb 1 05:00 UTC
    const midnightFeb1 = new Date("2027-02-01T05:00:00Z");
    expect(dayKey(midnightFeb1, TZ)).toBe("2027-02-01");
    expect(toField(midnightFeb1.toISOString(), TZ)).toBe("2027-02-01T00:00");

    // End of year Dec 31 23:45 EST = Jan 1 04:45 UTC
    const nye = new Date("2027-01-01T04:45:00Z");
    expect(dayKey(nye, TZ)).toBe("2026-12-31");
    const movedNye = moveDeadlineToDay(nye.toISOString(), addDaysToKey("2026-12-31", 1), TZ);
    expect(toField(movedNye, TZ)).toBe("2027-01-01T23:45");

    // Month-end Feb 28 -> Mar 1 in 2027, Feb 28 -> Feb 29 in leap year 2028
    expect(addDaysToKey("2027-02-28", 1)).toBe("2027-03-01");
    expect(addDaysToKey("2028-02-28", 1)).toBe("2028-02-29");

    // March 14, 2027 spring-forward DST (23h day in America/Toronto)
    const springStart = new Date(zonedDateTimeToIso("2027-03-14", 0, 0, TZ));
    const springNext = new Date(zonedDateTimeToIso("2027-03-15", 0, 0, TZ));
    expect((springNext.getTime() - springStart.getTime()) / 3_600_000).toBe(23);
    expect(fromField("2027-03-14T23:59", TZ)).toBe("2027-03-15T03:59:00.000Z");

    // November 7, 2027 fall-back DST (25h day in America/Toronto)
    const fallStart = new Date(zonedDateTimeToIso("2027-11-07", 0, 0, TZ));
    const fallNext = new Date(zonedDateTimeToIso("2027-11-08", 0, 0, TZ));
    expect((fallNext.getTime() - fallStart.getTime()) / 3_600_000).toBe(25);
    expect(fromField("2027-11-07T23:59", TZ)).toBe("2027-11-08T04:59:00.000Z");

    // Moving an event across spring-forward preserves local start time and exact duration
    const movedEv = moveEventToDay(
      {
        start_time: zonedDateTimeToIso("2027-03-13", 10, 0, TZ),
        end_time: zonedDateTimeToIso("2027-03-13", 11, 30, TZ),
      },
      "2027-03-14",
      TZ,
    );
    expect(toField(movedEv.start_time, TZ)).toBe("2027-03-14T10:00");
    expect(toField(movedEv.end_time, TZ)).toBe("2027-03-14T11:30");
  });

  it("names near days and leaves out the time of a whole-day deadline", () => {
    expect(dueText(zonedDateTimeToIso("2026-12-21", 23, 59, TZ), now, TZ)).toBe("Tomorrow");
    expect(dueText(at(20, 18), now, TZ)).toMatch(/^Today .*6/);
    expect(toField(at(20, 9), TZ)).toBe("2026-12-20T09:00");
  });

  it("builds a Monday-first 42-day grid for January 2027", () => {
    const grid = monthGridOf(2027, 0, TZ);
    expect(grid).toHaveLength(42);
    // Jan 1, 2027 is a Friday, so Monday of that week is Dec 28, 2026.
    expect(dayKey(grid[0], TZ)).toBe("2026-12-28");
    expect(dayKey(grid[4], TZ)).toBe("2027-01-01");
  });

  it("loads independently when one endpoint fails and supports retrying only that section", async () => {
    let failEvents = true;
    const loaders: PlannerLoaders = {
      tasks: async () => [task({ id: "t1", title: "Real task" })],
      events: async () => {
        if (failEvents) throw new Error("Google Calendar signed out.");
        return [
          {
            id: "e1",
            title: "Standup",
            description: "",
            start_time: at(20, 10),
            end_time: at(20, 11),
            location: null,
            source: "ray",
            external_id: null,
            task_id: null,
          },
        ];
      },
      projects: async () => [],
      jobs: async () => [],
      plans: async () => [],
      companion: async () => ({
        generated_at: "",
        accounts: [],
        jobs: [],
        approvals: [],
        workspace: "",
      }),
      state: async () => emptyPlannerState(now, TZ),
    };

    const loaded = await loadPlanner(null, loaders);
    expect(loaded.tasks).toHaveLength(1);
    expect(loaded.events).toEqual([]);
    expect(loaded.errors.events).toBe("Google Calendar signed out.");
    expect(loaded.errors.tasks).toBeUndefined();

    failEvents = false;
    const retried = await reloadPlannerSection("events", loaded, loaders);
    expect(retried.events).toHaveLength(1);
    expect(retried.errors.events).toBeUndefined();
    expect(retried.tasks).toHaveLength(1);
  });

  it("excludes draft and unstarted plan jobs from active and delivered agent work", () => {
    const draftPlan = makeJob({
      id: "draft-plan",
      kind: "plan",
      state: "needs_you",
      contract: { version: 1, title: "Old draft" },
    });
    const approvedPlan = makeJob({
      id: "approved-plan",
      kind: "plan",
      state: "needs_you",
      contract: { version: 1, approved: true },
    });
    const startedPlan = makeJob({
      id: "started-plan",
      kind: "plan",
      state: "running",
      contract: { version: 1, started: { a: "job:1" } },
    });
    const realWork = makeJob({ id: "code-job", kind: "project", state: "running" });
    const shippedWork = makeJob({ id: "shipped", kind: "project", state: "done" });

    const all = [draftPlan, approvedPlan, startedPlan, realWork, shippedWork];
    expect(activeAgentJobs(all).map((j) => j.id)).toEqual(["started-plan", "code-job"]);
    expect(deliveredAgentJobs(all).map((j) => j.id)).toEqual(["shipped"]);
  });

  it("computes real momentum, history readiness, live summaries, and 3 analytics cards", () => {
    const emptyDays = Array.from({ length: 14 }, (_, i) => ({
      day: `2027-01-${String(i + 1).padStart(2, "0")}`,
      tasks_done: 0,
      habits_done: 0,
      habits_total: 0,
      routines_done: 0,
      routines_total: 0,
      study_minutes: 0,
    }));
    expect(dayMomentum(emptyDays[0])).toBe(0);
    expect(analyticsHistoryStatus(emptyDays).ready).toBe(false);

    const active = emptyDays.map((d, i) =>
      i >= 7
        ? {
            ...d,
            tasks_done: 2,
            habits_done: 2,
            habits_total: 2,
            routines_done: 1,
            routines_total: 2,
            study_minutes: 60,
          }
        : d,
    );
    expect(analyticsHistoryStatus(active).ready).toBe(true);
    const cards = buildAnalyticCards(active, TZ);
    expect(cards[0].value).toBe("75");
    expect(cards[1].value).toBe("14");
    expect(cards[2].value).toBe("7.0");
    expect(cards[0].status).toBe("up");

    // Live day summaries reflect completed tasks immediately without reloading state
    const live = liveDaySummaries(
      {
        tasks: [task({ status: "done", completed_at: at(20, 9) })],
        events: [],
        projects: [],
        jobs: [],
        plans: [],
        accounts: [],
        approvals: 0,
        state: emptyPlannerState(now, TZ),
        errors: {},
      },
      TZ,
    );
    expect(live[live.length - 1].day).toBe("2026-12-20");
    expect(live[live.length - 1].tasks_done).toBe(1);
  });
});
