<template>
  <Teleport to="body">
    <Transition name="player" :duration="{ enter: 450, leave: 200 }">
    <div
      v-show="isOpen"
      class="player-root fixed inset-0 z-[100] flex items-center justify-center bg-black/90 backdrop-blur-xl overscroll-none touch-none"
      @click.self="close"
      @wheel.prevent
      @touchmove.prevent
    >
      <div
        ref="containerRef"
        class="player-stage relative w-full h-full sm:w-[92vw] sm:max-w-6xl sm:h-auto sm:aspect-video bg-black sm:rounded-[22px] overflow-hidden shadow-2xl overscroll-none touch-none"
        @dblclick="onDblClick"
        @touchstart="onTouchStart"
        @touchend="onTouchEnd"
        @touchmove="onTouchMove"
        @mousemove="showControls"
      >
        <!-- Top bar -->
        <div
          class="absolute top-0 inset-x-0 z-30 flex items-center justify-between gap-4 pl-5 pr-3 pt-[max(12px,env(safe-area-inset-top))] pb-10 sm:pt-4 bg-gradient-to-b from-black/60 to-transparent transition-opacity duration-300"
          :class="{ 'opacity-0 pointer-events-none': controlsHidden }"
        >
          <p class="text-[15px] font-semibold text-white/95 truncate">{{ code }}</p>

          <div class="flex items-center gap-2 shrink-0">
            <button
              v-if="code"
              type="button"
              class="w-10 h-10 shrink-0 rounded-full backdrop-blur-md flex items-center justify-center transition hover:bg-white/20 active:scale-[0.92]"
              :class="localLiked ? 'bg-rose-500/25 text-rose-400' : 'bg-white/[0.12] text-white/90'"
              :aria-pressed="localLiked"
              :aria-label="localLiked ? `Unlike ${code}` : `Like ${code}`"
              :title="localLiked ? `Liked ${code}` : `Like ${code}`"
              :disabled="liking"
              @click.stop="toggleModalLike"
            >
              <svg
                width="17" height="17" viewBox="0 0 24 24"
                :fill="localLiked ? 'currentColor' : 'none'"
                stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"
              >
                <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z" />
              </svg>
            </button>

            <button
              class="w-10 h-10 shrink-0 rounded-full bg-white/[0.12] backdrop-blur-md text-white flex items-center justify-center transition hover:bg-white/20 active:scale-[0.92]"
              aria-label="Close player"
              @click="close"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
                <line x1="18" y1="6" x2="6" y2="18"/>
                <line x1="6" y1="6" x2="18" y2="18"/>
              </svg>
            </button>
          </div>
        </div>

        <!-- Video: kept mounted across loading/retry so synchronous user-gesture priming survives async head_ready -->
        <video
          ref="videoRef"
          playsinline
          webkit-playsinline
          x5-playsinline
          x5-video-player-type="h5"
          x5-video-player-fullscreen="false"
          controlsList="nodownload noremoteplayback"
          :preload="isOpen ? 'auto' : 'none'"
          crossorigin="anonymous"
          class="w-full h-full"
          :class="{ 'opacity-0 pointer-events-none': loading || !!errorMsg }"
          @play="onPlay"
          @canplay="onCanplay"
          @canplaythrough="onCanplayThrough"
          @waiting="onWaiting"
          @playing="onPlaying"
          @seeking="onSeeking"
          @seeked="onSeeked"
          @stalled="onStalled"
          @abort="onAbort"
          @error="onError"
          @timeupdate="onTimeUpdate"
          @progress="onVideoProgress"
          @ended="onEnded"
          @loadedmetadata="onLoadedMetadata"
          @pause="onPause"
          @click="onVideoClick"
        />

        <!-- Custom controls -->
        <div
          v-show="!loading && !errorMsg"
          class="absolute inset-x-0 bottom-0 z-30 bg-gradient-to-t from-black/80 via-black/40 to-transparent px-4 sm:px-6 pb-[max(16px,env(safe-area-inset-bottom))] sm:pb-5 pt-16 transition-opacity duration-300"
          :class="{ 'opacity-0 pointer-events-none': controlsHidden }"
          @mousemove="showControls"
          @touchstart="showControls"
        >
          <!-- Progress bar with live download-state map, drag scrub and hover preview -->
          <PlayerProgressBar
            :duration="duration"
            :current-time="currentTime"
            :segments="streamSource === 'ostore' ? [] : (status?.piece_segments ?? [])"
            :buffered="bufferedRanges"
            @seek="onSeek"
            @scrubbing="onScrubbing"
            @scrub-preview="onScrubPreview"
          />

          <!-- Controls row -->
          <div class="flex items-center justify-between mt-2.5 -mx-2">
            <div class="flex items-center gap-1">
              <button
                class="w-11 h-11 rounded-full text-white flex items-center justify-center transition-all duration-200 ease-spring hover:bg-white/[0.14] hover:scale-[1.06] active:scale-[0.90]"
                :aria-label="isPlaying ? 'Pause' : 'Play'"
                @click="togglePlay"
              >
                <svg v-if="!isPlaying" width="22" height="22" viewBox="0 0 24 24" fill="currentColor">
                  <path d="M7 4.5v15l12.5-7.5z"/>
                </svg>
                <svg v-else width="22" height="22" viewBox="0 0 24 24" fill="currentColor">
                  <rect x="6" y="4.5" width="4" height="15" rx="1"/>
                  <rect x="14" y="4.5" width="4" height="15" rx="1"/>
                </svg>
              </button>

              <button
                class="w-11 h-11 rounded-full text-white flex items-center justify-center transition-all duration-200 ease-spring hover:bg-white/[0.14] hover:scale-[1.06] active:scale-[0.90]"
                :aria-label="isMuted ? 'Unmute' : 'Mute'"
                @click="toggleMute"
              >
                <svg v-if="isMuted" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>
                  <line x1="23" y1="9" x2="17" y2="15"/>
                  <line x1="17" y1="9" x2="23" y2="15"/>
                </svg>
                <svg v-else width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>
                  <path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>
                  <path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>
                </svg>
              </button>

              <span class="ml-1.5 text-[13px] font-medium text-white/90 tabular-nums">
                {{ formatTime(currentTime) }}<span class="text-white/45"> / {{ formatTime(duration) }}</span>
              </span>
            </div>

            <div class="flex items-center gap-1.5">
              <!-- Live cache & network pill fused with the player controls (compact on mobile) -->
              <div
                v-if="liveCacheBadge"
                class="flex items-center gap-1.5 rounded-full bg-white/[0.08] backdrop-blur-md px-2 sm:px-2.5 py-1 text-[11px] font-medium text-white/75 tabular-nums select-none max-w-[140px] sm:max-w-none truncate"
                :title="cacheRatio || liveCacheBadge.text"
              >
                <span class="w-1.5 h-1.5 rounded-full shrink-0" :class="liveCacheBadge.dot" />
                <span class="hidden sm:inline">{{ liveCacheBadge.text }}</span>
                <span class="sm:hidden truncate">{{ liveCacheBadge.compact }}</span>
              </div>

              <button
                class="w-11 h-11 rounded-full text-white flex items-center justify-center transition hover:bg-white/10 active:scale-[0.9]"
                :aria-label="isFullscreen ? 'Exit full screen' : 'Full screen'"
                @click="toggleFullscreen"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path v-if="isFullscreen" d="M8 3v3a2 2 0 0 1-2 2H3m18 0h-3a2 2 0 0 1-2-2V3M3 16h3a2 2 0 0 1 2 2v3m13-3h-3a2 2 0 0 0-2 2v3"/>
                  <path v-else d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3"/>
                </svg>
              </button>
            </div>
          </div>
        </div>

        <!-- Loading overlay -->
        <div
          v-if="loading"
          class="absolute inset-0 flex flex-col items-center justify-center bg-black z-20 px-6 text-center"
        >
          <span class="spinner w-7 h-7 text-white/70" />
          <p class="mt-6 text-[17px] font-semibold text-white">{{ statusText }}</p>

          <div class="mt-5 w-72 max-w-full">
            <div class="h-1 bg-white/[0.12] rounded-full overflow-hidden">
              <div
                class="h-full bg-white rounded-full transition-[width] duration-700 ease-spring"
                :style="{ width: Math.min(loadingProgress, 100) + '%' }"
              />
            </div>
            <div class="mt-2 flex justify-between text-[12px] text-white/50 tabular-nums">
              <span>
                {{ status?.state?.includes('checking') ? 'Verifying' : 'Downloading' }}
                {{ loadingProgress.toFixed(1) }}%
              </span>
              <span v-if="status?.video_size">{{ (status.video_size / 1024 / 1024 / 1024).toFixed(1) }} GB</span>
            </div>
          </div>

          <p v-if="cacheRatio || detailStatus" class="mt-4 text-[12px] text-white/40 tabular-nums">
            {{ [cacheRatio, detailStatus].filter(Boolean).join(' · ') }}
          </p>
        </div>

        <!-- Error overlay -->
        <div
          v-if="errorMsg"
          class="absolute inset-0 flex flex-col items-center justify-center gap-4 bg-black z-20 px-6 text-center"
        >
          <div class="w-12 h-12 rounded-full bg-white/10 flex items-center justify-center text-white/80">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <circle cx="12" cy="12" r="10"/>
              <line x1="12" y1="8" x2="12" y2="12"/>
              <line x1="12" y1="16" x2="12.01" y2="16"/>
            </svg>
          </div>
          <p class="text-white/90 text-[15px] font-medium max-w-md">{{ errorMsg }}</p>
          <button
            v-if="retryCount < MAX_RETRIES"
            class="btn btn-sm bg-white text-black hover:bg-white/90"
            @click="doRetry"
          >
            Try Again
          </button>
        </div>

        <!-- Browser autoplay-policy muted fallback prompt -->
        <button
          v-if="autoMutedByPolicy && !loading && !errorMsg"
          type="button"
          class="absolute top-[max(64px,calc(env(safe-area-inset-top)+52px))] left-5 z-30 bg-black/70 hover:bg-black/85 backdrop-blur-xl ring-1 ring-white/20 px-3.5 py-1.5 rounded-full text-[12px] font-semibold text-white flex items-center gap-2 transition active:scale-[0.95] shadow-lg"
          aria-label="Tap to unmute"
          @click.stop="unmuteFromPolicy"
        >
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>
            <line x1="23" y1="9" x2="17" y2="15"/>
            <line x1="17" y1="9" x2="23" y2="15"/>
          </svg>
          <span>Tap to unmute</span>
        </button>

        <!-- Buffer status overlay -->
        <div
          v-if="buffering && !loading"
          class="absolute top-[max(64px,calc(env(safe-area-inset-top)+52px))] left-1/2 -translate-x-1/2 z-30 bg-black/65 backdrop-blur-xl ring-1 ring-white/[0.12] px-3.5 py-1.5 rounded-full text-[12px] font-medium text-white/90 tabular-nums flex items-center gap-2 whitespace-nowrap max-w-[90%] truncate shadow-lg"
        >
          <span class="spinner w-3 h-3 text-white/85 shrink-0" />
          <span>{{ bufferingText }}</span>
        </div>

        <!-- Gesture hint -->
        <div
          v-if="showGestureHint"
          class="absolute inset-0 flex items-center justify-center z-40 pointer-events-none"
        >
          <div class="bg-black/55 backdrop-blur-md text-white px-5 py-2.5 rounded-full text-[15px] font-semibold tabular-nums animate-fade-out">
            {{ gestureHintText }}
          </div>
        </div>
      </div>
    </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import { nextTick } from 'vue'
