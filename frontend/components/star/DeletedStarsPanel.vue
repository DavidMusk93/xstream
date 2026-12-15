<template>
  <section
    id="deleted-replay-panel"
    data-replay-panel
    class="mt-24 sm:mt-32 scroll-mt-[calc(env(safe-area-inset-top)+116px)]"
  >
    <!-- Panel bar: collapsed by default; the header replay button expands
         the panel and scrolls here. Shelves below reuse StarCard (replay
         mode) — the homepage expression, not a second hero engine. -->
    <div class="px-1">
      <button
        type="button"
        class="w-full flex items-center gap-3 text-left group"
        :aria-expanded="open"
        @click="togglePanel"
      >
        <span class="w-10 h-10 rounded-full bg-black/[0.05] flex items-center justify-center shrink-0 text-foreground group-hover:bg-black/[0.08] transition-colors">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
            <path d="M3 3v5h5" />
            <path d="M12 7v5l3 2" />
          </svg>
        </span>
        <span class="min-w-0 flex-1">
          <span class="block text-[19px] font-bold text-foreground leading-tight">Delete Replay</span>
          <span class="block mt-0.5 text-[12px] text-foreground-muted tabular-nums">
            <template v-if="listLoaded">
              {{ filteredItems.length }} deleted star{{ filteredItems.length === 1 ? '' : 's' }} · sync her latest works, restore to re-follow
            </template>
            <template v-else>Deleted stars — sync latest works, restore to re-follow</template>
          </span>
        </span>
        <svg
          width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"
          class="text-foreground-muted shrink-0 transition-transform duration-200"
          :class="{ 'rotate-180': open }"
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>
    </div>

    <div v-if="open" class="mt-8">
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
      <div v-else-if="errorMsg" class="py-12 px-4 text-center space-y-3">
        <p class="text-[14px] text-danger">{{ errorMsg }}</p>
        <button type="button" class="btn btn-sm btn-secondary" @click="fetchList(true)">Retry</button>
      </div>
      <div v-else-if="filteredItems.length === 0" class="py-16 text-center text-[14px] text-foreground-muted">
        No deleted stars found.
      </div>

      <div v-else class="space-y-16">
        <article
          v-for="(item, idx) in filteredItems"
          :key="item.id"
          data-replay-panel-card
          :data-replay-id="item.id"
          :ref="(el) => setCardEl(item.id, el)"
          class="star-section"
        >
          <!-- Per-star toolbar: deletion context + sync/dismiss. Restore
               lives on the StarCard header (replay mode), never duplicated. -->
          <div class="flex items-center gap-2 px-1 mb-3 text-[12px] text-foreground-muted tabular-nums">
            <span v-if="item.deleted_at">Deleted {{ fmtWhen(item.deleted_at) }}</span>
            <span v-if="item.titles_count">· {{ item.titles_count }} titles then</span>
            <span v-if="newCountFor(item.id) > 0" class="text-accent font-semibold">
              · {{ newCountFor(item.id) }} new since
            </span>
            <span class="flex-1" />
            <button
              v-if="item.star_page_url && !item.already_followed"
              type="button"
              data-replay-sync
              class="btn-icon !w-8 !h-8 bg-black/[0.05] text-foreground"
              title="Sync latest works"
              aria-label="Sync latest works"
              :disabled="isWorksBusy(item.id)"
              @click="loadWorks(item, true)"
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
              class="btn-icon !w-8 !h-8 text-foreground-muted hover:text-danger hover:bg-danger/10"
              title="Remove from history"
              aria-label="Remove from history"
              @click="onDismiss(item)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <polyline points="3 6 5 6 21 6" />
                <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
              </svg>
            </button>
          </div>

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
              <span class="block text-[12px] text-foreground-muted font-mono truncate">{{ item.code }}</span>
            </span>
            <button type="button" class="btn btn-sm btn-secondary shrink-0" @click="emit('jump', item.code)">
              In library
            </button>
          </div>

          <StarCardSkeleton v-else-if="!panelStar(item.id) && !worksErrorFor(item.id)" />

          <div
            v-else-if="worksErrorFor(item.id)"
            class="rounded-[22px] bg-white ring-1 ring-black/[0.05] shadow-card px-4 py-10 text-center space-y-3"
          >
            <p class="text-[14px] text-danger">{{ worksErrorFor(item.id) }}</p>
            <button type="button" class="btn btn-sm btn-secondary" @click="loadWorks(item, true)">Retry sync</button>
          </div>

          <StarCard
            v-else
            replay
            :star="panelStar(item.id)!"
            :index="idx"
            :active-in-view="activeId === item.id || idx === 0"
            :action-busy="restoringCode === item.code"
            @restore="onRestore"
            @play="(hash, code, starCode) => emit('play', hash, code, starCode)"
          />
        </article>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import type { DeletedStarItem, DeletedStarWork, Star } from '~/types/api'

