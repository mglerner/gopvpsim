"""Form changers: every shortcut path against fresh every-call fights.

The form-changing species (Aegislash, Morpeko, Cramorant, Mimikyu, Minior)
are where the engine's shortcuts are gated off or least proven: the TTL memo
is off for any pair with a form change, the early wait is admitted per form
trigger, a form change rebuilds the frozen DP caches mid-battle, and the
sweep's joint bait/no-bait task copies scores across a form change. An
optimization that widens a shortcut to these pairs must keep every outcome.

The reference is always the slowest honest path: a FRESH pair built with
``BattlePokemon.from_pokemon`` for every single fight and
``simulate(..., debug=True)``, which turns the early wait off everywhere so
every decision is a real policy call. Compared against it:

* the sweep worker's way of fighting: one pair from
  ``deep_dive_lib.sweep.build_battle_pair`` reused across the 9 shield cells,
  all from one shared opening (every ordered pair of form changers, so both
  seats; bait, no-bait, an energy lead, and the pogodives tier where it
  applies);
* whole sweeps: ``iv_sweep_batch`` over a bait sweep and its no-bait twin
  (the joint task) for each form changer as the focal, with form changers
  among the opponents, signature dedup on and off.

Every comparison asserts the fights are non-trivial: scores vary, both
winners occur, and forms actually change.
"""
import functools
import multiprocessing

import pytest

from tests.conftest import load_deep_dive

load_deep_dive()
from deep_dive_lib import sweep                                 # noqa: E402

from gopvpsim.battle import (BattlePokemon, pogodives_dp,       # noqa: E402
                             pvpoke_dp, simulate)
from gopvpsim.data import get_default_moveset                     # noqa: E402
from gopvpsim.moves import get_moves, parse_types                # noqa: E402
from gopvpsim.pokemon import (LEAGUE_CAPS, Pokemon,              # noqa: E402
                              get_pokemon_entry, pvpoke_default_ivs)

LEAGUE = 'great'
CP = LEAGUE_CAPS[LEAGUE]
ALL9 = [(a, b) for a in range(3) for b in range(3)]
FORM_CHANGERS = ['Aegislash (Shield)', 'Morpeko (Full Belly)', 'Cramorant',
                 'Mimikyu', 'Minior (Core)']
RESERVE = max(0, multiprocessing.cpu_count() - 4)
NOBAIT = functools.partial(pvpoke_dp, bait_shields=False)
NOBAIT_PD = functools.partial(pogodives_dp, bait_shields=False)


