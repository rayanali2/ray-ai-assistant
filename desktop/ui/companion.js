const ray = window.rayCompanion;
const { body } = document;
const find = (id) => document.getElementById(id);
const [dot, rail, detail, live, shape] = ["dot", "rail", "detail", "live", "shape"].map(find);
const outline = document.querySelector("#silhouette path");
const still = matchMedia("(prefers-reduced-motion: reduce)");

const RAIL = 68;
const DETAIL = 272;
const TAB = 38;
const FLARE = 14;
/** A second click sooner than this is a double click, not a decision. */
const DELIBERATE = 450;

let view = null;
let place = { anchor: 320, edge: "right", width: 380, height: 640, shaped: false };
let stage = "dot";
let chosen = null;
let confirming = null;
let peeking = false;
let pressed = null;
let waiting = null;
let beat = 0;
const pointer = { x: -1, y: -1, inside: false };

// -- building ---------------------------------------------------------------

function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name === "class") node.className = value;
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

function svgEl(tag, attrs = {}, children = []) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  for (const child of children) node.append(child);
  return node;
}

const BEAM = [0.5, 6, 11.5].map((y) => ["rect", { x: 6, y, width: 4, height: 4, rx: 1.4, class: "solid" }]);
const MARKS = {
  idle: [["circle", { cx: 8, cy: 8, r: 3, class: "solid" }]],
  working: BEAM,
  running: BEAM,
  queued: [["circle", { cx: 8, cy: 8, r: 5, "stroke-dasharray": "1.6 3.6" }]],
  paused: [["path", { d: "M5.5 4v8M10.5 4v8" }]],
  interrupted: [["path", { d: "M2.5 8h3.5M10 8h3.5M8 4.5v7" }]],
  needs_you: [["path", { d: "M8 3v6" }], ["circle", { cx: 8, cy: 12.5, r: 1.2, class: "solid" }]],
  done: [["path", { d: "M3 8.5l3.2 3.2L13 5" }]],
  failed: [["path", { d: "M4 4l8 8M12 4l-8 8" }]],
  cancelled: [["path", { d: "M4 8h8" }]],
  offline: [["circle", { cx: 8, cy: 8, r: 5 }], ["path", { d: "M2.5 13.5l11-11" }]],
  talk: [["rect", { x: 6, y: 1.5, width: 4, height: 8, rx: 2 }], ["path", { d: "M3 7.5a5 5 0 0 0 10 0M8 12.5v2" }]],
  open: [["path", { d: "M6 3H3v10h10v-3M9 3h4v4M13 3L7.5 8.5" }]],
  more: [3, 8, 13].map((cx) => ["circle", { cx, cy: 8, r: 1.4, class: "solid" }]),
  grip: [4.5, 8, 11.5].flatMap((cy) => [5.5, 10.5].map((cx) => ["circle", { cx, cy, r: 1.1, class: "solid" }])),
  close: [["path", { d: "M6 3.5l4.5 4.5L6 12.5" }]],
};

function mark(name, size = 15) {
  const svg = svgEl("svg", { class: "mark", viewBox: "0 0 16 16", "aria-hidden": "true", "data-mark": name === "running" ? "working" : name });
  svg.style.width = svg.style.height = `${size}px`;
  for (const [tag, values] of MARKS[name]) svg.append(svgEl(tag, values));
  return svg;
}

