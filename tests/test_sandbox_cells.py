"""Bake-time sandbox scripts (PLAN2 4.2 / X2), pure Python: no node.

``deep_dive_lib.sandbox_cells.build`` re-sims the cells where the two
tiers differ at a page's named spreads, transcribes them and verifies the
URLs in one node batch. Here the node batch is replaced by fakes, so these
tests pin the selection, the grid cross-check, the loud failures and the
page payload; the real replay through PvPoke is in
tests/test_sandbox_cells_node.py (local_artifacts).

Pre-fix values (the commit before X2): ``deep_dive_lib.sandbox_cells`` and
``--sandbox-links`` did not exist; no state or page carried ``sandbox``.
"""
import copy
import json
import re
import sys

import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()                       # puts scripts/ on sys.path
import pvpoke_sandbox as S                  # noqa: E402
from deep_dive_lib import sandbox_cells as X  # noqa: E402
from deep_dive_lib import tier_diff as T      # noqa: E402


def _sp_ranks(state):
    return [dd.sp_rank_array(md['meta']) for md in state['moveset_data']]


@pytest.fixture
def all_verify(monkeypatch):
    """Every URL 'replays' (the node batch faked): what build keeps then
    depends only on the selection and the grid cross-check."""
    monkeypatch.setattr(S, 'verify_urls', lambda urls, **k: [{}] * len(urls))
    monkeypatch.setattr(S, 'replay_mismatches', lambda *a: [])


def test_default_dive_carries_no_sandbox(both_tier_state, tmp_path):
    """Off by default: a both-tier dive without --sandbox-links has no
    state['sandbox'] and its page no DATA.sandbox (positive control: the
    page does carry tierDiff)."""
    assert 'sandbox' not in both_tier_state
    st = copy.deepcopy(both_tier_state)
    st['html_path'] = str(tmp_path / 'page.html')
    st['split_movesets'] = False
    st['card_path'] = None
    st.pop('replay_blob_path', None)
    dd.render_dive_html(st)
    html = (tmp_path / 'page.html').read_text()
    data = json.loads(re.search(r'var DATA = (\{.*?\});\n', html).group(1))
    assert 'tierDiff' in data and 'sandbox' not in data


def test_named_spreads_priority_and_bound(both_tier_state):
    st = both_tier_state
    named = X.named_spreads(st, 0, _sp_ranks(st)[0])
    assert 2 <= len(named) <= X.MAX_NAMED_SPREADS
    assert len(set(named)) == len(named)
    sp = _sp_ranks(st)[0]
    assert any(sp[i] == 1 for i in named[:2])     # SP rank 1 comes early
    td = T.state_tier_diff(st)
    e = td[dd.score_key(0, 'pvpoke')]
    for tier in ('pvpoke', T.STRAT_TIER):
        assert e['rank1'][tier] in named


def test_build_links_every_differing_named_cell(both_tier_state, all_verify):
    """With every replay accepted, each differing named cell gets a script
    or a structural code, our re-sims reproduce the grid (no 'g'), and
    nothing else is touched."""
    st = copy.deepcopy(both_tier_state)
    sb = X.build(st, _sp_ranks(st), commit='test')
    scores, energy = T.state_grids(st)
    n_cells = len(st['shield_scenarios']) * len(st['opponent_names'])
    expect = 0
    for pk, sk in T.tier_pairs(scores):
        mi = int(sk.split('_', 1)[0])
        for iv in sb['ivsByMoveset'][mi]:
            cells = X._differing(scores[pk], scores[sk], energy.get(pk),
                                 energy.get(sk), iv, n_cells)
            got = (set(sb['acts'].get(sk, {}).get(str(iv), {}))
                   | set(sb['none'].get(sk, {}).get(str(iv), {})))
            assert got == {str(c) for c in cells}
            expect += len(cells)
    codes = [c for k in sb['none'].values() for v in k.values()
             for c in v.values()]
    assert 'g' not in codes and set(codes) <= X.STRUCTURAL_CODES
    n_links = sum(len(v) for k in sb['acts'].values() for v in k.values())
    assert n_links >= 20 and expect >= n_links
    assert all(re.fullmatch(r'0|\d+\.\d{6}(-\d+\.\d{6})*', a)
               for k in sb['acts'].values() for v in k.values()
               for a in v.values())


