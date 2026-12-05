"""cramorant_policy_lab.load_pool must load BOTH league pools.

Pre-fix (2026-09-10..12): load_pool('great') raised
``AttributeError: 'list' object has no attribute 'split'`` on the two
Thievul rows of opponent_pools/gl_top50_plus_cs.txt that carry a
``charged=`` override -- _parse_opponent_pool_line returns that override
as a list, and the lab still split it as a string. The Great League half
of the PoGoDives strat certification (and the rebalance tripwire that
points at it) was un-runnable.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

pytestmark = pytest.mark.integration  # get_default_moveset reads rankings


@pytest.mark.parametrize('league, floor', [('great', 60), ('ultra', 50)])
def test_load_pool_loads_both_leagues(league, floor):
    from cramorant_policy_lab import load_pool
    pool, _skipped = load_pool(league)
    assert len(pool) >= floor
    for _display, _base, _shadow, fast, charged in pool:
        assert isinstance(fast, str) and fast
        assert isinstance(charged, list) and all(isinstance(c, str)
                                                 for c in charged)


def test_pool_keeps_moveset_override_rows(tmp_path, monkeypatch):
    """Two same-species rows with `charged=` overrides load as two distinct
    rows. Synthetic pool file: the committed GL pool carried two such Thievul
    rows from 21775e8 until the inclusion table was trimmed, so the real file
    no longer exercises the override path."""
    import cramorant_policy_lab as lab
    f = tmp_path / 'pool.txt'
    f.write_text('Thievul | fast=SUCKER_PUNCH | charged=NIGHT_SLASH,ICY_WIND\n'
                 'Thievul | fast=SUCKER_PUNCH | charged=NIGHT_SLASH,PLAY_ROUGH\n'
                 'Azumarill\n')
    monkeypatch.setitem(lab.POOLS, 'great', f)
    pool, skipped = lab.load_pool('great')
    assert not skipped and len(pool) == 3
    thievul = [row for row in pool if row[1] == 'Thievul']
    assert len(thievul) == 2
    assert {tuple(row[4]) for row in thievul} == {
        ('NIGHT_SLASH', 'ICY_WIND'), ('NIGHT_SLASH', 'PLAY_ROUGH')}
