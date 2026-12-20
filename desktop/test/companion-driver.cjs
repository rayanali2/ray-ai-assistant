/** Loaded into a real Ray by the end-to-end test, to run its steps in the main process. */
const electron = require("electron");

const { BrowserWindow } = electron;
const companion = () => BrowserWindow.getAllWindows().find((win) => win.getTitle() === "Ray companion");
const main = () => BrowserWindow.getAllWindows().find((win) => win.webContents.getURL().startsWith("http://127.0.0.1"));
const tools = {
  electron, companion, main,
  page: (code) => companion().webContents.executeJavaScript(code),
  mouse: (type, x, y, extra = {}) => {
    const [left, top] = companion().getPosition();
    companion().webContents.sendInputEvent({ type, x: Math.round(x), y: Math.round(y), globalX: Math.round(left + x), globalY: Math.round(top + y), button: "left", clickCount: type === "mouseMove" ? 0 : 1, ...extra });
  },
  key: (keyCode) => { for (const type of ["keyDown", "keyUp"]) companion().webContents.sendInputEvent({ type, keyCode }); },
};
// What would receive a click is set here and cannot be read back, so it is noted on the way.
const { setIgnoreMouseEvents } = BrowserWindow.prototype;
BrowserWindow.prototype.setIgnoreMouseEvents = function note(value, options) { this.passing = value; return setIgnoreMouseEvents.call(this, value, options); };

// Someone may be using this Mac. Unless focus itself is being tested, take none of it.
if (!process.env.RAY_DESKTOP_TEST_FOCUS) {
  BrowserWindow.prototype.focus = function quiet() { this.asked = true; };
  // Ray's own window is large, so it is shown without being seen or getting in the way.
  BrowserWindow.prototype.show = function quiet() { this.setOpacity(0); setIgnoreMouseEvents.call(this, true); this.showInactive(); };
  BrowserWindow.prototype.restore = function quiet() {};
}

process.on("message", async ({ id, code }) => {
  try {
    const value = await new Function("t", `return (async () => { ${code} })()`)(tools);
    process.send({ id, value: value === undefined ? null : value });
  } catch (error) { process.send({ id, error: String(error?.stack ?? error) }); }
});
