"""scripts/strat_grid.py (PLAN2 S1): the strat's top-N grid.

On tiny pools in a tmp dir (no disk cache anywhere): every stored cell
equals a direct simulate() call with the config's policies spelled out
here (not through the script's helpers), the U1 counter agrees with the
engine's own debug lines, the JSON's counts are recomputed from the
stored cells (every field the strategy page reads), stale stamps and
unfinished cells files are refused, and a resumed run equals a
straight one. The production band (Mega ML bait-on adopters lose no wins,
the design doc's direction) reads the real grid when one exists.
"""
import functools
import hashlib
import json

import numpy as np
import pytest

from tests.conftest import REPO_ROOT, load_script

G = load_script('strat_grid')
from gopvpsim import battle as B  # noqa: E402
from gopvpsim.data import get_default_moveset  # noqa: E402
from gopvpsim.moves import get_moves  # noqa: E402
from gopvpsim.pokemon import (LEAGUE_CAPS, Pokemon, get_species,  # noqa: E402
                              pvpoke_default_ivs)

# U1 fires for the focal in melmetal / mimikyu / ninetales_shadow vs the
# Quagsires; Cramorant brings its sheet (cells changed without U1).
# Shadow Altaria vs Cramorant at 1-1 is a W->T cell under SS and PS (the
# only kind in GL top-40, MEASURED), so wins_lost counts a tie.
GL_POOL = ['melmetal', 'cramorant', 'quagsire', 'ninetales_shadow',
           'mimikyu', 'altaria_shadow']
# Two megas with a third charged move, one without, two non-megas.
ML_POOL = ['dragonite_mega', 'mewtwo_mega_y', 'gyarados_mega', 'kyogre',
           'zacian_crowned_sword']


@pytest.fixture(scope='module')
def grids(tmp_path_factory):
    out = tmp_path_factory.mktemp('strat_grid')
    js = {('great', True): G.run_grid('great', True, only=GL_POOL,
                                      workers=0, out_dir=out),
          ('great', False): G.run_grid('great', False, only=GL_POOL,
                                       workers=0, out_dir=out),
          ('master', True): G.run_grid('master', True, only=ML_POOL,
                                       workers=0, out_dir=out)}
    return out, js


def _direct(roster, league, config, bait, i, j, k, debug=False):
    pol = {'P': B.pvpoke_dp, 'S': B.pogodives_dp}
    row = pol[config[0]]
    if not bait:
        row = functools.partial(row, bait_shields=False)
    fdb, cdb = get_moves()
    side = []
    for e, sh in ((roster[i], G.SCENARIOS[k][0]),
                  (roster[j], G.SCENARIOS[k][1])):
        base = get_species(e['name'])
        pk = Pokemon(e['name'], base['atk'], base['def'], base['hp'],
                     *e['ivs'], e['level'], shadow=e['shadow'])
        side.append(B.BattlePokemon.from_pokemon(
            pk, dict(fdb[e['fast']]), [dict(cdb[c]) for c in e['charged']],
            shields=sh, league_cp=LEAGUE_CAPS[league]))
    r = B.simulate(side[0], side[1], charged_policy_0=row,
                   charged_policy_1=pol[config[1]], debug=debug)
    return r, side


@pytest.mark.parametrize('key', [('great', True), ('great', False),
                                 ('master', True)])
def test_cells_equal_direct_simulate(grids, key):
    pool, bait = key
    meta, cells = G.read_cells(grids[1][key].with_suffix('.npz'))
    roster = meta['roster_entries']
    league = G.POOLS[pool][0]
    assert cells['done'].all()
    n = len(roster)
    for ci, config in enumerate(G.CONFIGS):
        for i in range(n):
            for j in range(n):
                for k in range(9):
                    r, side = _direct(roster, league, config, bait, i, j, k)
                    assert tuple(cells['score'][ci, i, j, k]) == (
                        r.pvpoke_score(0), r.pvpoke_score(1)), (config, i, j, k)
                    w = 2 if r.winner is None else r.winner
                    assert cells['winner'][ci, i, j, k] == w
                    bits = sum(1 << s for s in (0, 1)
                               if r.hp_remaining[s] <= 0
                               and r.energy_remaining[s] >= min(
                                   m['energy'] for m in side[s].charged_moves))
                    assert cells['hold'][ci, i, j, k] == bits


