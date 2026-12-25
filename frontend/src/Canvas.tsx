import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import {
  Background, BaseEdge, Handle, Position, ReactFlow, useNodesState, useReactFlow,
  type Edge, type EdgeProps, type Node, type NodeProps,
} from '@xyflow/react'
import { ArrowDownToLine, ChevronDown, CircleHelp, Expand, Focus, Minus, Plus, Search, Workflow } from 'lucide-react'
import { colors, edgePath, mapPalette, radialLayout, tones, type Placement } from './layout'
import { Formula } from './math'
import { flatten, type Content, type Point } from './model'

type NodeData = { placement: Placement; chosen: boolean; match: boolean; folded: boolean; fold: (id: string) => void }
type FlowNode = Node<NodeData, 'topic'>
type MindEdge = Edge<{ color: string }, 'branch'>

function Topic({ data }: NodeProps<FlowNode>) {
  const { placement, chosen, match, fold, folded } = data
  const { node, depth, branch } = placement
  const root = branch < 0
  const theme = {
    '--node-ink': root ? mapPalette.canvas.root : colors[branch],
    '--node-fill': root ? mapPalette.canvas.root : tones[branch],
    '--node-text': root ? mapPalette.rootText : mapPalette.canvas.ink,
  } as CSSProperties
  return <div className={`topic depth-${depth} ${node.kind === 'group' ? 'topic-group' : ''} ${chosen ? 'topic-selected' : ''} ${match ? 'topic-match' : ''}`} style={theme}
    aria-label={node.title}>
    <Handle type="target" position={Position.Left} className="topic-handle" isConnectable={false} />
    <span className="topic-title" title={node.title}>{node.title}</span>
    {node.latex && <div className="topic-formula"><Formula latex={node.latex} /></div>}
    {node.children.length > 0 && <button type="button" className="fold nodrag nopan" aria-label={folded ? '展开分支' : '折叠分支'}
      onClick={event => { event.stopPropagation(); fold(node.id) }}>
      {folded ? <Plus size={13} /> : <Minus size={13} />}
    </button>}
    <Handle type="source" position={Position.Right} className="topic-handle" isConnectable={false} />
  </div>
}

function Branch({ id, sourceX, sourceY, targetX, targetY, data }: EdgeProps<MindEdge>) {
  return <BaseEdge id={id} path={edgePath({ x: sourceX, y: sourceY }, { x: targetX, y: targetY })}
    style={{ stroke: data?.color, strokeWidth: 1.8, opacity: 0.65 }} />
}

const nodeTypes = { topic: Topic }
const edgeTypes = { branch: Branch }
const formats = { png: 'PNG 图片', svg: 'SVG 矢量图', md: 'Markdown 大纲', json: 'JSON 数据' } as const

type Props = {
  content: Content
  selected: string | null
  mapId: string
  isExample: boolean
  draft: boolean
  onSelect: (id: string) => void
  onFold: (id: string) => void
  onDrag: (id: string, point: Point) => void
  onLayout: () => void
  onFind: (id: string) => void
  onExport: (format: keyof typeof formats) => Promise<void>
}

