"""The Cramorant certifier's simulation path against literal battles.

``cramorant_certify.py --simulate-us [--with-ss]`` fills a stamped
artifact per page (``simulate_page``: one pool task per (opp-IV mode x
bait) unit and opponent, both level caps per task, resumable), and
``certify_page`` reads it beside the page tensors. The search may
restructure all of that (share battles between configs, reuse the cap-50
focal, change the artifact layout), so these tests go through the public
functions only -- ``simulate_page``, ``read_artifact`` /
``write_artifact``, ``certify_page`` -- with the page reader
``load_page`` replaced by an in-memory page (no page format is written
here) and hold every stored number to independently computed values:

- every artifact cell, configs US (``strat_u1_dp`` vs ``pogodives_dp``)
  and SS (``pogodives_dp`` on both seats), at both opponent-IV modes, both
  bait modes and both caps, == one fresh ``simulate()`` per cell, focal
  and opponent built from the league rules (Great League: the cap-51
  focal is the cap-50 one; Ultra League: Cramorant reaches L51);
- a resumed artifact (some units undone) == the one-shot artifact;
- ``certify_page``'s per-cell numbers == a recount from the literal
  values (pure Python, no numpy).

Pools are in-process (``_Serial``); every artifact lives under tmp_path.
"""
import sys
from pathlib import Path

import numpy as np
import pytest

from tests import strat_literal as L

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))

import cramorant_certify as CC  # noqa: E402

STRIDE = 1365                   # IVs 0/0/0, 5/5/5, 10/10/10, 15/15/15
IDX = list(range(0, 4096, STRIDE))
FOCAL = ('PECK', ['DIVE', 'FLY'])
CONFIGS = ('US', 'SS')
# league -> [(opponent, explicit moves or None)]: an opponent whose U1
# fires, the Cramorant mirror (the sheet is off) and a shadow opponent.
PAGES = {
    'great': [('Feraligatr', None), ('Cramorant', None),
              ('Quagsire (Shadow)', None)],
    'ultra': [('Swampert', ('MUD_SHOT', ['HYDRO_CANNON', 'EARTHQUAKE'])),
              ('Lapras', None)],
}


class _Serial:
    """In-process stand-in for a Pool (imap_unordered only)."""

    def imap_unordered(self, fn, items):
        return map(fn, items)


