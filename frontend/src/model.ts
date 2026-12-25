export type Preferences = {
  language: 'zh' | 'en'
  detail: 'concise' | 'standard' | 'detailed'
  mode: 'independent' | 'merged'
}

export type KnowledgeNode = {
  kind?: 'content' | 'group'
  id: string
  title: string
  body: string
  latex: string
  sources: string[]
  children: KnowledgeNode[]
}

export type Point = { x: number; y: number }
export type Content = { root: KnowledgeNode; positions: Record<string, Point>; collapsed: string[] }
type MapMetadata = { id: string; job_id: string; title: string; created_at: string; updated_at: string; revision: number }
export type MapSummary = MapMetadata & { source_names: string[] }
export type MapRecord = MapMetadata & {
  content: Content
  warnings: string[]
  preferences: Preferences
}
export type Job = {
  id: string
  status: 'queued' | 'running' | 'completed' | 'partial' | 'failed' | 'interrupted'
  stage: string
  current: string
  total: number
  completed: number
  step: number
  steps: number
  map_ids: string[]
  errors: { file: string; message: string }[]
}
export type Source = {
  id: string
  document_id: string
  locator: string
  filename: string
  kind: string
  page: number | null
  text: string
  ocr: boolean
}
export type Version = { revision: number; created_at: string; kind: 'generated' | 'edit' | 'restore' }
export type Proposal = { node_id: string; revision: number; branch: KnowledgeNode }
export type KeyStatus = { source: 'custom' | 'environment' | 'unconfigured' }
export type ChatMessage = { role: 'user' | 'assistant'; text: string }
export type ChatContext = { mapId: string; nodeId?: string; title: string }

export function flatten(root: KnowledgeNode): KnowledgeNode[] {
  return [root, ...root.children.flatMap(flatten)]
}

export function findPath(root: KnowledgeNode, id: string): KnowledgeNode[] {
  if (root.id === id) return [root]
  for (const child of root.children) {
    const path = findPath(child, id)
    if (path.length) return [root, ...path]
  }
  return []
}

export function replace(root: KnowledgeNode, id: string, next: KnowledgeNode | null): KnowledgeNode | null {
  if (root.id === id) return next
  return { ...root, children: root.children.flatMap(child => {
    const updated = replace(child, id, next)
    return updated ? [updated] : []
  }) }
}

export function withRoot(content: Content, root: KnowledgeNode): Content {
  const nodes = flatten(root)
  const ids = new Set(nodes.map(node => node.id))
  const empty = nodes.filter(node => node.kind === 'group' && !node.children.length)
  for (const node of empty) root = replace(root, node.id, { ...node, kind: 'content' })!
  return {
    root,
    positions: Object.fromEntries(Object.entries(content.positions).filter(([id]) => ids.has(id))),
    collapsed: content.collapsed.filter(id => ids.has(id) && !empty.some(node => node.id === id)),
  }
}

export function simpleNode(id: string, title: string, body = '', children: KnowledgeNode[] = [],
                           latex = ''): KnowledgeNode {
  return { id, title, body, children, latex, sources: [] }
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch('/api' + path, options)
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) {
      window.dispatchEvent(new Event('mindmap-session-expired'))
    }
    const result = await response.json().catch(() => null)
    const detail = result?.detail
    const message = typeof detail === 'string' ? detail : detail?.[0]?.msg
    throw new Error(message || `请求失败（${response.status}）`)
  }
  return response.json() as Promise<T>
}

export function request(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

export const defaultPreferences: Preferences = { language: 'zh', detail: 'standard', mode: 'independent' }

export const stageText: Record<string, string> = {
  queued: '等待处理', parse: '解析课件与识别图片', plan: '规划章节与知识结构',
  extract: '提取分块知识点', integrate: '整合知识与去重', build: '构建知识树',
  review: '对照原文检查', repair: '修正问题分支', save: '保存导图',
  retry_extract: '根据反馈重新提取分块', retry_build: '根据反馈调整知识树',
  retry_review: '根据反馈重新检查', retry_repair: '根据反馈重新修正分支',
  completed: '导图已生成', partial: '部分导图已生成', failed: '生成失败', interrupted: '任务已中断',
}

export function active(job: Job | null): boolean {
  return job?.status === 'queued' || job?.status === 'running'
}

export const example: Content = {
  root: simpleNode('example', '学习科学', '学习科学研究人如何理解、记忆与迁移知识。点击分支可查看知识说明。', [
    simpleNode('memory', '记忆与提取', '提取练习有助于判断能否在没有提示的情况下回忆知识。', [
      simpleNode('recall', '主动回忆'), simpleNode('spacing', '间隔复习'),
    ]),
    simpleNode('cognition', '认知负荷', '先掌握关键元素，再处理复杂任务。', [
      simpleNode('attention', '注意力'), simpleNode('chunking', '信息组块'),
    ]),
    simpleNode('practice', '练习与反馈', '对照目标修正下一次练习的做法。', [
      simpleNode('feedback', '及时反馈'), simpleNode('mix', '交错练习'),
    ]),
    simpleNode('transfer', '理解与迁移', '用新情境检验能否识别并应用相同原理。', [
      simpleNode('analogy', '类比推理'), simpleNode('example-node', '生成实例'),
    ]),
  ]),
  positions: {}, collapsed: [],
}

