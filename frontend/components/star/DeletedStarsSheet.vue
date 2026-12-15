<template>
  <Teleport to="body">
    <Transition name="fade">
      <div
        v-if="open"
        class="fixed inset-0 z-50 bg-black/40 sm:backdrop-blur-sm flex items-end sm:items-center justify-center p-0 sm:p-4 overscroll-none"
        @click.self="close"
        @touchmove.self.prevent
      >
        <div
          data-deleted-replay-sheet
          class="bg-void w-full sm:max-w-2xl h-[94dvh] sm:h-[88vh] rounded-t-[26px] sm:rounded-[26px] ring-1 ring-black/[0.08] shadow-float flex flex-col overflow-hidden overscroll-contain pb-[env(safe-area-inset-bottom)]"
          role="dialog"
          aria-modal="true"
          aria-label="Deleted stars replay"
        >
          <!-- Top Bar (icon-first, zero redundant buttons) -->
          <div class="px-4 sm:px-5 pt-3.5 pb-3 bg-white/95 border-b border-black/[0.06] flex items-center justify-between gap-2 shrink-0">
            <div class="flex items-center gap-2 min-w-0">
              <button
                v-if="selectedStar"
                type="button"
                data-replay-back
                class="btn-icon !w-9 !h-9 bg-black/[0.05] text-foreground shrink-0"
                title="Back to list"
                aria-label="Back to replay list"
                @click="exitDetail"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
                  <polyline points="15 18 9 12 15 6" />
                </svg>
              </button>
              <div class="min-w-0">
                <h2 class="text-[17px] sm:text-[19px] font-bold text-foreground leading-tight truncate">
                  {{ selectedStar ? selectedStar.name : 'Delete Replay' }}
                </h2>
                <p class="mt-0.5 text-[11px] sm:text-[12px] text-foreground-muted tabular-nums truncate">
                  <template v-if="selectedStar">
                    {{ selectedStar.code }}
                    <span v-if="works.length"> · {{ workIndex + 1 }} / {{ works.length }}</span>
                    <span v-if="selectedStar.deleted_at"> · {{ fmtWhen(selectedStar.deleted_at) }}</span>
                  </template>
                  <template v-else>
                    {{ filteredItems.length }} star{{ filteredItems.length === 1 ? '' : 's' }}
                  </template>
                </p>
              </div>
            </div>

            <div class="flex items-center gap-1.5 shrink-0">
              <button
                v-if="selectedStar && !selectedStar.already_followed && selectedStar.star_page_url"
                type="button"
                class="btn-icon !w-9 !h-9 bg-accent text-white hover:bg-accent-hover"
                title="Restore star"
                aria-label="Restore star"
                :disabled="restoringId === selectedStar.id"
                @click="onRestore(selectedStar)"
              >
                <span v-if="restoringId === selectedStar.id" class="spinner w-4 h-4" />
                <svg v-else width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
                  <path d="M3 3v5h5" />
                </svg>
              </button>
              <button
                v-else-if="selectedStar && selectedStar.already_followed"
                type="button"
                class="btn-icon !w-9 !h-9 bg-emerald-500/12 text-emerald-700 hover:bg-emerald-500/20"
                title="Open in library"
                aria-label="Open in library"
                @click="jumpToLibrary(selectedStar.code)"
              >
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
                  <polyline points="20 6 9 17 4 12" />
                </svg>
              </button>
              <button
                type="button"
                class="btn-icon !w-9 !h-9 bg-black/[0.04]"
                title="Close"
                aria-label="Close"
                @click="close"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round">
                  <line x1="18" y1="6" x2="6" y2="18" />
                  <line x1="6" y1="6" x2="18" y2="18" />
                </svg>
              </button>
            </div>
          </div>

          <!-- Inline feedback banner -->
          <div
            v-if="actionNotice || actionError"
            class="px-4 sm:px-5 py-2.5 text-[13px] flex items-center justify-between gap-2 shrink-0 border-b border-black/[0.05]"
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

          <!-- ═══ VIEW 1: LIST VIEW (kept mounted via v-show to preserve exact scroll position!) ═══ -->
          <div v-show="!selectedStar" class="flex-1 min-h-0 flex flex-col">
            <div class="px-4 sm:px-5 py-2.5 bg-white/80 border-b border-black/[0.05] flex items-center gap-2 shrink-0">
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

            <div
              ref="listScrollRef"
              data-replay-list-scroll
              class="flex-1 overflow-y-auto overscroll-contain px-4 sm:px-5 py-4 [-webkit-overflow-scrolling:touch]"
              @scroll.passive="onListScroll"
            >
              <div v-if="loading && items.length === 0" class="py-16 text-center text-[14px] text-foreground-muted">
                Loading history…
              </div>
              <div v-else-if="errorMsg" class="py-12 px-4 text-center space-y-3">
                <p class="text-[14px] text-danger">{{ errorMsg }}</p>
                <button type="button" class="btn btn-sm btn-secondary" @click="fetchList(true)">Retry</button>
              </div>
              <div v-else-if="filteredItems.length === 0" class="py-16 text-center text-[14px] text-foreground-muted">
                No deleted stars found.
              </div>
              <div v-else class="grid grid-cols-1 sm:grid-cols-2 gap-4 pb-4">
                <article
                  v-for="(item, idx) in filteredItems"
                  :key="item.id"
                  data-replay-star-card
                  class="rounded-[22px] overflow-hidden bg-white ring-1 ring-black/[0.05] shadow-card flex flex-col transition-transform duration-150 active:scale-[0.985]"
                >
                  <!-- Large cover surface (div instead of button so touch scroll never hesitates) -->
                  <div
                    role="button"
                    tabindex="0"
                    class="hero-matte relative w-full aspect-[800/538] overflow-hidden cursor-pointer select-none"
                    @click="onCardTap(item)"
                    @keydown.enter.prevent="onCardTap(item)"
                  >
                    <img
                      v-if="item.cover_url"
                      :src="item.cover_url"
                      :alt="item.name"
                      loading="lazy"
                      decoding="async"
                      draggable="false"
                      class="w-full h-full object-contain block pointer-events-none"
                    />
                    <div v-else class="absolute inset-0 flex flex-col items-center justify-center p-4 text-center text-white/80">
                      <span class="text-[18px] font-bold">{{ item.name }}</span>
                      <span class="mt-1 text-[12px] font-mono text-white/50">{{ item.code }}</span>
                    </div>
                    <span class="absolute top-2.5 left-2.5 px-2 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-black/55 text-white/90">
                      {{ String(idx + 1).padStart(2, '0') }}
                    </span>
                    <span
                      v-if="(item.delete_count ?? 1) > 1"
                      class="absolute bottom-2.5 left-2.5 px-2 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-black/55 text-white/90"
                    >×{{ item.delete_count }}</span>
                    <span
                      v-if="item.already_followed || item.restored_at"
                      class="absolute top-2.5 right-2.5 w-6 h-6 rounded-full bg-emerald-500/90 text-white flex items-center justify-center"
                      title="Restored"
                    >
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round">
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    </span>
                  </div>

                  <!-- Editorial footer (icon-only actions) -->
                  <div class="p-3.5 flex items-center justify-between gap-2">
                    <div class="min-w-0 flex-1 cursor-pointer" @click="onCardTap(item)">
                      <p class="text-[15px] font-bold text-foreground truncate">{{ item.name }}</p>
                      <p class="mt-0.5 text-[12px] text-foreground-muted tabular-nums truncate">
                        <span>{{ item.code }}</span>
                        <span v-if="item.titles_count"> · {{ item.titles_count }}</span>
                        <span v-if="item.deleted_at"> · {{ fmtWhen(item.deleted_at) }}</span>
                      </p>
                    </div>

                    <div class="flex items-center gap-1 shrink-0">
                      <button
                        v-if="!item.already_followed && item.star_page_url"
                        type="button"
                        class="btn-icon !w-9 !h-9 bg-accent/10 text-accent hover:bg-accent hover:text-white"
                        title="Restore star"
                        aria-label="Restore star"
                        :disabled="restoringId === item.id"
                        @click.stop="onRestore(item)"
                      >
                        <span v-if="restoringId === item.id" class="spinner w-4 h-4" />
                        <svg v-else width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round">
                          <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
                          <path d="M3 3v5h5" />
                        </svg>
                      </button>
                      <button
                        type="button"
                        class="btn-icon !w-9 !h-9 text-foreground-muted hover:text-danger hover:bg-danger/10"
                        title="Remove from history"
                        aria-label="Remove from history"
                        @click.stop="onDismiss(item)"
                      >
                        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                          <polyline points="3 6 5 6 21 6" />
                          <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                        </svg>
                      </button>
                    </div>
                  </div>
                </article>
              </div>
            </div>
          </div>

          <!-- ═══ VIEW 2: STAR WORKS SHELF (inherits StarCard Hero + Swipe + Thumb Rail!) ═══ -->
          <div
            v-if="selectedStar"
            class="flex-1 min-h-0 overflow-y-auto overscroll-contain px-4 sm:px-6 py-4 sm:py-5 [-webkit-overflow-scrolling:touch]"
          >
            <div v-if="worksLoading" class="py-20 text-center space-y-3">
              <span class="spinner w-6 h-6 text-accent" />
              <p class="text-[14px] text-foreground-muted">Loading {{ selectedStar.name }}'s works…</p>
            </div>
            <div v-else-if="worksError" class="py-16 text-center space-y-3">
              <p class="text-[14px] text-danger">{{ worksError }}</p>
              <div class="flex items-center justify-center gap-2">
                <button type="button" class="btn btn-sm btn-secondary" @click="exitDetail">Back to List</button>
                <button type="button" class="btn btn-sm btn-primary" @click="openDetail(selectedStar)">Retry</button>
              </div>
            </div>
            <div v-else-if="works.length === 0" class="py-16 text-center space-y-3">
              <p class="text-[15px] font-semibold text-foreground">No works preview available</p>
              <p class="text-[13px] text-foreground-muted">You can still restore this star to sync her full catalog.</p>
              <button type="button" class="btn btn-sm btn-secondary" @click="exitDetail">Back to List</button>
            </div>

            <!-- Inherited Apple Editorial Hero Shelf -->
            <div v-else-if="activeWork" class="space-y-5 pb-4">
              <!-- Swipeable Hero Stage (exact same gesture engine as StarCard.vue) -->
              <div
                ref="detailStageRef"
                data-replay-hero-stage
                class="hero-stage hero-matte group/hero relative w-full rounded-[22px] overflow-hidden shadow-[0_24px_48px_-28px_rgba(0,0,0,0.48)] touch-pan-y select-none outline-none"
                :class="{ 'controls-shown': detailControlsShown }"
                tabindex="0"
                @keydown="onDetailKeydown"
              >
                <div
                  ref="detailFrameRef"
                  class="hero-frame hero-matte relative w-full aspect-[800/538] overflow-hidden touch-pan-y select-none"
                  :class="{
                    'hero-dragging-h': detailDragging,
                    'sm:cursor-grab sm:active:cursor-grabbing': works.length > 1,
                  }"
                  @pointerdown="onDetailPointerDown"
                  @pointermove="(e) => onDetailPointerMove(e, clampDetailDrag)"
                  @pointerup="onDetailPointerUp"
                  @pointercancel="onDetailPointerCancel"
                  @wheel="onDetailWheel"
                >
                  <div
                    ref="detailTrackRef"
                    class="hero-track flex h-full"
                    :class="{ 'hero-track-anim': !detailDragging }"
                    :style="detailTrackStyle"
                  >
                    <div
                      v-for="(w, wi) in works"
                      :key="w.code"
                      class="hero-cell hero-matte relative shrink-0 h-full overflow-hidden"
                      :style="detailCellStyle"
                    >
                      <img
                        v-if="w.cover_url && Math.abs(wi - workIndex) <= 3"
                        :src="w.cover_url"
                        :alt="w.code"
                        :loading="Math.abs(wi - workIndex) <= 1 ? 'eager' : 'lazy'"
                        decoding="async"
                        draggable="false"
                        class="w-full h-full object-contain block"
                      />
                      <div
                        v-else-if="!w.cover_url"
                        class="absolute inset-0 flex items-center justify-center text-white/65 text-[18px] font-bold"
                      >
                        {{ w.code }}
                      </div>
                    </div>
                  </div>
                </div>

                <!-- Stepping arrows & counter -->
                <template v-if="works.length > 1">
                  <button
                    type="button"
                    data-hero-nav
                    data-hero-chrome
                    class="hero-nav left-3 z-10"
                    :class="{ 'is-off': workIndex <= 0 }"
                    aria-label="Previous work"
                    :disabled="workIndex <= 0"
                    @click="stepWork(-1)"
                  >
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6" /></svg>
                  </button>
                  <button
                    type="button"
                    data-hero-nav
                    data-hero-chrome
                    class="hero-nav right-3 z-10"
                    :class="{ 'is-off': workIndex >= works.length - 1 }"
                    aria-label="Next work"
                    :disabled="workIndex >= works.length - 1"
                    @click="stepWork(1)"
                  >
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6" /></svg>
                  </button>
                  <span class="hero-count font-mono z-10 !opacity-100" data-hero-chrome>
                    {{ workIndex + 1 }} / {{ works.length }}
                  </span>
                </template>
              </div>

              <!-- Editorial Metadata + Round Tactile Actions -->
              <div class="px-1">
                <div class="flex items-center flex-wrap gap-2 text-[13px] font-medium text-foreground-muted tabular-nums">
                  <span v-if="activeWork.date">{{ activeWork.date }}</span>
                  <span v-if="activeWork.resolution" class="chip bg-black/[0.06] text-foreground">{{ activeWork.resolution }}</span>
                </div>
                <h3 class="mt-1.5 text-[30px] sm:text-[38px] font-bold text-foreground leading-[1.05] tracking-[-0.03em]">
                  {{ activeWork.code }}
                </h3>
                <p v-if="activeWork.title" class="mt-2.5 text-[14px] sm:text-[15px] text-foreground-muted leading-relaxed line-clamp-3">
                  {{ activeWork.title }}
                </p>

                <div class="flex items-center gap-3 mt-5">
                  <button
                    type="button"
                    class="action text-white"
                    :class="copiedWorkCode === activeWork.code ? 'bg-success animate-sensual-pop' : 'action-aura'"
                    :data-tip="copiedWorkCode === activeWork.code ? 'Copied' : 'Copy magnet'"
                    :data-tip-show="copiedWorkCode === activeWork.code || undefined"
                    aria-label="Copy magnet"
                    :disabled="!activeWork.magnet"
                    @click="copyWorkMagnet(activeWork)"
                  >
                    <MagnetIcon v-if="copiedWorkCode !== activeWork.code" />
                    <svg v-else width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round">
                      <polyline points="20 6 9 17 4 12" />
                    </svg>
                  </button>

                  <button
                    type="button"
                    class="action bg-foreground text-white hover:bg-black"
                    data-tip="Play"
                    aria-label="Play"
                    :disabled="!activeWork.magnet"
                    @click="playWork(activeWork)"
                  >
                    <svg width="17" height="17" viewBox="0 0 24 24" fill="currentColor" class="ml-0.5"><path d="M7 4.5v15l12.5-7.5z" /></svg>
                  </button>
                </div>
              </div>

              <!-- Horizontal Thumbnail Rail (matches StarCard.vue) -->
              <div
                ref="detailRailRef"
                data-replay-thumb-rail
                :data-active-index="workIndex"
                class="thumb-rail -mx-4 px-4 sm:mx-0 sm:px-0 flex gap-3.5 items-start overflow-x-auto scrollbar-hide pt-1 pb-3 snap-x snap-mandatory"
              >
                <div
                  v-for="(w, wi) in works"
                  :key="w.code"
                  role="button"
                  tabindex="0"
                  class="shrink-0 w-[132px] sm:w-[156px] text-left snap-center cursor-pointer transition-transform duration-150 active:scale-[0.95]"
                  :aria-current="workIndex === wi ? 'true' : undefined"
                  @click="goToWork(wi)"
                >
                  <div
                    class="hero-matte aspect-[800/538] rounded-[12px] overflow-hidden relative transition-all duration-200"
                    :class="workIndex === wi ? 'ring-2 ring-accent shadow-md opacity-100' : 'opacity-70 hover:opacity-100'"
                  >
                    <img
                      v-if="w.cover_url"
                      :src="w.cover_url"
                      :alt="w.code"
                      loading="lazy"
                      decoding="async"
                      draggable="false"
                      class="w-full h-full object-contain block"
                    />
                    <div v-else class="flex h-full items-center justify-center text-[11px] font-mono text-white/60">
                      {{ w.code }}
                    </div>
                  </div>
                  <p
                    class="mt-1.5 text-[12px] font-semibold truncate px-0.5"
                    :class="workIndex === wi ? 'text-foreground' : 'text-foreground-muted'"
                  >
                    {{ w.code }}
                  </p>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import type { DeletedStarItem, DeletedStarWork } from '~/types/api'