/** Recognizable vendor marks shared with Ray's main screen orbit. */
function vendorLogo(vendor) {
  if (vendor === "claude") {
    const rays = Array.from({ length: 14 }, (_, i) => svgEl("path", {
      transform: `rotate(${i * 25.715 + (i % 3) * 2} 30 30)`,
      d: i % 2 ? "M28 31 27 7Q29 2 33 5L31 31Z" : "M28 31 28 2Q29 0 32 2L32 31Z",
    }));
    return svgEl("svg", { class: "vendor-logo", viewBox: "0 0 60 60", fill: "currentColor", "aria-hidden": "true" }, rays);
  }
  if (vendor === "openai") {
    const petals = Array.from({ length: 6 }, (_, i) => svgEl("path", {
      transform: `rotate(${60 * i} 30 30)`,
      d: "M30 38.78 14.8 30V16A13 13 0 0 1 38.5 8.6",
    }));
    return svgEl("svg", { class: "vendor-logo", viewBox: "0 0 60 60", fill: "none", stroke: "currentColor", "stroke-width": 4.2, "stroke-linejoin": "round", "aria-hidden": "true" }, petals);
  }
  if (vendor === "gemini") {
    return svgEl("svg", { class: "vendor-logo", viewBox: "0 0 60 60", fill: "currentColor", "aria-hidden": "true" }, [
      svgEl("path", { d: "M30 0Q34 26 60 30Q34 34 30 60Q26 34 0 30Q26 26 30 0" }),
    ]);
  }
  if (vendor === "grok") {
    return svgEl("svg", { class: "vendor-logo", viewBox: "0 0 60 60", fill: "none", stroke: "currentColor", "stroke-width": 5.4, "aria-hidden": "true" }, [
      svgEl("path", { d: "M47 17A21 21 0 1 0 51 32M13 50 54 8" }),
    ]);
  }
  if (vendor === "devin") {
    return svgEl("svg", { class: "vendor-logo", viewBox: "0 0 60 60", fill: "currentColor", "aria-hidden": "true" }, [
      svgEl("path", { d: "m19 4 11 6.4v12.8l-11 6.4-11-6.4V10.4ZM41 17l11 6.4v12.8l-11 6.4-11-6.4V23.4ZM19 30.5l11 6.4v12.8l-11 6.4-11-6.4V36.9Z" }),
    ]);
  }
  if (vendor === "antigravity") {
    return svgEl("svg", { class: "vendor-logo", viewBox: "0 0 60 60", fill: "none", stroke: "currentColor", "stroke-width": 6, "stroke-linecap": "round", "aria-hidden": "true" }, [
      svgEl("path", { d: "M7 51C16 47 19 10 30 10S44 47 53 51M22 51c3-9 13-9 16 0" }),
    ]);
  }
  if (vendor === "ollama") {
    return svgEl("svg", { class: "vendor-logo", viewBox: "0 0 60 60", fill: "none", stroke: "currentColor", "stroke-width": 4.6, "stroke-linejoin": "round", "aria-hidden": "true" }, [
      svgEl("path", { d: "M18 22V8q5-3 7 9h10q2-12 7-9v14q8 8 3 18 3 8-1 14H16q-4-6-1-14-5-10 3-18Z" }),
      svgEl("path", { d: "M24 37q6 5 12 0", "stroke-linecap": "round" }),
    ]);
  }
  return svgEl("svg", { class: "vendor-logo", viewBox: "0 0 60 60", fill: "none", stroke: "currentColor", "stroke-width": 4.5, "aria-hidden": "true" }, [
    svgEl("circle", { cx: 30, cy: 30, r: 16 }),
    svgEl("circle", { cx: 30, cy: 30, r: 5, fill: "currentColor", stroke: "none" }),
  ]);
}

const badge = (count) => h("span", { class: "count" }, count > 9 ? "9+" : String(count));
const button = (label, key, onclick, kind = "", disabled = false) => h("button", { type: "button", class: `button ${kind}`, "data-key": key, onclick, disabled }, label);

// -- what is shown ----------------------------------------------------------

const locked = () => view.stale;
const sentence = (name, item) => `${name}: ${item.known ? `${item.text}. ${item.reset}` : "not known"}. ${item.age}.`;

function pillRow(key, cls, icon, text, label) {
  return h("button", {
    type: "button",
    class: `row pill-row ${cls}`,
    "data-key": key,
    "aria-label": label,
    "aria-expanded": String(chosen === key && stage === "detail"),
    "aria-controls": "detail",
    title: label,
    onclick: (event) => choose(key, event.detail === 0),
  }, icon, text !== null && h("b", {}, text));
}

