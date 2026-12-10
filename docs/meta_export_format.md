# Meta export format (.pgdx)

`scripts/meta_export.py` turns each dive's replay blob into small binary files
that a static page can fetch and decode in the browser, so the page can build a
meta report without the simulator. This document is the contract: it is meant
to be precise enough to write the JavaScript decoder from it alone. The Python
reference decoders are `read_core` / `read_scores` in `scripts/meta_export.py`;
the reference analysis over decoded files is `scripts/meta_analysis.py`.

Terms used below:

- IV (individual value): the 0..15 attack / defense / stamina bonus of one
  Pokemon. A *spread* is one (attack IV, defense IV, stamina IV) triple at
  its highest level under the league CP (combat power) cap.
- SP (stat product): attack x defense x HP (hit points). *SP rank 1* is the
  spread with the highest SP.
- CMP (charge-move priority): when both sides throw a charged move on the same
  turn, the side with the higher *pre-shadow* attack goes first. Shadow
  Pokemon get an attack multiplier that CMP ignores, so the export stores the
  pre-shadow attack separately.
- Score: PvPoke's battle rating, an integer 0..1000 (PvPoke is the reference
  web simulator, pvpoke.com). `> 500` win, `== 500` tie, `< 500` loss.
- Scenario: a shield pair (focal shields, opponent shields), labeled `"1v2"`.
- Mode: an opponent-IV setting plus whether the focal baits shields:
  `pvpoke`, `pvpoke:nobait`, `rank1`, `rank1:nobait`. `pvpoke` opponents use
  PvPoke's default IVs, `rank1` opponents their SP rank 1 IVs.
- Cell: one (opponent, scenario) pair.
- CRC32: the zlib / IEEE 802.3 CRC-32 (reflected polynomial `0xEDB88320`,
  initial value `0xFFFFFFFF`, final XOR `0xFFFFFFFF`), as an unsigned 32-bit
  integer. In JavaScript keep it unsigned with `>>> 0`.
- zlib stream: RFC 1950 deflate with a 2-byte header and an Adler-32 trailer.
  The browser inflates it with `new DecompressionStream('deflate')`.
- LE: little-endian. Every multi-byte number in a file is LE.
- GPXR: the outcome-code encoding of the SCORES file (described below).

Nothing in the format needs `crypto.subtle`, Node, or an HTTPS (secure)
context: integrity checks are CRC32, compression is plain zlib.

## Files

One export directory holds, per (dive, moveset, level-cap variant):

| file                                   | content                                           |
| -------------------------------------- | ------------------------------------------------- |
| `<slug>.m<k>[.l51].core.<sha8>.pgdx`   | spread table, opponent table, win/tie/loss, refs  |
| `<slug>.m<k>[.l51].scores.<sha8>.pgdx` | every score, exact; needs its CORE file to decode |
| `manifest.json` (one per directory)    | every file, with identity, size, SHA-256, stamps  |

- `<slug>` is the replay blob's slug, e.g. `Melmetal_great`,
  `Vigoroth_great_shadow`, `Aegislash_Shield_great`. A limited-cup dive
  carries its cup after the league (`Guzzlord_great_euic2027`,
  `Hydreigon_great_euic2027_shadow`), so it never shares a slug with the
  plain league dive of the same species.
- `m<k>`: moveset k of the dive, in the blob's `moveset_data` order. `m0` is
  the dive's primary moveset. `--movesets all` (the default) writes every
  moveset.
- `.l51`: the best-buddy variant (level cap 51). Written only when the blob
  has the level-51 arrays and its `best_buddy` record says `noop: false`.
  Otherwise the default file already answers the best-buddy question.
- `<sha8>`: the first 8 hex digits of the file's SHA-256 (content-hashed
  names, safe to cache forever). The manifest also carries the full SHA-256;
  decoders do not need it.
- Exporting a slug replaces every earlier file of that slug in the directory.
  All of a slug's files are built (and verified) in memory first, so a failed
  export leaves the earlier files untouched. Files are written to a temporary
  name and renamed into place; the manifest is written last, also atomically.

`manifest.json`:

```
{"format": "pgdx-manifest", "version": 1,
 "files": [{"file", "kind": "core"|"scores", "league", "cup", "slug",
            "species", "shadow", "moveset_index", "moveset_label",
            "variant": "default"|"l51", "bytes", "sha256", "stamps",
            "header_crc32", "core_file"}]}
```

`core_file` is null for CORE files and names the paired CORE file for SCORES
files. `header_crc32` is the file's header CRC32 (see Container).

## Container (both kinds)

