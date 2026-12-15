// node tests/portable.cjs — exercise the actual portable ZIP and first-run wizard.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const crypto = require('node:crypto')
const { createRequire } = require('node:module')
const { once } = require('node:events')
const { isDeepStrictEqual } = require('node:util')
const { execFileSync } = require('node:child_process')
const { setTimeout: delay } = require('node:timers/promises')

const root = path.resolve(__dirname, '..')
const { listPackage, extractFile } = createRequire(path.join(root, 'desktop/package.json'))('@electron/asar')
const build = path.join(root, 'build')
const archive = path.join(build, 'RoleChange-win-x64.zip')
const tests = path.join(build, 'tests')
fs.mkdirSync(tests, { recursive: true })
assert.equal(fs.realpathSync(tests), tests)
const work = fs.mkdtempSync(path.join(tests, '便携 离线-'))
const appDir = path.join(work, 'RoleChange-Setup')
const core = path.join(appDir, 'resources', 'core')
const profile = path.join(work, 'Profile')
const local = path.join(profile, 'Local')
const roaming = path.join(profile, 'Roaming')
const temp = path.join(work, 'Temp')
const cache = path.join(local, 'RoleChange', 'components')
const screenshots = path.join(root, 'docs', 'screenshots')
for (const folder of [local, roaming, temp, screenshots]) fs.mkdirSync(folder, { recursive: true })

// Playwright creates its own tracing folder on launch, even with tracing off.
process.env.TEMP = process.env.TMP = temp
const { _electron: electron } = require('../desktop/node_modules/playwright-core')
const system = path.join(process.env.SystemRoot, 'System32')
const env = {
  USERPROFILE: profile, LOCALAPPDATA: local, APPDATA: roaming, TEMP: temp, TMP: temp,
  PATH: [system, process.env.SystemRoot, path.join(system, 'WindowsPowerShell', 'v1.0')].join(';'),
  HTTP_PROXY: 'http://127.0.0.1:1', HTTPS_PROXY: 'http://127.0.0.1:1', NO_PROXY: '127.0.0.1,localhost'
}
for (const key of ['SystemRoot', 'WINDIR', 'COMSPEC', 'PATHEXT', 'SystemDrive', 'ProgramData',
  'ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432', 'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS']) {
  if (process.env[key]) env[key] = process.env[key]
}

const report = { passed: false, archive: path.basename(archive), offlineCache: [], launches: [], errors: [] }
const webRuntime = 'modules/vidu-rtc/runtime/aliyun-rtc-sdk.js'
const webCache = 'rtc/vidu/aliyun-rtc-sdk-7.1.9.js'
const components = [
  'components.ready',
  'runtime/Lib/site-packages/pyvirtualcam/__init__.py',
  'runtime/Lib/site-packages/pyvirtualcam/_native_windows_unity_capture.cp312-win_amd64.pyd',
  'modules/vidu-rtc/runtime/AliRTCSdk.dll',
  webRuntime,
  'modules/xmax-rtc/runtime/XmaxSDK.dll',
  'modules/xmax-rtc/runtime/agora_rtc_sdk.dll',
]
const fixtureHashes = {
  'pyvirtualcam.zip': '761f8d25e96d7987e0c383ac144bd5d314b9d4edee07e844f057dfb6c8ddb6da',
  'rtc/vidu/aliyun-artc-7.6.0.zip': '5b2d2f5ca7055de5dab1486b6c635abaad02e7ab0137c68b95183523d3585266',
  [webCache]: '8100338351ce622a1d25e26997247e55b09135f458b90e748995b357ce26e376',
  'rtc/xmax/xmax-sdk-2.2.1.zip': '368ca2cd02dc8baa6ef20438d67ef926c6b952952292029453113b7424cd4f1a',
}
const cachedFiles = new Map()
// Compare the exact text rendered by the packaged app across independent launches.
let installedPrompt
let installedCharacter
let installedPersona

