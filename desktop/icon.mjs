import { Resvg } from '@resvg/resvg-js'
import fs from 'node:fs'
import path from 'node:path'

const svg = fs.readFileSync(path.resolve(import.meta.dirname, '../frontend/public/logo.svg'))
const sizes = [16, 24, 32, 48, 64, 128, 256]
const header = Buffer.alloc(6 + 16 * sizes.length)
header.writeUInt16LE(1, 2)
header.writeUInt16LE(sizes.length, 4)
let offset = header.length
const icons = sizes.map((size, idx) => {
  const png = new Resvg(svg, { fitTo: { mode: 'width', value: size } }).render().asPng()
  const pos = 6 + idx * 16
  header[pos] = header[pos + 1] = size % 256
  header.writeUInt16LE(1, pos + 4)
  header.writeUInt16LE(32, pos + 6)
  header.writeUInt32LE(png.length, pos + 8)
  header.writeUInt32LE(offset, pos + 12)
  offset += png.length
  return png
})
fs.writeFileSync(path.resolve(import.meta.dirname, 'icon.ico'), Buffer.concat([header, ...icons]))
