const { ipcRenderer } = require('electron')
window.addEventListener('DOMContentLoaded', () => {
  const byId = name => document.getElementById(name)
  const progress = byId('progress')
  const status = byId('status')
  const start = byId('start')
  const skip = byId('skip')
  const vc = byId('vc')
  for (const name of ['vc', 'help', 'skip', 'start']) {
    byId(name).addEventListener('click', () => {
      if (name === 'start' || name === 'skip') {
        start.disabled = skip.disabled = true
        start.textContent = name === 'skip' ? '正在打开…' : '准备中…'
        vc.hidden = true
        status.textContent = name === 'skip' ? '正在打开工作台' : '正在检查本地组件缓存'
      }
      ipcRenderer.send('prepare-components', name)
    })
  }
  ipcRenderer.on('component-status', (_event, update) => {
    status.textContent = update.message
    if (Number.isFinite(update.percent)) {
      progress.value = update.percent
      progress.hidden = false
    }
    if (update.error) {
      progress.hidden = true
      start.textContent = '重新准备'
      vc.hidden = !update.runtime
      start.disabled = skip.disabled = false
    }
  })
})
