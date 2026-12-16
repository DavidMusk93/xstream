import type { DeletedStarItem, DeletedStarWork } from '~/types/api'

// Shared Delete Replay state + local cache (see docs/design/deletion-design.md §6).
//
// One Nuxt state atom feeds the homepage badge/stats and DeletedStarsPanel.
// The list and loaded works previews are persisted in localStorage so a
// revisit paints real StarCards immediately (stale-while-revalidate): cached
// data is shown at once, and mounted cards re-fetch silently once older than
// WORKS_STALE_MS. After the list lands, the first few unrestored stars are
// prefetched while the browser is idle so entering Replay is already warm.
const REPLAY_LIST_LIMIT = 350
const LIST_CACHE_KEY = 'xstream.replay.list.v1'
const WORKS_CACHE_KEY = 'xstream.replay.works.v1'
const CACHE_MAX_AGE_MS = 24 * 60 * 60 * 1000
const WORKS_STALE_MS = 10 * 60 * 1000 // matches the backend preview cache TTL
const MAX_CACHED_WORKS = 40
const PERSIST_DEBOUNCE_MS = 700

export interface ReplayWorksState {
  loading: boolean
  syncing: boolean
  error: string
  works: DeletedStarWork[] | null
  newCount: number
  savedAt: number
  /** Works that arrived while the user was scrolling; promoted on settle so
   *  mid-gesture responses never swap a placeholder for a heavy StarCard. */
  pendingWorks?: DeletedStarWork[] | null
  pendingNewCount?: number
  pendingSavedAt?: number
}

export interface ReplayLoadResult {
  ok: boolean
  skipped?: boolean
  error: string
  newCount?: number
}

// Module-scoped flags/promises: async work and cross-instance guards cannot
// live in useState.
let inflight: Promise<void> | null = null
let cacheHydrated = false
let revalidated = false
let prefetchedTop = false
let persistTimer: ReturnType<typeof setTimeout> | null = null
let scrollingNow = false

