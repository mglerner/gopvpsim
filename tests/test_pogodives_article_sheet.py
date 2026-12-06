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
