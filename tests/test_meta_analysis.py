"""scripts/meta_analysis.py: the reference meta analysis over decoded .pgdx files.

Hand-checkable cases for the threshold finder and its tie-breaks, the CAP
(charged attack priority) label including the case the prototype's rounded
comparison got wrong, the integer display rounding, and a compiled report
over a synthetic CORE file whose wins are an exact attack threshold.
"""
import bisect
import copy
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
    # not CAP: <= rule; a threshold past the first value above; opponent value itself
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


def test_analyze_cell_counts_ties_at_exactly_500():
    st = make_state()                              # spread row 0 scores exactly 500 everywhere
    core = ME.read_core(ME.build_core(st, 0))
    n = len(core['spreads']['hp'])
    S = np.asarray(st['moveset_data'][0]['scores']['pvpoke']).reshape(n, len(SCEN), len(OPPS))
    for oi in range(len(OPPS)):
        for si in range(len(SCEN)):
            rec = MA.analyze_cell(core, 0, oi, si)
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
    json.dumps(rep, allow_nan=False)                 # plain, JSON-serializable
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


# ------------------------------------------------- charged attack priority pairs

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


# ------------------------------------------------------------- damage steps
#
# Hand-built tables. K = 0.5 * BONUS * power * STAB * effectiveness, with the
# float32 constants (BONUS ~ 1.3, STAB ~ 1.2, super effective ~ 1.6); damage
# = floor(K * atk / def) + 1. Every stat below sits at least 0.002 from a
# floor boundary, so the decimal arithmetic in the comments is exact enough.

from gopvpsim import moves as MV  # noqa: E402  (meta_export put src/ on sys.path)

DS_STATIC = {
    'format': 'pgdx-damage-static', 'version': 1,
    'constants': {'bonus': MV.BONUS, 'stab': MV.STAB_MULTIPLIER, 'mega_bonus': list(MV.MEGA_BONUS)},
    'effectiveness': {a: dict(r) for a, r in MV.EFFECTIVENESS.items()},
    'species': {'Aa': {'types': ['water'], 'mega_level': None, 'form_change_trigger': None},
                'Bb': {'types': ['dragon'], 'mega_level': None, 'form_change_trigger': None},
                'Cc': {'types': ['normal'], 'mega_level': None, 'form_change_trigger': None}},
    'moves': {'SPLASH_F': {'kind': 'fast', 'type': 'water', 'power': 4, 'turns': 1, 'mega_move': False},
              'TACKLE_F': {'kind': 'fast', 'type': 'normal', 'power': 2, 'turns': 2, 'mega_move': False},
              'DRACO_C': {'kind': 'charged', 'type': 'dragon', 'power': 100, 'turns': None, 'mega_move': False},
              'SURF_C': {'kind': 'charged', 'type': 'water', 'power': 50, 'turns': None, 'mega_move': False}}}


def _ds_opp(name, species, shadow, moveset, pvpoke, rank1, variant=None):
    return {'name': name, 'species': species, 'shadow': shadow, 'variant': variant, 'form_change': False,
            'moveset': moveset, 'by_iv_setting': {'pvpoke': {'atk': pvpoke[0], 'def': pvpoke[1]},
                                                  'rank1': {'atk': rank1[0], 'def': rank1[1]}}}


def _ds_file(species, shadow, label, atk, df, rank, r1, pd, opps, raw=None):
    """A decoded-CORE stand-in: only what damage_steps reads."""
    return {'header': {'format': 'pgdx-core', 'version': ME.FORMAT_VERSION, 'league': 'great', 'cup': None,
                       'stamps': {'engine_hash': 'e', 'gamemaster_hash': 'g'}, 'slug': species + '_great',
                       'species': species, 'shadow': shadow, 'focal': {'form_change': False},
                       'moveset': {'label': label},
                       'references': [{'name': 'sp_rank_1', 'row': r1}, {'name': 'pvpoke_default', 'row': pd}],
                       'opponents': opps},
            'spreads': {'atk': np.array(atk, np.float64), 'def': np.array(df, np.float64),
                        'raw_atk': np.array(raw if raw is not None else atk, np.float64),
                        'sp_rank': np.array(rank, np.int64)}}


