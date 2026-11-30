<template>
  <div ref="rootRef" class="sm:relative">
    <button
      class="btn-icon relative"
      :class="isOpen ? 'bg-black/[0.06]' : ''"
      title="Downloads"
      aria-label="Downloads"
      :aria-expanded="isOpen"
      @click="isOpen = !isOpen"
    >
      <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 3v12" />
        <polyline points="7 10 12 15 17 10" />
        <path d="M5 21h14" />
      </svg>
      <span
        v-if="activeCount > 0 || archiveRunningCount > 0"
        class="absolute top-2 right-2 w-2 h-2 rounded-full ring-2 ring-white"
        :class="activeCount > 0 ? 'bg-success' : 'bg-sky-500 animate-pulse'"
      />
    </button>

    <Transition name="pop">
      <div
        v-if="isOpen"
        class="popover fixed sm:absolute left-3 right-3 sm:left-auto sm:right-0 top-[calc(env(safe-area-inset-top)+60px)] sm:top-full sm:mt-2 sm:w-[460px] max-h-[calc(100dvh-84px)] origin-top-right overflow-hidden flex flex-col z-50"
      >
        <!-- Header: L1 / L2 / L3 storage + cluster node metrics -->
        <div class="px-5 pt-4 pb-3 space-y-3">
          <div>
            <div class="flex items-baseline justify-between gap-3">
              <h3 class="text-[15px] font-semibold text-foreground">L1 Hot Cache</h3>
              <span class="text-[12px] text-foreground-muted tabular-nums">
                {{ metrics?.used_human ?? '0 B' }} / {{ metrics?.max_human ?? '0 B' }}
              </span>
            </div>
            <div class="mt-1.5 h-1.5 bg-black/[0.06] rounded-full overflow-hidden">
              <div
                class="h-full rounded-full transition-[width] duration-700 ease-spring"
                :class="usedPct > 90 ? 'bg-danger' : usedPct > 70 ? 'bg-warning' : 'bg-foreground/70'"
                :style="{ width: `${Math.min(usedPct, 100)}%` }"
              />
            </div>
            <div class="mt-1.5 flex items-center justify-between text-[11px] text-foreground-muted tabular-nums">
              <span>
                {{ items.length }} items · {{ activeCount }} active
                <template v-if="(tiers?.l1?.download_rate_bps ?? 0) > 0">
                  · <strong class="text-foreground">↓ {{ formatSpeed(tiers!.l1.download_rate_bps!) }}</strong>
                </template>
              </span>
              <span v-if="tiers?.l2?.available_human">cc {{ tiers.l2.available_human }} free</span>
            </div>
          </div>

          <div v-if="tiers?.l3" class="pt-2.5 border-t border-black/[0.05]">
            <div class="flex items-baseline justify-between gap-3">
              <div class="flex items-center gap-1.5">
                <span class="w-1.5 h-1.5 rounded-full" :class="tiers.l3.healthy ? 'bg-sky-500' : 'bg-danger'" />
                <span class="text-[13px] font-semibold text-foreground">L3 Cloud Archive</span>
                <span v-if="tiers.archive" class="text-[11px] text-foreground-muted tabular-nums">
                  {{ tiers.archive.archived }}/{{ tiers.archive.total_liked }} liked
                </span>
              </div>
              <span class="text-[12px] text-foreground-muted tabular-nums">
                {{ tiers.l3.available_human }} free / {{ tiers.l3.total_human }}
              </span>
            </div>
            <div class="mt-1.5 h-1.5 bg-black/[0.06] rounded-full overflow-hidden">
              <div
                class="h-full rounded-full bg-sky-500 transition-[width] duration-700 ease-spring"
                :style="{ width: `${Math.min(l3UsedPct, 100)}%` }"
              />
            </div>
            <div class="mt-1.5 flex items-center justify-between text-[11px] text-foreground-muted tabular-nums">
              <span v-if="tiers.archive">
                {{ tiers.archive.running }} running · {{ tiers.archive.queued + tiers.archive.pending }} pending
                <template v-if="tiers.archive.failed > 0"> · <span class="text-danger">{{ tiers.archive.failed }} failed</span></template>
              </span>
              <span v-else>{{ tiers.l3.archived_count }} archived</span>
              <span v-if="refreshing" class="spinner w-3 h-3 text-foreground-muted/60" />
            </div>
          </div>

          <!-- Per-node cluster load & disk metrics grid -->
          <div v-if="tiers?.nodes?.length" class="pt-2.5 border-t border-black/[0.05] grid grid-cols-2 gap-1.5">
            <div
              v-for="node in tiers.nodes"
              :key="node.id"
              class="rounded-xl bg-black/[0.03] px-2.5 py-1.5 text-[11px] tabular-nums"
            >
              <div class="flex items-center justify-between gap-1">
                <span class="flex items-center gap-1.5 font-semibold text-foreground">
                  <span class="w-1.5 h-1.5 rounded-full shrink-0" :class="node.healthy ? (node.role === 'l3-cloud' ? 'bg-sky-500' : 'bg-emerald-500') : 'bg-danger'" />
                  {{ node.id }}
                </span>
                <span class="text-foreground-muted">
                  {{ node.rtt_ms != null ? `${node.rtt_ms}ms` : '—' }}
                </span>
              </div>
              <div class="mt-0.5 flex items-center justify-between text-foreground-muted">
                <span>{{ node.free_disk_human }} free</span>
                <span v-if="node.role === 'bt-worker'">
                  {{ node.running_jobs ?? 0 }}/{{ node.max_jobs ?? 1 }}
                  <template v-if="(node.queued_jobs ?? 0) > 0">+{{ node.queued_jobs }}q</template>
                  · ✓{{ node.done_jobs ?? 0 }}
                </span>
                <span v-else>{{ tiers.l3.archived_count }} files</span>
              </div>
            </div>
          </div>

          <!-- Tier view tabs -->
          <div class="flex items-center gap-1 pt-0.5">
            <button
              type="button"
              class="h-7 px-2.5 rounded-full text-[12px] font-medium transition inline-flex items-center gap-1"
              :class="activeTab === 'queue' ? 'bg-amber-500 text-white' : 'text-foreground-muted hover:bg-black/[0.05]'"
              @click="activeTab = 'queue'"
            >
              <span v-if="archiveRunningCount > 0" class="w-1.5 h-1.5 rounded-full bg-current animate-pulse" />
              Queue ({{ archiveQueueItems.length }})
            </button>
            <button
              type="button"
              class="h-7 px-2.5 rounded-full text-[12px] font-medium transition"
              :class="activeTab === 'l1' ? 'bg-foreground text-white' : 'text-foreground-muted hover:bg-black/[0.05]'"
              @click="activeTab = 'l1'"
            >
              L1 ({{ enrichedItems.length }})
            </button>
            <button
              type="button"
              class="h-7 px-2.5 rounded-full text-[12px] font-medium transition"
              :class="activeTab === 'l3' ? 'bg-sky-600 text-white' : 'text-foreground-muted hover:bg-black/[0.05]'"
              @click="activeTab = 'l3'"
            >
              L3 ({{ l3ArchivedItems.length }})
            </button>
          </div>
        </div>

        <!-- List -->
        <div class="flex-1 overflow-y-auto min-h-0 px-2 pb-2 border-t border-black/[0.05]">
          <template v-if="activeTab === 'queue'">
            <div v-if="archiveQueueItems.length === 0" class="py-12 text-center">
              <p class="text-[15px] font-medium text-foreground">Archive queue is clear</p>
              <p class="mt-1 text-[13px] text-foreground-muted">
                <template v-if="(tiers?.archive?.pending ?? 0) > 0">
                  {{ tiers!.archive!.pending }} liked title(s) waiting for next idle sweep.
                </template>
                <template v-else>All liked titles are synced to L3 Cloud.</template>
              </p>
            </div>
            <div
              v-for="job in archiveQueueItems"
              v-else
              :key="job.id"
              class="list-row px-3 py-2.5 mt-1 rounded-2xl"
              :title="`${job.code} (${job.node_id}) · ${job.state} · ${formatJobTime(job.updated_at)}\n${job.detail}`"
            >
              <div class="flex items-center gap-2">
                <p class="text-[14px] font-semibold text-foreground truncate min-w-0">{{ job.code }}</p>
                <span class="chip bg-black/[0.06] text-foreground shrink-0">{{ job.node_id }}</span>
                <span v-if="job.updated_at" class="text-[11px] text-foreground-muted/75 tabular-nums shrink-0">
                  {{ formatJobTime(job.updated_at) }}
                </span>
                <span
                  class="ml-auto shrink-0 flex items-center gap-1.5 text-[11px] font-medium tabular-nums"
                  :class="job.state === 'failed' ? 'text-danger' : job.state === 'running' ? 'text-amber-600' : 'text-foreground-muted'"
                >
                  <span class="w-1.5 h-1.5 rounded-full bg-current" :class="{ 'animate-pulse': job.state === 'running' }" />
                  {{ job.state }}
                </span>
              </div>
              <p
                class="mt-1 text-[11px] leading-snug line-clamp-2 break-words"
                :class="job.state === 'failed' ? 'text-danger/85' : 'text-foreground-muted'"
              >{{ job.detail }}</p>
            </div>
          </template>

          <template v-else-if="activeTab === 'l3'">
            <div v-if="l3ArchivedItems.length === 0" class="py-12 text-center">
              <p class="text-[15px] font-medium text-foreground">No L3 archives yet</p>
              <p class="mt-1 text-[13px] text-foreground-muted">Liked titles are archived to Google Drive automatically.</p>
            </div>
            <div
              v-for="item in l3ArchivedItems"
              v-else
              :key="item.hash"
              class="list-row px-3 py-2.5 mt-1 rounded-2xl flex items-center justify-between gap-2"
            >
              <div class="min-w-0">
                <p class="text-[14px] font-semibold text-foreground truncate">{{ item.code }}</p>
                <p v-if="item.starName" class="text-[11px] text-foreground-muted truncate">{{ item.starName }}</p>
              </div>
              <span class="chip bg-sky-500/12 text-sky-600 shrink-0">L3 Cloud</span>
            </div>
          </template>

          <template v-else>
          <div v-if="loading" class="p-3 space-y-3">
            <Skeleton v-for="n in 3" :key="n" class="h-20 w-full !rounded-2xl" />
          </div>

          <div v-else-if="enrichedItems.length === 0" class="py-14 text-center">
            <p class="text-[15px] font-medium text-foreground">Nothing cached</p>
            <p class="mt-1 text-[13px] text-foreground-muted">Titles you play are downloaded on demand.</p>
          </div>

          <div
            v-for="item in enrichedItems"
            v-else
            :key="item.hash"
            class="group/item list-row px-3 py-3 mt-1 rounded-2xl"
          >
            <div class="flex items-center gap-2">
              <p class="text-[15px] font-semibold text-foreground truncate min-w-0">{{ item.displayCode }}</p>
              <span v-if="item.pinned" class="chip bg-accent/10 text-accent">Liked</span>
              <span v-if="item.quality === 'HD'" class="chip bg-black/[0.06] text-foreground">HD</span>
              <span class="ml-auto shrink-0 flex items-center gap-1.5 text-[12px] font-medium tabular-nums" :class="stateTextClass(item)">
                <span class="w-1.5 h-1.5 rounded-full bg-current" :class="{ 'animate-pulse': item.state === 'downloading' || item.state?.includes('checking') }" />
                {{ stateLabel(item) }}
              </span>
            </div>

            <!-- Piece map -->
            <div class="mt-2.5 flex h-1.5 rounded-full overflow-hidden bg-black/[0.06]">
              <div
                v-for="(seg, idx) in item.piece_segments"
                :key="idx"
                class="h-full"
                :style="{ width: `${100 / item.piece_segments.length}%`, backgroundColor: laneColor(seg[2]) }"
                :title="`${seg[0].toFixed(0)}–${seg[1].toFixed(0)}%: ${laneLabel(seg[2])}`"
              />
            </div>

            <div class="mt-2 flex items-center flex-wrap gap-x-2 gap-y-1 text-[12px] text-foreground-muted tabular-nums whitespace-nowrap">
              <span>{{ formatSize(item.local_size) }} / {{ formatSize(item.video_size) }}</span>
              <span class="text-foreground-muted/40">·</span>
              <span>{{ (item.progress ?? 0).toFixed(1) }}%</span>
              <template v-if="item.peers > 0">
                <span class="text-foreground-muted/40">·</span>
                <span>{{ item.peers }} peers</span>
              </template>
              <span v-if="item.download_rate > 0" class="text-foreground font-medium">↓ {{ formatSpeed(item.download_rate) }}</span>
              <span v-if="item.verified_pieces > 0 && item.state?.includes('checking')" class="text-warning">
                {{ item.verified_pieces }} verified
              </span>

              <span class="ml-auto flex items-center gap-1 shrink-0 sm:opacity-0 sm:group-hover/item:opacity-100 transition-opacity">
                <button
                  v-if="item.state === 'downloading'"
                  class="h-7 px-2.5 rounded-full text-[12px] font-medium text-foreground hover:bg-black/[0.06] active:scale-[0.96] transition"
                  @click="pauseItem(item.hash)"
                >
                  Pause
                </button>
                <button
                  v-else-if="item.state === 'paused' && item.progress < 99.9"
                  class="h-7 px-2.5 rounded-full text-[12px] font-medium text-foreground hover:bg-black/[0.06] active:scale-[0.96] transition"
                  @click="resumeItem(item.hash)"
                >
                  Resume
                </button>
                <button
                  class="h-7 px-2.5 rounded-full text-[12px] font-medium text-danger hover:bg-danger/10 active:scale-[0.96] transition"
                  @click="removeItem(item.hash)"
                >
                  Remove
                </button>
              </span>
            </div>
          </div>
          </template>
        </div>

        <!-- Footer -->
        <div class="px-5 py-3 border-t border-black/[0.05] flex items-center justify-between gap-3">
          <div class="hidden sm:flex items-center gap-3 text-[11px] text-foreground-muted whitespace-nowrap">
            <span class="flex items-center gap-1"><span class="w-1.5 h-1.5 rounded-full" :style="{ background: laneColor(2) }" />Cached</span>
            <span class="flex items-center gap-1"><span class="w-1.5 h-1.5 rounded-full" :style="{ background: laneColor(1) }" />Downloading</span>
            <span class="flex items-center gap-1"><span class="w-1.5 h-1.5 rounded-full" :style="{ background: laneColor(3) }" />Corrupt</span>
          </div>
          <div class="flex items-center gap-1 ml-auto whitespace-nowrap">
            <button class="h-8 px-3 rounded-full text-[13px] font-medium text-foreground hover:bg-black/[0.05] active:scale-[0.96] transition" @click="refresh(true)">
              Refresh
            </button>
            <button
              class="h-8 px-3 rounded-full text-[13px] font-medium text-danger hover:bg-danger/10 active:scale-[0.96] transition disabled:opacity-35"
              :disabled="items.length === 0"
              @click="clearAll"
            >
              Clear All
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </div>
</template>

