import { Fragment, useEffect, useRef, useState } from 'react'
import { ArrowDownToLine, ChevronLeft, ChevronRight, Loader2, X } from 'lucide-react'
import { AnnotationMode, getDocument, GlobalWorkerOptions, type PDFDocumentProxy, type RenderTask } from 'pdfjs-dist'
import worker from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { api } from './model'
import { OfficePlayer } from './OfficePlayer'
import type { PresentationDetail, PresentationTarget } from './presentationModel'

GlobalWorkerOptions.workerSrc = worker

function SlideCanvas({ pdf, page, word, top }: { pdf: PDFDocumentProxy; page: number; word: boolean; top?: number }) {
  const stage = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [size, setSize] = useState({ width: 0, height: 0 })
  const [rendered, setRendered] = useState(0)
  const [error, setError] = useState('')

  useEffect(() => {
    const element = stage.current
    if (!element) return
    const observer = new ResizeObserver(([entry]) => {
      setSize({ width: entry.contentRect.width, height: entry.contentRect.height })
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    let active = true
    let task: RenderTask | undefined
    const element = canvas.current
    setError('')
    setRendered(0)
    if (element && size.width && size.height) {
      if (page > pdf.numPages) {
        setError(`原引用指向第 ${page} 页，这份课件的预览共 ${pdf.numPages} 页。`)
      } else {
        void pdf.getPage(page).then(slide => {
          if (!active) return
          const basis = slide.getViewport({ scale: 1 })
          const scale = word ? Math.min(size.width / basis.width, 1.5) : Math.min(size.width / basis.width, size.height / basis.height)
          const viewport = slide.getViewport({ scale })
          const dpi = Math.min(window.devicePixelRatio || 1, 2)
          element.width = Math.max(1, Math.ceil(viewport.width * dpi))
          element.height = Math.max(1, Math.ceil(viewport.height * dpi))
          element.style.width = `${viewport.width}px`
          element.style.height = `${viewport.height}px`
          task = slide.render({ canvas: element, viewport, transform: [dpi, 0, 0, dpi, 0, 0],
            annotationMode: AnnotationMode.DISABLE })
          return task.promise.then(() => {
            if (!active) return
            if (word && stage.current) {
              const offset = top == null ? 0 : viewport.convertToViewportPoint(0, top)[1]
              stage.current.scrollTop = Math.max(0, offset - 12)
            }
            setRendered(page)
          })
        }).catch(() => { if (active) setError('这一页无法渲染，可以切换到其他页或下载原课件。') })
      }
    }
    return () => { active = false; task?.cancel() }
  }, [pdf, page, size.width, size.height, word, top])

  return <div className={`slide-stage${word ? ' word-stage' : ''}`} ref={stage}>
    {error ? <p className="slide-message" role="status">{error}</p> :
      rendered !== page && <span className="slide-message"><Loader2 className="spinner" size={18} />正在显示第 {page} 页</span>}
    <canvas ref={canvas} role="img" aria-label={`第 ${page} 页预览`}
      data-rendered-page={rendered === page ? page : undefined}
      style={{ visibility: rendered === page ? 'visible' : 'hidden' }} />
  </div>
}

export default function PresentationPreview({ target, close }: { target: PresentationTarget; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [deck, setDeck] = useState<PresentationDetail>()
  const [pdf, setPdf] = useState<PDFDocumentProxy>()
  const word = target.kind === 'docx'
  const ppt = target.kind === 'pptx'
  const [office, setOffice] = useState(ppt)
  const [officeError, setOfficeError] = useState('')
  const [page, setPage] = useState(word ? 1 : target.page ?? 1)
  const [wordTarget, setWordTarget] = useState(word ? { block: target.page, locator: target.locator } : undefined)
  const [wordPosition, setWordPosition] = useState<{ block: number; top?: number }>()
  const [locationError, setLocationError] = useState('')
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const endpoint = `/presentations/${target.deckId}`
  const count = pdf?.numPages ?? (word ? 0 : deck?.page_count ?? 0)
  const ready = !office && deck?.preview_status === 'ready'
  const wordEntry = wordTarget?.locator ? deck?.slides.find(item => item.title === wordTarget.locator) :
    deck?.slides.find(item => item.page === wordTarget?.block)
  const block = wordTarget?.block ?? wordEntry?.page
  const anchor = wordEntry?.anchor
  const locating = Boolean(wordTarget && !locationError && wordPosition?.block !== block)

  useEffect(() => { dialog.current?.showModal() }, [])

  useEffect(() => {
    const abort = new AbortController()
    let timer: number | undefined
    setError('')
    async function check(prepare = false) {
      try {
        if (prepare) await api(`${endpoint}/preview`, { method: 'POST', signal: abort.signal })
        const detail = await api<PresentationDetail>(endpoint, { signal: abort.signal })
        if (abort.signal.aborted) return
        setDeck(detail)
        if ((!office && detail.preview_status === 'rendering') || ['indexing', 'queued'].includes(detail.index_status)) {
          timer = window.setTimeout(() => void check(), 750)
        }
      } catch (reason) {
        if (!abort.signal.aborted) setError((reason as Error).message)
      }
    }
    void check(!office)
    return () => { abort.abort(); window.clearTimeout(timer) }
  }, [endpoint, attempt, office])

  useEffect(() => {
    if (!ready) return
    let active = true
    const task = getDocument({ url: `/api${endpoint}/preview`, enableXfa: false })
    void task.promise.then(result => { if (active) setPdf(result) })
      .catch(reason => {
        if (active) setError(reason instanceof Error && reason.name === 'PasswordException'
          ? '此 PDF 受到密码保护，请下载后查看。' : '预览文件无法打开，请重试。')
      })
    return () => { active = false; void task.destroy().catch(() => {}) }
  }, [endpoint, ready, attempt])

  useEffect(() => {
    if (!pdf || block == null || !anchor) return
    const document = pdf
    const number = block
    const name = anchor
    let active = true
    async function locate() {
      try {
        const destination = await document.getDestination(name)
        if (!destination) throw new Error('missing anchor')
        const [reference, mode, , top] = destination
        const pageIndex = typeof reference === 'number' ? reference : await document.getPageIndex(reference)
        if (!active) return
        setPage(pageIndex + 1)
        setWordPosition({ block: number, top: mode?.name === 'XYZ' && typeof top === 'number' ? top : undefined })
      } catch {
        if (active) setLocationError('此处暂时无法定位，可使用翻页按钮浏览原文。')
      }
    }
    void locate()
    return () => { active = false }
  }, [pdf, block, anchor, wordTarget])

  const missingLocator = wordTarget && !anchor && deck && ['ready', 'failed'].includes(deck.index_status)
  const waitingForLocator = wordTarget && !anchor && !missingLocator
  const message = error || (!office && deck?.preview_error)
  const currentTitle = word ? wordEntry?.title ?? wordTarget?.locator : deck?.slides.find(item => item.page === page)?.title
  const selected = word ? wordPosition?.block : page
  const closeLabel = ppt ? '关闭幻灯片预览' : '关闭课件预览'
  const dialogLabel = ppt ? '幻灯片预览' : word ? 'Word 预览' : 'PDF 预览'

  function turn(next: number) {
    setWordTarget(undefined)
    setWordPosition(undefined)
    setLocationError('')
    setPage(Math.max(1, Math.min(next, count || next)))
  }

  function jump(number: number) {
    if (!word) { turn(number); return }
    setLocationError('')
    setWordTarget({ block: number, locator: undefined })
  }

  return <dialog ref={dialog} className="ppt-dialog" aria-label={dialogLabel} onClose={close}
    onKeyDown={event => {
      if (event.key === 'ArrowLeft' && page > 1) { event.preventDefault(); turn(page - 1) }
      if (event.key === 'ArrowRight' && page < count) { event.preventDefault(); turn(page + 1) }
    }}>
    <div className="ppt-viewer">
      <header className="ppt-viewer-header">
        <div><h2>{deck?.name ?? '正在打开课件'}</h2><p>{currentTitle || `第 ${page} 页`}</p></div>
        {ppt && <button className="secondary" onClick={() => {
          setOfficeError(''); setPdf(undefined); setOffice(value => !value)
        }}>{office ? '静态预览' : 'PPT 放映'}</button>}
        <a className="secondary ppt-download" aria-label="下载原课件" href={`/api/documents/${target.deckId}`}>
          <ArrowDownToLine size={16} /><span>下载原课件</span>
        </a>
        <button className="quiet-icon" aria-label={closeLabel} onClick={() => dialog.current?.close()}><X size={21} /></button>
      </header>
      <div className="ppt-viewer-content">
        <nav className="slide-outline" aria-label={ppt ? '幻灯片目录' : '课件目录'}>
          <h3>目录</h3>
          {deck?.slides.length ? deck.slides.map((entry, index) => <Fragment key={entry.page}>
            {entry.section && deck.slides[index - 1]?.section !== entry.section &&
              <p className="slide-section">{entry.section}</p>}
            <button type="button" className="slide-outline-row" onClick={() => jump(entry.page)}
              aria-current={selected === entry.page ? word ? 'location' : 'page' : undefined} title={entry.title}>
              {!word && <span>{entry.page}</span>}
              <strong>{word ? entry.title.slice(entry.section.length + 3) : entry.title}</strong>{entry.hidden && <small>隐藏</small>}
            </button>
          </Fragment>) : <p className="muted">{deck?.index_error || (deck?.index_status === 'ready' ? '没有可索引的内容' : '正在读取目录…')}</p>}
        </nav>
        <div className="slide-body">
          {message ? <div className="slide-stage slide-error" role="status">
            <p>{message}</p>
            <button className="secondary" onClick={() => {
              setDeck(undefined); setPdf(undefined); setAttempt(value => value + 1)
            }}>重试预览</button>
          </div> : office ? <OfficePlayer endpoint={endpoint} page={page} onPage={setPage}
            onEnd={() => dialog.current?.close()} onError={reason => { setOfficeError(reason); setOffice(false) }} /> :
            pdf && ready && (!locating || missingLocator) && !waitingForLocator ?
            <SlideCanvas pdf={pdf} page={page} word={word} top={wordPosition?.top} /> :
            <div className="slide-stage slide-wait" role="status"><Loader2 className="spinner" size={22} />{locating || waitingForLocator ? '正在定位原文' : `正在准备第 ${page} 页`}</div>}
          {!message && (locationError || missingLocator) && <p className="preview-location-error" role="status">
            {locationError || '原引用未找到对应段落，可通过目录或翻页查看。'}
          </p>}
          {!office && officeError && <p className="preview-location-error" role="status">{officeError}，已切换到静态预览。</p>}
          <footer className="slide-controls">
            <button className="secondary" onClick={() => turn(page - 1)} disabled={page <= 1} aria-label={ppt ? '上一张幻灯片' : '上一页'}><ChevronLeft size={17} />上一页</button>
            <span aria-live="polite">第 {page} 页{count ? ` / 共 ${count} 页` : ''}</span>
            <button className="secondary" onClick={() => turn(page + 1)} disabled={!count || page >= count} aria-label={ppt ? '下一张幻灯片' : '下一页'}>下一页<ChevronRight size={17} /></button>
          </footer>
        </div>
      </div>
    </div>
  </dialog>
}
