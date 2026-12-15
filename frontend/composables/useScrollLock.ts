import type { Ref } from 'vue'

/**
 * Ref-counted body scroll lock that truly isolates mobile touch scrolling
 * (including iOS Safari rubber-band bleed-through) while a modal/sheet is open.
 */
let lockCount = 0
let savedScrollY = 0

function applyLock() {
  if (typeof window === 'undefined' || typeof document === 'undefined') return
  if (lockCount === 0) {
    savedScrollY = window.scrollY || document.documentElement.scrollTop || 0
    const html = document.documentElement
    const body = document.body
    html.style.overflow = 'hidden'
    html.style.overscrollBehavior = 'none'
    body.style.position = 'fixed'
    body.style.top = `-${savedScrollY}px`
    body.style.left = '0'
    body.style.right = '0'
    body.style.width = '100%'
    body.style.overflow = 'hidden'
    body.style.overscrollBehavior = 'none'
  }
  lockCount++
}

function releaseLock() {
  if (typeof window === 'undefined' || typeof document === 'undefined') return
  if (lockCount <= 0) return
  lockCount--
  if (lockCount === 0) {
    const html = document.documentElement
    const body = document.body
    const prevBehavior = html.style.scrollBehavior
    html.style.scrollBehavior = 'auto'
    html.style.overflow = ''
    html.style.overscrollBehavior = ''
    body.style.position = ''
    body.style.top = ''
    body.style.left = ''
    body.style.right = ''
    body.style.width = ''
    body.style.overflow = ''
    body.style.overscrollBehavior = ''
    window.scrollTo(0, savedScrollY)
    html.style.scrollBehavior = prevBehavior
  }
}

export function useScrollLock(active: Ref<boolean>) {
  let locked = false

  watch(
    active,
    (isOpen) => {
      if (isOpen && !locked) {
        locked = true
        applyLock()
      } else if (!isOpen && locked) {
        locked = false
        releaseLock()
      }
    },
    { immediate: true },
  )

  onUnmounted(() => {
    if (locked) {
      locked = false
      releaseLock()
    }
  })
}
