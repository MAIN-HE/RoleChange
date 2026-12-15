<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ElDialog } from 'element-plus'
import { ArrowLeft, ArrowRight, BookOpen, Check, Info, X, ZoomIn, ZoomOut } from 'lucide-vue-next'
import { guidePages as pages } from '../guide'

defineProps<{ active: boolean }>()
const open = defineModel<boolean>({ required: true })
const index = ref(0)
const imageIndex = ref(0)
const zoomed = ref(false)
const reading = ref<HTMLElement>()
const picture = ref<HTMLButtonElement>()
const enlarged = ref<HTMLButtonElement>()
const chapter = computed(() => pages[index.value])
const shot = computed(() => chapter.value.shots[imageIndex.value])
const image = computed(() => '/guide/' + shot.value[0] + '.png')

function select(page: number) {
  imageIndex.value = 0
  index.value = page
  zoomed.value = false
  reading.value?.scrollTo(0, 0)
}
async function zoom(on: boolean) {
  zoomed.value = on
  await nextTick()
  const target = on ? enlarged : picture
  target.value?.focus({ preventScroll: true })
}
function dismiss(done: () => void) {
  if (zoomed.value) void zoom(false)
  else done()
}
</script>

<template>
  <ElDialog v-model="open" class="guide-dialog" width="min(1060px, 95vw)" title="使用教程" align-center
    append-to-body destroy-on-close :show-close="false" :before-close="dismiss" @open="select(0)">
    <template #header>
      <div class="guide-head">
        <BookOpen aria-hidden="true" /><strong>使用教程</strong>
        <span v-if="active" class="warning">会话仍在进行，查看教程不会暂停计费</span>
        <button type="button" class="icon-button" data-testid="guide-close" aria-label="关闭教程"
          @click="open = false"><X /></button>
      </div>
    </template>
    <div class="guide-body" data-testid="guide">
      <div class="guide-layout" v-show="!zoomed">
        <nav aria-label="教程目录">
          <button v-for="(item, i) in pages" :key="item.id" :data-testid="'guide-nav-' + item.id"
            :aria-current="index === i ? 'page' : undefined" @click="select(i)">
            <component :is="item.icon" aria-hidden="true" />{{ item.label }}
          </button>
        </nav>
        <div class="guide-detail">
          <article ref="reading">
            <h2 aria-live="polite">{{ chapter.title }}</h2>
            <p class="intro">{{ chapter.intro }}</p>
            <div class="lesson">
              <ol>
                <li v-for="([title, detail], i) in chapter.steps" :key="title">
                  <span aria-hidden="true">{{ i + 1 }}</span>
                  <div><h3>{{ title }}</h3><p>{{ detail }}</p></div>
                </li>
              </ol>
              <figure>
                <div class="pictures" v-if="chapter.shots.length > 1" role="group" aria-label="选择截图">
                  <button v-for="([id, label], i) in chapter.shots" :key="id" :aria-pressed="imageIndex === i"
                    :data-testid="'guide-shot-' + i" @click="imageIndex = i">{{ label }}</button>
                </div>
                <button ref="picture" class="picture" data-testid="guide-shot" @click="zoom(true)"
                  :aria-label="'放大截图，' + shot[2]">
                  <img :key="image" :src="image" :alt="shot[2]" draggable="false" />
                </button>
                <figcaption><ZoomIn />点击截图放大</figcaption>
              </figure>
            </div>
            <p class="lesson-note"><Info aria-hidden="true" />{{ chapter.note }}</p>
          </article>
          <footer>
            <button class="back" data-testid="guide-prev" :disabled="index === 0" @click="select(index - 1)">
              <ArrowLeft />上一步
            </button>
            <span>{{ index + 1 }} / {{ pages.length }}</span>
            <button v-if="index < pages.length - 1" class="btn primary" data-testid="guide-next"
              @click="select(index + 1)">下一步<ArrowRight /></button>
            <button v-else class="btn primary" data-testid="guide-next" @click="open = false">
              完成<Check />
            </button>
          </footer>
        </div>
      </div>
      <button v-if="zoomed" ref="enlarged" data-testid="guide-zoom" class="zoom" aria-label="返回教程"
        @click="zoom(false)">
        <img :src="image" :alt="shot[2]" draggable="false" />
        <span><ZoomOut />点击图片或按 Esc 返回</span>
      </button>
    </div>
  </ElDialog>
</template>

