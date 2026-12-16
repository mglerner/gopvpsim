# Meta-report page (public name: Meta Explorer)

Published as "Meta Explorer" at `meta/` on the site, listed on the index
under the Matchup Web. The bake chain builds it (`overnight_redive.sh`, step
"Building Meta Explorer": `meta_export.py --all --verify`, then this
page's builder with `--out userdata/website/meta`). A bare address opens the
first named meta.

A static page where a reader enters a meta (a league and a list of Pokemon)
and explores, pair by pair, where IVs (individual values) change something
inside that meta: charged attack priority, fast-move damage steps and the
single-stat thresholds that `scripts/meta_analysis.py`
`compile_meta_report` finds in the simulated battles. Everything is computed
in the browser from the `.pgdx` export files (format:
`docs/meta_export_format.md`); there is no server-side code.

Terms used here:

- Focal: the Pokemon a dive (and its export file) is about; its opponents
  are the dive's opponent pool.
- Spread: one attack / defense / stamina IV (0..15) triple at its best level
  under the league CP (combat power) cap.
- SP (stat product): attack x defense x HP (hit points). SP rank 1 is the
  spread with the highest SP; "top 200" is the 200 spreads with the highest
  SP.
- CAP (charged attack priority): on a same-turn charged-move tie the higher
  pre-shadow attack goes first.
- Fresh 1v1: one simulated battle from full HP, zero energy and the stated
  shields; no switching or energy carry-over.
- CORE / SCORES file: the two `.pgdx` files per focal and moveset (win /
  tie / loss planes and reference scores; every exact score).

## Files

| file                                 | role                                                                           |
| ------------------------------------ | ------------------------------------------------------------------------------ |
| `scripts/meta_report_engine.js`      | data layer (namespace `MR`): decoder, analysis ports, URL state, pipeline      |
| `scripts/meta_report_common.js`      | shared view helpers (`MRV`): meta table, threshold tables, glossary, sprites   |
| `scripts/meta_report_landing.js`     | masthead, headline tiles, attack ladder, matrix, selection bar, storylines     |
| `scripts/meta_report_pair.js`        | the pair card: CAP chart, damage per hit, shield grid, pair rules              |
| `scripts/meta_report_mine.js`        | "My Pokemon": copies by IV, copy cards, rulers, per-opponent table             |
| `scripts/meta_report_app.js`         | the DOM controller (`startPage`): URL state, routing, events, keyboard         |
| `scripts/meta_report_*.css`          | page, landing, pair and mine styles (after the site theme CSS)                 |
| `scripts/build_meta_report_page.py`  | writes `<out>/index.html`, stages `<out>/data/` and `<out>/sprites/`           |
| `metas/<id>.toml`                    | named metas, embedded in the page at build time                                |
| `tests/test_meta_report_*.py`        | node-run tests: parity with the Python references, views, the controller       |
| `tests/meta_report_fakedom.js`       | the small fake DOM the controller tests drive the built page with              |
| `tests/data/meta_report_strings.txt` | every sentence of 4 or more words the page's JS can show (the public-text pin) |

The builder inlines the JS files in that order (engine, common, landing,
pair, mine, app) into one `<script>`, and the CSS files into the `<style>`
after `theme_css()`; it refuses a file containing `</script` or `</style`.
Every view file is a set of pure string renderers over one context object
(`ctx`: model, index, facts, summary, view, cfg) and loads under node with
`require()`; the controller only starts when a document with the page's
`meta-config` block exists.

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
- Rebuilding replaces `<out>/index.html`, `<out>/data` and `<out>/sprites`;
  it never writes inside the export directory.
- With `--data-dir` it also stages one sprite per species the page can show
  (the plain-league default CORE files' species and their opponents) into
  `<out>/sprites/{key}.png`, from the local sprite cache
  (`~/Documents/gopvpsim_cache/sprites/`, the one `gopvpsim.data` fills; the
  builder never fetches): `{key}.png`, else `{key}-home.png`, where key is
  `species_id(species)` with `_` -> `-`. Each is cropped, padded square and
  downscaled with Pillow to 128 x 128 with a 128-color palette (about 4 KB;
  the Vegas meta's 12 distinct sprites are 49 KB). Without Pillow the cached
  file is copied as is, with a warning. The config's `sprites` maps species
  to the staged path; a species without one (or every species, with
  `--no-sprites`) shows its first three letters in the sprite disc, as does
  an image that fails to load.
- With `--data-dir` the page config also carries `damageData`, the static
  move and type table the damage steps need (see Damage steps), for the
  species and moves the directory's CORE files name (about 27 KB for the
  whole current export). Without `--data-dir` it is `null` and the page
  computes no damage steps. A page built against one export and served with
  another may lack a move or species: the damage steps then stay off
  (`model.damageError` names the missing entry); the rest of the report is
  unaffected.

## Staging data

The page fetches `data/manifest.json` (with `cache: 'no-cache'`) and then the
files it names, relative to the page. Data is whatever the export directory's
manifest lists: run `scripts/meta_export.py` (which rewrites the manifest
last), then rebuild or re-stage. The page uses the files at the default
level cap (`variant` `default`); the `.l51` best-buddy files are not offered.
A limited cup's files (`cup` set) are indexed apart from the plain league
files of the same league (`scopeKey`: `great` vs `great/euic2027`), so a
meta is either a league meta or a cup meta and never mixes the two.

## URL contract

The address bar is the state, written with `history.replaceState` (no
history entries), so copying the URL always reproduces the view. The meta
keys come first:

- `?meta=<id>`: a named meta from `metas/<id>.toml`.
- `?league=<great|ultra|master>&mons=<mon>,<mon>,...`: an ad-hoc meta. The
  order of `mons` is the order of every list on the page. `&cup=<cup key>`
  after the league picks that cup's files (the picker has no cup control:
  a cup meta is reached through a named meta, and editing it keeps the cup). A `usage`
  parameter (links from before usage was dropped) is ignored, without a
  message, and is not written back.
- A mon id is the export slug without its league token (and, for a cup
  file, the cup token after it), lower-cased:
  `Quagsire_great_shadow` -> `quagsire_shadow`, `Corsola_Galarian_great` ->
  `corsola_galarian`, `Hydreigon_great_euic2027_shadow` -> `hydreigon_shadow`. Append `:m<k>` for moveset k of the dive (`m0`, the
  primary moveset, is the default and is never written).

Then the view keys (`parseView` / `serializeView`), all optional:

| key       | values                | meaning                                                    |
| --------- | --------------------- | ---------------------------------------------------------- |
| `pair`    | `<id>` or `<id>,<id>` | slot A (and B)                                             |
| `cell`    | `0v0` .. `2v2`        | selected shield scenario, A's shields first (needs `pair`) |
| `setting` | `rank1`               | opponent-IV setting; absent = PvPoke default IVs           |
| `play`    | `pvpoke`, `pogodives` | the play shown (written once chosen); see below            |
| `hist`    | `top`                 | CAP chart population; absent = all 4096 spreads            |
| `mode`    | `mine`                | My Pokemon                                                 |
| `mon`     | `<id>`                | the My Pokemon subject (implies `mode=mine`)               |
| `ivs`     | `a-d-h,a-d-h,...`     | copies (needs `mon`); at most 6                            |
| `cmp`     | `B` (a copy letter)   | the copy compared in My Pokemon                            |

The play (PLAN2 P5): when every file of the meta carries both plays
(PvPoke play and the PoGoDives strat, docs/meta_export_format.md
"Plays"), the masthead has a play switch; the report is compiled on the
play shown. The play asked for is `play=` in the query, else `#play=` in
the hash (the dive pages' link form), else localStorage `pgd.play` (the
dive pages' key), else the files' `default_policy` (the strat when every
file says so). A choice is stored under `pgd.play` and written as
`play=`. When every file's `tier_diff` counts are 0 the switch is a
sentence. Files with no play in common are refused.

Nothing is dropped silently: a malformed token, an unknown league, an id
with no export file, an unknown moveset and each invalid view key show a
message in the status line, and an invalid view key is left out of the URL
written back. A mon with no export file of its own is still used as an
opponent when a loaded file's opponent table has it ("shown as an opponent
only"); otherwise it is reported as unknown.

Links to the page before the redesign keep working: their hash is mapped
once on load and then removed: `#f{fi}-o{oi}` opens that pair,
`#focal-{fi}` opens My Pokemon for that focal, `#findings`,
`#findings-attack`, `#findings-defhp` and `#how-to-read` scroll to those
sections, and the old section anchors (`#cmp`, `#mgrid`, `#shared`,
`#detail-targets`) open the landing view.

## Named metas

`metas/<id>.toml`, validated by `build_meta_report_page.load_meta`:

```
id = "vegas-2027-day2"          # must equal the file name; [a-z0-9-]
title = "2027 Las Vegas regional, day 2"
league = "great"                # great | ultra | master
cup = "euic2027"                # optional: a cup of that league with dives (CUP_REGISTRY)
source = "Top 12 Pokemon, ..."  # optional, one short factual line

[[entries]]
species = "Quagsire"            # gamemaster species name, e.g. "Corsola (Galarian)"
shadow = true                   # optional, default false
```

One entry per (species, shadow) pair, in the order the page lists them; any
other key (including the old `usage`) is refused. The builder adds each
entry's mon id (`mon_id(species, shadow)`, the same rule as the export slug).
A meta with `cup` reads only that cup's files, links the cup's dive pages
(`<species>-<cup>-cup`), and is listed after the league metas, so a bare
address still opens a league meta.

## What the page shows

All text is fixed UI wording or templated from data (the sentences are
pinned in `tests/data/meta_report_strings.txt`); the footer says
"Auto-generated from simulation data.". Every number that depends on the
opponent-IV setting names it ("vs PvPoke-default ..." / "vs SP-rank-1-IV
..."). The page has four states, chosen by the URL:

**Landing** (a meta, no `pair`, no `mon`): the masthead (title, league,
"Change meta", the setting switch, My Pokemon, copy link), four
headline tiles (`headlineCounts`), the attack ladder (one row per Pokemon:
the pre-shadow attack of every spread, top 200 strong, coin-flip partners,
attack-threshold marks), the n x n matrix (each cell a button: CAP race,
fast-move damage steps in the row's top 200 as dots and in the column's as
rings after them, IV-decided scenarios, "!" where SP rank 1 loses), the
selection bar with a typeahead, and the storylines
(`selectStorylines`), each a button that opens its pair.

On wide screens (`meta_report_wide.css`) a divider between the matrix
column and the card resizes the column: drag it or use the arrow keys;
double-click (or Enter) fits the whole matrix at full-size cells, again
resets. The width persists in localStorage (`pogo-meta-split`).

**Pair** (`pair=a,b`): the selection bar on top, the pair card
(`renderPairCard`, an `aria-live` region) beside the matrix and ladder (below
them on narrow screens): the quotable line with Copy, who throws first (the
shares and an overlapping attack histogram, top 200 or all spreads), damage
per hit both ways, the 3 x 3 shield grid of fresh 1v1s with that scenario's
rule cards, and the pair's IV threshold rows. One Pokemon (`pair=a`) fills
slot A and waits for B.

**My Pokemon** (`mode=mine`): without `mon` a chooser of the meta's
Pokemon; with it, the hero block, up to six copies entered as IVs
(`2-14-7`, `2/14/7`, ...), a copy card per copy plus SP rank 1 and the
PvPoke default, attack and defense rulers against every opponent, and the
per-opponent table. Copies are also kept in `localStorage`
(`pogo-meta-ivs`, keyed by league and mon); they are restored only by the
"Restore saved copies" button, never silently. "Show exact scores" fetches
that Pokemon's SCORES file (the only time the page loads one).

Under every state the detail section (`renderDetail`): the IV threshold
tables ("Attack thresholds", "Defense / HP thresholds"; rows where SP rank 1
loses under both opponent-IV settings are highlighted with a tint, a left
bar and bold name, not hue alone; each row's Pokemon is a button opening
that pair and scenario), the meta as entered (a `<details>`, open when a mon
has a problem: species, shadow, movesets, dive page link, per-mon status),
How to read this (the glossary) and the league / bake line.

The "?" buttons open a small popover with the term's fixed definition;
Escape or Close dismisses it and focus returns to the button. The matrix is
a grid with a roving tab stop (arrow keys, Home / End); SVG rows and markers
with `role="button"` act on Enter and Space. The status line is an
`aria-live` region. The site theme picker stays in the top right corner as
on every pogodives page.

Loading is progressive: the manifest, then every chosen CORE file; the first
paint (tiles 2 and 3, ladder, matrix CAP and damage dots, the pair card's
CAP and damage sections) needs only those (`onPairs`); the report (tiles 1
and 4, "!", thresholds, storylines, shield grid) paints when the analysis is
done (`onReport`). A failed or stale fetch (size or header CRC32 differs
from the manifest) is a per-mon message; the rest still render. A run made
outdated by an edit cannot paint or store anything. Files whose league, cup
or bake stamps differ, or whose opponent tables disagree, are refused with
the reasons (`compatibility_problems`). Without `DecompressionStream` the
page says the browser is too old.

Editing a named meta in the picker turns it into a custom meta (the picker
switches to "(custom)" and drops the Source line), so edited numbers are
never attributed to that source. There is no usage weighting anywhere.

## Damage steps (shown in the pair card, the matrix dots and My Pokemon)

`meta_analysis.damage_steps(files, static)` and its port
`damageSteps(cores, staticData)` (stored as `model.damage` by `runMeta`,
after `cmpPairs`) give, for every ordered pair of the meta's Pokemon (one per
display name, its first file, as for CAP) and each move, the distinct damage
values per hit across one side's spreads. It is per-hit arithmetic,
`floor(K * atk / def) + 1` with gopvpsim's float32 constants and operand
order (`gopvpsim.moves.damage_constant`), independent of the simulated
battles: a damage step does not imply that any battle outcome changes.

- bulk (bulkpoint) view: the defender's spreads vary; the attacker is fixed
  at each opponent-IV setting of the opponent table and uses its
  opponent-table moveset. The stat is effective defense (`spread.def`).
- break (breakpoint) view: the attacker's spreads vary and it uses its dive
  moveset (the CORE header's moveset label); the defender is fixed at each
  opponent-IV setting. The stat is EFFECTIVE attack (`spread.atk`,
  shadow-adjusted), not the pre-shadow `raw_atk` that CAP compares. Every
  entry carries `stat` (`effective_def` / `effective_atk`) and
  `stat_column` so the two cannot be confused.

Per entry and setting: `damage` (in order of increasing varied stat),
`min_stat` (the smallest stat among the varied side's actual spreads at
which each value is dealt, exact floats; the first is the population
minimum), `n_all` / `n_top` (spreads at each value, over all and over the
top 200 by stat-product rank, the CAP rule), the damage of the SP rank 1 and
PvPoke-default spreads (`null` when the row is absent) and `fixed_stat`. A
Pokemon that no file lists as a plain opponent has no fixed-side stats or
opponent moveset, so it is only ever the varied side. Shadow multipliers are
already inside the stored effective stats (checked against gopvpsim's
`Pokemon` and `BattlePokemon` in `tests/test_meta_analysis.py`).

The static table (`damage_static_data`): per species its types, Mega Level
and gamemaster form-change trigger; per move its kind, type, power, turns
and mega-move flag; the type chart and the damage constants. Python computes
from the same table so the parity tests cover it.

Form changers (`form_change` true on the entry when either side's export
flag is set, the CAP convention): every number uses the stored form's stats
and types and the listed moves, at stat stage 0. Not covered: Cramorant's
Gulp Missile, Morpeko's Aura Wheel after its first throw (the type
toggles), Aegislash's stats after a form swap, Minior's other form,
Mimikyu's Disguise and its lowered defense after it breaks, and stat stages
for everyone. `form_change_status` says how far a flagged entry holds:

- `starting_form`: the number is what the battle deals until a form change.
- `not_dealt_at_start`: the stored stats cannot give the damage dealt at
  the start of a battle: Aegislash (Shield)'s charged moves (they resolve
  in Blade form, with Blade attack), anything involving Minior (Core) (it
  starts the battle as Meteor) and charged moves into Mimikyu (the first
  unshielded one is absorbed, later ones land at a lowered defense). A page
  must not show these as plain values.

The export's `form_change` flag is true for Minior (Core only) too (its
entry has a `formChange` key with no trigger); its status is
`starting_form`, which is right: it stays in Core form.

