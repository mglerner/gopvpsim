# Cold bake of 2026-12-05: provenance for a speed post-mortem

Written while the bake was running, so a later session can compare it
with the September cold bakes without reconstructing what ran. The
bake logs record timings but NOT the commit, engine hash or pool
sizes; this file fills that gap. It holds no analysis.

## The bakes

Commits are the last commit before each chain's start time (the logs
do not record one; the tree was clean at the 2026-12-05 launch).

| Chain log (`userdata/logs/<month>/`) | Start            | Commit  | Dives | Dive step |
| ------------------------------------ | ---------------- | ------- | ----- | --------- |
| `overnight_20260920_164044.log`      | 2026-09-20 16:40 | 7090ce0 | 136   | 134,522 s |
| `overnight_20260926_102139.log`      | 2026-09-26 10:21 | 2932e8d | 136   | 108,358 s |
| `overnight_20261205_144334.log`      | 2026-12-05 14:43 | a587b45 | 148   | (running) |

2026-12-05 run: engine hash `88dc5358afe2` (slayer `f4543b067a5f`),
gamemaster stamp `f40441c8a657`, pvpoke checkout `25cfce538`, sweep
cache fully cold, 18 workers on 18 cores.

## Where the timing data is

- Per dive, whole minutes to 0.1: the `[i/N] slug` banner and
  `Done in X min` line in each chain log.
- Per stage, to the second: the `[HH:MM:SS]` lines between them
  (screening, mirror rounds, sweeps, L51 pass, HTML writes), and to the
  millisecond in the per-dive logs
  `userdata/logs/<month>/<stamp>_<species>_<league>.log`.
- Tools: `scripts/bake_timing_report.py` (per-stage attribution; known
  to overstate the serial share since the second speed-up),
  `scripts/overnight_eta.py` `_build_slug_timing_table` (last cold time
  per slug), `scripts/bake_dashboard.py` ("vs last cold bake").
- The September attribution:
  `docs/perf/2026-09-25_bake_attribution_and_cruft_scout.md`.
- The optimization passes themselves: CHANGELOG entries of 2026-12-03
  and 2026-12-05; search records under `userdata/auto-optimize/`;
  merges cf93768 and 785c7b9 (+ ae99764, 060285a); reports in
  `~/coding/reports`.

## Why a raw before/after ratio overstates or misstates the speed-up

The engine is not the only thing that changed between September and
December. A per-dive ratio mixes all of these:

- **Opponent pools.** Great: 75 opponents (+2 moveset variants) then,
  68 now. Ultra: 60 then, 76 now. Work scales with pool size, so Great
  dives got cheaper and Ultra dives dearer for reasons unrelated to the
  optimizations.
- **Dive list.** 136 dives then, 148 now; some slugs exist in only one.
- **Moves.** PvPoke's December move update changed movesets, so a
  species' fights (length, shield use) are not the same fights.
- **Thresholds.** All threshold files are marked stale and not loaded
  now; some dives loaded them in September.
- **Machine load during the 2026-12-05 bake.** Claude agent workflows
  (building the dashboard) and a `--watch` dashboard ran on the same
  machine from about 14:50 on; load average read about 22 on 18 cores
  at 15:54. This bake's times are therefore pessimistic by an unknown
  amount.
- **Lid / sleep.** Not checked for the September runs here; see the
  sleep checks in `scripts/verify_overnight.py`.

The clean measure of the optimizations is the paired, same-inputs
timing recorded by the auto-optimize searches. The bake-to-bake
comparison shows the end-to-end effect including the pool changes.

## Not preserved unless someone acts

- `userdata/logs/iv_guides/*.log` (per Master-guide detail) is deleted
  and rewritten by every Master step. From 2026-12-05 the chain log
  carries `timing:` and `ML timing:` lines instead (commit a90b9cc).
- `~/.cache/gopvpsim/sweep_pre_rebalance_20261205` (the pre-update
  sweep cache) is slated for deletion after the before/after score
  comparison; it has no timing data.
