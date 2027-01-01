"""`#mons=` on a dive page: the reader's own Pokemon carried in the URL hash
(docs/mons_hash_format.md). The gobattlekit app builds these links, so the
entry format is a published contract.

Pre-fix (before the feature, 2026-12-31): a page ignored the key; the
manual-entry list stayed empty and no record was built.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()
ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / 'scripts' / 'deep_dive_engine.js'
BOOT_JS = ROOT / 'tests' / 'dive_boot.js'


def _parse(hash_, ids, mega=(), top=51.0):
    src = JS.read_text()
    a = src.index("var MONS_HASH_KEY = 'mons';")
    b = src.index('// At load: put the hash')
    prog = (src[a:b] + '\nconsole.log(JSON.stringify(parseMonsHash('
            + ', '.join(json.dumps(x) for x in (hash_, ids, list(mega), top))
            + ')));')
    res = subprocess.run(['node', '-e', prog], capture_output=True, text=True,
                         check=True, timeout=30)
    return json.loads(res.stdout)


IDS = {'golisopod_shadow': 'Golisopod (Shadow)',
       'wimpod_shadow': 'Wimpod (Shadow)'}


def test_no_key_is_not_a_request():
    assert _parse('#wb=flat', IDS) is None
    assert _parse('', IDS) is None


def test_entries_resolve_by_species_id_and_keep_the_other_hash_keys():
    r = _parse('#wb=flat&mons=golisopod_shadow:4/13/15:29.5:l,'
               'wimpod:0/15/14:s,WIMPOD_SHADOW:1/2/3&x=1', IDS)
    assert r['skipped'] == 0 and r['truncated'] == 0 and r['megaBase'] == 0
    a, b, c = r['mons']
    assert (a['species_key'], a['atk_iv'], a['def_iv'], a['sta_iv'],
            a['level'], a['is_shadow'], a['lucky']) == (
        'Golisopod (Shadow)', 4, 13, 15, 29.5, True, True)
    # the s flag and the _shadow suffix are the same thing; no level = null
    assert (b['species_key'], b['level'], b['is_shadow'], b['lucky']) == (
        'Wimpod (Shadow)', None, True, False)
    assert c['species_key'] == 'Wimpod (Shadow)' and c['name'] == 'Wimpod'


def test_percent_encoding_is_accepted():
    r = _parse('#mons=wimpod_shadow%3A1%2F2%2F3%2Cwimpod_shadow%3A4%2F5%2F6',
               IDS)
    assert [m['atk_iv'] for m in r['mons']] == [1, 4]


@pytest.mark.parametrize('entry', [
    'golisopod:4/13/15',            # plain copy on a shadow page
    'sableye:4/13/15',              # another species
    'golisopod_shadow:4/13/16',     # IV out of range
    'golisopod_shadow:4-13-15',     # wrong separator
    'golisopod_shadow',             # no IVs
    'golisopod_shadow:4/13/15:99',  # level past the table
])
def test_an_entry_the_page_cannot_use_is_counted_not_loaded(entry):
    r = _parse('#mons=' + entry + ',golisopod_shadow:1/1/1', IDS)
    assert r['skipped'] == 1 and len(r['mons']) == 1


def test_an_unknown_trailing_field_is_ignored_not_fatal():
    # room for a later version's field without breaking shipped pages
    r = _parse('#mons=golisopod_shadow:4/13/15:cp1498:29', IDS)
    assert r['skipped'] == 0 and r['mons'][0]['level'] == 29


def test_past_the_limit_is_left_out_and_counted():
    r = _parse('#mons=' + ','.join(['golisopod_shadow:1/1/1'] * 203), IDS)
    assert len(r['mons']) == 200 and r['truncated'] == 3


def test_a_plain_copy_counts_as_the_mega_but_a_shadow_never_does():
    ids = {'sableye_mega': 'Sableye (Mega)', 'sableye': 'Sableye (Mega)'}
    r = _parse('#mons=sableye:4/13/15:47.5,sableye_shadow:4/13/15,'
               'sableye_mega:1/1/1', ids, mega=['sableye'])
    assert r['megaBase'] == 1 and r['skipped'] == 1
    assert [(m['species_key'], m['mega_base']) for m in r['mons']] == [
        ('Sableye (Mega)', True), ('Sableye (Mega)', False)]


def test_species_id_map_covers_the_page_species_and_its_pre_evolutions():
    f = dd._mons_hash_species
    assert f('Golisopod (Shadow)', {'Wimpod (Shadow)': ['Golisopod (Shadow)'],
                                    'Golisopod (Shadow)': ['Golisopod (Shadow)']},
             True) == {'speciesIds': {'golisopod_shadow': 'Golisopod (Shadow)',
                                      'wimpod_shadow': 'Wimpod (Shadow)'},
                       'megaBaseIds': []}
    assert f('Sableye (Mega)', {}, False) == {
        'speciesIds': {'sableye_mega': 'Sableye (Mega)',
                       'sableye': 'Sableye (Mega)'},
        'megaBaseIds': ['sableye']}
    assert f('Charizard (Mega X)', {}, False)['megaBaseIds'] == ['charizard']
    assert f('Sableye', {}, False)['megaBaseIds'] == []


def test_a_middle_evolution_page_accepts_its_pre_evolutions():
    # Pre-fix: [] for every species, so a Wartortle page baked
    # speciesIds == {'wartortle': 'Wartortle'} and skipped a Squirtle.
    assert dd._pre_evolutions('Wartortle') == ['Squirtle']
    assert dd._pre_evolutions('Wartortle (Shadow)') == ['Squirtle (Shadow)']
    assert dd._pre_evolutions('Marill') == ['Azurill']
    # A final form's pre-evolutions come from _load_pre_to_finals, and the
    # gamemaster's parent link for Raticate names Alolan Rattata: stay out.
    assert dd._pre_evolutions('Blastoise') == []
    assert dd._pre_evolutions('Raticate') == []
    assert dd._pre_evolutions('Charizard (Mega X)') == []
    assert dd._pre_evolutions('Squirtle') == []


def test_a_mega_page_in_a_capped_league_states_the_over_cap_assumption():
    # Pre-fix: no such note on any page.
    note = dd._mega_cap_note('Sableye (Mega)', 'great')
    assert 'id="mega-cap-note"' in note and '1500' in note
    assert 'not confirmed' in note and 'not tested' in note
    assert dd._mega_cap_note('Sableye (Mega)', 'master') == ''
    assert dd._mega_cap_note('Sableye', 'great') == ''


@pytest.mark.render
def test_a_rendered_page_loads_the_hash_into_the_collection(small_dive_html,
                                                           tmp_path):
    data = re.search(r'"speciesIds": (\{[^}]*\})', small_dive_html)
    assert data, 'the page bakes no speciesIds'
    ids = json.loads(data.group(1))
    sid = next(iter(ids))
    path = tmp_path / 'page.html'
    path.write_text(small_dive_html)
    ev = ('JSON.stringify([state.manualMons.length, '
          '(state.userRecords || []).length, state.monsHashNote, '
          'state.manualMons[0].species_key])')

    def boot(hash_):
        res = subprocess.run(['node', str(BOOT_JS), str(path), hash_, '',
                              json.dumps([{'ev': ev}])],
                             capture_output=True, text=True, check=True,
                             timeout=60)
        out = json.loads(res.stdout)
        assert out['booted'] and out['errors'] == [], out['errors']
        return out['snaps'][-1]

    snap = boot(f'#mons={sid}:15/15/15,nosuchmon:1/1/1')
    assert 'error' not in snap, snap
    n_manual, n_rec, note, key = json.loads(snap['val'])
    assert (n_manual, n_rec, key) == (1, 1, ids[sid])
    assert note.startswith('1 Pokemon loaded from the link; 1 skipped')
    # the key stays in the fragment, beside whatever else is there
    assert f'mons={sid}:15/15/15' in snap['hash']