import { logInfo, logError } from '~/composables/useLogger'
import {
  createInitialPlayerState,
  selectIsBuffering,
  selectIsPlaying,
  transitionPlayer,
  type PlayerEffect,
  type PlayerEvent,
  type PlayerMachineState,
} from '~/utils/playerMachine'

const isOpen = defineModel<boolean>('open', { default: false })
const props = defineProps<{ hash?: string; code?: string; starCode?: string; liked?: boolean }>()
const emit = defineEmits<{ liked: [value: boolean] }>()

const { track } = useTrack()
const { likeTitle } = useApi()
const { add: addLog } = useEventLog()

const localLiked = ref(!!props.liked)
const liking = ref(false)
watch(() => [props.code, props.liked] as const, ([, liked]) => {
  localLiked.value = !!liked
})

async function toggleModalLike() {
  if (!props.code || liking.value) return
  liking.value = true
  const prev = localLiked.value
  const next = !prev
  localLiked.value = next
  emit('liked', next)
  try {
    await likeTitle(props.code, next)
    track(next ? 'like' : 'unlike', { code: props.code, star_code: props.starCode, source: 'player' })
    addLog({ kind: 'action', title: `${next ? 'Liked' : 'Unliked'} ${props.code}`, detail: 'Player', state: 'success' })
  } catch (e: any) {
    localLiked.value = prev
    emit('liked', prev)
    const msg = String(e?.data?.detail ?? e?.message ?? e)
    logError('like', `VideoModal toggleLike ${props.code} (${next}) failed: ${msg}`)
    addLog({ kind: 'action', title: `Like failed: ${props.code}`, detail: msg, state: 'error' })
  } finally {
    liking.value = false
  }
}

