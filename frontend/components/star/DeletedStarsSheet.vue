<template>
  <Teleport to="body">
    <Transition name="fade">
      <div
        v-if="open"
        class="fixed inset-0 z-50 bg-black/35 sm:backdrop-blur-sm flex items-end sm:items-center justify-center p-0 sm:p-4"
        @click.self="close"
      >
        <div
          class="sheet-surface w-full sm:max-w-xl max-h-[86vh] rounded-t-[26px] sm:rounded-[26px] flex flex-col overflow-hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Deleted stars replay"
        >
          <!-- Header -->
          <div class="px-5 pt-5 pb-3 border-b border-black/[0.06] flex items-center justify-between gap-3">
            <div>
              <h2 class="text-[19px] font-bold text-foreground leading-tight">Delete Replay</h2>
              <p class="mt-0.5 text-[12px] text-foreground-muted">
                {{ items.length }} deleted record{{ items.length === 1 ? '' : 's' }} · one-click restore
              </p>
            </div>
            <button type="button" class="btn-icon" aria-label="Close" @click="close">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>

          <!-- Filter bar -->
          <div class="px-5 py-3 border-b border-black/[0.05] flex items-center gap-2">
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

          <!-- List -->
          <div class="flex-1 overflow-y-auto px-3 py-2 space-y-1">
            <div v-if="loading" class="py-12 text-center text-[14px] text-foreground-muted">
              Loading history…
            </div>
            <div v-else-if="errorMsg" class="py-10 px-4 text-center text-[14px] text-danger">
              {{ errorMsg }}
            </div>
            <div v-else-if="filteredItems.length === 0" class="py-12 text-center text-[14px] text-foreground-muted">
              No deleted stars found.
            </div>
            <div
              v-for="item in filteredItems"
              :key="item.id"
              class="list-row rounded-2xl px-3 py-2.5 flex items-center gap-3"
            >
              <!-- Optional thumb preview (natural aspect ratio, never object-cover) -->
              <div class="w-16 h-11 rounded-lg bg-[#141416] overflow-hidden shrink-0 flex items-center justify-center">
                <img
                  v-if="item.cover_url"
                  :src="item.cover_url"
                  :alt="item.code"
                  loading="lazy"
                  decoding="async"
                  class="w-full h-full object-contain"
                />
                <span v-else class="text-[10px] font-mono text-white/55 px-1 truncate">{{ item.code }}</span>
              </div>

              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-1.5 min-w-0">
                  <p class="text-[14px] font-semibold text-foreground truncate">{{ item.name }}</p>
                  <span
                    v-if="item.already_followed || item.restored_at"
                    class="chip bg-emerald-500/12 text-emerald-700 shrink-0"
                  >Restored</span>
                </div>
                <p class="text-[12px] text-foreground-muted tabular-nums truncate">
                  <span>{{ item.code }}</span>
                  <span v-if="item.titles_count"> · {{ item.titles_count }} titles</span>
                  <span v-if="item.deleted_at"> · {{ fmtWhen(item.deleted_at) }}</span>
                </p>
              </div>

              <div class="flex items-center gap-1.5 shrink-0">
                <button
                  v-if="!item.already_followed && item.star_page_url"
                  type="button"
                  class="btn btn-sm btn-primary !h-8 !px-3 !text-[12px]"
                  :disabled="restoringId === item.id"
                  @click="onRestore(item)"
                >
                  {{ restoringId === item.id ? 'Restoring…' : 'Restore' }}
                </button>
                <span
                  v-else-if="!item.star_page_url"
                  class="text-[11px] text-foreground-muted/70 px-2"
                  title="No source URL recorded"
                >No URL</span>
                <button
                  type="button"
                  class="btn-icon !w-8 !h-8 text-foreground-muted hover:text-danger"
                  title="Remove from history"
                  aria-label="Remove from history"
                  @click="onDismiss(item)"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                    <line x1="18" y1="6" x2="6" y2="18" />
                    <line x1="6" y1="6" x2="18" y2="18" />
                  </svg>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import type { DeletedStarItem } from '~/types/api'

const props = defineProps<{
  open: boolean
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'restored', payload: { code: string; name: string; handle?: string }): void
}>()

const { listDeletedStars, restoreDeletedStar, dismissDeletedStar } = useApi()
const items = ref<DeletedStarItem[]>([])
const loading = ref(false)
const errorMsg = ref('')
const query = ref('')
const hideRestored = ref(true)
const restoringId = ref<number | null>(null)

function close() {
  emit('update:open', false)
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

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) void fetchList()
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
  errorMsg.value = ''
  try {
    const res = await restoreDeletedStar(item.id)
    item.restored_at = new Date().toISOString()
    item.already_followed = true
    emit('restored', { code: res.code, name: res.name, handle: res.handle })
  } catch (e: any) {
    errorMsg.value = e?.data?.detail || e?.message || 'Restore failed'
  } finally {
    restoringId.value = null
  }
}

async function onDismiss(item: DeletedStarItem) {
  try {
    await dismissDeletedStar(item.id)
    items.value = items.value.filter((x) => x.id !== item.id)
  } catch (e: any) {
    errorMsg.value = e?.data?.detail || e?.message || 'Remove failed'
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
