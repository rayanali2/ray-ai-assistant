const { contextBridge, ipcRenderer } = require("electron");

// Only the main process can add this argument, and only for a test run.
const origin = process.argv.find((item) => item.startsWith("--ray-test-origin="))?.slice(18) ?? "http://127.0.0.1:3000";

if (location.origin === origin) {
  contextBridge.exposeInMainWorld("rayDesktop", {
    onListen(callback) {
      if (typeof callback !== "function") return () => {};
      const listener = () => callback();
      ipcRenderer.on("ray:listen", listener);
      ipcRenderer.send("ray:listen-ready");
      return () => ipcRenderer.removeListener("ray:listen", listener);
    },
  });
}
