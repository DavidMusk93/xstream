# Hero cover step — paint metrics

When the user steps the shelf hero (swipe, wheel, arrows), the frontend
emits `hero_step` via `/api/track`:

| meta field | Meaning |
|---|---|
| `paint_ms` | Time from title change until the cover is decoded and shown |
| `cache_hit` | Neighbor prefetch had already decoded this code |
| `src_tier` | `mid` / `thumb` / `full` / `api` — which URL tier was used |

## Query (production)

```bash
set -a; . /etc/xstream.env; set +a
uv run python scripts/analyze_hero_step_metrics.py --days 7
```

## Root causes we optimize against

1. **Full-size `src`** — decoding a 1600px JPEG for a 760px box stalls the
   main thread. Hero uses `cover_mid_url` (800w) when present.
2. **Cold image** — every step reset `opacity-0` until load. Module-level
   prefetch + decode cache keeps neighbors warm; cache hits skip the fade.
3. **Per-step img swap** — `<Transition>` destroyed/mounted hero `<img>` nodes.
   Fixed: horizontal `.hero-track` + fixed 3/2 stage; slide transition.
4. **Thumbnail rail scroll → Vue window** — every scroll pixel updated refs
   and remounted `v-for` thumbs. Fixed: rAF + expand-only window;
   `contain: content` on `.thumb-rail` (not `strict` — size containment
   collapsed rail height); stepping uses instant scroll.
5. **Cold neighbor on drag/wheel** — prefetch waits until commit. Fixed:
   `onHorizontalDrag` / `onWheelAccumulate` widen the hero slide window
   and decode the peeked title before release.
6. **Release snap-back & gesture lockout** — release previously wiped drag
   offset before transition started (teleporting backward), and excessive
   cooldown blocked rapid swipes. Fixed: `onHeroDragRelease` smoothly
   animates from the release offset directly to target via `--ease-spring`,
   pointerdown is never locked out, rubberband damping at boundaries, and
   trackpad wheel commits immediately upon crossing threshold.

## Targets (after mid + prefetch)

| Metric | Good | Investigate |
|---|---|---|
| `paint_ms` p50 | < 80ms (cache_hit) | > 200ms |
| `paint_ms` p95 | < 250ms | > 400ms |
| `cache_hit` rate | > 60% on sequential browse | < 40% |
| `src_tier=mid` share | > 90% of library | `api`/`full` dominant |

If `src_tier=api` dominates, run `scripts/export_covers.py` so `/api/stars`
emits static mid/thumb URLs.

## Cold first-load bytes (2026-12-12)

`hero_step` paint metrics stayed healthy (7d: p50 1ms, p95 14ms, 95% cache
hits), so the "loads feel slower" report came from **first-load transfer**,
not from hero stepping. Measured with a headless Chromium run against
production (`.tmp/probe_page_load.py` style: fresh profile, auth cookie,
`performance.getEntriesByType('resource')`):

| Item | Before | After | Fix |
|---|---|---|---|
| Total first-paint transfer | 2855 KB | 1965 KB (-31%) | see below |
| `/api/stars` (zstd) | 495 KB | 291 KB | payload ships `btih`, not magnets |
| Cover mids (`*_mid.*`) | ~145 KB each (JPEG) | ~101 KB each (WebP) | `.webp` mirrors preferred |
| Cover thumbs | ~40 KB each | ~30 KB each | `.webp` mirrors |
| Favicon + header logo | 129 KB each, PNG | 4 KB + 0.7 KB | `icon-64.png`, `logo-56.webp` |
| Hero covers eager loaded | 10 shelves | 2 shelves eager, rest lazy | `eagerHero` gate |

Root causes:

1. **Payload grew with the library.** Full magnet URIs (dn + 5 trackers,
   ~780B) were 1.4MB of the 2.5MB JSON; ~200 new titles/week meant a home
   page reload pulled a payload that grew by ~50% per month.
2. **Two 126KB PNGs on every load** — a 512px PWA icon used as the favicon and
   a 512px logo rendered at 28/88 CSS px.
3. **Every mounted shelf loaded its hero eagerly.** The initial layout is all
   skeletons (~144px), so the IntersectionObserver mounts ~10 shelves before
   the first paint; each then fetched a ~145KB mid cover.
4. **JPEG at quality 85 for photographic covers** — WebP at q80 is ~30% smaller
   at the same visual quality.

Not fixed / next lever: the remaining 8 non-eager shelves are still fetched
because Chrome's lazy-loading threshold (~1250px ahead) loads them anyway.
Gating `<img>` on section visibility (not just `loading=lazy`) would remove
another ~700KB, at the cost of a blank hero on fast scroll.
