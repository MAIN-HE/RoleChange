import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { ElMessage } from 'element-plus'
import {
  defaultAvatarVoice, engines, errorMessage, imageLimitMiB, modes, request, ServiceError, xmaxDefaults, xmaxModels,
  type Asset, type Devices, type Mode, type ModeDraft, type Provider, type ProviderConfig,
  type Settings, type Status, type XmaxModel
} from './api'
import { promptPresets, personaPresets, type PromptPreset, type PersonaPreset } from './promptPresets'
import { avatarPresets, matchesPreset, type AvatarPreset, type AvatarDraft } from './avatarPresets'

type Panel = 'settings' | 'confirm' | 'resolve' | 'image' | 'presets' | 'avatars' | 'authorize' | ''
type Action = 'start' | 'stop' | 'acknowledge' | 'recheck'
type AvatarChange =
  | { kind: 'role'; value: AvatarDraft }
  | { kind: 'persona'; value: Pick<AvatarDraft, 'prompt' | 'prompt_mode'> }
export const useStudio = defineStore('studio', () => {
  const settings = ref<Settings>({
    mode: 'edit', drafts: {}, avatar_greeting: '', avatar_voice: defaultAvatarVoice,
    provider: 'vidu', camera: '', camera_name: '', output: '', image_id: '',
    prompt: '', prompt_mode: 'supplement', preview: true, resolution: '720p', inactive_resolution: '720p', ...xmaxDefaults
  })
  const configs = ref<Partial<Record<Provider, ProviderConfig>>>({})
  const devices = ref<Devices>({ cameras: [], outputs: [], error: '' })
  const assets = ref<Asset[]>([])
  const status = ref<Status>()
  const panel = ref<Panel>('')
  // The locked deployment preview is a page, never a provider sent to the API.
  const localPage = ref(false)
  const uploading = ref(false)
  const refreshing = ref(false)
  const switching = ref(false)
  const initialized = ref(false)
  const connected = ref(false)
  const pending = ref<Action | ''>('')
  const checkingStart = ref(false)
  const serviceError = ref('')
  const lastError = ref('')
  const saveError = ref('')
  const mode = computed(() => modes[settings.value.mode])
  const isAvatar = computed(() => settings.value.mode === 'avatar')
  const examples = computed(() => isAvatar.value ? personaPresets : promptPresets)
  const selectedPreset = computed(() => isAvatar.value || settings.value.prompt_mode === 'full'
    ? examples.value.find(item => item.text === settings.value.prompt) : undefined)
  // The editing and interaction workspaces keep separate, in-memory histories.
  const promptUndo = ref<Pick<ModeDraft, 'prompt' | 'prompt_mode'>[]>([])
  const canUndoPrompt = computed(() => promptUndo.value.length > 0)
  const usesCamera = computed(() => !isAvatar.value)
  const engineTitle = (id: Provider, model = settings.value.xmax_model, taskMode = settings.value.mode) =>
    id === 'xmax' ? xmaxModels[model] : taskMode === 'avatar' ? 'Vidu S3 Avatar' : engines[id].title
  const engine = computed(() => ({ title: engineTitle(settings.value.provider) }))
  // A lost start response can leave status pointing at an earlier workspace.
  const session = computed(() => checkingStart.value ? undefined : status.value)
  const sessionProvider = computed(() => session.value?.provider || settings.value.provider)
  const sessionTitle = computed(() => engineTitle(sessionProvider.value, session.value?.xmax_model, session.value?.mode))
  const canRecheck = computed(() => !!session.value?.uncertain && session.value.can_recheck === true)
  const config = computed(() => configs.value[settings.value.provider])
  function supportsXmax(model: XmaxModel) {
    const info = configs.value.xmax
    return info?.media_ready === true && info.manual_quality === true &&
      Array.isArray(info.models) && info.models.includes(model)
  }
  const xmaxReady = computed(() => supportsXmax(settings.value.xmax_model))
  const engineReady = computed(() => settings.value.provider === 'xmax'
    ? xmaxReady.value : !!config.value?.media_ready)
  const configured = computed(() => engineReady.value && config.value?.storage_available && config.value.configured)
  const portrait = computed(() => isAvatar.value
    ? avatarPresets.find(item => item.sha256 === settings.value.image_id) : undefined)
  const currentImage = computed(() => assets.value.find(img => img.id === settings.value.image_id) ?? portrait.value?.image)
  const avatarUndo = ref<AvatarChange[]>([])
  const undoAvatarKind = computed(() => avatarUndo.value.at(-1)?.kind)
  const missingCamera = computed(() => settings.value.camera &&
    !devices.value.cameras.some(c => c.id === settings.value.camera))
  const active = computed(() => ['starting', 'waiting', 'running', 'stopping'].includes(status.value?.state ?? ''))
  const unresolved = computed(() => !!status.value?.uncertain || checkingStart.value)
  const localModel = computed(() => localPage.value && !active.value && !unresolved.value)
  const locked = computed(() => !connected.value || active.value || unresolved.value ||
    !!pending.value || uploading.value || switching.value)
  const visibleStatus = computed(() => {
    if (active.value || unresolved.value) return status.value
    if (status.value?.mode !== settings.value.mode) return
    if (status.value.provider !== settings.value.provider) return
    return status.value
  })
  const outputReady = computed(() => devices.value.outputs.includes(settings.value.output))

  async function refreshDevices() {
    if (refreshing.value) return
    refreshing.value = true
    try {
      devices.value = await request<Devices>('devices')
      if (!settings.value.output && devices.value.outputs.length && !active.value) {
        settings.value.output = devices.value.outputs[0]
      }
    } catch (err) {
      devices.value = { cameras: [], outputs: [], error: errorMessage(err) }
    } finally {
      refreshing.value = false
    }
  }

  async function initialize() {
    const [saved, selected, vidu, xmax, task] = await Promise.all([
      request<Settings>('settings'), request<Asset[]>('assets/selected'),
      request<ProviderConfig>('vidu/config', 'GET', undefined, 16000),
      request<ProviderConfig>('xmax/config', 'GET', undefined, 16000), request<Status>('status')
    ])
    settings.value = { ...settings.value, ...saved }
    assets.value = selected
    configs.value = { vidu, xmax }
    status.value = task
    initialized.value = true
    await refreshDevices()
  }

  let disposed = false
  let pollTimer = 0
  let epoch = 0
  async function poll() {
    const current = epoch
    if (!pending.value) {
      try {
        if (!initialized.value) await initialize()
        else {
          const task = await request<Status>('status', 'GET', undefined, 4000)
          if (epoch !== current) return schedule()
          const wasUncertain = status.value?.uncertain
          status.value = task
          // A successful check may reach the server even if its HTTP response was lost.
          if (wasUncertain && !task.uncertain) {
            if (panel.value === 'resolve') panel.value = ''
            lastError.value = ''
          }
          if (checkingStart.value && (active.value || task.uncertain)) {
            checkingStart.value = false
            lastError.value = ''
            if (panel.value === 'resolve' && active.value) panel.value = ''
          }
        }
        serviceError.value = ''
        connected.value = true
      } catch (err) {
        if (current === epoch) {
          connected.value = false
          serviceError.value = errorMessage(err)
        }
      }
    }
    schedule()
  }
  function schedule() {
    if (!disposed) pollTimer = window.setTimeout(poll, connected.value ? 500 : 1800)
  }
  function dispose() {
    disposed = true
    clearTimeout(pollTimer)
  }

  // Serialize writes so a delayed prompt change cannot undo a newer selection.
  let saves = Promise.resolve()
  let timer = 0
  function persist(delay = 0) {
    clearTimeout(timer)
    lastError.value = ''
    if (delay) {
      timer = window.setTimeout(() => persist(), delay)
      return saves
    }
    const payload = active.value || unresolved.value
      ? { preview: settings.value.preview }
      : { ...settings.value }
    saves = saves.then(async () => {
      try {
        await request('settings', 'PUT', payload)
        saveError.value = ''
      } catch (err) {
        saveError.value = '设置未保存。' + errorMessage(err)
      }
    })
    return saves
  }

  function setEngine(id: Provider | 'local') {
    if (locked.value || refreshing.value || panel.value) return
    localPage.value = id === 'local'
    if (id === 'local') return
    if (settings.value.provider !== id) return switchWorkspace(id, 'edit')
  }

  function setMode(target: Mode) {
    if (!localModel.value && settings.value.provider === 'vidu' && target !== settings.value.mode) {
      return switchWorkspace('vidu', target)
    }
  }

  async function switchWorkspace(provider: Provider, mode: Mode) {
    if (locked.value || refreshing.value || panel.value || (provider === 'xmax' && mode !== 'edit')) return
    const before = settings.value
    const drafts = { ...before.drafts }
    let next: ModeDraft = {
      provider: before.provider, resolution: before.resolution, inactive_resolution: before.inactive_resolution,
      image_id: before.image_id, prompt: before.prompt, prompt_mode: before.prompt_mode
    }
    if (mode !== before.mode) {
      drafts[before.mode] = next
      next = drafts[mode] ?? {
        provider, resolution: '720p', inactive_resolution: '720p', image_id: '', prompt: '', prompt_mode: 'supplement'
      }
      delete drafts[mode]
    }
    // Vidu's persona stays in its own draft even when switching directly to Xmax.
    if (provider !== next.provider) {
      next = { ...next, provider, resolution: next.inactive_resolution, inactive_resolution: next.resolution }
    }
    switching.value = true
    settings.value = { ...before, ...next, mode, drafts }
    await persist()
    if (saveError.value) settings.value = before
    switching.value = false
  }

  function replacePrompt(preset?: PromptPreset | PersonaPreset) {
    if (locked.value || localModel.value || (panel.value && panel.value !== 'presets')) return
    if (preset && !examples.value.some(item => item.id === preset.id)) return
    if (isAvatar.value) {
      if (!preset) return
      if (selectedPreset.value?.id === preset.id) { panel.value = ''; return }
      return changeAvatar({ kind: 'persona', value: { prompt: preset.text, prompt_mode: 'supplement' } })
    }
    const { prompt, prompt_mode } = settings.value
    panel.value = ''
    if (preset ? selectedPreset.value?.id === preset.id : !prompt) return
    promptUndo.value.push({ prompt, prompt_mode })
    if (promptUndo.value.length > 12) promptUndo.value.shift()
    settings.value.prompt = preset?.text ?? ''
    settings.value.prompt_mode = preset ? 'full' : 'supplement'
    void persist()
  }

  function undoPrompt() {
    if (locked.value || isAvatar.value || panel.value) return
    const previous = promptUndo.value.pop()
    if (!previous) return
    Object.assign(settings.value, previous)
    void persist()
  }

  function applyAvatar(role?: AvatarPreset) {
    if (panel.value && panel.value !== 'avatars') return
    if (!role) return changeAvatar()
    if (matchesPreset(settings.value, role)) {
      panel.value = ''
      return
    }
    return changeAvatar({ kind: 'role', value: {
      image_id: role.sha256, prompt: role.persona, prompt_mode: 'supplement',
      avatar_voice: role.voice, avatar_greeting: role.greeting
    } })
  }

  async function changeAvatar(edit?: AvatarChange) {
    if (locked.value || refreshing.value || localModel.value || !isAvatar.value) return
    const change = edit ?? avatarUndo.value.at(-1)
    if (!change) return
    const { image_id, prompt, prompt_mode, avatar_voice, avatar_greeting } = settings.value
    // Undoing a persona must preserve later changes to the image, voice and greeting.
    const before: AvatarChange = change.kind === 'persona'
      ? { kind: 'persona', value: { prompt, prompt_mode } }
      : { kind: 'role', value: { image_id, prompt, prompt_mode, avatar_voice, avatar_greeting } }
    const imageId = change.kind === 'role' && change.value.image_id
    const missing = imageId && !assets.value.some(a => a.id === imageId) &&
      !avatarPresets.some(item => item.sha256 === imageId)
    switching.value = true
    Object.assign(settings.value, change.value, missing ? { image_id: '' } : {})
    await persist()
    if (saveError.value) {
      Object.assign(settings.value, before.value)
      ElMessage.error(change.kind === 'persona' ? '人设未保存，已恢复原文。' : '角色未保存，已恢复之前的设置。')
    } else {
      if (edit) {
        avatarUndo.value.push(before)
        if (avatarUndo.value.length > 12) avatarUndo.value.shift()
      } else {
        avatarUndo.value.pop()
        if (missing) ElMessage.warning('原角色图已删除，已恢复其余设置。')
      }
      panel.value = ''
    }
    switching.value = false
  }

  function clearImage() {
    if (locked.value) return
    settings.value.image_id = ''
    void persist()
  }
  async function upload(file: File | undefined) {
    if (locked.value || !file) return
    if (!/\.(jpe?g|png|webp)$/i.test(file.name) || !file.size || file.size > imageLimitMiB * 1024 ** 2) {
      ElMessage.error('请选择不超过 ' + imageLimitMiB + ' MB 的 PNG、JPEG 或 WebP 图片。')
      return
    }
    uploading.value = true
    try {
      const data = new FormData()
      data.append('file', file)
      const added = await request<Asset>('assets', 'POST', data, 120000)
      assets.value = [added, ...assets.value.filter(img => img.id !== added.id)]
      settings.value.image_id = added.id
      await persist()
    } catch (err) {
      ElMessage.error(errorMessage(err))
    } finally {
      uploading.value = false
    }
  }

  function planStart() {
    if (localModel.value || locked.value || refreshing.value) return
    lastError.value = ''
    if (!configured.value) {
      panel.value = 'settings'
    } else if (usesCamera.value && (!settings.value.camera || missingCamera.value)) {
      ElMessage.warning('请先选择可用的物理摄像头。')
    } else if (!currentImage.value) {
      ElMessage.warning(isAvatar.value ? '请先选择内置角色或上传数字人角色图。' : '请先上传角色参考图。')
    } else if (!outputReady.value) {
      panel.value = 'settings'
    } else {
      panel.value = 'confirm'
    }
  }

  async function command(action: Action, microphoneConsent = false) {
    if (pending.value || (action === 'start' && (locked.value || !configured.value || panel.value !== 'confirm'))) return
    if (action === 'start' && (localModel.value || (isAvatar.value && !microphoneConsent))) return
    const resolving = action === 'recheck' || action === 'acknowledge'
    if (resolving && (panel.value !== 'resolve' || !unresolved.value || !connected.value || active.value)) return
    if (action === 'recheck' && !canRecheck.value) return
    epoch++
    pending.value = action
    lastError.value = ''
    if (!resolving) panel.value = ''
    try {
      if (action === 'start') {
        clearTimeout(timer)
        await saves
      }
      const payload = action === 'start' ? {
        ...settings.value, consent: true, ...(isAvatar.value ? { microphone_consent: true } : {})
      } :
        action === 'acknowledge' ? { confirmed: true } : undefined
      status.value = await request<Status>(action, 'POST', payload, 30000)
      if (action === 'start') saveError.value = ''
      if (resolving && !status.value.uncertain) {
        checkingStart.value = false
        panel.value = ''
      }
    } catch (err) {
      lastError.value = errorMessage(err)
      if (!(err instanceof ServiceError)) {
        if (action === 'start') checkingStart.value = true
        if (action === 'stop') lastError.value += ' 请确认云端会话已结束。'
      }
    } finally {
      pending.value = ''
    }
  }

  return {
    settings, mode, isAvatar, usesCamera, configs, devices, status, visibleStatus,
    panel, uploading, refreshing, initialized, connected,
    pending, serviceError, lastError, saveError, engine, engineTitle, sessionProvider, sessionTitle, canRecheck,
    config, engineReady, xmaxReady,
    supportsXmax, currentImage, missingCamera, active,
    unresolved, locked, outputReady, refreshDevices, poll, dispose, persist, setEngine, setMode, clearImage,
    upload, planStart, command, examples, selectedPreset, replacePrompt, canUndoPrompt, undoPrompt,
    portrait, undoAvatarKind, applyAvatar, localModel
  }
})
