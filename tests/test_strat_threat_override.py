"""PoGoDives-strat universal rule U1, the threat override
(battle._strat_threat_override; design: docs/pogodives_strat_universal_rules.md).

A side whose charged policy carries the pogodives marker gets the
`_strat_universal` switch in every start scenario; after its policy
chooses a fast move, U1 throws its highest-damage affordable charged move
when it has 0 shields and the opponent can afford a charged move that KOs
it. A side on pvpoke_dp plays exactly the PvPoke port.

FAILING-FIRST RECORD: before U1, pogodives_dp equalled pvpoke_dp for
every non-Cramorant battle, so every strat score below read its stock
value (recorded as STOCK_* / in each test), and
`_strat_threat_override` / `_strat_universal` did not exist.
"""
import functools

import pytest

import gopvpsim.battle as B
from gopvpsim.battle import pogodives_dp, pogodives_shield, pvpoke_dp, simulate
from gopvpsim.data import get_default_moveset
from gopvpsim.pokemon import pvpoke_default_ivs

from .test_battle import _extract_battle_log, _make_battle_pokemon


def _mon(species, league, shields, ivs=None):
    fast, charged = get_default_moveset(species, league)
    if ivs is None:
        ivs = pvpoke_default_ivs(species, league)[1:]
    return _make_battle_pokemon(species, fast, charged, league, shields, *ivs)


def _battle(sp0, sp1, league, s0, s1, pol0, pol1, ivs0=None, ivs1=None,
            **kw):
    a = _mon(sp0, league, s0, ivs0)
    b = _mon(sp1, league, s1, ivs1)
    r = simulate(a, b, charged_policy_0=pol0, charged_policy_1=pol1,
                 log=True, **kw)
    return r, a, b


@pytest.mark.parametrize("ivs, stock, strat", [
    (None, 78, 292),              # PvPoke default IVs, both sides
    ((15, 15, 15), 79, 302),      # 15/15/15 both sides (the reporter's 79)
])
def test_pangoro_throws_before_fainting(ivs, stock, strat):
    """Ultra 0-0: stock Pangoro faints to Gigaton Hammer holding Close
    Combat (bandaid[918] waits for a second self-debuffing throw); on the
    strat it throws first. Pre-U1: pogodives scored `stock` too."""
    ref, _, _ = _battle('Pangoro', 'Tinkaton', 'ultra', 0, 0,
                        pvpoke_dp, pvpoke_dp, ivs, ivs)
    assert ref.pvpoke_score(0) == stock
    assert _extract_battle_log(ref) == ['Tinkaton: Gigaton Hammer']
    got, _, _ = _battle('Pangoro', 'Tinkaton', 'ultra', 0, 0,
                        pogodives_dp, pvpoke_dp, ivs, ivs)
    assert got.pvpoke_score(0) == strat
    assert got.winner == 1
    assert _extract_battle_log(got) == ['Pangoro: Close Combat',
                                        'Tinkaton: Gigaton Hammer']


def test_non_self_debuff_case_scizor_togetic():
    """Great 0-0, 15/15/15: Scizor (Night Slash, not self-debuffing)
    holds for its pricier move and faints to Heat Wave; U1 throws Night
    Slash first. Pre-U1: 42 under either policy."""
    ivs = (15, 15, 15)
    ref, _, _ = _battle('Scizor', 'Togetic', 'great', 0, 0,
                        pvpoke_dp, pvpoke_dp, ivs, ivs)
    assert ref.pvpoke_score(0) == 42
    assert _extract_battle_log(ref) == ['Togetic: Heat Wave']
    got, _, _ = _battle('Scizor', 'Togetic', 'great', 0, 0,
                        pogodives_dp, pvpoke_dp, ivs, ivs)
    assert got.pvpoke_score(0) == 127
    assert _extract_battle_log(got) == ['Scizor: Night Slash',
                                        'Togetic: Heat Wave']


def test_both_sides_play_u1():
    """Ultra 0-0, default IVs, Pangoro in SEAT 1: with only seat 0
    (Tinkaton) on the strat, Pangoro plays PvPoke and faints holding
    (921, as stock); with both sides on the strat Pangoro throws (707).
    Pre-U1: 921 in both configurations."""
    stock, _, _ = _battle('Tinkaton', 'Pangoro', 'ultra', 0, 0,
                          pvpoke_dp, pvpoke_dp)
    focal, _, _ = _battle('Tinkaton', 'Pangoro', 'ultra', 0, 0,
                          pogodives_dp, pvpoke_dp)
    both, a, b = _battle('Tinkaton', 'Pangoro', 'ultra', 0, 0,
                         pogodives_dp, pogodives_dp,
                         shield_policy_0=pogodives_shield,
                         shield_policy_1=pogodives_shield)
    assert stock.pvpoke_score(0) == focal.pvpoke_score(0) == 921
    assert focal.timeline == stock.timeline and focal.timeline
    assert a._strat_universal is True and b._strat_universal is True
    assert both.pvpoke_score(0) == 707
    assert _extract_battle_log(both) == ['Pangoro: Close Combat',
                                         'Tinkaton: Gigaton Hammer']