```
offset  size     content
0       4        magic, ASCII "PGDX"
4       u32      container version = 1
8       u32      HS = stored (compressed) header length in bytes
12      u32      HR = header JSON length in bytes after inflating
16      u32      CRC32 of the inflated header JSON bytes
20      HS       header: zlib stream of UTF-8 JSON (in practice pure ASCII)
...     0-7      zero padding; data0 = 20 + HS rounded up to a multiple of 8
data0   ...      sections, each a zlib stream, each followed by zero padding
                 to a multiple of 8 bytes
end-8   u32      total file length in bytes (including this trailer)
end-4   4        ASCII "PEND"
```

A decoder checks, in this order, and rejects the file on any failure:

1. length >= 28 and bytes 0..3 are `PGDX`;
2. the last 4 bytes are `PEND` and the u32 before them equals the file
   length. This catches truncation before anything is inflated;
3. container version is 1;
4. `20 + HS <= length - 8`; the header inflates to exactly HR bytes whose
   CRC32 matches; the JSON parses;
5. `data0 + header.data_bytes + 8 == length`;
6. for each entry of `header.sections`: its bytes lie inside the data
   region, inflate to exactly `raw_bytes` bytes, and their CRC32 equals
   `crc32`;
7. every padding byte (between the header stream and data0, after each
   section stream, and before the trailer) is zero;
8. `header.format` / `header.version` are the expected kind (`pgdx-core` or
   `pgdx-scores`, version 1), and every section the kind needs is present
   (a missing one is a format error, not a crash).

Each `header.sections` entry:

| key            | meaning                                                  |
| -------------- | -------------------------------------------------------- |
| `name`         | section name, e.g. `spread.raw_atk`, `outcomes`, `codes` |
| `dtype`        | `u8`, `u16`, `i16`, `u32`, `f64` (LE), `bits`, or `gpxr` |
| `shape`        | array shape, C order (last index fastest)                |
| `offset`       | byte offset of the stored stream, counted from data0     |
| `stored_bytes` | length of the zlib stream (padding not included)         |
| `raw_bytes`    | length after inflating                                   |
| `crc32`        | CRC32 of the inflated bytes                              |

`bits`: the last shape dimension is a bit count. Each row (every index of the
leading dimensions) is packed most-significant-bit first (bit 7 of a row's
first byte is column 0) and padded with zero bits to a whole byte, so
`raw_bytes = product(shape[:-1]) * ceil(shape[-1] / 8)`. Rows are padded
individually; this matters when `n_spreads` is not a multiple of 8. A reader
rejects a row whose padding bits are not all zero (they would otherwise be
counted as wins by a reader that counts bits a byte at a time).

`gpxr`: an opaque byte string whose layout is given under SCORES file.

Floats in the JSON header are written as the shortest decimal that round-trips
(Python `repr`), so `JSON.parse` yields the identical IEEE-754 double. Float
arrays that matter for comparisons (spread stats) are stored as `f64`
sections, never recomputed.

## Header fields common to both kinds

| key                   | meaning                                                                                                                                                                                                                         |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `format`, `version`   | `"pgdx-core"` or `"pgdx-scores"`; 1                                                                                                                                                                                             |
| `kind`                | `"core"` or `"scores"`                                                                                                                                                                                                          |
| `slug`                | dive slug (see Files)                                                                                                                                                                                                           |
| `league`, `cp_cap`    | `"great"` / `"ultra"` / ...; 1500 / 2500 / ...                                                                                                                                                                                  |
| `cup`                 | limited-cup id, or null for a plain league dive                                                                                                                                                                                 |
| `species`, `shadow`   | focal species name (without " (Shadow)") and shadow flag                                                                                                                                                                        |
| `focal`               | `{form_change: bool, base_stats: {atk, def, hp}}`                                                                                                                                                                               |
| `moveset`             | `{index, label, is_primary, all_labels: [...]}`                                                                                                                                                                                 |
| `level_cap`           | `{variant: "default" \| "l51", max_level: null \| 51.0}`                                                                                                                                                                        |
| `stamps`              | `{engine_hash, gamemaster_hash, source}`, see Stamps                                                                                                                                                                            |
| `blob`                | `{file, bytes, sha256}` of the source replay blob                                                                                                                                                                               |
| `opponent_pool_label` | the dive's description of its opponent pool                                                                                                                                                                                     |
| `n_spreads`           | n, number of spread rows (4096 unless the dive had an IV floor)                                                                                                                                                                 |
| `n_opponents`         | number of opponents                                                                                                                                                                                                             |
| `n_scenarios`         | number of shield scenarios (9 in every current dive)                                                                                                                                                                            |
| `n_modes`             | number of modes                                                                                                                                                                                                                 |
| `cell_order`          | always opponent-major: `cell = opponent * n_scenarios + scenario`                                                                                                                                                               |
| `scenarios`           | `[{index, focal_shields, opponent_shields, label}]`                                                                                                                                                                             |
| `modes`               | `[{index, name, opp_iv_setting, focal_baits}]`                                                                                                                                                                                  |
| `omitted_modes`       | names of blob modes left out: policy-tier overlays (`...:pogodives`, the strat tier some dives bake beside the PvPoke-policy modes). Every file carries the PvPoke-policy modes only, so mode sets stay comparable across dives |
| `mode_opp_iv_setting` | explicit `{mode name: "pvpoke" \| "rank1"}`; nobait modes use the IVs                                                                                                                                                           |
|                       | of their bait mode                                                                                                                                                                                                              |
| `opponent_names`      | opponent display names, in the dive's order                                                                                                                                                                                     |
| `win_rule`            | `"win = score > 500, tie = score == 500, loss = score < 500"`                                                                                                                                                                   |
| `sections`            | section table (Container)                                                                                                                                                                                                       |
| `data_bytes`          | total length of the section region (Container)                                                                                                                                                                                  |

