'use strict'
const { app, BrowserWindow, ipcMain, dialog, shell } = require('electron')
const path = require('node:path')
const fs = require('node:fs')
const { spawn } = require('node:child_process')
const readline = require('node:readline')
const { readViduSdk } = require('./vidu-sdk.cjs')

// Full local builds do not have this marker. External builds never auto-fetch.
function needsSetup(root) {
  if (!app.isPackaged || !fs.existsSync(path.join(root, 'portable.txt'))) return false
  // Upgrading over a previous portable directory can leave the old SDK and
  // its ready marker behind. Require this release's completed setup.
  try {
    const version = fs.readFileSync(path.join(root, 'components.ready'), 'ascii').trim()
    if (!version || version !== fs.readFileSync(path.join(root, 'portable.txt'), 'ascii').trim()) return true
    readViduSdk(root)
  } catch { return true }
  return ['runtime/Lib/site-packages/pyvirtualcam/_native_windows_unity_capture.cp312-win_amd64.pyd',
    'modules/vidu-rtc/runtime/AliRTCSdk.dll', 'modules/xmax-rtc/runtime/XmaxSDK.dll',
    'modules/xmax-rtc/runtime/agora_rtc_sdk.dll'].some(name => !fs.existsSync(path.join(root, name)))
}

function openSetup(root, env) {
  const window = new BrowserWindow({
    title: 'RoleChange', icon: path.join(__dirname, 'icon.ico'),
    useContentSize: true, width: 760, height: 510, resizable: false, maximizable: false,
    show: false, backgroundColor: '#14171b', autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'setup-preload.cjs'), sandbox: true,
      contextIsolation: true, partition: 'rolechange-setup', nodeIntegration: false,
      webSecurity: true, webviewTag: false, devTools: false }
  })
  const view = window.webContents
  view.session.setPermissionRequestHandler((_wc, _permission, cb) => cb(false))
  view.session.setPermissionCheckHandler(() => false)
  view.setWindowOpenHandler(() => ({ action: 'deny' }))
  view.on('will-navigate', event => event.preventDefault())
  view.on('will-redirect', event => event.preventDefault())
  let worker, finish, completed = false
  const done = new Promise(resolve => { finish = resolve })
  const send = update => {
    if (!view.isDestroyed()) view.send('component-status', update)
  }
  function complete() {
    if (completed) return
    completed = true
    ipcMain.removeListener('prepare-components', action)
    window.hide()
    finish(true)
  }
  function install() {
    const proc = spawn(path.join(root, 'runtime/python.exe'), ['-B', '-X', 'utf8', '-u', '-m', 'server.components'],
      { env, cwd: root, windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] })
    worker = proc
    let last
    readline.createInterface({ input: proc.stdout }).on('line', line => {
      try {
        const s = JSON.parse(line)
        if (typeof s.message === 'string') {
          last = s
          if (!s.error) send(s)
        }
      } catch {}
    })
    proc.once('error', () => { last = { error: true, message: '无法启动组件工具，请检查解压目录。' } })
    proc.once('close', code => {
      worker = null
      if (window.isDestroyed()) return
      if (code === 0 && last?.ready && !needsSetup(root)) return complete()
      send(last?.error ? last : { error: true, message: '准备失败，请检查网络或将软件解压到可写目录。' })
    })
  }
  function action(event, name) {
    if (completed || event.sender !== view || event.senderFrame !== view.mainFrame) return
    if (name === 'help') {
      void dialog.showMessageBox(window, {
        title: 'RoleChange', type: 'info', message: '视频组件说明', buttons: ['知道了'],
        detail: '从阿里云、Xmax 官方 GitHub 和 PyPI 下载固定版本，并按 SHA-256 校验。请确认你有相应使用权限。\n\n' +
          '网络受限时，可按软件目录 docs/dependencies.md 的说明准备离线缓存。暂时跳过后可查看工作台，重开应用可继续准备。\n\n' +
          '压缩包自带 RoleChange Camera 安装文件。若尚未安装，请在工作台选择 Vidu 或 Xmax，点「引擎配置 → 安装 RoleChange Camera」，确认安装并同意 Windows 管理员提示。实际使用需要对应服务商的密钥、网络和额度。'
      })
    } else if (name === 'vc' && !worker) {
      void shell.openExternal('https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist').catch(() => {})
    } else if (!worker && name === 'skip') complete()
    else if (!worker && name === 'start') install()
  }
  ipcMain.on('prepare-components', action)
  window.on('closed', () => {
    ipcMain.removeListener('prepare-components', action)
    if (worker) worker.kill()
    if (!completed) finish(false)
  })
  view.once('render-process-gone', () => { if (!window.isDestroyed()) window.destroy() })
  window.loadFile(path.join(__dirname, 'setup.html')).then(() => {
    if (!window.isDestroyed() && !completed) window.show()
  }).catch(() => {
    if (window.isDestroyed()) return
    dialog.showErrorBox('RoleChange', '组件准备窗口无法加载，请完整解压软件。')
    window.destroy()
  })
  return { window, done }
}

module.exports = { needsSetup, openSetup }
