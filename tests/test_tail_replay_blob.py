"""Replay blob: write/read round trips, old-format reads, and replay renders.

A dive dumps its render-input state (``deep_dive.dump_replay_state``) and
``scripts/replay_analysis.py`` re-renders the page from it. The blob's
on-disk format may change (an optimization), so everything here compares
VALUES, never bytes:

* ``plain`` reduces a state to plain JSON-able values: containers by their
  items (a list, a tuple and a 1-D ndarray of equal items compare equal;
  ndarray integer widths do not matter), dataclass objects by their fields,
  floats exactly (``float.hex``), ints and floats kept apart.
* the live dive and a re-render of its own blob through the
  replay_analysis CLI give equal pages under
  ``test_tail_page_contract.canonical_page`` (embedded data, visible text,
  JS/CSS);
* every grid a page embeds (``SCORES_GZ`` / ``ENERGY_GZ``) decodes to the
  blob's own plane for that moveset and mode;
* a blob written by the base code (tests/fixtures/tail_replay_old_format,
  a tiny Tinkaton dive with its local paths replaced) still loads to the
  same values and still renders; any new writer must keep reading it.

The tiny dive is website-shaped (--split-movesets, --mirror-slayer with
metric all, --bait both, the mirror population, thresholds, best-buddy)
but small: 24 focal IVs, a 3-species opponent file.
"""
import base64
import dataclasses
import gzip
import hashlib
import json
import multiprocessing
import os
import pickle
import sys
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import load_deep_dive, load_script
from tests.test_tail_page_contract import (canonical_page,
                                           normalize_run_specific, page_vars)

deep_dive = load_deep_dive()

FIXTURE = (Path(__file__).resolve().parent / 'fixtures'
           / 'tail_replay_old_format.replay.pkl.gz')
FIXTURE_EXPECT = FIXTURE.with_name('tail_replay_old_format.json')

OPPONENTS = ['Medicham', 'Azumarill', 'Cramorant']
DIVE_ARGS = [
    'Tinkaton', '--league', 'great', '--species-iv-floor', '4,15,14',
    '--top-movesets', '2', '--opp-ivs', 'both', '--bait', 'both',
    '--reference', 'auto', '--interactive',
    '--mirror-slayer', '--mirror-slayer-metric', 'all',
    '--mirror-slayer-rounds', '1', '--mirror-slayer-pool', '3',
    '--mirror-slayer-show', '3', '--split-movesets',
    '--reserve-cpus', str(max(0, multiprocessing.cpu_count() - 4)),
    '--no-cache', '--no-sweep-cache', '--quiet', '--log-file', '/dev/null',
]


# ---------------------------------------------------------------------------
# Value reduction
# ---------------------------------------------------------------------------

