# Cramorant policy campaign — plan of record

*(Commissioned by Michael 2026-08-24: "for Cram, we want PvPoke's default,
a never-bait, and then our best guess at optimal." Standing resource
authorization for a large multi-agent campaign.)*

## The three tiers

1. **PvPoke default** — the shipped engine port (pvpoke `78c64048a`),
   oracle-verified cell-exact (72 cells). This stays the project default
   everywhere; nothing in this campaign changes shipped behavior.
2. **Never-bait** — already a standard dive axis: the GL/UL dives run
   `--bait both`, so the no-bait line is simmed and rendered on the
   normal pages. No new work.
3. **The "PoGoDives strat"** (Michael 2026-08-24; working name) — a
   candidate optimal policy, to be EARNED with corpus evidence per the
   rules below, not intuited. Architecture is decided up front:
   - A named overlay policy pair (`pogodives_dp` charged policy +
     `pogodives_shield`), implemented as a THIN DISPATCH: when a
     registered special case applies (initially: we are Cramorant, or
     we face Cramorant), apply the tuned rule; in every other situation
     delegate byte-identically to `pvpoke_dp` / PvPoke shielding. The
     non-Cram fallback is a hard invariant (test-pinned: with no
     Cramorant on either side, `pogodives_*` output == PvPoke-default
     output on the full corpus).
   - The special-case registry is the future home for beefed-up
     strategy in OTHER cases — additions land one evidenced case at a
     time, each with its own corpus proof, never by drift.
   - **Cache reuse via key normalization (Michael 2026-08-24).** Each
     registered case carries a machine-readable applicability predicate
     over (focal, opponent) species. When a sweep runs under the
     pogodives policy and NO registered case can fire for the pair, the
     cache layer NORMALIZES the column key to the base policy
     (`'bait'`/`'nobait'` per the bait axis) — the column IS the
     existing PvPoke-DP entry, so reuse is automatic, bidirectional,
     and storage-free. Applicable pairs get distinct
     `'pogodives'`/`'pogodives:nobait'` keys and sim fresh. Soundness =
     the test-pinned fallback invariant (pogodives == pvpoke_dp when no
     case applies), which this design promotes to a load-bearing cache
     guard; the applicability check derives FROM the registry so a new
     case automatically stops aliasing its pairs (fail-safe: when
     unsure, don't alias — re-sim). Engine-hash discipline unchanged:
     tuning a pogodives rule bumps the hash, and its migration
     predicate is the "no registered case applies" complement.
   - **DECIDED (Michael 2026-08-25): the shipped rule is dive gate 3.0
     + ADAPTIVE tank, lead40** (tank at 1.4 while holding prey unless
     Cramorant's HP-fraction lead exceeds 40 points, then PvPoke's 2.2);
     HP gate stays 1.3, delay-Gorging off; PLUS the 2-0 START
     EXEMPTION (round-7 shield-scenario verdict, 2026-08-25 evening:
     a side starting 2 shields vs 0 plays plain PvPoke -- writeup
     addendum 5). CONFIRMED FINAL on the threaded engine; the overlay
     AND the render side (Strategy dropdown + all-scenarios grid) are
     LIVE.
   - **PINNED CONSTRAINT -- adaptive-rule inputs vs dedup soundness
     (Michael 2026-08-25):** any policy rule (the lead rule today, any
     future f(spread, opponent) refinement) may only read battle-state
     inputs that are FUNCTIONS OF THE DEDUP-SIGNATURE COMPONENTS
     (deep_dive_signature.py: damage rows, CMP sign, integer max HP,
     stat stages). max_hp-derived quantities qualify; stat-product RANK
     does not (two spreads can share a signature but differ in rank --
     conditioning on it would silently merge profiles that fight
     different battles). Opponent-side conditioning is dedup-free (the
     opponent is fixed per column). The overlay ships a dedup-invariant
     test enforcing this mechanically; round-6 discovery RAN
     2026-08-25 and CLOSED with nothing shipping (writeup addendum 4:
     D1 refuted at the trigger, D3 was a per-spread re-tune with a
     71.9%-of-GL blast radius, the loser roster was re-derived against
     lead40, and "final" is recorded as a rating-preferring choice on
     a frontier where static-1.4 weakly dominates on raw flips).
   - It SHIPS VISIBLY on the dive surfaces (decided in principle;
     exact UI — a policy toggle alongside the bait dropdown, or a
     separately rendered line — is settled when we build the render
     side, with the evidence in hand).

## Why PvPoke's logic is probably beatable (hypotheses to test)

PvPoke's Cramorant logic is five static heuristics bolted onto a DP that
cannot see Gulp Missile (it is not in `activeChargedMoves`, so it appears
in no KO math, no turnsToLive, no wouldShield projection, either side).
Specific seams:

- **H1 — the 1.5-DPE dive gate ignores missile EV.** Vs Azumarill
  (Peck/Dive/Fly) the gate means Cramorant NEVER dives and loses 0v0 by
  489/510 with Azumarill throwing two unshielded Ice Beams — one held
  prey converts an Ice Beam into ~29 flat damage + a guaranteed debuff.
- **H2 — the prey tank threshold (dmg*2.2 < hp) is crude.** Optimal
  tanking depends on shield economy and which prey is held.
- **H3 — prey CHOICE via Dive timing is unexplored.** Gulping (-1 def)
  vs Gorging (-2 atk) is set by the 50% line at Dive time, so Cramorant
  can choose by timing. PvPoke's commit message mentions "waits if just
  above 50% hp" but shipped no such code.
- **H4 — the opponent's lethal-Dive shield rule is inverted**
  (ActionLogic.js:1239, the moveID typo family): opponents never shield
  a lethal Dive. Fixing it opponent-side measures how much of published
  Cramorant strength is this bug (upstream-report ammunition), and our
  "optimal" must not depend on exploiting it.
- **H5 — the strongest counter-play is missing from PvPoke's opponent
  model**: withholding charged moves entirely vs a prey-holder when fast
  pressure suffices. Our candidate must survive it (robustness round).

## Method

### Knobs (engine globals, PvPoke-default values, experiment-only)

`battle.py` module globals, all defaulting to shipped PvPoke behavior —
the engine is byte-identical unless a lab process overrides them:

| knob                           | default | meaning                                         |
| ------------------------------ | ------- | ----------------------------------------------- |
| `_CRAM_DIVE_GATE_DPE`          | 1.5     | dive-ASAP fires iff nonGulp.dpe/gulp.dpe < this |
| `_CRAM_DIVE_GATE_HP`           | 1.3     | ...and opp.hp > nonGulp.damage * this           |
| `_CRAM_TANK_MULT`              | 2.2     | prey-holder tanks charged hits < hp/this        |
| `_CRAM_DELAY_GORGING`          | False   | skip dive-ASAP while hp>50% (choose Pikachu)    |
| `_CRAM_LETHAL_DIVE_SHIELD_FIX` | False   | opponent-side: shield a lethal Dive (bug fixed) |

**WARNING (sweep-cache discipline):** the sweep cache does NOT key on
these globals. Never run a cache-backed sweep/dive with non-default
values — the lab calls `simulate()` directly and never touches the
cache. Opponent 'withhold' counter-policy needs no knob (clean wrapper:
return None instead of throwing).

### Lab: `scripts/cramorant_policy_lab.py`

- Variants = named knob combinations (+ per-side policy wrappers).
- Corpus: GL `gl_top50_plus_cs.txt` + UL `ul_top60.txt` pools, PvPoke
  default IVs both sides, 9 shield cells x both bait modes per pair.
- Baseline sanity gate: the all-defaults variant must reproduce the
  no-knob engine bit-exactly (hard-fail otherwise).
- Output: per-cell JSON (variant, league, opp, cell, bait, score,
  winner) + flip lists vs baseline.
- Compute is cheap (~minutes at ~6.5k sims/s single-proc); the budget
  goes to analysis.

### Rounds

1. **Grid sweep**: knob grid (DPE gate {0, 1.5, 3.0, inf}, HP gate
   {1.0, 1.3}, tank {1.4, 1.8, 2.2, 2.6, always-shield},
   delay-gorging {on, off}) x leagues x baits.
2. **Agent analysis panel** (Opus): dominance analysis, per-opponent
   flip accounting, non-regression floors. The 2026-06-24 decision-layer
   lesson is the standing bar: candidate policies must beat the floor on
   the corpus, not in anecdotes; expect most intuitive "improvements" to
   wash out.
3. **Robustness round**: surviving candidates re-run vs (a) opponent
   withhold counter-policy, (b) `_CRAM_LETHAL_DIVE_SHIELD_FIX=True`
   opponents, (c) a spread of Cramorant/opponent IVs (rank-1 + extremes)
   to catch knife-edge overfitting.
4. **Adversarial verify**: independent skeptic agents re-derive the
   winner from the raw JSON; kill findings that don't reproduce.
5. **Synthesis**: writeup in `docs/validations/` (grids, flip tables,
   the chosen "best Cram" definition, and the explicit list of cells
   where it LOSES vs PvPoke-default), plus the H4 measurement packaged
   for an upstream bug report draft. The winning knob set is then
   frozen into `pogodives_dp` / `pogodives_shield` (the overlay pair in
   tier 3 above) with the non-Cram-fallback invariant test, and the
   dive-surface rendering becomes its own scoped task.

### Sequencing

Queued AFTER: (1) the port commit + adversarial-review fixes, (2) the
sweep-cache migrations, (3) the GL + UL website dives (detached, CPU
priority). The lab build can proceed while dives run (no engine-file
edits); experiments launch once dives finish.

## Out of scope (explicitly)

- Missile-aware DP state (holding-prey in the plan search): only if
  rounds 1-3 show the cheap knobs leave big wins on the table.
- Game-tree/minimax opponents (standing out-of-scope).
- Shipping any non-default policy as a dive default.

## Post-bake certification runbook

(Moved from TODO.md "Cramorant -- open items" on 2026-11-18.)

**The bar (version 2, PLAN2 C2):** per slice-scenario, sheet + U1
(`pogodives_dp` on both seats, the page's strat tier, "SS") vs U1 alone
for Cramorant (`strat_u1_dp`, the opponent on `pogodives_dp`, "US"): net
win flips >= 0 and mean rating delta >= 0. SS vs the PvPoke tier (the
page's toggle view) and SS's sheet over U1 against PvPoke-playing
opponents (SP vs UP, the `SP_UP` constant; owner decision O6: `'off'`,
not simulated) are not gated. In the sheet's None rows and the mirror column SS must
equal US cell for cell. US is not on the pages: the certifier simulates it
into stamped artifacts (`userdata/certify/u1only/<league>/<moveset>.npz`;
engine hash, gamemaster stamp, page fingerprint, stride) and refuses a
missing or mis-stamped one with the command to make it.

**Before the bake** (once per engine / gamemaster / pool; hours, detached,
lid open; resumable):

    python scripts/cramorant_certify.py --simulate-us --stride 1 --with-ss --workers 3
    python scripts/cramorant_certify.py --league both --selftest 5   # SS from the artifact
    python scripts/cramorant_certify.py --check-artifact             # before launch

`--with-ss` is for pre-bake pages, which carry no both-seat strat tensors.
Stride-1 cost at 3 workers (rates MEASURED at stride 256 / 512 on a busy
machine: GL 33,300 sims/s, UL 29,800 sims/s; totals INFERRED): US alone
1.5 h, plus SS 2.9 h (`SP_UP = 'off'`, the default; with `'report'`, US +
SP + UP 4.4 h, plus SS 5.8 h).
A review run at 2 workers beside another dive job measured 6.7k-10.4k
sims/s per worker, i.e. 6-9 h for all four configs at 3 workers: budget
for the slow end. Changing `SP_UP` after an artifact exists changes its
configs, so a resume refuses it ("other stamps or configs"): delete the
file and start over. The artifact is named by moveset, not page slot; if the strat screen moves
the page set, the missing movesets fail `--check-artifact`.

**Before launch** (seconds; the rows are in `docs/predive_checklist.md`):
`--check-artifact` exits 0, and the article's empty owner slots are dealt
with. `render_pogodives_strategy_article.py --check-claims` reads the pages
on disk, so before the first both-seat bake it sees focal-only pages and
prints "none"; the slots that bake blocks for certain are listed there.

**Standing runbook after every bake that touches Cramorant** (seconds, SS
from the new pages, US from the artifact; the overnight chain's Cramorant
step runs these in this order, then rebuilds the index):

    python scripts/cramorant_certify.py --check-artifact             # stride 1, every page
    python scripts/cramorant_certify.py --league both --selftest 5 --out \
        userdata/certify/cramorant_record.json
    python scripts/render_pogodives_strategy_article.py --out <scratch>   # rehearse
    python scripts/render_pogodives_strategy_article.py
    python scripts/cramorant_certify.py --check-record userdata/certify/cramorant_record.json

`publish_website.sh` runs the last check itself and refuses to publish a
rendered Cramorant page that is missing from, or differs from, the record.
`--check-record` also refuses a record of another bar version, a stride
other than 1, or SS read from an artifact instead of the page. Re-run the
certifier after the last re-render of a Cramorant page (its sha changes).
A record written before the bar moved (no `record_version`) still passes,
but only for focal-only pages whose sha256 is the record's (commit
f1882ce): today's site can be re-published before the bake; a both-seat
page under such a record is refused.

The chain runs `--check-artifact` first because the certifier itself
accepts an artifact of any stride and writes the record before anything
checks the stride: without the check, a lab artifact (stride 13, say)
would replace a good record with one the article and the publish gate
refuse.
