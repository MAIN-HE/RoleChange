import avatarVoices from '../../server/avatar_voices.json'

export type AvatarVoice = keyof typeof avatarVoices
export const defaultAvatarVoice: AvatarVoice = 'Serena'
export const voiceOptions = (Object.keys(avatarVoices) as AvatarVoice[]).map(id => ({
  id, label: avatarVoices[id].name + ' ' + id, style: avatarVoices[id].style
}))

export const xmaxModels = {
  'x2.2': 'Xmax X2.2',
  'x2.2-flash': 'Xmax X2.2 Flash'
} as const
export type XmaxModel = keyof typeof xmaxModels
export const engines = {
  vidu: { title: 'Vidu S3', prefix: 'vda_', keyUrl: 'https://platform.vidu.cn/api-keys' },
  xmax: { title: xmaxModels['x2.2'], prefix: 'uk-', keyUrl: 'https://platform.xmaxai.com/api-keys' }
} as const
export const xmaxDefaults = {
  xmax_model: 'x2.2' as XmaxModel, xmax_adaptive: true, xmax_uplink: 1, xmax_downlink: 1
}
export const modes = {
  edit: {
    title: '实时编辑', action: '替换', image: '角色参考图', instruction: '替换要求',
    placeholder: '默认将主要人物替换为参考图角色，保留动作、表情和背景。',
    preview: '等待替换画面', hint: '选择摄像头和参考图，开始替换后在此预览'
  },
  avatar: {
    title: '实时互动', action: '互动', image: '数字人角色图', instruction: '角色设定',
    placeholder: '你是一名友好的中文对话助手。请根据对方的发言，用自然、简洁的口语回答。',
    preview: '等待数字人上线', hint: '选择角色图，开始后即可通过麦克风与数字人对话'
  }
} as const
export type Mode = keyof typeof modes
export const promptLimit = 1800
export const imageLimitMiB = 100
export const regions = { cn: '中国大陆', global: '海外' }
export type Provider = keyof typeof engines
export type Region = keyof typeof regions
export interface ProviderConfig {
  configured: boolean
  storage_available: boolean
  media_ready: boolean
  model?: string
  adaptive_quality?: boolean
  models?: string[]
  manual_quality?: boolean
  sdk_version?: string
  region: Region
}
export interface Devices {
  cameras: { id: string; name: string }[]
  outputs: string[]
  error: string
}
export interface ModeDraft {
  provider: Provider
  image_id: string
  prompt: string
  prompt_mode: 'supplement' | 'full'
  resolution: '720p' | '1080p'
  inactive_resolution: '720p' | '1080p'
}
export interface Settings extends ModeDraft {
  mode: Mode
  avatar_voice: AvatarVoice
  avatar_greeting: string
  drafts: Partial<Record<Mode, ModeDraft>>
  camera: string
  camera_name: string
  output: string
  xmax_model: XmaxModel
  xmax_adaptive: boolean
  xmax_uplink: number
  xmax_downlink: number
  preview: boolean
}
export interface Asset {
  id: string
  name: string
  width: number
  height: number
  size: number
  url: string
}
export const states = {
  idle: '待机', starting: '正在启动', waiting: '等待首帧', running: '替换中',
  stopping: '正在停止', stopped: '已停止', error: '运行异常'
}
export interface Status {
  state: keyof typeof states
  mode: Mode
  stage?: string
  progress?: number
  stage_elapsed?: number
  provider: Provider | ''
  xmax_model?: XmaxModel
  camera: string
  output: string
  error: string
  uncertain: boolean
  can_recheck?: boolean
  cloud_state?: 'active' | 'unknown' | 'query_timeout' | 'closed' | 'timeout' | ''
  frames: number
  fps: number
  elapsed: number
  width: number
  height: number
}
declare global {
  interface Window {
    desktop?: {
      onBeforeClose(listener: () => Promise<void>): void
      onWindowState(listener: (state: { fullscreen: boolean; maximized: boolean }) => void): () => void
      action(name: 'minimize' | 'maximize' | 'close' | 'fullscreen' | 'installCamera' | 'viduApiKeys' | 'xmaxApiKeys'): Promise<boolean>
    }
  }
}

export class ServiceError extends Error {}

export async function request<T>(path: string, method = 'GET', payload?: object, timeout = 10000): Promise<T> {
  const json = payload !== undefined && !(payload instanceof FormData)
  const response = await fetch('/api/' + path, {
    method, signal: AbortSignal.timeout(timeout), cache: 'no-store', redirect: 'error',
    headers: json ? { 'Content-Type': 'application/json' } : {},
    body: json ? JSON.stringify(payload) : payload as FormData | undefined
  })
  if (!response.ok) {
    const content = await response.json().catch(() => null)
    throw new ServiceError(typeof content?.detail === 'string'
      ? content.detail
      : '请求失败，请检查设置后重试。')
  }
  return response.status === 204 ? (undefined as T) : response.json()
}

export function errorMessage(error: unknown) {
  return error instanceof ServiceError ? error.message : '本地服务未响应，请稍后重试。'
}
