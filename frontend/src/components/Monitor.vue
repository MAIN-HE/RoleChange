<script setup lang="ts">
import { ref, computed, watch, nextTick } from 'vue'
import { ElSwitch } from 'element-plus'
import { Monitor, Cable, Maximize, Minimize, PanelLeftClose, PanelLeftOpen, ArrowDownToLine,
  EyeOff, CircleAlert, LoaderCircle, Square, RefreshCw } from 'lucide-vue-next'
import { useStudio } from '../store'
import { states } from '../api'
import IdleMark from './IdleMark.vue'
import AvatarGallery from './AvatarGallery.vue'

const props = defineProps<{ expanded: boolean; fullscreen: boolean }>()
defineEmits<{ expand: []; fullscreen: [] }>()
const app = useStudio()
const frame = ref('')
const interrupted = ref(false)
const state = computed(() => {
  if (app.pending === 'start') return 'starting'
  if (app.pending === 'stop') return 'stopping'
  const value = app.visibleStatus?.state ?? 'idle'
  return value === 'running' && !app.visibleStatus?.frames ? 'waiting' : value
})
// Only the backend can report which startup phase is in progress. Never let
// metadata from the previous job or a completed upload imply a received frame.
const startup = computed(() =>
  app.connected && !app.pending && !app.unresolved && !app.lastError && app.status?.state === 'starting'
    ? app.status : undefined)
const avatarStarting = computed(() => app.isAvatar && startup.value)
// Creation and connection are blocking stages. Time only the stage observed
// in this window. Once waiting for frames, use the backend's actual clock.
const observedSeconds = ref(0)
watch(() => avatarStarting.value && (avatarStarting.value.stage || 'starting'), (stage, _, cleanup) => {
  observedSeconds.value = 0
  if (!stage) return
  const since = performance.now()
  const timer = window.setInterval(() => {
    observedSeconds.value = Math.floor((performance.now() - since) / 1000)
  }, 1000)
  cleanup(() => window.clearInterval(timer))
})
const progress = computed(() => {
  if (avatarStarting.value) return
  const value = startup.value?.progress
  return typeof value === 'number' && value >= 0 && value <= 100 ? value : undefined
})
const stageSeconds = computed(() => {
  if (avatarStarting.value) return observedSeconds.value || undefined
  const waitingForAvatar = app.connected && app.isAvatar && !app.pending && !app.lastError &&
    !app.unresolved && app.status?.state === 'waiting'
  const value = waitingForAvatar ? app.status?.stage_elapsed : startup.value?.stage_elapsed
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : undefined
})
const title = computed(() => {
  if (!app.connected) return app.serviceError ? '本地服务未连接' : '正在连接本地服务'
  if (app.unresolved) return '请核对云端会话'
  if (app.lastError || state.value === 'error') return app.mode.action + '异常'
  if (state.value === 'starting') return startup.value?.stage || '正在启动' + app.mode.action
  if (state.value === 'waiting') return app.isAvatar ? '正在等待数字人首帧' : '正在等待首帧'
  if (state.value === 'stopping') return app.status?.state === 'stopping' && app.status.stage || '正在结束会话'
  if (!app.settings.preview) return '本机预览已关闭'
  if (state.value === 'running') return interrupted.value ? '预览暂时不可用' : '正在读取画面'
  return app.mode.preview
})
const details = computed(() => {
  if (!app.connected) return app.active ? '会话状态未知，请在服务商控制台核对。' : app.serviceError
  if (app.unresolved) {
    if (app.status?.uncertain && app.status.error) return app.status.error
    return app.sessionTitle + ' 的会话状态未确认，请先核对，避免重复计费。'
  }
  if (app.pending === 'start') return '正在提交启动请求，请勿重复启动。'
  if (app.lastError || app.visibleStatus?.error) return app.lastError || app.visibleStatus?.error
  if (avatarStarting.value || (app.isAvatar && state.value === 'waiting')) {
    return '生成数字人可能需要几十秒，请勿重复启动。可随时点击「停止互动」。'
  }
  if (startup.value) return '请保持窗口打开，勿重复启动。可随时点击「停止' + app.mode.action + '」。'
  if (state.value === 'waiting') return '请稍候，收到首帧后将自动更新状态。'
  if (state.value === 'stopping') return app.status?.state === 'stopping' && app.status.stage
    ? '本地已断开，正在查询这次会话是否已结束。' : app.isAvatar ? '正在释放麦克风和音视频组件。' :
      '正在释放摄像头与视频组件。'
  if (state.value === 'stopped' && ['closed', 'timeout'].includes(app.status?.cloud_state || ''))
    return app.sessionTitle + ' 云端会话已结束，可以重新开始' + app.mode.action + '。'
  if (!app.settings.preview) return app.isAvatar ? '关闭预览不影响语音对话和虚拟摄像头输出。' : '关闭本机预览不影响虚拟摄像头输出。'
  if (state.value === 'running') return interrupted.value ? '请检查输出状态，正在尝试恢复预览。' : ''
  return app.mode.hint
})
const stateLabel = computed(() => {
  if (!app.connected) return app.serviceError ? '未连接' : '连接中'
  if (app.unresolved) return '待核对'
  if (app.lastError) return '异常'
  return state.value === 'running' ? app.mode.action + '中' : states[state.value]
})
const busy = computed(() => ['starting', 'waiting', 'stopping'].includes(state.value))
const alert = computed(() => app.unresolved || app.lastError || app.serviceError || state.value === 'error' || interrupted.value)
const output = computed(() => (app.active && app.status?.output) || app.settings.output)
const showPreview = computed(() =>
  app.connected && app.settings.preview && state.value === 'running' && !app.unresolved && !app.lastError)
