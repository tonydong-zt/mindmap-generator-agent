import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ReactFlowProvider } from '@xyflow/react'
import { Check, Cloud, MessagesSquare, X } from 'lucide-react'
import { ApiSettings } from './ApiSettings'
import { Canvas } from './Canvas'
import { Inspector } from './Inspector'
import { GeneratePage } from './GeneratePage'
import { groupMaps, Library, Navigator, type Page } from './Library'
import { PresentationLibrary } from './PresentationLibrary'
import { WorkspaceAccess } from './WorkspaceAccess'
import type { PresentationTarget } from './presentationModel'
import { useEditor } from './editor'
import { exportMap } from './export'
import { active, api, defaultPreferences, findPath, replace, request, simpleNode, withRoot,
  type ChatContext, type Job, type KeyStatus, type KnowledgeNode, type MapRecord, type MapSummary, type Point, type Preferences,
  type Proposal, type Source, type Version } from './model'
import '@xyflow/react/dist/style.css'
import './styles.css'

type Route = { page: 'generate' | 'presentations' } | { page: 'library'; folder?: string } | { page: 'workspace'; map?: string }
const PresentationPreview = lazy(() => import('./PresentationPreview'))

function readRoute(): Route {
  const query = new URLSearchParams(location.search)
  const map = query.get('map') ?? undefined
  if (map || location.pathname === '/workspace') return { page: 'workspace', map }
  if (location.pathname === '/library') return { page: 'library', folder: query.get('folder') ?? undefined }
  if (location.pathname === '/presentations') return { page: 'presentations' }
  return { page: 'generate' }
}

