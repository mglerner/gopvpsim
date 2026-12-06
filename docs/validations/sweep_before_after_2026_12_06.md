# Score columns before and after the 2026-12-05 cold bake

Point-in-time check, run 2026-12-06 after the cold bake finished. The
question: did anything move that the known engine and data changes do
not account for?

## What was compared

The sweep cache stores one score matrix ("column") per focal species +
moveset against one opponent + moveset + IVs: 4096 focal IV spreads x 9
shield scenarios. Before the December data refresh the cache was
hardlink-snapshotted to `~/.cache/gopvpsim/sweep_pre_rebalance_20261205`
(49 GB). The bake re-wrote every column it used under engine
`88dc5358afe2`. A column was compared when the same key exists in both
places and the bake re-wrote it.

Script and raw output (not committed, under `userdata/`):
`userdata/validation_20261206/compare_sweep.py`,
`sweep_before_after.json`, `sweep_before_after.log`.

**The baseline is older than "pre-December".** Every snapshot column
compared carries engine stamp `4b42f9d83690` and gamemaster stamp
`6d6e9a7bc32d`, i.e. the 2026-09-20 bake. So the difference spans every
engine and data change since September (the PvPoke syncs of 2026-11-05
and 2026-11-17, the form-change work, the two speed searches, the
`a8d512b52` early self-buff port, the Mimikyu disguise fix, and the
December move update), not only the December update.

## Result

| Columns                             | Count  |
| ----------------------------------- | ------ |
| Compared                            | 98,846 |
| Bit-identical scores                | 77,827 |
| Changed                             | 21,019 |
| Not compared (not re-written, etc.) | 59,254 |

79% of the compared columns are identical in every cell. Those were
re-simulated from scratch on the current engine, after both speed
searches, and reproduce the September scores exactly.

The 21,019 changed columns, by the first cause that applies:

| Cause                                                                 | Columns |
| --------------------------------------------------------------------- | ------- |
| A move whose data changed in December, or a self-buffing charged move | 15,432  |
| No such move, but a stat-changing charged move on either side         | 5,093   |
| No such move, but a form changer (Cramorant, Mimikyu, Aegislash, ...) | 484     |
| None of the above                                                     | 10      |

Within the changed columns, 42% of cells moved and 4.4% changed winner
(score crossing 500).

## Reading it

- The first row is the expected effect of the December move update and
  the early self-buff port.
- The second row (Chilling Water, Psycho Boost, Icy Wind, Sand Tomb,
  Superpower, ...) is NOT explained by the December changes. Stat-change
  handling was touched by the autumn PvPoke syncs, which is the likely
  cause, but this check does not prove that per column.
- The third row matches the form-change work since September.
- The 10 unexplained columns are all Incinerate users (Shadow Talonflame,
  Skeledirge) against Miltank in Ultra League.

One cell from the unexplained group was traced on PvPoke's own code at
checkout `25cfce538` (`scripts/pvpoke_trace.js`): Shadow Talonflame
0/7/6 level 50, Incinerate / Fire Blast + Fly, against Miltank 5/13/15
level 50, Rollout / Body Slam + High Horsepower, 1 shield vs 0. September
cache 371, new cache 649, PvPoke 649. So that change is our engine moving
to agree with current PvPoke.

## Limits

- One cell was traced. The other nine unexplained columns and the 5,093
  stat-change columns were not individually checked against PvPoke; the
  standing guard for those is the oracle test suite, re-pinned to
  `25cfce538` on 2026-12-05.
- A clean "December only" comparison is not possible from this snapshot,
  because the cache held no columns newer than September.
- 59,254 column keys present in both caches were skipped: the bake did
  not re-write them (movesets or opponents no longer used).
- The "identical" 79% says the speed searches did not change scores on
  those columns. It says nothing about columns that changed for another
  reason at the same time.
