"""The sweep's shared tasks: sim counts and the four-mode quad.

A bait sweep and its no-bait twin run as one joint task per chunk
(``sweep._sweep_worker_joint``), and a PvPoke-tier twin and its strat-tier
(``pogodives``) twin as one quad task (``sweep._sweep_worker_quad``): each
battle is simmed once and copied into every result it provably equals
(the bait and tier probes, battle._BAIT_PROBE / battle._TIER_PROBE).

Sim counts: each result's ``n_sims`` is the number of sims really run for
it, so the counts of a shared task add up to the calls to ``simulate``.
FAILING-FIRST: every result of a joint task reported the bait row's count,
and every result of a quad the same count too (re-sims never counted).
"""
import pytest

from tests.conftest import load_deep_dive

load_deep_dive()                     # puts scripts/ on sys.path
from deep_dive_lib import sweep as S     # noqa: E402

from gopvpsim.data import get_default_moveset          # noqa: E402

LEAGUE = 'great'
NINE = [(a, b) for a in range(3) for b in range(3)]


@pytest.fixture(autouse=True)
def _workers_read_the_pinned_cache(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


def _msets(opps):
    out = []
    for o in opps:
        shadow = o.endswith(' (Shadow)')
        f, c = get_default_moveset(o.replace(' (Shadow)', ''), LEAGUE,
                                   shadow=shadow)
        out.append((f, list(c)))
    return out


def _in_process_chunk(monkeypatch, focal, opps, n_top):
    """The pvpoke bait worker state of a small sweep, installed in this
    process, and all its pairs as one chunk."""
    monkeypatch.setattr(S, '_worker_state', {})
    fast, charged = get_default_moveset(focal, LEAGUE)
    meta = S.compute_iv_metadata(focal, LEAGUE, False)
    top = sorted(range(len(meta)),
                 key=lambda i: -meta[i]['stat_product'])[:n_top]
    p = S._sweep_prepare(focal, fast, list(charged), LEAGUE, False,
                         list(opps), _msets(opps), NINE,
                         opp_iv_mode='pvpoke', use_sweep_cache=False,
                         signature_dedup=False, iv_subset=sorted(top))
    S._sweep_worker_init(*p.initargs)
    return [x for ch in p.chunks for x in ch]


def _count_sims(monkeypatch):
    calls = [0]
    real = S.simulate

    def counted(*a, **kw):
        calls[0] += 1
        return real(*a, **kw)

    monkeypatch.setattr(S, 'simulate', counted)
    return calls


def test_joint_and_quad_count_real_sims_per_result(monkeypatch):
    """Azumarill GL, top-3 stat-product IVs (3 profiles) vs Gligar,
    shadow Hydreigon, Medicham and Cramorant, 9 starts: 108 bait sims. The
    bait result counts its 9 sims per pair; the others count only their
    re-sims; the counts add up to the calls to simulate(). Pre-fix
    (MEASURED): joint reported (108, 108) for 108 + 36 real sims, quad
    (108, 108, 108, 108) for 108 + 36 + 30 + 10 real sims. Floors below
    today's re-sim counts (36, 30, 10)."""
    chunk = _in_process_chunk(monkeypatch, 'Azumarill',
                              ('Gligar', 'Hydreigon (Shadow)', 'Medicham',
                               'Cramorant'), 3)
    n_bait = len(chunk) * 9
    assert n_bait == 108
    calls = _count_sims(monkeypatch)
    joint = S._sweep_worker_joint(chunk)
    counts = [r[3] for r in joint]
    assert sum(counts) == calls[0]
    assert counts[0] == n_bait
    assert 24 <= counts[1] < n_bait, counts

    calls[0] = 0
    quad = S._sweep_worker_quad(chunk)
    counts = [r[3] for r in quad]
    assert sum(counts) == calls[0]
    assert counts[0] == n_bait
    assert 24 <= counts[1] < n_bait, counts
    assert 20 <= counts[2] < n_bait, counts
    assert 5 <= counts[3] < n_bait, counts


# ---------------------------------------------------------------------------
# The quad: four modes from one task, equal to four unshared sweeps
# ---------------------------------------------------------------------------

import multiprocessing       # noqa: E402

import sweep_cache           # noqa: E402
from cache_base import read_planes      # noqa: E402

RESERVE = max(0, multiprocessing.cpu_count() - 4)
MODES = ('pvpoke', 'pvpoke:nobait', 'pvpoke:pogodives',
         'pvpoke:nobait:pogodives')
# Focal -> (opponents, iv_floor). A typical focal, a U1-heavy one and
# Cramorant with a Cramorant (the sheet's mirror exemption) in the pool.
CASES = {
    'Azumarill': (('Gligar', 'Hydreigon (Shadow)', 'Medicham', 'Cramorant'),
                  (13, 14, 14)),
    'Malamar': (('Corviknight (Shadow)', 'Clefable', 'Gligar', 'Cramorant'),
                (13, 14, 14)),
    'Cramorant': (('Cramorant', 'Azumarill', 'Quagsire (Shadow)', 'Gligar'),
                  (13, 14, 14)),
}


def _calls(focal, dedup=True, cache=False):
    opps, floor = CASES[focal]
    fast, charged = get_default_moveset(focal, LEAGUE)
    return [dict(species=focal, fast_id=fast, charged_ids=list(charged),
                 league=LEAGUE, shadow=False, opponents=list(opps),
                 opp_movesets=_msets(opps), shield_scenarios=NINE,
                 opp_iv_mode=m, iv_floor=floor, reserve_cpus=RESERVE,
                 capture_energy=True, capture_metrics=True,
                 signature_dedup=dedup, use_sweep_cache=cache)
            for m in MODES]


def _values(ret):
    """Every field a sweep returns but the sim count: the per-IV result
    dicts (score, energy and the won / hp / max_hp / shields planes),
    the canonical scores, IV metadata and energies."""
    results, _n_sims, scores, meta, energy = ret
    return results, scores, meta, energy


def _check_equal(got, want, label):
    assert len(got) == len(want) == 4
    for mode, g, w in zip(MODES, got, want):
        assert _values(g) == _values(w), (label, mode)
    results, scores, meta, energy = _values(want[0])
    assert len(results) == len(meta) >= 8
    assert 'per_opp_won' in results[0] and 'per_opp_energy' in results[0]
    assert len(set(scores)) >= 10
    # The strat tier really differs from the PvPoke tier somewhere, so the
    # copy-vs-resim split is exercised.
    n_diff = sum(a != b for a, b in zip(want[0][2], want[2][2]))
    assert n_diff >= 1, label
    return n_diff


def _quad_formed(rets):
    """The quad ran: the strat sweeps re-simmed some cells but far fewer
    than the PvPoke bait sweep simmed."""
    n_pv, n_t, n_tn = rets[0][1], rets[2][1], rets[3][1]
    assert n_pv > 0
    assert 0 < n_t < 0.6 * n_pv, (n_pv, n_t)
    assert n_tn < 0.6 * n_pv, (n_pv, n_tn)
    return n_pv, n_t, n_tn


def test_quad_cuts_strat_sims_on_a_typical_focal():
    """FAILING-FIRST: iv_sweep_batch formed no quad (only
    _BackgroundSweeps did, and only behind _TierShare, which paired
    nothing), so the strat bait sweep simmed every cell. Pre-fix
    (MEASURED, Azumarill GL, iv_floor 13/14/14, 12 IVs, 4 opponents picked
    to part the tiers, dedup on): PvPoke bait 306 sims, strat bait 306.
    Now the strat sweeps re-sim only the cells the tier probe flags
    (MEASURED 83 and 30, i.e. 27% and 10%; on a full typical dive about
    3%): banded below 40% of the PvPoke bait sweep, with a floor proving
    some cells were re-simmed."""
    calls = _calls('Azumarill')
    got = S.iv_sweep_batch(calls)
    n_pv, n_t, n_tn = got[0][1], got[2][1], got[3][1]
    assert n_pv >= 250
    assert 40 <= n_t < 0.4 * n_pv, (n_pv, n_t)
    assert 10 <= n_tn < 0.4 * n_pv, (n_pv, n_tn)
    want = [S.iv_sweep(**kw) for kw in calls]
    assert want[2][1] == n_pv          # unshared: every cell simmed
    _check_equal(got, want, 'Azumarill')


@pytest.mark.parametrize('focal', list(CASES))
@pytest.mark.parametrize('dedup', [True, False])
def test_quad_matches_unshared_sweeps(focal, dedup):
    """Quad output == four unshared iv_sweep calls, batch and background
    paths, signature dedup on and off."""
    calls = _calls(focal, dedup=dedup)
    want = [S.iv_sweep(**kw) for kw in calls]
    got = S.iv_sweep_batch(calls)
    _quad_formed(got)
    _check_equal(got, want, (focal, dedup, 'batch'))

    r, outs = S.background_sweeps(calls, [lambda x: x] * 4,
                                  lambda: 'fn ran')
    assert r == 'fn ran'
    _quad_formed(outs)
    _check_equal(outs, want, (focal, dedup, 'background'))


def _columns(root):
    """{relative path: planes or sidecar dict} of every column under
    ``root`` (npz bytes carry zip timestamps, so planes are compared)."""
    import json
    out = {}
    for f in sorted(root.rglob('*')):
        if f.suffix == '.npz':
            out[str(f.relative_to(root))] = {
                k: v.tolist() for k, v in read_planes(f).items()}
        elif f.suffix == '.json':
            out[str(f.relative_to(root))] = json.loads(f.read_text())
    return out


def _cache_case(focal, tmp_path, monkeypatch):
    want = [S.iv_sweep(**kw) for kw in _calls(focal)]
    calls = _calls(focal, cache=True)
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', tmp_path / 'unshared')
    unshared = [S.iv_sweep(**kw) for kw in calls]
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', tmp_path / 'quad')
    cold = S.iv_sweep_batch(calls)
    _quad_formed(cold)
    _check_equal(unshared, want, (focal, 'unshared, cache on'))
    _check_equal(cold, want, (focal, 'quad, cache cold'))
    cols_u = _columns(tmp_path / 'unshared')
    cols_q = _columns(tmp_path / 'quad')
    n_npz = sum(k.endswith('.npz') for k in cols_q)
    assert n_npz >= 4 * len(CASES[focal][0]) - 4   # opponent dedup may fold
    assert cols_q == cols_u
    warm = S.iv_sweep_batch(calls)
    assert [w[1] for w in warm] == [0, 0, 0, 0]
    _check_equal(warm, want, (focal, 'quad, cache warm'))
    return want


def test_quad_with_disk_cache_writes_the_unshared_columns(tmp_path,
                                                          monkeypatch):
    """With the disk cache on (a tmp root, never the real cache) the quad
    forms, returns the unshared values, writes the very columns four
    unshared sweeps write (planes and sidecars), and serves them warm.
    FAILING-FIRST: the quad refused the disk cache (sweep_cache is None)."""
    _cache_case('Azumarill', tmp_path, monkeypatch)


@pytest.mark.parametrize('focal', ['Malamar', 'Cramorant'])
def test_quad_with_disk_cache_other_focals(focal, tmp_path, monkeypatch):
    _cache_case(focal, tmp_path, monkeypatch)


def test_mixed_cache_state_forms_no_quad(tmp_path, monkeypatch):
    """PvPoke columns warm, strat columns cold: the two tiers miss
    different columns, so no quad forms (the strat sweeps sim every cell)
    and the values are still the unshared ones."""
    want = [S.iv_sweep(**kw) for kw in _calls('Azumarill')]
    calls = _calls('Azumarill', cache=True)
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', tmp_path / 'mixed')
    S.iv_sweep_batch(calls[:2])
    got = S.iv_sweep_batch(calls)
    assert got[0][1] == got[1][1] == 0
    assert got[2][1] == want[2][1] > 0      # every strat cell simmed
    _check_equal(got, want, 'mixed')
