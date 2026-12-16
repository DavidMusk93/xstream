<template>
  <!-- Replay mode content: the fourth homepage shelf view (StarSortToggle
       pill), rendered in place of the library shelves. Each deleted star
       reuses StarCard (replay mode) — the same header, hairline spacing and
       shelf language as the library, with replay metadata/actions injected
       into StarCard's header slots (no second header row).

       Virtualized: 200+ deleted stars exist, but only rows near the viewport
       mount real content. Unmounted rows are a single static CSS placeholder
       (pre-rendered card silhouette), and scroll gestures never mount/unmount
       or fetch until they settle. Loaded works are cached locally (SWR) and
       the top previews are prefetched while idle. -->
  <div data-replay-panel>
      <!-- Inline feedback banner -->
      <div
        v-if="actionNotice || actionError"
        class="mb-5 px-4 py-2.5 rounded-2xl text-[13px] flex items-center justify-between gap-2"
        :class="actionError ? 'bg-danger/10 text-danger' : 'bg-emerald-500/10 text-emerald-700'"
      >
        <span class="truncate font-medium">{{ actionError || actionNotice }}</span>
        <button
          type="button"
          class="text-current/70 hover:text-current text-[12px] px-1 shrink-0"
          aria-label="Dismiss notice"
          @click="actionError = ''; actionNotice = ''"
        >✕</button>
      </div>

      <div class="flex items-center gap-2 mb-8">
        <input
          v-model="query"
          type="search"
          placeholder="Search name or code…"
          class="field !h-10 !text-[14px] !rounded-xl flex-1"
        />
        <button
          type="button"
          class="btn-icon !w-10 !h-10 !rounded-xl"
          :class="hideRestored ? 'bg-foreground text-white hover:bg-black' : 'bg-black/[0.05] text-foreground'"
          :title="hideRestored ? 'Showing unrestored only (tap for all)' : 'Showing all records (tap to hide restored)'"
          :aria-label="hideRestored ? 'Show all records' : 'Show unrestored only'"
          :aria-pressed="hideRestored"
          @click="hideRestored = !hideRestored"
        >
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3" />
          </svg>
        </button>
      </div>

      <div v-if="loading && items.length === 0" class="py-16 text-center text-[14px] text-foreground-muted">
        Loading history…
      </div>
      <div v-else-if="errorMsg && items.length === 0" class="py-12 px-4 text-center space-y-3">
        <p class="text-[14px] text-danger">{{ errorMsg }}</p>
        <button type="button" class="btn btn-sm btn-secondary" @click="fetchReplay(true)">Retry</button>
      </div>
      <div v-else-if="filteredItems.length === 0" class="py-16 text-center text-[14px] text-foreground-muted">
        No deleted stars found.
      </div>

      <div v-else data-replay-list>
        <article
          v-for="(item, idx) in filteredItems"
          :key="item.id"
          data-replay-panel-card
          :data-replay-id="item.id"
          :ref="cardRef(item.id)"
          class="star-section replay-row"
          :class="{ 'replay-placeholder': !mountedIds.has(item.id) }"
          :style="cardStyle(item.id, idx)"
        >
          <template v-if="mountedIds.has(item.id)">
            <!-- Already back in the library: compact row, jump to her real shelf -->
            <div
              v-if="item.already_followed"
              class="rounded-[22px] bg-white ring-1 ring-black/[0.05] shadow-card px-4 py-3.5 flex items-center gap-3"
            >
              <span class="w-6 h-6 rounded-full bg-emerald-500/90 text-white flex items-center justify-center shrink-0">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round">
                  <polyline points="20 6 9 17 4 12" />
                </svg>
              </span>
              <span class="min-w-0 flex-1">
                <span class="block text-[15px] font-bold text-foreground truncate">{{ item.name }}</span>
                <span class="block text-[12px] text-foreground-muted font-mono truncate">
                  {{ item.code }}<template v-if="item.deleted_at"> · Deleted {{ fmtWhen(item.deleted_at) }}</template>
                </span>
              </span>
              <button type="button" class="btn btn-sm btn-secondary shrink-0" @click="emit('jump', item.code)">
                In library
              </button>
            </div>

            <div
              v-else-if="worksErrorFor(item.id)"
              class="rounded-[22px] bg-white ring-1 ring-black/[0.05] shadow-card px-4 py-10 text-center space-y-3"
            >
              <p class="text-[14px] text-danger">{{ worksErrorFor(item.id) }}</p>
              <button type="button" class="btn btn-sm btn-secondary" @click="onRetry(item)">Retry sync</button>
            </div>

            <StarCard
              v-else-if="panelStar(item.id)"
              replay
              :star="panelStar(item.id)!"
              :index="idx"
              :active-in-view="activeId === item.id || idx === 0"
              :action-busy="restoringCode === item.code"
              @restore="onRestore"
              @play="(hash, code, starCode) => emit('play', hash, code, starCode)"
            >
              <template #replay-eyebrow>
                <span class="tabular-nums whitespace-nowrap">
                  <template v-if="item.deleted_at">Deleted {{ fmtWhen(item.deleted_at) }}</template>
                  <template v-if="item.deleted_at && item.titles_count"> · </template>
                  <template v-if="item.titles_count">{{ item.titles_count }} titles</template>
                </span>
                <span
                  v-if="newCountFor(item.id) > 0"
                  class="text-accent font-semibold tabular-nums whitespace-nowrap"
                >+{{ newCountFor(item.id) }} new</span>
              </template>
              <template #replay-actions>
                <button
                  v-if="item.star_page_url"
                  type="button"
                  data-replay-sync
                  class="btn-icon !w-9 !h-9 bg-black/[0.05] text-foreground"
                  title="Sync latest works"
                  aria-label="Sync latest works"
                  :disabled="isWorksBusy(item.id)"
                  @click="onSync(item)"
                >
                  <span v-if="isWorksBusy(item.id)" class="spinner w-3.5 h-3.5" />
                  <svg v-else width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round">
                    <polyline points="23 4 23 10 17 10" />
                    <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
                  </svg>
                </button>
                <button
                  type="button"
                  data-replay-dismiss
                  class="btn-icon !w-8 !h-8 text-foreground-muted/55 hover:text-danger hover:bg-danger/10"
                  title="Remove from replay history permanently…"
                  aria-label="Remove from Replay history permanently"
                  @click="askDismiss(item)"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                    <polyline points="3 6 5 6 21 6" />
                    <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                  </svg>
                </button>
              </template>
            </StarCard>

            <div v-else class="replay-loading-card" aria-hidden="true" />
          </template>
        </article>
      </div>

      <!-- Destructive remove requires an explicit warning + confirmation;
           cancel is the visually neutral choice and the delete pill stays low
           emphasis so restoring remains the obvious action. -->
      <Sheet
        v-model:open="confirmOpen"
        title="Remove from Replay permanently?"
        subtitle="This only affects the replay history record — it cannot be undone."
      >
        <div v-if="confirmDismiss">
          <p class="text-[15px] text-foreground leading-relaxed">
            <strong>{{ confirmDismiss.name }}</strong> will be permanently removed from Delete Replay.
          </p>
          <p class="mt-2 text-[13px] text-foreground-muted leading-relaxed">
            You would have to search and follow her manually if you want her back later. To put her back in the library instead, cancel and use the restore button on her shelf.
          </p>
          <p v-if="dismissError" class="mt-3 text-[13px] text-danger">{{ dismissError }}</p>
        </div>
        <div class="mt-6 flex items-center justify-end gap-2.5">
          <button type="button" class="btn btn-secondary" data-replay-confirm-cancel @click="cancelDismiss">Cancel</button>
          <button
            type="button"
            class="btn bg-danger/10 text-danger hover:bg-danger/20"
            data-replay-confirm-dismiss
            :disabled="dismissing"
            @click="confirmDismissNow"
          >
            {{ dismissing ? 'Removing…' : 'Remove permanently' }}
          </button>
        </div>
      </Sheet>
  </div>