def test_roster_is_pvpoke_defaults(grids):
    meta, _c = G.read_cells(grids[1][('master', True)].with_suffix('.npz'))
    by = {e['sid']: e for e in meta['roster_entries']}
    assert sorted(by) == sorted(ML_POOL)
    e = by['dragonite_mega']
    assert e['mega'] and len(e['charged']) == 3
    fast, charged = get_default_moveset(e['name'], 'master', cup='megamaster')
    assert (e['fast'], e['charged']) == (fast, list(charged))
    assert [e['level'], *e['ivs']] == list(pvpoke_default_ivs(
        e['name'], 'master'))
    assert not by['kyogre']['mega']
    # Master rosters sit at MASTER_LEVEL (PvPoke's 50; the ML dive pages
    # use 51), one constant: pre-fix the level was not a named choice.
    assert G.MASTER_LEVEL == 50.0
    assert {e['level'] for e in meta['roster_entries']} == {G.MASTER_LEVEL}


def test_master_level_is_the_one_knob(monkeypatch):
    monkeypatch.setattr(G, 'MASTER_LEVEL', 51.0)
    ml = G.build_roster('master', only=ML_POOL[:2])
    assert {e['level'] for e in ml} == {51.0}
    # Great / Ultra levels do not read it.
    gl = G.build_roster('great', only=GL_POOL[:2])
    monkeypatch.setattr(G, 'MASTER_LEVEL', 50.0)
    assert G.build_roster('great', only=GL_POOL[:2]) == gl


def test_u1_counter_matches_engine_debug_lines(grids):
    """The counter credits a side exactly when the engine logs a U1 throw
    for it; and only strat seats ever throw by U1."""
    meta, cells = G.read_cells(grids[1][('great', True)].with_suffix('.npz'))
    roster = meta['roster_entries']
    n = len(roster)
    total = 0
    for ci, config in enumerate(G.CONFIGS):
        u1 = cells['u1'][ci]
        for s in (0, 1):
            if config[s] == 'P':
                assert not u1[..., s].any(), config
        for i in range(n):
            for j in range(n):
                for k in range(9):
                    r, side = _direct(roster, 'great', config, True, i, j, k,
                                      debug=True)
                    lines = [t for t in r.timeline if 'U1[threat]: ' in t]
                    if i == j:
                        assert int(u1[i, j, k].sum()) == len(lines)
                        continue
                    for s in (0, 1):
                        mine = [t for t in lines if
                                f'U1[threat]: {side[s].species} fires' in t]
                        assert u1[i, j, k, s] == len(mine), (config, i, j, k)
                    total += len(lines)
    assert total > 0      # non-trivial: U1 fires in this pool


def _recount(cells, roster, b, a, mask):
    ix = {c: i for i, c in enumerate(G.CONFIGS)}
    sa = cells['score'][ix[a], ..., 0].astype(int)
    sb = cells['score'][ix[b], ..., 0].astype(int)
    wa, wb = cells['winner'][ix[a]], cells['winner'][ix[b]]
    d = (sb - sa)[mask]
    won_a, won_b = (wa == 0)[mask], (wb == 0)[mask]
    return dict(cells=int(mask.sum()), changed=int((d != 0).sum()),
                better=int((d > 0).sum()), worse=int((d < 0).sum()),
                points_gained=int(d[d > 0].sum()),
                points_lost=int(-d[d < 0].sum()),
                wins_gained=int((~won_a & won_b).sum()),
                wins_lost=int((won_a & ~won_b).sum()))