def plain(o):
    """A state reduced to comparable plain values (see module docstring)."""
    if isinstance(o, dict):
        items = [(plain(k), plain(v)) for k, v in o.items()]
        return {'dict': sorted(items, key=lambda kv: json.dumps(kv[0]))}
    if isinstance(o, np.ndarray):
        if o.ndim == 0:
            return plain(o.item())
        return [plain(x) for x in o]
    if isinstance(o, (list, tuple)):
        return [plain(x) for x in o]
    if isinstance(o, (set, frozenset)):
        return {'set': sorted((plain(x) for x in o), key=json.dumps)}
    if isinstance(o, (bool, np.bool_)):
        return {'bool': bool(o)}
    if isinstance(o, (int, np.integer)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return {'float': float(o).hex()}
    if o is None or isinstance(o, str):
        return o
    if dataclasses.is_dataclass(o):
        return {'obj': type(o).__qualname__,
                'fields': plain({f.name: getattr(o, f.name)
                                 for f in dataclasses.fields(o)})}
    if hasattr(o, '__dict__'):
        return {'obj': type(o).__qualname__, 'fields': plain(vars(o))}
    raise TypeError(f'plain(): no reduction for {type(o)!r}')


def plain_sha(o):
    blob = json.dumps(plain(o), sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(blob.encode()).hexdigest()


def test_plain_keeps_values_and_drops_container_spelling():
    a = {'x': [1, 2, 3], 'y': (0.1, -0.0), 'z': {(1, 2): None}}
    b = {'z': {(1, 2): None}, 'y': [0.1, -0.0],
         'x': np.array([1, 2, 3], dtype=np.int16)}
    assert plain(a) == plain(b)
    assert plain({'x': [1]}) != plain({'x': [1.0]})      # int vs float
    assert plain({'x': [True]}) != plain({'x': [1]})     # bool vs int
    assert plain({'y': 0.0}) != plain({'y': -0.0})       # exact floats
    assert plain({'x': [1, 2]}) != plain({'x': [2, 1]})  # order counts


# ---------------------------------------------------------------------------
# Round trips
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class _Rec:
    name: str
    value: float


def _synthetic_state():
    rng = np.random.default_rng(7)
    return {
        'species': 'Aegislash (Shield)', 'league': 'great', 'shadow': True,
        'html_path': 'out/index.html', 'reference_idx': -1,
        'shield_scenarios': [(s0, s1) for s0 in range(3) for s1 in range(3)],
        'moveset_data': [{
            'label': 'PSYCHO_CUT / SHADOW_BALL, GYRO_BALL',
            'scores': {'pvpoke': [0, 500, 1000, 437],
                       'rank1:nobait:e1': list(range(40))},
            'energy': {'pvpoke': [0, 100, 37, 12]},
            'meta': [(0, 15, 15, 50.0, 1499, 101.25, 160.5, 133),
                     (15, 15, 15, 41.5, 1500, 120.0, 140.0, 120)],
        }],
        'mirror_population': {
            'arms': [{'scores': {'bait': rng.integers(0, 1000, (4, 9, 3),
                                                      dtype=np.int16),
                                 'nobait': np.zeros((4, 9, 3), np.int16)}}],
            'members': [(0, 15, 15), (4, 15, 14)],
            'engine_hash': 'abc', 'gamemaster_hash': None,
        },
        'floats': [1 / 3, 0.1 + 0.2, -0.0, 1e-300, float('inf')],
        'records': [_Rec('a', 2.5), _Rec('b', -1.0)],
        'by_pair': {(0, 1): (0.25, 0.75), (2, 0): (1.0, 0.0)},
        'tags': {'x', 'y'},
        'thresholds': None,
    }


def test_synthetic_state_round_trips_every_value(tmp_path):
    state = _synthetic_state()
    path = str(tmp_path / 'syn.replay.pkl.gz')
    assert deep_dive.dump_replay_state(state, path) == path
    loaded = deep_dive.load_replay_state(path)
    assert plain(loaded) == plain(state)
    # The transport-only registry key never reaches the caller.
    assert set(loaded) == set(state)


def test_variant_registry_travels_with_the_blob(tmp_path):
    reg = deep_dive._OPPONENT_VARIANT_REGISTRY
    saved = dict(reg)
    try:
        reg.clear()
        reg['Forretress (Bug Bite)'] = ('Forretress', False)
        path = str(tmp_path / 'reg.replay.pkl.gz')
        deep_dive.dump_replay_state({'species': 'Marill', 'league': 'great',
                                     'x': 1}, path)
        reg.clear()
        loaded = deep_dive.load_replay_state(path)
        assert loaded == {'species': 'Marill', 'league': 'great', 'x': 1}
        assert dict(reg) == {'Forretress (Bug Bite)': ('Forretress', False)}
    finally:
        reg.clear()
        reg.update(saved)


def test_dump_failure_returns_none_and_does_not_raise(tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    # A directory path under a regular file cannot be created.
    assert deep_dive.dump_replay_state(
        {'species': 'Marill', 'league': 'great'},
        str(blocker / 'sub' / 'x.replay.pkl.gz')) is None


# ---------------------------------------------------------------------------
# A live tiny dive, its blob, and replay renders
# ---------------------------------------------------------------------------

@pytest.fixture(scope='module')
def tiny_dive(tmp_path_factory):
    """Run the tiny website-shaped dive once; return its pages and blob."""
    root = tmp_path_factory.mktemp('tail_dive')
    (root / 'opps.txt').write_text('\n'.join(OPPONENTS) + '\n')
    out = root / 'live' / 'index.html'
    old = (sys.argv, os.getcwd(), os.environ.get('GOPVPSIM_PIN_DATA_CACHE'))
    os.environ['GOPVPSIM_PIN_DATA_CACHE'] = '1'   # spawned workers too
    os.chdir(root)                                # blob -> root/userdata/
    sys.argv = (['deep_dive.py'] + DIVE_ARGS
                + ['--opponents-file', str(root / 'opps.txt'),
                   '--html', str(out)])
    try:
        deep_dive.main()
    finally:
        sys.argv = old[0]
        os.chdir(old[1])
        if old[2] is None:
            os.environ.pop('GOPVPSIM_PIN_DATA_CACHE', None)
        else:
            os.environ['GOPVPSIM_PIN_DATA_CACHE'] = old[2]
    blobs = sorted((root / 'userdata' / 'replay').glob('*.replay.pkl.gz'))
    assert len(blobs) == 1
    pages = {p.name: p.read_text() for p in sorted(out.parent.glob('*.html'))}
    return {'root': root, 'blob': blobs[0], 'pages': pages}


def _render_via_cli(blob, out_html):
    replay_analysis = load_script('replay_analysis')
    old = sys.argv
    sys.argv = ['replay_analysis.py', str(blob), '--html', str(out_html)]
    try:
        replay_analysis.main()
    finally:
        sys.argv = old
    return {p.name: p.read_text()
            for p in sorted(Path(out_html).parent.glob('*.html'))}


def _grid_checks(page_html, state):
    """Compare every packed grid a page embeds against the blob's planes.
    Returns how many grids were compared."""
    c = canonical_page(page_html)
    data = page_vars(c, 'DATA')
    labels = [m['label'] for m in data['movesets']]
    by_label = {md['label']: md for md in state['moveset_data']}
    n = 0
    for var, plane in (('SCORES_GZ', 'scores'), ('ENERGY_GZ', 'energy')):
        grids = page_vars(c, var)
        assert grids, var
        for key, values in grids.items():
            mi, mode = key.split('_', 1)
            l51 = mode.endswith('@51')
            mode = mode[:-3] if l51 else mode
            md = by_label[labels[int(mi)]]
            src = md[plane + '_l51' if l51 else plane][mode]
            assert values == [int(v) for v in src], (var, key)
            n += 1
    return n


def test_tiny_dive_is_non_trivial(tiny_dive):
    pages = tiny_dive['pages']
    assert len(pages) == 2                      # --split-movesets
    state = deep_dive.load_replay_state(tiny_dive['blob'])
    assert len(state['moveset_data']) == 2
    assert state['slayer_iter_result'] and state['mirror_population']
    for html in pages.values():
        c = canonical_page(html)
        assert len(c['data']['json_blocks']) >= 2   # matchup clusters, build
        assert len(c['text']) > 5_000
        scores = next(iter(page_vars(c, 'SCORES_GZ').values()))
        assert len(set(scores)) > 5 and min(scores) < 500 < max(scores)


def test_replay_cli_rerenders_the_live_pages(tiny_dive, tmp_path):
    replayed = _render_via_cli(tiny_dive['blob'], tmp_path / 'index.html')
    assert sorted(replayed) == sorted(tiny_dive['pages'])
    for name, live in tiny_dive['pages'].items():
        a = canonical_page(normalize_run_specific(live))
        b = canonical_page(normalize_run_specific(replayed[name]))
        for part in ('data', 'text', 'code'):
            assert a[part] == b[part], (name, part)


def test_page_grids_are_the_blob_planes(tiny_dive):
    state = deep_dive.load_replay_state(tiny_dive['blob'])
    n = sum(_grid_checks(h, state) for h in tiny_dive['pages'].values())
    assert n >= 2 * 16          # 2 pages x (8 score + 8 energy grids)


def test_live_blob_round_trips_through_dump(tiny_dive, tmp_path):
    first = deep_dive.load_replay_state(tiny_dive['blob'])
    again = str(tmp_path / 'again.replay.pkl.gz')
    assert deep_dive.dump_replay_state(first, again) == again
    assert plain(deep_dive.load_replay_state(again)) == plain(first)


# ---------------------------------------------------------------------------
# A blob written by the base code
# ---------------------------------------------------------------------------

def test_old_format_blob_loads_to_the_recorded_values():
    """Pins the current output of loading a frozen blob written by the base
    writer: a new blob format must keep reading it to the same values."""
    want = json.loads(FIXTURE_EXPECT.read_text())
    reg = deep_dive._OPPONENT_VARIANT_REGISTRY
    saved = dict(reg)
    try:
        reg.clear()
        state = deep_dive.load_replay_state(str(FIXTURE))
        assert dict(reg) == {k: tuple(v) for k, v in want['registry'].items()}
    finally:
        reg.clear()
        reg.update(saved)
    assert state['species'] == want['species'] == 'Tinkaton'
    assert sorted(state) == want['keys']
    assert [md['label'] for md in state['moveset_data']] == want['labels']
    md0 = state['moveset_data'][0]
    assert md0['scores']['pvpoke'][:12] == want['scores0_pvpoke_head']
    assert plain_sha(state) == want['plain_sha256']


def test_old_format_blob_renders_its_own_planes(tmp_path):
    reg = deep_dive._OPPONENT_VARIANT_REGISTRY
    saved = dict(reg)
    try:
        pages = _render_via_cli(FIXTURE, tmp_path / 'index.html')
        state = deep_dive.load_replay_state(str(FIXTURE))
    finally:
        reg.clear()
        reg.update(saved)
    assert len(pages) == 2
    assert sum(_grid_checks(h, state) for h in pages.values()) >= 32