<script setup lang="ts">
import type { CacheMetrics, Star } from '~/types/api'

const props = defineProps<{
  stars?: Star[]
}>()

const isOpen = ref(false)
const rootRef = ref<HTMLElement | null>(null)
useDismiss(rootRef, isOpen)
const items = ref<any[]>([])
const metrics = ref<CacheMetrics | null>(null)
const loading = ref(false)
const refreshing = ref(false)
let unsubs: (() => void)[] = []
let refreshDebounceTimer: ReturnType<typeof setTimeout> | null = null

const activeTab = ref<'queue' | 'l1' | 'l3'>('queue')
const { getCacheItems, getCacheMetrics, deleteCache, pauseTorrent, resumeTorrent } = useApi()
const { tiers, refreshTiers } = useCacheTiers()

const WORK_CODE_RE = /[A-Z]{2,6}-\d{3,5}/i
function extractCode(name?: string): string | null {
  if (!name) return null
  const m = name.match(WORK_CODE_RE)
  return m ? m[0].toUpperCase() : null
}

const hashToInfo = computed(() => {
  const map: Record<string, { code: string; number: number; starName: string }> = {}
  for (const star of (props.stars || [])) {
    for (const t of (star.titles || [])) {
      if (t.magnet) {
        const match = t.magnet.match(/xt=urn:btih:([a-f0-9]{40})/i)
        if (match) {
          const hash = match[1].toLowerCase()
          if (!map[hash]) {
            map[hash] = { code: t.code, number: t.number || 0, starName: star.name || '' }
          }
        }
      }
    }
  }
  return map
})

