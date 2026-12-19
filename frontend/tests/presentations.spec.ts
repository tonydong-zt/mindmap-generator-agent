import { expect, test, type Page } from '@playwright/test'
import { fileURLToPath } from 'node:url'

const fixture = process.env.MINDMAP_E2E_PPTX
const pdfFixture = process.env.MINDMAP_E2E_PDF
const wordFixture = process.env.MINDMAP_E2E_DOCX
const animationFixture = process.env.MINDMAP_E2E_NATIVE_PPTX

async function upload(page: Page, path: string) {
  await page.goto('/presentations')
  await page.getByLabel('选择课件文件', { exact: true }).setInputFiles(path)
  const uploaded = page.waitForResponse(response => response.url().endsWith('/api/presentations') &&
    response.request().method() === 'POST')
  await page.getByRole('button', { name: '导入 1 份课件' }).click()
  const [deck] = await (await uploaded).json() as { id: string; name: string }[]
  await page.getByLabel('搜索范围').selectOption(deck.id)
  return deck.id
}

test('importing a PPTX searches by page and opens a live slide preview', async ({ page }, info) => {
  test.skip(!fixture, 'Set MINDMAP_E2E_PPTX to the original preview fixture')
  test.setTimeout(75_000)
  await page.route('**/api/presentations/*/player', route => route.fulfill({ status: 503, json: { detail: '放映服务未启用' } }))
  await upload(page, fixture!)
  await page.getByRole('searchbox', { name: '搜索课件内容' }).fill('地下水补给')
  const hit = page.getByRole('button', { name: /地下水.*第 2 页/ })
  await expect(hit).toBeVisible({ timeout: 15_000 })
  await hit.click()
  const preview = page.getByRole('dialog', { name: '幻灯片预览' })
  await expect(preview.locator('canvas[data-rendered-page="2"]')).toBeVisible({ timeout: 40_000 })
  await expect(preview.getByRole('navigation', { name: '幻灯片目录' })).toContainText('水的汇集')
  await expect(preview.getByRole('button', { name: /2 地下水 隐藏/ })).toHaveAttribute('aria-current', 'page')
  await preview.getByRole('button', { name: '下一张幻灯片' }).click()
  await expect(preview.locator('canvas[data-rendered-page="3"]')).toBeVisible()
  await preview.getByRole('button', { name: /4 地表径流/ }).click()
  await expect(preview.locator('canvas[data-rendered-page="4"]')).toBeVisible()
  await expect(preview.getByRole('button', { name: '下一张幻灯片' })).toBeDisabled()
  await page.screenshot({ path: info.outputPath('presentation-preview.png') })
  await page.keyboard.press('Escape')
  await expect(preview).toHaveCount(0)
  await expect(hit).toBeFocused()
})

test('PPT sends the cited page to the attached player and follows its current page', async ({ page }) => {
  const playerOrigin = 'http://127.0.0.1:8094'
  const deck = { id: 'ppt-player-test', name: '播放器验收.pptx', kind: 'pptx', page_count: 3,
    index_status: 'ready', preview_status: 'idle', slides: [1, 2, 3].map(number => ({ page: number, title: `页面 ${number}` })) }
  await page.route(/\/api\/presentations(?:\/|\?|$)/, route => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/player')) return route.fulfill({ json: { script_url: `${playerOrigin}/test-office.js`, config: {} } })
    if (url.pathname.endsWith('/search')) return route.fulfill({ json: [{ ...deck.slides[1], deck_id: deck.id, name: deck.name, kind: 'pptx' }] })
    return route.fulfill({ json: url.pathname.endsWith(deck.id) ? deck : [deck] })
  })
  await page.route('**/test-office.js', route => route.fulfill({ contentType: 'text/javascript', body: `
    const origin = new URL(document.currentScript.src).origin;
    window.DocsAPI = { DocEditor: class {
      constructor(id) {
        this.frame = document.createElement('iframe'); this.frame.src = origin + '/test-office-frame';
        document.getElementById(id).replaceWith(this.frame);
      }
      destroyEditor() { this.frame.remove(); }
    } };` }))
  await page.route('**/test-office-frame', route => route.fulfill({ contentType: 'text/html', body: `
    <!doctype html><body><script>
      const callbacks = {};
      let selected = 1;
      window.Asc = { plugin: {
        attachEditorEvent: (name, callback) => { callbacks[name] = callback; },
        executeMethod: (method, args, complete) => {
          if (method === 'GoToSlide') { selected = args[0]; complete(); }
          if (method === 'StartSlideShow') callbacks.onSlideShowBegin();
          if (method === 'GoToSlideInSlideShow') {
            if (selected !== args[0]) selected = args[0];
            callbacks.onSlideShowSlideChanged({ slideIndex: selected - 1 });
          }
        }
      } };
    </script><script src="/test-office-player.js"></script><script>window.Asc.plugin.init();</script></body>` }))
  await page.route('**/test-office-player.js', route => route.fulfill({ contentType: 'text/javascript',
    path: fileURLToPath(new URL('../../onlyoffice-player/player.js', import.meta.url)),
  }))
  await page.goto('/presentations')
  await page.getByRole('searchbox').fill('页面')
  await page.getByRole('button', { name: /页面 2.*第 2 页/ }).click()
  const dialog = page.getByRole('dialog', { name: '幻灯片预览' })
  await expect(dialog.locator('.office-stage')).toHaveAttribute('data-office-page', '2')
  await dialog.getByRole('button', { name: '下一张幻灯片' }).click()
  await expect(dialog.locator('.office-stage')).toHaveAttribute('data-office-page', '3')
  await dialog.getByRole('button', { name: '关闭幻灯片预览' }).click()
  await expect(dialog).toHaveCount(0)
})

