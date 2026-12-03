"""The sweep -> analysis hand-off: batched / background / memoized / cached
sweeps return what one plain ``iv_sweep`` call per sweep returns.

``iv_sweep`` itself is checked against one direct simulation per cell in
tests/test_hotpath_sweep_reference.py. A dive does not call it one sweep at
a time, though: the per-mode re-sweeps and the mirror population go through
``iv_sweep_batch`` (several sweeps on one task stream, a bait sweep and its
no-bait twin as one joint task per chunk), the Phase-2 sweeps can run
beside the slayer rounds through ``background_sweeps``, columns are shared
between sweeps through ``column_memo`` under --no-sweep-cache, and served
from the disk cache otherwise. Each of those is held here to "the same
values as sequential ``iv_sweep`` calls", over every field a sweep returns
except the sim count (an observer): the per-IV result dicts, the canonical
score / energy lists and the canonical IV metadata.
"""
import multiprocessing

import pytest

from tests.conftest import load_deep_dive

load_deep_dive()                     # puts scripts/ on sys.path
from deep_dive_lib import sweep      # noqa: E402
import sweep_cache                   # noqa: E402

from gopvpsim.data import get_default_moveset          # noqa: E402
from gopvpsim.pokemon import pvpoke_default_ivs        # noqa: E402

LEAGUE = 'great'
ALL9 = [(a, b) for a in range(3) for b in range(3)]
OPPONENTS = ['Azumarill', 'Medicham', 'Cramorant']
RESERVE = max(0, multiprocessing.cpu_count() - 4)


@pytest.fixture(autouse=True)
def _workers_read_the_pinned_cache(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


def _call(species='Tinkaton', mode='pvpoke', floor=(13, 14, 14), **kw):
    fast, charged = get_default_moveset(species, LEAGUE)
    c = dict(species=species, fast_id=fast, charged_ids=list(charged),
             league=LEAGUE, shadow=False, opponents=list(OPPONENTS),
             opp_movesets=[get_default_moveset(o, LEAGUE) for o in OPPONENTS],
             shield_scenarios=ALL9, opp_iv_mode=mode, iv_floor=floor,
             reserve_cpus=RESERVE)
    c.update(kw)
    return c


def _values(ret):
    results, _n_sims, scores, meta, energy = ret
    return results, scores, meta, energy


def _non_trivial(ret):
    results, scores, meta, _ = _values(ret)
    assert len(results) == len(meta) >= 8
    assert len(scores) == len(meta) * 9 * len(OPPONENTS)
    assert len(set(scores)) >= 10


# The twin pairs (bait + no-bait of one mode) run as joint tasks; the rest
# exercise the energy-lead and policy-tier axes and the metric capture.
BATCH = [
    _call(mode='pvpoke', capture_energy=True),
    _call(mode='pvpoke:nobait', capture_energy=True),
    _call(mode='rank1:e1', capture_energy=True, capture_metrics=True),
    _call(mode='rank1:nobait:e1', capture_energy=True, capture_metrics=True),
    _call(mode='pvpoke:pogodives'),
    _call(species='Aegislash (Shield)', mode='pvpoke', floor=(13, 14, 14)),
    _call(species='Aegislash (Shield)', mode='pvpoke:nobait',
          floor=(13, 14, 14)),
]


@pytest.fixture(scope='module')
def sequential():
    import os
    old = os.environ.get('GOPVPSIM_PIN_DATA_CACHE')
    os.environ['GOPVPSIM_PIN_DATA_CACHE'] = '1'
    try:
        out = [sweep.iv_sweep(**kw) for kw in BATCH]
    finally:
        if old is None:
            os.environ.pop('GOPVPSIM_PIN_DATA_CACHE', None)
    for r in out:
        _non_trivial(r)
    # The no-bait twins really differ from their bait sweeps somewhere
    # (else the joint path's copy-vs-resim split would go untested).
    assert out[0][2] != out[1][2] or out[5][2] != out[6][2]
    return out


def test_batch_matches_sequential_sweeps(sequential):
    batched = sweep.iv_sweep_batch(BATCH)
    assert len(batched) == len(BATCH)
    for i, (got, want) in enumerate(zip(batched, sequential)):
        assert _values(got) == _values(want), BATCH[i]['opp_iv_mode']


def test_batch_take_sees_each_full_result(sequential):
    kept = sweep.iv_sweep_batch(BATCH[:4], take=lambda r: (r[2], r[4]))
    assert kept == [(w[2], w[4]) for w in sequential[:4]]


def test_background_sweeps_match_sequential(sequential):
    def fn():
        # A pool phase of its own, as the slayer rounds are.
        return sweep.iv_sweep(**BATCH[5])

    r, outs = sweep.background_sweeps(BATCH[:5], [lambda x: x] * 5, fn)
    assert _values(r) == _values(sequential[5])
    assert len(outs) == 5
    for got, want in zip(outs, sequential[:5]):
        assert _values(got) == _values(want)


def test_column_memo_serves_equal_columns():
    """A column one sweep simmed is served to a later sweep with the same
    column key; the later sweep's values equal a memo-free run's."""
    a = _call(mode='pvpoke')
    ivs = [pvpoke_default_ivs(o, league=LEAGUE)[1:] for o in OPPONENTS]
    # Same opponents at the same IVs, reached through explicit opp_ivs.
    b = _call(mode='rank1', opp_ivs=[ivs[0], None, ivs[2]])
    memo = {}
    ra = sweep.iv_sweep(**a, column_memo=memo)
    assert memo
    rb = sweep.iv_sweep(**b, column_memo=memo)
    assert _values(ra) == _values(sweep.iv_sweep(**a))
    want_b = sweep.iv_sweep(**b)
    _non_trivial(want_b)
    assert _values(rb) == _values(want_b)


def test_disk_cache_cold_and_warm_match_uncached(sequential, tmp_path,
                                                 monkeypatch):
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', tmp_path / 'sweep')
    calls = [dict(kw, use_sweep_cache=True) for kw in BATCH]
    cold = [sweep.iv_sweep(**kw) for kw in calls]
    warm = sweep.iv_sweep_batch(calls)
    for c, w, ref in zip(cold, warm, sequential):
        assert _values(c) == _values(ref)
        assert _values(w) == _values(ref)
        assert w[1] == 0            # every column served from the cache
