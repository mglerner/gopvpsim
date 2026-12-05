# Move-rebalance / PvPoke-update response checklist

Pointed at by the two tripwires in `tests/test_rebalance_tripwire.py`.
Context: a big move rebalance is expected ~2 weeks post-Worlds
(Michael, 2026-08-25 -- the usual pattern), and PvPoke periodically
updates its battle AI (the Cramorant update was exactly this). These
steps make either event a procedure instead of a scramble.

## A. When the MOVE-DATA tripwire fires (existing move changed/removed)

1. **Snapshot the sweep cache BEFORE any `--apply`** -- the one
   irreversible step in this procedure, and a one-shot window:

       cp -al ~/.cache/gopvpsim/sweep ~/.cache/gopvpsim/sweep_pre_<season>

   `migrate_cache.py` unlinks the `.npz` **score planes**, not just the
   `.json` sidecars (`scripts/migrate_cache.py:886-893`), and those
   planes ARE the per-spread pre-rebalance scores. Blessed columns are
   untouched; the *affected* ones are deleted -- and those are exactly
   the columns a before/after "who won and lost" comparison needs.
   Hardlinks, so it costs seconds and near-zero disk AT CREATION -- but
   every plane a later migration or GC unlinks from the live cache stays
   alive in the snapshot, so its unique footprint grows with each migration
   it outlives: the 2026-09-15 `sweep_pre_aegislash_20260915` snapshot held
   44.6 GB unique when it was deleted on 2026-09-25 (slayer twin 1.36 GB;
   docs/perf/2026-09-25_bake_attribution_and_cruft_scout.md "Results").
   Delete it once the before/after comparison is done. The window exists
   only between "the rebalanced gamemaster is fetched" and "`--apply`
   runs"; after the unlink, recovering those numbers means re-simming
   the pre-rebalance meta from the archived blob (hours).
2. **Cache migration (gamemaster leg):** recover the OLD gamemaster
   blob from the pvpoke checkout -- `git -C ../pvpoke show
   <old>:src/data/gamemaster.json`. No local copy is kept: the live
   cache blobs are content-identical to committed pvpoke objects, so
   git IS the archive (DEVELOPER_NOTES "Pre-rebalance data vintage
   pin" records the current baseline commit + stamp). Then
   `migrate_cache.py --from-gamemaster <old stamp>
   --old-gamemaster-file <old blob> --apply`. The affected set is
   COMPUTED from the delta -- most columns bless.
3. **Re-verify the PoGoDives strat's fitted constants** (they were
   tuned on pre-rebalance move data -- re-confirm, never assume):
   `cramorant_policy_lab.py --pogodives-verify` across the round-7
   file set (~10 min; both leagues, Dive+Surf, withhold, IV spreads).
   If the plateau moved: re-tune per the campaign discipline
   (docs/cramorant_policy_plan.md) before any re-publish.
4. **Spot-check round-6 discriminators** (if any shipped): they are
   mechanism-derived and re-derive at battle time by design, but their
   holdout evidence was pre-rebalance -- one lab pass to confirm.
5. **Refresh oracle fixtures if their cells moved** (a data change
   shifts both sims identically, so usually nothing moves; the audit
   says for sure): `audit_oracle_harness.py`.
6. **Re-pin the tripwire fixture** to the new vintage
   (`tests/fixtures/strat_vintage_moves.json` -- regenerate with the
   snippet in the test's docstring) in the SAME commit as the
   re-verification results, so the guard re-arms at the new baseline.

## B. When the PVPOKE-ENGINE tripwire fires (battle JS changed)

1. `git -C ../pvpoke log <last-vetted>..master -- src/js/` -- read the
   commits; classify sim-relevant vs UI (the Cramorant port review's
   three-bucket pattern: species-specific / global-behavior / UI-only).
2. **Run the full oracle audit** (`audit_oracle_harness.py`): zero
   drift = the change didn't touch our vetted surface; any MISMATCH =
   re-vet per DEVELOPER_NOTES "PvPoke re-vetting log" conventions.
3. **Check for AI/strategy changes specifically** (ActionLogic.js /
   the decision layers): if PvPoke tuned or added strategy rules,
   decide port-vs-diverge per CLAUDE.md "When our sim diverges from
   PvPoke" -- and check whether it affects the PoGoDives comparison
   (our strat is defined RELATIVE to pvpoke_dp).
4. **Re-pin** `tests/fixtures/pvpoke_engine_digests.json` at the newly
   vetted commit, same commit as the re-vet record.
5. **One adversarial "wrong claims" pass over DEVELOPER_NOTES** (an Opus
   review reading the notes against the code at the new pvpoke commit,
   hunting claims the code now contradicts). The 2026-10-24 trim found
   at least three, two of them months old (charged-move resolution turn,
   a deleted flag, a JS table row); `scripts/verify_dev_notes.py` catches
   only pointer rot, never this. In the same pass re-anchor the notes'
   bare PvPoke line refs into the four tripwire files (the `digests` keys
   of `tests/fixtures/pvpoke_engine_digests.json`) to the new pin; a ref
   into any other PvPoke file is outside the tripwire and must carry its
   own hash, since nothing here ever re-checks it. Record what it found, or
   "none", in the DEVELOPER_NOTES "PvPoke re-vetting log" entry.

Tone reminder for anything public that comes out of either event:
warm toward PvPoke (memory: feedback-pvpoke-tone).

## C. Refreshing the local data cache

(Moved from TODO.md "PvPoke sync 2026-11-17" on 2026-11-18.)

**Data-cache refresh recipe** (`cp` from the local checkout; the sandbox
proxy truncates raw.githubusercontent.com fetches). From
`../pvpoke/src/data/` copy into `~/Documents/gopvpsim_cache/`:
`gamemaster.json`; `rankings/all/overall/rankings-{1500,2500,10000}.json`
as `great/ultra/master.json`;
`rankings/mega/overall/rankings-{1500,2500,10000}.json` as
`rankings_mega_{1500,2500,10000}.json`; `groups/championshipseries.json`
as `group_championshipseries.json`. Sandboxed runs always need
`GOPVPSIM_PIN_DATA_CACHE=1` (silences fetch retries).

## D. After rebuilding the pools: audit the curated tables

A move update (about twice a year) moves the rankings under every curated
entry, so the reasons recorded next to them age. After the pools are
regenerated, and before the bake, run:

```
python scripts/verify_opponent_pools.py --curated-audit
```

It lists every entry of the pool builder's curated inclusions and curated
exclusions, with its live rank and one of three statuses:

- **CONTRADICTED** (exit code 1): an exclusion whose species is in the
  committed pool file. The table and the pool disagree; delete the entry
  or drop the species, on purpose.
- **REDUNDANT**: the rank cut alone produces the same pool. Harmless as a
  pin, but read the recorded reason: does it still describe today's game?
- **WORKING**: the entry changes the pool. These are the ones to re-decide
  by hand: is the species still worth carrying below the cut?

In the same pass, look at the other hand-kept tables for entries a move
update has aged: `opponent_pools/active_variants.toml` (extra opponent
movesets), and `DIVE_OVERRIDES` / `EXTRA_DIVES` in
`scripts/dive_registry.py` (move pins and off-pool pages). The standing
rule (Michael, December 2026): PvPoke defaults, and no page or pin for a
species outside the rank union, unless there is a current reason.
