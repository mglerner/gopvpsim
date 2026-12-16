"""The two-tier toggle's data (PLAN2 4.1 / 4.3 P1).

A page that bakes both policy tiers carries ``DATA.tierDiff`` (per
PvPoke-tier grid key: per-opponent cells whose score or energy differs,
wins up / down, rank-1 per tier by average score and by wins, mirror
losses), ``DATA.analysisMode``, ``DATA.defaultPolicy`` (DERIVED from the
analysis mode, CRITIQUE2 F3), ``DATA.stratSeats`` and ``DATA.oppSpecs``
(every opponent as the sim played it, link or not); the blob carries
``state['tier_diff']``; the dive writes ``strat_summary.json`` beside the
page. A single-tier page carries none of it (byte-identical to before).

Pre-fix values (the commit before P1): no page had ``tierDiff``,
``defaultPolicy`` or ``oppSpecs``; ``analysisMode`` was dropped before
DATA was written; the blob had no ``tier_diff``; no sidecar was written.
"""
import base64
import copy
import gzip
import json
import re
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()                       # puts scripts/ on sys.path
import deep_dive_rendering as R             # noqa: E402
from deep_dive_lib import tier_diff as T    # noqa: E402

from gopvpsim.battle import WIN_RATING      # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
NEW_KEYS = ('analysisMode', 'defaultPolicy', 'stratSeats', 'tierDiff',
            'oppSpecs')


# ---------------------------------------------------------------------------
# Pure functions on synthetic grids (fast)
# ---------------------------------------------------------------------------

def _brute(pv, st, pe, se, n_iv, n_sc, n_op, mirror):
    """Loop-by-loop recount of one key's entry."""
    n, up, down = [0] * n_op, [0] * n_op, [0] * n_op
    for iv in range(n_iv):
        for si in range(n_sc):
            for oi in range(n_op):
                c = (iv * n_sc + si) * n_op + oi
                if pv[c] != st[c] or (pe is not None and pe[c] != se[c]):
                    n[oi] += 1
                pw, sw = pv[c] > WIN_RATING, st[c] > WIN_RATING
                up[oi] += sw and not pw
                down[oi] += pw and not sw
    blk = n_sc * n_op
    tot = lambda g: [sum(g[i * blk:(i + 1) * blk]) for i in range(n_iv)]
    wins = lambda g: [sum(x > WIN_RATING for x in g[i * blk:(i + 1) * blk])
                      for i in range(n_iv)]
    best = lambda *ks: min(range(n_iv), key=lambda i: tuple(-k[i] for k in ks)
                           + (i,))
    md = None
    if mirror:
        def mw(g, i):
            return sum(g[(i * n_sc + si) * n_op + oi] > WIN_RATING
                       for si in range(n_sc) for oi in mirror)
        md = sum(mw(st, i) < mw(pv, i) for i in range(n_iv))
    return {'n': n, 'up': up, 'down': down,
            'rank1': {'pvpoke': best(tot(pv)), 'pogodives': best(tot(st))},
            'rankWins': {'pvpoke': best(wins(pv), tot(pv)),
                         'pogodives': best(wins(st), tot(st))},
            'mirrorDown': md}


def test_pair_diff_equals_a_loop_recount():
    rng = np.random.default_rng(7)
    n_iv, n_sc, n_op = 11, 3, 4
    size = n_iv * n_sc * n_op
    pv = rng.integers(300, 700, size).tolist()
    st = list(pv)
    pe = rng.integers(0, 100, size).tolist()
    se = list(pe)
    for c in rng.choice(size, 30, replace=False):
        st[c] = int(rng.integers(300, 700))
    for c in rng.choice(size, 10, replace=False):
        se[c] = int(rng.integers(0, 100))
    got = T.pair_diff(pv, st, pe, se, n_sc, n_op, [1])
    want = _brute(pv, st, pe, se, n_iv, n_sc, n_op, [1])
    assert sum(got['n']) >= 25 and sum(got['up']) + sum(got['down']) >= 5
    assert got['n'] == want['n']
    assert got['up'] == want['up'] and got['down'] == want['down']
    assert got['rank1'] == want['rank1']
    assert got['rank1Wins'] == want['rankWins']
    assert got['mirrorDown'] == want['mirrorDown']
    assert got['rank1']['pvpoke'] != got['rank1']['pogodives']  # 2 vs 0
    # energy-only differences count in n and nowhere else
    e_only = T.pair_diff(pv, pv, pe, se, n_sc, n_op, [])
    assert sum(e_only['n']) >= 1 and not any(e_only['up'] + e_only['down'])
    assert e_only['mirrorDown'] is None          # no mirror row
    # without an energy grid on both tiers only scores count
    assert not any(T.pair_diff(pv, pv, pe, None, n_sc, n_op, [])['n'])


