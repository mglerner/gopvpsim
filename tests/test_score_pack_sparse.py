"""Sparse page encoding of the PvPoke-tier grids (PLAN2 4.3 P4, O2).

On a page that bakes both policy tiers, each PvPoke-tier grid of
``SCORES_GZ`` / ``ENERGY_GZ`` ships as a delta over its dense strat twin
(``score_pack.pack_sparse_u16``: ``{"base", "idx", "val"}``) when that is
shorter than the dense string; ``deep_dive.SPARSE_PVPOKE_TIER`` is the one
switch. The page JS expands the deltas before ``_scoresReady`` /
``_energyReady`` resolve, and every offline reader decodes through
``score_pack.unpack_key``.

Pinned here:

1. the Python round trip (clamp edges, first / last cell, no or all
   differences, an @51 alias) and the refusals;
2. the JS loop the page emits decodes what Python decodes, incl. index
   gaps above 65535 (the uint32's high half) and the source key order;
3. on two real both-tier renders (SPARSE on vs off from one state): every
   key decodes equal to the dense page and to the state's own grids, the
   page carries sparse entries (pre-fix: 0) and is shorter, and DATA is
   unchanged;
4. a single-tier page is byte-identical with the switch on or off;
5. every page-tensor reader (cramorant_certify.load_page and so
   probe_page_cells, the owned bundle, generate_article, compare_loadouts,
   the strategy article) reads identical tensors from both renders.
"""
import ast
import copy
import json
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import load_deep_dive, load_script

dd = load_deep_dive()                       # puts scripts/ on sys.path
from deep_dive_lib import score_pack as SP   # noqa: E402
from deep_dive_rendering import drop_unmarked_strat_modes  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / 'scripts'


def _dense(values):
    return SP.unpack_u16(SP.pack_u16(values))


# ---------------------------------------------------------------------------
# 1. Python round trip
# ---------------------------------------------------------------------------

def _cases():
    rng = np.random.default_rng(20261216)
    base = rng.integers(0, 1001, 5000)
    some = base.copy()
    hit = rng.random(base.size) < 0.07
    some[hit] = rng.integers(0, 1001, int(hit.sum()))
    some[0] = base[0] + 1                     # the first cell (gap 0 from 0)
    some[-1] = 70000                          # the last cell, clamped high
    yield 'some cells', some, base
    yield 'no cell', base.copy(), base
    yield 'every cell', base + 1, base
    # clamp edges on both sides: -1 and 0, 65536 and 65535, 3.9 and 3
    # clamp to the same value, so they are no difference
    yield 'clamp-equal', [-1, 65536, 3.9, 7], [0, 65535, 3, 8]
    yield 'lists', [1, 2, 3], [1, 5, 3]


@pytest.mark.parametrize('name,values,base', list(_cases()))
def test_sparse_round_trip(name, values, base):
    packed = {'b': SP.pack_u16(base),
              'v': SP.pack_sparse_u16(values, base, 'b')}
    got = SP.unpack_key(packed, 'v')
    assert np.array_equal(got, _dense(values)), name
    assert np.array_equal(SP.unpack_key(packed, 'b'), _dense(base))
    n = int((_dense(values) != _dense(base)).sum())
    assert SP.unpack_u16(packed['v']['val']).size == n
    if name == 'clamp-equal':
        assert n == 1                      # only 7 vs 8


def test_sparse_refusals():
    base, other = [1, 2, 3], [1, 9, 3]
    packed = {'b': SP.pack_u16(base),
              's': SP.pack_sparse_u16(other, base, 'b')}
    packed['t'] = SP.pack_sparse_u16(base, other, 's')   # a sparse base
    with pytest.raises(ValueError, match='not dense'):
        SP.unpack_key(packed, 't')
    with pytest.raises(ValueError, match='cells'):
        SP.pack_sparse_u16([1, 2], [1, 2, 3], 'b')
    bad = dict(packed['s'], val=SP.pack_u16([5, 6]))
    with pytest.raises(ValueError, match='indices'):
        SP.unpack_key({'b': packed['b'], 'x': bad}, 'x')


