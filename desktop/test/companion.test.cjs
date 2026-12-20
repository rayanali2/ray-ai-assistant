const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const core = require("../companion-core.cjs");
const { testRun, ORIGIN, isLocal } = require("../core.cjs");
const { silhouette } = require("../ui/companion-shape.js");
const { SCENES, uuid } = require("./companion-mock.cjs");

const NOW = Date.now();
const MIN = 60_000;
const at = (offset) => new Date(NOW + offset).toISOString();
const view = (scene, extra = {}) => core.viewOf({ snapshot: core.readPayload(scene), fetchedAt: NOW, ...extra }, NOW, "en-US");

test("the reply is cut down to what is shown, and private words never get through", () => {
  const read = core.readPayload(SCENES.needs());
  assert.equal(read.jobs.length, 2);
  assert.equal(read.approvals.length, 1);
  assert.doesNotMatch(JSON.stringify(read), /PRIVATE/);
  assert.doesNotMatch(JSON.stringify(view(SCENES.needs())), /PRIVATE/);
  for (const bad of [null, "", [], {}, { accounts: [], jobs: [] }, { accounts: {}, jobs: [], approvals: [] }]) assert.equal(core.readPayload(bad), null);
  const odd = core.readPayload({ accounts: [null, { name: "x", state: "new" }], jobs: [{ id: "../x", state: "running" }, { id: uuid(1), state: "unheard of" }, { id: uuid(2), title: "a\n b".repeat(200), state: "running", actions: ["cancel", "delete"] }], approvals: [{ id: 5 }] });
  assert.deepEqual([odd.accounts.length, odd.jobs.length, odd.approvals.length], [0, 1, 0]);
  assert.deepEqual(odd.jobs[0].actions, ["cancel"]);
  assert.equal(odd.jobs[0].title.length, 200);
});

test("the dot: offline beats needs you beats working beats idle", () => {
  for (const [scene, signal] of [["idle", "idle"], ["working", "working"], ["needs", "needs_you"]]) {
    const snapshot = core.readPayload(SCENES[scene]());
    assert.equal(core.signalOf(snapshot, null), signal);
    assert.equal(core.signalOf(snapshot, "backend"), "offline");
  }
  assert.equal(core.signalOf(null, null), "offline");
  const asked = { ...SCENES.idle(), jobs: SCENES.needs().jobs };
  assert.equal(core.signalOf(core.readPayload(asked), null), "needs_you");
  assert.equal(view(SCENES.needs()).needs, 2);
  assert.equal(view(SCENES.working()).headline, "Fix the login test, and 1 more");
  assert.equal(view(SCENES.idle()).headline, "Nothing running");
});

test("offline and old figures are kept, aged and marked", () => {
  const gone = view(SCENES.working(), { fetchedAt: NOW - 4 * MIN, failure: "unreachable" });
  assert.equal(gone.signal, "offline");
  assert.equal(gone.stale, true);
  assert.equal(gone.heard, "Last heard from 4 min ago");
  assert.equal(gone.accounts.length, 3);
  assert.equal(view(SCENES.idle(), { fetchedAt: NOW - core.STALE_AFTER - 1 }).stale, true);
  assert.equal(view(SCENES.idle()).stale, false);
  assert.equal(core.viewOf({}, NOW).headline, "Connecting to Ray");
});

test("an allowance is a figure or plainly unknown, never zero by accident", () => {
  const limit = (extra) => ({ used: 38.4, resetsAt: NOW + 90 * MIN, observedAt: NOW - 12 * MIN, expired: false, manual: false, ...extra });
  const good = core.allowance(limit(), NOW, "en-US");
  assert.deepEqual([good.known, good.left, good.text, good.age, good.old], [true, 62, "62% left", "Read 12 min ago", false]);
  assert.match(good.reset, /^Resets .*\d:\d\d/);
  assert.deepEqual(core.allowance(null, NOW), { known: false, left: null, text: "Not known", reset: "", age: "No reading yet" });
  for (const passed of [{ expired: true }, { resetsAt: NOW - 1 }]) {
    const over = core.allowance(limit(passed), NOW);
    assert.deepEqual([over.known, over.text, over.age], [false, "Not known", "Read 12 min ago"]);
  }
  assert.equal(core.allowance(limit({ resetsAt: null }), NOW).reset, "Reset time not known");
  assert.equal(core.allowance(limit({ used: 130 }), NOW).left, 0);
  assert.match(core.allowance(limit({ observedAt: NOW - 9 * 60 * MIN, manual: true }), NOW).age, /^You entered this 9 h ago, so it may have changed$/);
  const { accounts } = view(SCENES.idle());
  assert.deepEqual(accounts.map((item) => item.tightest), [29, 12, null]);
});

