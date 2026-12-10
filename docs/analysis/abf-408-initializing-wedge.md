# RCA: ABF-408 magnet wedged in `initializing` (peers=0 forever)

> **Date:** 2026-12-10
> **Components:** `rust/xstream_bt/src/engine.rs` (librqbit 9.1)

---

## Symptoms

ABF-408 (`362c8ba1...`, magnet_status=ok) could not be downloaded/played:
every candidate magnet resolved metadata in <5s, then sat at
`state=initializing, peers=0, download_rate=0` indefinitely — through
`resume`, `seek`, re-`add` (Active), and the browser `/stream` path.

## Root Cause

librqbit's `Initializing` state runs the initial on-disk file check
(`TorrentStateInitializing::check`). Calling `Session::pause` on an
`Initializing` torrent sets `pause_requested`; the check bails with
"initial check paused", librqbit parks the torrent in `Initializing`
with no retry scheduled. Only `unpause` -> `start` clears the flag
and re-runs the check.

xstream_bt created exactly that trap:

1. `spawn_background_add` Paused branch called `session.pause()` on any
   non-`Paused` handle — including `Initializing` ones, right after
   `add_torrent` returned. Every fresh `prefetch=true` add therefore
   poisoned itself mid-check.
2. Every resume path (`resume`, `unpause_if_paused` used by `seek` /
   `open_stream` / add-existing) only unpaused `Paused` torrents, so an
   `Initializing` torrent could never be rescued. Deadlock.

The magnet/swarm itself was healthy: after DELETE + fresh Active add,
362c8ba1 reached 49-71 peers, 2.7 MB/s burst, `head_ready` in 24s.
MagnetChecker "ok" was also correct — it only validates metadata,
which was never the broken part.

## Fix

- New predicates `should_unpause` (Paused | Initializing) and
  `should_pause_after_add` (Live only), applied at all add/resume
  call sites. A paused add now leaves `Initializing` alone and lands
  in `Paused` by itself once its check completes; pause/resume/seek/
  stream can rescue an `Initializing` torrent via unpause.
- Regression test `initializing_torrent_must_be_unpaused_not_paused`;
  live-verified: fresh prefetch add -> `paused` -> resume ->
  downloading (10 peers), and ABF-408 `/stream` head Range 206 in 0.8s.

Scheduler pause sites already filtered `Live` before pausing and were
not affected.
