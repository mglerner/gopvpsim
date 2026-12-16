# Pre-dive assessment checklist

Run this before any **cold re-dive** (`scripts/overnight_redive.sh`). A cold
bake ties up the machine for hours; any engine/operational bug found *after* it
starts costs a *second* multi-hour bake. The pre-dive window is the
high-leverage moment to catch problems -- treat it as a gate, not a courtesy.

## The DRY principle

> Scope a pre-dive assessment as a **{system-layer} x {failure-lens} grid**,
> where each lens carries its own **near-mechanical trigger** (a git / grep /
> dry-run command) -- NOT as a walk of the artifacts you happen to read. The
> costly bugs hide in the cells no one's eyes land on: the layer that *runs*
> rather than renders, and the lens that asks *"does it survive / does it
> act?"* rather than *"is the number right?"*

That is the whole point. A location walk ("look at the engine, the artifacts")
re-derives the worry list from memory each time and misses whatever you forgot.
A lens grid is reusable: you apply a fixed set of lenses, each with a command
that *finds* the worry for you.

### Provenance (why this exists)

On 2026-06-27 a thorough, adversarial pre-dive assessment still missed two real
bugs because the prompt was *location*-oriented instead of *lens*-oriented:

- **ML oversubscription** (L3 orchestration x change-propagation lens): the
  cache-rework made one ML guide saturate all cores, but `overnight_redive.sh`
  still launched N concurrent guides. Not an engine-correctness bug -- it only
  manifests at *run* time as CPU thrash / OOM-killed (silently incomplete) guides.
- **Dead `(+N more)` affordance** (L5 rendered-UI x affordance lens): the text
  looked clickable but did nothing. The *data* was correct, so any numbers-match
  audit sailed straight past it.

Both live in grid cells the location walk never visited. Running the lens grid
afterward (this doc) found them plus a stale-moveset data bug and two
silent-incompleteness holes that would have shipped wrong/partial in the bake.

## System layers

| id  | layer                                | where                                                                                                  |
| --- | ------------------------------------ | ------------------------------------------------------------------------------------------------------ |
| L1  | engine / math correctness            | `src/gopvpsim/{battle,_dp_jit,moves,formchange,pokemon}.py` (the engine-hash set)                      |
| L2  | cache / invalidation                 | `scripts/{sweep_cache,slayer_cache,migrate_cache,gc_cache}.py`                                         |
| L3  | orchestration / pipeline             | `overnight_redive.sh`, `run_iv_guides.py`, `run_website_dives.py` -- the things that consume the hours |
| L4  | data / input (gamemaster)            | `gamemaster.json`, `opponent_pools/*.txt`, the `DIVES` list                                            |
| L5  | rendered output (view + interaction) | `deep_dive_rendering.py`, `deep_dive_card.py` -> `userdata/website/*/index.html`                       |
| L6  | docs / process / invariants          | `TODO.md`, `DEVELOPER_NOTES.md`, `CLAUDE.md`                                                           |

The original prompt named only L1 and (weakly) L5. L2/L3/L4 were never pointed
at. Bias fresh-eyes agents toward the under-covered cells (L3-resource,
L5-affordance, change-propagation), not just the engine math.

## Failure lenses (apply each with its trigger)

1. **Value / numerical correctness** (L1). Does the engine compute the right
   damage / breakpoint / score?
   - trigger: `python -m pytest tests/test_battle.py -q`; for an engine edit,
     spot-check `scripts/battle.py <focal> <opp> --pvpoke-scores`. An
     *unexplained* fixture flip is the signal (divergence-from-PvPoke alone is
     not a bug -- see CLAUDE.md gate).

2. **Change-propagation / blast-radius** (cross-cutting -- L1+L2+L3). For every
   change since the last bake, list the contracts it altered -- functional AND
   non-functional (CPU / parallelism / memory / process-count / file-layout) --
   then verify EVERY downstream consumer was updated. Incomplete-refactor bugs
   hide in the un-updated consumer, never in the changed file. (This is the ML
   miss.)
   - trigger: `git log --oneline <last-dive-sha>..HEAD -- scripts/ src/gopvpsim/`
     (seed `<last-dive-sha>` from the latest CHANGELOG re-dive entry). For
     each touched module, `grep -rn '<symbol>' scripts/ src/gopvpsim/ *.sh` and
     ask of each caller: "does the new behavior -- including how many
     processes / cores / how much RAM it now uses -- still match what this caller
     assumes?"

