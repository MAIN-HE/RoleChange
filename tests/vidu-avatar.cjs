// node tests/vidu-avatar.cjs [--sdk]. No endpoint enumeration, real capture, playback or network.
'use strict'
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const root = path.resolve(__dirname, '..')
const html = fs.readFileSync(path.join(root, 'desktop/vidu-avatar.html'), 'utf8')
const source = fs.readFileSync(path.join(root, 'desktop/vidu-avatar.js'), 'utf8')
const config = { mode: 'avatar', microphone_consent: true, bounds: [1280, 720],
  rtc: { provider: 'artc', token: 'fixture', user_id: 'local' } }
const endpoints = ['audioinput', 'audiooutput'].flatMap((kind, i) =>
  ['default', i ? 'out' : 'mic'].map(deviceId => ({ kind, deviceId, groupId: kind, label: kind })))
const tick = () => new Promise(resolve => setImmediate(resolve))

class Stream {
  constructor(tracks) { this.tracks = tracks }
  getTracks() { return this.tracks }
  getAudioTracks() { return this.tracks.filter(t => t.kind === 'audio') }
  clone() { return new Stream(this.tracks.map(t => new Track(t.deviceId))) }
}
class Track extends EventTarget {
  constructor(id) {
    super()
    this.kind = 'audio'
    this.readyState = 'live'
    this.deviceId = id
  }
  stop() { this.readyState = 'ended' }
  getSettings() { return { deviceId: this.deviceId } }
}

function fixture() {
  const calls = { enumerate: 0, open: [], audio: [], video: [], subscribed: [], views: [],
    playback: [], closed: 0, failures: [], frames: [] }
  let start, stop
  const window = new EventTarget()
  window.viduWorker = {
    start(fn) { start = fn }, onStop(fn) { stop = fn },
    async frame(bytes, w, h) { calls.frames.push([Array.from(bytes), w, h]) },
    fail(code) { calls.failures.push(code) },
    closed() { calls.closed++ }
  }
  const media = new EventTarget()
  media.enumerateDevices = async () => { calls.enumerate++; return endpoints }
  const mic = new Track('mic')
  const voice = new Track('remote-voice')
  media.getUserMedia = async constraints => {
    calls.open.push(constraints)
    return new Stream([mic])
  }
  const speaker = new EventTarget()
  speaker.setSinkId = async id => { calls.sink = id }
  speaker.play = async () => { calls.playback.push(speaker.srcObject.getAudioTracks()[0]) }
  speaker.pause = () => {}
  const remote = new EventTarget()
  Object.assign(remote, { pause() {}, readyState: 4, videoWidth: 2, videoHeight: 2,
    requestVideoFrameCallback(fn) { remote.next = fn; return 1 },
    cancelVideoFrameCallback() { remote.next = null } })
  const document = { getElementById: id => ({ speaker, sink: remote })[id] }
  const engine = new EventEmitter()
  let localTrack
  Object.assign(engine, {
    setChannelProfile(name) { assert.equal(name, 'communication') },
    publishLocalAudioStream(flag) { calls.audio.push(flag) },
    publishLocalVideoStream(flag) { calls.video.push(flag) },
    enableLocalVideo(flag) { calls.video.push(flag) },
    setDefaultSubscribeAllRemoteAudioStreams(flag) { assert.equal(flag, false) },
    setDefaultSubscribeAllRemoteVideoStreams(flag) { assert.equal(flag, false) },
    muteAllRemoteAudioPlaying(flag) { assert.equal(flag, true) },
    setPlayoutVolume(volume) { assert.equal(volume, 0) },
    async joinChannel(token, uid) { assert.equal(token, 'fixture'); assert.equal(uid, 'local') },
    async startAudioCapture() {
      localTrack = (await media.getUserMedia({ audio: true })).getAudioTracks()[0]
    },
    async getAudioTrack(uid) { return uid ? voice : localTrack },
    subscribeRemoteMediaStream(...args) { calls.subscribed.push(args) },
    setRemoteViewConfig(el, uid, track) { assert.equal(el, remote); calls.views.push([uid, track]) },
    destroy() { calls.destroyed = true }
  })
  window.AliRtcEngine = {
    setLogLevel(level) { assert.equal(level, 5) }, isSupported: () => ({ support: true }), getInstance: () => engine
  }
  class VideoFrame {
    constructor(video) { assert.equal(video, remote) }
    format = 'I420'
    visibleRect = { width: 2, height: 2 }
    copyTo(bytes) { bytes.set([120, 121, 122, 123, 76, 45]) }
    close() {}
  }
  vm.runInNewContext(source, { window, document, navigator: { mediaDevices: media }, setTimeout, clearTimeout,
    MediaStream: Stream, DOMException, VideoFrame })
  window.dispatchEvent(new Event('DOMContentLoaded'))
  return { calls, engine, start, stop, mic, voice, media, remote, speaker }
}

