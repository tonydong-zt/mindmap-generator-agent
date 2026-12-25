import { useEffect, useRef, useState } from 'react'
import { Trash2 } from 'lucide-react'
import { api, type MapSummary } from './model'
import type { Presentation } from './presentationModel'

type Props = ({ map: MapSummary } | { deck: Presentation }) & { deleted: (ids: string[]) => void }

export function DeleteButton(props: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [open, setOpen] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const deck = 'deck' in props ? props.deck : undefined
  const linked = deck?.maps ?? []
  const title = 'map' in props ? props.map.title : props.deck.name
  const label = deck ? '删除课件' : '删除导图'
  const processing = deck && (deck.index_status === 'queued' || deck.index_status === 'indexing' ||
    deck.preview_status === 'rendering')

  useEffect(() => { if (open) dialog.current?.showModal() }, [open])

  async function remove() {
    if (busy || (linked.length && !confirmed)) return
    setBusy(true)
    setError('')
    const query = new URLSearchParams()
    for (const map of linked) query.append('map_ids', map.id)
    const path = 'map' in props ? `/maps/${props.map.id}?revision=${props.map.revision}`
      : `/presentations/${props.deck.id}?${query}`
    try {
      await api(path, { method: 'DELETE' })
      dialog.current?.close()
      props.deleted('map' in props ? [props.map.id] : linked.map(map => map.id))
    } catch (reason) {
      setError((reason as Error).message)
    } finally { setBusy(false) }
  }

  return <>
    <button type="button" className="quiet-icon library-delete" aria-label={`${label} ${title}`}
      title={processing ? '课件正在处理，请完成后再删除' : label} disabled={processing}
      onClick={() => { setError(''); setConfirmed(false); setOpen(true) }}>
      <Trash2 size={17} />
    </button>
    {open && <dialog ref={dialog} className="api-dialog delete-dialog" aria-label={label}
      onClose={() => setOpen(false)} onCancel={event => { if (busy) event.preventDefault() }}>
      <h2>{label}</h2>
      <strong>{title}</strong>
      <p>{deck ? '将永久删除原文件、搜索索引和预览。' : '将永久删除这张导图及其所有版本，保留原课件。'}</p>
      {linked.length > 0 && <>
        <p>以下导图引用了这份课件。合并导图也会整张删除。</p>
        <ul>{linked.map(map => <li key={map.id}>{map.title}</li>)}</ul>
        <label><input type="checkbox" checked={confirmed} disabled={busy}
          onChange={event => setConfirmed(event.target.checked)} />同时删除以上导图及其所有版本</label>
      </>}
      {error && <p className="inline-error" role="alert">{error}</p>}
      <div className="key-actions">
        <button className="secondary" disabled={busy} onClick={() => dialog.current?.close()}>取消</button>
        <button className="danger-button" disabled={busy || (linked.length > 0 && !confirmed)}
          onClick={() => void remove()}>{busy ? '正在删除' : '确认删除'}</button>
      </div>
    </dialog>}
  </>
}
