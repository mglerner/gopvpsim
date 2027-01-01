"""The which-build JSON sidecar (scripts/which_build_export.py).

Contract: docs/which_build_export_format.md. The gobattlekit app parses
these files, so the tests pin the layout a reader depends on -- the member
mask's bit order, that the counts are the page's own, the manifest's keys --
against the builds the section itself was rendered from.
"""
import copy
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import which_build_export as X  # noqa: E402


def test_mask_bit_order_is_atk_def_sta_msb_first():
    # Rows are (atk_iv, def_iv, sta_iv, level); the mask is over IV triples,
    # not over row numbers, so a dive with an IV floor packs the same way.
    meta = np.array([[0, 0, 0, 20.0], [0, 0, 1, 20.0], [15, 15, 15, 19.5],
                     [1, 2, 3, 21.0]])
    text = X.pack_mask(meta, [True, False, True, True])
    raw = __import__('base64').b64decode(text)
    assert len(raw) == 512
    assert raw[0] == 0b10000000          # index 0 is bit 7 of byte 0
    assert raw[511] == 0b00000001        # index 4095 is the last bit
    assert X.unpack_mask(text) == [(0, 0, 0), (1, 2, 3), (15, 15, 15)]


def test_simulated_at_reads_the_blob_time_stamp():
    assert X.simulated_at(
        '/x/20261219_042411_Altaria_great.replay.pkl.gz') == (
            '2026-12-19T04:24:11')
    assert X.simulated_at('dive.replay.pkl.gz') is None
    assert X.simulated_at(None) is None


@pytest.fixture(scope='module')
def prepared(both_tier_state):
    import deep_dive_which_build as W
    state = copy.deepcopy(both_tier_state)
    return state, W.prepare(state, state['replay_blob_path'])


def test_sidecar_of_a_dive_with_no_builds_is_still_a_valid_document(prepared):
    # The fixture dive is 48 spreads against six opponents: the section finds
    # no build on it. The builds themselves are pinned on a real blob in
    # tests/test_which_build_section.py
    # (test_which_build_sidecar_carries_the_builds_the_section_printed).
    state, all_facts = prepared
    ab = all_facts[0]['_builds']
    doc = X.sidecar(state, 0, all_facts[0], 'dive.html')
    json.dumps(doc)                                    # plain JSON types
    assert (doc['format'], doc['version']) == ('pogodives-which-build', 1)
    assert doc['species'] == state['species']
    assert doc['league'] == state['league']
    assert {k: doc['stamps'][k] for k in state['bake_stamp']} == state[
        'bake_stamp']
    # Keys the gobattlekit app asked for (all added to v1; pre-change the
    # document had none of them).
    assert re.fullmatch(r'[0-9a-f]{12}', doc['stamps']['opponent_pool_hash'])
    assert doc['species_id'] == X.find_entry_id(state)
    assert doc['level_cap']['max_level'] is None       # unchanged meaning
    assert doc['level_cap']['league_max_level'] == 50.0
    assert doc['moveset']['label'] == state['moveset_data'][0]['label']
    assert doc['n_decision_cells'] == len(doc['cells']) == len(
        ab['frame']['cells'])
    assert [p['key'] for p in doc['presets']] == list(ab['presets'])
    assert X.sidecar(state, 0, {'_failed': True}) is None
    assert X.sidecar(state, 0, {'_builds': None}) is None


def test_write_sidecars_replaces_stale_files_and_the_manifest_lists_them(
        prepared, tmp_path):
    state, all_facts = prepared
    state = dict(state, html_path=str(tmp_path / 'malamar-great-league'
                                      / 'index.html'))
    d = tmp_path / 'malamar-great-league'
    d.mkdir()
    (d / 'which_build.m7.json').write_text('{}')       # an older render's
    names = X.write_sidecars(state, all_facts, {0: 'index.html'})
    assert 'which_build.m0.json' in names
    assert not (d / 'which_build.m7.json').exists()
    man = X.build_manifest(tmp_path)
    assert man['format'] == 'pogodives-which-build-manifest'
    assert man['version'] == X.VERSION
    row = next(f for f in man['files'] if f['moveset_index'] == 0)
    assert row['url'] == 'malamar-great-league/which_build.m0.json'
    assert row['page'] == 'malamar-great-league/index.html'
    data = (d / 'which_build.m0.json').read_bytes()
    assert row['bytes'] == len(data)
    assert row['sha256'] == __import__('hashlib').sha256(data).hexdigest()
    assert json.loads((tmp_path / 'which_build' / 'manifest.json')
                      .read_text()) == man
    # Added for the app: the sidecar's Meta Explorer file, the pages with
    # no builds, and one id written into both manifests. Pre-change:
    # none of these keys, and the pgdx manifest was left untouched.
    assert row['pgdx'] is None and row['species_id'] == X.find_entry_id(state)
    assert man['no_builds'] == []
    (d / 'vintage.toml').write_text('')
    (d / 'index.html').write_text('')
    (d / 'index_m1_x.html').write_text('')
    meta = tmp_path / 'meta' / 'data'
    meta.mkdir(parents=True)
    core = {'file': 'a.core.pgdx', 'sha256': 'ab' * 32, 'kind': 'core',
            'variant': 'default', 'slug': row['slug'], 'moveset_index': 0}
    (meta / 'manifest.json').write_text(json.dumps(
        {'format': 'pgdx-manifest', 'version': 2,
         'files': [core, dict(core, kind='planes', file='a.planes.pgdx')]}))
    man2 = X.build_manifest(tmp_path)
    assert man2['no_builds'] == ['malamar-great-league/index_m1_x.html']
    row2 = next(f for f in man2['files'] if f['moveset_index'] == 0)
    assert row2['pgdx'] == {'file': 'a.core.pgdx', 'sha256': 'ab' * 32}
    stamped = json.loads((meta / 'manifest.json').read_text())
    assert stamped['publish_id'] == man2['publish_id'] != man['publish_id']
    assert stamped['files'] == [core, dict(core, kind='planes',
                                           file='a.planes.pgdx')]
    assert X.build_manifest(tmp_path)['publish_id'] == man2['publish_id']
    # An arm with no builds writes nothing and clears what was there.
    assert X.write_sidecars(state, []) == []
    assert not list(d.glob('which_build.m*.json'))


def test_manifest_refuses_a_file_of_another_version(tmp_path):
    d = tmp_path / 'x-great-league'
    d.mkdir()
    (d / 'which_build.m0.json').write_text(json.dumps(
        {'format': X.FORMAT, 'version': X.VERSION + 1}))
    with pytest.raises(ValueError, match='re-render'):
        X.build_manifest(tmp_path)
