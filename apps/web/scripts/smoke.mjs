import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdir, readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const project = new URL('../', import.meta.url)
const entries = Object.entries(JSON.parse(await readFile(new URL('package-lock.json', project), 'utf8')).packages)
const proto = entries.filter(([name]) => name.includes('node_modules/@proto.ui/'))
assert(proto.length > 3 && proto.every(([, entry]) => entry.version === '0.3.0-rc.1'))
const base = process.env.PEBBLE_SMOKE_URL || 'http://127.0.0.1:4173'
const preview = process.env.PEBBLE_SMOKE_URL ? null : spawn(process.execPath, ['node_modules/vite/bin/vite.js', 'preview', '--host', '127.0.0.1', '--port', '4173', '--strictPort'], { cwd: project, stdio: 'inherit' })
const screenshot = fileURLToPath(new URL('../../../docs/assets/usepebble-web.png', import.meta.url))
let browser
try {
  for (let attempt = 0; ; attempt++) {
    if (preview?.exitCode != null) throw new Error(`Preview exited (${preview.exitCode})`)
    if (await fetch(base).then(response => response.ok).catch(() => false)) break
    assert(attempt < 40, 'preview was not ready')
    await new Promise(resolve => setTimeout(resolve, 125))
  }
  if (process.env.PEBBLE_SMOKE_URL) {
    const health = await fetch(`${base}/healthz`).then(response => response.json())
    assert.equal(health.mode, 'mock', 'Bridge integration smoke only runs against mock mode')
  }
  browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined })
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, colorScheme: 'light' })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('console', event => { if (event.type() === 'error') errors.push(event.text()) })
  await page.goto(`${base}/?demo=1`)
  await page.getByRole('heading', { name: 'Bench Mac' }).waitFor()
  await page.getByRole('textbox', { name: 'Send text' }).waitFor()
  assert.equal(await page.getByRole('navigation', { name: 'HID channels' }).getByRole('button').count(), 4)
  await mkdir(new URL('../../../docs/assets/', import.meta.url), { recursive: true })
  await page.screenshot({ path: screenshot, fullPage: true, animations: 'disabled' })

  const rail = page.getByRole('switch', { name: 'Power rail' })
  assert.equal(await rail.getAttribute('aria-checked'), 'true')
  await rail.focus()
  await page.keyboard.press('Space')
  await page.getByText('Disabled TPS22918 rail', { exact: true }).first().waitFor()
  assert.equal(await rail.getAttribute('aria-checked'), 'false')
  await rail.click()
  await page.getByRole('button', { name: 'Pair', exact: true }).click()
  await page.getByRole('row', { name: /Opened pairing window/ }).waitFor()
  await page.getByRole('textbox', { name: 'Send text' }).fill('abc')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await page.getByRole('row', { name: /Typed 3 characters/ }).waitFor()
  await page.getByRole('button', { name: 'Move right' }).click()
  await page.getByRole('row', { name: /Moved the pointer/ }).waitFor()
  await page.getByRole('button', { name: 'Capture input' }).click()
  await page.keyboard.press('A')
  await page.getByRole('row', { name: /Pressed .*A/ }).waitFor()
  await page.locator('.sample-desktop').click()
  await page.getByRole('row', { name: /Tapped the viewport/ }).waitFor()
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Capture input' }).waitFor()
  await page.getByRole('button', { name: /Linux station/ }).click()
  await page.getByRole('heading', { name: 'Linux station' }).waitFor()

  await page.getByRole('tab', { name: 'Agent' }).click()
  await page.getByRole('textbox', { name: 'Agent task' }).fill('Check the receiver')
  await page.getByRole('button', { name: 'Dispatch task' }).click()
  await page.getByRole('row', { name: /Completed sample task: Check the receiver/ }).waitFor()
  await page.getByRole('tab', { name: 'Input' }).click()
  await page.getByRole('textbox', { name: 'Send text' }).waitFor()

  const recoveryTrigger = page.getByRole('button', { name: /Firmware & recovery/ })
  await recoveryTrigger.click()
  await page.getByRole('dialog', { name: /Firmware & recovery/ }).getByText('One-way UART').waitFor()
  await page.keyboard.press('Escape')
  await page.getByRole('dialog').waitFor({ state: 'hidden' })
  const appearance = page.getByRole('combobox', { name: 'Appearance' })
  await appearance.click()
  await page.getByRole('option', { name: 'Dark' }).click()
  await page.waitForFunction(() => document.documentElement.dataset.theme === 'dark')
  await page.setViewportSize({ width: 390, height: 844 })
  const widths = await page.evaluate(() => ({ page: document.documentElement.scrollWidth, viewport: innerWidth }))
  assert(widths.page <= widths.viewport, `Narrow viewport overflows: ${JSON.stringify(widths)}`)
  await page.getByText('About demo mode', { exact: true }).hover()
  await page.getByText('This session does not send commands to hardware.', { exact: true }).waitFor()
  assert.deepEqual(errors, [])
  console.log(`Demo smoke passed: 9 Proto UI families, 4 channels, HID, agent trace, recovery, theme, tooltip and narrow viewport. Browser errors: ${errors.length}.`)

  if (process.env.PEBBLE_SMOKE_URL) {
    await page.setViewportSize({ width: 1440, height: 1000 })
    await page.goto(base)
    await page.locator('.stream img').waitFor({ timeout: 8000 })
    await page.getByRole('button', { name: /CH3/ }).click()
    await page.waitForFunction(async () => (await (await fetch('/api/channels')).json()).active_channel === 3)
    await page.locator('.stream img[alt="Screen from CH3"]').waitFor()
    await page.getByRole('textbox', { name: 'Send text' }).fill('pebble smoke')
    const response = page.waitForResponse(resp => resp.url().endsWith('/api/channels/3/actions'))
    await page.getByRole('button', { name: 'Send', exact: true }).click()
    assert.equal((await response).status(), 200)
    assert.deepEqual(errors, [])
    console.log('Host bridge smoke passed: real HTTP channel selection, WebSocket PNG and HID action in bridge mock mode; browser errors: 0.')
  }
  console.log(`Screenshot: ${screenshot}`)
} finally {
  await browser?.close()
  preview?.kill()
}
