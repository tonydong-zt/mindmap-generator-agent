import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Network } from 'lucide-react'
import { api, request } from './model'

type Session = { enabled: boolean; username: string | null }

export function WorkspaceAccess({ children }: {
  children: (username?: string, logout?: () => Promise<void>) => ReactNode
}) {
  const [session, setSession] = useState<Session>()
  const [loadError, setLoadError] = useState('')
  const [register, setRegister] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const channel = useRef<BroadcastChannel | null>(null)

  function loadSession() {
    setLoadError('')
    void api<Session>('/auth/session').then(setSession).catch(reason => setLoadError((reason as Error).message))
  }

  useEffect(() => {
    loadSession()
    const sync = new BroadcastChannel('mindmap-accounts')
    channel.current = sync
    sync.onmessage = () => location.reload()
    function expired() { setSession({ enabled: true, username: null }) }
    window.addEventListener('mindmap-session-expired', expired)
    return () => {
      sync.close()
      window.removeEventListener('mindmap-session-expired', expired)
    }
  }, [])

  async function authenticate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      const current = await api<Session>(register ? '/auth/register' : '/auth/login', request('POST', {
        username: String(form.get('username')).trim(),
        password: form.get('password'),
      }))
      setSession(current)
      setRegister(false)
      channel.current?.postMessage('session updated')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function logout() {
    setSession(await api<Session>('/auth/logout', { method: 'POST' }))
    history.replaceState(null, '', '/')
    channel.current?.postMessage('session updated')
  }

  if (session && !session.enabled) return children()
  if (session?.username) return children(session.username, logout)

  return <main className="account-entry">
    <section className="page-panel account-card">
      <div className="brand"><span className="brand-mark"><Network size={19} /></span><strong>MindMap Agent</strong></div>
      {loadError ? <>
        <p role="alert">{loadError}</p>
        <button className="secondary" onClick={loadSession}>重试</button>
      </> : !session ? <p role="status">正在读取账号状态…</p> : <>
        <h1>{register ? '创建账号' : '登录工作台'}</h1>
        <form className="key-form" onSubmit={authenticate}>
          <label>账号名<input name="username" autoComplete="username" required
            pattern="[A-Za-z0-9_]{3,32}" title="使用 3–32 位字母、数字或下划线" /></label>
          <label>密码<input name="password" type="password" required minLength={12} maxLength={128}
            autoComplete={register ? 'new-password' : 'current-password'}
            placeholder={register ? '至少 12 个字符' : undefined} /></label>
          {error && <p className="inline-error" role="alert">{error}</p>}
          <button className="primary" type="submit" disabled={busy}>{register ? '注册' : '登录'}</button>
        </form>
        <button type="button" className="secondary" disabled={busy} onClick={() => { setRegister(!register); setError('') }}>
          {register ? '已有账号，去登录' : '创建账号'}
        </button>
      </>}
    </section>
  </main>
}
