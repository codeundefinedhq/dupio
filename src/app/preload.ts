import { contextBridge, ipcRenderer } from "electron"
const api: Api = {
  platform: process.platform,
  pick: () => ipcRenderer.invoke("pick"),
  scan: (root, flags, settings) => ipcRenderer.invoke("scan", root, flags, settings),
  cancel: () => ipcRenderer.invoke("cancel"),
  del: (choice) => ipcRenderer.invoke("delete", choice),
  merge: (groups, into) => ipcRenderer.invoke("merge", groups, into),
  mergePreview: (groups, into) => ipcRenderer.invoke("mergePreview", groups, into),
  reveal: (p) => ipcRenderer.invoke("reveal", p),
  saveChoices: (c) => ipcRenderer.invoke("saveChoices", c),
  saved: (root) => ipcRenderer.invoke("saved", root),
  open: (p) => ipcRenderer.invoke("open", p),
  copy: (t) => ipcRenderer.invoke("copy", t),
  thumb: (p) => ipcRenderer.invoke("thumb", p),
  onLog: (f) => {
    ipcRenderer.on("log", (_e, lines) => f(lines))
  },
  onProgress: (f) => {
    ipcRenderer.on("progress", (_e, p) => f(p))
  },
  onGroups: (f) => {
    ipcRenderer.on("groups", (_e, g) => f(g))
  },
}
contextBridge.exposeInMainWorld("api", api)