3. **Resource / concurrency viability** (L3). Will the producer survive a
   multi-hour unattended run -- no oversubscription, OOM-kill, deadlock, or
   silently-incomplete output? Orthogonal to correctness.
   - trigger: `grep -rn 'Pool(\|ThreadPoolExecutor\|cpu_count\|--jobs\|--reserve\|--reserve-cpus' scripts/`;
     for each launcher reconcile `(concurrent jobs) x (workers per job)` against
     physical cores and flag any product > cores. Then dry-run a small slice
     **with >=2 concurrent jobs** (the oversubscription only shows with >=2)
     while watching `top -l 0 -o cpu`, and confirm the emitted count == expected
     count (no silent drop).
   - **Measurement pitfall** (moved from TODO.md 2026-11-18): Counting workers
     by grepping `deep_dive.py` in `ps` output MISSES the forked pool children
     and reports `procs=1 cpu%=0` during sweeps -- i.e. it makes a saturated
     machine look idle. Count the process tree by ppid. (This produced a wrong
     reading on 2026-09-10 that had to be retracted.)

4. **Affordance / interaction contract** (L5). Every signifier of interactivity
   must map to a real behavior, and every element that should act must signal
   it. A dead/false affordance renders perfectly and passes any numbers-match
   pass. (This is the `(+N more)` miss.) Both directions:
   looks-interactive-but-isn't, and looks-static-but-should-act.
   - trigger: render a representative page (e.g.
     `userdata/website/kingdra-great-league/index.html`) AND grep:
     `grep -onE 'more\)|show more|expand|toggle|class="[^"]*(toggle|cover|expand|sortable)[^"]*"|cursor:pointer|data-sort' index.html`.
     For each interactive-looking hit confirm a real backing control exists
     (`<input>`/`<label for>`/`href`/handler). Also
     `grep -oE 'id="[^"]*"' index.html | sort | uniq -d` for duplicate anchors
     that break deep-link nav. Click one to confirm.

5. **Input-freshness / diff validation** (L4). Before an expensive run consumes a
   refreshed input, diff it against last-known-good and sanity-check the delta. A
   wrong gamemaster silently poisons every downstream hour.
   - trigger: snapshot then `diff <(jq -S . /tmp/gm.prev) <(jq -S . <gamemaster>)`;
     for any dive-set species whose moves changed, confirm against `eliteMoves` +
     the pvpoke git log per the CLAUDE.md CD-prep rule (don't infer a pending CD
     move from a pool absence). Also: do the hardcoded `reference` movesets in
     `run_website_dives.py` still match `get_default_moveset(...)`? (This is the
     Oinkologne stale-TACKLE miss.)

6. **Cache soundness / migration-vs-cold** (L2). After an engine edit, confirm
   `engine_hash()` actually changed (so stale columns are safe misses), and check
   whether the touched set is a clean boolean predicate over column metadata -- if
   so, a migration warm-serves instead of a cold bake.
   - trigger: `python -c "from scripts.sweep_cache import engine_hash; print(engine_hash())"`
     before vs after (must differ). Then apply the CLAUDE.md migration check;
     verify any predicate covers the ENTIRE engine delta since `from_engine`.
   - **Warm-vs-cold verification (do NOT assume a migration buys you warmth).**
     A migration only warm-serves columns matching the current engine hash AND
     the current gamemaster (the focal-dir key includes `gamemaster`), so a
     gamemaster change since the last bake silently invalidates the ENTIRE sweep
     cache and the re-dive is cold regardless of any engine predicate.
     - trigger: `python scripts/migrate_cache.py --list-stamps` for the per-engine
       split, then confirm those columns' `gamemaster` == `sweep_cache.gamemaster_hash()`
       (walk the sidecars, or extend `--list-stamps`). If 0 columns match
       (current engine AND current gamemaster), the "warm" re-dive is fully cold
       -- decide on that basis, and investigate WHY the gamemaster moved (real
       PvPoke push vs a TTL re-fetch) per lens 5. (2026-06-29: 0/48460
       current-engine columns matched the current gamemaster -- a re-dive we
       assumed would be warm would have been entirely cold.)

