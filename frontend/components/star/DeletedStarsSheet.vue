<template>
  <Teleport to="body">
    <Transition name="fade">
      <div
        v-if="open"
        class="fixed inset-0 z-50 bg-black/40 sm:backdrop-blur-sm flex items-end sm:items-center justify-center p-0 sm:p-4 touch-none overscroll-none"
        @click.self="close"
        @touchmove.self.prevent
      >
        <div
          data-deleted-replay-sheet
          class="sheet-surface w-full sm:max-w-2xl h-[92dvh] sm:h-auto sm:max-h-[88vh] rounded-t-[26px] sm:rounded-[26px] flex flex-col overflow-hidden overscroll-contain pb-[env(safe-area-inset-bottom)]"
          role="dialog"
          aria-modal="true"
          aria-label="Deleted stars replay"
        >
          <!-- Header (List vs Star Works Detail) -->
          <div class="px-4 sm:px-5 pt-4 sm:pt-5 pb-3 border-b border-black/[0.06] flex items-center justify-between gap-2 shrink-0 touch-none">
            <div class="flex items-center gap-2 min-w-0">
              <button
                v-if="selectedStar"
                type="button"
                class="btn-icon !w-9 !h-9 -ml-1"
                aria-label="Back to replay list"
                @click="exitDetail"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                  <polyline points="15 18 9 12 15 6" />
                </svg>
              </button>
              <div class="min-w-0">
                <h2 class="text-[18px] sm:text-[19px] font-bold text-foreground leading-tight truncate">
                  {{ selectedStar ? selectedStar.name : 'Delete Replay' }}
                </h2>
                <p class="mt-0.5 text-[12px] text-foreground-muted truncate">
                  <template v-if="selectedStar">
                    {{ selectedStar.code }}
                    <span v-if="works.length"> · {{ works.length }} works</span>
                    <span v-if="selectedStar.deleted_at"> · deleted {{ fmtWhen(selectedStar.deleted_at) }}</span>
                  </template>
                  <template v-else>
                    {{ filteredItems.length }} record{{ filteredItems.length === 1 ? '' : 's' }} · tap card to browse works
                  </template>
                </p>
              </div>
            </div>

            <div class="flex items-center gap-1.5 shrink-0">
              <button
                v-if="selectedStar && !selectedStar.already_followed && selectedStar.star_page_url"
                type="button"
                class="btn btn-sm btn-primary !h-9 !px-3.5 !text-[13px]"
                :disabled="restoringId === selectedStar.id"
                @click="onRestore(selectedStar)"
              >
                {{ restoringId === selectedStar.id ? 'Restoring…' : 'Restore' }}
              </button>
              <button
                v-else-if="selectedStar && selectedStar.already_followed"
                type="button"
                class="btn btn-sm btn-secondary !h-9 !px-3.5 !text-[13px]"
                @click="jumpToLibrary(selectedStar.code)"
              >
                Open in Library
              </button>
              <button type="button" class="btn-icon !w-9 !h-9" aria-label="Close" @click="close">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round">
                  <line x1="18" y1="6" x2="6" y2="18" />
                  <line x1="6" y1="6" x2="18" y2="18" />
                </svg>
              </button>
            </div>
          </div>

          <!-- Inline feedback banner (restore success / error without wiping the list) -->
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

          <!-- ═══ DETAIL VIEW: Personal Works Homepage ═══ -->
          <div class="flex-1 overflow-y-auto overscroll-contain touch-pan-y px-4 sm:px-5 py-4 space-y-5" v-if="selectedStar">
            <div v-if="worksLoading" class="py-16 text-center text-[14px] text-foreground-muted">
              Loading {{ selectedStar.name }}'s works…
            </div>
            <div v-else-if="worksError" class="py-12 text-center space-y-3">
              <p class="text-[14px] text-danger">{{ worksError }}</p>
              <button type="button" class="btn btn-sm btn-secondary" @click="openDetail(selectedStar)">
                Retry
              </button>
            </div>
            <div v-else-if="works.length === 0" class="py-14 text-center space-y-2">
              <p class="text-[15px] font-medium text-foreground">No works preview available</p>
              <p class="text-[13px] text-foreground-muted">
                You can still restore this star or search by name.
              </p>
            </div>
            <article
              v-for="w in works"
              :key="w.code"
              data-replay-work-card
              class="rounded-[20px] overflow-hidden bg-white ring-1 ring-black/[0.06] shadow-card"
            >
              <div class="hero-matte relative w-full aspect-[800/538] overflow-hidden">
                <img
                  v-if="w.cover_url"
                  :src="w.cover_url"
                  :alt="w.code"
                  loading="lazy"
                  decoding="async"
                  class="w-full h-full object-contain block"
                />
                <div v-else class="absolute inset-0 flex items-center justify-center text-white/60 text-[15px] font-semibold">
                  {{ w.code }}
                </div>
              </div>
              <div class="p-3.5 sm:p-4 flex items-start justify-between gap-3">
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-2 text-[12px] text-foreground-muted tabular-nums">
                    <span class="font-bold text-[15px] text-foreground">{{ w.code }}</span>
                    <span v-if="w.date">{{ w.date }}</span>
                    <span v-if="w.resolution" class="chip bg-black/[0.06] text-foreground">{{ w.resolution }}</span>
                  </div>
                  <p v-if="w.title" class="mt-1 text-[13px] text-foreground-muted line-clamp-2 leading-snug">
                    {{ w.title }}
                  </p>
                </div>
                <div v-if="w.magnet" class="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    class="btn btn-sm btn-secondary !h-9 !px-3 !text-[12px]"
                    @click="copyWorkMagnet(w)"
                  >
                    {{ copiedWorkCode === w.code ? 'Copied' : 'Magnet' }}
                  </button>
                  <button
                    type="button"
                    class="btn btn-sm btn-dark !h-9 !px-3 !text-[12px]"
                    @click="playWork(w)"
                  >
                    Play
                  </button>
                </div>
              </div>
            </article>
          </div>

          <!-- ═══ LIST VIEW: Large Cover Replay Cards ═══ -->
          <template v-else>
            <div class="px-4 sm:px-5 py-3 border-b border-black/[0.05] flex items-center gap-2 shrink-0 touch-none">
              <input
                v-model="query"
                type="search"
                placeholder="Search name or code…"
                class="field !h-10 !text-[14px] !rounded-xl flex-1"
              />
              <button
                type="button"
                class="btn btn-sm !h-10 !rounded-xl"
                :class="hideRestored ? 'btn-dark' : 'btn-secondary'"
                @click="hideRestored = !hideRestored"
              >
                {{ hideRestored ? 'Unrestored' : 'All' }}
              </button>
            </div>

            <div class="flex-1 overflow-y-auto overscroll-contain touch-pan-y px-4 sm:px-5 py-4">
              <div v-if="loading" class="py-12 text-center text-[14px] text-foreground-muted">
                Loading history…
              </div>
              <div v-else-if="errorMsg" class="py-10 px-4 text-center text-[14px] text-danger">
                {{ errorMsg }}
              </div>
              <div v-else-if="filteredItems.length === 0" class="py-12 text-center text-[14px] text-foreground-muted">
                No deleted stars found.
              </div>
              <div v-else class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <article
                  v-for="item in filteredItems"
                  :key="item.id"
                  data-replay-star-card
                  class="rounded-[20px] overflow-hidden bg-white ring-1 ring-black/[0.06] shadow-card flex flex-col"
                >
                  <!-- Large tappable cover -> enters star's personal works page -->
                  <button
                    type="button"
                    class="hero-matte relative w-full aspect-[800/538] overflow-hidden text-left group/card focus-visible:outline-none"
                    @click="onCardTap(item)"
                  >
                    <img
                      v-if="item.cover_url"
                      :src="item.cover_url"
                      :alt="item.name"
                      loading="lazy"
                      decoding="async"
                      class="w-full h-full object-contain block transition-transform duration-300 sm:group-hover/card:scale-[1.02]"
                    />
                    <div v-else class="absolute inset-0 flex flex-col items-center justify-center p-4 text-center text-white/75">
                      <span class="text-[17px] font-bold">{{ item.name }}</span>
                      <span class="mt-1 text-[12px] font-mono text-white/50">{{ item.code }}</span>
                    </div>
                    <span
                      v-if="item.already_followed || item.restored_at"
                      class="absolute top-2.5 left-2.5 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-500/90 text-white shadow-sm"
                    >Restored</span>
                    <span
                      class="absolute bottom-2.5 right-2.5 px-2.5 py-1 rounded-full text-[11px] font-medium bg-black/55 text-white/95 backdrop-blur-sm"
                    >
                      {{ item.already_followed ? 'Open Shelf ›' : 'Browse Works ›' }}
                    </span>
                  </button>

                  <!-- Card footer -->
                  <div class="p-3.5 flex items-center justify-between gap-2">
                    <button
                      type="button"
                      class="min-w-0 flex-1 text-left"
                      @click="onCardTap(item)"
                    >
                      <p class="text-[15px] font-semibold text-foreground truncate">{{ item.name }}</p>
                      <p class="text-[12px] text-foreground-muted tabular-nums truncate">
                        <span>{{ item.code }}</span>
                        <span v-if="item.titles_count"> · {{ item.titles_count }} titles</span>
                        <span v-if="item.deleted_at"> · {{ fmtWhen(item.deleted_at) }}</span>
                      </p>
                    </button>

                    <div class="flex items-center gap-1 shrink-0">
                      <button
                        v-if="!item.already_followed && item.star_page_url"
                        type="button"
                        class="btn btn-sm btn-primary !h-8 !px-3 !text-[12px]"
                        :disabled="restoringId === item.id"
                        @click.stop="onRestore(item)"
                      >
                        {{ restoringId === item.id ? '…' : 'Restore' }}
                      </button>
                      <button
                        type="button"
                        class="btn-icon !w-8 !h-8 text-foreground-muted hover:text-danger"
                        title="Remove from history"
                        aria-label="Remove from history"
                        @click.stop="onDismiss(item)"
                      >
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                          <line x1="18" y1="6" x2="6" y2="18" />
                          <line x1="6" y1="6" x2="18" y2="18" />
                        </svg>
                      </button>
                    </div>
                  </div>
                </article>
              </div>
            </div>
          </template>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import type { DeletedStarItem, DeletedStarWork } from '~/types/api'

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
const loading = ref(false)
const errorMsg = ref('')
const actionError = ref('')
const actionNotice = ref('')
const query = ref('')
const hideRestored = ref(true)
const restoringId = ref<number | null>(null)