def test_a_cell_off_its_grid_value_is_refused_g(both_tier_state, all_verify):
    """A strat grid cell our re-sim does not reproduce (a stale blob) gets
    code 'g', not a script."""
    st = copy.deepcopy(both_tier_state)
    sb = X.build(copy.deepcopy(st), _sp_ranks(st), commit='test')
    sk, by_iv = next(iter(sb['acts'].items()))
    iv, cells = next(iter(by_iv.items()))
    cell = int(next(iter(cells)))
    mi, mode, _l51 = X._split_key(sk)
    n_cells = len(st['shield_scenarios']) * len(st['opponent_names'])
    grid = st['moveset_data'][mi]['scores'][mode]
    grid[int(iv) * n_cells + cell] += 1
    sb2 = X.build(st, _sp_ranks(st), commit='test')
    assert sb2['none'][sk][iv][str(cell)] == 'g'
    assert str(cell) not in sb2['acts'].get(sk, {}).get(iv, {})


def test_no_verified_link_fails_the_bake(both_tier_state, monkeypatch):
    """A page with cells to link and every replay rejected must not ship
    silently: build raises."""
    monkeypatch.setattr(S, 'verify_urls',
                        lambda urls, **k: [{'error': 'x'}] * len(urls))
    st = copy.deepcopy(both_tier_state)
    with pytest.raises(X.SandboxBuildError, match='no link verified'):
        X.build(st, _sp_ranks(st), commit='test')


def test_preflight_fails_loudly(monkeypatch, tmp_path):
    # node is checked first: fake it present for the checkout half, so the
    # test means the same with or without node on PATH (pre-fix this test
    # failed on a node-less machine with the node message).
    monkeypatch.setattr(X.shutil, 'which', lambda name: '/fake/node')
    monkeypatch.setattr(S, 'DEFAULT_PVPOKE_ROOT', tmp_path / 'nope')
    with pytest.raises(X.SandboxBuildError, match='no PvPoke checkout'):
        X.preflight()
    monkeypatch.setattr(X.shutil, 'which', lambda name: None)
    with pytest.raises(X.SandboxBuildError, match='node'):
        X.preflight()


def test_cli_flag_refuses_before_any_sim(monkeypatch, tmp_path, capsys):
    """--sandbox-links without a usable ../pvpoke stops at argument time,
    not after the bake; and it needs both tiers. node is faked present so
    the checkout message is the one reached on any machine."""
    monkeypatch.setattr(X.shutil, 'which', lambda name: '/fake/node')
    monkeypatch.setattr(S, 'DEFAULT_PVPOKE_ROOT', tmp_path / 'nope')
    base = ['deep_dive.py', 'Marill', '--league', 'great', '--no-cache',
            '--no-sweep-cache', '--no-replay-dump', '--log-file', '/dev/null',
            '--sandbox-links']
    for extra, msg in ((['--policy', 'both'], 'no PvPoke checkout'),
                       (['--policy', 'pvpoke'], 'pass --policy both')):
        monkeypatch.setattr(sys, 'argv', base + extra)
        with pytest.raises(SystemExit):
            dd.main()
        assert msg in capsys.readouterr().err


