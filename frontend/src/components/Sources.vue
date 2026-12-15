<script setup lang="ts">
import { ref, computed } from 'vue'
import { ElSelect, ElOption, ElMessage } from 'element-plus'
import { WandSparkles, AudioLines, RefreshCw, Video, ImagePlus, Play, Square, LoaderCircle, Replace,
  X, CircleAlert, ZoomIn, ArrowUpRight, Mic, Volume2, SlidersHorizontal, LayoutGrid, Undo2, Cpu,
  Users, QrCode } from 'lucide-vue-next'
import { modes, promptLimit, imageLimitMiB, voiceOptions } from '../api'
import { useStudio } from '../store'
import EngineMark from './EngineMark.vue'
import LocalModel from './LocalModel.vue'

const app = useStudio()
const picker = ref<HTMLInputElement>()
const dropActive = ref(false)
const modeIcons = { edit: WandSparkles, avatar: AudioLines }
const promptCount = computed(() => [...app.settings.prompt].length)
const shortcuts = computed(() => app.examples.slice(0, 4))
const xmaxVersion = computed(() => app.settings.xmax_model === 'x2.2-flash' ? 'X2.2 Flash' : 'X2.2')
const voiceLabel = computed(() => voiceOptions.find(item => item.id === app.settings.avatar_voice)?.label)
const promptLabel = computed(() => {
  if (!app.settings.prompt.trim()) return '可选'
  if (app.isAvatar) return ''
  return app.settings.prompt_mode === 'full' ? '完整提示词' : '补充要求'
})
const problem = computed(() => {
  if (!app.config?.storage_available) return '凭据异常'
  if (!app.engineReady) return '组件异常'
  if (!app.config.configured) return '未配置'
  return ''
})
function selectCamera(id: string) {
  const camera = app.devices.cameras.find(device => device.id === id)
  if (!camera) return
  app.settings.camera = camera.id
  app.settings.camera_name = camera.name
  void app.persist()
}
function chooseFile(e: Event) {
  const input = e.currentTarget as HTMLInputElement
  void app.upload(input.files?.[0])
  input.value = ''
}
function drop(e: DragEvent) {
  dropActive.value = false
  if (app.locked) return
  if (e.dataTransfer?.files.length !== 1) {
    ElMessage.warning('请拖入一张角色参考图。')
    return
  }
  void app.upload(e.dataTransfer.files[0])
}
function updatePrompt(e: Event) {
  if ((e as InputEvent).isComposing) return
  const el = e.target as HTMLTextAreaElement
  el.value = [...el.value].slice(0, promptLimit).join('')
  app.settings.prompt = el.value
  if (!el.value.trim()) app.settings.prompt_mode = 'supplement'
  void app.persist(280)
}
</script>

