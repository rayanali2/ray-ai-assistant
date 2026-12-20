const { contextBridge, ipcRenderer } = require("electron");

const ask = (message) => ipcRenderer.invoke("ray:companion", message);
const listen = (channel) => (callback) => {
  if (typeof callback === "function") ipcRenderer.on(channel, (_event, value) => callback(value));
};

contextBridge.exposeInMainWorld("rayCompanion", {
  ready: () => ask({ type: "ready" }),
  talk: () => ask({ type: "talk" }),
  open: (id) => ask({ type: "open", id }),
  retry: () => ask({ type: "retry" }),
  checkLimits: () => ask({ type: "limits" }),
  inside: (inside) => ask({ type: "inside", inside }),
  expanded: (expanded) => ask({ type: "expanded", expanded }),
  shape: (rects) => ask({ type: "shape", rects }),
  menu: (x, y) => ask({ type: "menu", x, y }),
  move: (x, y, done) => ask({ type: "move", x, y, done }),
  nudge: (direction) => ask({ type: "nudge", direction }),
  job: (id, action, confirmed) => ask({ type: "job", id, action, confirmed }),
  approval: (id, action, confirmed) => ask({ type: "approval", id, action, confirmed }),
  onView: listen("ray:companion-view"),
  onPlace: listen("ray:companion-place"),
  onCommand: listen("ray:companion-command"),
});
