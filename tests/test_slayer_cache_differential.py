"""The mirror-slayer iteration with its caches: every way a pair can be
served returns what a cache-free iteration returns.

``iterative_slayer_discovery`` scores every focal IV against a mirror cohort
that it re-converges round by round; each (focal IV, opponent IV) pair's nine
scenario scores live in a ``SlayerCache``. A warm bake loads the L50 cache
from disk and serves every pair, and the best-buddy pass seeds the L51
cohort from the L50 pass's entries where a pair is the same battle at both
caps. Held here, every result compared by value (``plain``; the
``cache_stats`` counter string excluded, it describes the cache, not the
result):

* no cache == a cold disk cache == the same cache loaded warm, which serves
  every pair (no ``put``);
* a partly warm cache (an earlier run with fewer rounds) == no cache;
* a stale engine / gamemaster stamp is a miss: everything re-simmed, same
  values;
* the L51 cohort seeded from the L50 entries == the unseeded L51 cohort, and
  a pair is never served from the seed when either side's battle inputs
  differ between the caps (a sentinel seed shows which pairs were served).

Ultra League Talonflame at a 14/14/14 floor: 8 focal IVs, 6 of which move
from L50 to L51, so the seed is used for some pairs and refused for others.
Every disk cache lives under ``tmp_path`` (``slayer_cache.CACHE_DIR``).
"""
import multiprocessing

import pytest

from tests.conftest import load_deep_dive, load_script
from tests.test_tail_replay_blob import plain

load_deep_dive()
import deep_dive_slayer               # noqa: E402

slayer_cache = load_script('slayer_cache')

from gopvpsim.data import get_default_moveset    # noqa: E402
from gopvpsim.pokemon import bestbuddy_caps, pvpoke_default_ivs  # noqa: E402

SPECIES, LEAGUE, FLOOR = 'Talonflame', 'ultra', (14, 14, 14)
ALL9 = [(a, b) for a in range(3) for b in range(3)]
BASE_CAP, ALT_CAP = bestbuddy_caps(LEAGUE)
RESERVE = max(0, multiprocessing.cpu_count() - 4)
SENTINEL = (-7.0,) * len(ALL9)        # no battle scores below 0


