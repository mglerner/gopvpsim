"""build_matchup_web.py --policy (PLAN2 A7; the default is owner decision O3).

``run_matrix`` plays ``policy`` on both seats through
``sweep.tier_policies``. The default stays PvPoke play (``pvpoke_dp`` x2),
cell for cell the pre-A7 call; ``--policy pogodives`` plays the PoGoDives
strat on both seats and says so in the subtitle. Pre-fix there was no
``--policy`` (argparse exit 2) and ``run_matrix`` took no policy.
"""
import re
import sys

import pytest

from tests.conftest import load_deep_dive

load_deep_dive()                            # puts scripts/ on sys.path
import build_matchup_web as W               # noqa: E402

from gopvpsim.battle import pogodives_dp, pvpoke_dp, simulate  # noqa: E402

POOL = ['Malamar', 'Medicham', 'Azumarill', 'Lanturn']


@pytest.fixture(scope='module')
def entries(tmp_path_factory):
    pool = tmp_path_factory.mktemp('mw') / 'pool.txt'
    pool.write_text('\n'.join(POOL) + '\n')
    ents, skipped = W.load_pool(str(pool))
    assert not skipped and len(ents) == len(POOL)
    return ents


def _direct(entries, pol):
    """The matrix re-derived with ``pol`` on both seats, fresh battlers."""
    n = len(entries)
    out = {f'{a}-{b}': [[None] * n for _ in range(n)]
           for a, b in W.SHIELD_SCENARIOS}
    for i, ei in enumerate(entries):
        for j, ej in enumerate(entries):
            if i == j:
                continue
            for a, b in W.SHIELD_SCENARIOS:
                bp0 = W.make_battle_pokemon(ei['base'], ei['fast'],
                                            ei['charged'], 'great', a,
                                            *ei['ivs'], shadow=ei['shadow'])
                bp1 = W.make_battle_pokemon(ej['base'], ej['fast'],
                                            ej['charged'], 'great', b,
                                            *ej['ivs'], shadow=ej['shadow'])
                bp0.reset_for_battle(a, opponent=bp1)
                bp1.reset_for_battle(b, opponent=bp0)
                r = simulate(bp0, bp1, charged_policy_0=pol,
                             charged_policy_1=pol)
                out[f'{a}-{b}'][i][j] = round(r.pvpoke_score(0))
    return out


def _n_diff(x, y):
    return sum(x[k][i][j] != y[k][i][j] for k in x
               for i in range(len(x[k])) for j in range(len(x[k]))
               if x[k][i][j] is not None)


def test_default_is_the_strat_on_both_seats(entries):
    # Owner decision O3: the matchup web follows the dives' strat default.
    # Pre-decision value: 'pvpoke'.
    assert W.DEFAULT_POLICY == 'pogodives'
    scores, n_sims, _ = W.run_matrix(entries)
    assert n_sims == 4 * 3 * 9
    assert scores == _direct(entries, pogodives_dp)
    assert W.run_matrix(entries, policy='pvpoke')[0] == _direct(
        entries, pvpoke_dp)


def test_pogodives_plays_the_strat_on_both_seats(entries):
    st = W.run_matrix(entries, policy='pogodives')[0]
    assert st == _direct(entries, pogodives_dp)
    # non-trivial: the strat moves some cells of this pool
    pv = W.run_matrix(entries, policy='pvpoke')[0]
    assert _n_diff(pv, st) >= 1


def test_cli_policy_flag_and_subtitle(entries, tmp_path, monkeypatch):
    pool = tmp_path / 'pool.txt'
    pool.write_text('\n'.join(POOL[:2]) + '\n')
    subtitles = {}
    for pol in ('pvpoke', 'pogodives', None):
        out = tmp_path / str(pol) / 'index.html'
        argv = ['build_matchup_web.py', '--pool', str(pool),
                '--out', str(out)]
        if pol:
            argv += ['--policy', pol]
        monkeypatch.setattr(sys, 'argv', argv)
        assert W.main() == 0
        html = out.read_text()
        subtitles[pol] = re.search(r'<p class="subtitle">(.*?)</p>', html,
                                   re.S).group(1)
    assert 'strategy: PoGoDives (both sides)' in subtitles['pogodives']
    assert 'PoGoDives' not in subtitles['pvpoke']
    # the default is the strat; elapsed seconds may differ between runs
    strip = lambda t: re.sub(r'\(\d+s\)', '', t)
    assert strip(subtitles[None]) == strip(subtitles['pogodives'])
