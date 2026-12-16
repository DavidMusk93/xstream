<template>
  <div class="min-h-screen bg-void">
    <AppHeader :offline="health != null && health.status !== 'ok'">
      <template #actions>
        <NuxtLink to="/search" class="btn-icon" title="Search" aria-label="Search">
          <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="11" cy="11" r="7.5" />
            <line x1="21" y1="21" x2="16.5" y2="16.5" />
          </svg>
        </NuxtLink>
        <NuxtLink to="/play" class="btn-icon" title="Play a magnet" aria-label="Play a magnet">
          <svg width="17" height="17" viewBox="0 0 24 24" fill="currentColor">
            <path d="M7 4.5v15l12.5-7.5z" />
          </svg>
        </NuxtLink>
        <NuxtLink to="/files" class="btn-icon" title="Files" aria-label="Files">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
          </svg>
        </NuxtLink>
        <button class="btn-icon" title="Follow a star" aria-label="Follow a star" @click="addOpen = true">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
            <line x1="12" y1="5" x2="12" y2="19" />
            <line x1="5" y1="12" x2="19" y2="12" />
          </svg>
        </button>
        <button class="btn-icon" title="X posts" aria-label="X posts" @click="openSocial('')">
          <XGlyph class="w-[16px] h-[16px]" />
        </button>
        <EventPanel />
        <CachePanel :stars="displayStars" />
        <button
          class="btn btn-sm ml-1 sm:ml-2 !px-3 sm:!px-4"
          :class="syncRunning ? 'btn-secondary !opacity-100' : 'btn-dark'"
          :disabled="syncRunning"
          title="Sync new releases"
          @click="startSync"
        >
          <svg
            width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"
            :class="{ 'animate-spin': syncRunning }"
          >
            <polyline points="23 4 23 10 17 10" />
            <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
          </svg>
          <span v-if="syncRunning" class="tabular-nums">{{ syncProgressText || 'Syncing' }}</span>
          <span v-else class="hidden sm:inline">Refresh</span>
        </button>
      </template>
      <StarNav :stars="displayStars" :active="navActive" @select="navActive = $event" />
    </AppHeader>

    <main class="pt-[calc(env(safe-area-inset-top)+128px)] sm:pt-[calc(env(safe-area-inset-top)+140px)] pb-32">
      <div class="max-w-7xl mx-auto px-4 sm:px-6">
        <!-- Large title -->
        <div class="relative mb-14 sm:mb-20 px-1">
          <div class="pointer-events-none absolute -top-40 -left-24 w-[640px] max-w-[120vw] h-[420px] rounded-full bg-[radial-gradient(closest-side,rgba(255,55,95,0.10),transparent)]" aria-hidden="true" />
          <p class="eyebrow rise relative flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
            <span class="text-accent">00</span>
            <span>Your collection</span>
            <StarSortToggle v-model="starSort" :liked-count="likedCount" :replay-count="replayUnrestoredCount" />
            <span class="h-px w-10 bg-black/10 max-sm:hidden" aria-hidden="true" />
          </p>
          <h1 class="rise relative mt-3 text-[40px] sm:text-[56px] font-bold text-foreground leading-[1.02]" style="--rise-delay: 0.08s">
            Library
          </h1>
          <dl
            v-if="!error"
            class="rise relative mt-8 sm:mt-10 flex divide-x divide-black/[0.08] tabular-nums"
            style="--rise-delay: 0.16s"
          >
            <div v-for="stat in stats" :key="stat.label" class="pr-6 sm:pr-10 pl-6 sm:pl-10 first:pl-0">
              <dt class="sr-only">{{ stat.label }}</dt>
              <dd class="text-[28px] sm:text-[36px] font-semibold text-foreground leading-none tracking-tight">
                <span v-if="pending" class="inline-block w-12 h-7 rounded-md bg-black/[0.06] animate-pulse align-middle" />
                <template v-else>{{ stat.value }}</template>
              </dd>
              <dd class="mt-2 text-[13px] text-foreground-muted" aria-hidden="true">{{ stat.label }}</dd>
            </div>
          </dl>
        </div>

        <!-- Replay mode: deleted stars as StarCard shelves (fourth view
             alongside Latest/Added/Liked, same shelf language) -->
        <DeletedStarsPanel
          v-if="starSort === 'replay'"
          @changed="fetchReplayIndex"
          @restored="onStarRestored"
          @jump="(code) => { starSort = 'works'; revealStar(code, true) }"
          @play="openVideo"
        />
        <template v-else>
        <!-- Loading skeletons -->
        <div v-if="pending">
          <div v-for="n in 2" :key="n" class="star-section">
            <StarCardSkeleton />
          </div>
        </div>

        <!-- Error -->
        <div v-else-if="error" class="text-center py-32">
          <div class="inline-flex items-center justify-center w-14 h-14 rounded-full bg-danger/10 text-danger mb-5">
            <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <circle cx="12" cy="12" r="10" />
              <line x1="12" y1="8" x2="12" y2="12" />
              <line x1="12" y1="16" x2="12.01" y2="16" />
            </svg>
          </div>
          <p class="text-[19px] font-semibold text-foreground">Couldn't load your library</p>
          <p class="mt-1 text-[15px] text-foreground-muted">The server may be restarting.</p>
          <button class="btn btn-secondary mt-6" @click="refreshLibrary()">Try Again</button>
        </div>

        <!-- Empty state -->
        <div v-else-if="displayStars.length === 0" class="text-center py-32">
          <template v-if="starSort === 'liked'">
            <p class="text-[22px] font-bold text-foreground">No liked titles yet</p>
            <p class="mt-1.5 text-[15px] text-foreground-muted">Tap the heart on any title to save it here and archive it to L3.</p>
            <div class="mt-7 flex items-center justify-center gap-2.5">
              <button class="btn btn-primary" @click="starSort = 'works'">Browse Latest</button>
            </div>
          </template>
          <template v-else>
            <p class="text-[22px] font-bold text-foreground">No stars yet</p>
            <p class="mt-1.5 text-[15px] text-foreground-muted">Follow someone to start tracking their releases.</p>
            <div class="mt-7 flex items-center justify-center gap-2.5">
              <button class="btn btn-primary" @click="addOpen = true">Follow a Star</button>
              <NuxtLink to="/search" class="btn btn-secondary">Search</NuxtLink>
            </div>
          </template>
        </div>

        <!-- Star shelves -->
        <div v-else>
          <div
            v-for="(star, index) in displayStars"
            :id="`star-${star.code.toLowerCase()}`"
            :key="star.code"
            v-observe
            :data-code="star.code"
            class="star-section scroll-mt-[calc(env(safe-area-inset-top)+116px)]"
            :class="{
              'scroll-focus': navActive === star.code,
              'scroll-dim': scrollShelfFocus,
            }"
          >
            <StarCard
              v-if="visibleCodes.has(star.code)"
              :star="star"
              :index="index"
              :active-in-view="navActive === star.code || index <= 1"
              @play="openVideo"
              @deleted="onStarDeleted"
              @social="openSocial"
            />
            <StarCardSkeleton v-else />
          </div>
        </div>

        </template>
      </div>
    </main>

    <AddStarSheet v-model:open="addOpen" :stars="displayStars" @jump="(code) => revealStar(code, true)" @added="onStarAdded" />
    <Transition name="fade">
      <div
        v-if="undoDeleteBanner"
        class="fixed bottom-6 left-1/2 -translate-x-1/2 z-50 px-4 py-2.5 rounded-full bg-foreground text-white shadow-float flex items-center gap-3 text-[13px]"
      >
        <span>Deleted <strong>{{ undoDeleteBanner.name }}</strong></span>
        <button
          v-if="undoDeleteBanner.deletedId"
          type="button"
          class="px-3 py-1 rounded-full bg-accent text-white font-semibold hover:bg-accent-hover transition"
          :disabled="undoingDelete"
          @click="onUndoRecentDelete"
        >
          {{ undoingDelete ? 'Restoring…' : 'Undo' }}
        </button>
        <button
          type="button"
          class="text-white/65 hover:text-white transition"
          aria-label="Dismiss"
          @click="dismissUndoBanner"
        >✕</button>
      </div>
    </Transition>
    <XSocialOverlay
      v-model:open="socialOpen"
      v-model:filter="socialFilter"
      :stars="displayStars"
      :creators="creators"
      @inject="openInject"
      @creators-changed="refreshCreators"
    />
    <XInjectSheet
      v-model:open="injectOpen"
      v-model:target="injectTarget"
      :stars="displayStars"
      @injected="onXInjected"
    />
    <VideoModal
      v-model:open="modalOpen"
      :hash="activeHash"
      :code="activeCode"
      :star-code="activeStarCode"
      :liked="activeLiked"
      @liked="onActiveTitleLiked"
    />

    <SyncToast
      :visible="toastVisible"
      :state="toastState"
      :title="toastTitle"
      :detail="toastDetail"
      :progress-text="toastProgressText"
      :fraction="toastFraction"
      @dismiss="dismissToast"
    />

    <PageScrollRail
      :visible="canScroll"
      :at-top="atTop"
      :at-bottom="atBottom"
      @scroll="scrollPage"
    />
  </div>
