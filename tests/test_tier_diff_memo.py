"""The tier diff is computed once per grid pair and reused.

A dive diffs the same two-tier grid pairs for the blob's
``state['tier_diff']``, the sandbox links, the ``strat_summary.json``
sidecar and each page rendered in its process (page keys re-index the
movesets; the grids are the dive's own lists). ``tier_diff`` keeps each
pair's result by the identity of its grids, so those callers share one
computation. This file pins that the shared results equal a fresh
computation (and the sidecar equals its pre-memo formula), that every
caller gets its own copy, and that the second and later callers compute
nothing (pre-memo: one full diff per call, 3 for the three callers below).
"""
import copy

import numpy as np

from tests.conftest import load_deep_dive

load_deep_dive()                              # scripts/ on sys.path
from deep_dive_lib import tier_diff as T      # noqa: E402
from deep_dive_rendering import score_key     # noqa: E402

N_IV, OPPONENTS = 13, ['Malamar', 'Azumarill', 'Registeel', 'Malamar (Shadow)']
SCEN = [(a, b) for a in range(3) for b in range(3)]
MODES = ['pvpoke', 'pvpoke:pogodives', 'pvpoke:nobait',
         'pvpoke:nobait:pogodives']


def _state(seed=3):
    rng = np.random.default_rng(seed)
    size = N_IV * len(SCEN) * len(OPPONENTS)
    mds = []
    for _ in range(2):
        scores, energy = {}, {}
        for m in MODES:
            g = rng.integers(200, 800, size)
            if m.endswith('pogodives'):
                # the strat tier differs from its twin on a few cells
                base = scores[m.rsplit(':', 1)[0]]
                g = np.array(base)
                flip = rng.random(size) < 0.1
                g[flip] = rng.integers(200, 800, flip.sum())
            scores[m] = g.tolist()
            energy[m] = rng.integers(0, 3, size).tolist()
        mds.append({'scores': scores, 'energy': energy})
    return {'moveset_data': mds, 'opp_iv_modes': MODES,
            'shield_scenarios': SCEN, 'opponent_names': OPPONENTS,
            'species': 'Malamar', 'league': 'great', 'shadow': False,
            'analysis_mode': 'pvpoke:pogodives', 'strat_seats': 'both',
            'bake_stamp': 'x'}


def _count(monkeypatch):
    calls = []
    real = T._pair_compute

    def counting(*a):
        calls.append(a)
        return real(*a)
    monkeypatch.setattr(T, '_pair_compute', counting)
    monkeypatch.setattr(T, '_PAIR_MEMO', {})
    return calls


def _fresh_tier_diff(state):
    scores, energy = T.state_grids(state)
    mi = T.mirror_opp_idxs(state['species'], state['opponent_names'])
    return {pk: T._pair_compute(scores[pk], scores[sk], energy.get(pk),
                                energy.get(sk), len(SCEN), len(OPPONENTS),
                                mi)[0]
            for pk, sk in T.tier_pairs(scores)}


def _pre_memo_strat_summary(state):
    """strat_summary's per-key fields as computed before the memo."""
    scores, _ = T.state_grids(state)
    td = _fresh_tier_diff(state)
    out = {}
    for pk, sk in T.tier_pairs(scores):
        p_tot = T._grid(scores[pk], len(SCEN), len(OPPONENTS)).sum(
            axis=(1, 2))
        s_tot = T._grid(scores[sk], len(SCEN), len(OPPONENTS)).sum(
            axis=(1, 2))
        e = td[pk]
        out[pk] = (sum(e['n']), sum(e['up']), sum(e['down']), e['rank1'],
                   e['rank1Wins'], e['mirrorDown'],
                   T.spearman(p_tot, s_tot))
    return out


def test_callers_share_one_diff_per_pair(monkeypatch):
    state = _state()
    calls = _count(monkeypatch)
    want = _fresh_tier_diff(state)
    n_pairs = len(want)
    assert n_pairs == 4 and any(any(e['n']) for e in want.values())
    calls.clear()
    td = T.state_tier_diff(state)                 # the blob's field
    assert len(calls) == n_pairs and td == want
    side = T.strat_summary(state)                 # the sidecar
    td2 = T.state_tier_diff(state)                # the sandbox links
    # a page of moveset 1 alone: page-local index 0, the same grid lists
    md = state['moveset_data'][1]
    page = {score_key(0, m): md['scores'][m] for m in MODES}
    page_e = {score_key(0, m): md['energy'][m] for m in MODES}
    page_td = T.tier_diff(page, page_e, len(SCEN), len(OPPONENTS),
                          T.mirror_opp_idxs('Malamar', OPPONENTS))
    assert len(calls) == n_pairs                  # pre-memo: 3 * n_pairs
    assert td2 == want
    assert page_td == {k.replace('1_', '0_', 1): v for k, v in want.items()
                       if k.startswith('1_')}
    pre = _pre_memo_strat_summary(state)
    got = {k: (s['n'], s['up'], s['down'], s['rank1'], s['rank1Wins'],
               s['mirrorDown'], s['avgScoreSpearman'])
           for k, s in side['keys'].items()}
    assert got == pre


def test_each_caller_gets_its_own_copy(monkeypatch):
    state = _state()
    _count(monkeypatch)
    a = T.state_tier_diff(state)
    snapshot = copy.deepcopy(a)
    for e in a.values():
        e['n'][0] = -1
        e['rank1']['pvpoke'] = -1
    assert T.state_tier_diff(state) == snapshot


def test_new_grid_objects_are_recomputed(monkeypatch):
    state = _state()
    calls = _count(monkeypatch)
    T.state_tier_diff(state)
    n0 = len(calls)
    # a copy of the state holds new lists: recomputed, from its own values
    st = copy.deepcopy(state)
    g = st['moveset_data'][0]['scores']['pvpoke:pogodives']
    g[:len(SCEN) * len(OPPONENTS)] = [1000] * (len(SCEN) * len(OPPONENTS))
    got = T.state_tier_diff(st)
    assert len(calls) == 2 * n0
    assert got == _fresh_tier_diff(st) != _fresh_tier_diff(state)
    assert got['0_pvpoke']['rank1']['pogodives'] == 0


def test_the_memo_is_bounded(monkeypatch):
    _count(monkeypatch)
    monkeypatch.setattr(T, '_PAIR_MEMO_CAP', 3)
    for seed in range(4):
        T.state_tier_diff(_state(seed))
    assert len(T._PAIR_MEMO) == 3
