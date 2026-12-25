import { useEffect, useRef, useState } from 'react'
import { ArrowRight, BookOpen, FileText, FileUp, Loader2, Presentation as PresentationIcon, Search, X } from 'lucide-react'
import { api } from './model'
import { DeleteButton } from './DeleteButton'
import { formatName, indexStatus, indexUnit, type Presentation, type PresentationTarget, type SlideHit } from './presentationModel'

function processing(deck: Presentation) {
  return deck.index_status === 'queued' || deck.index_status === 'indexing' || deck.preview_status === 'rendering'
}

export function PresentationLibrary({ open, deleted }: {
  open: (target: PresentationTarget) => void; deleted: (ids: string[]) => void
}) {
  const [decks, setDecks] = useState<Presentation[]>([])
  const [files, setFiles] = useState<File[]>([])
  const [query, setQuery] = useState('')
  const [scope, setScope] = useState('')
  const [results, setResults] = useState<{ phrase: string; scope: string; hits: SlideHit[] }>()
  const [error, setError] = useState('')
  const [searchError, setSearchError] = useState('')
  const [searching, setSearching] = useState(false)
  const [loading, setLoading] = useState(true)
  const [uploading, setUploading] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const input = useRef<HTMLInputElement>(null)
  const pending = decks.some(processing)
  const phrase = query.trim()
  const hits = results?.phrase === phrase && results.scope === scope ? results.hits : []

  useEffect(() => {
    const abort = new AbortController()
    let timer: number | undefined
    async function list() {
      try {
        const rows = await api<Presentation[]>('/presentations', { signal: abort.signal })
        if (abort.signal.aborted) return
        setDecks(rows)
        if (rows.some(processing)) {
          timer = window.setTimeout(() => void list(), 1000)
        }
      } catch (reason) {
        if (!abort.signal.aborted) setError((reason as Error).message)
      } finally {
        if (!abort.signal.aborted) setLoading(false)
      }
    }
    void list()
    return () => { abort.abort(); window.clearTimeout(timer) }
  }, [refresh])

  useEffect(() => {
    setSearchError('')
    if (!phrase) {
      setResults(undefined)
      setSearching(false)
      return
    }
    setSearching(true)
    const abort = new AbortController()
    const params = new URLSearchParams({ q: phrase })
    if (scope) params.set('deck_id', scope)
    const timer = window.setTimeout(() => {
      void api<SlideHit[]>(`/presentations/search?${params}`, { signal: abort.signal })
        .then(rows => { if (!abort.signal.aborted) setResults({ phrase, scope, hits: rows }) })
        .catch(reason => {
          if (!abort.signal.aborted) {
            setResults(undefined)
            setSearchError((reason as Error).message)
          }
        })
        .finally(() => { if (!abort.signal.aborted) setSearching(false) })
    }, 210)
    return () => { abort.abort(); window.clearTimeout(timer) }
  }, [phrase, scope, pending, refresh])

  async function upload() {
    const data = new FormData()
    for (const file of files) data.append('files', file)
    setUploading(true)
    setError('')
    try {
      await api('/presentations', { method: 'POST', body: data })
      setFiles([])
      setRefresh(count => count + 1)
    } catch (reason) {
      setError((reason as Error).message)
    } finally { setUploading(false) }
  }

  return <section className="page-panel ppt-library" aria-label="课件资料">
    <header className="page-heading library-heading">
      <div><h1>课件资料库</h1><p>浏览 PPT、PDF 和 Word 的目录，或通过关键词打开对应位置。</p></div>
      <input ref={input} type="file" accept=".pptx,.pdf,.docx" multiple hidden aria-label="选择课件文件"
        onChange={event => {
          setFiles(Array.from(event.target.files ?? []))
          setError('')
          event.target.value = ''
        }} />
      <button className="primary" onClick={() => input.current?.click()} disabled={uploading}>
        <FileUp size={16} />选择课件
      </button>
    </header>
    {files.length > 0 && <div className="deck-upload">
      <p>{files.map(file => file.name).join('、')}</p>
      <button className="secondary" onClick={() => setFiles([])} disabled={uploading} aria-label="取消选择"><X size={15} /></button>
      <button className="primary" disabled={uploading} onClick={() => void upload()}>
        {uploading ? '正在导入' : `导入 ${files.length} 份课件`}
      </button>
    </div>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    <div className="deck-search">
      <label className="library-search"><Search size={17} />
        <input type="search" value={query} onChange={event => setQuery(event.target.value)} maxLength={120}
          aria-label="搜索课件内容" placeholder="搜索标题、正文或 OCR 文字" />
      </label>
      <select aria-label="搜索范围" value={scope} onChange={event => setScope(event.target.value)}>
        <option value="">全部课件</option>
        {decks.map(deck => <option value={deck.id} key={deck.id}>{deck.name}</option>)}
      </select>
    </div>
    {phrase ? <section className="deck-results" aria-label="课件搜索结果" aria-live="polite">
      {searching && hits.length === 0 ? <p className="muted">正在搜索…</p> : searchError ? <p className="inline-error">{searchError}</p> :
        hits.length === 0 ? <p className="empty-library">没有匹配的内容。{pending && '有课件正在建立索引。'}</p> :
          hits.map(hit => <button className="library-row" key={`${hit.deck_id}-${hit.page}`}
            onClick={() => open({ deckId: hit.deck_id, kind: hit.kind, page: hit.page })}>
            <span className="library-icon"><BookOpen size={19} /></span>
            <span className="row-text"><strong>{hit.title}</strong>
              <small>{hit.name}{hit.kind !== 'docx' && ` · 第 ${hit.page} 页${hit.section && ` · ${hit.section}`}`}</small>
              {hit.excerpt && <span className="search-excerpt">{hit.excerpt}</span>}
            </span>
            <ArrowRight size={16} />
          </button>)}
    </section> : <div className="library-list">
      {loading && <p className="muted">正在读取课件…</p>}
      {!loading && decks.length === 0 && <p className="empty-library">导入课件后自动生成目录和搜索索引。</p>}
      {decks.map(deck => <div className="library-entry" key={deck.id}>
        <button className="library-row" onClick={() => open({ deckId: deck.id, kind: deck.kind })}>
          <span className="library-icon">{deck.kind === 'pptx' ? <PresentationIcon size={20} /> : <FileText size={20} />}</span>
          <span className="row-text"><strong>{deck.name}</strong>
            <small>{formatName[deck.kind]} · {deck.page_count ? `${deck.page_count} ${indexUnit[deck.kind]} · ` : ''}{indexStatus[deck.index_status]}</small>
            {deck.index_error && <span className="search-excerpt inline-error">{deck.index_error}</span>}
          </span>
          {deck.index_status === 'indexing' ? <Loader2 className="spinner" size={16} /> : <ArrowRight size={16} />}
        </button>
        <DeleteButton deck={deck} deleted={ids => {
          setDecks(current => current.filter(item => item.id !== deck.id))
          if (scope === deck.id) setScope('')
          setRefresh(count => count + 1)
          deleted(ids)
        }} />
      </div>)}
    </div>}
  </section>
}
