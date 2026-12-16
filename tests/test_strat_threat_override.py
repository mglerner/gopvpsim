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
    """_TIER_PROBE watching one PvPoke-tier side (a one-item tuple) flags a
    battle where U1 would throw (Pangoro 0-0, in either seat) and stays
    False where it would not (Tinkaton, same pair), without changing the
    PvPoke-tier battle. Pre-tuple the probe was [bp, flag]."""
    for sp0, sp1, seat, expect in (('Pangoro', 'Tinkaton', 0, True),
                                   ('Tinkaton', 'Pangoro', 0, False),
                                   ('Tinkaton', 'Pangoro', 1, True)):
        a = _mon(sp0, 'ultra', 0)
        b = _mon(sp1, 'ultra', 0)
        ref = simulate(_mon(sp0, 'ultra', 0), _mon(sp1, 'ultra', 0),
                       charged_policy_0=pvpoke_dp,
                       charged_policy_1=pvpoke_dp, log=True)
        probe = [((a, b)[seat],), False]
        monkeypatch.setattr(B, '_TIER_PROBE', probe)
        got = simulate(a, b, charged_policy_0=pvpoke_dp,
                       charged_policy_1=pvpoke_dp, log=True)
        monkeypatch.setattr(B, '_TIER_PROBE', None)
        assert probe[1] is expect
        assert got.timeline == ref.timeline and got.timeline


# ---------------------------------------------------------------------------
# Two-side tier probe: an unflagged both-PvPoke battle IS the both-strat one
# ---------------------------------------------------------------------------
#
# The sweep shares a cell between the PvPoke tier (pvpoke_dp on both seats)
# and the strat tier (pogodives_dp on both seats) when _TIER_PROBE, watching
# BOTH seats, stays False. FAILING-FIRST RECORD: before the tuple API the
# probe was [bp, flag] and watched one side ("probe[0] is bp"), so a
# two-seat tuple watched nobody and every one of the 490 differing cells of
# the full grid below went unflagged; the one-side probe [bp0, flag] missed
# 84 of them (MEASURED 2026-12-15, GL pool minus megas, 6 focals, default
# IVs, 9 starts x focal bait on/off = 7,020 cells). The probe also lacked
# simulate()'s Cramorant mirror exemption (it flagged 18 mirror cells the
# strat plays as PvPoke + U1); _sheet_active is now the one predicate.

_NINE = [(x, y) for x in range(3) for y in range(3)]
_GL_FOCALS = ('Medicham', 'Malamar', 'Cramorant', 'Mimikyu',
              'Aegislash (Shield)', 'Quagsire (Shadow)')
# Fast-tier subset: an opponent-driven focal (Medicham, flagged by the
# opponent's side only), a U1-heavy focal (Malamar), Cramorant as focal, as
# opponent and in the mirror, Mimikyu, Aegislash, a shadow on each seat.
_FAST_PAIRS = (
    ('Medicham', 'Hydreigon (Shadow)'), ('Medicham', 'Cramorant'),
    ('Malamar', 'Corviknight (Shadow)'), ('Cramorant', 'Azumarill'),
    ('Cramorant', 'Cramorant'), ('Cramorant', 'Empoleon'),
    ('Mimikyu', 'Hydreigon'), ('Aegislash (Shield)', 'Aegislash (Shield)'),
    ('Aegislash (Shield)', 'Cramorant'), ('Quagsire (Shadow)', 'Melmetal'),
)


def _gl_mon(display):
    """Great-league BattlePokemon at PvPoke's default moveset and IVs;
    ``display`` may end in ' (Shadow)'."""
    from .test_battle import _make_battle_pokemon
    shadow = display.endswith(' (Shadow)')
    base = display[:-len(' (Shadow)')] if shadow else display
    fast, charged = get_default_moveset(base, 'great', shadow=shadow)
    ivs = pvpoke_default_ivs(base, 'great', shadow=shadow)[1:]
    return _make_battle_pokemon(base, fast, charged, 'great', 0, *ivs,
                                shadow=shadow)


def _gl_pool():
    """The GL dive opponent pool, minus megas (their default movesets need
    the mega rankings file)."""
    from pathlib import Path
    path = (Path(__file__).resolve().parents[1]
            / 'opponent_pools' / 'gl_top50_plus_cs.txt')
    out = []
    for line in path.read_text().splitlines():
        name = line.split('|')[0].split('#')[0].strip()
        if name and '(Mega)' not in name and name not in out:
            out.append(name)
    return out