7. **Known-issue / backlog triage** (L6). What have we already flagged that this
   dive should resolve or must not regress?
   - trigger: read `TODO.md` + `DEVELOPER_NOTES.md` top-to-bottom;
     `grep -rn 'XXX:\|TODO\|FIXME\|xfail' scripts/ src/gopvpsim/ tests/`; confirm
     each open item is fixed-in-batch or consciously deferred (not silently
     shipped).
   - **Batch-the-bake economics (ASK MICHAEL before starting).** A re-dive you
     are already paying for makes any "expensive-standalone" engine fix -- one
     whose only real cost is that it forces its own re-dive -- effectively FREE to
     fix in this bake. Before a big re-dive, surface the flagged/suspected engine
     bugs and **ask Michael whether to co-fix them in this run** rather than defer.
     (bandaid[910] is the 2026-06-29 example: caught before the 2026-06-28 bake it
     would have ridden along for nothing; deferred, it now needs its own re-dive.)
     - trigger: `grep -rn 'cosmetic\|low-priority\|defer\|leave-it' DEVELOPER_NOTES.md TODO.md`
       for parked ENGINE-behavior items; list them for Michael with their
       fix-size + whether each is winner-affecting. If the bake is cold anyway,
       batch freely; if you are relying on a WARM migration, keep one localized
       fix per hash bump (CLAUDE.md migration rule) or you invalidate the predicate.

## The reusable prompt

Paste this (or point an agent fleet at it) before a cold re-dive. It is
lens-oriented and would have caught both 2026-06-27 misses:

> We're about to start a cold re-dive that ties up this machine for hours, and
> any engine/operational bug found after it starts costs a second multi-hour
> bake. Do NOT scope this by "the files I personally read." Instead, run the
> pre-dive assessment as a {layer} x {lens} grid and report findings
> cell-by-cell. Layers: (L1) engine/math, (L2) cache, (L3) orchestration/
> pipeline, (L4) data/gamemaster, (L5) rendered HTML+UI, (L6) docs/process.
> Apply each lens using its mechanical trigger -- do not rely on remembering the
> specific worry:
>
> 1. Value correctness (L1): `pytest tests/test_battle.py -q`; investigate any fixture flip.
> 2. Change-propagation (L1+L2+L3): `git log --oneline <last-dive-sha>..HEAD -- scripts/ src/gopvpsim/`; for each changed module, grep every caller / orchestration script and confirm it honors the NEW invariants -- explicitly including non-functional ones (cores / processes / RAM).
> 3. Resource/concurrency viability (L3): grep `Pool(|ThreadPoolExecutor|cpu_count|--jobs|--reserve`; reconcile (jobs) x (workers/job) vs physical cores and flag any product > cores; dry-run a slice with >=2 concurrent jobs while watching CPU/RAM; confirm emitted count == expected count.
> 4. Affordance contract (L5): render a representative page; every element that LOOKS interactive ('+N more', show/less, toggles, sortable headers, link-styled text) must have a real backing control; `grep id= | sort | uniq -d` for dup anchors. Numbers being right is not enough -- exercise the controls.
> 5. Input freshness (L4): jq-diff the gamemaster vs prior; check moveset deltas (and the hardcoded `reference` pins) against eliteMoves + the pvpoke git log per the CD-prep rule.
> 6. Cache soundness (L2): confirm `engine_hash()` changed; decide migration-predicate vs cold per the CLAUDE.md check.
> 7. Known-issue triage (L6): read TODO.md + DEVELOPER_NOTES.md; grep XXX:/TODO/FIXME.
>
> For each lens ask not only "are results correct?" but "will the hours-long
> unattended run finish complete, on a survivable footprint, with every shipped
> artifact behaving as it signals?" Lean on adversarial/fresh-eyes agents, but
> point them at the empty grid cells (L3-resource, L5-affordance,
> change-propagation) -- not just the engine math.

