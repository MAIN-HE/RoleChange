<script setup lang="ts">
import { Cpu } from 'lucide-vue-next'
</script>

<template>
  <section class="monitor local-preview">
    <div class="monitor-bar">
      <h1><Cpu />本地模型</h1>
      <span role="status" class="badge bad"><i />未授权</span>
    </div>
    <div class="stage empty">
      <div class="brackets" aria-hidden="true"><i /><i /><i /><i /></div>
      <div class="message">
        <svg viewBox="0 0 320 150" class="local-chip" fill="none" aria-hidden="true">
          <defs>
            <linearGradient id="wire" x1="0" y1="0" x2="1" y2="0">
              <stop stop-color="#5ee6c3" stop-opacity="0" /><stop offset="1" stop-color="#5ee6c3" />
            </linearGradient>
            <linearGradient id="surface" x1="0" y1="0" x2="0" y2="1">
              <stop stop-color="#21443e" /><stop offset="1" stop-color="#122722" />
            </linearGradient>
          </defs>
          <g v-for="side in [1,-1]" :key="side" :transform="side === -1 ? 'translate(320) scale(-1 1)' : ''">
            <path stroke="url(#wire)" stroke-width="1.3"
              d="M0 75H112 M38 34H69L94 59H112 M24 107H67L83 91H112 M67 15H87L105 43H112 M62 134H85L105 107H112" />
            <g fill="#6ce4c1"><circle cx="69" cy="34" r="2.5"/><circle cx="67" cy="107" r="2.5"/><circle cx="88" cy="75" r="2.5"/></g>
          </g>
          <rect x="112" y="27" width="96" height="96" rx="22" stroke="#61bdac" fill="url(#surface)" />
          <rect x="119" y="34" width="82" height="82" rx="16" stroke="#61bdac" opacity=".4" />
          <g stroke="#76efd0" stroke-width="2.5" stroke-linecap="round">
            <path d="M151 72V65a9 9 0 0 1 18 0V72" />
            <rect x="144" y="72" width="32" height="22" rx="5" />
            <path d="M160 81v5" /><circle cx="160" cy="81" r="1.5" />
          </g>
        </svg>
        <h3>本地模型配置预览</h3>
        <p>当前配置为只读，授权前无法开播。</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.local-preview { padding-bottom: var(--pad) }
.local-chip { width: min(70cqw, 66cqh, 360px); margin-bottom: 10px }
</style>
