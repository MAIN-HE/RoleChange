<script setup lang="ts">
import { reactive } from 'vue'
import { AudioLines, Check, ImageOff } from 'lucide-vue-next'
import { avatarPresets, matchesPreset } from '../avatarPresets'
import { useStudio } from '../store'

defineProps<{ dialog?: boolean }>()
const app = useStudio()
const failed = reactive(new Set<string>())
</script>

<template>
  <div class="avatar-gallery" :class="{ embedded: !dialog }">
    <h3 v-if="!dialog">选择数字人</h3>
    <p>点击角色即可应用形象、音色、人设和开场白</p>
    <div class="portrait-grid" role="group" aria-label="内置数字人">
      <button v-for="role in avatarPresets" :key="role.id"
        :data-testid="(dialog ? 'avatar-option-' : 'avatar-card-') + role.id"
        :disabled="app.locked || app.refreshing || failed.has(role.id)"
        :aria-pressed="matchesPreset(app.settings, role)"
        :aria-label="'使用' + role.name + '，' + role.role + '，音色' + role.voiceLabel"
        @click="app.applyAvatar(role)">
        <span class="portrait">
          <span class="no-image" v-if="failed.has(role.id)"><ImageOff />图片不可用</span>
          <img v-else :src="role.image.url" alt="" draggable="false" @error="failed.add(role.id)" />
          <span class="chosen" v-if="matchesPreset(app.settings, role)"><Check /></span>
          <strong>{{ role.name }}</strong>
        </span>
        <span class="role-info">{{ role.role }}
          <small><AudioLines />{{ role.voiceLabel }}</small>
        </span>
      </button>
    </div>
    <p class="gallery-foot" v-if="!dialog" aria-live="polite">
      <template v-if="app.portrait">
        <span>{{ app.portrait.name }}</span>{{ matchesPreset(app.settings, app.portrait) ? '已选用' : ' · 已自定义' }}
        <i />可在「引擎配置」中调整音色和开场白
      </template>
      <template v-else>也可以在左侧上传自己的角色图</template>
    </p>
  </div>
</template>

<style scoped>
.avatar-gallery { text-align: center; container-type: inline-size }
.embedded { width: min(91%, 1000px, 165cqh); min-width: min(92%, 488px) }
.avatar-gallery h3 { font-size: clamp(20px, 3cqw, 28px); font-weight: 600; letter-spacing: .055em; margin-bottom: 5px }
.avatar-gallery p { color: #a6b3bc; font-size: clamp(12px, 1.7cqw, 14px) }
.portrait-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: clamp(9px, 1.8cqw, 20px);
  margin-top: clamp(14px, 2.9cqw, 30px);
}
.portrait-grid button {
  display: block;
  text-align: left;
  overflow: hidden;
  border-radius: clamp(10px, 1.6cqw, 16px);
  border: 1px solid #394248;
  background: #1b2025;
  position: relative;
}
.portrait-grid button:hover:enabled { border-color: #97cabb; transform: translateY(-3px) }
.portrait-grid button[aria-pressed=true] { border-color: var(--mint); background: #19332f; box-shadow: 0 0 0 1px var(--mint) }
.portrait { display: block; position: relative; aspect-ratio: 3 / 4; overflow: hidden }
.portrait img { width: 100%; height: 100%; display: block; object-fit: cover }
.no-image { display: grid; height: 100%; place-content: center; justify-items: center; gap: 8px; font-size: 12px }
.portrait::after { content: ''; position: absolute; inset: 51% 0 0; background: linear-gradient(transparent, #070c12c9) }
.portrait strong {
  position: absolute;
  inset: auto auto 5% 9%;
  color: white;
  z-index: 1;
  font-weight: 600;
  letter-spacing: .06em;
  font-size: clamp(18px, 2.65cqw, 26px);
}
.chosen { position: absolute; right: 7%; top: 5%; padding: 4px; background: var(--mint); color: #0a3429; border-radius: 50%; box-shadow: 0 2px 9px #0003 }
.chosen svg { display: block; width: 15px; height: 15px; stroke-width: 3 }
.role-info { display: block; padding: 7% 9%; font-weight: 550; font-size: clamp(13px, 1.85cqw, 16px) }
.role-info small { display: flex; align-items: center; gap: 6px; margin-top: 4px; color: #acb7c1; font-size: clamp(11px, 1.5cqw, 13px); font-weight: 400 }
.role-info svg { width: 14px; height: 14px; color: var(--mint) }
.gallery-foot { display: flex; align-items: center; justify-content: center; margin-top: clamp(16px, 3cqw, 30px) }
.gallery-foot span { color: var(--mint); margin-right: 5px }
.gallery-foot i { height: 12px; margin-inline: 12px; border-left: 1px solid var(--border) }
</style>