import { rubberBandDrag } from '~/utils/heroStepCommit'

const REPLAY_STATE_KEY = 'xstream_replay_scroll_v1'

const props = defineProps<{
  open: boolean
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'restored', payload: { code: string; name: string; handle?: string }): void
  (e: 'jump', code: string): void
  (e: 'play', magnet: string, code: string, starCode: string): void
}>()

const {
  listDeletedStars,
  getDeletedStarWorks,
  restoreDeletedStar,
  dismissDeletedStar,
} = useApi()

const items = ref<DeletedStarItem[]>([])
const listLoaded = ref(false)
const loading = ref(false)
const errorMsg = ref('')
const actionError = ref('')
const actionNotice = ref('')
const query = ref('')
const hideRestored = ref(true)
const restoringId = ref<number | null>(null)

// Scroll memory for the Replay list
const listScrollRef = ref<HTMLElement | null>(null)
let savedListScrollTop = 0

// Detail view state + per-star remembered work index
const selectedStar = ref<DeletedStarItem | null>(null)
const works = ref<DeletedStarWork[]>([])
const worksCache = new Map<number, DeletedStarWork[]>()
const workIndexByStar = reactive<Record<number, number>>({})
const workIndex = ref(0)
const worksLoading = ref(false)
const worksError = ref('')
const copiedWorkCode = ref('')
const activeWork = computed(() => works.value[workIndex.value] ?? null)