const l3ArchivedItems = computed(() => {
  const hashes = tiers.value?.l3?.hashes || []
  return hashes.map(h => {
    const info = hashToInfo.value[h.toLowerCase()]
    return {
      hash: h,
      code: info?.code || h.slice(0, 12),
      starName: info?.starName || '',
    }
  }).sort((a, b) => a.code.localeCompare(b.code))
})

const l3UsedPct = computed(() => {
  const used = tiers.value?.l3?.used_bytes || 0
  const total = tiers.value?.l3?.total_bytes || 0
  return total > 0 ? (used / total) * 100 : 0
})

const archiveRunningCount = computed(() => tiers.value?.archive?.running ?? 0)

function formatJobTime(unixSec?: number): string {
  if (!unixSec) return ''
  const diffSec = Math.max(0, Math.floor(Date.now() / 1000) - unixSec)
  const d = new Date(unixSec * 1000)
  const hhmm = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })
  if (diffSec < 60) return `${hhmm} · just now`
  if (diffSec < 3600) return `${hhmm} · ${Math.floor(diffSec / 60)}m ago`
  if (diffSec < 86400) return `${hhmm} · ${Math.floor(diffSec / 3600)}h ago`
  return `${hhmm} · ${Math.floor(diffSec / 86400)}d ago`
}