Look opponents up by name, never by position across files: two focals' files
list different opponents in different orders. An opponent absent from a file
was not simulated for that focal; show it as missing, never as a loss.

`focal.form_change` (and `opponents[o].form_change` in CORE) is true when the
species' gamemaster entry has a `formChange` field: Aegislash, Morpeko,
Minior, Cramorant, Mimikyu and so on. Their attack can change mid-battle, so
a CMP label computed from the starting-form attack needs a caveat.

## CORE file

Extra header fields:

- `opponents`: one object per opponent, in `opponent_names` order:
  `{index, name, species, shadow, variant, form_change, moveset: [fast,
  [charged, ...]], by_iv_setting: {pvpoke: S, rank1: S}}` with each `S =
  {ivs: [a, d, s], level, cp, hp, raw_atk, atk, def}`. `raw_atk` is the
  pre-shadow attack `(base_atk + atk_iv) * CPM[level]` (CPM: the CP
  multiplier of a level), `atk` / `def` the shadow-adjusted stats, `hp` the
  max HP the scores were computed with. Built with the simulator's own path
  (variant registry, then `variant_ivs` / `resolve_opp_ivs`, then
  `Pokemon.at_best_level`). An `(atk-weighted)` opponent whose shared spread
  is not in the blob's threshold registry is refused, not given default IVs.
- `references`: `[{name: "sp_rank_1", ivs, row}, {name: "pvpoke_default",
  ivs, gamemaster_level, row}]`, in `ref_scores` order. `row` is the spread
  row holding those IVs, or null when the file has no such row (IV floor).
  For the l51 variant SP rank 1 is ranked under the level-51 cap.

Sections:

| name              | dtype | shape                            | content                                |
| ----------------- | ----- | -------------------------------- | -------------------------------------- |
| `spread.atk_iv`   | u8    | [n]                              | attack IV                              |
| `spread.def_iv`   | u8    | [n]                              | defense IV                             |
| `spread.hp_iv`    | u8    | [n]                              | stamina IV                             |
| `spread.level_x2` | u8    | [n]                              | 2 x level (e.g. 101 = level 50.5)      |
| `spread.cp`       | u16   | [n]                              | CP                                     |
| `spread.hp`       | u16   | [n]                              | max HP                                 |
| `spread.atk`      | f64   | [n]                              | effective attack (shadow-adjusted)     |
| `spread.def`      | f64   | [n]                              | effective defense (shadow-adjusted)    |
| `spread.raw_atk`  | f64   | [n]                              | pre-shadow attack (what CMP compares)  |
| `spread.sp_rank`  | u16   | [n]                              | SP rank among all IV triples, 1 = best |
| `outcomes`        | bits  | [n_opp, n_scen, 2, n_modes, n]   | plane 0: win, plane 1: not-loss        |
| `ref_scores`      | i16   | [n_refs, n_modes, n_opp, n_scen] | exact scores of the reference spreads  |

Spread rows keep the blob's order and every row carries its own IVs; nothing
may assume rows are in IV order or that n is 4096. `spread.atk`, `spread.def`,
`spread.hp`, `spread.cp` and the level are copied bit-for-bit from the blob;
the exporter checks them against gopvpsim (`iv_rank`) and refuses on any
difference.

Win / tie / loss of spread i in (mode m, opponent o, scenario s): `win =
outcomes[o][s][0][m][i]`, `notloss = outcomes[o][s][1][m][i]`; class =
`win + notloss` (0 loss, 1 tie, 2 win). `win` set with `notloss` clear is
invalid. `ref_scores` holds -1 where the reference row is null.

## SCORES file

Extra header fields:

- `core_file`: the paired CORE file's name;
- `core_header_crc32`: the CRC32 stored at offset 16 of the paired CORE file.
  A decoder must require it to equal the CORE file's value (and the other
  common header fields to be equal) before decoding;
