/** Starts a real Ray against the stand-in, in a folder of its own. */
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const root = path.join(__dirname, "..");
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

async function until(check, what, limit = 8_000) {
  const end = Date.now() + limit;
  for (;;) {
    const value = await check();
    if (value) return value;
    if (Date.now() > end) throw new Error(`Timed out waiting for ${what}`);
    await pause(50);
  }
}

async function launch({ port, dir = fs.mkdtempSync(path.join(os.tmpdir(), "ray-companion-")), args = [], expect = true }) {
  const child = spawn(require("electron"), ["-r", path.join(__dirname, "companion-driver.cjs"), ...args, "."], {
    cwd: root, stdio: ["ignore", "pipe", "pipe", "ipc"],
    env: { ...process.env, RAY_DESKTOP_TEST_DIR: dir, RAY_DESKTOP_TEST_ORIGIN: `http://127.0.0.1:${port}` },
  });
  let noise = "";
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (data) => { noise = (noise + data).slice(-8_000); });
  const open = new Map();
  let next = 0;
  child.on("message", ({ id, value, error }) => { const wait = open.get(id); open.delete(id); if (error) wait?.fail(new Error(error)); else wait?.done(value); });
  child.on("exit", () => { for (const wait of open.values()) wait.fail(new Error(`Ray closed early.\n${noise}`)); });
  /** Run a step inside Ray's main process. */
  const run = (code) => new Promise((done, fail) => { const id = next++; open.set(id, { done, fail }); child.send({ id, code }, (error) => { if (error) fail(error); }); });
  const page = (code) => run(`return t.page(${JSON.stringify(code)})`);
  const stage = (name) => until(async () => (await page("document.body.dataset.stage")) === name, `the ${name} stage`);
  const ray = {
    dir, run, page, stage, noise: () => noise,
    signal: (name) => until(async () => (await page("document.body.dataset.signal")) === name, `the ${name} signal`),
    has: (text) => until(() => page(`document.body.innerText.includes(${JSON.stringify(text)})`), `“${text}”`),
    expand: async () => { await run("t.companion().webContents.send('ray:companion-command', 'expand')"); await stage("rail"); },
    press: async (key) => { await until(() => page(`(() => { const node = [...document.querySelectorAll("[data-key]")].find((item) => item.dataset.key === ${JSON.stringify(key)}); if (!node || node.disabled) return false; node.click(); return true; })()`), `the ${key} button`); },
    shot: async (file) => { await pause(650); fs.writeFileSync(file, Buffer.from(await run("return (await t.companion().webContents.capturePage()).toPNG().toString('base64')"), "base64")); },
    menu: (label) => run(`const items = t.electron.Menu.getApplicationMenu().items[0].submenu.items.find((item) => item.label === "Companion").submenu.items; const item = items.find((entry) => entry.label === ${JSON.stringify(label)}); if (!item) throw new Error("No such item among " + items.map((entry) => entry.label)); item.click(); return item.checked`),
    config: () => { try { return JSON.parse(fs.readFileSync(path.join(dir, "config.json"), "utf8")); } catch { return {}; } },
    quit: () => new Promise((done) => { if (child.exitCode !== null) { done(); return; } child.once("exit", done); run("t.electron.app.quit()").catch(() => {}); setTimeout(() => child.kill("SIGKILL"), 4_000).unref(); }),
  };
  if (!expect) { await until(() => run("return t.electron.app.isReady() && Boolean(t.electron.Menu.getApplicationMenu()?.items[0].label === 'Ray')").catch(() => false), "Ray", 20_000); return ray; }
  await until(() => run("return Boolean(t.companion() && t.companion().isVisible())").catch((error) => { if (child.exitCode !== null) throw error; return false; }), "the companion", 20_000);
  return ray;
}

module.exports = { launch, pause, until };
