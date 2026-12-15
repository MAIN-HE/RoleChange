// node tests/vidu-media.cjs. Synthetic browser, camera, WebCodecs and RTC, no devices or network.
'use strict'
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const html = fs.readFileSync(path.join(__dirname, '../desktop/vidu-media.html'), 'utf8')
const source = fs.readFileSync(path.join(__dirname, '../desktop/vidu-media.js'), 'utf8')
const tick = () => new Promise(resolve => setImmediate(resolve))
const valid = { kind: 'videoinput', label: 'Fixture (12Ab:34cd)', deviceId: 'pinned' }
const config = { camera: 'Fixture', bounds: [1280, 720], render_uid: 'target',
  rtc: { token: 'fixture', provider: 'artc', user_id: 'input' } }

function fixture(devices = [valid], Processor) {
  const calls = { setup: [], frames: [], fail: [], open: [], subscribe: [], view: [], closed: 0, released: 0 }
  const track = new EventTarget()
  track.stop = () => { track.readyState = 'ended' }
  track.getSettings = () => ({ deviceId: 'pinned' })
  track.readyState = 'live'
  const stream = { getTracks: () => [track], getVideoTracks: () => [track],
    clone: () => {
      const cloned = { stop() { cloned.ended = true } }
      return { getTracks: () => [cloned], getVideoTracks: () => [cloned] }
    } }
  const media = new EventTarget()
  media.enumerateDevices = async () => devices
  media.getUserMedia = async options => {
    calls.open.push(options)
    assert.equal(options.audio, false)
    assert.equal(options.video.deviceId.exact, 'pinned')
    return stream
  }
  const window = new EventTarget()
  const remote = { muted: true, readyState: 4, videoWidth: 2, videoHeight: 2, addEventListener() {},
    pause() {}, requestVideoFrameCallback(fn) { this.next = fn; return 1 },
    cancelVideoFrameCallback() { this.next = null } }
  const local = { pause() {} }
  const document = {
    getElementById: id => id === 'src' ? local : remote,
    createElement: tag => {
      assert.equal(tag, 'canvas')
      return { getContext: () => ({
        drawImage: input => assert.ok(input === remote || input instanceof VideoFrame),
        getImageData: () => ({ data: new Uint8Array([255, 0, 0, 255, 255, 0, 0, 255,
          255, 0, 0, 255, 255, 0, 0, 255]) })
      }) }
    }
  }
  const codec = { format: 'I420' }
  class VideoFrame {
    constructor(video) {
      assert.equal(video, remote)
      this.format = codec.format
      this.visibleRect = { width: 2, height: 2 }
    }
    async copyTo(bytes, { layout }) {
      assert.equal(layout[1].offset, 4)
      if (this.format === 'I420') assert.equal(layout[2].offset, 5)
      bytes.set([99, 100, 101, 102, 60, 80])
    }
    close() { calls.released++ }
  }
  const engine = new EventEmitter()
  for (const name of ['setChannelProfile', 'publishLocalAudioStream', 'publishLocalVideoStream',
    'setDefaultSubscribeAllRemoteAudioStreams', 'setDefaultSubscribeAllRemoteVideoStreams',
    'setCameraCapturerConfiguration', 'joinChannel', 'setLocalViewConfig', 'destroy']) {
    engine[name] = (...args) => calls.setup.push([name, ...args])
  }
  engine.setRemoteViewConfig = (...args) => calls.view.push(args)
  engine.subscribeRemoteMediaStream = (...args) => calls.subscribe.push(args)
  engine.getCurrentCameraDeviceId = () => 'pinned'
  engine.startPreview = async () => { local.srcObject = await media.getUserMedia({ video: true }) }
  window.AliRtcEngine = { setLogLevel(n) { assert.equal(n, 5) }, isSupported: () => ({ support: true }), getInstance: () => engine }
  let start, stop
  const api = window.viduWorker = {
    start(fn) { assert.equal(start, undefined); start = fn },
    onStop(fn) { assert.equal(stop, undefined); stop = fn },
    fail(code) { calls.fail.push(code) },
    async frame(data, width, height) { calls.frames.push([Array.from(data), width, height]) },
    closed() { calls.closed++ }
  }
  vm.runInNewContext(source, { window, document, navigator: { mediaDevices: media },
    setTimeout, clearTimeout, DOMException, VideoFrame, MediaStreamTrackProcessor: Processor })
  window.dispatchEvent(new Event('DOMContentLoaded'))
  return { start, stop, api, engine, media, calls, remote, codec, track }
}