- `order_keys`: `[null, "dah", "adh", "dha", "hda", "ahd"]`;
- `codes`: one entry per mode, in mode order: `{mode, ref, escapes,
  n_palette, stream_cells}`. `ref` is null or the name of an EARLIER mode
  this one is coded against;
- `decoded_scores_crc32`: CRC32 of all decoded scores as i16 LE in
  `[mode][opponent][scenario][spread]` order. A decoder must check it.

One section, `codes` (dtype `gpxr`), whose inflated bytes are, with C =
n_opponents x n_scenarios cells in cell order (`k = o * n_scenarios + s`)
and n = n_spreads:

```
for each mode M in header.modes order:
    u8[C]          kind[M][k]   bits 0-2: order id (0..5); bit 3: delta flag;
                                bits 4-7 must be 0
    u8[C]          Km1[M][k]    palette size minus 1 (K = Km1 + 1, 1..256)
    u16[sum K]     palette[M]   each cell's K codes, cells in cell order
for k in 0 .. C-1:
    for each mode M in header.modes order:
        if K[M][k] > 1:  u8[n]  stream of cell (M, k)
```

The section must end exactly after the last stream.

Decoding cell (M, k):

1. `p` = the K codes of the cell. If K = 1, every row's code is `p[0]`.
2. Otherwise read the n-byte stream `t`. With the delta flag set,
   `v[j] = (t[0] + ... + t[j]) mod 256`; otherwise `v = t`.
3. Take the spread order `ord` with id `kind & 7` (see Orders) and set
   `idx[ord[j]] = v[j]` for j = 0..n-1. Each `idx` value must be < K.
4. `code[i] = p[idx[i]]`.
5. If the mode has a `ref` and `code[i] == 0xFFFF`, replace it with the ref
   mode's code at the same (cell, row).

### Orders

Order 0 is row order (`ord[j] = j`). Order ids 1..5 name the letters of
`order_keys[id]`: three sort keys over the CORE file's spread columns, `a` =
`spread.atk`, `d` = `spread.def`, `h` = `spread.hp`. `ord` lists the rows
sorted ascending by the first key, then the second, then the third, then the
row index. The keys are stored values, compared as numbers: no arithmetic, so
every engine gets the same order.

### Outcome codes and scores

A code is `class << 12 | value` (value = low 12 bits). With FH = the spread's
`spread.hp` and OH = the opponent's `by_iv_setting[mode_opp_iv_setting[M]].hp`
from the CORE header:

| class | meaning                           | score                                        |
| ----- | --------------------------------- | -------------------------------------------- |
| 0     | tie (value must be 0)             | 500                                          |
| 1     | win; value D = focal damage taken | `floor(500 * OH / OH + 500 * (FH - D) / FH)` |
| 2     | loss; value G = damage dealt      | `floor(500 * G / OH + 500 * 0 / FH)`         |
| 3     | escape; value = the score itself  | value                                        |

Any other class (other than the 0xFFFF reference marker of step 5) is
invalid. Evaluate the formulas in IEEE-754 doubles, operators left to right
exactly as written (this is `battle.py`'s `pvpoke_score`); all inputs are
integers, so `Math.floor(500 * OH / OH + 500 * (FH - D) / FH)` in JavaScript
gives the same result as Python. The exporter writes a win or loss code only
after checking that it reproduces the score exactly and falls back to an
escape otherwise, so every score is exact.

After decoding, a decoder must check `decoded_scores_crc32` and that each
score's class (`sign(score - 500) + 1`) equals the CORE file's class.

## Stamps

`stamps.engine_hash` / `stamps.gamemaster_hash` are the hashes the blob was
BAKED under (`scripts/sweep_cache.py` `engine_hash()` / `gamemaster_hash()`).
`source` says where they came from: `bake_stamp` (the blob's own
`state['bake_stamp']`, written by `deep_dive.py`) or `mirror_population`
(older blobs: the hashes recorded by that bake step). A blob with neither is
refused.

The opponent table and the SP ranks are recomputed at export time from the
current gamemaster, so the exporter refuses a blob whose `gamemaster_hash`
differs from the current gamemaster's.

## Combining files

Files may be combined in one meta report only if they agree on `league`,
`cup`, and both stamps, and every opponent name that appears in several CORE
files has the same `moveset` and `by_iv_setting` in all of them.
`compatibility_problems(headers)` in `scripts/meta_export.py` is the
reference check; it returns a list of reasons (empty = compatible).

## Analysis rules

`scripts/meta_analysis.py` pins the analysis rules a page port must
reproduce (threshold finder and its tie-breaks, the CMP label's exact
comparison, the robustness rule, integer display rounding); see its module
docstring.