</template>

<script setup lang="ts">
import type { DeletedStarItem } from '~/types/api'

interface HealthResponse {
  status: string
}

const config = useRuntimeConfig()
const { data: health } = useFetch<HealthResponse>('/api/health', { baseURL: config.public.apiBase, server: false })
const { stars, pending, error, refreshLibrary, patchStarAdded } = useStars()
// Pornographic creators (owner's adult X follows, injected by the bot) are a
// separate group from the library stars — see docs/design/x-inject.md.
const { creators, refresh: refreshCreators } = useCreators()

const deletedCodes = ref<Set<string>>(new Set())

// Replay mode index (deleted-star count for the toggle pill + stats).
// The panel fetches its own list when the mode is entered; this copy only
// feeds the pill badge and stat row, refreshed on mount / SSE / panel changes.
const { listDeletedStars } = useApi()
const replayItems = ref<DeletedStarItem[]>([])
const replayUnrestored = computed(() =>
  replayItems.value.filter(i => !i.already_followed && !i.restored_at),
)
const replayUnrestoredCount = computed(() => replayUnrestored.value.length)
async function fetchReplayIndex() {
  try {
    const res = await listDeletedStars({ limit: 350, includeRestored: true })
    replayItems.value = res.items ?? []
  } catch {
    // Best-effort: badge/stats keep last known values.
  }
}
onMounted(() => { void fetchReplayIndex() })
// VR / multi-star works are filtered at collection time (scrapers/v2/
// filters.py) and never reach the API. The backend orders stars by newest
// work; "Added" reorders by follow time (added_at) on the client.
const { starSort } = useStarSort()