async function test() {
  assert.ok(html.indexOf('./vidu-media.js') < html.indexOf('./aliyun-rtc-sdk.js'))
  for (const devices of [[], [valid, valid], [valid, { ...valid, label: 'Fixture' }],
    [{ ...valid, label: 'Fixture (other)' }], [{ ...valid, deviceId: 'default' }],
    [{ ...valid, label: '' }], [{ ...valid, kind: 'audioinput' }]]) {
    const x = fixture(devices)
    await x.start(config)
    await tick()
    assert.deepEqual(x.calls.fail, [-2])
    assert.deepEqual(x.calls.open, [])
    assert.deepEqual(x.calls.setup, [])
  }
  const changed = fixture()
  changed.track.getSettings = () => ({ deviceId: 'unrelated' })
  await changed.start(config)
  assert.deepEqual(changed.calls.fail, [-3])
  assert.equal(changed.track.readyState, 'ended')
  const bad = fixture()
  await bad.start({ ...config, render_uid: 'input' })
  assert.deepEqual(bad.calls.fail, [-10])
  assert.equal(bad.calls.open.length, 0)

  const x = fixture()
  await x.start(config)
  await x.start(config)
  assert.equal(x.calls.open.length, 1)
  await x.media.getUserMedia({ video: true })
  assert.equal(x.calls.open.length, 1)
  const setup = Object.fromEntries(x.calls.setup)
  assert.equal(setup.publishLocalAudioStream, false)
  assert.equal(setup.setDefaultSubscribeAllRemoteAudioStreams, false)
  assert.equal(setup.setDefaultSubscribeAllRemoteVideoStreams, false)
  assert.equal(setup.setCameraCapturerConfiguration.deviceId, 'pinned')
  assert.equal(setup.publishLocalVideoStream, true)
  await assert.rejects(x.media.getUserMedia({ video: true, audio: true }))
  await assert.rejects(x.media.getDisplayMedia({ video: true }))
  assert.equal(x.calls.open.length, 1)

  const online = user => {
    x.engine.emit('remoteUserOnLineNotify', user)
    x.engine.emit('remoteTrackAvailableNotify', user, 0, 1)
    x.engine.emit('videoSubscribeStateChanged', user, 2, 3)
  }
  online('other')
  assert.deepEqual(x.calls.subscribe, [])
  assert.deepEqual(x.calls.view, [])
  online('target')
  assert.deepEqual(x.calls.subscribe, [['target', 1, true, false]])
  assert.deepEqual(x.calls.view, [[x.remote, 'target', 1]])
  for (const format of ['I420', 'NV12', 'RGBX']) {
    x.codec.format = format
    await x.remote.next()
  }
  assert.deepEqual(x.calls.frames, [
    [[99, 100, 101, 102, 60, 80], 2, 2], [[99, 100, 101, 102, 60, 80], 2, 2],
    [[82, 82, 82, 82, 90, 240], 2, 2]
  ])
  assert.equal(x.calls.released, 3)
  let resume
  x.api.frame = () => new Promise(resolve => { resume = resolve })
  const first = x.remote.next()
  await tick()
  await x.remote.next()
  assert.equal(x.calls.released, 4)
  resume()
  await first
  x.engine.emit('remoteUserOffLineNotify', 'target')
  assert.equal(x.remote.next, null)
  online('target')
  assert.equal(x.calls.subscribe.length, 2)
  x.stop()
  x.stop()
  await tick()
  assert.equal(x.calls.closed, 1)
  assert.equal(x.track.readyState, 'ended')
  assert.deepEqual(x.calls.fail, [])
  assert.equal(x.remote.next, null)

  const missing = fixture()
  missing.engine.joinChannel = async () => { throw Error('sensitive provider diagnostic') }
  await missing.start(config)
  assert.deepEqual(missing.calls.fail, [-5])
  assert.equal(missing.calls.open.length, 0)
  const race = fixture()
  let release
  race.engine.joinChannel = () => new Promise(resolve => { release = resolve })
  const pending = race.start(config)
  await tick()
  race.stop()
  release()
  await pending
  assert.equal(race.calls.open.length, 0)
  assert.deepEqual(race.calls.fail, [])

  const unplug = fixture([{ ...valid, label: 'Fixture' }])
  await unplug.start(config)
  unplug.media.enumerateDevices = async () => [{ ...valid, deviceId: 'replacement' }]
  unplug.media.dispatchEvent(new Event('devicechange'))
  await tick()
  assert.deepEqual(unplug.calls.fail, [-2])
  assert.equal(unplug.track.readyState, 'ended')
  await testDecodedTrack()
  console.log('OK: camera pinning and cloning, muted capture, target subscription, direct track replacement, video fallback, I420 packing, backpressure, stop races.')
}