const videoRef = ref<HTMLVideoElement>()
const containerRef = ref<HTMLDivElement>()
const { status, streamSource, loading, error, canplayFired, startPolling, stopPolling, waitForHeadReady, cancelWaitForHeadReady, reportSeek, reportProgress, reportPause, reportResume, formatSpeed } = useVideoPlayer()

const machine = ref<PlayerMachineState>(createInitialPlayerState())
const isPlaying = computed(() => selectIsPlaying(machine.value))
const buffering = computed(() => selectIsBuffering(machine.value))
const retryingMsg = computed(() => machine.value.retryingMsg)
const errorMsg = computed(() => machine.value.errorMsg)
const retryCount = computed(() => machine.value.retryCount)
const autoMutedByPolicy = computed(() => machine.value.autoMutedByPolicy)

const isFullscreen = ref(false)
const isMuted = ref(false)
const MAX_RETRIES = 3
let pauseDownloadTimer: ReturnType<typeof setTimeout> | null = null
const PAUSE_GRACE_MS = 30000

const currentTime = ref(0)
const duration = ref(0)
let playAttemptInFlight = false
const controlsHidden = ref(false)
let controlsHideTimer: ReturnType<typeof setTimeout> | null = null
const activeTimers = new Set<ReturnType<typeof setTimeout>>()

function dispatchPlayer(event: PlayerEvent): PlayerEffect {
  const { state, effect } = transitionPlayer(machine.value, event)
  machine.value = state
  if (effect.type === 'ATTEMPT_PLAY') {
    void executePlayAttempt(effect.mutedFallback, effect.reason)
  } else if (effect.type === 'SCHEDULE_RETRY') {
    const src = videoRef.value?.getAttribute('src') || streamUrl.value
    safeSetTimeout(() => {
      if (videoRef.value && isOpen.value) {
        videoRef.value.src = src
        videoRef.value.load()
      }
    }, 1000)
  }
  return effect
}

function primeFromUserGesture() {
  const v = videoRef.value
  if (!v || v.getAttribute('src')) return
  // Unlock WebKit/Blink per-element autoplay restrictions synchronously inside
  // the user's tap/submit gesture so playback still auto-starts with sound even
  // when waitForHeadReady takes 10-60s.
  try {
    v.muted = isMuted.value
    v.load()
    const p = v.play()
    if (p && typeof p.then === 'function') {
      p.then(() => {
        if (!v.getAttribute('src')) v.pause()
      }).catch(() => {})
    }
  } catch {
    // ignore synchronous media exceptions on empty src
  }
}

defineExpose({ primeFromUserGesture })

watch(isOpen, (open) => {
  if (typeof document !== 'undefined') {
    document.documentElement.style.overflow = open ? 'hidden' : ''
    document.body.style.overflow = open ? 'hidden' : ''
  }
  if (open) primeFromUserGesture()
}, { flush: 'sync' })

function safeSetTimeout(fn: () => void, delay: number) {
  const id = setTimeout(() => {
    activeTimers.delete(id)
    fn()
  }, delay)
  activeTimers.add(id)
  return id
}

function clearAllTimers() {
  activeTimers.forEach(id => clearTimeout(id))
  activeTimers.clear()
}

const wasPlayingBeforeSeek = ref(false)
const seekingTarget = ref<number | null>(null)
const bufferVersion = ref(0)
let lastReportedSeekAt = 0
let lastReportedSeekSec = -1
let scrubPrewarmTimer: ReturnType<typeof setTimeout> | null = null

interface BufferedRange { start: number; width: number }
const bufferedRanges = computed<BufferedRange[]>(() => {
  // Touch reactive tick so DOM video.buffered updates trigger recomputation.
  void bufferVersion.value
  const v = videoRef.value
  if (!v || !v.buffered || !duration.value || duration.value === Infinity) return []
  const ranges: BufferedRange[] = []
  for (let i = 0; i < v.buffered.length; i++) {
    const start = (v.buffered.start(i) / duration.value) * 100
    const end = (v.buffered.end(i) / duration.value) * 100
    ranges.push({ start, width: end - start })
  }
  return ranges
})

function onVideoProgress() {
  bufferVersion.value++
}

function sendSeekNow(t: number) {
  const hash = props.hash
  const dur = duration.value
  if (!hash || !dur || !isFinite(dur)) return
  const now = Date.now()
  if (Math.abs(t - lastReportedSeekSec) < 1.0 && now - lastReportedSeekAt < 400) return
  lastReportedSeekSec = t
  lastReportedSeekAt = now
  reportSeek(hash, t, dur)
}

function formatTime(sec: number): string {
  if (!sec || !isFinite(sec)) return '0:00'
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  const s = Math.floor(sec % 60)
  if (h > 0) return `${h}:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`
  return `${m}:${s.toString().padStart(2, '0')}`
}

function showControls() {
  controlsHidden.value = false
  if (controlsHideTimer) clearTimeout(controlsHideTimer)
  controlsHideTimer = safeSetTimeout(() => {
    if (isPlaying.value && !buffering.value) controlsHidden.value = true
  }, 3000)
}

function onSeek(t: number) {
  const v = videoRef.value
  if (!v) return
  if (scrubPrewarmTimer) {
    clearTimeout(scrubPrewarmTimer)
    scrubPrewarmTimer = null
  }
  seekingTarget.value = t
  sendSeekNow(t)
  v.currentTime = t
  currentTime.value = t
  showControls()
}

function onScrubPreview(t: number) {
  // Debounced prewarm while dragging so librqbit starts pulling the target offset early.
  if (scrubPrewarmTimer) clearTimeout(scrubPrewarmTimer)
  scrubPrewarmTimer = safeSetTimeout(() => {
    scrubPrewarmTimer = null
    sendSeekNow(t)
  }, 220)
}