function accountRow(account) {
  const known = account.tightest !== null;
  const low = known && account.tightest <= 15;
  const ring = svgEl("svg", { class: "ring-svg", viewBox: "0 0 36 36", "aria-hidden": "true" }, [
    svgEl("circle", { class: `ring-track${known ? "" : " unknown"}`, cx: 18, cy: 18, r: 16 }),
    ...(known && account.tightest > 0
      ? [svgEl("circle", {
        class: `ring-arc${low ? " low" : ""}${account.tightestOld ? " old" : ""}`,
        cx: 18,
        cy: 18,
        r: 16,
        pathLength: 100,
        "stroke-dasharray": `${Math.max(2, account.tightest)} 100`,
      })]
      : []),
  ]);
  const key = `account:${account.name}`;
  const summary = `${account.label}. ${account.word}. ${sentence("Five hours", account.short)} ${sentence("Week", account.week)}`;
  const tip = known ? `${account.label} — ${account.tightest}% left` : `${account.label} — allowance unknown`;
  return h("button", {
    type: "button",
    class: "row account-row",
    "data-key": key,
    "data-secondary": account.secondary ? "true" : undefined,
    "data-state": account.state,
    "aria-label": summary,
    "aria-expanded": String(chosen === key && stage === "detail"),
    "aria-controls": "detail",
    title: tip,
    onclick: (event) => choose(key, event.detail === 0),
  },
  h("span", { class: "ring-wrap" }, ring, vendorLogo(account.vendor), account.secondary && h("span", { class: "alt-pip", "aria-hidden": "true" })),
  h("span", { class: "account-meta" },
    h("span", { class: "account-name" }, account.shortLabel),
    known && h("span", { class: `account-pct${low ? " low" : ""}` }, `${account.tightest}%`)));
}

function drawRail() {
  const statusPills = [];
  if (view.signal === "offline") {
    statusPills.push(pillRow("offline", "offline-pill", mark("offline", 13), "Off", `${view.headline}. See why`));
  }
  if (view.needs > 0 || chosen === "needs") {
    statusPills.push(pillRow("needs", "needs-pill", view.needs > 0 ? badge(view.needs) : mark("done", 13), null, `${view.needs} waiting for you`));
  }
  // Subtle active-agent indicator only when something runs or failed (or its detail is open).
  if (view.active > 0) {
    statusPills.push(pillRow("work", "work-pill", mark("working", 13), String(view.active), `${view.active} ${view.stale ? "were working when last heard from" : "working"}`));
  } else if (view.failed > 0 || chosen === "work") {
    statusPills.push(pillRow("work", `work-pill${view.failed > 0 ? " is-failed" : ""}`, mark(view.failed > 0 ? "failed" : "idle", 13), String(view.failed), view.failed > 0 ? `Nothing running, ${view.failed} failed in the last day` : "Work"));
  }

  return [
    h("div", { class: "rail-top" },
      h("button", { type: "button", id: "more", "data-key": "more", "aria-label": "Companion options", "aria-haspopup": "menu", title: "Options", onclick: options }, mark("more", 12)),
      h("button", { type: "button", id: "grip", "data-key": "grip", "aria-label": "Move. Use the arrow keys", title: "Drag to move", onkeydown: moveByKey }, mark("grip", 12)),
      h("button", { type: "button", id: "close", "data-key": "close", "aria-label": "Collapse", title: "Collapse", onclick: () => go("dot") }, mark("close", 12))),
    statusPills.length > 0 && h("div", { class: "status-stack" }, statusPills),
    view.accounts.length > 0 && h("div", { class: "accounts", role: "group", "aria-label": "Accounts" }, view.accounts.map(accountRow)),
    h("div", { class: "rail-dock" },
      h("button", {
        type: "button",
        class: "row talk",
        "data-key": "talk",
        "aria-label": "Talk to Ray. This brings Ray forward and starts listening there",
        title: "Talk to Ray",
        disabled: locked(),
        onclick: () => { ray.talk(); go("dot"); },
      }, mark("talk", 17)),
      h("button", {
        type: "button",
        class: "row open-btn",
        "data-key": "open",
        "aria-label": view.workspace ? `Open Ray, in ${view.workspace}` : "Open Ray",
        title: view.workspace ? `Open Ray (${view.workspace})` : "Open Ray",
        onclick: () => { ray.open(); go("dot"); },
      }, mark("open", 13))),
  ].filter(Boolean);
}