const likedCount = computed(() =>
  (stars.value ?? [])
    .filter(s => !deletedCodes.value.has(s.code))
    .reduce((acc, s) => acc + (s.titles ?? []).filter(t => t.user_liked).length, 0),
)

const displayStars = computed(() => {
  const list = (stars.value ?? []).filter(s => !deletedCodes.value.has(s.code))
  return sortStarsForDisplay(list, starSort.value)
})

// Title dates arrive as D/M/YYYY (see fmtDate in StarCard).
function titleTime(date?: string): number {
  const p = date?.split('/')
  return p?.length === 3 ? Date.UTC(+p[2], +p[1] - 1, +p[0]) : 0
}

const stats = computed(() => {
  if (starSort.value === 'replay') {
    return [
      { label: 'Deleted', value: replayUnrestoredCount.value.toLocaleString() },
      { label: 'Titles then', value: replayUnrestored.value.reduce((acc, i) => acc + (i.titles_count || 0), 0).toLocaleString() },
      { label: 'Restored', value: replayItems.value.filter(i => i.restored_at).length.toLocaleString() },
    ]
  }
  const titles = displayStars.value.flatMap(s => s.titles ?? [])
  const weekAgo = Date.now() - 7 * 24 * 3600 * 1000
  return [
    { label: 'Stars', value: displayStars.value.length.toLocaleString() },
    { label: 'Titles', value: titles.length.toLocaleString() },
    { label: 'This week', value: titles.filter(t => titleTime(t.date) >= weekAgo).length.toLocaleString() },
  ]
})

