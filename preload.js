const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('api', {
  pick: () => ipcRenderer.invoke('pick'),
  scan: (root, flags) => ipcRenderer.invoke('scan', root, flags),
  cancel: () => ipcRenderer.invoke('cancel'),
  del: (keepExtra) => ipcRenderer.invoke('delete', keepExtra),
  reveal: (p) => ipcRenderer.invoke('reveal', p),
  saved: (root) => ipcRenderer.invoke('saved', root),
  open: (p) => ipcRenderer.invoke('open', p),
  copy: (t) => ipcRenderer.invoke('copy', t),
  thumb: (p) => ipcRenderer.invoke('thumb', p),
  onLog: (f) => ipcRenderer.on('log', (_e, l) => f(l)),
  onProgress: (f) => ipcRenderer.on('progress', (_e, p) => f(p)),
});
