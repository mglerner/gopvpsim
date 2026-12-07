# Meta-report page

A static page where a reader enters a meta (a league and a list of Pokemon)
and gets the report that
`scripts/meta_analysis.py` `compile_meta_report` produces: which single-stat
thresholds decide matchups inside that meta, plus (`cmp_pairs`, a separate
function and key) pairwise charge-move priority. The page computes both in the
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
- `?league=<great|ultra|master>&mons=<mon>,<mon>,...`: an ad-hoc meta. The
  order of `mons` is the order of every list and table on the page. A `usage`
  parameter (links from before usage was dropped) is ignored, without a
  message, and is not written back.
- A mon id is the export slug without its league token, lower-cased:
  `Quagsire_great_shadow` -> `quagsire_shadow`, `Corsola_Galarian_great` ->
  `corsola_galarian`. Append `:m<k>` for moveset k of the dive (`m0`, the
  primary moveset, is the default and is never written).
- Nothing is dropped silently. A malformed token, an unknown league, an id with no export file, and an unknown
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
```

One entry per (species, shadow) pair, in the order the page lists them; any
other key (including the old `usage`) is refused. The builder adds each
entry's mon id (`mon_id(species, shadow)`, the same rule as the export slug).

## What the page shows

All text is fixed UI wording or templated from data; a small muted line under
the title says "Auto-generated from simulation data.". The first screen is
findings, the detail is below.

**Picker.** A `<details>` (`renderPickerHtml`, pure). Its summary is one
line: the named meta's title (or "Custom meta"), the league, the Pokemon as
chips (display names: the named meta's entries, else the report's names,
else the export index, else the id) and "edit". It starts open when the URL
holds no Pokemon and collapsed when it does; a re-render keeps whatever the
reader set. The body holds the instructions, the named-meta and league
selects, one id box per Pokemon, and the Source line of a named meta.

**At a glance** (`renderGlance`), computed by one pure function,
`summariseReport(report)`, a view over the compiled report (no new
analysis; the parity-pinned report structure is unchanged):

1. Headline, one sentence with four numbers and their denominators:
   IV-decided matchups (the cell has a robust threshold row) of those
   simulated (focal x opponent x 9 shield scenarios, simulated pairs only;
   pairs outside a focal's opponent pool are stated and not counted), how
   many are on charge-move priority (an attack row with CMP "both" or "one"),
   and in how many SP rank 1 loses under both opponent-IV settings.
2. Findings, one section "Matchups decided by IVs (N rows)", not collapsed:
   one row per merged finding, split into sub-sections, each its own table
   with a count, omitted when empty: "Attack thresholds" (column header
   "Attack threshold") then "Defense / HP thresholds" (column header
   "Defense / HP threshold"; the cell names the stat). Other columns:
   Pokemon (links to its detail row), wins vs (opponent and shield
   scenarios), spreads that win (the share of the focal's spreads that win,
   lowest to highest, with a small bar), SP rank 1 (glyph and text: loses,
   wins, ties, the depends wording, not in the export) and a CMP tag ("CMP"
   or "CMP, one setting"). A cell reads e.g.
   `Attack >= 116.64 (115.35 vs rank 1-IV opponent)`; a "<=" rule (spreads
   at or below win) stays in its stat's section with the "<=" printed.
   Rows where SP rank 1 loses under both opponent-IV settings
   (`highlight` in the summary) carry class `r1loss`: a tint of `--loss`
   over the background, a solid left bar and bold Pokemon name, so the
   highlight is not hue alone; a one-line key above the tables gives their
   count ("K highlighted rows: the SP rank 1 spread loses under both
   opponent-IV settings and another spread wins."). Rows are ordered by
   Pokemon in list order, then highlighted first, then by the lowest share.
   A finding merges rows of one focal and opponent with the same stat, rule,
   thresholds and rank 1 results across scenarios and baiting; its share is
   the range over every merged simulation. The section counts findings
   (rows), the headline counts matchups, so the two numbers can differ.
   There is no "combination" section: the analysis is single-stat only.

   A threshold is the best single-stat split of wins from losses (at least
   97% of spreads sorted correctly under both opponent-IV settings); it may or
   may not coincide with a damage breakpoint or bulkpoint
   (`docs/concepts.md`), and the labels say only which stat it is on.
3. Shared targets: each opponent that two or more differently named focals
   must out-attack (a robust attack rule "at or above wins"), one line: its
   pre-shadow attack under both settings, then each focal with its shield
   scenarios, CMP-tagged where the threshold is a priority one. Opponents
   with a CMP threshold come first, then more focals first. Moveset variants
   of one species count once. Omitted when nothing is shared. A focal's
   mirror match counts like any other opponent.
4. Charge-move priority between Pokemon (`renderCmp`, from `model.cmp` =
   `cmpPairs` over the loaded CORE files; Python twin
   `meta_analysis.cmp_pairs`, parity-tested). Stat arithmetic only, no
   battle scores: pre-shadow attack over every spread in the CORE file (one
   file per display name; attack does not depend on the moveset), higher
   goes first, equal is a tie. "Top spreads" are the `CMP_TOP_N` = 200
   lowest stored `sp_rank` values (ties by row; all spreads when a file has
   fewer). Per Pokemon: n, min / max, top-200 min / max, the SP rank 1 and
   PvPoke-default attack (null when that reference row is absent), the
   form-change flag. Per ordered pair (mirror included), for all spreads
   and, under `top`, top 200 vs top 200: class `always` (row min > column
   max), `never` (row max < column min) or `depends`; the spread pairs where
   the row is strictly first and where they tie; how many row spreads are
   strictly above / equal to the column's rank 1 and default attack. Also
   rank 1 vs rank 1 and default vs default (wins / ties / loses) and shared
   bins with integer counts for both Pokemon and both populations. Bin rule:
   the smallest width in 0.25, 0.5, 1, 2, 5, 10 with (max - min) / width
   <= 25 over the union of both ranges; bin k holds attack values with
   floor(v / width) = start + k. So a 10-point range uses 0.5 (20 bins), a
   20-point range 1 (20 bins).

   On the page: a matrix of row vs column Pokemon (only those with a CORE
   file; any others are named below it). Each square is a button showing
   the top-200 class by colour plus glyph (+ always first, - never first,
   ~ depends on IVs), for "depends" the share (%, integer, half up) of the
   row's top 200 spreads strictly above the column's rank 1 attack, and a
   raised glyph with the all-spreads class where it differs; the caption
   counts both. The aria-label states the classes and numbers. Beside it,
   an `aria-live` panel shows one pair (`renderCmpPanel`, rendered only when
   shown): an inline SVG with both attack distributions on one axis and the
   same bins, row Pokemon filled (`--opp-8`), column Pokemon hatched and
   outlined (`--opp-2`); each bar stacked, top 200 strongly shaded, all
   other spreads lightly shaded; the rank 1 and default markers as labelled
   vertical lines (row solid above the plot, column dashed below); then one
   templated paragraph of the numbers for both populations and both
   reference match-ups. Hover or focus shows a pair, click pins it (the
   square gets `aria-pressed`), clicking it again, the "x" control or
   Escape unpins. Before any interaction the panel shows the default pair
   (`cmpDefaultPair`): top-200 class "depends", the two distributions not
   identical (skips mirrors and shadow / regular forms of one species), the
   top-vs-top share "first plus half the ties" closest to one half; with no
   such pair, a prompt line.
5. Matchup grid: focals down, opponents across, in list order, showing only
   rows and columns with at least one IV-decided square (the rest are named
   below the grid). Each square is a 3x3 of the nine shield scenarios (focal
   shields down, opponent shields across); each mini-cell is one class, shown
   by theme colour plus a glyph: rank 1 wins (+), loses (-), ties (=, exactly
   500), depends on opponent IVs (~, the two settings differ), depends on
   baiting (b, the focal-baits yes / no rows differ; in the key only when it
   occurs), rank 1 not in the export (?, likewise), not IV-decided (plain
   track), not simulated (hatched, never a loss). Rank 1's result is read
   from the reference scores of the modes the cell's robust rows use. A square
   links to that focal's first detail row for the opponent
   (`#f<focal>-o<opp>`), or to the focal's section when it has none. The
   table has a caption with the class counts, an aria-label per square, a
   sticky row-label column and scrolls sideways in its own container; the key
   sits below it on two lines.
