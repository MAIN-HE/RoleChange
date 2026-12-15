<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElConfigProvider } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { Minus, Square, Copy, X, Clock3, Activity, Frame, Scan, Signal,
  SignalZero, Aperture, Video, CircleAlert, LockKeyhole, BookOpen } from 'lucide-vue-next'
import Sources from './components/Sources.vue'
import Monitor from './components/Monitor.vue'
import LocalPreview from './components/LocalPreview.vue'
import Panels from './components/Panels.vue'
import UsageGuide from './components/UsageGuide.vue'
import { useStudio } from './store'
import { regions } from './api'

const app = useStudio()
const statusConfig = computed(() => app.active || app.unresolved ? app.configs[app.sessionProvider] : app.config)
const desktop = window.desktop
const expanded = ref(false)
const maximized = ref(false)
const fullscreen = ref(false)
const guideOpen = ref(false)
let unsubscribe: (() => void) | undefined

function clock(t: number) {
  return [Math.floor(t / 3600), Math.floor(t / 60) % 60, Math.floor(t) % 60]
    .map(v => String(v).padStart(2, '0')).join(':')
}
async function toggleFullscreen() {
  if (desktop) await desktop.action('fullscreen')
  else if (document.fullscreenElement) await document.exitFullscreen()
  else await document.documentElement.requestFullscreen()
}
function escape(event: KeyboardEvent) {
  if (event.key !== 'Escape' || app.panel || guideOpen.value) return
  if (fullscreen.value && desktop) void toggleFullscreen()
  else expanded.value = false
}
function browserFullscreen() {
  fullscreen.value = !!document.fullscreenElement
}
onMounted(() => {
  desktop?.onBeforeClose?.(async () => {
    if (app.initialized && !app.pending) await app.persist()
  })
  unsubscribe = desktop?.onWindowState?.(state => {
    maximized.value = state.maximized
    fullscreen.value = state.fullscreen
  })
  document.addEventListener('keydown', escape)
  document.addEventListener('fullscreenchange', browserFullscreen)
  void app.poll()
})
onBeforeUnmount(() => {
  unsubscribe?.()
  document.removeEventListener('keydown', escape)
  document.removeEventListener('fullscreenchange', browserFullscreen)
  app.dispose()
})
</script>

<template>
  <div class="studio" :class="{ expanded, fullscreen }" @dragover.prevent @drop.prevent>
    <header class="title-bar" v-show="!fullscreen">
      <div class="brand">
        <img src="/logo.svg" alt="" width="31" height="31" draggable="false" />
        RoleChange
      </div>
      <button class="guide-entry" data-testid="guide-open" aria-haspopup="dialog"
        :aria-expanded="guideOpen" :disabled="!!app.panel || guideOpen" @click="guideOpen = true">
        <BookOpen aria-hidden="true" />使用教程
      </button>
      <div v-if="desktop" class="window-buttons">
        <button aria-label="最小化" title="最小化" data-testid="minimize" @click="desktop.action('minimize')"><Minus /></button>
        <button :aria-label="maximized ? '向下还原' : '最大化'" :title="maximized ? '向下还原' : '最大化'"
          data-testid="maximize" @click="desktop.action('maximize')">
          <Copy v-if="maximized" class="restore" /><Square v-else />
        </button>
        <button aria-label="关闭" title="关闭" data-testid="close" @click="desktop.action('close')"><X /></button>
      </div>
    </header>
    <main>
      <Sources v-show="!expanded && !fullscreen" />
      <LocalPreview v-if="app.localModel" />
      <Monitor v-else :expanded="expanded" :fullscreen="fullscreen" @expand="expanded = !expanded" @fullscreen="toggleFullscreen" />
    </main>
    <footer v-show="!fullscreen" class="status-bar">
      <span :class="app.connected ? 'connected' : 'unavailable'">
        <Signal v-if="app.connected" /><SignalZero v-else />
        {{ app.connected ? '本地服务已连接' : app.serviceError ? '本地服务断开' : '连接中' }}
      </span>
      <span v-if="app.localModel"><LockKeyhole />本地模型 · 未授权</span>
      <span v-else-if="app.initialized"><Aperture />
        {{ app.active || app.unresolved ? app.sessionTitle : app.engine.title }}
        <template v-if="statusConfig?.configured"> · {{ regions[statusConfig.region] }}</template>
      </span>
      <span v-if="app.initialized && !app.localModel" class="output-state"><Video :class="{ 'accent': app.outputReady }" />
        虚拟摄像头{{ app.outputReady ? '已检测' : '不可用' }}
      </span>
      <span v-if="app.saveError" class="warning" :title="app.saveError"><CircleAlert />保存失败</span>
      <div class="telemetry" v-if="!app.localModel">
        <span title="输出帧率"><Activity />{{ app.visibleStatus?.frames ? app.visibleStatus.fps.toFixed(1) : '—' }} FPS</span>
        <span title="输出分辨率"><Scan />{{ app.visibleStatus?.width ? app.visibleStatus.width + ' × ' + app.visibleStatus.height : '— × —' }}</span>
        <span title="输出帧数"><Frame />{{ app.visibleStatus?.frames ?? '—' }} 帧</span>
        <span title="运行时长"><Clock3 />{{ clock(app.visibleStatus?.elapsed ?? 0) }}</span>
      </div>
    </footer>
    <ElConfigProvider :locale="zhCn">
      <Panels />
      <UsageGuide v-model="guideOpen" :active="app.active" />
    </ElConfigProvider>
  </div>
</template>
