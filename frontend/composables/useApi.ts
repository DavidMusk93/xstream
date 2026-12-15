import type {
  CreatorInjectResult,
  DeletedStarItem,
  DeletedStarWork,
  FilesConfigResponse,
  PlayDirectResponse,
  RecentPlay,
  TitleComment,
  XInjectResult,
} from '~/types/api'
import { getTraceId, syncTraceIdFromResponse } from './useLogger'

function _headers() {
  return { 'x-trace-id': getTraceId() }
}

export function useApi() {
  const config = useRuntimeConfig()

  async function addTorrent(magnet: string) {
    const res = await $fetch.raw('/torrent/add', {
      baseURL: config.public.apiBase,
      method: 'POST',
      headers: _headers(),
      body: { magnet },
    })
    syncTraceIdFromResponse(res)
    return res._data
  }

  async function getTitleMagnet(code: string) {
    const res = await $fetch.raw(`/api/stars/titles/${encodeURIComponent(code)}/magnet`, {
      baseURL: config.public.apiBase,
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as { code: string; magnet: string }
  }

  async function getCacheMetrics() {
    const res = await $fetch.raw('/api/cache/metrics', {
      baseURL: config.public.apiBase,
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data
  }

  async function getCacheItems() {
    const res = await $fetch.raw('/api/cache', {
      baseURL: config.public.apiBase,
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data
  }

  async function deleteCache(hash: string) {
    const res = await $fetch.raw(`/api/cache/${hash}`, {
      baseURL: config.public.apiBase,
      method: 'DELETE',
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data
  }

  async function pauseTorrent(hash: string, force = true) {
    const res = await $fetch.raw('/torrent/pause', {
      baseURL: config.public.apiBase,
      method: 'POST',
      headers: _headers(),
      body: { hash, time: 0, duration: 0, force },
    })
    syncTraceIdFromResponse(res)
    return res._data
  }

  async function resumeTorrent(hash: string) {
    const res = await $fetch.raw('/torrent/resume', {
      baseURL: config.public.apiBase,
      method: 'POST',
      headers: _headers(),
      body: { hash, time: 0, duration: 0 },
    })
    syncTraceIdFromResponse(res)
    return res._data
  }

  async function deleteStar(code: string) {
    const res = await $fetch.raw(`/api/stars/${code}`, {
      baseURL: config.public.apiBase,
      method: 'DELETE',
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as { code: string; name?: string; deleted: boolean; deleted_id?: number | null }
  }

  async function listDeletedStars(opts?: { q?: string; includeRestored?: boolean; limit?: number }) {
    const params = new URLSearchParams()
    if (opts?.q) params.set('q', opts.q)
    if (opts?.includeRestored === false) params.set('include_restored', 'false')
    if (opts?.limit) params.set('limit', String(opts.limit))
    const qs = params.toString()
    const res = await $fetch.raw(`/api/stars/deleted${qs ? `?${qs}` : ''}`, {
      baseURL: config.public.apiBase,
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as { items: DeletedStarItem[]; total: number }
  }

  async function getDeletedStarWorks(deletedId: number, refresh = false) {
    const res = await $fetch.raw(`/api/stars/deleted/${deletedId}/works`, {
      baseURL: config.public.apiBase,
      headers: _headers(),
      query: refresh ? { refresh: 1 } : undefined,
    })
    syncTraceIdFromResponse(res)
    return res._data as {
      star: DeletedStarItem
      works: DeletedStarWork[]
      new_count?: number
      total?: number
    }
  }

  async function restoreDeletedStar(deletedId: number) {
    const res = await $fetch.raw(`/api/stars/deleted/${deletedId}/restore`, {
      baseURL: config.public.apiBase,
      method: 'POST',
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as { restored: boolean; already_active?: boolean; code: string; name: string; handle?: string }
  }

  async function dismissDeletedStar(deletedId: number) {
    const res = await $fetch.raw(`/api/stars/deleted/${deletedId}`, {
      baseURL: config.public.apiBase,
      method: 'DELETE',
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as { id: number; removed: boolean }
  }

  async function listTitleComments(code: string) {
    const res = await $fetch.raw(`/api/comments?code=${encodeURIComponent(code)}`, {
      baseURL: config.public.apiBase,
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return (res._data as { items: TitleComment[] }).items ?? []
  }

  async function addTitleComment(payload: { code: string; star_code?: string; content: string; color?: string }) {
    const res = await $fetch.raw('/api/comments', {
      baseURL: config.public.apiBase,
      method: 'POST',
      headers: _headers(),
      body: payload,
    })
    syncTraceIdFromResponse(res)
    return res._data as TitleComment
  }

  async function deleteTitleComment(commentId: number) {
    const res = await $fetch.raw(`/api/comments/${commentId}`, {
      baseURL: config.public.apiBase,
      method: 'DELETE',
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as { id: number; deleted: boolean }
  }

  async function likeTitle(code: string, liked: boolean) {
    const res = await $fetch.raw('/api/stars/like', {
      baseURL: config.public.apiBase,
      method: 'POST',
      headers: _headers(),
      body: { code, liked },
    })
    syncTraceIdFromResponse(res)
    return res._data
  }

  async function getSyncStatus() {
    const res = await $fetch.raw('/api/stars/sync', {
      baseURL: config.public.apiBase,
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as { running: boolean; elapsed?: number; last_error?: string | null }
  }

  async function getXAgentBrief(staleHours = 72) {
    const res = await $fetch.raw(`/api/social/x/agent-brief?stale_hours=${staleHours}`, {
      baseURL: config.public.apiBase,
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as {
      prompt_markdown: string
      work_queue: { stars_needing_check: number; creators_stale: string[] }
      endpoints: Record<string, string>
    }
  }

  async function injectX(star: string | null, content: string) {
    const res = await $fetch.raw('/api/social/x', {
      baseURL: config.public.apiBase,
      method: 'POST',
      headers: _headers(),
      body: { star, content },
    })
    syncTraceIdFromResponse(res)
    return res._data as { updated: number; results: XInjectResult[] }
  }

  /**
   * Pornographic creators (owner's adult X follows, not library stars). Injected by
   * the external bot with the same payload shapes as stars; 10 posts each.
   */
  async function injectCreators(content: string | Record<string, unknown>) {
    const res = await $fetch.raw('/api/social/x/creators', {
      baseURL: config.public.apiBase,
      method: 'POST',
      headers: _headers(),
      body: { content },
    })
    syncTraceIdFromResponse(res)
    return res._data as { updated: number; results: CreatorInjectResult[] }
  }

  async function unfollowCreator(handle: string) {
    const res = await $fetch.raw(`/api/social/x/creators/${handle}`, {
      baseURL: config.public.apiBase,
      method: 'DELETE',
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as { handle: string; deleted: boolean }
  }

  async function playDirect(magnet: string) {
    const res = await $fetch.raw('/api/play/direct', {
      baseURL: config.public.apiBase,
      method: 'POST',
      headers: _headers(),
      body: { magnet },
    })
    syncTraceIdFromResponse(res)
    return res._data as PlayDirectResponse
  }

  async function listRecentPlays() {
    const res = await $fetch.raw('/api/play/recent', {
      baseURL: config.public.apiBase,
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return ((res._data as { items?: RecentPlay[] } | undefined)?.items ?? []) as RecentPlay[]
  }

  async function deleteRecentPlay(hash: string) {
    const res = await $fetch.raw(`/api/play/${hash}`, {
      baseURL: config.public.apiBase,
      method: 'DELETE',
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as { ok: boolean }
  }

  async function filesConfig() {
    const res = await $fetch.raw('/api/files/config', {
      baseURL: config.public.apiBase,
      headers: _headers(),
    })
    syncTraceIdFromResponse(res)
    return res._data as FilesConfigResponse
  }

  return {
    getXAgentBrief,
    injectX,
    injectCreators,
    unfollowCreator,
    addTorrent,
    getTitleMagnet,
    getCacheMetrics,
    getCacheItems,
    deleteCache,
    pauseTorrent,
    resumeTorrent,
    deleteStar,
    listDeletedStars,
    getDeletedStarWorks,
    restoreDeletedStar,
    dismissDeletedStar,
    listTitleComments,
    addTitleComment,
    deleteTitleComment,
    likeTitle,
    getSyncStatus,
    playDirect,
    listRecentPlays,
    deleteRecentPlay,
    filesConfig,
  }
}