/** The second, separate step. It says what will happen, and starts on the safe choice. */
function confirmation(item, { title, means, yes, no, act, kind }) {
  return h("div", { class: "confirm", role: "group", "aria-label": title },
    h("b", {}, title), h("p", { class: "means" }, means),
    h("div", { class: "buttons" },
      button(no, `no:${item.id}`, () => { confirming = null; draw(); focusKey(`ask:${item.id}`); }),
      button(yes, `yes:${item.id}`, () => {
        if (performance.now() - confirming.at < DELIBERATE) return;
        confirming = null;
        act();
        draw();
        detail.focus();
      }, kind, locked())));
}

function ask(id) {
  confirming = { id, at: performance.now() };
  draw();
  focusKey(`no:${id}`);
}

function approval(item) {
  const asking = confirming?.id === item.id;
  return h("article", { class: "item" },
    h("h3", { title: item.summary }, item.summary),
    h("p", { class: "facts quiet" }, h("span", {}, item.age)),
    item.acting ? h("p", { class: "notice quiet" }, mark("working"), item.acting === "approve" ? "Approved. This can take a few minutes." : "Rejecting")
    : asking ? confirmation(item, { title: "Approve this?", means: item.consequence, yes: "Yes, approve", no: "Not yet", kind: "primary", act: () => ray.approval(item.id, "approve", true) })
    : [h("p", { class: "means" }, item.consequence),
      h("div", { class: "buttons" },
        item.decideHere ? button("Approve", `ask:${item.id}`, () => ask(item.id), "primary", locked())
          : button("Read it in Ray", `read:${item.id}`, () => { ray.open(); go("dot"); }, "primary"),
        button("Reject", `reject:${item.id}`, () => ray.approval(item.id, "reject", false), "", locked()))]);
}

const DOING = { pause: "Pausing", resume: "Starting again", cancel: "Cancelling" };
const VERBS = { pause: "Pause", resume: "Resume", cancel: "Cancel" };

function job(item) {
  const asking = confirming?.id === item.id;
  return h("article", { class: "item" },
    h("h3", { title: item.title }, item.title),
    h("p", { class: "facts quiet" }, mark(item.state, 12), h("span", {}, [item.word, item.provider, item.age].filter(Boolean).join(", "))),
    item.activity && h("p", { class: "activity", title: item.activity }, item.activity),
    item.acting ? h("p", { class: "notice quiet" }, mark("queued"), DOING[item.acting])
    : asking ? confirmation(item, { title: "Cancel this job?", means: view.cancelConsequence, yes: "Cancel the job", no: "Keep it", kind: "grave", act: () => ray.job(item.id, "cancel", true) })
    : (item.actions.length > 0 || item.opens) && h("div", { class: "buttons" }, item.actions.map((action) =>
      button(VERBS[action], action === "cancel" ? `ask:${item.id}` : `${action}:${item.id}`, () => (action === "cancel" ? ask(item.id) : ray.job(item.id, action, false)), "", locked())),
      item.opens && button("Open", `open:${item.id}`, () => { ray.open(item.id); go("dot"); })));
}

function allowance(name, item, secondary = false) {
  const bar = h("div", { class: `bar${secondary ? " secondary" : ""}${item.known ? (item.left <= 15 ? " low" : "") + (item.old ? " old" : "") : " unknown"}`, "aria-hidden": "true" });
  if (item.known) { const fill = h("i"); fill.style.width = `${item.left}%`; bar.append(fill); }
  return h("div", { class: "allowance" },
    h("div", { class: "head" }, h("span", {}, name), h("b", {}, item.text)), bar,
    item.reset && h("p", { class: "quiet" }, item.reset), h("p", { class: "quiet" }, item.age));
}

