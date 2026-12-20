/**
 * Drives a real Ray against a stand-in for its web app: `pnpm test:companion`.
 * `--shots <folder>` also saves a picture of every state, at 1x and 2x.
 *
 * It has its own folder and port, and starts none of Ray's services. The companion does appear
 * on screen, but takes no focus unless RAY_DESKTOP_TEST_FOCUS=1, which also tests focus.
 */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createMock, uuid } = require("./companion-mock.cjs");
const { launch, pause, until } = require("./companion-rig.cjs");

const DOT = "(() => { const box = document.getElementById('dot').getBoundingClientRect(); return { x: box.left + box.width / 2, y: box.top + box.height / 2 }; })()";
const text = "document.getElementById('detail').innerText";
const mouse = (ray, type, { x, y }) => ray.run(`t.mouse(${JSON.stringify(type)}, ${x}, ${y})`);
const acts = (mock) => mock.calls.filter((call) => call.method === "POST" && call.path !== "/heard").map((call) => call.path);

async function steps() {
  const mock = createMock();
  const port = await mock.listen();
  let ray = await launch({ port });
  const check = async (name, work) => { await work(); console.log(`ok  ${name}`); };
  const look = () => ray.page("rayCompanion.retry()");
  try {
    await check("launches as a dot, unfocused, with clicks passing through", async () => {
      await ray.stage("dot");
      await ray.signal("idle");
      assert.deepEqual(await ray.run("const w = t.companion(); return [w.isFocused(), w.isFocusable(), w.passing, w.isAlwaysOnTop(), w.isFullScreenable()]"), [false, false, true, true, false]);
      assert.equal(await ray.run("return t.main() === undefined"), true);
    });

    await check("only the drawn shape takes the pointer, and hovering shows the activity", async () => {
      mock.set("working");
      await look();
      const spot = await ray.page(DOT);
      await mouse(ray, "mouseMove", spot);
      await until(() => ray.run("return t.companion().passing === false"), "the dot to take the pointer");
      await until(() => ray.page("document.body.hasAttribute('data-peek')"), "the activity line");
      assert.match(await ray.page("document.getElementById('peek').textContent"), /Fix the login test/);
      await mouse(ray, "mouseMove", { x: spot.x - 10, y: spot.y - 120 });
      await until(() => ray.run("return t.companion().passing === true"), "clicks to pass again");
      assert.equal(await ray.page("document.body.hasAttribute('data-peek')"), false);
    });

    await check("a click opens the rail, and Escape steps back out", async () => {
      const spot = await ray.page(DOT);
      for (const type of ["mouseMove", "mouseDown", "mouseUp"]) await mouse(ray, type, spot);
      await ray.stage("rail");
      assert.equal(await ray.run("return t.companion().isFocusable()"), true);
      await ray.press("work");
      await ray.stage("detail");
      await ray.run("t.key('Escape')");
      await ray.stage("rail");
      await ray.run("t.key('Escape')");
      await ray.stage("dot");
      assert.equal(await ray.run("return t.companion().isFocusable()"), false);
    });

    await check("allowances: figures, resets, ages and unknowns", async () => {
      await ray.expand();
      await ray.press("account:claude_cli");
      const claude = await ray.page(text);
      for (const part of ["62% left", "29% left", "Resets", "Read 12 min ago"]) assert.ok(claude.includes(part), part);
      await ray.press("account:gemini");
      assert.match(await ray.page(text), /Not known[\s\S]*No reading yet/);
      assert.equal(mock.count("/api/providers/limits/refresh"), 0, "never read without being asked");
      await ray.press("account:claude_cli");
      await ray.press("limits");
      await ray.has("Read just now");
      assert.equal(mock.count("/api/providers/limits/refresh"), 1);
    });

    await check("job changes arrive by themselves while open", async () => {
      await ray.press("work");
      mock.scene.jobs[0].activity = "Opening a pull request";
      await ray.has("Opening a pull request");
    });

    await check("pause and resume act at once, cancel asks first", async () => {
      await ray.press(`pause:${uuid(1)}`);
      await ray.has("Paused. Its files are kept.");
      await ray.press(`resume:${uuid(1)}`);
      await ray.has("Going on with it.");
      const before = acts(mock).length;
      await ray.press(`ask:${uuid(1)}`);
      await ray.has("It cannot be started again.");
      assert.equal(await ray.page("document.activeElement.textContent"), "Keep it");
      await ray.press(`yes:${uuid(1)}`);
      await pause(200);
      assert.equal(acts(mock).length, before, "a double click decides nothing");
      await pause(400);
      await ray.press(`yes:${uuid(1)}`);
      await ray.has("Cancelled. Its files are kept on its branch.");
      assert.equal(acts(mock).at(-1), `/api/jobs/${uuid(1)}/cancel`);
    });

    await check("an approval goes round: summary, consequence, second click, slow answer", async () => {
      mock.set("needs");
      mock.approveDelay = 1_500;
      await look();
      await ray.signal("needs_you");
      await ray.press("needs");
      await ray.has("Your files and main are not touched.");
      const before = acts(mock).length;
      await ray.press(`ask:${uuid(101)}`);
      await ray.has("Approve this?");
      assert.equal(acts(mock).length, before);
      await pause(500);
      await ray.press(`yes:${uuid(101)}`);
      await ray.has("This can take a few minutes");
      await ray.has("Approved and done.");
      const sent = mock.calls.find((call) => call.path === `/api/approvals/${uuid(101)}/approve`);
      assert.deepEqual(JSON.parse(sent.body), { always_allow: false });
      await until(() => ray.page("!document.body.innerText.includes('Claude wants to change')"), "the request to go");
    });

    await check("a request decided elsewhere is not claimed as done", async () => {
      mock.set("needs");
      await look();
      await ray.has("Claude wants to change ray-site");
      await ray.page(`void rayCompanion.approval("${uuid(77)}", "reject", false)`);
      await ray.has("nothing was done");
      assert.equal(mock.count(`/api/approvals/${uuid(77)}/reject`), 0);
      mock.lost = true;
      await ray.press(`reject:${uuid(101)}`);
      await ray.has("No answer yet.");
      mock.lost = false;
      await ray.press(`reject:${uuid(101)}`);
      await ray.has("Rejected. It did not run.");
    });

    await check("private words are nowhere in the page, and the page has no way out", async () => {
      assert.doesNotMatch(await ray.page("document.documentElement.outerHTML"), /PRIVATE/);
      assert.equal(await ray.page(`fetch("http://127.0.0.1:${port}/").then(() => "open", () => "blocked")`), "blocked");
      assert.equal(await ray.page("typeof require + typeof process"), "undefinedundefined");
      assert.equal(await ray.page("window.open('http://127.0.0.1') === null"), true);
      assert.equal(await ray.page("navigator.mediaDevices?.getUserMedia({ audio: true }).then(() => 'open', () => 'blocked') ?? 'blocked'"), "blocked");
      await ray.page("void (location.href = 'http://127.0.0.1/')");
      await pause(200);
      assert.match(await ray.page("location.href"), /companion\.html$/);
    });

    await check("Talk brings Ray forward and starts listening there", async () => {
      await ray.press("talk");
      await ray.stage("dot");
      await until(() => mock.heard === 1, "the listen event in a new window");
      await until(() => ray.run("return t.main()?.isVisible() === true"), "Ray's window");
      assert.equal(await ray.run("return t.main().webContents.executeJavaScript('typeof window.rayCompanion')"), "undefined");
      await ray.expand();
      await ray.press("talk");
      await until(() => mock.heard === 2, "the listen event in an open window");
    });

    await check("Open Ray shows the hidden window again", async () => {
      await ray.run("t.main().hide()");
      await ray.expand();
      await ray.press("open");
      await until(() => ray.run("return t.main().isVisible()"), "Ray's window");
      assert.equal(mock.heard, 2, "opening does not listen");
      await ray.run("t.main().hide()");
    });

    await check("hides and comes back, and does not look while hidden", async () => {
      await ray.expand();
      await ray.menu("Hide companion");
      await until(() => ray.run("return !t.companion().isVisible()"), "it to hide");
      await pause(300);
      const before = mock.count("/api/companion");
      await pause(6_000);
      assert.equal(mock.count("/api/companion"), before);
      await ray.menu("Show companion");
      await until(() => ray.run("return t.companion().isVisible()"), "it to return");
      await ray.stage("dot");
      await until(() => mock.count("/api/companion") > before, "a fresh look");
    });

    await check("a locked screen stops the looking, and unlocking starts it", async () => {
      await ray.expand();
      await ray.run("t.electron.powerMonitor.emit('lock-screen')");
      await pause(300);
      const before = mock.count("/api/companion");
      await ray.run("t.electron.powerMonitor.emit('resume')");
      await pause(5_500);
      assert.equal(mock.count("/api/companion"), before);
      await ray.run("t.electron.powerMonitor.emit('unlock-screen')");
      await until(() => mock.count("/api/companion") > before, "a fresh look");
    });

    await check("backend gone: last figures kept and marked, actions off, then back", async () => {
      mock.set("working");
      await look();
      await ray.press("work");
      mock.broken = true;
      await look();
      await ray.signal("offline");
      assert.match(await ray.page(text), /backend is not answering[\s\S]*Last heard from/);
      assert.match(await ray.page(text), /Fix the login test/);
      assert.equal(await ray.page("[...document.querySelectorAll('#detail .button')].every((item) => item.disabled)"), true);
      assert.equal(await ray.page("document.querySelector('[data-key=talk]').disabled"), true);
      const before = acts(mock).length;
      await ray.page(`void rayCompanion.job("${uuid(1)}", "pause", false)`);
      await pause(300);
      assert.equal(acts(mock).length, before);
      await mock.close();
      await look();
      await ray.press("offline");
      await ray.has("Ray is not running");
      mock.broken = false;
      await mock.listen(port);
      await ray.press("retry");
      await ray.signal("working");
    });

    await check("drags along and between edges, and turns into a dot while moving", async () => {
      await ray.run("t.key('Escape')");
      await ray.run("t.companion().webContents.send('ray:companion-command', 'collapse')");
      await ray.stage("dot");
      await pause(500);
      const area = await ray.run("return t.electron.screen.getPrimaryDisplay().workArea");
      const drag = async (toX, toY) => {
        const spot = await ray.page(DOT);
        await mouse(ray, "mouseMove", spot);
        await mouse(ray, "mouseDown", spot);
        for (const part of [0.3, 0.7, 1]) {
          await ray.run(`const [left, top] = t.companion().getPosition(); const x = ${toX}, y = ${toY}; t.mouse("mouseMove", x - left, y - top, { modifiers: ["leftButtonDown"] })`);
          await pause(60 * part);
        }
        await ray.run(`const [left, top] = t.companion().getPosition(); t.mouse("mouseUp", ${toX} - left, ${toY} - top)`);
        await pause(150);
      };
      await drag(area.x + 60, area.y + Math.round(area.height * 0.7));
      assert.equal(await ray.run("return t.companion().getBounds().x"), area.x);
      assert.equal(await ray.page("document.body.dataset.edge"), "left");
      const saved = ray.config().companion.place;
      assert.equal(saved.edge, "left");
      assert.ok(Math.abs(saved.along - 0.7) < 0.01, String(saved.along));
      await ray.stage("dot");
      await pause(400);
      await drag(area.x + area.width - 5, area.y + area.height + 500);
      const bounds = await ray.run("return t.companion().getBounds()");
      assert.equal(bounds.x + bounds.width, area.x + area.width);
      assert.ok(bounds.y + bounds.height <= area.y + area.height);
      assert.equal(ray.config().companion.place.along, 1);
      await pause(400);
      await drag(area.x + 3, area.y + Math.round(area.height * 0.25));
    });

    await check("moves by keyboard from the grip", async () => {
      await ray.expand();
      await ray.page("document.getElementById('grip').focus()");
      const before = ray.config().companion.place.along;
      await ray.run("t.key('Down')");
      await until(() => ray.config().companion.place.along > before, "it to move");
      assert.equal(await ray.page("document.activeElement.id"), "grip");
    });

    await check("comes back after a relaunch, in the same place with the same choices", async () => {
      await ray.menu("Keep on top");
      assert.equal(await ray.run("return t.companion().isAlwaysOnTop()"), false);
      await ray.menu("Show over full screen apps");
      const { place, onTop, fullscreen } = ray.config().companion;
      assert.deepEqual([onTop, fullscreen], [false, true]);
      const bounds = await ray.run("return t.companion().getBounds()");
      const { dir } = ray;
      await ray.quit();
      ray = await launch({ port, dir });
      assert.deepEqual(await ray.run("return t.companion().getBounds()"), bounds);
      assert.deepEqual(ray.config().companion.place, place);
      assert.equal(await ray.run("return t.companion().isAlwaysOnTop()"), false);
      await until(async () => (await ray.page("document.body.dataset.edge")) === "left", "the left edge");
    });

    await check("turned off, it stays off after a relaunch until turned on", async () => {
      await ray.menu("Turn off companion");
      await until(() => ray.run("return t.companion() === undefined"), "it to go");
      const { dir } = ray;
      await ray.quit();
      ray = await launch({ port, dir, expect: false });
      await pause(800);
      assert.equal(await ray.run("return t.companion() === undefined"), true);
      assert.equal(await ray.run("return t.electron.globalShortcut.isRegistered('Alt+Shift+Space')"), false);
      await ray.menu("Turn on companion");
      await until(() => ray.run("return t.companion()?.isVisible() === true"), "it to return");
    });

    if (process.env.RAY_DESKTOP_TEST_FOCUS) {
      await check("takes the keyboard only when opened, gives it back, and closes when you look away", async () => {
        const focused = () => ray.run("return t.companion().isFocused()");
        assert.equal(await focused(), false);
        await ray.expand();
        await until(focused, "the keyboard");
        await ray.run("t.key('Escape')");
        await ray.stage("dot");
        await until(async () => !(await focused()), "the keyboard to go back");
        await ray.expand();
        await until(focused, "the keyboard");
        await ray.run("t.companion().blur()");
        await ray.stage("dot");
      });
    }
    await ray.quit();

    await check("with reduced motion the shape changes at once", async () => {
      mock.set("working");
      ray = await launch({ port, args: ["--force-prefers-reduced-motion"] });
      await ray.signal("working");
      assert.equal(await ray.page("go('rail'); now.out === goal.out && now.top === goal.top && frame === 0"), true);
      assert.equal(await ray.page("[...document.querySelectorAll('#rail .mark[data-mark=working] .solid')].every((part) => part.classList.contains('lit'))"), true);
      await ray.quit();
    });
  } finally {
    await ray.quit();
    await mock.close();
  }
}