test("two Claude accounts carry distinct short labels and vendor metadata", () => {
  const { accounts } = view(SCENES.many());
  const main = accounts.find((item) => item.name === "claude_cli");
  const waterloo = accounts.find((item) => item.name === "claude_waterloo_cli");
  assert.equal(main.vendor, "claude");
  assert.equal(main.shortLabel, "Claude");
  assert.equal(main.secondary, false);
  assert.equal(waterloo.vendor, "claude");
  assert.equal(waterloo.shortLabel, "Waterloo");
  assert.equal(waterloo.secondary, true);
  assert.equal(core.vendorOf("codex_cli"), "openai");
  assert.equal(core.vendorOf("grok_cli"), "grok");
  assert.equal(core.vendorOf("devin_cli"), "devin");
  assert.equal(core.vendorOf("antigravity_cli"), "antigravity");
  assert.equal(core.shortLabelOf("antigravity_cli", "Antigravity"), "Neon");
});

test("ages and reset times in words", () => {
  assert.deepEqual([0, 59_000, 61_000, 3 * 60 * MIN, 25 * 60 * MIN, 72 * 60 * MIN].map((passed) => core.ago(NOW - passed, NOW)), ["just now", "just now", "1 min ago", "3 h ago", "1 day ago", "3 days ago"]);
  assert.equal(core.ago(null, NOW), "at an unknown time");
  assert.equal(core.ago(NOW + 5_000, NOW), "just now");
  const noon = new Date(2026, 5, 3, 12).getTime();
  assert.match(core.resetTime(noon + 90 * MIN, noon, "en-US"), /^1:30\sPM$/);
  assert.match(core.resetTime(noon + 48 * 60 * MIN, noon, "en-US"), /^Fri 12:00\sPM$/);
  assert.equal(core.resetTime(noon + 30 * 24 * 60 * MIN, noon, "en-US"), "Jul 3");
});

test("it looks often only while open, and not at all when nobody can see it", () => {
  const base = { visible: true, awake: true, expanded: false, working: false, failures: 0 };
  const delay = (extra) => core.refreshDelay({ ...base, ...extra });
  assert.equal(delay({ expanded: true }), 5_000);
  assert.equal(delay({ working: true }), 30_000);
  assert.equal(delay({}), 60_000);
  assert.equal(delay({ visible: false, expanded: true }), null);
  assert.equal(delay({ awake: false }), null);
  assert.deepEqual([1, 2, 3, 4, 5, 6, 50].map((failures) => delay({ failures })), [5_000, 10_000, 20_000, 40_000, 80_000, 120_000, 120_000]);
  assert.equal(delay({ failures: 9, expanded: true }), 30_000);
});

const DISPLAYS = [
  { id: 1, workArea: { x: 0, y: 33, width: 1512, height: 900 } },
  { id: 2, workArea: { x: 1512, y: -200, width: 2560, height: 1400 } },
];

test("it snaps to the nearest side edge of the display it is dropped on", () => {
  assert.deepEqual(core.snap({ x: 200, y: 483 }, DISPLAYS), { display: 1, edge: "left", along: 0.5 });
  assert.equal(core.snap({ x: 1400, y: 483 }, DISPLAYS).edge, "right");
  assert.deepEqual(core.snap({ x: 1600, y: 500 }, DISPLAYS), { display: 2, edge: "left", along: 0.5 });
  assert.deepEqual(core.snap({ x: 9_000, y: 9_000 }, DISPLAYS), { display: 2, edge: "right", along: 1 });
  assert.equal(core.nudge({ display: 1, edge: "right", along: 0.5 }, "left", DISPLAYS).edge, "left");
  assert.equal(core.nudge({ display: 1, edge: "right", along: 0 }, "up", DISPLAYS).along, 0);
  assert.ok(core.nudge({ display: 1, edge: "right", along: 0.5 }, "down", DISPLAYS).along > 0.5);
});

