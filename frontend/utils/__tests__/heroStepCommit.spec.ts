import { describe, expect, it } from 'vitest'
import fc from 'fast-check'
import {
  isNewWheelGesture,
  rubberBandDrag,
  swipeCommitDirection,
  wheelCommitDirection,
} from '../heroStepCommit'

describe('heroStepCommit invariants', () => {
  it('always returns at most a single step (-1, 1, or null)', () => {
    fc.assert(
      fc.property(
        fc.double({ min: -2000, max: 2000, noNaN: true }),
        fc.double({ min: 0, max: 5000, noNaN: true }),
        fc.double({ min: 100, max: 2000, noNaN: true }),
        (dx, dt, width) => {
          const dir = swipeCommitDirection(dx, dt, width)
          expect([-1, 1, null]).toContain(dir)
          if (dir === 1) expect(dx).toBeLessThan(0)
          if (dir === -1) expect(dx).toBeGreaterThan(0)
        },
      ),
    )
  })

  it('rubberBandDrag damps out-of-bounds pulls and stays 1:1 in-bounds', () => {
    fc.assert(
      fc.property(
        fc.double({ min: -1000, max: 1000, noNaN: true }),
        (dx) => {
          expect(rubberBandDrag(dx, false, false)).toBe(dx)
          if (dx > 0) {
            const damped = rubberBandDrag(dx, true, false)
            expect(damped).toBeGreaterThanOrEqual(0)
            expect(damped).toBeLessThan(dx)
          }
          if (dx < 0) {
            const damped = rubberBandDrag(dx, false, true)
            expect(damped).toBeLessThanOrEqual(0)
            expect(damped).toBeGreaterThan(dx)
          }
        },
      ),
    )
  })

  it('wheelCommitDirection commits cleanly past threshold', () => {
    expect(wheelCommitDirection(0)).toBeNull()
    expect(wheelCommitDirection(63)).toBeNull()
    expect(wheelCommitDirection(64)).toBe(1)
    expect(wheelCommitDirection(-64)).toBe(-1)
  })

  it('isNewWheelGesture unlocks on opposite direction or re-acceleration', () => {
    expect(isNewWheelGesture(10, 5, false, 200)).toBe(true)
    expect(isNewWheelGesture(10, 5, false, 100)).toBe(false)
    expect(isNewWheelGesture(40, 10, true, 350)).toBe(true)
    expect(isNewWheelGesture(8, 10, true, 350)).toBe(false)
  })
})