def test_packer_pairs_twins_and_keeps_the_shorter():
    rng = np.random.default_rng(3)
    strat = rng.integers(0, 1001, 4000)
    pv = strat.copy()
    pv[::97] += 1
    far = strat + 1                         # every cell differs
    arrays = {'0_pvpoke': pv, '0_pvpoke@51': pv,           # an @51 alias
              '0_pvpoke:pogodives': strat, '0_pvpoke:pogodives@51': strat,
              '0_rank1': far, '0_rank1:pogodives': strat,
              '1_pvpoke': pv}                               # no twin
    packed = {k: SP.pack_u16(v) for k, v in arrays.items()}
    dense = dict(packed)
    assert dd._sparse_pvpoke_tier(packed, arrays) is True
    assert list(packed) == list(dense)
    assert packed['0_pvpoke']['base'] == '0_pvpoke:pogodives'
    assert packed['0_pvpoke@51']['base'] == '0_pvpoke:pogodives@51'
    # strat grids, a twin-less grid and a grid shorter dense stay dense
    for k in ('0_pvpoke:pogodives', '0_pvpoke:pogodives@51', '1_pvpoke',
              '0_rank1', '0_rank1:pogodives'):
        assert packed[k] == dense[k], k
    for k in arrays:
        assert np.array_equal(SP.unpack_key(packed, k), _dense(arrays[k])), k
    # a single-tier object: nothing to pair, nothing changes
    single = {k: v for k, v in arrays.items() if 'pogodives' not in k}
    sp = {k: SP.pack_u16(v) for k, v in single.items()}
    before = dict(sp)
    assert dd._sparse_pvpoke_tier(sp, single) is False and sp == before


# ---------------------------------------------------------------------------
# 2. JS == Python on a synthetic object (node)
# ---------------------------------------------------------------------------

def _node(program):
    res = subprocess.run(['node', '-e', program], capture_output=True,
                         text=True)
    assert res.returncode == 0, res.stderr
    return res.stdout


def _js_decode(packed_by_var, decoder, loops):
    """Run ``decoder`` + ``loops`` (page JS) in node over ``packed_by_var``
    ({'SCORES_GZ': {...}, ...}); returns the decoded {'SCORES': ..., ...}
    with each object's key order."""
    head = ''.join(f'var {v} = {json.dumps(p)};\n'
                   for v, p in packed_by_var.items())
    targets = [v[:-len('_GZ')] for v in packed_by_var]
    readies = {'SCORES': '_scoresReady', 'ENERGY': '_energyReady'}
    waits = ' '.join(f'await {readies[t]};' for t in targets)
    out = _node(head + decoder + loops
                + '(async function(){ ' + waits
                + ' console.log(JSON.stringify({'
                + ', '.join(f'{t}: {{keys: Object.keys({t}), grids: {t}}}'
                            for t in targets)
                + '})); })();\n')
    return json.loads(out)


@pytest.mark.node
def test_js_sparse_loop_matches_python_beyond_65535():
    """Cells more than 65535 apart need the uint32 gap's high half; a key
    order with sparse keys between dense ones must survive."""
    n = 200_000
    base = (np.arange(n) % 1000).astype(np.int64)
    pv = base.copy()
    at = [0, 5, 70_000, 140_001, n - 1]       # gaps 0, 5, 69995, 70001, ...
    pv[at] = 1001
    packed = {'0_pvpoke': SP.pack_sparse_u16(pv, base, '0_pvpoke:pogodives'),
              '0_pvpoke:pogodives': SP.pack_u16(base),
              '0_rank1': SP.pack_u16(pv)}
    js = _js_decode(
        {'SCORES_GZ': packed},
        SP.decoder_js('_unpackU16'),
        SP.decode_map_js('SCORES_GZ', 'SCORES', '_scoresReady', '_unpackU16',
                         sparse=True))['SCORES']
    assert js['keys'] == list(packed)
    py = SP.decode_grids(packed)
    for k in packed:
        assert js['grids'][k] == py[k].tolist(), k
    assert [js['grids']['0_pvpoke'][i] for i in at] == [1001] * len(at)


def test_dense_js_is_the_pre_p4_js():
    """sparse=False emits the loop every page carried before P4, and the
    decoder is unchanged (sha256 prefixes of the templates at 2f936d5),
    so a single-tier page's JS cannot move."""
    import hashlib

    def sha(text):
        return hashlib.sha256(text.encode()).hexdigest()[:16]
    assert sha(SP._DECODE_MAP_JS) == '448411958a68bad2'
    assert sha(SP._DECODER_JS) == '16aa5dd3e6a1b45a'
    assert SP.decode_map_js('S', 'D', 'R', 'F') == (
        SP._DECODE_MAP_JS.replace('__SRC__', 'S').replace('__DST__', 'D')
        .replace('__READY__', 'R').replace('__FN__', 'F'))


def test_default_is_the_plan_recommendation():
    """O2 is open; the plan recommends sparse. Answering O2 "no" flips
    deep_dive.SPARSE_PVPOKE_TIER and this pin together."""
    assert dd.SPARSE_PVPOKE_TIER is True