@pytest.mark.parametrize('key', [('great', True), ('great', False),
                                 ('master', True)])
def test_counts_recomputable_from_cells(grids, key):
    out = json.loads(grids[1][key].read_text())
    _m, cells = G.read_cells(grids[1][key].with_suffix('.npz'))
    roster = out['roster_entries']
    n = len(roster)
    cram = np.array(['cramorant' in e['sid'] for e in roster])
    mega = np.array([e['mega'] for e in roster])
    masks = {'all': np.ones((n, n, 9), bool),
             'excl_cramorant': np.repeat(
                 ~(cram[:, None] | cram[None, :])[..., None], 9, axis=2),
             'mega_adopter': np.repeat(
                 np.repeat(mega[:, None, None], n, 1), 9, 2),
             'vs_mega': np.repeat(
                 np.repeat(mega[None, :, None], n, 0), 9, 2)}
    nontrivial = 0
    for b, a in G.VIEWS:
        for m, mask in masks.items():
            got = out['views'][f'{b}_vs_{a}'][m]
            want = _recount(cells, roster, b, a, mask)
            assert {k: got[k] for k in want} == want, (b, a, m)
            nontrivial += want['changed']
        for ex in out['examples'][f'{b}_vs_{a}']['worst']:
            ix = {c: i for i, c in enumerate(G.CONFIGS)}
            i, j, k = ex['i'], ex['j'], ex['k']
            assert ex['delta'] == (int(cells['score'][ix[b], i, j, k, 0])
                                   - int(cells['score'][ix[a], i, j, k, 0]))
            assert ex['delta'] < 0 and not (cram[i] or cram[j])
    assert nontrivial > 0
    for b, a in G.VIEWS:
        _check_extras(out, cells, roster, b, a, masks, cram)
    for ci, c in enumerate(G.CONFIGS):
        cnt = out['counters'][c]
        assert cnt['battles'] == n * n * 9
        assert cnt['u1_throws'] == [int(cells['u1'][ci, ..., s].astype(int)
                                        .sum()) for s in (0, 1)]
        assert cnt['u1_battles'] == [int((cells['u1'][ci, ..., s] > 0).sum())
                                     for s in (0, 1)]
        assert cnt['fainted_holding'] == [
            int(((cells['hold'][ci] >> s) & 1).sum()) for s in (0, 1)]
    if key[0] == 'great':
        assert out['counters']['SP']['u1_throws'][0] > 0
        assert out['counters']['SP']['u1_battles'][0] > 0
        assert out['n_cramorant'] == 1
        assert out['views']['SS_vs_PP']['all']['trans']['W->T'] >= 1
    else:
        assert out['n_mega'] == 3


