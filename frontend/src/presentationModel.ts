export type CoursewareKind = 'pptx' | 'pdf' | 'docx'
export type PresentationTarget = { deckId: string; kind: CoursewareKind; page?: number; locator?: string }
export type IndexStatus = 'queued' | 'indexing' | 'ready' | 'failed'
export type PreviewStatus = 'idle' | 'rendering' | 'ready' | 'failed'

export type Presentation = {
  maps?: { id: string; title: string }[]
  id: string
  name: string
  kind: CoursewareKind
  created_at: string
  index_status: IndexStatus
  index_error: string
  preview_status: PreviewStatus
  preview_error: string
  page_count: number
}

export type SlideEntry = { page: number; title: string; section: string; hidden: boolean; anchor?: string }
export type PresentationDetail = Presentation & { slides: SlideEntry[] }
export type SlideHit = Omit<SlideEntry, 'hidden'> & { deck_id: string; name: string; kind: CoursewareKind; excerpt: string }

export const formatName: Record<CoursewareKind, string> = { pptx: 'PPT', pdf: 'PDF', docx: 'Word' }
export const indexUnit: Record<CoursewareKind, string> = { pptx: '张幻灯片', pdf: '页', docx: '个定位点' }

export const indexStatus: Record<IndexStatus, string> = {
  queued: '等待索引', indexing: '正在建立索引', ready: '可搜索', failed: '索引未完成',
}
