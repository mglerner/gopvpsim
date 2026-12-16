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
    monkeypatch.setattr(S, 'DEFAULT_PVPOKE_ROOT', tmp_path / 'nope')
    with pytest.raises(X.SandboxBuildError, match='no PvPoke checkout'):
        X.preflight()
    monkeypatch.setattr(X.shutil, 'which', lambda name: None)
    with pytest.raises(X.SandboxBuildError, match='node'):
        X.preflight()


def test_cli_flag_refuses_before_any_sim(monkeypatch, tmp_path, capsys):
    """--sandbox-links without a usable ../pvpoke stops at argument time,
    not after the bake; and it needs both tiers."""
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