def test_page_payload_renumbers_to_the_page():
    sb = {'v': 1, 'pvpoke': 'abc', 'ivs': [1, 2, 5],
          'ivsByMoveset': {0: [1, 2], 2: [5, 1]},
          'acts': {'0_pvpoke:pogodives': {'1': {'3': '0'}},
                   '2_rank1:nobait:pogodives@51': {'5': {'0': '4.100000'}}},
          'none': {'2_pvpoke:pogodives': {'1': {'7': 'c'}}}}
    page = X.page_payload(sb, [2])
    assert page == {'v': 1, 'pvpoke': 'abc', 'ivs': [1, 5],
                    'acts': {'0_rank1:nobait:pogodives@51':
                             {'5': {'0': '4.100000'}}},
                    'none': {'0_pvpoke:pogodives': {'1': {'7': 'c'}}}}
    assert X.page_payload(sb, [0, 1, 2])['acts'] == sb['acts']
    assert X.page_payload(None, [0]) is None


def test_page_embeds_only_its_own_keys(both_tier_state, tmp_path,
                                       all_verify):
    """DATA.sandbox on a rendered page: the state's payload, keys the page
    embeds only (a stray @51 key is dropped)."""
    st = copy.deepcopy(both_tier_state)
    sb = X.build(copy.deepcopy(st), _sp_ranks(st), commit='test')
    sb['acts']['0_pvpoke:pogodives@51'] = {'0': {'0': '0'}}
    st['sandbox'] = sb
    st['html_path'] = str(tmp_path / 'page.html')
    st['split_movesets'] = False
    st['card_path'] = None
    st.pop('replay_blob_path', None)
    dd.render_dive_html(st)
    html = (tmp_path / 'page.html').read_text()
    data = json.loads(re.search(r'var DATA = (\{.*?\});\n', html).group(1))
    want = X.page_payload(sb, list(range(len(st['moveset_data']))))
    del want['acts']['0_pvpoke:pogodives@51']
    assert data['sandbox'] == want and data['sandbox']['acts']


# --- Review fixes (X2 follow-up): pins for paths no test above reaches.
# Each records the behaviour that survived a mutant of sandbox_cells.py.


def _links(sb, key=None):
    return sum(len(v) for k, by in sb['acts'].items()
               if key is None or k == key for v in by.values())


def _codes(sb):
    return [c for k in sb['none'].values() for v in k.values()
            for c in v.values()]


def _assert_complete(st, sb):
    """Each differing named cell (score OR energy differs; an oracle
    written here, not X._differing) has a script or a code, no other cell
    has one, and no re-sim missed its grid cell ('g')."""
    scores, energy = T.state_grids(st)
    n_cells = len(st['shield_scenarios']) * len(st['opponent_names'])
    for pk, sk in T.tier_pairs(scores):
        mi = int(sk.split('_', 1)[0])
        pv, sv = scores[pk], scores[sk]
        pe, se = energy.get(pk), energy.get(sk)
        for iv in sb['ivsByMoveset'][mi]:
            want = {str(c) for c in range(n_cells)
                    if pv[iv * n_cells + c] != sv[iv * n_cells + c]
                    or (pe is not None
                        and pe[iv * n_cells + c] != se[iv * n_cells + c])}
            got = (set(sb['acts'].get(sk, {}).get(str(iv), {}))
                   | set(sb['none'].get(sk, {}).get(str(iv), {})))
            assert got == want, (sk, iv)
    assert 'g' not in _codes(sb)


def test_differing_counts_an_energy_only_difference():
    """Equal score, different leftover energy is a differing cell (pre-fix
    mutant 'scores only' survived every test)."""
    pv, st = [500, 500, 600], [500, 500, 400]
    pe, se = [10, 10, 0], [10, 30, 0]
    assert X._differing(pv, st, pe, se, 0, 3) == [1, 2]
    assert X._differing(pv, st, None, None, 0, 3) == [2]