async function offline() {
  assert.ok(html.indexOf('./vidu-avatar.js') < html.indexOf('./aliyun-rtc-sdk.js'))
  for (const values of [{ mode: 'edit' }, { microphone_consent: false }, { microphone_consent: 1 },
    { microphone_consent: 'yes' }, { camera: 'camera' }, { camera_id: 'id' }, { render_uid: 'fixed' }]) {
    const x = fixture()
    await x.start({ ...config, ...values })
    assert.deepEqual(x.calls.failures, [-14])
    assert.equal(x.calls.enumerate, 0)
    assert.equal(x.calls.open.length, 0)
  }
  for (const [missing, error] of [['mic', -11], ['out', -12]]) {
    const x = fixture()
    x.media.enumerateDevices = async () => endpoints.filter(d => d.deviceId !== missing)
    await x.start(config)
    assert.deepEqual(x.calls.failures, [error])
    assert.equal(x.calls.open.length, 0)
  }
  const x = fixture()
  await assert.rejects(x.media.getUserMedia({ audio: true }))
  await x.start(config)
  await x.start(config)
  await assert.rejects(x.media.getDisplayMedia({ video: true }))
  await assert.rejects(x.media.getUserMedia({ video: true, audio: true }))
  await x.media.getUserMedia({ audio: true })
  assert.equal(x.calls.open.length, 1)
  assert.equal(x.calls.open[0].audio.deviceId.exact, 'mic')
  assert.equal(x.calls.open[0].video, false)
  assert.equal(x.calls.sink, 'out')
  assert.deepEqual(x.calls.audio, [false, true])
  assert.deepEqual(x.calls.video, [false, false])
  x.engine.emit('remoteTrackAvailableNotify', 'local', 1, 1)
  x.engine.emit('remoteTrackAvailableNotify', 'face', 0, 1)
  x.engine.emit('remoteTrackAvailableNotify', 'voice', 1, 0)
  assert.deepEqual(x.calls.subscribed, [['face', 1, true, false], ['voice', 1, false, true]])
  x.engine.emit('audioSubscribeStateChanged', 'face', 2, 3)
  x.engine.emit('videoSubscribeStateChanged', 'voice', 2, 3)
  assert.deepEqual(x.calls.playback, [])
  assert.deepEqual(x.calls.views, [])
  x.engine.emit('audioSubscribeStateChanged', 'voice', 2, 3)
  x.engine.emit('videoSubscribeStateChanged', 'face', 2, 3)
  await tick()
  assert.deepEqual(x.calls.playback, [x.voice])
  assert.deepEqual(x.calls.views, [['face', 1]])
  assert.deepEqual(x.calls.frames, [])
  await x.remote.next()
  assert.deepEqual(x.calls.frames, [[[120, 121, 122, 123, 76, 45], 2, 2]])
  x.stop()
  x.stop()
  await tick()
  assert.equal(x.mic.readyState, 'ended')
  assert.equal(x.calls.closed, 1)
  assert.equal(x.calls.destroyed, true)
  assert.equal(x.speaker.srcObject, null)
  assert.deepEqual(x.calls.failures, [])

  for (const [audio, video] of [[0, 1], [1, 0], [2, 0], [0, 3], [0, 2]]) {
    const y = fixture()
    await y.start(config)
    y.engine.emit('remoteTrackAvailableNotify', 'one', 1, 1)
    y.engine.emit('remoteTrackAvailableNotify', 'one', 0, 0)
    y.engine.emit('remoteTrackAvailableNotify', 'two', audio, video)
    assert.deepEqual(y.calls.subscribed, [['one', 1, true, true]])
    assert.deepEqual(y.calls.failures, [-15])
    assert.equal(y.mic.readyState, 'ended')
  }
  for (const [id, expected] of [['mic', -11], ['out', -12]]) {
    const y = fixture()
    await y.start(config)
    y.media.enumerateDevices = async () => endpoints.map(d =>
      d.deviceId === id ? { ...d, deviceId: 'replacement' } : d)
    y.media.dispatchEvent(new Event('devicechange'))
    await tick()
    assert.deepEqual(y.calls.failures, [expected])
    assert.equal(y.mic.readyState, 'ended')
    assert.equal(y.calls.open.length, 1)
  }
  const wrong = fixture()
  wrong.mic.deviceId = 'other'
  await wrong.start(config)
  assert.deepEqual(wrong.calls.failures, [-11])
  assert.equal(wrong.mic.readyState, 'ended')
  assert.deepEqual(wrong.calls.audio, [false])
  const blocked = fixture()
  blocked.speaker.setSinkId = async () => { throw Error('private device diagnostic') }
  await blocked.start(config)
  assert.deepEqual(blocked.calls.failures, [-12])
  assert.equal(blocked.calls.open.length, 0)
  const race = fixture()
  let finish
  race.engine.joinChannel = () => new Promise(resolve => { finish = resolve })
  const pending = race.start(config)
  await tick()
  race.stop()
  finish()
  await pending
  assert.equal(race.calls.open.length, 0)
  assert.equal(race.calls.closed, 1)
  console.log('OK: Avatar consent, default devices, capture isolation, separate publishers, ambiguity, I420, shutdown.')
}

