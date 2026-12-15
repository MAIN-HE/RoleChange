// Independent smoke test. Launch with "node tests/desktop.cjs [--packaged]".
const { _electron: electron } = require('../desktop/node_modules/playwright-core')
const assert = require('node:assert/strict')
const { execFileSync, spawn } = require('node:child_process')
const path = require('node:path')
const fs = require('node:fs')
const { once } = require('node:events')
const { isDeepStrictEqual } = require('node:util')

const root = path.resolve(__dirname, '..')
const staged = process.argv.includes('--staged')
const built = staged || process.argv.includes('--packaged')
const edition = staged ? 'staged' : (built ? 'packaged' : 'development')
const appDir = path.join(root, 'build', staged ? 'RoleChange-Staged' : 'RoleChange')
const executablePath = built ? path.join(appDir, 'RoleChange.exe') : require('../desktop/node_modules/electron')
const args = built ? [] : [path.join(root, 'desktop')]
const work = path.join(root, 'build', 'tests', edition + '-' + Date.now())
const shots = path.join(root, 'docs', 'screenshots')
for (const dir of [work, shots]) fs.mkdirSync(dir, { recursive: true })
const env = { ...process.env, LOCALAPPDATA: work, APPDATA: work, TEMP: work, TMP: work,
  PATH: [process.env.SystemRoot, path.join(process.env.SystemRoot, 'System32')].join(';') }
for (const k of Object.keys(env)) {
  if (/^(DHLIVE|PYTHON|ROLECHANGE|ELECTRON|NODE_OPTIONS)/i.test(k) || k === 'Path') delete env[k]
}
const launch = () => electron.launch({ executablePath, args, env, cwd: work, timeout: 25000 })
const wait = ms => new Promise(r => setTimeout(r, ms))
const report = { edition, viewports: [], issues: [] }