def _iv(i):
    return (i // 256, i // 16 % 16, i % 16)


def _data(league):
    specs = []
    for name, moves in PAGES[league]:
        sp, shadow = L.split_name(name)
        fast, charged = moves or L.get_default_moveset(sp, league,
                                                       shadow=shadow)
        by = {}
        for mode in CC.OPP_IV_MODES:
            pk, _f, _c = L.opponent(name, league, mode, moves=(fast, charged))
            by[mode] = {'ivs': [pk.atk_iv, pk.def_iv, pk.sta_iv]}
        specs.append({'species': sp, 'shadow': shadow, 'fast': fast,
                      'charged': list(charged), 'byOppIv': by})
    idx = np.arange(4096)
    return {'species': 'Cramorant', 'league': league,
            'focalLink': {'id': 'cramorant'},
            'movesets': [{'label': 'PECK / DIVE, FLY', 'fast': FOCAL[0],
                          'charged': FOCAL[1]}],
            'opponents': [n for n, _m in PAGES[league]],
            'oppLinks': [None] * len(specs), 'oppSpecs': specs,
            'ivA': (idx // 256).tolist(), 'ivD': (idx // 16 % 16).tolist(),
            'ivS': (idx % 16).tolist(), 'spRanks': (idx + 1).tolist(),
            'stratSeats': 'both'}


def _literal(league):
    """{(config, slice index, j, si, oi): score} for every artifact cell,
    plus the page's PP / SS values at the stride sample."""
    data = _data(league)
    out = {}
    for s, (mode, bait, _bs, cap, _cs) in enumerate(CC.SLICES):
        is_bait = bait == 'bait'
        pols = {'US': L.u1_policies(is_bait),
                'SS': L.policies('pogodives', is_bait),
                'PP': L.policies('pvpoke', is_bait)}
        for oi, spec in enumerate(data['oppSpecs']):
            ivs = tuple(spec['byOppIv'][mode]['ivs'])
            opk, _f, _c = L.opponent(data['opponents'][oi], league, mode,
                                     ivs=ivs,
                                     moves=(spec['fast'], spec['charged']))
            omoves = (spec['fast'], spec['charged'])
            for j, i in enumerate(IDX):
                iv = _iv(i)
                lv = L._ref_level('Cramorant', league, *iv, float(cap))
                focal = L.make_pokemon('Cramorant', iv, lv)
                for si, scen in enumerate(L.ALL9):
                    for c, pol in pols.items():
                        r, _p0, _p1 = L.battle(focal, FOCAL, opk, omoves,
                                               scen, pol, league)
                        out[(c, s, j, si, oi)] = r.pvpoke_score(0)
    return data, out


@pytest.fixture(scope='module')
def literal():
    return {lg: _literal(lg) for lg in PAGES}


def _page(monkeypatch, data, tensors=None):
    monkeypatch.setattr(CC, 'load_page',
                        lambda path: (data, tensors if tensors is not None
                                      else {}))
    return 'in-memory-page.html'


def _simulate(monkeypatch, tmp_path, data):
    page = _page(monkeypatch, data)
    adir = tmp_path / 'art'
    CC.simulate_page(page, data['league'], adir, STRIDE, CONFIGS, _Serial())
    meta, arrays, done = CC.read_artifact(
        CC.artifact_path(adir, data['league'], data))
    return adir, meta, arrays, done


@pytest.mark.parametrize('league', sorted(PAGES))
def test_artifact_cells_equal_literal_battles(league, literal, tmp_path,
                                              monkeypatch):
    data, want = literal[league]
    _adir, meta, arrays, done = _simulate(monkeypatch, tmp_path, data)
    assert done.all() and meta['stride'] == STRIDE
    assert set(arrays) >= set(CONFIGS)
    n_opp = len(data['opponents'])
    bad = []
    for c in CONFIGS:
        for s in range(len(CC.SLICES)):
            for j in range(len(IDX)):
                for si in range(9):
                    for oi in range(n_opp):
                        got = int(arrays[c][s, j, si, oi])
                        if got != want[(c, s, j, si, oi)]:
                            bad.append((c, CC.SLICES[s], _iv(IDX[j]),
                                        CC.SCENARIOS[si], oi, got,
                                        want[(c, s, j, si, oi)]))
    assert not bad, (len(bad), bad[:5])
    # Non-trivial: the sheet changes some cells (US != SS) off the mirror,
    # and never in the mirror column (the engine turns the sheet off
    # against a Cramorant).
    keys = [k for k in want if k[0] == 'US']
    mirror = data['opponents'].index('Cramorant') if 'Cramorant' in \
        data['opponents'] else None
    diff = [k for k in keys if want[k] != want[('SS', *k[1:])]]
    assert len(diff) >= 1
    assert mirror is None or not [k for k in diff if k[4] == mirror]
    if league == 'ultra':
        # Cap 51 is its own battle on Ultra League.
        caps = {(k[1], k[2], k[3], k[4]): want[k] for k in keys}
        n51 = sum(caps[(s, j, si, oi)] != caps[(s + 1, j, si, oi)]
                  for (s, j, si, oi) in caps
                  if CC.SLICES[s][3] == '50')
        assert n51 >= 1


def test_resumed_artifact_equals_one_shot(literal, tmp_path, monkeypatch):
    """An interrupted run (every other unit undone, its cells garbage)
    resumes to exactly the one-shot artifact: same stamps, every cell."""
    data, _want = literal['great']
    adir, meta, arrays, done = _simulate(monkeypatch, tmp_path, data)
    path = CC.artifact_path(adir, 'great', data)
    pdone = done.copy()
    for ui in range(pdone.shape[0]):
        for oi in range(pdone.shape[1]):
            pdone[ui, oi] = not (ui + oi) % 2
    assert 0 < (~pdone).sum() < pdone.size
    part = {c: a.copy() for c, a in arrays.items()}
    for c in part:
        for s, sl in enumerate(CC.SLICES):
            ui = CC.UNITS.index(sl[:3])
            for oi in range(pdone.shape[1]):
                if not pdone[ui, oi]:
                    part[c][s, :, :, oi] = 65535
    CC.write_artifact(path, meta, part, pdone)
    CC.simulate_page(_page(monkeypatch, data), 'great', adir, STRIDE,
                     CONFIGS, _Serial())
    meta2, arrays2, done2 = CC.read_artifact(path)
    assert done2.all() and meta2 == meta
    assert set(arrays2) == set(arrays)
    for c in arrays:
        assert (arrays2[c] == arrays[c]).all(), c
        assert (arrays2[c] != 65535).all(), c


def _recount(us, ss, si, cols=None):
    """cell_stats by hand: ss over us at scenario si, all sampled IVs."""
    a, b = [], []
    for j in range(len(us)):
        for oi in range(len(us[j][si])):
            if cols is None or oi in cols:
                a.append(us[j][si][oi])
                b.append(ss[j][si][oi])
    gained = sum(x < 500 <= y for x, y in zip(a, b))
    lost = sum(y < 500 <= x for x, y in zip(a, b))
    return {'net': gained - lost, 'gained': gained, 'lost': lost,
            'mean': sum(y - x for x, y in zip(a, b)) / len(a),
            'changed': sum(x != y for x, y in zip(a, b)), 'cells': len(a)}


def test_certify_page_numbers_equal_a_literal_recount(literal, tmp_path,
                                                      monkeypatch):
    """certify_page on a both-seat page whose PP / SS tensors hold the
    literal values at the stride sample: every cell's bar numbers, toggle
    numbers and identity count == a pure-Python recount of the literal
    values."""
    data, want = literal['great']
    adir, _meta, _arrays, _done = _simulate(monkeypatch, tmp_path, data)
    n_opp = len(data['opponents'])
    tensors = {}
    for s, (mode, _b, bsuf, _cap, csuf) in enumerate(CC.SLICES):
        for c, key in (('PP', f'0_{mode}{bsuf}{csuf}'),
                       ('SS', f'0_{mode}{bsuf}:pogodives{csuf}')):
            t = np.zeros((4096, 9, n_opp), dtype='<u2')
            for j, i in enumerate(IDX):
                for si in range(9):
                    for oi in range(n_opp):
                        t[i, si, oi] = want[(c, s, j, si, oi)]
            tensors[key] = t.reshape(-1)
    page = _page(monkeypatch, data, tensors)
    cells, info = CC.certify_page(page, 'great', CC.exempt_scenarios(), adir)
    assert info['ss_source'] == 'page' and info['stride'] == STRIDE
    assert len(cells) == len(CC.SLICES) * 9
    mirror = [data['opponents'].index('Cramorant')]
    exempt = CC.exempt_scenarios()

    def grid(c, s):
        return [[[want[(c, s, j, si, oi)] for oi in range(n_opp)]
                 for si in range(9)] for j in range(len(IDX))]

    n_changed = 0
    for cell in cells:
        s = [k for k, sl in enumerate(CC.SLICES)
             if (sl[0], sl[1], sl[3]) == (cell['opp_ivs'], cell['bait'],
                                          cell['cap'])][0]
        si = CC.SCENARIOS.index(cell['scenario'])
        us, ss, pp = grid('US', s), grid('SS', s), grid('PP', s)
        r = _recount(us, ss, si)
        for k in ('net', 'gained', 'lost', 'changed', 'cells'):
            assert cell[k] == r[k], (cell['scenario'], k)
        assert cell['mean'] == pytest.approx(r['mean'], abs=1e-9)
        t = _recount(pp, ss, si)
        assert cell['toggle_net'] == t['net']
        assert cell['toggle_mean'] == pytest.approx(t['mean'], abs=1e-9)
        cols = None if cell['scenario'] in exempt else mirror
        assert cell['identity_diff'] == _recount(us, ss, si, cols)['changed']
        assert cell['bar_ok'] == (r['net'] >= 0 and r['mean'] >= 0)
        n_changed += cell['changed']
    assert n_changed >= 1