useScrollLock(toRef(props, 'open'))

function onKeydown(e: KeyboardEvent) {
  if (e.key !== 'Escape') return
  if (selectedStar.value) exitDetail()
  else close()
}

watch(
  () => props.open,
  (isOpen) => {
    if (typeof document === 'undefined') return
    if (isOpen) document.addEventListener('keydown', onKeydown)
    else document.removeEventListener('keydown', onKeydown)
  },
)

onUnmounted(() => {
  if (typeof document !== 'undefined') {
    document.removeEventListener('keydown', onKeydown)
  }
})

const selectedStar = ref<DeletedStarItem | null>(null)
const works = ref<DeletedStarWork[]>([])
const worksLoading = ref(false)
const worksError = ref('')
const copiedWorkCode = ref('')

function close() {
  selectedStar.value = null
  emit('update:open', false)
}

function exitDetail() {
  selectedStar.value = null
  works.value = []
  worksError.value = ''
}

function jumpToLibrary(code: string) {
  close()
  emit('jump', code)
}

async function fetchList() {
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await listDeletedStars({ limit: 350, includeRestored: true })
    items.value = res.items ?? []
  } catch (e: any) {
    errorMsg.value = e?.data?.detail || e?.message || 'Failed to load delete history'
  } finally {
    loading.value = false
  }
}

async function openDetail(item: DeletedStarItem) {
  selectedStar.value = item
  works.value = []
  worksError.value = ''
  worksLoading.value = true
  try {
    const res = await getDeletedStarWorks(item.id)
    works.value = res.works ?? []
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
    if (isOpen) {
      selectedStar.value = null
      void fetchList()
    }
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