function onScrubbing(active: boolean) {
  // Keep controls visible while the user drags the progress bar.
  if (active) {
    controlsHidden.value = false
    if (controlsHideTimer) clearTimeout(controlsHideTimer)
  } else {
    showControls()
  }
}

const PROGRESS_KEY = 'xstream_video_progress'
const PROGRESS_SAVE_INTERVAL_MS = 5000
const PROGRESS_REPORT_INTERVAL_MS = 10000
let lastProgressSave = 0
let lastProgressReport = 0

interface ProgressRecord {
  currentTime: number
  duration: number
  updatedAt: number
}

function loadProgressMap(): Record<string, ProgressRecord> {
  try {
    const raw = localStorage.getItem(PROGRESS_KEY)
    return raw ? JSON.parse(raw) : {}
  } catch {
    return {}
  }
}

function saveProgressMap(map: Record<string, ProgressRecord>) {
  try {
    localStorage.setItem(PROGRESS_KEY, JSON.stringify(map))
  } catch {
    // ignore
  }
}

function saveProgress() {
  const v = videoRef.value
  const hash = props.hash
  if (!v || !hash || !v.duration || v.duration === Infinity) return
  if (v.currentTime < 3) return
  if (v.currentTime / v.duration > 0.95) return

  const map = loadProgressMap()
  map[hash] = {
    currentTime: v.currentTime,
    duration: v.duration,
    updatedAt: Date.now(),
  }
  saveProgressMap(map)
}

function restoreProgress() {
  const v = videoRef.value
  const hash = props.hash
  if (!v || !hash) return
  const map = loadProgressMap()
  const rec = map[hash]
  if (!rec || !rec.duration) return
  if (rec.currentTime / rec.duration > 0.95) {
    delete map[hash]
    saveProgressMap(map)
    return
  }
  if (v.duration && Math.abs(v.duration - rec.duration) / rec.duration > 0.1) return

  sendSeekNow(rec.currentTime)
  v.currentTime = rec.currentTime
  logInfo('player', `restored progress ${rec.currentTime.toFixed(1)}s / ${rec.duration.toFixed(1)}s`)
}

function clearProgress() {
  const hash = props.hash
  if (!hash) return
  const map = loadProgressMap()
  if (map[hash]) {
    delete map[hash]
    saveProgressMap(map)
  }
}

function cleanupOldProgress() {
  const map = loadProgressMap()
  const cutoff = Date.now() - 30 * 24 * 60 * 60 * 1000
  let changed = false
  for (const key of Object.keys(map)) {
    if (map[key].updatedAt < cutoff) {
      delete map[key]
      changed = true
    }
  }
  if (changed) saveProgressMap(map)
}

const touchStartX = ref(0)
const touchStartY = ref(0)
const touchStartTime = ref(0)
const showGestureHint = ref(false)
const gestureHintText = ref('')

const streamUrl = computed(() => props.hash ? `/stream/${props.hash}` : '')

const cacheRatio = computed(() => {
  if (!status.value) return ''
  const s = status.value
  if (!s.video_size) return ''
  const pct = (s.local_size / s.video_size * 100).toFixed(1)
  const mb = (s.local_size / 1024 / 1024).toFixed(0)
  const gb = (s.video_size / 1024 / 1024 / 1024).toFixed(1)
  return `Cached ${mb}MB / ${gb}GB (${pct}%)`
})

const loadingProgress = computed(() => {
  const s = status.value
  if (!s) return 0
  // During hash verification, verified-ratio stays 0 — show real check progress.
  if (s.state?.includes('checking')) return s.check_progress || 0
  return s.progress || 0
})

const detailStatus = computed(() => {
  if (!status.value) return ''
  const s = status.value
  const parts: string[] = []
  if (s.peers > 0) parts.push(`${s.peers} peers`)
  if (s.download_rate > 0) parts.push(formatSpeed(s.download_rate))
  if (s.verified_pieces > 0) parts.push(`Verified ${s.verified_pieces} pcs`)
  if (!s.ready || !s.head_ready) {
    const eta = s.download_rate > 0 && s.video_size > s.local_size
      ? formatEta((s.video_size - s.local_size) / s.download_rate)
      : ''
    if (eta) parts.push(`ETA ${eta}`)
  }
  return parts.join(' | ')
})

function formatEta(seconds: number): string {
  if (seconds < 60) return `${Math.ceil(seconds)}s`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${Math.ceil(seconds % 60)}s`
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`
}

const statusText = computed(() => {
  if (!status.value) return 'Connecting...'
  const s = status.value

  const stateMap: Record<string, string> = {
    checking_files: 'Verifying files',
    checking_resume_data: 'Verifying data',
    downloading_metadata: 'Fetching metadata',
    downloading: 'Downloading',
    finished: 'Finished',
    seeding: 'Seeding',
    allocating: 'Allocating',
  }
  const stateText = stateMap[s.state] || s.state || 'Connecting'

  const peers = s.peers > 0 ? `${s.peers} peers` : ''
  const speed = formatSpeed(s.download_rate)
  const verified = s.verified_pieces ? `${s.verified_pieces} pcs` : ''

  if (!s.ready) {
    const parts = [stateText]
    if (s.state.includes('checking')) {
      parts.push(`${(s.check_progress || 0).toFixed(0)}%`)
    } else {
      if (peers) parts.push(peers)
      if (s.download_rate > 0) parts.push(speed)
    }
    if (verified && s.state.includes('checking')) parts.push(`Verified ${verified}`)
    return parts.join(' | ')
  }

  if (!s.head_ready) {
    const parts = ['Buffering']
    if (peers) parts.push(peers)
    parts.push(speed)
    const eta = s.download_rate > 0 && s.video_size > s.local_size
      ? formatEta((s.video_size - s.local_size) / s.download_rate)
      : ''
    if (eta) parts.push(`ETA ${eta}`)
    return parts.join(' | ')
  }

  if (s.download_rate > 0) {
    const parts = ['Playing']
    if (peers) parts.push(peers)
    parts.push(speed)
    return parts.join(' | ')
  }

  if (s.progress < 99.9 && (s.state === 'finished' || s.state === 'seeding')) {
    const vp = s.verified_pieces
    const parts = [`Progress ${s.progress.toFixed(1)}%`]
    if (vp) parts.push(`${vp} pcs verified`)
    return parts.join(' | ')
  }

  return 'Ready | Waiting for data'
})