test("the window always stays inside a display that exists", () => {
  for (const display of [1, 2, 99, null]) for (const edge of ["left", "right"]) for (const along of [0, 0.02, 0.5, 1]) {
    const bounds = core.companionBounds({ display, edge, along }, DISPLAYS);
    const { workArea: area } = DISPLAYS.find((item) => item.id === display) ?? DISPLAYS[0];
    assert.ok(bounds.x >= area.x && bounds.x + bounds.width <= area.x + area.width);
    assert.ok(bounds.y >= area.y && bounds.y + bounds.height <= area.y + area.height);
    assert.equal(edge === "left" ? bounds.x : bounds.x + bounds.width, edge === "left" ? area.x : area.x + area.width);
    assert.ok(bounds.anchor >= 40 && bounds.anchor <= bounds.height - 40);
  }
  const small = core.companionBounds({ display: 1, edge: "right", along: 0.5 }, [{ id: 1, workArea: { x: 0, y: 0, width: 360, height: 480 } }]);
  assert.deepEqual([small.width, small.height], [360, 480]);
});

test("damaged preferences fall back to safe ones", () => {
  const usual = { enabled: true, onTop: true, fullscreen: false, place: { display: null, edge: "right", along: 0.4 } };
  for (const bad of [undefined, null, 4, "x", {}, { place: 3, fullscreen: "yes" }, { place: { edge: "top", along: NaN } }]) assert.deepEqual(core.readPrefs(bad), usual);
  const chosen = { enabled: false, onTop: false, fullscreen: true, place: { display: 2, edge: "left", along: 0.9 } };
  assert.deepEqual(core.readPrefs(JSON.parse(JSON.stringify(chosen))), chosen);
});

test("only well formed messages are read, and grave ones need a second step", () => {
  const id = uuid(1);
  assert.deepEqual(core.readMessage({ type: "job", id, action: "pause", extra: 1 }), { type: "job", id, action: "pause" });
  assert.deepEqual(core.readMessage({ type: "job", id, action: "cancel", confirmed: true }), { type: "job", id, action: "cancel" });
  assert.deepEqual(core.readMessage({ type: "approval", id, action: "approve", confirmed: true }), { type: "approval", id, action: "approve" });
  assert.deepEqual(core.readMessage({ type: "move", x: 1.5, y: 2, done: true }), { type: "move", x: 1.5, y: 2, done: true });
  for (const bad of [
    null, 1, "open", [], {}, { type: "quit" }, { type: "constructor" },
    { type: "job", id, action: "cancel" }, { type: "job", id, action: "cancel", confirmed: "true" }, { type: "job", id, action: "delete" }, { type: "job", id: `${id}/../x`, action: "pause" }, { type: "job", id: [id], action: "pause" },
    { type: "approval", id, action: "approve" }, { type: "approval", id, action: "approve", confirmed: 1 }, { type: "approval", id: "1", action: "reject" },
    { type: "move", x: NaN, y: 0, done: false }, { type: "move", x: 1e9, y: 0, done: false }, { type: "inside", inside: 1 }, { type: "expanded" }, { type: "nudge", direction: "in" },
    { type: "menu", x: "1", y: 1 }, { type: "shape", rects: [] }, { type: "shape", rects: [{ x: -1, y: 0, width: 1, height: 1 }] },
  ]) assert.equal(core.readMessage(bad), null, JSON.stringify(bad));
});

test("an action must still be offered by a fresh picture", () => {
  const state = { snapshot: core.readPayload(SCENES.needs()), fetchedAt: NOW, failure: null, acting: {} };
  const pause = { type: "job", id: uuid(1), action: "pause" };
  const approve = { type: "approval", id: uuid(101), action: "approve" };
  assert.equal(core.permitted(pause, state, NOW), true);
  assert.equal(core.permitted(approve, state, NOW), true);
  assert.equal(core.permitted({ ...pause, action: "resume" }, state, NOW), false);
  assert.equal(core.permitted({ ...approve, id: uuid(9) }, state, NOW), false);
  assert.equal(core.permitted(pause, { ...state, acting: { [uuid(1)]: "pause" } }, NOW), false);
  assert.equal(core.permitted(pause, { ...state, failure: "backend" }, NOW), false);
  assert.equal(core.permitted(pause, state, NOW + core.STALE_AFTER + 1), false);
  assert.equal(core.permitted(pause, { ...state, snapshot: null }, NOW), false);
});