const props = defineProps<{
  open: boolean
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'restored', payload: { code: string; name: string; handle?: string }): void
  (e: 'jump', code: string): void
  (e: 'play', magnet: string, code: string, starCode: string): void
}>()

const { listDeletedStars, getDeletedStarWorks, restoreDeletedStar, dismissDeletedStar } = useApi()

const items = ref<DeletedStarItem[]>([])
const listLoaded = ref(false)
const loading = ref(false)
const errorMsg = ref('')
const actionError = ref('')
const actionNotice = ref('')
const query = ref('')
const hideRestored = ref(true)
const restoringCode = ref<string | null>(null)

interface WorksState {
  loading: boolean
  syncing: boolean
  error: string
  star: Star | null
  newCount: number
}
const worksById = reactive<Record<number, WorksState>>({})
const visibleIds = reactive(new Set<number>())
const activeId = ref<number | null>(null)

function stateFor(id: number): WorksState {
  // NB: re-read through the reactive proxy — `worksById[id] ??= ...` would
  // hand back the raw object, whose mutations never trigger a re-render.
  if (!worksById[id]) worksById[id] = { loading: false, syncing: false, error: '', star: null, newCount: 0 }
  return worksById[id]
}
function panelStar(id: number): Star | null {
  return worksById[id]?.star ?? null
}
function worksErrorFor(id: number): string {
  return worksById[id]?.error ?? ''
}
function newCountFor(id: number): number {
  return worksById[id]?.newCount ?? 0
}
function isWorksBusy(id: number): boolean {
  const st = worksById[id]
  return !!st && (st.loading || st.syncing)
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

async function loadWorks(item: DeletedStarItem, refresh = false) {
  const st = stateFor(item.id)
  if (st.loading || st.syncing) return
  if (refresh && st.star) st.syncing = true
  else st.loading = true
  st.error = ''
  try {
    const res = await getDeletedStarWorks(item.id, refresh)
    const works = res.works ?? []
    st.star = toStar(item, works)
    st.newCount = works.filter((w) => w.is_new).length
    if (refresh) {
      actionNotice.value = st.newCount
        ? `Synced ${item.name} — ${st.newCount} new title${st.newCount === 1 ? '' : 's'} since deletion`
        : `Synced ${item.name} — no new titles since deletion`
    }
  } catch (e: any) {
    const msg = e?.data?.detail || e?.message || 'Failed to load works'
    // A failed sync keeps the loaded shelf behind a banner; a failed first
    // load shows the per-card retry state.
    if (refresh && st.star) actionError.value = msg
    else st.error = msg
  } finally {
    st.loading = false
    st.syncing = false
  }
}

// ── Visibility-gated lazy works fetch (same pattern as the homepage
//    shelves: a card's StarCard mounts only once it nears the viewport,
//    so opening the panel never fans out into 200+ ijav fetches). ──────
let cardObserver: IntersectionObserver | null = null
const cardEls = new Map<number, HTMLElement>()

function setCardEl(id: number, el: Element | null) {
  if (el) {
    cardEls.set(id, el as HTMLElement)
    cardObserver?.observe(el)
  } else {
    const prev = cardEls.get(id)
    if (prev) {
      cardObserver?.unobserve(prev)
      cardEls.delete(id)
    }
  }
}

onMounted(() => {
  if (!import.meta.client) return
  cardObserver = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue
        const id = Number((entry.target as HTMLElement).dataset.replayId)
        if (!id) continue
        activeId.value = id
        if (visibleIds.has(id)) continue
        visibleIds.add(id)
        const item = items.value.find((i) => i.id === id)
        if (item && !item.already_followed) void loadWorks(item)
      }
    },
    { rootMargin: '700px 0px' },
  )
  for (const el of cardEls.values()) cardObserver.observe(el)
})

onUnmounted(() => {
  cardObserver?.disconnect()
  cardObserver = null
  cardEls.clear()
})

function togglePanel() {
  emit('update:open', !props.open)
}

async function fetchList(force = false) {
  if (listLoaded.value && !force) return
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await listDeletedStars({ limit: 350, includeRestored: true })
    items.value = res.items ?? []
    listLoaded.value = true
  } catch (e: any) {
    errorMsg.value = e?.data?.detail || e?.message || 'Failed to load delete history'
  } finally {
    loading.value = false
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) void fetchList(false)
  },
)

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

async function onDismiss(item: DeletedStarItem) {
  actionError.value = ''
  try {
    await dismissDeletedStar(item.id)
    items.value = items.value.filter((x) => x.id !== item.id)
    delete worksById[item.id]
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
