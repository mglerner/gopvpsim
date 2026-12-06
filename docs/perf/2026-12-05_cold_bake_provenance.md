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
| `overnight_20261205_144334.log`      | 2026-12-05 14:43 | a587b45 | 148   | 35,180 s  |

The 2026-12-05 dive step ended 2026-12-06 00:29:55 with no failed dive.
Its Master guide step ran fully cold in 126 s (chain log: `ML timing:
126.6s for 65 guides, sweep cache 0/16900 columns hit`); the September
runs took 3.2 and 3.4 min with most columns cached. The chain's last
step (ship gates) failed on tests of `scripts/bake_dashboard.py`, which
was being edited in the working tree at the time; that is unrelated to
the dives (`verify_overnight.py`: 148 fresh dirs, pools and 65 guides
OK, no system sleep in the window).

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
- **Machine load during the 2026-12-05 bake.** Other work shared the
  machine; see "Extra load during the 2026-12-05 bake" below. This
  bake's times are pessimistic for the affected dives.
- **Lid / sleep.** Not checked for the September runs here; see the
  sleep checks in `scripts/verify_overnight.py`.

The clean measure of the optimizations is the paired, same-inputs
timing recorded by the auto-optimize searches. The bake-to-bake
comparison shows the end-to-end effect including the pool changes.

## Extra load during the 2026-12-05 bake

The bake runs 18 dive workers on 18 cores, so a load average near 18
is the bake alone; the excess is other work. That other work was
Claude agent workflows building `scripts/bake_dashboard.py` (up to 4
agents at once, each running Python renders, greps over the chain log
and, in the second workflow, unpickling replay blobs), plus a
`--watch` dashboard in a terminal (re-reads the log every 5 s).

| Window (local time)                      | What ran beside the bake                                                                                                      | Dives affected (approx.) |
| ---------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- | ------------------------ |
| 14:43 to 14:50                           | nothing                                                                                                                       | 1 to 3                   |
| 14:50 to 15:32                           | workflow 1: 2 scouts, 1 builder, 4 reviewers, fix                                                                             | 3 to 15                  |
| 15:33 to 17:12                           | workflow 2: scouts, 2 builders, 4 reviewers, fix                                                                              | 15 to 53                 |
| 17:15 to 19:05                           | workflow 3: 2 builders, 4 reviewers, fixes, referee                                                                           | 54 to 85                 |
| 19:08 to 23:02                           | workflow 4: scout, art direction, 2 builders, 4 reviewers, fixes, 3 encore rounds, referee (27 agents)                        | 85 to 126                |
| 23:05 on (past the chain's end at 00:37) | workflow 5: 1 builder, 2 reviewers, fix, 2 encore rounds, referee                                                             | 126 on                   |
| 16:53 on (end TBD)                       | a second Claude session (Michael's DNA project); twice reported done while still running, so trust the load log, not this row | 48 on                    |

Load-average readings (1 / 5 / 15 min):

- 15:54: 21.6 / 22.4 / 22.6 (one builder agent; read off the dashboard)
- 16:21: 26.4 / 25.2 / 22.8 (four reviewer agents)
- 17:05: 26.3 / 27.6 / 24.7 (one fix agent, plus the second session)

From 16:22 the load average and the count of finished dives are
sampled once a minute into
`userdata/logs/2026-12/loadavg_bake_20261205.log` until the chain
ends. Before 16:22 only the two readings above exist.

How much slower: not measured. Load 22 to 26 against 18 cores means 4
to 8 runnable processes beyond the bake's own, so the dive workers
were getting very roughly 70 to 80% of the machine in those windows.
Treat that as an order-of-magnitude guide, not a correction factor:
the agents' work is bursty and partly I/O. The first three dives
(before 14:50) are the only ones with no extra load.

## Not preserved unless someone acts

- `userdata/logs/iv_guides/*.log` (per Master-guide detail) is deleted
  and rewritten by every Master step. From 2026-12-05 the chain log
  carries `timing:` and `ML timing:` lines instead (commit a90b9cc).
- `~/.cache/gopvpsim/sweep_pre_rebalance_20261205` (the pre-update
  sweep cache) is slated for deletion after the before/after score
  comparison; it has no timing data.