const TONES = { ok: "done", bad: "failed", unsure: "queued" };

function drawDetail() {
  const title = (text, side, leadIcon = null) => h("div", { class: "head" },
    leadIcon ? h("div", { class: "head-lead" }, leadIcon, h("h2", { id: "detail-title" }, text)) : h("h2", { id: "detail-title" }, text),
    side && h("small", {}, side));
  const outcome = view.outcome && h("p", { class: "notice" }, mark(TONES[view.outcome.tone]), view.outcome.text);
  const old = view.stale && chosen !== "offline" && h("p", { class: "notice quiet" }, mark("offline"), [view.problem, view.heard].filter(Boolean).join(". "));
  const needing = view.jobs.filter((item) => item.state === "needs_you");
  const inRay = h("div", { class: "buttons" }, button("Read it in Ray", "read", () => { ray.open(); go("dot"); }));
  if (chosen === "offline") {
    return view.signal === "offline"
      ? [title("Ray is offline"), h("p", { class: "notice" }, view.problem), h("p", { class: "quiet" }, view.heard ? `${view.heard}. The figures here are from then.` : "Nothing has been read yet."),
        h("div", { class: "buttons" }, button("Try again", "retry", () => ray.retry(), "primary"), button("Open Ray", "open-ray", () => { ray.open(); go("dot"); }))]
      : [title("Ray is back"), h("p", { class: "quiet" }, "The figures are up to date.")];
  }
  if (chosen === "needs") {
    return [title(view.needs > 0 ? "Needs you" : "Nothing needs you"), outcome, old, view.approvals.map(approval), needing.map(job), view.needs > 0 && h("div", { class: "item" }, inRay)];
  }
  if (chosen === "work") {
    const rest = view.jobs.filter((item) => item.state !== "needs_you");
    return [title(rest.length > 0 ? "Work" : "Nothing running"), outcome, old, rest.map(job), rest.length === 0 && h("p", { class: "quiet" }, "Work you hand to Ray shows up here.")];
  }
  const account = view.accounts.find((item) => `account:${item.name}` === chosen);
  if (!account) return [title("That account is gone")];
  const iconBadge = h("span", { class: `head-badge${account.secondary ? " secondary" : ""}`, "aria-hidden": "true" }, vendorLogo(account.vendor));
  return [title(account.label, account.word, iconBadge), outcome, old,
    allowance("Five hours", account.short, account.secondary),
    allowance("Week", account.week, account.secondary),
    h("div", { class: "buttons" }, button(view.checking ? "Checking" : "Check again", "limits", () => ray.checkLimits(), "", locked() || view.checking))];
}

/** Replace a part only when it reads differently, keeping focus and scroll where they were. */
const drawn = new Map();
function swap(parent, nodes) {
  const next = h("div", {}, nodes);
  if (drawn.get(parent) === next.innerHTML) return;
  const key = parent.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  const scroller = () => (parent === rail ? parent.querySelector(".accounts") : parent);
  const scrolled = scroller()?.scrollTop ?? 0;
  drawn.set(parent, next.innerHTML);
  parent.replaceChildren(...next.childNodes);
  light();
  if (scroller()) scroller().scrollTop = scrolled;
  if (key && !focusKey(key) && stage !== "dot") (parent === detail ? detail : rail.querySelector(".row"))?.focus({ preventScroll: true });
}

function focusKey(key) {
  const node = [...document.querySelectorAll("[data-key]")].find((item) => item.dataset.key === key && !item.disabled);
  node?.focus();
  return Boolean(node);
}

function say(text) { if (live.textContent !== text) live.textContent = text; }

const SPOKEN = { offline: "Ray is offline", idle: "Ray is idle", working: "Ray is working", needs_you: "Ray needs you" };

