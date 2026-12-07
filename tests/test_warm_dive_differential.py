"""A whole dive, cache off vs cache on and cold vs cache on and warm.

Every other in-process dive in the suite runs with ``--no-sweep-cache
--no-cache``, so the warm bake's own path -- ``deep_dive.main()`` serving
every sweep column and the L50 slayer cache from disk, the best-buddy L51
sweeps building their columns from the cached L50 ones (``base_max_level``;
with the cache off a dive takes the ``iv_subset`` path instead), the L51
mirror cohort seeded from the disk-loaded L50 slayer entries -- is reached
here and nowhere else in the fast tier.

One tiny dive with the website's flags (``run_website_dives.py``:
``--interactive --standalone --mirror-slayer --mirror-slayer-metric all
--split-movesets``, both bait modes, both opponent-IV modes, energy on), in
Ultra League with best buddy ACTIVE and not a no-op (6 of the 8 focal IVs
move to L51), run three times into scratch caches under a tmp dir:

1. ``--no-cache --no-sweep-cache`` (the reference);
2. caches on and empty (cold: sims everything, populates);
3. caches on and full (warm).

Held: every page of 2 and 3 equals the page of 1 under
``test_tail_page_contract.canonical_page`` (embedded data, visible text,
JS/CSS), every replay-blob value of 2 and 3 equals 1's under
``test_tail_replay_blob.plain``, and run 3 served every sweep column (its
log's sweep-cache lines, the ones overnight_eta reads, are all hits) and
wrote none. Then the warm blob, re-rendered through ``replay_analysis``,
gives the warm pages back, and every grid those best-buddy pages embed
(``@51`` included) is the blob's plane.

What legitimately differs between the runs is normalized: the output paths
and cache flags in the echoed command line, and the replay blob's
timestamped file name.
"""
import multiprocessing
import os
import re
import sys
from pathlib import Path

import pytest

from tests.conftest import load_deep_dive, load_script
from tests.test_tail_page_contract import (canonical_page,
                                           normalize_run_specific, page_vars)
from tests.test_tail_replay_blob import _grid_checks, _render_via_cli, plain

deep_dive = load_deep_dive()
sweep_cache = load_script('sweep_cache')
slayer_cache = load_script('slayer_cache')

SPECIES, LEAGUE, FLOOR = 'Talonflame', 'ultra', '14,14,14'
OPPONENTS = ['Registeel', 'Swampert', 'Cresselia']
CACHE_FLAGS = ('--no-cache', '--no-sweep-cache')
# Keys of the blob that record how the run was invoked, not what it found.
RUN_KEYS = ('html_path', 'cli_args_str')


def _args(root, tag, cache):
    out = root / tag / 'index.html'
    a = [SPECIES, '--league', LEAGUE, '--species-iv-floor', FLOOR,
         '--top-movesets', '2', '--opp-ivs', 'both', '--bait', 'both',
         '--reference', 'auto', '--interactive', '--standalone',
         '--mirror-slayer', '--mirror-slayer-metric', 'all',
         '--mirror-slayer-rounds', '2', '--mirror-slayer-pool', '3',
         '--mirror-slayer-show', '3', '--split-movesets',
         '--reserve-cpus', str(max(0, multiprocessing.cpu_count() - 4)),
         '--quiet', '--log-file', str(root / 'logs' / f'{tag}.log'),
         '--opponents-file', str(root / 'opps.txt'), '--html', str(out)]
    return a + ([] if cache else list(CACHE_FLAGS)), out


def _normalize(html):
    html = normalize_run_specific(html)
    for flag in CACHE_FLAGS:
        html = html.replace(' ' + flag, '')
    html = re.sub(r'--log-file \S+', '--log-file LOG', html)
    return re.sub(r'\d{8}_\d{6}_(\w+?)\.replay\.pkl\.gz', r'STAMP_\1', html)