const visibleCodes = ref<Set<string>>(new Set())
const addOpen = ref(false)
const injectOpen = ref(false)
const injectTarget = ref('')
const socialOpen = ref(false)
const socialFilter = ref('')

function openInject(code: string) {
  // The inject sheet (z-90) sits under the social overlay (z-95): close the
  // overlay so the sheet is interactive; reopening the overlay shows the
  // injected posts after the SSE refetch.
  socialOpen.value = false
  injectTarget.value = code
  injectOpen.value = true
}

function openSocial(code: string) {
  socialFilter.value = code
  socialOpen.value = true
}

function onXInjected(payload: { mode: 'stars' | 'creators' }) {
  if (payload.mode === 'creators') {
    refreshCreators()
  }
}

const modalOpen = ref(false)
const activeHash = ref('')
const activeCode = ref('')
const activeStarCode = ref('')

const activeLiked = computed(() => {
  if (!activeCode.value) return false
  for (const s of displayStars.value) {
    const t = s.titles?.find(item => item.code === activeCode.value)
    if (t) return !!t.user_liked
  }
  return false
})

function onActiveTitleLiked(val: boolean) {
  if (!activeCode.value) return
  for (const s of displayStars.value) {
    const t = s.titles?.find(item => item.code === activeCode.value)
    if (t) {
      t.user_liked = val
      break
    }
  }
}

/** Scroll the page to a star's shelf. Returns false when it is not mounted yet.
 *
 * Instant rather than smooth: off-screen sections reserve an estimated height
 * (`content-visibility: auto`), so an animated scroll would chase a target
 * that keeps moving while the shelves paint.
 */
function scrollToStar(code: string) {
  const el = document.getElementById(`star-${code.toLowerCase()}`)
  if (!el) return false
  const style = getComputedStyle(el)
  const margin = parseFloat(style.scrollMarginTop || style.scrollMarginBlockStart || '0') || 0
  const top = Math.max(0, el.getBoundingClientRect().top + window.scrollY - margin)
  const root = document.documentElement
  const prev = root.style.scrollBehavior
  root.style.scrollBehavior = 'auto'
  window.scrollTo(0, top)
  root.style.scrollBehavior = prev
  return true
}

const atTop = ref(true)
const atBottom = ref(true)
const canScroll = ref(false)
/** Soft-focus shelves once the user has scrolled past the library hero. */
const scrollShelfFocus = ref(false)

function measureScroll() {
  const root = document.documentElement
  const max = root.scrollHeight - root.clientHeight
  canScroll.value = max > 48
  atTop.value = window.scrollY <= 8
  atBottom.value = max - window.scrollY <= 8
  scrollShelfFocus.value = window.scrollY > 220 && displayStars.value.length > 1
}

function scrollPage(to: 'top' | 'bottom') {
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const top = to === 'top' ? 0 : document.documentElement.scrollHeight
  window.scrollTo({ top, behavior: reduce ? 'auto' : 'smooth' })
}

let scrollRaf = 0
function onPageScroll() {
  if (scrollRaf) return
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0
    measureScroll()
  })
}

let revealRetryTimer: ReturnType<typeof setTimeout> | null = null
let revealDriftTimer: ReturnType<typeof setTimeout> | null = null

function cancelPendingRevealScroll() {
  if (revealRetryTimer) { clearTimeout(revealRetryTimer); revealRetryTimer = null }
  if (revealDriftTimer) { clearTimeout(revealDriftTimer); revealDriftTimer = null }
}

function onUserManualScroll() {
  // If the user is actively scrolling, never yank them back to a delayed
  // star.ready scroll or a layout-drift correction.
  scrollAfterRefreshCode.value = null
  cancelPendingRevealScroll()
}