# ---------------------------------------------------------------------------
# 3-5. Real renders
# ---------------------------------------------------------------------------

def _render_pair(state, tmp_path, monkeypatch):
    """(dense html, sparse html) of one state, rendered to the same path
    with SPARSE_PVPOKE_TIER off, then on."""
    st = copy.deepcopy(state)
    tmp_path.mkdir(parents=True, exist_ok=True)
    page = tmp_path / 'index.html'
    st['html_path'] = str(page)
    st['split_movesets'] = False
    st['card_path'] = None
    st.pop('replay_blob_path', None)        # no which-build pass: faster
    out = []
    for flag in (False, True):
        monkeypatch.setattr(dd, 'SPARSE_PVPOKE_TIER', flag)
        dd.render_dive_html(copy.deepcopy(st))
        out.append(page.read_text())
    return out


@pytest.fixture(scope='module')
def _mp():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


@pytest.fixture(scope='module')
def both_pages(both_tier_state, tmp_path_factory, _mp):
    d = tmp_path_factory.mktemp('p4_both')
    dense, sparse = _render_pair(both_tier_state, d / 'r', _mp)
    (d / 'dense.html').write_text(dense)
    (d / 'sparse.html').write_text(sparse)
    return d / 'dense.html', d / 'sparse.html', both_tier_state


@pytest.fixture(scope='module')
def axes_pages(both_tier_axes_state, tmp_path_factory, _mp):
    return _render_pair(both_tier_axes_state,
                        tmp_path_factory.mktemp('p4_axes'), _mp)


def _state_grids(state, var):
    """The state's own flat grids, keyed as the page keys them (a one-file
    page: moveset index = state index)."""
    plane = 'scores' if var == 'SCORES_GZ' else 'energy'
    out = {}
    for mi, md in enumerate(state['moveset_data']):
        for suf, p in (('', plane), ('@51', plane + '_l51')):
            for mode, arr in (md.get(p) or {}).items():
                out[f'{mi}_{mode}{suf}'] = np.asarray(arr)
    return out


def _check_pair(dense, sparse, state):
    n_sparse = {}
    for var in ('SCORES_GZ', 'ENERGY_GZ'):
        pd, ps = SP.page_var(dense, var), SP.page_var(sparse, var)
        assert pd and ps and list(pd) == list(ps), var
        assert all(isinstance(v, str) for v in pd.values())
        n_sparse[var] = sum(isinstance(v, dict) for v in ps.values())
        gd, gs = SP.decode_grids(pd), SP.decode_grids(ps)
        own = _state_grids(state, var)
        for k in pd:
            assert np.array_equal(gd[k], gs[k]), (var, k)
            assert np.array_equal(gs[k], _dense(own[k])), (var, k)
            if isinstance(ps[k], dict):         # a PvPoke key over its twin
                assert ':pogodives' not in k and isinstance(
                    ps[ps[k]['base']], str)
    # DATA is untouched
    assert SP.page_var(dense, 'DATA') == SP.page_var(sparse, 'DATA')
    return n_sparse


def test_both_tier_page_decodes_equal_and_ships_sparse(both_pages):
    dense_p, sparse_p, state = both_pages
    dense, sparse = dense_p.read_text(), sparse_p.read_text()
    n = _check_pair(dense, sparse, state)
    # pre-fix: every entry dense (0 sparse). MEASURED here: 6 of 6 PvPoke
    # score grids and 6 of 6 energy grids go sparse.
    assert n['SCORES_GZ'] >= 4 and n['ENERGY_GZ'] >= 4
    assert len(sparse) < len(dense)
    assert 'sparse.push(key)' in sparse and 'sparse.push(key)' not in dense


def test_every_tier_axis_decodes_equal(axes_pages, both_tier_axes_state):
    """Both opp-IV modes, the energy lead, an @51 alias, on one page."""
    dense, sparse = axes_pages
    keys = list(SP.page_var(sparse, 'SCORES_GZ'))
    assert any('@51' in k for k in keys) and any(':e1' in k for k in keys)
    assert any('rank1' in k for k in keys)
    n = _check_pair(dense, sparse, both_tier_axes_state)
    assert n['SCORES_GZ'] >= 1


def _page_js(html):
    decoder = re.search(r'async function _unpackU16\(b64\) \{.*?\n\}\n',
                        html, re.S)
    loops = re.findall(
        r'var (?:SCORES|ENERGY) = \{\};\nvar _\w+ = \(async function\(\) \{'
        r'.*?\n\}\)\(\);\n', html, re.S)
    assert decoder and len(loops) == 2
    return decoder.group(0), ''.join(loops)


