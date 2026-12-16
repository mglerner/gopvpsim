"""The mirror slayer on the dive's analysis tier (PLAN2 A3).

``deep_dive.py --analysis-tier`` reaches the slayer: ``policy_tier`` goes
through ``iterative_slayer_discovery`` -> ``slayer_worker_init`` ->
``sweep.tier_policies(tier, True)``, so a strat-analysis dive's mirror
battles run ``pogodives_dp`` on BOTH seats, like its analysis sweep.
``slayer_cache.compute_cache_key`` gains ``policy_tier`` keyed like
``mechanics``: the base value 'pvpoke' contributes nothing, so every
existing slayer cache key is unchanged and the PvPoke-tier slayer hands
``pvpoke_dp`` to both seats exactly as before.

FAILING-FIRST: before this, ``slayer_worker_init`` took no tier and the
worker hard-coded ``pvpoke_dp`` x2, so a strat-analysis dive's slayer
played the PvPoke tier (e.g. Malamar 0/15/15 vs 15/15/15 scored
``(714, 328, 369, 328, 728)``, the PvPoke row, where both-seat strat play
scores ``(525, 328, 369, 328, 728)``).
"""
import ast
from pathlib import Path

from tests.conftest import load_deep_dive

REPO = Path(__file__).resolve().parents[1]
dd = load_deep_dive()            # puts scripts/ on sys.path, injects metadata

import deep_dive_slayer as DS                         # noqa: E402
from slayer_cache import compute_cache_key            # noqa: E402

from gopvpsim.battle import pogodives_dp, pvpoke_dp, simulate   # noqa: E402
from gopvpsim.data import load_gamemaster             # noqa: E402
from gopvpsim.moves import get_moves, parse_types     # noqa: E402
from gopvpsim.pokemon import LEAGUE_CAPS, Pokemon     # noqa: E402

SPECIES = 'Malamar'
LEAGUE = 'great'
FAST = 'PSYWAVE'                      # PvPoke's GL default moveset
CHARGED = ['SUPER_POWER', 'FOUL_PLAY']
SCENARIOS = [(0, 0), (1, 1), (2, 2), (0, 1), (1, 0)]
FOCALS = [(0, 15, 15), (15, 15, 15), (4, 14, 15), (15, 0, 0)]
OPPS = [(0, 15, 15), (15, 15, 15)]


def _prof(ivs):
    """A slayer focal row: (profile_key, atk, def, hp, a, d, s, lv)."""
    a, d, s = ivs
    p = Pokemon.at_best_level(SPECIES, a, d, s, league=LEAGUE)
    pk = (round(p.atk, 4), round(p.def_, 4), int(p.hp))
    return (pk, p.atk, p.def_, p.hp, a, d, s, p.level)


def _init(**kw):
    gm = load_gamemaster()
    mon = next(m for m in gm['pokemon'] if m['speciesName'] == SPECIES)
    fdb, cdb = get_moves()
    DS.slayer_worker_init(
        SPECIES, parse_types(mon), LEAGUE_CAPS[LEAGUE], False,
        dict(fdb[FAST]), [dict(cdb[c]) for c in CHARGED], SCENARIOS,
        focal_mon=mon, **kw)


def _worker(**kw):
    _init(**kw)
    chunk = [_prof(v) for v in FOCALS]
    opps = [(i, _prof(v)[1:]) for i, v in enumerate(OPPS)]
    out = DS.slayer_iter_worker((chunk, opps))
    return {(f, oi): out[(_prof(f)[0], oi)]
            for f in FOCALS for oi in range(len(OPPS))}


def _direct(focal, opp, policy):
    row = []
    for s0, s1 in SCENARIOS:
        bp0 = dd.make_battle_pokemon(SPECIES, FAST, CHARGED, LEAGUE, s0,
                                     *focal)
        bp1 = dd.make_battle_pokemon(SPECIES, FAST, CHARGED, LEAGUE, s1,
                                     *opp)
        res = simulate(bp0, bp1, charged_policy_0=policy,
                       charged_policy_1=policy)
        row.append(round(res.pvpoke_score(0)))
    return tuple(row)


def test_strat_tier_worker_plays_both_seat_strat():
    """policy_tier='pogodives': every worker cell equals the direct
    both-seat pogodives_dp sim, and some cells differ from the PvPoke
    tier (pre-fix the worker returned the PvPoke rows for every tier)."""
    strat = _worker(policy_tier='pogodives')
    pvp = _worker(policy_tier='pvpoke')
    assert len(strat) == len(FOCALS) * len(OPPS) == 8
    for (f, oi), row in strat.items():
        assert row == _direct(f, OPPS[oi], pogodives_dp), (f, OPPS[oi])
    n_diff = sum(strat[k] != pvp[k] for k in strat)
    assert n_diff >= 3, n_diff       # MEASURED 6 of 8 when this landed
    # The named pre-fix cell (module docstring).
    key = ((0, 15, 15), 1)
    assert pvp[key] == (714, 328, 369, 328, 728)
    assert strat[key] == (525, 328, 369, 328, 728)


