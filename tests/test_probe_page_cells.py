"""probe_page_cells.py re-sims both policy tiers of a page (PLAN2 A7).

The first test for this tool. On a page that bakes both tiers it re-sims
the PvPoke half (``pvpoke_dp`` on both seats, focal bait axis) and the
strat half (``pogodives_dp`` on both seats, ``sweep.tier_policies``) and
reports every probed cell whose live score differs from the baked one.

Pre-fix (the commit before A7) the probe hard-coded a 4096-spread x 9
shape, read every opponent from ``oppLinks`` and re-simmed the PvPoke keys
only: on this 48-spread fixture page it raised on the reshape, on a page
with a link-less opponent it raised TypeError, and on any page an edited
strat cell went unseen (0 mismatches).
"""
import copy
import json
import re

import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()                       # puts scripts/ on sys.path
import probe_page_cells as P                # noqa: E402
from deep_dive_lib import score_pack as SP   # noqa: E402


def _render(state, tmp_path):
    st = copy.deepcopy(state)
    tmp_path.mkdir(parents=True, exist_ok=True)
    st['html_path'] = str(tmp_path / 'index.html')
    st['split_movesets'] = False
    st['card_path'] = None
    st.pop('replay_blob_path', None)        # no which-build pass: faster
    dd.render_dive_html(st)
    return tmp_path / 'index.html'


@pytest.fixture(scope='module')
def both_page(both_tier_state, tmp_path_factory):
    return _render(both_tier_state, tmp_path_factory.mktemp('a7_probe'))


def _edit_cell(page, out, key, iv, si, oi):
    """Copy ``page`` to ``out`` with one SCORES_GZ cell of ``key`` moved by
    one point; returns (old, new)."""
    html = page.read_text()
    m = re.search(r'(var SCORES_GZ = )(\{.*?\})(;\n)', html)
    sgz = json.loads(m.group(2))
    data, grids = P.load_page(page)
    g = grids[key].copy()
    c = (iv * data['nScenarios'] + si) * data['nOpponents'] + oi
    old = int(g[c])
    g[c] = old + 1 if old < 1000 else old - 1
    grids[key] = g
    # Re-pack every key in the form the page shipped it: a PvPoke-tier grid
    # may be a sparse delta over its strat twin (PLAN2 P4), so an edit to a
    # strat grid must not leak into the PvPoke grid that reads through it.
    sgz = {k: (SP.pack_sparse_u16(grids[k], grids[v['base']], v['base'])
               if isinstance(v, dict) else SP.pack_u16(grids[k]))
           for k, v in sgz.items()}
    out.write_text(html[:m.start(2)] + json.dumps(sgz) + html[m.end(2):])
    return old, int(g[c])


def test_both_tier_page_is_exact_on_both_tiers(both_page, capsys):
    data, t = P.load_page(both_page)
    assert '0_pvpoke:pogodives' in t and '0_pvpoke:nobait:pogodives' in t
    # the page ships its PvPoke-tier grids sparse (PLAN2 P4): the probe
    # reads them through the shared decoder
    sgz = SP.page_var(both_page.read_text(), 'SCORES_GZ')
    assert isinstance(sgz['0_pvpoke:nobait'], dict)
    assert P.probe(str(both_page)) == {}
    out = capsys.readouterr().out
    n_opp = data['nOpponents']
    # 3 spreads x 2 bait x 9 scenarios x 2 tiers per opponent
    total = 3 * 2 * 9 * 2 * n_opp
    assert f'{total}/{total} cells integer-exact ({total // 2} on the strat' \
        in out


def test_an_edited_strat_cell_is_reported(both_page, tmp_path):
    data, _ = P.load_page(both_page)
    iv = data['pvpokeRefIvIdx']                 # always probed
    edited = tmp_path / 'index.html'
    old, new = _edit_cell(both_page, edited, '0_pvpoke:pogodives', iv, 4, 0)
    bad = P.probe(str(edited))                  # pre-fix: {} (unseen)
    opp = data['opponents'][0]
    assert list(bad) == [opp]
    # the reference and rank-1 spreads coincide on this page (index 3), so
    # the probe visits the cell twice: every report is that one cell
    assert set(bad[opp]) == {(iv, '1v1', 'bait:pogodives', new, old)}


def test_a_page_without_the_both_seat_marker_skips_the_strat(both_page,
                                                             tmp_path):
    """An older page's strat grids are focal-only (no DATA.stratSeats):
    re-simming them on both seats would report every differing cell."""
    page = tmp_path / 'index.html'
    page.write_text(both_page.read_text().replace('"stratSeats": "both", ',
                                                  '', 1))
    data, _ = P.load_page(page)
    assert 'stratSeats' not in data and data['tierDiff']
    _edit_cell(page, page, '0_pvpoke:pogodives', data['pvpokeRefIvIdx'], 4, 0)
    assert P.probe(str(page)) == {}


def test_a_link_less_opponent_is_probed(both_page, tmp_path):
    """A one-charged-move opponent has no oppLinks entry (None); the probe
    takes it from DATA.oppSpecs (cramorant_certify.page_opponent_spec).
    Pre-fix it read ``link['moves']`` and raised TypeError on every GL page
    with such an opponent (MEASURED on the shipped Cramorant and Malamar GL
    pages). Here opponent 1's link is blanked on the fixture page."""
    html = both_page.read_text()
    m = re.search(r'(var DATA = )(\{.*?\})(;\nvar SCORES_GZ)', html)
    d = json.loads(m.group(2))
    d['oppLinks'][1] = None
    page = tmp_path / 'index.html'
    page.write_text(html[:m.start(2)] + json.dumps(d) + html[m.end(2):])
    data, _ = P.load_page(page)
    assert data['oppLinks'][1] is None
    old, new = _edit_cell(page, page, '0_pvpoke:nobait:pogodives',
                          data['pvpokeRefIvIdx'], 0, 1)
    assert set(P.probe(str(page))[data['opponents'][1]]) == {
        (data['pvpokeRefIvIdx'], '0v0', 'nobait:pogodives', new, old)}


def test_an_edited_pvpoke_cell_is_still_reported(both_page, tmp_path):
    """Positive control for the kept PvPoke half."""
    data, _ = P.load_page(both_page)
    iv = data['rank1RefIvIdx']
    edited = tmp_path / 'index.html'
    old, new = _edit_cell(both_page, edited, '0_pvpoke:nobait', iv, 8, 1)
    bad = P.probe(str(edited))
    opp = data['opponents'][1]
    assert list(bad) == [opp]
    assert set(bad[opp]) == {(iv, '2v2', 'nobait', new, old)}