DS_A_OPP = _ds_opp('Aa', 'Aa', False, ['TACKLE_F', ['SURF_C']], (104.0, 100.0), (112.0, 95.0))
DS_B_OPP = _ds_opp('Bb (Shadow)', 'Bb', True, ['TACKLE_F', ['DRACO_C']], (126.0, 85.0), (132.0, 80.0))
# a variant opponent entry under another name never stands in for Aa
DS_A_VARIANT = _ds_opp('Aa (x)', 'Aa', False, ['SPLASH_F', ['DRACO_C']], (1.0, 1.0), (1.0, 1.0), variant='x')


def _ds_files():
    # Aa: 7 spreads (fewer than CMP_TOP_N: all are top), SP rank 1 = row 3
    # (def 100), PvPoke default = row 0 (def 80).
    a = _ds_file('Aa', False, 'SPLASH_F / SURF_C', [100.0, 101.0, 102.6, 103.0, 110.0, 150.0, 151.0],
                 [80.0, 81.0, 82.0, 100.0, 100.0, 164.0, 170.0], [7, 6, 5, 1, 2, 3, 4], 3, 0,
                 [DS_B_OPP, DS_A_VARIANT, DS_A_OPP])
    # Bb: shadow; effective atk is 1.2 x raw_atk; no PvPoke-default row.
    b_atk = [120.0, 120.5, 121.0, 126.0]
    b = _ds_file('Bb', True, 'TACKLE_F / DRACO_C', b_atk, [80.0, 85.0, 90.0, 95.0], [4, 2, 1, 3], 2, None,
                 [DS_A_OPP, DS_B_OPP], raw=[x / 1.2 for x in b_atk])
    return a, b


def _ds_entry(out, view, a, d, move):
    (e,) = [e for e in out['entries'] if (e['view'], e['attacker'], e['defender'], e['move']) == (view, a, d, move)]
    return e


