# PoGoDives strat: universal rules (design)

Status: design of record for the "don't faint holding a throwable move" work.
Evidence lives under `userdata/lab/hold_bug/` (gitignored lab output; the
digests are `p2_digest.txt` and the per-track directories). Numbers below are
from the Python engine on the top-250 ranked roster per league (shadows
included, PvPoke default IVs and movesets, all 9 shield cells, ordered pairs,
562,500 battles per league), unless a line says otherwise.

## Decisions (Michael, 2026-12-15)

1. "PoGoDives strat" is broadened: it is our best guess at correct play, a
   stack of rules with different scopes. Universal rules apply to every
   Pokemon; species rules apply where registered (today: the Cramorant sheet).
2. Turning the strat on turns it on for EVERYONE in the battle, focal and
   opponent. We only add a rule where we are confident it beats PvPoke's play.
3. Pages show the strat by default, with a toggle to the PvPoke tier on every
   dive. Where the two tiers give identical results for a page, the toggle
   says so (computed from the baked data, not from a species guess).
4. The PvPoke tier stays oracle-exact. Nothing here changes `pvpoke_dp`
   output when the strat is off.

## What a community reporter found

PvPoke's battle AI lets a Pokemon faint to an incoming charged move while
holding energy for a charged move of its own. Two reported symptoms: (1) a
Pokemon whose chosen move is self-debuffing waits for back-to-back energy
(bandaid[918]); (2) a Pokemon saving for its pricier move will not throw the
cheaper one. Both are real in PvPoke (measured on PvPoke's JS at `1f32c43c3`:
6/6 repro cells, score and charged log identical to ours) and in our port.

## Root cause (one, shared)

All the "wait" branches run after one survival check: turnsToLive (TTL;
`_calc_turns_to_live`, JIT copy in `_dp_jit.py`; `ActionLogic.js:38-205`) and
the `fire_now` test on it. TTL adds +1 when the holder wins CMP (charged-move
priority). Defect A: the +1 sits inside the search loop
(`ActionLogic.js:104-108`) and can stack. Defect B: a single +1 combined with
`fire_now`'s `ttl*500 == cooldown && !winsCMP` clause double-counts CMP, so a
CMP-winning holder with a 1-turn fast move does not fire even when the
opponent can throw a lethal move this turn. No downstream wait branch checks
the opponent's charged threat itself.

## Rule U1: threat override (the rule to ship)

Public name (the strategy page, Michael 2026-12-20): "Go down fighting" (GDF).

When a Pokemon on the strat is about to WAIT (its PvPoke decision is a fast
move), has 0 shields, can afford a charged move, and the opponent can throw a
charged move now that would KO it: throw its highest-damage affordable
charged move (plain max damage: no double-fire rule, no buff/debuff
awareness). It never replaces a throw PvPoke's logic already chose. The
engine function is `battle._strat_threat_override`; it equals the lab THREAT
variant cell for cell (`fire_now`'s own pick would differ at about 1% of U1
throws: 156 of 15,329 GL, 202 of 17,130 UL, both sides, bait on).

Why this shape and not a TTL patch:

| Candidate                          | GL up / down | UL up / down | GL win flips +/- | UL win flips +/- |
| ---------------------------------- | ------------ | ------------ | ---------------- | ---------------- |
| ONCE (un-stack the +1)             | 3416 / 41    | 3603 / 51    | 11 / 2           | 8 / 9            |
| ONCE_NZ (also no +1 if lethal now) | 7789 / 74    | 8712 / 78    | 38 / 2           | 34 / 9           |
| NONE (drop the +1)                 | 7896 / 272   | 8700 / 150   | 45 / 18          | 34 / 28          |
| THREAT (rule U1)                   | 7623 / 29    | 8503 / 41    | 34 / 1           | 32 / 1           |

(Focal-only patching, bait on; "up/down" = changed cells where the patched
side scores higher/lower.) The TTL patches route extra decisions through
`fire_now`, which then REPLACES throws the planner had already chosen (467
cells under ONCE_NZ, 91 of them worse: a lethal single move swapped for a
weaker pair, a self-buff swapped for a nuke into a shield). U1 acts only at
holds, so it has none of those. U1 and ONCE_NZ agree on 7642 of 7644 shared
GL cells. Mean gain for the side that stops holding: about +84 points.

Known limits of U1 (state these wherever U1 numbers appear):

- "Can KO" is not "will KO". In 82 cells across the four grids (GL/UL, bait
  on/off; -3,527 points) the opponent's own AI was deferring (bandaid[910],
  53 cells; a near-KO wait, 29 cells), and throwing releases it. The cells
  and deltas are the same whether the opponent plays the strat or PvPoke.
  No state-only test separates them from the gains (best proxy: -22,120
  net). See "Refinements" below for the option decided against.
