<script setup lang="ts">
import { ref, watch, computed, reactive } from 'vue'
import { ElDialog, ElSelect, ElOption, ElMessage } from 'element-plus'
import { Check, CircleAlert, Cpu, HardDrive, LoaderCircle, RefreshCw, ShieldCheck,
  Trash2, Video, ArrowUpRight, ScanFace, Shirt, UserRound, Camera, Glasses, Mic,
  PersonStanding, Users, AudioLines, HeartHandshake, Radio, ShoppingBag, GraduationCap,
  Headset, Languages, BriefcaseBusiness, MapPinned } from 'lucide-vue-next'
import { useStudio } from '../store'
import { request, engines, regions, errorMessage, xmaxDefaults, voiceOptions, defaultAvatarVoice,
  type AvatarVoice, type ProviderConfig, type Region } from '../api'
import EngineMark from './EngineMark.vue'
import AvatarGallery from './AvatarGallery.vue'

const app = useStudio()
const desktop = window.desktop
const presetIcons = { standard: UserRound, outfit: Shirt, face: ScanFace, natural: Camera,
  wardrobe: Glasses, speech: Mic, motion: PersonStanding, group: Users,
  companion: HeartHandshake, host: Radio, shopping: ShoppingBag, teacher: GraduationCap,
  support: Headset, english: Languages, interview: BriefcaseBusiness, travel: MapPinned }
const titles = { presets: '角色替换示例', settings: '引擎配置', confirm: '确认开始替换',
  resolve: '核对云端会话', image: '角色参考图', avatars: '选择数字人', authorize: '', '': '' }
const error = ref('')
const busy = ref(false)
const confirmed = ref(false)
const microphoneConsent = ref(false)
const greeting = ref('')
const voice = ref<AvatarVoice>(defaultAvatarVoice)
const savedVoice = computed(() => voiceOptions.find(item => item.id === app.settings.avatar_voice)?.label)
const greetingLimit = 200
const greetingLength = computed(() => [...greeting.value].length)
function updateGreeting(e: Event) {
  if ((e as InputEvent).isComposing) return
  const field = e.target as HTMLTextAreaElement
  field.value = [...field.value].slice(0, greetingLimit).join('')
  greeting.value = field.value
}
const rechecking = computed(() => app.pending === 'recheck')
const resolving = computed(() => rechecking.value || app.pending === 'acknowledge')
const sessionProvider = computed(() => app.sessionProvider === 'vidu' ? 'Vidu' : 'Xmax')
const cloudNotice = computed(() => {
  const provider = sessionProvider.value
  if (rechecking.value) return `正在向 ${provider} 查询本次会话状态…`
  if (!app.canRecheck) return `本机没有可查询的会话编号，无法自动核实。请用原账号登录 ${provider} 控制台。如会话仍在运行，请先结束它。`
  if (app.status?.cloud_state === 'active') return `上次查询仍在运行，请先在 ${provider} 控制台结束该会话。`
  if (app.status?.cloud_state === 'query_timeout') return `查询超时，请稍后重新查询，或到 ${provider} 控制台核实。`
  return `暂时无法确认会话已结束。请重新查询，或到 ${provider} 控制台核实。`
})
const provider = computed(() => app.settings.provider)
const config = computed(() => app.configs[provider.value])
const providerName = computed(() => provider.value === 'xmax' ? 'Xmax' : 'Vidu')
const keyDraft = ref('')
const keyLinkFailed = ref(false)
const region = ref<Region>('cn')
const removeKey = ref(false)
const output = ref('')
const resolution = ref<'720p' | '1080p'>('720p')
const xmaxDraft = reactive({ ...xmaxDefaults })
const xmaxSettings = computed(() => app.panel === 'settings' && app.settings.provider === 'xmax')
const avatarSettings = computed(() => app.panel === 'settings' && app.isAvatar)
const showInstall = ref(false)
const mainSettings = computed(() => app.panel === 'settings' && !removeKey.value && !showInstall.value)
const mediaReady = computed(() => xmaxSettings.value
  ? app.supportsXmax(xmaxDraft.xmax_model)
  : config.value?.media_ready)