useScrollLock(toRef(props, 'open'))

function persistScrollTop(top: number) {
  savedListScrollTop = top
  if (!import.meta.client) return
  try {
    sessionStorage.setItem(REPLAY_STATE_KEY, String(Math.round(top)))
  } catch {
    // ignore storage quota errors
  }
}

function restoreListScrollTop() {
  if (!import.meta.client) return
  if (savedListScrollTop === 0) {
    try {
      const raw = sessionStorage.getItem(REPLAY_STATE_KEY)
      if (raw) savedListScrollTop = Math.max(0, parseInt(raw, 10) || 0)
    } catch {
      // ignore
    }
  }
  nextTick(() => {
    if (listScrollRef.value && savedListScrollTop > 0) {
      listScrollRef.value.scrollTop = savedListScrollTop
    }
  })
}

function onListScroll() {
  if (!listScrollRef.value || selectedStar.value) return
  persistScrollTop(listScrollRef.value.scrollTop)
}

// ── Detail Hero Swipe Engine (same composable as StarCard.vue) ──────
const detailStageRef = ref<HTMLElement | null>(null)
const detailFrameRef = ref<HTMLElement | null>(null)
const detailTrackRef = ref<HTMLElement | null>(null)
const detailRailRef = ref<HTMLElement | null>(null)
const detailSlideWidth = ref(0)
const detailControlsShown = ref(false)
let detailControlsTimer: ReturnType<typeof setTimeout> | null = null
let detailResizeObserver: ResizeObserver | null = null