export function useDeletedReplay() {
  const { listDeletedStars, getDeletedStarWorks } = useApi()
  const items = useState<DeletedStarItem[]>('xstream-replay-items', () => [])
  const loaded = useState<boolean>('xstream-replay-loaded', () => false)
  const loading = useState<boolean>('xstream-replay-loading', () => false)
  const error = useState<string>('xstream-replay-error', () => '')
  const worksById = useState<Record<number, ReplayWorksState>>('xstream-replay-works', () => ({}))

  function persistListCache() {
    if (!import.meta.client) return
    try {
      localStorage.setItem(LIST_CACHE_KEY, JSON.stringify({ savedAt: Date.now(), items: items.value }))
    } catch {
      // Private mode / quota: cache is best-effort, never break the UI.
    }
  }

  function scheduleWorksPersist() {
    if (!import.meta.client || persistTimer) return
    persistTimer = setTimeout(() => {
      persistTimer = null
      try {
        const entries = Object.entries(worksById.value)
          .filter(([, st]) => Array.isArray(st?.works))
          .sort((a, b) => (b[1].savedAt || 0) - (a[1].savedAt || 0))
          .slice(0, MAX_CACHED_WORKS)
        const out: Record<string, { works: DeletedStarWork[]; newCount: number; savedAt: number }> = {}
        for (const [id, st] of entries) {
          out[id] = { works: st.works!, newCount: st.newCount || 0, savedAt: st.savedAt || 0 }
        }
        localStorage.setItem(WORKS_CACHE_KEY, JSON.stringify(out))
      } catch {
        try {
          localStorage.removeItem(WORKS_CACHE_KEY)
        } catch {
          // ignore
        }
      }
    }, PERSIST_DEBOUNCE_MS)
  }

  function hydrateCache() {
    if (!import.meta.client || cacheHydrated) return
    cacheHydrated = true
    const now = Date.now()
    try {
      const raw = localStorage.getItem(LIST_CACHE_KEY)
      if (raw) {
        const parsed = JSON.parse(raw)
        if (
          parsed &&
          typeof parsed.savedAt === 'number' &&
          now - parsed.savedAt < CACHE_MAX_AGE_MS &&
          Array.isArray(parsed.items)
        ) {
          items.value = parsed.items as DeletedStarItem[]
          loaded.value = true
        }
      }
    } catch {
      // ignore corrupt cache
    }
    try {
      const raw = localStorage.getItem(WORKS_CACHE_KEY)
      if (raw) {
        const parsed = JSON.parse(raw)
        if (parsed && typeof parsed === 'object') {
          const kept = Object.entries(parsed)
            .filter(([, e]: [string, any]) => {
              return (
                e &&
                Array.isArray(e.works) &&
                typeof e.savedAt === 'number' &&
                now - e.savedAt < CACHE_MAX_AGE_MS
              )
            })
            .sort((a, b: any) => (b[1].savedAt || 0) - (a[1].savedAt || 0))
            .slice(0, MAX_CACHED_WORKS)
          for (const [key, e] of kept as [string, any][]) {
            const id = Number(key)
            if (!id) continue
            worksById.value[id] = {
              loading: false,
              syncing: false,
              error: '',
              works: e.works as DeletedStarWork[],
              newCount: Number(e.newCount) || 0,
              savedAt: Number(e.savedAt) || 0,
            }
          }
        }
      }
    } catch {
      // ignore corrupt cache
    }
  }

  onMounted(() => {
    hydrateCache()
  })

  async function fetchReplay(force = false): Promise<void> {
    if (inflight) return inflight
    if (!force && revalidated && loaded.value) return
    loading.value = items.value.length === 0
    if (items.value.length === 0) error.value = ''
    inflight = (async () => {
      try {
        const res = await listDeletedStars({ limit: REPLAY_LIST_LIMIT, includeRestored: true })
        items.value = res.items ?? []
        loaded.value = true
        revalidated = true
        error.value = ''
        persistListCache()
      } catch (e: any) {
        // Keep a cached list visible; only an empty list surfaces the error.
        if (items.value.length === 0) {
          error.value = e?.data?.detail || e?.message || 'Failed to load delete history'
        }
      } finally {
        loading.value = false
        inflight = null
      }
    })()
    return inflight
  }

  function isWorksFresh(id: number): boolean {
    const st = worksById.value[id]
    return !!st?.works && Date.now() - (st.savedAt || 0) < WORKS_STALE_MS
  }

  async function loadWorks(
    item: DeletedStarItem,
    refresh = false,
    opts?: { background?: boolean },
  ): Promise<ReplayLoadResult> {
    const id = item.id
    let st = worksById.value[id]
    if (st && (st.loading || st.syncing)) {
      return { ok: false, skipped: true, error: '' }
    }
    const hasWorks = !!st?.works
    if (!st) {
      worksById.value[id] = {
        loading: false,
        syncing: false,
        error: '',
        works: null,
        newCount: 0,
        savedAt: 0,
      }
      st = worksById.value[id]
    }
    st = worksById.value[id]!
    // Silent background revalidation of cached works: keep the card painted,
    // no spinner, no placeholder; only an explicit sync button shows progress.
    const silent = !!opts?.background && hasWorks
    if (!silent) {
      if (opts?.background) st.loading = !hasWorks
      else if (refresh && hasWorks) st.syncing = true
      else st.loading = true
    }
    if (!hasWorks) st.error = ''
    try {
      const res = await getDeletedStarWorks(id, refresh)
      const works = res.works ?? []
      const newCount = works.filter((w) => w.is_new).length
      const savedAt = Date.now()
      if (scrollingNow && !refresh) {
        st.pendingWorks = works
        st.pendingNewCount = newCount
        st.pendingSavedAt = savedAt
      } else {
        st.works = works
        st.newCount = newCount
        st.savedAt = savedAt
      }
      scheduleWorksPersist()
      return { ok: true, error: '', newCount }
    } catch (e: any) {
      const msg = e?.data?.detail || e?.message || 'Failed to load works'
      // Cached works stay on screen on a failed background revalidation; only
      // a cold load without any works shows the per-card error state.
      if (!hasWorks) st.error = msg
      return { ok: false, error: msg }
    } finally {
      st.loading = false
      st.syncing = false
    }
  }

  function promotePendingWorks() {
    let changed = false
    for (const key of Object.keys(worksById.value)) {
      const st = worksById.value[Number(key)]
      if (st?.pendingWorks) {
        st.works = st.pendingWorks
        st.newCount = st.pendingNewCount ?? st.newCount
        st.savedAt = st.pendingSavedAt ?? st.savedAt
        st.pendingWorks = null
        st.pendingNewCount = undefined
        st.pendingSavedAt = undefined
        changed = true
      }
    }
    if (changed) scheduleWorksPersist()
  }

  function setScrollBusy(busy: boolean) {
    scrollingNow = busy
  }

  function forgetWorks(id: number) {
    if (worksById.value[id]) {
      delete worksById.value[id]
      scheduleWorksPersist()
    }
  }

  /** Warm the first few unrestored stars while the browser is idle so entering
   *  Replay paints real StarCards immediately on a cold cache. */
  function prefetchTopWorks(count = 2) {
    if (!import.meta.client || prefetchedTop) return
    prefetchedTop = true
    const run = () => {
      const targets = items.value
        .filter((i) => !i.already_followed && !i.restored_at && i.star_page_url)
        .slice(0, count)
      targets.forEach((item, idx) => {
        if (isWorksFresh(item.id)) return
        const st = worksById.value[item.id]
        if (st?.loading || st?.syncing) return
        setTimeout(() => {
          const cur = items.value.find((i) => i.id === item.id)
          if (!cur || cur.already_followed) return
          void loadWorks(cur, false, { background: !!worksById.value[item.id]?.works }).then((res) => {
            if (!res.ok) return
            const works = worksById.value[item.id]?.works
            const cover = works?.[0]?.cover_url
            if (cover) {
              const img = new Image()
              img.decoding = 'async'
              img.src = cover
            }
          })
        }, idx * 250)
      })
    }
    if (typeof window !== 'undefined' && 'requestIdleCallback' in window) {
      ;(window as any).requestIdleCallback(run, { timeout: 2500 })
    } else {
      setTimeout(run, 900)
    }
  }

  return {
    items,
    loaded,
    loading,
    error,
    worksById,
    fetchReplay,
    loadWorks,
    promotePendingWorks,
    setScrollBusy,
    isWorksFresh,
    forgetWorks,
    persistListCache,
    prefetchTopWorks,
  }
}
