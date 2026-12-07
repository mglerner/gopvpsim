"""scripts/meta_analysis.py: the reference meta analysis over decoded .pgdx files.

Hand-checkable cases for the threshold finder and its tie-breaks, the CMP
(charge-move priority) label including the case the prototype's rounded
comparison got wrong, the integer display rounding, and a compiled report
over a synthetic CORE file whose wins are an exact attack threshold.
"""
import json

import numpy as np
import pytest

from tests.conftest import load_script
from tests.test_meta_export import OPPS, SCEN, make_state

ME = load_script('meta_export')
MA = load_script('meta_analysis')


@pytest.mark.parametrize('x, w, want', [
    ([1, 2, 3, 4, 5], [0, 0, 1, 1, 1], (5, 3.0, 1)),
    ([5, 4, 3, 2, 1], [0, 0, 1, 1, 1], (5, 3.0, -1)),
    ([1, 1, 2, 2], [0, 0, 1, 1], (4, 2.0, 1)),              # duplicate stat values
    ([1, 2, 3], [0, 1, 0], (2, 2.0, 1)),                    # >= and <= tie: >= wins
    ([1, 2, 3, 4], [0, 1, 0, 1], (3, 2.0, 1)),              # >=2 and >=4 tie: smaller wins
    ([1, 2, 3, 4], [1, 0, 1, 0], (3, 1.0, -1)),
])
def test_best_split_known_answers(x, w, want):
    assert MA.best_split(np.array(x, float), np.array(w, bool)) == want


def test_cmp_label_uses_the_unrounded_comparison():
    raw = np.array([100.0, 100.123456789, 101.5, 102.0])
    opp = 100.05
    wins = raw >= 100.123456789
    correct, t, d = MA.best_split(raw, wins)
    assert (correct, t, d) == (4, 100.123456789, 1)
    assert MA.cmp_label(raw, t, d, opp) is True
    # The prototype (vegas.py before its fix) compared the threshold ROUNDED
    # to 4 decimals with the unrounded first value above the opponent: the
    # pre-fix answer here was False (it flagged 1 of the 53 such cells).
    above = raw[raw > opp]
    assert (round(t, 4) == float(above.min())) is False
    # not CMP: <= rule; a threshold past the first value above; opponent value itself
    assert MA.cmp_label(raw, t, -1, opp) is False
    assert MA.cmp_label(raw, 101.5, 1, opp) is False
    assert MA.cmp_label(raw, 100.123456789, 1, 100.123456789) is False


def test_display_rounding_is_integer_half_up():
    assert MA.display_pct(1, 8, 0) == '13'           # 12.5 -> 13 (numpy round gives 12)
    assert round(12.5) == 12 and np.round(12.5) == 12
    assert MA.display_pct(1, 3) == '33.3' and MA.display_pct(2, 3) == '66.7'
    assert MA.display_pct(97, 100) == '97.0' and MA.display_pct(4096, 4096) == '100.0'
    assert MA.display_fixed(0.125, 2) == '0.13'      # exact binary half: up (JS toFixed)
    assert MA.display_fixed(1.005, 2) == '1.00'      # 1.005 is 1.00499999... in binary
    assert MA.is_contested(1, 50) and not MA.is_contested(0, 50) and not MA.is_contested(50, 50)
    assert MA.is_contested(49, 50)                   # the 98% upper bound is inclusive


MODES2 = [{'name': 'pvpoke', 'opp_iv_setting': 'pvpoke', 'focal_baits': True},
          {'name': 'rank1', 'opp_iv_setting': 'rank1', 'focal_baits': True}]


def _cell(correct, direction=1, cmp=True, n=1000):
    return {'contested': True, 'cmp': cmp,
            'splits': {s: {'correct': correct, 'n': n, 'threshold': 1.0, 'direction': direction}
                       for s in MA.STATS}}


def test_robustness_floor_direction_and_cmp_labels():
    rob = MA.robustness({'pvpoke': _cell(970), 'rank1': _cell(1000)}, MODES2)
    assert [r['stat'] for r in rob] == list(MA.STATS) and rob[0]['cmp'] == 'both'
    assert MA.robustness({'pvpoke': _cell(969), 'rank1': _cell(1000)}, MODES2) == []   # 96.9%
    assert MA.robustness({'pvpoke': _cell(1000), 'rank1': _cell(1000, direction=-1)}, MODES2) == []
    one = MA.robustness({'pvpoke': _cell(1000), 'rank1': _cell(1000, cmp=False)}, MODES2)
    none = MA.robustness({'pvpoke': _cell(1000, cmp=False), 'rank1': _cell(1000, cmp=False)}, MODES2)
    assert one[0]['cmp'] == 'one' and none[0]['cmp'] == 'none'
    assert 'cmp' not in one[1] and 'cmp' not in one[2]                 # def / hp carry no label
    lone = dict(_cell(1000), contested=False)
    assert MA.robustness({'pvpoke': _cell(1000), 'rank1': lone}, MODES2) == []


