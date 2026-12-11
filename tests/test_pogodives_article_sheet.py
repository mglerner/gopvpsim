"""The Cramorant strategy article's cheat sheet must follow the engine's sheet.

The article's cheat-sheet table is fixed prose in
scripts/render_pogodives_strategy_article.py; the rules it describes live in
battle._POGODIVES_SHEET. Until 2026-12-06 the article gave start 2-1 its own
"dive-rush in a narrow window" row, a rule the engine had dropped on
2026-09-10 (row (2, 1) is None: plain PvPoke).
"""
import re
from pathlib import Path

from gopvpsim import battle

SRC = (Path(__file__).resolve().parent.parent / 'scripts'
       / 'render_pogodives_strategy_article.py').read_text()


def _cheat_rows():
    table = SRC[SRC.index('<table class="cheat">'):]
    table = table[:table.index('</table>')]
    rows = re.findall(r'<td class="sc">([^<]+)</td>\s*(.*?)</tr>', table, re.S)
    out = {}
    for label, body in rows:
        for start in label.split(','):
            mine, theirs = start.strip().split('-')
            out[(int(mine), int(theirs))] = body
    return out


def test_cheat_sheet_covers_all_nine_starts():
    assert set(_cheat_rows()) == set(battle._POGODIVES_SHEET)
    assert len(battle._POGODIVES_SHEET) == 9


def test_plain_pvpoke_rows_match_the_engine_sheet():
    rows = _cheat_rows()
    exempt = {k for k, v in battle._POGODIVES_SHEET.items() if v is None}
    assert exempt, 'no exempt row: the positive control is gone'
    said_plain = {k for k, body in rows.items() if 'Play plain PvPoke' in body}
    assert said_plain == exempt        # pre-fix: {(2, 0)} vs {(2, 0), (2, 1)}


def test_always_rush_rows_match_the_engine_sheet():
    rows = _cheat_rows()
    always = {k for k, v in battle._POGODIVES_SHEET.items()
              if v and v['gate'] == 'always'}
    assert always
    assert {k for k, body in rows.items() if 'Dive-rush always' in body} == always


def test_far_ahead_guard_is_stated_from_a_measurement_not_as_a_table_rule():
    """Until 2026-12-06 three cheat-sheet rows told the reader to shield
    normally when "40+ percentage points ahead" -- a guard that decides
    about 6 of 2,610 corpus battles. The table no longer carries it; one
    paragraph states it with the render-time count."""
    for start, body in _cheat_rows().items():
        assert not re.search(r'ahead\s+on\s+HP|40\s*\+', body), start   # pre-fix: 3 rows
    assert "{lead['moved']}" in SRC and "{lead['cells']:,}" in SRC
    assert 'lead = _lead_guard_effect()' in SRC


def test_lead_guard_measurement_restores_the_engine_constants():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
    import render_pogodives_strategy_article as art
    before = {n: getattr(battle, n) for n in dir(battle)
              if n.startswith(('_POGODIVES_', '_CRAM_'))}
    got = art._lead_guard_effect()
    after = {n: getattr(battle, n) for n in before}
    assert after == before
    assert got['cells'] > 1000 and 0 <= got['moved'] < got['cells'] // 20


def test_cmp_boundaries_take_an_opponent_without_a_battle_link():
    """A dive leaves oppLinks[i] None for an opponent it cannot link to PvPoke
    (a one-charged-move moveset). Pre-fix (2026-12-10, Pyukumuku entered the
    GL pool): TypeError on link['byMode'], which failed the chain's index step."""
    import importlib.util
    import sys
    scripts = Path(__file__).resolve().parent.parent / 'scripts'
    sys.path.insert(0, str(scripts))
    spec = importlib.util.spec_from_file_location('rpsa_under_test', scripts / 'render_pogodives_strategy_article.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    linked = {'id': 'azumarill', 'moves': 'x', 'byMode': {'pvpoke': {'lvl': 40, 'ivs': [0, 15, 15]}}}
    data = {'opponents': ['Pyukumuku', 'Azumarill'], 'oppLinks': [None, linked]}
    atk, bounds = mod._cmp_boundaries(data, 'great')
    assert len(atk) == 4096
    with_link = mod._cmp_boundaries({'opponents': ['Azumarill'], 'oppLinks': [linked]}, 'great')[1]
    # the unlinked opponent neither crashes nor disturbs the linked one's result
    assert [b for b in bounds if b['name'] == 'Azumarill'] == with_link