const detailCellStyle = computed(() =>
  detailSlideWidth.value > 0 ? { width: `${detailSlideWidth.value}px` } : { width: '100%' },
)
const detailTrackStyle = computed(() => {
  const w = detailSlideWidth.value
  if (!w) return undefined
  return { '--track-base': `${-workIndex.value * w}px` }
})

function setDetailDragTranslate(px: number) {
  const el = detailTrackRef.value
  if (!el) return
  if (px) {
    el.style.setProperty('--drag-x', `${px}px`)
  } else {
    el.style.removeProperty('--drag-x')
    el.style.removeProperty('--drag-skew')
  }
}

function measureDetailStage() {
  detailSlideWidth.value = detailFrameRef.value?.clientWidth ?? 0
  setDetailDragTranslate(0)
}

function showDetailControls() {
  detailControlsShown.value = true
  if (detailControlsTimer) clearTimeout(detailControlsTimer)
  detailControlsTimer = setTimeout(() => { detailControlsShown.value = false }, 1600)
}

function clampDetailDrag(dx: number): number {
  return rubberBandDrag(dx, workIndex.value <= 0, workIndex.value >= works.value.length - 1)
}

function goToWork(idx: number) {
  if (idx < 0 || idx >= works.value.length) return
  workIndex.value = idx
  if (selectedStar.value) {
    workIndexByStar[selectedStar.value.id] = idx
  }
  setDetailDragTranslate(0)
  showDetailControls()
  // Keep active thumb centered in the horizontal rail
  nextTick(() => {
    const rail = detailRailRef.value
    const child = rail?.children[idx] as HTMLElement | undefined
    if (rail && child) {
      const target = child.offsetLeft - (rail.clientWidth - child.clientWidth) / 2
      rail.scrollTo({ left: Math.max(0, target), behavior: 'smooth' })
    }
  })
}

