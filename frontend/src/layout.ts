import { hierarchy, tree } from 'd3-hierarchy'
import type { Content, KnowledgeNode, Point } from './model'

export const mapPalette = {
  rootText: '#fff',
  canvas: { root: '#244c40', ink: '#263c32', grid: '#cbd4ca' },
  export: { root: '#255347', ink: '#22372f', formula: '#233a33', paper: '#fff' },
}
export const colors = ['#4b796a', '#6c759e', '#a57856', '#967092', '#728450', '#67828e']
export const tones = ['#ebf4ef', '#eff0f7', '#f8f0e7', '#f6eef5', '#f0f4e8', '#eaf2f4']

export type Placement = {
  node: KnowledgeNode
  point: Point
  depth: number
  branch: number
  parent: string | null
  width: number
  height: number
}

export function radialLayout(content: Content): Placement[] {
  const hidden = new Set(content.collapsed)
  const root = hierarchy(content.root, node => hidden.has(node.id) ? [] : node.children)
  const first = root.children ?? []
  const count = first.length || 1
  const sector = 2 * Math.PI / count
  const total = root.descendants().length
  const radius = Math.max(234, count * 31, Math.sqrt(total) * 43)
  const start = count === 4 ? -Math.PI / 4 : -Math.PI / 2
  const placements: Placement[] = [{
    point: content.positions[root.data.id] ?? { x: 0, y: 0 },
    node: root.data, parent: null, branch: -1, depth: 0, width: 170, height: 68,
  }]

  first.forEach((branch, index) => {
    const branchRoot = hierarchy(branch.data, node => hidden.has(node.id) ? [] : node.children)
    const arranged = tree<KnowledgeNode>().size([sector * 0.82, 1])(branchRoot)
    const center = start + sector * index
    const density = Math.max(1, branchRoot.leaves().length / (3.7 + 9 / count))
    arranged.eachBefore(item => {
      const depth = item.depth + 1
      const angle = item.depth === 0 ? center : center + item.x - sector * 0.41
      const distance = radius + item.depth * 201 * Math.sqrt(density)
      const point = content.positions[item.data.id] ?? {
        x: distance * Math.cos(angle),
        y: distance * Math.sin(angle) * 0.82,
      }
      placements.push({
        point, node: item.data, parent: item.parent?.data.id ?? root.data.id,
        depth, branch: index % colors.length, width: depth === 1 ? 152 : 142,
        height: item.data.kind === 'group' ? 36 : depth === 1 ? 52 : 42,
      })
    })
  })
  return placements
}

export function edgePath(a: Point, b: Point): string {
  const middle = (a.x + b.x) / 2
  return `M ${a.x},${a.y} C ${middle},${a.y} ${middle},${b.y} ${b.x},${b.y}`
}

