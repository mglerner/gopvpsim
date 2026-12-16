"""strat_u1_dp, the "U1 alone" charged policy (PLAN2 E1; design:
docs/pogodives_strat_universal_rules.md): pvpoke_dp plus the universal
rule U1, with the Cramorant start-scenario sheet OFF. It is the "U" seat
of the Cramorant US / UP configs.

FAILING-FIRST RECORD: before E1 `strat_u1_dp` did not exist (every test
here fails on import), and the lab built the U seat by swapping the
focal's class for one whose `_pogodives` flag ignores writes
(userdata/lab/hold_bug/p4_cram/measure/runner.py:_NoSheetBP, copied
below). A wrapper policy that was not `_is_plain_dp` would also have
lost simulate()'s shared opening (the `opening` dict stayed {}; measured
1.06-1.10x slower on the Cramorant pages, p8_design CRITIQUE2 F5).
"""
import functools

import gopvpsim.battle as B
from gopvpsim.battle import (
    _has_pogodives_marker,
    _has_strat_u1_marker,
    _is_plain_dp,
    pogodives_dp,
    pogodives_shield,
    pvpoke_dp,
    simulate,
    strat_u1_dp,
)

from .test_strat_threat_override import _gl_mon


class _NoSheetBP(B.BattlePokemon):
    """BattlePokemon whose sheet flag can never turn on (the lab's U1-only
    focal, p4_cram/measure/runner.py)."""
    __slots__ = ()

    @property
    def _pogodives(self):
        return False

    @_pogodives.setter
    def _pogodives(self, value):
        pass


def _full(r):
    return (r.winner, r.turns, tuple(r.hp_remaining),
            tuple(r.energy_remaining), tuple(r.shields_remaining),
            r.pvpoke_score(0), r.pvpoke_score(1))


def _pols(base, bait):
    return base if bait else functools.partial(base, bait_shields=False)


# GL Cramorant (PvPoke default moveset) opponents: sheet-sensitive pool
# members (US != SS measured on each) and the mirror (sheet-exempt).
_CRAM_OPPS = ('Azumarill', 'Jellicent', 'Guzzlord', 'Lopunny', 'Cramorant')


def _seat(a, b, s0, s1):
    a.reset_for_battle(s0, b)
    b.reset_for_battle(s1, a)


def test_u1_only_equals_the_lab_class_swap_on_cramorant():
    """strat_u1_dp (focal) vs pogodives_dp (opponent) == the lab's US
    config (pogodives_dp focal with the sheet flag forced off), cell for
    cell, all 9 starts (incl. the sheet-less 2v0 / 2v1 rows), both baits,
    the mirror included. Non-trivial: US != SS on many of these cells."""
    n_cells = n_us_ne_ss = 0
    for opp in _CRAM_OPPS:
        a, b = _gl_mon('Cramorant'), _gl_mon(opp)
        for bait in (True, False):
            for si in range(9):
                s0, s1 = divmod(si, 3)
                _seat(a, b, s0, s1)
                us = simulate(a, b, charged_policy_0=_pols(strat_u1_dp, bait),
                              charged_policy_1=pogodives_dp)
                assert a._strat_universal and not a._pogodives
                a.__class__ = _NoSheetBP
                try:
                    _seat(a, b, s0, s1)
                    lab = simulate(a, b,
                                   charged_policy_0=_pols(pogodives_dp, bait),
                                   charged_policy_1=pogodives_dp)
                finally:
                    a.__class__ = B.BattlePokemon
                _seat(a, b, s0, s1)
                ss = simulate(a, b, charged_policy_0=_pols(pogodives_dp, bait),
                              charged_policy_1=pogodives_dp)
                assert _full(us) == _full(lab), (opp, bait, s0, s1)
                n_cells += 1
                n_us_ne_ss += _full(us) != _full(ss)
                if opp == 'Cramorant':
                    # Mirror: no sheet on either seat, so U == S.
                    assert _full(us) == _full(ss), (bait, s0, s1)
    assert n_cells == len(_CRAM_OPPS) * 18
    # Measured at E1: 38 of 90 (Azumarill 12, Jellicent 12, Guzzlord 12,
    # Lopunny 2, mirror 0). Floor below that.
    assert n_us_ne_ss >= 25, n_us_ne_ss