const dialogTitle = computed(() => {
  if (app.panel === 'settings') {
    if (removeKey.value) return '删除 ' + providerName.value + ' 密钥'
    if (showInstall.value) return '安装虚拟摄像头'
    const engine = xmaxSettings.value ? app.engineTitle('xmax', xmaxDraft.xmax_model) : app.engine.title
    return engine + (avatarSettings.value ? ' · 实时互动' : ' · 实时编辑')
  }
  if (app.panel === 'confirm') return '确认开始' + app.mode.action
  if (app.panel === 'presets' && app.isAvatar) return '角色设定示例'
  if (app.panel === 'image') return app.mode.image
  return titles[app.panel]
})
const qualityFields = [
  { name: '上行画质', key: 'xmax_uplink', test: 'xmax-uplink' },
  { name: '下行画质', key: 'xmax_downlink', test: 'xmax-downlink' }
] as const
const disabled = computed(() => app.locked || busy.value)

watch([() => app.panel, provider], ([panel]) => {
  keyDraft.value = ''
  keyLinkFailed.value = false
  error.value = ''
  confirmed.value = false
  microphoneConsent.value = false
  if (!panel) return
  region.value = config.value?.region ?? 'cn'
  removeKey.value = false
  output.value = app.settings.output
  greeting.value = app.settings.avatar_greeting
  voice.value = app.settings.avatar_voice
  resolution.value = app.settings.resolution
  const { xmax_model, xmax_adaptive, xmax_uplink, xmax_downlink } = app.settings
  Object.assign(xmaxDraft, { xmax_model, xmax_adaptive, xmax_uplink, xmax_downlink })
  showInstall.value = false
})

function close() {
  if (!busy.value && !resolving.value && !(app.panel === 'settings' && app.refreshing)) app.panel = ''
}

async function openKeyPage(event: MouseEvent) {
  if (!desktop) return
  event.preventDefault()
  const id = provider.value
  keyLinkFailed.value = false
  let opened = false
  try { opened = await desktop.action(id === 'vidu' ? 'viduApiKeys' : 'xmaxApiKeys') } catch { /* show the copyable URL */ }
  if (!opened && mainSettings.value && provider.value === id) keyLinkFailed.value = true
}

async function resolveSession(action: 'recheck' | 'acknowledge') {
  if (app.pending || (action === 'acknowledge' && !confirmed.value)) return
  confirmed.value = false
  error.value = ''
  await app.command(action)
  if (app.panel === 'resolve') error.value = app.lastError
}