def test_damage_steps_hand_built():
    out = MA.damage_steps(list(_ds_files()), DS_STATIC)
    json.dumps(out, allow_nan=False)
    assert out['format'] == 'pgdx-damage-steps' and out['version'] == 1 and out['top_n'] == 200
    assert out['views'] == {'bulk': {'varied': 'defender', 'stat': 'effective_def', 'stat_column': 'def'},
                            'break': {'varied': 'attacker', 'stat': 'effective_atk', 'stat_column': 'atk'}}
    A, B = out['pokemon']
    assert (A['name'], A['n'], A['top_n'], A['moveset'], A['opponent_moveset']) == \
        ('Aa', 7, 7, ['SPLASH_F', ['SURF_C']], ['TACKLE_F', ['SURF_C']])
    assert A['opponent_stats'] == {'pvpoke': {'atk': 104.0, 'def': 100.0}, 'rank1': {'atk': 112.0, 'def': 95.0}}
    assert (B['name'], B['shadow'], B['types'], B['n'], B['moveset']) == \
        ('Bb (Shadow)', True, ['dragon'], 4, ['TACKLE_F', ['DRACO_C']])
    # per ordered pair: 2 bulk entries (attacker's opponent moveset) + 2 break (its dive moveset)
    assert [(e['view'], e['attacker'], e['defender'], e['move']) for e in out['entries']][:4] == [
        ('bulk', 0, 0, 'TACKLE_F'), ('bulk', 0, 0, 'SURF_C'), ('break', 0, 0, 'SPLASH_F'), ('break', 0, 0, 'SURF_C')]
    assert len(out['entries']) == 16

    # no step: Aa Tackle (K = 1.3) into Bb at atk 104: 135.2 / def for def 80..95 = 1.69..1.42 -> 2
    e = _ds_entry(out, 'bulk', 0, 1, 'TACKLE_F')
    assert {k: e[k] for k in ('kind', 'turns', 'type', 'power', 'stab', 'effectiveness', 'stat', 'stat_column',
                              'varied', 'form_change', 'form_change_status')} == {
        'kind': 'fast', 'turns': 2, 'type': 'normal', 'power': 2, 'stab': False, 'effectiveness': 1.0,
        'stat': 'effective_def', 'stat_column': 'def', 'varied': 'defender', 'form_change': False,
        'form_change_status': None}
    assert e['by_setting']['pvpoke'] == {'fixed_stat': 104.0, 'damage': [2], 'min_stat': [80.0], 'n_all': [4],
                                         'n_top': [4], 'sp_rank_1': 2, 'pvpoke_default': None}   # missing row

    # a 3-value step: Bb Tackle into Aa at atk 126: 163.8 / def -> def 80: 2.05, 81: 2.02 (3);
    # 82: 1.998, 100: 1.64 (2); 164: 0.9988, 170: 0.96 (1). At atk 132 (171.6 / def): 3 below 100, 2 from 100
    e = _ds_entry(out, 'bulk', 1, 0, 'TACKLE_F')
    assert e['by_setting'] == {
        'pvpoke': {'fixed_stat': 126.0, 'damage': [3, 2, 1], 'min_stat': [80.0, 82.0, 164.0], 'n_all': [2, 3, 2],
                   'n_top': [2, 3, 2], 'sp_rank_1': 2, 'pvpoke_default': 3},
        'rank1': {'fixed_stat': 132.0, 'damage': [3, 2], 'min_stat': [80.0, 100.0], 'n_all': [3, 4],
                  'n_top': [3, 4], 'sp_rank_1': 2, 'pvpoke_default': 3}}

    # super-effective STAB move from a shadow attacker (break view, Bb's spreads vary):
    # K = 0.5 * 1.3 * 100 * 1.2 * 1.6 = 124.8; vs def 85: 124.8 * atk / 85 -> atk 120: 176.19,
    # 120.5: 176.92 (177); 121: 177.65 (178); 126: 184.998 (185). min_stat is EFFECTIVE attack
    # (120, ...), never raw_atk (100, ...).
    e = _ds_entry(out, 'break', 1, 1, 'DRACO_C')
    assert (e['stab'], e['effectiveness'], e['stat'], e['varied']) == \
        (True, MV.SUPER_EFFECTIVE, 'effective_atk', 'attacker')
    assert e['by_setting']['pvpoke'] == {'fixed_stat': 85.0, 'damage': [177, 178, 185],
                                         'min_stat': [120.0, 121.0, 126.0], 'n_all': [2, 1, 1],
                                         'n_top': [2, 1, 1], 'sp_rank_1': 178, 'pvpoke_default': None}
    # vs def 80: 1.56 * atk -> 187.2, 187.98 (188); 188.76 (189); 196.56 (197)
    assert e['by_setting']['rank1']['damage'] == [188, 189, 197]

    # every run's min_stat is a value the varied side really has, and counts add up
    for e in out['entries']:
        col = {'bulk': out['pokemon'][e['defender']], 'break': out['pokemon'][e['attacker']]}[e['view']]
        for r in e['by_setting'].values():
            assert sum(r['n_all']) == col['n'] and r['n_top'] == r['n_all']        # n < 200: all top
            assert r['min_stat'] == sorted(r['min_stat']) and len(set(r['damage'])) == len(r['damage'])


def test_damage_steps_top_spreads_and_missing_opponent_record():
    # Cc: 205 spreads, never listed as an opponent: it is only ever the varied side.
    # Rows 0-4 rank 201-205 at def 10 (take 14 from Aa's Tackle: 135.2 / 10 = 13.52),
    # rows 5-204 rank 1-200 at def 100 (1.352 -> 2).
    a, b = _ds_files()
    c = _ds_file('Cc', False, 'TACKLE_F / DRACO_C', [50.0] * 205, [10.0] * 5 + [100.0] * 200,
                 list(range(201, 206)) + list(range(1, 201)), 5, 0, [DS_A_OPP])
    out = MA.damage_steps([a, b, c], DS_STATIC)
    C = out['pokemon'][2]
    assert (C['n'], C['top_n'], C['opponent_moveset'], C['opponent_stats']) == (205, 200, None, None)
    e = _ds_entry(out, 'bulk', 0, 2, 'TACKLE_F')
    assert e['by_setting']['pvpoke'] == {'fixed_stat': 104.0, 'damage': [14, 2], 'min_stat': [10.0, 100.0],
                                         'n_all': [5, 200], 'n_top': [0, 200], 'sp_rank_1': 2, 'pvpoke_default': 14}
    assert not [e for e in out['entries'] if e['view'] == 'bulk' and e['attacker'] == 2]
    assert not [e for e in out['entries'] if e['view'] == 'break' and e['defender'] == 2]
    assert len(out['entries']) == 16 + 2 * 2 + 2 * 2        # + bulk into Cc from Aa, Bb; + Cc's break vs Aa, Bb