const archiveQueueItems = computed(() => {
  const jobs = tiers.value?.archive?.jobs || []
  return jobs.map(j => {
    const h = (j.hash || '').toLowerCase()
    const info = h ? hashToInfo.value[h] : undefined
    return {
      ...j,
      code: info?.code || (h ? h.slice(0, 12) : j.id),
      starName: info?.starName || '',
    }
  })
})

const enrichedItems = computed(() => {
  const list = items.value.map(item => {
    const info = hashToInfo.value[item.hash]
    const code = item.work_code
      || info?.code
      || extractCode(item.video_file)
      || extractCode(item.name)
      || ''
    return {
      ...item,
      code,
      number: info?.number || 0,
      displayCode: code || item.name || item.hash.slice(0, 12),
    }
  })
  return list.sort((a, b) => {
    if (a.number && b.number) return a.number - b.number
    if (a.number) return -1
    if (b.number) return 1
    return 0
  })
})

const activeCount = computed(() => {
  if (items.value.length > 0) {
    return items.value.filter(i => i.state === 'downloading').length
  }
  return metrics.value?.downloading ?? 0
})

const usedPct = computed(() => {
  const used = metrics.value?.used_bytes || 0
  const max = metrics.value?.max_bytes || 0
  return max > 0 ? (used / max) * 100 : 0
})

