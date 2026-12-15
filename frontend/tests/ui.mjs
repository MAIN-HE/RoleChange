// Offline UI contract check against the built SPA. No camera permissions or external requests.
import assert from 'node:assert/strict'
import { readFile, mkdir } from 'node:fs/promises'
import { dirname, extname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const out = process.env.ROLECHANGE_UI_TEST_DIR || join(root, '../build/ui-tests')
const portraits = JSON.parse(await readFile(join(root, '../server/avatar_presets.json'), 'utf8'))
await mkdir(out, { recursive: true })
process.env.TEMP = process.env.TMP = out
const browser = await chromium.launch({
  channel: process.env.ROLECHANGE_TEST_BROWSER || 'chrome',
  args: ['--disable-background-networking', '--disable-component-update']
})
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 820 } })
  page.setDefaultTimeout(3500)
  const errors = []
  page.on('pageerror', err => errors.push(err.message))
  const base = 'http://127.0.0.1:48321/'
  const paths = []
  let disconnectStatus = false
  const models = { vidu: false, xmax: true }
  const regions = { vidu: 'cn', xmax: 'cn' }
  const currentXmax = {
    model: 'x2.2', adaptive_quality: true, media_ready: true,
    models: ['x2.2', 'x2.2-flash'], manual_quality: true
  }
  let xmax = currentXmax
  let cloudState = 'active'
  let recheckDelay
  let rejectCheck = false
  let failCreation = false
  const creationError = 'Vidu 数字人会话创建结果未确认，请先到服务商控制台核实。 没有可用的会话编号，无法自动核实。'
  let failSave = false
  const devices = { cameras: [{ id: 'isolated', name: '模拟摄像头' }], outputs: [], error: '' }
  const settings = {
    mode: 'edit', drafts: {}, inactive_resolution: '720p', avatar_greeting: '',
    provider: 'vidu', camera: '', camera_name: '', output: '', image_id: '', preview: true, resolution: '720p', prompt: '',
    xmax_model: 'x2.2', xmax_adaptive: true, xmax_uplink: 1, xmax_downlink: 1
  }
  const status = { mode: 'edit', state: 'idle', provider: 'vidu', camera: '', output: '', error: '', uncertain: false, frames: 0, fps: 0, elapsed: 0, width: 0, height: 0 }
  const starts = []
  let expectedEditPrompt
  let expectedPersona = '耐心的中文讲解员'
  let storedAsset = false
  const longError = '无法确认会话结束。\n' + '请检查网络和设备状态。'.repeat(60) + '\n请在服务商控制台核对仍在计费的会话。'
  const img = { id: 'test', name: 'isolated.png', url: '/api/assets/test', width: 1, height: 1, size: 67 }
  const bytes = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')
  await page.addInitScript(() => {
    window.keyPageRequests = []
    window.desktop = {
      onWindowState() { return () => {} },
      onBeforeClose(fn) { window.flush = fn },
      async action(cmd) {
        if (cmd === 'installCamera') throw new Error('Unexpected installation')
        if (cmd.endsWith('ApiKeys')) window.keyPageRequests.push(cmd)
        return true
      }
    }
  })
  await page.route('**/*', async route => {
    const r = route.request()
    const uri = r.url()
    if (!uri.startsWith(base)) {
      errors.push('Unexpected external request')
      return route.abort()
    }
    const path = uri.slice(base.length)
    if (!path.startsWith('api/')) {
      if (path.includes('..')) return route.abort()
      const filename = path || 'index.html'
      const type = { '.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.html': 'text/html', '.png': 'image/png' }[extname(filename)]
      return route.fulfill({ body: await readFile(join(root, 'dist', filename)), contentType: type })
    }
    paths.push(r.method() + ' ' + path)
    const role = portraits.find(item => path === 'api/assets/' + item.sha256)
    if (role) {
      assert.equal(r.method(), 'GET')
      return route.fulfill({ body: await readFile(join(root, '../server/portraits', role.id + '.png')), contentType: 'image/png' })
    }
    const body = () => r.postDataJSON()
    let json
    if (path.endsWith('/config')) {
      const model = path.split('/')[1]
      if (r.method() !== 'GET') models[model] = r.method() !== 'DELETE'
      json = { configured: models[model], region: regions[model], media_ready: true, storage_available: true }
      if (model === 'xmax') Object.assign(json, xmax)
    } else if (path === 'api/settings') {
      if (r.method() === 'PUT' && failSave) return route.fulfill({ status: 409, json: { detail: '无法保存设置' } })
      if (r.method() === 'PUT') {
        assert(!('microphone_consent' in body()))
        assert(!('api_key' in body() || 'region' in body() || 'interact_source' in body()))
        assert(!JSON.stringify(body()).includes('ui-fixture'))
        Object.assign(settings, body())
      }
      json = settings
    } else if (path === 'api/status') {
      if (disconnectStatus) return route.abort('connectionfailed')
      json = status
    }
    else if (path === 'api/devices') json = devices
    else if (path === 'api/assets/selected') {
      const attached = [settings, ...Object.values(settings.drafts)].some(draft => draft.image_id === img.id)
      json = storedAsset && attached ? [img] : []
    }
    else if (path === 'api/assets' && r.method() === 'POST') {
      storedAsset = true
      json = img
    }
    else if (path === 'api/assets/test' || path === 'api/preview') {
      if (path === 'api/preview' && paths.filter(p => p === 'GET api/preview').length === 1) {
        return route.fulfill({ status: 204 })
      }
      assert.equal(r.method(), 'GET')
      return route.fulfill({ body: bytes, contentType: 'image/png' })
    } else if (path === 'api/start') {
      starts.push(body().mode)
      if (body().mode === 'edit') {
        assert.equal(body().prompt_mode, 'full')
        assert.equal(body().prompt, expectedEditPrompt)
      } else {
        assert.equal(body().prompt_mode, 'supplement')
        assert.ok(body().prompt === expectedPersona, 'Avatar request must use the active persona verbatim')
        assert.equal(body().avatar_voice, 'Liora Mira')
      }
      assert.equal(body().provider, body().mode === 'avatar' ? 'vidu' : 'xmax')
      assert.equal(body().resolution, body().mode === 'edit' ? '1080p' : '720p')
      assert.equal(body().microphone_consent, body().mode === 'avatar' ? true : undefined)
      assert.equal(body().xmax_model, 'x2.2-flash')
      assert.equal(body().xmax_adaptive, false)
      assert.equal(body().xmax_uplink, 3)
      assert.equal(body().xmax_downlink, 5)
      assert.deepEqual(xmax, currentXmax)
      assert.equal(body().consent, true)
      assert.equal(body().camera, 'isolated')
      assert.equal(body().image_id, 'test')
      json = Object.assign(status, {
        mode: body().mode, state: 'starting', provider: body().provider, xmax_model: body().xmax_model,
        frames: 0, width: 0, height: 0, error: '', uncertain: false, can_recheck: false, cloud_state: '',
        output: body().output, camera: body().mode === 'avatar' ? '' : body().camera_name,
        stage: body().mode === 'avatar' ? '正在创建数字人会话' : '正在上传参考图',
        progress: body().mode === 'avatar' ? -1 : 0, stage_elapsed: 0
      })
      if (failCreation) Object.assign(status, { state: 'error', stage: '', uncertain: true, error: creationError, cloud_state: 'unknown' })
    } else if (path === 'api/stop') {
      json = Object.assign(status, status.mode === 'edit'
        ? { state: 'error', uncertain: true, error: longError, can_recheck: true, cloud_state: cloudState }
        : { state: 'stopped', uncertain: false, error: '', can_recheck: false, cloud_state: 'closed' })
    } else if (path === 'api/recheck') {
      assert.equal(r.method(), 'POST')
      assert.equal(r.postData(), null)
      assert.equal(status.uncertain, true)
      assert.equal(status.can_recheck, true)
      if (recheckDelay) await recheckDelay
      if (rejectCheck) return route.fulfill({ status: 409, json: { detail: '未能核对本次会话，请稍后重试。' } })
      json = Object.assign(status, cloudState === 'closed'
        ? { state: 'stopped', uncertain: false, error: '', can_recheck: false, cloud_state: 'closed' }
        : { uncertain: true, cloud_state: cloudState })
    } else if (path === 'api/acknowledge') {
      assert.equal(body().confirmed, true)
      json = Object.assign(status, { state: 'stopped', uncertain: false, error: '', can_recheck: false, cloud_state: '' })
    } else {
      errors.push(path)
      return route.abort()
    }
    return route.fulfill({ json })
  })
  const byId = id => page.getByTestId(id)
  const click = id => byId(id).click()
  const button = name => page.getByRole('button', { name, exact: true })
  const dialog = page.getByRole('dialog')
  const checkKeyPage = async provider => {
    const link = byId('get-api-key')
    assert.equal(await link.getAttribute('href'), provider === 'vidu'
      ? 'https://platform.vidu.cn/api-keys' : 'https://platform.xmaxai.com/api-keys')
    assert.equal((await link.innerText()).trim(), '获取 API Key')
    assert(await link.evaluate(node => node.getBoundingClientRect().top >=
      document.querySelector('#api-key').getBoundingClientRect().bottom))
    await link.click()
    assert.equal(await page.evaluate(() => window.keyPageRequests.at(-1)), provider + 'ApiKeys')
    assert(await dialog.isVisible())
  }
  const dismiss = async () => {
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
  }
  const shot = async name => page.screenshot({ path: join(out, name + '.png'), animations: 'disabled' })
  const selectMode = async mode => {
    await click('mode-' + mode)
    await page.waitForFunction(mode => {
      const btn = document.querySelector('[data-testid=mode-' + mode + ']')
      return !btn.disabled && btn.getAttribute('aria-pressed') === 'true'
    }, mode)
    assert.equal(settings.mode, mode)
    assert(!(mode in settings.drafts))
  }
  const chooseEngine = async id => {
    await click('engine-' + id)
    await page.waitForFunction(id => {
      const btn = document.querySelector('[data-testid=engine-' + id + ']')
      return !btn.disabled && btn.getAttribute('aria-pressed') === 'true'
    }, id)
    assert.equal(settings.provider, id)
    assert.equal(settings.mode, 'edit')
  }
  await page.goto(base)
  await page.locator('.connected').waitFor()
  assert.equal(await byId('mode-edit').getAttribute('aria-pressed'), 'true')
  assert.equal(await page.locator('.title-bar [data-testid=settings], .title-bar [data-testid=configure], .title-bar .mode-tabs').count(), 0)
  assert.equal(await page.locator('.engine-section [data-testid=settings]').count(), 1)
  assert.equal(await byId('mode-interact').count(), 0)
  assert.equal(await byId('mode-avatar').innerText(), '实时互动')
  assert.equal(await byId('persona-all').count(), 0)
  assert.equal(await byId('engine-local').locator('small').innerText(), '本地算力')
  assert.equal(await byId('engine-local').getAttribute('title'), '本地部署 · 本地算力')
  const guide = byId('guide')
  const chapters = [
    ['start', ['engines', 'setup']], ['config', ['config', 'output']], ['vidu', ['vidu']],
    ['avatar', ['avatar', 'voice']], ['xmax', ['xmax', 'manual']], ['output', ['output']], ['local', ['local']]
  ]
  async function checkGuide(width, height) {
    await page.setViewportSize({ width, height })
    const before = JSON.stringify(settings)
    const offset = paths.length
    await click('guide-open')
    await guide.waitFor()
    assert(await byId('guide-prev').isDisabled())
    for (const [id, images] of chapters) {
      assert.equal(await byId('guide-nav-' + id).getAttribute('aria-current'), 'page')
      for (const [i, file] of images.entries()) {
        if (i) await click('guide-shot-' + i)
        const img = byId('guide-shot').locator('img')
        await img.evaluate(el => el.decode())
        assert.equal(await img.getAttribute('src'), '/guide/' + file + '.png')
        const clipped = await guide.evaluate(root => {
          const article = root.querySelector('article')
          const failed = [...root.querySelectorAll('article,nav,figure,button,li,img,footer')].filter(el =>
            el.scrollWidth > el.clientWidth + 1 || (el !== article && el.scrollHeight > el.clientHeight + 1))
          return failed.map(el => el.dataset.testid || el.tagName)
        })
        assert.deepEqual(clipped, [], 'Clipped guide controls on ' + file)
        if (!i) await shot('fixture-guide-' + id + '-' + width)
        if (i || id === 'local') {
          await click('guide-shot')
          await byId('guide-zoom').waitFor()
          assert.equal(await byId('guide-zoom').locator('img').getAttribute('src'), '/guide/' + file + '.png')
          if (id === 'local') await page.keyboard.press('Escape')
          else await click('guide-zoom')
          await byId('guide-zoom').waitFor({ state: 'hidden' })
          assert(await guide.isVisible())
        }
      }
      if (id === 'local') assert.match(await guide.locator('article').innerText(), /仅供预览/)
      await click('guide-next')
    }
    await guide.waitFor({ state: 'hidden' })
    assert(paths.slice(offset).every(item => item === 'GET api/status'))
    assert.ok(JSON.stringify(settings) === before)
    assert.equal(starts.length, 0)
  }
  await checkGuide(920, 640)
  await checkGuide(1280, 820)
  async function checkEngines(active) {
    const choices = page.locator('.engine-picker > button')
    assert.deepEqual(await choices.evaluateAll(nodes => nodes.map(el => el.dataset.testid)),
      ['engine-vidu', 'engine-xmax', 'engine-local'])
    assert.equal(await page.locator('.engine-picker [aria-pressed=true]').getAttribute('data-testid'), 'engine-' + active)
    assert(await choices.evaluateAll(nodes => nodes.every(el =>
      el.offsetTop === nodes[0].offsetTop && el.offsetHeight === nodes[0].offsetHeight &&
      Math.abs(el.offsetWidth - nodes[0].offsetWidth) <= 1 && el.scrollWidth <= el.clientWidth + 1)))
    assert.equal(await page.getByText(/素材库/).count(), 0)
    assert.equal(await byId('library').count(), 0)
  }
  for (const [width, height] of [[1280,820],[920,640],[1600,900],[1440,849],[1440,755],[1024,676],[965,696],[1100,720]]) {
    await page.setViewportSize({ width, height })
    await checkEngines('vidu')
    const geometry = await page.evaluate(() => {
      const box = s => document.querySelector(s).getBoundingClientRect()
      return {
        clipped: Array.from(document.querySelectorAll('.sources,.status-bar,.title-bar,.mode-tabs,.monitor-bar,.fields'))
          .filter(node => node.scrollWidth > node.clientWidth + 1 || node.scrollHeight > node.clientHeight + 1)
          .map(node => node.className),
        previewWidth: box('.stage').width, promptHeight: box('textarea').height,
        startVisible: box('.cta').bottom <= box('.status-bar').top
      }
    })
    console.log(width, height, geometry)
    await shot('fixture-' + width)
    assert.deepEqual(geometry.clipped, [])
    assert(geometry.startVisible && geometry.promptHeight > 42 && geometry.previewWidth > 500)
  }
  const prompt = byId('prompt')
  const examples = ['standard', 'outfit', 'face', 'natural', 'wardrobe', 'speech', 'motion', 'group']
  const samples = new Map()
  await prompt.fill('手写要求')
  await click('preset-all')
  await dialog.waitFor()
  await dismiss()
  assert.equal(await prompt.inputValue(), '手写要求')
  await page.setViewportSize({ width: 920, height: 640 })
  await page.evaluate(() => window.flush())
  const savedDraft = JSON.stringify(settings)
  const localRequests = paths.length
  await click('engine-local')
  await byId('local-form').waitFor()
  await checkEngines('local')
  await click('guide-open')
  await click('guide-nav-local')
  await dismiss()
  assert(await byId('local-form').isVisible())
  assert.equal(await byId('author-qr').count(), 0)
  assert.equal(await byId('start').count(), 0)
  assert.equal(await byId('local-form').locator('input,select,textarea').count(), 0)
  const localButtons = await byId('local-form').locator('button').all()
  assert.equal(localButtons.length, 13)
  assert(await page.locator('.local-fields').evaluate(el =>
    el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1))
  await shot('fixture-local')
  assert.equal(await byId('local-qr').count(), 0)
  assert.equal(await byId('local-settings').count(), 0)
  for (const entry of localButtons) {
    assert(await entry.isDisabled())
    await entry.click({ force: true })
    assert.equal(await dialog.count(), 0)
  }
  await click('local-contact')
  const qr = byId('author-qr')
  await qr.waitFor()
  await qr.evaluate(img => img.decode())
  assert(await qr.evaluate(img => img.naturalWidth === 762 && img.naturalHeight === 699 &&
    img.getBoundingClientRect().bottom <= innerHeight))
  await shot('fixture-wechat')
  await click('local-close')
  await dialog.waitFor({ state: 'hidden' })
  assert(paths.slice(localRequests).every(path => path === 'GET api/status'))
  await click('engine-vidu')
  assert(JSON.stringify(settings) === savedDraft)
  assert.equal(await prompt.inputValue(), '手写要求')
  for (const id of examples) {
    await click('preset-all')
    await dialog.waitFor()
    const card = byId('example-' + id)
    const text = await card.locator('span').innerText()
    assert.equal(text.split('参考图').length, 2)
    if (id === 'standard') {
      assert.equal(await dialog.locator('.preset-list button[aria-pressed=false]').count(), examples.length)
      await shot('fixture-preset-list')
    }
    await card.click()
    await dialog.waitFor({ state: 'hidden' })
    assert.equal(await prompt.inputValue(), text)
    assert(await prompt.evaluate(el => el.scrollHeight <= el.clientHeight + 1), id + ' clipped in the minimum window')
    assert.equal(settings.prompt_mode, 'full')
    assert.equal(settings.prompt, text)
    assert.equal(await byId('prompt-kind').innerText(), '完整提示词')
    samples.set(id, text)
    if (id === 'outfit') await shot('fixture-preset-compact')
    await click('preset-undo')
    assert.equal(await prompt.inputValue(), '手写要求')
    assert.equal(await byId('prompt-kind').innerText(), '补充要求')
  }
  assert.equal(new Set(samples.values()).size, examples.length)
  await click('preset-standard')
  await click('preset-natural')
  await click('preset-natural')
  assert.equal(await prompt.inputValue(), samples.get('natural'))
  await click('preset-undo')
  assert.equal(await prompt.inputValue(), samples.get('standard'))
  await click('preset-reset')
  assert.equal(await prompt.inputValue(), '')
  await click('preset-undo')
  assert.equal(await prompt.inputValue(), samples.get('standard'))
  await click('preset-undo')
  assert.equal(await prompt.inputValue(), '手写要求')
  await prompt.fill('')
  await page.evaluate(() => window.flush())
  assert.equal(settings.prompt_mode, 'supplement')
  assert.equal(starts.length, 0)
  await page.setViewportSize({ width: 1100, height: 720 })
  await click('start')
  await dialog.waitFor()
  await shot('fixture-config')
  await checkKeyPage('vidu')
  assert.equal(await byId('avatar-voice').count(), 0)
  await byId('api-key').fill('uk-wrong-provider')
  await click('save-settings')
  await dialog.getByRole('alert').waitFor()
  assert(!paths.includes('PUT api/vidu/config'))
  await byId('api-key').fill('vda_ui-fixture')
  await click('save-settings')
  await dialog.waitFor({ state: 'hidden' })
  await click('settings')
  assert.equal(await byId('api-key').inputValue(), '')
  assert.equal(paths.filter(p => p === 'PUT api/vidu/config').length, 1)
  await byId('api-key').fill('vda_ui-fixture-cancel')
  await click('cancel-settings')
  await dialog.waitFor({ state: 'hidden' })
  assert.equal(paths.filter(p => p === 'PUT api/vidu/config').length, 1)
  await click('settings')
  assert.equal(await byId('api-key').inputValue(), '')
  await click('delete-key')
  assert(!paths.includes('DELETE api/vidu/config'))
  await click('confirm-delete-key')
  await dialog.getByText('密钥未配置').waitFor()
  assert.equal(paths.filter(p => p === 'DELETE api/vidu/config').length, 1)
  assert(models.xmax)
  await byId('api-key').fill('vda_ui-fixture')
  await click('save-settings')
  await dialog.waitFor({ state: 'hidden' })
  await click('settings')
  await dismiss()
  await button('安装虚拟摄像头').click()
  assert.equal(await dialog.getByText(/自适应画质/).count(), 0)
  assert(await dialog.getByRole('combobox', { name: '请求分辨率' }).isEnabled())
  await click('install-camera')
  await button('确认安装').waitFor()
  await dismiss()
  disconnectStatus = true
  await page.getByText('本地服务断开').waitFor()
  assert(await byId('start').isDisabled())
  disconnectStatus = false
  await page.locator('.connected').waitFor()
  await chooseEngine('xmax')
  await checkEngines('xmax')
  assert.equal(await byId('engine-xmax').getAttribute('aria-label'), 'Xmax X2.2')
  assert.equal(await byId('mode-avatar').count(), 0)
  assert.equal(await byId('mode-interact').count(), 0)
  assert.equal(await byId('interact-reference').count(), 0)
  assert.match(await byId('xmax-edit').innerText(), /实时编辑/)
  assert(await byId('pick-camera').isVisible())
  await page.evaluate(() => window.flush())
  for (const stale of [{}, { ...currentXmax, models: ['x2.2-flash'] }, { ...currentXmax, manual_quality: false },
    { ...currentXmax, manual_quality: 'true' }, { ...currentXmax, media_ready: false }]) {
    xmax = stale
    await page.reload()
    await page.locator('.connected').waitFor()
    assert.equal(await byId('engine-xmax').getAttribute('aria-pressed'), 'true')
    assert(await byId('start').isDisabled())
    await click('settings')
    await dialog.getByText(/组件未就绪/).waitFor()

    await dismiss()
  }
  xmax = currentXmax
  await page.reload()
  await page.locator('.connected').waitFor()
  assert(await byId('start').isEnabled())
  await page.setViewportSize({ width: 920, height: 640 })
  await click('settings')
  const pressed = async id => assert.equal(await byId(id).getAttribute('aria-pressed'), 'true')
  assert.equal(await byId('api-key').inputValue(), '')
  assert.equal(await byId('avatar-greeting').count(), 0)
  await pressed('xmax-standard')
  await checkKeyPage('xmax')
  assert.equal(await byId('avatar-voice').count(), 0)
  await pressed('resolution-720p')
  assert.equal(await byId('xmax-adaptive').getAttribute('aria-checked'), 'true')
  assert.equal(await byId('xmax-uplink-1').count(), 0)
  await shot('fixture-xmax-output')
  await click('xmax-flash')
  await click('resolution-1080p')
  await click('xmax-adaptive')
  await pressed('xmax-uplink-1')
  await pressed('xmax-downlink-1')
  await click('xmax-uplink-3')
  await click('xmax-downlink-5')
  await shot('fixture-manual')
  assert(await page.locator('.xmax-settings .el-dialog__body').evaluate(node =>
    node.scrollWidth <= node.clientWidth + 1 && (node.scrollHeight <= node.clientHeight + 1 || getComputedStyle(node).overflowY === 'auto')))
  await click('save-settings')
  await dialog.waitFor({ state: 'hidden' })
  assert.equal(settings.xmax_model, 'x2.2-flash')
  assert.equal(settings.xmax_adaptive, false)
  assert.equal(settings.xmax_uplink, 3)
  assert.equal(settings.xmax_downlink, 5)
  assert.equal(settings.resolution, '1080p')
  xmax = { ...currentXmax, models: ['x2.2'] }
  await page.reload()
  await page.locator('.connected').waitFor()
  assert(await byId('start').isDisabled())
  await checkEngines('xmax')
  assert.equal(await byId('engine-xmax').getAttribute('aria-label'), 'Xmax X2.2 Flash')
  xmax = currentXmax
  await page.reload()
  await page.locator('.connected').waitFor()
  assert(await byId('start').isEnabled())
  await click('settings')
  await pressed('xmax-flash')
  await pressed('resolution-1080p')
  await pressed('xmax-uplink-3')
  await pressed('xmax-downlink-5')
  await click('xmax-standard')
  await click('xmax-adaptive')
  failSave = true
  await click('save-settings')
  await dialog.getByRole('alert').waitFor()
  failSave = false
  await dismiss()
  assert.equal(await byId('engine-xmax').getAttribute('aria-label'), 'Xmax X2.2 Flash')
  await chooseEngine('vidu')
  await page.evaluate(() => window.flush())
  assert.equal(settings.resolution, '720p')
  await chooseEngine('xmax')
  await page.evaluate(() => window.flush())
  assert.equal(settings.resolution, '1080p')
  await click('pick-camera')
  await page.getByRole('option', { name: '模拟摄像头' }).click()
  devices.cameras = []
  await click('refresh')
  await page.getByText('所选设备已断开', { exact: false }).waitFor()
  devices.cameras = [{ id: 'isolated', name: '模拟摄像头' }]
  devices.outputs = ['模拟虚拟摄像头']
  await click('refresh')
  await byId('upload').setInputFiles({ name: 'wrong.gif', mimeType: 'image/gif', buffer: bytes })
  assert(!paths.includes('POST api/assets'))
  const validation = page.locator('.el-message').filter({ hasText: '100 MB' })
  await validation.waitFor()
  await page.waitForFunction(() => document.querySelector('.el-message')?.getBoundingClientRect().top >=
    document.querySelector('.title-bar').getBoundingClientRect().bottom)
  await validation.waitFor({ state: 'hidden', timeout: 5500 })
  await page.locator('.dropzone').evaluate((zone, bytes) => {
    const dataTransfer = new DataTransfer()
    dataTransfer.items.add(new File([new Uint8Array(bytes)], 'isolated.png', { type: 'image/png' }))
    zone.dispatchEvent(new DragEvent('drop', { bubbles: true, dataTransfer }))
  }, [...bytes])
  await page.getByAltText('角色参考图', { exact: true }).waitFor()
  await button('移除').click()
  const uploadImage = async () => {
    await byId('upload').setInputFiles({ name: 'isolated.png', mimeType: 'image/png', buffer: bytes })
    await page.getByAltText('角色参考图', { exact: true }).waitFor()
  }
  await uploadImage()
  await byId('prompt').fill('🙂'.repeat(1900))
  assert.equal([...(await byId('prompt').inputValue())].length, 1800)
  await byId('prompt').fill('保留动作')
  await chooseEngine('vidu')
  await selectMode('avatar')
  await checkEngines('vidu')
  assert.equal(settings.drafts.edit.prompt, '保留动作')
  assert.equal(settings.drafts.edit.image_id, 'test')
  assert.equal(settings.drafts.edit.resolution, '720p')
  assert.equal(settings.drafts.edit.inactive_resolution, '1080p')
  assert.equal(await byId('mode-interact').count(), 0)
  assert(await page.locator('.fields').evaluate(node => node.scrollHeight <= node.clientHeight + 1))
  assert.equal(settings.provider, 'vidu')
  assert.equal(settings.image_id, '')
  assert.equal(settings.prompt, '')
  assert.equal(await byId('pick-camera').count(), 0)
  await page.locator('.status-bar').getByText(/Vidu S3 Avatar/).waitFor()
  assert(await button('开始互动').isVisible())
  await shot('fixture-avatar')
  const firstRole = portraits[0]
  await click('avatar-gallery')
  await click('avatar-option-' + firstRole.id)
  await dialog.waitFor({ state: 'hidden' })
  assert(settings.prompt === firstRole.persona && settings.avatar_voice === firstRole.voice)
  assert.equal(settings.image_id, firstRole.sha256)
  assert.equal(starts.length, 0)
  await shot('fixture-avatar-selected')
  const personaIds = ['companion', 'host', 'shopping', 'teacher', 'support', 'english', 'interview', 'travel']
  const personaSamples = new Map()
  const beforePersona = JSON.stringify(settings)
  await click('persona-all')
  await dialog.getByText('角色设定示例').waitFor()
  assert.equal(await dialog.locator('[data-testid^="persona-example-"]').count(), personaIds.length)
  await shot('fixture-avatar-personas')
  await dismiss()
  assert.equal(JSON.stringify(settings) === beforePersona, true)
  for (const id of personaIds) {
    await click('persona-all')
    const choice = byId('persona-example-' + id)
    const text = await choice.locator('span').innerText()
    assert.ok(text.length > 35 && text.length <= 1800)
    await choice.click()
    await dialog.waitFor({ state: 'hidden' })
    assert.ok(await prompt.inputValue() === text && settings.prompt === text)
    assert.equal(settings.prompt_mode, 'supplement')
    assert.ok(JSON.stringify({ ...settings, prompt: firstRole.persona }) === beforePersona)
    assert.equal(starts.length, 0)
    personaSamples.set(id, text)
    await click('persona-undo')
    await byId('avatar-undo').waitFor()
    assert.ok(JSON.stringify(settings) === beforePersona)
  }
  assert.equal(new Set(personaSamples.values()).size, 8)
  await click('persona-teacher')
  await byId('persona-undo').waitFor()
  await click('persona-teacher')
  await prompt.fill('自定义互动人设')
  assert.equal(await byId('persona-teacher').getAttribute('aria-pressed'), 'false')
  await click('persona-undo')
  await byId('avatar-undo').waitFor()
  assert.ok(JSON.stringify(settings) === beforePersona)
  failSave = true
  await click('persona-shopping')
  await page.getByText(/人设未保存/).first().waitFor()
  assert.ok(await prompt.inputValue() === firstRole.persona)
  assert.equal(await byId('persona-undo').count(), 0)
  failSave = false
  await click('avatar-undo')
  await byId('avatar-undo').waitFor({ state: 'hidden' })
  assert(!settings.image_id && !settings.prompt && !settings.avatar_greeting)
  failSave = true
  await click('avatar-card-wenzhou')
  await page.getByText(/角色未保存/).first().waitFor()
  assert.equal(await prompt.inputValue(), '')
  assert.equal(await byId('avatar-undo').count(), 0)
  failSave = false
  await page.evaluate(() => window.flush())
  await click('settings')
  assert.equal(await byId('api-key').inputValue(), '')
  assert.equal(await byId('xmax-adaptive').count(), 0)
  await checkKeyPage('vidu')
  const voice = byId('avatar-voice')
  await voice.filter({ hasText: /苏瑶 Serena/ }).waitFor()
  await voice.click()
  await byId('voice-option-Serena').waitFor()
  assert.equal(await page.locator('.voice-menu [data-testid^="voice-option-"]').count(), 56)
  await shot('fixture-avatar-voices')
  await byId('voice-option-Maia').click()
  await click('cancel-settings')
  await dialog.waitFor({ state: 'hidden' })
  await click('settings')
  await voice.filter({ hasText: /苏瑶 Serena/ }).waitFor()
  await voice.click()
  await voice.getByRole('combobox').fill('清欢')
  await byId('voice-option-Serena').waitFor({ state: 'hidden' })
  await byId('voice-option-Liora Mira').click()
  await byId('avatar-greeting').fill('🙂'.repeat(203))
  assert.equal([...(await byId('avatar-greeting').inputValue())].length, 200)
  await byId('avatar-greeting').fill('先向来访者问好')
  await shot('fixture-avatar-settings')
  assert(await page.locator('.avatar-settings .el-dialog__body').evaluate(node =>
    node.scrollWidth <= node.clientWidth + 1 && (node.scrollHeight <= node.clientHeight + 1 || getComputedStyle(node).overflowY === 'auto')))
  await click('save-settings')
  await dialog.waitFor({ state: 'hidden' })
  assert.equal(settings.avatar_greeting, '先向来访者问好')
  assert.equal(settings.avatar_voice, 'Liora Mira')
  await uploadImage()
  await byId('prompt').fill('耐心的中文讲解员')
  await selectMode('edit')
  assert.equal(settings.provider, 'vidu')
  assert.equal(settings.resolution, '720p')
  assert.equal(settings.image_id, 'test')
  assert.equal(settings.drafts.avatar.prompt, '耐心的中文讲解员')
  assert.ok(!('interact' in settings.drafts))
  await page.reload()
  await page.locator('.connected').waitFor()
  await byId('prompt').waitFor()
  failSave = true
  await click('mode-avatar')
  await page.getByText(/设置未保存/).first().waitFor()
  await pressed('mode-edit')
  assert.equal(await byId('prompt').inputValue(), '保留动作')
  failSave = false
  await page.evaluate(() => window.flush())
  assert.equal(settings.prompt, '保留动作')
  await selectMode('avatar')
  assert.equal(await byId('prompt').inputValue(), '耐心的中文讲解员')
  await chooseEngine('xmax')
  assert.equal(await byId('mode-avatar').count(), 0)
  assert.equal(settings.resolution, '1080p')
  assert.equal(await byId('prompt').inputValue(), '保留动作')
  await click('preset-outfit')
  assert.equal(await prompt.inputValue(), samples.get('outfit'))
  await pressed('preset-outfit')
  expectedEditPrompt = samples.get('outfit') + '保持镜头平稳。'
  await prompt.fill(expectedEditPrompt)
  assert.equal(await byId('preset-outfit').getAttribute('aria-pressed'), 'false')
  assert.equal(await byId('prompt-kind').innerText(), '完整提示词')
  await page.evaluate(() => window.flush())
  assert.equal(settings.prompt_mode, 'full')
  assert.equal(settings.prompt, expectedEditPrompt)
  await shot('fixture-xmax-edit')
  await click('expand')
  await page.locator('.sources').waitFor({ state: 'hidden' })
  await page.keyboard.press('Escape')
  await click('start')
  await byId('confirm-start').waitFor()
  await dialog.getByText(/Xmax X2.2 Flash/).waitFor()
  await dialog.getByText(/上行 L3 · 下行 L5/).waitFor()
  assert(!paths.some(p => p === 'POST api/start' || p === 'GET api/preview'))
  await click('confirm-start')
  await page.setViewportSize({ width: 920, height: 640 })
  const progress = page.getByRole('progressbar', { name: '参考图上传进度' })
  await page.getByText('正在上传参考图', { exact: true }).waitFor()
  assert.equal(await progress.getAttribute('value'), '0')
  Object.assign(status, { progress: 72, stage_elapsed: 8 })
  await page.getByText('72%', { exact: true }).waitFor()
  await page.getByText('此阶段已等待 8 秒').waitFor()
  assert(await byId('engine-vidu').isDisabled())
  for (const id of ['preset-all', 'preset-standard', 'preset-undo', 'preset-reset']) {
    assert(await byId(id).isDisabled())
  }
  await shot('fixture-upload')
  Object.assign(status, { progress: 100, stage_elapsed: 12 })
  await page.getByText('100%', { exact: true }).waitFor()
  assert.equal(await page.locator('.badge').textContent(), '正在启动')
  Object.assign(status, { stage: '正在等待 Xmax 审核参考图', progress: -1, stage_elapsed: 51 })
  await page.getByText(status.stage, { exact: true }).waitFor()
  await page.getByText('此阶段已等待 51 秒').waitFor()
  assert.equal(await progress.count(), 0)
  assert(await byId('stop').isEnabled())
  await click('settings')
  for (const id of ['xmax-standard', 'xmax-flash', 'xmax-adaptive', 'xmax-uplink-3', 'xmax-downlink-5',
    'resolution-720p', 'save-settings', 'api-key', 'delete-key']) assert(await byId(id).isDisabled())
  await dismiss()
  await shot('fixture-review')
  Object.assign(status, { stage: '正在连接 Xmax 生成服务', stage_elapsed: 1 })
  await page.getByText(status.stage, { exact: true }).waitFor()
  await page.getByText('此阶段已等待 1 秒').waitFor()
  assert.equal(await page.getByText('正在等待首帧').count(), 0)
  Object.assign(status, { state: 'waiting', progress: 100 })
  await page.getByText('正在等待首帧').waitFor()
  assert.equal(await progress.count(), 0)
  assert.equal(await page.locator('.stage-duration').count(), 0)
  assert(await byId('engine-vidu').isDisabled())
  assert(!paths.includes('GET api/preview'))
  Object.assign(status, { state: 'running', frames: 1, width: 1280, height: 720 })
  await page.getByAltText('实时替换画面').waitFor()
  await page.locator('.el-switch__core').click()
  await page.getByText('本机预览已关闭').waitFor()
  await click('stop')
  const errorText = page.locator('.message [role="alert"]')
  await errorText.waitFor()
  assert(await byId('engine-vidu').isDisabled())
  assert.equal(await errorText.textContent(), longError)
  assert(await errorText.evaluate(node => {
    node.scrollTop = node.scrollHeight
    const box = node.getBoundingClientRect()
    const stage = node.closest('.stage').getBoundingClientRect()
    return node.scrollTop + node.clientHeight >= node.scrollHeight - 1 &&
      node.scrollWidth <= node.clientWidth && box.y >= stage.y && box.bottom <= stage.bottom
  }))
  await button('核对云端会话').click()
  assert(await byId('acknowledge').isDisabled())
  await dialog.getByText(/上次查询仍在运行/).waitFor()
  await shot('fixture-cloud-review')
  const checks = () => paths.filter(p => p === 'POST api/recheck').length
  assert.equal(checks(), 0)
  await dialog.getByRole('checkbox').check()
  cloudState = 'query_timeout'
  await click('recheck')
  await dialog.getByText(/查询超时/).waitFor()
  assert(await byId('acknowledge').isDisabled())
  assert.equal(checks(), 1)
  cloudState = 'unknown'
  await click('recheck')
  await dialog.getByText(/暂时无法确认会话已结束/).waitFor()
  assert.equal(checks(), 2)
  cloudState = 'closed'
  await click('recheck')
  await dialog.waitFor({ state: 'hidden' })
  await byId('start').waitFor()
  assert.equal(checks(), 3)
  assert(!paths.includes('POST api/acknowledge'))
  Object.assign(status, { state: 'error', uncertain: true, can_recheck: false, cloud_state: '' })
  await button('核对云端会话').click()
  assert.equal(await byId('recheck').count(), 0)
  assert(await byId('acknowledge').isDisabled())
  await dialog.getByRole('checkbox').check()
  await button('解除本机启动限制').click()
  await byId('start').waitFor()
  assert.equal(paths.filter(p => p === 'POST api/start').length, 1)
  devices.cameras = []
  await click('refresh')
  await page.getByText('所选设备已断开', { exact: false }).waitFor()
  await chooseEngine('vidu')
  await selectMode('avatar')
  assert.equal(await byId('pick-camera').count(), 0)
  assert.equal(await page.locator('[data-testid^="preset-"]').count(), 0)
  assert.equal(settings.drafts.edit.prompt_mode, 'full')
  assert.equal(settings.drafts.edit.prompt, expectedEditPrompt)
  assert.equal(await byId('prompt').inputValue(), '耐心的中文讲解员')
  await click('persona-host')
  await byId('persona-undo').waitFor()
  expectedPersona = personaSamples.get('host')
  assert.ok(expectedPersona === settings.prompt && await prompt.inputValue() === expectedPersona)
  assert.equal(settings.avatar_voice, 'Liora Mira')
  assert.equal(settings.avatar_greeting, '先向来访者问好')
  assert.equal(settings.image_id, 'test')
  await shot('fixture-avatar-persona-applied')
  await click('start')
  await byId('microphone-consent').waitFor()
  assert(await byId('confirm-start').isDisabled())
  await dialog.getByText(/建议佩戴耳机/).waitFor()
  await dialog.getByText('清欢 Liora Mira', { exact: true }).waitFor()
  await shot('fixture-avatar-consent')
  await byId('microphone-consent').check()
  await dismiss()
  await click('start')
  assert(await byId('confirm-start').isDisabled())
  await byId('microphone-consent').check()
  await click('confirm-start')
  await button('停止互动').waitFor()
  assert(await byId('mode-edit').isDisabled())
  const avatarHint = page.getByText(/生成数字人可能需要几十秒，请勿重复启动/)
  await avatarHint.waitFor()
  assert(await byId('engine-local').isDisabled())
  assert(await byId('avatar-gallery').isDisabled())
  for (const id of ['persona-host', 'persona-undo', 'persona-all']) assert(await byId(id).isDisabled())
  assert.equal(await byId('avatar-card-xiaoman').count(), 0)
  await page.getByText('正在创建数字人会话').waitFor()
  await page.getByText(/此阶段已等待 [1-9]\d* 秒/).waitFor()
  assert.equal(await progress.count(), 0)
  assert(await byId('stop').isEnabled())
  await shot('fixture-avatar-creating')
  Object.assign(status, { stage: '正在连接数字人' })
  await page.getByText('正在连接数字人').waitFor()
  assert.equal(await page.locator('.stage-duration').count(), 0)
  assert(await avatarHint.isVisible())
  Object.assign(status, { state: 'waiting', stage: '', stage_elapsed: 14 })
  await page.getByText('正在等待数字人首帧').waitFor()
  await page.getByText('此阶段已等待 14 秒').waitFor()
  assert(await avatarHint.isVisible())
  assert(await byId('stop').isEnabled())
  await click('stop')
  await button('开始互动').waitFor()
  await page.getByText(/Vidu S3 Avatar 云端会话已结束/).waitFor()
  assert.equal(await avatarHint.count(), 0)
  assert.equal(await page.locator('.stage-duration').count(), 0)

  // A live ID retained by the backend enables a manual, read-only Vidu check.
  // Each result clears the human confirmation. No automatic repeat is allowed.
  const review = byId('review-session')
  const notice = byId('cloud-notice')
  Object.assign(status, { state: 'error', uncertain: true, can_recheck: true, cloud_state: 'active',
    error: '上次查询时 Vidu 会话仍在运行，请先在服务商控制台结束这次会话。' })
  await review.waitFor()
  assert.equal(await review.innerText(), '核对 Vidu S3 Avatar 会话')
  await review.click()
  await notice.filter({ hasText: /上次查询仍在运行.*Vidu/ }).waitFor()
  assert(!(await dialog.innerText()).includes('Xmax'))
  assert.equal(checks(), 3)
  await dialog.getByRole('checkbox').check()
  let completeCheck
  recheckDelay = new Promise(resolve => { completeCheck = resolve })
  cloudState = 'query_timeout'
  await click('recheck')
  await page.getByText('正在向 Vidu 查询本次会话状态…').waitFor()
  assert(await byId('recheck').isDisabled())
  assert(await dialog.getByRole('checkbox').isDisabled())
  assert(await byId('acknowledge').isDisabled())
  await page.keyboard.press('Escape')
  assert(await dialog.isVisible())
  completeCheck()
  recheckDelay = undefined
  await page.getByText(/查询超时.*Vidu/).waitFor()
  assert.equal(checks(), 4)
  assert(!(await dialog.getByRole('checkbox').isChecked()))
  rejectCheck = true
  await click('recheck')
  await dialog.getByText('未能核对本次会话，请稍后重试。').waitFor()
  assert.equal(await dialog.getByRole('alert').count(), 1)
  rejectCheck = false
  cloudState = 'unknown'
  await click('recheck')
  await page.getByText(/暂时无法确认会话已结束.*Vidu/).waitFor()
  assert.equal(await dialog.getByRole('alert').count(), 0)
  assert(await byId('acknowledge').isDisabled())
  cloudState = 'closed'
  await click('recheck')
  await dialog.waitFor({ state: 'hidden' })
  await button('开始互动').waitFor()
  assert.equal(checks(), 7)
  assert.equal(paths.filter(p => p === 'POST api/acknowledge').length, 1)

  // A failed create without an ID must remain guarded, with one diagnostic
  // and an explicit manual check, even when the user reopens the dialog.
  failCreation = true
  await click('start')
  assert(await byId('confirm-start').isDisabled())
  await byId('microphone-consent').check()
  await click('confirm-start')
  await review.waitFor()
  assert.equal(await errorText.innerText(), creationError)
  assert.equal((await page.locator('body').innerText()).split('创建结果未确认').length, 2)
  assert.equal(await byId('start').count(), 0)
  await review.click()
  await page.getByText(/本机没有可查询的会话编号.*Vidu 控制台/).waitFor()
  assert.equal(await byId('recheck').count(), 0)
  assert(await byId('acknowledge').isDisabled())
  assert(await dialog.getByText(/会话已结束或未创建/).isVisible())
  await shot('fixture-avatar-manual')
  await dialog.getByRole('checkbox').check()
  await button('稍后核对').click()
  await dialog.waitFor({ state: 'hidden' })
  assert(await byId('engine-xmax').isDisabled())
  await button('核对云端会话').click()
  assert(await byId('acknowledge').isDisabled())
  await dialog.getByRole('checkbox').check()
  await click('acknowledge')
  await button('开始互动').waitFor()
  assert.deepEqual(starts, ['edit', 'avatar', 'avatar'])
  assert.equal(checks(), 7)
  assert.equal(paths.filter(p => p === 'POST api/acknowledge').length, 2)
  assert(!paths.includes('POST api/instruction'))
  assert(!paths.includes('PUT api/xmax/config'))
  assert(!('microphone_consent' in settings))
  await button('移除').click()
  await page.evaluate(() => window.flush())
  assert.equal(settings.image_id, '')
  assert.equal(settings.drafts.edit.image_id, 'test')
  assert(!paths.includes('GET api/assets') && !paths.some(p => p.startsWith('DELETE api/assets')))
  assert.ok(!('interact' in settings.drafts))

  // After a restart the pending engine can differ from the saved workspace.
  // No remembered live ID means no check button and no provider request.
  await chooseEngine('xmax')
  await page.getByAltText('角色参考图', { exact: true }).waitFor()
  regions.vidu = 'global'
  Object.assign(status, { state: 'error', provider: 'vidu', mode: 'edit', uncertain: true, can_recheck: false,
    error: 'Vidu S3 云端会话结束待确认。没有可用的会话编号，无法自动核实。' })
  await page.reload()
  await review.waitFor()
  assert.equal(await review.innerText(), '核对 Vidu S3 会话')
  await page.locator('.status-bar').getByText('Vidu S3 · 海外').waitFor()
  await review.click()
  await notice.filter({ hasText: /无法自动核实.*Vidu/ }).waitFor()
  assert.doesNotMatch(await dialog.innerText(), /Xmax|Avatar/)
  assert.equal(await byId('recheck').count(), 0)
  await dismiss()
  assert.equal(checks(), 7)
  assert.equal(starts.length, 3)
  assert.equal(await byId('start').count(), 0)
  assert.deepEqual(errors, [])
  console.log('Offline UI fixture passed')
} catch (error) {
  const page = browser.contexts().at(0)?.pages().at(0)
  if (page) await page.screenshot({ path: join(out, 'failure.png') })
  throw error
} finally {
  await browser.close()
}