test("no answer is not called a failure, and a refusal is not called a success", () => {
  const approve = { type: "approval", action: "approve" };
  assert.equal(core.outcomeOf(approve, 200).tone, "ok");
  assert.equal(core.outcomeOf(approve, null).tone, "unsure");
  assert.equal(core.outcomeOf(approve, 404).text, "That request was already decided.");
  assert.match(core.outcomeOf(approve, 500).text, /^Approved, but/);
  assert.equal(core.outcomeOf({ type: "job", action: "cancel" }, 409).tone, "bad");
  for (const action of ["pause", "resume", "cancel"]) assert.ok(core.outcomeOf({ type: "job", action }, 200).text);
});

test("the outline starts and ends on the edge, mirrors, and stays a single line", () => {
  const rail = { top: 100, bottom: 400, out: 104, reach: 0, from: 0, to: 0 };
  const right = silhouette({ width: 420, edge: "right" }, rail);
  const left = silhouette({ width: 420, edge: "left" }, rail);
  assert.match(right, /^M420 86.*420 414Z$/);
  assert.match(left, /^M0 86.*0 414Z$/);
  const corners = (shape) => shape.split("Q").length - 1;
  assert.equal(corners(right), 4);
  assert.equal(corners(silhouette({ width: 420, edge: "right" }, { ...rail, reach: 300, from: 200, to: 300 })), 8);
  assert.equal(corners(silhouette({ width: 420, edge: "right" }, { ...rail, reach: 300, from: 100, to: 300 })), 6, "lined up with the top");
  for (const reach of [0, 0.6, 5, 300]) assert.doesNotMatch(silhouette({ width: 420, edge: "right" }, { ...rail, reach, from: 60, to: 460 }), /NaN|Infinity/);
});

test("every text colour passes AA on both grounds, and marks pass 3 to 1", () => {
  const css = fs.readFileSync(path.join(__dirname, "../ui/companion.css"), "utf8");
  const token = (name) => css.match(new RegExp(`--${name}: (#[0-9a-f]{6})`))[1];
  const light = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)).reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);
  const contrast = (a, b) => { const [x, y] = [light(a), light(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  for (const ground of ["ground", "raised"]) for (const ink of ["ink", "muted", "amber", "clay", "forest"]) assert.ok(contrast(token(ink), token(ground)) >= 4.5, `${ink} on ${ground}`);
  assert.ok(contrast(token("ink"), token("deep")) >= 4.5);
  assert.ok(contrast(token("ink"), token("line")) >= 4.5);
  assert.ok(contrast(token("ink"), "#27604b") >= 4.5);
  assert.ok(contrast(token("ground"), token("amber")) >= 4.5);
  assert.ok(contrast(token("forest"), token("line")) >= 3);
});

test("the page may load only its own files, and the bridge offers only named steps", () => {
  const html = fs.readFileSync(path.join(__dirname, "../ui/companion.html"), "utf8");
  assert.match(html, /default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'none'/);
  assert.doesNotMatch(html, /style=|\son[a-z]+=|https?:/);
  let bridge;
  const sent = [];
  require("node:vm").runInNewContext(fs.readFileSync(path.join(__dirname, "../companion-preload.cjs"), "utf8"), {
    require: () => ({ contextBridge: { exposeInMainWorld: (_name, value) => { bridge = value; } }, ipcRenderer: { invoke: (...args) => sent.push(args), on: () => {} } }),
  });
  bridge.approval(uuid(1), "approve", true);
  bridge.talk();
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [["ray:companion", { type: "approval", id: uuid(1), action: "approve", confirmed: true }], ["ray:companion", { type: "talk" }]]);
  assert.ok(sent.every(([, message]) => core.readMessage(message)));
  assert.equal("send" in bridge || "invoke" in bridge, false);
});

test("a test run can never redirect a packaged Ray", () => {
  const env = { RAY_DESKTOP_TEST_DIR: "/tmp/x", RAY_DESKTOP_TEST_ORIGIN: "http://127.0.0.1:4555" };
  assert.deepEqual(testRun(env, false), { dir: "/tmp/x", origin: "http://127.0.0.1:4555" });
  assert.equal(testRun(env, true), null);
  assert.equal(testRun({}, false), null);
  assert.equal(testRun({ RAY_DESKTOP_TEST_ORIGIN: env.RAY_DESKTOP_TEST_ORIGIN }, false), null);
  for (const origin of ["http://evil.example:3000", "http://127.0.0.1:3000@evil.example", "https://127.0.0.1:3000"]) assert.equal(testRun({ ...env, RAY_DESKTOP_TEST_ORIGIN: origin }, false).origin, ORIGIN);
  assert.equal(isLocal("http://127.0.0.1:4555/x", "http://127.0.0.1:4555"), true);
});