<style>
.el-dialog.guide-dialog {
  --el-dialog-padding-primary: 0;
  --el-dialog-border-radius: 16px;
  --guide-pad: clamp(18px, 2.1vw, 30px);
  display: flex;
  flex-direction: column;
  height: min(660px, 100dvh - 94px);
  border: 1px solid #394048;
  overflow: hidden;
  background: #191d21;
  box-shadow: 0 25px 90px #0008;
}
.guide-dialog .el-dialog__header { padding: 0; flex: none }
.guide-dialog .el-dialog__body { min-height: 0; flex: 1; color: var(--fg) }
</style>
<style scoped>
.guide-head {
  padding: 0 13px 0 24px;
  height: 59px;
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 17px;
  border-bottom: 1px solid var(--line);
}
.guide-head > svg { width: 20px; height: 20px; color: var(--mint) }
.guide-head span { font-size: 12px; margin-left: 10px }
.guide-head button { margin-left: auto }
.guide-body, .guide-layout { height: 100% }
.guide-layout { display: grid; grid-template-columns: clamp(164px, 17vw, 196px) minmax(0, 1fr) }
nav {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 19px 12px;
  background: #15181c;
  border-right: 1px solid var(--line);
  overflow-y: auto;
}
nav button {
  justify-content: flex-start;
  color: #b7c0c9;
  height: 42px;
  flex: none;
  padding: 0 12px;
  gap: 10px;
  font-size: 13px;
  border-radius: 8px;
}
nav button:nth-child(3), nav button:nth-child(6) { margin-top: 12px }
nav button:hover, .back:hover:enabled { background: #ffffff09; color: var(--fg) }
nav button[aria-current] { background: #203732; color: var(--mint); font-weight: 600 }
.guide-detail { display: flex; flex-direction: column; min-height: 0; min-width: 0 }
article { padding: 24px var(--guide-pad) 18px; overflow-y: auto; flex: 1; display: flex; flex-direction: column }
h2 { font-size: 22px; letter-spacing: .02em; line-height: 1.45 }
p { color: #bcc5cf; font-size: 14px; line-height: 1.7 }
.intro { margin-top: 7px }
.lesson {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: var(--guide-pad);
  flex: 1 0 auto;
  align-items: center;
  margin-block: 20px;
}
ol { margin: 0; padding: 0; list-style: none; display: grid; gap: clamp(15px, 2.5vh, 26px) }
li { display: flex; align-items: start; gap: 12px }
li > span {
  flex: none; width: 23px; height: 23px; display: grid; place-items: center;
  font-size: 13px; font-weight: 600; color: var(--mint); background: #5ee6c317; border-radius: 50%;
}
h3 { font-size: 15px; line-height: 23px; margin-bottom: 4px; font-weight: 600 }
figure { min-width: 0; margin: 0; display: grid; justify-items: center; gap: 10px }
.pictures { display: inline-flex; gap: 3px; padding: 3px; background: #101317; border-radius: 8px }
.pictures button { padding: 4px 13px; font-size: 12px; line-height: 1.55; border-radius: 6px; color: var(--muted) }
.pictures button[aria-pressed=true] { background: #2c3838; color: var(--mint) }
.picture {
  border-radius: 10px; border: 1px solid #384047; overflow: hidden;
  background: #14171a; cursor: zoom-in; max-width: 100%; display: block;
}
.picture:hover { border-color: var(--mint) }
.picture img { display: block; width: auto; height: auto; max-width: 100%; max-height: min(326px, 36vh) }
.pictures + .picture img { max-height: min(275px, 31vh) }
figcaption, .zoom span { color: var(--muted); font-size: 12px; display: inline-flex; align-items: center; gap: 6px }
figcaption svg { height: 14px; width: 14px }
.lesson-note {
  display: flex; gap: 9px; align-items: flex-start; background: #22292d; border-radius: 8px;
  padding: 11px 14px; font-size: 13px; color: #c7d3da;
}
.lesson-note svg { color: var(--mint); margin-top: 2px }
footer {
  display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 12px;
  flex: none; border-top: 1px solid var(--line); padding: 13px var(--guide-pad);
}
footer span { font-size: 13px; color: var(--muted); font-variant-numeric: tabular-nums }
footer button { font-size: 13px; padding: 0 14px; height: 34px; border-radius: 7px; min-width: 94px }
.back { justify-self: start; color: #cbd4da }
footer .primary { justify-self: end }
.zoom {
  display: flex; flex-direction: column; cursor: zoom-out; width: 100%; height: 100%;
  background: #0e1013; padding: 15px; gap: 12px; outline-offset: -3px;
}
.zoom img { width: 100%; min-height: 0; flex: 1; object-fit: contain }
@media (max-height: 754px) {
  .guide-head { height: 50px }
  article { padding-block: 14px }
  h2 { font-size: 19px }
  p { font-size: 13px; line-height: 1.6 }
  .intro { margin-top: 4px }
  h3 { margin-bottom: 2px; font-size: 14px }
  .lesson { margin-block: 13px }
  ol { gap: 12px }
  .lesson-note { padding-block: 8px; font-size: 12px }
  footer { padding-block: 9px }
}
</style>