function stepWork(delta: number) {
  goToWork(workIndex.value + delta)
}

function onDetailKeydown(e: KeyboardEvent) {
  if (e.key === 'ArrowLeft') {
    e.preventDefault()
    stepWork(-1)
  } else if (e.key === 'ArrowRight') {
    e.preventDefault()
    stepWork(1)
  }
}

const {
  dragging: detailDragging,
  onPointerDown: onDetailPointerDown,
  onPointerMove: onDetailPointerMove,
  onPointerUp: onDetailPointerUp,
  onPointerCancel: onDetailPointerCancel,
  onWheel: onDetailWheel,
} = useHeroStepGesture({
  canStep: () => works.value.length > 1,
  canDrag: () => works.value.length > 1,
  stageWidth: () => detailStageRef.value?.clientWidth ?? 350,
  clampDx: clampDetailDrag,
  onStep: (delta) => stepWork(delta),
  onShowControls: showDetailControls,
  setDragTranslate: setDetailDragTranslate,
  onDragRelease: ({ dir, done }) => {
    const cur = workIndex.value
    const target = dir ? Math.min(works.value.length - 1, Math.max(0, cur + dir)) : cur
    done()
    if (target !== cur) goToWork(target)
  },
})

watch(detailFrameRef, (el) => {
  detailResizeObserver?.disconnect()
  detailResizeObserver = null
  if (el) {
    measureDetailStage()
    detailResizeObserver = new ResizeObserver(measureDetailStage)
    detailResizeObserver.observe(el)
  }
})