def test_damage_steps_form_change_status():
    S = MA.form_change_status
    assert S(False, None, None, 'charged') is None
    assert S(True, 'charged_move', None, 'charged') == 'starting_form'                  # Cramorant
    assert S(True, 'activate_charged', None, 'fast') == 'starting_form'                 # Aegislash (Shield) fast
    assert S(True, 'activate_charged', None, 'charged') == 'not_dealt_at_start'         # resolves in Blade form
    assert S(True, None, 'activate_charged', 'charged') == 'starting_form'              # into a Shield defender
    assert S(True, None, 'battle_start', 'fast') == 'not_dealt_at_start'                # Minior (Core)
    assert S(True, 'battle_start', None, 'fast') == 'not_dealt_at_start'
    assert S(True, None, 'charged_move_damage', 'charged') == 'not_dealt_at_start'      # into Mimikyu
    assert S(True, None, 'charged_move_damage', 'fast') == 'starting_form'
    assert S(True, None, None, 'charged') == 'starting_form'     # Minior (Core only): flagged, no trigger
    static = copy.deepcopy(DS_STATIC)
    static['species']['Bb']['form_change_trigger'] = 'activate_charged'
    a, b = _ds_files()
    b['header']['focal']['form_change'] = True
    out = MA.damage_steps([a, b], static)
    st = {(e['view'], e['attacker'], e['defender'], e['move']): e['form_change_status'] for e in out['entries']}
    assert st[('break', 1, 0, 'DRACO_C')] == 'not_dealt_at_start' and st[('break', 1, 0, 'TACKLE_F')] == 'starting_form'
    assert st[('bulk', 0, 1, 'SURF_C')] == 'starting_form' and st[('bulk', 0, 0, 'SURF_C')] is None


def test_damage_steps_refusals():
    a, b = _ds_files()
    other = copy.deepcopy(b)
    other['header']['stamps'] = {'engine_hash': 'x', 'gamemaster_hash': 'g'}
    with pytest.raises(ValueError, match='bake stamps'):
        MA.damage_steps([a, other], DS_STATIC)
    with pytest.raises(ValueError, match='moveset label'):
        MA.parse_moveset_label('TACKLE_F')
    assert MA.parse_moveset_label('PECK / DIVE') == ['PECK', ['DIVE']]


def test_damage_steps_matches_gopvpsim_damage_on_floor_boundaries():
    """Stats exactly on and one or two ulps around each floor boundary: every
    spread's damage (read off the runs) equals gopvpsim.moves.damage."""
    a, b = _ds_files()
    K = MV.damage_constant(50, 'water', ['water'], ['dragon'])        # Aa Surf into Bb
    defs = []
    for d in (27, 28, 29, 30):
        x = K * 104.0 / d               # def_for_damage: K * atk / D
        defs += [float(np.nextafter(x, -np.inf)), x, float(np.nextafter(x, np.inf)),
                 float(np.nextafter(np.nextafter(x, np.inf), np.inf))]
    b = _ds_file('Bb', True, 'TACKLE_F / DRACO_C', [120.0] * len(defs), defs, list(range(1, len(defs) + 1)),
                 0, None, [DS_A_OPP, DS_B_OPP])
    out = MA.damage_steps([a, b], DS_STATIC)
    r = _ds_entry(out, 'bulk', 0, 1, 'SURF_C')['by_setting']['pvpoke']
    want = [MV.damage(50, 104.0, v, 'water', ['water'], ['dragon']) for v in defs]
    got = [r['damage'][bisect.bisect_right(r['min_stat'], v) - 1] for v in defs]
    assert got == want
    # each group of four straddles its boundary: d + 1 one ulp below, d two ulps above
    assert [(want[4 * k], want[4 * k + 3]) for k in range(4)] == [(28, 27), (29, 28), (30, 29), (31, 30)]


