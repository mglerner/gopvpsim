# Which-build export format (JSON sidecar)

Every dive page has a "Which one to build?" section. `scripts/which_build_export.py`
writes the builds that section prints as one JSON file per (dive, moveset),
next to the page, plus a site manifest listing them. This document is the
contract for both files. The files are meant for programs (the gobattlekit
app reads them), so they carry numbers and identifiers; the only sentence-like
text is each rule as the page prints it.

Terms used below:

- IV (individual value): the 0..15 attack / defense / stamina bonus of one
  Pokemon. A *spread* is one (attack IV, defense IV, stamina IV) triple at
  its highest level under the league CP (combat power) cap.
- SP (stat product): attack x defense x HP (hit points). *SP rank 1* is the
  spread with the highest SP.
- Scenario: a shield pair (focal shields, opponent shields), labeled `"1v2"`.
- Cell: one (opponent, scenario) pair. A spread *wins* a cell when its battle
  score there is above 500.
- Decision cell: a cell that can decide a build. The opponent is within the
  top 50 of the league's PvPoke rankings (PvPoke is the reference web
  simulator, pvpoke.com) and between 2% and 98% of the spreads win the cell,
  both bounds exclusive. Cells every spread wins or loses are not decision
  cells.
- Material cell: a decision cell that no single-stat threshold of at least
  100 spreads wins more than 95% of the time. A build's material count is the
  part of its guarantee a one-stat rule would not have given.
- Build: a set of spreads the section recommends as one target. A build
  *guarantees* a cell when every member wins it.
- Preset: the section's "Build criteria" setting, which chooses the scenarios
  that count: all nine, the three even-shield ones, or 1v1 only.
- Mode: an opponent-IV setting (PvPoke default IVs or SP rank 1 IVs) combined
  with whether the focal baits shields. A dive bakes up to four.
- Family: a region grown around one notable spread that sits in no build. It
  is not a build and the page says so.

## Contract

- `format` and `version` identify the layout. Removing or renaming a key,
  changing a key's meaning or units, or changing the member-mask encoding
  bumps `version` (currently 1) in both the sidecars and the manifest.
  Adding a key does not; readers must ignore keys they do not know.
- The manifest URL and the sidecar file-name pattern below are part of the
  contract.
- The data follows the page: a re-render that changes a page's builds
  changes its sidecar. Compare `stamps` and `simulated_at` with the values a
  reader cached to tell whether a file is from a newer simulation.

## Files

| file                               | content                              |
| ---------------------------------- | ------------------------------------ |
| `<page-dir>/which_build.m<k>.json` | the builds of moveset k of that dive |
| `which_build/manifest.json`        | every sidecar on the site            |

- `<page-dir>` is the dive page's directory, e.g. `altaria-great-league`.
- `m<k>`: moveset k of the dive, the same index as in the Meta Explorer
  export's `<slug>.m<k>...pgdx` files (`docs/meta_export_format.md`).
- A moveset whose section has no builds data (its analysis failed a guard)
  has no file. A file may still carry a preset with an empty `builds` list.
- Level cap: the league-cap grid only. The best-buddy (level 51) variant of
  the section is not exported.

`which_build/manifest.json`:

```
{"format": "pogodives-which-build-manifest", "version": 1,
 "publish_id": "16 hex digits",
 "no_builds": ["<dir>/<page file>", ...],
 "files": [{"url", "page", "slug", "species", "shadow", "league", "cup",
            "moveset_index", "moveset_label", "stamps", "simulated_at",
            "bytes", "sha256", "species_id", "pgdx"}]}
```

- `publish_id` is a hash of every sidecar's and every `.pgdx` file's
  SHA-256. The same value is written into the published Meta Explorer
  manifest (`meta/data/manifest.json`, key `publish_id`), so two manifests
  with one id come from one publish. It changes whenever any listed file
  does.
- `no_builds` lists each dive page that has no sidecar because the page
  prints no builds for that moveset. A page in neither `files` nor
  `no_builds` is not a dive page of this site.
- `pgdx` is `{file, sha256}` of the matching Meta Explorer CORE file (file
  name inside `meta/data/`), or null when the export has none.
- `species_id` is repeated from the sidecar.

`url` and `page` are paths relative to the site root. `slug` is the dive slug
the Meta Explorer export uses (`Altaria_great`, `Vigoroth_great_shadow`,
`Guzzlord_great_euic2027`), so a sidecar pairs with its `.pgdx` files on
(`slug`, `moveset_index`). The manifest refuses to be written when a sidecar
of another version is on the site.

## Sidecar: top level

