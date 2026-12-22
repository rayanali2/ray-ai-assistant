import { describe, expect, it } from "vitest";
import { describeOutcome, describeRequest } from "./approvals";

describe("approval wording", () => {
  it("says who would change which project, and the task", () => {
    expect(describeRequest("providers.change_project", { project: "Demo", task: "Fix it", provider: "codex_cli", route: { model: "gpt-x", effort: "high", reason: "You asked for ChatGPT." } })).toEqual({
      title: "Let ChatGPT change Demo on a new branch?",
      details: [["Task", "Fix it"], ["By", "ChatGPT (gpt-x, high effort). You asked for ChatGPT."]],
    });
    expect(describeRequest("ray.repair", { provider: "claude_waterloo_cli", task: "x" }).title).toBe("Let Claude (Waterloo) work on Ray in a separate copy?");
  });
  it("shows each task of a plan on its own line", () => {
    expect(describeRequest("plans.start", { plan: "id", title: "Launch", tasks: ["Write it", "Test it"] })).toEqual({
      title: "Start “Launch”?",
      details: [["Title", "Launch"], ["Tasks", "Write it\nTest it"]],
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

describe("approval wording for mail, other apps, pages and Instinct", () => {
  it("shows the recipient in the title, and the subject and the whole body", () => {
    expect(describeRequest("email.draft", { to: "a@b.ca", subject: "Hello", body: "Line one\nLine two", thread: "" })).toEqual({
      title: "Save a draft to a@b.ca in Gmail? It will not be sent.",
      details: [["Subject", "Hello"], ["Body", "Line one\nLine two"]],
    });
  });
  it("names the app, the action and the text", () => {
    const typed = describeRequest("mac.act", { app: "Notes", action: "type", target: "T4", text: "Buy milk" });
    expect(typed.title).toBe("Type in Notes?");
    expect(typed.details).toEqual([["App", "Notes"], ["Action", "type"], ["Target", "T4"], ["Text", "Buy milk"]]);
    expect(describeRequest("mac.act", { app: "Notes", action: "open", target: "", text: "" }).title).toBe("Open Notes?");
    expect(describeRequest("mac.look", { app: "Mail" }).title).toBe("Read the window of Mail?");
  });
  it("names the element on the page", () => {
    expect(describeRequest("browser.act", { action: "fill", target: "3_1", label: "textbox “Name”", text: "Sam" }).title).toBe("Fill “textbox “Name”” on the open page?");
  });
  it("says that a message to Instinct is only opened", () => {
    const { title, details } = describeRequest("instinct.handoff", { company: "Acme", role: "Intern", link: "https://acme.example/1", notes: "", message: "Please look" });
    expect(title).toBe("Open a message to Instinct about Intern at Acme? You send it.");
    expect(details.map(([name]) => name)).toContain("Message");
  });
});

describe("approval outcome", () => {
  it("uses what the tool says plainly, so a prepared message is not called done", () => {
    expect(describeOutcome({ message: "That's done.", invocation: { result: { say: "Opened. NOT sent: press send." } } })).toBe("Opened. NOT sent: press send.");
  });
  it("does not say that background work has started", () => {
    const text = describeOutcome({ message: "That's done.", invocation: { result: { job: "1", title: "Fix it" } } });
    expect(text).toContain("“Fix it” is handed over");
    expect(text).not.toMatch(/started “|done/i);
  });
  it("uses the server's message for every other tool", () => {
    expect(describeOutcome({ message: "Task created ran successfully.", invocation: { result: {} } })).toBe("Task created ran successfully.");
  });
});
