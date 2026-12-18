"""Differential pin: the sweep's dense-plane merge (``_sweep_merge_dense`` /
``_sweep_finish_dense``, every sweep without capture_metrics) returns what
the per-cell dict fan-out returns (``_sweep_merge`` / ``_sweep_finish``,
still the capture_metrics path): the same per-IV results, compared by
``repr`` so int/float types, float bits and every dict's key order count,
the same canonical score and energy lists, and the same sims.

The two paths run the same in-process production sweep, once with
capture_metrics off (dense) and once on (dicts; its extra per_opp_<metric>
keys are dropped before comparing). Cases: no cache, with an opponent
duplicate (the opponent dedup's column copy) and a signature-dedup merge;
a partial cache hit (missing columns simmed as Python ints, hit columns
read back as floats, in one per_opp dict); and want_results=False, which
returns None for the results on the dense path. Output-neutral change:
there is no pre-fix value; the old path is the reference.
"""
import os

import pytest

from tests.conftest import load_deep_dive

load_deep_dive()

from deep_dive_lib import sweep  # noqa: E402
from deep_dive_logging import init_logger  # noqa: E402
from gopvpsim.data import get_default_moveset  # noqa: E402
import sweep_cache  # noqa: E402

LEAGUE = 'great'
NINE = [(a, b) for a in range(3) for b in range(3)]
OPPS = ['Cramorant', 'Quagsire (Shadow)', 'Electrode (Hisuian)',
        'Malamar (Shadow)', 'Cramorant']
METRICS = tuple('per_opp_' + m for m in sweep._METRIC_NAMES)


def _sweep(opps, metrics, **kw):
    fast, charged = get_default_moveset('Malamar', league=LEAGUE)
    msets = [(f, list(c)) for f, c in
             (get_default_moveset(o, league=LEAGUE) for o in opps)]
    p = sweep._sweep_prepare('Malamar', fast, list(charged), LEAGUE, False,
                             opps, msets, NINE, capture_energy=True,
                             capture_metrics=metrics, **kw)
    if p.chunks:
        sweep._sweep_worker_init(*p.initargs)
        for chunk in p.chunks:
            sweep._sweep_merge(p, sweep._sweep_worker(chunk))
    return sweep._sweep_finish(p), p


def _plain(ret):
    results, n, scores, meta, energy = ret
    if results is not None:
        results = [{k: v for k, v in r.items() if k not in METRICS}
                   for r in results]
    return results, n, scores, meta, energy


@pytest.fixture(autouse=True)
def _log():
    init_logger('sweep-dense-merge', LEAGUE, log_file=os.devnull)


def test_dense_equals_dict_fanout_no_cache():
    sub = list(range(0, 4096, 61))
    dense, p = _sweep(OPPS, False, use_sweep_cache=False, iv_subset=sub)
    ref, _ = _sweep(OPPS, True, use_sweep_cache=False, iv_subset=sub)
    assert p.planes is not None             # the dense path ran
    assert p.dups_of_rep                    # opponent dedup copied a column
    assert len(dense[2]) == len(sub) * 9 * len(OPPS) and dense[1] > 0
    assert repr(dense) == repr(_plain(ref))
    lean, _ = _sweep(OPPS, False, use_sweep_cache=False, iv_subset=sub,
                     want_results=False)
    assert lean[0] is None and lean[1:] == dense[1:]


def test_dense_equals_dict_fanout_partial_cache_hit(tmp_path, monkeypatch):
    fl = dict(iv_floor=(13, 14, 14), use_sweep_cache=True)
    outs = []
    for metrics in (False, True):
        monkeypatch.setattr(sweep_cache, 'CACHE_DIR',
                            tmp_path / f'sweep{metrics}')
        _sweep(OPPS[:2], True, **fl)        # the same warm columns
        ret, p = _sweep(OPPS, metrics, **fl)
        assert p.cached_cols and p.missing_ois
        outs.append(ret)
    dense, ref = outs
    types = {type(v) for r in dense[0] for v in r['per_opp'].values()}
    assert types == {int, float}            # simmed ints beside hit floats
    assert repr(dense) == repr(_plain(ref))