## Hardenings (turn lenses into guards that cannot silently regress)

A lens you have to *remember to apply* will eventually be skipped. Where cheap,
convert it into a code-level guard:

- **Concurrency preflight (DONE 2026-06-27).** `run_iv_guides.py` prints
  `jobs x per-guide-workers` and HARD-FAILS if that exceeds physical cores
  (`--allow-oversubscribe` to override). The resource lens, baked into code, so
  the ML-oversubscription bug cannot recur silently.
- **ML completeness gate (DONE 2026-06-27).** `verify_overnight.py` check [5]
  asserts every ML-pool species has a fresh `_iv_envelope_all9.json` and surfaces
  any `[WARN] ML IV guides` line -- the silent-incompleteness lens, baked into the
  morning gate. (The ML bake is best-effort WARN-not-FAIL by design, so neither
  the `[FAIL]` scan nor the `SUCCESS` status line catches a partial ML run.)
- **Structural affordance diff (TODO -- not yet built).** Replace the affordance
  grep's literal token list with: collect the text of every *real* interactive
  control (`label`/`a`/`button`/backed toggle) on a page, then flag any other
  text node that mimics one. Catches NEW dead-affordance shapes (e.g. the
  sortable-looking comparison-table headers with no sort JS) without pre-listing
  each fingerprint.

The red-team caution that produced these: the lenses above were authored *after*
the two misses, so they risk being hindsight-fitted (a grep curated to the exact
bug). The code-level guards are the antidote -- they hold regardless of who is
auditing or whether anyone remembers the lens.

## Drift recorded by the 2026-08-06 pre-dive run (Fable gate)

- Lens 3 (worker/concurrency grep): the pool sizing moved to
  `scripts/deep_dive_lib/sweep.py` in the entry-12 split -- greps over
  `scripts/deep_dive.py` alone no longer see it. Include
  `scripts/deep_dive_lib/` in every code-location trigger.
- Lens 4 (duplicate DOM ids): strip `<script>` bodies before the
  dup-id uniq or the score-pack decoder template drowns the signal in
  false positives. **ALSO STRIP `<template>` BLOCKS (added 2026-09-10).**
  The best-buddy L51 pass renders a SECOND full copy of the dive body
  into `<template>`s and deliberately resets the opponent-anchor
  registry so that copy gets its own ids (deep_dive.py, the
  `_bb_active` branch). Template content is inert -- it is not in the
  active DOM -- so those ids are legal, but a naive dup-id count reads
  them as duplicates. On the 2026-09-09 Melmetal page that is the
  difference between "484 duplicated ids, 59 of 60 anchor targets
  broken" (wrong, and alarming) and "240 duplicated, 0 anchor targets
  affected" (right, and pre-existing). Known pre-existing dup shape: `af-<hash>`
  anchor-group ids x3 per page (deep_dive_rendering.py
  anchor_group_id emissions) + `dd-recommendations`/
  `dd-threshold-tiers` x2 -- shipped that way since at least the July
  bake; TODO carries the de-dupe item.
- Step-9 roster: `run_ship_gates.py` now includes verify_dev_counts,
  a gate that goes RED on docs drift (sentinel vs live counts). Add
  "sentinels green NOW" as an explicit pre-launch trigger -- on
  2026-08-06 a 1-count drift would have killed the chain at hour ~20;
  the gate caught it pre-launch. (The step-9 label now reads "Running
  ship gates (roster: run_ship_gates.py)", fixed in d4e8118. Standing
  rule: never edit overnight_redive.sh while a chain is running --
  editing a mid-execution bash script corrupts it.)

## Added after the 2026-08-06/08 bake (the 18h sleep stall)

Pre-launch triggers, run at the launch keyboard:

- **Launch and watch the chain.** Launch: `direnv exec .
  scripts/overnight_redive.sh`. Watch: `scripts/chain_status.py --chain
  overnight` (or `watch -n 5 scripts/chain_status.py --chain overnight`).

