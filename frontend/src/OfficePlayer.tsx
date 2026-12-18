import { useEffect, useId, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { api } from './model'

type Editor = { destroyEditor: () => void }
type DocsAPI = { DocEditor: new (id: string, config: Record<string, unknown>) => Editor }
type PlayerConfiguration = { script_url: string; config: Record<string, unknown> }
type OfficeWindow = Window & { DocsAPI?: DocsAPI }
const channel = 'mindmap-ppt-player'
let sdk: { url: string; ready: Promise<DocsAPI> } | undefined

function loadSdk(url: string): Promise<DocsAPI> {
  if (sdk?.url === url) return sdk.ready
  const ready = new Promise<DocsAPI>((resolve, reject) => {
    const script = document.createElement('script')
    script.src = url
    script.onload = () => {
      const docs = (window as OfficeWindow).DocsAPI
      if (docs?.DocEditor) resolve(docs)
      else reject(new Error('ONLYOFFICE 播放器无法加载'))
    }
    script.onerror = () => reject(new Error('无法连接本机 ONLYOFFICE 服务'))
    document.head.append(script)
  }).catch((error: Error) => { sdk = undefined; throw error })
  sdk = { url, ready }
  return ready
}

function belongsTo(source: MessageEventSource | null, frame: Window | null | undefined) {
  if (!source || !frame) return false
  try {
    let child = source as Window
    for (let depth = 0; child && child !== window && depth < 6; depth++) {
      if (child === frame) return true
      child = child.parent
    }
  } catch { return false }
  return false
}

export function OfficePlayer({ endpoint, page, onPage, onEnd, onError }: {
  endpoint: string; page: number; onPage: (page: number) => void; onEnd: () => void; onError: (message: string) => void
}) {
  const id = 'office-player-' + useId()
  const host = useRef<HTMLDivElement>(null)
  const plugin = useRef<{ window: Window; origin: string } | undefined>(undefined)
  const desired = useRef(page)
  const actual = useRef<number | undefined>(undefined)
  const callbacks = useRef({ onPage, onEnd, onError })
  const [shown, setShown] = useState<number>()
  callbacks.current = { onPage, onEnd, onError }
  desired.current = page

  useEffect(() => {
    const abort = new AbortController()
    let editor: Editor | undefined
    let origin = ''
    let failed = false
    function fail(message: string) {
      if (abort.signal.aborted || failed) return
      failed = true
      callbacks.current.onError(message)
    }
    const timeout = window.setTimeout(() => fail('ONLYOFFICE 未能启动放映'), 25_000)

    function receive(event: MessageEvent) {
      const data = event.data
      if (event.origin !== origin || data?.channel !== channel ||
          !belongsTo(event.source, host.current?.querySelector('iframe')?.contentWindow)) return
      if (data.type === 'ready') {
        const source = event.source as Window
        plugin.current = { window: source, origin }
        source.postMessage({ channel, type: 'goto', page: desired.current }, origin)
      } else if (event.source === plugin.current?.window && data.type === 'page' && Number.isInteger(data.page) && data.page >= 1) {
        window.clearTimeout(timeout)
        actual.current = data.page
        setShown(data.page)
        callbacks.current.onPage(data.page)
      } else if (event.source === plugin.current?.window && data.type === 'end') {
        callbacks.current.onEnd()
      }
    }

    window.addEventListener('message', receive)
    void api<PlayerConfiguration>(`${endpoint}/player`, { signal: abort.signal }).then(async ({ script_url, config }) => {
      origin = new URL(script_url).origin
      const docs = await loadSdk(script_url)
      if (abort.signal.aborted || failed) return
      editor = new docs.DocEditor(id, {
        ...config,
        events: { onError: () => fail('ONLYOFFICE 无法打开这份课件') },
      })
    }).catch((error: Error) => fail(error.message))

    return () => {
      abort.abort()
      window.clearTimeout(timeout)
      window.removeEventListener('message', receive)
      plugin.current = undefined
      editor?.destroyEditor()
    }
  }, [endpoint, id])

  useEffect(() => {
    const connection = plugin.current
    if (connection && actual.current !== page) connection.window.postMessage({ channel, type: 'goto', page }, connection.origin)
  }, [page])

  return <div className="office-stage" data-office-page={shown}>
    <div className="office-player" ref={host}><div id={id} /></div>
    {shown == null && <div className="office-loading slide-wait" role="status">
      <Loader2 className="spinner" size={22} />正在准备第 {page} 页放映
    </div>}
  </div>
}