def test_stock_side_unchanged_in_strat_vs_stock():
    """The pvpoke_dp side of a strat-vs-stock battle plays today's code:
    its switch is off, every timeline line before U1's first throw equals
    the all-stock battle's (the decisions made on identical states are
    identical), and U1 is logged only for the strat side."""
    ref, _, _ = _battle('Pangoro', 'Tinkaton', 'ultra', 0, 0,
                        pvpoke_dp, pvpoke_dp, debug=True)
    got, a, b = _battle('Pangoro', 'Tinkaton', 'ultra', 0, 0,
                        pogodives_dp, pvpoke_dp, debug=True)
    assert a._strat_universal is True and b._strat_universal is False
    u1 = [i for i, line in enumerate(got.timeline) if 'U1[threat]' in line]
    assert len(u1) == 1 and 'Pangoro' in got.timeline[u1[0]]
    turn = got.timeline[u1[0]].split(':', 1)[0]
    pre = [line for line in got.timeline if line.split(':', 1)[0] < turn]
    assert len(pre) >= 20, "non-trivial shared prefix"
    assert ref.timeline[:len(pre)] == pre
    assert ref.pvpoke_score(0) == 78 and got.pvpoke_score(0) == 292


@pytest.mark.parametrize("sp0, sp1, start, stock, strat", [
    ('Corviknight', 'Stunfisk', (2, 0), 418, 491),
    ('Clefable', 'Muk (Alolan)', (2, 1), 344, 496),
])
def test_switch_on_in_cramorant_exempt_starts(sp0, sp1, start, stock,
                                              strat):
    """Great, default IVs: in 2v0 and 2v1 the Cramorant sheet row is None
    (`_pogodives` False) but the universal switch is on and U1 fires once
    the shields are spent. Pre-U1: `stock` under either policy."""
    ref, _, _ = _battle(sp0, sp1, 'great', *start, pvpoke_dp, pvpoke_dp)
    got, a, b = _battle(sp0, sp1, 'great', *start, pogodives_dp, pvpoke_dp)
    assert a._pogodives is False
    assert a._strat_universal is True
    assert b._strat_universal is False
    assert ref.pvpoke_score(0) == stock
    assert got.pvpoke_score(0) == strat


def test_switch_follows_the_charged_policy_marker():
    """Set from the charged policy's marker (functools.partial too), in
    every start; cleared on reuse under plain policies."""
    nobait = functools.partial(pogodives_dp, bait_shields=False)
    for s0 in (0, 1, 2):
        for s1 in (0, 1, 2):
            _, a, b = _battle('Azumarill', 'Medicham', 'great', s0, s1,
                              nobait, pvpoke_dp)
            assert (a._strat_universal, b._strat_universal) == (True, False)
    a.reset_for_battle(1, b)
    b.reset_for_battle(1, a)
    simulate(a, b, charged_policy_0=pvpoke_dp, charged_policy_1=pvpoke_dp)
    assert (a._strat_universal, b._strat_universal) == (False, False)


def test_never_fires_while_holder_has_shields(monkeypatch):
    """U1 returns None whenever the holder has a shield, at every call in
    real strat battles (all nine starts, both seats), while it does
    return a throw in some 0-shield calls of the same battles."""
    real = B._strat_threat_override
    calls = {'shielded': 0, 'fired_unshielded': 0}

    def spy(attacker, defender):
        idx = real(attacker, defender)
        if attacker.shields > 0:
            calls['shielded'] += 1
            assert idx is None, (attacker.species, attacker.shields)
        elif idx is not None:
            calls['fired_unshielded'] += 1
        return idx

    monkeypatch.setattr(B, '_strat_threat_override', spy)
    for sp0, sp1 in (('Pangoro', 'Tinkaton'), ('Tinkaton', 'Pangoro')):
        for s0 in (0, 1, 2):
            for s1 in (0, 1, 2):
                _battle(sp0, sp1, 'ultra', s0, s1, pogodives_dp,
                        pogodives_dp)
    assert calls['shielded'] >= 10
    assert calls['fired_unshielded'] >= 1


