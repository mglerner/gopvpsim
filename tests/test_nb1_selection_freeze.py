"""NB-1 selection-freeze: the move-selection quantities PvPoke freezes at
resetMoves() (activeChargedMoves ordering, each move's raw ``.dpe``,
bestChargedMove, and the farm-down constants derived from them) are now frozen
in our engine too, computed once per battle at the stage prevailing when
resetMoves would run and reused across every later stat stage
(``BattlePokemon._ensure_dp_init_cache``). Before 2026-07-03 we recomputed all
of them per stat stage from current-stage damage; the NB-1 bounding sweep
(docs/reviews/2026-07-03_nb1_bounding_sweep.md) proved that crossed PvPoke's
init-tuned 0.3/1.5 thresholds mid-fight for non-strategic reasons, in both
directions, including a shipped winner flip against us.

Groups A and B are the ACCEPTANCE test of the fix: after the freeze these must
equal the PvPoke oracle exactly. Group C pins the ONE dpe site kept
intentionally FRESH (the don't-bait dpeRatio carve-out). Group D pins the
separate OMT ``turns_planned`` divisor fix (06cbe77), which also matches the
oracle now.

The A/B/D values were RE-DERIVED 2026-09-09 under the new turn system
(964691a, which names the cells it trace-verified against PvPoke master; the
rest were re-pinned on that sample plus the engine-wide oracle agreement).
Per-cell comments that quote a pre-freeze or legacy number say so.

Pinned to the sweep's gamemaster (pvpoke @ 00f0afe7f, gamemaster md5
363e44f3...); the sim-relevant subset (pokemon + moves) of the worktree's live
gamemaster is byte-identical to it (narrowed hash 6a19b26925bd), so the
hard-coded movesets/levels/scores below reproduce without any redirect. All
cells: 15/15/15 both sides, bait-on (PvPoke default) both sides, hard-coded
movesets (never get_default_moveset -- these must not drift with rankings).
Levels quoted in comments are what at_best_level reproduces; asserting the
score pins the level implicitly.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_battle import _make_battle_pokemon  # noqa: E402
from gopvpsim.battle import simulate, pvpoke_dp  # noqa: E402


def _score0(focal, opp, s_focal, s_opp):
    """focal/opp are (species, fast, [charged], league, shadow) tuples."""
    fsp, ff, fc, fl, fsh = focal
    osp, of, oc, ol, osh = opp
    a = _make_battle_pokemon(fsp, ff, fc, fl, s_focal, 15, 15, 15, shadow=fsh)
    b = _make_battle_pokemon(osp, of, oc, ol, s_opp, 15, 15, 15, shadow=osh)
    a.reset_for_battle(s_focal, opponent=b)
    b.reset_for_battle(s_opp, opponent=a)
    r = simulate(a, b, charged_policy_0=pvpoke_dp, charged_policy_1=pvpoke_dp)
    return r.pvpoke_score(0)


# --------------------------------------------------------------------------- #
# Group A -- NB-1 0.3-guard class. MUST equal the PvPoke oracle after the fix. #
# --------------------------------------------------------------------------- #

GREEDENT = ('Greedent', 'MUD_SHOT', ['BODY_SLAM', 'TRAILBLAZE'], 'great', False)
FORRE = ('Forretress', 'VOLT_SWITCH', ['SAND_TOMB', 'ROCK_TOMB'], 'great', False)
FORRE_S = ('Forretress', 'VOLT_SWITCH', ['SAND_TOMB', 'ROCK_TOMB'], 'great', True)
CRADILY = ('Cradily', 'BULLET_SEED', ['ROCK_TOMB', 'GRASS_KNOT'], 'great', False)
ORANGURU = ('Oranguru', 'CONFUSION', ['BRUTAL_SWING', 'TRAILBLAZE'], 'ultra', False)
ORTHWORM = ('Orthworm', 'MUD_SLAP', ['ROCK_TOMB', 'EARTHQUAKE'], 'ultra', False)
WIGGLY = ('Wigglytuff', 'CHARM', ['SWIFT', 'ICY_WIND'], 'great', False)
FLORGES_GL = ('Florges', 'FAIRY_WIND', ['CHILLING_WATER', 'DISARMING_VOICE'], 'great', False)


@pytest.mark.parametrize("focal,opp,sf,so,oracle", [
    # 1: Greedent L22 vs Forretress L23, 1-1. Exemplar: T27 our Trailblaze
    #    (11 dmg) held over Body Slam (17) after Rock Tomb's -1 atk crossed
    #    the 0.3 guard mid-fight. Frozen -> matches oracle.
    (GREEDENT, FORRE, 1, 1, 320),
    # 2: same, 1-2.
    (GREEDENT, FORRE, 1, 2, 224),
    # 3: Forretress (Shadow) L23 vs Cradily L23.5, 1-0. SHIPPED WINNER FLIP
    #    under legacy: pre-freeze ours 413 (LOSS) vs oracle 588 (WIN), and
    #    the freeze gave 588. Re-derived 2026-09-09 (new turn system): 508,
    #    still a WIN.
    (FORRE_S, CRADILY, 1, 0, 508),
    # 4: Oranguru L41.5 vs Orthworm L46.5 UL, 1-1 (oracle-better direction).
    #    359 before the December 2026 move update (BRUTAL_SWING 55 -> 60);
    #    4 and 5 re-traced at pvpoke 25cfce538, exact on score + chargedLog.
    #    Whether they still discriminate the freeze was not re-measured.
    (ORANGURU, ORTHWORM, 1, 1, 372),
    # 5: same, 2-0 (was ours-better direction -- freeze gives up the
    #    accidental win to match the reference). 441 before the update; the
    #    cell is now a loss either way.
    (ORANGURU, ORTHWORM, 2, 0, 460),
    # 6: Wigglytuff L27 vs Florges L16, 1-1 (was ours-better +56 under
    #    legacy, where the freeze matched oracle 576). Re-derived 2026-09-09:
    #    476, trace-verified against PvPoke master in 964691a. PvPoke
    #    a8d512b52 (early self-buff throw: Wigglytuff opens with Icy Wind)
    #    reads 495; d02018eb6 read 476.
    (WIGGLY, FLORGES_GL, 1, 1, 495),
])
def test_group_a_zeroguard_matches_oracle(focal, opp, sf, so, oracle):
    assert _score0(focal, opp, sf, so) == oracle


# --------------------------------------------------------------------------- #
# Group B -- bait-wait 1.5 second site (same class, different threshold).      #
# --------------------------------------------------------------------------- #

FORRE_S_UL = ('Forretress', 'VOLT_SWITCH', ['SAND_TOMB', 'ROCK_TOMB'], 'ultra', True)
FORRE_UL = ('Forretress', 'VOLT_SWITCH', ['SAND_TOMB', 'ROCK_TOMB'], 'ultra', False)


@pytest.mark.parametrize("focal,opp,sf,so,oracle", [
    # 7: Forretress (Shadow) mirror L23 GL, 1-2. Flooring-noise crossing
    #    (ratio 1.495 live vs 1.52 frozen). Under legacy the freeze gave
    #    oracle 296; re-derived 2026-09-09 (new turn system): 364.
    (FORRE_S, FORRE_S, 1, 2, 364),
    # 8: Forretress L47 vs Forretress (Shadow) L47 UL, 1-2. frozen 1.486 vs
    #    live 1.508 crossing. Under legacy the freeze gave oracle 468;
    #    re-derived 2026-09-09 (new turn system): 472.
    (FORRE_UL, FORRE_S_UL, 1, 2, 472),
])
def test_group_b_baitwait_matches_oracle(focal, opp, sf, so, oracle):
    assert _score0(focal, opp, sf, so) == oracle


# --------------------------------------------------------------------------- #
# Group C -- don't-bait dpeRatio staleness site. INTENTIONAL DIVERGENCE, kept  #
# under the fix. We pin OUR scores.                                            #
#                                                                             #
# PvPoke's don't-bait override (ActionLogic.js:857-865) forms its dpeRatio    #
# from move.DAMAGE, which is refreshed only on use -- so one move's damage is #
# current and the other's is init-stale, an internally INCONSISTENT PvPoke    #
# cache bug (a "PvPoke X is arbitrary/buggy because Z" divergence per the     #
# CLAUDE.md policy). We keep our evaluation FRESH and internally consistent    #
# (both moves at the current stage; battle.py, the carve-out block). See      #
# docs/reviews/2026-07-03_nb1_bounding_sweep.md section 2 (carve-out) and     #
# DEVELOPER_NOTES.md divergence #3.                                           #
# --------------------------------------------------------------------------- #

OINK_F = ('Oinkologne (Female)', 'MUD_SLAP', ['BODY_SLAM', 'TRAILBLAZE'],
          'great', False)
FLORGES_UL = ('Florges', 'FAIRY_WIND', ['CHILLING_WATER', 'DISARMING_VOICE'],
              'ultra', False)
SEISMITOAD = ('Seismitoad', 'MUD_SHOT', ['EARTH_POWER', 'ICY_WIND'], 'ultra', False)


def test_group_c9_dontbait_staleness_oinkologne_florges():
    # Oinkologne (Female) L21 vs Florges L16 GL, 2-2. Shipped flip in OUR
    # favor: oracle's override is fed by BodySlam.damage=35 (stale) vs
    # Trailblaze.damage=28 (fresh), ratio 1.607; our consistent ratio 1.286
    # doesn't cross 1.5. Ours 567 (oracle 471 -- PvPoke's stale-cache bug).
    # PvPoke a8d512b52's early self-buff throw (Florges's Chilling Water)
    # changes the fight: ours 490 = PvPoke a8d512b52 490, score and
    # chargedLog (the d02018eb6 harness read 567 = ours then).
    assert _score0(OINK_F, FLORGES_GL, 2, 2) == 490


def test_group_c10_dontbait_staleness_florges_seismitoad():
    # Florges L27 vs Seismitoad L38 UL, 2-1. Ours 866 (oracle 665). The old
    # "separate open bug on OUR side" caveat here was FALSIFIED 2026-08-09
    # (docs/reviews/2026-08-09_would_shield_diagnosis.md): the
    # would_shield-vs-always-shield mismatch feeding this override is
    # PvPoke's own shared structure (both sims waste the nuke into a shield),
    # and the 2-1 gap is PvPoke's mixed-stale move.damage cache skipping the
    # SECOND override (EP.damage fresh-on-use 50 vs IW.damage init-stale 35
    # -> 1.2857 < 1.5, where every internally consistent ratio crosses 1.5).
    # Consulting the active policy instead
    # worsens total oracle error 201 -> 730. This cell pins current behavior;
    # do not change it without that doc's gates.
    # Since PvPoke a8d512b52 both sides throw their early self-buff move
    # (Icy Wind, Chilling Water) and the fight no longer reaches the
    # override: ours 575 = PvPoke a8d512b52 575, score and chargedLog, and
    # our engine with the stale ratio emulated reads 575 too. The carve-out
    # discriminator is now test_group_c11.
    assert _score0(FLORGES_UL, SEISMITOAD, 2, 1) == 575


FLORGES_GL_6_13_14 = ('Florges', 'FAIRY_WIND', ['CHILLING_WATER', 'MOONBLAST'],
                      'great', 6, 13, 14, 17)
CORVIKNIGHT_GL_4_12_14 = ('Corviknight', 'SAND_ATTACK',
                          ['AIR_CUTTER', 'IRON_HEAD'], 'great', 4, 12, 14, 23)


def test_group_c11_dontbait_staleness_florges_corviknight():
    # Florges L17 vs Corviknight L23 GL, 2-0 (PvPoke's default IVs). Ours
    # 713/286; PvPoke 572/427 at both d02018eb6 and a8d512b52. The fights
    # agree until Corviknight's second throw: our fresh ratio sends Iron
    # Head into the shield, PvPoke's mixed-stale move.damage sends Air
    # Cutter. Our engine with PvPoke's stale ratio emulated at this site
    # reads 572, and PvPoke with our fresh ratio reads 713, so the carve-out
    # is the whole difference. Pins OUR (fresh) score.
    def mk(sp, f, c, lg, a, d, s, lvl, shields):
        return _make_battle_pokemon(sp, f, c, lg, shields, a, d, s,
                                    max_level=lvl)
    a = mk(*FLORGES_GL_6_13_14, 2)
    b = mk(*CORVIKNIGHT_GL_4_12_14, 0)
    a.reset_for_battle(2, opponent=b)
    b.reset_for_battle(0, opponent=a)
    r = simulate(a, b, charged_policy_0=pvpoke_dp, charged_policy_1=pvpoke_dp)
    assert (round(r.pvpoke_score(0)), round(r.pvpoke_score(1))) == (713, 286)


# --------------------------------------------------------------------------- #
# Group D -- OMT turns_planned divisor infidelity (battle.py vs              #
# ActionLogic.js:305). FIXED 2026-07-03: turns_planned now divides poke.energy #
# by the frozen priority slot-0 move's energy regardless of affordability,     #
# matching PvPoke; these cells now equal the oracle.                           #
# --------------------------------------------------------------------------- #

def test_group_d11_omt_divisor_matches_oracle():
    # Oinkologne (Female) L21 vs Forretress (Shadow) L23 GL, 0-1. Deathbed
    # ttl=4, energy=35: PvPoke divides by slot-0 (45e) -> waits and banks a
    # floating Mud Slap (+24); we used to divide by cheapest-affordable (35e)
    # and fire 3 turns early (ours 280). After the divisor fix: 304 == oracle
    # under legacy. Re-derived 2026-09-09 (new turn system): 320,
    # trace-verified against PvPoke master in 964691a.
    assert _score0(OINK_F, FORRE_S, 0, 1) == 320