const BROWSE_POS_KEY = 'xstream_browse_pos'
let browsePosRestored = false

function saveBrowsePos() {
  if (!import.meta.client) return
  try {
    if (window.scrollY <= 40) {
      sessionStorage.removeItem(BROWSE_POS_KEY)
      return
    }
    if (navActive.value) {
      sessionStorage.setItem(BROWSE_POS_KEY, JSON.stringify({
        star: navActive.value,
        y: Math.round(window.scrollY),
      }))
    }
  } catch {
    // ignore storage quota / private mode errors
  }
}

function tryRestoreBrowsePos() {
  if (!import.meta.client || browsePosRestored) return
  if (typeof route.query.star === 'string' && route.query.star) {
    browsePosRestored = true
    return
  }
  if (!displayStars.value.length) return
  browsePosRestored = true
  try {
    const raw = sessionStorage.getItem(BROWSE_POS_KEY)
    if (!raw) return
    const saved = JSON.parse(raw) as { star?: string; y?: number }
    if (saved.star && displayStars.value.some(s => s.code === saved.star)) {
      revealStar(saved.star, true)
    }
  } catch {
    // ignore malformed storage
  }
}

let scrollObserver: ResizeObserver | null = null
onMounted(() => {
  measureScroll()
  tryRestoreBrowsePos()
  window.addEventListener('scroll', onPageScroll, { passive: true })
  window.addEventListener('wheel', onUserManualScroll, { passive: true })
  window.addEventListener('touchmove', onUserManualScroll, { passive: true })
  window.addEventListener('pagehide', saveBrowsePos)
  scrollObserver = new ResizeObserver(onPageScroll)
  scrollObserver.observe(document.body)
})
watch(displayStars, () => {
  if (!import.meta.client) return
  tryRestoreBrowsePos()
  nextTick(measureScroll)
})

/** Virtual shelf renders StarCard only after intersection — follow must not wait for scroll. */
function revealStar(code: string, scroll = false) {
  visibleCodes.value.add(code)
  if (!scroll) return
  cancelPendingRevealScroll()
  // The shelf may not be in the DOM yet (stars still loading, section not
  // mounted, content-visibility estimate). Retry until it is; a single
  // immediate attempt used to give up before the first paint.
  let tries = 0
  const attempt = () => {
    revealRetryTimer = null
    if (scrollToStar(code)) {
      // Only correct if off-screen content-visibility estimates shifted the
      // target by > 24px AND the user hasn't scrolled manually in the meantime.
      revealDriftTimer = setTimeout(() => {
        revealDriftTimer = null
        const el = document.getElementById(`star-${code.toLowerCase()}`)
        if (!el) return
        const style = getComputedStyle(el)
        const margin = parseFloat(style.scrollMarginTop || style.scrollMarginBlockStart || '0') || 0
        const drift = Math.abs(el.getBoundingClientRect().top - margin)
        if (drift > 24) scrollToStar(code)
      }, 350)
      return
    }
    if (++tries < 40) revealRetryTimer = setTimeout(attempt, 100)
  }
  nextTick(() => requestAnimationFrame(attempt))
}

const scrollAfterRefreshCode = ref<string | null>(null)
// A freshly followed star is scrolled to exactly once — when its titles are
// ready. Scrolling on add and again on ready made the page visibly jump
// behind the sheet (and every refresh re-sorted the shelves).
function scheduleScrollToStar(code: string) {
  scrollAfterRefreshCode.value = code
}

function onStarAdded(payload: { code: string; name: string; handle?: string }) {
  patchStarAdded(payload)
  scheduleScrollToStar(payload.code)
  revealStar(payload.code, false)
  refreshLibrary().catch(() => {})
}

// Deep link from search: /?star=<code> opens that actress's shelf.
const route = useRoute()
async function consumeStarQuery() {
  const code = route.query.star
  if (typeof code !== 'string' || !code) return
  // Clean the URL first: the replace-navigation resets the scroll position,
  // so scrolling has to happen after it settles.
  const { star: _star, ...rest } = route.query
  await navigateTo({ path: '/', query: rest }, { replace: true })
  revealStar(code, true)
}
onMounted(consumeStarQuery)
watch(() => route.query.star, consumeStarQuery)