@pytest.fixture(autouse=True)
def _workers_read_the_pinned_cache(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


def _moves(species):
    fast_db, charged_db = get_moves()
    f, c = get_default_moveset(species, LEAGUE, shadow=False)
    return fast_db[f], [charged_db[x] for x in c]


def _lead(species, mult):
    fm, cms = _moves(species)
    return min(mult * fm.get('energyGain', 0),
               max(0, 100 - min(c['energy'] for c in cms)))


def _fresh(species, ivs, shields, energy=0, level=None):
    fm, cms = _moves(species)
    if level is None:
        pk = Pokemon.at_best_level(species, *ivs, league=LEAGUE)
    else:
        b = get_pokemon_entry(species)['baseStats']
        pk = Pokemon(species, b['atk'], b['def'], b['hp'], *ivs, level)
    return BattlePokemon.from_pokemon(
        pk, dict(fm), [dict(c) for c in cms], shields=shields,
        initial_energy=energy, league_cp=CP)


def _side(species, ivs, energy=0):
    pk = Pokemon.at_best_level(species, *ivs, league=LEAGUE)
    mon = get_pokemon_entry(species)
    fm, cms = _moves(species)
    return sweep.BattleSide(species, tuple(parse_types(mon)), pk.atk,
                            pk.def_, pk.hp, False, fm, cms, mon, tuple(ivs),
                            pk.level, energy)


def _outcome(r):
    return (r.winner, r.pvpoke_score(0), r.pvpoke_score(1), r.turns,
            tuple(r.hp_remaining), tuple(r.energy_remaining),
            tuple(r.shields_remaining))


# (policy name, focal policy, focal energy-lead multiple)
VARIANTS = [('bait', pvpoke_dp, 0), ('nobait', NOBAIT, 0),
            ('bait_e1', pvpoke_dp, 1), ('nobait_e2', NOBAIT, 2)]
IVS = [((0, 15, 15), (15, 15, 15)), ((4, 12, 9), (2, 14, 13))]


def _matrix(pairs, variants):
    """Returns ({key: reused outcome}, {key: fresh outcome}, n form changes
    seen on the fresh side)."""
    reused, fresh, n_changes = {}, {}, 0
    for f, o in pairs:
        for ivs_f, ivs_o in IVS:
            for name, pol, mult in variants:
                e = _lead(f, mult)
                bp0, bp1 = sweep.build_battle_pair(
                    _side(f, ivs_f, e), _side(o, ivs_o), CP)
                opening = {}
                for cell in ALL9:
                    bp0.reset_for_battle(cell[0], opponent=bp1)
                    bp1.reset_for_battle(cell[1], opponent=bp0)
                    r = simulate(bp0, bp1, charged_policy_0=pol,
                                 charged_policy_1=pvpoke_dp, opening=opening)
                    key = (f, o, ivs_f, name, cell)
                    reused[key] = _outcome(r) + (bp0._form_idx, bp1._form_idx)
                    p0 = _fresh(f, ivs_f, cell[0], e)
                    p1 = _fresh(o, ivs_o, cell[1])
                    r = simulate(p0, p1, charged_policy_0=pol,
                                 charged_policy_1=pvpoke_dp, debug=True)
                    fresh[key] = _outcome(r) + (p0._form_idx, p1._form_idx)
                    n_changes += (p0._form_idx != 0) + (p1._form_idx != 0)
    return reused, fresh, n_changes


def _assert_non_trivial(fresh, n_changes):
    scores = [v[1] for v in fresh.values()]
    assert len(set(scores)) >= 20
    assert {v[0] for v in fresh.values()} >= {0, 1}
    assert n_changes > 0


def test_reused_worker_pairs_match_fresh_every_call_fights():
    pairs = [(a, b) for a in FORM_CHANGERS for b in FORM_CHANGERS]
    reused, fresh, n = _matrix(pairs, VARIANTS)
    _assert_non_trivial(fresh, n)
    bad = [k for k in fresh if reused[k] != fresh[k]]
    assert not bad, bad[:5]


def test_pogodives_tier_reused_pairs_match_fresh_fights():
    """Cramorant's pogodives tier, both seats against every form changer."""
    variants = [('pd_bait', pogodives_dp, 0), ('pd_nobait', NOBAIT_PD, 1)]
    pairs = ([('Cramorant', o) for o in FORM_CHANGERS + ['Medicham']]
             + [(f, 'Cramorant') for f in FORM_CHANGERS])
    reused, fresh, n = _matrix(pairs, variants)
    _assert_non_trivial(fresh, n)
    bad = [k for k in fresh if reused[k] != fresh[k]]
    assert not bad, bad[:5]


# ---------------------------------------------------------------------------
# Whole sweeps, form changer as the focal
# ---------------------------------------------------------------------------

SWEEP_CASES = {
    'aegislash': ('Aegislash (Shield)', ['Cramorant', 'Malamar', 'Mimikyu'],
                  ('pvpoke', 'pvpoke:nobait'), (13, 14, 14)),
    'morpeko': ('Morpeko (Full Belly)', ['Aegislash (Shield)', 'Talonflame',
                                         'Azumarill'],
                ('pvpoke:e1', 'pvpoke:nobait:e1'), (13, 13, 14)),
    'mimikyu': ('Mimikyu', ['Morpeko (Full Belly)', 'Skarmory', 'Medicham'],
                ('pvpoke', 'pvpoke:nobait'), (14, 13, 13)),
    'minior': ('Minior (Core)', ['Cramorant', 'Azumarill', 'Mimikyu'],
               ('pvpoke', 'pvpoke:nobait'), (13, 14, 14)),
    'cramorant_pd': ('Cramorant', ['Aegislash (Shield)', 'Medicham',
                                   'Sableye (Shadow)'],
                     ('pvpoke:pogodives', 'pvpoke:nobait:pogodives'),
                     (14, 14, 13)),
}


def _reference_sweep(species, opponents, mode, metas):
    parts = mode.split(':')
    pd = 'pogodives' in parts
    bait = 'nobait' not in parts
    mult = next((int(p[1:]) for p in parts
                 if p[:1] == 'e' and p[1:].isdigit()), 0)
    pol = {(False, True): pvpoke_dp, (False, False): NOBAIT,
           (True, True): pogodives_dp, (True, False): NOBAIT_PD}[(pd, bait)]
    e = _lead(species, mult)
    opps = []
    for name in opponents:
        sp, sh = ((name[:-9], True) if name.endswith(' (Shadow)')
                  else (name, False))
        ivs = pvpoke_default_ivs(sp, league=LEAGUE, shadow=sh)[1:]
        pk = Pokemon.at_best_level(sp, *ivs, league=LEAGUE, shadow=sh)
        fm, cms = (lambda fc: (get_moves()[0][fc[0]],
                               [get_moves()[1][c] for c in fc[1]]))(
            get_default_moveset(sp, LEAGUE, shadow=sh))
        opps.append((pk, fm, cms))
    out = []
    for a, d, s, lv, *_ in metas:
        for si, (s0, s1) in enumerate(ALL9):
            for opk, ofm, ocms in opps:
                p0 = _fresh(species, (a, d, s), s0, e, level=lv)
                p1 = BattlePokemon.from_pokemon(
                    opk, dict(ofm), [dict(c) for c in ocms], shields=s1,
                    league_cp=CP)
                # The pogodives tier plays the strat on both seats.
                r = simulate(p0, p1, charged_policy_0=pol,
                             charged_policy_1=pogodives_dp if pd else pvpoke_dp,
                             debug=True)
                out.append((round(r.pvpoke_score(0)), r.energy_remaining[0]))
    return out


@pytest.mark.parametrize('case', sorted(SWEEP_CASES))
@pytest.mark.parametrize('dedup', [True, False])
def test_batched_twin_sweeps_match_fresh_fights(case, dedup):
    species, opponents, modes, floor = SWEEP_CASES[case]
    fast, charged = get_default_moveset(species, LEAGUE)

    def call(mode):
        return dict(species=species, fast_id=fast, charged_ids=list(charged),
                    league=LEAGUE, shadow=False, opponents=opponents,
                    opp_movesets=[get_default_moveset(
                        o[:-9] if o.endswith(' (Shadow)') else o, LEAGUE,
                        shadow=o.endswith(' (Shadow)')) for o in opponents],
                    shield_scenarios=ALL9, opp_iv_mode=mode, iv_floor=floor,
                    reserve_cpus=RESERVE, signature_dedup=dedup,
                    capture_energy=True)

    got = sweep.iv_sweep_batch([call(m) for m in modes])
    for mode, (_res, _n, scores, meta, energy) in zip(modes, got):
        assert len(meta) >= 8
        ref = _reference_sweep(species, opponents, mode, meta)
        assert list(zip(scores, energy)) == ref, (case, mode)
        assert len({s for s, _ in ref}) >= 5
    assert got[0][3] == got[1][3]