def _full(r):
    return (r.winner, r.turns, tuple(r.hp_remaining),
            tuple(r.energy_remaining), tuple(r.shields_remaining),
            r.pvpoke_score(0), r.pvpoke_score(1))


def _tier_cells(pairs, with_log):
    """Per cell (pair x 9 starts x focal bait on/off), as the sweep runs
    it -- one pair of BattlePokemon reused via reset_for_battle and ONE
    shared ``opening`` dict across every policy of the pair: the PvPoke
    result with the probe off and with the two-seat probe on, the probe
    flags (both seats, seat 0 only, seat 1 only) and the both-strat
    result. With ``with_log``, cells the two-seat probe leaves unflagged
    also get both tiers' logged timelines (log=True, no opening)."""
    cells = []
    for focal, opp in pairs:
        a, b = _gl_mon(focal), _gl_mon(opp)
        opening = {}

        def run(s, p0, p1, watched=None, **kw):
            a.reset_for_battle(s[0], opponent=b)
            b.reset_for_battle(s[1], opponent=a)
            probe = None if watched is None else [watched, False]
            B._TIER_PROBE = probe
            try:
                r = simulate(a, b, charged_policy_0=p0, charged_policy_1=p1,
                             **kw)
            finally:
                B._TIER_PROBE = None
            return r, (probe[1] if probe else None)

        for bait in (True, False):
            pv0 = (pvpoke_dp if bait
                   else functools.partial(pvpoke_dp, bait_shields=False))
            st0 = (pogodives_dp if bait
                   else functools.partial(pogodives_dp, bait_shields=False))
            for s in _NINE:
                off, _ = run(s, pv0, pvpoke_dp, opening=opening)
                on, flag = run(s, pv0, pvpoke_dp, (a, b), opening=opening)
                _, flag0 = run(s, pv0, pvpoke_dp, (a,), opening=opening)
                _, flag1 = run(s, pv0, pvpoke_dp, (b,), opening=opening)
                strat, _ = run(s, st0, pogodives_dp, opening=opening)
                cell = dict(key=(focal, opp, bait, s), off=_full(off),
                            on=_full(on), strat=_full(strat), flag=flag,
                            flag0=flag0, flag1=flag1)
                if with_log and not flag:
                    cell['log_pv'] = run(s, pv0, pvpoke_dp, log=True)[0]
                    cell['log_st'] = run(s, st0, pogodives_dp, log=True)[0]
                cells.append(cell)
    return cells


def _check_tier_cells(cells, floors, share='flag'):
    """The soundness and neutrality assertions shared by the fast and the
    full grid, sharing on the probe flag named by ``share`` ('flag' = both
    seats watched, 'flag0' = seat 0 only, the negative control); returns
    the counts."""
    n = dict(cells=len(cells), unflagged=0, flagged_diff=0, opp_only=0,
             one_side_missed=0, logs=0)
    for c in cells:
        assert c['on'] == c['off'], ('probe changed the battle', c['key'])
        assert c['flag'] == (c['flag0'] or c['flag1']), c['key']
        differ = c['strat'] != c['off']
        if not c[share]:
            n['unflagged'] += 1
            assert not differ, ('unflagged cell differs', c['key'],
                                c['off'], c['strat'])
            if 'log_pv' in c:
                assert _full(c['log_pv']) == c['off'], c['key']
                assert c['log_st'].timeline == c['log_pv'].timeline, c['key']
                assert (_extract_battle_log(c['log_st'])
                        == _extract_battle_log(c['log_pv'])), c['key']
                n['logs'] += 1
        elif differ:
            n['flagged_diff'] += 1
        if c['flag1'] and not c['flag0']:
            n['opp_only'] += 1
        # What a seat-0-only probe would have shared wrongly.
        if differ and not c['flag0']:
            n['one_side_missed'] += 1
    for k, floor in floors.items():
        assert n[k] >= floor, (k, n[k], floor)
    return n


def test_two_side_tier_probe_shares_only_identical_battles():
    """Fast grid (the _FAST_PAIRS, 180 cells): an unflagged two-seat probe
    means the both-strat result equals the both-PvPoke one on winner,
    turns, both scores, HP, energy, shields and the logged timeline /
    charged log; the probe never changes the battle (probe on == off).
    Negative control: the same check sharing on a seat-0-only probe
    ([(bp0,), flag]) FAILS -- MEASURED 29 differing cells on this grid
    that it leaves unflagged. Today: 122 unflagged, 58
    flagged-and-different, 29 flagged by the opponent's seat only."""
    cells = _tier_cells(_FAST_PAIRS, with_log=True)
    _check_tier_cells(cells, dict(cells=180, unflagged=90, flagged_diff=30,
                                  opp_only=15, one_side_missed=15, logs=90))
    with pytest.raises(AssertionError, match='unflagged cell differs'):
        _check_tier_cells(cells, {}, share='flag0')