def test_analyse_cell_counts_ties_at_exactly_500():
    st = make_state()                              # spread row 0 scores exactly 500 everywhere
    core = ME.read_core(ME.build_core(st, 0))
    n = len(core['spreads']['hp'])
    S = np.asarray(st['moveset_data'][0]['scores']['pvpoke']).reshape(n, len(SCEN), len(OPPS))
    for oi in range(len(OPPS)):
        for si in range(len(SCEN)):
            rec = MA.analyse_cell(core, 0, oi, si)
            col = S[:, si, oi]
            assert rec['ties'] == int((col == 500).sum()) >= 1
            assert rec['wins'] == int((col > 500).sum())


def _threshold_core():
    """CORE file where in every cell and mode the focal wins (600) exactly when
    its pre-shadow attack is the first value above the opponent's, else 400."""
    st = make_state()
    raw0 = ME.read_core(ME.build_core(st, 0))['spreads']['raw_atk']
    probe = ME.read_core(ME.build_core(st, 0))['header']['opponents']
    n, C = len(raw0), len(SCEN) * len(OPPS)
    scores = {}
    for m in st['opp_iv_modes']:
        setting = m.split(':')[0]
        S = np.empty((n, len(SCEN), len(OPPS)), int)
        for oi, o in enumerate(probe):
            ora = o['by_iv_setting'][setting]['raw_atk']
            above = raw0[raw0 > ora]
            assert 0 < len(above) < n          # precondition: a contested cell exists
            S[:, :, oi] = np.where(raw0 >= above.min(), 600, 400)[:, None]
        scores[m] = S.reshape(n, C).reshape(-1).tolist()
    st = make_state(scores=scores)
    return ME.read_core(ME.build_core(st, 0)), st


def test_compile_meta_report_on_a_constructed_core():
    core, st = _threshold_core()
    rep = MA.compile_meta_report([core], ['Registeel', 'Medicham'])
    json.dumps(rep, allow_nan=False)                 # plain, JSON-serialisable
    (foc,) = rep['focals']
    assert foc['missing_opponents'] == ['Medicham'] and foc['name'] == 'Azumarill'
    assert rep['opponents'] == [{'name': 'Registeel'}, {'name': 'Medicham'}]
    assert 'usage' not in foc
    assert len(foc['cells']) == len(SCEN)
    for cell in foc['cells']:
        assert cell['opponent'] == 'Registeel' and cell['form_change_caveat'] is False
        for m, rec in cell['modes'].items():
            assert rec['contested'] and rec['ties'] == 0
            a = rec['splits']['atk']
            assert (a['correct'], a['direction'], a['accuracy_display']) == (rec['n'], 1, '100.0')
            assert rec['cmp'] is True
        rob = {(r['focal_baits'], r['stat']): r for r in cell['robust']}
        assert rob[(True, 'atk')]['cmp'] == 'both' and rob[(False, 'atk')]['cmp'] == 'both'
        assert rob[(True, 'atk')]['correct'] == [len(core['spreads']['hp'])] * 2


def test_compile_meta_report_refuses_incompatible_files():
    core, _ = _threshold_core()
    other = dict(core, header=dict(core['header'],
                                   stamps=dict(core['header']['stamps'], engine_hash='x')))
    with pytest.raises(ValueError, match='bake stamps'):
        MA.compile_meta_report([core, other], ['Registeel'])


# ------------------------------------------------- charge-move priority pairs

def _cmp_file(species, atk, r1, pd, form_change=False, rank=None):
    """A decoded-CORE stand-in: only what cmp_pairs reads (sp_rank 1..n in row
    order unless given)."""
    return {'header': {'species': species, 'shadow': False, 'slug': species + '_great',
                       'focal': {'form_change': form_change},
                       'references': [{'name': 'sp_rank_1', 'row': r1}, {'name': 'pvpoke_default', 'row': pd}]},
            'spreads': {'raw_atk': np.array(atk, np.float64),
                        'sp_rank': np.array(rank if rank is not None else range(1, len(atk) + 1), np.int64)}}


def _all_eq_top(p):
    """With fewer than CMP_TOP_N spreads per side, top vs top is all vs all."""
    assert p['top'] == {k: p[k] for k in p['top']}
    assert p['bins']['a_top'] == p['bins']['a'] and p['bins']['b_top'] == p['bins']['b']
    return {k: v for k, v in p.items() if k != 'top'} | {
        'bins': {k: v for k, v in p['bins'].items() if not k.endswith('_top')}}


