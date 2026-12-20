const { BrowserWindow, Menu, globalShortcut, ipcMain, powerMonitor, screen, session } = require("electron");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { companionBounds, nudge, outcomeOf, permitted, readMessage, readPayload, readPrefs, refreshDelay, snap, viewOf } = require("./companion-core.cjs");

const HOTKEY = "Alt+Shift+Space";
const PAGE = path.join(__dirname, "ui/companion.html");
const PAGE_URL = pathToFileURL(PAGE).href;

/**
 * The small companion at the edge of the screen.
 *
 * Its page draws and nothing else: no network, no microphone, no credentials. This side
 * asks Ray's own web app, which adds the token itself.
 */
function createCompanion({ origin, saved, save, openRay, talk, log, changed }) {
  let prefs = readPrefs(saved);
  let win = null;
  let hidden = false;
  let expanded = false;
  let asleep = false;
  let locked = false;
  let timer = null;
  let looking = null;
  let again = false;
  let failures = 0;
  const state = { snapshot: null, fetchedAt: null, failure: null, acting: {}, outcome: null, checking: false };

  const alive = () => win !== null && !win.isDestroyed();
  const displays = () => {
    const main = screen.getPrimaryDisplay();
    return [main, ...screen.getAllDisplays().filter((display) => display.id !== main.id)];
  };
  const send = (channel, value) => { if (alive()) win.webContents.send(channel, value); };
  const publish = () => send("ray:companion-view", viewOf(state, Date.now()));
  const remember = (update) => { prefs = { ...prefs, ...update }; save(prefs); };

  async function call(route, { method = "GET", body, timeout = 8_000 } = {}) {
    try {
      const response = await fetch(`${origin}/api${route}`, {
        method, redirect: "error", signal: AbortSignal.timeout(timeout),
        ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
      });
      return { status: response.status, data: await response.json().catch(() => null) };
    } catch { return { status: null, data: null }; }
  }

  // -- looking ----------------------------------------------------------------

  function schedule() {
    clearTimeout(timer);
    const working = Object.keys(state.acting).length > 0 || (state.snapshot?.jobs ?? []).some((job) => job.state === "running" || job.state === "queued");
    const delay = refreshDelay({ visible: alive() && win.isVisible(), awake: !asleep && !locked, expanded, working, failures });
    if (delay !== null) timer = setTimeout(() => void refresh(), delay);
  }

  /** One look at a time. Asking during one means another follows, so it is never too old. */
  function refresh() {
    if (!alive()) return Promise.resolve();
    if (looking) { again = true; return looking; }
    clearTimeout(timer);
    looking = (async () => {
      do {
        again = false;
        const { status, data } = await call("/companion");
        const snapshot = status === 200 ? readPayload(data) : null;
        if (snapshot) { Object.assign(state, { snapshot, fetchedAt: Date.now(), failure: null }); failures = 0; }
        else { state.failure = status === null ? "unreachable" : status === 200 ? "unreadable" : "backend"; failures += 1; }
        publish();
      } while (again);
    })().finally(() => { looking = null; schedule(); });
    return looking;
  }

  async function act(message) {
    if (!permitted(message, state, Date.now())) {
      state.outcome = { tone: "bad", text: "That has changed since it was shown, so nothing was done." };
      publish();
      return refresh();
    }
    state.acting = { ...state.acting, [message.id]: message.action };
    state.outcome = null;
    publish();
    // Approving runs the work itself, so the answer can take minutes. Ray's web app gives
    // up after five, so there is no sense in waiting longer.
    const { status, data } = message.type === "approval"
      ? await call(`/approvals/${message.id}/${message.action}`, { method: "POST", body: { always_allow: false }, timeout: 295_000 })
      : await call(`/jobs/${message.id}/${message.action}`, { method: "POST", timeout: 30_000 });
    // Without a reason in it, a server error is the web app losing touch, not Ray refusing.
    state.outcome = outcomeOf(message, status >= 500 && typeof data?.detail !== "string" ? null : status);
    await refresh();
    const { [message.id]: _done, ...rest } = state.acting;
    state.acting = rest;
    publish();
    schedule();
  }

  async function checkLimits() {
    if (state.checking || state.failure) return;
    state.checking = true;
    state.outcome = null;
    publish();
    const { status } = await call("/providers/limits/refresh", { method: "POST", timeout: 60_000 });
    state.checking = false;
    if (status !== 200) state.outcome = { tone: "bad", text: "The allowances could not be read." };
    await refresh();
  }

  // -- the window -------------------------------------------------------------

  function settle() {
    if (!alive()) return;
    const { anchor, ...bounds } = companionBounds(prefs.place, displays());
    win.setBounds(bounds);
    send("ray:companion-place", { anchor, edge: prefs.place.edge, width: bounds.width, height: bounds.height, shaped: process.platform === "linux" });
  }

  function layer() {
    if (!alive()) return;
    win.setAlwaysOnTop(prefs.onTop, "floating");
    // Changing the process type would make Ray's Dock icon come and go.
    win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: prefs.fullscreen, skipTransformProcessType: true });
  }

  function open() {
    if (alive()) return;
    const { anchor: _anchor, ...bounds } = companionBounds(prefs.place, displays());
    const partition = session.fromPartition("ray-companion");
    partition.setPermissionCheckHandler(() => false);
    partition.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
    partition.webRequest.onBeforeRequest((details, callback) => callback({ cancel: !details.url.startsWith("file:") && !details.url.startsWith("devtools:") }));
    win = new BrowserWindow({
      ...bounds, show: false, frame: false, transparent: true, hasShadow: false, backgroundColor: "#00000000", title: "Ray companion",
      resizable: false, movable: false, minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true,
      focusable: false, acceptFirstMouse: true, enableLargerThanScreen: true,
      // A panel takes clicks and keys without making Ray the active app.
      ...(process.platform === "darwin" ? { type: "panel" } : {}),
      webPreferences: { session: partition, preload: path.join(__dirname, "companion-preload.cjs"), contextIsolation: true, nodeIntegration: false, sandbox: true, webSecurity: true, devTools: false, spellcheck: false },
    });
    expanded = false;
    win.excludedFromShownWindowsMenu = true;
    const wc = win.webContents;
    wc.setWindowOpenHandler(() => ({ action: "deny" }));
    wc.on("will-navigate", (event) => event.preventDefault());
    wc.on("will-redirect", (event) => event.preventDefault());
    wc.on("render-process-gone", (_event, details) => { log(`The companion stopped (${details.reason}).\n`); if (details.reason !== "clean-exit" && alive()) win.destroy(); });
    win.on("blur", () => send("ray:companion-command", "collapse"));
    win.on("closed", () => { win = null; clearTimeout(timer); changed(); });
    // Until the page says the pointer is on something drawn, clicks belong to the app beneath.
    if (process.platform !== "linux") win.setIgnoreMouseEvents(true, { forward: true });
    layer();
    wc.once("did-finish-load", () => { if (!hidden) show(); });
    void win.loadFile(PAGE);
  }

  function show() {
    hidden = false;
    if (!alive()) { open(); return; }
    settle();
    win.showInactive();
    publish();
    void refresh();
    changed();
  }

  function hide() {
    hidden = true;
    if (alive()) { send("ray:companion-command", "collapse"); win.hide(); }
    clearTimeout(timer);
    changed();
  }

  function toggle() {
    if (!prefs.enabled) return;
    const showing = alive() && win.isVisible();
    if (!showing) show();
    if (alive() && win.webContents.isLoading()) win.webContents.once("did-finish-load", () => send("ray:companion-command", "expand"));
    else send("ray:companion-command", showing ? "toggle" : "expand");
  }

  function setExpanded(value) {
    if (value === expanded) return;
    expanded = value;
    win.setFocusable(value);
    if (value) { win.focus(); void refresh(); return; }
    if (win.isFocused()) {
      // Hands the keyboard back to the app that had it. That also sends the window to the
      // back of its layer, so it is raised again.
      win.blur();
      win.moveTop();
    }
    schedule();
  }

  // -- preferences ------------------------------------------------------------

  function menu() {
    if (!prefs.enabled) return [{ label: "Turn on companion", click: () => enable(true) }];
    const showing = !hidden;
    return [
      { label: showing ? "Hide companion" : "Show companion", click: () => (showing ? hide() : show()) },
      { label: "Open companion", accelerator: HOTKEY, click: toggle },
      { type: "separator" },
      { label: "Keep on top", type: "checkbox", checked: prefs.onTop, click: () => { remember({ onTop: !prefs.onTop }); layer(); changed(); } },
      { label: "Show over full screen apps", type: "checkbox", checked: prefs.fullscreen, click: () => { remember({ fullscreen: !prefs.fullscreen }); layer(); changed(); } },
      { type: "separator" },
      { label: "Turn off companion", click: () => enable(false) },
    ];
  }

  function hotkey() {
    if (!globalShortcut.register(HOTKEY, toggle)) log(`Could not register ${HOTKEY}; another application may own it.\n`);
  }

  function enable(value) {
    remember({ enabled: value });
    if (value) { hidden = false; hotkey(); open(); }
    else { globalShortcut.unregister(HOTKEY); if (alive()) win.destroy(); }
    changed();
  }

  ipcMain.handle("ray:companion", async (event, value) => {
    if (!alive() || event.sender !== win.webContents || event.senderFrame !== win.webContents.mainFrame || event.senderFrame?.url !== PAGE_URL) return;
    const message = readMessage(value);
    if (!message) return;
    switch (message.type) {
      case "ready": settle(); publish(); break;
      case "inside": if (process.platform !== "linux") win.setIgnoreMouseEvents(!message.inside, { forward: true }); break;
      // Linux cannot pass clicks through and still hear the pointer, so the window is cut to shape.
      case "shape": if (process.platform === "linux") win.setShape(message.rects); break;
      case "expanded": setExpanded(message.expanded); break;
      case "move": case "nudge":
        prefs = { ...prefs, place: message.type === "move" ? snap(message, displays()) : nudge(prefs.place, message.direction, displays()) };
        settle();
        if (message.type === "nudge" || message.done) save(prefs);
        break;
      case "menu": Menu.buildFromTemplate(menu()).popup({ window: win, x: message.x, y: message.y }); break;
      case "open": openRay(state.snapshot?.jobs.find((job) => job.id === message.id)?.conversation ?? null); break;
      case "talk": talk(); break;
      case "retry": await refresh(); break;
      case "limits": await checkLimits(); break;
      case "job": case "approval": await act(message); break;
    }
  });

  const presence = (update) => () => {
    update();
    if (asleep || locked) clearTimeout(timer);
    else if (alive() && win.isVisible()) void refresh();
  };
  powerMonitor.on("suspend", presence(() => { asleep = true; }));
  powerMonitor.on("resume", presence(() => { asleep = false; }));
  powerMonitor.on("lock-screen", presence(() => { locked = true; }));
  powerMonitor.on("unlock-screen", presence(() => { locked = false; }));
  for (const event of ["display-added", "display-removed", "display-metrics-changed"]) screen.on(event, settle);
  if (prefs.enabled) { hotkey(); open(); }

  return { menu, refresh, toggle };
}

module.exports = { createCompanion, HOTKEY };
