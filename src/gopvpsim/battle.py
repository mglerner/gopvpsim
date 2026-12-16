"""
Battle simulation loop with pluggable shield/bait policies.

Turn model (ported from PvPoke's Battle.js):
- Each turn = 500 ms.
- A Pokemon with cooldown == 0 chooses an action each turn.
- Fast move: queued on turn T with duration D turns.
    - Damage/energy applied on turn T + D - 1 (the last turn of the window).
    - Cooldown resets to 0 so the pokemon can act again on turn T + D.
- Charged move: resolves immediately in the same turn it is chosen.
    - Requires energy >= move cost.
    - If the defender has shields and the shield policy says shield: damage = 1,
      shields -= 1.
    - All cooldowns reset to 0 after any charged move.
- Priority: charged moves resolve before fast moves in the same turn.
  If both throw charged moves, the one with higher effective attack goes first.
- Energy is capped at 100.
- Battle ends when either Pokemon reaches 0 HP, or after MAX_TURNS turns.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Callable, NamedTuple

from .moves import (damage as calc_damage,
                    parse_types, mega_multiplier)
from .pokemon import SHADOW_ATK_BONUS, mega_level as _mega_level

# Optional numba JIT for the near-KO DP loop and the turnsToLive sub-DP.
# If unavailable (numba not installed, LLVM mismatch, etc.), pvpoke_dp and
# _calc_turns_to_live fall back to the pure-Python loops further down.
try:
    import numpy as _np
    from ._dp_jit import _near_ko_dp_jit as _NEAR_KO_DP_JIT
    from ._dp_jit import _calc_ttl_jit as _CALC_TTL_JIT
except Exception:                       # pragma: no cover - jit optional
    _np = None
    _NEAR_KO_DP_JIT = None
    _CALC_TTL_JIT = None

ENERGY_CAP = 100

# Canonical PvP battle-rating win boundary. pvpoke_score() returns an integer
# rating on a 0..1000 scale (math.floor of two 500-weighted terms); a rating
# of EXACTLY 500 is a TIE, not a win (per vendored PvPoke
# BattleHistogram.js/Interface.js/Battle.js). This single source of truth
# exists because the boundary drifted three times when it was open-coded as a
# bare `500` literal AND as a `win_threshold` parameter, with the `>` vs `>=`
# operator hand-copied at ~20 sites. Route EVERY per-cell win classification
# through `is_win()` (or `> WIN_RATING`); `is_win` is elementwise-safe, so it
# works on a numpy score array as well as a scalar. A 500-tie counts as a
# loss for win-count purposes.
WIN_RATING = 500


_CRAM_PROBE = []
_CRAM_STATS = []


def is_win(score):
    """True iff a PvP battle rating is a win (> 500; exactly 500 is a tie)."""
    return score > WIN_RATING


# Infinite-loop guard, NOT a faithful port of PvPoke's timeout. PvPoke ends
# battles when its display clock passes 240,000 ms (Battle.js:653), and that
# clock mixes 500 ms turns with 10,000 ms charged-move minigame adjustments --
# so its effective turn cap shrinks with every charged throw. Documented as
# an intentional divergence (DEVELOPER_NOTES "Known divergences"): the
# bulkiest realistic GL wall fight (Carbink mirror, 2v2) ends at 85 turns,
# so neither guard is reachable in practice.
MAX_TURNS  = 500


def _stat_stage_mult(stage: int) -> float:
    """PvPoke stat stage multiplier for a stage in [-4, +4]."""
    if stage >= 0:
        return (4 + stage) / 4.0
    else:
        return 4.0 / (4 - stage)

# ---------------------------------------------------------------------------
# Policy debug log
#
# When simulate() is called with debug=True, this list is populated with
# strings describing internal policy decisions (OMT fires, DP choices).
# It is reset at the start of each simulate() call.
# ---------------------------------------------------------------------------
_policy_log: list[str] = []
_policy_debug: bool = False
_shield_trace: bool = False
_dp_trace: bool = False

# Bait-sensitivity probe. None (the default) = off. A caller sets it to a
# three-item list [bp, False, refine] around a simulate() in which ``bp``
# decides with pvpoke_dp(bait_shields=True); pvpoke_dp then sets item 1 to
# True at every decision of ``bp`` where bait_shields=False could act
# differently: a different return value, or a would_shield() call (it
# writes the move's ``_cached_damage`` memo) that the no-bait decision
# would not make. A battle that ends with item 1 still False is therefore
# the battle bait_shields=False would have fought, decision for decision.
#
# Item 2 (refine): when True, a decision that would set the flag is
# re-decided with bait_shields=False (_bait_probe_refined), and the flag
# is set only when the two picks differ -- where that second call leaves
# no state a later decision of either side reads (both init caches built
# against each other with quiet_wait_ok: no form change, so no Cramorant,
# and no self-debuffing move, whose bandaid[866] is the only reader of
# the `_cached_damage` memo besides OMT right after its own write; no
# debug/trace log). Otherwise the coarse flag stands.
_BAIT_PROBE: "list | None" = None


def _bait_probe_refined(attacker, defender, mechanics):
    """pvpoke_dp(attacker, defender, bait_shields=True) under the refine
    mode of _BAIT_PROBE (see there); returns the bait pick."""
    global _BAIT_PROBE
    probe = _BAIT_PROBE
    inner = [attacker, False, False]
    _BAIT_PROBE = inner
    try:
        pick = pvpoke_dp(attacker, defender, bait_shields=True,
                         mechanics=mechanics)
        if inner[1]:
            a_init = attacker._dp_init_cache
            d_init = defender._dp_init_cache
            if (a_init is not None and a_init['opp'] is defender
                    and a_init['quiet_wait_ok']
                    and d_init is not None and d_init['opp'] is attacker
                    and d_init['quiet_wait_ok']
                    and not (_policy_debug or _dp_trace or _shield_trace)):
                _BAIT_PROBE = None
                if pvpoke_dp(attacker, defender, bait_shields=False,
                             mechanics=mechanics) != pick:
                    probe[1] = True
            else:
                probe[1] = True
    finally:
        _BAIT_PROBE = probe
    return pick

# ---------------------------------------------------------------------------
# Optimal charge-move timing
#
# Source: gobattlekit/src/gobattlekit/data/gamemaster.py
#
# Key: (your_fast_turns, their_fast_turns)  -- capped at 5 for each
# Value: (start, step) arithmetic sequence of YOUR fast-move counts at which
#        to throw the charge move, or None if timing doesn't matter.
#
# Example: (2, 3) → (1, 3) means throw after your 1st fast move, then your
# 4th, 7th, 10th, ... (i.e. fast_move_count ≥ start and (count−start) % step == 0)
# ---------------------------------------------------------------------------
OPTIMAL_TIMING: dict[tuple[int, int], tuple[int, int] | None] = {
    (1, 1): None,   (1, 2): (1, 2), (1, 3): (2, 3), (1, 4): (3, 4), (1, 5): (4, 5),
    (2, 1): None,   (2, 2): None,   (2, 3): (1, 3), (2, 4): (1, 2), (2, 5): (2, 5),
    (3, 1): None,   (3, 2): (1, 2), (3, 3): None,   (3, 4): (1, 4), (3, 5): (3, 5),
    (4, 1): None,   (4, 2): None,   (4, 3): (2, 3), (4, 4): None,   (4, 5): (1, 5),
    (5, 1): None,   (5, 2): (1, 2), (5, 3): (1, 3), (5, 4): (3, 4), (5, 5): None,
}


# ---------------------------------------------------------------------------
# Shield / charged-move policies
# ---------------------------------------------------------------------------

# ShieldPolicy(attacker_bp, defender_bp, move) -> bool
#   Return True to use a shield.
ShieldPolicy = Callable[["BattlePokemon", "BattlePokemon", dict], bool]

# ChargedMovePolicy(attacker_bp, defender_bp) -> int | None
#   Return index into attacker_bp.charged_moves to throw, or None to fast-move.
ChargedMovePolicy = Callable[["BattlePokemon", "BattlePokemon"], "int | None"]


def always_shield(attacker: "BattlePokemon", defender: "BattlePokemon", move: dict,
                  mechanics: str = 'new') -> bool:
    return defender.shields > 0

def never_shield(attacker: "BattlePokemon", defender: "BattlePokemon", move: dict,
                 mechanics: str = 'new') -> bool:
    return False

def _estimate_best_cm(owner: "BattlePokemon", opponent: "BattlePokemon") -> "tuple[int, dict] | tuple[None, None]":
    """PvPoke's bestChargedMove for `owner` vs `opponent`.

    Returns (idx, move) where idx indexes owner.charged_moves. Delegates
    to the pvpoke_dp setup cache, whose ``best_idx`` runs PvPoke's
    selectBestChargedMove (Pokemon.js:841-872) on the energy-sorted,
    priority-shuffled move list -- including the literal SUPER_POWER
    carve-out (Pokemon.js:849): Superpower only displaces the incumbent
    when its DPE edge exceeds .3, where any other move needs just .03.

    The previous max-actual-DPE approximation here returned SUPER_POWER
    for Malamar-likes, which wrongly entered the Battle.js:1105-1124
    defender-bestCM shield branch below; PvPoke's bestChargedMove there
    is the shuffled, carved-out pick (Foul Play for Malamar vs most of
    the GL pool), so PvPoke never enters that branch and always-shields.
    (2026-06-12 oracle grid, bestcm_estimate family: 38 cells.)
    """
    if not owner.charged_moves:
        return (None, None)
    dp = owner._ensure_dp_cache(opponent)
    slot = dp['best_idx']
    return (dp['order'][slot], dp['cms'][slot])


def _priority_cm(owner: "BattlePokemon",
                 opponent: "BattlePokemon") -> "dict | None":
    """PvPoke's ``activeChargedMoves[0]`` -- the actual post-shuffle slot 0.

    This used to be ``_cheapest_cm``, a documented APPROXIMATION ("the slot-0
    move after shuffle is typically the cheapest-energy non-special move; we
    use cheapest-by-energy as a defensible proxy"). It is not typically that:
    the shuffle exists precisely to move something else into slot 0, and
    measured against real PvPoke the proxy names the wrong move in 70/600
    two-charged-move cases and 42/111 three-move ones.

    The real value is already computed and frozen per battle by
    _ensure_dp_init_cache (PvPoke's resetMoves timing), so reading it costs
    nothing beyond the opponent argument this now needs.
    """
    if not owner.charged_moves:
        return None
    return owner._ensure_dp_init_cache(opponent)['cms'][0]


# --- ActionLogic n=2 semantic changes from pvpoke 574aeb0da / feba66f47 ---
# Three upstream blocks changed behaviour for ORDINARY two-charged-move
# Pokemon, riding in on the commits that added mega third-move support. They
# are NOT loop generalizations (those are adopted unconditionally and are
# no-ops at n=2); each is a real decision under CLAUDE.md "When our sim
# diverges from PvPoke", so each gets a knob instead of a silent choice.
#
# DEFAULT False = our pre-2026-09-02 behaviour, which is what every cached
# sweep column and every shipped dive was simmed under. Flipping any of these
# changes n=2 scores and therefore forces a cold re-dive.
#
# WARNING (sweep-cache discipline), same as the Cramorant knobs above: the
# sweep cache does NOT key on these. Never run a cache-backed sweep or dive
# with non-default values.
#
# Measured impact -- see docs/validations/2026-09-02_pvpoke_mega_revet.md:
#   (a) 0 decisions changed in 135,000 n=2 samples; 0 cells on the oracle grid
#   (e) 60/1080 sims differ, max |delta| 610, concentrated on Gigalith
#   (f) 9/80,000 randomized n=2 decisions; PvPoke's own move to this predicate
#       is what fixed 8 of our documented divergences, so on the grid we
#       already AGREE with new-PvPoke without flipping ours
# DECIDED 2026-09-02 (Michael), on the A/B above:
#   (a) OFF  -- inert on every corpus measured (0/30,285 cells, 0/135,000
#              decisions, 0 oracle cells) AND it reads as an accidental side
#              effect of upstream's loop merge: the bait branch assigns
#              acm[0] regardless of which i matched. It also adds a
#              wouldShield() probe, which upstream mutates move.damage
#              through -- a coupling we deliberately do not replicate. No
#              upside, real downside.
#   (e) ON   -- the one with real reach (76/10,620 ML cells, 2 winner flips),
#              and it moves PvPoke TOWARD our own long-standing position that
#              self-debuffing moves are for when a fast KO will not do
#              (_optimize_move_timing). Adopting means agreeing with PvPoke
#              AND with ourselves; declining would leave us alone.
#   (f) ON   -- PvPoke's own switch to this predicate is what fixed 8 of our
#              documented divergences (the move-selection half of
#              pvpoke#378), and its new form matches the comment above it,
#              which the old one never did. Inert on our side (0/30,285), so
#              adopting costs nothing and stops us carrying a predicate
#              upstream has abandoned.
_AL_FARM_BAIT_MERGE = False       # (a) ActionLogic.js:405-415
_AL_SHIELDS_DOWN_ANTI_DEBUFF = True    # (e) ActionLogic.js:940-947 (new block)
_AL_PREFER_NON_DEBUFFING = True   # (f) ActionLogic.js:954 predicate

# --- Cramorant policy-lab knobs (docs/cramorant_policy_plan.md) -----------
# Module globals so scripts/cramorant_policy_lab.py can A/B candidate
# "PoGoDives strat" rules without forking the engine. The DEFAULTS are
# PvPoke's shipped literals -- the engine is byte-identical unless a lab
# process overrides them. WARNING (sweep-cache discipline): the sweep
# cache does NOT key on these; never run a cache-backed sweep/dive with
# non-default values. The lab calls simulate() directly and never
# touches the cache.
_CRAM_DIVE_GATE_DPE = 1.5    # dive-ASAP fires iff nonGulp.dpe/gulp.dpe < this
_CRAM_DIVE_GATE_HP = 1.3     # ... and opp.hp > nonGulp.damage * this
_CRAM_TANK_MULT = 2.2        # prey-holder tanks charged hits < hp/this
_CRAM_DELAY_GORGING = False  # skip dive-ASAP while hp > 50% (choose Pikachu)
_CRAM_LETHAL_DIVE_SHIELD_FIX = False  # opponent-side: shield a lethal Dive
                                      # (PvPoke's shipped rule never does)

# --- The "PoGoDives strat" overlay (docs/cramorant_policy_plan.md;
# evidence: docs/validations/cramorant_policy_lab_2026_08_24.md). A side
# whose policies carry the pogodives marker (see pogodives_dp /
# pogodives_shield and the marking loop in simulate()) gets the tuned
# Cramorant rules; every other side -- and every battle with the flag
# unset -- runs byte-identical PvPoke behavior through the same helpers.
_POGODIVES_DIVE_GATE_DPE = 3.0     # retuned from PvPoke's 1.5 (plateau [2.3, 3.5])
_POGODIVES_TANK_AGGRESSIVE = 1.4   # tank hard while holding prey...
_POGODIVES_TANK_CONSERVATIVE = 2.2  # ...unless clearly ahead, then PvPoke's 2.2
_POGODIVES_TANK_LEAD = 0.40        # "clearly ahead" = HP-fraction lead > this
                                   # (Michael 2026-08-25; lead 33-45 is a plateau)
_POGODIVES_GATE_DPT_MAX = 0.022    # 'cmp_dpt' gate: opp fast DPT / our maxHP cap
_POGODIVES_GATE_MIN_ENERGY = 40    # 2v1 ready-nuke gate's 'expensive charged
                                   # moves' bound (row-owned; certified there)
_POGODIVES_GATE_0V0_MIN_ENERGY = 40  # 0v0 gate's bound -- SAME VALUE, OWN
                                     # constant on purpose: both are EDGE
                                     # constants and each row's certification
                                     # must not be silently invalidated by
                                     # retuning the other (skeptic 2026-08-26)
_POGODIVES_GATE_MISSILE_FRAC = 0.15  # the Gulp Missile's percentMaxHP payload
                                     # (gamemaster GULP missiles: power 15,
                                     # percentMaxHP). NOT a free threshold --
                                     # the 0v0 gate's second branch uses it
                                     # both as the missile damage model
                                     # (int(frac*maxHP)+1) and as the
                                     # missile-sized-Dive bound; a rebalance
                                     # of the missile payload must update it
                                     # (pinned by test_missile_frac_matches_
                                     # gamemaster).
_POGODIVES_GATE_MISSILE_FAST = 4.2  # ...and the missile worth this many of
                                    # our fast moves (fitted; plateau 3.8-5.4)
_POGODIVES_TANK_CHEAP_FRAC = 0.15  # 'cheap' tank default: hit <= this * maxHP.
                                   # NOTE: no shipped sheet row uses 'cheap'
                                   # today (v3 made 2v2 gate-only); the rule
                                   # and this default are kept for future
                                   # rows, and at 0.15 the rule is provably
                                   # vacuous vs PvPoke's 2.2 in GL (threshold
                                   # skeptic 2026-08-26) -- a live row should
                                   # override via the row's 'cheap_frac'.

# Per-START-scenario strategy sheet (overnight strict-bar campaign,
# 2026-08-25/26: every start scenario must be >= 0 on BOTH mean rating
# delta and net win flips vs plain PvPoke, per league / opp-IV mode /
# bait mode -- docs/validations/cramorant_strict_bar_2026_08_26.md).
# Key: (my_start_shields, opp_start_shields). None = play plain PvPoke
# from this start (full exemption; generalizes the 2-0 rule).
#   gate: 'always' (3.0) | 'cmp' (3.0 iff we win CMP) | 'cmp_dpt' (cmp
#         AND opp fast DPT below _POGODIVES_GATE_DPT_MAX) | 'cmp_dpt_e'
#         (cmp_dpt AND opp's cheapest charged < 55 energy) | 'off' (1.5)
#   tank_aggr: aggressive multiplier for this start (None = the
#         _POGODIVES_TANK_AGGRESSIVE global, keeping the lab knob live)
#   tank_rule: 'lead' (aggressive unless HP lead > _POGODIVES_TANK_LEAD)
#         | 'cheap' (aggressive only for hits <= _POGODIVES_TANK_CHEAP_FRAC)
# Mechanism notes: the gate's value needs the opponent able to shield
# (it trades a blankable Fly for an unshieldable missile) and CMP won
# (a forced early Dive that eats the opponent's simultaneous charged
# move loses the tempo it buys); the tank's worth is bounded by the
# missile's ~15%-of-bar value, so hits above that are never worth
# eating when shield-ahead.
_POGODIVES_SHEET = {
    # v5 (0v0 discovery 2026-08-26): (CMP AND expensive charged) OR
    # (missile-sized Dive worth >= 4.2 fast moves). Captures 99.8% of
    # the UL 0v0 per-opponent oracle (+1,014 -> +8,258), fixes the
    # UL top-100-SP net-negative (-48 -> +30), GL not regressed.
    (0, 0): {'gate': 'cmp_e_or_dive', 'tank_aggr': None,
             'tank_rule': 'lead'},
    # v7 (2026-09-27): 'surf_gate_dpe' is the gate threshold used INSTEAD
    # of _POGODIVES_DIVE_GATE_DPE when the gulp move is SURF (read only
    # then, so Dive-gulp pages are byte-identical by construction). The
    # 3.0 was derived for Fly vs DIVE: neutral Fly/Dive DPE ratio 1.42,
    # one type step (x1.6) ~2.28 admitted, two steps ~3.64 excluded. With
    # SURF the neutral Fly/Surf ratio is 1.07, so one step is ~1.71 and
    # two steps ~2.65-2.75 -- which 3.0 wrongly admitted (Araquanid 2.65:
    # a resisted Surf into a kept shield, then two Mirror Coats; the only
    # cramorant_certify GL bar failure, Peck / Fly + Surf 0v1, -1,971 net
    # / -155.7 mean). Surf-normalized: 3.0 x 1.07 / 1.42 = 2.25.
    # v8 (2026-09-28, Michael's rule R): 'surf_early_when_behind' keeps the
    # early Surf (the 3.0 gate) while our HP fraction is BELOW the
    # opponent's; only when level or ahead does 'surf_gate_dpe' apply.
    # Behind on HP, the loaded missile is insurance that fires on the
    # opponent's lethal move (Jumpluff, Kingdra: Cramorant loses either way,
    # about +165 rating per cell); ahead, a resisted Surf only spends the
    # tempo the lethal Fly needed (Araquanid: the Fly KO beats Mirror Coat
    # on CMP). This is our strategy sheet, not a PvPoke divergence. Reads
    # only both sides' hp/max_hp (dedup-signature components). Not
    # knife-edged: any lead cutoff in [-0.25, +0.10] is byte-identical.
    (0, 1): {'gate': 'cmp', 'tank_aggr': None, 'tank_rule': 'lead',
             'surf_gate_dpe': 2.25, 'surf_early_when_behind': True},
    (0, 2): {'gate': 'always', 'tank_aggr': None, 'tank_rule': 'lead'},
    # v5: the loaded-opponent tank ported from 2v2, at aggressive 1.9
    # (probe + skeptic 2026-08-26): the loaded condition separates the
    # UL-cheap-hit wins from the GL-nuke drains; 1.4 was BROKEN on the
    # top-100-SP lens in both leagues (skeptic), while 1.9 passes both
    # lenses on all ten pages AND beats 1.4 on global rating.
    # v6 (deep re-verification 2026-09-12): 'lead_ready_ko' = lead_ready
    # PLUS the terminal-KO guard -- if our own charged move already KOs the
    # hitter (affordable now or within two fast moves), declining only buys
    # an overkill missile and leaves the shield unspent; take the shield.
    # Fixed the UL 1v0 top-100-SP negative (rank1 -1.05 @50 / -1.69 @51,
    # all Corviknight: -4.73 -> 0.00, 320 cells better / 0 worse), a
    # byte-identical no-op on every GL page and every other UL opponent.
    # Row-scoped on purpose: applied to every lead row it goes net-negative
    # at UL 1v2 and worsens the failing GL 2v2 slice.
    (1, 0): {'gate': 'off', 'tank_aggr': 1.9, 'tank_rule': 'lead_ready_ko'},
    (1, 1): {'gate': 'always', 'tank_aggr': None, 'tank_rule': 'lead'},
    (1, 2): {'gate': 'always', 'tank_aggr': None, 'tank_rule': 'lead'},
    (2, 0): None,
    # 2v1: EXEMPT again as of 2026-09-10 (Michael). The v4 discovery rule
    # ('cmp_ready_dpt' with dpt_max 0.0150) stopped paying after the
    # Twilight Trails rebalance: it contributes ZERO net wins and costs
    # -1.325 mean in UL, driven entirely by Jellicent, whose SHADOW_BALL
    # was nerfed 100 -> 90 so the "live nuke threat" the gate trades into
    # is no longer worth the forced Dive.
    #
    # Swept before exempting (scripts/cramorant_sensitivity.py + the refit
    # sweep): EVERY setting that lets the rule fire is negative --
    # dpt_max 0.0175 gives -2.9 in GL, 0.020+ loses 2 UL wins, gate 'cmp'
    # and 'always' are far worse. Only turning it off returns to 0.000.
    # That is the fallback the original campaign already documented:
    # "Exemption = exactly 0 everywhere, which satisfies the bar."
    #
    # Exempting is strictly better than the v4 rule on today's data: same
    # total wins (+59 vs plain PvPoke either way) and better mean.
    (2, 1): None,
    # 2v2 v4 (discovery 2026-08-26): the LOADED-OPPONENT tank -- decline
    # the shield at 1.6 only while the opponent's post-throw energy
    # still covers another charged move (else nothing punishes them for
    # many turns; take the shield). Full-4096 certified on all ten
    # pages: worst slice +7,116 net / +1.14 mean, +662k total 2v2
    # win-cells (v3 gate-only was +101k); recovers 80-85% of the old
    # tank's UL Dive+Surf value with its rating cost flipped positive.
    # Gate 'always': with this tank every gate variant passes, so the
    # fitted cmp/dpt/energy gate conditions are dropped (plateaus:
    # aggr [1.55, 2.0], lead [0.30, 0.45]).
    # v6 (2026-09-12): 'lead_ready_chip' = lead_ready PLUS the last-shield
    # chip guard -- on our LAST shield, decline only if the opponent's fast
    # move can actually chip us (more than 1 damage per turn). Against a
    # non-chipping opponent nearly all their damage is charged, so the kept
    # shield is worth a whole charged move and HP does not decay on its own:
    # exactly where hoarding HP beats hoarding a shield. The Gulp Missile's
    # payload is fixed (int(0.15 * their max HP) + 1, percentMaxHP, typing
    # irrelevant), so a 34%-of-our-bar hit can never be bought back by it.
    # This was the only strict-bar failure of the 720-cell grid: GL Peck /
    # Hydro Pump + Surf 2v2 no-bait, Corviknight -3835 flips / -324 mean
    # (PvPoke shields the T34 Air Cutter and wins 662; the 1.6 tank declined
    # it and lost 300 in 3835/4096 spreads). Division-free on purpose: the
    # ratio form at 0.012 split 70 GL cells on Cramorant's own bulk.
    (2, 2): {'gate': 'always', 'tank_aggr': 1.6, 'tank_rule': 'lead_ready_chip'},
}


def _cram_dive_gate_dpe(attacker, defender, gulp_dmg=None, nongulp_dmg=None,
                        gulp_move_id=None):
    """Dive/Surf-ASAP DPE gate for the deciding attacker's policy tier.
    Under pogodives: the per-start-scenario sheet's gate condition.
    ``gulp_dmg``/``nongulp_dmg`` are the caller's stage-fresh charged
    damages; the 0v0 'cmp_e_or_dive' mode reads ``gulp_dmg`` (the
    'draw' candidate that read both was measured and rejected
    2026-08-26). ``gulp_move_id`` is the gulp slot's moveId: when it is
    'SURF' and the row carries 'surf_gate_dpe', that value replaces
    _POGODIVES_DIVE_GATE_DPE wherever the row would return it (v7, row
    (0,1) only; the 3.0 was fitted to Fly vs DIVE) -- unless the row also
    carries 'surf_early_when_behind' and the attacker's HP fraction is
    below the defender's (v8 rule R), which keeps the 3.0. A DIVE gulp --
    or a caller that passes no id -- never reads either field.
    All inputs (both sides' stats, moves, max HP, start shields, and
    live in-fight state like defender.energy) are dedup-signature
    functions per the pinned constraint below."""
    if getattr(attacker, '_pogodives', False):
        entry = _POGODIVES_SHEET.get(getattr(attacker, '_start_shields', None))
        if entry is None:
            return _CRAM_DIVE_GATE_DPE
        gate = entry['gate']
        pg = _POGODIVES_DIVE_GATE_DPE
        if gulp_move_id == 'SURF' and 'surf_gate_dpe' in entry:
            # v8 rule R: behind on HP fraction keeps the 3.0 gate.
            if not (entry.get('surf_early_when_behind')
                    and attacker.hp / attacker.max_hp
                    < defender.hp / defender.max_hp):
                pg = entry['surf_gate_dpe']
        if gate == 'always':
            return pg
        if gate == 'off':
            return _CRAM_DIVE_GATE_DPE
        if gate == 'cmp_e_or_dive':
            # 0v0 discovery rule (2026-08-26, 99.8% of the UL oracle):
            # dive-rush iff (CMP won AND the opponent's charged moves
            # are all expensive) OR (the Dive itself is missile-sized
            # against them AND the missile is worth >= 4.2 of our fast
            # moves) -- the second branch recovers the low-attack
            # spreads' wins the plain CMP condition discarded.
            cheapest = min((c.get('energy', 100)
                            for c in defender.charged_moves), default=100)
            if (attacker.atk >= defender.atk
                    and cheapest >= _POGODIVES_GATE_0V0_MIN_ENERGY):
                return pg
            if gulp_dmg is not None:
                missile = int(_POGODIVES_GATE_MISSILE_FRAC
                              * defender.max_hp) + 1
                fast = attacker.fast_move_damage(defender)
                if (gulp_dmg >= _POGODIVES_GATE_MISSILE_FRAC
                        * defender.max_hp
                        and missile >= _POGODIVES_GATE_MISSILE_FAST * fast):
                    return pg
            return _CRAM_DIVE_GATE_DPE
        # cmp family: the forced early Dive only pays when we win CMP.
        if attacker.atk < defender.atk:
            return _CRAM_DIVE_GATE_DPE
        if gate in ('cmp_dpt', 'cmp_dpt_e', 'cmp_ready_dpt'):
            turns = defender.fast_move.get('_turns', 1)
            dpt = (defender.fast_move_damage(attacker) / turns
                   / attacker.max_hp)
            if dpt >= entry.get('dpt_max', _POGODIVES_GATE_DPT_MAX):
                return _CRAM_DIVE_GATE_DPE
        if gate == 'cmp_dpt_e':
            if min((c.get('energy', 100) for c in defender.charged_moves),
                   default=100) >= 55:
                return _CRAM_DIVE_GATE_DPE
        if gate == 'cmp_ready_dpt':
            # 2v1 discovery rule (2026-08-26): additionally require the
            # opponent's charged moves to be EXPENSIVE and THROWABLE
            # RIGHT NOW (they hold the energy) -- the forced Dive
            # converts only when it trades into a live nuke threat
            # rather than feeding a bait cycle. Live-state energy read:
            # same class as the lead rule's hp read.
            cheapest = min((c.get('energy', 100)
                            for c in defender.charged_moves), default=100)
            if (cheapest < _POGODIVES_GATE_MIN_ENERGY
                    or defender.energy < cheapest):
                return _CRAM_DIVE_GATE_DPE
        return pg
    return _CRAM_DIVE_GATE_DPE


def _cram_tank_mult(attacker, defender, damage, attacker_energy_after=None):
    """Prey-holder tank threshold for the DEFENDER's shield decision --
    used both at the actual decision (pvpoke_simulate_shield) and in the
    attacker's would_shield MODEL of it (perfect-information convention,
    like the rest of PvPoke's shared heuristics). Under pogodives: the
    per-start-scenario sheet's tank rule. ``damage`` is the incoming
    charged hit being tanked/shielded; ``attacker_energy_after`` is the
    attacker's energy AFTER paying for this throw (at the real decision
    the main loop has already deducted it, so callers pass
    attacker.energy; the would_shield model subtracts the move cost).
    PINNED CONSTRAINT (plan doc 2026-08-25): inputs must be functions
    of the dedup-signature components -- hp/max_hp/atk/moves/energy on
    both sides and the start scenario qualify; adding anything else
    requires re-proving signature-dedup soundness
    (tests/test_signature_cramorant.py)."""
    if getattr(defender, '_pogodives', False):
        entry = _POGODIVES_SHEET.get(getattr(defender, '_start_shields', None))
        if entry is None:
            return _CRAM_TANK_MULT
        aggr = entry['tank_aggr']
        if aggr is None:
            aggr = _POGODIVES_TANK_AGGRESSIVE
        rule = entry['tank_rule']
        if rule == 'lead_ready_ko':
            # Terminal-KO guard (v6, row (1,0)): if one of OUR charged moves
            # KOs the hitter and is affordable now or within two fast moves,
            # the missile a decline would buy is overkill and the declined
            # shield is never spent -- shield. Evaluated before the lead
            # test so it also overrides the aggressive path.
            gain = defender.fast_move.get('energyGain', 0)
            if any(defender.energy + 2 * gain >= cm.get('energy', 100)
                   and defender.charged_move_damage(cm, attacker) >= attacker.hp
                   for cm in defender.charged_moves):
                return _POGODIVES_TANK_CONSERVATIVE
        if rule == 'cheap':
            frac = entry.get('cheap_frac', _POGODIVES_TANK_CHEAP_FRAC)
            return (aggr if damage <= frac * defender.max_hp
                    else _POGODIVES_TANK_CONSERVATIVE)
        lead = (defender.hp / defender.max_hp
                - attacker.hp / attacker.max_hp)
        if lead > _POGODIVES_TANK_LEAD:
            return _POGODIVES_TANK_CONSERVATIVE
        if rule in ('lead_ready', 'lead_ready_chip', 'lead_ready_ko'):
            # Decline the shield only while the opponent stays LOADED:
            # if this throw empties their bar below their cheapest
            # charged move, take the shield -- the HP buys a missile
            # now but nothing punishes them for many turns (2v2
            # discovery, 2026-08-26).
            cheapest = min((c.get('energy', 100)
                            for c in attacker.charged_moves), default=100)
            if (attacker_energy_after is None
                    or attacker_energy_after < cheapest):
                return _POGODIVES_TANK_CONSERVATIVE
        if rule == 'lead_ready_chip' and defender.shields < 2:
            # Last-shield chip guard (v6, row (2,2)): on our last shield,
            # decline only if the opponent's fast move can chip us -- more
            # than 1 damage per turn (the damage formula's +1 floor). A
            # non-chipping opponent's damage is all charged, so the kept
            # shield is worth a whole charged move and our HP does not
            # decay on its own; the fixed-payload missile cannot buy back a
            # third of our bar. _turns is set by simulate() at battle start;
            # the cooldown fallback covers unit probes outside a battle.
            fm = attacker.fast_move
            turns = fm.get('_turns') or max(1, fm.get('cooldown', 500) // 500)
            if attacker.fast_move_damage(defender) <= turns:
                return _POGODIVES_TANK_CONSERVATIVE
        return aggr
    return _CRAM_TANK_MULT


# Tier-sensitivity probe. None (the default) = off. A caller sets it to a
# two-item list [watched, False] around a simulate() in which every side in
# the tuple ``watched`` plays the pvpoke tier (its ``_pogodives`` flag
# False); membership is by identity (``is``), never ``==``. For each
# watched ``bp``, every read of the pogodives rules for ``bp`` -- the Dive
# rule when ``bp`` decides, the tank rule when ``bp`` is the shielding
# defender, at the real shield decision and in would_shield's model of it
# -- then also evaluates the rule as the pogodives tier would (the flag
# True when _sheet_active(bp, opponent), the predicate simulate()'s
# marking uses) and sets item 1 to True when the read's boolean outcome
# differs. Those reads are the only places the two tiers part
# (pogodives_dp and pogodives_shield only delegate), and the extra
# evaluation writes only the damage caches, whose entries are functions of
# their keys. A battle that
# ends with item 1 still False is therefore the battle the pogodives tier
# fights, decision for decision. Rule U1 is watched too: at each decision
# where ``bp``'s policy chose a fast move, _strat_u1 sets item 1 when U1
# would throw (in every start scenario, U1 has no sheet row). Only the
# watched sides are probed: to share battles between both-pvpoke and
# both-pogodives sims, watch both seats (a side left out is not probed, and
# its U1 and sheet reads can part the tiers unflagged).
_TIER_PROBE: "list | None" = None


def _tier_watches(probe, bp) -> bool:
    """Whether ``bp`` is (by identity) one of the probe's watched sides."""
    for w in probe[0]:
        if w is bp:
            return True
    return False


def _sheet_active(bp, opponent) -> bool:
    """Whether a pogodives-tier ``bp`` runs a _POGODIVES_SHEET row against
    ``opponent``: its start scenario (``bp._start_shields``) has a row, and
    the opponent is not a Cramorant. The one predicate shared by
    simulate()'s marking and the tier probe (_tier_probe_on), so the probe
    can never watch fewer sheet reads than the strat makes."""
    return (_POGODIVES_SHEET.get(bp._start_shields) is not None
            # Mirror exemption: no sheet against a Cramorant. The rows
            # were tuned against PvPoke's AI; sheet vs sheet has no
            # stable best reply (both Dive on one turn, CMP decides), so
            # the mirror falls back to PvPoke + U1 for both sides.
            and _base_species_id(opponent) != 'cramorant')


def _tier_probe_on(bp, opponent) -> bool:
    """Whether the tier probe watches ``bp`` (facing ``opponent``) now and
    has not fired yet."""
    probe = _TIER_PROBE
    return (probe is not None and not probe[1] and _tier_watches(probe, bp)
            and not bp._pogodives
            and _sheet_active(bp, opponent))


def _cram_gate_below(ratio, attacker, defender, **kw) -> bool:
    """``ratio < _cram_dive_gate_dpe(attacker, defender, **kw)``, under the
    tier probe (see _TIER_PROBE)."""
    below = ratio < _cram_dive_gate_dpe(attacker, defender, **kw)
    if _TIER_PROBE is not None and _tier_probe_on(attacker, defender):
        attacker._pogodives = True
        try:
            if (ratio < _cram_dive_gate_dpe(attacker, defender, **kw)) != below:
                _TIER_PROBE[1] = True
        finally:
            attacker._pogodives = False
    return below


def _tier_probe_tank(attacker, defender, damage, attacker_energy_after,
                     below) -> None:
    """Tier probe (see _TIER_PROBE) of a prey-holding defender's tank read
    whose plain outcome ``damage * _cram_tank_mult(...) < defender.hp`` was
    ``below``."""
    if _tier_probe_on(defender, attacker):
        defender._pogodives = True
        try:
            if (damage * _cram_tank_mult(attacker, defender, damage,
                                         attacker_energy_after)
                    < defender.hp) != below:
                _TIER_PROBE[1] = True
        finally:
            defender._pogodives = False


def _has_pogodives_marker(policy):
    """True when a policy callable (or a functools.partial over one)
    carries the pogodives marker."""
    return bool(getattr(policy, '_pogodives_marker', False)
                or getattr(getattr(policy, 'func', None),
                           '_pogodives_marker', False))


def _has_strat_u1_marker(policy):
    """True when a policy callable (or a functools.partial over one)
    carries the U1-only marker (strat_u1_dp)."""
    return bool(getattr(policy, '_strat_u1_marker', False)
                or getattr(getattr(policy, 'func', None),
                           '_strat_u1_marker', False))


def _base_species_id(bp: "BattlePokemon") -> "str | None":
    """PvPoke's form-INVARIANT speciesId (changeForm never rewrites it):
    the STARTING form's species_id, or None for non-form-change species.
    The Cramorant AI/shield rules key on `speciesId == "cramorant"`, which
    stays true in every prey form."""
    fc = bp._form_change
    return fc.forms[0].species_id if fc is not None else None


def _holding_prey(bp: "BattlePokemon") -> bool:
    """True when bp is a Cramorant currently holding prey (Gulping or
    Gorging form) -- mirrors PvPoke's activeFormId checks."""
    fc = bp._form_change
    return (fc is not None
            and fc.forms[bp._form_idx].species_id
                in ('cramorant_gulping', 'cramorant_gorging'))


def _is_instant(move: dict) -> bool:
    """PvPoke's move.hasTag('instant'): an auto-fired charged move that
    skips the charge-up entirely -- unshieldable, no Mimikyu disguise
    interaction, and never triggers an opposing Gulp Missile."""
    return 'instant' in move.get('tags', ())


def _is_meteor(bp: "BattlePokemon") -> bool:
    """PvPoke's `activeFormId == "minior_meteor"` (ActionLogic.js:255, 261,
    1256): Minior currently in its Meteor shell."""
    return bp.active_form_sid == 'minior_meteor'


def _apply_hp_form_trigger(defender: "BattlePokemon",
                           attacker: "BattlePokemon") -> bool:
    """PvPoke Battle.js:1644-1670 -- the HP-threshold form change, checked
    at the end of EVERY useMove (fast or charged, shielded or not) on the
    defender: when the current form's trigger is 'hp' and
    hp / max_hp < amount with hp > 0, change into the target form. Minior
    (Meteor) -> Core at under 50%. One-way: Core's own trigger is
    battle_start, which only fires in simulate()'s setup. ``max_hp`` is
    PvPoke's ``stats.hp``, which changeForm never rewrites.

    NOT modeled: PvPoke adds the gamemaster ``animationTime`` (5000 ms for
    Minior) to its wall-clock ``time`` here. That clock only feeds the
    timeline display and the 240 s time-out check (Battle.js:636); turns
    and cooldowns are untouched, so a fight that never approaches the
    limit is unaffected. Our cap is MAX_TURNS, which is not time-based.

    Returns True when a change happened (callers log it)."""
    fc = defender._form_change
    if fc is None:
        return False
    fd = fc.forms[defender._form_idx]
    if fd.trigger != 'hp' or not fd.hp_amount:
        return False
    if defender.hp / defender.max_hp < fd.hp_amount and defender.hp > 0:
        defender.change_form(attacker, fd.target_idx)
        return True
    return False


def pvpoke_simulate_shield(attacker: "BattlePokemon", defender: "BattlePokemon", move: dict,
                           mechanics: str = 'new') -> bool:
    """
    PvPoke's simulate-mode shield policy (Battle.js line 1077).

    ``mechanics`` is threaded through to ``would_shield`` for the experimental
    new-turn-system scaffold (mechanics='new'). NOTE: the audit of 2026-06-24
    found NO mechanically-grounded new-clock adjustment for the shield policy
    -- the only turn-based gate (the selfDefenseDebuffing cycle-KO branch's
    ``turns_to_next >= att_turns_to_next`` comparison) shifts +1 on BOTH sides
    under the new clock (defender's and attacker's charged both resolve one
    turn later), so it washes out. The parameter is plumbed for future
    re-tuning; today new == legacy for the shield decision. (The grounded
    new-clock adjustments live in _calc_turns_to_live and _optimize_move_timing.)

    For standard charged moves: always shield (useShield = true).
    For selfBuffing moves (sub-filtered to self-atk-buff / opp-def-debuff):
    use the wouldShield heuristic.
    This mirrors Battle.js: useShield = true, then overridden only for
    move.selfBuffing (Battle.js:1090-1101) and for the
    defender-bestChargedMove-selfDefenseDebuffing branch (Battle.js:1105-1124)
    where the defender saves shields for the post-self-debuff window.

    Note the INCOMING move's selfDefenseDebuffing flag routes nothing in
    Battle.js: its only selfDefenseDebuffing test (line 1105) is on the
    defender's own bestChargedMove. A self-def-debuffing nuke like
    Superpower is not selfBuffing (GameMaster.js:873 sets selfBuffing only
    for positive self-buffs and guaranteed opponent debuffs), so PvPoke
    simply always-shields it. We previously also routed incoming
    selfDefenseDebuffing moves through wouldShield -- a port error removed
    2026-06-13 (see DEVELOPER_NOTES "Resolved engine divergences").
    """
    if defender.shields <= 0:
        if _shield_trace:
            _policy_log.append(
                f"  shield({defender.species} sh=0 vs {move.get('moveId')}): False (no shields)")
        return False

    use_shield = True  # Battle.js:1084 default

    # PvPoke Battle.js lines 1083-1101: use wouldShield heuristic for
    # self-buffing moves and guaranteed opponent-def-debuff moves.
    # PvPoke's selfBuffing flag (GameMaster.js:873) covers all guaranteed
    # opponent debuffs AND positive self-buffs.  The shield check
    # (Battle.js:1090-1101) sub-filters to self-atk-buff or opp-def-debuff
    # before routing to wouldShield.  We replicate that sub-filter here.
    self_buffing = move.get('selfBuffing', False)
    buffs = move.get('buffs')
    bt    = move.get('buffTarget')
    # PvPoke Battle.js:1091-1100 sub-filter: self-atk-buff or opp-def-debuff;
    # buffTarget 'both' qualifies via buffsSelf[0] > 0 or buffsOpponent[1] < 0.
    _bs = move.get('buffsSelf')
    _bo = move.get('buffsOpponent')
    sb_subroute = (self_buffing and buffs is not None
                   and ((bt == 'self' and buffs[0] > 0)
                        or (bt == 'opponent' and buffs[1] < 0)
                        or (bt == 'both' and _bs is not None
                            and _bo is not None
                            and (_bs[0] > 0 or _bo[1] < 0))))
    use_heuristic_incoming = sb_subroute
    if use_heuristic_incoming:
        use_shield = would_shield(attacker, defender, move, mechanics=mechanics)
        if _shield_trace:
            tag = "oppDefDebuff" if bt == 'opponent' else "selfBuff"
            _policy_log.append(
                f"  shield({defender.species} sh={defender.shields} vs"
                f" {move.get('moveId')} [incoming {tag}]): → wouldShield={use_shield}")

    # Battle.js:1105-1124 -- defender saves shields for its own post-self-
    # defense-debuff fragility window.  Fires when defender.bestChargedMove
    # is selfDefenseDebuffing.  Two sub-branches by attacker.shields.
    d_best_idx, d_best_cm = _estimate_best_cm(defender, attacker)
    if d_best_cm is not None and d_best_cm.get('selfDefenseDebuffing', False):
        sd_value = would_shield(attacker, defender, move, mechanics=mechanics)
        if attacker.shields > 0:
            use_shield = sd_value
            if _shield_trace:
                _policy_log.append(
                    f"  shield({defender.species} sh={defender.shields} vs"
                    f" {move.get('moveId')} [defBestCM={d_best_cm.get('moveId')} selfDefDebuff,"
                    f" attShields={attacker.shields}]): → wouldShield={sd_value}")
        else:
            # Battle.js:1169 reads the shield-decider's activeChargedMoves[0]
            # (the real post-shuffle slot 0), not its cheapest move.
            a_first = _priority_cm(attacker, defender)
            if a_first is not None:
                d_fast_energy = defender.fast_move.get('energyGain', 5)
                d_fast_turns  = defender.fast_move.get('_turns', 1)
                d_fast_dmg    = defender.fast_move_damage(attacker)
                fast_to_next = math.ceil(
                    max(0, d_best_cm['energy'] - defender.energy) / d_fast_energy)
                turns_to_next = fast_to_next * d_fast_turns
                cycle_dmg = (fast_to_next * d_fast_dmg
                             + defender.charged_move_damage(d_best_cm, attacker))

                a_fast_energy = attacker.fast_move.get('energyGain', 5)
                a_fast_turns  = attacker.fast_move.get('_turns', 1)
                att_fast_to_next = math.ceil(
                    max(0, a_first['energy'] - attacker.energy) / a_fast_energy)
                att_turns_to_next = att_fast_to_next * a_fast_turns
                if attacker.cmp_atk > defender.cmp_atk:
                    att_turns_to_next -= 1

                if (turns_to_next >= att_turns_to_next
                        and attacker.hp <= cycle_dmg):
                    use_shield = sd_value
                    if _shield_trace:
                        _policy_log.append(
                            f"  shield({defender.species} sh={defender.shields} vs"
                            f" {move.get('moveId')} [defBestCM={d_best_cm.get('moveId')} selfDefDebuff,"
                            f" attShields=0, cycleKO]): → wouldShield={sd_value}")
                elif _shield_trace:
                    _policy_log.append(
                        f"  shield({defender.species} sh={defender.shields} vs"
                        f" {move.get('moveId')} [defBestCM={d_best_cm.get('moveId')} selfDefDebuff,"
                        f" attShields=0, no cycleKO: hp={attacker.hp} cycleDmg={cycle_dmg}"
                        f" turnsCmp={turns_to_next}vs{att_turns_to_next}]): keep useShield={use_shield}")

    # Aegislash Shield form: don't waste shields if damage < half HP
    # PvPoke Battle.js:1126
    if (defender._form_change is not None
            and defender._form_change.forms[defender._form_idx].species_id == 'aegislash_shield'
            and attacker.charged_move_damage(move, defender) * 2 < defender.hp):
        if _shield_trace:
            _policy_log.append(
                f"  shield({defender.species} sh={defender.shields} vs"
                f" {move.get('moveId')}): False (Aegislash Shield suppression)")
        return False

    # Cramorant (pvpoke 78c64048a, Battle.js:1188-1198): two more !sandbox
    # shield gates. Both route to wouldShield upstream, whose own matching
    # tail rules (would_shield below) make the result False whenever the
    # gate predicate holds -- so return False directly, same shape as the
    # Aegislash suppression above.
    # Gate 1: a prey-holding Cramorant tanks weak charged attacks so Gulp
    # Missile fires earlier.
    _prey_dmg = (attacker.charged_move_damage(move, defender)
                 if _holding_prey(defender) else None)
    _prey_below = (_prey_dmg is not None
                   and _prey_dmg * _cram_tank_mult(attacker, defender,
                                                   _prey_dmg, attacker.energy)
                       < defender.hp)
    if _prey_dmg is not None and _TIER_PROBE is not None:
        _tier_probe_tank(attacker, defender, _prey_dmg, attacker.energy,
                         _prey_below)
    if _prey_below:
        if _shield_trace:
            _policy_log.append(
                f"  shield({defender.species} sh={defender.shields} vs"
                f" {move.get('moveId')}): False (Cramorant prey suppression)")
        return False
    # Gate 2: don't shield early weak Cramorant charged moves (comment
    # upstream says "Dives or Surfs" but the code has no move filter) --
    # save shields for after the Gulp Missile debuff.
    if (_base_species_id(attacker) == 'cramorant'
            and attacker.charged_move_damage(move, defender) / defender.hp < 0.33):
        if _shield_trace:
            _policy_log.append(
                f"  shield({defender.species} sh={defender.shields} vs"
                f" {move.get('moveId')}): False (vs-Cramorant weak-move save)")
        return False

    if _shield_trace and not use_heuristic_incoming and not (d_best_cm is not None and d_best_cm.get('selfDefenseDebuffing', False)):
        _policy_log.append(
            f"  shield({defender.species} sh={defender.shields} vs"
            f" {move.get('moveId')}): True (always shield)")
    return use_shield

def pogodives_dp(attacker: "BattlePokemon", defender: "BattlePokemon",
                 *, bait_shields: bool = True,
                 mechanics: str = 'new') -> "int | None":
    """The "PoGoDives strat" charged policy (tier 3): pvpoke_dp with the
    tuned Cramorant rules active for the side it is passed for.

    The function itself just delegates -- the behavior change rides the
    `_pogodives_marker` attribute, which simulate() reads at battle
    start to set the side's `_pogodives` flag (per-side semantics: a
    Cramorant OPPONENT keeps playing pure PvPoke unless its own
    policies carry the marker). For every non-Cramorant situation the
    output is byte-identical to pvpoke_dp, EXCEPT for the universal
    rules: the marker also turns on the side's `_strat_universal` switch
    (rule U1, _strat_threat_override), which applies to every species.
    pvpoke_dp itself is unchanged (tests/test_strat_threat_override.py)."""
    return pvpoke_dp(attacker, defender, bait_shields=bait_shields,
                     mechanics=mechanics)


pogodives_dp._pogodives_marker = True


def pogodives_shield(attacker: "BattlePokemon", defender: "BattlePokemon",
                     move: dict, mechanics: str = 'new') -> bool:
    """The "PoGoDives strat" shield policy (tier 3) -- see pogodives_dp."""
    return pvpoke_simulate_shield(attacker, defender, move,
                                  mechanics=mechanics)


pogodives_shield._pogodives_marker = True


def strat_u1_dp(attacker: "BattlePokemon", defender: "BattlePokemon",
                *, bait_shields: bool = True,
                mechanics: str = 'new') -> "int | None":
    """The "U1 alone" charged policy: pvpoke_dp plus the universal rule U1
    (the side's `_strat_universal` switch), WITHOUT the Cramorant
    start-scenario sheet. A lab / certification config (the Cramorant
    "US" policy pair), not a page tier.

    Like pogodives_dp it only delegates; the behavior rides the
    `_strat_u1_marker` attribute, which simulate() reads at battle start
    to turn on `_strat_universal` only. It carries no `_pogodives_marker`,
    so the side's `_pogodives` (sheet) flag stays False and every
    Cramorant rule read plays PvPoke. For a side that never has a sheet
    row (a non-Cramorant, or the mirror) it is pogodives_dp exactly. Pair
    it with a shield policy WITHOUT the pogodives marker (the default
    pvpoke_simulate_shield): pogodives_shield would turn the sheet on."""
    return pvpoke_dp(attacker, defender, bait_shields=bait_shields,
                     mechanics=mechanics)


strat_u1_dp._strat_u1_marker = True


def _disguise_absorbs(bp: "BattlePokemon", move: dict) -> bool:
    """bp's intact Disguise would take `move`, unshielded, for 1 damage:
    the condition of simulate()'s charged-hit resolution."""
    return (bp._form_disguise_active
            and bp.current_form_trigger == 'charged_move_damage'
            and bp._form_change is not None
            and bp._form_change.effect == 'protect'
            and not _is_instant(move))


def _strat_threat_override(attacker: "BattlePokemon",
                           defender: "BattlePokemon") -> "int | None":
    """PoGoDives-strat universal rule U1, "threat override": the charged
    move to throw INSTEAD of a fast move, or None to keep the fast move.

    A deliberate PoGoDives-strat rule, NOT a PvPoke port (PvPoke has no
    such check; docs/pogodives_strat_universal_rules.md is the design of
    record). simulate() calls it only for a side whose _strat_universal
    switch is on (or for the tier probe's watched side, see _TIER_PROBE),
    and only after that side's charged policy returned None (a wait / fast
    move), so it never replaces a throw the policy chose.

    Rule: if the attacker has 0 shields, and the defender can afford a
    charged move (any of its charged_moves, energy only) whose damage at
    the current stages KOs the attacker (>= attacker.hp), then throw the
    attacker's highest-damage affordable charged move (first in
    charged_moves order on a damage tie); None when nothing is affordable.

    Two refinements narrow "can KO":
      - Disguise: a hit the attacker's intact Mimikyu Disguise would
        absorb deals 1, so it is not lethal (_disguise_absorbs).
      - Tempo: no throw while the defender is mid fast move and cannot
        act before the attacker's next decision. A charged move resets
        both cooldowns, so throwing there only lets the defender throw
        sooner.

    Known limits (the design doc's list):
      - "can KO" is not "will KO": the defender's own policy may be
        deferring (bandaid[910], a near-KO wait), and throwing releases
        it. No state-only test separates those cells from the gains.
        DECIDED, not an oversight: asking the defender's own policy
        "would you throw now?" repairs these cells (+4,964 points on the
        top-250 GL/UL grids, 82 cells), but it makes the strat lean on
        PvPoke-AI deferrals a human holding a lethal move would not
        make. The strat plays the opponent it could really face, so the
        cells stay a stated limit (design doc, "Refinements").
      - Nothing happens while the attacker still has shields (turnsToLive
        assumes it will shield).
      - The pick is the plain max-damage move: no double-fire rule, no
        self-buff / debuff awareness; it does not consult the DP plan.
      - Fast-move KOs (holding a 3-5 turn fast move) are not covered.

    Reads only hp, shields, energies and the damage caches (whose entries
    are functions of their keys); writes no other state."""
    if attacker.shields > 0:
        return None
    if not any(defender.energy >= m['energy']
               and not _disguise_absorbs(attacker, m)
               and defender.charged_move_damage(m, attacker) >= attacker.hp
               for m in defender.charged_moves):
        return None
    turns = attacker.fast_move.get('cooldown', 500) // 500
    cd = defender.cooldown
    if cd > turns or (cd == turns and cd > 0
                      and attacker.cmp_atk > defender.cmp_atk):
        return None
    best, best_dmg = None, -1
    for i, m in enumerate(attacker.charged_moves):
        if attacker.energy >= m['energy']:
            d = attacker.charged_move_damage(m, defender)
            if d > best_dmg:
                best, best_dmg = i, d
    return best


def _strat_u1(attacker: "BattlePokemon",
              defender: "BattlePokemon") -> "int | None":
    """simulate()'s call of rule U1 for a side whose charged policy chose a
    fast move: the override for a side on the strat; for the tier probe's
    watched side on the PvPoke tier, flag the probe when U1 WOULD throw
    (the battles part there) and keep the fast move."""
    if attacker._strat_universal:
        idx = _strat_threat_override(attacker, defender)
        if idx is not None and _policy_debug:
            _policy_log.append(
                f"  U1[threat]: {attacker.species} fires "
                f"{attacker.charged_moves[idx].get('moveId')} "
                f"(energy={attacker.energy}, hp={attacker.hp})")
        return idx
    probe = _TIER_PROBE
    if (probe is not None and not probe[1] and _tier_watches(probe, attacker)
            and _strat_threat_override(attacker, defender) is not None):
        probe[1] = True
    return None


def use_first_available(attacker: "BattlePokemon", defender: "BattlePokemon",
                        mechanics: str = 'new') -> "int | None":
    """Throw the first charged move we have enough energy for."""
    for i, move in enumerate(attacker.charged_moves):
        if attacker.energy >= move['energy']:
            return i
    return None

def bait_with_cheapest(attacker: "BattlePokemon", defender: "BattlePokemon",
                       mechanics: str = 'new') -> "int | None":
    """
    Bait-shield heuristic: if defender has shields, prefer the cheapest charged
    move first; otherwise use the highest-damage move available.
    """
    affordable = [
        (i, m) for i, m in enumerate(attacker.charged_moves)
        if attacker.energy >= m['energy']
    ]
    if not affordable:
        return None
    if defender.shields > 0:
        # Throw cheapest to bait a shield
        return min(affordable, key=lambda im: im[1]['energy'])[0]
    else:
        # No shields -- throw highest damage
        return max(affordable, key=lambda im: im[1]['power'])[0]

def no_bait(attacker: "BattlePokemon", defender: "BattlePokemon",
            mechanics: str = 'new') -> "int | None":
    """
    Never bait: always fire the affordable move with the highest actual
    damage-per-energy, regardless of whether the defender has shields.
    Corresponds to PvPoke's bait toggle set to 'Off'.
    """
    affordable = [
        (i, m) for i, m in enumerate(attacker.charged_moves)
        if attacker.energy >= m['energy']
    ]
    if not affordable:
        return None
    def actual_dpe(im):
        i, m = im
        return attacker.charged_move_damage(m, defender) / m['energy']
    return max(affordable, key=actual_dpe)[0]

def pvpoke_ai(attacker: "BattlePokemon", defender: "BattlePokemon",
              mechanics: str = 'new') -> "int | None":
    """
    Mimic PvPoke's ActionLogic AI:
    - When defender has shields: throw the cheapest affordable move (bait).
    - When defender has no shields: throw the affordable move with the highest
      actual damage-per-energy (bestChargedMove in PvPoke terms).
    Fires as soon as any move is affordable; does not wait for a 'better' move.
    """
    affordable = [
        (i, m) for i, m in enumerate(attacker.charged_moves)
        if attacker.energy >= m['energy']
    ]
    if not affordable:
        return None
    if defender.shields > 0:
        return min(affordable, key=lambda im: im[1]['energy'])[0]
    else:
        def actual_dpe(im):
            i, m = im
            dmg = attacker.charged_move_damage(m, defender)
            return dmg / m['energy']
        return max(affordable, key=actual_dpe)[0]

def _calc_turns_to_live(
    attacker: "BattlePokemon",
    defender: "BattlePokemon",
    mechanics: str = 'new',
) -> float:
    """
    Port of PvPoke's turnsToLive sub-DP (ActionLogic.js lines 38-138).

    ``mechanics`` is threaded as scaffold for the experimental new-turn-system
    decision layer, but currently produces NO behavior change: new == legacy
    here. A "+1 on the charged-KO branch under new" correction was tried
    (mechanically grounded -- the defender's charged KO lands one turn later)
    and REVERTED 2026-06-24: feeding the inflated ttl into pvpoke_dp's fire_now
    made glass-cannon attackers (e.g. Aegislash Blade) DELAY their lethal
    charged move and bleed HP, regressing ~8+ GL matchups vs the
    new-resolution/legacy-decisions baseline (Aegislash Blade vs Tinkaton 2-1:
    644 -> 132). The grounded new-clock decision changes are being rebuilt
    against a non-regression corpus (see scripts and docs/validations); until a
    change clears that floor, new uses the legacy decision path verbatim.

    Simulates the defender's attack sequence to estimate how many turns until
    the attacker is KO'd.  Returns math.inf if a KO is not found.

    State tuple: (hp, opEnergy, turn, shields)
      hp        – attacker's remaining HP
      opEnergy  – defender's energy
      turn      – turns into the future for this state
      shields   – attacker's remaining shields

    The original PvPoke code does ``queue.unshift()`` and ``queue.shift()``
    (push/pop at the front).  Both ends behave like a stack here -- we read
    the most-recently-pushed state next -- so a list with ``append()``/
    ``pop()`` (LIFO) gives identical exploration order in O(1) per op,
    instead of the O(n) ``insert(0, ...)`` / ``pop(0)`` the dict version
    used.

    When attacker shields > 0 the DP models the defender baiting with their
    cheapest charged move (shielded → 1 damage).  When shields == 0 it
    checks whether any charged move would KO.
    """
    opp_fast_damage   = defender.fast_move_damage(attacker)
    if _CALC_TTL_JIT is not None:
        # fast_move_damage() above left the defender holding its damage
        # entry vs this attacker at the current stages; the entry's memo
        # covers every other kernel input (see BattlePokemon._ttl_memo).
        memo = defender._ttl_memo
        if memo is not None:
            memo_key = (attacker.hp, attacker.shields,
                        defender.energy, defender.cooldown)
            hit = memo.get(memo_key)
            if hit is not None:
                return hit
    opp_fast_energy   = defender.fast_move.get('energyGain', 5)
    opp_fast_turns    = defender.fast_move.get('_turns', 1)
    atk_fast_turns    = attacker.fast_move.get('_turns', 1)
    wins_cmp          = attacker.cmp_atk >= defender.cmp_atk

    # Build initial state (ActionLogic.js:45-56): PvPoke keys on
    # `opponent.cooldown != 0`, NOT on whether a fast is in flight. The two
    # agree in normal flow (a landing fast still shows cooldown 1 at decision
    # time) and differ only after the Minior form-animation cooldown reset
    # (Battle.js:548), when a fast is in flight at cooldown 0 and PvPoke's
    # TTL ignores it. Our `defender.cooldown` is in turns, = PvPoke's / 500.
    if defender.cooldown > 0:
        initial = (attacker.hp - opp_fast_damage,
                   min(ENERGY_CAP, defender.energy + opp_fast_energy),
                   defender.cooldown,
                   attacker.shields)
    else:
        initial = (attacker.hp,
                   defender.energy,
                   0,
                   attacker.shields)

    if _CALC_TTL_JIT is not None:
        # Numba-JIT'd kernel (same loop as the pure-Python below).
        # Defender-side damage/energy buffers were rebuilt alongside the
        # damage cache by fast_move_damage() above -- no per-call asarray.
        # The CMP turn bonus is loop-invariant, so it's hoisted here.
        cmp_bonus = (attacker.cmp_atk > defender.cmp_atk
                     and defender.fast_move.get('cooldown', 500)
                         % attacker.fast_move.get('cooldown', 500) == 0)
        ok, ttl = _CALC_TTL_JIT(
            initial[0], initial[1], initial[2], initial[3],
            opp_fast_damage, opp_fast_energy, opp_fast_turns,
            atk_fast_turns, wins_cmp, cmp_bonus,
            defender._cached_charged_dmgs_np, defender._cm_energy_np,
            ENERGY_CAP,
        )
        if ok:
            # Keep the historical return types: int for finite, math.inf
            # otherwise (turn counts are small, exact in float64).
            res = math.inf if ttl == math.inf else int(ttl)
            if memo is not None:
                memo[memo_key] = res
            return res
        # stack overflow (rare) → fall through to the exact Python loop

    # Pure-Python fallback (numba unavailable). Same algorithm as the JIT
    # in _dp_jit.py -- kept so the project still runs without numba.
    # Hoist defender's charged-move energy + damage into parallel arrays so
    # the inner loop avoids method/dict lookups. The damage cache was
    # populated by defender.fast_move_damage(attacker) above.
    # PvPoke iterates opponent.activeChargedMoves -- the frozen post-shuffle
    # order (Pokemon.js:752-833) -- and the order is load-bearing (see
    # _ensure_dmg_cache).
    _order      = defender._ensure_dp_init_cache(attacker)['order']
    d_cm_dmgs   = [defender._cached_charged_dmgs[i] for i in _order]
    d_cm_energy = [defender.charged_moves[i]['energy'] for i in _order]
    n_d_cms     = len(d_cm_energy)
    fastest_cm_energy = min(d_cm_energy) if d_cm_energy else 0

    turns_to_live: float = math.inf

    stack = [initial]

    while stack:
        c_hp, c_op_e, c_turn, c_shields = stack.pop()

        # Prune far-future states when the attacker can still survive another hit
        if c_hp > opp_fast_damage:
            if wins_cmp:
                if c_turn > atk_fast_turns:
                    continue
            else:
                if c_turn > atk_fast_turns + 1:
                    continue

        # Shields up → model opponent baiting with cheapest charged move
        if c_shields != 0:
            if c_op_e >= fastest_cm_energy:
                stack.append((
                    c_hp - 1,                          # shielded: 1 dmg
                    c_op_e - fastest_cm_energy,
                    c_turn + 1,
                    c_shields - 1,
                ))
        else:
            # No shields: check whether any charged move would KO
            for n in range(n_d_cms):
                e = d_cm_energy[n]
                if c_op_e >= e:
                    cm_dmg = d_cm_dmgs[n]
                    if cm_dmg >= c_hp:
                        if c_turn < turns_to_live:
                            turns_to_live = c_turn
                        opp_cd = defender.fast_move.get('cooldown', 500)
                        atk_cd = attacker.fast_move.get('cooldown', 500)
                        if attacker.cmp_atk > defender.cmp_atk and opp_cd % atk_cd == 0:
                            turns_to_live += 1
                        break
                    stack.append((
                        c_hp - cm_dmg,
                        c_op_e - e,
                        c_turn + 1,
                        c_shields,
                    ))

        # Would a fast move KO?
        if c_hp - opp_fast_damage <= 0:
            tt = c_turn + opp_fast_turns
            if tt < turns_to_live:
                turns_to_live = tt
            break
        else:
            stack.append((
                c_hp - opp_fast_damage,
                # NO energy cap: PvPoke's turnsToLive DP lets hypothetical
                # defender energy exceed 100 (ActionLogic.js fast-push has
                # no Math.min), which changes KO detection near full
                # energy. The real battle loop caps; this worst-case
                # estimator deliberately mirrors PvPoke (review finding E7).
                c_op_e + opp_fast_energy,
                c_turn + opp_fast_turns,
                c_shields,
            ))

    return turns_to_live


def would_shield(attacker: "BattlePokemon", defender: "BattlePokemon", move: dict,
                 mechanics: str = 'new') -> bool:
    """
    Port of PvPoke's ActionLogic.wouldShield.

    ``mechanics`` is accepted for the new-turn-system scaffold but does NOT
    change behavior: wouldShield's projections are energy/damage-based, not
    turn-clock-based, so the +1 charged-resolution offset has no grounded
    effect here (see pvpoke_simulate_shield docstring). Plumbed for future
    re-tuning only.

    Returns True if the defender is expected to use a shield against `move`.
    Checks whether the post-move HP is survivable given incoming cycle damage,
    and whether any of the attacker's charged moves are threatening enough.

    Mirrors ActionLogic.js lines 1110-1140: temporarily applies the move's
    stat change before computing subsequent-cycle damage, then resets.
    If buffs[0] > 0 (atk buff): apply to attacker.
    Otherwise: apply to defender (matches PvPoke's else-branch).
    """
    damage  = attacker.charged_move_damage(move, defender)
    # ActionLogic.js:1159 `move.damage = damage`: the memo the post-DP
    # bandaid[866] reads (see _optimize_move_timing for the other refreshes).
    move['_cached_damage'] = damage
    post_hp = defender.hp - damage

    # Temporarily apply move buffs for damage projection (ActionLogic.js 1110-1140)
    move_buffs   = move.get('buffs', [0, 0]) or [0, 0]
    saved_stage  = None
    if move_buffs[0] > 0:
        saved_stage = attacker.atk_stage
        attacker.atk_stage = max(-4, min(4, attacker.atk_stage + move_buffs[0]))
    else:
        saved_stage = defender.def_stage
        defender.def_stage = max(-4, min(4, defender.def_stage + move_buffs[1]))

    fast_turns  = attacker.fast_move.get('_turns', 1)
    fast_damage = attacker.fast_move_damage(defender)
    fast_energy = attacker.fast_move.get('energyGain', 5)
    fast_dpt    = fast_damage / fast_turns

    # Energy remaining after firing `move` (0 if not currently affordable)
    leftover_energy = max(attacker.energy - move['energy'], 0)
    # Fast attacks needed before the next charge cycle, plus one margin
    fast_attacks_needed = math.ceil((move['energy'] - leftover_energy) / fast_energy) + 1
    cycle_damage = (fast_attacks_needed * fast_damage + 1) * defender.shields

    use_shield = post_hp <= cycle_damage

    # Reset the temporarily applied buff (ActionLogic.js 1136-1140)
    # Must happen BEFORE the charged-move loop below -- PvPoke evaluates
    # charged-move threat with normal stats, not the temporarily-applied
    # buff from the move being evaluated.
    if move_buffs[0] > 0:
        attacker.atk_stage = saved_stage
    else:
        defender.def_stage = saved_stage

    cm_reasons = []
    for cm in attacker.charged_moves:
        cm_dmg = attacker.charged_move_damage(cm, defender)
        if cm_dmg >= defender.hp / 1.4 and fast_dpt > 1.5:
            use_shield = True
            if _shield_trace:
                cm_reasons.append(f"{cm.get('moveId')}({cm_dmg})≥hp/1.4({defender.hp/1.4:.0f})&dpt({fast_dpt:.1f})>1.5")
        if cm_dmg >= defender.hp - cycle_damage:
            use_shield = True
            if _shield_trace:
                cm_reasons.append(f"{cm.get('moveId')}({cm_dmg})≥hp-cycle({defender.hp}-{cycle_damage}={defender.hp-cycle_damage})")

    # "Shield the first in a series of Attack debuffing moves like
    # Superpower, if they would do major damage" -- ActionLogic.js:1186-1190,
    # the final override of wouldShield. Uses the incoming move's damage
    # (PvPoke's move.damage, freshly computed at the top of wouldShield).
    if move.get('selfAttackDebuffing', False) and damage / defender.hp > 0.55:
        use_shield = True
        if _shield_trace:
            cm_reasons.append(
                f"selfAtkDebuff dmg({damage})/hp({defender.hp})>0.55")

    # --- Cramorant update (pvpoke 78c64048a) ActionLogic.js:1222-1241 ---
    # Four rules appended AFTER every other override so they win. All four
    # only ever force False. NOT a staleness divergence: PvPoke's
    # wouldShield recomputes move.damage FRESH at its own top
    # (ActionLogic.js:1142-1143), exactly like our `damage` above -- which
    # is also what makes pvpoke_simulate_shield's direct-return
    # short-circuits for the two Battle.js gates exactly equivalent.
    # (An earlier version of this comment claimed a cached-vs-fresh
    # divergence here; refuted by the 2026-08-24 port review.)
    _d_fc = defender._form_change
    _d_form_sid = (_d_fc.forms[defender._form_idx].species_id
                   if _d_fc is not None else None)
    # Save shields in Aegislash Shield form to protect Blade form
    # (relocated upstream from Battle.js into wouldShield in 78c64048a --
    # net-new for the ATTACKER's model of the defender; the actual shield
    # decision was already covered by pvpoke_simulate_shield above).
    if _d_form_sid == 'aegislash_shield' and damage * 2 < defender.hp:
        use_shield = False
        if _shield_trace:
            cm_reasons.append(f"aegislashShield dmg({damage})*2<hp({defender.hp})")
    # Save shields in Minior Meteor form to protect the Core form (pvpoke
    # 4d2908fac ActionLogic.js:1254-1256). wouldShield ONLY: unlike the
    # Aegislash/Cramorant rules, Battle.js's own shield decision has no
    # Minior gate, so a plain always-shield move is still shielded by a
    # Meteor; this rule only reaches the heuristic branches and the
    # attacker's model of the defender.
    if _d_form_sid == 'minior_meteor' and damage * 2 < defender.hp:
        use_shield = False
        if _shield_trace:
            cm_reasons.append(f"miniorMeteor dmg({damage})*2<hp({defender.hp})")
    # Save shields in a prey-holding Cramorant so Gulp Missile fires earlier
    _tank_mult = _cram_tank_mult(attacker, defender, damage,
                                 attacker.energy - move.get('energy', 0))
    if (_TIER_PROBE is not None
            and _d_form_sid in ('cramorant_gulping', 'cramorant_gorging')):
        _tier_probe_tank(attacker, defender, damage,
                         attacker.energy - move.get('energy', 0),
                         damage * _tank_mult < defender.hp)
    if (_d_form_sid in ('cramorant_gulping', 'cramorant_gorging')
            and damage * _tank_mult < defender.hp):
        use_shield = False
        if _shield_trace:
            cm_reasons.append(
                f"cramorantPrey dmg({damage})*{_tank_mult}<hp({defender.hp})")
    _a_sid = _base_species_id(attacker)
    # Don't shield early weak Cramorant charged moves (no move filter
    # upstream despite the "Dives or Surfs" comment)
    if _a_sid == 'cramorant' and damage / defender.hp < 0.33:
        use_shield = False
        if _shield_trace:
            cm_reasons.append(f"vsCramorant dmg({damage})/hp({defender.hp})<0.33")
    # PvPoke ActionLogic.js:1239 -- shipped with the move.moveID typo, so
    # the SURF half never matches; replicated as shipped: a LETHAL
    # Cramorant Dive is never shielded (likely inverted intent upstream --
    # candidate bug report -- but oracle parity wins; see the port doc).
    if (_a_sid == 'cramorant' and move.get('moveId') == 'DIVE'
            and damage > defender.hp):
        # _CRAM_LETHAL_DIVE_SHIELD_FIX=True models the presumed INTENDED
        # behavior (shield the lethal Dive) for the policy lab's H4
        # robustness round; default replicates PvPoke as shipped.
        use_shield = bool(_CRAM_LETHAL_DIVE_SHIELD_FIX)
        if _shield_trace:
            cm_reasons.append(f"lethalDive dmg({damage})>hp({defender.hp})")

    if _shield_trace:
        buff_note = ""
        if move_buffs != [0, 0]:
            buff_note = f" buffs={move_buffs}"
        reasons = []
        if post_hp <= cycle_damage:
            reasons.append(f"postHP({post_hp})≤cycle({cycle_damage})")
        reasons.extend(cm_reasons)
        reason_str = ', '.join(reasons) if reasons else 'none'
        _policy_log.append(
            f"  wouldShield({defender.species} hp={defender.hp} sh={defender.shields},"
            f" {attacker.species}→{move.get('moveId')} dmg={damage}{buff_note}):"
            f" fast_dmg={fast_damage} cycle={cycle_damage} → {use_shield}"
            f" [{reason_str}]"
        )

    return use_shield


# DP state: scalar-only fields (no Python list of moves).
#
# Originally each state carried a `moves: list[int]` of charge-move indices
# thrown in this branch. The post-DP code only needs four pieces of
# information about the plan:
#   - the first move thrown      (first_idx)
#   - the highest-damage move    (max_dmg_idx)  -- for the shields-down sort
#   - whether any move debuffs   (has_debuf)    -- gates that sort branch
#   - net debuff count           (debuf_count)  -- for _dp_insert_ready dedup
#
# Tracking these as scalars avoids a per-state `list + [n]` allocation in the
# inner loop and makes the state numba-friendly. With no moves: first_idx is
# -1 and the other scalars are 0.
class _DPState:
    __slots__ = ('energy', 'hp', 'turn', 'shields',
                 'first_idx', 'max_dmg_idx', 'has_debuf', 'debuf_count',
                 'atk_stage')
    def __init__(self, energy, hp, turn, shields,
                 first_idx, max_dmg_idx, has_debuf, debuf_count,
                 atk_stage=0):
        self.energy      = energy
        self.hp          = hp
        self.turn        = turn
        self.shields     = shields
        self.first_idx   = first_idx
        self.max_dmg_idx = max_dmg_idx
        self.has_debuf   = has_debuf
        self.debuf_count = debuf_count
        self.atk_stage   = atk_stage


def _optimize_move_timing(attacker: "BattlePokemon", defender: "BattlePokemon",
                          mechanics: str = 'new', ttl: "float | None" = None) -> bool:
    """
    Port of ActionLogic.js lines 237-344 (optimizeMoveTiming).

    ``mechanics`` is threaded as scaffold but currently produces NO behavior
    change: new == legacy here. A "turns_from_cm + 1" correction (opponent's
    charged resolves one turn later under new) was tried and REVERTED
    2026-06-24 -- like the TTL +1 it nudged optimizeMoveTiming toward DELAYING
    the charged, compounding the glass-cannon regression. The grounded new-clock
    decision changes are being rebuilt against a non-regression corpus; until a
    change clears that floor, new uses the legacy decision path verbatim.

    Returns True if the attacker should throw a fast move instead of a charged
    move this turn, in order to avoid gifting the opponent extra turns.

    PvPoke fires this when opponent.cooldown == 0 (just became able to act, about
    to queue a new fast move) or opponent.cooldown > targetCooldown.  In our
    model the opponent is processed first in the decide-loop, so by the time the
    attacker decides, the defender's cooldown has already been set to fm['_turns']
    if it queued a fast move this turn.  That means:
      - defender just queued  → defender.cooldown == fm_turns  (e.g. 2 for PC)
      - defender mid-cooldown → defender.cooldown == 1
    We map PvPoke's "cooldown == 0" to our "cooldown == fm_turns" (just queued),
    and keep the "> targetCooldown" condition as-is in turn units.
    """
    atk_cd = attacker.fast_move.get('cooldown', 500)   # ms
    def_cd = defender.fast_move.get('cooldown', 500)    # ms
    atk_turns = attacker.fast_move.get('_turns', 1)
    def_turns = defender.fast_move.get('_turns', 1)

    # --- Compute targetCooldown (in turns = ms/500) ---
    target_cd = 1   # default 500 ms

    if atk_cd >= 2000:
        target_cd = 2
    if atk_cd >= 1500 and def_cd == 2500:
        target_cd = 2
    if atk_cd == 1000 and def_cd == 2000:
        target_cd = 2

    # No optimisation when moves have the same cooldown
    if atk_cd == def_cd:
        return False
    # No optimisation when attacker's move is a longer even multiple (e.g. 4T vs 2T)
    if atk_cd % def_cd == 0 and atk_cd > def_cd:
        return False
    if target_cd == 0:
        return False

    opp_cd = defender.cooldown
    # Match PvPoke ActionLogic.js line 263:
    # "if( (opponent.cooldown == 0 || opponent.cooldown > targetCooldown) && targetCooldown > 0)"
    # With the two-pass decision model, both pokemon see each other's pre-queuing
    # cooldown at decision time (matching PvPoke's cooldownsToSet mechanism).
    if not (opp_cd == 0 or opp_cd > target_cd):
        return False   # timing is already fine -- proceed with charged move

    # --- Override conditions (any True → don't optimize, fire charged move) ---
    opp_fast_dmg = defender.fast_move_damage(attacker)

    # Would faint from the next opponent fast move
    if attacker.hp <= opp_fast_dmg:
        return False

    # Throwing a fast move would overflow energy past 100. PvPoke
    # (ActionLogic.js:301-313) counts the attacker's OWN fast moves still in
    # the action queue plus the one being considered; in normal flow that
    # queue is empty at decision time, so this is 1 -- it is 2 only after the
    # Minior form-animation cooldown reset let us act mid-fast.
    _own_queued = len(attacker._queued_fasts) + 1
    if (attacker.energy
            + attacker.fast_move.get('energyGain', 0) * _own_queued > ENERGY_CAP):
        return False

    # Turns planned vs turns to live. PvPoke (ActionLogic.js:305) divides
    # poke.energy by activeChargedMoves[0].energy -- the FROZEN priority
    # slot-0 move -- REGARDLESS of affordability (no early return, no
    # cheapest-affordable selection, no promotion). We used to filter to
    # affordable moves, return False when none were affordable, and divide by
    # the cheapest affordable energy; at a low-energy deathbed state that
    # inflated turns_planned and fired the charged decision several fast moves
    # early (the 2026-07-03 OMT divisor port infidelity, sweep doc Group D --
    # PvPoke strictly better in all traced cells). Match the reference exactly.
    init = attacker._ensure_dp_init_cache(defender)
    if not init['cm_energy']:
        return False
    slot0_energy = init['cm_energy'][0]
    turns_planned = atk_turns + (attacker.energy // slot0_energy)
    if attacker.cmp_atk < defender.cmp_atk:
        turns_planned += 1
    # ``ttl``: the raw (unadjusted) turnsToLive the caller already computed
    # on this same state; None computes it here.
    if ttl is None:
        ttl = _calc_turns_to_live(attacker, defender, mechanics=mechanics)
    if turns_planned > ttl:
        return False

    # Can KO opponent with a charged move (shields == 0 only) -- PvPoke
    # ActionLogic.js lines 317-329: if any AFFORDABLE charged move would KO
    # now, don't optimize (fire it, don't delay for timing).
    #
    # PvPoke itself does not gate this on "fast could also KO" -- the fast
    # move's next-fire turn is governed by cooldown, not available right now,
    # so the "fast would also KO" shortcut is not equivalent in time to the
    # charged KO. Dropping that gate 2026-04-15 after harness localization
    # showed Forr vs Azu (1,0) loses -15 because our Forr at T37 delays fast
    # (next VS lands at T40) instead of firing ST for the immediate KO.
    # The earlier "score identical either way" claim held only when fast
    # could fire immediately; with mid-cooldown timing, delay costs real
    # turns of incoming opponent damage.
    #
    # History: until 2026-06-11 this override ALSO excluded self-debuffing
    # moves ("leave the attacker un-debuffed for whatever comes next"),
    # reasoned to be score-neutral because the debuff fires after the KO.
    # The Snorlax-vs-Obstagoon localization falsified that: while OMT
    # delays the lethal self-debuffing throw, the opponent's fast moves
    # keep LANDING (one extra Counter = the whole -26..-29 margin cluster),
    # so the deviation traded real HP for avoiding a debuff with zero
    # post-KO effect. Removed -- matches PvPoke exactly.
    #
    # The damage memo is refreshed for EVERY charged move here, affordable
    # or not (ActionLogic.js:320 -- only the KO test on line 322 is
    # energy-gated). Until 2026-09-25 our assignment sat inside the energy
    # gate, so a move the attacker could not yet afford kept no memo, and
    # the post-DP bandaid[866] (which reads it) silently skipped: that was
    # the Moltres-G near-KO "nuke instead of Fly-chain" divergence
    # (DEVELOPER_NOTES "Near-KO DP plan choice"). Under the new turn system
    # PvPoke's plan scores better in every cluster cell, so the deviation
    # was dropped and the memo now mirrors PvPoke at all four of its refresh
    # points: battle start (simulate), form change (apply_form_change),
    # would_shield, and both sides' moves here.
    if defender.shields == 0:
        for cm in attacker.charged_moves:
            cm['_cached_damage'] = attacker.charged_move_damage(cm, defender)
            if (attacker.energy >= cm['energy']
                    and cm['_cached_damage'] >= defender.hp):
                return False

    # Opponent's next charged move can KO within our fast-move window
    fms_in_atk_fm = atk_turns // def_turns   # opponent FMs that fit inside our FM
    for cm in defender.charged_moves:
        fms_needed = math.ceil(
            max(0, cm['energy'] - defender.energy) / defender.fast_move['energyGain']
        )
        turns_from_cm = fms_needed * def_turns + 1
        # ActionLogic.js:336 refreshes the OPPONENT's move.damage here too,
        # unconditionally (its own bandaid[885] reads it on its next DP).
        cm['_cached_damage'] = defender.charged_move_damage(cm, attacker)
        if attacker.shields > 0:
            effective_dmg = 1 + opp_fast_dmg * fms_in_atk_fm
        else:
            effective_dmg = cm['_cached_damage'] + opp_fast_dmg * fms_in_atk_fm
        if turns_from_cm <= atk_turns and effective_dmg >= attacker.hp:
            return False

    # Fast moves alone within our fast-move window could KO us
    fms_in_atk_fm2 = (atk_turns + 1) // def_turns   # Math.floor((atk_cd+500)/def_cd)
    if attacker.hp <= opp_fast_dmg * fms_in_atk_fm2:
        return False

    if _policy_debug:
        _policy_log.append(
            f"  OMT: {attacker.species} delays (energy={attacker.energy}, "
            f"opp_cd={defender.cooldown})"
        )
    return True   # optimize: throw fast move instead


def _cm_debuf_delta(m: dict) -> int:
    """Per-move delta for the dedup tie-break debuff count.

    +1 for self-debuffing, −1 for guaranteed self-buffing. Precomputed once
    per cms-list in _ensure_dp_cache so the inner loop only carries an
    integer running sum.
    """
    delta = 0
    if m.get('selfDebuffing', False):
        delta += 1
    # buffApplyChance is a raw-gamemaster STRING ('1' for guaranteed), so the old
    # `== 1` int compare was always False -- a dead branch (bug #7). PvPoke's JS
    # `"1" == 1` coerces to True (ActionLogic.js:575,584), so this self-buff credit
    # ("prefer the path with more buff chances") fired there but not here. Compare
    # as float to match, like the documented buffApplyChance gotcha elsewhere.
    if (float(m.get('buffApplyChance') or 0) == 1.0
            and m.get('buffTarget') == 'self'
            and sum(m.get('buffs', [0, 0])) > 0):
        delta -= 1
    return delta


def _cm_buff_delta(m: dict) -> int:
    """Per-cm atk-stage delta applied to the ATTACKER on throw.

    Mirrors PvPoke ActionLogic.js:519-536 exactly -- SIGNED on both axes:
    chance-1 self-target moves contribute ``attackMult += buffs[0]``
    (so Superpower/Draco Meteor plans have their later throws computed
    at REDUCED attack), and chance-1 opponent-target moves contribute
    ``attackMult -= buffs[1]`` (def-debuffs accelerate plans). Only
    chance-1 effects count -- PvPoke zeros changeTTKChance
    unconditionally before the DP. buffTarget 'both' (Obstruct) has no
    clause in PvPoke's DP, so it contributes nothing here either.

    (Until 2026-06-11 the self clause dropped negative deltas, so
    multi-nuke self-atk-debuff plans looked stronger to our DP than to
    PvPoke's -- review finding E4.)
    """
    buffs = m.get('buffs')
    if not buffs:
        return 0
    # buffApplyChance may be a string in raw gamemaster data.
    if float(m.get('buffApplyChance', 0) or 0) != 1.0:
        return 0
    bt = m.get('buffTarget', '')
    if bt == 'self':
        return buffs[0]
    if bt == 'opponent':
        return -buffs[1]
    return 0


# PvPoke's clause-4 buffTarget is the Pokemon instance (Pokemon.js:793).
# What matters is only that it equals none of 'self'/'opponent'/'both',
# so a named string is a clearer stand-in than an opaque object and
# survives being copied into a move dict.
AEGISLASH_SHIELD_BUFF_TARGET = '_aegislash_shield_energy_farm'
# Priority-shuffle clause 4 stamps these three keys onto a Pokemon's
# charged-move dicts IN PLACE (a faithful PvPoke port, within one battle).
# The dicts persist across battles on a reused BattlePokemon, so the
# pristine values are snapshotted under _SHUFFLE_STAMP_SNAPSHOT the first
# time the stamp lands and put back by reset_for_battle.
_SHUFFLE_STAMP_KEYS = ('buffs', 'buffTarget', 'selfDebuffing')
_SHUFFLE_STAMP_SNAPSHOT = '_pristine_shuffle_stamp'


def _restore_shuffle_stamp(cm: dict) -> None:
    """Undo priority-shuffle clause 4's in-place stamp on one charged-move
    dict, restoring the keys to their construction-time state (absent keys
    are removed again). No-op on a dict that was never stamped."""
    snap = cm.get(_SHUFFLE_STAMP_SNAPSHOT)
    if snap is None:
        return
    for k in _SHUFFLE_STAMP_KEYS:
        cm.pop(k, None)
    for k, v in snap:
        cm[k] = v


def _stamp_aegislash_shield(cms: list) -> None:
    """Priority-shuffle clause 4's in-place stamp (see _priority_shuffle).
    Also replayed by _ensure_dp_init_cache when it serves a stored init
    cache, so the move dicts end in the state a fresh build leaves."""
    for _m in cms:
        # Snapshot the pristine values ONCE, before the first stamp,
        # so reset_for_battle can undo it (_restore_shuffle_stamp).
        # Blade shares these dict objects with Shield, and without
        # the undo every later battle on a reused pair started Blade
        # with self-debuffing Shadow Ball / Gyro Ball -- 24% of the
        # cells of a baked Cramorant-vs-Blade column were wrong
        # (2026-09-12; tests/test_battle.py aegislash-blade-azumarill).
        if _SHUFFLE_STAMP_SNAPSHOT not in _m:
            _m[_SHUFFLE_STAMP_SNAPSHOT] = tuple(
                (k, _m[k]) for k in _SHUFFLE_STAMP_KEYS if k in _m)
        _m['buffs'] = [0, 0]
        _m['buffTarget'] = AEGISLASH_SHIELD_BUFF_TARGET
        _m['selfDebuffing'] = True


_STAMP_ABSENT = object()


def _shuffle_stamp_state(cms: list) -> tuple:
    """The priority shuffle's inputs that it can itself stamp in place
    (clause 4), per move dict, as a hashable key: an init cache built
    from stamped dicts differs from one built from pristine ones."""
    out = []
    for cm in cms:
        b = cm.get('buffs', _STAMP_ABSENT)
        if type(b) is list:
            b = tuple(b)
        out.append((b, cm.get('buffTarget', _STAMP_ABSENT),
                    cm.get('selfDebuffing', _STAMP_ABSENT)))
    return tuple(out)


def _priority_shuffle(cms: list, cm_dmgs: list, idx_map: dict,
                      active_form_sid: "str | None" = None) -> None:
    """PvPoke's activeChargedMoves priority-shuffle (Pokemon.js:752-833).

    Reorders the energy-sorted ``cms`` list in place based on buff/debuff
    properties. PvPoke runs this once at init (stage (0,0)); we mirror that,
    running it once per battle in _ensure_dp_init_cache from the stage-(0,0)
    damages (before 2026-07-03 we re-ran it per stat stage from current-stage
    damage -- the NB-1 selection-freeze fix). Uses buff-adjusted DPE for the
    Zap-Cannon and selfBuffing-promotion clauses only. Verified 2026-04-15 to
    affect 153/378 matchups in a 7x6x9 differential grid.

    ``cm_dmgs`` is indexed by original charged_moves position via
    ``idx_map`` (id(move) -> original index). Keying on identity is what lets
    it survive the rotations below.

    Rewritten 2026-09-02 for three charged moves (megas). PvPoke generalized
    this from a straight line of ``activeChargedMoves[1]`` tests to a loop in
    574aeb0da; at n=2 the two forms are behavior-identical, which the oracle
    audit pins. See the loop comment for the two things that are easy to get
    wrong (rotate-vs-swap, and the mutating index).
    """
    def _get_dmg(m):
        return cm_dmgs[idx_map[id(m)]]

    # Buff-adjusted DPE per PvPoke initializeMove (Pokemon.js:849-864).
    # Only self-atk-buff and opp-def-debuff get the multiplier.
    def _buff_adj_dpe(m):
        raw = _get_dmg(m) / m['energy']
        buffs = m.get('buffs')
        if not buffs:
            return raw
        bt = m.get('buffTarget', '')
        chance = float(m.get('buffApplyChance', 0) or 0)
        eff = 0.0
        if bt == 'self' and buffs[0] > 0:
            eff = buffs[0] * (80 / m['energy'])
        elif bt == 'opponent' and buffs[1] < 0:
            eff = abs(buffs[1]) * (80 / m['energy'])
        if eff > 0:
            return raw * (4 + eff * chance) / 4
        return raw

    def _rotate():
        # PvPoke's reorder primitive, verbatim (Pokemon.js:760-762 and the
        # four sibling sites): splice(0,1) + push -- a ROTATE-LEFT of the
        # whole array, NOT a swap of slots 0 and i.
        #   n=2: [a,b] -> [b,a]      (indistinguishable from a swap)
        #   n=3: [a,b,c] -> [b,c,a]  (a swap would give [c,b,a] or [b,a,c])
        # Confirmed against a running PvPoke over 111 real supermega
        # orderings: a swap interpretation reproduces the full order in only
        # 57/111, and disagrees on SLOT 0 -- the slot every bandaid routes
        # to -- in 24/111.
        cms.append(cms.pop(0))

    # PvPoke wraps every clause below in `for(var i = 1; i < len; i++)`
    # (Pokemon.js:753). `i` is a plain `var`, fixed for the iteration, while
    # the array is MUTATED underneath it -- so after a rotation, `cms[i]`
    # names a DIFFERENT move for the clauses that follow, within the same
    # iteration. That is load-bearing, not incidental: measured on real
    # supermega movesets, 26/111 cases rotate twice in one iteration and
    # 41/111 see cms[i] change identity mid-iteration. Each clause therefore
    # re-reads cms[0] and cms[i] from the live list; do not hoist them.
    #
    # We replicate this quirk deliberately. It contradicts PvPoke's own
    # clause comments and can leave the most expensive move in slot 0, but
    # deviating would make every n>=3 oracle comparison a known mismatch and
    # destroy our ability to tell a port bug from an intentional deviation.
    # At n=2 the loop body runs exactly once (i=1) and rotate == swap, so
    # this is behavior-identical to the pre-2026-09-02 straight-line port.
    for i in range(1, len(cms)):
        # Clause 1 (Pokemon.js:757): same energy -- prefer buff or higher damage
        if (cms[i]['energy'] == cms[0]['energy']
                and not cms[i].get('selfDebuffing', False)):
            if cms[i].get('buffs') or _get_dmg(cms[i]) > _get_dmg(cms[0]):
                _rotate()

        # Clause 2 (Pokemon.js:768): same energy -- prefer higher buffApplyChance
        if (cms[i]['energy'] == cms[0]['energy']
                and cms[0].get('buffs') and cms[i].get('buffs')
                and not cms[i].get('selfDebuffing', False)
                and float(cms[i].get('buffApplyChance', 0) or 0) > float(cms[0].get('buffApplyChance', 0) or 0)):
            _rotate()

        # Clause 3 (Pokemon.js:776): Zap Cannon / Registeel clause.
        # Mutates cms[0] in place; never reorders.
        if (cms[0].get('moveId') == 'FOCUS_BLAST'
                and cms[i].get('moveId') == 'ZAP_CANNON'):
            if _buff_adj_dpe(cms[i]) - _buff_adj_dpe(cms[0]) > -0.3:
                cms[0]['buffs'] = [0, 0]
                cms[0]['buffTarget'] = 'self'
                cms[0]['selfDebuffing'] = True
            else:
                cms[0].pop('buffs', None)
                cms[0].pop('buffTarget', None)
                cms[0].pop('selfDebuffing', None)

        # Clause 4 (Pokemon.js:790): Aegislash Shield builds energy.
        # Marks EVERY charged move self-debuffing so the whole downstream
        # gate chain (ActionLogic.js:221/407/411/421/850/905-926/954/968/976,
        # our bandaids) treats throwing as costly and Shield farms instead.
        # No reorder. Runs inside the loop upstream, so at n>=3 it executes
        # more than once -- it is a fixed point, so that is harmless.
        #
        # buffTarget: PvPoke assigns the POKEMON OBJECT here, not the string
        # 'self' (verified at runtime). Every consumer -- ours and PvPoke's --
        # compares against 'self'/'opponent'/'both', so the object matches
        # none of them. Writing 'self' would newly enable the self-buff dpe
        # multiplier and the buff application; DELETING the key would be
        # worse still, because _apply_move_buffs defaults a missing
        # buffTarget to 'opponent' (battle.py:3106) and would debuff the
        # DEFENDER. Hence a sentinel that is none of the three.
        if active_form_sid == 'aegislash_shield':
            _stamp_aegislash_shield(cms)

        # Clause 5 (Pokemon.js:800): similar energy -- promote selfBuffing move
        if (cms[i]['energy'] - cms[0]['energy'] <= 10
                and not cms[i].get('selfDebuffing', False)
                and cms[i].get('selfBuffing', False)
                and _buff_adj_dpe(cms[0]) - _buff_adj_dpe(cms[i]) < 0.3):
            _rotate()

        # Clause 6 (Pokemon.js:811): demote selfAttackDebuffing
        if (cms[i]['energy'] - cms[0]['energy'] <= 10
                and cms[0].get('selfAttackDebuffing', False)
                and not cms[i].get('selfDebuffing', False)):
            _rotate()

        # Clause 7 (Pokemon.js:819): demote expensive (>50 energy) selfDebuffing
        if (cms[i]['energy'] - cms[0]['energy'] <= 10
                and cms[0].get('selfDebuffing', False)
                and cms[0]['energy'] > 50
                and not cms[i].get('selfDebuffing', False)):
            _rotate()

        # Clause 8 (Pokemon.js:827): promote close-energy selfBuffing as bait
        if (cms[i]['energy'] - cms[0]['energy'] <= 5
                and cms[i].get('selfBuffing', False)):
            _rotate()


# ---------------------------------------------------------------------------
# DP queue insertion strategies (PvPoke ActionLogic.js lines 469-762)
#
# PvPoke uses three different insertion strategies with built-in pruning.
# However, the dominance checks (lines 600, 697) and the farm-down blocking
# check (line 479) reference ``.hp`` and ``.shields`` on BattleState objects.
# BattleState stores those values as ``.oppHealth`` and ``.oppShields``
# (lines 1190-1192), so ``.hp``/``.shields`` are ``undefined`` in JS.
# Since ``undefined < 0`` and ``undefined <= number`` are always ``false``
# in JavaScript, these pruning checks are dead code -- they never fire.
# We replicate PvPoke's *actual* JS behavior: no pruning. (An
# ``intended_pruning`` flag that enabled the apparently-intended checks
# existed until the 2026-06-12 S7 cleanup; it had zero consumers, and if
# ever enabled it would have pruned wrongly -- it compared only
# hp/energy/shields where PvPoke's check also compares buff state.)
# ---------------------------------------------------------------------------


def _dp_insert_farm_down(queue: list, ns: "_DPState") -> None:
    """Farm-down insertion (PvPoke lines 469-491).

    Insert AFTER same-turn states (``<=``). Also used by the ready-branch
    stack-two expansion (ActionLogic.js:668-717), whose insertion follows
    the same ``<=`` rule with a dead dominance check.

    PvPoke line 479 checks ``DPQueue[i].hp < 0`` to block insertion, but
    ``.hp`` is undefined on BattleState (stored as ``.oppHealth``), so
    ``undefined < 0`` is always ``false`` and farm-down always inserts.
    """
    n = len(queue)
    ns_turn = ns.turn
    i = 0
    while i < n and queue[i].turn <= ns_turn:
        i += 1
    queue.insert(i, ns)


def _dp_insert_ready(queue: list, ns: "_DPState") -> None:
    """Ready-move insertion (PvPoke lines 541-616).

    Phase 1 -- dedup (lines 544-586): scan states at exactly
    ``turn == ns.turn``.  If an existing state has the same hp (and
    buffs, always 0), don't insert (different energy) or compare debuff
    counts (same energy).  This check uses ``.oppHealth`` (real field)
    and is always active.

    Phase 2 -- PvPoke's dominance check (lines 598-608) uses
    ``.hp``/``.shields`` (undefined), so it is dead code in PvPoke and
    not ported: we just find the insertion point.

    Insert AFTER same-turn states (``<=``).
    """
    # Phase 1: dedup (always active -- uses .oppHealth, a real field)
    i = 0
    insert_element = True
    n = len(queue)
    ns_turn = ns.turn
    ns_hp = ns.hp
    ns_energy = ns.energy
    ns_debuf = ns.debuf_count
    ns_atk_stage = ns.atk_stage
    while i < n and queue[i].turn == ns_turn:
        q = queue[i]
        # buffs check: require same atk_stage -- different stacks are genuinely
        # different states with different future damage trajectories.
        if q.hp == ns_hp and q.atk_stage == ns_atk_stage:
            if q.energy == ns_energy:
                # Same energy -- compare net debuff counts (precomputed
                # scalar on each state, no per-comparison list scan)
                if q.debuf_count > ns_debuf:
                    queue.pop(i)  # remove worse existing state
                    n -= 1
                else:
                    insert_element = False
                    i += 1
            else:
                # Different energy, same hp → don't insert
                insert_element = False
                i += 1
        else:
            i += 1

    if not insert_element:
        return

    # Phase 2: find the <= insertion point (PvPoke's dominance check
    # here is dead code in the JS -- not ported).
    i = 0
    while i < n and queue[i].turn <= ns_turn:
        i += 1
    queue.insert(i, ns)


def _dp_insert_not_ready(queue: list, ns: "_DPState") -> None:
    """Not-ready-move insertion (PvPoke lines 686-708).

    Insert BEFORE same-turn states (strict ``<``).  This gives
    charged-move KO paths priority over farm-down KOs at the same turn.

    PvPoke's dominance check (lines 696-704) uses ``.hp``/``.shields``
    (undefined on BattleState), so it is dead code in PvPoke and not
    ported.

    Verified: the ``<`` insertion order produces 2 exact PvPoke matches
    and 3 closer scores for Azu vs Forretress (Sand+Rock) compared to
    the old ``<=`` order.
    """
    n = len(queue)
    ns_turn = ns.turn
    i = 0
    while i < n and queue[i].turn < ns_turn:
        i += 1
    queue.insert(i, ns)


def pvpoke_dp(attacker: "BattlePokemon", defender: "BattlePokemon",
              *, bait_shields: bool = True, mechanics: str = 'new') -> "int | None":
    """
    PvPoke's DP charged-move AI (ActionLogic.js port, no-buff case).

    ``mechanics`` is threaded through turnsToLive, optimizeMoveTiming, and the
    shield heuristic as scaffold for the experimental new-turn-system decision
    layer, but currently produces NO behavior change: new == legacy decisions.
    The grounded new-clock decision changes are being rebuilt against a
    non-regression corpus (the first attempt -- TTL/OMT +1 -- regressed
    glass-cannon attackers and was reverted 2026-06-24). Legacy (default) is
    byte-identical regardless.

    Two phases mirroring PvPoke:

    Farm-down  (opponent HP > 2 × best-cycle damage):
        Select bestChargedMove (highest actual DPE).
        Bait with cheapest move only if the opponent would shield bestChargedMove.
        If current energy < selectedMove.energy → wait (return None).

    Near-KO    (opponent HP ≤ 2 × best-cycle damage):
        Run a forward DP over charge-move sequences to find the fastest KO.
        Fire the first move in the optimal plan; wait if not yet affordable.

    Queue insertion replicates PvPoke's actual JS behavior: the DP
    queue dominance checks (lines 600, 697) and farm-down blocking
    (line 479) reference ``.hp``/``.shields`` which are undefined on
    BattleState (stored as ``.oppHealth``/``.oppShields``), making
    them dead code, so no pruning is ported.  Not-ready states insert
    with ``<`` (before same-turn), ready states use dedup + ``<=``
    (after same-turn).

    bait_shields:
        True (default) -- PvPoke's simulate-mode default: the attacker
        may throw a cheap charged move first to burn an opponent shield,
        setting up a high-DPE follow-up.  Mirrors ``battle.baitShields=true``.

        False -- "never bait." The attacker never deliberately throws a
        sub-optimal move to draw a shield. Farm-down always selects
        ``bestChargedMove``; bait-wait is disabled; near-KO plans prefer
        the max-damage move as the first throw. Useful for "can I win
        this without needing the bait to be called?" analysis.
    """
    # Bait probe in refine mode (item 2 True, see _BAIT_PROBE): decide
    # through _bait_probe_refined, which sets the flag only when the
    # no-bait decision really differs.
    if (_BAIT_PROBE is not None and _BAIT_PROBE[2] and bait_shields
            and _BAIT_PROBE[0] is attacker and not _BAIT_PROBE[1]):
        return _bait_probe_refined(attacker, defender, mechanics)

    # Energy-sorted, priority-shuffled move order plus the per-move scalar
    # arrays, per-atk-stage damage tables, and the key-stable selections
    # (bestChargedMove, farm-down threshold/swap), cached per (opponent,
    # stat stages) -- see BattlePokemon._ensure_dp_cache.
    #
    # cm_dpe is PvPoke's move.dpe (Pokemon.js:792, 796, 845): after
    # selectBestChargedMove runs, move.dpe is overwritten to
    # `move.damage / move.energy` where move.damage is the actual
    # type-effectiveness-aware damage computed in initializeMove against
    # the CURRENT opponent. So it's "raw" in the sense of "not
    # buff-adjusted", but still type-effectiveness-aware.
    dp_cache  = attacker._ensure_dp_cache(defender)

    # Early wait: every return path below yields None when no charged move
    # is affordable, so skip straight to it -- but only where the skipped
    # calls (turnsToLive, OMT, would_shield, the near-KO DP) leave no state
    # a later decision reads: both init caches are built against each other
    # (so no lazy build, frozen at this moment's stages, is deferred; a form
    # change resets the changer's), no side changes form on anything but a
    # charged move (Minior keeps every call), no debug/trace log is being
    # collected, and either neither current form has a self-debuffing move
    # or every such move's memo already holds its current damage, so the
    # skipped memo writes (the only lasting ones; bandaid[866] reads only a
    # self-debuffing move's) are no-ops. The same rule as simulate()'s
    # _form_wait_below, for one side at a time.
    _a_init = attacker._dp_init_cache
    _d_init = defender._dp_init_cache
    if (_a_init is not None and _a_init['opp'] is defender
            and attacker.energy < _a_init['min_cm_energy']
            and _d_init is not None and _d_init['opp'] is attacker
            and not (_policy_debug or _dp_trace or _shield_trace)
            and _a_init['opening_wait_ok'] and _d_init['opening_wait_ok']
            and ((_a_init['form_wait_ok'] and _d_init['form_wait_ok'])
                 or _sd_memos_fresh(attacker, defender))):
        return None

    fast_turns       = dp_cache['fast_turns']
    fast_energy      = dp_cache['fast_energy']
    fast_damage      = dp_cache['fast_root']
    atk_fast_cd      = dp_cache['atk_fast_cd']
    opp_fast_cd      = defender.fast_move.get('cooldown', 500)
    opp_fast_damage  = defender.fast_move_damage(attacker)
    wins_cmp         = attacker.cmp_atk >= defender.cmp_atk

    # original-charged-moves index for each sorted entry -- used by callers
    # that need to return an index into attacker.charged_moves
    cm_orig_idx = dp_cache['order']
    cms     = dp_cache['cms']
    n_cms   = len(cms)
    cm_dmgs = dp_cache['cm_dmgs_root']
    cm_dpe         = dp_cache['cm_dpe']
    cm_energy      = dp_cache['cm_energy']
    cm_self_debuf  = dp_cache['cm_self_debuf']
    cm_self_buff   = dp_cache['cm_self_buff']
    cm_debuf_delta = dp_cache['cm_debuf_delta']
    cm_buff_delta  = dp_cache['cm_buff_delta']
    cm_stack_ok    = dp_cache['cm_stack_ok']

    # ------------------------------------------------------------------ #
    # turnsToLive: fire highest-damage move now if about to be KO'd
    # Port of ActionLogic.js lines 38-207
    # ------------------------------------------------------------------ #
    turns_to_live = _calc_turns_to_live(attacker, defender, mechanics=mechanics)
    raw_turns_to_live = turns_to_live   # unadjusted, reused by OMT below

    # Adjustments (ActionLogic.js lines 142-161) -- always applied
    if attacker.hp <= opp_fast_damage * 2 and opp_fast_cd == 500:
        turns_to_live -= 1

    if (attacker.hp <= opp_fast_damage
            and defender.cooldown > 0          # PvPoke: opponent.cooldown > 0
            and opp_fast_cd > 500):
        turns_to_live = defender.cooldown      # PvPoke: opponent.cooldown / 500
        if defender.hp > fast_damage:
            turns_to_live -= 1

    if (attacker.hp <= opp_fast_damage
            and defender.cooldown == 0         # PvPoke: opponent.cooldown == 0
            and opp_fast_cd <= atk_fast_cd + 500):
        if defender.hp > fast_damage:
            turns_to_live -= 1

    fire_now = (
        turns_to_live * 500 < atk_fast_cd
        or (turns_to_live * 500 == atk_fast_cd and not wins_cmp)
        or (turns_to_live * 500 == atk_fast_cd and attacker.hp <= opp_fast_damage)
    )

    if fire_now:
        # Highest-damage affordable move (PvPoke iterates n from len down to 0,
        # length index is OOB → skipped; effectively reverse order)
        max_dmg_idx = None
        prev_dmg    = -1
        a_energy    = attacker.energy
        # CMP (charged-move priority) uses the shadow-FREE attack: the shadow
        # x1.2 boosts damage, not priority (the 2026-06-13 shadow-CMP fix; this
        # double-fire gate was the missed 10th site). Use cmp_atk, not atk.
        a_atk       = attacker.cmp_atk
        d_atk       = defender.cmp_atk
        for n in range(n_cms - 1, -1, -1):
            cm_e = cm_energy[n]
            if a_energy >= cm_e:
                dmg = cm_dmgs[n]
                if dmg > prev_dmg:
                    max_dmg_idx = n
                    prev_dmg    = dmg
                # Double-fire: if have energy for two of same move and win CMP
                if (a_energy >= cm_e * 2
                        and a_atk > d_atk
                        and dmg * 2 > prev_dmg):
                    max_dmg_idx = n
                    prev_dmg    = dmg * 2
        if max_dmg_idx is None:
            if _policy_debug:
                _policy_log.append(
                    f"  DP[fire_now]: {attacker.species} no affordable move → fast"
                )
            return None   # no affordable move → fast move
        if _policy_debug:
            _policy_log.append(
                f"  DP[fire_now]: {attacker.species} fires {cms[max_dmg_idx].get('moveId')} "
                f"(ttl={turns_to_live}, energy={attacker.energy})"
            )
        return cm_orig_idx[max_dmg_idx]

    # ------------------------------------------------------------------ #
    # ActionLogic.js lines 212-233: fire a lethal charged move immediately,
    # BEFORE OMT consideration.  Conditions (all must hold):
    #   - shields down
    #   - move would KO (hp <= damage)
    #   - move is not self-debuffing
    #   - fast move alone wouldn't also kill (preserve the energy if it's
    #     unnecessary to use a charged move)
    # Slot eligibility is `n == 0 || (n == 1 && ! poke.baitShields)`
    # (ActionLogic.js:221): with baiting ON, slot 1 is NOT eligible for
    # the early lethal throw -- PvPoke falls through to OMT / the near-KO
    # DP instead. (A previous comment here asserted the inverse and the
    # loop checked both slots unconditionally -- review finding E5.)
    # ------------------------------------------------------------------ #
    if defender.shields == 0:
        _fast_dmg = fast_damage
        d_hp      = defender.hp
        _lethal_slots = 1 if bait_shields else min(2, n_cms)
        for _n in range(min(_lethal_slots, n_cms)):
            if attacker.energy >= cm_energy[_n]:
                if (cm_dmgs[_n] >= d_hp
                        and not cm_self_debuf[_n]
                        and d_hp > _fast_dmg):
                    if _policy_debug:
                        _policy_log.append(
                            f"  DP[lethal]: {attacker.species} fires "
                            f"{cms[_n].get('moveId')} (energy={attacker.energy})"
                        )
                    return cm_orig_idx[_n]
        # Bait probe: no-bait also tests slot 1, and would fire it here.
        if (_BAIT_PROBE is not None and bait_shields
                and _BAIT_PROBE[0] is attacker and n_cms > 1
                and attacker.energy >= cm_energy[1]
                and cm_dmgs[1] >= d_hp and not cm_self_debuf[1]
                and d_hp > _fast_dmg):
            _BAIT_PROBE[1] = True

    # ------------------------------------------------------------------ #
    # Break Mimikyu disguise ASAP (ActionLogic.js:237-251)
    # Placed where PvPoke has it: AFTER turnsToLive's fire_now and the
    # lethal throw, so a Pokemon about to faint throws its max-damage
    # move, not its cheapest (until the December 2026 engine bump this
    # block ran first; tests/test_mimikyu_disguise_order.py).
    # When facing a Pokemon with a protect effect and active disguise,
    # PvPoke throws ONLY poke.fastestChargedMove -- the pre-shuffle
    # cheapest-by-energy move (Pokemon.js:709: captured right after the
    # energy sort, BEFORE the priority shuffle; ties keep user order) --
    # and only when it is affordable and not selfDebuffing. When that
    # one move doesn't qualify there is NO early throw at all: fall
    # through to TTL / OMT / the DP. (We previously scanned every
    # shuffled slot for the first qualifying move -- review finding E6.)
    # ------------------------------------------------------------------ #
    if (defender._form_change is not None
            and defender._form_change.effect == 'protect'
            and defender._form_disguise_active
            and defender.shields == 0):
        _fastest_idx = min(range(len(attacker.charged_moves)),
                           key=lambda i: attacker.charged_moves[i]['energy'])
        _fastest_cm = attacker.charged_moves[_fastest_idx]
        if (attacker.energy >= _fastest_cm['energy']
                and not _fastest_cm.get('selfDebuffing', False)):
            if _policy_debug:
                _policy_log.append(
                    f"  DP[break_disguise]: {attacker.species} fires "
                    f"{_fastest_cm.get('moveId')} to break disguise")
            return _fastest_idx

    # ------------------------------------------------------------------ #
    # Minior (pvpoke 4d2908fac, ActionLogic.js:254-263): while a Meteor
    # shell is on the field, BOTH sides sit on their energy -- the
    # opponent waits for the squishy Core, Minior waits for its own
    # high-attack form -- unless another fast move would overflow the
    # energy cap or turnsToLive says it cannot afford to wait. Placed
    # exactly where PvPoke has it: after the lethal throw, before OMT,
    # so a KO throw still goes and TTL's own fire_now above still wins.
    # `turns_to_live` here is PvPoke's adjusted value (same variable).
    # ------------------------------------------------------------------ #
    if ((_is_meteor(defender) or _is_meteor(attacker))
            and ENERGY_CAP - attacker.energy >= fast_energy
            and turns_to_live > fast_turns):
        if _policy_debug:
            _policy_log.append(
                f"  DP[minior_hold]: {attacker.species} saves energy "
                f"(energy={attacker.energy}, ttl={turns_to_live})")
        return None

    # ------------------------------------------------------------------ #
    # optimizeMoveTiming (ActionLogic.js lines 237-344)
    # ------------------------------------------------------------------ #
    # Nothing between the turnsToLive call above and here changes battle
    # state, so OMT reuses the raw (pre-adjustment) value.
    if _optimize_move_timing(attacker, defender, mechanics=mechanics,
                             ttl=raw_turns_to_live):
        return None

    # ------------------------------------------------------------------ #
    # Cramorant: use Dive or Surf ASAP to ready the Gulp Missile, unless
    # another move is meaningfully more efficient. PvPoke 78c64048a
    # ActionLogic.js:362-382, placed exactly here: after optimizeMoveTiming,
    # before everything farm-down. Base form only (no prey held).
    # ------------------------------------------------------------------ #
    if (attacker._form_change is not None
            and attacker._form_change.forms[attacker._form_idx].species_id
                == 'cramorant'):
        _gulp_slot = next((n for n in range(n_cms)
                           if cms[n].get('moveId') in ('DIVE', 'SURF')), None)
        # PvPoke's nonGulpMove predicate ships with the move.moveID typo
        # (ActionLogic.js:368: `moveId != "DIVE" && moveID != "SURF"`, the
        # second property always undefined) -- effectively `moveId != 'DIVE'`,
        # so a SURF user compares Surf against itself. Replicated as shipped
        # (candidate upstream bug report; harmless for the DIVE+FLY default).
        _nongulp_slot = next((n for n in range(n_cms)
                              if cms[n].get('moveId') != 'DIVE'), None)
        if (_gulp_slot is not None and _nongulp_slot is not None
                and attacker.energy >= cm_energy[_gulp_slot]):
            _frozen = cm_dpe[_nongulp_slot] * cm_energy[_nongulp_slot]
            _fresh = cm_dmgs[_nongulp_slot]
            _CRAM_STATS.append((attacker.atk_stage, defender.def_stage,
                                _fresh, _frozen, defender.hp))
            if (defender.hp > _fresh * 1.3) != (defender.hp > _frozen * 1.3):
                _CRAM_PROBE.append(
                    (attacker.species, defender.species, attacker.atk_stage,
                     defender.def_stage, defender.hp, _fresh, _frozen))
        # INTENTIONAL DIVERGENCE (confirmed by the 2026-08-24 port review):
        # the `* 1.3` term uses our stage-FRESH cm_dmgs where PvPoke reads
        # move.damage -- frozen at resetMoves and only refreshed at
        # scattered points (each wouldShield call on the move, OMT). The
        # two differ only once a stat stage has moved (e.g. re-dive
        # decisions after a Gulp Missile debuff); fresh is internally
        # consistent, same class as the dpeRatio carve-out. All 72 oracle
        # cells match; revisit if a post-debuff re-dive cell ever drifts.
        if (_gulp_slot is not None and _nongulp_slot is not None
                and attacker.energy >= cm_energy[_gulp_slot]
                and defender.hp > cm_dmgs[_nongulp_slot] * _CRAM_DIVE_GATE_HP
                and _cram_gate_below(
                    cm_dpe[_nongulp_slot] / cm_dpe[_gulp_slot],
                    attacker, defender,
                    gulp_dmg=cm_dmgs[_gulp_slot],
                    nongulp_dmg=cm_dmgs[_nongulp_slot],
                    gulp_move_id=cms[_gulp_slot].get('moveId'))
                and not (_CRAM_DELAY_GORGING
                         and attacker.hp / attacker.max_hp > 0.5)):
            if _policy_debug:
                _policy_log.append(
                    f"  DP[cramorant_gulp_prep]: {attacker.species} fires "
                    f"{cms[_gulp_slot].get('moveId')} to trigger form change "
                    f"as soon as possible")
            return cm_orig_idx[_gulp_slot]

    # ------------------------------------------------------------------ #
    # Early self-buff throw (pvpoke a8d512b52, ActionLogic.js:404-422):
    # when it will take more than one bestChargedMove to KO
    # (opp.hp / bestChargedDamage > 1 and opp.hp / bestCycleDamage > 0.8)
    # and bestChargedMove is not selfBuffing, throw the FIRST other
    # activeChargedMove (PvPoke's `find` order = our frozen shuffled order)
    # that is selfBuffing and affordable, provided its dpe is > 0.6x the
    # best move's and it costs at most 10 more energy. "selfBuffing" is
    # GameMaster.js's flag (moves.get_moves): guaranteed self atk/def up,
    # ANY guaranteed opponent debuff, or a 'both' move with a positive
    # self part. Reads exactly what PvPoke reads: FRESH bestChargedDamage
    # and bestCycleDamage at the current stages (cm_dmgs[best],
    # best_cycle_dmg), the FROZEN resetMoves dpe (cm_dpe). Not gated on
    # shields, bait or turnsToLive. Placed where PvPoke has it: after the
    # Cramorant block, before the debuff threshold / farm-down / near-KO
    # DP and before the Aegislash shield-form farm (ActionLogic.js:1044).
    # Every short-circuit that predicts a None from this function (early
    # wait, opening reuse, _form_wait_below) keys on energy below the
    # cheapest move, where this rule cannot fire (it needs an affordable
    # move); the near-KO memo sits after it and is not fed by it.
    # ------------------------------------------------------------------ #
    if n_cms > 1:
        _sb_best = dp_cache['best_idx']
        _sb_best_dmg = cm_dmgs[_sb_best]
        _sb_cycle = dp_cache['best_cycle_dmg']
        if (not cm_self_buff[_sb_best]
                and defender.hp / _sb_best_dmg > 1
                and defender.hp / _sb_cycle > 0.8):
            _sb = next((j for j in range(n_cms)
                        if j != _sb_best and cm_self_buff[j]
                        and cm_energy[j] <= attacker.energy), None)
            if (_sb is not None
                    and cm_dpe[_sb] / cm_dpe[_sb_best] > 0.6
                    and cm_energy[_sb] - cm_energy[_sb_best] <= 10):
                if _policy_debug:
                    _policy_log.append(
                        f"  DP[self_buff_early]: {attacker.species} fires "
                        f"{cms[_sb].get('moveId')} (energy={attacker.energy})")
                return cm_orig_idx[_sb]

    # Aegislash Shield form: farm energy before throwing charged moves.
    # PvPoke ActionLogic.js:1043-1051: delay unless the move would KO.
    # cm_dmgs is priced at the Blade atk (BattlePokemon._charged_atk_base).
    if (attacker._form_change is not None
            and attacker._form_change.forms[attacker._form_idx].species_id == 'aegislash_shield'
            and attacker.energy < 100 - (fast_energy / 2)):
        best_cm_dmg = max(cm_dmgs[n] for n in range(n_cms) if attacker.energy >= cm_energy[n]) if any(attacker.energy >= cm_energy[n] for n in range(n_cms)) else 0
        if best_cm_dmg < defender.hp:
            if _policy_debug:
                _policy_log.append(
                    f"  DP[aegislash_farm]: {attacker.species} farms energy "
                    f"(energy={attacker.energy}, threshold={100 - fast_energy // 2})")
            return None

    # PvPoke's bestChargedMove selection (Pokemon.js lines 841-872), the
    # activeChargedMoves ordering, the per-move raw dpe, and the farm-down
    # constants (cycle threshold, debuf swap) are FROZEN at stage (0,0) in
    # _ensure_dp_init_cache -- mirroring PvPoke's resetMoves(), which runs
    # once at battle start and never re-selects (only move.damage is
    # refreshed per use). bestCycleDamage uses that frozen best_idx with
    # FRESH per-stage damage (ActionLogic.js:367-368), so it is rebuilt in
    # _ensure_dp_cache.
    #
    # (Until 2026-07-03 we recomputed the whole selection per (opponent, stat
    # stages) from current-stage damage, documented then as strictly better
    # than PvPoke's init cache. The NB-1 bounding sweep falsified that in both
    # directions -- re-evaluating PvPoke's init-tuned 0.3/1.5 guards per stage
    # crosses them for non-strategic reasons, including a shipped winner flip
    # against us -- so we now match PvPoke's freeze. See docs/reviews/
    # 2026-07-03_nb1_bounding_sweep.md and DEVELOPER_NOTES.md divergence #3.
    # The one dpe site kept fresh -- the don't-bait dpeRatio carve-out below --
    # is the remaining intentional divergence.)
    best_cycle_dmg = dp_cache['best_cycle_dmg']

    # ------------------------------------------------------------------ #
    # Farm-down path (PvPoke ActionLogic.js lines 365-415, "many-cycle"
    # simpler-move-selection branch).
    #
    # PvPoke's threshold is 2 cycles by default, dropped to 1.1 when the
    # bestChargedMove is self-debuffing AND a cheaper non-debuffing
    # alternative with comparable DPE exists.  When entering the path with
    # a self-debuffing bestChargedMove, PvPoke then swaps the selection to
    # the non-debuffing alt (lines 387-393, precomputed as farm_swap_idx)
    # so the first throw is the non-debuff move.  Without this, our code
    # falls through to near-KO DP, picks the debuffing move, and bandaid
    # [918] waits forever to stack -- the Moltres-G cluster root cause
    # (2026-04-15).
    # ------------------------------------------------------------------ #
    if defender.hp > dp_cache['min_cycle_thr'] * best_cycle_dmg:
        # Bait: if opponent would shield the expensive move, throw the cheap
        # one instead.  PvPoke checks activeChargedMoves[1] (the more expensive
        # move), not bestChargedMove (ActionLogic.js line 383).
        # Gated on bait_shields -- no-bait mode always keeps selected_idx=best_idx.
        # (The bait pick requires a non-debuffing cms[0], which the debuf
        # swap never rewrites -- so bait → 0, otherwise → farm_swap_idx.)
        # NB this bait/swap is mutually exclusive where PvPoke runs them
        # sequentially (bait then debuf-swap, ActionLogic.js:383-393); the two
        # forms agree for n_cms <= 2, which is all legal PvP allows.
        if _AL_FARM_BAIT_MERGE:
            # HEAD form (574aeb0da): one loop i=0..n-1 running the debuff swap
            # and then the bait test, so bait now WINS where the two disagree,
            # and wouldShield(acm[0]) is evaluated -- a probe the old code
            # never made. The bait branch assigns acm[0] regardless of which i
            # matched, which is the tell that `i` was never meant to index it.
            selected_idx = dp_cache['farm_swap_idx']
            if bait_shields and defender.shields > 0 and not cm_self_debuf[0]:
                for _i in range(n_cms):
                    if would_shield(attacker, defender, cms[_i]):
                        selected_idx = 0
        elif (bait_shields
                and defender.shields > 0 and n_cms > 1
                and not cm_self_debuf[0]
                and would_shield(attacker, defender, cms[1])):
            selected_idx = 0
        else:
            selected_idx = dp_cache['farm_swap_idx']
        # Bait probe: no-bait keeps farm_swap_idx and makes no would_shield
        # call; that call's one lasting write, the move's _cached_damage
        # memo, is read only by bandaid[866], for a self-debuffing move.
        if (_BAIT_PROBE is not None and bait_shields
                and _BAIT_PROBE[0] is attacker
                and defender.shields > 0 and not cm_self_debuf[0]
                and (n_cms > 1 or _AL_FARM_BAIT_MERGE)
                and (selected_idx != dp_cache['farm_swap_idx']
                     or any(cm_self_debuf))):
            _BAIT_PROBE[1] = True

        if attacker.energy < cm_energy[selected_idx]:
            if _policy_debug:
                _policy_log.append(
                    f"  DP[farm]: {attacker.species} waits for "
                    f"{cms[selected_idx].get('moveId')} (energy={attacker.energy}/"
                    f"{cm_energy[selected_idx]})"
                )
            return None   # wait for the selected move

        # Stack self-debuffing moves: once the selected farm-down move is
        # affordable but self-debuffing, keep farming fast moves until energy
        # is within one fast-move-gain of the cap, so the debuffing throws
        # land back-to-back near the end instead of firing one early and
        # spending extra turns at -atk while the opponent keeps chipping
        # (PvPoke ActionLogic.js:399-405; bug #3, 2026-06-27 bug-hunt).
        if cm_self_debuf[selected_idx]:
            fast_energy = attacker.fast_move.get('energyGain', 5)
            energy_to_reach = attacker.energy + (
                ((ENERGY_CAP - attacker.energy) // fast_energy) * fast_energy)
            if attacker.energy < energy_to_reach:
                if _policy_debug:
                    _policy_log.append(
                        f"  DP[farm]: {attacker.species} stacks "
                        f"{cms[selected_idx].get('moveId')} (energy="
                        f"{attacker.energy}, reach={energy_to_reach})"
                    )
                return None   # keep farming to stack the debuffing throw

        if _policy_debug:
            _policy_log.append(
                f"  DP[farm]: {attacker.species} fires "
                f"{cms[selected_idx].get('moveId')} (energy={attacker.energy})"
            )
        return cm_orig_idx[selected_idx]

    # ------------------------------------------------------------------ #
    # Near-KO: DP to find the fastest charge-move sequence that KOs
    # ------------------------------------------------------------------ #
    final_state: "_DPState | None" = None
    iters = 0

    # Per-atk-stage damage tables for the DP (cached -- see _ensure_dp_cache).
    # atk_stage runs over [-4, +4]; index as stage + 4 → [0..8].
    # Each entry recomputes damage from raw power/atk/def via calc_damage
    # (floor semantics) rather than multiplicatively scaling the root-stage
    # damage -- keeps KO thresholds exact at the 1-HP margin.
    root_atk_stage = attacker.atk_stage
    cm_dmgs_by_stage  = dp_cache['cm_dmgs_by_stage']
    fast_dmg_by_stage = dp_cache['fast_dmg_by_stage']

    _use_jit = _NEAR_KO_DP_JIT is not None
    if _use_jit:
        # Numba-JIT'd inner DP. Same algorithm as the Python loop below;
        # operates on numpy scalar arrays for ~5-10x inner-loop speedup.
        # The root-stage damage row of the stage table is computed by the
        # same calc_damage inputs as _cached_charged_dmgs, so it doubles
        # as the cm_dmgs argument (root-stage ordering tiebreak).
        # The kernel takes that row itself, and the five per-move arrays
        # arrive packed in one (5, n_cms) int64 array.
        # The kernel is a pure function of this dp-cache entry's arrays and
        # scalars (n_cms, fast_energy and fast_turns are the entry's own)
        # plus the root atk stage, energy, HP and shields, so its result is
        # kept per entry under those four; the memo is dropped whenever the
        # kernel object differs (tests swap in shims).
        _nko = dp_cache.get('nko_memo')
        if _nko is None or _nko[0] is not _NEAR_KO_DP_JIT:
            _nko = dp_cache['nko_memo'] = (_NEAR_KO_DP_JIT, {})
        _nko_key = (int(attacker.energy), float(defender.hp),
                    int(defender.shields), int(root_atk_stage))
        _nko_res = _nko[1].get(_nko_key)
        if _nko_res is None:
            _nko_res = _nko[1][_nko_key] = _NEAR_KO_DP_JIT(
                dp_cache['cm_meta_np'],
                dp_cache['cm_dmgs_stage_np'],
                dp_cache['fast_dmg_stage_np'],
                _nko_key[3],
                n_cms,
                _nko_key[0],
                _nko_key[1],
                _nko_key[2],
                int(fast_energy),
                int(fast_turns),
            )
        (found, _first, _max_idx, _has_deb, _deb_cnt,
         _f_turn, _f_hp, _f_sh, iters) = _nko_res
        if iters < 0:
            # Queue overflow inside the kernel (iters = -1 sentinel):
            # non-dominated states were DROPPED, so the JIT result can't
            # be trusted -- re-run on the unbounded Python loop below.
            # Mirrors the TTL kernel's ok=False fallback (review finding
            # E9); never expected at QUEUE_CAP=1024 (~50 steady state),
            # this is the backstop that makes JIT/Python parity
            # structural rather than probabilistic.
            _use_jit = False
            found = False
            final_state = None
            iters = 0
        elif found:
            # energy=0 placeholder is inert: the reconstruction below (and every
            # consumer of final_state) reads first_idx/max_dmg_idx/has_debuf/turn/
            # hp/shields/atk_stage but never .energy, so the JIT kernel doesn't
            # bother threading a real end-energy back out. (JIT-COV-2)
            final_state = _DPState(0, _f_hp, _f_turn, _f_sh,
                                   _first, _max_idx, _has_deb, _deb_cnt)
        # else: final_state stays None → fall through to greedy fallback
    if not _use_jit:
        # Pure-Python fallback (numba unavailable, or the JIT signalled
        # queue overflow). Same algorithm as the JIT in _dp_jit.py --
        # kept here so the project still runs without numba installed.
        queue: list = [_DPState(attacker.energy, float(defender.hp), 0,
                                 defender.shields, -1, -1, 0, 0,
                                 root_atk_stage)]
        while queue and iters < 500:
            iters += 1
            curr = queue.pop(0)

            # KO achieved -- this is the fastest plan (chance == 1 path → break)
            if curr.hp <= 0:
                final_state = curr
                break

            curr_e        = curr.energy
            curr_hp       = curr.hp
            curr_t        = curr.turn
            curr_sh       = curr.shields
            curr_first    = curr.first_idx
            curr_max_idx  = curr.max_dmg_idx
            curr_max_dmg  = cm_dmgs[curr_max_idx] if curr_max_idx >= 0 else -1.0
            curr_has_deb  = curr.has_debuf
            curr_deb_cnt  = curr.debuf_count
            curr_atk_stage = curr.atk_stage
            stage_row     = cm_dmgs_by_stage[curr_atk_stage + 4]
            curr_fast_dmg = fast_dmg_by_stage[curr_atk_stage + 4]

            # Farm-down state goes in BEFORE the charged-move expansions,
            # as in PvPoke (ActionLogic.js inserts it inside the per-move
            # loop, ahead of each move's expansion). Once here is
            # equivalent: the per-move copies are identical and any
            # farm-down pop ends the search. The order matters only on a
            # same-turn tie with a ready move (a 1-turn fast move whose
            # single hit KOs): the farm-down state then pops first.
            if curr_fast_dmg > 0 and curr_hp > 0:
                fm_to_ko  = math.ceil(curr_hp / curr_fast_dmg)
                fd_turn   = curr_t + fm_to_ko * fast_turns
                fd_energy = curr_e + fast_energy * fm_to_ko
                _dp_insert_farm_down(
                    queue,
                    _DPState(fd_energy, 0.0, fd_turn, curr_sh,
                             curr_first, curr_max_idx, curr_has_deb, curr_deb_cnt,
                             curr_atk_stage))

            for n in range(n_cms):
                move_dmg = stage_row[n]
                move_e   = cm_energy[n]

                # Update scalar plan summary for the new state.
                new_first = curr_first if curr_first >= 0 else n
                # max_dmg tracking uses root-stage damage for stable ordering
                if cm_dmgs[n] > curr_max_dmg:
                    new_max_idx = n
                else:
                    new_max_idx = curr_max_idx
                new_has_deb = curr_has_deb | cm_self_debuf[n]
                new_deb_cnt = curr_deb_cnt + cm_debuf_delta[n]
                new_atk_stage = curr_atk_stage + cm_buff_delta[n]
                if new_atk_stage > 4:
                    new_atk_stage = 4
                elif new_atk_stage < -4:
                    new_atk_stage = -4

                if curr_e >= move_e:
                    new_e  = curr_e - move_e
                    new_t  = curr_t + 1
                    new_sh = curr_sh
                    if curr_sh > 0:
                        new_hp = curr_hp - 1
                        new_sh -= 1
                    else:
                        new_hp = curr_hp - move_dmg

                    _dp_insert_ready(
                        queue,
                        _DPState(new_e, new_hp, new_t, new_sh,
                                 new_first, new_max_idx, new_has_deb, new_deb_cnt,
                                 new_atk_stage))

                    # Stack-two expansion, READY twin (PvPoke ActionLogic.js
                    # 668-717, ported 2026-10-24): for a ready self-ATTACK-debuffing
                    # move with 2*energy <= 100, also queue the state that
                    # farms up to 2*energy FIRST (fast hits at the current
                    # stage) and then throws one copy. Insert AFTER
                    # same-turn states (<=, dominance check dead in the JS)
                    # -- the same rule as the farm-down state. PvPoke skips
                    # only fm_stack == 0; with energy already above
                    # 2*energy the turn goes NEGATIVE and the state pops
                    # ahead of everything (DEVELOPER_NOTES 'DP "stack two
                    # self-debuffing moves" expansion'). Kept verbatim.
                    if cm_stack_ok[n]:
                        fm_stack = math.ceil((2 * move_e - curr_e) / fast_energy)
                        if fm_stack != 0:
                            st_e  = fm_stack * fast_energy + curr_e - move_e
                            st_hp = curr_hp - curr_fast_dmg * fm_stack
                            if curr_sh > 0:
                                st_hp -= 1
                            else:
                                st_hp -= move_dmg
                            st_t = curr_t + fm_stack * fast_turns + 1
                            _dp_insert_farm_down(
                                queue,
                                _DPState(st_e, st_hp, st_t, new_sh,
                                         new_first, new_max_idx, new_has_deb,
                                         new_deb_cnt, new_atk_stage))
                else:
                    fm_needed    = math.ceil((move_e - curr_e) / fast_energy)
                    turns_needed = fm_needed * fast_turns
                    new_e  = fm_needed * fast_energy + curr_e - move_e
                    new_t  = curr_t + turns_needed + 1
                    new_sh = curr_sh
                    if curr_sh > 0:
                        new_hp = curr_hp - curr_fast_dmg * fm_needed - 1
                        new_sh -= 1
                    else:
                        new_hp = curr_hp - curr_fast_dmg * fm_needed - move_dmg

                    _dp_insert_not_ready(
                        queue,
                        _DPState(new_e, new_hp, new_t, new_sh,
                                 new_first, new_max_idx, new_has_deb, new_deb_cnt,
                                 new_atk_stage))

                    # Stack-two expansion, NOT-READY twin (PvPoke
                    # ActionLogic.js:764-808): the same farm-to-2*energy
                    # state as above, but inserted BEFORE same-turn states
                    # (<) like the not-ready state itself, and with no
                    # fm_stack == 0 guard (energy < move_e < 2*move_e here,
                    # so fm_stack > 0 always). This twin is what lets a
                    # plan read "cheap move now, farm to 2x, then the
                    # debuffing nuke" (Malamar vs Dunsparce 2v1).
                    if cm_stack_ok[n]:
                        fm_stack = math.ceil((2 * move_e - curr_e) / fast_energy)
                        st_e  = fm_stack * fast_energy + curr_e - move_e
                        st_hp = curr_hp - curr_fast_dmg * fm_stack
                        if curr_sh > 0:
                            st_hp -= 1
                        else:
                            st_hp -= move_dmg
                        st_t = curr_t + fm_stack * fast_turns + 1
                        _dp_insert_not_ready(
                            queue,
                            _DPState(st_e, st_hp, st_t, new_sh,
                                     new_first, new_max_idx, new_has_deb,
                                     new_deb_cnt, new_atk_stage))

    # ------------------------------------------------------------------ #
    # Select move from plan
    # ------------------------------------------------------------------ #
    if final_state is None:
        # No KO found -- fallback to best-DPE greedy
        affordable = [i for i in range(n_cms) if attacker.energy >= cm_energy[i]]
        if not affordable:
            return None
        best_sorted_idx = max(affordable, key=lambda i: cm_dpe[i])
        return cm_orig_idx[best_sorted_idx]

    if final_state.first_idx < 0:
        # Farm-down plan: the DP found a fast-move-only KO. PvPoke
        # (ActionLogic.js:813-823) does NOT just return here -- if the
        # attacker has a "boost move" (a chance-1 buff/debuff charged move
        # that isn't self-debuffing, per Pokemon.js:1789-1799 getBoostMove),
        # it force-pushes that move onto the plan so the debuff value lands
        # on the opponent even when the KO is already guaranteed by fast
        # moves. The subsequent bandaid chain can then swap in a
        # higher-DPE charged move of similar/lower energy.
        #
        # getBoostMove iterates `self.chargedMoves` (user order) and lets
        # each match overwrite the prior -- i.e., the LAST matching move
        # wins. Mirrored here.
        boost_move = None
        for m in attacker.charged_moves:
            if (m.get('buffs')
                    and float(m.get('buffApplyChance', 0) or 0) >= 0.5
                    and not m.get('selfDebuffing', False)):
                boost_move = m
        if boost_move is None:
            if _dp_trace:
                _policy_log.append(
                    f"  DP-trace[{attacker.species}]: farm-down plan (no charged moves)")
            return None
        boost_sorted_idx = next(
            s for s, om in enumerate(cms) if om is boost_move)
        if _dp_trace:
            _policy_log.append(
                f"  DP-trace[{attacker.species}]: farm-down → boost-move override:"
                f" {boost_move.get('moveId')} (sorted_idx={boost_sorted_idx})")
        final_state = _DPState(
            final_state.energy, final_state.hp, final_state.turn,
            final_state.shields,
            boost_sorted_idx, boost_sorted_idx,
            final_state.has_debuf, final_state.debuf_count,
            final_state.atk_stage)

    if _dp_trace:
        _policy_log.append(
            f"  DP-trace[{attacker.species}]: raw plan first="
            f"{cms[final_state.first_idx].get('moveId')}"
            f" max_dmg={cms[final_state.max_dmg_idx].get('moveId')}"
            f" has_deb={bool(final_state.has_debuf)}"
            f" turn={final_state.turn} hp={final_state.hp:.0f}"
            f" shields={final_state.shields} iters={iters}")

    has_debuffing_move = bool(final_state.has_debuf)
    final_first_thrown = final_state.first_idx
    final_max_dmg_idx  = final_state.max_dmg_idx

    # Bait-wait check (ActionLogic.js lines 839-853):
    # If shields are up and we can't yet afford cms[1] but it has better DPE
    # than our planned first move → wait for cms[1] instead.
    # PvPoke uses raw dpe (damage/energy) here.
    # Skipped entirely when bait_shields=False (never delay a ready shot to
    # set up a bait).
    #
    # NOTE: until 2026-06-11 this also required `not cm_self_debuf[1]` -- a
    # condition the reference does NOT have, so the hold never fired when
    # the pricier move was Superpower/Brave-Bird-class. That silently
    # produced the Snorlax [1,2] and MG-vs-Florges [1,2] divergences
    # (cheap bait thrown immediately where PvPoke holds, then fires the
    # big move under TTL pressure -- our fire_now path supplies the same
    # escape). PvPoke's only self-debuff consideration here is cm0's
    # selfBuffing exemption below.
    # ActionLogic.js:861 loops i in 1..n-1 and RETURNS from inside the loop,
    # so the FIRST qualifying i wins -- but a VETOED i does not terminate the
    # loop, and a later i can still return. The veto's denominator is always
    # activeChargedMoves[0], never the running i (ActionLogic.js:866).
    if bait_shields and defender.shields > 0 and n_cms > 1:
        for _i in range(1, n_cms):
            if not (attacker.energy < cm_energy[_i]
                    and cm_dpe[_i] > cm_dpe[final_first_thrown]):
                continue
            bait = True
            # Don't bait if an effective self-buffing move exists (line 866).
            # PvPoke also uses raw damage/energy here (selectBestChargedMove
            # overwrites initializeMove's buff-adjusted dpe).
            if (cm_dpe[_i] / max(cm_dpe[0], 0.001) <= 1.5
                    and cm_self_buff[0]):
                bait = False
            if bait:
                if _dp_trace:
                    _policy_log.append(
                        f"  DP-trace[{attacker.species}]: bait-wait for {cms[_i].get('moveId')}")
                if _BAIT_PROBE is not None and _BAIT_PROBE[0] is attacker:
                    _BAIT_PROBE[1] = True
                return None

    # PvPoke sorts plan by damage descending only when baitShields is falsy or
    # when opponent.shields == 0 AND no debuffing move (ActionLogic.js lines 850-858).
    # In scalar form: first_idx = max_dmg_idx (sort branch) or first_thrown.
    if (not bait_shields) or (defender.shields == 0 and not has_debuffing_move):
        first_idx = final_max_dmg_idx
    else:
        first_idx = final_first_thrown
        # Bait probe: no-bait takes the max-damage move here.
        if (_BAIT_PROBE is not None and _BAIT_PROBE[0] is attacker
                and final_max_dmg_idx != final_first_thrown):
            _BAIT_PROBE[1] = True

    # Don't-bait-if-won't-shield (ActionLogic.js lines 856-865):
    # This one uses actual damage (move.damage / move.energy). PvPoke reads
    # final_state.moves[0] (= first thrown) for fm0_dpe, then mutates
    # moves[0] = 1 -- only takes effect when shields > 0 (so the sort branch
    # above does NOT fire), so we override `first_idx` directly here.
    # Skipped in no-bait mode: the plan-sort branch above already forced
    # max_dmg_idx, and no-bait never rewrites the first throw for bait reasons.
    #
    # INTENTIONAL DIVERGENCE (the NB-1 freeze carve-out, 2026-07-03): unlike
    # every other dpe consumer in pvpoke_dp -- all of which read the frozen
    # stage-(0,0) cm_dpe to mirror PvPoke's init-frozen move.dpe -- this site
    # deliberately recomputes dpe FRESH from the current-stage damage
    # (cm_dmgs). PvPoke's line 857 uses move.DAMAGE (not move.dpe), and
    # move.damage is refreshed only on use, so PvPoke's ratio here is
    # internally INCONSISTENT (one move's damage current, the other's stale) --
    # a PvPoke cache bug, not a policy. We evaluate both moves at the same
    # (current) stage, which is the internally-consistent version of PvPoke's
    # intent. Pinned as an intentional divergence in
    # tests/test_nb1_selection_freeze.py Group C; see docs/reviews/
    # 2026-07-03_nb1_bounding_sweep.md section 2 (carve-out) and
    # DEVELOPER_NOTES.md divergence #3.
    #
    # would_shield/always-shield inconsistency (INVESTIGATED 2026-07-03;
    # re-diagnosed 2026-08-09 in
    # docs/reviews/2026-08-09_would_shield_diagnosis.md): the
    # `would_shield(...)` gate below is a FAITHFUL port of PvPoke's
    # ActionLogic.js:860 (same function, same activeChargedMoves[1]
    # target). It predicts the opponent WON'T shield and, if so, throws the
    # expensive move -- but the actual simulate shield policy always-shields
    # standard moves, so the thrown move can be shielded and wasted. That
    # predict-vs-policy mismatch is PvPoke's OWN structure (its override
    # consults wouldShield while Battle.js:1084 always-shields), so it is not
    # a port infidelity and is NOT changed here -- measured 2026-08-09:
    # consulting the active policy instead effectively deletes the override
    # and WORSENS total oracle error 201 -> 730 on the traced pair. On that
    # pair (Florges vs Seismitoad UL 2-1: ours 866 vs oracle 665) the
    # divergence is entirely PvPoke's mixed-stale move.damage cache, NOT the
    # fresh-dpeRatio carve-out above: EVERY internally consistent EP/IW ratio
    # crosses the 1.5 gate (ours 1.6071 fresh; the frozen stage-(0,0) ratio
    # 1.5943 fires it too), while PvPoke skips its second override only
    # because its cache mixes a fresh EP.damage (refreshed on use at T12,
    # 50) with a still-init-stale IW.damage (35), yielding 1.2857 < 1.5.
    # (That trace is at pvpoke d02018eb6. Since a8d512b52's early self-buff
    # throw both sims read 575 on that cell and it no longer reaches this
    # site.) Pinned as tests/test_nb1_selection_freeze.py Group C
    # test_group_c11 (Florges vs Corviknight GL 2-0: ours 713, PvPoke 572).
    # ActionLogic.js:880 loops i in 1..n-1 with NO break, so the LAST
    # qualifying i wins -- and the ratio's denominator is the RUNNING
    # finalState.moves[0] (line 881), which moves after each assignment.
    # Entering this block first_idx == final_first_thrown (the gate above
    # forces the else branch at :2143), so iteration 1 is unchanged and only
    # n>=3 can see the chaining.
    if bait_shields and defender.shields > 0 and n_cms > 1:
        for _i in range(1, n_cms):
            fm0_dpe = cm_dmgs[first_idx] / cm_energy[first_idx]
            if not (fm0_dpe > 0 and attacker.energy >= cm_energy[_i]):
                continue
            dpe_ratio = (cm_dmgs[_i] / cm_energy[_i]) / fm0_dpe
            if dpe_ratio > 1.5:
                _shields = would_shield(attacker, defender, cms[_i],
                                        mechanics=mechanics)
                # Bait probe: this would_shield call runs only under bait
                # (its memo write matters only for a self-debuffing move,
                # see the farm-down probe).
                if (_BAIT_PROBE is not None and _BAIT_PROBE[0] is attacker
                        and (not _shields or any(cm_self_debuf))):
                    _BAIT_PROBE[1] = True
                if not _shields:
                    first_idx = _i

    first_move = cms[first_idx]

    # --- Post-DP bandaids (ActionLogic.js lines 861-935) ---

    # [861] Prefer low energy with better DPE when shields up (raw dpe)
    if (defender.shields > 0 and n_cms > 1
            and attacker.energy >= cm_energy[0]
            and cm_energy[0] <= cm_energy[first_idx]
            and cm_dpe[0] > cm_dpe[first_idx]
            and not cm_self_debuf[0]):
        if _dp_trace:
            _policy_log.append(
                f"  DP-trace[{attacker.species}]: bandaid[861] prefer-low-energy:"
                f" {first_move.get('moveId')} → {cms[0].get('moveId')}")
        first_idx  = 0
        first_move = cms[first_idx]

    # [866] Prefer non-debuffing when shields down, both sides have significant HP,
    #       and the debuffing move won't KO.
    #       PvPoke reads move.damage, which is set at battle start
    #       (initializeMove) and refreshed by OMT (both sides, every move,
    #       no energy gate), wouldShield and form change -- so it is
    #       essentially never undefined. Our `_cached_damage` mirrors all of
    #       those refresh points since 2026-09-25 (see simulate and
    #       _optimize_move_timing); the `is not None` guard below is only a
    #       safety net for a BattlePokemon driven outside simulate().
    #
    #       INTENTIONAL DEVIATION (2026-09-25, kept from the 2026-06-28
    #       both-self-debuff review): the swap only happens when the target
    #       cms[0] is itself NON-debuffing. PvPoke's condition does not
    #       check that, so on a moveset whose charged moves are ALL
    #       self-debuffing (Lurantis Leaf Storm + Superpower, Blaziken
    #       Brave Bird + Overheat, Braviary ML) it swaps the DP's nuke for
    #       a worse-typed self-debuffing move and loses fights we win.
    #       docs/reviews/2026-06-28_both_self_debuff_divergence_cluster.md
    #       (KEEP, re-upheld under the new turn system 2026-09-09); pinned by
    #       tests/test_both_self_debuff_divergence.py. Until the memo fix
    #       above this clause was moot (the memo was None there too).
    _cached_dmg = first_move.get('_cached_damage')
    if (defender.shields == 0 and n_cms > 1
            and cm_self_debuf[first_idx]
            and not cm_self_debuf[0]
            and cm_energy[first_idx] > 50
            and attacker.hp / attacker.max_hp > 0.5
            and _cached_dmg is not None
            and _cached_dmg / defender.hp < 0.8):
        if _dp_trace:
            _policy_log.append(
                f"  DP-trace[{attacker.species}]: bandaid[866] avoid-self-debuff:"
                f" {first_move.get('moveId')} → {cms[0].get('moveId')}")
        first_idx  = 0
        first_move = cms[first_idx]

    # [871] Force more efficient move of the same energy (raw dpe)
    if (n_cms > 1
            and cm_energy[0] == cm_energy[first_idx]
            and cm_dpe[0] > cm_dpe[first_idx]
            and not cm_self_debuf[0]):
        if _dp_trace:
            _policy_log.append(
                f"  DP-trace[{attacker.species}]: bandaid[871] same-energy-better-dpe:"
                f" {first_move.get('moveId')} → {cms[0].get('moveId')}")
        first_idx  = 0
        first_move = cms[first_idx]

    # [876] Force more efficient similar-energy move if chosen is self-debuffing (raw dpe)
    if (n_cms > 1
            and cm_energy[0] - 10 <= cm_energy[first_idx]
            and cm_dpe[0] > cm_dpe[first_idx]
            and cm_self_debuf[first_idx]
            and not cm_self_debuf[0]):
        if _dp_trace:
            _policy_log.append(
                f"  DP-trace[{attacker.species}]: bandaid[876] avoid-debuff-similar-energy:"
                f" {first_move.get('moveId')} → {cms[0].get('moveId')}")
        first_idx  = 0
        first_move = cms[first_idx]

    # [881] Force more efficient similar-energy move if one is self-buffing (raw dpe)
    if (n_cms > 1
            and cm_energy[0] - cm_energy[first_idx] <= 5
            and cm_dpe[0] > cm_dpe[first_idx]
            and cm_self_buff[0]):
        if _dp_trace:
            _policy_log.append(
                f"  DP-trace[{attacker.species}]: bandaid[881] prefer-self-buff:"
                f" {first_move.get('moveId')} → {cms[0].get('moveId')}")
        first_idx  = 0
        first_move = cms[first_idx]

    # [886] Don't bait with self-debuffing moves (raw dpe)
    # Gated on bait_shields -- the whole bandaid is about rerouting a bait
    # choice, which is a no-op in no-bait mode.
    # ActionLogic.js:931 loops i in 1..n-1 with no break. Re-testing
    # cm_self_debuf[first_idx] each iteration reproduces upstream's
    # self-disabling for free: the guard requires the RUNNING pick to be
    # self-debuffing while the assignment requires cms[i] not to be, so the
    # first successful assignment falsifies the guard forever (confirmed
    # upstream: the assign count was never >= 2 across 200k+ traced
    # decisions).
    if bait_shields and defender.shields > 0 and n_cms > 1:
        for _i in range(1, n_cms):
            if (attacker.energy >= cm_energy[_i]
                    and cm_dpe[_i] > cm_dpe[first_idx]
                    and cm_self_debuf[first_idx]
                    and not cm_self_debuf[_i]):
                if _dp_trace:
                    _policy_log.append(
                        f"  DP-trace[{attacker.species}]: bandaid[886] no-debuff-bait:"
                        f" {first_move.get('moveId')} → {cms[_i].get('moveId')}")
                if _BAIT_PROBE is not None and _BAIT_PROBE[0] is attacker:
                    _BAIT_PROBE[1] = True
                first_idx  = _i
                first_move = cms[first_idx]

    # [895] While shields up, prefer close non-debuffing when debuffing won't KO
    # [940] NEW upstream block (feba66f47): when shields are DOWN, do not use
    # a self-debuffing move that is significantly less efficient.
    #   if (opponent.shields == 0 && acm.length > 1 && moves[0].selfDebuffing)
    #     for i in 1..n-1:
    #       if (acm[i].dpe > moves[0].dpe && !acm[i].selfDebuffing)
    #         moves[0] = acm[i]
    # No energy, HP, damage or bait gate -- the broadest of the three n=2
    # changes. It moves PvPoke TOWARD our own documented position (we already
    # throw self-debuffing moves only when a fast KO will not do -- see
    # _optimize_move_timing), which is the argument for adopting it.
    # Knob-gated: see _AL_SHIELDS_DOWN_ANTI_DEBUFF.
    if (_AL_SHIELDS_DOWN_ANTI_DEBUFF
            and defender.shields == 0 and n_cms > 1
            and cm_self_debuf[first_idx]):
        for _i in range(1, n_cms):
            if cm_dpe[_i] > cm_dpe[first_idx] and not cm_self_debuf[_i]:
                if _dp_trace:
                    _policy_log.append(
                        f"  DP-trace[{attacker.species}]: bandaid[940] shields-down-anti-debuff:"
                        f" {first_move.get('moveId')} → {cms[_i].get('moveId')}")
                first_idx  = _i
                first_move = cms[_i]

    # ActionLogic.js:953 loops i in 1..n-1 with no break -> LAST qualifying i
    # wins, and the predicate never references the running first_idx (it is
    # always slot 0 vs slot i). NB the PREDICATE below is still upstream's
    # OLD `not cm_self_buff[_i]`; 574aeb0da changed it to
    # `not cm_self_debuf[_i]`, which is a different test rather than a loop
    # generalization and is a separate, measured decision -- see the
    # "ActionLogic n=2 semantic changes" block near the top of this module
    # and tests/test_actionlogic_n2_knobs.py.
    if defender.shields > 0 and n_cms > 1:
        for _i in range(1, n_cms):
            _other_ok = (not cm_self_debuf[_i]) if _AL_PREFER_NON_DEBUFFING \
                else (not cm_self_buff[_i])
            if not (cm_self_debuf[0] and _other_ok):
                continue
            # Is attacker baiting or will debuffing move not come close to KO?
            if (bait_shields
                    or defender.hp - cm_dmgs[0] > 10):
                # Is the second move close in energy and DPE? (raw dpe)
                if (cm_energy[_i] - cm_energy[0] <= 10
                        and cm_dpe[_i] / cm_dpe[0] > 0.7):
                    # Bait probe: no-bait reaches here only on the HP test.
                    if (bait_shields and _BAIT_PROBE is not None
                            and _BAIT_PROBE[0] is attacker
                            and not (defender.hp - cm_dmgs[0] > 10)):
                        _BAIT_PROBE[1] = True
                    if _dp_trace:
                        _policy_log.append(
                            f"  DP-trace[{attacker.species}]: bandaid[895] shields-up-prefer-non-debuff:"
                            f" {first_move.get('moveId')} → {cms[_i].get('moveId')}")
                    first_idx  = _i
                    first_move = cms[_i]

    # [910] Defer self-debuffing until after survivable charged moves
    if (cm_self_debuf[first_idx]
            and attacker.shields == 0
            and attacker.energy < 100
            and defender.charged_moves):
        # [910] gate on the defender's bestChargedMove, matching PvPoke
        # ActionLogic.js:929 (opponent.bestChargedMove). NOT the defender's
        # max-damage move: bestChargedMove is highest-DPE with the SUPER_POWER
        # carve-out, and can differ in both energy and would_shield, which
        # changes the defer decision. (Was max-damage — an accidental port
        # infidelity; fixed 2026-06-29, see CHANGELOG bandaid[910].)
        _ob_idx, opp_best = _estimate_best_cm(defender, attacker)
        if (defender.energy >= opp_best['energy']
                and not would_shield(defender, attacker, opp_best)
                and not cm_self_buff[0]):   # activeChargedMoves[0] (cheapest), not the selected move (ActionLogic.js:929)
            if _dp_trace:
                _policy_log.append(
                    f"  DP-trace[{attacker.species}]: bandaid[910] defer-self-debuff:"
                    f" waiting for opponent to fire {opp_best.get('moveId')}")
            return None

    # [918] If self-debuffing move doesn't KO, stack as many as possible.
    # Cramorant (pvpoke 78c64048a ActionLogic.js:959): the SAME gate also
    # fires against a prey-holding Cramorant -- build energy for
    # back-to-back throws to minimize time spent debuffed by the incoming
    # Gulp Missile. The whole body (wait branch AND the [929] stack-switch
    # elif, our ungated intentional divergence included) becomes reachable
    # for non-self-debuffing movesets in that case, faithful to upstream.
    if cm_self_debuf[first_idx] or _holding_prey(defender):
        target_energy = (100 // cm_energy[first_idx]) * cm_energy[first_idx]
        if attacker.energy < target_energy:
            if ((defender.hp > cm_dmgs[first_idx] or defender.shields != 0)
                    and (attacker.hp > opp_fast_damage * 2
                         or opp_fast_cd - atk_fast_cd > 500)):
                if _dp_trace:
                    _policy_log.append(
                        f"  DP-trace[{attacker.species}]: bandaid[918] stack-self-debuff:"
                        f" energy={attacker.energy}/{target_energy}, waiting")
                return None
        # INTENTIONAL DIVERGENCE (engine bug-hunt #5, 2026-06-27): PvPoke gates this
        # swap on baitShields (ActionLogic.js:1016); we do NOT. When would_shield is
        # True the move is shielded either way (1 dmg), so swapping to the cheaper
        # non-debuff move is avoid-waste -- skip the self-debuff on a throw that is
        # shielded regardless -- NOT bait tempo, and consistent with the ungated
        # [910]/[918] self-debuff timing above. Gating it would make a self-debuff
        # closer throw its nuke into a guaranteed shield in no-bait analysis
        # (strictly dominated; traced Malamar vs Furret 1-1: ours 769, gated 237).
        # See DEVELOPER_NOTES "Known divergences", docs/pvpoke_divergences.md #6,
        # and tests/test_bandaid929_nobait_divergence.py.
        elif defender.shields > 0 and n_cms > 1:
            # At target energy and shields up: use cheaper non-debuff if self-buffing
            # or if opponent would shield (ActionLogic.js:1016-1021).
            if (cm_energy[0] - cm_energy[first_idx] <= 10
                    and not cm_self_debuf[0]):
                if (cm_self_buff[0]
                        or would_shield(attacker, defender, first_move)):
                    if _dp_trace:
                        _policy_log.append(
                            f"  DP-trace[{attacker.species}]: bandaid[929] stack-switch:"
                            f" {first_move.get('moveId')} → {cms[0].get('moveId')}")
                    first_idx  = 0
                    first_move = cms[first_idx]

    # final_state summarizes the DP-selected plan as scalars
    # (first_idx + max_dmg_idx); there is no list-of-moves "plan" here.
    if attacker.energy < cm_energy[first_idx]:
        if _policy_debug:
            _policy_log.append(
                f"  DP[near-ko]: {attacker.species} waits for "
                f"{first_move.get('moveId')} (energy={attacker.energy}/"
                f"{cm_energy[first_idx]},"
                f" plan_first={cms[final_state.first_idx].get('moveId')}"
                f" max_dmg={cms[final_state.max_dmg_idx].get('moveId')})"
            )
        return None   # wait until affordable
    if _policy_debug:
        _policy_log.append(
            f"  DP[near-ko]: {attacker.species} fires "
            f"{first_move.get('moveId')} (energy={attacker.energy}, "
            f"plan_first={cms[final_state.first_idx].get('moveId')}"
            f" max_dmg={cms[final_state.max_dmg_idx].get('moveId')})"
        )
    return cm_orig_idx[first_idx]


def optimal_timing(attacker: "BattlePokemon", defender: "BattlePokemon",
                   mechanics: str = 'new') -> "int | None":
    """
    Fire a charged move only on the optimal fast-move counts, as determined by
    the OPTIMAL_TIMING table keyed on (your_fast_turns, their_fast_turns).

    When timing doesn't matter (None entry) or when the current fast-move count
    is at an optimal point, delegates to pvpoke_ai for move selection.
    Otherwise returns None (queue another fast move instead).

    Note: may lead to losses in some matchups vs always-fire policies because
    waiting for optimal timing means taking extra fast-move damage.
    """
    your_turns  = min(attacker.fast_move.get('_turns', 1), 5)
    their_turns = min(defender.fast_move.get('_turns', 1), 5)
    pattern     = OPTIMAL_TIMING.get((your_turns, their_turns))

    if pattern is None:
        return pvpoke_ai(attacker, defender)

    start, step = pattern
    fm = attacker._fm_since_charge
    on_time = fm >= start and (fm - start) % step == 0
    if on_time:
        return pvpoke_ai(attacker, defender)
    # Not yet at the optimal window -- but don't hold energy above the cap;
    # fire anyway if we can't afford to wait.
    if attacker.energy >= ENERGY_CAP:
        return pvpoke_ai(attacker, defender)
    return None


# ---------------------------------------------------------------------------
# BattlePokemon -- mutable battle state
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class BattlePokemon:
    """Wraps a Pokemon with the mutable state needed during a battle.

    OWNERSHIP INVARIANT: ``fast_move`` and ``charged_moves`` must be
    PRIVATE copies (``dict(move)``), never the shared dicts from
    ``get_moves()``. Battle code writes into them ('_turns',
    '_cached_damage', the Zap-Cannon clause's buff keys), so two
    BattlePokemon sharing a move dict silently cross-contaminate -- worst
    in mirrors, where one side's cached damage is computed with the other
    side's attack. Every current caller copies; this note exists so the
    next one does too. (Moves are resolved by identity in
    ``charged_move_damage``, so copies must happen at construction --
    passing a fresh copy of an attached move later raises KeyError by
    design.)
    """
    species:         str
    types:           list[str]   # 1 or 2 type strings
    atk:             float       # effective attack = (base_atk + atk_iv) * cpm
    def_:            float       # effective defense
    max_hp:          int
    fast_move:       dict        # gamemaster move dict -- private copy (see docstring)
    charged_moves:   list[dict]  # gamemaster move dicts -- private copies
    shields:         int = 2
    initial_energy:  int = 0     # energy at battle start (0–100)
    shadow:          bool = False    # CMP uses the unboosted attack (see cmp_atk)
    # Attack BEFORE the shadow multiplier -- the number CMP compares. Set by
    # every construction path that HAS it (from_pokemon, the dive workers'
    # _build_side, apply_form_change), because it cannot be recovered from
    # ``atk`` afterwards: fl(fl(x * 6/5) / (6/5)) is one ULP low for some x
    # (Quagsire 0/15/14 is the measured case), which loses the shadow side
    # an exact CMP tie. Left None by a caller that does not have it, and
    # __post_init__ then falls back to the old division -- exact for every
    # non-shadow mon, and no worse than before for a shadow one.
    raw_atk:         "float | None" = None
    # Stat stages present at battle START (native form buffs, e.g. Mimikyu
    # (Busted)'s permanent -1 def). 0/0 for everything else. Persisted as
    # init fields so reset_for_battle can restore them across the
    # shield-scenario axis (which otherwise re-zeros the live stages).
    initial_atk_stage: int = 0
    initial_def_stage: int = 0
    # Mega Level (1-4) when this species is mega-tagged, else None. Left as
    # None by every caller; __post_init__ resolves it from the gamemaster
    # tags. Present as an init field only so a test can pin a specific level
    # -- PvPoke exposes a 1-4 UI toggle but encodes it in no URL, ranking or
    # override, so every capturable oracle sits at the tag-derived default.
    mega_level:        "int | None" = None

    # Mutable battle state
    hp:                 int   = field(init=False)
    energy:             int   = field(init=False)
    cooldown:           int   = field(init=False)   # turns remaining
    _fm_since_charge:   int   = field(init=False, repr=False)  # fast moves since last charge (either player)
    # In-flight multi-turn fast moves: [(queued_on_turn, move_dict), ...].
    # Normally at most one; two after Minior's form-animation cooldown reset
    # (Battle.js:548 lets a Pokemon act again while its fast is still in
    # flight, so a 4-turn Volt Switch can overlap the next action).
    _queued_fasts:   list = field(init=False, repr=False)
    # Stat stages: each in [-4, +4]
    atk_stage: int = field(init=False, repr=False)
    def_stage: int = field(init=False, repr=False)
    # Buff apply meters for deterministic probabilistic buffs: {moveId: count}
    _buff_apply_meters: dict = field(init=False, repr=False)

    # Damage cache (vs current opponent at current stat stages).
    # Within one simulate() call, charged_move_damage(move, defender) is fully
    # determined by (self.atk * stage_mult, defender.def_ * stage_mult, move,
    # types). The pvpoke_dp policy can call this hundreds of times per
    # simulate() with the same inputs -- we memoize the full per-move table
    # and invalidate via key comparison.
    # Held REFERENCE, compared with `is`: an id() key can alias when
    # CPython reuses a freed object's address; a held reference keeps
    # the opponent alive so it cannot. (2026-06-11 review finding E8.)
    _dmg_cache_opp: "BattlePokemon | None" = field(init=False, repr=False)
    _dmg_cache_atk_stage: int       = field(init=False, repr=False)
    _dmg_cache_def_stage: int       = field(init=False, repr=False)
    _cached_fast_dmg:     int       = field(init=False, repr=False)
    _cached_charged_dmgs: list      = field(init=False, repr=False)
    _cm_id_to_idx:        dict      = field(init=False, repr=False)
    # Mega Bonus factor per move (exactly 1.0 for every non-mega, which makes
    # the multiply an exact float identity). Derived from mega_level + each
    # move's isMegaMove flag; rebuilt by _refresh_mega_mults on any rebind.
    _fm_mega_mult:        float     = field(init=False, repr=False)
    _cm_mega_mults:       list      = field(init=False, repr=False)
    # int64 numpy views of the charged-move damages/energies (natural
    # order), consumed by the turnsToLive JIT. Rebuilt with the damage
    # cache so per-call np.asarray conversion is never needed (the
    # 2026-04-07 round-3 false-start lesson). None when numba is absent.
    _cached_charged_dmgs_np: "object" = field(init=False, repr=False)
    _cm_energy_np:           "object" = field(init=False, repr=False)

    # pvpoke_dp setup cache (vs current opponent at current stat stages).
    # Holds the priority-shuffled move order, per-move scalar arrays, the
    # per-atk-stage damage tables for the near-KO DP, and (when numba is
    # available) the numpy buffers passed to the JIT. Rebuilt by key
    # comparison like the damage cache above; without it, pvpoke_dp
    # re-sorted the moves and recomputed 9 stage rows of calc_damage on
    # every call (~27 damage computations x ~32 calls per sim), which was
    # the dominant cost of the 2026-04-15 stage-aware DP fix.
    _dp_cache: "dict | None" = field(init=False, repr=False)

    # Per-stat-stage memo for the two caches above, vs the opponent they
    # currently hold: (atk_stage, def_stage) -> the cache contents built at
    # that stage pair, plus the _dp_init_cache object they were built under.
    # A stat-stage change (Bulldoze, Rock Tomb, a would_shield projection)
    # then swaps the stored entry back in instead of rebuilding it. Each
    # store is used only while its cache still holds the same opponent
    # reference, and is dropped on the first rebuild after the cache was
    # set to None (form change, init-cache rebuild, reset_for_battle) or
    # pointed at another opponent, so it is invalidated wherever the
    # single-entry caches are.
    _dmg_stage_store: dict = field(init=False, repr=False)
    _dp_stage_store:  dict = field(init=False, repr=False)
    # Stored init caches (form changers only), keyed like the stores
    # above plus the shuffle-stamp state of the move dicts. All three
    # stores belong to _store_opp and are dropped when the held opponent
    # changes; their keys carry both sides' form index and stats, so a
    # form change or scenario reset (which only set the live caches to
    # None) swaps a stored entry back in instead of rebuilding it.
    _init_store:      dict = field(init=False, repr=False)
    _store_opp: "BattlePokemon | None" = field(init=False, repr=False)

    # turnsToLive memo for the damage-cache entry currently held: when this
    # mon is the DEFENDER of _calc_turns_to_live, every kernel input other
    # than (attacker hp, attacker shields, own energy, own cooldown) is a
    # constant of that entry (own fast damage and frozen-order charged
    # arrays at these stages, both fast moves, CMP), so results are kept
    # per entry and dropped with it. None (no memo) when either side has a
    # form change: every form change and reset drops the entry, so such a
    # memo would almost never be read back.
    _ttl_memo: "dict | None" = field(init=False, repr=False)

    # pvpoke_dp INIT cache (vs current opponent, frozen at stage (0,0)).
    # PvPoke runs resetMoves() once at battle start (Battle.js:112) with both
    # mons at stat stage 0; that call FREEZES the activeChargedMoves ordering,
    # bestChargedMove, each move's raw .dpe, and the farm-down selection
    # constants for the whole battle (only .damage is later refreshed per use).
    # We mirror that: the ordering/dpe/best-idx quantities are computed ONCE
    # here from stage-(0,0) damages and reused across every stat stage, while
    # _dp_cache still rebuilds the per-stage damage tables fresh. Keyed on the
    # held opponent reference only (shields/stat-stage independent); reset to
    # None on form change, exactly like _dp_cache. See _ensure_dp_init_cache.
    _dp_init_cache: "dict | None" = field(init=False, repr=False)

    # Form change state (None for Pokemon without form changes)
    _form_change:          "FormChangeConfig | None" = field(init=False, repr=False)
    # Index into _form_change.forms of the CURRENT form (0 = starting form).
    # Was a `_form_is_alt` bool until the Cramorant port (3 forms); the
    # property below keeps the boolean view for 2-form call sites/tests.
    _form_idx:             int = field(init=False, repr=False)
    _form_disguise_active: bool = field(init=False, repr=False)
    # Extra-charged registry (PvPoke's extraChargedMovePool): auto-fired
    # moves never in the selectable moveset, keyed by moveId -- today only
    # Cramorant's Gulp Missiles. None for everyone else.
    _extra_charged:        "dict | None" = field(init=False, repr=False)
    # PoGoDives-strat flag: set by simulate() at battle start from the
    # policies passed for THIS side (re-derived every simulate call, so
    # policy tiers cannot leak across battles or reused objects).
    _pogodives:            bool = field(init=False, repr=False)
    # Start scenario (my shields, opp shields) recorded by simulate()
    # at battle start; the _POGODIVES_SHEET row key. Re-derived every
    # simulate call alongside _pogodives.
    _start_shields:        "tuple | None" = field(init=False, repr=False)
    # PoGoDives-strat UNIVERSAL-rules switch (rule U1,
    # _strat_threat_override): set by simulate() at battle start when THIS
    # side's charged policy carries the pogodives marker, in every start
    # scenario. Separate from _pogodives, which is the Cramorant sheet's
    # flag and keeps its 2v0/2v1 start exemptions.
    _strat_universal:      bool = field(init=False, repr=False)

    def __post_init__(self):
        self.hp                = self.max_hp
        self.energy            = min(ENERGY_CAP, max(0, self.initial_energy))
        self.cooldown          = 0
        self._fm_since_charge  = 0
        self._queued_fasts     = []
        self.atk_stage         = self.initial_atk_stage
        self.def_stage         = self.initial_def_stage
        if self.raw_atk is None:
            self.raw_atk = (self.atk / SHADOW_ATK_BONUS if self.shadow
                            else self.atk)
        self._buff_apply_meters = {}
        # Damage cache starts invalid (opp id -1 never matches any real id).
        self._dmg_cache_opp       = None
        self._dmg_cache_atk_stage = 0
        self._dmg_cache_def_stage = 0
        self._cached_fast_dmg     = 0
        self._cached_charged_dmgs = []
        self._cached_charged_dmgs_np = None
        self._cm_energy_np           = None
        # Identity-keyed lookup so charged_move_damage(move, ...) can find
        # its precomputed entry even when the policy passes a sorted copy
        # of self.charged_moves (same dict objects, different order).
        self._cm_id_to_idx = {id(cm): i for i, cm in enumerate(self.charged_moves)}
        # Mega Level, resolved from the species' gamemaster tags. Done HERE
        # rather than in from_pokemon() so that the direct-construction call
        # sites (scripts/battle.py, the sweep workers, tests) cannot silently
        # produce a mega that deals un-boosted damage -- a wrong number that
        # looks entirely plausible. None for every non-mega, which makes
        # mega_multiplier() an exact 1.0 no-op.
        if self.mega_level is None:
            self.mega_level = _mega_level(self.species)
        self._refresh_mega_mults()
        self._dp_cache = None
        self._dp_init_cache = None
        self._dmg_stage_store = {}
        self._dp_stage_store = {}
        self._init_store = {}
        self._store_opp = None
        self._ttl_memo = None
        # Form change state
        self._form_change = None
        self._form_idx = 0
        self._form_disguise_active = False
        self._extra_charged = None
        self._pogodives = False
        self._start_shields = None
        self._strat_universal = False

    @property
    def active_form_sid(self) -> "str | None":
        """PvPoke's ``activeFormId``: the current form's speciesId, or None.

        None for a mon with no form change attached. (The same expression is
        spelled inline at battle.py:579, :971 and :1758, which predate this
        property; they are candidates to route through it, but doing so is
        not part of the change that introduced it.)
        """
        fc = self._form_change
        return None if fc is None else fc.forms[self._form_idx].species_id

    @property
    def _form_is_alt(self) -> bool:
        """Boolean view of _form_idx (any non-starting form). Kept for the
        pre-Cramorant 2-form call sites and tests."""
        return self._form_idx != 0

    @property
    def cmp_atk(self) -> float:
        """Attack used for CMP / charge-move priority. Shadow's x1.2
        boosts damage but NOT priority (live-game behavior; PvPoke
        compares shadow-free stats.atk), so CMP reads the pre-shadow value.

        It is now CARRIED (``raw_atk``) rather than reconstructed. Until
        2026-09-20 this divided ``atk`` by ``SHADOW_ATK_BONUS``, and that
        round trip is not exact: ``fl(fl(x * 6/5) / (6/5))`` comes back one
        ULP low for Quagsire 0/15/14 (and any x like it), so a shadow mon
        that should TIE a plain one on CMP lost the tie -- and CMP decides
        who throws first, which is winner-affecting at those cells. The
        float fact itself is unchanged and still pinned by
        ``tests/test_worlds_tier0.py``; what changed is that it no longer
        reaches this comparison."""
        return self.raw_atk

    @classmethod
    def from_pokemon(cls, pokemon, fast_move: dict, charged_moves: list[dict],
                     shields: int = 2, initial_energy: int = 0,
                     league_cp: int | None = None) -> "BattlePokemon":
        """Build a BattlePokemon from a Pokemon dataclass + move dicts.

        Raises KeyError if the species is not in the gamemaster.
        """
        from .formchange import attach_form_change
        from .pokemon import get_pokemon_entry
        # Cached speciesName index, not a linear scan of gm['pokemon']: this
        # runs once per BattlePokemon, i.e. once or twice per battle, and a
        # sweep builds millions of them. (DRY review 2026-08-05 entry 13 / L11.
        # The scan raised StopIteration on an unknown species; the accessor
        # raises KeyError, which is what every other species lookup raises.)
        mon = get_pokemon_entry(pokemon.species)
        types = parse_types(mon)
        bp = cls(
            species        = pokemon.species,
            types          = types,
            atk            = pokemon.atk,
            raw_atk        = pokemon.raw_atk,
            shadow         = pokemon.shadow,
            def_           = pokemon.def_,
            max_hp         = pokemon.hp,
            fast_move      = fast_move,
            charged_moves  = charged_moves,
            shields        = shields,
            initial_energy = initial_energy,
        )
        # Set up form change if applicable
        if league_cp is None:
            league_cp = 1500  # default to GL
        attach_form_change(
            bp, mon, pokemon.atk_iv, pokemon.def_iv, pokemon.sta_iv,
            pokemon.level, league_cp, pokemon.shadow,
        )
        return bp

    def reset_for_battle(self, shields: int,
                         opponent: "BattlePokemon | None" = None) -> None:
        """Reset mutable battle state so this object can be reused for
        another simulate() call, keeping the damage and DP setup caches
        warm (their keys cover opponent identity and stat stages, so
        entries stay valid as long as base stats and moves are unchanged).

        Used by the sweep/slayer workers to share one BattlePokemon pair
        across the shield-scenario axis instead of reconstructing (and
        re-deriving every damage table) once per scenario.

        For form-changing Pokemon the base form is restored first, which
        changes this object's stats/moves -- that staleness reaches the
        OPPONENT's caches too, so `opponent` is required in that case
        (mirrors apply_form_change's both-sides invalidation).
        """
        if self._form_change is not None:
            if self._form_idx != 0:
                if opponent is None:
                    raise ValueError(
                        "reset_for_battle on a form-changed Pokemon needs "
                        "the opponent for cache invalidation")
                from .formchange import apply_form_change
                apply_form_change(self, opponent, 0)   # swap back to base form
            else:
                # Ended the fight already back in the base form (e.g. Blade
                # -> Shield -> Blade). No swap, so apply_form_change's
                # invalidation did not run here -- but the frozen
                # move-selection cache (_dp_init_cache) and the per-stage
                # DP tables were RECOMPUTED mid-fight at the form changes
                # (PvPoke's changeForm -> resetMoves), at those stat stages
                # and under clause 4's stamp, and would otherwise govern
                # the next battle from its first turn. A fresh pair starts
                # with none of that. Invalidate exactly what a form change
                # invalidates (formchange.apply_form_change). Found
                # 2026-09-12: 1v2-then-1v1 vs Azumarill replayed 382 for
                # a fresh 528 (tests/test_battle.py aegislash-blade-azumarill).
                self._dmg_cache_opp = None
                self._dp_cache = None
                self._dp_init_cache = None
                if opponent is not None:
                    opponent._dmg_cache_opp = None
                    opponent._dp_cache = None
            self._form_disguise_active = (self._form_change.effect == 'protect')
            # The alt form's move dicts may also carry the per-battle
            # damage memo cleared below -- clear both forms' lists.
            for form in self._form_change.forms:
                for cm in form.charged_moves:
                    cm.pop('_cached_damage', None)
                    _restore_shuffle_stamp(cm)
        # Per-battle damage memo on the move dicts (set by
        # _optimize_move_timing, read by the bandaid[866] gate) -- must not
        # leak into the next battle. Likewise priority-shuffle clause 4's
        # Aegislash-Shield stamp (see _restore_shuffle_stamp).
        for cm in self.charged_moves:
            cm.pop('_cached_damage', None)
            _restore_shuffle_stamp(cm)
        self.hp = self.max_hp
        self.energy = min(ENERGY_CAP, max(0, self.initial_energy))
        self.shields = shields
        self.cooldown = 0
        self._fm_since_charge = 0
        self._queued_fasts = []
        self.atk_stage = self.initial_atk_stage
        self.def_stage = self.initial_def_stage
        self._buff_apply_meters = {}

    @property
    def current_form_trigger(self) -> str | None:
        """Return the trigger for changing FROM the current form, or None."""
        if self._form_change is None:
            return None
        return self._form_change.forms[self._form_idx].trigger

    def change_form(self, opponent: "BattlePokemon",
                    target_idx: "int | None" = None) -> None:
        """Apply the form change to this BattlePokemon. target_idx=None is
        the 2-form toggle; multi-form species pass the resolved target."""
        from .formchange import apply_form_change
        apply_form_change(self, opponent, target_idx)

    def _refresh_mega_mults(self) -> None:
        """Recompute the per-move Mega Bonus factors.

        Must be re-run whenever ``fast_move``/``charged_moves`` are rebound
        (form change, move swap), since the factor is a property of the move
        dict. Fast moves are included for completeness only -- no
        ``isMegaMove`` move is a fast move today, so this is always 1.0 there.
        """
        lvl = self.mega_level
        self._fm_mega_mult = mega_multiplier(self.fast_move, lvl)
        self._cm_mega_mults = [mega_multiplier(cm, lvl)
                               for cm in self.charged_moves]

    def _charged_atk_base(self) -> float:
        """Pre-stage attack for this mon's CHARGED-move damage (fast moves
        always use ``self.atk``). The ONE source for all three charged-damage
        builders (_ensure_dmg_cache, _ensure_dp_init_cache, the buff-delta
        stage rows in _ensure_dp_cache) so they cannot drift.

        When the CURRENT form's trigger is 'activate_charged' (only
        aegislash_shield in the gamemaster), every charged throw changes form
        BEFORE damage resolves (simulate()'s trigger site), so the throw
        always lands with the target form's attack. Estimate it that way
        too: PvPoke DamageCalculator.js:43-50 (battle path;
        damageByStats:82-85 is the same rule, generic on the trigger). Before
        2026-09-27 we priced Shield-form charged moves with the Shield atk
        (~half), so the farm gate, the DP plan and bandaid[918] passed up
        guaranteed KOs (the six Aegislash x Azumarill oracle cells).

        STAGE (deliberate deviation): callers multiply this by the CURRENT
        atk-stage multiplier. PvPoke substitutes the raw Blade atk with NO
        stage, although its own throw (changeForm keeps statBuffs) does
        apply it -- so after an opponent's atk debuff (Rock Tomb, Icy
        Wind, ...) PvPoke over-estimates. Ours equals the damage our
        resolver will deal. The choice is NOT invisible: it decides 15 of
        1080 sampled GL cells (4 winner flips, mixed direction) and the
        cradily_vs_aegislash_blade oracle xfails (DEVELOPER_NOTES "Form
        change gotchas").

        Cache keys need no change: the value depends only on the form index,
        and every form change (apply_form_change, reset_for_battle)
        invalidates these caches.
        """
        fc = self._form_change
        if fc is not None:
            fd = fc.forms[self._form_idx]
            if fd.trigger == 'activate_charged':
                return fc.forms[fd.target_idx].atk
        return self.atk

    def _reset_stores(self, defender: "BattlePokemon") -> None:
        """Drop the stored damage / DP / init caches and hold them for
        `defender` from now on."""
        self._dmg_stage_store = {}
        self._dp_stage_store = {}
        self._init_store = {}
        self._store_opp = defender

    def _ensure_dmg_cache(self, defender: "BattlePokemon") -> None:
        """Populate _cached_fast_dmg and _cached_charged_dmgs vs `defender`
        at the current stat stages, if not already valid."""
        if (self._dmg_cache_opp is defender
                and self._dmg_cache_atk_stage == self.atk_stage
                and self._dmg_cache_def_stage == defender.def_stage):
            return
        # Everything the entry depends on: both stat stages, both sides'
        # form (the form index fixes moves/types/charged-atk base; atk and
        # def_ are keyed by value too) and, via ent[0], the init cache
        # whose frozen order the TTL arrays use.
        key = (self.atk_stage, defender.def_stage, self._form_idx,
               defender._form_idx, self.atk, defender.def_)
        if self._store_opp is defender:
            ent = self._dmg_stage_store.get(key)
            if ent is not None and ent[0] is self._dp_init_cache:
                (_, self._cached_fast_dmg, self._cached_charged_dmgs,
                 self._cached_charged_dmgs_np, self._cm_energy_np,
                 self._ttl_memo) = ent
                self._dmg_cache_opp = defender
                self._dmg_cache_atk_stage = self.atk_stage
                self._dmg_cache_def_stage = defender.def_stage
                return
        else:
            self._reset_stores(defender)
        _stage_mult = _stat_stage_mult(self.atk_stage)
        atk_eff = self.atk * _stage_mult
        cm_atk_eff = self._charged_atk_base() * _stage_mult
        def_eff = defender.def_ * _stat_stage_mult(defender.def_stage)
        my_types  = self.types
        opp_types = defender.types
        fm = self.fast_move
        self._cached_fast_dmg = calc_damage(
            fm['power'], atk_eff, def_eff,
            fm['type'], my_types, opp_types, self._fm_mega_mult,
        )
        self._cached_charged_dmgs = [
            calc_damage(cm['power'], cm_atk_eff, def_eff,
                        cm['type'], my_types, opp_types, mm)
            for cm, mm in zip(self.charged_moves, self._cm_mega_mults)
        ]
        if _CALC_TTL_JIT is not None:
            # Prebuilt buffers for the turnsToLive JIT. Energies are
            # re-derived here (not __post_init__) so form changes -- which
            # swap the move dicts and invalidate this cache -- are covered.
            # TTL-kernel views, in PvPoke's activeChargedMoves order: the
            # energy sort PLUS the priority shuffle, FROZEN at this mon's
            # last resetMoves (Pokemon.js:752-833) -- i.e. our frozen
            # _dp_init_cache order vs this opponent. The turnsToLive DP
            # pushes one state per affordable charged move and BREAKS on the
            # first fast-move KO it pops, so the iteration order decides
            # which states it ever sees: Drapion listed Crunch(45)/Aqua
            # Tail(35) read TTL 3 here and 6 in PvPoke until 2026-10-24
            # (plain ascending energy fixed that; Ariados [Lunge 45, Foul
            # Play 40] -- rotated by the selfBuffing clause -- showed the
            # shuffle matters too). Read the frozen order only if it already
            # exists for this opponent: building it HERE would run the
            # priority shuffle (which stamps move dicts) from reset_for_battle's
            # own damage-cache call, ahead of its stamp restore. Until it
            # exists (simulate() builds it at battle start, before any TTL
            # call) fall back to the energy sort; _ensure_dp_init_cache
            # invalidates this cache when it builds, so the arrays are
            # rebuilt in the frozen order on the next call.
            _init = self._dp_init_cache
            if _init is not None and _init['opp'] is defender:
                _order = _init['order']
            else:
                _order = sorted(range(len(self.charged_moves)),
                                key=lambda i: self.charged_moves[i]['energy'])
            self._cached_charged_dmgs_np = _np.asarray(
                [self._cached_charged_dmgs[i] for i in _order], dtype=_np.int64)
            self._cm_energy_np = _np.asarray(
                [self.charged_moves[i]['energy'] for i in _order],
                dtype=_np.int64)
        self._dmg_cache_opp       = defender
        self._dmg_cache_atk_stage = self.atk_stage
        self._dmg_cache_def_stage = defender.def_stage
        self._ttl_memo = ({} if self._form_change is None
                          and defender._form_change is None else None)
        self._dmg_stage_store[key] = (
            self._dp_init_cache, self._cached_fast_dmg,
            self._cached_charged_dmgs, self._cached_charged_dmgs_np,
            self._cm_energy_np, self._ttl_memo)

    def _ensure_dp_init_cache(self, defender: "BattlePokemon") -> dict:
        """Return the FROZEN move-selection quantities vs `defender`.

        PvPoke's resetMoves() runs at battle start (Battle.js:112, both mons at
        stat stage 0) and AGAIN inside changeForm() for the pokemon that just
        changed form (Pokemon.js changeForm -> resetMoves, at that moment's
        stat stage). Each call FREEZES, until the next resetMoves for that
        pokemon:
          * the activeChargedMoves ordering (energy sort + priority shuffle,
            Pokemon.js:711-787, using the current-stage move.damage), including
            the Registeel/Zap-Cannon dict mutation on FOCUS_BLAST;
          * each active move's raw ``move.dpe = move.damage / move.energy``
            (Pokemon.js:792/796 -- overwrites initializeMove's buff-adjusted
            dpe with the RAW value, never recomputed until the next resetMoves);
          * bestChargedMove (selectBestChargedMove, Pokemon.js:841-872);
          * the farm-down constants derived from those (minimumCycleThreshold,
            the self-debuff farm swap; ActionLogic.js:370-393).
        Only ``move.damage`` is refreshed per use in between -- ordering and
        .dpe stay frozen. We mirror that: these values are computed once (keyed
        on the held opponent reference), captured at the stat stages prevailing
        at computation time, and reused across every later stat stage. The
        first computation lands at battle start (stage 0 both sides); a SELF
        form change resets THIS cache (see formchange.apply_form_change) so it
        recomputes at the post-form-change stat stage -- exactly PvPoke's
        changeForm->resetMoves. Crucially, the OPPONENT'S frozen selection is
        NOT reset when this pokemon changes form (PvPoke re-runs resetMoves for
        the form-changer only), so the opponent keeps evaluating against the
        pre-change ordering/dpe; only its FRESH per-stage damage tables refresh.

        Before 2026-07-03 we recomputed all of these per stat stage from
        current-stage damage, which crossed PvPoke's init-tuned 0.3/1.5
        thresholds for non-strategic reasons (the NB-1 bounding sweep,
        docs/reviews/2026-07-03_nb1_bounding_sweep.md).

        The per-stage damage tables the near-KO DP actually runs on stay fresh
        -- see _ensure_dp_cache. Only ordering/.dpe/selection are frozen here.
        """
        init = self._dp_init_cache
        if init is not None and init['opp'] is defender:
            return init
        # Form changers rebuild this at every form change and scenario
        # reset; serve a stored build when every input matches. The key is
        # the build-time stat stages, both sides' form (index + stats) and
        # the move dicts' shuffle-stamp state (clause 4 stamps them, and
        # an init built from stamped dicts differs). Only a form changer's
        # init is ever rebuilt against the same opponent.
        key = None
        if self._form_change is not None:
            if self._store_opp is not defender:
                self._reset_stores(defender)
            key = (self.atk_stage, defender.def_stage, self._form_idx,
                   defender._form_idx, self.atk, defender.def_,
                   _shuffle_stamp_state(self.charged_moves))
            init = self._init_store.get(key)
            if init is not None:
                # Replay the build's one side effect on the move dicts
                # (clause 4's stamp); builds with clause 3's are not stored.
                if (len(init['cms']) > 1
                        and self.active_form_sid == 'aegislash_shield'):
                    _stamp_aegislash_shield(init['cms'])
                self._dp_init_cache = init
                self._dmg_cache_opp = None
                return init
        idx_map = self._cm_id_to_idx

        # Damages at the CURRENT stat stages -- matching PvPoke's resetMoves,
        # which runs at battle start (both mons stage 0 -> this is (0,0)) and
        # again at each self form change (that moment's stat stage).
        my_types  = self.types
        opp_types = defender.types
        atk_init = self._charged_atk_base() * _stat_stage_mult(self.atk_stage)
        def_init = defender.def_ * _stat_stage_mult(defender.def_stage)
        dmg_init = [calc_damage(cm['power'], atk_init, def_init,
                                cm['type'], my_types, opp_types, mm)
                    for cm, mm in zip(self.charged_moves,
                                      self._cm_mega_mults)]  # original charged order

        # PvPoke's activeChargedMoves is sorted by energy (cheapest first),
        # then reordered by the priority-shuffle (Pokemon.js lines 711-787)
        # using the init-stage damage.
        cms = sorted(self.charged_moves, key=lambda m: m['energy'])
        # fastestChargedMove is snapshotted BEFORE the shuffle
        # (Pokemon.js:750), so it is NOT the post-shuffle slot 0 -- measured
        # against real PvPoke it differs on 42/111 three-move orderings. Take
        # it here, off the energy-sorted list, while that is still true.
        # Tie-break: PvPoke's sort is stable and the list is built in user
        # slot order, so the first minimum in USER order wins -- which is
        # what Python's min() returns (same rule as the Mimikyu path below).
        _fastest_cm = cms[0] if cms else None
        if len(cms) > 1:
            _priority_shuffle(cms, dmg_init, idx_map,
                              self.active_form_sid)

        order = [idx_map[id(m)] for m in cms]
        # Post-shuffle position of the pre-shuffle fastest move, so the
        # per-position energy/dpe lists below can be indexed by it.
        fastest_pos = next((_p for _p, _m in enumerate(cms)
                            if _m is _fastest_cm), 0)
        n = len(cms)
        cm_energy_l   = [m['energy'] for m in cms]
        cm_self_debuf = [1 if m.get('selfDebuffing', False) else 0
                         for m in cms]
        cm_self_buff  = [1 if m.get('selfBuffing', False) else 0
                         for m in cms]
        cm_debuf_delta = [_cm_debuf_delta(m) for m in cms]
        cm_buff_delta  = [_cm_buff_delta(m) for m in cms]
        # Eligible for the DP's stack-two expansions (ActionLogic.js:668/764):
        # selfDebuffing AND buffs[0] < 0 AND 2*energy <= 100. Read buffs
        # directly (not selfAttackDebuffing) so the Aegislash shield stamp
        # ([0,0] buffs) disqualifies exactly as it does in PvPoke.
        cm_stack_ok = [1 if (m.get('selfDebuffing', False)
                             and (m.get('buffs') or [0, 0])[0] < 0
                             and 2 * m['energy'] <= 100) else 0
                       for m in cms]
        # FROZEN raw dpe (Pokemon.js:796 move.damage/energy at init stage).
        root_init = [dmg_init[order[i]] for i in range(n)]
        cm_dpe = [root_init[i] / cm_energy_l[i] for i in range(n)]

        if cms:
            # PvPoke's bestChargedMove selection (Pokemon.js lines 841-872)
            # on the init-frozen dpe.
            best_idx = 0
            for _i in range(n):
                _m = cms[_i]
                _dpe_diff = cm_dpe[_i] - cm_dpe[best_idx]
                if ((_dpe_diff > 0.03 and _m.get('moveId') != 'SUPER_POWER')
                        or _dpe_diff > 0.3):
                    if (not cms[best_idx].get('selfBuffing', False)
                            or _dpe_diff > 0.3):
                        best_idx = _i
                if (abs(cm_dpe[_i] - cm_dpe[best_idx]) < 0.03
                        and cms[best_idx].get('buffs')
                        and _m.get('buffs')
                        and float(_m.get('buffApplyChance', 0) or 0) > float(cms[best_idx].get('buffApplyChance', 0) or 0)
                        and not _m.get('selfDebuffing', False)):
                    best_idx = _i
                if _m.get('moveId') == 'OBSTRUCT':
                    best_idx = _i
            if (cms[0].get('moveId') == 'OBSTRUCT'
                    and cm_energy_l[0] - cm_energy_l[best_idx] <= 5
                    and cm_dpe[best_idx] > 0
                    and cm_dpe[0] / cm_dpe[best_idx] > 0.2):
                best_idx = 0

            # The farm-down threshold + self-debuff swap (ActionLogic.js
            # lines 370-393) -- pure functions of the frozen dpe/best_idx.
            # ActionLogic.js:395 compares bestChargedMove against
            # poke.fastestChargedMove -- the PRE-shuffle cheapest -- not
            # against activeChargedMoves[0]. Those coincide only when the
            # shuffle left the cheapest move in slot 0.
            min_cycle_thr = 2.0
            if (n > 1
                    and cm_self_debuf[best_idx]
                    and cm_energy_l[best_idx] > cm_energy_l[fastest_pos]
                    and cm_dpe[fastest_pos] > 0
                    and cm_dpe[best_idx] / cm_dpe[fastest_pos] < 2.0):
                min_cycle_thr = 1.1

            # Swap selfDebuffing best to a non-debuffing alt whose DPE is
            # within 2x (PvPoke lines 387-393). Last qualifying alt wins;
            # the ratio is re-evaluated against the updated selection,
            # mirroring PvPoke's loop.
            farm_swap_idx = best_idx
            if cm_self_debuf[farm_swap_idx]:
                for _i in range(n):
                    if (not cm_self_debuf[_i]
                            and cm_dpe[_i] > 0
                            and cm_dpe[farm_swap_idx] / cm_dpe[_i] < 2.0):
                        farm_swap_idx = _i
        else:                            # no charged moves (unsupported,
            best_idx = 0                 # but don't crash at build time)
            min_cycle_thr = 2.0
            farm_swap_idx = 0

        init = {
            'opp':            defender,
            'cms':            cms,
            'order':          order,
            'cm_energy':      cm_energy_l,
            'cm_self_debuf':  cm_self_debuf,
            'cm_self_buff':   cm_self_buff,
            'cm_debuf_delta': cm_debuf_delta,
            'cm_buff_delta':  cm_buff_delta,
            'cm_stack_ok':    cm_stack_ok,
            'cm_dpe':         cm_dpe,
            'best_idx':       best_idx,
            'min_cycle_thr':  min_cycle_thr,
            'farm_swap_idx':  farm_swap_idx,
            # pvpoke_dp's early wait (see there): the cheapest move's energy,
            # and whether this side's DP calls are free of memo side effects
            # that matter -- no form change (which rebuilds this cache
            # lazily) and no self-debuffing move (whose bandaid[866] reads
            # the `_cached_damage` memo that OMT / would_shield refresh).
            'min_cm_energy':  min(cm_energy_l) if cms else 0,
            'quiet_wait_ok':  (self._form_change is None
                               and not any(cm_self_debuf)),
            # simulate()'s shared opening (see _opening_shareable): no form
            # change can fire before a charged move. Every trigger here
            # needs one; 'hp' (fast damage) and 'battle_start' do not.
            'opening_wait_ok': (self._form_change is None
                                or all(fd.trigger in _OPENING_FC_TRIGGERS
                                       for fd in self._form_change.forms)),
            # The early wait past the opening for a side whose form changes
            # only on a charged move: no self-debuffing move in this form
            # (so no skipped memo write is ever read), and the wait holds
            # only while this cache is built (a form change resets it).
            'form_wait_ok':   not any(cm_self_debuf),
            'sd_cms':         tuple(m for m, sd in zip(cms, cm_self_debuf)
                                    if sd),
        }
        self._dp_init_cache = init
        # Clause 3 (FOCUS_BLAST + ZAP_CANNON) rewrites a move dict from the
        # damages; that side effect is not replayed, so such builds are not
        # stored.
        if key is not None and not (
                any(m.get('moveId') == 'FOCUS_BLAST' for m in cms)
                and any(m.get('moveId') == 'ZAP_CANNON' for m in cms)):
            self._init_store[key] = init
        # The TTL kernel's defender-side arrays are laid out in this frozen
        # order (_ensure_dmg_cache); force their rebuild now that it exists.
        self._dmg_cache_opp = None
        return init

    def _ensure_dp_cache(self, defender: "BattlePokemon") -> dict:
        """Return the pvpoke_dp setup cache vs `defender` at the current
        stat stages, rebuilding it if the key no longer matches.

        The ordering, per-move raw ``cm_dpe``, ``best_idx`` and the farm-down
        selection constants are FROZEN at stage (0,0) by _ensure_dp_init_cache
        (PvPoke's resetMoves timing); this method only rebuilds the FRESH,
        per-stat-stage quantities on top of them:

          cm_dmgs_root       charged damage per slot at the current stages
          cm_dmgs_by_stage   9 rows (atk stage -4..+4) of charged damage
          fast_dmg_by_stage  9 entries of fast-move damage
          fast_root          fast-move damage at the current stages
          best_cycle_dmg     fast_root*ceil(E[best]/gain)+dmg[best] (fresh
                             damage, frozen best_idx -- ActionLogic.js:367-368
                             computes bestChargedDamage/fastDamage fresh too)

        plus the frozen fields copied through from the init cache (order, cms,
        cm_dpe, cm_energy, cm_self_debuf, cm_self_buff, cm_debuf_delta,
        cm_buff_delta, best_idx, min_cycle_thr, farm_swap_idx) and the own
        fast-move scalars.  ``cm_dpe`` here is the frozen raw dpe; the one
        site that must read a FRESH dpe (the don't-bait dpeRatio carve-out) is
        documented in pvpoke_dp and recomputes it inline.

        Same staleness caveats as the damage cache: keyed on the held
        defender reference plus both stat stages, explicitly invalidated
        on form change.
        """
        dp = self._dp_cache
        if (dp is not None and dp['opp'] is defender
                and dp['atk_stage'] == self.atk_stage
                and dp['def_stage'] == defender.def_stage):
            return dp
        if self._store_opp is not defender:
            self._reset_stores(defender)
        # Keyed like the damage store; ent[0] pins the init cache the entry
        # copied its frozen fields from (built first, since a form change
        # or reset leaves it None and it may be served from _init_store).
        init = self._ensure_dp_init_cache(defender)
        key = (self.atk_stage, defender.def_stage, self._form_idx,
               defender._form_idx, self.atk, defender.def_)
        ent = self._dp_stage_store.get(key)
        if ent is not None and ent[0] is init:
            self._dp_cache = ent[1]
            return ent[1]
        self._ensure_dmg_cache(defender)
        cm_dmgs_root = self._cached_charged_dmgs

        cms            = init['cms']
        order          = init['order']
        cm_energy_l    = init['cm_energy']
        cm_self_debuf  = init['cm_self_debuf']
        cm_self_buff   = init['cm_self_buff']
        cm_debuf_delta = init['cm_debuf_delta']
        cm_buff_delta  = init['cm_buff_delta']
        cm_stack_ok    = init['cm_stack_ok']
        cm_dpe         = init['cm_dpe']
        best_idx       = init['best_idx']
        min_cycle_thr  = init['min_cycle_thr']
        farm_swap_idx  = init['farm_swap_idx']

        # Per-atk-stage damage tables for the near-KO DP -- FRESH per stage.
        # atk_stage runs over [-4, +4]; index as stage + 4 → [0..8].
        # Each entry recomputes damage from raw power/atk/def via
        # calc_damage (floor semantics) rather than multiplicatively
        # scaling the root-stage damage -- keeps KO thresholds exact at
        # the 1-HP margin.
        #
        # The row at the CURRENT atk stage is identical to the damage
        # cache populated above (same calc_damage inputs), so it is
        # reused rather than recomputed. And when no charged move
        # carries a chance-1 atk-stage delta (cm_buff_delta all zero --
        # the common case), the DP's plan exploration can never leave
        # the current stage: the cache key pins this entry to one
        # atk_stage, and only buff deltas move the stage row index
        # mid-plan. The other 8 rows are then unreachable, so they are
        # filled with references to the root row instead of
        # 8 x (n_cms + 1) calc_damage calls -- this rebuild was ~97% of
        # all damage computations in the 2026-06-10 profile.
        root_row  = [cm_dmgs_root[oi] for oi in order]
        fast_root = self._cached_fast_dmg
        root_off  = self.atk_stage + 4
        if not any(cm_buff_delta):
            cm_dmgs_by_stage  = [root_row] * 9
            fast_dmg_by_stage = [fast_root] * 9
        else:
            # Some moves move the plan's atk stage. Stages strictly above
            # root are reachable only via a positive delta, below root
            # only via a negative one -- fill unreachable rows with the
            # root row (never indexed) and compute the rest.
            has_pos = any(d > 0 for d in cm_buff_delta)
            has_neg = any(d < 0 for d in cm_buff_delta)
            def_eff_val = defender.def_ * _stat_stage_mult(defender.def_stage)
            atk_base = self.atk
            cm_atk_base = self._charged_atk_base()
            atk_types = self.types
            def_types = defender.types
            fm_power = self.fast_move['power']
            fm_type  = self.fast_move['type']
            # Mega Bonus in the SHUFFLED order `cms` runs in -- _cm_mega_mults
            # is indexed by the original charged order, so route through the
            # identity map like every other per-move quantity here.
            cms_mega = [self._cm_mega_mults[self._cm_id_to_idx[id(cm)]]
                        for cm in cms]
            cm_dmgs_by_stage = []
            fast_dmg_by_stage = []
            for _s_off in range(9):         # stage -4 .. +4
                if (_s_off == root_off
                        or (_s_off > root_off and not has_pos)
                        or (_s_off < root_off and not has_neg)):
                    cm_dmgs_by_stage.append(root_row)
                    fast_dmg_by_stage.append(fast_root)
                    continue
                _s = _s_off - 4
                _atk_eff = atk_base * _stat_stage_mult(_s)
                _cm_atk_eff = cm_atk_base * _stat_stage_mult(_s)
                cm_dmgs_by_stage.append([
                    calc_damage(cm['power'], _cm_atk_eff, def_eff_val,
                                cm['type'], atk_types, def_types, mm)
                    for cm, mm in zip(cms, cms_mega)
                ])
                fast_dmg_by_stage.append(
                    calc_damage(fm_power, _atk_eff, def_eff_val,
                                fm_type, atk_types, def_types,
                                self._fm_mega_mult)
                )

        # bestCycleDamage (ActionLogic.js:367-368): FRESH bestChargedDamage +
        # FRESH fastDamage, on the FROZEN best_idx / bestChargedMove.energy.
        if cms:
            fast_energy = self.fast_move.get('energyGain', 5)
            fm_to_charge = math.ceil(cm_energy_l[best_idx] / fast_energy)
            best_cycle_dmg = fast_root * fm_to_charge + root_row[best_idx]
        else:
            best_cycle_dmg = 0

        dp = {
            'opp':       defender,
            'atk_stage': self.atk_stage,
            'def_stage': defender.def_stage,
            'order':          order,
            'cms':            cms,
            'cm_dmgs_root':   root_row,
            'cm_dpe':         cm_dpe,
            'cm_energy':      cm_energy_l,
            'cm_self_debuf':  cm_self_debuf,
            'cm_self_buff':   cm_self_buff,
            'cm_debuf_delta': cm_debuf_delta,
            'cm_buff_delta':  cm_buff_delta,
            'cm_stack_ok':    cm_stack_ok,
            'cm_dmgs_by_stage':  cm_dmgs_by_stage,
            'fast_dmg_by_stage': fast_dmg_by_stage,
            'fast_root':      fast_root,
            'fast_turns':     self.fast_move.get('_turns', 1),
            'fast_energy':    self.fast_move.get('energyGain', 5),
            'atk_fast_cd':    self.fast_move.get('cooldown', 500),
            'best_idx':       best_idx,
            'best_cycle_dmg': best_cycle_dmg,
            'min_cycle_thr':  min_cycle_thr,
            'farm_swap_idx':  farm_swap_idx,
        }
        if _NEAR_KO_DP_JIT is not None:
            dp['cm_meta_np']        = _np.asarray(
                (dp['cm_energy'], dp['cm_self_debuf'], dp['cm_debuf_delta'],
                 dp['cm_buff_delta'], dp['cm_stack_ok']),
                dtype=_np.int64).reshape(5, len(cms))
            dp['cm_dmgs_stage_np']  = _np.asarray(cm_dmgs_by_stage, dtype=_np.float64)
            dp['fast_dmg_stage_np'] = _np.asarray(fast_dmg_by_stage, dtype=_np.int64)
        self._dp_cache = dp
        self._dp_stage_store[key] = (init, dp)
        return dp

    def fast_move_damage(self, defender: "BattlePokemon") -> int:
        if (self._dmg_cache_opp is not defender
                or self._dmg_cache_atk_stage != self.atk_stage
                or self._dmg_cache_def_stage != defender.def_stage):
            self._ensure_dmg_cache(defender)
        return self._cached_fast_dmg

    def charged_move_damage(self, move: dict, defender: "BattlePokemon") -> int:
        if (self._dmg_cache_opp is not defender
                or self._dmg_cache_atk_stage != self.atk_stage
                or self._dmg_cache_def_stage != defender.def_stage):
            self._ensure_dmg_cache(defender)
        return self._cached_charged_dmgs[self._cm_id_to_idx[id(move)]]


# ---------------------------------------------------------------------------
# BattleResult
# ---------------------------------------------------------------------------

class ChargedEvent(NamedTuple):
    """One charged move in a logged battle (BattleResult.charged_events).

    turn      -- the turn counter of the timeline line ("T{turn}: ...").
    actor     -- player index (0 = p0, 1 = p1) of the side throwing it;
                 the display timeline names only the species, so this is
                 what makes a mirror attributable.
    move_id   -- the gamemaster moveId (an auto-fired Gulp Missile too).
    shielded  -- the defender spent a shield on it (always False when
                 cancelled).
    cancelled -- None when the move resolved; else log_cancel's reason
                 tag ('cmp_ko', 'attacker_ko', 'no_energy', 'defender_ko')
                 for a move decided this turn that never resolved.
    """
    turn: int
    actor: int
    move_id: str
    shielded: bool
    cancelled: "str | None"


@dataclass
class BattleResult:
    winner:       "int | None"  # 0, 1, or None for tie / time-out
    turns:        int
    hp_remaining: list[int]     # [p0_hp, p1_hp] at battle end
    max_hp:       list[int]     # [p0_max_hp, p1_max_hp]
    energy_remaining: list[int]
    shields_remaining: list[int]
    timeline:     list[str] = field(default_factory=list)  # human-readable log
    # Structured twin of the timeline's charged-move lines (" uses " and
    # " CANCELLED ("), in the same order; filled only when log=True.
    charged_events: list[ChargedEvent] = field(default_factory=list)

    def pvpoke_score(self, player: int) -> float:
        """
        Compute PvPoke's battle rating for `player` (0 or 1).

        score = 500 * (damage_dealt / opponent_max_hp)
              + 500 * (hp_remaining / own_max_hp)

        >500 means this player won, <500 means they lost.
        """
        opp = 1 - player
        # Match PvPoke's Math.floor formula exactly. (Both sims clamp HP at
        # 0 in the battle loop -- Battle.js:1349 and our simulate() -- so the
        # max(0, ...) below is defensive; an earlier comment claiming
        # "overkill counts" was wrong.)
        return math.floor(
            500 * (self.max_hp[opp] - self.hp_remaining[opp]) / self.max_hp[opp]
            + 500 * max(0, self.hp_remaining[player]) / self.max_hp[player]
        )


# ---------------------------------------------------------------------------
# Buff/debuff application
# ---------------------------------------------------------------------------

def _apply_move_buffs(
    attacker: "BattlePokemon",
    defender: "BattlePokemon",
    move: dict,
) -> None:
    """
    Apply stat stage changes from a charged move.

    Fires even when the move is shielded (shieldBuffModifier defaults to 0 in
    PvPoke, meaning no suppression).

    Chance buffs (buffApplyChance < 1) use PvPoke's deterministic meter,
    ported exactly (Battle.js:1389-1397 + Pokemon.js:686-706): a float
    accumulator INITIALIZED TO THE CHANCE ITSELF (0.0 for exactly-50%
    moves), incremented by the chance per activation, firing whenever it
    crosses a whole number -- and never reset. Python and JS share IEEE-754
    doubles, so the proc schedule matches PvPoke bit-exactly, float drift
    included (chance 0.1 procs on use 10, not 9, because ten accumulated
    0.1s are still < 1.0). The chance-shifted init makes the early procs
    land where intuition expects (0.3 → use 3) but the schedule is NOT
    periodic: 0.3 procs at uses 3, 6, 10, 13...; 0.2 at 4, 10, 14...
    """
    buffs = move.get('buffs')
    if not buffs:
        return
    chance_str = move.get('buffApplyChance', '0')
    chance     = float(chance_str) if chance_str else 0.0
    if chance <= 0:
        return

    if chance >= 1:
        fire = True   # guaranteed buffs always apply (Battle.js buffRoll += 1)
    else:
        move_id = move.get('moveId', '')
        meter = attacker._buff_apply_meters.get(move_id)
        if meter is None:
            meter = 0.0 if chance == 0.5 else chance   # Pokemon.js:696-700
        start = math.floor(meter)
        meter += chance
        attacker._buff_apply_meters[move_id] = meter
        fire = math.floor(meter) > start

    if fire:
        target = move.get('buffTarget', 'opponent')
        # buffTarget 'both' carries separate per-target arrays (Battle.js:
        # 1406-1442 selects buffsSelf for the attacker and buffsOpponent for
        # the defender; the generic 'buffs' equals buffsSelf for OBSTRUCT,
        # the only such move, but must not reach the defender).
        if target in ('self', 'both'):
            sb = move.get('buffsSelf', buffs) if target == 'both' else buffs
            attacker.atk_stage = max(-4, min(4, attacker.atk_stage + sb[0]))
            attacker.def_stage = max(-4, min(4, attacker.def_stage + sb[1]))
        if target in ('opponent', 'both'):
            ob = move.get('buffsOpponent', buffs) if target == 'both' else buffs
            defender.atk_stage = max(-4, min(4, defender.atk_stage + ob[0]))
            defender.def_stage = max(-4, min(4, defender.def_stage + ob[1]))


# ---------------------------------------------------------------------------
# Core simulation
# ---------------------------------------------------------------------------
#
# TURN MODEL: mechanics='new' (the 2026-06-23 in-game PvP turn system;
# live 2026-06-23, spec at pokemongo.com/news/pvp-updates2026). The default
# since 2026-09-09.
#
#   Cross-checked against PvPoke master, which implements this system since
#   2026-09-09: scripts/audit_oracle_harness.py --mechanics new matches it
#   on every oracle cell except the documented divergences on its MATCHUPS
#   entries. Before that merge the 'new' branch was coded from the published
#   spec alone and checked only by our spec-derived unit tests
#   (tests/test_new_turn_mechanics.py).
#
# The spec lists five changes. Mapping to this engine:
#
#   1. DAMAGE + ENERGY resolve at the END of each turn. Implemented: in
#      'new' mode the fast-landing step snapshots damage/energy against the
#      start-of-step state and applies all results together, so a higher-CMP
#      fast move can no longer pre-empt (KO) a same-turn fast move.
#   2. (corollary of 1) one-turn fast attacks on the same turn TIE -- both
#      resolve. Implemented via the simultaneous-apply in change 1 (the
#      legacy CMP sort that let the higher-attack side land first is skipped).
#   5. CHARGED attacks resolve BEFORE fast-attack damage, in the SAME turn,
#      buffs/debuffs included. Implemented: in 'new' mode charged actions are
#      resolved at step 2.5, ahead of the step-3 fast landings.
#
#      CORRECTED 2026-09-03. This previously deferred the charged move to the
#      TOP OF THE NEXT TURN, reading the spec's "charged begins at the start
#      of the next turn" literally. The live game does not work that way: its
#      order of operations is swaps > charged (incl. buffs/debuffs) > fast, a
#      priority ordering WITHIN a turn. See
#      docs/validations/2026-09-03_new_turn_system_ground_truth.md. PvPoke
#      made and then reverted the same mistake (041d8c722 -> 442a4afe8).
#
#   3. SWAPS resolve before damage, and 4. swap costs (quick=1 turn,
#      forced=0, charged-end=0) are NOT MODELED. Our 1v1 core never switches
#      (simulate() takes exactly two BattlePokemon and the loop has no
#      incoming-Pokemon path), so changes 3 and 4 are unreachable here. They
#      are documented, not faked -- see DEVELOPER_NOTES. They would only
#      matter for the out-of-scope team-sim TODO.
#
# Decision-layer caveat: the AI policies (pvpoke_dp, _optimize_move_timing,
# turnsToLive) encode LEGACY timing assumptions and are NOT re-optimized for
# the new model -- only the resolution step changes. Re-deriving an optimal
# AI for a turn system PvPoke has not shipped would be invention.
#
# PRIME-DIRECTIVE NOTE: every 'new'-mode behavior is guarded by an explicit
# `if mechanics == 'new':` branch (or a _new_-prefixed helper called only
# from such a branch). The legacy path is the unguarded existing code and is
# byte-for-byte unchanged; the default mechanics='new' keeps every
# current caller (oracle harness, tests, CLI, dives) on it.

_ALLOW_LEGACY_ENV = 'GOPVPSIM_ALLOW_LEGACY_MECHANICS'


def _legacy_mechanics_allowed() -> bool:
    """True iff the caller opted in to the retired legacy turn system."""
    return os.environ.get(_ALLOW_LEGACY_ENV) == '1'


def _is_plain_dp(policy) -> bool:
    """pvpoke_dp, pogodives_dp or strat_u1_dp itself, or a functools.partial
    of one fixing bait_shields.

    pogodives_dp only delegates to pvpoke_dp; its rules ride the side's
    `_pogodives` flag, read only by _cram_dive_gate_dpe (behind an
    affordable gulp move) and _cram_tank_mult (a shield decision, or
    would_shield's pure return value). So a decision with no affordable
    charged move returns None, with the same memo writes, under either
    policy, and the opening, the early wait and quiet stretches hold.
    Rule U1 (the `_strat_universal` switch, run by simulate() after the
    policy) throws only an affordable charged move and writes only the
    damage caches, so every decision those paths skip (energy below the
    side's cheapest charged move) is a fast move under U1 too. strat_u1_dp
    is pvpoke_dp plus U1 alone (its side's `_pogodives` stays False), so
    the same holds for it."""
    if policy is pvpoke_dp or policy is pogodives_dp or policy is strat_u1_dp:
        return True
    return (getattr(policy, 'func', None) in (pvpoke_dp, pogodives_dp,
                                              strat_u1_dp)
            and not policy.args
            and set(policy.keywords) <= {'bait_shields'})


# Form-change triggers that only a charged move can fire (None: a terminal
# form). A side whose every form has one of these keeps its form, stages and
# init cache until the first charged move.
_OPENING_FC_TRIGGERS = frozenset({None, 'activate_charged', 'activate_shield',
                                  'charged_move', 'charged_move_damage'})


def _opening_shareable(p0, p1, policies, log, mechanics,
                       flag='opening_wait_ok') -> bool:
    """Whether simulate() may share the opening across shield scenarios:
    the opening is shield-independent exactly when every decision before a charged move is affordable is
    pvpoke_dp's early wait and nothing logs. Before a charged move no form
    or stage changes, so pvpoke_dp returns None on every path and its only
    lasting writes, the `_cached_damage` memos, equal the ones simulate()
    stamps at battle start: the calls can be skipped. `flag` names the
    init-cache condition; 'quiet_wait_ok' is the early wait's own condition
    for skipping calls past the opening."""
    if log or mechanics != 'new':
        return False
    if not (_is_plain_dp(policies[0][0]) and _is_plain_dp(policies[1][0])):
        return False
    i0, i1 = p0._dp_init_cache, p1._dp_init_cache
    return (i0 is not None and i1 is not None
            and i0['opp'] is p1 and i1['opp'] is p0
            and i0[flag] and i1[flag])


def _sd_memos_fresh(p0, p1) -> bool:
    """Whether every self-debuffing charged move of either side (init
    caches built against each other) already holds its damage at the
    current stat stages in its `_cached_damage` memo. The skipped calls of
    pvpoke_dp's early wait write only these memos (would_shield, OMT), each
    with that same value, and bandaid[866] reads only a self-debuffing
    move's memo: when this holds, skipping them leaves every memo a later
    decision reads as it would have been."""
    for me, opp in ((p0, p1), (p1, p0)):
        for cm in me._dp_init_cache['sd_cms']:
            if cm.get('_cached_damage') != me.charged_move_damage(cm, opp):
                return False
    return True


def _form_wait_below(p0, p1) -> tuple:
    """The early wait's energy thresholds past the opening for a pair with a
    self-debuffing move or a form change that only a charged move fires:
    each side's cheapest charged move, read from the CURRENT init caches
    when both are built against each other and allow it; else (-1, -1), no
    wait. A form change resets the changer's cache, so the wait stays off
    until its next pvpoke_dp call rebuilds it for the new form."""
    i0 = p0._dp_init_cache
    i1 = p1._dp_init_cache
    if (i0 is not None and i1 is not None
            and i0['opp'] is p1 and i1['opp'] is p0):
        m0 = i0['min_cm_energy']
        m1 = i1['min_cm_energy']
        if i0['form_wait_ok'] and i1['form_wait_ok']:
            return (m0, m1)
        # A self-debuffing move in a current form: the wait still holds at
        # a turn where every such move's memo is already fresh
        # (_sd_memos_fresh), as for pairs with no form change.
        if (p0.energy < m0 or p1.energy < m1) and _sd_memos_fresh(p0, p1):
            return (m0, m1)
    return (-1, -1)


def _opening_key(p0, p1) -> tuple:
    """The battle-start state a recorded opening is valid for: hp, energy
    and form state of both sides (no form change happens in an opening, so
    the recorded end state keeps this form)."""
    return (p0.hp, p0.energy, p0._form_idx, p0._form_disguise_active,
            p1.hp, p1.energy, p1._form_idx, p1._form_disguise_active)


def _record_opening(rec, p0, p1, start, turn, done) -> None:
    rec['pair'] = (p0, p1)
    rec['start'] = start
    rec['turn'] = turn
    rec['done'] = done
    rec['state'] = tuple(
        (p.hp, p.energy, p.cooldown, tuple(p._queued_fasts),
         p._fm_since_charge) for p in (p0, p1))


def _quiet_side(p, opp, turn, below):
    """One side's part of a quiet stretch starting after `turn`: the turn
    its stretch must stop (its energy reaches `below` or `opp` faints), the
    fast move's turns k, its damage and its energy gain; or None unless the
    side is idle (cooldown 0, nothing queued), which is how every stretch
    starts after the opening or a charged move (the per-turn body handles
    any other state).

    From idle, the side queues its fast move every k turns from turn + 1,
    and the j-th one lands at turn + j*k (a 1-turn fast lands as it is
    queued). Energy and damage per landing are constant (no stage or form
    change).
    """
    if p.cooldown or p._queued_fasts:
        return None
    fm = p.fast_move
    k = fm['_turns']
    d = p.fast_move_damage(opp)
    g = fm['energyGain']
    m = -(-opp.hp // d) if d > 0 else MAX_TURNS
    if g > 0:
        m_e = -(-(below - p.energy) // g)
        if m_e < m:
            m = m_e
    return turn + k * m, k, d, g


def _quiet_apply(p, opp, turn, end, side) -> None:
    """Advance an idle `p` from `turn` to the end of turn `end` of a quiet
    stretch: the state the per-turn quiet body leaves there."""
    _stop, k, d, g = side
    last_queued = turn + 1 + k * ((end - turn - 1) // k)
    p.cooldown = k - (end - last_queued)
    if last_queued + k - 1 > end:
        p._queued_fasts.append((last_queued, p.fast_move))
    n = (end - turn) // k
    if n:
        p.energy = min(ENERGY_CAP, p.energy + n * g)
        opp.hp = max(0, opp.hp - n * d)
        p._fm_since_charge += n


def _opening_result(p0, p1, turn) -> "BattleResult":
    """The result of a battle that ended inside a shared opening, with this
    scenario's (untouched) shields."""
    if p0.hp > 0 and p1.hp <= 0:
        winner = 0
    elif p1.hp > 0 and p0.hp <= 0:
        winner = 1
    else:
        winner = None
    return BattleResult(
        winner            = winner,
        turns             = turn,
        hp_remaining      = [p0.hp, p1.hp],
        max_hp            = [p0.max_hp, p1.max_hp],
        energy_remaining  = [p0.energy, p1.energy],
        shields_remaining = [p0.shields, p1.shields],
        timeline          = [],
    )


def simulate(
    p0: BattlePokemon,
    p1: BattlePokemon,
    *,
    shield_policy_0: ShieldPolicy   = pvpoke_simulate_shield,
    shield_policy_1: ShieldPolicy   = pvpoke_simulate_shield,
    charged_policy_0: ChargedMovePolicy = bait_with_cheapest,
    charged_policy_1: ChargedMovePolicy = bait_with_cheapest,
    log: bool = False,
    debug: bool = False,
    trace_shields: bool = False,
    trace_dp: bool = False,
    mechanics: str = 'new',
    opening: "dict | None" = None,
) -> BattleResult:
    """
    Run a 1v1 battle between p0 and p1 and return the result.

    p0 and p1 are mutated in place -- reset them before reuse.

    mechanics selects the turn-resolution model:

      'new' (DEFAULT) -- the turn system the live game runs (charged
        moves resolve the same turn, ahead of fast landings). PvPoke
        master implements it as of 2026-09-09 and the oracle harness
        checks against it. See the _new_* helpers and the in-loop
        ``mechanics == 'new'`` branches, and the module docstring for the
        spec mapping and the changes (swaps) deliberately NOT modeled in
        1v1.

      'legacy' -- the pre-2026-06-23 turn system. The game no longer runs
        it, so it is kept only to replay port-fidelity history. It RAISES
        unless the caller opts in with the environment variable
        GOPVPSIM_ALLOW_LEGACY_MECHANICS=1 (an env var, not a module flag,
        so multiprocessing workers inherit the opt-in).

    debug=True also enables policy decision logging (OMT fires, DP choices).
    Policy log lines are interleaved into BattleResult.timeline at the turn
    they occur; they are indented with two leading spaces for easy filtering.
    Implies log=True.

    trace_shields=True logs every shield policy call with inputs and results.
    trace_dp=True logs DP queue plan and bandaid decisions.
    Both imply log=True and debug=True.

    opening: share the shield-independent opening across the shield
    scenarios of ONE (p0, p1) pair. Pass the same dict, empty at first, to
    every scenario's call (each after reset_for_battle): the first call
    records the state at the top of the first turn where either side can
    afford its cheapest charged move (or the finished battle, if a KO comes
    first), and later calls start from that state instead of turn 0. Until
    then every decision is pvpoke_dp's early wait, which reads no shields,
    so the skipped turns are the same operations on the same state and the
    result is identical. Honoured only under that gate (see
    _opening_shareable); otherwise ignored, and the battle runs from turn 0.
    """
    global _policy_debug, _policy_log, _shield_trace, _dp_trace

    if mechanics not in ('legacy', 'new'):
        raise ValueError(f"mechanics must be 'legacy' or 'new', got {mechanics!r}")
    if mechanics == 'legacy' and not _legacy_mechanics_allowed():
        raise ValueError(
            "mechanics='legacy' models a turn system the game no longer runs. "
            "Use 'new' (the default). To deliberately replay legacy history, "
            f"set {_ALLOW_LEGACY_ENV}=1.")

    if trace_shields or trace_dp:
        debug = True
    if debug:
        log = True
    _policy_debug  = debug
    _shield_trace  = trace_shields
    _dp_trace      = trace_dp
    _policy_log    = []

    pokemon   = [p0, p1]
    policies  = [
        (charged_policy_0, shield_policy_0),
        (charged_policy_1, shield_policy_1),
    ]
    # PoGoDives overlay: mark each side per ITS OWN policies, before any
    # decision runs -- the opponent's very first DP call may model this
    # side's shielding via would_shield, so first-decision marking would
    # race. Assigned (not or-ed) every call: reusing a BattlePokemon
    # under plain policies clears the flag.
    #
    # START-SCENARIO SHEET (strict-bar campaign 2026-08-25/26,
    # generalizing the round-7 2-0 exemption): each side's start
    # scenario (its shields, opponent's shields) selects its rule row
    # from _POGODIVES_SHEET; a None row means plain PvPoke from that
    # start. Start-scenario, not live-state: the live-state version
    # cannibalizes even-start fights through transient shield leads
    # (-117..-160 wins, round 7). Recorded here at battle start,
    # before any shield is consumed.
    for _i, (_cp, _sp) in enumerate(policies):
        _start = (pokemon[_i].shields, pokemon[1 - _i].shields)
        pokemon[_i]._start_shields = _start
        pokemon[_i]._pogodives = (
            (_has_pogodives_marker(_cp) or _has_pogodives_marker(_sp))
            # Sheet row for this start, mirror exemption (_sheet_active).
            and _sheet_active(pokemon[_i], pokemon[1 - _i]))
        # Universal strat rules (U1): every start, charged policy only;
        # strat_u1_dp turns on U1 without the sheet.
        pokemon[_i]._strat_universal = (_has_pogodives_marker(_cp)
                                        or _has_strat_u1_marker(_cp))
    timeline  = []
    charged_events = []
    turn      = 0

    # Pre-compute fast move durations (turns = cooldown_ms / 500)
    for p in pokemon:
        p.fast_move['_turns'] = p.fast_move.get('cooldown', 500) // 500

    # Battle.js:245-247 (Battle.start): a `battle_start` form change fires
    # right after reset(), BEFORE anything else reads the mon -- usePriority
    # (Battle.js:262) compares the NEW form's attack and the resetMoves
    # damage memos below are stamped against it. Minior: the stored Core
    # enters as Meteor. Only from the starting form: reset_for_battle has
    # already restored form 0, and a fresh BattlePokemon starts there.
    # (PvPoke fires this in simulate mode only; emulate/sandbox mode would
    # start in Core -- irrelevant here, simulate() IS simulate mode.)
    #
    # The loop below is PvPoke's Battle.start loop in its ORDER: for each
    # seat, reset() -- which runs resetMoves() -> initializeMove() against
    # the opponent AS IT STANDS at that moment -- and THEN that seat's
    # battle_start form change. So the two seats freeze against different
    # opponent forms: with Minior in seat 1, seat 0 freezes its move
    # ordering / raw dpe / bestChargedMove / move.damage memos against
    # CORE (Minior has not changed yet), while with Minior in seat 0 the
    # opponent freezes against METEOR. Ariados vs Minior (Core 2026-10-24):
    # Lunge/Foul Play dpe 1.0/1.4 vs Core keeps PvPoke's order [Foul Play,
    # Lunge] (the 0.3 selfBuffing-promotion gap is exceeded) where the same
    # pair vs Meteor reads 0.58/0.80 and rotates. Freezing lazily at the
    # first DP call (after both form changes) got seat 0 wrong.
    #
    # Battle.js:93-113 -> Pokemon.reset -> resetMoves -> initializeMove
    # (Pokemon.js:880-889): every charged move carries a damage number vs
    # the opponent from battle start, at the starting stat stages. The
    # post-DP bandaid[866] reads this memo (`move.damage / opponent.hp`),
    # so without it a DP call that runs before any refresh point skipped
    # the bandaid where PvPoke fired it. Refreshed later exactly where
    # PvPoke refreshes: _optimize_move_timing (both sides), would_shield,
    # and apply_form_change (the form-changer's new moves).
    for _i in (0, 1):
        _me, _opp = pokemon[_i], pokemon[1 - _i]
        _me._ensure_dp_init_cache(_opp)
        for _cm in _me.charged_moves:
            _cm['_cached_damage'] = _me.charged_move_damage(_cm, _opp)
        if _me._form_idx == 0 and _me.current_form_trigger == 'battle_start':
            # apply_form_change resets _me's own frozen selection and
            # re-stamps _me's memos (changeForm -> resetMoves), not _opp's.
            _me.change_form(_opp, _me._form_change.forms[0].target_idx)
            if log:
                timeline.append(f"T{turn:>3}: {_me.species} changed form "
                                f"(battle start)")

    # Priority: higher effective attack breaks ties on charged moves.
    # Cramorant mirror: PvPoke 78c64048a Battle.js:253-259 forces priority
    # ON even with equal attack (speciesId is form-invariant), so the
    # CMP-loser's Dive/Surf is cancelled when it dies to the winner's
    # charged move -- while its Gulp Missile (ignoresFaint) still fires.
    # With equal cmp_atk our sort below is stable (p0 first), matching
    # PvPoke's pokemon-index action order.
    use_priority = (p0.cmp_atk != p1.cmp_atk) or (
        _base_species_id(p0) == 'cramorant'
        and _base_species_id(p1) == 'cramorant')

    # Shared opening (see the docstring): resume from a recorded snapshot,
    # or arm the recorder for this call.
    _rec = None
    if opening is not None and _opening_shareable(p0, p1, policies, log,
                                                  mechanics):
        if opening:
            if (opening['pair'][0] is p0 and opening['pair'][1] is p1
                    and opening['start'] == _opening_key(p0, p1)):
                turn = opening['turn']
                for p, st in zip(pokemon, opening['state']):
                    (p.hp, p.energy, p.cooldown, _qf,
                     p._fm_since_charge) = st
                    p._queued_fasts = list(_qf)
                if opening['done']:
                    return _opening_result(p0, p1, turn)
        else:
            _rec = opening
            _rec_start = _opening_key(p0, p1)
            _rec_m0 = p0._dp_init_cache['min_cm_energy']
            _rec_m1 = p1._dp_init_cache['min_cm_energy']

    def log_event(msg: str):
        # Call sites must gate on `if log:` themselves -- the f-string
        # argument is evaluated before the call, and at millions of sims
        # the discarded formatting is measurable. The check here is a
        # backstop only.
        if log:
            timeline.append(f"T{turn:>3}: {msg}")

    def log_cancel(attacker, move, reason: str):
        # A charged move that was DECIDED this turn but never resolved.
        #
        # Display-only, but load-bearing for scripts/pvpoke_sandbox.py: a
        # cancelled decision used to leave no trace at all, so
        # timeline_to_actions emitted no action for that turn and PvPoke's
        # sandbox substituted a phantom naturally-due fast move -- a
        # replay link for a slightly different fight (resolved 2026-08-27;
        # see TODO "KO-EDGE").  PvPoke cancels the same action for the same
        # reasons (Battle.js:462-490), so scripting it replays faithfully.
        #
        # WORDING IS PARSED.  It deliberately contains neither " uses " nor
        # the U+2192 arrow nor "dmg", because every existing timeline
        # consumer keys on one of those (pvpoke_sandbox._CHARGED_RE,
        # joint_iv_breakpoints' "uses <move>" / "<move> <arrow>" counts,
        # test_battle._extract_battle_log, test_cramorant's missile
        # assertions).  Keep it that way, and keep the reason tags in sync
        # with pvpoke_sandbox._CANCEL_RE / _CANCEL_REPLAYABLE.
        if log:
            name = move.get('name', move['moveId'])
            timeline.append(f"T{turn:>3}: {attacker.species} {name} "
                            f"CANCELLED ({reason})")
            charged_events.append(ChargedEvent(
                turn, 0 if attacker is p0 else 1, move['moveId'], False,
                reason))

    def _resolve_charged(charged_actions):
        # Resolve a list of (actor_index, move_dict) charged moves in CMP
        # order. Extracted verbatim from the former inline step 4 so that
        # BOTH the legacy step-4 call site AND the mechanics=='new' step-2.5
        # call share one implementation.
        if use_priority and len(charged_actions) == 2:
            charged_actions.sort(key=lambda ia: pokemon[ia[0]].cmp_atk, reverse=True)

        charged_ko = set()  # track Pokemon KO'd by charged moves this turn

        # Index-driven loop (PvPoke 78c64048a Battle.js:435-441 actionIndex
        # rewrite): a Gulp Missile triggered by an action is INSERTED at the
        # current position so it resolves immediately after the triggering
        # action and before every remaining action this turn -- and before
        # the floating-fast block, which runs after this function returns.
        # For every non-Cramorant battle nothing is ever inserted and this
        # iterates exactly like the plain for-loop it replaced.
        _ai = 0
        while _ai < len(charged_actions):
            actor_idx, move = charged_actions[_ai]
            _ai += 1
            attacker = pokemon[actor_idx]
            defender = pokemon[1 - actor_idx]

            # PvPoke Battle.js line 464-467: cancel if KO'd by a
            # higher-priority charged move (CMP). An ignoresFaint move
            # (Gulp Missile) fires from the grave (Battle.js:478).
            if (use_priority and attacker.hp <= 0 and actor_idx in charged_ko
                    and 'ignoresFaint' not in move.get('tags', ())):
                if log:
                    log_cancel(attacker, move, 'cmp_ko')
                continue

            # PvPoke Battle.js lines 471-490: cancel a charged move when the
            # attacker was killed by the opponent's fast move this turn, UNLESS
            # the opponent is also throwing a charged move this turn (the
            # opponentChargedMoveThisTurn exception -- simultaneous charged moves
            # are allowed even if one side was killed by a fast move).
            if attacker.hp <= 0:
                opponent_also_charged = any(ai == 1 - actor_idx
                                            for ai, _ in charged_actions)
                if not opponent_also_charged:
                    if log:
                        log_cancel(attacker, move, 'attacker_ko')
                    continue

            if attacker.energy < move['energy']:
                if log:
                    log_cancel(attacker, move, 'no_energy')
                continue   # raced to this -- no longer affordable

            if defender.hp <= 0 and not _is_instant(move):
                # Defender already fainted from a fast move this turn.
                # A Gulp Missile still fires at the corpse (PvPoke has no
                # dead-defender guard on charged moves at all; the corner
                # needs an exact-cmp_atk-tie dead-throw trigger and is
                # score-neutral, but the log line keeps oracle parity).
                if log:
                    log_cancel(attacker, move, 'defender_ko')
                continue

            attacker.energy -= move['energy']

            # Form change: activate_charged (Aegislash Shield -> Blade)
            # Fires BEFORE damage so charged move uses new form's attack.
            _trigger = attacker.current_form_trigger
            if _trigger == 'activate_charged':
                _fd = attacker._form_change.forms[attacker._form_idx]
                if _fd.matches_move(move['moveId']):
                    attacker.change_form(defender)
                    if log:
                        log_event(f"{attacker.species} changed form")

            _instant = _is_instant(move)
            if _instant:
                # Gulp Missile can't be shielded: PvPoke Battle.js:1136
                # canShield = shields > 0 && !instant. The policy is never
                # consulted (it would also KeyError on a move outside
                # charged_moves).
                use_shield = False
            else:
                _, shield_pol = policies[1 - actor_idx]
                use_shield    = shield_pol(attacker, defender, move, mechanics=mechanics)

            used_shield = use_shield and defender.shields > 0
            if used_shield:
                dmg = 1
                defender.shields -= 1

                # Form change: activate_shield (Aegislash Blade -> Shield)
                if defender.current_form_trigger == 'activate_shield':
                    defender.change_form(attacker)
                    if log:
                        log_event(f"{defender.species} changed form (shielded)")

                if log:
                    log_event(f"{attacker.species} uses {move.get('name', move['moveId'])} → SHIELDED (1 dmg)")
            else:
                if move.get('damageMethod') == 'percentMaxHP':
                    # Gulp Missile: flat 1 + power% of the TARGET's max HP,
                    # unaffected by stats, types, STAB, shadow, or stages.
                    # PvPoke DamageCalculator.js percentMaxHP branch:
                    # floor((power/100) * defender.stats.hp) + 1, where
                    # stats.hp is max HP (changeForm never rewrites it).
                    dmg = int((move['power'] / 100) * defender.max_hp) + 1
                else:
                    dmg = attacker.charged_move_damage(move, defender)

                # Form change: charged_move_damage / Mimikyu disguise.
                # An instant move (Gulp Missile) does NOT break the disguise
                # and deals its full damage through it (Battle.js:1335
                # gained `&& ! move.hasTag("instant")` in 78c64048a).
                if (not _instant
                        and defender._form_disguise_active
                        and defender.current_form_trigger == 'charged_move_damage'
                        and defender._form_change is not None
                        and defender._form_change.effect == 'protect'):
                    dmg = 1
                    defender._form_disguise_active = False
                    defender.change_form(attacker)
                    if log:
                        log_event(f"{attacker.species} uses {move.get('name', move['moveId'])} → {dmg} dmg")
                        log_event(f"{defender.species} disguise busted (1 dmg)")
                elif log:
                    log_event(f"{attacker.species} uses {move.get('name', move['moveId'])} → {dmg} dmg")

            if log:
                charged_events.append(ChargedEvent(
                    turn, actor_idx, move['moveId'], used_shield, None))

            defender.hp = max(0, defender.hp - dmg)
            if defender.hp <= 0:
                charged_ko.add(1 - actor_idx)

            # Apply stat stage buffs/debuffs (fires even when shielded)
            _apply_move_buffs(attacker, defender, move)

            # Form change: charged_move, post-attack (Morpeko toggle;
            # Cramorant prey pick after Dive/Surf and revert after Gulp
            # Missile). PvPoke Battle.js:1607-1638.
            _trigger = attacker.current_form_trigger
            if _trigger == 'charged_move':
                _fd = attacker._form_change.forms[attacker._form_idx]
                if _fd.matches_move(move['moveId']):
                    _tgt = _fd.target_idx
                    if _tgt is None:
                        # 'variable' -- Cramorant prey pick by CURRENT HP
                        # fraction, STRICTLY > 50% of max HP -> Gulping
                        # (Arrokuda), else Gorging (Pikachu). Battle.js:
                        # 1611-1623; forms order pinned by the builder.
                        _tgt = (1 if attacker.hp / attacker.max_hp > 0.5
                                else 2)
                    if _tgt != attacker._form_idx:
                        attacker.change_form(defender, _tgt)
                        if log:
                            log_event(f"{attacker.species} changed form")

            # Cramorant Gulp Missile trigger (PvPoke Battle.js:1643-1678):
            # a prey-holding Cramorant hit by an UNSHIELDED, non-instant
            # charged attack spits its prey back as an instant charged
            # action, inserted here so it resolves before any remaining
            # action this turn. The prey form's own exit move_id IS the
            # missile to fire; the !instant gate stops missile-triggers-
            # missile in the mirror. No HP gate -- it fires even when the
            # triggering move KO'd Cramorant (ignoresFaint handles the
            # from-the-grave resolution above).
            if (not _instant and not used_shield and _holding_prey(defender)):
                _prey_fd = defender._form_change.forms[defender._form_idx]
                _missile = defender._extra_charged[_prey_fd.move_id]
                charged_actions.insert(_ai, (1 - actor_idx, _missile))

            # Form change: hp threshold (Minior Meteor -> Core), the LAST
            # step of PvPoke's useMove (Battle.js:1644), after buffs, the
            # attacker's post-attack change, and the missile insertion --
            # so an inserted missile is resolved against the new form.
            if _any_fc and _apply_hp_form_trigger(defender, attacker) and log:
                log_event(f"{defender.species} changed form (hp)")

    # Per-battle constants hoisted out of the turn loop. _form_change is
    # attached at construction (formchange.attach_form_change) and never
    # changes during a battle, so with no form change on either side every
    # _apply_hp_form_trigger call is a no-op returning False.
    _new = mechanics == 'new'
    _any_fc = p0._form_change is not None or p1._form_change is not None
    _charged_pols = (charged_policy_0, charged_policy_1)
    # Sides that run rule U1 after their policy's fast-move decision: on
    # the strat, or watched by the tier probe on the PvPoke tier (_strat_u1;
    # the probe is set around a whole simulate() call).
    _u1 = tuple(p._strat_universal or (_TIER_PROBE is not None
                                       and _tier_watches(_TIER_PROBE, p))
                for p in pokemon)
    # pvpoke_dp's early wait, hoisted: when _opening_shareable holds (plain
    # pvpoke_dp on both seats, both init caches built against each other with
    # quiet_wait_ok, no log -- the early wait's own conditions) neither init
    # cache changes mid-battle (no form change), so a side below its cheapest
    # charged move's energy gets None without the call; -1 (never below)
    # leaves every call in place. Otherwise, under the opening's condition
    # (form changes no charged move fires, self-debuffing moves), it holds
    # until either side first reaches its cheapest charged move, and after
    # that at each turn where _form_wait_below allows it: both current init
    # caches built, and no self-debuffing move in a current form or every
    # such move's memo fresh (stages change only when a charged move lands,
    # so a quiet stretch keeps it); at any other turn every call is made.
    _open_wait = False
    _form_wait = False
    if _opening_shareable(p0, p1, policies, log, mechanics, 'quiet_wait_ok'):
        _wait_below = (p0._dp_init_cache['min_cm_energy'],
                       p1._dp_init_cache['min_cm_energy'])
    elif _opening_shareable(p0, p1, policies, log, mechanics):
        _wait_below = (p0._dp_init_cache['min_cm_energy'],
                       p1._dp_init_cache['min_cm_energy'])
        _open_wait = True
    else:
        _wait_below = (-1, -1)

    while turn < MAX_TURNS:
        if _rec is not None and (p0.energy >= _rec_m0
                                 or p1.energy >= _rec_m1):
            _record_opening(_rec, p0, p1, _rec_start, turn, False)
            _rec = None
        if _open_wait and (p0.energy >= _wait_below[0]
                           or p1.energy >= _wait_below[1]):
            _open_wait = False
            _form_wait = True
        if _form_wait:
            _wait_below = _form_wait_below(p0, p1)
        _wb = _wait_below
        if p0.energy < _wb[0] and p1.energy < _wb[1]:
            # Whole quiet stretch in one step: each side's landings are
            # periodic and their energy and damage constant, so jump to the
            # first turn either side reaches its cheapest charged move or
            # either faints (or MAX_TURNS) and apply each side's landings up
            # to it. Energy is capped and hp floored once instead of per
            # landing, which is the same since both only move one way.
            s0 = _quiet_side(p0, p1, turn, _wb[0])
            if s0 is not None:
                s1 = _quiet_side(p1, p0, turn, _wb[1])
                if s1 is not None:
                    end = min(s0[0], s1[0], MAX_TURNS)
                    _quiet_apply(p0, p1, turn, end, s0)
                    _quiet_apply(p1, p0, turn, end, s1)
                    turn = end
                    if p0.hp <= 0 or p1.hp <= 0:
                        break
                    continue
            # Quiet turn: both sides are below their cheapest charged move
            # under the hoisted early wait, so every decision is a fast move
            # and no charged move, form change or log line can happen. This
            # is the full turn below with those parts left out, in the same
            # order: decrement, landings of queued fasts, queue new fasts,
            # then apply all landings against the start-of-step damage.
            # Landings commute here (no form change, so nothing re-reads a
            # damage), so per-seat order suffices.
            turn += 1
            n0 = n1 = 0
            for i, p in enumerate(pokemon):
                if p.cooldown > 0:
                    p.cooldown -= 1
                n = 0
                qf = p._queued_fasts
                if qf:
                    keep = [e for e in qf if turn - e[0] < e[1]['_turns'] - 1]
                    n = len(qf) - len(keep)
                    if n:
                        p._queued_fasts = keep
                if p.cooldown == 0:
                    fm = p.fast_move
                    if fm['_turns'] == 1:
                        n += 1
                        p.cooldown = 1
                    else:
                        p._queued_fasts.append((turn, fm))
                        p.cooldown = fm['_turns']
                if i == 0:
                    n0 = n
                else:
                    n1 = n
            if p0.hp <= 0 or p1.hp <= 0:
                break
            if n0:
                d0 = p0.fast_move_damage(p1)
            if n1:
                d1 = p1.fast_move_damage(p0)
            for _ in range(n0):
                p0.energy = min(ENERGY_CAP, p0.energy + p0.fast_move['energyGain'])
                p1.hp = max(0, p1.hp - d0)
                p0._fm_since_charge += 1
            for _ in range(n1):
                p1.energy = min(ENERGY_CAP, p1.energy + p1.fast_move['energyGain'])
                p0.hp = max(0, p0.hp - d1)
                p1._fm_since_charge += 1
            if p0.hp <= 0 or p1.hp <= 0:
                break
            continue
        turn += 1

        # --- 1. Decrement cooldowns ---
        for p in pokemon:
            p.cooldown = max(0, p.cooldown - 1)

        # --- 2. Decide and queue actions ---
        # Mirrors PvPoke's cooldownsToSet mechanism: both pokemon see each
        # other's pre-queuing state at decision time. Implemented in three
        # phases:
        #
        # Phase A -- detect fast-move landings (but keep _queued_fasts set so
        #   the turnsToLive DP can see in-flight FMs during decisions).
        # Phase B -- collect decisions (no state mutation; each pokemon sees
        #   the other's cooldown/energy BEFORE any new queuing this turn).
        # Phase C -- apply decisions and clear landed-FM state.
        charged_actions = []   # list of (actor_index, move_dict)
        fast_landings   = []   # fast moves that land this turn
        _fired_fast     = []   # (pokemon index, queued entry) of FMs firing now
        _fast_queued_turn = {} # actor_index -> turn its landing FM was queued

        # Phase A: mark FMs that land this turn (added to fast_landings).
        # _queued_fasts is intentionally NOT cleared here; it stays set so
        # that Phase B decision-making can observe the in-flight state.
        for i, p in enumerate(pokemon):
            for entry in p._queued_fasts:
                queued_turn, qmove = entry
                duration = qmove['_turns']
                if (turn - queued_turn) >= duration - 1:
                    fast_landings.append((i, qmove))
                    _fired_fast.append((i, entry))
                    _fast_queued_turn[i] = queued_turn

        # Phase B: collect decisions; no state changes yet.
        # PvPoke's gate (Battle.js:732) is `poke.cooldown == 0`, nothing
        # about in-flight fast moves: a pokemon whose multi-turn FM fires in
        # Phase A still shows cooldown 1 here, so in normal flow it cannot
        # decide until the turn after the landing. The one way to decide
        # WITH a fast in flight is the Minior form-animation cooldown reset
        # (end of turn, below), which is exactly what PvPoke does there.
        _pending: list = []   # (i, 'charged'|'fast_1'|'fast_multi', data)
        for i, p in enumerate(pokemon):
            opponent = pokemon[1 - i]
            charged_pol = _charged_pols[i]

            if p.cooldown == 0:
                if p.energy < _wb[i]:
                    move_idx = None
                else:
                    move_idx = charged_pol(p, opponent, mechanics=mechanics)
                    if move_idx is None and _u1[i]:
                        move_idx = _strat_u1(p, opponent)
                if move_idx is not None:
                    _pending.append((i, 'charged', move_idx))
                else:
                    fm = p.fast_move
                    if log:
                        log_event(f"{p.species} uses {fm.get('name', fm['moveId'])}")
                    if fm['_turns'] == 1:
                        # PvPoke: requiredTimeToPass = 0 → fires same step.
                        _pending.append((i, 'fast_1', fm))
                    else:
                        _pending.append((i, 'fast_multi', fm))

        # Flush any policy-debug entries generated during Phase B.
        if _policy_debug and _policy_log:
            for entry in _policy_log:
                timeline.append(f"T{turn:>3}: {entry.lstrip()}")
            _policy_log.clear()

        # Phase C: apply decisions and clear fired-FM state.
        # Drop only the entries that fired in Phase A.
        for i, entry in _fired_fast:
            pokemon[i]._queued_fasts.remove(entry)

        for i, action_type, data in _pending:
            p = pokemon[i]
            if action_type == 'charged':
                # Both models queue it for THIS turn. They differ only in
                # where it resolves relative to fast damage: legacy resolves
                # charged at step 4 (after fast), 'new' at step 2.5 (before).
                charged_actions.append((i, p.charged_moves[data]))
            elif action_type == 'fast_1':
                fast_landings.append((i, data))
                _fast_queued_turn[i] = turn
                p.cooldown = 1   # blocks re-acting until next turn
            else:   # 'fast_multi'
                p._queued_fasts.append((turn, data))
                p.cooldown = data['_turns']

        # --- 2.5 (mechanics=='new' ONLY) Resolve charged moves FIRST ---
        # The live game's order of operations is
        #     swaps > charged attacks (including their buffs/debuffs) > fast
        # -- a priority ordering WITHIN a turn, not a deferral to the next one
        # (Caleb Peng's side-by-side breakdown of the two systems; see
        # docs/validations/2026-09-03_new_turn_system_ground_truth.md).
        #
        # This single reordering delivers two observable behaviours that the
        # old deferral model needed special cases for, and gets them for free:
        #
        #   * A charged move thrown on the turn its user would be KO'd by a
        #     fast attack still lands, because it resolves while the attacker
        #     is alive. If it KOs, the fast never lands (dead defender); if it
        #     does not, the attacker faints to the fast immediately after --
        #     exactly what the footage shows. No dead-attacker exception, and no
        #     "withhold the faint break" guard.
        #   * A charged move's buffs/debuffs are applied BEFORE the incoming
        #     fast attack is computed, so a self-defense-debuffing move makes
        #     you take MORE from the fast landing the same turn. Under legacy
        #     the fast damage was computed first.
        if _new:
            if charged_actions:
                _resolve_charged(charged_actions)
            if p0.hp <= 0 or p1.hp <= 0:
                break

        # --- 3. Resolve fast move landings ---
        # legacy: fast BEFORE charged. new: charged already went, at 2.5.
        if _new:
            # Spec changes 1+2: damage+energy resolve at the END of the turn,
            # so simultaneously-landing one-turn fast moves TIE -- neither can
            # pre-empt (KO) the other. We snapshot each landing's damage and
            # energy against the START-of-step state, then apply all results
            # together. No CMP sort (the legacy sort exists only to let the
            # higher-attack side land first, which the tie semantics remove).
            # A fast against a defender already fainted THIS turn (from the
            # step-2.5 charged) is still skipped -- a faint is a faint.
            #
            # Order = PvPoke's queue order (Battle.js:397-437): simulate-mode
            # fast actions carry no priority, so the stable sort leaves them
            # in push order -- earlier-queued first, same-turn pushes by
            # index. Under the tie semantics the order is invisible EXCEPT
            # when a landing flips the other side's form (Minior Meteor->Core
            # off a fast hit): PvPoke's useMove computes the later landing's
            # damage AFTER that flip, with the new form's attack. Fast damage
            # reads atk/def/stages, never hp or energy, so the flip is the
            # only thing a snapshot can go stale on; we re-read the damage of
            # the not-yet-applied landings when one fires. (2026-10-24: the
            # azumarill_vs_minior 1v1/2v1/2v2 and minior_mirror 2v2 oracle
            # cells were 5-23 points off until this; the Minior-as-p1 cells
            # matched because its own landing was already applied.)
            if len(fast_landings) > 1:
                fast_landings.sort(key=lambda ia: (_fast_queued_turn[ia[0]], ia[0]))
            _round_form_animation = False
            _fast_results = []   # (defender_idx, dmg, attacker_idx, energy)
            for actor_idx, move in fast_landings:
                attacker = pokemon[actor_idx]
                defender = pokemon[1 - actor_idx]
                if defender.hp <= 0:
                    continue   # fainted by charged in step 2.5
                dmg = attacker.fast_move_damage(defender)
                # Energy from the CURRENT form's fast move, not the queued dict
                # -- see the legacy floating-fast site below (FC-1). Differs
                # only after a mid-flight Aegislash Blade->Shield revert
                # (in step 2.5, before these step-3 landings).
                _fast_results.append((1 - actor_idx, dmg, actor_idx,
                                      attacker.fast_move['energyGain']))
            for k in range(len(_fast_results)):
                defender_idx, dmg, attacker_idx, energy_gain = _fast_results[k]
                attacker = pokemon[attacker_idx]
                defender = pokemon[defender_idx]
                attacker.energy = min(ENERGY_CAP, attacker.energy + energy_gain)
                defender.hp = max(0, defender.hp - dmg)
                # No `attacker.cooldown = 0` here (the legacy branch keeps
                # it): a landing fast always sits at cooldown 1, which the
                # next turn's decrement takes to 0 anyway -- and after the
                # form-animation reset the attacker may have queued a NEW
                # action this turn whose cooldown this would wipe.
                attacker._fm_since_charge += 1
                if log:
                    log_event(
                        f"{attacker.species} fast → {dmg} dmg, "
                        f"energy {attacker.energy}"
                    )
                # Form change: hp threshold -- PvPoke's useMove runs it for
                # fast damage too (Minior flips to Core off a fast hit).
                if _any_fc and _apply_hp_form_trigger(defender, attacker):
                    _round_form_animation = True
                    if log:
                        log_event(f"{defender.species} changed form (hp)")
                    for j in range(k + 1, len(_fast_results)):
                        d_idx, _, a_idx, eg = _fast_results[j]
                        _fast_results[j] = (
                            d_idx, pokemon[a_idx].fast_move_damage(pokemon[d_idx]),
                            a_idx, eg)
        else:
            # Legacy: naturally-due fast moves resolve before charged moves.
            # When two fast moves land simultaneously, the game resolves them
            # in descending atk order (higher effective attack fires first).
            # PvPoke matches this.
            if len(fast_landings) > 1:
                fast_landings.sort(key=lambda ia: pokemon[ia[0]].cmp_atk, reverse=True)
            for actor_idx, move in fast_landings:
                attacker = pokemon[actor_idx]
                defender = pokemon[1 - actor_idx]

                # PvPoke Battle.js lines 448-450: a dead pokemon's in-flight fast move
                # is only invalid if faintSource == "charged".  In step 3 (fast landings)
                # the only possible kill source is a fast move, so attacker.hp <= 0 here
                # means faintSource="fast" → still valid.  Skip only on dead defender.
                if defender.hp <= 0:
                    continue

                dmg = attacker.fast_move_damage(defender)
                attacker.energy = min(ENERGY_CAP, attacker.energy + move['energyGain'])
                defender.hp = max(0, defender.hp - dmg)
                attacker.cooldown = 0
                attacker._fm_since_charge += 1

                if log:
                    log_event(
                        f"{attacker.species} fast → {dmg} dmg, "
                        f"energy {attacker.energy}"
                    )
                if _any_fc and _apply_hp_form_trigger(defender, attacker) and log:
                    log_event(f"{defender.species} changed form (hp)")

        # --- 4. Resolve charged moves (higher priority first) ---
        # Skip if defender was already killed by the fast move this turn.
        # 'new' mode already resolved them at step 2.5, before the fast
        # landings, per the live game's charged-over-fast priority.
        if not _new:
            _resolve_charged(charged_actions)

        # After any charged move this turn, fire "floating" fast moves then reset.
        # PvPoke Battle.js: a fast move queued in the same turn as a charged move
        # (timeSinceActivated < requiredTimeToPass) fires at -20 priority (after
        # the charged move) rather than being cancelled.  This is simulate mode
        # only -- queuedActions is never cleared by a charged move in simulate mode.
        if charged_actions:
            for i, p in enumerate(pokemon):
                for _entry in list(p._queued_fasts):
                    # Only fire if the pokemon survived (if killed by charged move,
                    # PvPoke marks faintSource="charged" and the fast is invalid).
                    if p.hp > 0:
                        defender = pokemon[1 - i]
                        if defender.hp > 0:
                            dmg = p.fast_move_damage(defender)
                            # Credit the CURRENT form's fast move for energy,
                            # not the stale queued dict. They differ only after
                            # a mid-flight form change swapped the fast move
                            # (Aegislash Blade->Shield revert on a shielded
                            # charged move): the in-flight fast lands as the
                            # Shield-form charge variant (energyGain 6), not the
                            # Blade fast that was queued (9). PvPoke uses
                            # poke.fastMove for both damage and energy here
                            # (Battle.js processAction) and hard-codes
                            # energyGain=6 in shield form -- the Shield charge
                            # variant's gamemaster energyGain is already 6, so
                            # this matches. (FC-1, 2026-07-03; previously we
                            # credited the queued move's 9 -- an internally
                            # inconsistent old-move-energy / new-move-damage mix.)
                            p.energy = min(ENERGY_CAP,
                                           p.energy + p.fast_move['energyGain'])
                            defender.hp = max(0, defender.hp - dmg)
                            p._fm_since_charge += 1
                            if log:
                                log_event(
                                    f"{p.species} floating fast → {dmg} dmg, "
                                    f"energy {p.energy}"
                                )
                            if _any_fc and _apply_hp_form_trigger(defender, p) and log:
                                log_event(f"{defender.species} changed form (hp)")
            for p in pokemon:
                p.cooldown = 0
                p._queued_fasts = []
                p._fm_since_charge = 0
        elif _new and _round_form_animation:
            # Battle.js:548 `if(roundChargedMoveUsed || roundFormAnimation)
            # poke.cooldown = 500` -- the form-animation arm (new in pvpoke
            # 4d2908fac; `roundFormAnimation` is set only by the hp-trigger
            # change, Battle.js:1668, so this is Minior's Meteor -> Core flip
            # off a fast hit). PvPoke treats the 5000 ms animation as a
            # battle pause like a charged move: BOTH Pokemon may act again
            # next turn, while a fast already in flight still lands on its
            # own schedule (queue processing keys on the action's turn, not
            # on cooldown). A flip off a charged hit takes the charged arm
            # above. 500 ms = 1 turn here. Ported 2026-10-24 (class A).
            for p in pokemon:
                p.cooldown = 1

        # --- 5. Check for faint ---
        # No 'new'-mode special case here any more. The old deferral model
        # needed one (withhold the break so next turn's step 1.5 could fire an
        # outstanding _pending_charged); resolving charged at step 2.5, before
        # the fast that would KO its user, makes the situation unreachable.
        if p0.hp <= 0 or p1.hp <= 0:
            break

    if _rec is not None:
        # Ended inside the opening: every scenario of this pair ends here.
        _record_opening(_rec, p0, p1, _rec_start, turn, True)

    # Determine winner
    if p0.hp > 0 and p1.hp <= 0:
        winner = 0
    elif p1.hp > 0 and p0.hp <= 0:
        winner = 1
    else:
        winner = None   # tie or time-out

    return BattleResult(
        winner            = winner,
        turns             = turn,
        hp_remaining      = [p0.hp, p1.hp],
        max_hp            = [p0.max_hp, p1.max_hp],
        energy_remaining  = [p0.energy, p1.energy],
        shields_remaining = [p0.shields, p1.shields],
        timeline          = timeline,
        charged_events    = charged_events,
    )