@pytest.fixture(autouse=True)
def _pinned_data(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


@pytest.fixture
def slayer_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(slayer_cache, 'CACHE_DIR', tmp_path / 'slayer')
    return tmp_path / 'slayer'


class _Counting(slayer_cache.SlayerCache):
    """A SlayerCache that counts the pairs stored into it (simmed or
    seeded); a fully served run stores none."""

    def __init__(self, *a, **kw):
        self.puts = 0
        super().__init__(*a, **kw)

    def put(self, *a):
        self.puts += 1
        super().put(*a)


def _run(cache=None, rounds=3, **kw):
    fast, charged = get_default_moveset(SPECIES, LEAGUE)
    _lv, a, d, s = pvpoke_default_ivs(SPECIES, league=LEAGUE)
    r = deep_dive_slayer.iterative_slayer_discovery(
        SPECIES, LEAGUE, False, fast, list(charged), ALL9, (a, d, s),
        max_rounds=rounds, top_per_round=3, cache=cache, metric='all',
        iv_floor=FLOOR, reserve_cpus=RESERVE, mechanics='new', **kw)
    assert 'error' not in r, r
    return r


def _values(r):
    return plain({k: v for k, v in r.items() if k != 'cache_stats'})


def _non_trivial(r):
    assert r['rounds_run'] >= 2
    assert len(r['all_scores']) == 8
    avgs = {v[2] for v in r['all_scores'].values()}
    assert len(avgs) >= 3


def _key(tag='k'):
    return f'{SPECIES}_{LEAGUE}_{tag}'


def test_cold_and_warm_disk_cache_equal_no_cache(slayer_dir):
    ref = _run()
    _non_trivial(ref)
    cold = _Counting(cache_key=_key(), disk=True)
    assert not cold.data
    assert _values(_run(cold)) == _values(ref)
    assert cold.puts > 0
    warm = _Counting(cache_key=_key(), disk=True)
    assert warm.data                                 # loaded from disk
    assert _values(_run(warm)) == _values(ref)
    assert warm.puts == 0                            # every pair served


def test_partly_warm_cache_equals_no_cache(slayer_dir):
    ref = _run()
    fresh = _Counting(cache_key=_key('fresh'), disk=False)
    _run(fresh)
    _run(_Counting(cache_key=_key(), disk=True), rounds=1)
    part = _Counting(cache_key=_key(), disk=True)
    assert part.data
    assert _values(_run(part)) == _values(ref)
    assert 0 < part.puts < fresh.puts, (part.puts, fresh.puts)


def test_stale_stamp_is_resimmed_to_the_same_values(slayer_dir, monkeypatch):
    ref = _run()
    _run(_Counting(cache_key=_key(), disk=True))
    stamps = slayer_cache._current_stamps()
    for stale in ((stamps[0], 'other_gm'), ('other_engine', stamps[1])):
        monkeypatch.setattr(slayer_cache, '_current_stamps', lambda: stale)
        c = _Counting(cache_key=_key(), disk=True)
        assert not c.data                            # stale: not loaded
        assert _values(_run(c)) == _values(ref)
        assert c.puts > 0
    # Back at the current stamps the file (now stamped 'other_engine') is
    # stale too, never served.
    monkeypatch.setattr(slayer_cache, '_current_stamps', lambda: stamps)
    assert not _Counting(cache_key=_key(), disk=True).data


# ---------------------------------------------------------------------------
# The best-buddy (L51) cohort seeded from the L50 pass
# ---------------------------------------------------------------------------

def _metas():
    _, m50 = deep_dive_slayer.build_focal_meta(
        SPECIES, LEAGUE, False, iv_floor=FLOOR, focal_max_level=BASE_CAP)
    _, m51 = deep_dive_slayer.build_focal_meta(
        SPECIES, LEAGUE, False, iv_floor=FLOOR, focal_max_level=ALT_CAP)
    return m50, m51


def test_seeded_l51_cohort_equals_unseeded():
    m50, m51 = _metas()
    moved = [i for i in range(len(m51)) if m50[i] != m51[i]]
    assert 0 < len(moved) < len(m51)
    ref51 = _run(focal_max_level=ALT_CAP)
    _non_trivial(ref51)
    l50 = _Counting(disk=False)
    ref50 = _run(l50)
    assert _values(ref50) != _values(ref51)          # the caps really differ
    unseeded = _Counting(disk=False)
    _run(unseeded, focal_max_level=ALT_CAP)
    seeded = _Counting(disk=False)
    got = _run(seeded, focal_max_level=ALT_CAP, seed=(l50.data, None))
    assert _values(got) == _values(ref51)
    # Seeded pairs are copied, not simmed: the stored pairs match, and the
    # sentinel test below shows some come from the seed.
    assert seeded.data == unseeded.data


def test_seed_serves_only_pairs_that_are_the_same_battle():
    m50, m51 = _metas()
    l50 = _Counting(disk=False)
    _run(l50)
    poisoned = {k: SENTINEL for k in l50.data}
    c = _Counting(disk=False)
    _run(c, focal_max_level=ALT_CAP, seed=(poisoned, None))
    served = [(f, o) for (f, o), v in c.data.items() if v == SENTINEL]
    assert served                                    # the seed is used
    simmed = [k for k, v in c.data.items() if v != SENTINEL]
    assert simmed                                    # and refused somewhere
    for f, o in served:
        # The opponent's battle inputs are its meta; the focal's are its
        # effective stats (IVs sharing them share a representative).
        assert m50[o] == m51[o], (f, o)
        assert m50[f][3:6] == m51[f][3:6], (f, o)