6. The terms pointer (SP, CMP, focal; a link to the glossary) and the
   league / bake line. Jargon on the surface carries a hover gloss (`title`).

**Details**, each a `<details>` collapsed by default whose summary says what
it holds and how many rows (a link into one, from the glance or a shared
URL hash, opens it):

- The meta as entered: species, shadow, the moveset used as focal,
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

Editing a named meta (a Pokemon id) turns it into a custom
meta: the picker switches to "(custom)" and drops the named meta's Source
line, so edited numbers are never attributed to that source. Each table
scrolls sideways on its own on a narrow screen. The status line and the
spread-check output are `aria-live` regions.

There is no usage weighting anywhere: focals and opponents are in the order
the meta lists them. Files whose league, cup or bake stamps differ,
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
against hand-computed output covering every cell class, the findings and
their order, shared targets needing two different focals; the bait-row
collapse; the CMP pairs vs `meta_analysis.cmp_pairs` on hand-built tables,
decoded synthetic cores and the real exports; the CMP matrix, its placement
and the lazy pair panel's shared bins, stacking and numbers; the panel's
hover / pin / Escape / close behaviour through the fake DOM; headline and the merged findings tables (highlight on exactly the
rank-1-loses rows) before the grid and every detail section;
the grid dropping empty rows and columns and naming them; the picker
collapsed with a meta and open without; old `usage=` links; move names with
fallback).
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