- **Charger connected for the whole bake (added 2026-09-27).** `caffeinate -is`
  holds off idle and system sleep ONLY on AC power; on battery macOS puts the
  machine into maintenance sleep every ~20 minutes regardless. The 2026-09-26
  bake lost 12.1 h this way (lid open, charger out from 22:04). Trigger:
  `pmset -g batt | grep -q 'AC Power'` at launch; the keeper's clock-jump
  WARN and verify_overnight's pmset check catch it after the fact.
- **Lid stays open for the whole bake.** `pmset sleep 0` + `caffeinate`
  (now built into overnight_redive.sh) cover idle/timer sleep, but
  NOTHING prevents lid-close clamshell sleep without an external
  display. The 2026-08-06 bake lost 18h to a lid-close; the sleep ran
  the chain past the pinned cache TTL and produced a mixed-gamemaster
  bake. Recovery existed (additive delta + migrate_cache bless) but was
  luck-dependent.
- **TTL vs realistic wall-clock:** pin the data caches (`touch
  ~/Documents/gopvpsim_cache/*.json`) at launch AND check that
  24h-TTL > (expected duration + a sleep-stall buffer). If the bake can
  plausibly exceed the TTL, plan the mixed-vintage recovery BEFORE
  launch: keep a copy of the pinned gamemaster.json somewhere the run
  can't overwrite (the cache file itself gets clobbered on refetch;
  2026-08-08 had to recover the old blob from pvpoke git history).

## Added for the PoGoDives strat bake (PLAN2 / CRITIQUE2, 2026-12-16)

The first bake with the strat on both seats (PLAN2 = the p8 plan in
`userdata/lab/hold_bug/p8_design/`, section 10, plus the rows its critique
CRITIQUE2 adds). These rows are ADDED to the grid above. Terms: PP = the
PvPoke tier, SS = the strat on both seats, US = U1 (the universal rule)
alone for the Cramorant focal, "the artifact" = the stamped US file per
Cramorant moveset page under `userdata/certify/u1only/`, OWNER_SLOTS =
the article sentences only Michael writes
(`render_pogodives_strategy_article.py`). Run Python as `direnv exec .
python ...` from the repo root; `ENGINE` is
`python -c "import sys; sys.path.insert(0, 'scripts'); import sweep_cache; print(sweep_cache.engine_hash())"`.

