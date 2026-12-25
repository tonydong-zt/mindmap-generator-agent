import { useEffect, useRef, useState, type CSSProperties, type PointerEvent } from 'react'
import { ArrowUpRight, BookOpen, ChevronDown, FileText, GitBranch, History, MoveDiagonal, Pencil, Plus, Presentation, Sparkles, Trash2, X } from 'lucide-react'
import { Formula } from './math'
import { flatten, type KnowledgeNode, type Proposal, type Source, type Version } from './model'
import type { PresentationTarget } from './presentationModel'

type Props = {
  selected: KnowledgeNode
  root: KnowledgeNode
  saved: boolean
  sourceIndex: Map<string, Source>
  warnings: string[]
  versions: Version[]
  proposal: Proposal | null
  proposing: boolean
  dirty: boolean
  edit: (next: KnowledgeNode) => void
  add: () => void
  remove: () => void
  move: (parent: string) => void
  propose: (instruction: string) => void
  applyProposal: () => void
  clearProposal: () => void
  loadVersions: () => void
  restore: (revision: number) => void
  openPresentation: (target: PresentationTarget) => void
  close: () => void
}

const kinds = { generated: '生成', edit: '编辑', restore: '恢复' }

export function Inspector(props: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const opener = useRef<HTMLElement | null>(null)
  const drag = useRef<{ action: 'move' | 'resize'; pointer: number; x: number; y: number; bounds: DOMRect } | null>(null)
  const [size, setSize] = useState<{ width: number; height: number }>()
  const [position, setPosition] = useState<{ right: number; top: number }>()

  useEffect(() => {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    dialog.current?.focus({ preventScroll: true })
  }, [])

  function close() {
    props.close()
    opener.current?.focus({ preventScroll: true })
  }

  function startDrag(event: PointerEvent<HTMLElement>, action: 'move' | 'resize') {
    const bounds = dialog.current?.getBoundingClientRect()
    if (!bounds || event.button !== 0 || drag.current) return
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = { action, pointer: event.pointerId, x: event.clientX, y: event.clientY, bounds }
  }

  const style = {
    '--inspector-width': size && `${size.width}px`,
    '--inspector-height': size && `${size.height}px`,
    '--inspector-right': position && `${position.right}px`,
    '--inspector-top': position && `${position.top}px`,
  } as CSSProperties

  return <dialog open ref={dialog} className="inspector" aria-label="节点详情" style={style}
    onPointerDown={event => {
      const target = event.target
      if (target instanceof Element && target.closest('.inspector-tabs') && !target.closest('button')) {
        startDrag(event, 'move')
      }
    }}
    onPointerMove={event => {
      const start = drag.current
      if (start?.pointer !== event.pointerId) return
      const dx = event.clientX - start.x
      const dy = event.clientY - start.y
      if (start.action === 'move') {
        setPosition({ right: window.innerWidth - start.bounds.right - dx, top: start.bounds.top + dy })
      } else {
        setSize({ width: Math.max(0, start.bounds.width - dx), height: Math.max(0, start.bounds.height + dy) })
      }
    }}
    onLostPointerCapture={event => {
      if (event.pointerId === drag.current?.pointer) drag.current = null
    }}
    onKeyDown={event => {
      if (event.key === 'Escape' && !event.defaultPrevented) {
        event.preventDefault()
        close()
      }
    }}>
    <InspectorContent key={props.selected.id} {...props} close={close} />
    <button type="button" className="quiet-icon inspector-resize" aria-label="调整节点详情窗口大小"
      title="拖动或使用方向键调整窗口大小"
      onPointerDown={event => startDrag(event, 'resize')}
      onKeyDown={event => {
        const bounds = dialog.current?.getBoundingClientRect()
        if (!bounds) return
        const step = 20
        switch (event.key) {
          case 'ArrowLeft': setSize({ width: bounds.width + step, height: bounds.height }); break
          case 'ArrowRight': setSize({ width: bounds.width - step, height: bounds.height }); break
          case 'ArrowUp': setSize({ width: bounds.width, height: bounds.height - step }); break
          case 'ArrowDown': setSize({ width: bounds.width, height: bounds.height + step }); break
          default: return
        }
        event.preventDefault()
      }}><MoveDiagonal size={16} /></button>
  </dialog>
}

