// Isolated Vidu S3 Avatar media page. Only one explicitly authorized conversation.
(() => {
  'use strict'

  const api = window.viduWorker
  const media = navigator.mediaDevices
  const remote = document.getElementById('sink')
  const speaker = document.getElementById('speaker')
  const open = media?.getUserMedia?.bind(media)
  const tracks = new Set()
  let started = false, stopping = false, captureAllowed = false
  let engine, localUid, renderUid, audioUid, microphone, outputId, physical
  let audioAvailable = false, videoAvailable = false, audioEpoch = 0, stage = -10
  let active = false, request = null, inFlight = false, generation = 0
  let reader = null, inputTrack = null, streamView = null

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

  function silence() {
    audioEpoch++
    speaker.pause()
    speaker.srcObject = null
  }

  async function shutdown(code) {
    if (stopping) return
    stopping = true
    captureAllowed = false
    media?.removeEventListener('devicechange', checkDevices)
    for (const track of tracks) track.stop()
    tracks.clear()
    silence()
    detach()
    stopTracks(remote.srcObject)
    remote.pause()
    remote.srcObject = null
    if (code) api.fail(code)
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
  speaker.addEventListener('error', () => { if (!stopping) void shutdown(-12) })

  // Chromium's virtual "default" device follows OS changes. Resolve that alias
  // to a unique physical device for each direction, then pin both for this call.
  function endpoint(devices, kind) {
    const rows = devices.filter(device => device.kind === kind)
    const aliases = rows.filter(device => device.deviceId === 'default')
    if (aliases.length !== 1) return null
    const alias = aliases[0]
    const candidates = rows.filter(d => d.deviceId && !['default', 'communications'].includes(d.deviceId))
    const group = candidates.filter(d => alias.groupId && d.groupId === alias.groupId)
    if (group.length === 1) return group[0].deviceId
    const label = alias.label?.replace(/^(?:Default|默认(?:设备)?)\s*-\s*/i, '')
    const names = (group.length ? group : candidates).filter(d => label && d.label === label)
    return names.length === 1 ? names[0].deviceId : null
  }

  async function checkDevices() {
    if (stopping) return false
    try {
      const list = await media.enumerateDevices()
      if (stopping) return false
      if (endpoint(list, 'audioinput') !== microphone) void shutdown(-11)
      else if (endpoint(list, 'audiooutput') !== outputId) void shutdown(-12)
      return !stopping
    } catch {
      void shutdown(-13)
      return false
    }
  }

  const denied = () => new DOMException('Capture unavailable', 'NotAllowedError')
  async function openSelected() {
    const stream = await open({
      video: false,
      audio: { deviceId: { exact: microphone }, echoCancellation: true, noiseSuppression: true }
    })
    try {
      const [track] = stream.getAudioTracks()
      if (stopping || stream.getTracks().length !== 1 || !track || track.readyState !== 'live' ||
          track.getSettings().deviceId !== microphone || track.getSettings().displaySurface) throw denied()
      tracks.add(track)
      track.addEventListener('ended', () => { if (!stopping) void shutdown(-11) }, { once: true })
      return stream
    } catch {
      stopTracks(stream)
      throw denied()
    }
  }

  if (media) {
    media.getDisplayMedia = async () => { throw denied() }
    media.getUserMedia = async options => {
      if (stopping || !captureAllowed || !options?.audio || options.video) throw denied()
      try {
        if (!(await checkDevices())) throw denied()
        const source = await (physical ??= openSelected())
        if (stopping || source.getAudioTracks()[0].readyState !== 'live') throw denied()
        const clone = source.clone()
        tracks.add(clone.getAudioTracks()[0])
        return clone
      } catch {
        if (!stopping) void shutdown(-11)
        throw denied()
      }
    }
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

  async function playVoice(uid) {
    silence()
    const epoch = audioEpoch
    try {
      const track = await engine.getAudioTrack(uid)
      if (stopping || epoch !== audioEpoch) return
      if (!track || track.kind !== 'audio' || track.readyState !== 'live' || tracks.has(track)) {
        return void shutdown(-6)
      }
      if (!(await checkDevices()) || epoch !== audioEpoch) return
      speaker.srcObject = new MediaStream([track])
      await speaker.play()
    } catch {
      if (epoch === audioEpoch) void shutdown(-12)
    }
  }

  // The Avatar response has no render_uid. Keep the first non-local publisher
  // for each medium locked even when that publisher temporarily stops sending.
  function announced(uid, audio, video) {
    if (stopping || !uid || uid === localUid) return
    if (![0, 1].includes(audio) || ![0, 1].includes(video) ||
        (audio && audioUid && uid !== audioUid) || (video && renderUid && uid !== renderUid)) {
      return void shutdown(-15)
    }
    if (audio) audioUid = uid
    if (video) renderUid = uid
    if (uid !== audioUid && uid !== renderUid) return
    if (uid === audioUid) {
      audioAvailable = !!audio
      if (!audio) silence()
    }
    if (uid === renderUid) {
      videoAvailable = !!video
      if (!video) detach()
    }
    if (!audio && !video) return
    try {
      // ARTC 7.1.9 sets both subscription flags in one call, per publisher.
      engine.subscribeRemoteMediaStream(uid, 1, !!video, !!audio)
    } catch {
      void shutdown(-6)
    }
  }

  function listen() {
    engine.on('remoteTrackAvailableNotify', announced)
    engine.on('remoteUserOffLineNotify', uid => {
      if (uid && (uid === renderUid || uid === audioUid)) void shutdown(-7)
    })
    engine.on('audioSubscribeStateChanged', (uid, old, state) => {
      if (stopping || !audioAvailable || uid !== audioUid) return
      if (state === 3) void playVoice(uid)
      else if (state === 0 || state === 1) silence()
    })
    engine.on('videoSubscribeStateChanged', (uid, old, state) => {
      if (stopping || !videoAvailable || uid !== renderUid) return
      if (state === 3) {
        try {
          detach()
          engine.setRemoteViewConfig(remote, uid, 1)
          remote.muted = true
          active = true
          void attach()
        } catch {
          void shutdown(-6)
        }
      } else if (state === 0 || state === 1) detach()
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
    if (config?.mode !== 'avatar' || config.microphone_consent !== true ||
        config.camera || config.camera_id || config.render_uid) return void shutdown(-14)
    try {
      const { rtc, bounds } = config
      if (rtc?.provider !== 'artc' || !rtc.token || !rtc.user_id || !Array.isArray(bounds) ||
          !((bounds[0] === 1280 && bounds[1] === 720) || (bounds[0] === 1920 && bounds[1] === 1080))) {
        throw new Error()
      }
      localUid = rtc.user_id
      stage = -13
      if (!open) throw new Error()
      const devices = await media.enumerateDevices()
      if (stopping) return
      microphone = endpoint(devices, 'audioinput')
      outputId = endpoint(devices, 'audiooutput')
      if (!microphone) return void shutdown(-11)
      if (!outputId) return void shutdown(-12)
      media.addEventListener('devicechange', checkDevices)
      stage = -12
      await speaker.setSinkId(outputId)
      if (stopping) return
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
      await engine.publishLocalVideoStream(false)
      await engine.enableLocalVideo(false)
      await engine.publishLocalAudioStream(false)
      await engine.setDefaultSubscribeAllRemoteAudioStreams(false)
      await engine.setDefaultSubscribeAllRemoteVideoStreams(false)
      // ARTC also owns an automatic player. Silence it and render the
      // subscribed voice once through our own default-device-bound element.
      engine.muteAllRemoteAudioPlaying(true)
      engine.setPlayoutVolume(0)
      if (stopping) return
      stage = -5
      await engine.joinChannel(rtc.token, rtc.user_id)
      if (stopping) return
      stage = -11
      captureAllowed = true
      await engine.startAudioCapture()
      if (stopping) return
      const track = await engine.getAudioTrack()
      if (stopping) return
      if (!physical || !tracks.has(track) || track.readyState !== 'live') throw new Error()
      if (!(await checkDevices())) return
      await engine.publishLocalAudioStream(true)
      stage = -7
    } catch {
      if (!stopping) void shutdown(stage)
    }
  }

  window.addEventListener('DOMContentLoaded', () => api.start(start), { once: true })
})()
