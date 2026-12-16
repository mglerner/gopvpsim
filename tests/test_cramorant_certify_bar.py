"""cramorant_certify, bar version 2 (PLAN2 C2, owner decision D6): the bar
is SS (sheet + U1, pogodives_dp on both seats) vs US (strat_u1_dp for
Cramorant, the opponent on pogodives_dp), from the page tensor and a
stamped US artifact.

FAILING-FIRST RECORD (MEASURED: the 7fa3558 certifier, run on the
synthetic page these tests build): bar version 1 compared the strat
tensor with the PvPoke tensor, so the slice below (a strat-tier loss that
U1 alone loses worse) was a bar failure: ``certify_page`` reported
``pvpoke/bait/@50 1v1: net -4096, mean -120.0, bar_ok False``. Under
version 2 it passes and the PvPoke comparison is only the reported toggle
view. Pre-fix the selftest re-simmed the opponent on pvpoke_dp, so at the
Feraligatr cell below it computed 757 where the sweep's both-seat cell is
601.

All artifacts are written under tmp_path; nothing here touches
userdata/certify, the sweep cache or a dive.
"""
import base64
import gzip
import json
import multiprocessing
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))

import cramorant_certify as CC  # noqa: E402
from cramorant_certify import SCENARIOS, SLICES  # noqa: E402

LEAGUE = 'great'
FOCAL = ('PECK', ['DIVE', 'FLY'])
OPP = 'Feraligatr'
SI_1V1 = SCENARIOS.index('1v1')


def _spec(name, league=LEAGUE, moves=None):
    from deep_dive_lib.opponents import resolve_opp_ivs
    from gopvpsim.data import get_default_moveset
    fast, charged = moves or get_default_moveset(name, league=league)
    return {'species': name, 'shadow': False, 'fast': fast,
            'charged': list(charged),
            'byOppIv': {m: {'ivs': list(resolve_opp_ivs(name, league, False, m))}
                        for m in CC.OPP_IV_MODES}}


