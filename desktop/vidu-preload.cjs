'use strict'
const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('viduWorker', {
  start(callback) {
    ipcRenderer.once('media-config', (_event, config) => callback(config))
    ipcRenderer.send('media-ready')
  },
  onStop(callback) {
    ipcRenderer.once('media-stop', () => callback())
  },
  frame(bytes, width, height) {
    return ipcRenderer.invoke('media-frame', bytes, width, height)
  },
  fail(code) { ipcRenderer.send('media-error', code) },
  closed() { ipcRenderer.send('media-closed') }
})