function App({ username, logout }: { username?: string; logout?: () => Promise<void> }) {
  const [route, setRoute] = useState(readRoute)
  const [preview, setPreview] = useState<PresentationTarget | null>(null)
  const [maps, setMaps] = useState<MapSummary[]>([])
  const [prefs, setPrefs] = useState(defaultPreferences)
  const [job, setJob] = useState<Job | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const [sources, setSources] = useState<Source[]>([])
  const [versions, setVersions] = useState<Version[]>([])
  const [proposal, setProposal] = useState<Proposal | null>(null)
  const [proposing, setProposing] = useState(false)
  const [message, setMessage] = useState('')
  const [notice, setNotice] = useState('')
  const [viewKey, setViewKey] = useState(0)
  const [online, setOnline] = useState(false)
  const [collapsed, setCollapsed] = useState(() => matchMedia('(max-width: 590px)').matches ||
    localStorage.getItem('mindmap.sidebar') === 'collapsed')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [keyStatus, setKeyStatus] = useState<KeyStatus>()
  const [chatContext, setChatContext] = useState<ChatContext | null>(null)
  const [chatVersion, setChatVersion] = useState(0)
  const choice = useRef(0)
  const resultCount = useRef<{ id: string; count: number } | undefined>(undefined)
  const versionFetch = useRef(0)

  const editor = useEditor(record => {
    setMaps(items => items.map(item => item.id === record.id
      ? { ...item, title: record.title, updated_at: record.updated_at, revision: record.revision } : item))
  })
  const mapId = editor.record?.id ?? 'example'
  const groups = groupMaps(maps)
  const node = (selected ? findPath(editor.content.root, selected).at(-1) : undefined) ?? editor.content.root

  async function refreshMaps() {
    const result = await api<MapSummary[]>('/maps')
    setMaps(result)
    return result
  }

  function setMap(record: MapRecord, refs: Source[]) {
    editor.load(record)
    setViewKey(value => value + 1)
    setSources(refs)
    setVersions([])
    setProposal(null)
    setMessage('')
  }

  function deleted(ids: string[]) {
    const remaining = maps.filter(item => !ids.includes(item.id))
    setMaps(remaining)
    setJob(current => current && { ...current, map_ids: current.map_ids.filter(id => !ids.includes(id)) })
    if (ids.includes(mapId)) {
      editor.load(null)
      setSources([])
      setVersions([])
      select(null)
    }
    if (chatContext && ids.includes(chatContext.mapId)) setChatContext(null)
    if (route.page === 'library' && route.folder && !remaining.some(item => item.job_id === route.folder)) {
      navigate({ page: 'library' }, true)
    }
  }

  function navigate(next: Route, replaceUrl = false) {
    const url = new URL('/' + next.page, location.origin)
    if (next.page === 'workspace' && next.map) url.searchParams.set('map', next.map)
    if (next.page === 'library' && next.folder) url.searchParams.set('folder', next.folder)
    if (url.href !== location.href) {
      if (replaceUrl) history.replaceState(null, '', url)
      else history.pushState(null, '', url)
    }
    if (next.page !== 'workspace') select(null)
    setRoute(next)
  }

  async function openMap(id: string, reload = false, replaceUrl = false) {
    const intent = ++choice.current
    if (!reload && !await editor.flush()) return
    try {
      const [record, refs] = await Promise.all([api<MapRecord>(`/maps/${id}`), api<Source[]>(`/maps/${id}/sources`)])
      if (intent === choice.current) {
        setMap(record, refs)
        select(null)
        navigate({ page: 'workspace', map: id }, replaceUrl)
      }
    } catch (error) {
      setMessage((error as Error).message)
    }
  }

  async function go(next: Route, replaceUrl = false) {
    if (next.page === 'workspace' && next.map) {
      await openMap(next.map, false, replaceUrl)
      return
    }
    const intent = ++choice.current
    if (!await editor.flush() || intent !== choice.current) return
    if (next.page === 'workspace') {
      editor.load(null)
      setSources([])
      setVersions([])
      select(null)
    }
    navigate(next, replaceUrl)
  }

  function receive(current: Job) {
    setJob(current)
    if (current.map_ids.length && (resultCount.current?.id !== current.id ||
        resultCount.current.count !== current.map_ids.length)) {
      resultCount.current = { id: current.id, count: current.map_ids.length }
      void refreshMaps().catch(error => setMessage(error.message))
    }
  }

  function openResults(current: Job) {
    if (current.map_ids.length === 1) void openMap(current.map_ids[0])
    if (current.map_ids.length > 1) void go({ page: 'library', folder: current.id })
  }

  useEffect(() => {
    let live = true
    const onBack = () => { void go(readRoute(), true) }
    window.addEventListener('popstate', onBack)
    void Promise.all([api<Preferences>('/preferences'), api<Job[]>('/jobs'), api<{ ok: boolean }>('/health'), refreshMaps()])
      .then(([preferences, jobs, health]) => {
        if (!live) return
        setPrefs(preferences)
        setOnline(health.ok)
        if (jobs[0]) receive(jobs[0])
        const initial = readRoute()
        if (initial.page === 'workspace' && initial.map && choice.current === 0) {
          void openMap(initial.map, false, true)
        }
      }).catch(() => { if (live) setMessage('无法连接工作台后端，请检查服务是否已启动。') })
    void api<KeyStatus>('/settings/deepseek-key').then(status => { if (live) setKeyStatus(status) }).catch(() => {})
    return () => { live = false; window.removeEventListener('popstate', onBack) }
  }, [])

  useEffect(() => {
    if (!job || !active(job)) return
    const id = job.id
    const events = new EventSource(`/api/jobs/${id}/events`)
    let timer: number | undefined
    events.onmessage = event => {
      const result = JSON.parse(event.data) as Job
      receive(result)
      if (!active(result)) events.close()
    }
    events.onerror = () => {
      if (timer) return
      timer = window.setTimeout(() => {
        timer = undefined
        void api<Job>(`/jobs/${id}`).then(result => {
          receive(result)
          if (!active(result)) events.close()
        }).catch(() => {})
      }, 1400)
    }
    return () => { events.close(); window.clearTimeout(timer) }
  }, [job?.id, job ? active(job) : false])

  async function submit(files: File[], focus: string) {
    if (!await editor.flush()) return false
    setSubmitting(true)
    setMessage('')
    try {
      const payload = new FormData()
      for (const file of files) payload.append('files', file)
      Object.entries(prefs).forEach(([key, value]) => payload.append(key, value))
      if (focus) payload.append('focus', focus)
      receive(await api<Job>('/jobs', { method: 'POST', body: payload }))
      setOnline(true)
      return true
    } catch (error) {
      setMessage((error as Error).message)
      return false
    } finally {
      setSubmitting(false)
    }
  }

  function editNode(updated: KnowledgeNode) {
    editor.edit(content => withRoot(content, replace(content.root, updated.id, updated) ?? content.root))
  }

  function select(id: string | null) {
    setSelected(id)
    setProposal(null)
  }

  function addNode() {
    const child = simpleNode(crypto.randomUUID(), '新知识点')
    editor.edit(content => {
      const next = replace(content.root, node.id, { ...node, children: [...node.children, child] }) ?? content.root
      return { ...withRoot(content, next), collapsed: content.collapsed.filter(id => id !== node.id) }
    })
    select(child.id)
  }

  function removeNode() {
    const path = findPath(editor.content.root, node.id)
    editor.edit(content => withRoot(content, replace(content.root, node.id, null) ?? content.root))
    select(path.at(-2)?.id ?? editor.content.root.id)
  }

  function moveNode(parentId: string) {
    const removed = replace(editor.content.root, node.id, null)
    const parent = removed && findPath(removed, parentId).at(-1)
    if (!removed || !parent) return
    const updated = replace(removed, parentId, { ...parent, children: [...parent.children, node] })
    if (updated) editor.edit(content => {
      const next = withRoot(content, updated)
      delete next.positions[node.id]
      next.collapsed = next.collapsed.filter(id => id !== parentId)
      return next
    })
  }

  function fold(id: string) {
    editor.edit(content => ({ ...content, collapsed: content.collapsed.includes(id)
      ? content.collapsed.filter(item => item !== id) : [...content.collapsed, id] }))
  }

  function locate(id: string) {
    editor.edit(content => {
      const path = findPath(content.root, id).slice(0, -1).map(item => item.id)
      const collapsed = content.collapsed.filter(item => !path.includes(item))
      return collapsed.length === content.collapsed.length ? content : { ...content, collapsed }
    })
    select(null)
  }

  function drag(id: string, point: Point) {
    editor.edit(content => ({ ...content, positions: { ...content.positions, [id]: point } }))
  }

  function preference(next: Preferences) {
    setPrefs(next)
    void api('/preferences', request('PUT', next)).catch(error => setMessage(error.message))
  }

  async function loadVersions() {
    if (!await editor.flush()) return
    const id = editor.draftRef.current.record?.id
    if (!id) return
    const number = ++versionFetch.current
    try {
      const result = await api<Version[]>(`/maps/${id}/versions`)
      if (number === versionFetch.current && editor.draftRef.current.record?.id === id) setVersions(result)
    } catch (error) { setMessage((error as Error).message) }
  }

  async function restore(version: number) {
    if (!await editor.flush()) return
    const record = editor.draftRef.current.record
    if (!record) return
    try {
      const next = await api<MapRecord>(`/maps/${record.id}/versions/${version}/restore`,
        request('POST', { revision: record.revision }))
      if (editor.draftRef.current.record?.id !== record.id) return
      setMap(next, sources)
      setSelected(current => current && (findPath(next.content.root, current).at(-1)?.id ?? next.content.root.id))
      await refreshMaps()
      setNotice(`已恢复版本 ${version}`)
    } catch (error) { setMessage((error as Error).message) }
  }

  async function propose(instruction: string) {
    if (!await editor.flush()) return
    const record = editor.draftRef.current.record
    if (!record) return
    setProposing(true)
    setProposal(null)
    setMessage('')
    try {
      const next = await api<Proposal>(`/maps/${record.id}/ai`,
        request('POST', { revision: record.revision, node_id: node.id, instruction }))
      if (editor.draftRef.current.record?.id === record.id) setProposal(next)
    } catch (error) { setMessage((error as Error).message) }
    finally { setProposing(false) }
  }

  function applyProposal() {
    if (!proposal || !editor.record) return
    if (editor.dirty || proposal.revision !== editor.record.revision) {
      setMessage('导图已更新，请重新生成 AI 修改预览。')
      return
    }
    editNode(proposal.branch)
    setProposal(null)
  }

  async function exportCurrent(format: 'json' | 'md' | 'png' | 'svg') {
    try { await exportMap(format, editor.content, sources) }
    catch (error) { setMessage((error as Error).message) }
  }

  function closeMobileNav() {
    if (matchMedia('(max-width: 590px)').matches) setCollapsed(true)
  }

  function startWork() {
    setChatContext(null)
    setChatVersion(current => current + 1)
    return go({ page: 'generate' })
  }

  async function askAboutMap() {
    const intent = ++choice.current
    if (!await editor.flush() || intent !== choice.current) return
    const record = editor.draftRef.current.record
    if (!record) return
    setChatContext({ mapId: record.id, nodeId: node.id, title: node.title })
    setChatVersion(current => current + 1)
    navigate({ page: 'generate' })
  }

  function switchPage(page: Page) {
    closeMobileNav()
    if (page === 'generate') { void startWork(); return }
    if (page === 'workspace') {
      const map = editor.draftRef.current.record?.id
      if (map) {
        ++choice.current
        navigate({ page, map })
      } else void go({ page })
    } else void go({ page })
  }

  async function signOut() {
    if (!await editor.flush()) return
    try { await logout?.() }
    catch (error) { setMessage((error as Error).message) }
  }

  return <>
    <div className={`site-grid${collapsed ? ' rail-collapsed' : ''}`}>
      {!collapsed && <button className="sidebar-scrim" onClick={() => setCollapsed(true)} aria-label="关闭侧栏" />}
      <Navigator page={route.page} currentMap={mapId} groups={groups} go={switchPage}
        open={id => { closeMobileNav(); void openMap(id) }} collapsed={collapsed}
        toggle={() => {
          if (!matchMedia('(max-width: 590px)').matches) {
            localStorage.setItem('mindmap.sidebar', collapsed ? 'expanded' : 'collapsed')
          }
          setCollapsed(!collapsed)
        }} settings={() => { closeMobileNav(); setSettingsOpen(true) }} />
      <div className="workspace-shell">
        <header className="masthead">
          <div className="masthead-title">{route.page === 'generate' ? '学习工作台' : route.page === 'workspace' ? '编辑画布' :
            route.page === 'presentations' ? '课件资料库' : '导图库'}</div>
          <div className="header-status">
            {route.page === 'workspace' && editor.record ? <>
              <span className="save-status">{editor.saving || editor.dirty ? <Cloud size={15} /> : <Check size={15} />}
                {editor.saving ? '保存中' : editor.dirty ? '有未保存修改' : `已保存 · 版本 ${editor.record.revision}`}</span>
              <button type="button" className="secondary ask-map" onClick={() => void askAboutMap()} aria-label="问当前节点">
                <MessagesSquare size={16} /><span>问当前节点</span></button>
            </> : <span><span className={online ? 'status-dot' : 'status-dot offline'} />{username || (online ? '本机工作区' : '后端未连接')}</span>}
            {logout && <button className="secondary" type="button" onClick={() => void signOut()} title={username}>退出</button>}
          </div>
        </header>
        {(message || editor.notice || notice) && <div className={`notice ${notice && !message && !editor.notice ? 'notice-success' : ''}`} role="status">
          <span>{editor.notice || message || notice}</span>
          {editor.notice && <><button onClick={() => void editor.flush()}>重试保存</button>
            {editor.record && <button onClick={() => void openMap(editor.record!.id, true)}>重新载入</button>}</>}
          {!editor.notice && <button aria-label="关闭提示" onClick={() => { setMessage(''); setNotice('') }}><X size={16} /></button>}
        </div>}
        <main className={`site-content content-${route.page}`}>
          <div className="study-route" hidden={route.page !== 'generate'}>
            <GeneratePage key={chatVersion} job={job} prefs={prefs} submitting={submitting} openResults={openResults}
              preference={preference} submit={submit} context={chatContext} configured={keyStatus && keyStatus.source !== 'unconfigured'}
              settings={() => setSettingsOpen(true)} />
          </div>
        {route.page === 'library' && <Library groups={groups} folder={route.folder}
          open={id => void openMap(id)} openFolder={folder => void go({ page: 'library', folder })}
          create={() => void startWork()} deleted={deleted} />}
        {route.page === 'presentations' && <PresentationLibrary open={setPreview} deleted={deleted} />}
        {route.page === 'workspace' && <div className="workbench-grid">
          <Canvas content={editor.content} selected={selected} mapId={mapId + '-' + viewKey}
            draft={editor.record?.warnings.some(warning => /^(提取|建树|质量检查|局部修正)未完成/.test(warning)) ?? false}
            onSelect={select} onFold={fold} onDrag={drag} onLayout={() => editor.edit(content => ({ ...content, positions: {} }))}
            onFind={locate} onExport={exportCurrent} isExample={mapId === 'example'} />
          {selected && <Inspector key={`${mapId}-${viewKey}`} selected={node} root={editor.content.root} saved={Boolean(editor.record)}
            sourceIndex={new Map(sources.map(source => [source.id, source]))} warnings={editor.record?.warnings ?? []}
            versions={versions} proposal={proposal} proposing={proposing} dirty={editor.dirty}
            edit={editNode} add={addNode} remove={removeNode} move={moveNode}
            openPresentation={setPreview}
            propose={instruction => void propose(instruction)} applyProposal={applyProposal} clearProposal={() => setProposal(null)}
            loadVersions={() => void loadVersions()} restore={version => void restore(version)} close={() => select(null)} />}
        </div>}
        </main>
      </div>
    </div>
    {settingsOpen && <ApiSettings status={keyStatus} change={setKeyStatus} close={() => setSettingsOpen(false)} />}
    {preview && <Suspense fallback={null}><PresentationPreview key={`${preview.deckId}-${preview.page ?? preview.locator ?? ''}`}
      target={preview} close={() => setPreview(null)} /></Suspense>}
  </>
}

createRoot(document.getElementById('root')!).render(
  <WorkspaceAccess>{(username, logout) => <ReactFlowProvider>
    <App key={username} username={username} logout={logout} />
  </ReactFlowProvider>}</WorkspaceAccess>,
)