| key                 | meaning                                                             |
| ------------------- | ------------------------------------------------------------------- |
| `format`, `version` | `"pogodives-which-build"`; 1                                        |
| `slug`              | dive slug (see Files)                                               |
| `page`              | the page's file name inside its directory, e.g. `index.html`        |
| `species`, `shadow` | focal species name (without " (Shadow)") and shadow flag            |
| `species_id`        | PvPoke speciesId, shadow suffix included (`golisopod_shadow`)       |
| `league`, `cup`     | `"great"` / `"ultra"` / ...; limited-cup id or null                 |
| `moveset`           | `{index, label, fast, charged: [...]}`, move ids as in PvPoke       |
| `level_cap`         | `{variant: "default", max_level: null, league_max_level: 50.0}`     |
| `mode`              | the mode the builds were computed on, e.g. `"pvpoke:pogodives"`     |
| `stamps`            | `{engine_hash, gamemaster_hash, opponent_pool_hash}`, see below     |
| `simulated_at`      | `"YYYY-MM-DDTHH:MM:SS"`, see below; null if unknown                 |
| `blob`              | file name of the replay blob the page was rendered from             |
| `n_spreads`         | spreads on the grid (4096 unless the dive had an IV floor)          |
| `n_opponents`       | opponents simulated                                                 |
| `scenarios`         | scenario labels, in grid order                                      |
| `n_decision_cells`  | decision cells over all scenarios; equals `cells.length`            |
| `n_material_cells`  | how many of them are material                                       |
| `cells`             | the decision cells, see below                                       |
| `mask_encoding`     | a reminder of the member-mask layout (below)                        |
| `sp_rank1`          | `{iv: [a, d, s], level, wins_all_shields, denominator_all_shields}` |
| `presets_identical` | true when every preset selects the same builds                      |
| `presets`           | one entry per preset, see below                                     |
| `families`          | the families any preset refers to, see below                        |

`stamps` are the same hashes the Meta Explorer manifest carries, so equal
stamps mean the builds and the `.pgdx` scores come from one simulation.
`opponent_pool_hash` (12 hex digits) is not in the Meta Explorer manifest:
it hashes the opponent list with the PvPoke rank each opponent held when the
page was rendered. Ranks are read at render time and decide which cells are
decision cells, so this hash changes when the rankings do, even with equal
simulation hashes.

`level_cap.max_level` stays null for the league's own cap (its meaning in
version 1); `league_max_level` is that cap as a number, the highest level a
spread on the grid may sit at without best buddy.

`simulated_at` is when the dive wrote its replay blob, in the baking
machine's local time with no UTC offset. Use it as a date; do not compare it
across machines to the second.

`cells[i]`: `{opponent, scenario, opponent_rank, grid_win_rate, material}`.
`opponent` is the dive's display name for the opponent (it can carry a
moveset variant). `grid_win_rate` is the share of all spreads that win the
cell. Other keys refer to cells by their index in this list.

## Member mask

A set of spreads is a 4096-bit mask, 512 bytes, base64-encoded (684
characters). The bit for a spread is `index = atk_iv * 256 + def_iv * 16 +
sta_iv`, and index 0 is the most significant bit of byte 0 (so index `i` is
bit `7 - i % 8` of byte `i // 8`). The mask is over IV triples, not over rows
of any table, so it reads the same on a dive with an IV floor. The mask is
the build; a rule is a description of it and may be approximate.

## Presets

`presets[j]`:

| key                | meaning                                           |
| ------------------ | ------------------------------------------------- |
| `key`              | `"flat"`, `"even"` or `"one_one"`                 |
| `label`            | the page's label for the setting                  |
| `scenarios`        | the scenarios this preset counts                  |
| `n_decision_cells` | decision cells in those scenarios                 |
| `n_material_cells` | how many of them are material                     |
| `builds`           | the builds, in the page's order (may be empty)    |
| `wide`             | the wide region around the primary build, or null |
| `families`         | indices into the top-level `families` list        |

A preset that counts no scenario the dive simulated is absent.

A build (an entry of `builds`, or `wide`):

| key              | meaning                                                    |
| ---------------- | ---------------------------------------------------------- |
| `role`           | `"primary"`, `"fork"`, `"rank1"` or `"wide"`, see below    |
| `size`           | number of member spreads                                   |
| `members`        | member mask                                                |
| `rule`           | the rule, or null when no two- or three-stat rule fits     |
| `iv_envelope`    | only when `rule` is null: the IV box the members sit in    |
| `guaranteed`     | counts of guaranteed decision cells, see below             |
| `gives_up`       | `{n, material, cells}`: cells another build of this preset |
|                  | guarantees and this one does not                           |
| `best_member`    | the member with the most wins in this preset's scenarios   |
| `holds_sp_rank1` | whether the SP rank 1 spread is a member                   |

Roles, with the names the page prints:

- `primary` is "Build 1": the region that guarantees the most decision cells
  in the preset's scenarios.
- `fork` is "Build 2": a region that shares no spread with Build 1,
  guarantees at least one cell, and whose guaranteed cells overlap Build 1's
  by less than 80%.
