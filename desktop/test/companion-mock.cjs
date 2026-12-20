/** A stand-in for Ray's web app that speaks only what the companion uses. */
const http = require("node:http");

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const iso = (minutes) => new Date(Date.now() + minutes * 60_000).toISOString();
const limit = (used, resets, read, extra = {}) => ({ key: "k", label: "l", used_percent: used, resets_at: resets === null ? null : iso(resets), source: "reported", observed_at: iso(-read), expired: false, ...extra });
const account = (name, label, short, week, state = "connected") => ({ name, label, state, short, week });
const job = (n, title, state, activity, provider = "Claude", minutes = 2) => ({
  id: uuid(n), title, provider, state, activity, updated_at: iso(-minutes), request: "PRIVATE the person's own words",
  actions: ["queued", "running"].includes(state) ? ["pause", "cancel"] : ["paused", "interrupted", "needs_you"].includes(state) ? ["resume", "cancel"] : state === "failed" ? ["resume"] : [],
});
const approval = (n, summary, consequence, tool = "providers.change_project") => ({ id: uuid(n), tool, summary, consequence, decide_here: tool !== "email.send", created_at: iso(-4), payload: { body: "PRIVATE message" } });

const ACCOUNTS = () => [
  account("claude_cli", "Claude", limit(38, 95, 12), limit(71, 60 * 70, 12)),
  account("codex_cli", "ChatGPT", limit(9, 200, 3), limit(88, 60 * 30, 3)),
  account("gemini", "Gemini", null, null, "untested"),
];
const CHANGE = () => approval(101, "Claude wants to change ray-site", "Works in a separate copy on a new branch. Your files and main are not touched.");

const SCENES = {
  idle: () => ({ accounts: ACCOUNTS(), jobs: [job(3, "Tidy the README", "done", "Opened a pull request", "Claude", 190)], approvals: [] }),
  working: () => ({ accounts: ACCOUNTS(), jobs: [job(1, "Fix the login test", "running", "Running the tests"), job(2, "Compare three calendar apps", "queued", "", "Grok", 1), job(3, "Tidy the README", "paused", "Paused. Its files are kept.", "ChatGPT", 45), job(4, "Update the icons", "failed", "The build did not pass.", "Claude", 300)], approvals: [] }),
  needs: () => ({ accounts: ACCOUNTS(), jobs: [job(1, "Fix the login test", "running", "Running the tests"), job(5, "Plan the study week", "needs_you", "Which exam comes first?", "Claude", 9)], approvals: [CHANGE()] }),
  many: () => ({
    accounts: [
      account("claude_cli", "Claude", limit(38, 95, 12), limit(71, 60 * 70, 12)),
      account("claude_waterloo_cli", "Waterloo Claude", limit(14, 180, 5), limit(42, 60 * 96, 5)),
      account("codex_cli", "ChatGPT", limit(100, 200, 3), limit(88, 60 * 30, 3)),
      account("grok_cli", "Grok", limit(20, -5, 400, { expired: true }), limit(52, 60 * 100, 60 * 9)),
      account("devin_cli", "Devin", null, limit(5, null, 60 * 30, { source: "manual" })),
      account("gemini", "Gemini", null, null, "untested"),
      account("antigravity_cli", "Antigravity with a very long account name", limit(61, 40, 1), null, "failing"),
      account("ollama", "Ollama", null, null),
      account("other", "Another one", limit(0, 290, 1), limit(1, 60 * 160, 1)),
    ],
    jobs: [job(1, "Rewrite the weekly planning view so that deadlines from the calendar and the course pages line up, and check it on a narrow window as well as on the big screen at home", "running", "Reading frontend/src/components/weekly-planning-view-with-a-long-file-name.tsx and 14 others", "Antigravity with a very long account name"), ...[2, 3, 4, 6, 7, 8].map((n) => job(n, `Job number ${n}`, ["running", "queued", "interrupted", "cancelled", "done", "failed"][n % 6], "Something is going on", "Grok", n * 20))],
    approvals: [approval(101, "Claude wants to change a-project-with-a-remarkably-long-name-that-does-not-break-anywhere", "Works in a separate copy on a new branch. Your files and main are not touched."), approval(102, "FirstMate wants to start work on ray-site", "Its workers use your accounts and open a pull request. Nothing is merged."), approval(103, "Send email", "Open Ray to read exactly what it would do.", "email.send")],
    workspace: "Internship applications",
  }),
};

function createMock() {
  const mock = {
    scene: SCENES.idle(), down: false, broken: false, approveDelay: 0, lost: false, calls: [], heard: 0,
    set(name) { mock.scene = SCENES[name](); },
    count: (path) => mock.calls.filter((item) => item.path === path).length,
  };
  const server = http.createServer((request, response) => {
    let text = "";
    request.on("data", (part) => { text += part; });
    request.on("end", async () => {
      const path = new URL(request.url, "http://x").pathname;
      mock.calls.push({ method: request.method, path, body: text, at: Date.now() });
      const reply = (status, value) => { response.writeHead(status, { "Content-Type": "application/json" }); response.end(JSON.stringify(value)); };
      if (path === "/heard") { mock.heard += 1; reply(200, {}); return; }
      if (path === "/") {
        response.writeHead(200, { "Content-Type": "text/html" });
        response.end('<!doctype html><title>Ray</title><body style="background:#0c1210;color:#e9ece7"><h1>Stand-in for Ray</h1><script>window.rayDesktop?.onListen(() => fetch("/heard", { method: "POST" }))</script>');
        return;
      }
      if (mock.broken) { reply(502, { detail: "Ray's backend is not reachable." }); return; }
      if (path === "/api/companion") { reply(200, { generated_at: iso(0), workspace: "", ...mock.scene }); return; }
      if (path === "/api/providers/limits/refresh") {
        for (const item of mock.scene.accounts) for (const key of ["short", "week"]) if (item[key]) Object.assign(item[key], { observed_at: iso(0) });
        reply(200, []); return;
      }
      const [, , kind, id, action] = path.split("/");
      if (kind === "approvals") {
        if (mock.lost) { response.writeHead(500); response.end("Internal Server Error"); return; }
        if (action === "approve") await new Promise((done) => setTimeout(done, mock.approveDelay));
        const known = mock.scene.approvals.some((item) => item.id === id);
        mock.scene.approvals = mock.scene.approvals.filter((item) => item.id !== id);
        reply(known ? 200 : 404, { message: "That's done." }); return;
      }
      if (kind === "jobs") {
        const item = mock.scene.jobs.find((entry) => entry.id === id);
        if (!item?.actions.includes(action)) { reply(409, { detail: "no" }); return; }
        Object.assign(item, { state: { pause: "paused", resume: "running", cancel: "cancelled" }[action], actions: { pause: ["resume", "cancel"], resume: ["pause", "cancel"], cancel: [] }[action], updated_at: iso(0) });
        reply(200, item); return;
      }
      reply(404, {});
    });
  });
  mock.listen = (port = 0) => new Promise((done, fail) => { server.once("error", fail); server.listen(port, "127.0.0.1", () => { mock.port = server.address().port; done(mock.port); }); });
  mock.close = () => new Promise((done) => { server.close(done); server.closeAllConnections(); });
  return mock;
}

module.exports = { createMock, SCENES, uuid };