function dotIndicator() {
  if (view.signal === "needs_you") return badge(view.needs);
  if (view.signal === "idle") return h("span", { class: "pet-orb", "aria-hidden": "true" });
  return mark(view.signal, 14);
}

function draw() {
  if (!view) return;
  body.dataset.signal = view.signal;
  body.toggleAttribute("data-stale", view.stale);
  const look = `${view.signal}:${view.needs}`;
  if (dot.dataset.look !== look) {
    dot.dataset.look = look;
    find("dot-mark").replaceChildren(dotIndicator());
    light();
  }
  find("peek").textContent = view.headline;
  dot.setAttribute("aria-label", `${SPOKEN[view.signal]}. ${view.headline}. Open`);
  swap(rail, drawRail());
  if (chosen) swap(detail, drawDetail());
  say(view.outcome?.text ?? SPOKEN[view.signal]);
  arrange();
}

// -- stages -----------------------------------------------------------------

function go(next, focus = false) {
  const before = stage;
  stage = next;
  if (next !== "detail") { chosen = null; confirming = null; }
  if (next !== "dot") peek(false);
  body.dataset.stage = next;
  dot.setAttribute("aria-expanded", String(next !== "dot"));
  draw();
  if ((before === "dot") !== (next === "dot")) ray.expanded(next !== "dot");
  if (next === "rail" && before === "dot") rail.querySelector(".row")?.focus({ preventScroll: true });
  if (next === "detail" && focus) (detail.querySelector("button:not(:disabled)") ?? detail).focus({ preventScroll: true });
}

function choose(key, focus) {
  if (chosen === key && stage === "detail") { go("rail"); return; }
  const node = [...rail.querySelectorAll(".row")].find((item) => item.dataset.key === key);
  node?.scrollIntoView({ block: "nearest" });
  confirming = null;
  chosen = key;
  detail.scrollTop = 0;
  // Grow out of the row that was picked, not from wherever the last one was.
  if (stage !== "detail" && node) { const { top, height } = node.getBoundingClientRect(); now.from = top + 6; now.to = top + height - 6; }
  go("detail", focus);
}

function back() {
  if (confirming) { const { id } = confirming; confirming = null; draw(); focusKey(`ask:${id}`); }
  else if (stage === "detail") { const key = chosen; go("rail"); focusKey(key); }
  else go("dot");
}

function options(event) {
  const { left, bottom } = event.currentTarget.getBoundingClientRect();
  ray.menu(left, bottom + 4);
}

function peek(value) {
  if (peeking === value) return;
  peeking = value;
  body.toggleAttribute("data-peek", value);
  arrange();
}

// -- the shape --------------------------------------------------------------

const now = { top: 0, bottom: 0, out: 0, reach: 0, from: 0, to: 0 };
const speed = { top: 0, bottom: 0, out: 0, reach: 0, from: 0, to: 0 };
let goal = { ...now };
let frame = 0;
let last = 0;
let placed = false;

const clamp = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));

