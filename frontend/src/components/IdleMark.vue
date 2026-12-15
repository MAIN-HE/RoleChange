<script setup lang="ts">
// A fixed point-cloud emblem. It never receives video or reference image data.
function portrait() {
  const strokes = Array.from({ length: 8 }, () => '')
  const bell = (u: number) => Math.exp(-u * u)
  const turn = 1.01
  // Width and front/back depth at the hairline, brow, eyes, mouth, jaw and chin.
  const shape = [
    [0, 0, -16, -16], [3, 16, 6, -34], [9, 30, 20, -48],
    [19, 41, 35, -58], [31, 47, 44, -63], [45, 49, 48, -64],
    [58, 48, 49, -62], [65, 47, 52, -59], [72, 46, 48, -58],
    [82, 46, 50, -51], [95, 42, 53, -40], [101, 41, 53, -30],
    [111, 38, 54, -20], [116, 37, 53, -17], [122, 34, 51, -10],
    [134, 26, 56, 12], [139, 17, 53, 26], [142, 0, 43, 43]
  ]
  function at(y: number, axis: number) {
    const i = Math.max(1, shape.findIndex(row => row[0] >= y))
    const [a, b] = [shape[i - 1], shape[i]]
    return a[axis] + (b[axis] - a[axis]) * ((y - a[0]) / (b[0] - a[0]))
  }
  for (let y = 1; y < 142; y += 2.1) {
    const breadth = at(y, 1)
    const front = at(y, 2), back = at(y, 3)
    const count = Math.max(8, Math.round(1.57 * breadth))
    for (let col = 0; col < count; col++) {
      const a = Math.PI * ((col + 0.5) / count - 0.5) - turn
      const x = Math.sin(a) * breadth
      const u = Math.abs(x)
      const eyelids = -8 * bell((y - 74) / 6) * bell((u - 20) / 11)
      const ridge = 5 * bell((y - 65) / 6) * bell((u - 19) / 15)
      const cheek = 6 * bell((y - 86) / 11) * bell((u - 29) / 14)
      const nose = (14 * bell((y - 91) / 5.7) + 9 * bell((y - 84) / 14)) * bell(x / 9)
      const lips = (6 * bell((y - 108) / 3.5) + 5 * bell((y - 115) / 3)) * bell(x / 15)
      const depth = (front + back + Math.cos(a) * (front - back)) / 2
      const z = depth + (a > -1.55 ? eyelids + ridge + cheek + nose + lips : 0)
      const px = x * Math.cos(turn) + z * Math.sin(turn) + 107
      const py = y + 23 + z * .055
      const opacity = 2.3 + Math.sin(a + turn) * 2.7 - (y - 75) / 45 + (ridge + cheek + eyelids + lips) * .75
      const layer = Math.max(0, Math.min(7, Math.round(opacity)))
      strokes[layer] += 'M' + px.toFixed(1) + ' ' + py.toFixed(1) + 'h.01'
    }
  }
  return strokes
}
const paths = portrait()
</script>

<template>
  <svg class="idle-mark" viewBox="0 0 220 190" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="scan" x1="0" y1="0" x2="1" y2="0">
        <stop stop-color="currentColor" stop-opacity="0" />
        <stop offset=".50" stop-color="currentColor" />
        <stop offset="1" stop-color="currentColor" stop-opacity="0" />
      </linearGradient>
    </defs>
    <g stroke="currentColor" stroke-width="1.3">
      <path d="M27 36v-14h14m138 0h14v14M27 154v14h14m138 0h14v-14" opacity=".52" />
      <path d="M27 91v8M193 91v8M106 22h8M106 168h8" opacity=".25" />
    </g>
    <g stroke="currentColor" stroke-linecap="round">
      <path v-for="(d, i) in paths" :key="i" :d="d" :stroke-width="1.18 + i * .115" :opacity=".18 + i * .10" />
    </g>
    <path d="M8 95h204" stroke="url(#scan)" stroke-width=".85" opacity=".8" />
  </svg>
</template>
