export interface CacheTierL1 {
  used_bytes: number
  used_human: string
  max_bytes: number
  max_human: string
  active: number
  total: number
  hashes: string[]
}

export interface CacheTierL2 {
  used_bytes: number
  used_human: string
  available_bytes: number
  available_human: string
  total_bytes: number
  total_human: string
}

export interface CacheTierL3 {
  healthy: boolean
  used_bytes: number
  used_human: string
  available_bytes: number
  available_human: string
  total_bytes: number
  total_human: string
  archived_count: number
  hashes: string[]
}

export interface CacheTiersResponse {
  l1: CacheTierL1
  l2: CacheTierL2
  l3: CacheTierL3
}

const BTIH_RE = /xt=urn:btih:([a-f0-9]{40})/i

export function extractMagnetHash(magnet?: string | null): string {
  if (!magnet) return ''
  const m = magnet.match(BTIH_RE)
  return m ? m[1].toLowerCase() : ''
}

const tiers = ref<CacheTiersResponse | null>(null)
const l3HashSet = ref<Set<string>>(new Set())
const l1HashSet = ref<Set<string>>(new Set())
let inflight: Promise<void> | null = null
let fetchedAt = 0

export function useCacheTiers() {
  const config = useRuntimeConfig()

  async function refreshTiers(force = false): Promise<void> {
    if (!import.meta.client) return
    const now = Date.now()
    if (!force && tiers.value && now - fetchedAt < 30_000) return
    if (inflight) return inflight
    inflight = (async () => {
      try {
        const res = await $fetch<CacheTiersResponse>('/api/cache/tiers', {
          baseURL: config.public.apiBase,
          query: force ? { force: 'true' } : undefined,
        })
        tiers.value = res
        l3HashSet.value = new Set((res.l3?.hashes || []).map(h => h.toLowerCase()))
        l1HashSet.value = new Set((res.l1?.hashes || []).map(h => h.toLowerCase()))
        fetchedAt = Date.now()
      } catch {
        // best-effort; UI gracefully omits tier badges when unavailable
      } finally {
        inflight = null
      }
    })()
    return inflight
  }

  function getCacheTier(magnet?: string | null): 'L3' | 'L1' | null {
    const h = extractMagnetHash(magnet)
    if (!h) return null
    if (l3HashSet.value.has(h)) return 'L3'
    if (l1HashSet.value.has(h)) return 'L1'
    return null
  }

  return {
    tiers,
    l3HashSet,
    l1HashSet,
    refreshTiers,
    getCacheTier,
  }
}
