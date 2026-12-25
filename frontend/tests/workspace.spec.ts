import { readFile } from 'node:fs/promises'
import { expect, test, type Page } from '@playwright/test'

const fixtureMap = process.env.MINDMAP_E2E_MAP
const uploadFixture = process.env.MINDMAP_E2E_UPLOAD
const uploadFixtureSecond = process.env.MINDMAP_E2E_UPLOAD_SECOND
const title = '浏览器验收 · 水循环'

async function download(page: Page, format: string) {
  await page.getByRole('button', { name: '导出', exact: true }).click()
  const pending = page.waitForEvent('download')
  await page.getByRole('button', { name: format, exact: true }).click()
  const artifact = await pending
  return readFile(await artifact.path())
}

test('library deletion confirms the exact affected maps and updates both lists', async ({ page }) => {
  const map = { id: 'm1', title: '复习笔记', revision: 2, job_id: 'job', source_names: ['课件.pdf'],
    created_at: '2026-12-01T00:00:00Z' }
  const deck = { id: 'd1', name: '课件.pdf', kind: 'pdf', index_status: 'ready', maps: [map] }
  const deleted: string[] = []
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (route.request().method() === 'DELETE') {
      deleted.push(url.pathname + url.search)
      return route.fulfill({ json: { deleted: true } })
    }
    if (url.pathname === '/api/auth/session') return route.fulfill({ json: { enabled: false } })
    if (url.pathname === '/api/maps') return route.fulfill({ json: [map, { ...map, id: 'm2', title: '单独删除', job_id: 'other' }] })
    if (url.pathname === '/api/presentations') return route.fulfill({ json: deleted.length < 2 ? [deck] : [] })
    if (url.pathname === '/api/jobs') return route.fulfill({ json: [] })
    return route.fulfill({ json: { ok: true, language: 'zh', mode: 'independent', detail: 'standard' } })
  })
  await page.goto('/library')
  await page.getByRole('button', { name: '删除导图 单独删除' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button', { name: '取消' }).click()
  expect(deleted).toEqual([])
  await page.getByRole('button', { name: '删除导图 单独删除' }).click()
  await dialog.getByRole('button', { name: '确认删除' }).click()
  await expect(page.getByRole('button', { name: '删除导图 单独删除' })).toHaveCount(0)
  await page.getByRole('button', { name: '课件资料库' }).click()
  await page.getByRole('button', { name: '删除课件 课件.pdf' }).click()
  await expect(dialog.getByText('复习笔记')).toBeVisible()
  const confirm = dialog.getByRole('button', { name: '确认删除' })
  await expect(confirm).toBeDisabled()
  await dialog.getByRole('checkbox').check()
  await confirm.click()
  await expect(page.getByRole('button', { name: '删除课件 课件.pdf' })).toHaveCount(0)
  expect(deleted).toEqual(['/api/maps/m2?revision=2', '/api/presentations/d1?map_ids=m1'])
  await page.getByRole('button', { name: '导图库' }).click()
  await expect(page.getByRole('button', { name: '删除导图 复习笔记' })).toHaveCount(0)
})

test('group headings show descendant sources and can become content nodes', async ({ page }) => {
  const leaf = (id: string, title: string) => ({ id, title, body: '', latex: '', children: [], sources: ['ref'] })
  const root = { ...leaf('root', '实验'), children: [{
    ...leaf('stage', '准备阶段'), kind: 'group', sources: [],
    children: [leaf('a', '检查'), leaf('b', '校准')],
  }] }
  const record = { id: 'test', title: '实验', revision: 1, warnings: [], content: { root, positions: {}, collapsed: [] } }
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/auth/session') return route.fulfill({ json: { enabled: false } })
    if (path === '/api/maps/test/sources') return route.fulfill({ json: [
      { id: 'ref', filename: '实验.pdf', locator: '第 1 页', kind: 'pdf', page: 1, document_id: 'd' },
    ] })
    if (path === '/api/maps/test') return route.fulfill({ json: record })
    if (path === '/api/maps' || path === '/api/jobs') return route.fulfill({ json: [] })
    return route.fulfill({ json: { ok: true, language: 'zh', mode: 'independent', detail: 'standard' } })
  })
  await page.goto('/workspace?map=test')
  const heading = page.locator('.topic-group[aria-label="准备阶段"]')
  await heading.click()
  const inspector = page.getByRole('dialog', { name: '节点详情' })
  await expect(inspector.locator('.group-children span')).toHaveText(['检查', '校准'])
  await expect(inspector.locator('.source-title')).toHaveCount(1)
  await expect(inspector.getByLabel('说明')).toHaveCount(0)
  await heading.getByRole('button', { name: '折叠分支' }).click()
  await expect(page.locator('.topic[aria-label="检查"]')).toHaveCount(0)
  await inspector.getByRole('button', { name: '转换为知识节点' }).click()
  await expect(inspector.getByLabel('说明')).toBeVisible()
  await inspector.getByRole('button', { name: '转换为结构节点' }).click()
  await expect(heading).toBeVisible()
})