def test_damage_static_data_from_the_gamemaster():
    st = MA.damage_static_data(['Cramorant', 'Clefable (Mega)', 'Aegislash (Shield)', 'Minior (Core only)'],
                               ['PECK', 'MOONBLAST_PLUS', 'SURF'])
    json.dumps(st, allow_nan=False)
    assert st['constants'] == {'bonus': MV.BONUS, 'stab': MV.STAB_MULTIPLIER, 'mega_bonus': list(MV.MEGA_BONUS)}
    assert st['effectiveness'] == MV.EFFECTIVENESS and st['effectiveness']['water']['fire'] == MV.SUPER_EFFECTIVE
    assert st['species'] == {
        'Aegislash (Shield)': {'types': ['steel', 'ghost'], 'mega_level': None, 'form_change_trigger': 'activate_charged'},
        'Clefable (Mega)': {'types': ['fairy', 'flying'], 'mega_level': 4, 'form_change_trigger': None},
        'Cramorant': {'types': ['flying', 'water'], 'mega_level': None, 'form_change_trigger': 'charged_move'},
        'Minior (Core only)': {'types': ['rock', 'flying'], 'mega_level': None, 'form_change_trigger': None}}
    F, C = MV.get_moves()
    assert st['moves'] == {
        'MOONBLAST_PLUS': {'kind': 'charged', 'type': 'fairy', 'power': C['MOONBLAST_PLUS']['power'], 'turns': None,
                           'mega_move': True},
        'PECK': {'kind': 'fast', 'type': 'flying', 'power': F['PECK']['power'], 'turns': F['PECK']['turns'],
                 'mega_move': False},
        'SURF': {'kind': 'charged', 'type': 'water', 'power': C['SURF']['power'], 'turns': None, 'mega_move': False}}


# ------------------------------------------- damage steps on the real exports

def _vegas_cores():
    import tomllib
    from tests.conftest import REPO_ROOT
    export = REPO_ROOT / 'userdata' / 'meta_export'
    if not (export / 'manifest.json').is_file():
        pytest.skip('no userdata/meta_export/manifest.json')
    man = json.loads((export / 'manifest.json').read_text())
    if man.get('version') != ME.FORMAT_VERSION:          # an export older than the format
        pytest.skip(f"userdata/meta_export is pgdx v{man.get('version')}, the reader v{ME.FORMAT_VERSION}")
    meta = tomllib.loads((REPO_ROOT / 'metas' / 'vegas-2027-day2.toml').read_text())
    fs = {(f['species'], f['shadow']): f for f in man['files'] if f['kind'] == 'core' and f['variant'] == 'default'
          and f['moveset_index'] == 0 and f['league'] == meta['league'] and f['cup'] is None}
    keys = [(e['species'], e.get('shadow', False)) for e in meta['entries']]
    if not all(k in fs and (export / fs[k]['file']).is_file() for k in keys):
        pytest.skip('the vegas-2027-day2 exports are not all present')
    return [ME.read_core((export / fs[k]['file']).read_bytes()) for k in keys]


@pytest.mark.local_artifacts
def test_damage_steps_owner_verified_cramorant_bulkpoints():
    """Owner-verified Great League values: Cramorant takes one less per hit
    from Altaria's Dragon Breath, Shadow Quagsire's Mud Shot and Clefable's
    Fairy Wind at these Defense values (vs PvPoke-default / rank 1 IVs)."""
    out = MA.damage_steps(_vegas_cores())
    names = [m['name'] for m in out['pokemon']]
    cr = names.index('Cramorant')
    for att, move, frm, to, want in [('Altaria', 'DRAGON_BREATH', 3, 2, ('121.03', '118.70')),
                                     ('Quagsire (Shadow)', 'MUD_SHOT', 2, 1, ('122.17', '120.08')),
                                     ('Clefable', 'FAIRY_WIND', 4, 3, ('121.48', '119.89'))]:
        e = _ds_entry(out, 'bulk', names.index(att), cr, move)
        assert e['stat'] == 'effective_def' and e['form_change'] is True        # Cramorant changes form
        got = []
        for s in ('pvpoke', 'rank1'):
            r = e['by_setting'][s]
            assert r['damage'] == [frm, to], (att, s, r['damage'])
            got.append(MA.display_fixed(r['min_stat'][1]))
        assert tuple(got) == want, (att, got)
        if att == 'Altaria':
            assert e['by_setting']['pvpoke']['n_top'] == [104, 96]          # 96 of the top 200 reach it


