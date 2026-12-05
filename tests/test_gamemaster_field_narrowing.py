"""Sub-entry gamemaster narrowing (sweep_cache.gamemaster_subset).

The stamp on every sweep / slayer column hashes gm['pokemon'] + gm['moves']
minus a short EXCLUSION list of site-UI fields. Three contracts:

1. Churn in an excluded field moves neither the stamp nor a migration's
   affected set; before the narrowing both moved (whole entries were hashed
   and compared).
2. A sim-read field still moves both.
3. Soundness guard: no excluded field name appears as a string constant
   anywhere under src/ or scripts/ (outside the list's own definition), so
   starting to READ one fails here instead of silently serving stale
   columns. Positive control: the same scanner finds a sim-read field.
"""
import ast
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))
import migrate_cache  # noqa: E402
import sweep_cache  # noqa: E402

EXCLUDED = sweep_cache.NON_SIM_POKEMON_FIELDS | sweep_cache.NON_SIM_MOVE_FIELDS


def _gm():
    return {
        'timestamp': 'x',
        'pokemon': [{'speciesId': 'azumarill', 'speciesName': 'Azumarill',
                     'dex': 184, 'baseStats': {'atk': 112, 'def': 152,
                                               'hp': 225},
                     'released': True, 'searchPriority': 3,
                     'nicknames': ['azu'], 'buddyDistance': 3,
                     'thirdMoveCost': 10000, 'tags': ['shadoweligible']}],
        'moves': [{'moveId': 'BUBBLE', 'power': 7, 'energyGain': 11,
                   'archetype': 'Fast Charge', 'abbreviation': 'Bu'}],
    }


def _stamp(gm):
    blob = json.dumps(sweep_cache.gamemaster_subset(gm), sort_keys=True,
                      separators=(',', ':'))
    return hashlib.md5(blob.encode()).hexdigest()[:12]


def _whole_entry_stamp(gm):
    """The pre-narrowing definition (whole pokemon + moves entries)."""
    blob = json.dumps({'pokemon': gm['pokemon'], 'moves': gm['moves']},
                      sort_keys=True, separators=(',', ':'))
    return hashlib.md5(blob.encode()).hexdigest()[:12]


FOCAL = {'species': 'Azumarill', 'shadow': False, 'fast': 'BUBBLE',
         'charged': []}


def test_excluded_field_churn_moves_neither_stamp_nor_affected_set():
    base = _gm()
    for sec, i, field, new in [('pokemon', 0, 'searchPriority', 9),
                               ('pokemon', 0, 'released', False),
                               ('pokemon', 0, 'nicknames', []),
                               ('pokemon', 0, 'dex', 1),
                               ('pokemon', 0, 'buddyDistance', 5),
                               ('pokemon', 0, 'thirdMoveCost', 1),
                               ('moves', 0, 'archetype', 'Nuke'),
                               ('moves', 0, 'abbreviation', 'B')]:
        assert field in EXCLUDED
        churn = json.loads(json.dumps(base))
        churn[sec][i][field] = new
        assert _stamp(churn) == _stamp(base), field
        # Pre-narrowing value: the whole-entry hash moved on this edit.
        assert _whole_entry_stamp(churn) != _whole_entry_stamp(base), field
        affected, info = migrate_cache.build_gamemaster_delta(base, churn)
        assert info['touched_species'] == [] and info['touched_moves'] == []
        assert affected(FOCAL, FOCAL) is False, field


def test_sim_field_change_still_moves_stamp_and_affected_set():
    base = _gm()
    stat = json.loads(json.dumps(base))
    stat['pokemon'][0]['baseStats']['atk'] = 113
    assert _stamp(stat) != _stamp(base)
    affected, info = migrate_cache.build_gamemaster_delta(base, stat)
    assert info['touched_species'] == ['azumarill']
    assert affected(FOCAL, FOCAL) is True

    move = json.loads(json.dumps(base))
    move['moves'][0]['power'] = 8
    assert _stamp(move) != _stamp(base)
    affected, info = migrate_cache.build_gamemaster_delta(base, move)
    assert info['touched_moves'] == ['BUBBLE']
    assert affected(FOCAL, FOCAL) is True

    # A field PvPoke adds later is hashed until proven unread.
    new_field = json.loads(json.dumps(base))
    new_field['pokemon'][0]['someFutureField'] = 1
    assert _stamp(new_field) != _stamp(base)


def test_subset_does_not_mutate_its_input():
    base = _gm()
    before = json.dumps(base, sort_keys=True)
    sweep_cache.gamemaster_subset(base)
    assert json.dumps(base, sort_keys=True) == before


def _string_constants(path):
    tree = ast.parse(path.read_text(), filename=str(path))
    return {n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def _py_files():
    files = sorted((REPO / 'src').rglob('*.py')) + \
        sorted((REPO / 'scripts').rglob('*.py'))
    assert len(files) >= 60, len(files)   # scanner floor
    return files


def test_no_code_reads_an_excluded_field():
    hits = []
    for p in _py_files():
        found = _string_constants(p) & EXCLUDED
        if p.name == 'sweep_cache.py':
            # The exclusion list itself is the only allowed mention.
            src = p.read_text()
            found = {f for f in found if src.count(repr(f)) > 1}
        if found:
            hits.append((str(p.relative_to(REPO)), sorted(found)))
    assert hits == [], (
        f"excluded gamemaster field(s) now read by code: {hits}. Remove the "
        f"field from sweep_cache.NON_SIM_*_FIELDS (a stamp change: cold "
        f"bake) before reading it.")


def test_scanner_finds_a_sim_read_field():
    """Positive control: the same scan sees 'baseStats' and 'energyGain'."""
    seen = set()
    for p in _py_files():
        seen |= _string_constants(p) & {'baseStats', 'energyGain'}
    assert seen == {'baseStats', 'energyGain'}