async function sdkCheck() {
  const { chromium } = require('../desktop/node_modules/playwright-core')
  const { readViduSdk } = require('../desktop/vidu-sdk.cjs')
  const files = {
    'vidu-avatar.html': html, 'vidu-avatar.js': source, 'aliyun-rtc-sdk.js': readViduSdk(root)
  }
  const base = 'http://127.0.0.1:59088/'
  const work = path.join(root, 'build', 'tests', 'avatar-sdk')
  fs.mkdirSync(work, { recursive: true })
  const browser = await chromium.launch({
    channel: 'chrome', headless: true,
    args: ['--use-fake-device-for-media-stream', '--mute-audio', '--disable-background-networking',
      '--disable-breakpad', '--disable-crash-reporter', '--disable-logging'],
    env: { ...process.env, TMP: work, TEMP: work, LOCALAPPDATA: work, APPDATA: work }
  })
  try {
    const page = await browser.newPage({ serviceWorkers: 'block' })
    await page.routeWebSocket('**/*', socket => socket.close())
    await page.route('**/*', route => {
      const url = route.request().url()
      const name = url.startsWith(base) && url.slice(base.length)
      if (!name || !Object.hasOwn(files, name)) return route.abort()
      return route.fulfill({ body: files[name], contentType: name.endsWith('html') ? 'text/html' : 'text/javascript',
        headers: { 'Permissions-Policy': 'microphone=(), camera=(), display-capture=()',
          'Content-Security-Policy': "default-src 'none'; script-src 'self'; connect-src 'none'; media-src blob:; worker-src blob:" } })
    })
    await page.addInitScript(({ config, endpoints }) => {
      const result = window.result = { captures: 0, playback: 0, closed: false, error: 0 }
      const silent = new MediaStreamTrackGenerator({ kind: 'audio' })
      const voice = new MediaStreamTrackGenerator({ kind: 'audio' })
      navigator.mediaDevices.enumerateDevices = async () => endpoints
      navigator.mediaDevices.getUserMedia = async options => {
        if (options.video || options.audio?.deviceId?.exact !== 'mic') throw Error()
        result.captures++
        silent.getSettings = () => ({ deviceId: 'mic' })
        return new MediaStream([silent])
      }
      HTMLMediaElement.prototype.setSinkId = async id => { if (id !== 'out') throw Error() }
      HTMLMediaElement.prototype.play = async function () {
        if (this.id === 'speaker' && this.srcObject.getAudioTracks()[0] === voice) result.playback++
      }
      let stop
      window.viduWorker = {
        onStop(fn) { stop = fn },
        start(fn) {
          const ali = window.AliRtcEngine
          ali.setLogLevel(5)
          result.version = ali.getSdkVersion()
          const engine = ali.getInstance()
          const publish = engine.publishLocalAudioStream.bind(engine)
          const audio = engine.getAudioTrack.bind(engine)
          // Use only the local device pipeline. The test never connects to a room.
          engine.joinChannel = async () => {}
          engine.destroy = async () => {}
          engine.subscribeRemoteMediaStream = (uid, track, video, audio) => {
            if (uid !== 'voice' || track !== 1 || video || !audio) throw Error()
            engine.emit('audioSubscribeStateChanged', 'voice', 2, 3)
          }
          engine.getAudioTrack = uid => uid === 'voice' ? voice : audio(uid)
          engine.publishLocalAudioStream = async enabled => {
            if (!enabled) return publish(false)
            engine.emit('remoteTrackAvailableNotify', 'voice', 1, 0)
            setTimeout(stop, 200)
          }
          fn(config)
        },
        frame() { throw Error() },
        fail(code) { result.error = code },
        closed() { result.closed = true }
      }
    }, { config, endpoints })
    await page.goto(base + 'vidu-avatar.html')
    await page.waitForFunction(() => window.result.closed, null, { timeout: 6000 })
    const result = await page.evaluate(() => window.result)
    assert.equal(result.version, '7.1.9')
    assert.equal(result.error, 0)
    assert.equal(result.captures, 1)
    assert.equal(result.playback, 1)
    console.log('OK: ARTC Web 7.1.9 local microphone pipeline with synthetic tracks, simulated playback and network disabled.')
  } finally {
    await browser.close()
  }
}

offline().then(() => process.argv.includes('--sdk') && sdkCheck()).catch(error => {
  console.error(error)
  process.exitCode = 1
})