<template>
  <aside class="sources">
    <div class="fields" :class="{ 'local-fields': app.localModel }">
      <section class="engine-section">
        <div class="field-heading">
          <h2>视频引擎</h2>
          <span v-if="app.localModel" class="local-hint">本地部署</span>
          <span v-if="!app.localModel && app.initialized" class="engine-status" :class="{ ready: !problem }">{{ problem || '已配置' }}</span>
          <button v-if="!app.localModel" class="inline-link" data-testid="settings" aria-label="引擎配置" :title="app.engine.title + ' · 引擎配置'"
            :disabled="!app.initialized || !!app.pending" @click="app.panel = 'settings'">
            <SlidersHorizontal />引擎配置
          </button>
        </div>
        <div class="engine-picker" role="group" aria-label="视频引擎">
          <button data-testid="engine-vidu" :aria-pressed="!app.localModel && app.settings.provider === 'vidu'"
            aria-label="Vidu S3" :disabled="app.locked || app.refreshing" @click="app.setEngine('vidu')">
            <span><EngineMark id="vidu" />Vidu</span><small>S3</small>
          </button>
          <button data-testid="engine-xmax" :aria-pressed="!app.localModel && app.settings.provider === 'xmax'"
            :title="app.engineTitle('xmax')" :aria-label="app.engineTitle('xmax')"
            :disabled="app.locked || app.refreshing" @click="app.setEngine('xmax')">
            <span><EngineMark id="xmax" />Xmax</span><small>{{ xmaxVersion }}</small>
          </button>
          <button data-testid="engine-local" :aria-pressed="app.localModel" aria-label="本地模型"
            title="本地部署 · 本地算力" :disabled="app.locked || app.refreshing" @click="app.setEngine('local')">
            <span><Cpu />本地模型</span><small class="local-hint">本地算力</small>
          </button>
        </div>
        <div v-if="!app.localModel && app.settings.provider === 'vidu'" class="mode-tabs" role="group" aria-label="Vidu 工作模式">
          <button v-for="(mode, id) in modes" :key="id" :data-testid="'mode-' + id"
            :title="id === 'avatar' ? 'Vidu S3 Avatar · 数字人语音对话' : 'Vidu S3 Editing · 摄像头画面编辑'"
            :aria-pressed="app.settings.mode === id" :disabled="app.locked || app.refreshing" @click="app.setMode(id)">
            <component :is="modeIcons[id]" />{{ mode.title }}
          </button>
        </div>
        <div v-else-if="!app.localModel" class="edit-summary" data-testid="xmax-edit">
          <span><WandSparkles />实时编辑</span>
          <span>{{ app.settings.xmax_adaptive ? '自适应画质' :
            '上行 L' + app.settings.xmax_uplink + ' · 下行 L' + app.settings.xmax_downlink }}</span>
          <span>{{ app.settings.resolution }}</span>
        </div>
      </section>
      <LocalModel v-if="app.localModel" />
      <template v-else>
        <section v-if="app.usesCamera">
          <div class="field-heading">
            <h2>物理摄像头</h2>
            <button aria-label="刷新设备列表" class="inline-link subtle" title="刷新设备列表"
              :disabled="app.locked || app.refreshing" data-testid="refresh" @click="app.refreshDevices">
              <RefreshCw :class="{ spin: app.refreshing }" />刷新
            </button>
          </div>
          <ElSelect :model-value="app.settings.camera" @update:model-value="selectCamera" data-testid="pick-camera"
            aria-label="物理摄像头" :disabled="app.locked || app.refreshing" :placeholder="app.refreshing ? '正在检测…' : '请选择摄像头'"
            no-data-text="未检测到物理摄像头">
            <template #prefix><Video /></template>
            <ElOption v-if="app.missingCamera" disabled :value="app.settings.camera"
              :label="app.settings.camera_name + '（已断开）'" />
            <ElOption v-for="c in app.devices.cameras" :key="c.id" :value="c.id" :label="c.name" />
          </ElSelect>
          <p class="field-error" v-if="app.devices.error || app.missingCamera" role="alert">
            {{ app.devices.error || '所选设备已断开，请重新连接或手动选择。' }}
          </p>
          <p class="field-error" v-else-if="app.connected && !app.refreshing && !app.devices.cameras.length">
            未检测到摄像头，请连接后刷新。
          </p>
        </section>
        <section v-else-if="app.isAvatar" class="audio-info">
          <div class="field-heading"><h2>语音对话</h2>
            <button class="inline-link" :disabled="app.locked" title="调整音色和开场白" data-testid="voice-shortcut"
              @click="app.panel = 'settings'"><AudioLines />{{ voiceLabel }}</button>
          </div>
          <div><Mic />默认麦克风<Volume2 />默认扬声器</div>
        </section>
        <section class="image-field">
          <div class="field-heading">
            <h2>{{ app.mode.image }}</h2>
            <button v-if="app.isAvatar" class="inline-link" data-testid="avatar-gallery" aria-haspopup="dialog"
              :disabled="app.locked" @click="app.panel = 'avatars'"><Users />内置角色</button>
          </div>
          <input ref="picker" data-testid="upload" type="file" accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp"
            hidden aria-label="角色参考图文件" @change="chooseFile" />
          <div class="dropzone" :class="{ dragging: dropActive && !app.locked, filled: app.currentImage }"
            @dragover.prevent="dropActive = true" @dragleave="dropActive = false" @drop.prevent="drop">
            <div class="upload-hint" v-if="app.uploading"><LoaderCircle class="spin" />正在保存参考图</div>
            <template v-else-if="app.currentImage">
              <button class="image-view" title="查看参考图" @click="app.panel = 'image'">
                <img :src="app.currentImage.url" alt="角色参考图" draggable="false" />
                <ZoomIn />
              </button>
              <div class="image-actions" v-if="!app.locked">
                <button @click="picker?.click()"><Replace />更换</button>
                <button @click="app.clearImage()"><X />移除</button>
              </div>
            </template>
            <button v-else class="upload-hint" :disabled="app.locked" @click="picker?.click()">
              <ImagePlus />
              <strong>点击上传<span> 或拖拽图片到此处</span></strong>
              <small>PNG、JPEG、WebP · 最大 {{ imageLimitMiB }} MB</small>
            </button>
          </div>
        </section>
        <section class="prompt-field with-presets">
          <div class="field-heading">
            <label for="prompt">{{ app.mode.instruction }}<span class="optional" data-testid="prompt-kind">{{ promptLabel }}</span></label>
            <div class="preset-tools" v-if="!app.isAvatar">
              <button v-if="app.canUndoPrompt" class="inline-link subtle" data-testid="preset-undo"
                :disabled="app.locked" title="还原上一次选用示例或清空前的文字" @click="app.undoPrompt()"><Undo2 />撤销</button>
              <button class="inline-link" data-testid="preset-all" aria-haspopup="dialog"
                :disabled="app.locked" @click="app.panel = 'presets'"><LayoutGrid />全部示例</button>
            </div>
            <div v-else class="preset-tools">
              <button v-if="app.undoAvatarKind" class="inline-link subtle"
                :data-testid="app.undoAvatarKind === 'role' ? 'avatar-undo' : 'persona-undo'"
                :disabled="app.locked || app.refreshing"
                :title="app.undoAvatarKind === 'role' ? '恢复选择角色前的图片、人设、音色和开场白' : '恢复选用人设前的文字'"
                @click="app.applyAvatar()"><Undo2 />{{ app.undoAvatarKind === 'role' ? '撤销选角' : '撤销人设' }}</button>
              <button class="inline-link" data-testid="persona-all" aria-haspopup="dialog"
                :disabled="app.locked || app.refreshing" @click="app.panel = 'presets'"><LayoutGrid />人设示例</button>
            </div>
          </div>
          <div class="preset-bar" role="group" :aria-label="app.isAvatar ? '常用人设示例' : '常用替换示例'">
            <button v-for="item in shortcuts" :key="item.id" :data-testid="(app.isAvatar ? 'persona-' : 'preset-') + item.id"
              :aria-pressed="item.id === app.selectedPreset?.id" :title="item.text"
              :disabled="app.locked || (app.isAvatar && app.refreshing)" @click="app.replacePrompt(item)">{{ item.title }}</button>
          </div>
          <div class="prompt-box">
            <textarea :key="app.settings.mode" id="prompt" data-testid="prompt" :value="app.settings.prompt" :disabled="app.locked"
              :placeholder="app.mode.placeholder"
              spellcheck="false" @input="updatePrompt" @compositionend="updatePrompt" />
            <div class="prompt-meta">
              <button v-if="!app.isAvatar && promptCount" class="inline-link subtle" data-testid="preset-reset"
                :disabled="app.locked" title="清空文字，恢复默认替换要求" @click="app.replacePrompt()">恢复默认</button>
              <small>{{ promptCount }} / {{ promptLimit }}</small>
            </div>
          </div>
        </section>
      </template>
    </div>
    <div class="primary-action">
      <p v-if="app.saveError" class="field-error" role="alert">{{ app.saveError }}</p>
      <button v-if="app.localModel" data-testid="local-contact" class="cta" aria-haspopup="dialog"
        @click="app.panel = 'authorize'"><QrCode />联系作者授权</button>
      <button v-else-if="app.active || app.pending === 'start' || app.pending === 'stop'" class="cta stop"
        :disabled="app.status?.state === 'stopping' || !!app.pending" data-testid="stop" @click="app.command('stop')">
        <template v-if="app.status?.state === 'stopping' || app.pending === 'stop'"><LoaderCircle class="spin" />正在停止</template>
        <template v-else-if="app.pending === 'start'"><LoaderCircle class="spin" />正在启动</template>
        <template v-else><Square fill="currentColor" />停止{{ app.mode.action }}</template>
      </button>
      <button v-else-if="app.unresolved" class="cta review" @click="app.panel = 'resolve'" :disabled="!!app.pending">
        <CircleAlert />核对云端会话<ArrowUpRight />
      </button>
      <button v-else data-testid="start" class="cta"
        :disabled="app.locked || app.refreshing || (app.settings.provider === 'xmax' && !app.xmaxReady)" @click="app.planStart">
        <Play fill="currentColor" />开始{{ app.mode.action }}
      </button>
    </div>
  </aside>
</template>
