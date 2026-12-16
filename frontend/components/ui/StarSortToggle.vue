<template>
  <span class="inline-flex items-center gap-1 shrink-0" role="radiogroup" aria-label="Sort stars">
    <span class="text-foreground-muted">Sort</span>
    <button
      type="button"
      role="radio"
      class="h-7 px-2.5 rounded-full text-[12px] font-medium transition-all duration-300 ease-spring active:scale-[0.95] active:duration-100"
      :class="model === 'works'
        ? 'bg-foreground text-white shadow-[0_2px_8px_rgba(0,0,0,0.16)] scale-[1.02]'
        : 'text-foreground-muted hover:text-foreground hover:bg-black/[0.05] hover:scale-[1.01]'"
      :aria-checked="model === 'works' ? 'true' : 'false'"
      title="Newest work first (release date, then discovery log)"
      @click="model = 'works'"
    >
      Latest
    </button>
    <button
      type="button"
      role="radio"
      class="h-7 px-2.5 rounded-full text-[12px] font-medium transition-all duration-300 ease-spring active:scale-[0.95] active:duration-100"
      :class="model === 'added'
        ? 'bg-foreground text-white shadow-[0_2px_8px_rgba(0,0,0,0.16)] scale-[1.02]'
        : 'text-foreground-muted hover:text-foreground hover:bg-black/[0.05] hover:scale-[1.01]'"
      :aria-checked="model === 'added' ? 'true' : 'false'"
      title="Recently followed first"
      @click="model = 'added'"
    >
      Added
    </button>
    <button
      type="button"
      role="radio"
      class="h-7 px-2.5 rounded-full text-[12px] font-medium transition-all duration-300 ease-spring active:scale-[0.95] active:duration-100 inline-flex items-center gap-1"
      :class="model === 'liked'
        ? 'bg-accent text-white shadow-[0_2px_10px_rgba(255,55,95,0.28)] scale-[1.02]'
        : 'text-foreground-muted hover:text-foreground hover:bg-black/[0.05] hover:scale-[1.01]'"
      :aria-checked="model === 'liked' ? 'true' : 'false'"
      title="Only your liked titles"
      @click="model = 'liked'"
    >
      <span>Liked</span>
      <span v-if="likedCount && likedCount > 0" class="tabular-nums opacity-80">{{ likedCount }}</span>
    </button>
    <button
      type="button"
      role="radio"
      class="h-7 px-2.5 rounded-full text-[12px] font-medium transition-all duration-300 ease-spring active:scale-[0.95] active:duration-100 inline-flex items-center gap-1"
      :class="model === 'replay'
        ? 'bg-foreground text-white shadow-[0_2px_8px_rgba(0,0,0,0.16)] scale-[1.02]'
        : 'text-foreground-muted hover:text-foreground hover:bg-black/[0.05] hover:scale-[1.01]'"
      :aria-checked="model === 'replay' ? 'true' : 'false'"
      title="Deleted stars — sync latest works and restore"
      @click="model = 'replay'"
    >
      <span>Replay</span>
      <span v-if="replayCount && replayCount > 0" class="tabular-nums opacity-80">{{ replayCount }}</span>
    </button>
  </span>
</template>

<script setup lang="ts">
import type { StarSort } from '~/utils/starSort'

defineProps<{
  likedCount?: number
  replayCount?: number
}>()

const model = defineModel<StarSort>({ required: true })
</script>