def _check_extras(out, cells, roster, b, a, masks, cram):
    """The fields _recount does not cover, recomputed by plain loops."""
    ix = {c: i for i, c in enumerate(G.CONFIGS)}
    name = f'{b}_vs_{a}'
    sa = cells['score'][ix[a], ..., 0].astype(int)
    sb = cells['score'][ix[b], ..., 0].astype(int)
    wa, wb = cells['winner'][ix[a]], cells['winner'][ix[b]]
    o = 'WLT'
    n = len(roster)
    for m, mask in masks.items():
        got = out['views'][name][m]
        d = [int(sb[c] - sa[c]) for c in zip(*np.nonzero(mask))
             if sb[c] != sa[c]]
        assert got['mean_change'] == pytest.approx(
            sum(d) / len(d) if d else 0.0)
        assert got['median_change'] == pytest.approx(
            float(np.median(d)) if d else 0.0)
        trans = {}
        for c in zip(*np.nonzero(mask)):
            if wa[c] != wb[c]:
                t = f'{o[wa[c]]}->{o[wb[c]]}'
                trans[t] = trans.get(t, 0) + 1
        assert {t: v for t, v in got['trans'].items() if v} == trans
        assert got['winner_changed'] == sum(trans.values())
        assert got['wins_lost'] == (trans.get('W->L', 0)
                                    + trans.get('W->T', 0))
    # by_opp_shields: grouped by the OPPONENT's (side 1's) shields.
    for s1 in range(3):
        d = [int(sb[i, j, k] - sa[i, j, k]) for i in range(n)
             for j in range(n) for k in range(9)
             if G.SCENARIOS[k][1] == s1 and sb[i, j, k] != sa[i, j, k]]
        got = out['by_opp_shields'][name][str(s1)]
        assert got['changed'] == len(d)
        assert got['median_change'] == pytest.approx(
            float(np.median(d)) if d else 0.0)
    # examples: the N_EXAMPLES largest |delta| of each sign, Cramorant
    # cells out, ties in (i, j, k) order.
    cells_d = [(int(sb[i, j, k] - sa[i, j, k]), (i, j, k))
               for i in range(n) for j in range(n) for k in range(9)
               if not (cram[i] or cram[j])]
    for kind, sign in (('worst', -1), ('best', 1)):
        want = sorted((c for c in cells_d if c[0] * sign > 0),
                      key=lambda c: (-abs(c[0]), c[1]))[:G.N_EXAMPLES]
        got = [(e['delta'], (e['i'], e['j'], e['k']))
               for e in out['examples'][name][kind]]
        assert got == want, (name, kind)


def test_by_opp_shields_differs_from_focal_grouping(grids):
    """Non-trivial: in this pool grouping by the focal's shields gives
    other numbers, so the opponent-shields check above can fail."""
    out = json.loads(grids[1][('great', True)].read_text())
    _m, cells = G.read_cells(grids[1][('great', True)].with_suffix('.npz'))
    ix = {c: i for i, c in enumerate(G.CONFIGS)}
    d = (cells['score'][ix['SP'], ..., 0].astype(int)
         - cells['score'][ix['PP'], ..., 0].astype(int))
    focal = [int((d[..., [k for k in range(9) if G.SCENARIOS[k][0] == s]]
                  != 0).sum()) for s in range(3)]
    got = [out['by_opp_shields']['SP_vs_PP'][str(s)]['changed']
           for s in range(3)]
    assert sum(got) > 0 and got != focal
    assert out['examples']['SP_vs_PP']['best']


def test_stamps_carried_and_refused(grids):
    import sweep_cache
    js = grids[1][('great', True)]
    meta, cells = G.load_grid(js)
    assert meta['engine'] == sweep_cache.engine_hash()
    assert meta['gamemaster'] == sweep_cache.gamemaster_hash()
    assert meta['rankings_date'] and meta['roster']
    assert meta['cells_file'] == js.with_suffix('.npz').name
    with pytest.raises(G.GridStampError, match='engine'):
        G.load_grid(js, engine='000000000000')
    with pytest.raises(G.GridStampError, match='gamemaster'):
        G.load_grid(js, gamemaster='000000000000')


def test_changed_cells_file_refused(tmp_path):
    js = G.run_grid('great', True, only=GL_POOL[:2], workers=0,
                    out_dir=tmp_path)
    npz = js.with_suffix('.npz')
    meta, cells = G.read_cells(npz)
    cells['score'][0, 0, 0, 0, 0] += 1
    G.write_cells(npz, meta, cells)
    with pytest.raises(G.GridStampError, match='changed'):
        G.load_grid(js)


def test_unfinished_cells_file_refused(tmp_path):
    """A summary over a cells file with an unfinished row is refused even
    when the sha256 matches (pre-fix without the check: loaded)."""
    js = G.run_grid('great', True, only=GL_POOL[:2], workers=0,
                    out_dir=tmp_path)
    npz = js.with_suffix('.npz')
    meta, cells = G.read_cells(npz)
    cells['done'][2, 1] = False
    G.write_cells(npz, meta, cells)
    out = json.loads(js.read_text())
    out['cells_sha256'] = hashlib.sha256(npz.read_bytes()).hexdigest()
    js.write_text(json.dumps(out))
    with pytest.raises(G.GridStampError, match='unfinished'):
        G.load_grid(js)


