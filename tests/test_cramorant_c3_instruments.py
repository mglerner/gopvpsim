"""The Cramorant instruments re-sim the bake's tiers (PLAN2 C3, D6).

``cramorant_mini_sweep.run_slice`` (and through it ``cramorant_recertify``)
and ``statfx_lab``'s 'pogodives' sentinel put the opponent on pvpoke_dp,
so their strat cell was "SP" (focal-only strat), not the bake's both-seat
strat tier "SS" (``sweep.tier_policies``). They now sim PP / SS / US
through ``cramorant_certify.config_policies`` and gate SS vs US.

FAILING-FIRST RECORD (MEASURED at c02121b on the synthetic GL Feraligatr
page below, Peck / Dive + Fly, PvPoke opponent IVs, bait, cap 50):

- focal 0/15/15 (iv 255), 2v1: ``run_slice`` gave (PP, SP) with SP = 757;
  the both-seat cell (``sweep.sim_score(policy_tier='pogodives')``) is
  601, so ``cramorant_mini_sweep.py --check-tensor`` on a both-seat page
  aborted "instrument is NOT on the production path", and
  ``statfx_lab summarize`` aborted "pogodives cells differ from the page
  tensor".
- focal 0/0/0 (iv 0), 0v1: PP 380, SS 500, US 384. ``cramorant_recertify``
  gated SP vs PP there (mean +120.0); the bar is SS vs US (mean +116.0).

Everything is in-process: pages and artifacts under tmp_path, no dive,
no sweep cache, no userdata/certify.
"""
import json
import sys
from argparse import Namespace
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cramorant_certify as CC  # noqa: E402
from cramorant_certify import SCENARIOS, SLICES  # noqa: E402
from test_cramorant_certify_bar import (FOCAL, LEAGUE, OPP, _data,  # noqa: E402
                                        _keys, _write_page)

IV_2V1, SI_2V1 = 0 * 256 + 15 * 16 + 15, SCENARIOS.index('2v1')
IV_0V1, SI_0V1 = 0, SCENARIOS.index('0v1')


class _Serial:
    def imap_unordered(self, fn, items):
        return map(fn, items)


def _opp(data, mode='pvpoke'):
    from cramorant_policy_lab import make_bp
    spec = CC.page_opponent_spec(data, LEAGUE, mode, 0)
    return spec, make_bp(spec[0], LEAGUE, spec[1], spec[2], spec[3],
                         ivs=spec[4])


