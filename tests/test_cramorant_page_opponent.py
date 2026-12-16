"""cramorant_certify.page_opponent: the Cramorant tools rebuild a page
opponent the way the bake built it, link or not (PLAN2 C1).

A one-charged-move opponent (GL Pyukumuku, Soak / Mirror Coat) has no
``DATA.oppLinks`` entry (deep_dive._opp_link_data needs two charged moves),
and every tool that re-simmed page opponents read the link. Pre-fix value
(MEASURED at 8a81dc9 on the GL index page): ``run_slice(...,
opponents=['Pyukumuku'])`` raised ``TypeError: 'NoneType' object is not
subscriptable``, and ``cramorant_certify.py --selftest 73`` crashed on its
73rd draw (seed 0 draws opponent 57 = Pyukumuku there first).

The synthetic tests take their oracle from the bake's own per-sim function
(``deep_dive_lib.sweep.sim_score``), not from page_opponent's code path.
"""
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))

import cramorant_certify as CC  # noqa: E402
from cramorant_certify import SCENARIOS, page_opponent_spec  # noqa: E402

GL_PAGE = REPO / 'userdata' / 'website' / 'cramorant-great-league' / 'index.html'
FOCAL = ('PECK', ['DIVE', 'SURF'])
TEST_IVS = (5, 1000, 3333)