def test_cmp_pairs_hand_built():
    a = _cmp_file('A', [10.0, 10.5, 11.0, 12.0], 0, 3)
    b = _cmp_file('B', [11.0, 11.0, 13.0], 2, None)          # no PvPoke-default row
    c = _cmp_file('C', [20.0, 21.0], 0, 1, form_change=True)  # disjoint from A and B
    a2 = _cmp_file('A', [99.0], 0, 0)                          # a second A file (other moveset): ignored
    out = MA.cmp_pairs([a, b, a2, c])
    json.dumps(out, allow_nan=False)
    assert out['format'] == 'pgdx-cmp-pairs' and out['version'] == 1 and out['top_n'] == 200
    assert out['pokemon'] == [
        {'name': 'A', 'slug': 'A_great', 'n': 4, 'min': 10.0, 'max': 12.0, 'top_n': 4, 'top_min': 10.0,
         'top_max': 12.0, 'sp_rank_1': 10.0, 'pvpoke_default': 12.0, 'form_change': False},
        {'name': 'B', 'slug': 'B_great', 'n': 3, 'min': 11.0, 'max': 13.0, 'top_n': 3, 'top_min': 11.0,
         'top_max': 13.0, 'sp_rank_1': 13.0, 'pvpoke_default': None, 'form_change': False},
        {'name': 'C', 'slug': 'C_great', 'n': 2, 'min': 20.0, 'max': 21.0, 'top_n': 2, 'top_min': 20.0,
         'top_max': 21.0, 'sp_rank_1': 20.0, 'pvpoke_default': 21.0, 'form_change': True}]
    P = {(p['a'], p['b']): _all_eq_top(p) for p in out['pairs']}
    assert [(p['a'], p['b']) for p in out['pairs']] == [(i, j) for i in range(3) for j in range(3)]
    assert {k: p['class'] for k, p in P.items()} == {
        (0, 0): 'depends', (0, 1): 'depends', (0, 2): 'never', (1, 0): 'depends', (1, 1): 'depends',
        (1, 2): 'never', (2, 0): 'always', (2, 1): 'always', (2, 2): 'depends'}
    bins_ab = {'width': 0.25, 'start': 40, 'n': 13, 'a': [1, 0, 1, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0],
               'b': [0, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 1]}
    assert P[0, 1] == {'a': 0, 'b': 1, 'class': 'depends', 'n_pairs': 12, 'pairs_first': 2, 'pairs_tie': 2,
                       'above_b_rank1': 0, 'tie_b_rank1': 0, 'above_b_default': None, 'tie_b_default': None,
                       'rank1_vs_rank1': 'loses', 'default_vs_default': None, 'form_change': False, 'bins': bins_ab}
    assert P[1, 0] == {'a': 1, 'b': 0, 'class': 'depends', 'n_pairs': 12, 'pairs_first': 8, 'pairs_tie': 2,
                       'above_b_rank1': 3, 'tie_b_rank1': 0, 'above_b_default': 1, 'tie_b_default': 0,
                       'rank1_vs_rank1': 'wins', 'default_vs_default': None, 'form_change': False,
                       'bins': dict(bins_ab, a=bins_ab['b'], b=bins_ab['a'])}
    # disjoint both ways; the 11-point span needs width 0.5 (0.25 would give 44 bins, over 25)
    ac = {'width': 0.5, 'start': 20, 'n': 23, 'a': [1, 1, 1, 0, 1] + [0] * 18, 'b': [0] * 20 + [1, 0, 1]}
    assert P[0, 2] == {'a': 0, 'b': 2, 'class': 'never', 'n_pairs': 8, 'pairs_first': 0, 'pairs_tie': 0,
                       'above_b_rank1': 0, 'tie_b_rank1': 0, 'above_b_default': 0, 'tie_b_default': 0,
                       'rank1_vs_rank1': 'loses', 'default_vs_default': 'loses', 'form_change': True, 'bins': ac}
    assert P[2, 0] == {'a': 2, 'b': 0, 'class': 'always', 'n_pairs': 8, 'pairs_first': 8, 'pairs_tie': 0,
                       'above_b_rank1': 2, 'tie_b_rank1': 0, 'above_b_default': 2, 'tie_b_default': 0,
                       'rank1_vs_rank1': 'wins', 'default_vs_default': 'wins', 'form_change': True,
                       'bins': dict(ac, a=ac['b'], b=ac['a'])}
    # mirrors: each spread ties itself
    assert (P[0, 0]['pairs_first'], P[0, 0]['pairs_tie'], P[0, 0]['above_b_rank1'], P[0, 0]['tie_b_rank1'],
            P[0, 0]['rank1_vs_rank1'], P[0, 0]['default_vs_default']) == (6, 4, 3, 1, 'ties', 'ties')
    assert (P[1, 1]['pairs_first'], P[1, 1]['pairs_tie'], P[1, 1]['above_b_default'], P[1, 1]['default_vs_default']) \
        == (2, 5, None, None)