test('example map search, collapse, zoom, layout and responsive workbench', async ({ page }, info) => {
  await page.goto('/')
  await page.getByRole('button', { name: '编辑画布' }).click()
  await expect(page.getByRole('heading', { name: '学习科学' }).first()).toBeVisible()
  const inspector = page.getByRole('dialog', { name: '节点详情' })
  const workspace = page.getByRole('region', { name: '导图工作区' })
  await expect(inspector).toHaveCount(0)
  const fullWidth = (await workspace.boundingBox())!.width
  await expect(page.locator('.sidebar')).toHaveCSS('background-color', 'rgb(243, 243, 243)')
  await expect(page.locator('.canvas')).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await expect(page.locator('.brand-mark')).toHaveCSS('background-color', 'rgb(39, 84, 72)')
  await expect(page.locator('.topic.depth-0')).toHaveCSS('background-color', 'rgb(36, 76, 64)')
  const memory = page.locator('.topic[aria-label="记忆与提取"]')
  await expect(memory).toHaveCSS('background-color', 'rgb(235, 244, 239)')
  await expect(page.locator('.topic[aria-label="主动回忆"]')).toBeVisible()
  await memory.getByRole('button', { name: '折叠分支' }).click()
  await expect(page.locator('.topic[aria-label="主动回忆"]')).toHaveCount(0)
  await page.getByRole('textbox', { name: '查找节点' }).fill('主动回忆')
  await page.getByRole('button', { name: '主动回忆', exact: true }).click()
  await expect(page.locator('.topic[aria-label="主动回忆"]')).toBeVisible()
  await expect(inspector).toHaveCount(0)
  await page.getByRole('button', { name: '放大', exact: true }).click()
  await page.getByRole('button', { name: '自动布局' }).click()
  const svg = (await download(page, 'SVG 矢量图')).toString()
  expect(svg).toMatch(/<rect[^>]* fill="#fff"\/>/)
  expect(svg).toContain('fill="#255347"')
  expect(svg).toContain('fill="#ebf4ef"')
  expect(svg).toContain('stroke="#4b796a"')
  const png = await download(page, 'PNG 图片')
  expect(png.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a')
  await memory.click()
  await expect(inspector.getByRole('heading', { name: '记忆与提取' })).toBeVisible()
  expect((await workspace.boundingBox())!.width).toBe(fullWidth)
  const original = (await inspector.boundingBox())!
  const header = (await inspector.locator('.inspector-tabs').boundingBox())!
  const headerX = header.x + header.width * 0.7
  const headerY = header.y + header.height / 2
  await page.mouse.move(headerX, headerY)
  await page.mouse.down()
  await page.mouse.move(headerX - 100, headerY + 40, { steps: 4 })
  await page.mouse.up()
  const moved = (await inspector.boundingBox())!
  expect(moved.x).toBeCloseTo(original.x - 100)
  expect(moved.y).toBeCloseTo(original.y + 40)
  expect(moved.width).toBe(original.width)
  expect(moved.height).toBe(original.height)
  const resize = inspector.getByRole('button', { name: '调整节点详情窗口大小' })
  const before = (await inspector.boundingBox())!
  const grip = (await resize.boundingBox())!
  const x = grip.x + grip.width / 2
  const y = grip.y + grip.height / 2
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x - 80, y + 60, { steps: 4 })
  await page.mouse.up()
  await expect(inspector).toHaveCSS('width', `${before.width + 80}px`)
  await expect(inspector).toHaveCSS('height', `${before.height + 60}px`)
  expect((await workspace.boundingBox())!.width).toBe(fullWidth)
  await resize.press('ArrowRight')
  await resize.press('ArrowUp')
  await expect(inspector).toHaveCSS('width', `${before.width + 60}px`)
  await expect(inspector).toHaveCSS('height', `${before.height + 40}px`)
  await page.locator('.react-flow__pane').click({ position: { x: 12, y: 12 } })
  await expect(inspector).toBeVisible()
  await page.locator('.topic.depth-0').locator('..').press('Enter')
  await expect(inspector.getByRole('heading', { name: '学习科学' })).toBeVisible()
  await expect(inspector).toHaveCSS('width', `${before.width + 60}px`)
  await page.screenshot({ path: info.outputPath('workspace-detail-window.png') })
  await inspector.getByRole('button', { name: '关闭节点详情' }).click()
  await expect(inspector).toHaveCount(0)
  await page.screenshot({ path: info.outputPath('workspace-desktop.png') })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: '收起侧栏' }).click()
  await page.getByRole('button', { name: '适应画布' }).click()
  await page.locator('.topic.depth-0').click()
  await expect(inspector.getByRole('heading', { name: '学习科学' })).toBeInViewport()
  await page.screenshot({ path: info.outputPath('workspace-mobile-detail-window.png') })
  await resize.press('Escape')
  await expect(inspector).toHaveCount(0)
  await page.getByRole('button', { name: 'MindMap Agent 首页' }).click()
  await expect(page.getByRole('button', { name: '发送问题' })).toBeDisabled()
  await expect(page.getByRole('button', { name: '添加课件' })).toBeVisible()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
  expect(overflow).toBeFalsy()
  await page.screenshot({ path: info.outputPath('workspace-mobile.png'), fullPage: true })
})

