import assert from 'node:assert/strict'
import { createServer } from 'vite'
import { chromium } from 'playwright'

const server = await createServer({ server: { port: 5190, strictPort: true } })
await server.listen()
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/api/**', route => route.fulfill({ status: 401, contentType: 'application/json', body: '{}' }))
  await page.goto('http://localhost:5190')
  await page.locator('.auth-community-entry').waitFor()
  for (const [width, height] of [[1366,768], [1280,720], [1920,1080]]) {
    await page.setViewportSize({width,height})
    for (const locale of ['zh-Hant','zh-Hans','en']) {
      await page.locator('#language-select').selectOption(locale)
      const layout = await page.evaluate(() => {
        const bounds = selector => document.querySelector(selector).getBoundingClientRect()
        const nav = bounds('.auth-community-entry'), create = bounds('#auth-switch'), forgot = bounds('#forgot-password')
        const contact = bounds('.auth-contact')
        return {
          navVisible: nav.top >= 0 && nav.bottom < 90 && nav.right <= innerWidth && nav.left > innerWidth / 2,
          sameRow: Math.abs(create.top-forgot.top)<1,
          equalSize: Math.abs(create.width-forgot.width)<1 && create.height===forgot.height,
          contactVisible: contact.bottom <= innerHeight,
          sameStyle: getComputedStyle(document.querySelector('#auth-switch')).backgroundColor === getComputedStyle(document.querySelector('#forgot-password')).backgroundColor,
        }
      })
      assert(Object.values(layout).every(Boolean), JSON.stringify({width,height,locale,...layout}))
    }
  }
  assert.equal(await page.locator('.auth-contact a').getAttribute('href'),'mailto:contact@imr-online.com')
  await page.locator('#auth-switch').click()
  assert(await page.locator('#auth-email-field').isVisible())
  assert(!(await page.locator('#forgot-password').isVisible()))
  await page.locator('#auth-switch').click()
  await page.locator('#forgot-password').click()
  assert(await page.locator('#account-email-dialog').isVisible())
  await page.keyboard.press('Escape')
  await page.setViewportSize({width:1366,height:768})
  await page.locator('#language-select').selectOption('zh-Hant')
  await page.locator('.auth-visual img').evaluate(img => img.decode())
  if (process.env.IMR_AUTH_SCREENSHOT) await page.screenshot({path:process.env.IMR_AUTH_SCREENSHOT})
  assert.deepEqual(errors,[])
  console.log('Login layout: top-right navigation, equal-width secondary actions, mail link, registration and recovery passed in three locales and desktop sizes.')
} finally { await browser.close(); await server.close() }
