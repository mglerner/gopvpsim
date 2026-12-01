"""IV enumeration on the cold-dive hot path, against an in-test reference.

``iv_rank`` (opponent rank-1 IVs, screening, collection ranks) and
``compute_iv_metadata`` (the focal sweep's IV axis) are the single-core
parent-side cost a profile of a cold dive puts at the top (best_level ->
cp, ~8M cp() calls on a small dive). Both are obvious vectorization
targets, and a vectorized rewrite that changes one level choice, one
float in a stat product, or the order of one tie would move every
downstream column without failing any existing test: the existing ones
pin rank 1, the entry count and sortedness, not the full table.

The reference here is written from the published formula, not from the
library: CP = floor((A+a) * sqrt(D+d) * sqrt(S+s) * cpm^2 / 10), min 10,
evaluated in PvPoke's operation order (Pokemon.js), level = the highest
CPM level at or under the cap and the league's max level, scanned from
the top; Aegislash (Blade) rounds half levels down; shadow multiplies
attack by 6/5 and defense by the game's float32 5/6; ranks sort by stat
product, then IV sum, both descending, remaining ties in (a, d, s)
enumeration order. Only the CPM table and base stats are shared data.
"""
import math

import pytest

from gopvpsim.pokemon import (CPM, LEAGUE_CAPS, LEAGUE_MAX_LEVEL, get_species,
                              iv_rank)
from tests.conftest import load_deep_dive

load_deep_dive()                # puts scripts/ on sys.path
from deep_dive_lib.sweep import compute_iv_metadata  # noqa: E402

SHADOW_DEF = 0.8333333134651184     # float32(5/6), the game's stored constant


def _ref_cp(b, a, d, s, lv):
    cpm = CPM[lv]
    return max(10, math.floor((b['atk'] + a) * math.sqrt(b['def'] + d)
                              * math.sqrt(b['hp'] + s) * cpm ** 2 / 10))


def _ref_table(species, league, shadow=False, max_level=None, floor=(0, 0, 0)):
    """Canonical-order rows (a, d, s, level, cp, atk, def, hp, sp)."""
    b = get_species(species)
    cap = LEAGUE_CAPS[league]
    top = LEAGUE_MAX_LEVEL[league] if max_level is None else max_level
    levels = sorted((lv for lv in CPM if lv <= top), reverse=True)
    rows = []
    for a in range(floor[0], 16):
        for d in range(floor[1], 16):
            for s in range(floor[2], 16):
                lv = next((x for x in levels if _ref_cp(b, a, d, s, x) <= cap), None)
                if lv is None:
                    continue
                if species == 'Aegislash (Blade)' and lv % 1:
                    lv -= 0.5
                cpm = CPM[lv]
                atk, de = (b['atk'] + a) * cpm, (b['def'] + d) * cpm
                if shadow:
                    atk, de = atk * (6 / 5), de * SHADOW_DEF
                hp = math.floor((b['hp'] + s) * cpm)
                rows.append((a, d, s, lv, _ref_cp(b, a, d, s, lv), atk, de, hp,
                             atk * de * hp))
    return rows


def _ref_rank(rows):
    order = sorted(range(len(rows)),
                   key=lambda i: (-rows[i][8], -(sum(rows[i][:3])), i))
    return [rows[i] for i in order]


RANK_CASES = [
    ('Azumarill', 'great', False, None),
    ('Medicham', 'great', True, None),          # shadow multipliers
    ('Tinkaton', 'great', False, 51.0),         # best-buddy ceiling
    ('Aegislash (Blade)', 'great', False, None),  # whole-level rounding
    ('Registeel', 'ultra', False, None),
    ('Mewtwo', 'master', False, None),          # uncapped: everyone at max level
]


@pytest.mark.parametrize('species,league,shadow,max_level', RANK_CASES)
def test_iv_rank_full_table_matches_reference(species, league, shadow, max_level):
    got = iv_rank(species, league=league, shadow=shadow, max_level=max_level)
    want = _ref_rank(_ref_table(species, league, shadow, max_level))
    assert len(got) == len(want) == 4096
    rows = [(e['atk_iv'], e['def_iv'], e['sta_iv'], e['level'], e['cp'],
             e['atk'], e['def_'], e['hp'], e['stat_product']) for e in got]
    bad = [i for i in range(len(want)) if rows[i] != want[i]]
    assert not bad, f"{len(bad)} rows differ; first at rank {bad[0] + 1}: " \
                    f"got {rows[bad[0]]}, want {want[bad[0]]}"
    assert [e['rank'] for e in got] == list(range(1, len(got) + 1))
    # Non-trivial: real level variety under a CP cap, real ties settled.
    if league != 'master':
        assert len({r[3] for r in want}) >= 4
    sps = [r[8] for r in want]
    assert len(sps) - len(set(sps)) >= (1 if league == 'master' else 0)


META_CASES = [
    ('Tinkaton', 'great', False, None, (10, 10, 10)),
    ('Machamp', 'great', True, 51.0, (12, 13, 13)),
    ('Aegislash (Shield)', 'great', False, None, None),
    ('Swampert', 'ultra', True, None, (14, 0, 14)),
]


@pytest.mark.parametrize('species,league,shadow,max_level,floor', META_CASES)
def test_compute_iv_metadata_matches_reference(species, league, shadow,
                                               max_level, floor):
    got = compute_iv_metadata(species, league, shadow=shadow, iv_floor=floor,
                              focal_max_level=max_level)
    want = _ref_table(species, league, shadow, max_level, floor or (0, 0, 0))
    rows = [(m['atk_iv'], m['def_iv'], m['sta_iv'], m['level'], m['cp'],
             m['atk'], m['def_'], m['hp'], m['stat_product']) for m in got]
    assert len(rows) == len(want) >= 8
    assert rows == want
