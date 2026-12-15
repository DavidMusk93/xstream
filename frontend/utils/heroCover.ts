import type { Title } from '~/types/api'

/** Instant LQIP while the mid hero decodes. */
export function heroLqipSrc(t: Title): string | null {
  if (t.cover_thumb_url) return t.cover_thumb_url
  return null
}

/** Smallest hero URL that still covers the ~760px stage (mid > thumb > full). */
export function heroSrc(t: Title): string {
  if (t.cover_mid_url) return t.cover_mid_url
  if (t.cover_thumb_url) return t.cover_thumb_url
  if (t.cover_url) return t.cover_url
  return `/api/cover/${t.code}`
}

export function heroSrcWithRetry(t: Title, attempt: number): string {
  const base = heroSrc(t)
  if (attempt <= 0) return base
  const sep = base.includes('?') ? '&' : '?'
  return `${base}${sep}_r=${attempt}`
}

export function heroSrcTier(t: Title): 'mid' | 'thumb' | 'full' | 'api' {
  if (t.cover_mid_url) return 'mid'
  if (t.cover_thumb_url) return 'thumb'
  if (t.cover_url?.startsWith('/images/')) return 'full'
  return 'api'
}

export function heroSrcset(t: Title): string | undefined {
  const candidates: string[] = []
  if (t.cover_thumb_url) candidates.push(`${t.cover_thumb_url} 400w`)
  if (t.cover_mid_url) candidates.push(`${t.cover_mid_url} 800w`)
  if (t.cover_url && t.cover_url.startsWith('/images/')) {
    candidates.push(`${t.cover_url} ${t.cover_w || 1600}w`)
  }
  return candidates.length > 1 ? candidates.join(', ') : undefined
}

const ready = new Set<string>()
const inflight = new Map<string, Promise<void>>()

// Cap concurrent background image prefetches so high-RTT / lossy direct links
// (no proxy over HTTP/2) never suffer head-of-line blocking from dozens of
// competing 100KB cover downloads.
const MAX_PREFETCH_CONCURRENCY = 2
const MAX_QUEUE_LEN = 12
let activePrefetches = 0
interface QueueJob {
  code: string
  url: string
  resolve: () => void
}
const prefetchQueue: QueueJob[] = []

function pumpPrefetchQueue() {
  while (activePrefetches < MAX_PREFETCH_CONCURRENCY && prefetchQueue.length > 0) {
    const job = prefetchQueue.shift()!
    if (ready.has(job.code)) {
      inflight.delete(job.code)
      job.resolve()
      continue
    }
    activePrefetches++
    const img = new Image()
    img.decoding = 'async'
    const finish = (ok: boolean) => {
      activePrefetches = Math.max(0, activePrefetches - 1)
      if (ok) ready.add(job.code)
      inflight.delete(job.code)
      job.resolve()
      pumpPrefetchQueue()
    }
    img.onload = () => {
      if (typeof img.decode === 'function') {
        img.decode().then(() => finish(true)).catch(() => finish(true))
      } else {
        finish(true)
      }
    }
    img.onerror = () => finish(false)
    img.src = job.url
  }
}

export function isHeroCoverReady(code: string): boolean {
  return ready.has(code.toUpperCase())
}

export function markHeroCoverReady(code: string) {
  ready.add(code.toUpperCase())
}

function enqueuePrefetch(t: Title, priority: 'high' | 'low'): Promise<void> {
  const code = t.code.toUpperCase()
  if (ready.has(code)) return Promise.resolve()
  const existing = inflight.get(code)
  if (existing) return existing

  const url = heroSrc(t)
  const p = new Promise<void>((resolve) => {
    const job: QueueJob = { code, url, resolve }
    if (priority === 'high') {
      prefetchQueue.unshift(job)
    } else {
      prefetchQueue.push(job)
    }
    // Drop oldest low-priority tail jobs when user scrolls rapidly across shelves.
    while (prefetchQueue.length > MAX_QUEUE_LEN) {
      const dropped = prefetchQueue.pop()!
      inflight.delete(dropped.code)
      dropped.resolve()
    }
    pumpPrefetchQueue()
  })
  inflight.set(code, p)
  return p
}

/** Warm mid/full decode cache with bounded concurrency (high priority for active/peeked). */
export function prefetchHeroCover(
  t: Title | null | undefined,
  priority: 'high' | 'low' = 'high',
): Promise<void> {
  if (!t?.code) return Promise.resolve()
  return enqueuePrefetch(t, priority)
}

export function prefetchHeroNeighbors(titles: Title[], index: number, radius = 2) {
  if (!titles.length) return
  void prefetchHeroCover(titles[index], 'high')
  for (let d = 1; d <= radius; d++) {
    const prio: 'high' | 'low' = d === 1 ? 'high' : 'low'
    void prefetchHeroCover(titles[index + d], prio)
    void prefetchHeroCover(titles[index - d], prio)
  }
}