def test_pvpoke_tier_hands_pvpoke_dp_to_both_seats(monkeypatch):
    """The default and 'pvpoke' pass the very pvpoke_dp object on both
    seats (the pre-change worker's literal), so PvPoke-tier slayer output
    cannot move; 'pogodives' passes pogodives_dp on both."""
    seen = []

    class _R:
        def pvpoke_score(self, _i):
            return 500

    def fake(p0, p1, **kw):
        seen.append((kw['charged_policy_0'], kw['charged_policy_1']))
        return _R()

    monkeypatch.setattr(DS, 'simulate', fake)
    for kw, want in (({}, pvpoke_dp), ({'policy_tier': 'pvpoke'}, pvpoke_dp),
                     ({'policy_tier': 'pogodives'}, pogodives_dp)):
        seen.clear()
        _init(**kw)
        DS.slayer_iter_worker(([_prof(FOCALS[0])], [(0, _prof(OPPS[0])[1:])]))
        assert len(seen) == len(SCENARIOS)
        assert all(a is want and b is want for a, b in seen), kw


def test_discovery_threads_the_tier_into_the_worker_state(monkeypatch):
    """iterative_slayer_discovery hands policy_tier to slayer_worker_init
    (the pool is faked: the initializer runs in-process on the init args
    the discovery built, and every chunk scores 500)."""
    got = []

    def fake_pool(n, init, init_args, worker, worker_args):
        init(*init_args)
        got.append(DS._slayer_state['policy_tier'])
        for chunk, opps in worker_args:
            yield {(row[0], oi): (500,) * len(SCENARIOS)
                   for row in chunk for oi, _ in opps}

    monkeypatch.setattr(DS, 'pool_imap_unordered', fake_pool)
    for tier in ('pogodives', 'pvpoke'):
        got.clear()
        res = DS.iterative_slayer_discovery(
            SPECIES, LEAGUE, False, FAST, CHARGED, SCENARIOS, (15, 15, 15),
            max_rounds=1, iv_floor=(14, 14, 14), policy_tier=tier)
        assert 'error' not in res
        assert got == [tier]
    got.clear()
    DS.iterative_slayer_discovery(
        SPECIES, LEAGUE, False, FAST, CHARGED, SCENARIOS, (15, 15, 15),
        max_rounds=1, iv_floor=(14, 14, 14))
    assert got == ['pvpoke']


SLAYER_BASE = dict(
    species='Azumarill', league='great', shadow=False,
    fast_move={'moveId': 'BUBBLE'},
    charged_moves=[{'moveId': 'ICE_BEAM'}, {'moveId': 'PLAY_ROUGH'}],
    base_stats={'atk': 112, 'def': 152, 'hp': 225})


def test_base_tier_keys_are_the_pre_change_keys():
    """Existing (PvPoke) slayer cache keys are unchanged: the literals are
    compute_cache_key at the parent commit (MEASURED from its source)."""
    full = dict(shield_scenarios=[(0, 0), (1, 1)], iv_floor=(1, 2, 3),
                focal_max_level=51)
    for kw, want in (({}, 'Azumarill_great_73e7256c744d'),
                     (full, 'Azumarill_great_ea913d68a29c')):
        for tier in ({}, {'policy_tier': 'pvpoke'}, {'policy_tier': None}):
            assert compute_cache_key(**SLAYER_BASE, **kw, mechanics='new',
                                     **tier) == want, (kw, tier)


def test_strat_tier_key_is_distinct():
    base = compute_cache_key(**SLAYER_BASE, mechanics='new')
    strat = compute_cache_key(**SLAYER_BASE, mechanics='new',
                              policy_tier='pogodives')
    assert strat != base
    assert strat.startswith('Azumarill_great_')


def test_deep_dive_hands_its_analysis_tier_to_every_slayer_site():
    """Both slayer calls (L50 and the best-buddy L51 re-convergence) and
    the disk-cache key pass policy_tier=analysis_tier, and the cache's
    sidecar scenario names the strat tier. Scanned with ast (see
    test_dive_worker_form_change for the mechanics twin)."""
    tree = ast.parse((REPO / 'scripts' / 'deep_dive.py').read_text())
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name)]

    def passes_tier(call):
        kw = {k.arg: k.value for k in call.keywords}
        v = kw.get('policy_tier')
        return isinstance(v, ast.Name) and v.id == 'analysis_tier'

    slayer = [c for c in calls if c.func.id == 'iterative_slayer_discovery']
    keys = [c for c in calls if c.func.id == 'compute_cache_key']
    caches = [c for c in calls if c.func.id == 'SlayerCache']
    assert len(slayer) >= 2 and len(keys) >= 1 and len(caches) >= 1
    for c in slayer + keys:
        assert passes_tier(c), f'line {c.lineno} drops the analysis tier'
    for c in caches:
        scen = ast.dump(next(k.value for k in c.keywords
                             if k.arg == 'scenario'))
        assert 'normalize_policy_for_pair' in scen and 'analysis_tier' in scen
