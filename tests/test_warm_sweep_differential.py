"""``iv_sweep`` with the disk sweep cache: every way a column can be served
returns what a cache-free sweep returns.

The warm website bake serves almost every sweep from the disk cache, so the
read + merge path is what it runs. These tests hold each cache state to the
no-cache sweep of the same call, over every field a sweep returns except the
sim count (the per-IV result dicts with their per-opponent scores and
energies, avg_score, the canonical score / energy lists and the IV
metadata), in all four dive modes ({PvPoke, rank-1 opponent IVs} x {bait,
no-bait}), and use the sim count to prove which path ran:

* a partial hit (some opponent columns cached by an earlier, smaller pool);
* a stale engine stamp and a stale gamemaster stamp (a miss: re-simmed, and
  the fresh values served, also after the stamp moves back);
* a store overwritten with garbage (a miss, then healed);
* the best-buddy pass: an L51 sweep whose missing columns are built from the
  cached L50 ones (``base_max_level``), cold, partially warm, warm, and with
  no L50 column to build from.

Every cache lives under ``tmp_path`` (``sweep_cache.CACHE_DIR`` is where the
sweep cache reads and writes); nothing names a cache file except the garbage
test, which overwrites every file it finds there without assuming a layout.
tests/test_best_buddy_cache_subset.py holds the full-grid version of the
best-buddy case in the slow tier; the one here is small enough to gate.
"""
import multiprocessing
from pathlib import Path

import pytest

from tests.conftest import load_deep_dive
from tests.test_tail_replay_blob import plain

load_deep_dive()                     # scripts/ on sys.path, deep_dive registered
import sweep_cache                   # noqa: E402
from deep_dive_lib.sweep import compute_iv_metadata, iv_sweep  # noqa: E402

from gopvpsim.data import get_default_moveset   # noqa: E402
from gopvpsim.pokemon import bestbuddy_caps      # noqa: E402

ALL9 = [(a, b) for a in range(3) for b in range(3)]
MODES = ['pvpoke', 'pvpoke:nobait', 'rank1', 'rank1:nobait']
RESERVE = max(0, multiprocessing.cpu_count() - 4)

# Great League, 8 focal IVs, three opponents.
GL = dict(species='Azumarill', league='great', floor=(14, 14, 14),
          opponents=['Medicham', 'Registeel', 'Cramorant'])
# Ultra League best-buddy: 6 of Talonflame's 8 IVs at this floor move from
# L50 to L51, 2 are CP-capped and do not.
UL = dict(species='Talonflame', league='ultra', floor=(14, 14, 14),
          opponents=['Registeel', 'Swampert', 'Cresselia'])
BASE_CAP, ALT_CAP = bestbuddy_caps('ultra')


