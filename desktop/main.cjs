'use strict'
// The editing media worker has its own temporary profile and no access to
// the desktop's IPC, browser session or API bearer. It never takes the UI lock.
if (process.argv.includes('--vidu-media-worker')) {
  require('./vidu-worker.cjs')
  return
}
const { app, BrowserWindow, Menu, ipcMain, dialog, screen, shell } = require('electron')
const { randomBytes } = require('node:crypto')
const { spawn, execFile } = require('node:child_process')
const path = require('node:path')
const fs = require('node:fs')
const readline = require('node:readline')
const { needsSetup, openSetup } = require('./setup.cjs')

const root = app.isPackaged ? path.join(process.resourcesPath, 'core') : path.resolve(__dirname, '..')
const data = path.join(process.env.LOCALAPPDATA, 'RoleChange')
const profile = path.join(data, 'desktop')
const temp = path.join(data, 'tmp')
for (const dir of [data, profile, temp]) fs.mkdirSync(dir, { recursive: true })
app.setName('RoleChange')
app.setPath('userData', profile)
app.setPath('temp', temp)
app.setPath('crashDumps', path.join(data, 'crashes'))
app.setAppUserModelId('com.rolechange.desktop')
app.commandLine.appendSwitch('disable-background-networking')
// Only the Python session adapters need internet access. Block even Chromium's
// own background lookups (including the network service's connectivity checks).
app.commandLine.appendSwitch('host-resolver-rules', 'MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost')
app.commandLine.appendSwitch('disable-component-update')
app.commandLine.appendSwitch('no-proxy-server')
app.commandLine.appendSwitch('disable-http-cache')

const stopOnly = process.argv.includes('--rolechange-stop')
const token = randomBytes(32).toString('hex')
let win, setupWindow, backend, origin, closing, ended, confirmed = false, quitting = false
const delay = ms => new Promise(resolve => setTimeout(resolve, ms))

function runtimeEnvironment() {
  const runtime = path.join(root, 'runtime')
  const env = {}
  for (const key of ['SystemRoot', 'WINDIR', 'COMSPEC', 'SystemDrive', 'LOCALAPPDATA',
    'USERPROFILE', 'APPDATA', 'PROGRAMDATA', 'ProgramFiles']) {
    if (process.env[key]) env[key] = process.env[key]
  }
  env.PATH = [runtime, path.join(env.SystemRoot, 'System32'), env.SystemRoot].join(';')
  env.TEMP = env.TMP = temp
  env.ROLECHANGE_DATA_DIR = data
  return env
}

function launch() {
  const runtime = path.join(root, 'runtime')
  const env = runtimeEnvironment()
  backend = spawn(path.join(runtime, 'python.exe'), ['-B', '-u', '-X', 'utf8', '-m', 'server.main'],
    { cwd: root, stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true, env })
  ended = new Promise(resolve => backend.once('close', resolve))
  backend.stdin.on('error', () => {})
  return new Promise((resolve, reject) => {
    const timer = setTimeout(reject, 25000)
    backend.once('error', reject)
    backend.once('close', () => {
      clearTimeout(timer)
      if (!origin) reject()
      else if (!closing) void shutdown()
    })
    const lines = readline.createInterface({ input: backend.stdout })
    lines.on('line', line => {
      let state
      try { state = JSON.parse(line) } catch { return }
      if (state.failed) reject()
      if (state.closed) confirmed = state.uncertain === false
      if (Number.isInteger(state.ready) && state.ready > 0 && state.ready <= 65535) {
        clearTimeout(timer)
        resolve('http://127.0.0.1:' + state.ready)
      }
    })
    backend.stdin.write(JSON.stringify({ directory: data, token }) + '\n')
  })
}

function saveDraft() {
  if (!win || win.isDestroyed() || win.webContents.isDestroyed() || win.webContents.isCrashed()) return
  return new Promise(resolve => {
    ipcMain.once('saved-before-close', resolve)
    win.webContents.send('save-before-close')
    setTimeout(resolve, 1500)
  })
}

async function shutdown() {
  if (closing) return closing
  closing = (async () => {
    if (setupWindow && !setupWindow.isDestroyed()) setupWindow.destroy()
    await saveDraft()
    if (win && !win.isDestroyed()) win.hide()
    if (backend) {
      backend.stdin.end()
      // Avatar creation can be in progress on quit. Allow the backend to
      // hang up the same session and collect its terminal receipt.
      await Promise.race([ended, delay(100000)])
      if (backend.exitCode === null && backend.signalCode === null) {
        backend.kill()
        await Promise.race([ended, delay(3000)])
      }
      if (!confirmed && origin) {
        dialog.showMessageBoxSync({
          type: 'warning', title: 'RoleChange', buttons: ['知道了'],
          message: '未能确认会话结束',
          detail: '如果刚才开始了替换、互动或对话，请在对应服务商控制台核对并结束活动会话，避免继续计费。'
        })
      }
    }
    quitting = true
    app.quit()
  })()
  return closing
}