def test_rank1_ties_take_the_first_canonical_index():
    # one scenario, two opponents, two spreads
    tie = [600, 400, 400, 600]              # equal totals, equal wins
    e = T.pair_diff(tie, tie, None, None, 1, 2, [])
    assert e['rank1'] == e['rank1Wins'] == {'pvpoke': 0, 'pogodives': 0}
    # spread 0 wins more cells, spread 1 scores more: the two rank-1s part
    g = [501, 501, 900, 400]
    e = T.pair_diff(g, g, None, None, 1, 2, [])
    assert e['rank1']['pvpoke'] == 1 and e['rank1Wins']['pvpoke'] == 0
    # equal wins: the total breaks the tie
    g = [501, 400, 502, 400]
    assert T.pair_diff(g, g, None, None, 1, 2, [])['rank1Wins'][
        'pvpoke'] == 1


def test_tier_pairs_and_keys():
    arrs = {'0_pvpoke': [], '0_pvpoke:pogodives': [],
            '0_rank1:nobait:e1': [], '0_rank1:nobait:e1:pogodives': [],
            '0_pvpoke@51': [], '0_pvpoke:pogodives@51': [],
            '1_pvpoke:nobait': []}
    assert T.tier_pairs(arrs) == [
        ('0_pvpoke', '0_pvpoke:pogodives'),
        ('0_rank1:nobait:e1', '0_rank1:nobait:e1:pogodives'),
        ('0_pvpoke@51', '0_pvpoke:pogodives@51')]
    # the twin key is the composite grammar's strat mode
    assert T.strat_key('3_rank1:nobait:e2@51') == R.score_key(
        3, R.compose_mode('rank1', 'nobait', 2, policy='pogodives'),
        l51=True)
    assert T.tier_diff({'0_pvpoke': [1]}, {}, 1, 1, []) == {}
    assert not T.no_difference({})


def test_spearman():
    assert T.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert T.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert T.spearman([1, 1, 2], [5, 5, 5]) is None
    # ties take average ranks (scipy.stats.spearmanr's convention)
    assert T.spearman([1, 1, 2, 3], [1, 2, 2, 3]) == pytest.approx(
        np.corrcoef([1.5, 1.5, 3, 4], [1, 2.5, 2.5, 4])[0, 1])


def test_publish_excludes_the_sidecar():
    line = next(ln for ln in (ROOT / 'scripts' / 'publish_website.sh')
                .read_text().splitlines()
                if ln.startswith('RSYNC_EXCLUDES='))
    assert f"--exclude='{T.STRAT_SUMMARY_FILE}'" in line
    assert "--exclude='vintage.toml'" in line        # positive control


# ---------------------------------------------------------------------------
# A real both-tier dive (tests/conftest.py both_tier_state: Malamar GL)
# ---------------------------------------------------------------------------

def _render(state, tmp_path):
    st = copy.deepcopy(state)
    tmp_path.mkdir(parents=True, exist_ok=True)
    st['html_path'] = str(tmp_path / 'page.html')
    st['split_movesets'] = False
    st['card_path'] = None
    st.pop('replay_blob_path', None)        # no which-build pass: faster
    dd.render_dive_html(st)
    html = (tmp_path / 'page.html').read_text()
    data = json.loads(re.search(r'var DATA = (\{.*?\});\n', html).group(1))
    return st, html, data