@pytest.mark.local_artifacts
def test_damage_steps_shadow_stats_follow_the_simulator():
    """The stored effective stats already carry the shadow multipliers: for
    the Vegas meta's three shadows, every spread's and opponent-table atk/def
    equals gopvpsim's Pokemon at those IVs and level, and the per-hit damage
    read off the steps equals what BattlePokemon deals (shadow attacker into
    shadow defender included)."""
    from gopvpsim.battle import BattlePokemon
    from gopvpsim.pokemon import Pokemon, get_species
    cores = _vegas_cores()
    out = MA.damage_steps(cores)
    F, C = MV.get_moves()
    by_name = {m['name']: (k, m) for k, m in enumerate(out['pokemon'])}
    opp = {o['name']: o for c in cores for o in c['header']['opponents'] if o['variant'] is None}

    def mon(core, r):
        h, sp = core['header'], core['spreads']
        b = get_species(h['species'])
        return Pokemon(h['species'], b['atk'], b['def'], b['hp'], int(sp['atk_iv'][r]), int(sp['def_iv'][r]),
                       int(sp['hp_iv'][r]), int(sp['level_x2'][r]) / 2, h['shadow'])

    def opp_mon(o, s):
        st, b = o['by_iv_setting'][s], get_species(o['species'])
        return Pokemon(o['species'], b['atk'], b['def'], b['hp'], *st['ivs'], st['level'], o['shadow'])

    shadows = [n for n in by_name if n.endswith('(Shadow)')]
    assert len(shadows) == 3
    for n in shadows:
        core = cores[by_name[n][0]]
        sp = core['spreads']
        for r in range(len(sp['atk'])):
            m = mon(core, r)
            assert (m.atk, m.def_, m.raw_atk) == (sp['atk'][r], sp['def'][r], sp['raw_atk'][r])
            assert m.atk != m.raw_atk
        for s in opp[n]['by_iv_setting']:
            m = opp_mon(opp[n], s)
            assert (m.atk, m.def_) == (opp[n]['by_iv_setting'][s]['atk'], opp[n]['by_iv_setting'][s]['def'])
    checked = 0
    for e in out['entries']:
        A, B = out['pokemon'][e['attacker']], out['pokemon'][e['defender']]
        if not (A['shadow'] and B['shadow']):
            continue
        ms = A['opponent_moveset'] if e['view'] == 'bulk' else A['moveset']
        for s, rec in e['by_setting'].items():
            vi = e['defender'] if e['view'] == 'bulk' else e['attacker']
            for r in range(0, len(cores[vi]['spreads']['atk']), 211):
                v = mon(cores[vi], r)
                if e['view'] == 'bulk':
                    att, dfn, stat = opp_mon(opp[A['name']], s), v, v.def_
                else:
                    att, dfn, stat = v, opp_mon(opp[B['name']], s), v.atk
                ba = BattlePokemon.from_pokemon(att, F[ms[0]], [C[c] for c in ms[1]], league_cp=1500)
                bd = BattlePokemon.from_pokemon(dfn, F[B['moveset'][0]], [C[c] for c in B['moveset'][1]],
                                                league_cp=1500)
                ba._ensure_dmg_cache(bd)
                sim = ba._cached_fast_dmg if e['move'] == ms[0] else ba._cached_charged_dmgs[ms[1].index(e['move'])]
                assert rec['damage'][bisect.bisect_right(rec['min_stat'], stat) - 1] == sim
                checked += 1
    assert checked >= 500