const liveCacheBadge = computed<{ dot: string; text: string; compact: string } | null>(() => {
  if (streamSource.value === 'ostore') {
    return { dot: 'bg-sky-400', text: 'L3 Cloud · Ready', compact: 'L3' }
  }
  const s = status.value
  if (!s || !s.video_size) return null
  if (s.state === 'finished' || s.progress >= 99.9) {
    return { dot: 'bg-emerald-400', text: 'L1 Cached 100%', compact: 'L1 100%' }
  }
  const pct = `${s.progress.toFixed(1)}%`
  const parts = [`L1 · ${pct}`]
  if (s.download_rate > 0) parts.push(formatSpeed(s.download_rate))
  if (s.peers > 0) parts.push(`${s.peers}P`)
  const compactParts = [`L1 ${Math.floor(s.progress)}%`]
  if (s.download_rate > 0) compactParts.push(formatSpeed(s.download_rate).replace(' /s', ''))
  const dot = s.download_rate > 0
    ? 'bg-amber-400 animate-pulse'
    : s.peers > 0
      ? 'bg-white/60'
      : 'bg-white/30'
  return { dot, text: parts.join(' · '), compact: compactParts.join(' · ') }
})

const bufferingText = computed(() => {
  if (retryingMsg.value) return retryingMsg.value
  const prefix = seekingTarget.value !== null
    ? `Seeking ${formatTime(seekingTarget.value)}`
    : 'Buffering'
  if (streamSource.value === 'ostore') {
    return `${prefix} · L3 Cloud`
  }
  const s = status.value
  if (!s) return `${prefix}...`
  const parts = [prefix]
  if (s.download_rate > 0) {
    parts.push(formatSpeed(s.download_rate))
  } else if (s.peers === 0 && s.progress < 99.9) {
    parts.push('Waiting for peers')
  }
  if (s.peers > 0) parts.push(`${s.peers} peers`)
  if (s.video_size > 0 && s.progress < 99.9) {
    parts.push(`${s.progress.toFixed(1)}%`)
  }
  return parts.join(' · ')
})

async function executePlayAttempt(mutedFallback: boolean, reason: string) {
  const v = videoRef.value
  if (!v || !isOpen.value || loading.value || !!errorMsg.value) return
  if (!machine.value.wantPlaying || !v.getAttribute('src')) return
  if (mutedFallback && !v.muted) {
    v.muted = true
    isMuted.value = true
  }
  if (!v.paused) {
    dispatchPlayer({ type: 'PLAY_OK' })
    return
  }
  if (playAttemptInFlight) return
  playAttemptInFlight = true
  try {
    await v.play()
    dispatchPlayer({ type: 'PLAY_OK' })
    if (props.hash && v.duration && isFinite(v.duration)) {
      reportResume(props.hash, v.currentTime, v.duration)
    }
    logInfo('player', `autoplay ok (${reason})`)
  } catch (err: any) {
    const name = err?.name || ''
    if (name === 'AbortError') {
      dispatchPlayer({ type: 'PLAY_ABORTED' })
      logInfo('player', `autoplay interrupted (${reason}), retrying when ready`)
    } else if (name === 'NotAllowedError') {
      logInfo('player', `autoplay blocked (${reason}), muted=${v.muted}`)
      playAttemptInFlight = false
      dispatchPlayer({ type: 'PLAY_NOT_ALLOWED', alreadyMuted: v.muted })
      return
    } else {
      logError('player', `autoplay rejected (${reason}): ${name || err?.message || err}`)
    }
  } finally {
    playAttemptInFlight = false
  }
}

function unmuteFromPolicy() {
  const v = videoRef.value
  dispatchPlayer({ type: 'UNMUTE' })
  isMuted.value = false
  if (v) {
    v.muted = false
    if (v.paused && machine.value.wantPlaying) {
      void executePlayAttempt(false, 'unmute-tap')
    }
  }
}

async function openPlayback(hash: string) {
  canplayFired.value = false
  seekingTarget.value = null
  dispatchPlayer({ type: 'OPEN', hash })
  logInfo('player', `open video hash=${hash.slice(0, 12)}`)

  // Subscribe to SSE + fetch initial status BEFORE waitForHeadReady so the
  // loading overlay shows live peers, speed, and cached MB from the first second.
  startPolling(hash)

  const openStart = Date.now()
  const ready = await waitForHeadReady(hash)
  if (!isOpen.value || props.hash !== hash) return
  if (streamSource.value === 'ostore') {
    stopPolling()
  }
  if (!ready) {
    const msg = error.value || 'Load failed'
    dispatchPlayer({ type: 'HEAD_TIMEOUT', message: msg })
    logError('player', `load failed hash=${hash.slice(0, 12)}: ${msg}`)
    track('play_timeout', {
      code: props.code, star_code: props.starCode,
      meta: {
        hash, error: msg,
        peers: status.value?.peers ?? 0,
        state: status.value?.state ?? '',
        waited_sec: Math.round((Date.now() - openStart) / 1000),
      },
    })
    return
  }

  dispatchPlayer({ type: 'HEAD_READY' })
  track('play_ready', {
    code: props.code, star_code: props.starCode,
    meta: { hash, elapsed_ms: Date.now() - openStart },
  })

  await nextTick()
  const v = videoRef.value
  if (v) {
    v.muted = isMuted.value
    v.src = streamUrl.value
    v.load()
    logInfo('player', `src set hash=${hash.slice(0, 12)} readyState=${v.readyState} networkState=${v.networkState}`)
    if (v.readyState >= 3) {
      dispatchPlayer({ type: 'CANPLAY', mediaPaused: v.paused })
    }
    safeSetTimeout(() => {
      if (isOpen.value && props.hash === hash && machine.value.wantPlaying && v.paused && v.readyState >= 2) {
        void executePlayAttempt(false, 'loadeddata-fallback')
      }
    }, 500)
  } else {
    logError('player', `videoRef missing after nextTick hash=${hash.slice(0, 12)}`)
  }
}

watch([() => props.hash, isOpen], async ([hash, open]) => {
  if (!hash || !open) return
  if (videoRef.value?.getAttribute('src')?.includes(hash)) return
  await openPlayback(hash)
})

