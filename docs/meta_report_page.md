# Meta-report page

A static page where a reader enters a meta (a league and a list of Pokemon,
optionally with usage percentages) and gets the report that
`scripts/meta_analysis.py` `compile_meta_report` produces: which single-stat
thresholds decide matchups inside that meta. The page computes it in the
browser from the `.pgdx` export files (format: `docs/meta_export_format.md`);
there is no server-side code.

Terms used here:

- Focal: the Pokemon a dive (and its export file) is about; its opponents
  are the dive's opponent pool.
- Spread: one attack / defense / stamina IV (individual value, 0..15)
  triple at its best level under the league CP (combat power) cap.
- SP (stat product): attack x defense x HP (hit points). SP rank 1 is the
  spread with the highest SP.
- CMP (charge-move priority): on a same-turn charged-move tie the higher
  pre-shadow attack goes first.
- CORE / SCORES file: the two `.pgdx` files per focal and moveset (win /
  tie / loss planes and reference scores; every exact score).

## Files

| file                                | role                                                  |
| ----------------------------------- | ----------------------------------------------------- |
| `scripts/meta_report_engine.js`     | the whole page: decoder, analysis port, URL state, UI |
| `scripts/build_meta_report_page.py` | writes `<out>/index.html`, stages `<out>/data/`       |
| `metas/<id>.toml`                   | named metas, embedded in the page at build time       |
| `tests/test_meta_report_js.py`      | node-run parity tests against the Python references   |

The engine is one dependency-free file. Its parts (a) decoder, (b) analysis,
(c) URL parsing / serialising, and the pipeline and HTML renderers of (d)
are pure functions on one namespace object, exported for node with
`module.exports`; the DOM controller (`startPage`) only starts when a
document with the page's `meta-config` block exists.

## Building the page

```
python scripts/build_meta_report_page.py                      # page only
python scripts/build_meta_report_page.py --data-dir userdata/meta_export
python scripts/build_meta_report_page.py --data-dir userdata/meta_export --link
```

- `--out` defaults to `userdata/dives/meta_page_test/meta/`. It never
  defaults to the website; publishing means passing
  `--out userdata/website/meta` explicitly.
- `--data-dir DIR` copies `DIR/manifest.json` and every file it lists into
  `<out>/data/`, checking each file against the manifest's SHA-256 (so a
  half-finished export run is refused rather than copied). Files on disk that
  the manifest does not list are not copied.
- `--link` makes `<out>/data` a symlink to `DIR` instead (one directory link,
  not per-file links, so files an export run adds later are reachable once
  the manifest lists them). For local testing only: a published site needs
  real files.
- `--website-dir` (default `userdata/website`, read only) decides which dive
  pages get a link: only directories that exist there are linked.
- Rebuilding replaces `<out>/index.html` and `<out>/data`; it never writes
  inside the export directory.

## Staging data

The page fetches `data/manifest.json` (with `cache: 'no-cache'`) and then the
files it names, relative to the page. Data is whatever the export directory's
manifest lists: run `scripts/meta_export.py` (which rewrites the manifest
last), then rebuild or re-stage. The page only uses plain league files
(`cup` null) at the default level cap (`variant` `default`); the `.l51`
best-buddy files are not offered.

## URL contract

The address bar is the state: editing the picker rewrites it with
`history.replaceState`, so copying the URL always reproduces the report.

- `?meta=<id>`: a named meta from `metas/<id>.toml`.
- `?league=<great|ultra|master>&mons=<mon>,<mon>,...&usage=<n>,<n>,...`: an
  ad-hoc meta. `usage` is optional; an empty value (`usage=40,,30`) means no
  usage for that mon.
- A mon id is the export slug without its league token, lower-cased:
  `Quagsire_great_shadow` -> `quagsire_shadow`, `Corsola_Galarian_great` ->
  `corsola_galarian`. Append `:m<k>` for moveset k of the dive (`m0`, the
  primary moveset, is the default and is never written).