def test_resume_refuses_stale_stamps(tmp_path):
    js = G.run_grid('great', True, only=GL_POOL[:2], workers=0,
                    out_dir=tmp_path)
    npz = js.with_suffix('.npz')
    meta, cells = G.read_cells(npz)
    G.write_cells(npz, dict(meta, engine='000000000000'), cells)
    with pytest.raises(G.GridStampError, match='engine'):
        G.run_grid('great', True, only=GL_POOL[:2], workers=0,
                   out_dir=tmp_path)
    G.write_cells(npz, dict(meta, gamemaster='000000000000'), cells)
    with pytest.raises(G.GridStampError, match='gamemaster'):
        G.run_grid('great', True, only=GL_POOL[:2], workers=0,
                   out_dir=tmp_path)
    # A different roster is a different grid, never merged into this one.
    G.write_cells(npz, meta, cells)
    with pytest.raises(G.GridStampError, match='roster'):
        G.run_grid('great', True, only=GL_POOL[:3], workers=0,
                   out_dir=tmp_path)
    G.run_grid('great', True, only=GL_POOL[:3], workers=0, out_dir=tmp_path,
               restart=True)
    assert G.load_grid(js)[1]['done'].shape == (4, 3)


def test_resume_finishes_only_missing_rows(grids, tmp_path, monkeypatch):
    src = grids[1][('great', True)]
    meta, full = G.read_cells(src.with_suffix('.npz'))
    part = {k: v.copy() for k, v in full.items()}
    cleared = [(1, 0), (3, 2), (0, 4)]
    for ci, i in cleared:
        part['done'][ci, i] = False
        for k in ('score', 'winner', 'u1', 'hold'):
            part[k][ci, i] = 0
    G.write_cells(tmp_path / 'great_on.npz', meta, part)
    ran = []
    real = G._row
    monkeypatch.setattr(G, '_row', lambda t: ran.append(t) or real(t))
    js = G.run_grid('great', True, only=GL_POOL, workers=0, out_dir=tmp_path)
    assert sorted(ran) == sorted(cleared)
    _m, cells = G.read_cells(js.with_suffix('.npz'))
    for k in full:
        assert np.array_equal(cells[k], full[k]), k
    a, b = json.loads(src.read_text()), json.loads(js.read_text())
    assert a['views'] == b['views'] and a['counters'] == b['counters']


def test_worker_pool_equals_inline(grids, tmp_path):
    js = G.run_grid('great', True, only=GL_POOL, workers=2, out_dir=tmp_path)
    _m, pooled = G.read_cells(js.with_suffix('.npz'))
    _m, inline = G.read_cells(grids[1][('great', True)].with_suffix('.npz'))
    for k in inline:
        assert np.array_equal(pooled[k], inline[k]), k


@pytest.mark.local_artifacts
def test_production_mega_ml_adopters_lose_no_wins():
    """Design doc direction (p3c megaml_check, bait on: wins +52 / -0):
    adopting the strat against PvPoke play loses (almost) no wins in Mega
    ML. A band, not ==."""
    js = REPO_ROOT / 'userdata' / 'strat_grid' / 'master_on.json'
    if not js.exists():
        pytest.skip('no production Mega ML grid')
    try:
        meta, _cells = G.load_grid(js)
    except G.GridStampError as e:
        pytest.skip(f'production grid is stale: {e}')
    for m in ('all', 'mega_adopter'):
        v = meta['views']['SP_vs_PP'][m]
        assert v['wins_gained'] > 0, m
        assert v['wins_lost'] <= max(2, 0.05 * v['wins_gained']), (m, v)
