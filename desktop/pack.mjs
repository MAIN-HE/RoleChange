/** Portable x64 layout. Only allowlisted resources, no developer profile or build caches. */
import fs from 'node:fs'
import { createHash } from 'node:crypto'
import path from 'node:path'
import { createPackage } from '@electron/asar'
import { rcedit } from 'rcedit'
import { readViduSdk } from './vidu-sdk.cjs'
import './icon.mjs'

const desktop = import.meta.dirname
const root = path.dirname(desktop)
const build = path.join(root, 'build')
const shell = path.join(build, 'asar-input')
const electron = path.join(desktop, 'node_modules/electron/dist')
const pkg = JSON.parse(fs.readFileSync(path.join(desktop, 'package.json')))
const light = process.argv.includes('--external')
const app = path.join(build, light ? 'RoleChange-Setup' :
  (process.argv.includes('--staged') ? 'RoleChange-Staged' : 'RoleChange'))
const core = path.join(app, 'resources/core')
const presets = JSON.parse(fs.readFileSync(path.join(root, 'server/avatar_presets.json'), 'utf8'))
const voices = JSON.parse(fs.readFileSync(path.join(root, 'server/avatar_voices.json'), 'utf8'))
for (const role of presets) {
  if (!/^[a-z]+$/.test(role.id) || !Object.hasOwn(voices, role.voice)) throw Error('Invalid bundled avatar')
  const portrait = fs.readFileSync(path.join(root, 'server/portraits', role.id + '.png'))
  if (createHash('sha256').update(portrait).digest('hex') !== role.sha256) throw Error('Avatar image mismatch')
}
if (!fs.readFileSync(path.join(root, 'frontend/public/author-wechat.png')).equals(
  fs.readFileSync(path.join(root, 'frontend/dist/author-wechat.png')))) throw Error('Authorization QR image mismatch')
if (!light) readViduSdk(root)
const copy = (src, dest, filter) => fs.cpSync(src, dest, {
  recursive: true, filter: (p, d) => {
    if (fs.lstatSync(p).isSymbolicLink()) throw Error('Cannot package a link: ' + p)
    return !filter || filter(p, d)
  }
})
for (const dest of [shell, app]) {
  if (fs.existsSync(dest)) {
    if (path.dirname(fs.realpathSync(dest)) !== fs.realpathSync(build) ||
        fs.lstatSync(dest).isSymbolicLink() || !fs.existsSync(path.join(dest, 'RoleChange.build'))) {
      throw Error('Unrecognized build folder: ' + dest)
    }
    fs.rmSync(dest, { recursive: true })
  }
  fs.mkdirSync(dest, { recursive: true })
  fs.writeFileSync(path.join(dest, 'RoleChange.build'), pkg.version)
}
copy(electron, app, p => path.basename(p) !== 'default_app.asar' &&
  (path.basename(path.dirname(p)) !== 'locales' || ['en-US.pak', 'zh-CN.pak', 'zh-TW.pak'].includes(path.basename(p))))