function installCamera() {
  // A fixed entry point and fixed arguments. Never interpolate renderer-supplied paths.
  const exe = path.join(process.env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
  const script = path.join(root, 'modules', 'virtual-camera', 'Elevate.ps1')
  return new Promise(resolve => {
    execFile(exe, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'RemoteSigned', '-File', script],
      { windowsHide: true }, error => resolve(!error))
  })
}

async function openWindow() {
  Menu.setApplicationMenu(null)
  const area = screen.getPrimaryDisplay().workAreaSize
  win = new BrowserWindow({
    width: Math.min(1280, area.width), height: Math.min(820, area.height),
    minWidth: 920, minHeight: 640, show: false, frame: false,
    title: 'RoleChange', backgroundColor: '#111416', autoHideMenuBar: true,
    icon: path.join(__dirname, 'icon.ico'),
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), nodeIntegration: false,
      sandbox: true, contextIsolation: true, webSecurity: true, webviewTag: false,
      spellcheck: false, partition: 'rolechange-main', devTools: !app.isPackaged }
  })
  const view = win.webContents
  view.session.setPermissionRequestHandler((_wc, _permission, cb) => cb(false))
  view.session.setPermissionCheckHandler(() => false)
  view.session.webRequest.onBeforeSendHeaders((details, next) => {
    if (details.webContentsId !== view.id || !details.url.startsWith(origin + '/')) return next({ cancel: true })
    details.requestHeaders['X-RoleChange'] = token
    next({ requestHeaders: details.requestHeaders })
  })
  view.setWindowOpenHandler(() => ({ action: 'deny' }))
  view.on('will-navigate', event => event.preventDefault())
  view.on('will-redirect', event => event.preventDefault())
  view.on('render-process-gone', () => void shutdown())
  win.on('close', event => {
    if (!quitting) { event.preventDefault(); void shutdown() }
  })
  win.on('query-session-end', () => { if (backend) backend.stdin.end() })
  const notify = () => {
    if (!view.isDestroyed()) view.send('window-state', {
      maximized: win.isMaximized(), fullscreen: win.isFullScreen()
    })
  }
  for (const name of ['maximize', 'unmaximize', 'enter-full-screen', 'leave-full-screen']) win.on(name, notify)
  ipcMain.handle('window-action', async (event, name) => {
    if (event.sender !== view || event.senderFrame !== view.mainFrame ||
        !view.getURL().startsWith(origin + '/') || closing) return false
    switch (name) {
      case 'minimize': win.minimize(); break
      case 'maximize': win.isMaximized() ? win.unmaximize() : win.maximize(); break
      case 'fullscreen': win.setFullScreen(!win.isFullScreen()); break
      case 'close': void shutdown(); break
      case 'installCamera': return installCamera()
      // The renderer may request a provider page, never supply a URL or credential.
      case 'viduApiKeys':
      case 'xmaxApiKeys': {
        const url = name === 'viduApiKeys' ? 'https://platform.vidu.cn/api-keys' : 'https://platform.xmaxai.com/api-keys'
        return shell.openExternal(url).then(() => true, () => false)
      }
      default: return false
    }
    return true
  })
  await view.loadURL(origin + '/')
  if (!closing) { win.show(); notify() }
}

if (!app.requestSingleInstanceLock({ stopOnly }) || stopOnly) {
  app.quit()
} else {
  app.on('second-instance', (_event, _args, _cwd, info) => {
    if (info?.stopOnly) return void shutdown()
    const target = win || setupWindow
    if (target && !target.isDestroyed() && !closing) { target.restore(); target.show(); target.focus() }
  })
  app.on('before-quit', event => {
    if (!quitting) { event.preventDefault(); void shutdown() }
  })
  app.whenReady().then(async () => {
    if (closing) return
    if (needsSetup(root)) {
      Menu.setApplicationMenu(null)
      const setup = openSetup(root, runtimeEnvironment())
      setupWindow = setup.window
      if (!await setup.done) return void shutdown()
      if (closing) return
    }
    origin = await launch()
    if (!closing) await openWindow()
    if (setupWindow && !setupWindow.isDestroyed()) setupWindow.destroy()
    setupWindow = null
  }).catch(() => {
    if (!closing) {
      dialog.showErrorBox('RoleChange 启动失败', '请检查程序目录、独立运行环境和前端资源是否完整。')
      void shutdown()
    }
  })
}
