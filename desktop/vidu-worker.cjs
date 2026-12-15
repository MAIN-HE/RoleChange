'use strict'
const { app, BrowserWindow, protocol, ipcMain } = require('electron')
const fs = require('node:fs')
const path = require('node:path')
const net = require('node:net')
const { readViduSdk } = require('./vidu-sdk.cjs')

const root = app.isPackaged ? path.join(process.resourcesPath, 'core') : path.resolve(__dirname, '..')
const origin = 'rolemedia://local/'
const profile = path.join(process.cwd(), 'media-profile')
fs.mkdirSync(profile, { recursive: true })
app.setPath('userData', profile)
app.setPath('sessionData', profile)
app.setPath('crashDumps', profile)
app.commandLine.appendSwitch('disable-background-networking')
app.commandLine.appendSwitch('disable-component-update')
app.commandLine.appendSwitch('disable-http-cache')
app.commandLine.appendSwitch('disable-logging')
app.commandLine.appendSwitch('no-proxy-server')
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required')
protocol.registerSchemesAsPrivileged([{ scheme: 'rolemedia', privileges: {
  standard: true, secure: true, supportFetchAPI: true
} }])

let win, config, ready = false, stopping = false, sending = false, fatal = false
const channelName = process.argv.find(arg => /^--media-pipe=[0-9a-f]{32}$/.test(arg))
if (!channelName) { app.exit(1); return }
const channel = net.createConnection('\\\\.\\pipe\\RoleChange-' + channelName.split('=')[1])
function exit() {
  stopping = true
  app.exit(fatal ? 1 : 0)
}
function stop() {
  if (stopping) return
  stopping = true
  if (!ready || !win || win.isDestroyed()) return exit()
  setTimeout(exit, 1200)
  win.webContents.send('media-stop')
}
// The parent verifies our PID before sending anything. A 12-byte header precedes each I420
// frame. A negative first word is a locally defined failure code.
function packet(code, width = 0, height = 0) {
  const header = Buffer.alloc(12)
  header.writeInt32LE(code, 0)
  header.writeUInt32LE(width, 4)
  header.writeUInt32LE(height, 8)
  return header
}
function fail(code = -10) {
  if (fatal || stopping) return
  fatal = true
  if (![-2, -3, -4, -5, -6, -7, -9, -10, -11, -12, -13, -14, -15].includes(code)) code = -10
  channel.write(packet(code), stop)
  setTimeout(exit, 1700)
}
process.on('uncaughtException', () => fail())
process.on('unhandledRejection', () => fail())
channel.on('error', stop)
channel.on('close', stop)
const startup = setTimeout(() => fail(), 10000)
let input = ''
channel.setEncoding('utf8')
channel.on('data', part => {
  if (config || ready || stopping) return stop()
  input += part
  if (input.length > 65536) return fail()
  if (!input.endsWith('\n')) return
  try {
    const { mode, rtc, render_uid, camera, bounds, microphone_consent } = JSON.parse(input)
    input = ''
    if (!rtc?.token || rtc.provider !== 'artc' || !rtc.user_id || !Array.isArray(bounds)) return fail()
    if (mode === 'avatar') {
      if (microphone_consent !== true || camera !== undefined || render_uid !== undefined) return fail(-14)
      config = { mode, rtc, bounds, microphone_consent }
    } else if (mode === 'edit' && microphone_consent === undefined && camera && render_uid && rtc.user_id !== render_uid) {
      config = { mode, rtc, render_uid, camera, bounds }
    } else return fail()
    app.whenReady().then(open).catch(() => fail())
  } catch { fail() }
})

async function open() {
  if (stopping) return
  const avatar = config.mode === 'avatar'
  const page = avatar ? 'vidu-avatar' : 'vidu-media'
  const url = origin + page + '.html'
  const capture = avatar ? 'audio' : 'video'
  const sdk = readViduSdk(root)
  win = new BrowserWindow({
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'vidu-preload.cjs'), partition: page,
      contextIsolation: true, nodeIntegration: false, webSecurity: true, sandbox: true,
      backgroundThrottling: false, webviewTag: false, devTools: false, spellcheck: false
    }
  })
  const view = win.webContents
  const session = view.session
  const own = event => event.sender === view && event.senderFrame === view.mainFrame && view.getURL() === url
  const scripts = new Map([
    [page + '.html', fs.readFileSync(path.join(__dirname, page + '.html'))],
    [page + '.js', fs.readFileSync(path.join(__dirname, page + '.js'))],
    ['aliyun-rtc-sdk.js', sdk]
  ])
  session.protocol.handle('rolemedia', request => {
    const name = request.url.slice(origin.length)
    if (!request.url.startsWith(origin) || !scripts.has(name)) return new Response(null, { status: 404 })
    return new Response(scripts.get(name), { headers: {
      'Content-Type': name.endsWith('.html') ? 'text/html;charset=utf-8' : 'text/javascript;charset=utf-8',
      'Content-Security-Policy': "default-src 'none'; script-src 'self'; connect-src https: wss:; worker-src blob:; media-src blob:; style-src 'unsafe-inline'; frame-src 'none'; base-uri 'none'",
      'Permissions-Policy': avatar ? 'camera=(), display-capture=()' : 'microphone=(), display-capture=()',
      'Cache-Control': 'no-store'
    } })
  })
  view.setWindowOpenHandler(() => ({ action: 'deny' }))
  view.on('will-navigate', event => event.preventDefault())
  view.on('will-redirect', event => event.preventDefault())
  view.on('render-process-gone', () => fail())
  view.setAudioMuted(!avatar)
  const authorized = wc => wc === view && wc.getURL() === url && !stopping && !fatal
  session.setPermissionCheckHandler((wc, permission, _origin, info) => authorized(wc) && (
    (permission === 'media' && info?.mediaType === capture) || (avatar && permission === 'speaker-selection')))
  session.setPermissionRequestHandler((wc, permission, reply, info) => {
    reply(authorized(wc) && ((permission === 'media' && info.mediaTypes?.length === 1 &&
      info.mediaTypes[0] === capture) || (avatar && permission === 'speaker-selection')))
  })
  ipcMain.on('media-ready', event => {
    if (!own(event) || ready || stopping || !config) return
    clearTimeout(startup)
    ready = true
    view.send('media-config', config)
    config = null
  })
  ipcMain.on('media-error', (event, code) => { if (own(event)) fail(code) })
  ipcMain.on('media-closed', event => { if (own(event) && stopping) exit() })
  ipcMain.handle('media-frame', async (event, bytes, w, h) => {
    if (!own(event) || !ready || stopping || fatal || sending) return false
    if (![w, h].every(n => Number.isInteger(n) && n > 0 && n <= 2560 && n % 2 === 0) ||
        w * h > 2560 * 1440 || !(bytes instanceof Uint8Array) || bytes.length !== w * h * 3 / 2) {
      fail(-4)
      return false
    }
    sending = true
    try {
      channel.write(packet(bytes.length, w, h))
      await new Promise(resolve => channel.write(bytes, resolve))
      return true
    } finally { sending = false }
  })
  await win.loadURL(url)
}