watch(isOpen, (open) => {
  if (!open) {
    // Engagement metric: how much of the video was actually watched.
    if (duration.value > 0 && currentTime.value > 0) {
      track('play_watch', {
        code: props.code, star_code: props.starCode,
        meta: {
          hash: props.hash,
          watched_sec: Math.round(currentTime.value),
          duration_sec: Math.round(duration.value),
          percent: Math.min(100, Math.round((currentTime.value / duration.value) * 100)),
        },
      })
    }
    saveProgress()
    const wasAutoMuted = autoMutedByPolicy.value
    dispatchPlayer({ type: 'CLOSE' })
    if (wasAutoMuted) {
      isMuted.value = false
      if (videoRef.value) videoRef.value.muted = false
    }
    cancelWaitForHeadReady()
    stopPolling()
    clearAllTimers()
    controlsHidden.value = false
    if (props.hash) {
      reportPause(props.hash)
    }
    if (videoRef.value) {
      videoRef.value.pause()
      videoRef.value.removeAttribute('src')
      videoRef.value.load()
    }
    if (isFullscreen.value) {
      exitFullscreen()
    }
    if (pauseDownloadTimer) {
      clearTimeout(pauseDownloadTimer)
      pauseDownloadTimer = null
    }
    showGestureHint.value = false
    currentTime.value = 0
    duration.value = 0
  }
})

function close() {
  logInfo('player', 'close video')
  isOpen.value = false
}

function doRetry() {
  if (props.hash) openPlayback(props.hash)
}

function onLoadedMetadata() {
  const v = videoRef.value
  if (!isOpen.value || !v?.getAttribute('src')) return
  duration.value = v.duration || 0
  cleanupOldProgress()
  restoreProgress()
}

function onPlay() {
  const v = videoRef.value
  if (!isOpen.value || loading.value || !v?.getAttribute('src')) return
  dispatchPlayer({ type: 'PLAY_EVENT', mediaPaused: v.paused, mediaEnded: v.ended })
  if (pauseDownloadTimer) {
    clearTimeout(pauseDownloadTimer)
    pauseDownloadTimer = null
  }
}

function onCanplay() {
  const v = videoRef.value
  if (!isOpen.value || !v?.getAttribute('src')) return
  canplayFired.value = true
  seekingTarget.value = null
  bufferVersion.value++
  logInfo('player', 'canplay', {
    currentTime: v.currentTime ?? 0,
    bufferedRanges: v.buffered?.length ?? 0,
  })
  dispatchPlayer({ type: 'CANPLAY', mediaPaused: v.paused })
}

function onCanplayThrough() {
  const v = videoRef.value
  if (!isOpen.value || !v?.getAttribute('src')) return
  bufferVersion.value++
  dispatchPlayer({ type: 'CANPLAY', mediaPaused: v.paused })
}

function onTimeUpdate() {
  const v = videoRef.value
  if (!v || !isOpen.value || !v.getAttribute('src')) return
  currentTime.value = v.currentTime
  duration.value = v.duration || 0
  dispatchPlayer({
    type: 'TIMEUPDATE',
    mediaPaused: v.paused,
    mediaEnded: v.ended,
    seeking: v.seeking,
    readyState: v.readyState,
  })
  const now = Date.now()
  if (now - lastProgressSave > PROGRESS_SAVE_INTERVAL_MS) {
    saveProgress()
    lastProgressSave = now
  }
  if (now - lastProgressReport > PROGRESS_REPORT_INTERVAL_MS) {
    if (v.duration && isFinite(v.duration)) {
      reportProgress(props.hash || '', v.currentTime, v.duration)
    }
    lastProgressReport = now
  }
}

function onEnded() {
  dispatchPlayer({ type: 'ENDED' })
  logInfo('player', 'ended')
  clearProgress()
}

function onWaiting() {
  const v = videoRef.value
  if (!isOpen.value || !v?.getAttribute('src')) return
  dispatchPlayer({ type: 'WAITING', mediaPaused: v.paused, mediaEnded: v.ended })
  logInfo('player', 'waiting', {
    currentTime: v.currentTime ?? 0,
    readyState: v.readyState ?? -1,
  })
}

function onPlaying() {
  const v = videoRef.value
  if (!isOpen.value || !v?.getAttribute('src')) return
  seekingTarget.value = null
  bufferVersion.value++
  dispatchPlayer({ type: 'PLAYING' })
  if (pauseDownloadTimer) {
    clearTimeout(pauseDownloadTimer)
    pauseDownloadTimer = null
  }
  logInfo('player', 'playing')
  if (props.hash && v.duration && isFinite(v.duration)) {
    reportResume(props.hash, v.currentTime, v.duration)
  }
}

function onSeeking() {
  const v = videoRef.value
  if (!isOpen.value || !v?.getAttribute('src')) return
  if (pauseDownloadTimer) {
    clearTimeout(pauseDownloadTimer)
    pauseDownloadTimer = null
  }
  wasPlayingBeforeSeek.value = machine.value.wantPlaying || !v.paused
  dispatchPlayer({ type: 'SEEKING', mediaPaused: v.paused })
  if (isFinite(v.currentTime)) {
    seekingTarget.value = v.currentTime
    sendSeekNow(v.currentTime)
  }
  logInfo('player', 'seeking', {
    currentTime: v.currentTime ?? 0,
    duration: v.duration ?? 0,
    wasPlaying: wasPlayingBeforeSeek.value,
  })
}

function onSeeked() {
  const v = videoRef.value
  if (!isOpen.value || !v?.getAttribute('src')) return
  seekingTarget.value = null
  bufferVersion.value++
  currentTime.value = v.currentTime
  duration.value = v.duration || 0
  logInfo('player', 'seeked', {
    currentTime: v.currentTime ?? 0,
    duration: v.duration ?? 0,
    wasPlaying: wasPlayingBeforeSeek.value,
  })
  dispatchPlayer({ type: 'SEEKED', mediaPaused: v.paused, mediaEnded: v.ended })
}

function onPause() {
  const v = videoRef.value
  if (!isOpen.value || loading.value || !v?.getAttribute('src')) return
  dispatchPlayer({ type: 'NATIVE_PAUSE', ended: v.ended, seeking: v.seeking })
  if (v.ended || retryingMsg.value || v.seeking) return
  logInfo('player', 'pause')
  // Grace window: keep buffering ahead for 30s when the user pauses playback
  // (e.g. pausing during a stall to let cache build). Closing the modal still
  // pauses immediately.
  if (pauseDownloadTimer) clearTimeout(pauseDownloadTimer)
  const hash = props.hash
  if (hash) {
    pauseDownloadTimer = safeSetTimeout(() => {
      pauseDownloadTimer = null
      if (!isPlaying.value && isOpen.value && props.hash === hash) {
        reportPause(hash)
      }
    }, PAUSE_GRACE_MS)
  }
}