/** Pictures of the companion's own window, for looking at. */
async function pictures(folder) {
  fs.mkdirSync(folder, { recursive: true });
  const mock = createMock();
  const port = await mock.listen();
  try {
    for (const [scale, extra] of [[1, []], [2, []], [2, ["--force-prefers-reduced-motion"]]]) {
      const ray = await launch({ port, args: [`--force-device-scale-factor=${scale}`, ...extra] });
      const shot = (name) => ray.shot(path.join(folder, `${name}${extra.length ? "-reduced" : ""}@${scale}x.png`));
      const scene = async (name) => { mock.set(name); await ray.page("rayCompanion.retry()"); };
      for (const name of ["idle", "working", "needs"]) { await scene(name); await shot(`dot-${name}`); }
      await mouse(ray, "mouseMove", await ray.page(DOT));
      await pause(300);
      await shot("peek");
      await mouse(ray, "mouseMove", { x: 10, y: 10 });
      mock.broken = true;
      await ray.page("rayCompanion.retry()");
      await shot("dot-offline");
      mock.broken = false;
      for (const name of ["idle", "working", "needs"]) { await scene(name); await ray.expand().catch(() => {}); await shot(`rail-${name}`); }
      await ray.press("needs");
      await shot("detail-needs");
      await ray.press(`ask:${uuid(101)}`);
      await shot("detail-approve");
      await ray.page("back()");
      await scene("working");
      await ray.press("work");
      await shot("detail-work");
      await ray.press(`ask:${uuid(1)}`);
      await shot("detail-cancel");
      await ray.press("account:claude_cli");
      await shot("detail-account");
      await ray.press("account:gemini");
      await shot("detail-unknown");
      mock.broken = true;
      await ray.page("rayCompanion.retry()");
      await ray.press("account:claude_cli");
      await shot("detail-stale");
      await ray.press("offline");
      await shot("detail-offline");
      mock.broken = false;
      await scene("many");
      await ray.press("needs");
      await shot("many-needs");
      await ray.press("work");
      await shot("many-work");
      await ray.press("account:antigravity_cli");
      await shot("many-account");
      await ray.page("rayCompanion.nudge('left')");
      await ray.press("account:grok_cli");
      await shot("many-left");
      await ray.quit();
    }
  } finally { await mock.close(); }
}

const at = process.argv.indexOf("--shots");
(at > 0 ? pictures(path.resolve(process.argv[at + 1])) : steps()).catch((error) => { console.error(error); process.exitCode = 1; });