def test_axes_state_every_differing_cell_on_every_axis(
        both_tier_axes_state, all_verify, monkeypatch):
    """On a state with both opp-IV modes, energy lead and an @51 grid:
    every key of every axis is complete and re-sims to its grid (pre-fix
    mutants that survived: @51 copies dropped -> @51 keys empty; opponent
    IVs always PvPoke's -> 'g' on rank1 keys), and an energy-lead link's
    URL carries the starting-energy segment (mutant: segment dropped ->
    0 such URLs)."""
    seen = []
    monkeypatch.setattr(S, 'verify_urls',
                        lambda urls, **k: seen.extend(urls) or
                        [{}] * len(urls))
    st = copy.deepcopy(both_tier_axes_state)
    sb = X.build(st, _sp_ranks(st), commit='test')
    _assert_complete(st, sb)
    keys = [k for k in sb['acts'] if _links(sb, k)]
    for part in ('rank1', ':e1', ':e2', '@51', 'nobait'):
        assert sum(part in k for k in keys) >= 2, part
    assert _links(sb) >= 200
    lead = [int(m.group(1)) for u in seen
            for m in [re.search(r'/9999-9999/(\d+)-0/', u)] if m]
    assert len(lead) >= 20 and min(lead) > 0
    assert len(lead) < len(seen)          # plain keys carry no segment


def test_l51_cells_resim_on_the_l51_stats(both_tier_axes_state, all_verify):
    """An @51 cell is re-simmed on ``meta_l51``. Malamar GL spreads do not
    move at L51, so make one named spread "move": its @51 meta row and
    @51 grid rows become another (unnamed) spread's. Correct code
    reproduces those grids; the pre-fix-surviving mutant (L50 meta on @51
    keys) gets 'g'."""
    st = copy.deepcopy(both_tier_axes_state)
    sp = _sp_ranks(st)
    mi = 1
    named = X.named_spreads(st, mi, sp[mi])
    md = st['moveset_data'][mi]
    iv = named[0]
    n_cells = len(st['shield_scenarios']) * len(st['opponent_names'])
    avg = {i: sum(md['scores']['pvpoke'][i * n_cells:(i + 1) * n_cells])
           for i in range(len(md['meta']))}
    iv2 = min((i for i in avg if i not in named), key=avg.get)
    assert md['meta'][iv2][4:8] != md['meta'][iv][4:8]
    # A no-op best-buddy dive aliases the @51 grids and meta to the L50
    # ones (deep_dive.py); un-alias before changing the @51 side only.
    for name in ('meta_l51', 'scores_l51', 'energy_l51'):
        md[name] = copy.deepcopy(md[name])
    assert md['meta_l51'] is not md['meta']
    md['meta_l51'][iv] = list(md['meta_l51'][iv2])
    for grids in (md['scores_l51'], md['energy_l51']):
        for g in grids.values():
            g[iv * n_cells:(iv + 1) * n_cells] = \
                g[iv2 * n_cells:(iv2 + 1) * n_cells]
    sb = X.build(st, sp, commit='test')
    assert iv in sb['ivsByMoveset'][mi] and iv2 not in sb['ivsByMoveset'][mi]
    _assert_complete(st, sb)
    l51 = [k for k in sb['acts'] if k.startswith(f'{mi}_')
           and k.endswith('@51') and str(iv) in sb['acts'][k]]
    assert len(l51) >= 2


@pytest.mark.parametrize('grid', ['pvpoke score', 'strat energy',
                                  'pvpoke energy'])
def test_each_grid_is_cross_checked(both_tier_state, all_verify, grid):
    """Not only the strat score: a PvPoke-score or either energy grid cell
    our re-sims do not reproduce gets 'g' (pre-fix mutants without those
    checks survived)."""
    st = copy.deepcopy(both_tier_state)
    sb = X.build(copy.deepcopy(st), _sp_ranks(st), commit='test')
    sk, by_iv = next(iter(sb['acts'].items()))
    iv, cells = next(iter(by_iv.items()))
    cell = int(next(iter(cells)))
    mi, mode, _l51 = X._split_key(sk)
    pmode = mode.replace(f':{T.STRAT_TIER}', '')
    md = st['moveset_data'][mi]
    n_cells = len(st['shield_scenarios']) * len(st['opponent_names'])
    at = int(iv) * n_cells + cell
    g, other = {'pvpoke score': (md['scores'][pmode], md['scores'][mode]),
                'strat energy': (md['energy'][mode], md['energy'][pmode]),
                'pvpoke energy': (md['energy'][pmode],
                                  md['energy'][mode])}[grid]
    g[at] += 1 if g[at] + 1 != other[at] else 2   # the cell still differs
    sb2 = X.build(st, _sp_ranks(st), commit='test')
    assert sb2['none'][sk][iv][str(cell)] == 'g'