// ── Navigation (with History API popstate so mobile Back works naturally) ──
let pushedDetailHistory = false

function onPopState() {
  if (props.open && selectedStar.value) {
    pushedDetailHistory = false
    selectedStar.value = null
    worksError.value = ''
    restoreListScrollTop()
  }
}

function onKeydown(e: KeyboardEvent) {
  if (e.key !== 'Escape') return
  if (selectedStar.value) exitDetail()
  else close()
}

function close() {
  if (listScrollRef.value && !selectedStar.value) {
    persistScrollTop(listScrollRef.value.scrollTop)
  }
  selectedStar.value = null
  pushedDetailHistory = false
  emit('update:open', false)
}

function exitDetail() {
  selectedStar.value = null
  worksError.value = ''
  if (pushedDetailHistory && import.meta.client) {
    pushedDetailHistory = false
    // Pop the synthetic detail state without navigating away
    try {
      window.history.back()
    } catch {
      // ignore
    }
  }
  restoreListScrollTop()
}

function jumpToLibrary(code: string) {
  close()
  emit('jump', code)
}

async function fetchList(force = false) {
  if (listLoaded.value && !force) {
    restoreListScrollTop()
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await listDeletedStars({ limit: 350, includeRestored: true })
    items.value = res.items ?? []
    listLoaded.value = true
    restoreListScrollTop()
  } catch (e: any) {
    errorMsg.value = e?.data?.detail || e?.message || 'Failed to load delete history'
  } finally {
    loading.value = false
  }
}

