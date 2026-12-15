// Dedicated, single-use Vidu S3 Editing renderer. No API key or control-plane access.
(() => {
  'use strict'

  const api = window.viduWorker
  const local = document.getElementById('src')
  const remote = document.getElementById('sink')
  const media = navigator.mediaDevices
  const cameraTrack = 1
  const subscribed = 3
  const tracks = new Set()
  let started = false, stopping = false, captureAllowed = false
  let engine, selected, camera, bounds, renderUid, physical
  let active = false, request = null, inFlight = false, generation = 0
  let reader = null, inputTrack = null, streamView = null
  let subscribedToTarget = false, retry = null, stage = -10

  // Never send SDK diagnostics, frame content, device labels or credentials to logs.
  window.addEventListener('unhandledrejection', event => event.preventDefault())
  window.addEventListener('error', event => event.preventDefault())
  window.AliRtcOptionsDisableProxy = true

  function detach() {
    active = false
    generation++
    if (request !== null) remote.cancelVideoFrameCallback(request)
    request = null
    reader?.cancel().catch(() => {})
    reader = inputTrack = null
    streamView?.removeEventListener('addtrack', attach)
    streamView = null
  }

  function stopTracks(stream) {
    for (const track of stream?.getTracks?.() || []) track.stop()
  }

  async function shutdown(code) {
    if (stopping) return
    stopping = true
    captureAllowed = false
    clearTimeout(retry)
    detach()
    media?.removeEventListener('devicechange', checkCamera)
    for (const track of tracks) track.stop()
    tracks.clear()
    for (const element of [local, remote]) {
      stopTracks(element.srcObject)
      element.pause()
      element.srcObject = null
    }
    if (code) api.fail(code)
    // ARTC 7.1.9 destroy() leaves the channel and disposes of all SDK streams.
    const release = async () => {
      if (!engine) return
      if (engine.destroy) await engine.destroy()
      else await engine.leaveChannel()
    }
    let timeout
    await Promise.race([release().catch(() => {}), new Promise(resolve => { timeout = setTimeout(resolve, 850) })])
    clearTimeout(timeout)
    api.closed()
  }

  api.onStop(() => { void shutdown() })
  window.addEventListener('pagehide', () => { void shutdown() }, { once: true })

  async function selectCamera() {
    const matches = (await media.enumerateDevices()).filter(({ kind, label }) =>
      kind === 'videoinput' && (label === camera ||
        label.replace(/ \([0-9a-f]{4}:[0-9a-f]{4}\)$/i, '') === camera))
    if (matches.length !== 1 || !matches[0].deviceId || ['default', 'communications'].includes(matches[0].deviceId)) {
      throw new Error()
    }
    return matches[0].deviceId
  }

  async function checkCamera() {
    if (stopping || !selected) return
    try {
      if (await selectCamera() !== selected) throw new Error()
    } catch {
      void shutdown(-2)
    }
  }

  const denied = () => new DOMException('Capture unavailable', 'NotAllowedError')
  const open = media?.getUserMedia?.bind(media)
  async function openSelected() {
    const stream = await open({
      audio: false,
      video: {
        deviceId: { exact: selected },
        width: { ideal: bounds[0] }, height: { ideal: bounds[1] },
        frameRate: { ideal: 25 }
      }
    })
    try {
      const [track] = stream.getVideoTracks()
      if (stopping || stream.getTracks().length !== 1 || !track || track.readyState !== 'live' ||
          track.getSettings().deviceId !== selected || track.getSettings().displaySurface) throw denied()
      tracks.add(track)
      track.addEventListener('ended', () => { if (!stopping) void shutdown(-3) }, { once: true })
      return stream
    } catch {
      stopTracks(stream)
      throw denied()
    }
  }

  async function capture(options) {
    if (!captureAllowed || stopping || !selected || !options?.video || options.audio) throw denied()
    try {
      if (await selectCamera() !== selected || stopping) throw denied()
      // ARTC may request video twice for one preview. A single acquisition
      // owns the device, and SDK disposal of any clone cannot reopen it.
      const stream = await (physical ??= openSelected())
      if (stopping || stream.getVideoTracks()[0].readyState !== 'live') throw denied()
      const clone = stream.clone()
      const [video] = clone.getVideoTracks()
      tracks.add(video)
      return clone
    } catch {
      if (!stopping) void shutdown(-3)
      throw denied()
    }
  }

  if (open) {
    media.getUserMedia = capture
    media.getDisplayMedia = async () => { throw denied() }
  }

  // WebCodecs copies a native I420 frame straight into our packed IPC layout.
  // A hardware decoder may instead supply bi-planar NV12 or an RGB texture.
  let output, nv12, canvas, context
  function fromRGBA(rgba, width, height) {
    let u = width * height, v = u + width * height / 4
    for (let y = 0; y < height; y += 2) {
      for (let x = 0; x < width; x += 2) {
        let red = 0, green = 0, blue = 0
        for (let row = y; row < y + 2; row++) {
          let i = row * width + x
          for (let j = 0; j < 2; j++, i++) {
            const r = rgba[4 * i], g = rgba[4 * i + 1], b = rgba[4 * i + 2]
            red += r
            green += g
            blue += b
            output[i] = 16 + ((66 * r + 129 * g + 25 * b + 128) >> 8)
          }
        }
        output[u++] = 128 + ((-38 * red - 74 * green + 112 * blue + 512) >> 10)
        output[v++] = 128 + ((112 * red - 94 * green - 18 * blue + 512) >> 10)
      }
    }
  }

  async function readFrame(frame, width, height) {
    const area = width * height
    if (!output || output.byteLength !== area * 3 / 2) output = new Uint8Array(area * 3 / 2)
    try {
      if (frame && frame.visibleRect.width === width && frame.visibleRect.height === height &&
          !frame.rotation && !frame.flip) {
        if (frame.format === 'I420') {
          await frame.copyTo(output, { layout: [
            { offset: 0, stride: width },
            { offset: area, stride: width / 2 },
            { offset: area + area / 4, stride: width / 2 }
          ] })
          return
        }
        if (frame.format === 'NV12') {
          if (!nv12 || nv12.length !== output.length) nv12 = new Uint8Array(output.length)
          await frame.copyTo(nv12, { layout: [{ offset: 0, stride: width }, { offset: area, stride: width }] })
          output.set(nv12.subarray(0, area))
          for (let i = 0; i < area / 4; i++) {
            output[area + i] = nv12[area + 2 * i]
            output[area + area / 4 + i] = nv12[area + 2 * i + 1]
          }
          return
        }
      }
    } catch {
      // Some GPU-backed frames can only be read through a canvas.
    }
    if (!canvas) {
      canvas = document.createElement('canvas')
      context = canvas.getContext('2d', { alpha: false, willReadFrequently: true })
    }
    if (canvas.width !== width) canvas.width = width
    if (canvas.height !== height) canvas.height = height
    context.drawImage(frame || remote, 0, 0, width, height)
    fromRGBA(context.getImageData(0, 0, width, height).data, width, height)
  }

  async function sendFrame(frame, epoch) {
    if (!active || epoch !== generation || inFlight) {
      frame?.close()
      return
    }
    inFlight = true
    try {
      const width = frame?.displayWidth || remote.videoWidth
      const height = frame?.displayHeight || remote.videoHeight
      if (!width || !height || width % 2 || height % 2 || width > 2560 || height > 2560 ||
          width * height > 2560 * 1440) throw new Error()
      await readFrame(frame, width, height)
      frame?.close()
      frame = null
      if (active && epoch === generation) await api.frame(output, width, height)
    } catch {
      if (epoch === generation) void shutdown(-9)
    } finally {
      frame?.close()
      inFlight = false
    }
  }

  function fallback() {
    if (!active || reader || request !== null) return
    const epoch = generation
    const next = () => {
      if (!active || epoch !== generation) return
      request = remote.requestVideoFrameCallback(next)
      if (inFlight || remote.readyState < 2) return
      let frame
      try { frame = new VideoFrame(remote) } catch {}
      return sendFrame(frame, epoch)
    }
    request = remote.requestVideoFrameCallback(next)
  }

  async function receive(source, epoch) {
    try {
      // Async reads sleep until the decoder produces another frame. Do not
      // block the decoder on IPC or retain a queue of stale VideoFrames.
      while (active && epoch === generation) {
        const { value, done } = await source.read()
        if (done) break
        void sendFrame(value, epoch)
      }
    } catch {
      // Track processors can be unavailable with some hardware decoders.
    } finally {
      source.releaseLock()
      if (epoch === generation && active) {
        reader = inputTrack = null
        fallback()
      }
    }
  }

  async function attach() {
    if (!active || stopping) return
    if (typeof MediaStreamTrackProcessor !== 'function') return fallback()
    const epoch = generation
    let track
    try {
      // AliRtcSdkStreamTypeCapture is 0 for getVideoTrack (camera, not screen).
      track = await engine.getVideoTrack?.({ userId: renderUid, streamType: 0 })
    } catch {}
    if (!active || epoch !== generation) return
    if (!track || track.readyState !== 'live') track = remote.srcObject?.getVideoTracks?.()[0]
    if (tracks.has(track)) return void shutdown(-6)
    if (!track || track.readyState !== 'live' || track.kind !== 'video') return fallback()
    if (inputTrack === track && streamView === remote.srcObject) return
    let source
    try {
      source = new MediaStreamTrackProcessor({ track, maxBufferSize: 1 }).readable.getReader()
    } catch {
      return fallback()
    }
    detach()
    active = true
    reader = source
    inputTrack = track
    streamView = remote.srcObject
    streamView?.addEventListener('addtrack', attach)
    void receive(source, generation)
  }

  remote.addEventListener('loadedmetadata', attach)

  function subscribe() {
    if (stopping || subscribedToTarget) return
    subscribedToTarget = true
    clearTimeout(retry)
    try {
      // Request only the result publisher's camera track, with no audio.
      engine.subscribeRemoteMediaStream(renderUid, cameraTrack, true, false)
    } catch {
      void shutdown(-6)
    }
  }

  function listen() {
    engine.on('remoteUserOnLineNotify', uid => { if (uid === renderUid) subscribe() })
    engine.on('remoteTrackAvailableNotify', (uid, audio, video) => {
      if (uid !== renderUid || stopping) return
      if (video & cameraTrack) subscribe()
      else {
        clearTimeout(retry)
        subscribedToTarget = false
        detach()
      }
    })
    engine.on('remoteUserOffLineNotify', uid => {
      if (uid !== renderUid || stopping) return
      clearTimeout(retry)
      subscribedToTarget = false
      detach()
    })
    engine.on('videoSubscribeStateChanged', (uid, oldState, state) => {
      if (stopping || uid !== renderUid) return
      if (state === subscribed) {
        clearTimeout(retry)
        subscribedToTarget = true
        try {
          detach()
          engine.setRemoteViewConfig(remote, uid, cameraTrack)
          remote.muted = true
          active = true
          void attach()
        } catch {
          void shutdown(-6)
        }
      } else if (state === 1 || state === 0) {
        detach()
        if (subscribedToTarget) {
          subscribedToTarget = false
          clearTimeout(retry)
          retry = setTimeout(subscribe, 400)
        }
      }
    })
    for (const event of ['authInfoExpired', 'bye', 'occurError']) {
      engine.on(event, () => { void shutdown(stage === -5 ? -5 : -7) })
    }
    engine.on('connectionStatusChange', state => {
      if (state === 5) void shutdown(stage === -5 ? -5 : -7)
    })
  }

  async function start(config) {
    if (started || stopping) return
    started = true
    try {
      const { rtc, render_uid } = config
      camera = config.camera
      bounds = config.bounds
      renderUid = render_uid
      if (rtc?.provider !== 'artc' || !rtc.token || !rtc.user_id || !renderUid || renderUid === rtc.user_id ||
          !camera || !Array.isArray(bounds) ||
          !((bounds[0] === 1280 && bounds[1] === 720) || (bounds[0] === 1920 && bounds[1] === 1080))) {
        throw new Error()
      }
      stage = -2
      if (!open) throw new Error()
      selected = await selectCamera()
      if (stopping) return
      media.addEventListener('devicechange', checkCamera)
      stage = -4
      const ali = window.AliRtcEngine
      ali.setLogLevel(ali.AliRtcLogLevel?.NONE ?? 5)
      if (!(await ali.isSupported()).support) throw new Error()
      if (stopping) return
      engine = ali.getInstance()
      listen()
      await engine.enableUploadLog?.(false)
      await engine.enableStatsReport?.(false)
      await engine.setChannelProfile('communication')
      await engine.publishLocalAudioStream(false)
      await engine.setDefaultSubscribeAllRemoteAudioStreams(false)
      await engine.setDefaultSubscribeAllRemoteVideoStreams(false)
      await engine.publishLocalVideoStream(false)
      await engine.setCameraCapturerConfiguration({ deviceId: selected })
      if (stopping) return
      stage = -5
      await engine.joinChannel(rtc.token, rtc.user_id)
      if (stopping) return
      stage = -3
      await engine.setLocalViewConfig('src', cameraTrack)
      if (stopping) return
      captureAllowed = true
      await engine.startPreview(cameraTrack)
      if (stopping) return
      // ARTC returns the origin track here. Check its object identity against
      // the clones issued from the already ID-verified physical stream.
      const current = await engine.getVideoTrack?.({ streamType: 0 })
      if (stopping) return
      if (!physical || (current ? !tracks.has(current) : engine.getCurrentCameraDeviceId?.() !== selected)) {
        throw new Error()
      }
      stage = -4
      await engine.publishLocalVideoStream(true)
      stage = -7
    } catch {
      if (!stopping) void shutdown(stage)
    }
  }

  window.addEventListener('DOMContentLoaded', () => api.start(start), { once: true })
})()