## Testing locally

The page must be served over HTTP: opened as a file, it cannot fetch its
data. For example:

```
python scripts/build_meta_report_page.py --data-dir userdata/meta_export --link
python -m http.server -d userdata/dives/meta_page_test 8000
# open http://localhost:8000/meta/?meta=vegas-2027-day2
```

The tests run under node (they skip without it):

- `tests/test_meta_report_js.py`: the engine against its Python references:
  decoder vs `meta_export.read_core` / `read_scores` (the same refusals on
  corrupted input), `compileMetaReport`, `cmpPairs`, `damageSteps`,
  `pairFacts`, `headlineCounts`, `selectStorylines`, `quotableLines`,
  `copyLines` vs `meta_analysis` (synthetic and, marked `local_artifacts`,
  real exports), the URL keys, the pipeline on a synthetic export (stale
  manifest entries, an outdated run racing the current one, SCORES on
  demand), `renderDetail` on a hand-built report, the split-file interface
  and the builder.
- `tests/test_meta_report_landing.py`, `_pair.py`, `_mine.py`: the view
  renderers' rendered strings and SVG.
- `tests/test_meta_report_app.py`: the built page (from a two-species
  synthetic export) driven through `tests/meta_report_fakedom.js`: first
  paint before the report and without SCORES, matrix tap, arrow keys, shield
  cell and swap, setting switch, histogram toggle, the popover and Escape,
  typeahead, SVG rows on Enter, My Pokemon
  copies and `localStorage`, "Show exact scores" (exactly one SCORES
  file), the picker, reloads from each URL, old hash links, invalid view
  keys and the sprite fallback; sprite staging; the public-text pin, no
  British spellings, no stubs or replaced-UI code.

## Deliberately not on the page

- No interpretive prose, advice or build recommendations: only data, fixed
  labels, templated sentences and the definitions block.
- No 3v3, switching or energy carry-over: every battle is a fresh 1v1.
- No `.l51` (best-buddy) variant.
- No re-simulation: the page reads the baked files only, so an opponent
  outside a focal's pool stays "not simulated".
- No multi-stat or joint rules: one threshold on one stat per cell, as in
  `meta_analysis.py`.
- No server, analytics, third-party scripts or external URLs other than the
  fixed attribution links.
