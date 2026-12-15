<template>
  <div
    v-if="danmakuEnabled && items.length > 0"
    class="danmaku-layer pointer-events-none absolute inset-x-0 top-3 bottom-10 overflow-hidden z-[14]"
    :class="{ 'is-paused': !active }"
    aria-hidden="true"
  >
    <div
      v-for="(item, idx) in renderedItems"
      :key="`${code}-${item.id}`"
      class="danmaku-bullet"
      :style="bulletStyle(item, idx)"
    >
      <span
        class="danmaku-pill"
        :style="item.color ? { color: item.color } : undefined"
      >{{ item.content }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { TitleComment } from '~/types/api'

const props = defineProps<{
  code: string
  active?: boolean
}>()

const { danmakuEnabled, getComments, loadComments } = useComments()

const items = computed(() => getComments(props.code))
// Cap concurrent DOM nodes to 16 recent comments to keep the compositor lightweight.
const renderedItems = computed(() => items.value.slice(0, 16))

watch(
  () => [props.code, props.active] as const,
  ([code, active]) => {
    if (code && active) {
      void loadComments(code)
    }
  },
  { immediate: true },
)

const LANE_COUNT = 4

function bulletStyle(item: TitleComment, idx: number) {
  const lane = idx % LANE_COUNT
  // Stagger vertical tracks (8%..62%) so bullets stay above bottom controls.
  const topPct = 6 + lane * 18
  // Slightly vary speed by content length + id hash so bullets never stack.
  const hash = (item.id * 37 + idx * 17) % 5
  const durationSec = Math.min(13, Math.max(7.5, 8.2 + item.content.length * 0.09 + hash * 0.45))
  const delaySec = idx === 0 ? 0.15 : (idx * 1.85 + (lane * 0.55)) % (durationSec * 0.85)
  return {
    top: `${topPct}%`,
    animationDuration: `${durationSec.toFixed(2)}s`,
    animationDelay: `${delaySec.toFixed(2)}s`,
  }
}
</script>

<style scoped>
.danmaku-bullet {
  position: absolute;
  left: 100%;
  white-space: nowrap;
  will-change: transform;
  animation-name: danmaku-scroll;
  animation-timing-function: linear;
  animation-iteration-count: infinite;
}

.danmaku-layer.is-paused .danmaku-bullet {
  animation-play-state: paused;
}

.danmaku-pill {
  display: inline-block;
  padding: 3px 11px;
  border-radius: 9999px;
  background: rgba(18, 18, 22, 0.48);
  color: rgba(255, 255, 255, 0.96);
  font-size: 13px;
  font-weight: 500;
  line-height: 1.35;
  letter-spacing: 0.01em;
  text-shadow: 0 1px 3px rgba(0, 0, 0, 0.75);
  box-shadow: 0 2px 10px -2px rgba(0, 0, 0, 0.32);
}

@media (min-width: 640px) {
  .danmaku-pill {
    font-size: 14px;
    padding: 4px 13px;
  }
}

@keyframes danmaku-scroll {
  0% {
    transform: translate3d(0, 0, 0);
  }
  100% {
    transform: translate3d(calc(-100% - 820px), 0, 0);
  }
}

@media (prefers-reduced-motion: reduce) {
  .danmaku-bullet {
    animation-play-state: paused;
  }
}
</style>
