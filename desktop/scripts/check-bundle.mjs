import { fileURLToPath } from 'node:url'
import { readFileSync, readdirSync } from 'node:fs'
const path = (rel) => fileURLToPath(new URL(rel, import.meta.url))
const assets = readdirSync(path('../dist/assets')).filter((f) => f.endsWith('.js'))
for (const file of assets) {
  if (
    /orbit-demo|orbit-showcase|roomsAdminRequest|protected\.example\.test|play\.example\.test|周末生存服/.test(
      readFileSync(path('../dist/assets/' + file), 'utf8'),
    )
  )
    throw Error('preview data in desktop build')
}