function arrange() {
  const { anchor, height } = place;
  const edgeRoom = FLARE + 4;
  const tab = view?.signal === "needs_you" ? 26 : 22;
  const text = find("peek");
  const wide = peeking ? Math.min(tab + text.scrollWidth + 6, 250) : tab;
  dot.style.width = `${wide}px`;
  dot.style.height = `${TAB}px`;
  dot.style.top = `${anchor - TAB / 2}px`;
  find("dot-mark").style.width = `${tab}px`;
  if (stage === "dot") {
    goal = { top: anchor - TAB / 2, bottom: anchor + TAB / 2, out: wide, reach: 0, from: anchor - 10, to: anchor + 10 };
  } else {
    rail.style.maxHeight = `${height - 2 * edgeRoom}px`;
    const size = rail.offsetHeight;
    const top = Math.round(clamp(anchor - size / 2, edgeRoom, height - edgeRoom - size));
    rail.style.top = `${top}px`;
    goal = { top, bottom: top + size, out: RAIL, reach: 0, from: now.from, to: now.to };
    if (stage === "detail") {
      detail.style.maxHeight = `${height - 24}px`;
      detail.style.minHeight = "";
      const tall = detail.offsetHeight;
      const picked = [...rail.querySelectorAll(".row")].find((item) => item.dataset.key === chosen);
      const middle = picked ? picked.getBoundingClientRect().top + picked.offsetHeight / 2 : top + size / 2;
      let from = clamp(middle - Math.min(tall / 2, 44), 12, height - 12 - tall);
      // A sliver of a step looks like a mistake, so near misses line up.
      if (Math.abs(from - top) < 30 && top + tall <= height - 12) from = top;
      let to = from + tall;
      if (Math.abs(to - goal.bottom) < 30) goal.bottom = to = Math.max(to, goal.bottom);
      from = Math.round(from); to = Math.round(to);
      detail.style.top = `${from}px`;
      hint();
      goal = { ...goal, reach: DETAIL, from, to };
    }
  }
  if (place.shaped) ray.shape(rectangles());
  if (!placed || still.matches) { placed = true; cancelAnimationFrame(frame); frame = 0; Object.assign(now, goal); for (const key in speed) speed[key] = 0; paint(); }
  else if (!frame && Object.keys(goal).some((key) => Math.abs(goal[key] - now[key]) > 0.1)) { last = performance.now(); frame = requestAnimationFrame(step); }
}

/** For a desktop that cuts windows to shape instead of passing clicks through. */
function rectangles() {
  const { top, bottom, out, reach, from, to } = goal;
  const box = (start, wide, y, tall) => ({ x: Math.max(0, Math.round(place.edge === "left" ? start : place.width - start - wide)), y: Math.max(0, Math.round(y)), width: Math.round(wide), height: Math.round(tall) });
  return [box(0, out + 1, top - FLARE, bottom - top + 2 * FLARE), ...(reach > 0 ? [box(out, reach + 1, from - 1, to - from + 2)] : [])];
}

function step(time) {
  // Several small steps, so a slow frame cannot make the spring overshoot.
  let left = Math.min(0.05, (time - last) / 1000);
  last = time;
  for (; left > 0; left -= 0.004) {
    const dt = Math.min(left, 0.004);
    for (const key in goal) {
      speed[key] += ((goal[key] - now[key]) * 460 - speed[key] * 38) * dt;
      now[key] += speed[key] * dt;
    }
  }
  const moving = Object.keys(goal).some((key) => Math.abs(goal[key] - now[key]) > 0.2 || Math.abs(speed[key]) > 4);
  if (!moving) { Object.assign(now, goal); for (const key in speed) speed[key] = 0; }
  paint();
  frame = moving ? requestAnimationFrame(step) : 0;
}

function paint() {
  const line = silhouette(place, { ...now, out: Math.max(now.out, 2) }, { round: 16, flare: FLARE });
  outline.setAttribute("d", line);
  shape.style.clipPath = `path("${line}")`;
  touch();
}

// -- the pointer ------------------------------------------------------------

/** Fade the last line when there is more below it. */
function hint() { detail.toggleAttribute("data-more", detail.scrollHeight - detail.scrollTop - detail.clientHeight > 8); }
detail.addEventListener("scroll", hint, { passive: true });

function touch() {
  const hit = pointer.x >= 0 ? document.elementFromPoint(pointer.x, pointer.y) : null;
  const inside = pressed !== null || (hit !== null && shape.contains(hit));
  if (inside !== pointer.inside) { pointer.inside = inside; ray.inside(inside); }
  if (!inside) { clearTimeout(waiting); waiting = null; peek(false); }
  else if (stage === "dot" && !peeking && waiting === null) waiting = setTimeout(() => { waiting = null; if (stage === "dot" && pressed === null && pointer.inside) peek(true); }, 180);
}