async function openDetail(item: DeletedStarItem) {
  if (listScrollRef.value) {
    persistScrollTop(listScrollRef.value.scrollTop)
  }
  selectedStar.value = item
  worksError.value = ''
  actionError.value = ''
  workIndex.value = workIndexByStar[item.id] ?? 0

  if (import.meta.client && !pushedDetailHistory) {
    try {
      window.history.pushState(
        { ...(window.history.state || {}), xstreamReplayDetail: item.id },
        '',
      )
      pushedDetailHistory = true
    } catch {
      // ignore
    }
  }

  const cached = worksCache.get(item.id)
  if (cached) {
    works.value = cached
    workIndex.value = Math.min(workIndex.value, Math.max(0, cached.length - 1))
    nextTick(measureDetailStage)
    return
  }

  works.value = []
  worksLoading.value = true
  try {
    const res = await getDeletedStarWorks(item.id)
    const list = res.works ?? []
    worksCache.set(item.id, list)
    works.value = list
    workIndex.value = Math.min(workIndex.value, Math.max(0, list.length - 1))
    nextTick(measureDetailStage)
  } catch (e: any) {
    worksError.value = e?.data?.detail || e?.message || 'Failed to load works'
  } finally {
    worksLoading.value = false
  }
}

function onCardTap(item: DeletedStarItem) {
  if (item.already_followed) {
    jumpToLibrary(item.code)
    return
  }
  void openDetail(item)
}

function copyWorkMagnet(w: DeletedStarWork) {
  if (!w.magnet) return
  navigator.clipboard.writeText(w.magnet).then(() => {
    copiedWorkCode.value = w.code
    setTimeout(() => {
      if (copiedWorkCode.value === w.code) copiedWorkCode.value = ''
    }, 1500)
  }).catch(() => {})
}

function playWork(w: DeletedStarWork) {
  if (!w.magnet) return
  const starCode = selectedStar.value?.code ?? ''
  close()
  emit('play', w.magnet, w.code, starCode)
}

watch(
  () => props.open,
  (isOpen) => {
    if (typeof document === 'undefined') return
    if (isOpen) {
      document.addEventListener('keydown', onKeydown)
      window.addEventListener('popstate', onPopState)
      void fetchList(false)
    } else {
      document.removeEventListener('keydown', onKeydown)
      window.removeEventListener('popstate', onPopState)
    }
  },
)

onMounted(() => {
  const { onServerEvent } = useEventSource()
  const unsub = onServerEvent('star.deleted', () => {
    listLoaded.value = false
  })
  onUnmounted(unsub)
})

onUnmounted(() => {
  detailResizeObserver?.disconnect()
  if (detailControlsTimer) clearTimeout(detailControlsTimer)
  if (typeof document !== 'undefined') {
    document.removeEventListener('keydown', onKeydown)
    window.removeEventListener('popstate', onPopState)
  }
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

async function onRestore(item: DeletedStarItem) {
  if (restoringId.value != null) return
  restoringId.value = item.id
  actionError.value = ''
  actionNotice.value = ''
  try {
    const res = await restoreDeletedStar(item.id)
    item.restored_at = new Date().toISOString()
    item.already_followed = true
    actionNotice.value = res.already_active
      ? `${res.name} is already in your library`
      : `Restored ${res.name} — syncing titles…`
    emit('restored', { code: res.code, name: res.name, handle: res.handle })
  } catch (e: any) {
    actionError.value = e?.data?.detail || e?.message || 'Restore failed'
  } finally {
    restoringId.value = null
  }
}

async function onDismiss(item: DeletedStarItem) {
  actionError.value = ''
  try {
    await dismissDeletedStar(item.id)
    items.value = items.value.filter((x) => x.id !== item.id)
  } catch (e: any) {
    actionError.value = e?.data?.detail || e?.message || 'Remove failed'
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
