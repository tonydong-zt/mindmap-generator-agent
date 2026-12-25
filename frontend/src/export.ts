import { colors, edgePath, mapPalette, radialLayout, tones } from './layout'
import { mathSvg } from './math'
import { flatten, type Content, type KnowledgeNode, type Source } from './model'

const escape = (text: string) => text.replace(/[&<>"']/g, value => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;',
})[value] ?? value)
const markdown = (text: string) => text.replace(/[\\`*_\[\]<>#]/g, '\\$&')

export function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function nodeMarkdown(node: KnowledgeNode, sources: Map<string, Source>, depth = 1): string {
  const heading = '#'.repeat(Math.min(6, depth))
  const refs = node.sources.flatMap(id => {
    const source = sources.get(id)
    return source ? [`${markdown(source.filename)} · ${markdown(source.locator)}`] : []
  })
  return [
    `${heading} ${markdown(node.title)}`, node.body && markdown(node.body),
    node.latex && ('$$\n' + node.latex + '\n$$'), refs.length && ('来源 · ' + [...new Set(refs)].join(' / ')),
    ...node.children.map(child => nodeMarkdown(child, sources, depth + 1)),
  ].filter(Boolean).join('\n\n')
}

async function draw(content: Content) {
  const items = radialLayout(content)
  const byId = new Map(items.map(item => [item.node.id, item]))
  const minX = Math.min(...items.map(item => item.point.x - item.width / 2)) - 44
  const maxX = Math.max(...items.map(item => item.point.x + item.width / 2)) + 44
  const minY = Math.min(...items.map(item => item.point.y - item.height / 2)) - 44
  const maxY = Math.max(...items.map(item => item.point.y + item.height / 2 + (item.node.latex ? 27 : 0))) + 44
  const width = Math.ceil(maxX - minX)
  const height = Math.ceil(maxY - minY)
  const edges = items.map(item => {
    const parent = item.parent ? byId.get(item.parent) : undefined
    return parent ? `<path d="${edgePath(parent.point, item.point)}" fill="none" stroke="${colors[item.branch]}" stroke-opacity=".65" stroke-width="2"/>` : ''
  }).join('')
  const nodes = await Promise.all(items.map(async item => {
    const { node, point, width: w, height: h, branch } = item
    const x = point.x - w / 2
    const y = point.y - h / 2
    const color = branch === -1 ? mapPalette.export.root : colors[branch]
    const group = node.kind === 'group' && branch !== -1
    const fill = branch === -1 ? color : group ? '#f8faf9' : tones[branch]
    let equation = ''
    if (node.latex) {
      try {
        const svg = await mathSvg(node.latex)
        const viewBox = (svg.getAttribute('viewBox') ?? '').split(/\s+/).map(Number)
        const equationWidth = Math.min(w, Math.max(18, (viewBox[2] || 1) / (viewBox[3] || 1) * 20))
        svg.setAttribute('x', String(point.x - equationWidth / 2))
        svg.setAttribute('y', String(y + h + 4))
        svg.setAttribute('width', String(equationWidth))
        svg.setAttribute('height', '20')
        svg.setAttribute('color', mapPalette.export.formula)
        equation = svg.outerHTML
      } catch {
        equation = `<text x="${point.x}" y="${y + h + 17}" text-anchor="middle" font-size="11">${escape(node.latex.slice(0, 28))}</text>`
      }
    }
    const title = Array.from(node.title)
    const cutoff = item.depth === 0 ? 13 : 12
    const lines = title.length <= cutoff ? [title.join('')] : [
      title.slice(0, cutoff).join(''), title.slice(cutoff, cutoff * 2).join('') + (title.length > cutoff * 2 ? '…' : ''),
    ]
    const label = lines.map((line, index) => `<tspan x="${point.x}" y="${point.y + 5 + (index - (lines.length - 1) / 2) * 15}">${escape(line)}</tspan>`).join('')
    return `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${group ? 6 : 11}" fill="${fill}" stroke="${color}" stroke-opacity="${group ? 1 : .55}"/><text fill="${branch === -1 ? mapPalette.rootText : mapPalette.export.ink}" font-size="${branch === -1 ? 17 : 13}" font-weight="${group ? 800 : 600}" text-anchor="middle">${label}</text>${equation}`
  }))
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="${width}" height="${height}" viewBox="${minX} ${minY} ${width} ${height}" font-family="system-ui, sans-serif"><rect x="${minX}" y="${minY}" width="${width}" height="${height}" fill="${mapPalette.export.paper}"/>${edges}${nodes.join('')}</svg>`
  return { svg: new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }), width, height }
}

export async function exportMap(format: 'json' | 'md' | 'png' | 'svg', content: Content, sources: Source[]) {
  const filename = content.root.title.replace(/[<>:"/\\|?*]/g, '_') || 'mindmap'
  const index = new Map(sources.map(source => [source.id, source]))
  if (format === 'json') {
    const ids = new Set(flatten(content.root).flatMap(node => node.sources))
    const body = { schema_version: 1, ...content, sources: sources.filter(source => ids.has(source.id)) }
    download(new Blob([JSON.stringify(body, null, 2)], { type: 'application/json' }), filename + '.json')
    return
  }
  if (format === 'md') {
    download(new Blob([nodeMarkdown(content.root, index), '\n'], { type: 'text/markdown;charset=utf-8' }), filename + '.md')
    return
  }
  const graphic = await draw(content)
  if (format === 'svg') {
    download(graphic.svg, filename + '.svg')
    return
  }
  const url = URL.createObjectURL(graphic.svg)
  try {
    const image = new Image()
    image.src = url
    await image.decode()
    const scale = Math.min(2, 4096 / Math.max(graphic.width, graphic.height))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(graphic.width * scale))
    canvas.height = Math.max(1, Math.round(graphic.height * scale))
    const context = canvas.getContext('2d')
    if (!context) throw new Error('当前浏览器无法导出 PNG')
    context.drawImage(image, 0, 0, canvas.width, canvas.height)
    const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/png'))
    if (!blob) throw new Error('PNG 导出失败')
    download(blob, filename + '.png')
  } finally {
    URL.revokeObjectURL(url)
  }
}