- Nothing is dropped silently. A malformed token, a usage list of the wrong
  length, an unknown league, an id with no export file, and an unknown
  moveset each show a message. A mon with no export file of its own is still
  used as an opponent when a loaded file's opponent table has it (its status
  says "shown as an opponent only"); otherwise it is reported as unknown.

## Named metas

`metas/<id>.toml`, validated by `build_meta_report_page.load_meta`:

```
id = "vegas-2027-day2"          # must equal the file name; [a-z0-9-]
title = "2027 Las Vegas regional, day 2"
league = "great"                # great | ultra | master
source = "Top 12 Pokemon, ..."  # optional, one short factual line

[[entries]]
species = "Quagsire"            # gamemaster species name, e.g. "Corsola (Galarian)"
shadow = true                   # optional, default false
usage = 25.04                   # optional, non-negative (percent of teams)
```

One entry per (species, shadow) pair; a species with a shadow share is two
entries (usage x share, usage x (1 - share)). The builder adds each entry's
mon id (`mon_id(species, shadow)`, the same rule as the export slug).

## What the page shows

All text is fixed UI wording or templated from data; the page carries the
"Auto-generated from simulation data." banner. Under the picker the report
is answer first, detail second.

**At a glance** (`renderGlance`), computed by one pure function,
`summariseReport(report)`, a view over the compiled report (no new
analysis; the parity-pinned report structure is unchanged):

1. Headline strip, four numbers, each caption naming its denominator:
   matchups simulated (focal x opponent x 9 shield scenarios, simulated pairs
   only; pairs outside a focal's opponent pool are stated and not counted);
   of those, how many are IV-decided (the cell has a robust threshold row);
   of those, how many have a CMP-labelled attack row (CMP "both" or "one");
   of those, how many have SP rank 1 losing under both opponent-IV settings.
2. Matchup grid: focals down, opponents across, both in usage order. Each
   square is a 3x3 of the nine shield scenarios (focal shields down, opponent
   shields across); each mini-cell is one class, shown by theme colour plus
   a glyph: rank 1 wins (+), loses (-), ties (=, exactly 500), depends on
   opponent IVs (~, the two settings differ), depends on baiting (b, the
   focal-baits yes / no rows differ; shown in the key only when it occurs),
   rank 1 not in the export (?, likewise), not IV-decided (plain track),
   not simulated (hatched, never a loss). Rank 1's result is read from the
   reference scores of the modes the cell's robust rows use. A square links
   to that focal's first detail row for the opponent (`#f<focal>-o<opp>`),
   or to the focal's section when it has none. The table has a caption with
   the class counts, an aria-label per square, a sticky row-label column and
   scrolls sideways in its own container; a key explains the 3x3 layout.
3. Stat targets: one shared axis per stat with rows (pre-shadow attack,
   then defense and HP when they have rows), one lane per opponent, one line
   per (focal, threshold pair, rank 1 result) with its shield scenarios. A
   triangle pointing right means at-or-above wins, left at-or-below; two
   triangles joined by a line are the threshold under the two opponent-IV
   settings. For attack, a shaded band spans the opponent's own pre-shadow
   attack under the two settings. Lanes are ordered by the number of
   (focal, scenario) pairs they hold; the first 8 are drawn and the rest are
   counted ("8 of 13 opponents shown") with a link to the tables.
4. One card per focal (usage order): IV-decided matchups out of those
   simulated, and up to three findings (rank-1-loses first, then the lowest
   share of winning spreads), e.g. `Attack >= 116.64 (115.35 if the opponent
   has rank 1 IVs): wins vs Clefable 0v0 | 8.4-23.0% of spreads win | rank 1:
   loses`. A finding merges rows of one opponent with the same stat, rule,
   thresholds and rank 1 results across scenarios and baiting; its share is
   the range over every merged simulation. "all N threshold rows" links to
   the focal's table.

Jargon on the surface carries a hover gloss (`title`) on first use; a
one-line pointer at the top links to the full glossary.

**Details**, each a `<details>` collapsed by default whose summary says what
it holds and how many rows (a link into one, from the glance or a shared
URL hash, opens it):

- The meta as entered: species, shadow, usage, the moveset used as focal,
  the moveset the opponent tables use (move display names from the
  gamemaster, embedded at build time by `move_names()`; a move the map lacks
  shows as its tidied id), a link to the dive page when it exists, and a
  per-mon status. Open by default when a mon has a problem.
- Charge-move-priority attack thresholds, by opponent: robust attack
  thresholds with a CMP label of "both" or "one". Each row: the attack
  threshold under each opponent-IV setting (PvPoke IVs / rank 1 IVs, in that
  order, as every paired column on the page), the shield scenarios the focal
  wins by clearing it, the share of the focal's spreads that clear it under
  each setting, and whether SP rank 1 does.
- One per focal: every robust single-stat threshold (stat, opponent,
  scenario, threshold under each opponent-IV setting, direction, share of
  spreads that win, SP rank 1 and PvPoke-default scores, CMP label,
  form-change caveat), and the opponents not simulated for that focal (never
  shown as losses). Once that focal's SCORES file is in, "check a spread":
  the exact score of any spread in every row beside SP rank 1's. All three
  IV boxes must hold a whole number 0-15 (an empty box is refused, not read
  as 0); the result names the spread it checked.

In every detail table a focal-baits yes / no pair of the same cell and stat
whose shown numbers are all identical is one row, "bait or no bait"; pairs
that differ keep both rows. The glossary (How to read this) stays open at
the end of the page.

Editing a named meta (a Pokemon id or a usage value) turns it into a custom
meta: the picker switches to "(custom)" and drops the named meta's Source
line, so edited numbers are never attributed to that source. Each table
scrolls sideways on its own on a narrow screen. The status line and the
spread-check output are `aria-live` regions.

Usage orders focals and opponents (most used first) and is displayed; it does
not change any computed number. Files whose league, cup or bake stamps differ,
or whose opponent tables disagree, are refused with the reasons
(`compatibility_problems`). Without `DecompressionStream` the page says the
browser is too old.

Loading is progressive: the manifest, then every chosen CORE file (the report
renders as soon as they are in), then each SCORES file in turn, which enables
that focal's spread check. A failed or stale fetch (size or header CRC32
differs from the manifest) is a per-mon message; the rest still render. The
analysis and the SCORES decode both yield to the event loop every ~30 ms;
each focal's three stat sort orders are computed once; a SCORES file is
decoded whole (its CRC32 and class checks need every score), then only the
cells the per-focal tables list are kept, in that run's own model: a run made
outdated by an edit cannot overwrite the current run's cells.