def _grids(html, var):
    m = re.search(rf'var {var} = (\{{.*?\}});\n', html)
    if not m:
        return {}
    return {k: np.frombuffer(gzip.decompress(base64.b64decode(v)),
                             dtype='<u2').astype(int).tolist()
            for k, v in json.loads(m.group(1)).items()}


@pytest.fixture(scope='module')
def both_page(both_tier_state, tmp_path_factory):
    return _render(both_tier_state, tmp_path_factory.mktemp('p1_both'))


def test_page_tier_diff_equals_a_recount_of_its_own_grids(both_page):
    st, html, data = both_page
    scores, energy = _grids(html, 'SCORES_GZ'), _grids(html, 'ENERGY_GZ')
    assert energy                                   # energy is compared
    td = data['tierDiff']
    pairs = T.tier_pairs(scores)
    assert len(pairs) >= 2 and sorted(td) == sorted(pk for pk, _ in pairs)
    n_sc, n_op = data['nScenarios'], data['nOpponents']
    for pk, sk in pairs:
        want = _brute(scores[pk], scores[sk], energy.get(pk), energy.get(sk),
                      data['nIvs'], n_sc, n_op, data['mirrorOppIdxs'])
        e = td[pk]
        assert (e['n'], e['up'], e['down']) == (want['n'], want['up'],
                                                want['down'])
        assert e['rank1'] == want['rank1']
        assert e['rank1Wins'] == want['rankWins']
        assert e['mirrorDown'] == want['mirrorDown']
    # non-trivial: the tiers differ on this page (MEASURED 180 score cells
    # on moveset 0's bait-on grid), so it is no "no difference" page
    assert sum(sum(e['n']) for e in td.values()) >= 20
    assert not T.no_difference(td)
    assert data['mirrorOppIdxs'] and any(
        e['mirrorDown'] is not None for e in td.values())


def test_page_toggle_fields_follow_the_analysis_tier(both_page,
                                                     both_tier_state,
                                                     tmp_path):
    st, html, data = both_page
    assert data['analysisMode'] == 'pvpoke:pogodives'
    assert data['defaultPolicy'] == 'pogodives'
    assert data['stratSeats'] == 'both'
    # CRITIQUE2 F3: a both-tier page analysed on PvPoke play opens on it
    pv = copy.deepcopy(both_tier_state)
    pv['analysis_mode'] = 'pvpoke'
    _, _, d2 = _render(pv, tmp_path / 'pv')
    assert (d2['analysisMode'], d2['defaultPolicy']) == ('pvpoke', 'pvpoke')
    assert d2['tierDiff'] == data['tierDiff']


def test_blob_and_sidecar_carry_the_same_counts(both_page, both_tier_state):
    st, html, data = both_page
    # the blob field the dive stores (pre-fix: absent); a one-file page
    # keys its grids by the dive's own moveset indices, so the two agree
    assert both_tier_state['tier_diff'] == data['tierDiff']
    side = json.loads((Path(st['html_path']).parent
                       / T.STRAT_SUMMARY_FILE).read_text())
    assert side['version'] == T.STRAT_SUMMARY_VERSION
    assert side['analysisMode'] == data['analysisMode']
    assert side['defaultPolicy'] == 'pogodives' and not side['noDifference']
    assert side['bakeStamp'] == both_tier_state['bake_stamp']
    assert sorted(side['keys']) == sorted(data['tierDiff'])
    for k, e in data['tierDiff'].items():
        s = side['keys'][k]
        assert (s['n'], s['up'], s['down']) == (
            sum(e['n']), sum(e['up']), sum(e['down']))
        assert s['opponentsDiffer'] == sum(1 for v in e['n'] if v)
        assert s['rank1'] == e['rank1'] and s['mirrorDown'] == e['mirrorDown']
        assert s['strategyKey'] == T.strat_key(k)
        assert 0.5 <= s['avgScoreSpearman'] <= 1.0