- It does nothing while the holder still has shields (TTL assumes it will
  shield). 3 known battles (Talonflame vs Cramorant) die holding that way.
- With the opponent's shield up the gain is small (median +3 to +4): the
  throw mostly burns a shield, which a 1v1 score does not value.
- Fast-move KOs while holding a 3-5 turn fast move are a separate mechanism
  (not shipped; firing there loses wins when the opponent has shields).

## Refinements (measured with the strat on both sides)

Standard: side 0 adopts the candidate against an opponent on base U1 and
against one on `pvpoke_dp`; top-250 GL and UL, 9 shield cells, bait on and
off; Cramorant cells reported apart (their losses come from the Cramorant
sheet switching on, where U1 contributes 0 points). Outside Cramorant cells
every candidate's delta is identical against either opponent.

Base U1 hurts its adopter in 102 non-Cramorant cells (29 / 15 / 41 / 17 for
GL on, GL off, UL on, UL off; -4,523 points) against about 28,766 improved.

| Refinement                            | Net points | Worse cells fixed | Gain cells lowered | In the engine |
| ------------------------------------- | ---------- | ----------------- | ------------------ | ------------- |
| Disguise (absorbed hit is not lethal) | +666       | 11 of 11          | 0                  | yes           |
| Tempo (opponent mid fast move)        | +347       | 9 of 9            | 0                  | yes           |
| Will-it-throw (ask the opponent's AI) | +4,964     | 89 of 102         | 3 (-308)           | no (decided)  |
| Move pick (5 variants)                | <= 0       | --                | --                 | no            |

- **Disguise:** a non-instant charged hit on an intact Disguise deals 1, so
  it is no threat. Restores 3 lost wins (Mimikyu vs Moltres (Galarian) GL
  1-1: 342 -> 626).
- **Tempo:** no throw while the opponent is mid fast move and cannot act
  before the holder's next decision (`cooldown > my fast turns`, or equal
  and the holder wins CMP). A charged move resets both cooldowns, so the
  throw only lets the opponent throw sooner (Pangoro vs Minior (Core) GL
  0-1: 306 -> 463).
- **Will-it-throw:** throw only if the opponent's own charged policy,
  called now, returns a charged move. With the two above it leaves 0
  non-Cramorant cells worse than stock. **Decided against (Michael,
  2026-12-15).** The tradeoff: it is worth +4,964 points in the simulator,
  but only because it holds exactly where PvPoke's AI defers (bandaid[910]
  standoffs, near-KO waits). A human holding a lethal move throws it, and
  there the holder would faint with energy, which is the flaw the strat
  exists to fix. So the strat keeps throwing, and the 82 cells (-3,527
  points, about 0.3% of the improved count) are a stated limit: in them the
  strat scores below PvPoke play against the simulated opponent. Lab
  record: `userdata/lab/hold_bug/p3b/`.
- **Move pick:** cheapest-KO, avoid-self-debuff, `fire_now`'s pick, the
  planner's move and the bait pick all change nothing or only lose.

## Cramorant under the universal strat

Screened at stride 13 over all 720 slice-scenarios, verified
(`userdata/lab/hold_bug/p4_cram/`). The sheet's marginal value over U1
alone is >= 0 on both bar metrics everywhere, against PvPoke and strat
opponents. Two decisions (Michael, 2026-12-15):

- **A U1 limit, not a bar item:** GL Peck / Hydro Pump + Surf, 0v0,
  PvPoke opponent IVs scores below the PvPoke tier on mean rating
  (-0.0635; net wins +349, stride 1), all from Aegislash (Shield) holding
  a lethal Shadow Ball while it farms. It is U1's "can KO is not will KO"
  limit, not the sheet. The certifier's bar is now the sheet's marginal
  value: sheet + U1 vs U1 alone, the opponent on the strat both times
  (`scripts/cramorant_certify.py`, bar version 2). On that bar the cell
  passes (0 failing slice-scenarios of 720 at stride 13,
  `p4_cram/measure` table 2b), so it is stated as a U1 limit on the
  strategy page, not accepted as a bar failure. An Aegislash exception was
  measured and not shipped (next section).
- **Mirror exemption:** the sheet is off for a side facing a Cramorant, so
  the mirror plays PvPoke + U1. Sheet vs sheet has no stable best reply,
  and the strat deviates only where it is reliably better. The cost is the
  sheet's gain against a PvPoke-playing mirror.

With the strat on both sides, Cramorant's strat tier scores below its
PvPoke tier in many starts: opponents' U1 lowers mean rating. That is the
opponent playing better, and page wording must say so.

