import { useEffect, useRef, useState } from 'react'
import { api, example, request, type Content, type MapRecord } from './model'

type Draft = { record: MapRecord | null; content: Content; dirty: boolean }

export function useEditor(onSaved: (record: MapRecord) => void) {
  const draft = useRef<Draft>({ record: null, content: example, dirty: false })
  const [state, setState] = useState(draft.current)
  const [notice, setNotice] = useState('')
  const [saving, setSaving] = useState(false)
  const timer = useRef<number | undefined>(undefined)
  const inFlight = useRef<Promise<boolean> | undefined>(undefined)
  const onSavedRef = useRef(onSaved)
  onSavedRef.current = onSaved

  function commit(next: Draft) {
    draft.current = next
    setState(next)
  }

  async function flush(): Promise<boolean> {
    window.clearTimeout(timer.current)
    while (inFlight.current) {
      if (!await inFlight.current) return false
    }
    const current = draft.current
    if (!current.dirty || !current.record) return true
    const { id, revision } = current.record
    setSaving(true)
    setNotice('')
    const promise = api<MapRecord>(`/maps/${id}`, request('PUT', { ...current.content, revision }))
      .then(record => {
        if (draft.current.record?.id !== id) return true
        const changed = draft.current.content !== current.content
        commit({ ...draft.current, record, dirty: changed })
        onSavedRef.current(record)
        if (changed) timer.current = window.setTimeout(() => void flush(), 500)
        return true
      })
      .catch(error => { setNotice(error.message); return false })
      .finally(() => { inFlight.current = undefined; setSaving(false) })
    inFlight.current = promise
    return promise
  }

  function edit(change: (content: Content) => Content) {
    const current = draft.current
    const content = change(current.content)
    if (content === current.content) return
    commit({ ...current, content, dirty: Boolean(current.record) })
    window.clearTimeout(timer.current)
    if (current.record) timer.current = window.setTimeout(() => void flush(), 500)
  }

  function load(record: MapRecord | null) {
    window.clearTimeout(timer.current)
    setNotice('')
    commit({ record, content: record?.content ?? example, dirty: false })
  }

  useEffect(() => {
    function warn(event: BeforeUnloadEvent) {
      if (draft.current.dirty) event.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => {
      window.removeEventListener('beforeunload', warn)
      window.clearTimeout(timer.current)
    }
  }, [])

  return { ...state, notice, saving, edit, load, flush, draftRef: draft }
}