test('browser upload creates and opens a real map after reporting progress', async ({ page }) => {
  test.skip(!uploadFixture, 'Set MINDMAP_E2E_UPLOAD to run an opt-in paid browser upload')
  await page.goto('/')
  await page.getByRole('button', { name: 'MindMap Agent 首页' }).click()
  const inputs = uploadFixtureSecond ? [uploadFixture!, uploadFixtureSecond] : [uploadFixture!]
  await page.getByLabel('上传课件', { exact: true }).setInputFiles(inputs)
  await page.getByRole('button', { name: '生成设置' }).click()
  await page.getByLabel('生成方式').selectOption('independent')
  await page.getByLabel('详细程度').selectOption('concise')
  const created = page.waitForResponse(response => response.url().endsWith('/api/jobs') && response.request().method() === 'POST')
  const eventStream = page.waitForResponse(response => response.url().endsWith('/events'))
  await page.getByRole('button', { name: '生成思维导图' }).click()
  expect((await created).status()).toBe(202)
  expect((await eventStream).headers()['content-type']).toContain('text/event-stream')
  await expect(page.locator('.job')).toContainText('导图已生成', { timeout: 35_000 })
  await page.getByRole('button', { name: `查看 ${inputs.length} 张导图` }).click()
  if (inputs.length > 1) {
    await expect(page).toHaveURL(/\/library\?folder=/)
    await expect(page.locator('.library-row')).toHaveCount(inputs.length)
    await page.locator('.library-row').first().click()
  }
  await expect(page.locator('.workspace-title p')).toContainText('课件思维导图')
  await expect(page.getByRole('textbox', { name: '标题' })).toBeVisible()
})