def test_identical_tiers_report_page_level_no_difference(both_tier_state,
                                                         tmp_path):
    """The Malamar dive with every strat grid replaced by its PvPoke twin."""
    st = copy.deepcopy(both_tier_state)
    for md in st['moveset_data']:
        for name in ('scores', 'energy', 'scores_l51', 'energy_l51'):
            grids = md.get(name)
            if isinstance(grids, dict):
                for m in list(grids):
                    if R.parse_policy(m) == 'pogodives':
                        grids[m] = list(grids[m.rsplit(':', 1)[0]])
    st, _, data = _render(st, tmp_path)
    td = data['tierDiff']
    assert td and T.no_difference(td)
    assert all(not any(e['up']) and not any(e['down']) for e in td.values())
    assert all(e['rank1']['pvpoke'] == e['rank1']['pogodives']
               for e in td.values())
    side = json.loads((tmp_path / T.STRAT_SUMMARY_FILE).read_text())
    assert side['noDifference'] is True


def test_page_rank1_flag_when_the_strat_moves_rank1(both_tier_state,
                                                    tmp_path):
    """On the Malamar subset rank 1 is the same spread on both tiers
    (MEASURED: index 39 on moveset 0, bait and no-bait), so the D8 rank-1
    flag is shown by moving it: spread 0 wins every strat cell."""
    st = copy.deepcopy(both_tier_state)
    g = st['moveset_data'][0]['scores']['pvpoke:pogodives']
    blk = len(st['shield_scenarios']) * len(st['opponent_names'])
    g[:blk] = [1000] * blk
    _, _, data = _render(st, tmp_path)
    e = data['tierDiff']['0_pvpoke']
    assert e['rank1']['pogodives'] == 0 != e['rank1']['pvpoke']
    assert e['rank1Wins']['pogodives'] == 0 != e['rank1Wins']['pvpoke']
    assert data['tierDiff']['0_pvpoke:nobait']['rank1']['pogodives'] != 0


def test_opp_specs_cover_link_less_opponents(both_tier_state, tmp_path):
    """Every opponent has a spec; one with one charged move has no battle
    link (oppLinks[oi] is None) but still a spec with its moves and IVs."""
    st = copy.deepcopy(both_tier_state)
    fast, charged = st['opp_movesets'][1]
    st['opp_movesets'][1] = (fast, charged[:1])
    st, _, data = _render(st, tmp_path)
    specs, links = data['oppSpecs'], data['oppLinks']
    assert len(specs) == data['nOpponents'] == len(st['opponent_names'])
    assert links[1] is None
    assert specs[1]['fast'] == fast and specs[1]['charged'] == charged[:1]
    n_linked = 0
    for oi, (spec, link) in enumerate(zip(specs, links)):
        assert (spec['fast'], spec['charged']) == (
            st['opp_movesets'][oi][0], list(st['opp_movesets'][oi][1]))
        assert sorted(spec['byOppIv']) == sorted(
            {R.parse_mode(m)[0] for m in data['oppIvModes']})
        if link is None:
            continue
        n_linked += 1
        assert spec['id'] == link['id']
        for mode, lv in link['byMode'].items():
            assert spec['byOppIv'][R.parse_mode(mode)[0]] == lv
    assert n_linked >= 4


def test_single_tier_page_carries_none_of_it(both_tier_state, tmp_path):
    """A single-tier page: no new DATA field, no blob field, and a stale
    sidecar from an earlier two-tier render of the dir is removed."""
    st = copy.deepcopy(both_tier_state)
    keep = [m for m in st['opp_iv_modes'] if R.parse_policy(m) == 'pvpoke']
    st['opp_iv_modes'] = keep
    st['analysis_mode'] = 'pvpoke'
    del st['strat_seats'], st['tier_diff']
    for md in st['moveset_data']:
        for name in ('scores', 'scores_l51', 'energy', 'energy_l51',
                     'scores_base'):
            if isinstance(md.get(name), dict):
                md[name] = {m: v for m, v in md[name].items() if m in keep}
    assert T.state_tier_diff(st) == {} and T.strat_summary(st) is None
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / T.STRAT_SUMMARY_FILE).write_text('{}')
    _, html, data = _render(st, tmp_path)
    assert not any(k in data for k in NEW_KEYS)
    assert data['oppLinks'] and data['oppIvModes'] == keep  # positive control
    assert not (tmp_path / T.STRAT_SUMMARY_FILE).exists()