def _iv_axes():
    idx = np.arange(4096)
    return (idx // 256).tolist(), (idx // 16 % 16).tolist(), (idx % 16).tolist()


def _page(opponents, links):
    a, d, s = _iv_axes()
    return {'species': 'Cramorant', 'league': 'great',
            'focalLink': {'id': 'cramorant'},
            'movesets': [{'label': 'PECK / DIVE, SURF', 'fast': FOCAL[0],
                          'charged': FOCAL[1]}],
            'opponents': opponents, 'oppLinks': links,
            'ivA': a, 'ivD': d, 'ivS': s}


def _bake_pp(data, iv, si, opp_name):
    """The bake's PvPoke-tier score for one cell (sweep.sim_score)."""
    from deep_dive_lib.opponents import parse_opponent_spec
    from deep_dive_lib.sweep import sim_score
    from gopvpsim.data import get_default_moveset
    clean, _v, shadow = parse_opponent_spec(opp_name)
    of, oc = get_default_moveset(clean, league='great', shadow=shadow)
    return int(round(sim_score(
        'Cramorant', FOCAL[0], FOCAL[1], 'great', si // 3, si % 3,
        data['ivA'][iv], data['ivD'][iv], data['ivS'][iv], False,
        opp_name, of, oc, opp_iv_mode='pvpoke')))


@pytest.fixture
def pyuku_page(monkeypatch):
    monkeypatch.setattr(CC, '_GUARDED', set())
    data = _page(['Pyukumuku'], [None])
    pv = np.zeros((4096, 9, 1), dtype='<u2')
    for iv in set(CC.GUARD_IVS) | set(TEST_IVS):
        for si in range(9):
            pv[iv, si, 0] = _bake_pp(data, iv, si, 'Pyukumuku')
    return data, {'0_pvpoke': pv.reshape(-1)}


def test_run_slice_rebuilds_a_linkless_opponent_like_the_bake(pyuku_page):
    from cramorant_mini_sweep import run_slice
    data, tensors = pyuku_page
    pv = tensors['0_pvpoke'].reshape(4096, 9, 1)
    for scen in ('1v1', '2v0'):
        si = SCENARIOS.index(scen)
        cells, _ = run_slice(data, 'great', scen, 'pvpoke', 'bait',
                             list(TEST_IVS), tensors=tensors)
        got = [cells[(iv, 0)][0] for iv in TEST_IVS]
        want = [int(pv[iv, si, 0]) for iv in TEST_IVS]
        assert got == want
        assert all(0 < w <= 1000 for w in want)   # non-trivial oracle


def test_rebuilt_spec_is_the_bake_default(monkeypatch):
    from deep_dive_lib.opponents import resolve_opp_ivs
    data = _page(['Pyukumuku'], [None])
    # Guard already passed for this (page, opponent, mode): spec only.
    monkeypatch.setattr(CC, '_GUARDED', {
        ('great', 'Cramorant', 'PECK / DIVE, SURF', 'Pyukumuku', 'rank1')})
    spec = page_opponent_spec(data, 'great', 'rank1:nobait', 0)
    assert spec == ('Pyukumuku', False, 'SOAK', ['MIRROR_COAT'],
                    tuple(resolve_opp_ivs('Pyukumuku', 'great', False, 'rank1')))
    # Shadow flag on the rebuild path (reviewer nit: a shadow=False mutant
    # passed every test). Moveset/IVs come from the shadow ranking entry.
    from gopvpsim.data import get_default_moveset
    data = _page(['Quagsire (Shadow)'], [None])
    monkeypatch.setattr(CC, '_GUARDED', {
        ('great', 'Cramorant', 'PECK / DIVE, SURF', 'Quagsire (Shadow)',
         'pvpoke')})
    fast, charged = get_default_moveset('Quagsire', league='great',
                                        shadow=True)
    assert page_opponent_spec(data, 'great', 'pvpoke', 0) == (
        'Quagsire', True, fast, list(charged),
        tuple(resolve_opp_ivs('Quagsire', 'great', True, 'pvpoke')))


def test_guard_aborts_on_a_tensor_mismatch_naming_the_opponent(pyuku_page):
    data, tensors = pyuku_page
    pv = tensors['0_pvpoke'].copy().reshape(4096, 9, 1)
    pv[CC.GUARD_IVS[1], 4, 0] += 1
    with pytest.raises(CC.PageOpponentError, match='Pyukumuku'):
        page_opponent_spec(data, 'great', 'pvpoke', 0,
                           {'0_pvpoke': pv.reshape(-1)})


def test_guard_refuses_without_tensors(monkeypatch):
    monkeypatch.setattr(CC, '_GUARDED', set())
    with pytest.raises(CC.PageOpponentError, match='Pyukumuku.*0_pvpoke'):
        page_opponent_spec(_page(['Pyukumuku'], [None]), 'great', 'pvpoke', 0)


def test_abort_propagates_out_of_a_pool_worker(monkeypatch):
    """statfx_lab calls make_opp -> page_opponent_spec inside Pool workers,
    and multiprocessing.pool.worker forwards only Exception. Pre-fix value
    (MEASURED at 33dadad): the guard raised SystemExit, the worker died,
    and ``next(timeout=10)`` here raised multiprocessing.TimeoutError
    (statfx_lab's spawn Pool hung forever). A ThreadPool runs the same
    worker loop without spawning processes."""
    from multiprocessing.pool import ThreadPool
    monkeypatch.setattr(CC, '_GUARDED', set())
    pages = [_page(['Pyukumuku'], [None]),              # no tensors
             _page(['Medicham (atk-weighted)'], [None])]  # variant
    with ThreadPool(1) as pool:
        it = pool.imap(lambda d: page_opponent_spec(d, 'great', 'pvpoke', 0),
                       pages)
        for want in ('Pyukumuku.*0_pvpoke', 'Medicham.*atk_weighted'):
            with pytest.raises(Exception, match=want) as ei:
                it.next(timeout=10)
            assert isinstance(ei.value, CC.PageOpponentError)


def test_opp_specs_win_and_links_are_unchanged():
    link = {'id': 'medicham_shadow', 'moves': 'COUNTER-ICE_PUNCH-PSYCHIC',
            'byMode': {'pvpoke': {'lvl': 49, 'ivs': [1, 2, 3]}}}
    data = _page(['Medicham (Shadow)'], [link])
    # Link path: what the tools built before C1.
    assert page_opponent_spec(data, 'great', 'pvpoke', 0) == (
        'Medicham', True, 'COUNTER', ['ICE_PUNCH', 'PSYCHIC'], (1, 2, 3))
    data['oppSpecs'] = [{'species': 'Medicham', 'shadow': True,
                         'fast': 'PSYCHO_CUT', 'charged': ['DYNAMIC_PUNCH'],
                         'byOppIv': {'pvpoke': {'ivs': [4, 5, 6]}}}]
    assert page_opponent_spec(data, 'great', 'pvpoke:nobait', 0) == (
        'Medicham', True, 'PSYCHO_CUT', ['DYNAMIC_PUNCH'], (4, 5, 6))


@pytest.mark.local_artifacts
def test_real_gl_page_pyukumuku_matches_the_tensor_and_selftest_runs(
        monkeypatch, tmp_path):
    """The rendered GL page (opponent 57 = Pyukumuku, link-less): its
    plain-PvPoke column re-sims tensor-exact, the selftest (which since C2
    draws every opponent column, against a US artifact made here at stride
    4096 under tmp_path) no longer crashes, and statfx_lab builds the
    opponent."""
    if not GL_PAGE.exists():
        pytest.skip('no rendered Cramorant GL page on this machine')
    from cramorant_mini_sweep import run_slice
    import statfx_lab
    monkeypatch.setattr(CC, '_GUARDED', set())
    data, tensors = CC.load_page(GL_PAGE)
    oi = data['opponents'].index('Pyukumuku')
    assert data['oppLinks'][oi] is None and 'oppSpecs' not in data
    n = len(data['opponents'])
    ivs = list(range(0, 4096, 1023))
    checked = 0
    for mode in ('pvpoke', 'rank1'):
        pv = tensors[f'0_{mode}'].reshape(4096, 9, n)
        for scen in ('0v0', '1v2', '2v2'):
            si = SCENARIOS.index(scen)
            cells, _ = run_slice(data, 'great', scen, mode, 'bait', ivs,
                                 opponents=['Pyukumuku'], tensors=tensors)
            assert [cells[(iv, oi)][0] for iv in ivs] == [
                int(pv[iv, si, oi]) for iv in ivs]
            checked += len(ivs)
    assert checked >= 20
    class _Serial:
        def imap_unordered(self, fn, items):
            return map(fn, items)
    CC.simulate_page(GL_PAGE, 'great', tmp_path, 4096, ('US',), _Serial())
    assert CC.selftest(GL_PAGE, 'great', 0, tmp_path) == 0   # column 57 too
    assert statfx_lab.make_opp(data, oi, 'pvpoke', tensors).hp > 0