function checkCharacter(settings) {
  const draft = settings.mode === 'avatar' ? settings : settings.drafts.avatar
  assert.ok(draft.provider === 'vidu' && draft.image_id === installedCharacter.sha256 &&
    draft.prompt === installedCharacter.persona && draft.prompt_mode === 'supplement' &&
    settings.avatar_voice === installedCharacter.voice && settings.avatar_greeting === installedCharacter.greeting,
    'Packaged character was not restored completely')
}

async function digest(file) {
  const hash = crypto.createHash('sha256')
  for await (const part of fs.createReadStream(file)) hash.update(part)
  return hash.digest('hex')
}

async function prepare() {
  report.sha256 = (await digest(archive)).toUpperCase()
  assert.equal(report.sha256, fs.readFileSync(archive + '.sha256', 'utf8').trim().toUpperCase())
  execFileSync(path.join(system, 'tar.exe'), ['-xf', archive, '-C', work],
    { cwd: work, env, timeout: 150000, windowsHide: true })
  assert.ok(fs.statSync(path.join(appDir, 'RoleChange.exe')).isFile())
  report.version = fs.readFileSync(path.join(core, 'portable.txt'), 'ascii').trim()
  assert.equal(report.version, require('../desktop/package.json').version)
  const voiceFile = 'server/avatar_voices.json'
  const voiceBytes = fs.readFileSync(path.join(core, voiceFile))
  assert.ok(voiceBytes.equals(fs.readFileSync(path.join(root, voiceFile))), 'Packaged avatar voices must match the source')
  const voices = JSON.parse(voiceBytes.toString('utf8'))
  report.avatarVoiceCount = Object.keys(voices).length
  assert.equal(report.avatarVoiceCount, 56)
  assert.equal(voices.Serena.name, '苏瑶')
  assert.equal(voices.Maia.name, '四月')
  assert.equal(voices['Liora Mira'].name, '清欢')
  const presetFile = 'server/avatar_presets.json'
  const presetBytes = fs.readFileSync(path.join(core, presetFile))
  assert.ok(presetBytes.equals(fs.readFileSync(path.join(root, presetFile))), 'Packaged characters must match the source')
  const characters = JSON.parse(presetBytes.toString('utf8'))
  assert.equal(characters.length, 4)
  for (const [id, voice] of Object.entries({ xiaoman: 'Serena', zhiwei: 'Maia', achen: 'Ethan', wenzhou: 'Harvey' })) {
    const item = characters.find(character => character.id === id)
    assert.ok(item && item.voice === voice && item.persona?.trim() && item.greeting?.trim(), 'Incomplete character')
    const file = 'server/portraits/' + id + '.png'
    const bytes = fs.readFileSync(path.join(core, file))
    assert.ok(bytes.equals(fs.readFileSync(path.join(root, file))), 'Packaged portrait differs from the source')
    assert.ok(crypto.createHash('sha256').update(bytes).digest('hex') === item.sha256, 'Portrait checksum mismatch')
    assert.ok(bytes.length > 24 && bytes.toString('hex', 0, 8) === '89504e470d0a1a0a' &&
      bytes.readUInt32BE(16) === item.width && bytes.readUInt32BE(20) === item.height, 'Invalid portrait dimensions')
  }
  installedCharacter = characters.find(item => item.id === 'zhiwei')
  report.avatarCharacterCount = characters.length
  const qr = fs.readFileSync(path.join(core, 'frontend/dist/author-wechat.png'))
  assert.ok(qr.equals(fs.readFileSync(path.join(root, 'frontend/public/author-wechat.png'))),
    'The packaged contact image must be the original QR code')
  report.authorQrVerified = true
  const sourceGuide = path.join(root, 'frontend/public/guide')
  const packagedGuide = path.join(core, 'frontend/dist/guide')
  const screenshotsIn = folder => fs.readdirSync(folder, { withFileTypes: true })
    .filter(file => file.isFile() && /\.png$/i.test(file.name)).map(file => file.name).sort()
  const guideImages = screenshotsIn(sourceGuide)
  assert.ok(guideImages.length, 'The source guide must have local screenshots')
  assert.deepEqual(screenshotsIn(packagedGuide), guideImages, 'The portable guide image list is incomplete')
  for (const name of guideImages) {
    const bytes = fs.readFileSync(path.join(packagedGuide, name))
    assert.ok(bytes.toString('hex', 0, 8) === '89504e470d0a1a0a' &&
      bytes.equals(fs.readFileSync(path.join(sourceGuide, name))), 'Packaged guide image missing or altered: ' + name)
  }
  report.guideImagesVerified = guideImages.length
  assert.ok(components.every(file => !fs.existsSync(path.join(core, file))))
  const asar = path.join(appDir, 'resources/app.asar')
  assert.ok(!listPackage(asar).some(file => /aliyun-rtc-sdk/i.test(file)))
  for (const file of ['vidu-sdk.cjs', 'vidu-worker.cjs', 'vidu-preload.cjs', 'vidu-media.html', 'vidu-media.js',
    'vidu-avatar.html', 'vidu-avatar.js']) {
    assert.ok(extractFile(asar, file).equals(fs.readFileSync(path.join(root, 'desktop', file))), file)
  }
  report.viduWorkerPackaged = true
  report.cleanExtraction = true
  report.unicodePathWithSpace = /[\u4e00-\u9fff]/.test(work) && work.includes(' ')
  for (const [file, expected] of Object.entries(fixtureHashes)) {
    const source = path.join(build, 'cache', file)
    const dest = path.join(cache, file)
    assert.ok(fs.lstatSync(source).isFile(), 'Missing offline fixture ' + file)
    fs.mkdirSync(path.dirname(dest), { recursive: true })
    fs.copyFileSync(source, dest, fs.constants.COPYFILE_EXCL)
    assert.equal(await digest(dest), expected, 'Offline fixture checksum mismatch')
    cachedFiles.set(dest, fs.statSync(dest).mtimeMs)
    report.offlineCache.push(file)
  }
}

