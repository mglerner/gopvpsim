"""Sweep / slayer / cache_base disk caches: values in == values out.

Layout-agnostic on purpose: every test goes through the public API
(``SweepCache.put_column`` / ``get_column``, ``SlayerCache.put`` / ``save``
/ a fresh instance, ``cache_base.write_planes`` / ``read_planes``) with the
cache directory under ``tmp_path``, and never names a file, a suffix or a
directory level. A new on-disk layout or CACHE_VERSION passes; a value that
comes back different, a column served to the wrong key, or a corrupt store
served instead of missed fails.

(tests/test_sweep_cache.py, test_slayer_cache_*.py and
test_sidecar_primitives.py hold the stamp/invalidation contracts; several
of those do name today's files.)
"""
import sys
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import SCRIPTS_DIR, load_script

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
sweep_cache = load_script('sweep_cache')
slayer_cache = load_script('slayer_cache')
cache_base = load_script('cache_base')

N_IVS, N_SC = 6, 9


@pytest.fixture
def sweep_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', tmp_path / 'sweep')
    # Fixed stamps: the tests are about values, not about hashing sources.
    monkeypatch.setattr(sweep_cache, '_ENGINE_HASH', 'engine_test')
    monkeypatch.setattr(sweep_cache, '_GAMEMASTER_HASH', 'gm_test')
    return tmp_path / 'sweep'


def _focal(**kw):
    f = dict(species='Aegislash (Shield)', league='great', shadow=False,
             fast_id='PSYCHO_CUT', charged_ids=['SHADOW_BALL', 'GYRO_BALL'],
             iv_floor=(10, 10, 10), shield_scenarios=[(a, b) for a in range(3)
                                                     for b in range(3)],
             bait_mode='bait', mechanics='new')
    f.update(kw)
    return sweep_cache.focal_key_fields(**f)


def _col(**kw):
    c = dict(opp_species='Cramorant', opp_shadow=False, opp_ivs=(4, 15, 14),
             opp_level=26.5, opp_fast_id='PECK',
             opp_charged_ids=['DRILL_PECK', 'SURF'])
    c.update(kw)
    return sweep_cache.column_key_fields(**c)


def _planes(seed):
    """Every plane at awkward values: non-dyadic floats, -0.0, the integer
    planes at both ends of their ranges."""
    rng = np.random.default_rng(seed)
    score = rng.uniform(0, 1000, (N_IVS, N_SC))
    score[0, :4] = [1 / 3, 0.1 + 0.2, -0.0, 999.9999999999999]
    energy = rng.integers(0, 101, (N_IVS, N_SC))
    energy[0, :2] = [0, 100]
    hp = rng.integers(0, 65536, (N_IVS, N_SC))
    hp[1, :2] = [0, 65535]
    return {'score': score, 'energy': energy,
            'won': rng.integers(0, 2, (N_IVS, N_SC)).astype(bool),
            'hp': hp, 'max_hp': rng.integers(1, 65536, (N_IVS, N_SC)),
            'shields': rng.integers(0, 3, (N_IVS, N_SC))}


def _assert_planes_equal(got, want, names):
    assert got is not None
    for n in names:
        g = np.asarray(got[n])
        assert g.shape == (N_IVS, N_SC), n
        if n == 'score':
            # Bit-exact, -0.0 included.
            assert g.astype(np.float64).tobytes() == \
                np.asarray(want[n], np.float64).tobytes()
        else:
            assert np.array_equal(g, want[n]), n


ALL = ('score', 'energy', 'won', 'hp', 'max_hp', 'shields')


def test_every_plane_round_trips_exactly(sweep_dir):
    want = _planes(1)
    sweep_cache.SweepCache(_focal()).put_column(_col(), want)
    got = sweep_cache.SweepCache(_focal()).get_column(
        _col(), N_IVS, N_SC, required_planes=ALL)
    _assert_planes_equal(got, want, ALL)


def test_score_energy_column_serves_only_what_it_holds(sweep_dir):
    want = _planes(2)
    c = sweep_cache.SweepCache(_focal())
    c.put_column(_col(), {k: want[k] for k in ('score', 'energy')})
    fresh = sweep_cache.SweepCache(_focal())
    _assert_planes_equal(fresh.get_column(_col(), N_IVS, N_SC),
                         want, ('score', 'energy'))
    assert fresh.get_column(_col(), N_IVS, N_SC, required_planes=ALL) is None
    # Asked for at another shape: a miss, never a reshaped column.
    assert fresh.get_column(_col(), N_IVS + 1, N_SC) is None
    assert fresh.get_column(_col(), N_IVS, N_SC - 1) is None