def _data(strat_seats='both', league=LEAGUE, opp=OPP, moves=None):
    idx = np.arange(4096)
    return {'species': 'Cramorant', 'league': league,
            'focalLink': {'id': 'cramorant'},
            'movesets': [{'label': 'PECK / DIVE, FLY', 'fast': FOCAL[0],
                          'charged': FOCAL[1]}],
            'opponents': [opp], 'oppLinks': [None], 'oppSpecs': [_spec(opp, league, moves)],
            'ivA': (idx // 256).tolist(), 'ivD': (idx // 16 % 16).tolist(),
            'ivS': (idx % 16).tolist(), 'spRanks': (idx + 1).tolist(),
            **({'stratSeats': strat_seats} if strat_seats else {})}


def _keys():
    for mode, _b, bsuf, _c, csuf in SLICES:
        yield f'0_{mode}{bsuf}{csuf}', f'0_{mode}{bsuf}:pogodives{csuf}'


def _write_page(path, data, tensors):
    """A rendered-page stand-in that load_page parses."""
    gz = {k: base64.b64encode(gzip.compress(
        np.ascontiguousarray(v, dtype='<u2').tobytes())).decode()
        for k, v in tensors.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('<html><script>var DATA = ' + json.dumps(data)
                    + ';\nvar SCORES_GZ = ' + json.dumps(gz) + ';\n</script>')
    return path


def _stamped(data, tensors, stride, configs):
    return {**CC.artifact_stamps(data, LEAGUE, tensors, stride),
            'configs': list(configs)}


def _synthetic(tmp_path, strat_seats='both', us_1v1=470):
    """Page: PP = 600 everywhere; SS = PP except slice 0 (pvpoke/bait/@50)
    1v1, where the strat tier loses at 480. Artifact (stride 1024): US =
    SS except that cell, ``us_1v1``."""
    data = _data(strat_seats)
    tensors = {}
    for kpp, kss in _keys():
        tensors[kpp] = np.full((4096, 9, 1), 600, dtype='<u2')
        tensors[kss] = tensors[kpp].copy()
    tensors['0_pvpoke:pogodives'][:, SI_1V1, 0] = 480
    page = _write_page(tmp_path / 'web' / 'cramorant-great-league' / 'index.html',
                       data, {k: v.reshape(-1) for k, v in tensors.items()})
    stride = 1024
    flat = {k: v.reshape(-1) for k, v in tensors.items()}
    us = np.stack([tensors[kss][::stride] for _kpp, kss in _keys()])
    us[0, :, SI_1V1, 0] = us_1v1
    adir = tmp_path / 'art'
    CC.write_artifact(CC.artifact_path(adir, LEAGUE, data),
                      _stamped(data, flat, stride, ['US']), {'US': us},
                      np.ones((len(CC.UNITS), 1), dtype=bool))
    return page, adir, data, flat


def _cell(cells, scen, mode='pvpoke', bait='bait', cap='50'):
    (c,) = [c for c in cells if (c['scenario'], c['opp_ivs'], c['bait'],
                                 c['cap']) == (scen, mode, bait, cap)]
    return c


def test_bar_gates_ss_vs_us_and_only_reports_ss_vs_pp(tmp_path):
    page, adir, _d, _t = _synthetic(tmp_path)
    cells, info = CC.certify_page(page, LEAGUE, CC.exempt_scenarios(), adir)
    c = _cell(cells, '1v1')
    # Version 1 gated this comparison and failed it (record above).
    assert (c['toggle_net'], c['toggle_mean']) == (-4, -120.0)
    # Version 2: SS 480 vs US 470 on the 4-IV sample.
    assert (c['net'], c['mean'], c['bar_ok']) == (0, 10.0, True)
    assert all(x['bar_ok'] and x['exempt_ok'] for x in cells)
    assert len(cells) == len(SLICES) * 9
    assert info['stride'] == 1024 and info['ss_source'] == 'page'


def test_bar_still_fails_when_the_sheet_loses_to_u1_alone(tmp_path):
    """Positive control: the gated comparison bites (SS 480 < US 490)."""
    page, adir, _d, _t = _synthetic(tmp_path, us_1v1=490)
    cells, _i = CC.certify_page(page, LEAGUE, CC.exempt_scenarios(), adir)
    c = _cell(cells, '1v1')
    assert c['bar_ok'] is False and c['mean'] == -10.0


def test_identity_check_replaces_the_old_exemption_check(tmp_path):
    """In a sheet-None row (2v0) SS must equal US cell for cell; the old
    check (PP == strat tensor there) is gone: U1 moves those rows."""
    page, adir, data, flat = _synthetic(tmp_path)
    si = SCENARIOS.index('2v0')
    pp = flat['0_pvpoke'].reshape(4096, 9, 1).copy()
    pp[:, si, 0] = 300              # the strat tier differs from PvPoke in 2v0
    _write_page(page, data, {**flat, '0_pvpoke': pp.reshape(-1)})
    cells, _i = CC.certify_page(page, LEAGUE, CC.exempt_scenarios(), adir)
    assert _cell(cells, '2v0')['exempt_ok'] is True
    meta, arrays, done = CC.read_artifact(CC.artifact_path(adir, LEAGUE, data))
    arrays['US'][0, 0, si, 0] = 599     # US != SS in a None row
    CC.write_artifact(CC.artifact_path(adir, LEAGUE, data), meta, arrays, done)
    cells, _i = CC.certify_page(page, LEAGUE, CC.exempt_scenarios(), adir)
    c = _cell(cells, '2v0')
    assert c['exempt_ok'] is False and c['identity_diff'] == 1


def test_focal_only_strat_page_is_refused(tmp_path):
    """A page without the both-seat marker carries SP, not SS."""
    page, adir, _d, _t = _synthetic(tmp_path, strat_seats=None)
    with pytest.raises(SystemExit, match='stratSeats'):
        CC.certify_page(page, LEAGUE, CC.exempt_scenarios(), adir)


def test_artifact_stamp_mismatch_is_refused(tmp_path):
    page, adir, data, flat = _synthetic(tmp_path)
    apath = CC.artifact_path(adir, LEAGUE, data)
    meta, arrays, done = CC.read_artifact(apath)
    assert CC.load_artifact(data, LEAGUE, flat, adir)[0]['stride'] == 1024
    for field, bad in (('engine', 'deadbeef0000'), ('gamemaster', 'x'),
                       ('fingerprint', '0' * 16), ('version', 0)):
        CC.write_artifact(apath, {**meta, field: bad}, arrays, done)
        with pytest.raises(CC.ArtifactError, match=f'{field}.*--simulate-us'):
            CC.load_artifact(data, LEAGUE, flat, adir)
    # The page moved (an opponent's IVs changed): the fingerprint misses.
    CC.write_artifact(apath, meta, arrays, done)
    moved = json.loads(json.dumps(data))
    moved['oppSpecs'][0]['byOppIv']['pvpoke']['ivs'][0] ^= 1
    with pytest.raises(CC.ArtifactError, match='fingerprint'):
        CC.load_artifact(moved, LEAGUE, flat, adir)
    # Unfinished units, and a missing file, are refused with the command.
    CC.write_artifact(apath, meta, arrays, np.zeros_like(done))
    with pytest.raises(CC.ArtifactError, match='unfinished'):
        CC.load_artifact(data, LEAGUE, flat, adir)
    apath.unlink()
    with pytest.raises(CC.ArtifactError, match='no US artifact.*--simulate-us'):
        CC.load_artifact(data, LEAGUE, flat, adir)
    with pytest.raises(CC.ArtifactError, match='no US artifact'):
        CC.certify_page(page, LEAGUE, CC.exempt_scenarios(), adir)


def test_resume_refuses_a_mis_stamped_artifact(tmp_path):
    page, adir, data, flat = _synthetic(tmp_path)
    apath = CC.artifact_path(adir, LEAGUE, data)
    meta, arrays, done = CC.read_artifact(apath)
    CC.write_artifact(apath, {**meta, 'engine': 'deadbeef0000'}, arrays, done)
    with pytest.raises(SystemExit, match='other stamps'):
        CC.simulate_page(page, LEAGUE, adir, 1024, ('US',), _Serial())


def test_check_record_refuses_old_bar_stride_and_artifact_ss(tmp_path):
    gl = tmp_path / 'cramorant-great-league'
    gl.mkdir()
    a = gl / 'index.html'
    a.write_text('page a')
    rec = {'record_version': CC.RECORD_VERSION, 'bar': CC.BAR, 'stride': 1,
           'bar_failures': 0, 'exemption_violations': 0,
           'selftest_mismatches': 0,
           'pages': {CC.page_key(a): {'sha256': CC.page_sha256(a),
                                      'ss_source': 'page'}}}
    assert CC.check_record(rec, str(tmp_path), ['great']) == []
    old = {k: v for k, v in rec.items() if k not in ('record_version', 'bar')}
    assert any('re-certify' in p for p in CC.check_record(old, str(tmp_path), ['great']))
    s13 = CC.check_record({**rec, 'stride': 13}, str(tmp_path), ['great'])
    assert len(s13) == 1 and 'stride is 13' in s13[0]
    pre = json.loads(json.dumps(rec))
    pre['pages'][CC.page_key(a)]['ss_source'] = 'artifact'
    assert any("'artifact'" in p for p in CC.check_record(pre, str(tmp_path), ['great']))


class _Serial:
    """In-process stand-in for a Pool (imap_unordered only)."""
    def imap_unordered(self, fn, items):
        return map(fn, items)


def _sim_page(tmp_path, stride=2048):
    """A one-opponent GL page whose PP / SS tensors hold, at the stride
    sample, the cells the bake's policies give (config_policies PP / SS =
    sweep.tier_policies); simulate its artifact in-process."""
    data = _data()
    tensors = {k: np.zeros((4096, 9, 1), dtype='<u2')
               for pair in _keys() for k in pair}
    spec = CC.page_opponent_spec(data, LEAGUE, 'pvpoke', 0)
    from cramorant_policy_lab import make_bp
    for (mode, bait, _bs, cap, _cs), (kpp, kss) in zip(SLICES, _keys()):
        spec = CC.page_opponent_spec(data, LEAGUE, mode, 0)
        opp = make_bp(spec[0], LEAGUE, spec[1], spec[2], spec[3], ivs=spec[4])
        for iv in range(0, 4096, stride):
            focal = CC.focal_bp(data, LEAGUE, iv, cap)
            for si in range(9):
                tensors[kpp][iv, si, 0] = CC.sim_cell(
                    focal, opp, si, CC.config_policies('PP', bait))
                tensors[kss][iv, si, 0] = CC.sim_cell(
                    focal, opp, si, CC.config_policies('SS', bait))
    flat = {k: v.reshape(-1) for k, v in tensors.items()}
    page = _write_page(tmp_path / 'web' / 'cramorant-great-league' / 'index.html',
                       data, flat)
    adir = tmp_path / 'art'
    n = CC.simulate_page(page, LEAGUE, adir, stride, ('US', 'SP', 'UP'), _Serial())
    return page, adir, data, flat, n


def test_simulated_artifact_selftests_clean_and_a_mutant_is_caught(tmp_path, capsys):
    page, adir, data, flat, n = _sim_page(tmp_path)
    # GL: the cap-51 focal is the cap-50 focal (copied, not re-simmed).
    assert n == 2 * 9 * 3 * len(CC.UNITS)
    meta, arrays, done = CC.read_artifact(CC.artifact_path(adir, LEAGUE, data))
    assert done.all() and meta['stride'] == 2048 and set(arrays) == {'US', 'SP', 'UP'}
    # The selftest re-sims every config at both caps, independently.
    assert CC.selftest(page, LEAGUE, 40, adir) == 0
    cells, info = CC.certify_page(page, LEAGUE, CC.exempt_scenarios(), adir)
    assert all('sp_up_net' in c for c in cells) and info['ss_source'] == 'page'
    assert all(c['exempt_ok'] for c in cells)
    # Non-trivial: US differs from SS somewhere on this page.
    assert any(c['changed'] for c in cells)
    arrays['US'] = arrays['US'].copy()
    arrays['US'][:, :, :, 0] += 1
    CC.write_artifact(CC.artifact_path(adir, LEAGUE, data), meta, arrays, done)
    assert CC.selftest(page, LEAGUE, 0, adir) == 1
    assert 'SELFTEST MISMATCH' in capsys.readouterr().out


def test_selftest_cell_is_the_sweeps_both_seat_cell():
    """The certifier's SS cell == sweep.sim_score(policy_tier='pogodives')
    at a cell where the opponent's U1 fires (GL Feraligatr, focal IVs
    0/15/15, 2v1). Pre-fix the selftest put the opponent on pvpoke_dp: 757."""
    from deep_dive_lib.sweep import sim_score
    from cramorant_policy_lab import make_bp
    data = _data()
    iv, si = 0 * 256 + 15 * 16 + 15, SCENARIOS.index('2v1')
    spec = CC.page_opponent_spec(data, LEAGUE, 'pvpoke', 0)
    opp = make_bp(spec[0], LEAGUE, spec[1], spec[2], spec[3], ivs=spec[4])
    focal = CC.focal_bp(data, LEAGUE, iv, '50')
    got = CC.sim_cell(focal, opp, si, CC.config_policies('SS', 'bait'))
    sweep = sim_score('Cramorant', *FOCAL, LEAGUE, si // 3, si % 3, 0, 15, 15,
                      False, OPP, spec[2], spec[3], policy_tier='pogodives')
    old = CC.sim_cell(focal, opp, si, CC.config_policies('SP', 'bait'))
    assert (got, sweep, old) == (601, 601, 757)
    pp = CC.sim_cell(focal, opp, si, CC.config_policies('PP', 'bait'))
    assert pp == sim_score('Cramorant', *FOCAL, LEAGUE, si // 3, si % 3, 0, 15,
                           15, False, OPP, spec[2], spec[3])


def test_selftest_cells_equal_iv_sweep_both_seat_columns():
    """The production sweep (iv_sweep, no disk cache) at no-bait and @51 on
    UL, vs the certifier's cells, every scenario; non-trivial: some cells
    differ from the focal-only (SP) value (MEASURED: 4 vs UL Swampert at
    these IVs). Explicit opponent moves: UL default movesets need the
    rankings file."""
    from deep_dive_lib import sweep as S
    from cramorant_policy_lab import make_bp
    league, opp = 'ultra', 'Swampert'
    data = _data(league=league, opp=opp,
                 moves=('MUD_SHOT', ['HYDRO_CANNON', 'EARTHQUAKE']))
    meta = S.compute_iv_metadata('Cramorant', league, False, focal_max_level=51.0)
    want_ivs = [(0, 15, 15), (15, 15, 15), (5, 10, 12)]
    rows = [i for i, m in enumerate(meta)
            if (m['atk_iv'], m['def_iv'], m['sta_iv']) in want_ivs]
    spec = CC.page_opponent_spec(data, league, 'pvpoke', 0)
    nine = [(a, b) for a in range(3) for b in range(3)]
    differs = 0
    for mode, bait, cap in (('pvpoke:nobait:pogodives', 'nobait', '51'),
                            ('pvpoke:pogodives', 'bait', '51')):
        _r, _n, scores, cmeta, _e = S.iv_sweep(
            'Cramorant', *FOCAL, league, False, [opp], [(spec[2], spec[3])],
            nine, opp_iv_mode=mode, focal_max_level=float(cap),
            iv_subset=rows, signature_dedup=False,
            reserve_cpus=max(0, multiprocessing.cpu_count() - 2))
        scores = np.asarray(scores).reshape(len(cmeta), 9)
        o = make_bp(spec[0], league, spec[1], spec[2], spec[3], ivs=spec[4])
        for r, m in enumerate(cmeta):
            iv = m[0] * 256 + m[1] * 16 + m[2]
            focal = CC.focal_bp(data, league, iv, cap)
            for si in range(9):
                got = CC.sim_cell(focal, o, si, CC.config_policies('SS', bait))
                assert got == scores[r, si], (mode, m[:3], SCENARIOS[si])
                differs += got != CC.sim_cell(focal, o, si,
                                              CC.config_policies('SP', bait))
    assert len(cmeta) == 3 and differs >= 1


def test_sim_unit_sims_cap_51_where_the_level_moves():
    """UL: Cramorant reaches L51 under 2,500 CP, so the @51 slice is its
    own sims (GL copies cap 50: same level). Checked against independent
    cap-51 re-sims; non-trivial: some cell differs between the caps."""
    from cramorant_policy_lab import make_bp
    league = 'ultra'
    data = _data(league=league, opp='Swampert',
                 moves=('MUD_SHOT', ['HYDRO_CANNON', 'EARTHQUAKE']))
    spec = CC.page_opponent_spec(data, league, 'pvpoke', 0)
    iv = 15 * 256 + 15 * 16 + 15
    ivs = [(15, 15, 15)]
    _k, out, n = CC._sim_unit(((0, 0), league, *FOCAL, ivs, spec, 'bait',
                               ('US',)))
    assert n == 2 * 9
    opp = make_bp(spec[0], league, spec[1], spec[2], spec[3], ivs=spec[4])
    for ci, (cap, _c) in enumerate(CC.CAPS):
        focal = CC.focal_bp(data, league, iv, cap)
        assert out['US'][ci, 0].tolist() == [
            CC.sim_cell(focal, opp, si, CC.config_policies('US', 'bait'))
            for si in range(9)]
    assert (out['US'][0, 0] != out['US'][1, 0]).any()
