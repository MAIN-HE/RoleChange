import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { thirdPartyNotices } from './scripts/notices.mjs'

export default defineConfig({
  plugins: [vue(), thirdPartyNotices()],
  base: './',
  build: { target: 'es2022', modulePreload: { polyfill: false } }
})
