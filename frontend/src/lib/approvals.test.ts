import { describe, expect, it } from "vitest";
import { describeOutcome, describeRequest } from "./approvals";

describe("approval wording", () => {
  it("says who would change which project, and the task", () => {
    expect(describeRequest("providers.change_project", { project: "Demo", task: "Fix it", provider: "codex_cli" })).toEqual({
      title: "Let ChatGPT change Demo on a new branch?",
      details: [["Task", "Fix it"]],
    });
  });
  it("hides no value of any other tool", () => {
    expect(describeRequest("calendar.create", { title: "Dentist", attendees: ["a"], notes: null })).toEqual({
      title: "Create event?",
      details: [["Title", "Dentist"], ["Attendees", '["a"]']],
    });
  });
  it("reads like a sentence, with dates a person can read", () => {
    const { title, details } = describeRequest("tasks.create", { title: "Buy milk", deadline: "2026-12-20T12:00:00" });
    expect(title).toBe("Create task?");
    expect(details[1]?.[1]).toContain("Sunday");
    expect(details[1]?.[1]).toContain("December 20");
    expect(describeRequest("tasks.update", { task_id: "a-1", status: "done" }, { task_id: "Buy milk" }).details).toEqual([["Task", "Buy milk"], ["Status", "done"]]);
    const event = { title: "Dentist", end_time: "late", start_time: "early" };
    expect(describeRequest("calendar.create", event).details.map(([name]) => name)).toEqual(["Title", "Start time", "End time"]);
    expect(describeRequest("content.create_idea", {}).title).toBe("Create idea?");
  });
});

describe("approval outcome", () => {
  it("says where a change is, and that it is not merged", () => {
    const text = describeOutcome({ invocation: { result: { answer: "Done it.", branch: "ray/x", folder: "/tmp/x" } } });
    expect(text).toContain("Done it.");
    expect(text).toContain("`ray/x`");
    expect(text).toContain("Nothing is committed or merged");
  });
  it("admits when nothing changed", () => {
    expect(describeOutcome({ invocation: { result: { answer: "No need." } } })).toContain("No files were changed");
  });
  it("uses the server's message for every other tool", () => {
    expect(describeOutcome({ message: "Task created ran successfully.", invocation: { result: {} } })).toBe("Task created ran successfully.");
  });
});