def test_named_spreads_take_sp_rank1_and_honour_the_bound(
        both_tier_axes_state, monkeypatch):
    """Stat-product rank 1 is named second (after the PvPoke default, when
    that is in the grid) even when no other rule names it; the list stops
    at MAX_NAMED_SPREADS (pre-fix mutants dropping either survived)."""
    st = both_tier_axes_state
    mi = 1
    n = len(st['moveset_data'][mi]['meta'])
    plain = X.named_spreads(st, mi, [2] * n)
    k = next(i for i in range(n) if i not in plain)
    sp = [2] * n
    sp[k] = 1
    full = X.named_spreads(st, mi, sp)
    assert k in full[:2] and len(full) >= 3
    monkeypatch.setattr(X, 'MAX_NAMED_SPREADS', 2)
    assert X.named_spreads(st, mi, sp) == full[:2]


def test_size_cap_drops_from_the_end(both_tier_axes_state, all_verify,
                                     monkeypatch):
    """Over PAGE_CAP_BYTES a moveset keeps a prefix of its priority list
    and fits (pre-fix: no test reached _cap_moveset; a mutant that never
    drops survived)."""
    st = copy.deepcopy(both_tier_axes_state)
    full = X.build(copy.deepcopy(st), _sp_ranks(st), commit='test')
    mi = 1
    size = X._moveset_bytes(full, mi)
    monkeypatch.setattr(X, 'PAGE_CAP_BYTES', size - 1)
    sb = X.build(st, _sp_ranks(st), commit='test')
    kept, was = sb['ivsByMoveset'][mi], full['ivsByMoveset'][mi]
    assert 1 <= len(kept) < len(was) and was[:len(kept)] == kept
    assert X._moveset_bytes(sb, mi) <= size - 1
    assert sb['ivs'] == sorted({i for v in sb['ivsByMoveset'].values()
                                for i in v})
    assert sb['ivsByMoveset'][0] == full['ivsByMoveset'][0]


def test_a_cap_that_drops_every_spread_fails_the_bake(
        both_tier_axes_state, all_verify, monkeypatch):
    """Pre-fix: a cap below one spread's scripts left a page with 0 links
    and no error."""
    monkeypatch.setattr(X, 'PAGE_CAP_BYTES', 10)
    st = copy.deepcopy(both_tier_axes_state)
    with pytest.raises(X.SandboxBuildError, match='no link verified'):
        X.build(st, _sp_ranks(st), commit='test')


def test_one_page_without_links_fails_the_bake(both_tier_state, monkeypatch):
    """The guard is per moveset (one split page each): every replay of
    moveset 1 rejected, moveset 0's accepted -> raise naming moveset 1.
    Pre-fix the check was dive-wide and this shipped 0 links on page 1
    with an INFO line."""
    first = {}

    def fmoves(url):
        parts = url.split('/')
        return parts[parts.index('sandbox') + 5]

    def verify(urls, **k):
        first.setdefault('m', fmoves(urls[0]))
        return [{'bad': fmoves(u) != first['m']} for u in urls]

    monkeypatch.setattr(S, 'verify_urls', verify)
    monkeypatch.setattr(S, 'replay_mismatches',
                        lambda rep, *a: ['x'] if rep['bad'] else [])
    st = copy.deepcopy(both_tier_state)
    with pytest.raises(X.SandboxBuildError, match='moveset 1 has'):
        X.build(st, _sp_ranks(st), commit='test')