function InspectorContent(props: Props) {
  const { selected, root, saved, warnings, sourceIndex, versions, proposal, proposing } = props
  const [tab, setTab] = useState<'node' | 'versions'>('node')
  const [showAi, setShowAi] = useState(false)
  const [instruction, setInstruction] = useState('')
  const [moveTo, setMoveTo] = useState('')
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [confirmRestore, setConfirmRestore] = useState<number>()
  const [openSource, setOpenSource] = useState('')
  const rootNode = root.id === selected.id
  const group = selected.kind === 'group'
  const children = flatten(selected)
  const refs = group ? [...new Set(children.flatMap(node => node.sources))] : selected.sources
  const sources = refs.flatMap(id => {
    const source = sourceIndex.get(id)
    return source ? [source] : []
  })
  const descendants = new Set(children.map(node => node.id))
  const parentOptions = saved && !rootNode ? flatten(root).filter(node => !descendants.has(node.id)) : []

  return <>
    <div className="inspector-tabs">
      <button className={tab === 'node' ? 'tab-current' : ''} onClick={() => setTab('node')}><Pencil size={15} />节点详情</button>
      <button className={tab === 'versions' ? 'tab-current' : ''} disabled={!saved}
        onClick={() => { setTab('versions'); props.loadVersions() }}><History size={16} />版本</button>
      <button type="button" className="quiet-icon inspector-close" aria-label="关闭节点详情" onClick={props.close}><X size={17} /></button>
    </div>
    <div className="inspector-body">
      {tab === 'versions' ? <section className="versions">
        <h2>编辑记录</h2>
        {versions.map((version, index) => <div className="version" key={version.revision}>
          <div><strong>版本 {version.revision}</strong><small>{kinds[version.kind]} · {new Date(version.created_at).toLocaleString('zh-CN')}</small></div>
          {index > 0 && <button className="small-button" aria-label={`恢复版本 ${version.revision}`}
            onClick={() => setConfirmRestore(version.revision)}>恢复</button>}
          {index === 0 && <span>当前</span>}
          {confirmRestore === version.revision && <div className="confirmation">
            <p>恢复会生成一个新的版本。</p><button className="secondary" onClick={() => setConfirmRestore(undefined)}>取消</button>
            <button className="primary" onClick={() => { props.restore(version.revision); setConfirmRestore(undefined) }}>确认恢复</button>
          </div>}
        </div>)}
      </section> : <>
        <header className="node-detail-head"><span><GitBranch size={14} />{group ? '结构节点' : rootNode ? '中心主题' : '知识节点'}</span>
          <h2>{selected.title}</h2></header>
        {saved ? <div className="node-fields">
          <label>标题<input key={selected.id + 'title'} defaultValue={selected.title} maxLength={120}
            onBlur={event => {
              const title = event.target.value.trim()
              if (title && title !== selected.title) props.edit({ ...selected, title })
              if (!title) event.target.value = selected.title
            }} onKeyDown={event => { if (event.key === 'Enter') event.currentTarget.blur() }} /></label>
          {group ? <>
            <div className="group-children">
              {selected.children.map(child => <span key={child.id}>{child.title}</span>)}
            </div>
            <button className="secondary" onClick={() => props.edit({ ...selected, kind: 'content' })}>转换为知识节点</button>
          </> : <>
            <label>说明<textarea value={selected.body} maxLength={3000} rows={4}
              onChange={event => props.edit({ ...selected, body: event.target.value })} /></label>
            <label>LaTeX 公式<input value={selected.latex} maxLength={500} spellCheck={false} placeholder="输入公式"
              onChange={event => props.edit({ ...selected, latex: event.target.value })} /></label>
            <Formula latex={selected.latex} />
            {!selected.body && !selected.latex && !selected.sources.length && selected.children.length >= (rootNode ? 1 : 2) &&
              <button className="secondary" onClick={() => props.edit({ ...selected, kind: 'group' })}>转换为结构节点</button>}
          </>}
          <div className="node-tools">
            <button className="secondary" onClick={props.add}><Plus size={15} />添加子节点</button>
            {!rootNode && <button className="quiet-icon" title="删除分支" aria-label="删除分支" onClick={() => setConfirmRemove(true)}><Trash2 size={16} /></button>}
          </div>
          {confirmRemove && <div className="confirmation danger"><p>删除此节点及其子节点？</p>
            <button className="secondary" onClick={() => setConfirmRemove(false)}>取消</button>
            <button className="danger-button" onClick={() => { props.remove(); setConfirmRemove(false) }}>删除</button></div>}
          {parentOptions.length > 0 && <div className="move-row"><select aria-label="移动到父节点" value={moveTo}
            onChange={event => setMoveTo(event.target.value)}><option value="">移动分支到…</option>
            {parentOptions.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select>
            <button className="secondary" disabled={!moveTo} onClick={() => { props.move(moveTo); setMoveTo('') }}>移动</button></div>}
        </div> : <p className="node-description">{selected.body || '点击其他分支探索示例导图。'}</p>}
        <section className="sources">
          <h3><BookOpen size={16} />{group ? '下级节点来源' : '来源与原文'}</h3>
          {sources.length ? sources.map(source => {
            let target: PresentationTarget | undefined
            if (source.kind === 'docx') target = { deckId: source.document_id, kind: source.kind, locator: source.locator }
            if ((source.kind === 'pptx' || source.kind === 'pdf') && source.page) {
              target = { deckId: source.document_id, kind: source.kind, page: source.page }
            }
            const expanded = openSource === source.id
            const toggle = () => setOpenSource(expanded ? '' : source.id)
            return <div key={source.id} className="source">
              <button className="source-title" aria-expanded={target ? undefined : expanded}
                aria-haspopup={target ? 'dialog' : undefined}
                onClick={() => target ? props.openPresentation(target) : toggle()}>
                <span><strong>{source.filename}</strong><small>{source.locator}{source.ocr ? ' · OCR' : ''}</small></span>
                {target ? source.kind === 'pptx' ? <Presentation size={16} /> : <FileText size={16} /> : <ChevronDown size={15} />}
              </button>
              {target && <button className="source-excerpt" aria-expanded={expanded} onClick={toggle}>
                {expanded ? '收起文字摘录' : '查看文字摘录'}
              </button>}
              {expanded && <div className="source-body"><p>{source.text}</p>
                <a href={`/api/documents/${source.document_id}`}>下载原课件 <ArrowUpRight size={13} /></a></div>}
            </div>
          }) : <p className="muted">{saved ? '此节点暂无来源引用。' : '上传课件后可从节点追溯原文。'}</p>}
        </section>
        {saved && <section className="assistant-box">
          <button className="assistant-toggle" type="button" aria-expanded={showAi}
            onClick={() => setShowAi(!showAi)}><Sparkles size={17} /><strong>AI 修改分支</strong><ChevronDown size={15} /></button>
          {showAi && <>
            <textarea aria-label="AI 修改要求" value={instruction} onChange={event => setInstruction(event.target.value)}
              placeholder="例如，把这段内容改写成复习提纲" maxLength={800} rows={3} />
            <button className="secondary" disabled={!instruction.trim() || proposing}
              onClick={() => props.propose(instruction.trim())}>{proposing ? '正在生成预览…' : '生成修改预览'}</button>
          </>}
          {proposal?.node_id === selected.id && <div className="proposal">
            <strong>修改预览</strong>
            <ul>{flatten(proposal.branch).map(item => <li key={item.id}><b>{item.title}</b>{item.body && <p>{item.body}</p>}</li>)}</ul>
            <div className="node-tools"><button className="secondary" onClick={props.clearProposal}>丢弃</button>
              <button className="primary" disabled={props.dirty} onClick={props.applyProposal}>应用修改</button></div>
          </div>}
        </section>}
        {warnings.length > 0 && <details className="warnings"><summary>生成提示（{warnings.length}）</summary>
          <ul>{warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul></details>}
      </>}
    </div>
  </>
}