</template>

<script setup lang="ts">
import type { DeletedStarItem, DeletedStarWork, Star } from '~/types/api'

const emit = defineEmits<{
  (e: 'restored', payload: { code: string; name: string; handle?: string }): void
  (e: 'jump', code: string): void
  (e: 'play', magnet: string, code: string, starCode: string): void
}>()

const { restoreDeletedStar, dismissDeletedStar } = useApi()
const {
  items,
  loading,
  error: errorMsg,
  worksById,
  fetchReplay,
  loadWorks,
  promotePendingWorks,
  setScrollBusy,
  isWorksFresh,
  forgetWorks,
  persistListCache,
} = useDeletedReplay()

const actionError = ref('')
const actionNotice = ref('')
const query = ref('')
const hideRestored = ref(true)
const restoringCode = ref<string | null>(null)
const confirmDismiss = ref<DeletedStarItem | null>(null)
const dismissing = ref(false)
const dismissError = ref('')
const confirmOpen = computed({
  get: () => confirmDismiss.value !== null,
  set: (val: boolean) => {
    if (!val) confirmDismiss.value = null
  },
})

// ── Virtualized list state ──────────────────────────────────────────
// nearIds / fetchNearIds are plain sets fed by IntersectionObservers;
// mountedIds (DOM) and works fetches are applied only when the user is
// not actively scrolling (settle-then-mount), so a scroll gesture never
// pays for style/layout churn or network work per card.
const mountedIds = reactive(new Set<number>())
const activeId = ref<number | null>(null)
const heights = reactive<Record<number, number>>({})
// Measured mobile replay card height (~758px at 390px width); desktop
// shelves are shorter. Only affects off-screen placeholder rows until a
// card is mounted once and measured.
const estimateHeight = ref(772)