def _oracle(data, iv, si):
    """(PP, SS, US) by routes independent of run_slice: the bake's own
    per-sim function for PP / SS, a literal simulate() for US."""
    from deep_dive_lib.sweep import sim_score
    from gopvpsim.battle import pogodives_dp, simulate, strat_u1_dp
    spec, opp = _opp(data)
    ivs = (data['ivA'][iv], data['ivD'][iv], data['ivS'][iv])
    pp, ss = (int(round(sim_score('Cramorant', *FOCAL, LEAGUE, si // 3, si % 3,
                                  *ivs, False, OPP, spec[2], spec[3],
                                  policy_tier=t)))
              for t in ('pvpoke', 'pogodives'))
    focal = CC.focal_bp(data, LEAGUE, iv, '50')
    focal.reset_for_battle(si // 3, opp)
    opp.reset_for_battle(si % 3, focal)
    us = simulate(focal, opp, charged_policy_0=strat_u1_dp,
                  charged_policy_1=pogodives_dp).pvpoke_score(0)
    return pp, ss, us


def test_run_slice_is_pp_ss_us_on_the_bakes_tiers():
    from cramorant_mini_sweep import CONFIGS, run_slice
    data = _data()
    assert CONFIGS == ('PP', 'SS', 'US')
    got = {}
    for iv, scen in ((IV_2V1, '2v1'), (IV_0V1, '0v1')):
        cells, _ = run_slice(data, LEAGUE, scen, 'pvpoke', 'bait', [iv])
        got[scen] = cells[(iv, 0)]
        assert got[scen] == _oracle(data, iv, SCENARIOS.index(scen))
    # Pre-fix the strat cell at 2v1 was SP = 757 (opponent on pvpoke_dp).
    assert got['2v1'][1] == 601
    sp = CC.sim_cell(CC.focal_bp(data, LEAGUE, IV_2V1, '50'), _opp(data)[1],
                     SI_2V1, CC.config_policies('SP', 'bait'))
    assert sp == 757
    # Non-trivial bar cell: SS != US != PP.
    assert got['0v1'] == (380, 500, 384)


def _both_seat_page(tmp_path, cells, strat_seats='both', ss_override=None):
    """A one-opponent GL page whose PP / SS tensors hold the bake's cells
    at ``cells`` = [(iv, si)], in every slice; zeros elsewhere."""
    data = _data(strat_seats)
    tensors = {k: np.zeros((4096, 9, 1), dtype='<u2')
               for pair in _keys() for k in pair}
    for (mode, bait, _bs, cap, _cs), (kpp, kss) in zip(SLICES, _keys()):
        _spec, opp = _opp(data, mode)
        for iv, si in cells:
            focal = CC.focal_bp(data, LEAGUE, iv, cap)
            tensors[kpp][iv, si, 0] = CC.sim_cell(
                focal, opp, si, CC.config_policies('PP', bait))
            tensors[kss][iv, si, 0] = CC.sim_cell(
                focal, opp, si, CC.config_policies('SS', bait))
    if ss_override is not None:
        iv, si, v = ss_override
        tensors['0_pvpoke:pogodives'][iv, si, 0] = v
    flat = {k: v.reshape(-1) for k, v in tensors.items()}
    page = _write_page(tmp_path / 'web' / 'cramorant-great-league' / 'index.html',
                       data, flat)
    return page, data, flat


def _mini_sweep(monkeypatch, tmp_path, scen, iv, adir, out='o.json'):
    import cramorant_mini_sweep as MS
    argv = ['cramorant_mini_sweep.py', '--website', str(tmp_path / 'web'),
            '--league', LEAGUE, '--scenario', scen, '--ivs', str(iv),
            '--check-tensor', '--artifact-dir', str(adir),
            '--out', str(tmp_path / out)]
    monkeypatch.setattr(sys, 'argv', argv)
    MS.main()
    return json.loads((tmp_path / out).read_text())


def test_check_tensor_passes_on_a_both_seat_page(monkeypatch, tmp_path):
    """Pre-fix: aborted (live strat 757 vs the page's both-seat 601)."""
    _both_seat_page(tmp_path, [(IV_2V1, SI_2V1)])
    res = _mini_sweep(monkeypatch, tmp_path, '2v1', IV_2V1, tmp_path / 'none')
    (cell,) = res['cells']
    assert (cell['ss'], cell['tensor_ss']) == (601, 601)
    assert cell['pp'] == cell['tensor_pp'] > 0
    assert res['mismatches'] == {'PP': 0, 'SS': 0, 'US': 0}


def test_check_tensor_still_catches_a_focal_only_strat_tensor(
        monkeypatch, tmp_path):
    _both_seat_page(tmp_path, [(IV_2V1, SI_2V1)],
                    ss_override=(IV_2V1, SI_2V1, 757))
    with pytest.raises(SystemExit, match='NOT on the production path'):
        _mini_sweep(monkeypatch, tmp_path, '2v1', IV_2V1, tmp_path / 'none')


def test_focal_only_page_checks_pp_and_leaves_ss_unchecked(
        monkeypatch, tmp_path, capsys):
    # Old page: no DATA.stratSeats; its strat tensor is SP, not SS.
    _both_seat_page(tmp_path, [(IV_2V1, SI_2V1)], strat_seats=None,
                    ss_override=(IV_2V1, SI_2V1, 757))
    res = _mini_sweep(monkeypatch, tmp_path, '2v1', IV_2V1, tmp_path / 'none')
    (cell,) = res['cells']
    assert cell['tensor_ss'] is None and res['shipped'] is None
    assert 'SS not checkable' in capsys.readouterr().out


def test_us_is_checked_against_the_certifier_artifact(monkeypatch, tmp_path):
    page, data, flat = _both_seat_page(tmp_path, [(IV_0V1, SI_0V1)])
    adir = tmp_path / 'art'
    CC.simulate_page(page, LEAGUE, adir, 4096, ('US',), _Serial())
    res = _mini_sweep(monkeypatch, tmp_path, '0v1', IV_0V1, adir)
    (cell,) = res['cells']
    assert (cell['pp'], cell['ss'], cell['us'], cell['artifact_us']) == (
        380, 500, 384, 384)
    # Bar = SS vs US (mean +116), not the toggle SS vs PP (+120).
    assert (res['live']['mean'], res['toggle']['mean']) == (116.0, 120.0)
    meta, arrays, done = CC.read_artifact(CC.artifact_path(adir, LEAGUE, data))
    arrays['US'] = arrays['US'].copy()
    arrays['US'][0, 0, SI_0V1, 0] += 1
    CC.write_artifact(CC.artifact_path(adir, LEAGUE, data), meta, arrays, done)
    with pytest.raises(SystemExit, match='NOT on the production path'):
        _mini_sweep(monkeypatch, tmp_path, '0v1', IV_0V1, adir, 'o2.json')


def test_recertify_gates_ss_vs_us(monkeypatch, tmp_path):
    """Pre-fix the 0v1 pvpoke/bait/@50 row gated SP vs PP: mean +120.0."""
    import cramorant_recertify as RC
    page, data, flat = _both_seat_page(tmp_path, [(IV_0V1, SI_0V1)])
    adir = tmp_path / 'art'
    CC.simulate_page(page, LEAGUE, adir, 4096, ('US',), _Serial())
    out = tmp_path / 'r.json'
    monkeypatch.setattr(sys, 'argv', [
        'cramorant_recertify.py', '--website', str(tmp_path / 'web'),
        '--league', LEAGUE, '--scenarios', '0v1', '--stride', '4096',
        '--artifact-dir', str(adir), '--out', str(out)])
    with pytest.raises(SystemExit) as ei:
        RC.main()
    rows = json.loads(out.read_text())['rows']
    assert ei.value.code == (0 if all(r['bar_ok'] for r in rows) else 1)
    assert len(rows) == len(SLICES) and all(r['n'] == 1 for r in rows)
    assert all(r['us_artifact_cells'] == 1 for r in rows)
    (row,) = [r for r in rows if (r['opp_ivs'], r['bait'], r['cap'])
              == ('pvpoke', 'bait', '50')]
    assert (row['mean'], row['toggle_mean']) == (116.0, 120.0)
    assert (row['shipped_mean'], row['shipped_net']) == (row['mean'], row['net'])


def test_statfx_sentinel_is_the_strat_tier_and_summarize_checks_it(tmp_path):
    """Pre-fix: the sentinel cell was 757 and ``summarize`` aborted on
    the both-seat page."""
    import statfx_lab as SX
    from gopvpsim.battle import pogodives_dp, pvpoke_dp
    assert SX.opp_policy(SX.POGODIVES) is pogodives_dp
    assert SX.opp_policy('engine') is pvpoke_dp
    cells = [(IV_2V1, si) for si in range(9)]
    page, data, _flat = _both_seat_page(tmp_path, cells)
    out = tmp_path / 'sx'
    out.mkdir()
    run = {'page': str(page), 'stride': 4096, 'offset': 0,
           'variants': ['engine', SX.POGODIVES], 'opp_shield': 'pvpoke',
           'effect_move': None, 'other_move': None, 'strat_seats': 'both'}
    (out / 'run.json').write_text(json.dumps(run))
    for mode, bait in SX.SLICES:
        SX._rules_task((str(page), str(out), mode, bait, 0, [IV_2V1],
                        run['variants'], 'pvpoke'))
    z = np.load(out / 'pvpoke_bait_000.npz')
    assert int(z['scores'][0, SI_2V1, 1]) == 601
    SX.cmd_summarize(Namespace(out_dir=str(out), baseline='tensor'))
    # A run made before strat_seats was recorded (focal-only sentinel) is
    # not checked against a both-seat page, and says so.
    run.pop('strat_seats')
    (out / 'run.json').write_text(json.dumps(run))
    SX.cmd_summarize(Namespace(out_dir=str(out), baseline='tensor'))


def test_policy_lab_opp_policy_default_is_neutral_and_pogodives_is_both_seats():
    """run_variant's new ``opp_policy``: the default reproduces the old
    rounds (opponent on pvpoke_dp); pogodives_dp gives the both-seat strat
    cell, checked against a literal simulate() (pre-fix: no such
    argument, every round faced pvpoke_dp)."""
    import cramorant_policy_lab as lab
    from gopvpsim.battle import pogodives_dp, pvpoke_dp, simulate
    from gopvpsim.data import get_default_moveset
    fast, charged = get_default_moveset(OPP, league=LEAGUE)
    pool = [(OPP, OPP, False, fast, list(charged))]
    knobs = dict(lab.PVPOKE_DEFAULTS)
    old = lab.run_variant('pg', knobs, LEAGUE, pool, pogodives_focal=True)
    same = lab.run_variant('pg', knobs, LEAGUE, pool, pogodives_focal=True,
                           opp_policy=pvpoke_dp)
    both = lab.run_variant('pg', knobs, LEAGUE, pool, pogodives_focal=True,
                           opp_policy=pogodives_dp)
    assert old == same and len(old) == 18
    assert both != old       # non-trivial: the opponent's strat moves cells
    want = []
    for c in both:
        if c['bait'] != 'bait':
            continue
        cram = lab.make_bp('Cramorant', LEAGUE, False, *FOCAL)
        opp = lab.make_bp(OPP, LEAGUE, False, fast, list(charged))
        cram.reset_for_battle(c['s1'], opp)
        opp.reset_for_battle(c['s2'], cram)
        r = simulate(cram, opp, charged_policy_0=pogodives_dp,
                     charged_policy_1=pogodives_dp)
        want.append(round(r.pvpoke_score(0), 1) == c['score'])
    assert len(want) == 9 and all(want)
    with pytest.raises(ValueError):
        lab.run_variant('pg', knobs, LEAGUE, pool, opponent_counter='withhold',
                        opp_policy=pogodives_dp)
