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
    rep = MA.compile_meta_report([core], ['Registeel', 'Medicham'], usage={'Registeel': 30.0})
    json.dumps(rep, allow_nan=False)                 # plain, JSON-serialisable
    (foc,) = rep['focals']
    assert foc['missing_opponents'] == ['Medicham'] and foc['name'] == 'Azumarill'
    assert rep['opponents'] == [{'name': 'Registeel', 'usage': 30.0},
                                {'name': 'Medicham', 'usage': None}]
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