def test_cmp_pairs_degenerate_identical_ranges():
    e = _cmp_file('E', [15.0, 15.0], 0, 1)
    (p,) = MA.cmp_pairs([e])['pairs']
    assert _all_eq_top(p) == {'a': 0, 'b': 0, 'class': 'depends', 'n_pairs': 4, 'pairs_first': 0, 'pairs_tie': 4,
                              'above_b_rank1': 0, 'tie_b_rank1': 2, 'above_b_default': 0, 'tie_b_default': 2,
                              'rank1_vs_rank1': 'ties', 'default_vs_default': 'ties', 'form_change': False,
                              'bins': {'width': 0.25, 'start': 60, 'n': 1, 'a': [2], 'b': [2]}}


def test_cmp_pairs_top_spreads_by_stat_product():
    # F: 205 spreads; rows 0-4 rank 201-205 at attack 40, rows 5-204 rank 1-200 at 50.
    # G: 2 spreads (fewer than 200: all are top), rank 1 is row 1.
    f = _cmp_file('F', [40.0] * 5 + [50.0] * 200, 5, 0, rank=list(range(201, 206)) + list(range(1, 201)))
    g = _cmp_file('G', [49.0, 40.0], 1, 0, rank=[2, 1])
    out = MA.cmp_pairs([f, g])
    assert out['pokemon'] == [
        {'name': 'F', 'slug': 'F_great', 'n': 205, 'min': 40.0, 'max': 50.0, 'top_n': 200, 'top_min': 50.0,
         'top_max': 50.0, 'sp_rank_1': 50.0, 'pvpoke_default': 40.0, 'form_change': False},
        {'name': 'G', 'slug': 'G_great', 'n': 2, 'min': 40.0, 'max': 49.0, 'top_n': 2, 'top_min': 40.0,
         'top_max': 49.0, 'sp_rank_1': 40.0, 'pvpoke_default': 49.0, 'form_change': False}]
    P = {(p['a'], p['b']): p for p in out['pairs']}
    fg, gf = P[0, 1], P[1, 0]
    assert {k: fg[k] for k in fg['top']} == {
        'class': 'depends', 'n_pairs': 410, 'pairs_first': 400, 'pairs_tie': 5,
        'above_b_rank1': 200, 'tie_b_rank1': 5, 'above_b_default': 200, 'tie_b_default': 0}
    assert fg['top'] == {'class': 'always', 'n_pairs': 400, 'pairs_first': 400, 'pairs_tie': 0,
                         'above_b_rank1': 200, 'tie_b_rank1': 0, 'above_b_default': 200, 'tie_b_default': 0}
    assert (fg['rank1_vs_rank1'], fg['default_vs_default']) == ('wins', 'loses')
    assert {k: gf[k] for k in gf['top']} == {
        'class': 'depends', 'n_pairs': 410, 'pairs_first': 5, 'pairs_tie': 5,
        'above_b_rank1': 0, 'tie_b_rank1': 0, 'above_b_default': 1, 'tie_b_default': 1}
    assert gf['top'] == {'class': 'never', 'n_pairs': 400, 'pairs_first': 0, 'pairs_tie': 0,
                         'above_b_rank1': 0, 'tie_b_rank1': 0, 'above_b_default': 1, 'tie_b_default': 1}
    # 40..50 is 40 widths of 0.25 (over 25), 20 of 0.5: 21 bins from 80; 49 lands in bin 18
    z = [0] * 21
    assert fg['bins'] == {'width': 0.5, 'start': 80, 'n': 21,
                          'a': [5] + z[1:20] + [200], 'b': [1] + z[1:18] + [1] + z[19:],
                          'a_top': z[:20] + [200], 'b_top': [1] + z[1:18] + [1] + z[19:]}
    assert gf['bins'] == dict(fg['bins'], a=fg['bins']['b'], b=fg['bins']['a'],
                              a_top=fg['bins']['b_top'], b_top=fg['bins']['a_top'])


def test_cmp_bins_width_rule_boundary():
    # exactly CMP_MAX_BINS widths of 0.25 still uses 0.25 (26 bins, both ends inclusive); one step over moves to 0.5
    b = MA.cmp_bins([10.0], [16.25])
    assert (b['width'], b['start'], b['n'], b.pop('count')(np.array([10.0, 16.25]))) == (0.25, 40, 26, [1] + [0] * 24 + [1])
    assert MA.cmp_bins([10.0], [16.5])['width'] == 0.5