@pytest.mark.slow
def test_two_side_tier_probe_full_gl_grid():
    """The same proof on the full grid: 6 focals x the GL pool (megas
    excluded) x 9 starts x focal bait on/off. MEASURED 2026-12-15: 7,020
    cells, 6,506 unflagged, 490 flagged-and-different, 84 flagged by the
    opponent's seat only; a seat-0-only probe misses 84 differing cells."""
    pool = _gl_pool()
    assert {'Cramorant', 'Medicham', 'Malamar'} <= set(pool)
    pairs = [(f, o) for f in _GL_FOCALS for o in pool]
    cells = _tier_cells(pairs, with_log=False)
    _check_tier_cells(cells, dict(cells=5000, unflagged=4000,
                                  flagged_diff=250, opp_only=40,
                                  one_side_missed=40))
    with pytest.raises(AssertionError, match='unflagged cell differs'):
        _check_tier_cells(cells, {}, share='flag0')


def test_seat0_only_probe_is_unsound_on_opponent_driven_cell():
    """Negative control on the opponent-driven pair: Medicham vs Hydreigon
    (Shadow) has cells (MEASURED 6) where watching seat 0 alone leaves the
    probe False while the both-strat battle differs; the opponent's seat
    flags every one of them, so the two-seat probe does."""
    cells = _tier_cells([('Medicham', 'Hydreigon (Shadow)')],
                        with_log=False)
    bad = [c for c in cells if c['strat'] != c['off'] and not c['flag0']]
    assert len(bad) >= 2
    assert all(c['flag'] and c['flag1'] for c in bad)


def test_sheet_active_is_the_marking_and_the_probe_predicate():
    """simulate()'s sheet marking and the tier probe read ONE predicate,
    _sheet_active: for a Cramorant focal on the strat in every start,
    against a non-Cramorant and against a Cramorant, the marking
    (``_pogodives`` after a both-strat simulate) equals _sheet_active, and
    _tier_probe_on on the PvPoke tier equals it too. FAILING-FIRST: the
    probe checked only the sheet row, so in the mirror it returned True in
    the 6 sheet-row starts where the marking is False (092beeb's mirror
    exemption)."""
    marked = {False: 0, True: 0}
    for opp in ('Azumarill', 'Cramorant'):
        a, b = _gl_mon('Cramorant'), _gl_mon(opp)
        for s in _NINE:
            a.reset_for_battle(s[0], opponent=b)
            b.reset_for_battle(s[1], opponent=a)
            simulate(a, b, charged_policy_0=pogodives_dp,
                     charged_policy_1=pogodives_dp)
            mark = a._pogodives
            assert mark == B._sheet_active(a, b), (opp, s)
            a.reset_for_battle(s[0], opponent=b)
            b.reset_for_battle(s[1], opponent=a)
            simulate(a, b, charged_policy_0=pvpoke_dp,
                     charged_policy_1=pvpoke_dp)
            assert a._pogodives is False
            B._TIER_PROBE = [(a, b), False]
            try:
                assert B._tier_probe_on(a, b) == mark, (opp, s)
            finally:
                B._TIER_PROBE = None
            marked[opp == 'Cramorant'] += mark
    assert marked[False] >= 5          # sheet rows vs a non-Cramorant
    assert marked[True] == 0           # mirror exemption


# ---------------------------------------------------------------------------
# Sweep tier shortcuts (scripts/): neither may assume pogodives == pvpoke
# ---------------------------------------------------------------------------

def _scripts_path():
    import sys
    from pathlib import Path
    p = str(Path(__file__).resolve().parents[1] / 'scripts')
    if p not in sys.path:
        sys.path.insert(0, p)


