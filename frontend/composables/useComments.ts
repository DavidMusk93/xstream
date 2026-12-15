import type { TitleComment } from '~/types/api'

const DANMAKU_PREF_KEY = 'xstream_danmaku_enabled'

// Module-level cache shared across StarCard instances.
const commentsByCode = reactive<Record<string, TitleComment[]>>({})
const fetchedCodes = new Set<string>()
const inflightFetches = new Map<string, Promise<TitleComment[]>>()
const danmakuEnabled = ref(true)
let prefLoaded = false
let sseBound = false

function ensureInit() {
  if (import.meta.client && !prefLoaded) {
    prefLoaded = true
    try {
      const saved = localStorage.getItem(DANMAKU_PREF_KEY)
      if (saved === '0' || saved === 'false') danmakuEnabled.value = false
    } catch {
      // ignore storage errors
    }
  }
  if (import.meta.client && !sseBound) {
    sseBound = true
    const { onServerEvent } = useEventSource()
    onServerEvent('comment.added', (rec: TitleComment) => {
      if (!rec?.code) return
      const key = rec.code.toUpperCase()
      const list = commentsByCode[key] ?? []
      if (!list.some((c) => c.id === rec.id)) {
        commentsByCode[key] = [rec, ...list]
      }
      fetchedCodes.add(key)
    })
    onServerEvent('comment.deleted', (payload: { id: number; code: string }) => {
      if (!payload?.code) return
      const key = payload.code.toUpperCase()
      if (commentsByCode[key]) {
        commentsByCode[key] = commentsByCode[key].filter((c) => c.id !== payload.id)
      }
    })
  }
}

export function useComments() {
  ensureInit()
  const { listTitleComments, addTitleComment, deleteTitleComment } = useApi()

  function toggleDanmaku() {
    danmakuEnabled.value = !danmakuEnabled.value
    if (import.meta.client) {
      try {
        localStorage.setItem(DANMAKU_PREF_KEY, danmakuEnabled.value ? '1' : '0')
      } catch {
        // ignore
      }
    }
  }

  function getComments(code: string | undefined): TitleComment[] {
    if (!code) return []
    return commentsByCode[code.toUpperCase()] ?? []
  }

  async function loadComments(code: string | undefined): Promise<TitleComment[]> {
    if (!code) return []
    const key = code.toUpperCase()
    if (fetchedCodes.has(key)) return commentsByCode[key] ?? []
    const existing = inflightFetches.get(key)
    if (existing) return existing

    const p = listTitleComments(key)
      .then((items) => {
        commentsByCode[key] = items
        fetchedCodes.add(key)
        return items
      })
      .catch(() => commentsByCode[key] ?? [])
      .finally(() => {
        inflightFetches.delete(key)
      })
    inflightFetches.set(key, p)
    return p
  }

  async function postComment(payload: {
    code: string
    star_code?: string
    content: string
    color?: string
  }): Promise<TitleComment> {
    const rec = await addTitleComment(payload)
    const key = rec.code.toUpperCase()
    const list = commentsByCode[key] ?? []
    if (!list.some((c) => c.id === rec.id)) {
      commentsByCode[key] = [rec, ...list]
    }
    fetchedCodes.add(key)
    return rec
  }

  async function removeComment(code: string, commentId: number) {
    const key = code.toUpperCase()
    await deleteTitleComment(commentId)
    if (commentsByCode[key]) {
      commentsByCode[key] = commentsByCode[key].filter((c) => c.id !== commentId)
    }
  }

  return {
    danmakuEnabled,
    toggleDanmaku,
    getComments,
    loadComments,
    postComment,
    removeComment,
  }
}