| cell             | risk                                                                          | trigger (near-mechanical)                                                                                                                                                                                |
| ---------------- | ----------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| L1 x value       | an engine edit after the freeze (artifacts stamped with a dead hash)          | `ENGINE` == the freeze hash (also in the artifacts, the strat grid JSON and the before/after report); `git log <freeze>..HEAD -- src/gopvpsim` is empty                                                  |
| L1 x invariants  | `strat_u1_dp` leaks into a sweep, or turns the sheet on                       | `grep -rn "strat_u1_dp" scripts/ \| grep -v "cramorant_\|test_"` is empty; E1's class-swap test                                                                                                          |
| L1 x propagation | a path still sims a mixed tier                                                | `python -m pytest tests/test_no_mixed_tier_sims.py -q` (the ast guard, with its allowlist)                                                                                                               |
| L2 x value       | focal-only strat grids in old blobs read as both-seat                         | `python scripts/verify_overnight.py` blob check (`strat_seats == 'both'` on every blob with strat modes); before the bake, marker-less strat blobs are Cramorant only                                    |
| L2 x value       | slayer cache serves a PvPoke column to a strat run                            | A3 key test; after one dive, the slayer sidecar shows `policy_tier`                                                                                                                                      |
| L2 x survive     | a pre-bake run wrote WIP columns                                              | `python scripts/migrate_cache.py --list-stamps` before and after shows no new stamp; every pre-bake run carries `--no-sweep-cache`                                                                       |
| L2 x resource    | cache, blobs, meta export and site roughly double                             | `du -sh ~/.cache/gopvpsim/sweep userdata/replay userdata/meta_export userdata/website`; `df -h`; free > 2x                                                                                               |
| L3 x acts        | the base mode's strat tier still unpaired                                     | bake log: `grep "tier quads:" <log>` reads N of N per dive (the line is `tier quads: N of M strat twin pairs shared with their PvPoke twins`)                                                            |
| L3 x acts        | a dive bakes without both tiers or with PvPoke analysis                       | `python scripts/run_website_dives.py --dry-run \| grep -c -- "--analysis-tier pogodives"` == the dive count (a dry run skips the sandbox preflight, so it needs no node)                                 |
| L3 x acts        | ML guides or the matchup web bake on the wrong tier                           | `grep -n "policy" scripts/overnight_redive.sh` on the guide and matchup-web steps; A6 test                                                                                                               |
| L3 x acts        | node or `../pvpoke` missing or skewed at bake                                 | `node --version`; `python -c "import sys; sys.path.insert(0, 'scripts'); from deep_dive_lib import sandbox_cells; print(sandbox_cells.preflight())"` prints the `../pvpoke` commit                       |
| L3 x propagation | US artifact missing or mis-stamped at the chain tail                          | `python scripts/cramorant_certify.py --check-artifact` exits 0 before launch; the chain's Cramorant step runs it first and stops there, before the certifier rewrites the record                         |
| L3 x propagation | the Cramorant chain step goes red and the index is not built                  | `python -m pytest tests/test_publish_builds_what_it_ships.py -q`; rehearse: `--check-artifact`, the certifier with `--out <scratch>/rec.json`, the article with `--check-claims`, then `--out <scratch>` |
| L3 x resource    | cost model wrong on the worst dives                                           | PLAN2 section 8 ratios on Malamar GL and Cramorant UL, the six runs serial on a quiet machine                                                                                                            |
| L3 x resource    | reference, base-form and L51 loops cost a full strat tier                     | before/after logs: `grep -E "(base\|L51) [0-9,]+ sims in" <log>` per dive                                                                                                                                |
| L3 x resource    | sandbox verification adds hours                                               | X1 batch rate x projected link count, timed on the Cramorant UL blob, logged before the bake                                                                                                             |
| L3 x survive     | a resumed chain leaves single-tier or marker-less blobs                       | `python scripts/verify_overnight.py` (P6 blob guard)                                                                                                                                                     |
| L4 x freshness   | `../pvpoke` checkout differs from the one links were verified on              | `DATA.sandbox.pvpoke` on a page == `git -C ../pvpoke rev-parse HEAD` at publish; gamemaster diff as usual                                                                                                |
| L4 x freshness   | pool or moveset changed after the stride-1 run (fingerprint drift)            | `python scripts/cramorant_certify.py --check-artifact` names each page whose stamps moved; re-sim only those                                                                                             |
| L4 x freshness   | Cramorant page set moves with the strat screen                                | the strat screen's movesets per league == `ls userdata/certify/u1only/great userdata/certify/u1only/ultra`, before launch                                                                                |
| L5 x value       | page snaps back to PvPoke play on first update                                | P2 node test; open one page, change the bait select, the play control still reads the strat                                                                                                              |
| L5 x value       | analysis sections drawn from one tier over a grid of the other                | A4 census test; on a rendered page `DATA.analysisMode` is the strat and the anchor overlay key matches it                                                                                                |
| L5 x value       | analysis loops aggregate both tiers                                           | the `analysis_modes` census test; a both-tier fixture's section output == strat-only                                                                                                                     |
| L5 x value       | dive card prints a strat single-IV % beside a PvPoke robustness %             | the card's robustness test records the tier of each number                                                                                                                                               |
| L5 x value       | default tier != analysis tier                                                 | node test: the page's initial play == `parse_policy(DATA.analysisMode)` on a PvPoke-analysis both-tier page                                                                                              |
| L5 x value       | default tier has no integer-exact page check                                  | `python scripts/probe_page_cells.py` on 3 pages, both tiers, 0 mismatches                                                                                                                                |
| L5 x honesty     | "opponents playing better" on a focal-U1 drop                                 | rendered row text vs the strategy grid's SP / PS split on 1 page                                                                                                                                         |
| L5 x affordance  | "no difference" shown where energy or `@51` differs, or never shown           | P1 recount test; `DATA.tierDiff` vs a recount on one baked page                                                                                                                                          |
| L5 x affordance  | a strat cell's link replays a different battle                                | X2 gate counts per page (`none` code `v` should be 0; investigate any); one real-browser open per publish                                                                                                |
| L5 x affordance  | Meta Explorer drops robust rows or opens on the wrong tier                    | P5 node test; load one export, robust-row count > 0 on both plays                                                                                                                                        |
| L5 x resource    | page weight +45%                                                              | `ls -la` on the largest page before and after; owner call O2                                                                                                                                             |
| L5 x propagation | stale public prose ("Policy: pvpoke_dp", "matches PvPoke")                    | `grep -rln "Policy: pvpoke_dp\|pvpoke_dp policy\|matches PvPoke" userdata/website --include=index.html \| wc -l` == 0                                                                                    |
| L5 x propagation | Cramorant article ships a false claim, or its render refuses in the chain     | `python scripts/render_pogodives_strategy_article.py --check-claims` prints `blocked claims: none`, and the empty-slot list below is cleared; `grep -n "never worse than PvPoke" <article>` == 0         |
| L5 x propagation | comparisons, CD articles, bake dashboard stay PvPoke-tier next to strat dives | owner call O3 recorded; `grep -rn "0_pvpoke" scripts/compare_loadouts.py scripts/generate_article.py scripts/bake_dashboard_lib/`                                                                        |
| L6 x invariants  | docs still describe the old bar or focal-only strat                           | `grep -rn -i "at-or-above PvPoke\|opponent plays pvpoke_dp\|alias to the base-tier\|accepted limit" scripts/ docs/ *.md` (hits in CHANGELOG and frozen archives are history)                             |
| L6 x process     | post-bake re-render invalidates the Cramorant record                          | `python scripts/cramorant_certify.py --check-record userdata/certify/cramorant_record.json` after the LAST re-render, before publish                                                                     |
| L6 x process     | bake or publish started without the owner's go; the D2 report not shown       | TODO "NO BAKE YET" bullet stays until the go; a line here: "report seen: <date>"                                                                                                                         |
| L6 x process     | owner prose slots filled by Claude                                            | pre-commit hook on `articles/*.toml`; `--publish` lists empty slots; OWNER_SLOTS text is Michael's                                                                                                       |