async function deleteCredential() {
  if (disabled.value || !removeKey.value || !config.value?.configured) return
  const id = provider.value
  busy.value = true
  error.value = ''
  try {
    const updated = await request<ProviderConfig>(id + '/config', 'DELETE', undefined, 16000)
    app.configs[id] = updated
    region.value = updated.region
    removeKey.value = false
    ElMessage.success('已删除 ' + providerName.value + ' 密钥')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

async function saveSettings() {
  if (!mainSettings.value || disabled.value || app.refreshing) return
  error.value = ''
  const id = provider.value
  const key = keyDraft.value.trim()
  const prefix = engines[id].prefix
  const changeCredentials = !!key || region.value !== (config.value?.region ?? 'cn')
  if (changeCredentials && !config.value?.storage_available) {
    error.value = 'Windows 凭据管理器不可用，请稍后重试。'
    return
  }
  if ((!key && changeCredentials && !config.value?.configured) ||
    (key && (!key.startsWith(prefix) || key.length < prefix.length + 5 || !/^[!-~]{8,512}$/.test(key)))) {
    error.value = '请输入以 ' + prefix + ' 开头的有效 API Key。'
    return
  }
  busy.value = true
  keyDraft.value = ''
  try {
    // Credentials never enter the settings object. Saving video preferences alone
    // also works on machines where a key hasn't been set up yet.
    if (changeCredentials) {
      app.configs[id] = await request<ProviderConfig>(id + '/config', 'PUT',
        { region: region.value, ...(key ? { api_key: key } : {}) }, 16000)
    }
    const previous = { ...app.settings }
    const video = {
      output: output.value,
      resolution: resolution.value,
      ...(avatarSettings.value ? { avatar_greeting: greeting.value, avatar_voice: voice.value } : {}),
      ...(xmaxSettings.value ? xmaxDraft : {})
    }
    Object.assign(app.settings, video)
    await app.persist()
    if (app.saveError) {
      Object.assign(app.settings, previous)
      error.value = (changeCredentials ? '服务凭据已更新。' : '') + app.saveError
      return
    }
    app.panel = ''
    ElMessage.success('已保存，下次开始' + app.mode.action + '时生效')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}
async function refresh() {
  // refreshDevices may select the first available output. Keep it in the draft
  // until the user explicitly saves the panel.
  const original = app.settings.output
  await app.refreshDevices()
  if (!output.value) output.value = app.settings.output
  app.settings.output = original
}
async function install() {
  if (!desktop || disabled.value || !showInstall.value) return
  busy.value = true
  error.value = ''
  try {
    const ok = await desktop.action('installCamera')
    await refresh()
    if (!ok) error.value = '安装未完成，请检查管理员授权或安装组件。'
    else if (!app.devices.outputs.length) error.value = '尚未检测到虚拟摄像头，请在安装完成后刷新。'
  } catch {
    error.value = '无法启动安装程序，请检查安装目录。'
  } finally {
    showInstall.value = false
    busy.value = false
  }
}
</script>

<template>
  <ElDialog :model-value="!!app.panel && app.panel !== 'authorize'" :title="dialogTitle"
    class="panel" :class="{ 'engine-settings': mainSettings, 'xmax-settings': xmaxSettings, 'avatar-settings': avatarSettings,
      'presets-dialog': app.panel === 'presets' }"
    :width="mainSettings || app.panel === 'presets' || app.panel === 'avatars' ? 'min(784px, 94vw)' : app.panel === 'image' ? 'min(740px, 88vw)' : '460px'"
    align-center append-to-body destroy-on-close :before-close="close" :show-close="!busy && !resolving">
    <AvatarGallery v-if="app.panel === 'avatars' && app.isAvatar" dialog />
    <template v-else-if="app.panel === 'presets'">
      <p v-if="app.isAvatar" class="preset-intro">点击示例只替换角色设定，保留形象、音色和开场白。可继续修改或撤销。</p>
      <p v-else class="preset-intro">点击示例填入完整提示词。可继续修改或撤销，确认开始后才会发送。</p>
      <div class="preset-list">
        <button v-for="item in app.examples" :key="item.id" :data-testid="(app.isAvatar ? 'persona-example-' : 'example-') + item.id"
          :aria-pressed="item.id === app.selectedPreset?.id" :disabled="disabled || (app.isAvatar && app.refreshing)" @click="app.replacePrompt(item)">
          <strong><component :is="presetIcons[item.id]" />{{ item.title }}
            <Check v-if="item.id === app.selectedPreset?.id" /><ArrowUpRight v-else />
          </strong>
          <span>{{ item.text }}</span>
        </button>
      </div>
    </template>

    <template v-else-if="app.panel === 'settings'">
      <template v-if="removeKey">
        <p>确认从此电脑的 Windows 凭据管理器中删除 {{ providerName }} API Key？</p>
        <p v-if="provider === 'vidu'" class="note">实时编辑和实时互动共用这份 Vidu 凭据。删除后，使用这两项功能前都需重新配置。</p>
        <p v-else class="note">删除后，使用 Xmax 实时编辑前需重新配置。</p>
        <div class="panel-actions">
          <button class="btn" :disabled="busy" @click="removeKey = false; error = ''">取消</button>
          <button class="btn danger" data-testid="confirm-delete-key" :disabled="disabled" @click="deleteCredential">
            <LoaderCircle v-if="busy" class="spin" />确认删除
          </button>
        </div>
      </template>
      <template v-else-if="showInstall">
        <p>将为此电脑安装 <b>RoleChange Camera</b> 虚拟摄像头。需要 Windows 管理员授权。</p>
        <p class="note">安装完成后刷新设备列表，重新打开需要使用虚拟摄像头的直播软件。</p>
        <div class="panel-actions">
          <button class="btn" :disabled="busy" @click="showInstall = false">取消</button>
          <button class="btn primary" data-testid="confirm-install-camera" :disabled="disabled" @click="install">
            <LoaderCircle class="spin" v-if="busy" />确认安装
          </button>
        </div>
      </template>
      <template v-else>
        <div class="settings-content">
          <section class="service-settings" aria-label="服务接入">
            <div class="settings-heading">
              <h2><EngineMark :id="provider" />服务接入</h2>
            </div>
            <div class="component-state" role="status">
              <span :class="mediaReady ? 'accent' : 'warning'"><Cpu />视频组件{{ mediaReady ? '就绪' : '异常' }}</span>
              <span :class="{ accent: config?.configured }"><ShieldCheck />密钥{{ config?.configured ? '已保存' : '未配置' }}</span>
            </div>
            <label class="dialog-field">服务区域
              <ElSelect v-model="region" aria-label="服务区域" data-testid="region"
                :disabled="disabled || !config?.storage_available" @change="error = ''">
                <ElOption v-for="(name, code) in regions" :key="code" :label="name" :value="code" />
              </ElSelect>
            </label>
            <div class="dialog-field">
              <div class="key-label">
                <label for="api-key">API Key</label>
                <button v-if="config?.configured" class="inline-link danger" :disabled="disabled || app.refreshing"
                  data-testid="delete-key" @click="removeKey = true; keyDraft = ''; error = ''">
                  <Trash2 />删除密钥
                </button>
              </div>
              <input type="password" id="api-key" v-model="keyDraft" data-testid="api-key" autocomplete="new-password" maxlength="512"
                spellcheck="false" :disabled="disabled || !config?.storage_available" @input="error = ''"
                :placeholder="config?.configured ? '留空保留当前密钥' : '请输入以 ' + engines[provider].prefix + ' 开头的密钥'" />
              <a class="inline-link key-link" data-testid="get-api-key" :href="engines[provider].keyUrl"
                target="_blank" rel="noopener noreferrer" :title="'在浏览器中打开 ' + providerName + ' 密钥管理页'"
                @click="openKeyPage">获取 API Key<ArrowUpRight aria-hidden="true" /></a>
              <p v-if="keyLinkFailed" class="field-error key-link-error" role="alert" data-testid="key-link-error">
                无法打开默认浏览器，请复制网址访问<br />{{ engines[provider].keyUrl }}
              </p>
            </div>
            <p class="note">请使用与服务区域匹配的密钥。密钥仅保存在本机 Windows 凭据管理器中。</p>
            <p v-if="provider === 'vidu'" class="note">Vidu 实时编辑与实时互动共用密钥和区域。</p>
            <p class="field-error" v-if="!config?.storage_available">凭据管理器不可用，请检查 Windows 用户环境。</p>
            <p class="field-error" v-if="!mediaReady">{{ app.engineTitle(provider, xmaxDraft.xmax_model) }} 组件未就绪，请检查安装文件并重启。</p>
          </section>
          <section class="video-settings" aria-label="视频输出">
            <div class="settings-heading">
              <h2><Video />虚拟摄像头</h2>
              <button class="inline-link" data-testid="refresh-output" @click="refresh" :disabled="app.refreshing || disabled">
                <RefreshCw :class="{ spin: app.refreshing }" />刷新设备
              </button>
            </div>
            <ElSelect v-model="output" aria-label="虚拟摄像头" data-testid="output-device" :disabled="disabled || app.refreshing"
              placeholder="请选择虚拟摄像头" no-data-text="未检测到可用虚拟摄像头">
              <ElOption v-if="output && !app.devices.outputs.includes(output)" disabled :label="output + '（不可用）'" :value="output" />
              <ElOption v-for="item in app.devices.outputs" :key="item" :label="item" :value="item" />
            </ElSelect>
            <div class="output-availability" v-if="!app.devices.outputs.length || (desktop && !app.devices.outputs.some(v => v.startsWith('RoleChange Camera')))">
              <span v-if="!app.devices.outputs.length">未检测到可用输出</span>
              <button class="inline-link install" v-if="desktop && !app.devices.outputs.some(v => v.startsWith('RoleChange Camera'))"
                data-testid="install-camera" @click="showInstall = true; error = ''" :disabled="disabled || app.refreshing">
                <HardDrive />安装 RoleChange Camera
              </button>
            </div>
            <template v-if="provider === 'vidu'">
              <label class="dialog-field">请求分辨率
                <ElSelect v-model="resolution" aria-label="请求分辨率" :disabled="disabled">
                  <ElOption value="720p" /><ElOption value="1080p" />
                </ElSelect>
              </label>
              <p class="note">分辨率可能影响服务商计费。输出自动适配横竖屏。</p>
              <template v-if="avatarSettings">
                <div class="dialog-field">
                  <label for="avatar-voice">数字人音色</label>
                  <ElSelect v-model="voice" id="avatar-voice" data-testid="avatar-voice" aria-label="数字人音色"
                    filterable :disabled="disabled" placeholder="搜索或选择音色" no-match-text="没有匹配的音色"
                    popper-class="voice-menu">
                    <template #prefix><AudioLines aria-hidden="true" /></template>
                    <ElOption v-for="item in voiceOptions" :key="item.id" :value="item.id" :label="item.label"
                      :data-testid="'voice-option-' + item.id">
                      <span>{{ item.label }}</span><small>{{ item.style }}</small>
                    </ElOption>
                  </ElSelect>
                </div>
                <div class="field-heading greeting-label">
                  <label for="avatar-greeting">开场白要求<span class="optional">可选</span></label>
                  <small>{{ greetingLength }} / {{ greetingLimit }}</small>
                </div>
                <textarea class="greeting" id="avatar-greeting" data-testid="avatar-greeting" rows="2"
                  placeholder="例如，先向来访者问好，再询问对方的需求。" :value="greeting"
                  :disabled="disabled" @input="updateGreeting" @compositionend="updateGreeting" />
                <p class="note">开场白会按要求自然表达，音色在下次开始互动时生效。</p>
              </template>
            </template>
            <template v-else>
              <div class="xmax-grid">
                <span>视频模型</span>
                <div class="segments" role="group" aria-label="Xmax 视频模型">
                  <button :disabled="disabled" data-testid="xmax-standard" :aria-pressed="xmaxDraft.xmax_model === 'x2.2'"
                    @click="xmaxDraft.xmax_model = 'x2.2'">X2.2 标准版</button>
                  <button :disabled="disabled" data-testid="xmax-flash" :aria-pressed="xmaxDraft.xmax_model === 'x2.2-flash'"
                    @click="xmaxDraft.xmax_model = 'x2.2-flash'">X2.2 Flash</button>
                </div>
                <span>本地输出</span>
                <div class="segments" role="group" aria-label="虚拟摄像头分辨率">
                  <button v-for="size in (['720p', '1080p'] as const)" :key="size" :disabled="disabled"
                    :aria-pressed="resolution === size" :data-testid="'resolution-' + size" @click="resolution = size">{{ size }}</button>
                </div>
                <span>自适应画质</span>
                <div class="quality-mode">
                  <button class="toggle" data-testid="xmax-adaptive" role="switch" aria-label="自适应画质"
                    :aria-checked="xmaxDraft.xmax_adaptive" :disabled="disabled"
                    @click="xmaxDraft.xmax_adaptive = !xmaxDraft.xmax_adaptive" />
                  <small>{{ xmaxDraft.xmax_adaptive ? '根据网络情况自动调整传输画质' : '手动设置，L1 最高，L5 最低' }}</small>
                </div>
                <template v-if="!xmaxDraft.xmax_adaptive">
                  <template v-for="field in qualityFields" :key="field.key">
                    <span>{{ field.name }}</span>
                    <div class="segments" role="group" :aria-label="field.name">
                      <button v-for="level in 5" :key="level" :data-testid="field.test + '-' + level"
                        :aria-pressed="xmaxDraft[field.key] === level" :disabled="disabled"
                        @click="xmaxDraft[field.key] = level">L{{ level }}</button>
                    </div>
                  </template>
                </template>
              </div>
              <p class="note">本地输出分辨率不代表云端传输画质。</p>
            </template>
          </section>
        </div>
        <div class="settings-actions">
          <p v-if="error" class="field-error" role="alert">{{ error }}</p>
          <p v-else-if="!app.connected" class="field-error">本地服务未连接。</p>
          <p v-else-if="app.unresolved" class="field-error">请先核对上次云端会话。</p>
          <p v-else-if="app.active" class="note">请先停止{{ app.mode.action }}，再修改配置。</p>
          <p v-else class="note">保存后下次开始{{ app.mode.action }}时生效。</p>
          <button class="btn" data-testid="cancel-settings" @click="close" :disabled="busy || app.refreshing">取消</button>
          <button class="btn primary" data-testid="save-settings" :disabled="disabled || app.refreshing" @click="saveSettings">
            <LoaderCircle v-if="busy" class="spin" />保存配置
          </button>
        </div>
      </template>
    </template>

    <template v-else-if="app.panel === 'image' && app.currentImage">
      <img class="large-image" :src="app.currentImage.url" alt="角色参考图预览" />
      <p class="note">{{ app.currentImage.name }} · {{ app.currentImage.width }} × {{ app.currentImage.height }}</p>
    </template>

    <template v-else-if="app.panel === 'confirm'">
      <p><b>{{ app.engine.title }} · {{ app.config && regions[app.config.region] }}</b>
        <template v-if="app.isAvatar"> 将接收角色图、人设、开场白要求和麦克风声音。</template>
        <template v-else> 将接收本次摄像头画面、{{ app.mode.image }}和{{ app.mode.instruction }}。</template>
      </p>
      <p class="note" v-if="app.isAvatar">回复通过系统默认播放设备输出，建议佩戴耳机。</p>
      <div class="task-summary">
        <span>输入</span><b>{{ app.isAvatar ? '系统默认麦克风 · 不使用摄像头' : app.settings.camera_name }}</b>
        <span>参考图</span><b>{{ app.currentImage?.name }}</b>
        <template v-if="app.isAvatar"><span>音色</span><b>{{ savedVoice }}</b></template>
        <template v-if="app.settings.provider === 'xmax'">
          <span>传输</span>
          <b v-if="app.settings.xmax_adaptive">自适应画质</b>
          <b v-else>上行 L{{ app.settings.xmax_uplink }} · 下行 L{{ app.settings.xmax_downlink }}</b>
        </template>
        <span>输出</span><b>{{ app.settings.output }} · {{ app.settings.resolution }}</b>
      </div>
      <p class="notice"><CircleAlert />开始后服务商可能持续计费。请确认有权使用相关画面和图片，使用结束后及时停止。</p>
      <label class="verify" v-if="app.isAvatar">
        <input type="checkbox" v-model="microphoneConsent" data-testid="microphone-consent" />
        同意本次对话使用麦克风并向 Vidu 发送声音
      </label>
      <div class="panel-actions">
        <button class="btn" @click="close">取消</button>
        <button class="btn primary" :disabled="disabled || (app.isAvatar && !microphoneConsent)"
          @click="app.command('start', microphoneConsent)" data-testid="confirm-start">同意并开始{{ app.mode.action }}</button>
      </div>
    </template>

    <template v-else-if="app.panel === 'resolve'">
      <p><b>{{ app.sessionTitle }}</b> 的上次会话可能仍在计费。</p>
      <p class="note" :class="{ 'cloud-active': error || app.status?.cloud_state === 'active' }"
        data-testid="cloud-notice" :role="error ? 'alert' : 'status'">
        {{ error || cloudNotice }}
      </p>
      <p class="notice billing"><CircleAlert />此处只恢复本机启动权限，无法停止云端会话或扣费。</p>
      <label class="verify">
        <input type="checkbox" v-model="confirmed" :disabled="resolving" />
        {{ !app.canRecheck && app.sessionProvider === 'vidu'
          ? '我已在 Vidu 控制台确认会话已结束或未创建' : '我已在服务商控制台确认会话已结束' }}
      </label>
      <div class="panel-actions">
        <button class="inline-link recheck" v-if="app.canRecheck" data-testid="recheck"
          :disabled="!app.connected || !!app.pending || app.active" @click="resolveSession('recheck')">
          <RefreshCw :class="{ spin: rechecking }" />{{ rechecking ? '查询中' : '重新查询' }}
        </button>
        <button class="btn" :disabled="resolving" @click="close">稍后核对</button>
        <button class="btn primary" data-testid="acknowledge" :disabled="!confirmed || !app.connected || !!app.pending || app.active"
          @click="resolveSession('acknowledge')">解除本机启动限制</button>
      </div>
    </template>
    <p class="field-error" v-if="error && !mainSettings && app.panel !== 'resolve'" role="alert">{{ error }}</p>
  </ElDialog>
</template>