# Non-Cramorant pairs; Lickitung's side throws under U1 (pair 1), so the
# equality below covers cells where U1 fires.
_PAIRS = (('Azumarill', 'Medicham'), ('Registeel', 'Lickitung'),
          ('Swampert', 'Sableye'), ('Cramorant', 'Cramorant'))


def test_equals_pogodives_dp_without_a_sheet_row():
    """Where no side has a sheet row (non-Cramorant pairs, the mirror),
    strat_u1_dp on both seats IS pogodives_dp on both seats: full result
    and full logged timeline, all 9 starts, both baits."""
    import gopvpsim.battle as BB
    fired = []
    real = BB._strat_threat_override

    def spy(att, dfn):
        idx = real(att, dfn)
        if idx is not None:
            fired.append(att.species)
        return idx

    BB._strat_threat_override = spy
    try:
        n = 0
        for x, y in _PAIRS:
            a, b = _gl_mon(x), _gl_mon(y)
            for bait in (True, False):
                for si in range(9):
                    s0, s1 = divmod(si, 3)
                    _seat(a, b, s0, s1)
                    u = simulate(a, b, charged_policy_0=_pols(strat_u1_dp, bait),
                                 charged_policy_1=_pols(strat_u1_dp, bait),
                                 log=True)
                    _seat(a, b, s0, s1)
                    s = simulate(a, b,
                                 charged_policy_0=_pols(pogodives_dp, bait),
                                 charged_policy_1=_pols(pogodives_dp, bait),
                                 shield_policy_0=pogodives_shield,
                                 shield_policy_1=pogodives_shield, log=True)
                    assert u.timeline
                    assert (_full(u), u.timeline) == (_full(s), s.timeline), \
                        (x, y, bait, s0, s1)
                    n += 1
    finally:
        BB._strat_threat_override = real
    assert n == len(_PAIRS) * 18
    # Non-trivial: U1 threw in some of these battles (14 throws at E1).
    assert len(fired) >= 8, len(fired)


def test_plain_dp_and_shared_opening():
    """CRITIQUE2 fix 9: strat_u1_dp counts as a plain DP policy, so
    simulate() shares the opening; the shared opening changes no result
    (opening on == off), on a Cramorant and a non-Cramorant pair."""
    assert _is_plain_dp(strat_u1_dp)
    assert _is_plain_dp(functools.partial(strat_u1_dp, bait_shields=False))
    assert not _is_plain_dp(functools.partial(strat_u1_dp, mechanics='new'))
    assert _has_strat_u1_marker(strat_u1_dp)
    assert _has_strat_u1_marker(functools.partial(strat_u1_dp,
                                                  bait_shields=False))
    assert not _has_strat_u1_marker(pogodives_dp)
    assert not _has_strat_u1_marker(pvpoke_dp)
    assert not _has_pogodives_marker(strat_u1_dp)
    n_used = 0
    for x, y in (('Cramorant', 'Azumarill'), ('Registeel', 'Lickitung')):
        a, b = _gl_mon(x), _gl_mon(y)
        for bait in (True, False):
            pol = _pols(strat_u1_dp, bait)
            opening = {}
            for si in range(9):
                s0, s1 = divmod(si, 3)
                _seat(a, b, s0, s1)
                off = simulate(a, b, charged_policy_0=pol,
                               charged_policy_1=strat_u1_dp)
                _seat(a, b, s0, s1)
                on = simulate(a, b, charged_policy_0=pol,
                              charged_policy_1=strat_u1_dp, opening=opening)
                assert _full(on) == _full(off), (x, y, bait, s0, s1)
            # Pre-E1 (a non-plain wrapper) this dict stayed empty.
            n_used += bool(opening)
    assert n_used == 4, n_used
