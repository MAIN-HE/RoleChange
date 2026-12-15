// Run after building the UI with: node frontend/tests/guide-shots.mjs
// Capture only the named UI regions. All requests are served from the build or
// from in-memory fixtures. No desktop app, backend, user profile or devices.
import assert from 'node:assert/strict'
import { copyFile, mkdir, readFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const ui = dirname(dirname(fileURLToPath(import.meta.url)))
const server = join(ui, '../server')
const work = join(ui, '../build/tests/guide-shots')
const guide = join(ui, 'public/guide')
await mkdir(work, { recursive: true })
process.env.TEMP = process.env.TMP = work

const portraits = JSON.parse(await readFile(join(server, 'avatar_presets.json'), 'utf8'))
const reference = portraits.find(item => item.id === 'zhiwei')
const asset = { id: reference.sha256, name: reference.name, url: '/api/assets/' + reference.sha256,
  width: reference.width, height: reference.height, size: reference.size }
const settings = {
  mode: 'edit', drafts: {}, provider: 'vidu', preview: true,
  camera: '', camera_name: '', image_id: '', prompt: '', prompt_mode: 'supplement',
  avatar_voice: 'Serena', avatar_greeting: '', output: '', resolution: '720p', inactive_resolution: '720p',
  xmax_model: 'x2.2', xmax_adaptive: true, xmax_uplink: 1, xmax_downlink: 1
}
const status = { mode: 'edit', state: 'idle', provider: 'vidu', error: '', uncertain: false,
  camera: '', output: '', frames: 0, fps: 0, elapsed: 0, width: 0, height: 0 }
const devices = { cameras: [{ id: 'usb', name: 'USB Camera' }], outputs: [], error: '' }
const config = { configured: false, region: 'cn', media_ready: true, storage_available: true }
const base = 'http://127.0.0.1:48321/'
const browser = await chromium.launch({
  channel: process.env.ROLECHANGE_TEST_BROWSER || 'chrome',
  args: ['--disable-background-networking', '--disable-component-update', '--host-resolver-rules=MAP * ~NOTFOUND']
})
try {
  const page = await browser.newPage({ viewport: { width: 1380, height: 848 },
    deviceScaleFactor: 2, locale: 'zh-CN', serviceWorkers: 'block' })
  page.setDefaultTimeout(5500)
  const issues = []
  page.on('pageerror', error => issues.push(error.name))
  await page.addInitScript(() => {
    window.desktop = {
      onWindowState() { return () => {} },
      onBeforeClose() {},
      async action() { throw new Error('Desktop actions are disabled') }
    }
  })
  await page.context().route('**/*', async route => {
    const request = route.request()
    const path = request.url().startsWith(base) ? request.url().slice(base.length) : null
    if (path === 'api/settings' && request.method() === 'PUT') {
      const next = request.postDataJSON()
      assert.ok(!('api_key' in next || 'microphone_consent' in next))
      Object.assign(settings, next)
      return route.fulfill({ json: settings })
    }
    if (request.method() === 'GET' && path !== null) {
      if (!path || path === 'logo.svg' || /^assets\/[\w.-]+\.(js|css)$/.test(path)) {
        return route.fulfill({ path: join(ui, 'dist', path || 'index.html') })
      }
      const role = portraits.find(item => path === 'api/assets/' + item.sha256)
      if (role) return route.fulfill({ path: join(server, 'portraits', role.id + '.png') })
      switch (path) {
        case 'api/settings': return route.fulfill({ json: settings })
        case 'api/devices': return route.fulfill({ json: devices })
        case 'api/status': return route.fulfill({ json: status })
        case 'api/assets/selected': return route.fulfill({ json: settings.image_id ? [asset] : [] })
        case 'api/vidu/config': return route.fulfill({ json: config })
        case 'api/xmax/config': return route.fulfill({ json: { ...config, model: 'x2.2',
          models: ['x2.2', 'x2.2-flash'], manual_quality: true, adaptive_quality: true } })
      }
    }
    issues.push('Blocked unexpected request')
    return route.abort()
  })

  const byId = name => page.getByTestId(name)
  const click = name => byId(name).click()
  const dialog = page.locator('.el-dialog.engine-settings')
  const video = dialog.locator('.video-settings')
  const dismiss = async () => {
    await click('cancel-settings')
    await dialog.waitFor({ state: 'hidden' })
  }
  const shots = []
  const shot = async (name, region, padding = 0) => {
    await page.mouse.move(0, 0)
    await region.waitFor()
    await region.evaluate(async node => {
      await document.fonts.ready
      await Promise.all([...node.querySelectorAll('img')].map(img => img.decode()))
      await Promise.all(document.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity)
        .map(animation => animation.finished.catch(() => {})))
    })
    assert.equal(await page.locator('.field-error:visible, .no-image:visible, .spin:visible, [data-testid=author-qr]').count(), 0)
    assert.ok(await region.evaluate(node =>
      [node, ...node.querySelectorAll('.fields, .settings-content, textarea')].every(el =>
        el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1)))
    const file = name + '.png'
    // Leave some of the original surrounding panel visible. The right settings
    // column stretches to the height of the left one, so stop at its last note.
    const clip = await region.evaluate((node, margin) => {
      const box = node.getBoundingClientRect()
      const video = node.matches('.video-settings')
      const bottom = video ? node.lastElementChild.getBoundingClientRect().bottom : box.bottom
      const inset = video ? 0 : margin
      const x = Math.round(box.left - inset)
      const y = Math.round(box.top - margin)
      return { x, y, width: Math.round(box.right + inset) - x, height: Math.round(bottom + margin) - y }
    }, padding)
    const png = await page.screenshot({ clip, path: join(work, file), animations: 'disabled', caret: 'hide' })
    console.log(file, png.readUInt32BE(16), png.readUInt32BE(20))
    shots.push(file)
  }

  await page.goto(base)
  await page.locator('.connected').waitFor()
  await shot('engines', page.locator('.engine-section'), 14)
  await click('settings')
  await byId('get-api-key').waitFor()
  await byId('install-camera').waitFor()
  await byId('save-settings').waitFor()
  assert.equal(await byId('api-key').inputValue(), '')
  await shot('config', dialog)
  devices.outputs.push('RoleChange Camera')
  await click('refresh-output')
  await byId('output-device').getByText('RoleChange Camera', { exact: true }).waitFor()
  assert.equal(await byId('install-camera').count(), 0)
  await shot('output', video, 16)
  await dismiss()

  config.configured = true
  Object.assign(settings, { camera: 'usb', camera_name: 'USB Camera', output: devices.outputs[0], image_id: asset.id })
  await page.reload()
  await page.locator('.connected').waitFor()
  await click('preset-standard')
  await page.locator('.image-view img').waitFor()
  await byId('start').waitFor()
  await shot('vidu', page.locator('.sources'))
  await click('mode-avatar')
  await click('avatar-card-xiaoman')
  await page.locator('.avatar-gallery .chosen').waitFor()
  assert.equal(await page.locator('.avatar-gallery img').count(), 4)
  await shot('avatar', page.locator('.avatar-gallery'), 16)
  await click('settings')
  await byId('avatar-voice').getByText('苏瑶 Serena', { exact: true }).waitFor()
  assert.ok(await byId('avatar-greeting').inputValue())
  await shot('voice', video, 16)
  await dismiss()
  await click('engine-xmax')
  await byId('xmax-edit').waitFor()
  await click('settings')
  await byId('xmax-standard').waitFor()
  assert.equal(await byId('xmax-adaptive').getAttribute('aria-checked'), 'true')
  await shot('xmax', video, 16)
  await click('xmax-adaptive')
  await click('xmax-uplink-2')
  await click('xmax-downlink-3')
  await shot('manual', video, 16)
  await dismiss()
  await click('engine-local')
  await byId('local-audio').waitFor()
  await shot('local', page.locator('.fields.local-fields'))

  assert.deepEqual(issues, [])
  await mkdir(guide, { recursive: true })
  await Promise.all(shots.map(file => copyFile(join(work, file), join(guide, file))))
} finally {
  await browser.close()
}
