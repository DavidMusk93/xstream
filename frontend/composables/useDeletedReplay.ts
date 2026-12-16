import type { DeletedStarItem } from '~/types/api'

// Shared Delete Replay state (see docs/design/deletion-design.md §6).
//
// Both the homepage (toggle badge + stats) and DeletedStarsPanel need the
// deleted-star list. Keeping it in one Nuxt state atom means:
//   - one GET /api/stars/deleted per page load instead of three, and
//   - restore/dismiss mutate the same list, so the badge, stats and the
//     shelves stay in sync without a refetch storm.
const REPLAY_LIST_LIMIT = 350

// Module-scoped in-flight promise: async operations cannot live in useState.
let inflight: Promise<void> | null = null

export function useDeletedReplay() {
  const { listDeletedStars } = useApi()
  const items = useState<DeletedStarItem[]>('xstream-replay-items', () => [])
  const loaded = useState<boolean>('xstream-replay-loaded', () => false)
  const loading = useState<boolean>('xstream-replay-loading', () => false)
  const error = useState<string>('xstream-replay-error', () => '')

  async function fetchReplay(force = false): Promise<void> {
    if (inflight) return inflight
    if (loaded.value && !force) return
    loading.value = true
    error.value = ''
    inflight = (async () => {
      try {
        const res = await listDeletedStars({ limit: REPLAY_LIST_LIMIT, includeRestored: true })
        items.value = res.items ?? []
        loaded.value = true
      } catch (e: any) {
        error.value = e?.data?.detail || e?.message || 'Failed to load delete history'
      } finally {
        loading.value = false
        inflight = null
      }
    })()
    return inflight
  }

  return { items, loaded, loading, error, fetchReplay }
}