function onVideoClick() {
  showControls()
}

function onStalled() {
  const v = videoRef.value
  if (!isOpen.value || !v?.getAttribute('src')) return
  dispatchPlayer({
    type: 'STALLED',
    mediaPaused: v.paused,
    mediaEnded: v.ended,
    seeking: v.seeking,
    readyState: v.readyState,
  })
  logInfo('player', 'stalled', {
    currentTime: v.currentTime ?? 0,
    readyState: v.readyState ?? -1,
    networkState: v.networkState ?? -1,
    paused: v.paused,
  })
}

function onAbort() {
  logInfo('player', 'abort')
}

function onError() {
  const v = videoRef.value
  if (!isOpen.value || loading.value || !v?.getAttribute('src')) return
  const code = v.error?.code ?? 0
  const message = v.error?.message ?? 'unknown'
  const networkState = v.networkState ?? -1
  const readyState = v.readyState ?? -1
  const currentSrc = v.currentSrc ?? ''
  const buffered = v.buffered?.length ?? 0
  logError('player', `video error code=${code} msg=${message}`, {
    networkState,
    readyState,
    currentSrc: currentSrc.slice(-60),
    bufferedRanges: buffered,
    canplayFired: canplayFired.value,
    retryCount: retryCount.value,
    hash: props.hash?.slice(0, 12),
  })

  const effect = dispatchPlayer({ type: 'MEDIA_ERROR', code, maxRetries: MAX_RETRIES })
  if (effect.type === 'SCHEDULE_RETRY') {
    logInfo('player', `code=${code} retry ${effect.attempt}/${MAX_RETRIES}`)
    return
  }

  track('play_error', {
    code: props.code, star_code: props.starCode,
    meta: { hash: props.hash, video_error: code, message, retries: retryCount.value },
  })
  stopPolling()
}

function togglePlay() {
  const v = videoRef.value
  if (!v) return
  if (v.paused) {
    dispatchPlayer({ type: 'USER_PLAY' })
  } else {
    dispatchPlayer({ type: 'USER_PAUSE' })
    v.pause()
    logInfo('player', 'toggle pause')
  }
}

function toggleFullscreen() {
  const el = containerRef.value
  if (!el) return
  if (!isFullscreen.value) {
    enterFullscreen(el)
    logInfo('player', 'enter fullscreen')
  } else {
    exitFullscreen()
    logInfo('player', 'exit fullscreen')
  }
}

function toggleMute() {
  const v = videoRef.value
  if (!v) return
  dispatchPlayer({ type: 'UNMUTE' })
  v.muted = !v.muted
  isMuted.value = v.muted
  logInfo('player', `toggleMute muted=${v.muted}`)
}

function tryContainerFullscreen(el: HTMLElement): boolean {
  const methods = [
    el.requestFullscreen,
    (el as any).webkitRequestFullscreen,
    (el as any).msRequestFullscreen,
  ]
  for (const m of methods) {
    if (m) {
      m.call(el)
        .then(() => { isFullscreen.value = true })
        .catch((err: any) => {
          logError('player', `container fullscreen failed: ${err?.message || err}`)
          tryVideoFullscreen()
        })
      return true
    }
  }
  return false
}

function tryVideoFullscreen(): boolean {
  const v = videoRef.value as any
  if (!v) return false
  const methods = [
    v.requestFullscreen,
    v.webkitRequestFullscreen,
    v.webkitEnterFullScreen,
    v.msRequestFullscreen,
  ]
  for (const m of methods) {
    if (m) {
      m.call(v)
        .then(() => { isFullscreen.value = true })
        .catch((err: any) => {
          logError('player', `video fullscreen failed: ${err?.message || err}`)
        })
      return true
    }
  }
  return false
}

function enterFullscreen(el: HTMLElement) {
  if (!tryContainerFullscreen(el)) {
    tryVideoFullscreen()
  }
}

function exitFullscreen() {
  const doc = document as any
  const methods = [
    document.exitFullscreen,
    doc.webkitExitFullscreen,
    doc.webkitCancelFullScreen,
    doc.msExitFullscreen,
  ]
  for (const m of methods) {
    if (m) {
      m.call(document)
        .then(() => { isFullscreen.value = false })
        .catch((err: any) => {
          logError('player', `exit fullscreen failed: ${err?.message || err}`)
        })
      return
    }
  }
}

onMounted(() => {
  const handler = () => {
    isFullscreen.value = !!(document.fullscreenElement || (document as any).webkitFullscreenElement)
  }
  document.addEventListener('fullscreenchange', handler)
  document.addEventListener('webkitfullscreenchange', handler)

  // iPhone uses video-element fullscreen, not the Fullscreen API.
  const v = videoRef.value as any
  const onWebkitEnter = () => { isFullscreen.value = true }
  const onWebkitExit = () => { isFullscreen.value = false }
  if (v) {
    v.addEventListener('webkitbeginfullscreen', onWebkitEnter)
    v.addEventListener('webkitendfullscreen', onWebkitExit)
  }

  onUnmounted(() => {
    if (typeof document !== 'undefined') {
      document.documentElement.style.overflow = ''
      document.body.style.overflow = ''
    }
    cancelWaitForHeadReady()
    document.removeEventListener('fullscreenchange', handler)
    document.removeEventListener('webkitfullscreenchange', handler)
    if (v) {
      v.removeEventListener('webkitbeginfullscreen', onWebkitEnter)
      v.removeEventListener('webkitendfullscreen', onWebkitExit)
    }
    clearAllTimers()
  })
})

function onTouchStart(e: TouchEvent) {
  const t = e.touches[0]
  touchStartX.value = t.clientX
  touchStartY.value = t.clientY
  touchStartTime.value = Date.now()
}

function onTouchMove(e: TouchEvent) {
  if (!isOpen.value) return
  e.preventDefault()
}

