const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('desktop', {
  action: name => ipcRenderer.invoke('window-action', name),
  onWindowState(listener) {
    const relay = (_event, state) => listener(state)
    ipcRenderer.on('window-state', relay)
    return () => ipcRenderer.removeListener('window-state', relay)
  },
  onBeforeClose(listener) {
    ipcRenderer.once('save-before-close', async () => {
      try { await listener() } finally { ipcRenderer.send('saved-before-close') }
    })
  }
})
