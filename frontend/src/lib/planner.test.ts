import { describe, expect, it } from "vitest";

import { dayKey, dueText, inOrder, progressOf, toField, weekOf } from "@/lib/planner";
import type { Task } from "@/lib/tasks";

const now = new Date(2026, 11, 20, 10, 0); // A Sunday.
const task = (over: Partial<Task>): Task => ({
  id: "1", project_id: null, title: "t", description: "", status: "todo", priority: "medium", category: null,
  deadline: null, completed_at: null, created_at: "", updated_at: "", ...over,
});
const at = (day: number, hour = 12) => new Date(2026, 11, day, hour).toISOString();

describe("planner", () => {
  it("starts the week on Monday, also on a Sunday and across a new year", () => {
    expect(weekOf(now).map(dayKey)).toEqual(["14", "15", "16", "17", "18", "19", "20"].map((d) => `2026-12-${d}`));
    expect(dayKey(weekOf(now, 2)[6])).toBe("2027-01-03");
  });
  it("puts the nearest deadline first, then what matters most, and leaves out what is finished", () => {
    const order = inOrder([
      task({ id: "someday" }), task({ id: "urgent", priority: "urgent" }), task({ id: "soon", deadline: at(21) }),
      task({ id: "done", status: "done", deadline: at(19) }),
    ]);
    expect(order.map((t) => t.id)).toEqual(["soon", "urgent", "someday"]);
  });
  it("counts today from what was finished today and what is due or late", () => {
    const tasks = [
      task({ status: "done", completed_at: at(20, 9) }), task({ status: "done", completed_at: at(19) }),
      task({ deadline: at(20, 18) }), task({ deadline: at(18) }), task({ deadline: at(22) }), task({}),
    ];
    expect(progressOf(tasks, now)).toEqual({ done: 1, total: 3 });
    expect(progressOf([], now)).toEqual({ done: 0, total: 0 });
  });
  it("names near days and leaves out the time of a whole-day deadline", () => {
    expect(dueText(new Date(2026, 11, 21, 23, 59).toISOString(), now)).toBe("Tomorrow");
    expect(dueText(at(20, 18), now)).toMatch(/^Today .*6/);
    expect(toField(at(20, 9))).toBe("2026-12-20T09:00");
  });
});