function formatSize(bytes: number): string {
  if (!bytes) return '0 B'
  if (bytes > 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024 / 1024).toFixed(1)} GB`
  if (bytes > 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(0)} MB`
  if (bytes > 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${bytes} B`
}

function formatSpeed(rate: number): string {
  if (rate > 1024 * 1024) return `${(rate / 1024 / 1024).toFixed(1)} MB/s`
  if (rate > 1024) return `${(rate / 1024).toFixed(1)} KB/s`
  return `${rate} B/s`
}

// libtorrent reports finished/seeding once every *wanted* piece is in, and
// on-demand priorities leave most pieces unwanted. Completeness comes from
// disk-verified progress only.
function isPartial(item: any): boolean {
  return (item.state === 'finished' || item.state === 'seeding') && item.progress < 99.9
}

function stateTextClass(item: any): string {
  if (isPartial(item)) return 'text-foreground-muted'
  if (item.state === 'finished' || item.state === 'seeding') return 'text-success'
  if (item.state?.includes('checking')) return 'text-warning'
  if (item.state === 'downloading') return 'text-info'
  return 'text-foreground-muted'
}

function stateLabel(item: any): string {
  if (isPartial(item)) {
    if (item.progress <= 0) return 'Idle'
    return `Partial ${item.progress < 1 ? '<1' : Math.floor(item.progress)}%`
  }
  const map: Record<string, string> = {
    checking_files: 'Verifying',
    checking_resume_data: 'Verifying',
    downloading_metadata: 'Metadata',
    downloading: 'Downloading',
    finished: 'Finished',
    seeding: 'Seeding',
    allocating: 'Allocating',
  }
  return map[item.state] || item.state || 'Waiting'
}

function tierLabel(item: any): string {
  const map: Record<string, string> = {
    hot: 'Hot',
    warm: 'Warm',
    seed: 'Cold',
    fragment: 'Fragment',
  }
  return map[item.tier] || item.tier || '-'
}

function laneColor(state: number): string {
  // Missing is transparent so the track shows through, as in the player.
  const colors: Record<number, string> = {
    0: 'transparent',
    1: '#FF9F0A',
    2: 'rgba(29,29,31,0.72)',
    3: '#FF453A',
  }
  return colors[state] || 'transparent'
}

function laneLabel(state: number): string {
  const labels: Record<number, string> = {
    0: 'Missing',
    1: 'Downloading',
    2: 'Cached',
    3: 'Corrupt',
  }
  return labels[state] || 'Unknown'
}

async function refresh(showLoading = false) {
  if (refreshing.value) return
  if (showLoading && items.value.length === 0) loading.value = true
  refreshing.value = true
  try {
    const [cacheData, cacheMetrics] = await Promise.all([
      getCacheItems() as Promise<any>,
      getCacheMetrics() as Promise<CacheMetrics>,
      refreshTiers(showLoading),
    ])
    items.value = cacheData.items || []
    metrics.value = cacheMetrics
  } catch (e) {
    console.error('refresh cache failed:', e)
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

function scheduleRefresh() {
  if (refreshDebounceTimer) clearTimeout(refreshDebounceTimer)
  refreshDebounceTimer = setTimeout(() => refresh(false), 400)
}

async function removeItem(hash: string) {
  try {
    await deleteCache(hash)
    await refresh(false)
  } catch (e) {
    console.error('delete cache failed:', e)
  }
}

async function pauseItem(hash: string) {
  try {
    await pauseTorrent(hash, true)
    await refresh(false)
  } catch (e) {
    console.error('pause torrent failed:', e)
  }
}

async function resumeItem(hash: string) {
  try {
    await resumeTorrent(hash)
    await refresh(false)
  } catch (e) {
    console.error('resume torrent failed:', e)
  }
}

async function clearAll() {
  if (!confirm('Clear all cache items?')) return
  loading.value = true
  try {
    await Promise.all(items.value.map(async (item) => {
      try {
        await deleteCache(item.hash)
      } catch {
        // ignore
      }
    }))
  } finally {
    loading.value = false
    await refresh(false)
  }
}

let globalUnsubs: (() => void)[] = []

onMounted(() => {
  // Fetch lightweight metrics & L1/L2/L3 tier status once on mount so header
  // indicator dots and StarCard L1/L3 badges populate before the popover opens.
  getCacheMetrics().then((m) => { metrics.value = m as CacheMetrics }).catch(() => {})
  refreshTiers(false)
  const { onServerEvent } = useEventSource()
  globalUnsubs = [
    onServerEvent('cache.update', () => {
      getCacheMetrics().then((m) => { metrics.value = m as CacheMetrics }).catch(() => {})
      refreshTiers(true)
    }),
  ]
})

watch(isOpen, (open) => {
  if (open) {
    refresh(true)
    const { onServerEvent } = useEventSource()
    unsubs = [
      onServerEvent('cache.update', () => {
        scheduleRefresh()
      }),
      // Field-level live update for visible rows — including local_size and piece_segments.
      onServerEvent('torrent.progress', (data: any) => {
        const item = items.value.find((i) => i.hash === data.hash)
        if (!item) return
        const prevLocal = Number(item.local_size || 0)
        Object.assign(item, {
          state: data.state,
          progress: data.progress,
          download_rate: data.download_rate,
          upload_rate: data.upload_rate,
          peers: data.peers,
          head_ready: data.head_ready,
          verified_pieces: data.verified_pieces,
          ...(data.local_size !== undefined ? { local_size: data.local_size } : {}),
          ...(Array.isArray(data.piece_segments) && data.piece_segments.length
            ? { piece_segments: data.piece_segments }
            : {}),
          ...(data.pinned !== undefined ? { pinned: data.pinned } : {}),
        })
        if (metrics.value && data.local_size !== undefined) {
          const delta = Number(data.local_size) - prevLocal
          if (delta > 0) {
            metrics.value.used_bytes += delta
            metrics.value.used_human = formatSize(metrics.value.used_bytes)
          }
        }
      }),
      // Server coalesced our event queue — refetch once.
      onServerEvent('sync.resync_required', () => {
        refresh(false)
      }),
    ]
  } else {
    unsubs.forEach((fn) => fn())
    unsubs = []
    if (refreshDebounceTimer) {
      clearTimeout(refreshDebounceTimer)
      refreshDebounceTimer = null
    }
  }
})

onUnmounted(() => {
  unsubs.forEach((fn) => fn())
  unsubs = []
  globalUnsubs.forEach((fn) => fn())
  globalUnsubs = []
  if (refreshDebounceTimer) clearTimeout(refreshDebounceTimer)
})
</script>