async function testDecodedTrack() {
  const readers = []
  let current, released = 0, unlock
  class Processor {
    constructor({ track, maxBufferSize }) {
      assert.equal(track, current)
      assert.equal(maxBufferSize, 1)
      const stream = {
        read() { return new Promise(resolve => { stream.resolve = resolve }) },
        async cancel() { stream.cancelled = true; stream.resolve({ done: true }) },
        releaseLock() { stream.unlocked = true }
      }
      readers.push(stream)
      this.readable = { getReader: () => stream }
    }
  }
  const x = fixture([valid], Processor)
  await x.start(config)
  x.engine.getVideoTrack = async ({ userId, streamType }) => {
    assert.equal(userId, 'target')
    assert.equal(streamType, 0)
    return current
  }
  const sent = []
  x.api.frame = (bytes, w, h) => {
    assert.equal(bytes.byteLength, w * h * 3 / 2)
    sent.push([w, h])
    return new Promise(resolve => { unlock = resolve })
  }
  const send = async (width, height) => {
    const value = {
      displayWidth: width, displayHeight: height, visibleRect: { width, height },
      format: 'I420',
      copyTo(dst, { layout }) {
        assert.equal(layout[1].offset, width * height)
        assert.equal(layout[2].stride, width / 2)
      },
      close() { released++ }
    }
    readers.at(-1).resolve({ value })
    await tick()
  }
  async function replace() {
    current = { kind: 'video', readyState: 'live' }
    x.engine.emit('videoSubscribeStateChanged', 'target', 2, 3)
    await tick()
    assert.ok(!x.remote.next)
  }
  await replace()
  await send(1364, 768)
  await send(1364, 768)
  assert.equal(sent.length, 1)
  assert.equal(released, 2)
  unlock()
  await tick()
  await replace()
  assert.equal(readers.length, 2)
  assert.ok(readers[0].cancelled && readers[0].unlocked)
  await send(1936, 1088)
  assert.deepEqual(sent, [[1364, 768], [1936, 1088]])
  unlock()
  await tick()
  readers[1].resolve({ done: true })
  await tick()
  assert.equal(typeof x.remote.next, 'function')
  await replace()
  x.stop()
  await tick()
  assert.ok(readers[2].cancelled && readers[2].unlocked)
  assert.equal(x.calls.closed, 1)
  assert.equal(released, 3)
  assert.deepEqual(x.calls.fail, [])
}

test().catch(error => {
  console.error(error)
  process.exitCode = 1
})