def test_tier_share_skips_no_start(monkeypatch):
    """The sweep's _tier_skip_si named every start with no
    _POGODIVES_SHEET row (2v0, 2v1) and copied the pvpoke-tier cell into
    the pogodives tier there. U1 runs in every start, so no whole start may
    be copied; the whole-scenario share (_TierShare, _tier_skip_si) is gone
    and the quad decides per cell (its tier probe). Positive control: Ultra
    2v1, Cramorant 15/0/0 (level 50) vs Alolan Muk at its PvPoke default
    IVs, the pogodives focal with `_pogodives` False still scores 500 vs
    pvpoke 426 (the copied value), in a direct sim and in the quad's strat
    row. Pre-fix: _tier_skip_si returned the (2,0) and (2,1) indices."""
    _scripts_path()
    from deep_dive_lib import sweep as S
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
    assert not hasattr(S, '_tier_skip_si') and not hasattr(S, '_TierShare')

    monkeypatch.setattr(S, '_worker_state', {})
    meta = S.compute_iv_metadata('Cramorant', 'ultra', False)
    k = next(i for i, m in enumerate(meta)
             if (m['atk_iv'], m['def_iv'], m['sta_iv']) == (15, 0, 0))
    assert meta[k]['level'] == 50.0
    p = S._sweep_prepare('Cramorant', 'PECK', ['DIVE', 'FLY'], 'ultra',
                         False, ['Muk (Alolan)'],
                         [('POISON_JAB', ['BRUTAL_SWING', 'ICE_PUNCH'])],
                         _NINE, opp_iv_mode='pvpoke', use_sweep_cache=False,
                         signature_dedup=False, iv_subset=[k])
    S._sweep_worker_init(*p.initargs)
    chunk = [x for ch in p.chunks for x in ch]
    assert len(chunk) == 1
    quad = S._sweep_worker_quad(chunk)
    (key,) = quad[0][0]
    si = _NINE.index((2, 1))
    assert quad[0][0][key][si] == 426
    assert quad[2][0][key][si] == 500


def test_quad_tier_probe_matches_unshared_sweeps(monkeypatch):
    """The sweep quad (_sweep_worker_quad, which sets _TIER_PROBE to both
    seats ``[(bp0, bp1), flag]``, its pogodives twins playing the strat on
    both seats) returns the same scores and energies as four unshared
    _sweep_worker runs (pvpoke / pogodives x bait / no-bait, each with
    ``tier_policies``). Great, top-3 stat-product IVs, Malamar (U1-heavy),
    Cramorant (sheet; vs Azumarill and in the mirror) and Medicham vs
    Gligar (opponent-driven: Gligar's U1 parts the tiers). FAILING-FIRST:
    with the engine's tuple probe and the sweep's old ``[bp0, flag]`` the
    quad raised TypeError (a BattlePokemon is not iterable); with the
    both-seat strat twins but a focal-only ``(bp0,)`` probe the Medicham
    row differs from the unshared sweep. MEASURED today: 13 (Malamar), 15
    (Cramorant) and 6 (Medicham) cells where the pogodives bait row
    differs from the pvpoke bait row."""
    _scripts_path()
    from deep_dive_lib import sweep as S

    monkeypatch.setattr(S, '_worker_state', {})
    cases = (('Malamar', ('Corviknight (Shadow)', 'Clefable'), 6),
             ('Cramorant', ('Azumarill', 'Cramorant'), 6),
             ('Medicham', ('Gligar', 'Registeel'), 4))
    for focal, opps, floor in cases:
        fast, charged = get_default_moveset(focal, 'great')
        msets = []
        for o in opps:
            shadow = o.endswith(' (Shadow)')
            f, c = get_default_moveset(o.replace(' (Shadow)', ''), 'great',
                                       shadow=shadow)
            msets.append((f, list(c)))
        meta = S.compute_iv_metadata(focal, 'great', False)
        top = sorted(range(len(meta)),
                     key=lambda i: -meta[i]['stat_product'])[:3]
        p = S._sweep_prepare(focal, fast, list(charged), 'great', False,
                             list(opps), msets, _NINE, opp_iv_mode='pvpoke',
                             use_sweep_cache=False, signature_dedup=False,
                             iv_subset=sorted(top))
        S._sweep_worker_init(*p.initargs)
        chunk = [x for ch in p.chunks for x in ch]
        assert len(chunk) >= 4
        quad = S._sweep_worker_quad(chunk)
        unshared = []
        for tier in ('pvpoke', 'pogodives'):
            for bait in (True, False):
                (S._worker_state['focal_policy'],
                 S._worker_state['opp_policy']) = S.tier_policies(tier, bait)
                unshared.append(S._sweep_worker(chunk))
        for q, u in zip(quad, unshared):
            assert q[0] == u[0] and q[1] == u[1], focal
        n_diff = sum(x != y for k in quad[0][0]
                     for x, y in zip(quad[0][0][k], quad[2][0][k]))
        assert n_diff >= floor, (focal, n_diff)