const MOUNT_MARGIN = '300px 0px'
const FETCH_MARGIN = '250px 0px'
const FETCH_DELAY_MS = 60
const SCROLL_SETTLE_MS = 180

const itemById = computed(() => {
  const map = new Map<number, DeletedStarItem>()
  for (const item of items.value) map.set(item.id, item)
  return map
})

interface StarCacheEntry {
  works: DeletedStarWork[]
  star: Star
}
const starCache = new Map<number, StarCacheEntry>()
watch(items, () => starCache.clear(), { flush: 'sync' })

function panelStar(id: number): Star | null {
  const works = worksById.value[id]?.works
  if (!works) return null
  const item = itemById.value.get(id)
  if (!item) return null
  const hit = starCache.get(id)
  if (hit && hit.works === works) return hit.star
  const star = toStar(item, works)
  starCache.set(id, { works, star })
  return star
}
function worksErrorFor(id: number): string {
  const st = worksById.value[id]
  if (!st || st.works) return ''
  return st.error || ''
}
function newCountFor(id: number): number {
  return worksById.value[id]?.newCount ?? 0
}
function isWorksBusy(id: number): boolean {
  const st = worksById.value[id]
  return !!st && (st.loading || st.syncing)
}
// `star-section + star-section` adds a hairline + 1.5rem top padding to every
// row after the first; the fallback height mirrors that so a placeholder and
// the real card occupy the same vertical slot.
function cardStyle(id: number, idx: number) {
  if (mountedIds.has(id)) return undefined
  const measured = heights[id]
  const h = measured ?? (estimateHeight.value + (idx > 0 ? 25 : 0))
  return { height: `${h}px` }
}

function btihOf(magnet?: string): string | undefined {
  const m = magnet?.match(/xt=urn:btih:([a-fA-F0-9]{40})/i)
  return m ? m[1].toLowerCase() : undefined
}

function toStar(item: DeletedStarItem, works: DeletedStarWork[]): Star {
  return {
    name: item.name,
    jp: item.jp,
    handle: item.handle,
    code: item.code,
    profile: item.profile ?? null,
    titles: works.map((w) => ({
      code: w.code,
      title: w.title,
      date: w.date,
      resolution: w.resolution,
      cover_url: w.cover_url ?? undefined,
      magnet: w.magnet || undefined,
      btih: btihOf(w.magnet),
      is_new: w.is_new,
    })),
  }
}

async function onSync(item: DeletedStarItem) {
  const res = await loadWorks(item, true)
  if (res.skipped) return
  if (res.ok) {
    const count = res.newCount ?? 0
    actionNotice.value = count
      ? `Synced ${item.name} — ${count} new title${count === 1 ? '' : 's'} since deletion`
      : `Synced ${item.name} — no new titles since deletion`
    actionError.value = ''
  } else {
    actionError.value = res.error || 'Sync failed'
  }
}

function onRetry(item: DeletedStarItem) {
  actionError.value = ''
  void loadWorks(item, true)
}

// ── Visibility-gated mount + works fetch ────────────────────────────
let mountObserver: IntersectionObserver | null = null
let fetchObserver: IntersectionObserver | null = null
const cardEls = new Map<number, HTMLElement>()
const refFns = new Map<number, (el: Element | null) => void>()
const fetchTimers = new Map<number, ReturnType<typeof setTimeout>>()
const nearIds = new Set<number>()
const fetchNearIds = new Set<number>()
let scrollingNow = false
let scrollTimer: ReturnType<typeof setTimeout> | null = null

function setCardEl(id: number, el: Element | null) {
  if (el) {
    const node = el as HTMLElement
    cardEls.set(id, node)
    mountObserver?.observe(node)
    fetchObserver?.observe(node)
  } else {
    const prev = cardEls.get(id)
    if (prev) {
      mountObserver?.unobserve(prev)
      fetchObserver?.unobserve(prev)
      cardEls.delete(id)
    }
  }
}