def test_rule_unit_conditions():
    """The rule's own conditions, on a fixed state: fires only with 0
    shields, an affordable lethal opposing move, and an affordable move
    of its own; picks the highest-damage affordable move."""
    a = _mon('Pangoro', 'ultra', 0)
    b = _mon('Tinkaton', 'ultra', 0)
    a.reset_for_battle(0, opponent=b)
    b.reset_for_battle(0, opponent=a)
    a.energy = 100
    b.energy = 100
    a.hp = 1
    dmg = [a.charged_move_damage(m, b) for m in a.charged_moves]
    assert B._strat_threat_override(a, b) == dmg.index(max(dmg))
    a.shields = 1
    assert B._strat_threat_override(a, b) is None
    a.shields = 0
    b.energy = 0                     # opponent cannot afford a move
    assert B._strat_threat_override(a, b) is None
    b.energy = 100
    a.hp = a.max_hp * 10             # nothing the opponent has is lethal
    assert B._strat_threat_override(a, b) is None
    a.hp = 1
    a.energy = 0                     # nothing affordable to throw
    assert B._strat_threat_override(a, b) is None


def test_tier_probe_flags_u1(monkeypatch):
    """_TIER_PROBE watching a PvPoke-tier side flags a battle where U1
    would throw (Pangoro 0-0) and stays False where it would not
    (Tinkaton, same pair), without changing the PvPoke-tier battle."""
    for sp0, sp1, expect in (('Pangoro', 'Tinkaton', True),
                             ('Tinkaton', 'Pangoro', False)):
        a = _mon(sp0, 'ultra', 0)
        b = _mon(sp1, 'ultra', 0)
        ref = simulate(_mon(sp0, 'ultra', 0), _mon(sp1, 'ultra', 0),
                       charged_policy_0=pvpoke_dp,
                       charged_policy_1=pvpoke_dp, log=True)
        probe = [a, False]
        monkeypatch.setattr(B, '_TIER_PROBE', probe)
        got = simulate(a, b, charged_policy_0=pvpoke_dp,
                       charged_policy_1=pvpoke_dp, log=True)
        monkeypatch.setattr(B, '_TIER_PROBE', None)
        assert probe[1] is expect
        assert got.timeline == ref.timeline and got.timeline


# ---------------------------------------------------------------------------
# Sweep tier shortcuts (scripts/): neither may assume pogodives == pvpoke
# ---------------------------------------------------------------------------

def _scripts_path():
    import sys
    from pathlib import Path
    p = str(Path(__file__).resolve().parents[1] / 'scripts')
    if p not in sys.path:
        sys.path.insert(0, p)


def test_tier_share_skips_no_start():
    """The sweep's _tier_skip_si named every start with no
    _POGODIVES_SHEET row (2v0, 2v1) and copied the pvpoke-tier cell into
    the pogodives tier there. U1 runs in every start, so it may skip none.
    Positive control: Ultra 2v1, Cramorant 15/0/0 (level 50) vs Alolan Muk
    at its PvPoke default IVs, the pogodives focal with `_pogodives`
    False still scores 500 vs pvpoke 426 (the copied value). Pre-fix:
    _tier_skip_si returned the (2,0) and (2,1) indices."""
    _scripts_path()
    from deep_dive_lib.sweep import _tier_skip_si
    from .test_battle import _make_battle_pokemon

    def pair():
        a = _make_battle_pokemon('Cramorant', 'PECK', ['DIVE', 'FLY'],
                                 'ultra', 2, 15, 0, 0, max_level=50.0)
        b = _make_battle_pokemon('Muk (Alolan)', 'POISON_JAB',
                                 ['BRUTAL_SWING', 'ICE_PUNCH'], 'ultra', 1,
                                 *pvpoke_default_ivs('Muk (Alolan)',
                                                     'ultra')[1:])
        return a, b

    assert B._POGODIVES_SHEET[(2, 1)] is None
    ref = simulate(*pair(), charged_policy_0=pvpoke_dp,
                   charged_policy_1=pvpoke_dp)
    a, b = pair()
    got = simulate(a, b, charged_policy_0=pogodives_dp,
                   charged_policy_1=pvpoke_dp)
    assert a._pogodives is False and a._strat_universal is True
    assert (ref.pvpoke_score(0), got.pvpoke_score(0)) == (426, 500)
    scen = [(x, y) for x in range(3) for y in range(3)]
    assert _tier_skip_si(scen) == ()