def test_strat_sweep_plays_the_strat_on_both_seats(monkeypatch):
    """A pogodives-tier sweep (mode 'pvpoke:pogodives' and its no-bait
    twin) runs pogodives_dp on BOTH seats (sweep.tier_policies; the
    opponent always baits): every cell of a small Medicham GL sweep (top-4
    stat-product IVs x Gligar, Scizor, Corviknight x 9 starts, no disk
    cache; the sweep sims 9 IV-profile x opponent pairs) equals a direct simulate() with the strat on both seats, on
    score and energy. FAILING-FIRST: the sweep ran the opponent on
    pvpoke_dp, i.e. the focal-only battle. Pre-fix value: Great 1v0,
    Medicham 5/15/14 vs Gligar scored 869 (focal-only strat); with
    Gligar on the strat it scores 778. MEASURED today: 16 of the 81
    simmed cells per mode (bait and no-bait) where the focal-only and
    both-seat scores differ."""
    _scripts_path()
    from deep_dive_lib import sweep as S

    def direct(m, o, s0, s1, pol0, pol1):
        a = _mon('Medicham', 'great', s0, ivs=m)
        b = _mon(o, 'great', s1)
        return simulate(a, b, charged_policy_0=pol0, charged_policy_1=pol1)

    # The recorded pre-fix cell.
    pre = direct((5, 15, 14), 'Gligar', 1, 0, pogodives_dp, pvpoke_dp)
    post = direct((5, 15, 14), 'Gligar', 1, 0, pogodives_dp, pogodives_dp)
    assert (pre.pvpoke_score(0), post.pvpoke_score(0)) == (869, 778)

    monkeypatch.setattr(S, '_worker_state', {})
    opps = ['Gligar', 'Scizor', 'Corviknight']
    fast, charged = get_default_moveset('Medicham', 'great')
    msets = [tuple(get_default_moveset(o, 'great')) for o in opps]
    msets = [(f, list(c)) for f, c in msets]
    meta = S.compute_iv_metadata('Medicham', 'great', False)
    top = sorted(range(len(meta)), key=lambda i: -meta[i]['stat_product'])[:4]
    nobait = functools.partial(pogodives_dp, bait_shields=False)
    for mode, pol0, floor in (('pvpoke:pogodives', pogodives_dp, 10),
                              ('pvpoke:nobait:pogodives', nobait, 10)):
        p = S._sweep_prepare('Medicham', fast, list(charged), 'great', False,
                             list(opps), msets, _NINE, opp_iv_mode=mode,
                             use_sweep_cache=False, signature_dedup=False,
                             iv_subset=sorted(top))
        assert p.initargs[15] == 'pogodives'
        S._sweep_worker_init(*p.initargs)
        chunk = [x for ch in p.chunks for x in ch]
        assert len(chunk) >= 8
        scores, energies, _m, n_sims = S._sweep_worker(chunk)
        assert n_sims == len(chunk) * 9
        n_cells = n_moved = 0
        for (pk, a, d, h, ai, di, si_, lv), oi in chunk:
            got_s = scores[(pk, oi)]
            got_e = energies[(pk, oi)]
            for k, (s0, s1) in enumerate(_NINE):
                ivs = (ai, di, si_)
                both = direct(ivs, opps[oi], s0, s1, pol0, pogodives_dp)
                assert (got_s[k], got_e[k]) == (
                    both.pvpoke_score(0), both.energy_remaining[0]), (
                    mode, ivs, opps[oi], (s0, s1))
                focal_only = direct(ivs, opps[oi], s0, s1, pol0, pvpoke_dp)
                n_moved += focal_only.pvpoke_score(0) != got_s[k]
                n_cells += 1
        assert n_cells >= 72
        assert n_moved >= floor, (mode, n_moved)


def test_tier_key_never_aliases_pogodives():
    """sweep_cache.normalize_policy_for_pair aliased a pogodives column to
    the pvpoke one unless a Cramorant was on either side. U1 makes the
    tier differ for non-Cramorant pairs too. Positive control: Great 1v0,
    Registeel vs Lickitung (tests/test_pogodives.py pair 1) scores 772
    under pvpoke and 704 under pogodives (Lickitung throws Body Slam
    instead of fainting holding it). Pre-fix: the key normalized to
    'pvpoke'. The tier's tag is now 'pogodives_both' (the strat on both
    seats; tests/test_pogodives.py)."""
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
        'pogodives', 'Registeel', 'Lickitung') == 'pogodives_both'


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