@pytest.mark.node
def test_page_js_decodes_its_own_sparse_grids(both_pages):
    """The page's OWN emitted decoder and loops, over its OWN sparse
    SCORES_GZ / ENERGY_GZ, give what the Python decoder gives, in the
    page's key order."""
    _, sparse_p, _ = both_pages
    html = sparse_p.read_text()
    packed = {v: SP.page_var(html, v) for v in ('SCORES_GZ', 'ENERGY_GZ')}
    assert any(isinstance(e, dict) for e in packed['SCORES_GZ'].values())
    decoder, loops = _page_js(html)
    js = _js_decode(packed, decoder, loops)
    for var, p in packed.items():
        t = js[var[:-len('_GZ')]]
        assert t['keys'] == list(p)
        py = SP.decode_grids(p)
        for k in p:
            assert t['grids'][k] == py[k].tolist(), (var, k)


def test_single_tier_page_is_byte_identical(both_tier_state, tmp_path,
                                            monkeypatch):
    st = copy.deepcopy(both_tier_state)
    st.pop('strat_seats', None)
    assert drop_unmarked_strat_modes(st)        # now one tier
    dense, sparse = _render_pair(st, tmp_path, monkeypatch)
    assert dense == sparse
    assert all(isinstance(v, str)
               for v in SP.page_var(sparse, 'SCORES_GZ').values())
    assert 'sparse.push(key)' not in sparse


# -- every page-tensor reader, on the sparse page ---------------------------

def test_certifier_and_probe_read_identical_tensors(both_pages):
    import cramorant_certify as C
    import probe_page_cells as P
    assert P.load_page is C.load_page           # the probe reads through it
    dense_p, sparse_p, _ = both_pages
    dd_, td = C.load_page(dense_p)
    ds, ts = C.load_page(sparse_p)
    assert dd_ == ds and list(td) == list(ts)
    for k in td:
        assert np.array_equal(td[k], ts[k]), k


def test_owned_bundle_reads_identical_cells(both_pages):
    ex = load_script('export_owned_breakdown_bundle')
    dense_p, sparse_p, _ = both_pages
    _, sgz_d = ex.parse_dive(str(dense_p))
    _, sgz_s = ex.parse_dive(str(sparse_p))
    assert any(isinstance(v, dict) for v in sgz_s.values())
    for k in sgz_d:
        assert ex.decode(sgz_d, k) == ex.decode(sgz_s, k), k
    assert ex._lost_cells(str(dense_p)) == ex._lost_cells(str(sparse_p))


def test_article_and_loadout_readers_read_identical_grids(both_pages):
    ga = load_script('generate_article')
    cl = load_script('compare_loadouts')
    st = load_script('render_pogodives_strategy_article')
    dense_p, sparse_p, _ = both_pages
    sgz_d = SP.page_var(dense_p.read_text(), 'SCORES_GZ')
    sgz_s = SP.page_var(sparse_p.read_text(), 'SCORES_GZ')
    assert isinstance(sgz_s['0_pvpoke'], dict)  # the key all three read
    for k in sgz_d:
        want = SP.unpack_u16(sgz_d[k]).tolist()
        assert ga._decompress_scores(sgz_s, k) == want, k
        assert cl._decompress_scores(sgz_s, k) == want, k
        assert list(st._unpack(sgz_s, k)) == want, k
    a, b = (ga._load_one_dive_file(p) for p in (dense_p, sparse_p))
    assert a == b and a['variants']


# -- no reader decodes a page grid on its own ------------------------------

_READERS = ('cramorant_certify.py', 'export_owned_breakdown_bundle.py',
            'generate_article.py', 'compare_loadouts.py',
            'render_pogodives_strategy_article.py', 'probe_page_cells.py')


def _gzip_decompress_calls(path):
    n = 0
    for node in ast.walk(ast.parse(path.read_text())):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'decompress'):
            n += 1
    return n


def test_page_readers_decode_only_through_score_pack():
    """No reader calls ``*.decompress(...)`` itself (pre-fix: five did);
    each names the shared decoder. Positive control: the scanner finds the
    calls score_pack itself makes."""
    assert _gzip_decompress_calls(SCRIPTS / 'deep_dive_lib'
                                  / 'score_pack.py') >= 2
    for name in _READERS:
        assert _gzip_decompress_calls(SCRIPTS / name) == 0, name
    for name in _READERS[:-1]:                  # the probe goes via load_page
        src = (SCRIPTS / name).read_text()
        assert re.search(r'score_pack\.(unpack_key|decode_grids)\(', src), name
