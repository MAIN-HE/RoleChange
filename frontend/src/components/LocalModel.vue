<script setup lang="ts">
import { ElDialog } from 'element-plus'
import { ChevronDown, Link, Plug, Radio, SlidersHorizontal } from 'lucide-vue-next'
import { useStudio } from '../store'

const app = useStudio()
// These fields are a read-only preview. Only the bottom action opens the contact card.
const groups = [
  { title: '开播信息', icon: Radio, fields: [
    { id: 'room', label: '直播间', text: '选择直播间' },
    { id: 'platform', label: '直播平台', text: '选择平台' }
  ] },
  { title: '画面与播报', icon: SlidersHorizontal, fields: [
    { id: 'mode', label: '画面模式', text: '' },
    { id: 'avatar', label: '数字人形象', text: '选择数字人' },
    { id: 'script', label: '商品话术', text: '选择话术' },
    { id: 'tts', label: 'TTS 引擎', text: '本地语音合成' },
    { id: 'voice', label: '主播音色', text: '选择主播音色' }
  ] },
  { title: '输入输出设备', icon: Plug, fields: [
    { id: 'camera', label: '虚拟摄像头', text: 'RoleChange Camera' },
    { id: 'audio', label: '声音输出', text: '系统默认设备' }
  ] }
]
const modes = { avatar: '数字人', camera: '摄像头', audio: '纯音频' }

function close() {
  if (app.panel === 'authorize') app.panel = ''
}
</script>

<template>
  <section class="local-form" data-testid="local-form" aria-label="本地模型配置预览">
    <section v-for="group in groups" :key="group.title" :aria-label="group.title">
      <h2>
        <component :is="group.icon" aria-hidden="true" />{{ group.title }}
      </h2>
      <div v-for="field in group.fields" :key="field.id" class="local-row">
        <span>{{ field.label }}</span>
        <div v-if="field.id === 'mode'" class="local-modes" role="group" aria-label="画面模式">
          <button v-for="(name, id) in modes" :key="id" type="button" :data-testid="'local-mode-' + id"
            disabled>{{ name }}</button>
        </div>
        <template v-else>
          <button class="local-value" :class="{ platform: field.id === 'platform' }" type="button" :data-testid="'local-' + field.id"
            :aria-label="field.label + '，' + field.text" disabled>
            {{ field.text }}<ChevronDown aria-hidden="true" />
          </button>
          <button v-if="field.id === 'platform'" type="button" class="local-value" data-testid="local-link"
            disabled>
            直播间链接<Link aria-hidden="true" />
          </button>
          <button v-if="field.id === 'script'" type="button" class="inline-link" data-testid="local-script-config"
            disabled>话术配置</button>
        </template>
      </div>
    </section>
  </section>

  <ElDialog :model-value="app.panel === 'authorize'" title="请联系作者授权" class="panel"
    width="360px" align-center append-to-body destroy-on-close @close="close">
    <div class="local-contact">
      <img src="/author-wechat.png" alt="作者微信二维码" data-testid="author-qr" width="762" height="699" draggable="false" />
      <p>使用微信扫码添加作者，申请本地模型授权。</p>
      <button class="btn primary" type="button" data-testid="local-close" @click="close">知道了</button>
    </div>
  </ElDialog>
</template>

<style scoped>
.local-form {
  --row-height: clamp(26px, 4.5vh - 5px, 38px);
  --row-gap: clamp(4px, 2vh - 10px, 10px);
  flex: none;
}
.local-form section + section {
  border-top: 1px solid var(--line);
  margin-top: calc(1.6 * var(--row-gap));
  padding-top: calc(1.6 * var(--row-gap));
}
h2, .local-row { display: flex; align-items: center; gap: 7px }
h2 { color: #e3e8ee; font-size: 14px; font-weight: 600; margin-bottom: calc(var(--row-gap) + 2px) }
h2 > svg { color: var(--mint); width: 16px; height: 16px }
.local-row { font-size: 13px; color: #c5cbd1 }
.local-row + .local-row { margin-top: var(--row-gap) }
.local-row > span { flex: 0 0 69px }
.local-value, .local-modes {
  flex: 1;
  height: var(--row-height);
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--raised);
  color: var(--muted);
  font-size: 12px;
}
.local-value { padding: 0 9px; justify-content: space-between; gap: 3px }
.local-value.platform { flex: 0 0 79px; padding-inline: 6px }
@media (max-height: 695px) {
  .local-form { --row-height: 25px }
  .local-form .local-modes { padding: 1px }
}
.local-value svg { width: 14px; height: 14px; color: var(--soft) }
.local-form button:disabled { opacity: 1; color: var(--muted); cursor: default }
.local-modes { display: flex; padding: 3px; background: #101317; border-color: transparent }
.local-modes button { flex: 1; border-radius: 4px }
.local-form .local-modes button:first-child { background: #2b3037; color: var(--fg) }
.local-row .inline-link { height: var(--row-height) }
.local-contact {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 16px;
  text-align: center;
  color: #c5cbd1;
  font-size: 13px;
}
.local-contact img {
  display: block;
  width: min(100%, 300px, 48dvh);
  height: auto;
  background: white;
  border-radius: 12px;
}
.local-contact button { width: 100% }
</style>