@pytest.fixture(autouse=True)
def _pinned_data(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


@pytest.fixture
def cache_dir(tmp_path, monkeypatch):
    d = tmp_path / 'sweep'
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', d)
    return d


def _sweep(case, mode, opponents=None, cache=True, **kw):
    """(n_sims, values): one sweep, with its values reduced by ``plain``."""
    opponents = list(opponents or case['opponents'])
    fast, charged = get_default_moveset(case['species'], case['league'])
    results, n, scores, meta, energy = iv_sweep(
        case['species'], fast, list(charged), case['league'], False,
        opponents, [get_default_moveset(o, case['league']) for o in opponents],
        ALL9, opp_iv_mode=mode, iv_floor=case['floor'],
        reserve_cpus=RESERVE, use_sweep_cache=cache, capture_energy=True,
        **kw)
    return n, plain(_ints({'results': results, 'scores': scores,
                           'meta': meta, 'energy': energy}))


def _ints(o):
    """Integral floats as ints. A cache-served cell is a float read from a
    float64 plane, a simmed one may be a Python int of the same value; both
    reach the page as the same number (``canonical_page`` compares them
    equal), so the sweep's contract is the value, not its Python type. Every
    other float is kept exactly (``plain`` compares ``float.hex``)."""
    if isinstance(o, float) and o.is_integer():
        return int(o)
    if isinstance(o, dict):
        return {k: _ints(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_ints(v) for v in o]
    return o


def _non_trivial(values, n_opps):
    """A real sweep: every IV, scenario and opponent present, varied scores,
    energies captured."""
    v = values['dict']
    by = {k: val for k, val in v}
    assert len(by['meta']) >= 8
    assert len(by['scores']) == len(by['meta']) * 9 * n_opps
    assert len({repr(s) for s in by['scores']}) >= 10
    assert len(by['energy']) == len(by['scores'])


@pytest.mark.parametrize('mode', MODES)
def test_partial_hit_equals_no_cache_sweep(cache_dir, mode):
    n_ref, ref = _sweep(GL, mode, cache=False)
    _non_trivial(ref, 3)
    # An earlier dive's smaller pool cached two of the three columns.
    n_sub, _ = _sweep(GL, mode, opponents=[GL['opponents'][0],
                                           GL['opponents'][2]])
    assert 0 < n_sub < n_ref
    n_part, got = _sweep(GL, mode)
    assert got == ref
    assert 0 < n_part < n_ref, (n_part, n_ref)
    n_warm, got = _sweep(GL, mode)
    assert got == ref
    assert n_warm == 0


@pytest.mark.parametrize('stamp', ['_ENGINE_HASH', '_GAMEMASTER_HASH'])
def test_stale_stamp_is_resimmed_to_the_same_values(cache_dir, monkeypatch,
                                                    stamp):
    mode = 'rank1:nobait'
    n_ref, ref = _sweep(GL, mode, cache=False)
    assert _sweep(GL, mode)[0] == n_ref               # cold, populating
    current = (sweep_cache.engine_hash() if stamp == '_ENGINE_HASH'
               else sweep_cache.gamemaster_hash())
    monkeypatch.setattr(sweep_cache, stamp, 'another_vintage')
    n_stale, got = _sweep(GL, mode)
    assert got == ref
    assert n_stale == n_ref                           # every column missed
    # The columns now carry the other stamp: back at the current one, they
    # are stale again, never served.
    monkeypatch.setattr(sweep_cache, stamp, current)
    n_back, got = _sweep(GL, mode)
    assert got == ref
    assert n_back == n_ref
    assert _sweep(GL, mode) == (0, ref)


def test_garbage_store_is_a_miss_and_heals(cache_dir):
    mode = 'pvpoke'
    n_ref, ref = _sweep(GL, mode, cache=False)
    _sweep(GL, mode)
    files = [p for p in Path(cache_dir).rglob('*') if p.is_file()]
    assert files
    for p in files:
        p.write_bytes(b'\x00not a cache file\xff' * 4)
    n_bad, got = _sweep(GL, mode)
    assert got == ref
    assert n_bad == n_ref
    assert _sweep(GL, mode) == (0, ref)


# ---------------------------------------------------------------------------
# Best-buddy: L51 columns built from cached L50 columns
# ---------------------------------------------------------------------------

def test_the_best_buddy_case_moves_some_ivs_but_not_all():
    m50 = compute_iv_metadata(UL['species'], 'ultra', iv_floor=UL['floor'],
                              focal_max_level=BASE_CAP)
    m51 = compute_iv_metadata(UL['species'], 'ultra', iv_floor=UL['floor'],
                              focal_max_level=ALT_CAP)
    moved = sum(a['level'] != b['level'] for a, b in zip(m50, m51))
    assert 0 < moved < len(m51) == 8


@pytest.mark.parametrize('mode', MODES)
def test_l51_from_cached_l50_equals_full_l51_sweep(cache_dir, monkeypatch,
                                                   mode):
    n_full, ref = _sweep(UL, mode, cache=False, focal_max_level=ALT_CAP)
    _non_trivial(ref, 3)
    n50, ref50 = _sweep(UL, mode, cache=False)
    # The L51 grid really differs from the L50 one (a "copy L50" bug fails).
    assert ref50 != ref
    seeded = dict(focal_max_level=ALT_CAP, base_max_level=BASE_CAP)

    # Fallback: nothing cached at L50 -> the full sweep.
    n_fb, got = _sweep(UL, mode, **seeded)
    assert got == ref
    assert n_fb == n_full

    # Cold L51 with the L50 columns cached: only the moving IVs are simmed.
    other = cache_dir.parent / 'sweep_b'
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', other)
    assert _sweep(UL, mode)[0] == n50
    n_cold, got = _sweep(UL, mode, **seeded)
    assert got == ref
    assert 0 < n_cold < n_full, (n_cold, n_full)
    # Warm: every L51 column served.
    assert _sweep(UL, mode, **seeded) == (0, ref)
    # And the L50 sweep is still served unchanged beside them.
    assert _sweep(UL, mode) == (0, ref50)


def test_l51_partial_hit_builds_the_rest_from_l50(cache_dir):
    mode = 'pvpoke'
    seeded = dict(focal_max_level=ALT_CAP, base_max_level=BASE_CAP)
    n_full, ref = _sweep(UL, mode, cache=False, focal_max_level=ALT_CAP)
    _sweep(UL, mode)                                       # L50, all columns
    # One L51 column cached by an earlier, smaller pool.
    _sweep(UL, mode, opponents=UL['opponents'][1:2], **seeded)
    n_part, got = _sweep(UL, mode, **seeded)
    assert got == ref
    assert 0 < n_part < n_full