export function Canvas({ content, selected, mapId, isExample, draft, onSelect, onFold, onDrag, onLayout, onFind, onExport }: Props) {
  const flow = useReactFlow<FlowNode, MindEdge>()
  const [nodes, setNodes, onNodesChange] = useNodesState<FlowNode>([])
  const [query, setQuery] = useState('')
  const [exportOpen, setExportOpen] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [help, setHelp] = useState(false)
  const [zoom, setZoom] = useState(1)
  const placements = useMemo(() => radialLayout(content), [content])
  const matches = useMemo(() => query.trim() ? flatten(content.root).filter(node =>
    `${node.title} ${node.body} ${node.latex}`.toLowerCase().includes(query.trim().toLowerCase())) : [], [content.root, query])
  const edges: MindEdge[] = placements.flatMap(({ node, parent, branch }) => parent ? [{
    id: `edge-${node.id}`, type: 'branch', source: parent, target: node.id, data: { color: colors[branch] },
  }] : [])
  const fits = useRef('')
  const find = useRef('')
  const foldRef = useRef(onFold)
  foldRef.current = onFold
  useEffect(() => {
    setNodes(placements.map(placement => ({
      id: placement.node.id, type: 'topic',
      position: { x: placement.point.x - placement.width / 2, y: placement.point.y - placement.height / 2 },
      data: { placement, chosen: placement.node.id === selected,
        match: matches.some(node => node.id === placement.node.id), folded: content.collapsed.includes(placement.node.id),
        fold: id => foldRef.current(id) },
      style: { width: placement.width, height: placement.height },
      ariaLabel: placement.node.title,
    })))
  }, [placements, selected, matches, content.collapsed, setNodes])

  useEffect(() => {
    if (!nodes.length || fits.current === mapId) return
    fits.current = mapId
    const frame = requestAnimationFrame(() => {
      void flow.fitView({ padding: 0.15, maxZoom: 1.05, duration: 0 })
    })
    return () => cancelAnimationFrame(frame)
  }, [nodes.length, mapId, flow])

  useEffect(() => {
    if (!find.current) return
    const item = placements.find(placement => placement.node.id === find.current)
    if (!item) return
    find.current = ''
    void flow.setCenter(item.point.x, item.point.y, { zoom: Math.max(flow.getZoom(), 0.78), duration: 220 })
  }, [placements, selected, flow])

  function locate(id: string) {
    const item = placements.find(placement => placement.node.id === id)
    if (item) void flow.setCenter(item.point.x, item.point.y, { zoom: Math.max(flow.getZoom(), 0.78), duration: 220 })
    else find.current = id
    onFind(id)
    setQuery('')
  }

  async function exportFormat(format: keyof typeof formats) {
    setExportOpen(false)
    setExporting(true)
    try { await onExport(format) } finally { setExporting(false) }
  }

  return <section className="workspace" aria-label="导图工作区">
    <header className="workspace-head">
      <div className="workspace-title">
        <div className="map-icon"><Workflow size={19} /></div>
        <div><h1>{content.root.title}</h1><p>{isExample ? '交互示例' : draft ? '待核对草稿' : '课件思维导图'} <span>·</span> {flatten(content.root).length} 个节点</p></div>
      </div>
      <div className="workspace-actions">
        <div className="search-box">
          <Search size={17} />
          <input aria-label="查找节点" placeholder="查找节点" value={query} onChange={event => setQuery(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Escape') setQuery('')
              if (event.key === 'Enter' && matches.length) locate(matches[0].id)
            }} />
          {query.trim() && <div className="search-results">
            {matches.length ? matches.slice(0, 20).map(node => <button key={node.id} onClick={() => locate(node.id)}>{node.title}</button>)
              : <span>没有匹配的节点</span>}
          </div>}
        </div>
        <div className="export-wrap">
          <button className="secondary icon-label" onClick={() => setExportOpen(!exportOpen)} aria-expanded={exportOpen}
            disabled={exporting}><ArrowDownToLine size={17} /><span>{exporting ? '导出中' : '导出'}</span><ChevronDown size={14} /></button>
          {exportOpen && <div className="export-menu">{Object.entries(formats).map(([format, label]) =>
            <button key={format} onClick={() => void exportFormat(format as keyof typeof formats)}>{label}</button>)}</div>}
        </div>
      </div>
    </header>
    <div className="canvas" onKeyDownCapture={event => {
      const target = event.target
      const id = target instanceof HTMLElement && target.classList.contains('react-flow__node')
        ? target.dataset.id : undefined
      if (id && (event.key === 'Enter' || event.key === ' ')) onSelect(id)
    }}>
      <ReactFlow<FlowNode, MindEdge> nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
        onNodesChange={onNodesChange} onNodeClick={(_, node) => onSelect(node.id)}
        onNodeDragStop={(_, node) => onDrag(node.id, { x: node.position.x + node.data.placement.width / 2,
          y: node.position.y + node.data.placement.height / 2 })}
        onMove={(_, viewport) => setZoom(viewport.zoom)}
        nodesConnectable={false} deleteKeyCode={null} minZoom={0.08} maxZoom={2.5}
        fitView fitViewOptions={{ padding: 0.15, maxZoom: 1.05 }}>
        <Background color={mapPalette.canvas.grid} gap={22} size={1.1} />
      </ReactFlow>
      <div className="canvas-controls">
        <button title="缩小" aria-label="缩小" onClick={() => void flow.zoomOut({ duration: 150 })}><Minus size={16} /></button>
        <span>{Math.round(zoom * 100)}%</span>
        <button title="放大" aria-label="放大" onClick={() => void flow.zoomIn({ duration: 150 })}><Plus size={16} /></button>
        <i />
        <button title="适应画布" aria-label="适应画布" onClick={() => void flow.fitView({ padding: 0.16, duration: 200 })}><Expand size={15} /></button>
        <button title="自动布局" aria-label="自动布局" onClick={() => {
          onLayout()
          window.setTimeout(() => void flow.fitView({ padding: 0.16, duration: 200 }), 60)
        }}><Focus size={16} /></button>
      </div>
      <div className="canvas-help">
        {help && <p>拖动画布平移，滚动缩放。拖动节点调整位置，点符号可折叠或展开。</p>}
        <button title="画布帮助" aria-label="画布帮助" onClick={() => setHelp(!help)}><CircleHelp size={18} /></button>
      </div>
    </div>
  </section>
}