async function workspace(instance, step, timeout) {
  const deadline = Date.now() + timeout
  while (Date.now() < deadline) {
    const windows = instance.windows()
    if (step === 'restart') assert.ok(!windows.some(page => page.url().includes('setup.html')))
    const installer = windows.find(page => page.url().includes('setup.html'))
    if (step !== 'skip' && installer) {
      const failed = await installer.getByText('重新准备', { exact: true }).isVisible().catch(() => false)
      if (failed) throw Error(await installer.locator('#status').innerText())
    }
    const main = windows.find(page => /^http:\/\/127\.0\.0\.1:\d+\//.test(page.url()))
    if (main) {
      await main.getByText('本地服务已连接').waitFor({ timeout: 20000 })
      return main
    }
    assert.equal(instance.process().exitCode, null, 'Desktop exited before opening the workspace')
    await delay(150)
  }
  throw Error('Workspace timeout during ' + step)
}

async function exercise(step) {
  const result = { stage: step, engines: {} }
  report.launches.push(result)
  const instance = await electron.launch({
    executablePath: path.join(appDir, 'RoleChange.exe'), args: [], cwd: work, env, timeout: 30000,
  })
  const child = instance.process()
  let sessionRequests = 0
  let assetWrites = 0
  let credentialWrites = 0
  try {
    const inspect = page => {
      page.on('pageerror', err => report.errors.push(err.name))
      page.on('request', request => {
        const url = new URL(request.url())
        if (url.pathname === '/api/start') sessionRequests++
        if (url.pathname.startsWith('/api/assets') && request.method() !== 'GET') assetWrites++
        if (url.pathname.endsWith('/config') && request.method() !== 'GET') credentialWrites++
        if (['https:', 'http:'].includes(url.protocol) && url.hostname !== '127.0.0.1')
          report.errors.push('Unexpected external page request')
      })
    }
    instance.on('window', inspect)
    instance.windows().forEach(inspect)
    const first = await instance.firstWindow({ timeout: 25000 })
    if (step !== 'restart') {
      await first.waitForURL(url => url.protocol === 'file:' && url.pathname.endsWith('/setup.html'),
        { timeout: 20000 })
      await first.locator('#start').waitFor({ timeout: 12000 })
      await first.locator('#skip').waitFor({ timeout: 12000 })
      result.setupShown = true
      if (step === 'skip') {
        await first.evaluate(() => document.fonts.ready.then(() => true))
        await first.screenshot({ path: path.join(screenshots, 'setup.png') })
      }
      await first.locator(step === 'skip' ? '#skip' : '#start').click({ timeout: 10000 })
    } else {
      await first.waitForURL(url => url.hostname === '127.0.0.1', { timeout: 20000 })
      result.setupShown = false
    }
    const page = await workspace(instance, step, ['install', 'upgrade', 'repair'].includes(step) ? 150000 : 20000)
    const origin = new URL(page.url())
    assert.ok(![7890, 18099, 18500].includes(Number(origin.port)))
    result.loopbackPort = Number(origin.port)
    const get = uri => page.evaluate(async endpoint => {
      const response = await fetch('/api/' + endpoint)
      if (!response.ok) throw Error('API HTTP ' + response.status)
      return response.json()
    }, uri)
    result.state = (await get('status')).state
    assert.equal(result.state, 'idle')
    const initial = await get('settings')
    assert.equal(initial.camera, '')
    const checkPicker = async active => {
      const picker = page.locator('.engine-picker')
      const controls = page.locator('.engine-picker > button')
      assert.deepEqual(await controls.evaluateAll(buttons => buttons.map(button => button.dataset.testid).sort()),
        ['engine-local', 'engine-vidu', 'engine-xmax'])
      assert.deepEqual(await page.locator('.engine-picker > button[aria-pressed=true]')
        .evaluateAll(buttons => buttons.map(button => button.dataset.testid)), ['engine-' + active])
      const local = page.getByTestId('engine-local')
      assert.ok(await local.getByText('本地算力', { exact: true }).isVisible())
      assert.equal(await local.getAttribute('title'), '本地部署 · 本地算力')
      assert.ok(await picker.evaluate(node => {
        const buttons = [...node.querySelectorAll(':scope > button')]
        const row = node.getBoundingClientRect()
        const boxes = buttons.map(button => button.getBoundingClientRect())
        return node.scrollWidth <= node.clientWidth + 1 && boxes.every((box, i) =>
          box.height > 0 && box.width > 0 && Math.abs(box.top - boxes[0].top) <= 1 &&
          Math.abs(box.height - boxes[0].height) <= 1 && box.left >= row.left - 1 && box.right <= row.right + 1 &&
          (!i || box.left >= boxes[i - 1].right - 1) && buttons[i].scrollWidth <= buttons[i].clientWidth + 1 &&
          buttons[i].scrollHeight <= buttons[i].clientHeight + 1)
      }), 'Portable engine picker does not fit on one row')
      assert.equal(await page.getByTestId('library').count(), 0)
      assert.equal(await page.getByRole('button', { name: /素材库/, includeHidden: true }).count(), 0)
      assert.equal(await page.getByRole('dialog', { name: /素材库/, includeHidden: true }).count(), 0)
    }
    await checkPicker(initial.provider)
    const assetRequests = await page.evaluate(() => performance.getEntriesByType('resource')
      .map(entry => new URL(entry.name).pathname).filter(path => path.startsWith('/api/assets')))
    assert.ok(assetRequests.includes('/api/assets/selected') && !assetRequests.includes('/api/assets'),
      'Portable startup must load only the current draft references')
    result.selectedAssetsOnly = true
    result.engineRow = true
    result.localComputeLabel = true
    assert.equal((await get('assets')).length, 0)
    assert.ok(fs.existsSync(path.join(local, 'RoleChange', 'rolechange.sqlite3')))
    const ready = step !== 'skip'
    for (const id of ['vidu', 'xmax']) {
      const { configured, media_ready, model, sdk_version, adaptive_quality, models, manual_quality } = await get(id + '/config')
      result.engines[id] = { configured, media_ready }
      if (id === 'xmax') {
        assert.equal(model, 'x2.2')
        assert.equal(sdk_version, '2.2.1')
        assert.equal(adaptive_quality, true)
        assert.deepEqual(models, ['x2.2', 'x2.2-flash'])
        assert.equal(manual_quality, true)
        Object.assign(result.engines[id], { model, sdk_version, adaptive_quality, models, manual_quality })
      }
      assert.equal(configured, false, id + ' must have no key')
      assert.equal(media_ready, ready, id + ' component probe')
    }
    for (const file of components) assert.equal(fs.existsSync(path.join(core, file)), ready, file)
    if (step === 'skip') {
      // The guide and its images must also work before either RTC SDK is installed.
      const guide = page.getByTestId('guide')
      let unexpected = 0
      const inspectGuide = request => {
        const url = new URL(request.url())
        if (!['http:', 'https:'].includes(url.protocol)) return
        if (url.origin !== origin.origin || request.method() !== 'GET' ||
          (url.pathname.startsWith('/api/') && url.pathname !== '/api/status')) unexpected++
      }
      page.on('request', inspectGuide)
      try {
        await page.getByTestId('guide-open').click()
        await guide.waitFor()
        for (const section of ['start', 'config', 'avatar']) {
          if (section !== 'start') await page.getByTestId('guide-nav-' + section).click()
          await page.waitForFunction(id => {
            const selected = document.querySelector('[data-testid="guide-nav-' + id + '"]')
            const img = document.querySelector('[data-testid="guide-shot"] img')
            return selected?.getAttribute('aria-current') === 'page' && img?.complete && img.naturalWidth > 0
          }, section)
          assert.ok(await page.getByTestId('guide-shot').locator('img').evaluate(img => {
            const url = new URL(img.currentSrc)
            return url.origin === location.origin && /^\/guide\/.+\.png$/i.test(url.pathname)
          }), 'Portable guide image is not local: ' + section)
        }
        await page.getByTestId('guide-close').click()
        await guide.waitFor({ state: 'hidden' })
      } finally {
        page.off('request', inspectGuide)
      }
      assert.equal(unexpected, 0, 'The guide must not initiate API or external requests')
      assert.ok(isDeepStrictEqual(await get('settings'), initial), 'The guide changed the initial workspace')
      assert.ok(components.every(file => !fs.existsSync(path.join(core, file))), 'Guide triggered component setup')
      result.guideWithoutComponents = true
    }
    const selected = { provider: 'xmax', xmax_model: 'x2.2-flash', xmax_adaptive: false,
      xmax_uplink: 2, xmax_downlink: 4, resolution: '1080p' }
    const voice = page.getByTestId('avatar-voice')
    if (!ready || step === 'install') assert.equal((await get('settings')).avatar_voice, 'Serena')
    if (step === 'install') {
      assert.equal(await page.getByTestId('mode-interact').count(), 0)
      assert.equal(await page.locator('.engine-section [data-testid=settings]').count(), 1)
      await page.getByTestId('mode-avatar').click()
      assert.equal(await page.locator('[data-testid^="preset-"]').count(), 0)
      await page.getByTestId('settings').click()
      await voice.filter({ hasText: /苏瑶\s*Serena/ }).waitFor()
      await voice.click()
      await page.getByTestId('voice-option-Maia').click()
      await page.getByTestId('save-settings').click()
      await page.getByRole('dialog').waitFor({ state: 'hidden' })
      assert.equal((await get('settings')).avatar_voice, 'Maia')
      await page.getByTestId('prompt').fill('便携版数字人测试')
      await page.getByTestId('mode-edit').click()
      for (const name of ['engine-xmax', 'settings', 'xmax-flash', 'resolution-1080p', 'xmax-adaptive',
        'xmax-uplink-2', 'xmax-downlink-4', 'save-settings']) {
        await page.getByTestId(name).click({ timeout: 8000 })
      }
      await page.getByRole('dialog').waitFor({ state: 'hidden' })
      const prompt = page.getByTestId('prompt')
      assert.ok(await prompt.inputValue() === '', 'The initial edit prompt must be empty')
      assert.equal((await get('settings')).prompt_mode, 'supplement')
      await page.getByTestId('preset-outfit').click()
      await page.waitForFunction(() => document.querySelector('[data-testid=prompt]').value.trim().length > 0)
      installedPrompt = await prompt.inputValue()
      await page.waitForFunction(async text => {
        const response = await fetch('/api/settings')
        if (!response.ok) return false
        const settings = await response.json()
        return settings.prompt_mode === 'full' && settings.prompt === text
      }, installedPrompt)
    }
    if (ready) {
      const saved = await get('settings')
      for (const [key, value] of Object.entries(selected)) assert.equal(saved[key], value)
      assert.equal(saved.mode, 'edit')
      await checkPicker('xmax')
      for (const attribute of ['aria-label', 'title']) {
        assert.match(await page.getByTestId('engine-xmax').getAttribute(attribute) || '', /Xmax X2\.2 Flash/)
      }
      result.flashLabelRetained = true
      assert.ok(installedPrompt?.trim())
      assert.equal(saved.prompt_mode, 'full')
      assert.ok(saved.prompt === installedPrompt, 'Edit prompt changed across launches')
      assert.ok(await page.getByTestId('prompt').inputValue() === installedPrompt, 'Edit prompt did not render')
      assert(await page.getByTestId('preset-outfit').isVisible())
      assert.equal(sessionRequests, 0, 'Applying or restoring a preset must not start a session')
      result.promptPresetsRetained = true
      assert.ok(!('interact_source' in saved || 'interact' in saved.drafts))
      assert.equal(await page.getByTestId('mode-avatar').count(), 0)
      assert.equal(await page.getByTestId('xmax-edit').count(), 1)
      if (step === 'restart') checkCharacter(saved)
      else if (step === 'repair') {
        assert.ok(installedPersona?.trim() && saved.drafts.avatar.prompt === installedPersona &&
          saved.drafts.avatar.prompt_mode === 'supplement', 'Saved persona did not survive repair')
      } else assert.ok(saved.drafts.avatar.prompt === '便携版数字人测试', 'Manual avatar persona changed')
      assert.equal(saved.avatar_voice, 'Maia')
      result.avatarVoiceRetained = true
      assert.ok(!('microphone_consent' in saved))
      assert.ok(fs.existsSync(path.join(core, 'server/vidu_avatar.py')))
      assert.ok(!fs.existsSync(path.join(core, 'server/instruction.py')))
      result.xmaxEditOnly = true
      assert.ok(fs.existsSync(path.join(appDir, 'docs/avatar.md')))
      result.modeDraftsRetained = true
      result.xmaxSettingsRetained = true
      assert.equal(fs.readFileSync(path.join(core, 'components.ready'), 'ascii').trim(), report.version)
      assert.equal(await digest(path.join(core, webRuntime)), fixtureHashes[webCache])
      result.viduWebSdk = '7.1.9'
      const sdk = path.join(core, 'modules/xmax-rtc/runtime/XmaxSDK.dll')
      assert.equal(await digest(sdk), 'aea54e4d1b813591fa4b0f8f4f26a260bce2c6190a86bcdbf879bd1a4da8c76c')
      if (step === 'restart') {
        await page.getByTestId('engine-local').click()
        const form = page.getByTestId('local-form')
        await form.waitFor()
        await checkPicker('local')
        assert.equal(await page.locator('[data-testid=local-settings],[data-testid=local-qr]').count(), 0)
        const fields = form.locator('button')
        assert.equal(await fields.count(), 13)
        assert.ok(await fields.evaluateAll(buttons => buttons.every(button => button.disabled)))
        await fields.evaluateAll(buttons => {
          for (const button of buttons) button.dispatchEvent(new MouseEvent('click', { bubbles: true }))
        })
        const qr = page.getByTestId('author-qr')
        assert.ok(!await qr.isVisible())
        assert.equal(await page.getByRole('dialog').count(), 0)
        assert.deepEqual(await page.locator('button[data-testid^="local-"]:enabled')
          .evaluateAll(buttons => buttons.map(button => button.dataset.testid)), ['local-contact'])
        await page.getByTestId('local-contact').click()
        await qr.waitFor()
        await page.waitForFunction(() => document.querySelector('[data-testid=author-qr]')?.naturalWidth > 0)
        await page.getByTestId('local-close').click()
        await qr.waitFor({ state: 'hidden' })
        assert.ok(await form.isVisible())
        await page.getByTestId('engine-xmax').click()
        await form.waitFor({ state: 'hidden' })
        await checkPicker('xmax')
        assert.ok(JSON.stringify(await get('settings')) === JSON.stringify(saved), 'Local mode altered a saved draft')
        result.localContactOnly = true
      }
      // Retain each draft across a real exit: manual text to upgrade, a text
      // example to repair, then the complete character to the final launch.
      if (step === 'upgrade') {
        await page.getByTestId('engine-vidu').click()
        await page.getByTestId('mode-avatar').click()
        await page.waitForFunction(() => document.querySelector('[data-testid=persona-shopping]')?.disabled === false)
        const manual = await get('settings')
        assert.ok(manual.mode === 'avatar' && manual.prompt === '便携版数字人测试', 'Manual persona was not restored')
        const [response] = await Promise.all([
          page.waitForResponse(r => r.request().method() === 'PUT' && new URL(r.url()).pathname === '/api/settings'),
          page.getByTestId('persona-shopping').click()
        ])
        assert.ok(response.ok(), 'Portable persona save failed')
        await page.waitForFunction(() => document.querySelector('[data-testid=prompt]')?.disabled === false)
        const applied = await get('settings')
        installedPersona = await page.getByTestId('prompt').inputValue()
        assert.ok(installedPersona.trim() && installedPersona !== manual.prompt && applied.prompt === installedPersona &&
          applied.prompt_mode === 'supplement' && isDeepStrictEqual({ ...applied, prompt: manual.prompt }, manual),
          'Applying a portable persona should change only its text')
        await page.getByTestId('engine-xmax').click()
        await page.waitForFunction(async () => (await (await fetch('/api/settings')).json()).provider === 'xmax')
        const edited = await get('settings')
        assert.ok(edited.drafts.avatar.prompt === installedPersona && edited.prompt === installedPrompt &&
          edited.prompt_mode === 'full', 'Switching engines changed an edit or avatar draft')
        result.avatarPersonaSaved = true
      }
      if (step === 'repair' || step === 'restart') {
        await page.getByTestId('engine-vidu').click()
        await page.getByTestId('mode-avatar').click()
        const card = page.getByTestId('avatar-card-' + installedCharacter.id)
        await card.waitFor()
        await checkPicker('vidu')
        if (step === 'repair') {
          assert.ok(await page.getByTestId('prompt').inputValue() === installedPersona,
            'Saved persona not restored in the portable avatar workspace')
          result.avatarPersonaRestored = true
          await card.click()
        }
        await page.waitForFunction(async digest => {
          const current = await (await fetch('/api/settings')).json()
          return current.mode === 'avatar' && current.image_id === digest
        }, installedCharacter.sha256)
        checkCharacter(await get('settings'))
        assert.equal(await card.getAttribute('aria-pressed'), 'true')
        assert.ok(await page.getByTestId('prompt').inputValue() === installedCharacter.persona,
          'Packaged character persona not displayed')
        await page.getByTestId('settings').click()
        await voice.filter({ hasText: /四月\s*Maia/ }).waitFor()
        assert.ok(await page.getByTestId('avatar-greeting').inputValue() === installedCharacter.greeting,
          'Packaged character greeting not displayed')
        assert.equal((await get('settings')).avatar_voice, 'Maia')
        await page.getByTestId('cancel-settings').click()
        await page.getByRole('dialog').waitFor({ state: 'hidden' })
        await page.getByTestId('engine-xmax').click()
        await page.waitForFunction(async () => (await (await fetch('/api/settings')).json()).provider === 'xmax')
        checkCharacter(await get('settings'))
        assert.ok(await page.getByTestId('prompt').inputValue() === installedPrompt,
          'Character selection changed the edit prompt')
        result.avatarVoiceRestoredInPanel = true
        if (step === 'repair') result.avatarCharacterSelected = true
        else result.avatarCharacterRetained = true
      }
    }
    assert.equal(assetWrites, 0, 'Bundled characters must not upload or remove assets')
    assert.equal(credentialWrites, 0, 'Character and persona selection must not write credentials')
    assert.equal((await get('assets')).length, 0, 'Built-in choices must leave the user library empty')
    assert.equal(sessionRequests, 0, 'Voice selection and restoration must not create a session')
    assert.equal((await get('status')).state, 'idle')
    const closed = once(child, 'exit', { signal: AbortSignal.timeout(20000) })
    await page.getByTestId('close').click({ timeout: 8000 })
    const [code] = await closed
    result.exitCode = code
    assert.equal(code, 0)
    await delay(350)
    await assert.rejects(fetch(origin.origin + '/api/status', { signal: AbortSignal.timeout(2000) }),
      { name: 'TypeError' })
    result.backendClosed = true
    console.log('Portable:', JSON.stringify(result))
  } finally {
    if (child.exitCode === null) {
      const page = instance.windows()[0]
      if (page) await page.screenshot({ path: path.join(work, 'failure.png'), timeout: 3000 }).catch(() => {})
      await instance.close().catch(() => {})
    }
  }
}

async function run() {
  try {
    await prepare()
    await exercise('skip')
    await exercise('install')
    // Simulate a 1.5.1 portable installation that has only the native SDK.
    fs.writeFileSync(path.join(core, 'components.ready'), '1.5.1\n', 'ascii')
    const webFile = path.join(core, webRuntime)
    fs.unlinkSync(webFile)
    await exercise('upgrade')
    // A matching version and file length alone cannot authorize a modified script.
    const damaged = fs.readFileSync(webFile)
    damaged[damaged.length - 1] ^= 1
    fs.writeFileSync(webFile, damaged)
    await exercise('repair')
    await exercise('restart')
    for (const [file, stamp] of cachedFiles) assert.equal(fs.statSync(file).mtimeMs, stamp)
    report.cacheUnchanged = true
    assert.deepEqual(report.errors, [])
    assert.equal(fs.realpathSync(work), work)
    assert.equal(path.dirname(work), tests)
    assert.ok(path.basename(work).startsWith('便携 离线-'))
    fs.rmSync(work, { recursive: true, maxRetries: 5, retryDelay: 400 })
    report.passed = true
  } catch (error) {
    report.errors.push(error.name)
    console.error('Diagnostic directory:', work)
    throw error
  } finally {
    fs.writeFileSync(path.join(build, 'portable-report.json'), JSON.stringify(report, null, 2) + '\n')
  }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
