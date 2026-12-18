"""The mirror slayer's signature dedup stores exactly what the undeduped
iteration stores.

``iterative_slayer_discovery`` groups the focal profiles still missing
against the opponents of a slayer round, by battle signature (deep_dive_signature, the
Phase-2 sweep's dedup), sims one profile per group and stores its scores for
the others. ``signature_dedup=False`` sims every missing profile: the
reference. Held here, per case, on real sims:

* the result (cache_stats aside) and every stored (focal IV, opponent IV)
  pair are equal, value for value;
* the dedup really merged something (fewer simmed pairs), so the equality
  is not "nothing changed".

Cases: Ultra League Registeel (no form change) at a 13/13/13 floor, and at
a 0/12/12 floor as the best-buddy L51 cohort seeded from its L50 pass (7 of
256 IVs move between the caps, so the seed path in front of the dedup serves
some pairs and refuses others); Great League Mimikyu at 12/12/12 (form
changer: per-IV form-state profile keys and same-form-state opponent
aliases).
"""
import multiprocessing

import pytest

from tests.conftest import load_deep_dive
from tests.test_tail_replay_blob import plain

load_deep_dive()
import deep_dive_slayer as DS          # noqa: E402
from slayer_cache import SlayerCache   # noqa: E402

from gopvpsim.data import get_default_moveset                    # noqa: E402
from gopvpsim.pokemon import bestbuddy_caps                       # noqa: E402

ALL9 = [(a, b) for a in range(3) for b in range(3)]
RESERVE = max(0, multiprocessing.cpu_count() - 4)


@pytest.fixture(autouse=True)
def _pinned_data(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


def _run(monkeypatch, species, league, floor, dedup, **kw):
    """(result values, cache.data, simmed pairs) of one discovery run."""
    real = DS.pool_imap_unordered
    simmed = []

    def counting(n, init, init_args, worker, worker_args):
        simmed.append(sum(len(c) * len(o) for c, o in worker_args))
        return real(n, init, init_args, worker, worker_args)

    monkeypatch.setattr(DS, 'pool_imap_unordered', counting)
    fast, charged = get_default_moveset(species, league)
    cache = SlayerCache(disk=False)
    r = DS.iterative_slayer_discovery(
        species, league, False, fast, list(charged), ALL9, (15, 15, 15),
        max_rounds=3, top_per_round=6, cache=cache, metric='all',
        iv_floor=floor, reserve_cpus=RESERVE, mechanics='new',
        policy_tier='pogodives', signature_dedup=dedup, **kw)
    assert 'error' not in r, r
    monkeypatch.setattr(DS, 'pool_imap_unordered', real)
    return (plain({k: v for k, v in r.items() if k != 'cache_stats'}),
            cache, sum(simmed))


def _check(monkeypatch, species, league, floor, **kw):
    ref, ref_cache, n_ref = _run(monkeypatch, species, league, floor, False,
                                 **kw)
    got, got_cache, n_got = _run(monkeypatch, species, league, floor, True,
                                 **kw)
    assert ref_cache.data                              # non-trivial
    assert len({v for v in ref_cache.data.values()}) >= 3
    assert got_cache.data == ref_cache.data
    assert got == ref
    assert 0 < n_got < n_ref, (n_got, n_ref)          # dedup merged pairs
    return ref_cache


def test_non_form_species_matches_undeduped(monkeypatch):
    _check(monkeypatch, 'Registeel', 'ultra', (13, 13, 13))


def test_seeded_best_buddy_cohort_matches_undeduped(monkeypatch):
    base_cap, alt_cap = bestbuddy_caps('ultra')
    floor = (0, 12, 12)
    _, m50 = DS.build_focal_meta('Registeel', 'ultra', False, iv_floor=floor,
                                 focal_max_level=base_cap)
    _, m51 = DS.build_focal_meta('Registeel', 'ultra', False, iv_floor=floor,
                                 focal_max_level=alt_cap)
    moved = sum(x != y for x, y in zip(m50, m51))
    assert 0 < moved < len(m51)           # the seed serves some pairs only
    l50 = _run(monkeypatch, 'Registeel', 'ultra', floor, False)[1]
    _check(monkeypatch, 'Registeel', 'ultra', floor,
           focal_max_level=alt_cap, seed=(l50.data, None))


def test_form_changer_matches_undeduped(monkeypatch):
    _check(monkeypatch, 'Mimikyu', 'great', (12, 12, 12))
