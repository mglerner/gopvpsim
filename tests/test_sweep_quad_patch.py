"""Differential pin: the quad task's strat-tier results sent as patches.

``sweep._sweep_worker_quad_patch`` returns the two pogodives-tier results
of a quad (``_sweep_worker_quad``) as patches over the matching PvPoke
result (only the cells not copied from that result's battle), and the
parent applies them (``sweep._sweep_merge_rows``): over the PvPoke row
arrays on the dense-plane path, by rebuilding the result dicts otherwise.
Contract: every value equals the full quad's and the four unshared
sweeps'. FAILING-FIRST: before the change ``_sweep_worker_quad_patch`` and
``_sweep_merge_rows`` did not exist (every quad sent four full results).
"""
import pytest

from tests.test_sweep_tier_quad import (     # noqa: F401  (fixture)
    CASES, LEAGUE, MODES, NINE, RESERVE, S, _in_process_chunk, _msets,
    _quad_formed, _workers_read_the_pinned_cache)

from gopvpsim.data import get_default_moveset          # noqa: E402


def _expand(full_row, patch):
    """The full result a patch stands for, over ``full_row``."""
    _kind, _b, cells, n = patch
    res, en, met = ({k: list(v) for k, v in d.items()} for d in full_row[:3])
    for k, si, sc, e, mt in cells:
        res[k][si] = sc
        en[k][si] = e
        if met:
            met[k][si] = mt
    return res, en, met, n


@pytest.mark.parametrize('metrics', [False, True])
def test_patch_rows_expand_to_the_quad_rows(monkeypatch, metrics):
    """Azumarill GL, top-3 IVs vs four opponents picked to part the tiers:
    the patch task's PvPoke rows are the quad's, and each patch expanded
    over its PvPoke row is the quad's strat row (scores, energies,
    metrics, sim count). The patches are non-trivial (some cells) and far
    smaller than a row (MEASURED 30 and 30 of 108 cells; the no-bait patch
    also carries the cells copied from the strat bait row)."""
    chunk = _in_process_chunk(monkeypatch, 'Azumarill',
                              ('Gligar', 'Hydreigon (Shadow)', 'Medicham',
                               'Cramorant'), 3)
    S._worker_state['capture_metrics'] = metrics
    quad = S._sweep_worker_quad(chunk)
    got = S._sweep_worker_quad_patch(chunk)
    assert len(got) == 4
    assert got[0] == quad[0] and got[1] == quad[1]
    n_cells = len(chunk) * len(NINE)
    assert n_cells == 108
    for k, b in ((2, 0), (3, 1)):
        assert got[k][0] == 'patch' and got[k][1] == b
        assert _expand(got[b], got[k]) == quad[k], k
        assert 1 <= len(got[k][2]) < 0.5 * n_cells, (k, len(got[k][2]))
    if metrics:
        assert quad[2][2] and all(v is not None
                                  for row in quad[2][2].values() for v in row)


def _calls(focal, dedup):
    opps, floor = CASES[focal]
    fast, charged = get_default_moveset(focal, LEAGUE)
    # capture_metrics off: the dense-plane merge, where a patch is
    # applied over the PvPoke row arrays.
    return [dict(species=focal, fast_id=fast, charged_ids=list(charged),
                 league=LEAGUE, shadow=False, opponents=list(opps),
                 opp_movesets=_msets(opps), shield_scenarios=NINE,
                 opp_iv_mode=m, iv_floor=floor, reserve_cpus=RESERVE,
                 capture_energy=True, signature_dedup=dedup,
                 use_sweep_cache=False)
            for m in MODES]


def _vals(ret):
    results, _n, scores, meta, energy = ret
    return results, scores, meta, energy


@pytest.mark.parametrize('focal', ['Azumarill', 'Cramorant'])
@pytest.mark.parametrize('dedup', [True, False])
def test_dense_patch_merge_matches_unshared_sweeps(focal, dedup,
                                                   monkeypatch):
    """Without capture_metrics, the quad's patched strat results (batch
    and background paths) equal four unshared iv_sweep calls, and the
    dense patch path really ran (its fan-out reused from the PvPoke
    prep)."""
    calls = _calls(focal, dedup)
    want = [S.iv_sweep(**kw) for kw in calls]
    n_diff = sum(a != b for a, b in zip(want[0][2], want[2][2]))
    assert n_diff >= 1, focal          # the tiers really part somewhere
    reused = []
    real = S._dense_scatter

    def spy(p, keys, sc, en, fan=None):
        if fan is not None and keys:
            reused.append(len(keys))
        return real(p, keys, sc, en, fan)

    monkeypatch.setattr(S, '_dense_scatter', spy)
    got = S.iv_sweep_batch(calls)
    _quad_formed(got)
    r, outs = S.background_sweeps(calls, [lambda x: x] * 4, lambda: 'ran')
    assert r == 'ran'
    _quad_formed(outs)
    for label, rets in (('batch', got), ('background', outs)):
        assert len(rets) == 4
        for mode, g, w in zip(MODES, rets, want):
            assert _vals(g) == _vals(w), (focal, dedup, label, mode)
    assert len(want[0][0]) >= 8 and len(set(want[0][2])) >= 10
    assert len(reused) >= 4, reused
