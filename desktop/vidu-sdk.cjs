'use strict'
const { createHash } = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')

// Match server.components.VIDU_WEB. Execute only the exact bytes verified here.
const file = 'modules/vidu-rtc/runtime/aliyun-rtc-sdk.js'
const sha256 = '8100338351ce622a1d25e26997247e55b09135f458b90e748995b357ce26e376'

function readViduSdk(root) {
  const target = path.join(root, file)
  try {
    const info = fs.lstatSync(target)
    if (info.isFile() && info.size === 968769 &&
        path.relative(path.join(fs.realpathSync(root), file), fs.realpathSync(target)) === '') {
      const bytes = fs.readFileSync(target)
      if (createHash('sha256').update(bytes).digest('hex') === sha256) return bytes
    }
  } catch {
    // Never surface local filesystem paths in a media error.
  }
  throw Error('Vidu 实时编辑组件缺失或校验失败，请重新准备视频组件。')
}

module.exports = { readViduSdk }