/** Stable per-item ref callbacks: an inline arrow would be a new identity
 *  every render, making Vue re-run ref teardown/setup for all 200 wrappers. */
function cardRef(id: number) {
  let fn = refFns.get(id)
  if (!fn) {
    fn = (el: Element | null) => setCardEl(id, el)
    refFns.set(id, fn)
  }
  return fn
}

function scheduleWorks(id: number) {
  const item = itemById.value.get(id)
  if (!item || item.already_followed) return
  const st = worksById.value[id]
  if (st && (st.loading || st.syncing || st.error)) return
  if (isWorksFresh(id)) return
  if (fetchTimers.has(id)) return
  fetchTimers.set(id, setTimeout(() => {
    fetchTimers.delete(id)
    if (scrollingNow || !fetchNearIds.has(id)) return
    const cur = itemById.value.get(id)
    if (!cur || cur.already_followed) return
    const hasWorks = !!worksById.value[id]?.works
    void loadWorks(cur, false, { background: hasWorks })
  }, FETCH_DELAY_MS))
}

function cancelScheduledWorks(id: number) {
  const t = fetchTimers.get(id)
  if (t) {
    clearTimeout(t)
    fetchTimers.delete(id)
  }
}

function cancelAllScheduledWorks() {
  for (const t of fetchTimers.values()) clearTimeout(t)
  fetchTimers.clear()
}

function syncMounted() {
  for (const id of [...mountedIds]) {
    if (!nearIds.has(id)) {
      const el = cardEls.get(id)
      if (el) {
        const h = Math.round(el.getBoundingClientRect().height)
        if (h > 0) heights[id] = h
      }
      mountedIds.delete(id)
    }
  }
  for (const id of nearIds) {
    if (!mountedIds.has(id)) mountedIds.add(id)
  }
  const active = [...fetchNearIds][0] ?? [...nearIds][0] ?? null
  if (active !== null && activeId.value !== active) activeId.value = active
}

function scheduleNearFetches() {
  for (const id of fetchNearIds) scheduleWorks(id)
}

/** Scroll gesture starts: stop all DOM/network churn until the scroll settles. */
function markScrolling() {
  scrollingNow = true
  setScrollBusy(true)
  cancelAllScheduledWorks()
  if (scrollTimer) clearTimeout(scrollTimer)
  scrollTimer = setTimeout(onScrollSettle, SCROLL_SETTLE_MS)
}

/** Scroll idle: apply pending works, mount current window, drop far cards,
 *  and kick off works fetches for the cards actually near the viewport. */
function onScrollSettle() {
  scrollTimer = null
  scrollingNow = false
  setScrollBusy(false)
  promotePendingWorks()
  syncMounted()
  scheduleNearFetches()
}

onMounted(() => {
  if (!import.meta.client) return
  if (window.innerWidth >= 1024) estimateHeight.value = 650
  else if (window.innerWidth >= 640) estimateHeight.value = 700

  mountObserver = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const id = Number((entry.target as HTMLElement).dataset.replayId)
        if (!id) continue
        if (entry.isIntersecting) nearIds.add(id)
        else nearIds.delete(id)
      }
      if (!scrollingNow) syncMounted()
    },
    { rootMargin: MOUNT_MARGIN },
  )
  fetchObserver = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const id = Number((entry.target as HTMLElement).dataset.replayId)
        if (!id) continue
        if (entry.isIntersecting) {
          fetchNearIds.add(id)
          if (!scrollingNow) scheduleWorks(id)
        } else {
          fetchNearIds.delete(id)
          cancelScheduledWorks(id)
        }
      }
    },
    { rootMargin: FETCH_MARGIN },
  )
  for (const el of cardEls.values()) {
    mountObserver.observe(el)
    fetchObserver.observe(el)
  }
  window.addEventListener('scroll', markScrolling, { passive: true })
  void fetchReplay(false)
})

onUnmounted(() => {
  mountObserver?.disconnect()
  fetchObserver?.disconnect()
  mountObserver = null
  fetchObserver = null
  cancelAllScheduledWorks()
  if (scrollTimer) clearTimeout(scrollTimer)
  setScrollBusy(false)
  if (typeof window !== 'undefined') window.removeEventListener('scroll', markScrolling)
  cardEls.clear()
  refFns.clear()
  nearIds.clear()
  fetchNearIds.clear()
})