const undoDeleteBanner = ref<{ code: string; name: string; deletedId?: number | null } | null>(null)
const undoingDelete = ref(false)
let undoBannerTimer: ReturnType<typeof setTimeout> | null = null

function dismissUndoBanner() {
  undoDeleteBanner.value = null
  if (undoBannerTimer) {
    clearTimeout(undoBannerTimer)
    undoBannerTimer = null
  }
}

function onStarDeleted(payload: { code: string; name: string; deletedId?: number | null }) {
  deletedCodes.value.add(payload.code)
  track('delete_star', { code: payload.code })
  addLog({ kind: 'action', title: `Deleted star ${payload.name}`, state: 'success' })
  undoDeleteBanner.value = payload
  if (undoBannerTimer) clearTimeout(undoBannerTimer)
  undoBannerTimer = setTimeout(() => {
    undoDeleteBanner.value = null
    undoBannerTimer = null
  }, 7000)
}

function onStarRestored(payload: { code: string; name: string; handle?: string }) {
  deletedCodes.value.delete(payload.code)
  onStarAdded(payload)
  addLog({ kind: 'action', title: `Restored ${payload.name}`, state: 'success' })
}

async function onUndoRecentDelete() {
  const banner = undoDeleteBanner.value
  if (!banner?.deletedId || undoingDelete.value) return
  undoingDelete.value = true
  try {
    const res = await restoreDeletedStar(banner.deletedId)
    dismissUndoBanner()
    onStarRestored({ code: res.code, name: res.name, handle: res.handle })
  } catch (e: any) {
    finishToast('Restore failed', e?.data?.detail || e?.message || '', 'error')
  } finally {
    undoingDelete.value = false
  }
}

/** `magnet` is an info-hash from the shelf (Title.btih) or a full magnet URI. */
function openVideo(magnet: string, code = '', starCode = '') {
  const hash = extractMagnetHash(magnet)
  if (hash) {
    activeHash.value = hash
    activeCode.value = code
    activeStarCode.value = starCode
    modalOpen.value = true
  }
}

const syncRunning = ref(false)
const syncError = ref('')
const { track } = useTrack()
const { add: addLog } = useEventLog()
const { getSyncStatus, restoreDeletedStar } = useApi()

async function fetchSyncStatus(silent = false) {
  try {
    const status = await getSyncStatus()
    syncRunning.value = status.running
    if (!silent && status.last_error) {
      syncError.value = status.last_error
    }
  } catch (e: any) {
    if (!silent) syncError.value = e?.message || 'Failed to check sync status'
  }
}

const toastVisible = ref(false)
const toastState = ref<'running' | 'success' | 'error'>('running')
const toastTitle = ref('')
const toastDetail = ref('')
const toastProgressText = ref('')
const toastFraction = ref(0)
const syncProgressText = ref('')
let toastTimer: ReturnType<typeof setTimeout> | null = null

function showRunningToast(title: string, detail = '', progressText = '', fraction = 0.02) {
  if (toastTimer) { clearTimeout(toastTimer); toastTimer = null }
  toastState.value = 'running'
  toastTitle.value = title
  toastDetail.value = detail
  toastProgressText.value = progressText
  toastFraction.value = fraction
  toastVisible.value = true
}

function finishToast(title: string, detail: string, state: 'success' | 'error') {
  toastState.value = state
  toastTitle.value = title
  toastDetail.value = detail
  toastProgressText.value = ''
  toastFraction.value = 1
  toastVisible.value = true
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toastVisible.value = false }, state === 'error' ? 6000 : 4000)
}

function dismissToast() {
  toastVisible.value = false
  if (toastTimer) clearTimeout(toastTimer)
}

