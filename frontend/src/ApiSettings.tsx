import { useEffect, useRef, useState, type FormEvent } from 'react'
import { KeyRound, X } from 'lucide-react'
import { api, request, type KeyStatus } from './model'

export function ApiSettings({ status, change, close }: {
  status?: KeyStatus; change: (value: KeyStatus) => void; close: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  useEffect(() => { dialog.current?.showModal() }, [])

  async function save(event: FormEvent) {
    event.preventDefault()
    const key = value.trim()
    if (!key || busy) return
    setBusy(true)
    setMessage('')
    setError('')
    try {
      change(await api<KeyStatus>('/settings/deepseek-key', request('PUT', { key })))
      setValue('')
      setMessage('API Key 已保存，下次请求生效。')
    } catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }

  async function remove() {
    setBusy(true)
    setMessage('')
    setError('')
    try {
      change(await api<KeyStatus>('/settings/deepseek-key', { method: 'DELETE' }))
      setValue('')
      setMessage('已移除自定义 API Key。')
    } catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }

  return <dialog ref={dialog} className="api-dialog" aria-labelledby="api-title" onClose={close}
    onCancel={event => { if (busy) event.preventDefault() }}>
    <div className="api-dialog-head">
      <span className="api-icon"><KeyRound size={20} /></span>
      <h2 id="api-title">API 设置</h2>
      <button type="button" className="quiet-icon" disabled={busy} aria-label="关闭 API 设置"
        onClick={() => dialog.current?.close()}><X size={20} /></button>
    </div>
    <p className="muted">DeepSeek Key 由本机后端保存，用于提问、生成导图和 AI 修改。</p>
    <div className="key-state"><span className={`status-dot${status?.source === 'unconfigured' || !status ? ' offline' : ''}`} />
      {status?.source === 'custom' ? '正在使用自定义 Key' : status?.source === 'environment' ? '正在使用环境配置的 Key' :
        status ? '尚未配置' : '正在读取配置'}</div>
    <form className="key-form" autoComplete="off" onSubmit={event => void save(event)}>
      <label>DeepSeek API Key<input type="password" value={value} onChange={event => setValue(event.target.value)}
        placeholder="粘贴你自己的 API Key" maxLength={256} autoComplete="off" spellCheck={false} required /></label>
      {error && <p className="inline-error" role="alert">{error}</p>}
      {message && <p className="key-feedback" role="status">{message}</p>}
      <div className="key-actions">
        {status?.source === 'custom' && <button type="button" className="secondary" disabled={busy}
          onClick={() => void remove()}>移除自定义 Key</button>}
        <button type="submit" className="primary" disabled={busy || !value.trim()}>{busy ? '正在保存…' : '保存 API Key'}</button>
      </div>
    </form>
  </dialog>
}