test('library groups a batch, keeps creation order, and opens the editor and folder from URLs', async ({ page }) => {
  const maps = [
    { id: 'early', job_id: 'one', title: '先生成的导图', source_names: ['早期.pdf'] },
    { id: 'a', job_id: 'batch', title: '第一张分图', source_names: ['课程A.pptx'] },
    { id: 'b', job_id: 'batch', title: '第二张分图', source_names: ['课程B.pptx'] },
    { id: 'late', job_id: 'two', title: '后生成的导图', source_names: ['后期.docx'] },
  ].map((map, index) => ({
    ...map, created_at: `2026-12-17T00:0${index}:00Z`, updated_at: '2026-12-30T00:00:00Z', revision: 1,
  }))
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/maps') return route.fulfill({ json: maps })
    if (path === '/api/maps/b/versions') return route.fulfill({ json: [] })
    if (path.endsWith('/sources') || path === '/api/jobs') return route.fulfill({ json: [] })
    if (path === '/api/maps/b') return route.fulfill({ json: {
      ...maps[2], warnings: [], content: {
        root: { id: 'root', title: maps[2].title, body: '', latex: '', sources: [], children: [] },
        positions: {}, collapsed: [],
      },
    } })
    if (path === '/api/health') return route.fulfill({ json: { ok: true } })
    return route.fulfill({ json: { language: 'zh', mode: 'independent', detail: 'standard' } })
  })
  await page.goto('/library')
  await expect(page.locator('.library-row strong')).toHaveText(['先生成的导图', '课程A', '后生成的导图'])
  await expect(page.locator('.folder-row .library-icon')).toHaveCSS('color', 'rgb(119, 101, 61)')
  await page.locator('.library-row').filter({ hasText: '课程A' }).click()
  await expect(page).toHaveURL(/\/library\?folder=batch$/)
  await expect(page.locator('.library-row strong')).toHaveText(['第一张分图', '第二张分图'])
  await page.getByRole('searchbox', { name: '搜索导图库' }).fill('课程B')
  await expect(page.locator('.library-row strong')).toHaveText(['第二张分图'])
  await page.locator('.library-row').click()
  await expect(page).toHaveURL(/\/workspace\?map=b$/)
  await expect(page.getByRole('heading', { name: '第二张分图' }).first()).toBeVisible()
  const inspector = page.getByRole('dialog', { name: '节点详情' })
  await expect(inspector).toHaveCount(0)
  await page.locator('.topic.depth-0').click()
  await expect(inspector.getByRole('textbox', { name: '标题' })).toHaveValue('第二张分图')
  await inspector.getByRole('button', { name: '版本', exact: true }).click()
  await expect(inspector.getByRole('heading', { name: '编辑记录' })).toBeVisible()
  await inspector.getByRole('button', { name: '节点详情', exact: true }).click()
  await expect(inspector.getByRole('textbox', { name: '标题' })).toHaveValue('第二张分图')
  await page.goBack()
  await expect(page).toHaveURL(/\/library\?folder=batch$/)
  await expect(page.locator('.library-row strong')).toHaveText(['第一张分图', '第二张分图'])
})

