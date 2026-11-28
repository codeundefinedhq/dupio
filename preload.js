const { contextBridge, ipcRenderer } = require("electron")
contextBridge.exposeInMainWorld("api", {
  pick: () => ipcRenderer.invoke("pick"),
  scan: (root, flags, settings) => ipcRenderer.invoke("scan", root, flags, settings),
  cancel: () => ipcRenderer.invoke("cancel"),
  del: (keepExtra) => ipcRenderer.invoke("delete", keepExtra),
  reveal: (p) => ipcRenderer.invoke("reveal", p),
  saveChoices: (c) => ipcRenderer.invoke("saveChoices", c),
  saved: (root) => ipcRenderer.invoke("saved", root),
  open: (p) => ipcRenderer.invoke("open", p),
  copy: (t) => ipcRenderer.invoke("copy", t),
  thumb: (p) => ipcRenderer.invoke("thumb", p),
  onLog: (f) => ipcRenderer.on("log", (_e, lines) => f(lines)),
  onProgress: (f) => ipcRenderer.on("progress", (_e, p) => f(p)),
})
