import { chromium } from 'playwright-core'
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
const dir = 'src-tauri/icons'
mkdirSync(dir, { recursive: true })
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const page = await browser.newPage({ viewport: { width: 256, height: 256 } })
  await page.setContent(
    '<style>*{margin:0;padding:0}svg{display:block}</style>' + readFileSync('src/orbit.svg', 'utf8'),
  )
  const png = await page.screenshot({ omitBackground: true })
  writeFileSync(dir + '/icon.png', png)
  const ico = Buffer.alloc(22)
  ico.writeUInt16LE(1, 2)
  ico.writeUInt16LE(1, 4)
  ico.writeUInt16LE(1, 10)
  ico.writeUInt16LE(32, 12)
  ico.writeUInt32LE(png.length, 14)
  ico.writeUInt32LE(22, 18)
  writeFileSync(dir + '/icon.ico', Buffer.concat([ico, png]))
} finally {
  await browser.close()
}