- `rank1` is "Build 3 (bulk)": present only when neither of the above holds
  the SP rank 1 spread; the best region that does.
- `wide` is "Build 1 wide": a looser region that contains every member of
  Build 1 and is at least twice its size. It is not a build of its own and
  never appears in `builds`.

`guaranteed`:

| key           | meaning                                                            |
| ------------- | ------------------------------------------------------------------ |
| `in_preset`   | guaranteed decision cells in this preset's scenarios               |
| `all_shields` | guaranteed decision cells over all scenarios                       |
| `material`    | how many of `all_shields` are material                             |
| `all_modes`   | how many of `all_shields` every member also wins in every mode run |
| `n_modes`     | how many modes were run (the page's own mode included)             |
| `cells`       | indices of the `all_shields` cells, ascending                      |

`in_preset` is out of the preset's `n_decision_cells`; the other counts are
out of the top-level `n_decision_cells`.

`best_member`: `{iv: [a, d, s], level, sp_rank, wins, denominator,
wins_all_shields, denominator_all_shields}`. `wins` counts every
(opponent, scenario) the spread wins in the preset's scenarios, out of
`denominator` = scenarios counted x opponents. These are all matchups, not
only decision cells.

`iv_envelope`: `{atk: [lo, hi], def: [lo, hi], hp: [lo, hi], n_box,
n_outside}`: the smallest IV box holding every member (the `hp` pair is the
stamina IV range), the spreads inside the box, and how many of those are not
members. It is not a rule.

## Rule

| key                    | meaning                                          |
| ---------------------- | ------------------------------------------------ |
| `family`               | the rule's shape, see below                      |
| `text`                 | the rule in words, see the note below            |
| `exact`                | true when the rule selects exactly the members   |
| `n_rule`               | spreads the rule selects                         |
| `n_extra`, `n_missing` | selected non-members; members it does not select |
| `jaccard`              | overlap of the rule's set and the members, 0..1  |
| `terms`                | `[{stat, op, value, printed}]` for box rules     |
| `atk_floor`, `steps`   | for the staircase shape, else null               |
| `atk_floor_printed`    | staircase shape only; absent otherwise           |
| `trade`                | for the linear shape, else null                  |

`text` is what the page prints for box and linear rules. For a staircase it
reads "... and Def >= d(HP) [8 steps]", where the page prints "+ Def/HP
staircase (8 steps)" and a table of the steps.

Printed decimals: every `printed` / `*_printed` value is a string holding
the decimal the page shows for the number beside it (`terms[i].printed`,
`atk_floor_printed`, `steps[i].def_printed`, `trade.atk_floor_printed`,
`trade.floor_printed`, `trade.hp_weight_printed`). Parsed as a number, a
threshold's printed decimal selects exactly the spreads its exact value
does, so either may be used to test membership. `hp_weight_printed` is the
weight to six significant digits and carries no such guarantee; `text` may
pad a decimal with zeros (`196.50` for `196.5`).

Shapes:

- `single`, `two_box`, `three_box`: every `terms` entry must hold. `stat` is
  `"atk"`, `"def"` or `"hp"` (real stats at the spread's level, not IVs),
  `op` is `">="` or `"<="`.
- `atk_floor_frontier`: attack >= `atk_floor` and defense >= the `def_floor`
  of the step whose `hp` equals the spread's HP. `steps[i]` is `{hp,
  def_floor, n_members, def_shortest, def_printed}`; an HP value with no step is outside
  the rule. `def_shortest` is the shortest decimal that selects the same
  spreads at that HP, which is what the page prints.
- `atk_floor_trade`: attack >= `trade.atk_floor` and defense +
  `trade.hp_weight` x HP >= `trade.floor`. `trade.atk_floor` and
  `trade.floor` are already the printed decimals, as numbers.

When `exact` is false, show `n_extra` and `n_missing`; a percentage made from
`jaccard` rounds to 100 for a rule that still misses spreads.

## Families

`families[i]`: `{seed, size, members, rule, guaranteed, holds_sp_rank1}`.
`seed` is `{iv, level, kind}`, the notable spread the region was grown
around; `kind` is `"wins"` (most matchups won), `"score"` (highest average
battle score) or `"both"`. `rule` is never null. `guaranteed` is `{all_shields,
by_preset: {<preset key>: n}, n_modes: 1, cells}`: a family is counted on the
page's own mode only, so it has no `all_modes`, and the page prints its
`all_shields` count whatever the Build-criteria setting.

## Reference

`scripts/which_build_export.py`: `sidecar` builds one document, `pack_mask` /
`unpack_mask` are the mask codec, `build_manifest` writes the manifest
(`python scripts/which_build_export.py --site userdata/website`, run by
`scripts/publish_website.sh`).