const compact = computed(() => props.expanded || props.fullscreen)

// Only one JPEG request can be in flight. Decode first so the previous frame stays visible.
watch(showPreview, (enabled, _previous, onCleanup) => {
  if (!enabled) return
  let timer = 0
  let lastFrame = performance.now()
  const session = new AbortController()
  const clearImage = () => {
    if (frame.value) URL.revokeObjectURL(frame.value)
    frame.value = ''
  }
  onCleanup(() => {
    clearTimeout(timer)
    session.abort()
    clearImage()
    interrupted.value = false
  })
  async function refresh() {
    const start = performance.now()
    let url = ''
    try {
      const response = await fetch('/api/preview', {
        cache: 'no-store', redirect: 'error', signal: AbortSignal.any([session.signal, AbortSignal.timeout(2500)])
      })
      if (response.status === 200) {
        url = URL.createObjectURL(await response.blob())
        const decoded = new Image()
        decoded.src = url
        await decoded.decode()
        if (session.signal.aborted) return
        const old = frame.value
        frame.value = url
        url = ''
        lastFrame = performance.now()
        interrupted.value = false
        await nextTick()
        if (old) URL.revokeObjectURL(old)
      }
    } catch {
      // A delayed preview must never force a paid session restart.
    } finally {
      if (url) URL.revokeObjectURL(url)
    }
    if (session.signal.aborted) return
    if (performance.now() - lastFrame > 2200) {
      clearImage()
      interrupted.value = true
    }
    timer = window.setTimeout(refresh, interrupted.value ? 500 : Math.max(0, 68 - performance.now() + start))
  }
  void refresh()
})
</script>

<template>
  <section class="monitor" :class="{ live: !!frame }">
    <div class="monitor-bar">
      <h1><Monitor />实时预览</h1>
      <span role="status" class="badge" :class="{ on: state === 'running' && !alert, bad: alert, busy }">
        <i />{{ stateLabel }}
      </span>
      <div class="monitor-actions">
        <button class="stop-mini" v-if="compact && app.active" :disabled="!!app.pending || state === 'stopping'"
          @click="app.command('stop')"><Square fill="currentColor" />停止{{ app.mode.action }}</button>
        <label class="preview-toggle">本机预览
          <ElSwitch v-model="app.settings.preview" aria-label="本机预览" data-testid="preview-switch"
            :disabled="!app.connected || !!app.pending" @change="app.persist()" />
        </label>
        <button v-if="!fullscreen" class="icon-button" :aria-label="expanded ? '还原预览' : '放大预览'"
          :title="expanded ? '还原预览 (Esc)' : '放大预览'" data-testid="expand" @click="$emit('expand')">
          <PanelLeftOpen v-if="expanded" /><PanelLeftClose v-else />
        </button>
        <button class="icon-button" :aria-label="fullscreen ? '退出全屏' : '全屏预览'"
          :title="fullscreen ? '退出全屏 (Esc)' : '全屏预览'" data-testid="fullscreen" @click="$emit('fullscreen')">
          <Minimize v-if="fullscreen" /><Maximize v-else />
        </button>
      </div>
    </div>
    <div class="stage" :class="{ empty: !frame }" @dblclick.self="$emit('fullscreen')">
      <img class="result" v-if="frame" :src="frame" draggable="false" :alt="'实时' + app.mode.action + '画面'" @dblclick="$emit('fullscreen')" />
      <AvatarGallery v-else-if="app.isAvatar && app.connected && !alert && state === 'idle' && !compact" />
      <template v-else>
        <div class="brackets" aria-hidden="true"><i /><i /><i /><i /></div>
        <div class="message">
          <CircleAlert v-if="alert" class="warning" />
          <LoaderCircle v-else-if="busy || !app.connected || showPreview" class="spin accent" />
          <EyeOff v-else-if="!app.settings.preview" />
          <IdleMark v-else />
          <h3 aria-live="polite">{{ title }}</h3>
          <div v-if="progress !== undefined" class="upload-progress">
            <progress max="100" :value="progress" aria-label="参考图上传进度" />
            <span>{{ progress }}%</span>
          </div>
          <span v-if="stageSeconds !== undefined" class="stage-duration">此阶段已等待 {{ stageSeconds }} 秒</span>
          <p v-if="details" :role="alert ? 'alert' : undefined" :tabindex="alert ? 0 : undefined">{{ details }}</p>
          <button class="btn" v-if="app.unresolved && !app.active && app.connected" data-testid="review-session"
            :disabled="!!app.pending" @click="app.panel = 'resolve'">
            核对 {{ app.sessionTitle }} 会话
          </button>
          <button class="btn" v-else-if="app.lastError && !app.active" @click="app.lastError = ''"><RefreshCw />返回设置</button>
        </div>
      </template>
    </div>
    <div class="monitor-foot" v-if="!fullscreen">
      <Cable />输出设备
      <button v-if="app.initialized && !app.refreshing && !app.devices.outputs.length"
        class="setup" @click="app.panel = 'settings'"><ArrowDownToLine />安装虚拟摄像头</button>
      <button v-else @click="app.panel = 'settings'"
        :disabled="!app.initialized" :title="output || '设置虚拟摄像头'">
        {{ !app.initialized || app.refreshing ? '检测中' :
          output ? output + (app.outputReady ? '' : '（不可用）') : '设置虚拟摄像头' }}
      </button>
      <span v-if="app.active && app.isAvatar" class="active-camera">语音 · 系统默认设备</span>
      <span v-else-if="app.active && app.status?.camera" class="active-camera" :title="app.status.camera">输入 · {{ app.status.camera }}</span>
    </div>
  </section>
</template>