for (const name of ['main.cjs', 'preload.cjs', 'setup.cjs', 'setup-preload.cjs', 'setup.html', 'icon.ico',
  'vidu-sdk.cjs', 'vidu-worker.cjs', 'vidu-preload.cjs', 'vidu-media.html', 'vidu-media.js',
  'vidu-avatar.html', 'vidu-avatar.js']) {
  copy(path.join(desktop, name), path.join(shell, name))
}
const { name, productName, version, main } = pkg
fs.writeFileSync(path.join(shell, 'package.json'), JSON.stringify({ name, productName, version, main }))
await createPackage(shell, path.join(app, 'resources/app.asar'))
const executable = path.join(app, 'RoleChange.exe')
fs.renameSync(path.join(app, 'electron.exe'), executable)
await rcedit(executable, {
  icon: path.join(shell, 'icon.ico'), 'file-version': version, 'product-version': version,
  'version-string': { ProductName: productName, CompanyName: productName, FileDescription: 'RoleChange · AI 实时角色替换',
    InternalName: productName, OriginalFilename: 'RoleChange.exe', LegalCopyright: 'RoleChange' }
})
copy(path.join(root, 'frontend/dist'), path.join(core, 'frontend/dist'))
copy(path.join(root, 'server'), path.join(core, 'server'), p => p === path.join(root, 'server') || p.endsWith('.py'))
copy(path.join(root, 'server/avatar_voices.json'), path.join(core, 'server/avatar_voices.json'))
copy(path.join(root, 'server/avatar_presets.json'), path.join(core, 'server/avatar_presets.json'))
for (const { id } of presets) {
  const relative = path.join('server/portraits', id + '.png')
  copy(path.join(root, relative), path.join(core, relative))
}
copy(path.join(root, 'runtime'), path.join(core, 'runtime'), p => {
  const file = path.basename(p)
  if (light && (/^pyvirtualcam($|-)/i.test(file) ||
    (path.dirname(p) === path.join(root, 'runtime') && /^msvcp140/i.test(file)))) return false
  return !['__pycache__', '.lock', 'bin', 'Scripts', 'tests'].includes(file) &&
    !/\.pyc$|\.whl$|^opencv_videoio_ffmpeg.*\.dll$/i.test(file)
})
for (const id of ['vidu-rtc', 'xmax-rtc']) {
  const relative = path.join('modules', id)
  copy(path.join(root, relative), path.join(core, relative), p => {
    const file = path.basename(p)
    if (['.build', '__pycache__'].includes(file)) return false
    if (light && id === 'vidu-rtc' && file.toLowerCase().endsWith('.js')) return false
    // Xmax's notices folder also ships a vendor SDK header. Install that with
    // the official SDK, keeping the plain-text copyright notices in both builds.
    if (light && file === 'agora' && path.basename(path.dirname(p)) === 'licenses') return false
    return !light || !file.endsWith('.dll') || file.startsWith('rolechange_')
  })
}
if (!light) readViduSdk(core)
const camera = path.join('modules', 'virtual-camera')
for (const file of ['Elevate.ps1','Manage-Camera.ps1','Install.bat','Uninstall.bat',
  'UnityCaptureFilter64.dll','UnityCaptureFilter32.dll','WinDevices.exe','THIRD_PARTY_NOTICES.txt']) {
  copy(path.join(root, camera, file), path.join(core, camera, file))
}
for (const file of ['requirements.txt', 'frontend/NOTICE.txt']) {
  copy(path.join(root, file), path.join(core, file))
}
for (const file of ['user.md', 'avatar.md', 'installation.md', 'dependencies.md', 'devices.md', 'rtc.md', 'architecture.md']) {
  copy(path.join(root, 'docs', file), path.join(app, 'docs', file))
}
for (const file of ['Install-Components.bat', 'Stop-RoleChange.bat']) copy(path.join(root, 'scripts', file), path.join(app, file))
copy(path.join(root, 'scripts/components.ps1'), path.join(core, 'components.ps1'))
if (light) fs.writeFileSync(path.join(core, 'portable.txt'), pkg.version)
fs.writeFileSync(path.join(app, '使用说明.txt'), '\ufeff' + (light
  ? '完整解压到可写目录，打开 RoleChange.exe。首次点击「下载并准备」，完成后会自动进入工作台。\r\n' +
    '如果暂时跳过，重新打开程序可继续准备。网络受限时请查看 docs/dependencies.md。\r\n'
  : '此目录供本机使用，包含视频组件，未取得全部第三方再分发许可前请勿转发。\r\n') +
  '双击 RoleChange.exe 启动。保持整个目录完整。点右上角「使用教程」查看图文步骤，详细说明见 docs/user.md。在左侧选择视频引擎后，点击「引擎配置」设置密钥、画质和虚拟摄像头。\r\n' +
  '已包含 RoleChange Camera 安装文件。解压和「下载并准备」不会注册设备。新电脑首次使用请在 Vidu 或 Xmax 的「引擎配置」中点「安装 RoleChange Camera」和「确认安装」，同意 Windows 管理员提示，选中对应输出并保存。已检测到该设备可跳过。\r\n' +
  'Xmax 仅支持实时编辑。Vidu 提供实时编辑和实时互动。编辑需要摄像头，互动使用数字人和麦克风，每次启动需单独授权，建议戴耳机。\r\n' +
  '在 Vidu「实时互动」中点击内置角色可一键选择形象、音色、人设和开场白。「本地模型」仅展示配置和微信授权入口。\r\n' +
  '点「角色设定」旁的「人设示例」可选择八种对话风格。选用示例只修改人设文字，可编辑和撤销。\r\n' +
  '在实时编辑的「替换要求」处点击示例即可填入提示词。点击「全部示例」查看八种方案，选好后可修改或撤销。\r\n' +
  '选择素材和保存设置不会启动收费会话。点击开始并确认后可能产生费用，停止后如需核对请查看服务商控制台。\r\n')
console.log('Built ' + executable)