function onDblClick(e: MouseEvent) {
  const v = videoRef.value
  if (!v) return
  const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
  const x = e.clientX - rect.left
  const width = rect.width

  if (x < width / 3) {
    const prev = v.currentTime
    v.currentTime = Math.max(0, v.currentTime - 10)
    logInfo('player', `dblclick left seek ${prev.toFixed(1)} -> ${v.currentTime.toFixed(1)}`)
    showHint('Rewind 10s')
  } else if (x > width * 2 / 3) {
    const prev = v.currentTime
    v.currentTime = Math.min(v.duration || Infinity, v.currentTime + 10)
    logInfo('player', `dblclick right seek ${prev.toFixed(1)} -> ${v.currentTime.toFixed(1)}`)
    showHint('Forward 10s')
  } else {
    togglePlay()
  }
}

function onTouchEnd(e: TouchEvent) {
  const t = e.changedTouches[0]
  const dx = t.clientX - touchStartX.value
  const dy = t.clientY - touchStartY.value
  const dt = Date.now() - touchStartTime.value
  const v = videoRef.value
  if (!v) return

  if (Math.abs(dx) < 10 && Math.abs(dy) < 10 && dt < 300) {
    togglePlay()
    return
  }

  if (Math.abs(dx) > Math.abs(dy) && Math.abs(dx) > 40) {
    const SWIPE_PX_PER_SECOND = 3
    const seekSeconds = Math.round(dx * SWIPE_PX_PER_SECOND)
    const prev = v.currentTime
    v.currentTime = Math.max(0, Math.min(v.duration || Infinity, v.currentTime + seekSeconds))
    const absSec = Math.abs(seekSeconds)
    let hint = ''
    if (absSec >= 60) {
      hint = `${seekSeconds > 0 ? 'Forward' : 'Rewind'} ${Math.floor(absSec / 60)}m ${absSec % 60}s`
    } else {
      hint = `${seekSeconds > 0 ? 'Forward' : 'Rewind'} ${absSec}s`
    }
    logInfo('player', `swipe seek ${seekSeconds > 0 ? '+' : ''}${seekSeconds}s ${prev.toFixed(1)} -> ${v.currentTime.toFixed(1)}`)
    showHint(hint)
    return
  }

  if (Math.abs(dy) > 60) {
    if (touchStartX.value > window.innerWidth / 2) {
      const delta = dy < 0 ? 0.05 : -0.05
      const prev = v.volume
      v.volume = Math.max(0, Math.min(1, v.volume + delta))
      logInfo('player', `swipe volume ${prev.toFixed(2)} -> ${v.volume.toFixed(2)}`)
      showHint(`Volume ${Math.round(v.volume * 100)}%`)
    } else {
      showHint(dy < 0 ? 'Brightness ↑ (not supported)' : 'Brightness ↓ (not supported)')
    }
  }
}

function showHint(text: string) {
  gestureHintText.value = text
  showGestureHint.value = true
  safeSetTimeout(() => { showGestureHint.value = false }, 800)
}

onMounted(() => {
  const handler = (e: KeyboardEvent) => {
    if (!isOpen.value) return
    if (e.key === 'Escape') {
      e.preventDefault()
      logInfo('player', 'key Escape')
      close()
      return
    }
    const v = videoRef.value
    if (!v) return

    if (e.key === 'ArrowLeft') {
      e.preventDefault()
      const delta = e.shiftKey ? 5 : 10
      const prev = v.currentTime
      v.currentTime = Math.max(0, v.currentTime - delta)
      logInfo('player', `key ArrowLeft${e.shiftKey ? '+Shift' : ''} seek ${prev.toFixed(1)} -> ${v.currentTime.toFixed(1)}`)
    } else if (e.key === 'ArrowRight') {
      e.preventDefault()
      const delta = e.shiftKey ? 5 : 10
      const prev = v.currentTime
      v.currentTime = Math.min(v.duration || Infinity, v.currentTime + delta)
      logInfo('player', `key ArrowRight${e.shiftKey ? '+Shift' : ''} seek ${prev.toFixed(1)} -> ${v.currentTime.toFixed(1)}`)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      const prev = v.volume
      v.volume = Math.min(1, v.volume + 0.1)
      logInfo('player', `key ArrowUp volume ${prev.toFixed(2)} -> ${v.volume.toFixed(2)}`)
    } else if (e.key === 'ArrowDown') {
      e.preventDefault()
      const prev = v.volume
      v.volume = Math.max(0, v.volume - 0.1)
      logInfo('player', `key ArrowDown volume ${prev.toFixed(2)} -> ${v.volume.toFixed(2)}`)
    } else if (e.key === ' ') {
      e.preventDefault()
      togglePlay()
    } else if (e.key === 'f' || e.key === 'F') {
      e.preventDefault()
      logInfo('player', 'key F fullscreen')
      toggleFullscreen()
    } else if (e.key === 'm' || e.key === 'M') {
      e.preventDefault()
      toggleMute()
    } else if (e.key === 'c' || e.key === 'C') {
      e.preventDefault()
      controlsHidden.value = !controlsHidden.value
      logInfo('player', `key C controlsHidden=${controlsHidden.value}`)
      if (!controlsHidden.value && controlsHideTimer) clearTimeout(controlsHideTimer)
    } else if (e.key >= '0' && e.key <= '9') {
      e.preventDefault()
      const pct = parseInt(e.key) / 10
      if (v.duration && isFinite(v.duration)) {
        const prev = v.currentTime
        v.currentTime = v.duration * pct
        logInfo('player', `key ${e.key} seek ${prev.toFixed(1)} -> ${v.currentTime.toFixed(1)} (${pct * 100}%)`)
      }
    }
  }
  window.addEventListener('keydown', handler)
  onUnmounted(() => window.removeEventListener('keydown', handler))
})
</script>

<style scoped>
.player-enter-active {
  transition: opacity 0.3s ease;
}
.player-enter-active .player-stage {
  transition: transform 0.45s var(--ease-spring), opacity 0.3s var(--ease-spring);
}
.player-leave-active,
.player-leave-active .player-stage {
  transition: opacity 0.2s ease, transform 0.2s ease;
}
.player-enter-from,
.player-leave-to {
  opacity: 0;
}
.player-enter-from .player-stage,
.player-leave-to .player-stage {
  transform: scale(0.96);
}

.animate-fade-out {
  animation: fade-out 0.8s ease-out forwards;
}

@keyframes fade-out {
  0% { opacity: 1; }
  70% { opacity: 1; }
  100% { opacity: 0; }
}
</style>