addEventListener("pointermove", (event) => {
  pointer.x = event.clientX;
  pointer.y = event.clientY;
  if (pressed && !pressed.moved && Math.hypot(event.screenX - pressed.x, event.screenY - pressed.y) > 5) {
    pressed.moved = true;
    body.toggleAttribute("data-dragging", true);
    if (stage !== "dot") go("dot");
    peek(false);
  }
  if (pressed?.moved) ray.move(event.screenX, event.screenY, false);
  else touch();
});
document.documentElement.addEventListener("pointerleave", () => { if (!pressed) { pointer.x = pointer.y = -1; touch(); } });
addEventListener("pointerdown", (event) => {
  if (event.button !== 0) return;
  const held = event.target.closest("button");
  // Drag by the dot, the grip, or any empty part of the rail.
  if (event.target.closest("#dot, #grip") || (event.target.closest("#rail") && !held)) {
    pressed = { x: event.screenX, y: event.screenY, moved: false };
    shape.setPointerCapture(event.pointerId);
  } else pressed = null;
});
let dropped = 0;
function release(event) {
  if (!pressed) return;
  const { moved } = pressed;
  pressed = null;
  if (moved) {
    dropped = performance.now();
    body.toggleAttribute("data-dragging", false);
    ray.move(event.screenX, event.screenY, true);
  } else if (event.type === "pointerup" && document.elementFromPoint(event.clientX, event.clientY)?.closest("#dot")) go("rail");
  pointer.x = event.clientX;
  pointer.y = event.clientY;
  touch();
}
addEventListener("pointerup", release);
addEventListener("pointercancel", release);
// Capture sends the pointer's click to the shape, so this one only comes from a keyboard.
dot.addEventListener("click", (event) => { if (event.detail === 0 && performance.now() - dropped > 300) go("rail"); });
addEventListener("contextmenu", (event) => { event.preventDefault(); if (stage !== "detail") ray.menu(event.clientX, event.clientY); });

function moveByKey(event) {
  const direction = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right" }[event.key];
  if (!direction) return;
  event.preventDefault();
  event.stopPropagation();
  ray.nudge(direction);
}

addEventListener("keydown", (event) => {
  if (event.key === "Escape") { event.preventDefault(); back(); return; }
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  if (!step || !rail.contains(document.activeElement)) return;
  const rows = [...rail.querySelectorAll(".row:not(:disabled)")];
  event.preventDefault();
  rows[(rows.indexOf(document.activeElement) + step + rows.length) % rows.length]?.focus();
});

// -- messages ---------------------------------------------------------------

let held = null;
function receive(next) {
  view = next;
  // A request that went away takes its question with it.
  if (confirming && ![...view.approvals, ...view.jobs].some((item) => item.id === confirming.id && !item.acting)) confirming = null;
  draw();
}
// Never redraw between a press and its release, or the click would land on nothing.
let down = false;
addEventListener("pointerdown", () => { down = true; }, true);
for (const name of ["pointerup", "pointercancel"]) addEventListener(name, () => { down = false; setTimeout(() => { if (held && !down) { const next = held; held = null; receive(next); } }, 0); }, true);

ray.onView((next) => { if (down) held = next; else receive(next); });
ray.onPlace((next) => {
  const moved = next.edge !== place.edge || next.width !== place.width;
  place = next;
  body.dataset.edge = next.edge;
  placed = placed && !moved && !pressed?.moved;
  arrange();
});
ray.onCommand((command) => {
  if (command === "expand" && stage === "dot") go("rail");
  if (command === "collapse" && stage !== "dot") go("dot");
  if (command === "toggle") go(stage === "dot" ? "rail" : "dot");
});

// One quiet step a second shows that work is going on, without a running animation.
function light() {
  const steady = still.matches || view.stale;
  for (const svg of document.querySelectorAll('.mark[data-mark="working"]')) [...svg.children].forEach((part, index) => part.classList.toggle("lit", steady || index === 2 - beat));
}
setInterval(() => {
  if (still.matches || document.hidden || !view || view.stale || view.active === 0) return;
  beat = (beat + 1) % 3;
  light();
}, 1000);

still.addEventListener("change", () => { light(); arrange(); });
void ray.ready();