## Second looks (lab only, each verified; `userdata/lab/hold_bug/p6/`)

**Aegislash exception: not shipped.** What holds Shield-form Aegislash's
lethal move is bandaid[910] (defer self-debuffing moves): PvPoke stamps
every Shield-form charged move as self-debuffing so that Aegislash builds
energy in Shield form (`Pokemon.js:792`), and [910] has no KO check. The
late farm rule (`ActionLogic.js:1043`) does have one, so a "farm rule"
exception changes 0 cells. Variants, as grid points for a side-0 adopter
over the GL and UL Aegislash columns:

| Variant                                 | Points | Cramorant cell | Note                            |
| --------------------------------------- | ------ | -------------- | ------------------------------- |
| A: never U1 into Shield form            | -5,304 | passes         | gives back nearly every U1 gain |
| B: farm-rule state                      | 0      | fails          | complement of U1's own test     |
| B2: farm energy window                  | -3,142 | passes         | as A                            |
| C: [910]'s own state (opponent holding) | +593   | passes         | will-it-throw, for one species  |

C is the declined will-it-throw check narrowed to one rule and one species.
Its numbers are mixed: excluding the Aegislash mirror it gives back one
cell in GL + UL (Raikou (Shadow) UL 0-1, 366 -> 271), a seat-1 adopter
gains +1,205, and ten other samples (other IVs, Master League) sum to
+3,351 with two of them negative and one win lost, one recovered. The case
against it is the principle already decided, not the size of the number.

**U1 across full IV sweeps: safe on mean score.** 8 focal species x 4,096
IVs x top-100 opponents x 9 starts (162M battles), plus 8 out-of-sample
runs by the verifier. No spread loses mean score in any run. What a
one-spread grid could not show:

- Every cell U1 changes is one where the focal strictly wins CMP, so new
  loss cells appear in CMP-winning IV regions. All traced ones are [910]
  standoffs in mirrors or against another self-debuff user (Malamar mirror
  0-0, down to -216; Deoxys (Defense) mirror; Moltres (Galarian) 0-0).
- Spreads that lose a net win: 6 of 45,056 at PvPoke-default opponent IVs
  (all GL Malamar, bait off), but 12 of 201 GL Malamar spreads against
  rank-1 opponent IVs. Mirror-prone self-debuff users carry this caveat.
- The avg-score ranking of spreads shifts toward Attack for Malamar and UL
  Pangoro (Spearman 0.95 and 0.87; top-10 overlap 4). The wins ranking
  barely moves (Spearman >= 0.997).
- A focal's U1 gain is the same whether or not opponents adopt (the two
  changed-cell sets are disjoint at default opponent IVs; untested at
  rank-1). Opponents adopting costs a focal 0 to 1.6 points of mean score;
  for Azumarill and Deoxys (Defense) that drop is mostly opponents' U1, and
  only their lost wins are all in the Cramorant column.

## What moves on the pages (pilot, GL, full 4,096-IV sweeps)

- Malamar (self-debuffing): 9.5% of battles change; rank order of spreads
  Spearman 0.925 focal-only, 0.902 both sides; the top spread changes. The
  bug under-scores CMP-winning (higher Attack) spreads.
- Rillaboom: 2.25% change; Spearman 0.997; one auto-threshold tier vanishes
  (a knife-edge of the tier rule).
- The IV-signature dedup stays sound (code read; measured on a 555-IV subset
  with both sides patched).

## Build order

1. Engine: U1 behind its own per-Pokemon switch (NOT the Cramorant
   `_pogodives` flag, which carries the 2v0/2v1 exemptions), on for both
   sides when the strat is selected. Proofs: strat off = zero diff; strat on
   = the lab THREAT grid cell for cell; perf gate.
2. Pipeline: both sides play the strat in sweeps; extend the tier probe to
   watch both sides and every rule so identical battles are simmed once;
   cache keys; migration predicate or cold bake.
3. Cramorant: re-measure the sheet with the strat on both sides (strict bar,
   now sheet + U1 vs U1 alone; its own gate).
4. Pages: default tier + toggle + "no difference" state; Meta Explorer same.
5. Bake and publish: each needs Michael's explicit go.

## Upstream

Candidate PvPoke patches (ONCE, ONCE_NZ) exist as diffs against `1f32c43c3`
under `userdata/lab/hold_bug/p2_pvpoke/`; patched PvPoke matches our patched
engine on 54/54 cells for each. Standing call is not to file upstream; they
are for sharing with the reporter if Michael wants. A patch for U1 itself
(a `goDownFighting` check after `decideAction`, against `175bbf479`) is
under `userdata/lab/hold_bug/p7_gdf_patch/` with its comparison run.
