import portraits from '../../server/avatar_presets.json'
import { voiceOptions, type AvatarVoice, type Settings } from './api'

export const avatarPresets = portraits.map(item => ({
  ...item,
  voice: item.voice as AvatarVoice,
  voiceLabel: voiceOptions.find(v => v.id === item.voice)!.label,
  image: {
    id: item.sha256, url: '/api/assets/' + item.sha256, name: item.name + ' · ' + item.role,
    width: item.width, height: item.height, size: item.size
  }
}))

export type AvatarPreset = typeof avatarPresets[number]
export type AvatarDraft = Pick<Settings, 'image_id' | 'prompt' | 'prompt_mode' | 'avatar_voice' | 'avatar_greeting'>

export function matchesPreset(draft: AvatarDraft, role: AvatarPreset) {
  return draft.image_id === role.sha256 && draft.prompt === role.persona &&
    draft.avatar_voice === role.voice && draft.avatar_greeting === role.greeting
}