async function smoke() {
  const instance = await launch()
  const processHandle = instance.process()
  const pid = processHandle.pid
  let exited = false
  function audit(stage) {
    const output = execFileSync(path.join(root, 'runtime/python.exe'),
      ['-B', '-X', 'utf8', path.join(root, 'tests/processes.py'), String(pid), stage, work,
       built ? path.join(appDir, 'resources', 'core') : root],
      { encoding: 'utf8', env, windowsHide: true })
    return JSON.parse(output)
  }
  try {
    const page = await instance.firstWindow({ timeout: 19000 })
    page.setDefaultTimeout(12000)
    page.on('pageerror', err => report.issues.push(err.name))
    let sessionRequests = 0
    let credentialWrites = 0
    let assetWrites = 0
    page.on('request', request => {
      const pathname = new URL(request.url()).pathname
      if (pathname === '/api/start') sessionRequests++
      if (pathname.endsWith('/config') && request.method() !== 'GET') credentialWrites++
      if (pathname.startsWith('/api/assets') && request.method() !== 'GET') assetWrites++
    })
    const test = id => page.getByTestId(id)
    const get = uri => page.evaluate(async url => (await fetch('/api/' + url)).json(), uri)
    const capture = async name => {
      await wait(400)
      if (built) await page.screenshot({ path: path.join(shots, name + '.png') })
    }
    const guidePages = ['start', 'config', 'vidu', 'avatar', 'xmax', 'output', 'local']
    const checkGuide = async firstOpen => {
      const guide = test('guide')
      const before = await get('settings')
      const beforeText = await test('prompt').inputValue()
      const origin = new URL(page.url()).origin
      let unexpected = 0
      const inspect = request => {
        const url = new URL(request.url())
        if (!['http:', 'https:'].includes(url.protocol)) return
        if (url.origin !== origin || request.method() !== 'GET' ||
          (url.pathname.startsWith('/api/') && url.pathname !== '/api/status')) unexpected++
      }
      const checkPage = async id => {
        await page.waitForFunction(section => {
          const nav = document.querySelector('[data-testid="guide-nav-' + section + '"]')
          const img = document.querySelector('[data-testid="guide-shot"] img')
          return nav?.getAttribute('aria-current') === 'page' && img?.complete && img.naturalWidth > 0
        }, id)
        assert.equal(await guide.locator('[data-testid^="guide-nav-"][aria-current="page"]').count(), 1)
        const image = test('guide-shot').locator('img')
        assert.ok(await image.isVisible(), 'Guide screenshot not visible: ' + id)
        assert.ok(await image.evaluate(img => {
          const url = new URL(img.currentSrc)
          return url.origin === location.origin && /^\/guide\/.+\.png$/i.test(url.pathname)
        }), 'Guide image must be served locally: ' + id)
        assert.ok(await guide.evaluate(node => {
          const panel = node.getBoundingClientRect()
          if (panel.left < -1 || panel.right > innerWidth + 1 || node.scrollWidth > node.clientWidth + 1) return false
          // Allow vertical scrolling in compact windows, but no cropped text, controls or image.
          for (const target of node.querySelectorAll('button, [data-testid="guide-shot"] img')) {
            if (!target.getClientRects().length) continue
            const box = target.getBoundingClientRect()
            if (box.left < panel.left - 1 || box.right > panel.right + 1) return false
            for (let parent = target; parent && parent !== node; parent = parent.parentElement) {
              if (parent.clientWidth && parent.scrollWidth > parent.clientWidth + 1) return false
            }
          }
          return true
        }), 'Horizontal clipping on guide page: ' + id)
      }
      page.on('request', inspect)
      try {
        await test('guide-open').click()
        await guide.waitFor()
        assert.deepEqual(await guide.locator('[data-testid^="guide-nav-"]').evaluateAll(nodes =>
          nodes.map(node => node.dataset.testid)), guidePages.map(id => 'guide-nav-' + id))
        if (!firstOpen && await test('guide-nav-start').getAttribute('aria-current') !== 'page') {
          await test('guide-nav-start').click()
        }
        await checkPage('start')
        if (firstOpen) await capture('guide-start')
        await test('guide-next').click()
        await checkPage('config')
        await test('guide-prev').click()
        await checkPage('start')
        for (const id of guidePages.slice(1)) {
          await test('guide-nav-' + id).click()
          await checkPage(id)
          if (firstOpen && ['config', 'avatar', 'xmax'].includes(id)) await capture('guide-' + id)
          if (id === 'avatar') {
            await test('guide-shot').click()
            await test('guide-zoom').waitFor()
            await page.keyboard.press('Escape')
            await test('guide-zoom').waitFor({ state: 'hidden' })
            assert.ok(await guide.isVisible(), 'Escape should close only the enlarged image')
            await checkPage('avatar')
          }
        }
        await test('guide-close').click()
        await guide.waitFor({ state: 'hidden' })
      } finally {
        page.off('request', inspect)
      }
      assert.equal(unexpected, 0, 'The local guide must not trigger service or device requests')
      assert.ok(isDeepStrictEqual(await get('settings'), before), 'Guide navigation changed a saved draft')
      assert.ok(await test('prompt').inputValue() === beforeText, 'Guide navigation changed the editor')
      assert.equal((await get('status')).state, 'idle')
      assert.equal(sessionRequests, 0)
    }
    const checkWorkspace = async (active, flash = false) => {
      assert.equal(await test('library').count(), 0)
      assert.equal(await page.getByRole('button', { name: /素材库/, includeHidden: true }).count(), 0)
      assert.equal(await page.getByRole('dialog', { name: /素材库/, includeHidden: true }).count(), 0)
      const row = await page.locator('.engine-picker').evaluate(picker => {
        const buttons = [...picker.querySelectorAll(':scope > button')]
        const bounds = picker.getBoundingClientRect()
        const boxes = buttons.map(button => button.getBoundingClientRect())
        return {
          ids: buttons.map(button => button.dataset.testid).sort(),
          pressed: buttons.filter(button => button.getAttribute('aria-pressed') === 'true').map(button => button.dataset.testid),
          fits: picker.scrollWidth <= picker.clientWidth + 1 && boxes.every((box, i) => {
            const button = buttons[i]
            return box.width > 0 && box.height > 0 && Math.abs(box.top - boxes[0].top) <= 1 &&
              Math.abs(box.height - boxes[0].height) <= 1 && box.left >= bounds.left - 1 && box.right <= bounds.right + 1 &&
              box.top >= bounds.top - 1 && box.bottom <= bounds.bottom + 1 &&
              (!i || box.left >= boxes[i - 1].right - 1) && button.scrollWidth <= button.clientWidth + 1 &&
              button.scrollHeight <= button.clientHeight + 1
          })
        }
      })
      assert.deepEqual(row.ids, ['engine-local', 'engine-vidu', 'engine-xmax'])
      assert.deepEqual(row.pressed, ['engine-' + active])
      assert.ok(row.fits, 'Engine buttons must fit in one equal-height row without overlap or clipping')
      const local = test('engine-local')
      assert.ok(await local.getByText('本地算力', { exact: true }).isVisible())
      assert.equal(await local.getAttribute('title'), '本地部署 · 本地算力')
      if (active !== 'vidu') assert.equal(await test('persona-all').count(), 0)
      if (flash) {
        for (const field of ['aria-label', 'title']) {
          assert.match(await test('engine-xmax').getAttribute(field) || '', /Xmax X2\.2 Flash/)
        }
      }
    }
    const checkLocalAuthorization = async () => {
      const before = await get('settings')
      assert.ok(before.mode === 'edit' && before.provider === 'vidu')
      const form = test('local-form')
      const qr = test('author-qr')
      const fits = locator => locator.evaluate(node => {
        const rect = node.getBoundingClientRect()
        if (rect.width <= 0 || rect.height <= 0 || rect.left < -1 || rect.top < -1 ||
          rect.right > innerWidth + 1 || rect.bottom > innerHeight + 1 || node.scrollWidth > node.clientWidth + 1) return false
        for (let parent = node.parentElement; parent; parent = parent.parentElement) {
          const bounds = parent.getBoundingClientRect()
          const style = getComputedStyle(parent)
          if (style.overflowX !== 'visible' && (rect.left < bounds.left - 1 || rect.right > bounds.right + 1)) return false
          if (style.overflowY !== 'visible' && (rect.top < bounds.top - 1 || rect.bottom > bounds.bottom + 1)) return false
        }
        return true
      })
      let unexpected = 0
      const inspect = request => {
        const url = new URL(request.url())
        if (url.protocol === 'data:' || url.protocol === 'blob:') return
        if (url.origin !== new URL(page.url()).origin ||
          (url.pathname.startsWith('/api/') && (request.method() !== 'GET' || url.pathname !== '/api/status'))) unexpected++
      }
      // Idle status polling continues. Do not issue any API probes while local mode is visible.
      page.on('request', inspect)
      try {
        await test('engine-local').click()
        await form.waitFor()
        await checkWorkspace('local', true)
        assert.equal(await test('local-settings').count(), 0)
        assert.equal(await test('local-qr').count(), 0)
        const fields = ['room', 'platform', 'link', 'mode-avatar', 'mode-camera', 'mode-audio', 'avatar',
          'script', 'script-config', 'tts', 'voice', 'camera', 'audio'].map(name => 'local-' + name)
        assert.equal(await form.locator('button').count(), fields.length)
        for (const id of fields) {
          const field = form.getByTestId(id)
          assert.ok(await field.evaluate(node => node.matches('button:disabled')), id + ' must be disabled')
          await field.dispatchEvent('click')
          assert.ok(!await qr.isVisible(), id + ' must not open authorization')
        }
        assert.equal(await page.getByRole('dialog').count(), 0)
        assert.deepEqual(await page.locator('button[data-testid^="local-"]:enabled')
          .evaluateAll(nodes => nodes.map(node => node.dataset.testid)), ['local-contact'])
        await capture('local-model')
        assert.ok(await fits(form), 'Local model form is clipped')
        await test('local-contact').click()
        await qr.waitFor()
        await page.getByText(/请联系作者授权/).first().waitFor()
        await page.waitForFunction(() => {
          const img = document.querySelector('[data-testid=author-qr]')
          return img?.complete && img.naturalWidth > 0 && img.naturalHeight > 0
        })
        await capture('local-authorize')
        assert.ok(await fits(qr), 'Authorization code is clipped')
        await page.keyboard.press('Escape')
        await qr.waitFor({ state: 'hidden' })
        assert.ok(await form.isVisible(), 'Closing authorization must return to the local form')
      } finally {
        page.off('request', inspect)
      }
      assert.equal(unexpected, 0, 'Opening local authorization must not initiate API or external requests')
      await test('engine-vidu').click()
      await form.waitFor({ state: 'hidden' })
      await test('prompt').waitFor()
      await checkWorkspace('vidu', true)
      assert.ok(await test('prompt').inputValue() === before.prompt, 'Local mode replaced the edit prompt')
      assert.ok(JSON.stringify(await get('settings')) === JSON.stringify(before), 'Local mode changed saved settings')
      assert.equal(sessionRequests, 0)
      report.localAuthorization = { qrLoaded: true, noRequests: true, draftRetained: true, unclipped: true,
        disabledFields: 13, contactOnly: true }
    }
    const checkKeyLink = async (provider, failOnce = false) => {
      const expected = provider === 'vidu' ? 'https://platform.vidu.cn/api-keys' : 'https://platform.xmaxai.com/api-keys'
      const draft = 'unsaved-desktop-fixture'
      const input = test('api-key')
      const link = test('get-api-key')
      const error = test('key-link-error')
      const originalPage = page.url()
      // Intercept in Electron's main process before any click. Keep only counts
      // and comparisons, never URLs supplied by the renderer or key contents.
      await instance.evaluate(({ shell }, { expected, draft, failOnce }) => {
        const original = shell.openExternal
        const audit = { calls: 0, exact: true, private: true }
        const stub = async (...args) => {
          audit.calls++
          audit.exact &&= args[0] === expected
          audit.private &&= !JSON.stringify(args).includes(draft)
          if (failOnce && audit.calls === 1) throw new Error('Simulated browser failure')
        }
        stub.audit = audit
        stub.restore = () => { shell.openExternal = original }
        shell.openExternal = stub
        if (shell.openExternal !== stub) throw new Error('External browser interception unavailable')
      }, { expected, draft, failOnce })
      try {
        assert.match(await link.innerText(), /获取 API Key/)
        await input.fill(draft)
        assert.ok(await link.getAttribute('href') === expected, 'Unexpected API key link')
        if (failOnce) {
          await link.click()
          await error.waitFor()
          assert.match(await error.innerText(), /无法打开默认浏览器/)
          assert.ok((await error.innerText()).includes(expected))
          assert.ok(!(await error.innerText()).includes(draft))
          assert.ok(await input.inputValue() === draft, 'Key draft changed on browser failure')
        }
        await link.click()
        await error.waitFor({ state: 'hidden' })
        // The renderer may only select a fixed command, never pass a URL.
        assert.equal(await page.evaluate(url => window.desktop.action(url), expected), false)
        const audit = await instance.evaluate(({ shell }) => shell.openExternal.audit)
        assert.deepEqual(audit, { calls: failOnce ? 2 : 1, exact: true, private: true })
        assert.equal(page.url(), originalPage)
        assert.ok(await page.getByRole('dialog').isVisible())
        assert.ok(await input.inputValue() === draft, 'Key draft changed on navigation')
        assert.equal(credentialWrites, 0)
        assert.equal(sessionRequests, 0)
        await input.fill('')
      } finally {
        await instance.evaluate(({ shell }) => shell.openExternal.restore())
      }
    }
    const prompt = test('prompt')
    const checkDraft = async (provider, mode, value) => {
      await page.waitForFunction(async expected => {
        const res = await fetch('/api/settings')
        if (!res.ok) return false
        const draft = await res.json()
        return draft.mode === 'edit' && draft.provider === expected.provider &&
          draft.prompt_mode === expected.mode && draft.prompt === expected.value
      }, { provider, mode, value })
      assert.ok(await prompt.inputValue() === value, 'Unexpected edit prompt')
      assert.equal((await get('status')).state, 'idle')
      assert.equal(sessionRequests, 0, 'Changing an edit prompt must not start a session')
    }
    const presets = new Set()
    const choosePreset = async (provider, name) => {
      const original = await prompt.inputValue()
      await test('preset-' + name).click()
      await page.waitForFunction(previous => {
        const value = document.querySelector('[data-testid=prompt]').value
        return value.trim() && value !== previous
      }, original)
      const text = await prompt.inputValue()
      await checkDraft(provider, 'full', text)
      presets.add(text)
      return text
    }
    await page.getByText('本地服务已连接').waitFor({ timeout: 20000 })
    console.log('ready', edition)
    const url = new URL(page.url())
    assert.equal(url.hostname, '127.0.0.1')
    assert.ok(![7890, 18099, 18500].includes(Number(url.port)))
    assert.equal((await fetch(url.origin + '/api/status')).status, 403)
    assert.equal((await get('status')).state, 'idle')
    for (const id of ['vidu', 'xmax']) {
      const config = await get(id + '/config')
      assert.equal(config.configured, false)
      assert.equal(config.media_ready, true)
      assert.equal(config.storage_available, true)
      if (id === 'xmax') {
        const { model, sdk_version, adaptive_quality } = config
        report.xmax = { model, sdk_version, adaptive_quality }
        assert.deepEqual(report.xmax, { model: 'x2.2', sdk_version: '2.2.1', adaptive_quality: true })
        assert.deepEqual(config.models, ['x2.2', 'x2.2-flash'])
        assert.equal(config.manual_quality, true)
      }
    }
    const devices = await get('devices')
    report.physicalCameras = devices.cameras.length
    report.outputCount = devices.outputs.length
    assert.equal((await get('settings')).camera, '')
    assert.equal((await get('settings')).mode, 'edit')
    assert.equal((await get('settings')).prompt_mode, 'supplement')
    assert.equal((await get('settings')).avatar_voice, 'Serena')
    assert.ok(await prompt.inputValue() === '', 'The initial prompt must be empty')
    // Check the initial page load before this test calls the compatibility list endpoint.
    const assetRequests = await page.evaluate(() => performance.getEntriesByType('resource')
      .map(entry => new URL(entry.name).pathname).filter(path => path.startsWith('/api/assets')))
    assert.ok(assetRequests.includes('/api/assets/selected') && !assetRequests.includes('/api/assets'))
    report.selectedAssetsOnly = true
    assert.equal((await get('assets')).length, 0)
    for (const [width, height] of [[1280, 820], [920, 640], [1080, 720]]) {
      await instance.evaluate(({ BrowserWindow }, size) => BrowserWindow.getAllWindows()[0].setSize(...size), [width, height])
      await wait(450)
      const state = await page.evaluate(() => {
        const rect = selector => document.querySelector(selector).getBoundingClientRect()
        const start = rect('[data-testid=start]')
        const stage = rect('.stage')
        const footer = rect('footer')
        const buttons = [...document.querySelectorAll('.title-bar button')].filter(button => button.getClientRects().length)
          .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left)
        const min = buttons.findIndex(button => button.dataset.testid === 'minimize')
        const guide = buttons[min - 1]
        const entry = guide?.getBoundingClientRect()
        const minimize = buttons[min]?.getBoundingClientRect()
        const guideBeforeMinimize = min > 0 && guide.dataset.testid === 'guide-open' &&
          guide.innerText.includes('使用教程') && entry.width > 0 && entry.right <= minimize.left + 1 &&
          entry.left >= 0 && entry.top < minimize.bottom && entry.bottom > minimize.top &&
          guide.scrollWidth <= guide.clientWidth + 1
        return { width: innerWidth, height: innerHeight, overflow: document.documentElement.scrollWidth - innerWidth,
          guideBeforeMinimize,
          controlsVisible: start.bottom <= footer.top + 1 && stage.right <= innerWidth && stage.left >= start.right - 1 }
      })
      report.viewports.push(state)
      assert.ok(state.controlsVisible && state.overflow <= 0 && state.guideBeforeMinimize, JSON.stringify(state))
      await checkWorkspace('vidu')
      if (width !== 1080) await capture(width === 1280 ? 'workspace' : 'compact')
      if (width === 1280) {
        await choosePreset('vidu', 'outfit')
        await capture('prompt-presets')
        await checkGuide(true)
        await test('preset-all').click()
        await test('example-group').waitFor()
        await capture('prompt-list')
        await page.keyboard.press('Escape')
        await page.getByRole('dialog').waitFor({ state: 'hidden' })
        await test('preset-undo').click()
        await checkDraft('vidu', 'supplement', '')
      } else await checkGuide(false)
    }
    report.guide = { pages: guidePages.length, viewports: report.viewports.length, zoomEscape: true,
      navigation: true, localImages: true, noSideEffects: true }
    assert.equal(await page.locator('.title-bar [data-testid=settings],.title-bar [data-testid=configure],.title-bar .mode-tabs').count(), 0)
    assert.equal(await page.locator('.engine-section [data-testid=settings]').count(), 1)
    assert.equal(await test('mode-avatar').innerText(), '实时互动')
    assert.equal(await test('mode-edit').innerText(), '实时编辑')
    assert.equal(await test('mode-interact').count(), 0)
    const dialog = page.getByRole('dialog')
    await test('settings').click()
    await dialog.waitFor()
    assert.ok(await test('api-key').inputValue() === '', 'Vidu key field must start empty')
    assert.equal(await test('xmax-adaptive').count(), 0)
    assert.equal(await test('avatar-greeting').count(), 0)
    assert.equal(await test('avatar-voice').count(), 0)
    await capture('settings')
    await checkKeyLink('vidu')
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    await test('expand').click()
    await test('start').waitFor({ state: 'hidden' })
    await test('expand').click()
    await test('fullscreen').click()
    await page.locator('.studio.fullscreen').waitFor()
    await page.keyboard.press('Escape')
    await page.locator('.studio.fullscreen').waitFor({ state: 'hidden' })
    await test('maximize').click()
    await page.getByLabel('向下还原').waitFor()
    await test('maximize').click()
    await page.getByLabel('最大化').waitFor()
    await test('engine-xmax').click()
    await test('xmax-edit').waitFor()
    await checkWorkspace('xmax')
    assert.equal(await test('mode-avatar').count(), 0)
    assert.equal(await test('mode-interact').count(), 0)
    assert.equal(await test('pick-camera').count(), 1)
    await capture('xmax-edit')
    await test('settings').click()
    await dialog.waitFor()
    assert.ok(await test('api-key').inputValue() === '', 'Xmax key field must start empty')
    assert.equal(await test('xmax-standard').getAttribute('aria-pressed'), 'true')
    assert.equal(await test('avatar-voice').count(), 0)
    assert.equal(await test('resolution-720p').getAttribute('aria-pressed'), 'true')
    assert.equal(await test('xmax-adaptive').getAttribute('aria-checked'), 'true')
    await capture('xmax-configuration')
    await checkKeyLink('xmax', true)
    for (const name of ['xmax-flash', 'resolution-1080p', 'xmax-adaptive', 'xmax-uplink-3', 'xmax-downlink-5']) {
      await test(name).click({ timeout: 5000 })
    }
    await test('save-settings').click()
    await dialog.waitFor({ state: 'hidden' })
    const { xmax_model, xmax_adaptive, xmax_uplink, xmax_downlink, resolution } = await get('settings')
    report.settings = { xmax_model, xmax_adaptive, xmax_uplink, xmax_downlink, resolution }
    assert.deepEqual(report.settings, { xmax_model: 'x2.2-flash', xmax_adaptive: false, xmax_uplink: 3,
      xmax_downlink: 5, resolution: '1080p' })
    await checkWorkspace('xmax', true)
    await test('settings').click()
    await dialog.waitFor()
    for (const name of ['xmax-flash', 'resolution-1080p', 'xmax-uplink-3', 'xmax-downlink-5']) {
      assert.equal(await test(name).getAttribute('aria-pressed'), 'true')
    }
    await capture('xmax-manual')
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    await test('prompt').fill('保留背景与表情')
    await checkDraft('xmax', 'supplement', '保留背景与表情')
    await choosePreset('xmax', 'face')
    await test('preset-undo').click()
    await checkDraft('xmax', 'supplement', '保留背景与表情')
    await test('upload').setInputFiles(path.join(root, 'tests', 'fixture.png'))
    await page.waitForFunction(async () => (await (await fetch('/api/assets')).json()).length === 1)
    await wait(400)
    const manual = await get('settings')
    assert.equal(manual.provider, 'xmax')
    assert.ok(manual.prompt === '保留背景与表情', 'Manual edit draft changed')
    assert.ok(manual.image_id)
    await page.waitForFunction(() => document.querySelector('.image-view img')?.naturalWidth > 0)
    await capture('reference-upload')
    await choosePreset('xmax', 'standard')
    const fullPrompt = await choosePreset('xmax', 'natural')
    assert.equal(presets.size, 4, 'Each preset should insert a distinct prompt')
    const saved = await get('settings')
    assert.equal(saved.image_id, manual.image_id)
    // Switch the real desktop against the authenticated backend without
    // requesting any camera, microphone, provider key or video session.
    report.modes = []
    const changeMode = async mode => {
      await test('mode-' + mode).click()
      await page.waitForFunction(async value => {
        const res = await fetch('/api/settings')
        return res.ok && (await res.json()).mode === value
      }, mode)
      assert.equal(await test('mode-' + mode).getAttribute('aria-pressed'), 'true')
      const prefs = await get('settings')
      assert.ok(!('microphone_consent' in prefs))
      report.modes.push(mode)
      return prefs
    }
    await test('engine-vidu').click()
    await test('mode-edit').waitFor()
    await checkDraft('vidu', 'full', fullPrompt)
    await checkLocalAuthorization()
    assert.equal(await test('persona-all').count(), 0)
    const cards = page.locator('[data-testid^="avatar-card-"]')
    const card = id => test('avatar-card-' + id)
    assert.equal(await cards.count(), 0)
    const characters = JSON.parse(fs.readFileSync(path.join(root, 'server/avatar_presets.json'), 'utf8'))
    const voices = { xiaoman: 'Serena', zhiwei: 'Maia', achen: 'Ethan', wenzhou: 'Harvey' }
    assert.equal(characters.length, 4)
    const writesBeforeCharacters = assetWrites
    const checkCharacter = async (id, action = card(id)) => {
      const preset = characters.find(item => item.id === id)
      assert.ok(preset && preset.voice === voices[id], 'Unexpected character or voice')
      await action.click()
      await page.waitForFunction(async image => {
        const response = await fetch('/api/settings')
        return response.ok && (await response.json()).image_id === image
      }, preset.sha256)
      const current = await get('settings')
      assert.ok(current.provider === 'vidu' && current.mode === 'avatar')
      assert.ok(current.prompt === preset.persona && current.prompt_mode === 'supplement' &&
        current.avatar_greeting === preset.greeting && current.avatar_voice === preset.voice,
        'Character settings mismatch')
      assert.ok(await prompt.inputValue() === preset.persona, 'Character persona not shown')
      assert.ok(current.drafts.edit.prompt === fullPrompt && current.drafts.edit.image_id === saved.image_id,
        'Character changed the edit draft')
      assert.equal(await card(id).getAttribute('aria-pressed'), 'true')
      assert.equal(await page.locator('[data-testid^="avatar-card-"][aria-pressed=true]').count(), 1)
      assert.equal(sessionRequests, 0)
      assert.equal(assetWrites, writesBeforeCharacters)
    }
    const avatar = await changeMode('avatar')
    await checkWorkspace('vidu', true)
    assert.equal(avatar.provider, 'vidu')
    assert.equal(avatar.avatar_voice, 'Serena')
    assert.equal(avatar.image_id, '')
    assert.ok(!avatar.prompt, 'The initial avatar persona must be empty')
    assert.equal(await page.locator('[data-testid^="preset-"]').count(), 0)
    assert.equal(avatar.drafts.edit.provider, 'vidu')
    assert.ok(avatar.drafts.edit.prompt === fullPrompt, 'Edit draft changed on entering Avatar')
    assert.equal(avatar.drafts.edit.prompt_mode, 'full')
    assert.equal(avatar.drafts.edit.image_id, saved.image_id)
    assert.equal(avatar.drafts.edit.resolution, '720p')
    assert.equal(avatar.drafts.edit.inactive_resolution, '1080p')
    assert.equal(await test('pick-camera').count(), 0)
    for (const id of Object.keys(voices)) await card(id).waitFor()
    assert.equal(await cards.count(), 4)
    await page.waitForFunction(() => [...document.querySelectorAll('[data-testid^="avatar-card-"]')]
      .every(card => card.querySelector('img')?.naturalWidth > 0))
    await capture('avatar')
    await capture('avatar-characters')
    await test('settings').click()
    assert.ok(await test('api-key').inputValue() === '', 'Avatar key field must start empty')
    assert.equal(await test('xmax-adaptive').count(), 0)
    await test('avatar-greeting').fill('用中文简短地问好')
    const voice = test('avatar-voice')
    await voice.filter({ hasText: /苏瑶\s*Serena/ }).waitFor()
    await capture('avatar-settings')
    await voice.click()
    await test('voice-option-Serena').waitFor()
    await test('voice-option-Maia').waitFor()
    await capture('avatar-voices')
    await voice.getByRole('combobox').fill('Maia')
    await test('voice-option-Serena').waitFor({ state: 'hidden' })
    await test('voice-option-Maia').click()
    await test('voice-option-Maia').waitFor({ state: 'hidden' })
    assert.match(await voice.innerText(), /四月\s*Maia/)
    assert.equal((await get('settings')).avatar_voice, 'Serena', 'Selecting a voice must only update the draft')
    await checkKeyLink('vidu')
    assert.ok(await test('avatar-greeting').inputValue() === '用中文简短地问好', 'Avatar greeting draft changed')
    assert.match(await voice.innerText(), /四月\s*Maia/)
    report.apiKeyLinks = { viduEdit: true, viduAvatar: true, xmaxEdit: true, failureRetry: true }
    await test('save-settings').click()
    await dialog.waitFor({ state: 'hidden' })
    assert.equal((await get('settings')).avatar_voice, 'Maia')
    await test('prompt').fill('耐心的中文讲解员')
    const edited = await changeMode('edit')
    assert.ok(edited.drafts.avatar.prompt === '耐心的中文讲解员', 'Manual persona was not retained')
    assert.ok(edited.avatar_greeting === '用中文简短地问好', 'Manual greeting was not retained')
    assert.equal(edited.avatar_voice, 'Maia')
    assert.equal(edited.provider, 'vidu')
    assert.equal(edited.resolution, '720p')
    await checkDraft('vidu', 'full', fullPrompt)
    assert.equal((await changeMode('avatar')).avatar_voice, 'Maia')
    assert.equal(await page.locator('[data-testid^="preset-"]').count(), 0)
    assert.ok(await prompt.inputValue() === '耐心的中文讲解员', 'Manual persona was not restored')
    await test('settings').click()
    await voice.filter({ hasText: /四月\s*Maia/ }).waitFor()
    await voice.click()
    await test('voice-option-Serena').click()
    await test('cancel-settings').click()
    await dialog.waitFor({ state: 'hidden' })
    assert.equal((await get('settings')).avatar_voice, 'Maia', 'Cancel must discard a voice draft')
    const prior = await get('settings')
    await checkCharacter('xiaoman')
    await capture('avatar-selected')
    await test('avatar-undo').click()
    await page.waitForFunction(async () => (await (await fetch('/api/settings')).json()).image_id === '')
    const undone = await get('settings')
    for (const key of ['image_id', 'prompt', 'prompt_mode', 'avatar_greeting', 'avatar_voice']) {
      assert.ok(undone[key] === prior[key], 'Manual draft not restored by character undo: ' + key)
    }
    assert.ok(await prompt.inputValue() === prior.prompt, 'Undo did not restore the visible persona')
    assert.equal(await page.locator('[data-testid^="avatar-card-"][aria-pressed=true]').count(), 0)
    await test('engine-xmax').click()
    await page.waitForFunction(async () => (await (await fetch('/api/settings')).json()).provider === 'xmax')
    const restored = await get('settings')
    for (const key of ['prompt', 'prompt_mode', 'image_id', 'resolution', 'provider', 'mode']) {
      assert.ok(restored[key] === saved[key], 'Unexpected edit setting: ' + key)
    }
    await checkDraft('xmax', 'full', fullPrompt)
    report.promptPresets = true
    assert.ok(restored.drafts.avatar.prompt === '耐心的中文讲解员', 'Manual persona changed across engines')
    assert.equal(restored.avatar_voice, 'Maia')
    assert.equal(sessionRequests, 0, 'Changing the avatar voice must not create a session')
    report.avatarVoice = { default: 'Serena', saved: 'Maia', search: true, cancel: true, retained: true }
    assert.ok(!('interact' in restored.drafts))
    report.enginePanel = { leftOnly: true, xmaxEditOnly: true, viduModes: ['edit','avatar'], draftsRestored: true }
    assert.equal(await cards.count(), 0)
    await test('engine-vidu').click()
    await changeMode('avatar')
    const previewToggle = page.locator('.monitor-actions .el-switch__core')
    await previewToggle.click()
    await page.waitForFunction(async () => (await (await fetch('/api/settings')).json()).preview === false)
    await checkCharacter('zhiwei')
    assert.equal((await get('settings')).preview, false)
    await previewToggle.click()
    await page.waitForFunction(async () => (await (await fetch('/api/settings')).json()).preview === true)
    await checkCharacter('achen')
    await checkCharacter('wenzhou')
    await checkCharacter('achen', test('avatar-undo'))

    // A text example changes just the character's persona. Wait for the real
    // save and the form unlock before comparing the UI and the stored draft.
    const originalCharacter = await get('settings')
    const readPersonaAfter = async action => {
      const [response] = await Promise.all([
        page.waitForResponse(r => r.request().method() === 'PUT' && new URL(r.url()).pathname === '/api/settings'),
        action()
      ])
      assert.ok(response.ok(), 'Persona save failed')
      await dialog.waitFor({ state: 'hidden' })
      await page.waitForFunction(() => document.querySelector('[data-testid=prompt]')?.disabled === false)
      const current = await get('settings')
      assert.ok(current.prompt_mode === 'supplement' &&
        isDeepStrictEqual({ ...current, prompt: originalCharacter.prompt }, originalCharacter),
        'A persona action changed the portrait, voice, greeting, edit draft or other settings')
      assert.ok(await prompt.inputValue() === current.prompt, 'Persona shown does not match the saved text')
      assert.equal(assetWrites, writesBeforeCharacters)
      assert.equal(credentialWrites, 0)
      assert.equal(sessionRequests, 0)
      return current.prompt
    }
    const shortcuts = ['companion', 'host', 'shopping', 'teacher']
    const examples = [...shortcuts, 'support', 'english', 'interview', 'travel']
    for (const id of shortcuts) assert.ok(await test('persona-' + id).isVisible())
    await test('persona-all').click()
    await test('persona-example-interview').waitFor()
    assert.deepEqual(await dialog.locator('[data-testid^="persona-example-"]')
      .evaluateAll(nodes => nodes.map(node => node.dataset.testid).sort()),
      examples.map(id => 'persona-example-' + id).sort())
    const [interview, teacher] = await Promise.all(['interview', 'teacher'].map(id =>
      test('persona-example-' + id).locator('span').textContent()))
    await capture('avatar-personas')
    const fromList = await readPersonaAfter(() => test('persona-example-interview').click())
    assert.ok(fromList.trim() && fromList === interview && fromList !== originalCharacter.prompt,
      'Full dialog example was not applied')
    assert.ok(await test('persona-undo').isVisible())
    assert.ok(!await test('avatar-undo').isVisible())
    const restoredPersona = await readPersonaAfter(() => test('persona-undo').click())
    assert.ok(restoredPersona === originalCharacter.prompt, 'Undo did not restore the character persona')
    assert.ok(await test('avatar-undo').isVisible())
    const fromShortcut = await readPersonaAfter(() => test('persona-teacher').click())
    assert.ok(fromShortcut === teacher && fromShortcut !== fromList && fromShortcut !== originalCharacter.prompt,
      'Shortcut example was not applied')
    assert.equal(await test('persona-teacher').getAttribute('aria-pressed'), 'true')
    await capture('avatar-persona-applied')
    const rewritten = await readPersonaAfter(async () => {
      await prompt.press('Control+End')
      await page.keyboard.insertText('！')
    })
    assert.ok(rewritten === fromShortcut + '！', 'The applied persona must remain editable')
    assert.equal(await test('persona-teacher').getAttribute('aria-pressed'), 'false')
    const afterRewrite = await readPersonaAfter(() => test('persona-undo').click())
    assert.ok(afterRewrite === originalCharacter.prompt, 'Persona undo failed after a manual edit')
    assert.equal(await card('achen').getAttribute('aria-pressed'), 'true')
    assert.equal((await get('status')).state, 'idle')
    report.avatarPersonas = { shortcuts: shortcuts.length, examples: examples.length, edited: true,
      undoRestored: true, otherSettingsUnchanged: true }
    await test('engine-xmax').click()
    await checkDraft('xmax', 'full', fullPrompt)
    const assets = await get('assets')
    assert.ok(assets.length === 1 && assets[0].id === saved.image_id, 'Built-in choices changed the user library')
    assert.equal(assetWrites, writesBeforeCharacters)
    assert.equal(credentialWrites, 0)
    report.avatarCharacters = { count: 4, manualUndo: true, characterUndo: true, previewOff: true, libraryUnchanged: true }
    report.engineRow = { buttons: 3, oneRow: true, flashAccessible: true, libraryRemoved: true }
    assert.equal((await get('status')).state, 'idle')
    assert.equal(await test('pick-camera').count(), 1)
    const second = spawn(executablePath, args, { env, cwd: work, windowsHide: true, stdio: 'ignore' })
    await Promise.race([once(second, 'exit'), wait(6000)])
    assert.equal(second.exitCode, 0, 'single instance')
    report.processes = audit('live')
    assert.equal((await get('status')).state, 'idle')
    report.singleInstance = true
    await test('prompt').fill('测试关闭前保存草稿')
    const finished = once(processHandle, 'exit')
    if (built) await test('close').click()
    else spawn(executablePath, [...args, '--rolechange-stop'], { cwd: work, env, windowsHide: true, stdio: 'ignore' })
    await Promise.race([finished, wait(12000)])
    exited = processHandle.exitCode !== null
    assert.ok(exited)
    await wait(800)
    report.afterExit = audit('closed')
    assert.ok(!report.issues.length, JSON.stringify(report.issues))
    console.log(JSON.stringify(report))
  } finally {
    if (!exited) {
      try {
        const page = instance.windows()[0]
        if (page && !page.isClosed()) {
          await page.screenshot({ path: path.join(work, 'failed.png'), timeout: 3000 })
          console.log('Diagnostic screenshot in', work)
        }
      } catch {}
      await instance.close().catch(() => {})
    }
    fs.writeFileSync(path.join(root, 'build', edition + '-report.json'), JSON.stringify(report, null, 2))
  }
}
smoke().catch(error => { console.error(error); process.exitCode = 1 })