def test_many_columns_and_focals_never_cross(sweep_dir):
    focals = [_focal(), _focal(shadow=True), _focal(bait_mode='nobait'),
              _focal(energy_lead=9), _focal(focal_max_level=51.0),
              _focal(charged_ids=['GYRO_BALL', 'SHADOW_BALL'])]
    cols = [_col(), _col(opp_ivs=(4, 15, 15)), _col(opp_level=27.0),
            _col(opp_shadow=True), _col(policy='pogodives_both'),
            _col(opp_species='Morpeko (Full Belly)')]
    stored = {}
    for fi, f in enumerate(focals):
        cache = sweep_cache.SweepCache(f)
        for ci, c in enumerate(cols):
            planes = _planes(100 * fi + ci)
            cache.put_column(c, planes)
            stored[(fi, ci)] = planes
    for (fi, ci), want in stored.items():
        got = sweep_cache.SweepCache(focals[fi]).get_column(
            cols[ci], N_IVS, N_SC, required_planes=ALL)
        _assert_planes_equal(got, want, ALL)


def test_a_rewrite_serves_the_new_values(sweep_dir):
    c = sweep_cache.SweepCache(_focal())
    c.put_column(_col(), _planes(3))
    newer = _planes(4)
    c.put_column(_col(), newer)
    _assert_planes_equal(sweep_cache.SweepCache(_focal()).get_column(
        _col(), N_IVS, N_SC, required_planes=ALL), newer, ALL)


def test_corrupt_store_is_a_miss_not_wrong_values(sweep_dir):
    c = sweep_cache.SweepCache(_focal())
    c.put_column(_col(), _planes(5))
    files = [p for p in Path(sweep_dir).rglob('*') if p.is_file()]
    assert files
    for p in files:
        p.write_bytes(b'\x00garbage' * 3)
    assert sweep_cache.SweepCache(_focal()).get_column(
        _col(), N_IVS, N_SC) is None
    # And it heals: a re-store is served again.
    want = _planes(6)
    c.put_column(_col(), want)
    _assert_planes_equal(sweep_cache.SweepCache(_focal()).get_column(
        _col(), N_IVS, N_SC, required_planes=ALL), want, ALL)


def test_hits_and_misses_are_counted(sweep_dir):
    c = sweep_cache.SweepCache(_focal())
    assert c.get_column(_col(), N_IVS, N_SC) is None
    c.put_column(_col(), _planes(7))
    assert c.get_column(_col(), N_IVS, N_SC) is not None
    assert (c.hits, c.misses) == (1, 1)


# ---------------------------------------------------------------------------
# cache_base
# ---------------------------------------------------------------------------

def test_write_read_planes_round_trip(tmp_path):
    want = {'a': np.arange(12, dtype=np.int16).reshape(3, 4),
            'b': np.array([[1 / 3, -0.0]]), 'c': np.array([True, False])}
    p = tmp_path / 'x' / 'col.npz'
    cache_base.write_planes(p, want)
    got = cache_base.read_planes(p)
    assert set(got) == set(want)
    for k in want:
        assert got[k].dtype == want[k].dtype
        assert got[k].tobytes() == want[k].tobytes()


def test_read_planes_absent_or_garbage_is_none(tmp_path):
    assert cache_base.read_planes(tmp_path / 'nope.npz') is None
    bad = tmp_path / 'bad.npz'
    bad.write_bytes(b'not an archive')
    assert cache_base.read_planes(bad) is None


# ---------------------------------------------------------------------------
# Slayer cache
# ---------------------------------------------------------------------------

@pytest.fixture
def slayer_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(slayer_cache, 'CACHE_DIR', tmp_path / 'slayer')
    monkeypatch.setattr(slayer_cache, '_current_stamps',
                        lambda: ('engine_test', 'gm_test'))
    return tmp_path / 'slayer'


def _slayer_entries():
    rng = np.random.default_rng(11)
    out = {}
    for fi in range(0, 40, 3):
        for oi in range(0, 40, 7):
            out[(fi, oi)] = tuple(float(x) for x in rng.uniform(0, 1000, 9))
    out[(0, 0)] = (1 / 3, -0.0, 500.0)
    return out


def test_slayer_cache_round_trips_every_entry(slayer_dir):
    want = _slayer_entries()
    c = slayer_cache.SlayerCache(cache_key='k1', disk=True,
                                 scenario={'species': 'Cramorant'})
    for (fi, oi), sc in want.items():
        c.put(fi, oi, list(sc))
    c.save()
    fresh = slayer_cache.SlayerCache(cache_key='k1', disk=True)
    for key, sc in want.items():
        got = fresh.get(*key)
        assert got is not None and len(got) == len(sc)
        assert [float(x).hex() for x in got] == [x.hex() for x in sc]
    assert fresh.get(1, 1) is None
    # Another key shares nothing.
    assert slayer_cache.SlayerCache(cache_key='k2', disk=True).get(0, 0) is None


def test_slayer_cache_corrupt_store_starts_empty(slayer_dir):
    c = slayer_cache.SlayerCache(cache_key='k1', disk=True)
    c.put(0, 0, [1.0])
    c.save()
    files = [p for p in Path(slayer_dir).rglob('*') if p.is_file()]
    assert files
    for p in files:
        p.write_bytes(b'\x00garbage')
    assert slayer_cache.SlayerCache(cache_key='k1', disk=True).get(0, 0) is None

