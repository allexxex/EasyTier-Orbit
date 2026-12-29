import { readFileSync, appendFileSync, readdirSync } from 'node:fs'
import assert from 'node:assert/strict'

const ui = new URL('../../backend/internal/webui/dist/', import.meta.url)
const showcase = new URL('../preview/index.html', import.meta.url)
const read = (url) => readFileSync(url, 'utf8')
const scripts = readdirSync(new URL('assets/', ui)).filter((file) => file.endsWith('.js'))
const js = scripts.map((file) => read(new URL('assets/' + file, ui))).join('')
const file = read(showcase)
assert.ok(js.includes('/api/admin/'))
assert.ok(!js.includes('room-preview-') && !js.includes('方块生存服'))
assert.ok(file.includes('room-preview-') && !file.includes('/api/admin/'))
assert.doesNotMatch(file, /<(link|script)[^>]+(href|src)="(?!data:)/)
const notices = ['vue', '@lucide/vue', '@fontsource-variable/inter'].map(
  (name) => name + '\n' + read(new URL('../node_modules/' + name + '/LICENSE', import.meta.url))
)
const comment = '\n<!--\n' + notices.join('\n\n').replaceAll('--', '—') + '\n-->\n'
for (const target of [new URL('index.html', ui), showcase]) {
  if (!read(target).endsWith(comment)) appendFileSync(target, comment)
}
console.log('PASS production / preview separation and license notices')