@pytest.fixture(scope='module')
def dives(tmp_path_factory):
    root = tmp_path_factory.mktemp('warm_dive')
    (root / 'opps.txt').write_text('\n'.join(OPPONENTS) + '\n')
    (root / 'logs').mkdir()
    runs = {}
    puts = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')
        mp.setattr(sweep_cache, 'CACHE_DIR', root / 'cache' / 'sweep')
        mp.setattr(slayer_cache, 'CACHE_DIR', root / 'cache' / 'slayer')
        real_put = sweep_cache.SweepCache.put_column

        def counting_put(self, *a, **kw):
            puts.append(1)
            return real_put(self, *a, **kw)
        mp.setattr(sweep_cache.SweepCache, 'put_column', counting_put)
        old = (sys.argv, os.getcwd())
        try:
            for tag, cache in (('off', False), ('cold', True),
                               ('warm', True)):
                (root / tag).mkdir()
                os.chdir(root / tag)            # blob -> <tag>/userdata/
                argv, out = _args(root, tag, cache)
                sys.argv = ['deep_dive.py'] + argv
                n_before = len(puts)
                deep_dive.main()
                blobs = sorted((root / tag / 'userdata' / 'replay')
                               .glob('*.replay.pkl.gz'))
                assert len(blobs) == 1, blobs
                runs[tag] = {
                    'pages': {p.name: p.read_text()
                              for p in sorted(out.parent.glob('*.html'))},
                    'blob': blobs[0],
                    'state': deep_dive.load_replay_state(str(blobs[0])),
                    'log': (root / 'logs' / f'{tag}.log').read_text(),
                    'puts': len(puts) - n_before,
                }
        finally:
            sys.argv, cwd = old
            os.chdir(cwd)
    return runs


def test_the_dive_is_a_real_best_buddy_dive(dives):
    off = dives['off']
    st = off['state']
    # --split-movesets: one page per moveset (the first is index.html).
    assert len(off['pages']) == len(st['moveset_data']) >= 2
    bb = st['best_buddy']
    assert bb['active'] and not bb['noop']
    for md in st['moveset_data']:
        assert sorted(md['scores']) == sorted(md['scores_l51'])
        assert len(md['scores']) == 4      # {pvpoke, rank1} x {bait, nobait}
        assert any(md['scores'][m] != md['scores_l51'][m]
                   for m in md['scores'])
    assert st['slayer_iter_result']['final']
    assert st['slayer_iter_result_l51']['final']
    assert st['slayer_iter_result_l51'] is not st['slayer_iter_result']
    for html in off['pages'].values():
        c = canonical_page(html)
        assert len(c['text']) > 5_000
        assert any(k.endswith('@51') for k in page_vars(c, 'SCORES_GZ'))


@pytest.mark.parametrize('tag', ['cold', 'warm'])
def test_pages_equal_the_cache_off_pages(dives, tag):
    want = dives['off']['pages']
    got = dives[tag]['pages']
    assert sorted(got) == sorted(want)
    for name in want:
        a = canonical_page(_normalize(want[name]))
        b = canonical_page(_normalize(got[name]))
        for part in ('data', 'text', 'code'):
            assert a[part] == b[part], (tag, name, part)


@pytest.mark.parametrize('tag', ['cold', 'warm'])
def test_blob_values_equal_the_cache_off_blob(dives, tag):
    want = dives['off']['state']
    got = dives[tag]['state']
    assert sorted(got) == sorted(want)
    for k in want:
        if k not in RUN_KEYS:
            assert plain(got[k]) == plain(want[k]), (tag, k)


def test_cold_run_populates_and_warm_run_serves_every_column(dives):
    import overnight_eta
    assert 'sweep cache:' not in dives['off']['log']
    assert dives['off']['puts'] == 0
    assert dives['cold']['puts'] > 0
    assert overnight_eta._agg_hit_ratio(dives['cold']['log']) < 1.0
    n_lines = dives['warm']['log'].count('sweep cache:')
    assert n_lines >= 16           # >= 2 movesets x 4 modes x {L50, L51}
    assert overnight_eta._agg_hit_ratio(dives['warm']['log']) == 1.0
    assert dives['warm']['puts'] == 0


def test_warm_blob_rerenders_the_warm_pages(dives, tmp_path):
    reg = deep_dive._OPPONENT_VARIANT_REGISTRY
    saved = dict(reg)
    try:
        replayed = _render_via_cli(dives['warm']['blob'],
                                   tmp_path / 'index.html')
    finally:
        reg.clear()
        reg.update(saved)
    live = dives['warm']['pages']
    assert sorted(replayed) == sorted(live)
    for name in live:
        a = canonical_page(normalize_run_specific(live[name]))
        b = canonical_page(normalize_run_specific(replayed[name]))
        for part in ('data', 'text', 'code'):
            assert a[part] == b[part], (name, part)


def test_best_buddy_page_grids_are_the_blob_planes(dives):
    state = dives['warm']['state']
    n = sum(_grid_checks(h, state) for h in dives['warm']['pages'].values())
    # 3 pages x 2 planes x 4 modes x {L50, L51}
    assert n >= 3 * 2 * 4 * 2
    assert Path(dives['warm']['blob']).exists()