const filteredItems = computed(() => {
  const q = query.value.trim().toLowerCase()
  return items.value.filter((it) => {
    if (hideRestored.value && (it.already_followed || it.restored_at)) return false
    if (!q) return true
    return (
      it.name.toLowerCase().includes(q) ||
      it.code.toLowerCase().includes(q) ||
      (it.jp || '').toLowerCase().includes(q)
    )
  })
})

// Filtering removes rows from the DOM without an observer callback; prune
// their sets so clearing the query re-enters through the observers instead
// of remounting everything at once.
watch(
  () => filteredItems.value.map((i) => i.id).join(','),
  () => {
    const ids = new Set(filteredItems.value.map((i) => i.id))
    for (const id of [...nearIds]) if (!ids.has(id)) nearIds.delete(id)
    for (const id of [...fetchNearIds]) if (!ids.has(id)) fetchNearIds.delete(id)
    for (const id of [...mountedIds]) if (!ids.has(id)) mountedIds.delete(id)
    if (!scrollingNow) syncMounted()
  },
)

async function onRestore(code: string) {
  const item = items.value.find((i) => i.code === code)
  if (!item || restoringCode.value) return
  restoringCode.value = code
  actionError.value = ''
  actionNotice.value = ''
  try {
    const res = await restoreDeletedStar(item.id)
    item.restored_at = new Date().toISOString()
    item.already_followed = true
    persistListCache()
    starCache.delete(item.id)
    forgetWorks(item.id)
    actionNotice.value = res.already_active
      ? `${res.name} is already in your library`
      : `Restored ${res.name} — syncing titles…`
    emit('restored', { code: res.code, name: res.name, handle: res.handle })
  } catch (e: any) {
    actionError.value = e?.data?.detail || e?.message || 'Restore failed'
  } finally {
    restoringCode.value = null
  }
}

function askDismiss(item: DeletedStarItem) {
  dismissError.value = ''
  confirmDismiss.value = item
}

function cancelDismiss() {
  if (dismissing.value) return
  confirmDismiss.value = null
}

async function confirmDismissNow() {
  const item = confirmDismiss.value
  if (!item || dismissing.value) return
  dismissing.value = true
  dismissError.value = ''
  try {
    await dismissDeletedStar(item.id)
    confirmDismiss.value = null
    items.value = items.value.filter((x) => x.id !== item.id)
    persistListCache()
    forgetWorks(item.id)
    mountedIds.delete(item.id)
    nearIds.delete(item.id)
    fetchNearIds.delete(item.id)
    cancelScheduledWorks(item.id)
    actionError.value = ''
    actionNotice.value = `Removed ${item.name} from replay history.`
  } catch (e: any) {
    dismissError.value = e?.data?.detail || e?.message || 'Remove failed'
  } finally {
    dismissing.value = false
  }
}

function fmtWhen(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const diffMs = Date.now() - d.getTime()
  const mins = Math.floor(diffMs / 60000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hrs = Math.floor(mins / 60)
  if (hrs < 24) return `${hrs}h ago`
  const days = Math.floor(hrs / 24)
  if (days < 14) return `${days}d ago`
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
</script>

<style scoped>
/* Off-screen/running-scroll rows are tiny empty boxes: a single static
   CSS-drawn card silhouette (no inner DOM, no animation) with a fixed height
   so the page scrolls at 60fps. Real cards mount only when the gesture
   settles. */
.replay-row {
  content-visibility: auto;
  contain-intrinsic-size: auto 772px;
}
.replay-placeholder,
.replay-loading-card {
  background-color: transparent;
  background-repeat: no-repeat;
  background-origin: content-box;
  background-clip: content-box;
  background-image:
    linear-gradient(rgba(0, 0, 0, 0.045), rgba(0, 0, 0, 0.045)),
    linear-gradient(rgba(0, 0, 0, 0.055), rgba(0, 0, 0, 0.055)),
    linear-gradient(rgba(0, 0, 0, 0.04), rgba(0, 0, 0, 0.04)),
    linear-gradient(rgba(0, 0, 0, 0.035), rgba(0, 0, 0, 0.035)),
    linear-gradient(rgba(0, 0, 0, 0.035), rgba(0, 0, 0, 0.035));
  background-position:
    2px 2px,
    2px 24px,
    0 76px,
    2px 332px,
    0 402px;
  background-size:
    26% 10px,
    46% 30px,
    100% 240px,
    70% 12px,
    100% 150px;
}
.replay-loading-card {
  height: 772px;
}
</style>