// Live sync progress pushed via SSE sync.progress events.
// Phases: prepare → fetch (per star) → covers → write (per star).
// Since fetch/covers/write are pipelined per star, events interleave —
// keep the bar monotonic so it never jumps backwards mid-run.
let syncPeakFraction = 0
function syncBar(fraction: number): number {
  syncPeakFraction = Math.max(syncPeakFraction, fraction)
  return syncPeakFraction
}
function handleSyncProgress(data: any) {
  switch (data.phase) {
    case 'prepare':
      showRunningToast('Syncing…', data.detail || 'Preparing')
      break
    case 'fetch': {
      const done = data.done ?? 0
      const total = data.total ?? 0
      const detail = data.star
        ? (data.ok ? `${data.star} — ${data.titles} titles` : `${data.star} — fetch failed`)
        : 'Fetching ijavtorrent + sukebei RSS'
      showRunningToast('Fetching stars', detail, `${done}/${total}`, syncBar(total ? (done / total) * 0.8 : 0.02))
      syncProgressText.value = total ? `${done}/${total}` : ''
      break
    }
    case 'covers':
      showRunningToast('Downloading covers', `${data.count ?? 0} new covers`, '', syncBar(0.85))
      break
    case 'write': {
      const done = data.done ?? 0
      const total = data.total ?? 0
      const detail = data.star ? `${data.star}: +${data.new ?? 0} new` : ''
      showRunningToast('Writing to database', detail, total ? `${done}/${total}` : '', syncBar(0.85 + (total ? (done / total) * 0.13 : 0)))
      break
    }
  }
}

async function startSync() {
  if (syncRunning.value) return
  syncError.value = ''

  try {
    const res = await $fetch('/api/stars/sync', {
      baseURL: config.public.apiBase,
      method: 'POST',
    }) as any

    if (res.status === 'started' || res.status === 'running') {
      syncRunning.value = true
      syncProgressText.value = ''
      syncPeakFraction = 0
      showRunningToast('Syncing…', 'Starting sync')
    }
  } catch (e: any) {
    syncError.value = e?.message || 'Failed to start sync'
  }
}

function handleSyncCompleted(data: any) {
  syncRunning.value = false
  syncProgressText.value = ''
  const totalNew = data.total_new ?? 0
  const elapsed = data.elapsed ?? 0
  const failed: string[] = data.failed ?? []
  if (failed.length > 0) {
    finishToast(
      `Sync incomplete — ${failed.length} star${failed.length > 1 ? 's' : ''} unreachable`,
      `${totalNew} new title${totalNew === 1 ? '' : 's'} synced in ${elapsed}s; failed: ${failed.join(', ')}`,
      'error'
    )
  } else if (totalNew > 0) {
    finishToast(
      `${totalNew} new title${totalNew > 1 ? 's' : ''} added`,
      `Synced in ${elapsed}s`,
      'success'
    )
  } else {
    finishToast('All caught up', `Checked in ${elapsed}s — no new releases`, 'success')
  }
  refreshLibrary().catch(() => {})
}

function handleSyncError(data: any) {
  syncRunning.value = false
  syncProgressText.value = ''
  syncError.value = data.error || 'Sync failed'
  finishToast('Sync failed', data.error || '', 'error')
}

async function handleStarAddedEvent(data: { code?: string; name?: string; handle?: string }) {
  if (data?.code && data?.name) {
    patchStarAdded({
      code: data.code,
      name: data.name,
      handle: data.handle,
    })
    // This tab's POST already scheduled the scroll; an add pushed from
    // another device just surfaces the new shelf where the reader is.
    revealStar(data.code, false)
  }
  try {
    await refreshLibrary()
  } catch {
    // optimistic row already on screen
  }
}

async function handleStarReady(data?: { code?: string; name?: string; titles_count?: number }) {
  const code = data?.code
  try {
    await refreshLibrary()
  } catch {
    if (code) revealStar(code, false)
    return
  }
  if (!code) return
  if (data?.name && !syncRunning.value) {
    const count = data.titles_count ?? 0
    finishToast(
      `${data.name} is ready`,
      `${count} title${count === 1 ? '' : 's'} synced`,
      'success',
    )
  }
  const shouldScroll = scrollAfterRefreshCode.value === code
  if (shouldScroll) scrollAfterRefreshCode.value = null
  revealStar(code, shouldScroll)
}