def test_tier_key_never_aliases_pogodives():
    """sweep_cache.normalize_policy_for_pair aliased a pogodives column to
    the pvpoke one unless a Cramorant was on either side. U1 makes the
    tier differ for non-Cramorant pairs too. Positive control: Great 1v0,
    Registeel vs Lickitung (tests/test_pogodives.py pair 1) scores 772
    under pvpoke and 704 under pogodives (Lickitung throws Body Slam
    instead of fainting holding it). Pre-fix: the key normalized to
    'pvpoke'."""
    _scripts_path()
    import sweep_cache as swc
    from .test_battle import _make_battle_pokemon

    def pair():
        a = _make_battle_pokemon('Registeel', 'LOCK_ON',
                                 ['FLASH_CANNON', 'FOCUS_BLAST'], 'great', 1,
                                 15, 15, 15)
        b = _make_battle_pokemon('Lickitung', 'LICK',
                                 ['BODY_SLAM', 'POWER_WHIP'], 'great', 0,
                                 8, 15, 14)
        return a, b

    ref = simulate(*pair(), charged_policy_0=pvpoke_dp,
                   charged_policy_1=pvpoke_dp)
    got = simulate(*pair(), charged_policy_0=pogodives_dp,
                   charged_policy_1=pogodives_dp)
    assert (ref.pvpoke_score(0), got.pvpoke_score(0)) == (772, 704)
    assert swc.normalize_policy_for_pair(
        'pogodives', 'Registeel', 'Lickitung') == 'pogodives'


# --- Refinements to "can KO" (measured on the top-250 GL/UL grids: 20 cells
# --- change, all back to their stock score, no U1 gain lowered) ------------

def test_disguise_absorbed_hit_is_not_a_threat():
    """Great 1-1, Mimikyu vs Moltres (Galarian): once Mimikyu's shield is
    gone, the charged move Moltres can afford would only bust the intact
    Disguise (1 damage). FAILING-FIRST: plain U1 counted that hit as lethal
    and threw early: 342, a loss, where stock wins with 626."""
    ref, _, _ = _battle('Mimikyu', 'Moltres (Galarian)', 'great', 1, 1,
                        pvpoke_dp, pvpoke_dp)
    assert (ref.pvpoke_score(0), ref.winner) == (626, 0)
    got, _, _ = _battle('Mimikyu', 'Moltres (Galarian)', 'great', 1, 1,
                        pogodives_dp, pvpoke_dp)
    assert (got.pvpoke_score(0), got.winner) == (626, 0)


def test_disguise_gain_cells_survive():
    """The Disguise check only removes threats the Disguise absorbs; with
    it busted Mimikyu still throws. Ultra 0-0 vs Giratina (Origin) is one
    of the 11 repaired cells (plain U1: 714); the row keeps its gains."""
    got, _, _ = _battle('Mimikyu', 'Giratina (Origin)', 'ultra', 0, 0,
                        pogodives_dp, pvpoke_dp)
    assert got.pvpoke_score(0) == 814


def test_no_throw_while_opponent_is_mid_fast_move():
    """Great 0-1, Pangoro vs Minior (Core): Minior is partway through
    Rollout and cannot throw before Pangoro's next decision; a throw now
    resets its cooldown and hands it the turn. FAILING-FIRST: plain U1
    threw: 306, where stock scores 463."""
    ref, _, _ = _battle('Pangoro', 'Minior (Core)', 'great', 0, 1,
                        pvpoke_dp, pvpoke_dp)
    assert ref.pvpoke_score(0) == 463
    got, _, _ = _battle('Pangoro', 'Minior (Core)', 'great', 0, 1,
                        pogodives_dp, pvpoke_dp)
    assert got.pvpoke_score(0) == 463


def test_tempo_and_disguise_unit_conditions():
    """The two checks in isolation, on a state where plain U1 throws."""
    a = _mon('Pangoro', 'ultra', 0)
    d = _mon('Tinkaton', 'ultra', 0)
    a.energy, d.energy, a.hp = 100, 100, 1
    d.cooldown = 0
    assert B._strat_threat_override(a, d) is not None
    turns = a.fast_move['cooldown'] // 500
    d.cooldown = turns + 1                 # cannot act before a's next turn
    assert B._strat_threat_override(a, d) is None
    d.cooldown = turns                     # acts the same turn: CMP decides
    assert ((B._strat_threat_override(a, d) is None)
            == (a.cmp_atk > d.cmp_atk))
    d.cooldown = 0
    m = d.charged_moves[0]
    assert not B._disguise_absorbs(a, m)   # no Disguise on Pangoro