test('ONLYOFFICE starts from the matched slide and plays a PowerPoint click animation', async ({ page, browser }) => {
  test.skip(!animationFixture, 'Set MINDMAP_E2E_NATIVE_PPTX to the local three-slide click-animation fixture')
  test.setTimeout(75_000)
  const session = await page.request.get('/api/auth/session')
  const accounts = session.ok() && (await session.json()).enabled
  const origin = new URL(session.url()).origin
  if (accounts) {
    const username = `ppt_${process.pid}_${Date.now().toString(36)}`
    const response = await page.request.post('/api/auth/register', {
      headers: { Origin: origin },
      data: { username, password: 'Disposable playback test password' },
    })
    expect(response.ok()).toBeTruthy()
  }
  const deckId = await upload(page, animationFixture!)
  await page.getByRole('searchbox', { name: '搜索课件内容' }).fill('MindMap Playback Test 2')
  const player = page.waitForResponse(response => response.url().endsWith(`/api/presentations/${deckId}/player`))
  await page.getByRole('button', { name: /第 2 页.*MindMap Playback Test 2/ }).click()
  const dialog = page.getByRole('dialog', { name: '幻灯片预览' })
  const stage = dialog.locator('.office-stage')
  await expect(stage).toHaveAttribute('data-office-page', '2', { timeout: 30_000 })

  async function redPixels() {
    const screenshot = await stage.screenshot()
    return page.evaluate(async data => {
      const picture = new Image()
      picture.src = `data:image/png;base64,${data}`
      await picture.decode()
      const canvas = document.createElement('canvas')
      canvas.width = picture.width
      canvas.height = picture.height
      const context = canvas.getContext('2d')!
      context.drawImage(picture, 0, 0)
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data
      let red = 0
      for (let index = 0; index < pixels.length; index += 4) {
        if (pixels[index] >= 220 && pixels[index + 1] < 45 && pixels[index + 2] < 45) red++
      }
      return red
    }, screenshot.toString('base64'))
  }

  expect(await redPixels()).toBeLessThan(400)
  const viewport = await stage.boundingBox()
  expect(viewport).not.toBeNull()
  await page.mouse.click(viewport!.x + viewport!.width / 2, viewport!.y + viewport!.height / 2)
  await expect.poll(redPixels).toBeGreaterThan(2000)
  await expect(stage).toHaveAttribute('data-office-page', '2')
  await dialog.getByRole('button', { name: '下一张幻灯片' }).click()
  await expect(stage).toHaveAttribute('data-office-page', '3')
  await dialog.getByRole('button', { name: '关闭幻灯片预览' }).click()
  await expect(dialog).toHaveCount(0)
  if (accounts) {
    const { script_url } = await (await player).json()
    const visitor = await browser.newContext({ baseURL: origin })
    try {
      const registered = await visitor.request.post('/api/auth/register', {
        headers: { Origin: origin },
        data: { username: `viewer_${process.pid}_${Date.now().toString(36)}`, password: 'Other disposable user password' },
      })
      expect(registered.ok()).toBeTruthy()
      expect((await visitor.request.get(`/api/presentations/${deckId}/player`)).status()).toBe(404)
      expect((await visitor.request.get(script_url)).status()).toBe(403)
    } finally { await visitor.close() }
  }
})

test('PDF search opens the original page and can turn to a scanned page', async ({ page }) => {
  test.skip(!pdfFixture, 'Set MINDMAP_E2E_PDF to the two-page preview fixture')
  test.setTimeout(75_000)
  await upload(page, pdfFixture!)
  const search = page.getByRole('searchbox')
  await search.fill('Evaporation')
  await page.getByRole('button', { name: /第 2 页.*Evaporation/ }).click({ timeout: 30_000 })
  const dialog = page.getByRole('dialog', { name: 'PDF 预览' })
  await expect(dialog.locator('canvas[data-rendered-page="2"]')).toBeVisible()
  await dialog.getByRole('button', { name: '上一页' }).click()
  await expect(dialog.locator('canvas[data-rendered-page="1"]')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await search.fill('Surface Runoff')
  await expect(page.getByRole('button', { name: /第 1 页.*Surface Runoff/i })).toBeVisible()
})

test('Word search resolves a table bookmark on the exact rendered page', async ({ page }) => {
  test.skip(!wordFixture, 'Set MINDMAP_E2E_DOCX to the two-page preview fixture')
  test.setTimeout(75_000)
  await upload(page, wordFixture!)
  await page.getByRole('searchbox').fill('岩石孔隙')
  const hit = page.getByRole('button', { name: /地下蓄水 · 表格 1.*岩石孔隙/ })
  await hit.click({ timeout: 20_000 })
  const dialog = page.getByRole('dialog', { name: 'Word 预览' })
  await expect(dialog.locator('canvas[data-rendered-page="2"]')).toBeVisible({ timeout: 40_000 })
  await expect(dialog.getByRole('button', { name: '表格 1', exact: true })).toHaveAttribute('aria-current', 'location')
  await expect(dialog.locator('.word-stage')).not.toHaveJSProperty('scrollTop', 0)
  await dialog.getByRole('button', { name: '段落 1', exact: true }).click()
  await expect(dialog.locator('canvas[data-rendered-page="1"]')).toBeVisible()
  await dialog.getByRole('button', { name: '下一页' }).click()
  await expect(dialog.locator('canvas[data-rendered-page="2"]')).toBeVisible()
  await dialog.getByRole('button', { name: '关闭课件预览' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(hit).toBeFocused()
})
