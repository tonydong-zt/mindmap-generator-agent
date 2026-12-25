import { useState } from 'react'
import { ArrowLeft, ArrowRight, ChevronRight, FileText, Folder, FolderOpen, KeyRound, LayoutDashboard,
  LibraryBig, Network, PanelLeftClose, PanelLeftOpen, Plus, Presentation, Search } from 'lucide-react'
import type { MapSummary } from './model'
import { DeleteButton } from './DeleteButton'

export type Page = 'generate' | 'presentations' | 'library' | 'workspace'
type MapGroup = { id: string; title: string; maps: MapSummary[] }

export function groupMaps(maps: MapSummary[]): MapGroup[] {
  const groups = new Map<string, MapGroup>()
  for (const map of maps) {
    const group = groups.get(map.job_id)
    if (group) group.maps.push(map)
    else groups.set(map.job_id, {
      id: map.job_id, title: map.source_names[0]?.replace(/\.[^.]+$/, '') || map.title, maps: [map],
    })
  }
  return [...groups.values()]
}

const pages = [
  { id: 'generate', label: '新建导图', Icon: Plus },
  { id: 'presentations', label: '课件资料库', Icon: Presentation },
  { id: 'library', label: '导图库', Icon: LibraryBig },
  { id: 'workspace', label: '编辑画布', Icon: LayoutDashboard },
] as const

export function Navigator({ page, currentMap, groups, go, open, collapsed, toggle, settings }: {
  page: Page; currentMap: string; groups: MapGroup[]; go: (page: Page) => void; open: (id: string) => void
  collapsed: boolean; toggle: () => void; settings: () => void
}) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})

  function mapLink(map: MapSummary) {
    const current = page === 'workspace' && currentMap === map.id
    return <button key={map.id} className={`history-item ${current ? 'history-current' : ''}`}
      title={map.title} aria-current={current ? 'page' : undefined} onClick={() => open(map.id)}>
      <FileText size={15} /><span>{map.title}</span>
    </button>
  }

  return <aside className="sidebar app-nav" aria-label="工作区导航">
    <div className="sidebar-top">
      <button className="brand" onClick={() => go('generate')} aria-label="MindMap Agent 首页" title="MindMap Agent 首页">
        <span className="brand-mark"><Network size={19} strokeWidth={1.9} /></span>
        <strong>MindMap Agent</strong>
      </button>
      <button className="quiet-icon sidebar-toggle" onClick={toggle} aria-expanded={!collapsed}
        aria-label={collapsed ? '展开侧栏' : '收起侧栏'} title={collapsed ? '展开侧栏' : '收起侧栏'}>
        {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
      </button>
    </div>
    <nav aria-label="页面">
      {pages.map(({ id, label, Icon }) => <button className="nav-item" key={id}
        aria-current={id === page ? 'page' : undefined} aria-label={label} title={label} onClick={() => go(id)}>
        <Icon size={17} /><span>{label}</span>
      </button>)}
    </nav>
    <section className="nav-history" aria-label="生成记录">
      <h2>生成记录</h2>
      {groups.length === 0 && <p className="muted">生成的导图会出现在这里。</p>}
      {groups.map(group => {
        if (group.maps.length === 1) return mapLink(group.maps[0])
        const openFolder = expanded[group.id] ?? group.maps.some(map => map.id === currentMap)
        return <div className="history-folder" key={group.id}>
          <button className="history-item" aria-expanded={openFolder} title={group.title}
            onClick={() => setExpanded(previous => ({ ...previous, [group.id]: !openFolder }))}>
            {openFolder ? <FolderOpen size={16} /> : <Folder size={16} />}<span>{group.title}</span>
            <small>{group.maps.length}</small><ChevronRight size={13} className={openFolder ? 'turned' : ''} />
          </button>
          {openFolder && <div className="history-children">{group.maps.map(mapLink)}</div>}
        </div>
      })}
    </section>
    <div className="sidebar-foot"><button className="nav-item" aria-label="API 设置" title="API 设置" onClick={settings}>
      <KeyRound size={17} /><span>API 设置</span>
    </button></div>
  </aside>
}

const formatDate = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium' })
function dateLabel(value: string) {
  return formatDate.format(new Date(value))
}

export function Library({ groups, folder, open, openFolder, create, deleted }: {
  groups: MapGroup[]; folder?: string; open: (id: string) => void
  openFolder: (id?: string) => void; create: () => void
  deleted: (ids: string[]) => void
}) {
  const [query, setQuery] = useState('')
  const selected = groups.find(group => group.id === folder)
  const phrase = query.trim().toLowerCase()
  const matches = (map: MapSummary) => [map.title, ...map.source_names]
    .some(value => value.toLowerCase().includes(phrase))
  const visibleMaps = selected?.maps.filter(matches) ?? []
  const visibleGroups = groups.filter(group => group.title.toLowerCase().includes(phrase) || group.maps.some(matches))

  function mapRow(map: MapSummary) {
    return <div className="library-entry" key={map.id}>
      <button className="library-row" onClick={() => open(map.id)}>
        <span className="library-icon"><FileText size={20} /></span>
        <span className="row-text"><strong>{map.title}</strong>
          <small>{map.source_names.join('、') || '思维导图'}</small></span>
        <time dateTime={map.created_at}>{dateLabel(map.created_at)}</time><ArrowRight size={16} />
      </button>
      <DeleteButton map={map} deleted={deleted} />
    </div>
  }

  return <section className="library-page page-panel" aria-label="导图库内容">
    {folder && <button className="back-link" onClick={() => { setQuery(''); openFolder() }}>
      <ArrowLeft size={15} />全部导图</button>}
    <header className="page-heading library-heading">
      <div><h1>{selected?.title ?? '导图库'}</h1>
        <p>{selected ? `${selected.maps.length} 张导图` : '按生成时间排列，最早的在前。'}</p></div>
      <button className="primary" onClick={create}><Plus size={16} />新建导图</button>
    </header>
    <label className="library-search"><Search size={17} />
      <input type="search" value={query} onChange={event => setQuery(event.target.value)}
        aria-label="搜索导图库" placeholder="搜索导图、文件夹或课件" />
    </label>
    <div className="library-list">
      {(selected ? visibleMaps.length : visibleGroups.length) === 0 &&
        <p className="empty-library">{phrase ? '没有匹配的导图。' : '上传课件并生成导图后，可以在这里打开和编辑。'}</p>}
      {selected ? visibleMaps.map(mapRow) :
        visibleGroups.map(group => group.maps.length === 1
          ? mapRow(group.maps[0])
          : <button className="library-row folder-row" key={group.id} onClick={() => {
            setQuery('')
            openFolder(group.id)
          }}>
            <span className="library-icon"><Folder size={21} /></span>
            <span className="row-text"><strong>{group.title}</strong><small>{group.maps.length} 张导图</small></span>
            <time dateTime={group.maps[0].created_at}>{dateLabel(group.maps[0].created_at)}</time><ChevronRight size={17} />
          </button>)}
    </div>
  </section>
}