## Testing locally

The page must be served over HTTP: opened as a file, it cannot fetch its
data. For example:

```
python scripts/build_meta_report_page.py --data-dir userdata/meta_export --link
python -m http.server -d userdata/dives/meta_page_test 8000
# open http://localhost:8000/meta/?meta=vegas-2027-day2
```

`python -m pytest tests/test_meta_report_js.py -q` runs the parity tests under
node (they skip without node): decoder vs `meta_export.read_core` /
`read_scores` (every plane, column and score; the same refusals on corrupted
input), analysis vs `meta_analysis.compile_meta_report` (deep-equal JSON with
types checked), the mix refusal, display rounding, the URL round trip, mon ids
and dive slugs, the pipeline on a synthetic export (incl. stale manifest
entries and an outdated run racing the current one), the page controller
through a small fake DOM (named-meta edit, spread-check input), the built
page, and the at-a-glance layer on a hand-built report (`summariseReport`
against hand-computed output covering every cell class, the bait-row
collapse, glance-before-details ordering, move names with fallback).
Tests on the real export are marked `local_artifacts`.

## Deliberately not on the page

- No interpretive prose, advice or build recommendations: only data, fixed
  labels and the definitions block.
- No `.l51` (best-buddy) variant and no limited-cup files.
- No re-simulation: the page reads the baked files only, so an opponent
  outside a focal's pool stays "not simulated".
- No multi-stat or joint rules: one threshold on one stat per cell, as in
  `meta_analysis.py`.
- No server, analytics, third-party scripts or external URLs other than the
  fixed attribution links.