Notes on three rows:

- **`--check-claims` before the FIRST both-seat bake is blind.** It reads
  the pages on disk, which are still focal-only, so it cannot see the
  both-seat conditions (it prints `none` while the bake's own article
  command will refuse). Before that bake, list the empty slots instead:
  `python -c "import sys; sys.path.insert(0, 'scripts'); import render_pogodives_strategy_article as A; print([k for k, v in A.OWNER_SLOTS.items() if v is None])"`;
  the slots the first both-seat bake blocks for certain (their comments
  tie them to both-seat pages or a version-2 record: `hero`,
  `methods_bar`, `ul_bar`, `pvpoke_defers`, and `nb_note_tail` when the
  note shows) must be filled by Michael first, and the data-dependent
  ones (`flat_panels`, `ul_deference_flag`, the `iv_*` slots) checked
  against the C6 / before-after numbers, or the chain's Cramorant step
  goes red and the index is not rebuilt.
- **Pre-bar records at publish (commit f1882ce).** `publish_website.sh`
  runs `cramorant_certify.py --check-record`. A record written before the
  bar moved (no `record_version`) still passes, but ONLY for focal-only
  pages whose sha256 is identical to the record's; a both-seat page under
  it is refused ("re-certify"). So the live site can be re-published
  before the bake, and after the first both-seat bake only a version-2,
  stride-1 record with SS read from the pages certifies.
- **`run_website_dives.py --dry-run` skips the sandbox preflight** (it
  prints commands and runs nothing), so use the node / `../pvpoke` row's
  own command for that check; a real run still preflights before its
  first dive.
