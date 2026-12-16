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
    quad = S._sweep_worker_quad((chunk, 0))
    counts = [r[3] for r in quad]
    assert sum(counts) == calls[0]
    assert counts[0] == n_bait
    assert 24 <= counts[1] < n_bait, counts
    assert 20 <= counts[2] < n_bait, counts
    assert 5 <= counts[3] < n_bait, counts