// SSE subscriptions
onMounted(() => {
  const { onServerEvent } = useEventSource()
  const unsubs: (() => void)[] = []

  fetchSyncStatus(true)

  unsubs.push(onServerEvent('sync.started', () => {
    syncRunning.value = true
    syncProgressText.value = ''
    showRunningToast('Syncing…', 'Starting sync')
  }))

  unsubs.push(onServerEvent('sync.progress', handleSyncProgress))
  unsubs.push(onServerEvent('sync.completed', handleSyncCompleted))
  unsubs.push(onServerEvent('sync.error', handleSyncError))
  unsubs.push(onServerEvent('star.added', handleStarAddedEvent))
  unsubs.push(onServerEvent('star.ready', handleStarReady))
  unsubs.push(onServerEvent('star.deleted', () => { void fetchReplayIndex() }))
  // Injected X posts (this tab, another device, or an agent via the API).
  unsubs.push(onServerEvent('star.social', () => { refreshLibrary().catch(() => {}) }))
  // Pornographic creators live outside /api/stars — refresh their own feed.
  unsubs.push(onServerEvent('creator.social', () => refreshCreators()))
  // Server coalesced our event queue (slow client) — refetch state once.
  unsubs.push(onServerEvent('sync.resync_required', () => {
    fetchSyncStatus(true)
    refreshLibrary().catch(() => {})
    refreshCreators()
  }))

  onUnmounted(() => {
    unsubs.forEach((fn) => fn())
    if (toastTimer) clearTimeout(toastTimer)
    if (undoBannerTimer) clearTimeout(undoBannerTimer)
  })
})

// Virtual rendering with IntersectionObserver. Sections mount whenever the
// client fetch delivers data, so ref-array + onMounted/watch wiring races
// (and silently observes nothing when stars load after mount). A directive
// observes each section at its own mount — immune to that timing.
let observer: IntersectionObserver | null = null
if (import.meta.client) {
  observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      const code = entry.target.getAttribute('data-code')
      if (code && entry.isIntersecting && !visibleCodes.value.has(code)) {
        visibleCodes.value.add(code)
        track('star_view', { star_code: code })
      }
    })
  }, {
    rootMargin: '240px',
    threshold: 0,
  })
}

// Active star for StarNav: the section crossing a band at 30–40% of the
// viewport. Same directive, same mount-time wiring.
const navActive = ref('')
watch(navActive, () => {
  saveBrowsePos()
})
let bandObserver: IntersectionObserver | null = null
if (import.meta.client) {
  bandObserver = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      const code = entry.target.getAttribute('data-code')
      if (code && entry.isIntersecting) navActive.value = code
    }
  }, { rootMargin: '-30% 0px -60% 0px' })
}

const vObserve = {
  mounted(el: HTMLElement) {
    observer?.observe(el)
    bandObserver?.observe(el)
  },
  unmounted(el: HTMLElement) {
    observer?.unobserve(el)
    bandObserver?.unobserve(el)
  },
}

onUnmounted(() => {
  cancelPendingRevealScroll()
  observer?.disconnect()
  bandObserver?.disconnect()
  window.removeEventListener('scroll', onPageScroll)
  window.removeEventListener('wheel', onUserManualScroll)
  window.removeEventListener('touchmove', onUserManualScroll)
  window.removeEventListener('pagehide', saveBrowsePos)
  scrollObserver?.disconnect()
  if (scrollRaf) cancelAnimationFrame(scrollRaf)
})

</script>

<style scoped>
/*
 * Virtual rendering mounts sections as they approach the viewport but never
 * unmounts them — after a full-catalog scroll thousands of <img> nodes stay
 * live. content-visibility lets the browser skip layout/paint for off-screen
 * sections; contain-intrinsic-size reserves an approximate box so the
 * scrollbar doesn't jump. The real height is remembered after first render
 * ("auto" prefix), so this estimate only applies to never-rendered sections.
 */
.star-section {
  content-visibility: auto;
  contain-intrinsic-size: auto 850px;
}
</style>