test('a generated map supports provenance, formula, drag, autosave, versions and four exports', async ({ page, request }) => {
  test.skip(!fixtureMap, 'Set MINDMAP_E2E_MAP to an original acceptance-test map')
  const endpoint = `/api/maps/${fixtureMap}`
  const initial = await (await request.get(endpoint)).json() as {
    revision: number; title: string; content: { root: { sources: string[] } }
  }
  await page.goto(`/?map=${fixtureMap}`)
  await expect(page.locator('.workspace-title h1')).toHaveText(initial.title)
  await page.locator('.topic.depth-0').click()
  const titleField = page.getByRole('textbox', { name: '标题' })
  await expect(titleField).toHaveValue(initial.title)
  const source = page.locator('.source-title').first()
  if (await source.getAttribute('aria-haspopup') === 'dialog') {
    const sources = await (await request.get(`${endpoint}/sources`)).json()
    const sourceId = initial.content.root.sources[0]
    const expected = sources.find((item: { id: string }) => item.id === sourceId)
    const label = expected.kind === 'pptx' ? '幻灯片预览' : expected.kind === 'docx' ? 'Word 预览' : 'PDF 预览'
    await source.click()
    const preview = page.getByRole('dialog', { name: label })
    await expect(preview.locator(expected.page ? `canvas[data-rendered-page="${expected.page}"]` : 'canvas[data-rendered-page]'))
      .toBeVisible({ timeout: 25_000 })
    if (expected.kind === 'docx') await expect(preview.locator('[aria-current="location"]')).toHaveAttribute('title', expected.locator)
    await expect(preview.getByRole('link', { name: '下载原课件' })).toBeVisible()
    await preview.getByRole('button', { name: /关闭.*预览/ }).click()
    await expect(preview).toHaveCount(0)
  } else {
    await source.click()
    await expect(page.getByRole('link', { name: '下载原课件' })).toBeVisible()
  }

  await titleField.fill(title)
  await titleField.press('Enter')
  await page.getByRole('textbox', { name: 'LaTeX 公式' }).fill('E=mc^2')
  await expect(page.locator('.inspector .formula svg')).toBeVisible({ timeout: 13_000 })
  await expect(page.locator('.save-status')).toContainText('已保存')
  await page.getByRole('button', { name: '关闭节点详情' }).click()
  const node = page.locator('.topic.depth-1').first()
  const draggedId = await node.locator('..').getAttribute('data-id')
  const point = await node.boundingBox()
  expect(point).not.toBeNull()
  const beforeDrag = await (await request.get(endpoint)).json()
  const x = point!.x + point!.width / 2
  const y = point!.y + point!.height / 2
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x + 70, y + 40, { steps: 3 })
  await page.mouse.up()
  await expect.poll(async () => {
    const state = await (await request.get(endpoint)).json()
    const position = state.content.positions[draggedId!]
    return Boolean(position && JSON.stringify(position) !== JSON.stringify(beforeDrag.content.positions[draggedId!]))
  }).toBe(true)
  await expect(page.locator('.save-status')).toContainText('已保存')

  await page.reload()
  await expect(page.locator('.workspace-title h1')).toHaveText(title)
  await page.locator('.topic.depth-0').click()
  await expect(titleField).toHaveValue(title)
  await expect(page.locator('.inspector .formula svg')).toBeVisible()
  const svg = await download(page, 'SVG 矢量图')
  expect(svg.toString()).toContain('<svg')
  expect(svg.toString()).toContain('浏览器验收')
  expect(svg.toString()).toContain('<path')
  const png = await download(page, 'PNG 图片')
  expect(png.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a')
  const md = await download(page, 'Markdown 大纲')
  expect(md.toString()).toContain('E=mc^2')
  expect(md.toString()).toContain('来源')
  const json = await download(page, 'JSON 数据')
  const exported = JSON.parse(json.toString())
  expect(exported.root.latex).toBe('E=mc^2')
  expect(exported.sources.length).toBeGreaterThan(0)

  await page.getByRole('button', { name: '版本', exact: true }).click()
  await page.getByRole('button', { name: `恢复版本 ${initial.revision}`, exact: true }).click()
  await page.getByRole('button', { name: '确认恢复' }).click()
  await expect(titleField).toHaveValue(initial.title)
  await expect(page.getByRole('status')).toContainText('已恢复版本')
})

test('a real AI preview applies only to the selected branch', async ({ page, request }) => {
  test.skip(!fixtureMap || process.env.MINDMAP_E2E_AI !== '1', 'Enable the opt-in paid AI branch test')
  const endpoint = `/api/maps/${fixtureMap}`
  const baseline = await (await request.get(endpoint)).json()
  await page.goto(`/?map=${fixtureMap}`)
  await expect(page.locator('.workspace-title h1')).toHaveText(baseline.title)
  await page.locator('.topic.depth-1').first().click()
  await page.getByRole('button', { name: 'AI 修改分支' }).click()
  await page.getByRole('textbox', { name: 'AI 修改要求' }).fill('Rename the selected branch to Quick Review and express its core point in one short review sentence. Retain the source.')
  const response = page.waitForResponse(response => response.url().endsWith('/ai') && response.request().method() === 'POST')
  await page.getByRole('button', { name: '生成修改预览' }).click()
  const preview = await response
  expect(preview.ok()).toBeTruthy()
  const proposed = await preview.json()
  expect(proposed.branch.id).toBe(baseline.content.root.children[0].id)
  expect((await (await request.get(endpoint)).json()).revision).toBe(baseline.revision)
  await page.getByRole('button', { name: '应用修改' }).click()
  await expect.poll(async () => (await (await request.get(endpoint)).json()).revision).toBe(baseline.revision + 1)
  const saved = await (await request.get(endpoint)).json()
  expect(saved.content.root.children[0]).toEqual(proposed.branch)
  expect(saved.content.root.children.slice(1)).toEqual(baseline.content.root.children.slice(1))
  await page.getByRole('button', { name: '版本', exact: true }).click()
  await page.getByRole('button', { name: `恢复版本 ${baseline.revision}`, exact: true }).click()
  await page.getByRole('button', { name: '确认恢复' }).click()
  await expect(page.getByRole('status')).toContainText('已恢复版本')
})

