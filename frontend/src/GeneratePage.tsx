import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowRight, ArrowUp, File, LoaderCircle, Network, Paperclip, SlidersHorizontal, X } from 'lucide-react'
import { active, api, request, stageText, type ChatContext, type ChatMessage, type Job, type Preferences } from './model'

const stageOrder = ['queued', 'parse', 'plan', 'extract', 'integrate', 'build', 'review', 'repair', 'save']

type Props = {
  job: Job | null
  prefs: Preferences
  submitting: boolean
  openResults: (job: Job) => void
  preference: (next: Preferences) => void
  submit: (files: File[], focus: string) => Promise<boolean>
  context: ChatContext | null
  configured: boolean | undefined
  settings: () => void
}

export function GeneratePage({ job, prefs, submitting, openResults, preference, submit, context, configured, settings }: Props) {
  const [files, setFiles] = useState<File[]>([])
  const [dragging, setDragging] = useState(false)
  const [error, setError] = useState('')
  const [text, setText] = useState('')
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [asking, setAsking] = useState(false)
  const [showOptions, setShowOptions] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const end = useRef<HTMLDivElement>(null)
  const sending = useRef(false)
  const working = active(job) || submitting
  const blocked = asking || working

  useEffect(() => {
    if (messages.length) end.current?.scrollIntoView({ block: 'end' })
  }, [messages, asking])

  function add(items: File[]) {
    const accepted = items.filter(file => /\.(pdf|pptx|docx)$/i.test(file.name) && file.size <= 25 * 1024 * 1024)
    const next = [...files]
    for (const file of accepted) {
      if (!next.some(prior => prior.name === file.name && prior.size === file.size && prior.lastModified === file.lastModified)) {
        next.push(file)
      }
    }
    const tooLarge = next.length > 10 || next.reduce((sum, file) => sum + file.size, 0) > 80 * 1024 * 1024
    setError(tooLarge ? '一次最多 10 份课件，总大小限 80 MB。' :
      accepted.length < items.length ? '支持 PDF、PPTX、DOCX，单份大小限 25 MB。' : '')
    if (!tooLarge) setFiles(next)
  }

  async function send(event: FormEvent) {
    event.preventDefault()
    const question = text.trim()
    if (sending.current || blocked || !files.length && !question) return
    if (configured === false) { settings(); return }
    if (files.length && question.length > 800) { setError('导图生成重点最多 800 字。'); return }
    setError('')
    sending.current = true
    try {
      if (files.length) {
        if (await submit(files, question)) { setFiles([]); setText(''); setShowOptions(false) }
        return
      }
      setAsking(true)
      setText('')
      setMessages([...messages, { role: 'user', text: question }])
      const history = messages.slice(-8).map(message => ({ ...message, text: message.text.slice(0, 4000) }))
      const result = await api<{ answer: string }>('/chat', request('POST', {
        question, history, map_id: context?.mapId, node_id: context?.nodeId,
      }))
      setMessages(current => [...current, { role: 'assistant', text: result.answer }])
    } catch (reason) {
      setText(question)
      setMessages(messages)
      setError((reason as Error).message)
    } finally {
      setAsking(false)
      sending.current = false
    }
  }

  const progress = job ? ((job.completed + Math.max(0, stageOrder.indexOf(job.stage.replace(/^retry_/, ''))) / 9) / job.total) : 0
  return <section className="study-page" aria-label="学习工作台"
    onDragOver={event => {
      if (!event.dataTransfer.types.includes('Files')) return
      event.preventDefault()
      event.dataTransfer.dropEffect = !context && !blocked ? 'copy' : 'none'
      setDragging(!context && !blocked)
    }}
    onDragLeave={event => {
      if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false)
    }}
    onDrop={event => {
      if (!event.dataTransfer.types.includes('Files')) return
      event.preventDefault()
      setDragging(false)
      if (!context && !blocked) add(Array.from(event.dataTransfer.files))
    }}>
    {dragging && !context && !blocked && <div className="study-drop-overlay" role="status">
      <span><Paperclip size={20} />松开即可添加课件</span>
    </div>}
    <div className="study-scroll">
      <div className={`study-thread${messages.length ? '' : ' study-start'}`}>
        {!messages.length && <div className="study-intro">
          <div className="study-mark"><Network size={34} strokeWidth={1.45} /></div>
          <h1>{context ? '沿着导图继续学' : '从课件开始'}</h1>
          <p>{context ? '围绕选中的导图内容提问。' : '拖入或选择课件生成思维导图，也可以直接提问。'}</p>
          {!context && configured === false && <p>可直接查看示例导图和课件资料库，使用 AI 功能时再配置 DeepSeek API Key。</p>}
          {!context && <button type="button" className="secondary study-attach" disabled={blocked}
            onClick={() => input.current?.click()}><Paperclip size={16} />添加课件</button>}
        </div>}
        <div className="study-messages" aria-live="polite">
          {messages.map((message, index) => <article key={index} className={`study-message message-${message.role}`}>
            {message.role === 'assistant' && <span className="answer-mark" aria-label="MindMap Agent"><Network size={16} /></span>}
            <p>{message.text}</p>
          </article>)}
          {asking && <div className="study-thinking" role="status"><LoaderCircle size={17} className="spinner" />正在整理回答</div>}
        </div>
        {job && <section className="job generation-status" aria-live="polite">
          <div className="job-heading"><strong>{stageText[job.stage] ?? job.stage}</strong><span>已处理 {job.completed}/{job.total}</span></div>
          <div className="job-track"><div style={{ width: `${active(job) ? Math.max(3, Math.min(progress * 100, 98)) : 100}%` }} /></div>
          {job.current && active(job) && <p className="active-file" title={job.current}>{job.current}{job.steps ? ` · 分块或轮次 ${job.step}/${job.steps}` : ''}</p>}
          {!active(job) && job.map_ids.length > 0 && <button className="secondary result-link" onClick={() => openResults(job)}>
            查看 {job.map_ids.length} 张导图 <ArrowRight size={15} /></button>}
          {job.errors.length > 0 && <details className="job-errors">
            <summary>{job.errors.length} 份课件未生成</summary>
            <ul>{job.errors.map((failure, index) => <li key={index}><strong>{failure.file || '任务'}</strong><span>{failure.message}</span></li>)}</ul>
          </details>}
        </section>}
        <div ref={end} />
      </div>
    </div>
    <form onSubmit={event => void send(event)} className="study-composer">
      {!context && <input ref={input} type="file" accept=".pdf,.pptx,.docx" multiple hidden aria-label="上传课件"
        onChange={event => { add(Array.from(event.target.files ?? [])); event.target.value = '' }} />}
      {context && <span className="context-tag"><Network size={15} />{context.title}</span>}
      {files.length > 0 && <ul className="file-list">{files.map((file, index) =>
        <li key={`${file.name}-${index}`}><File size={14} /><span title={file.name}>{file.name}</span>
          <button type="button" className="quiet-icon" disabled={blocked} aria-label={`移除 ${file.name}`}
            onClick={() => setFiles(files.filter((_, current) => current !== index))}><X size={14} /></button></li>)}</ul>}
      {error && <p className="inline-error" role="alert">{error}</p>}
      <textarea className="study-input" aria-label={files.length ? '导图生成重点' : '提问'} rows={2} maxLength={files.length ? 800 : 2000}
        value={text} placeholder={files.length ? '想在导图中重点梳理什么？（可选）' : '输入你的问题'}
        readOnly={blocked} onChange={event => setText(event.target.value)}
        onKeyDown={event => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault(); event.currentTarget.form?.requestSubmit()
          }
        }} />
      {showOptions && <div className="generation-options" id="generation-options">
        <label>输出语言<select value={prefs.language} onChange={event => preference({ ...prefs, language: event.target.value as Preferences['language'] })}>
          <option value="zh">简体中文</option><option value="en">English</option>
        </select></label>
        <label>详细程度<select value={prefs.detail} onChange={event => preference({ ...prefs, detail: event.target.value as Preferences['detail'] })}>
          <option value="concise">简洁</option><option value="standard">标准</option><option value="detailed">详细</option>
        </select></label>
        <label>生成方式<select value={prefs.mode} onChange={event => preference({ ...prefs, mode: event.target.value as Preferences['mode'] })}>
          <option value="independent">逐份生成</option><option value="merged">合并成一张导图</option>
        </select></label>
      </div>}
      <div className="composer-actions">
        {!context && <>
          <button type="button" className="quiet-icon attach-action" disabled={blocked} onClick={() => input.current?.click()}
            title="附加课件" aria-label="附加课件"><Paperclip size={18} /></button>
          <button type="button" className="composer-options" aria-expanded={showOptions} aria-controls="generation-options"
            onClick={() => setShowOptions(current => !current)}><SlidersHorizontal size={15} /><span>生成设置</span></button>
        </>}
        <div className="composer-spacer" />
        <span className="composer-model">DeepSeek Flash</span>
        <button type="submit" className="primary composer-send" disabled={blocked || (!files.length && !text.trim())}
          aria-label={files.length ? '生成思维导图' : '发送问题'} title={files.length ? '生成思维导图' : '发送问题'}>
          {blocked ? <LoaderCircle size={18} className="spinner" /> : <ArrowUp size={18} />}
          {files.length > 0 && <span>生成导图</span>}
        </button>
      </div>
    </form>
  </section>
}

