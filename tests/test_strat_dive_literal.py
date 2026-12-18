"""A real two-tier dive's baked numbers against literal battles.

The shared session fixtures ``both_tier_state`` (Malamar GL, ``--policy
both --analysis-tier pogodives``, the mirror population baked) and
``both_tier_axes_state`` (Malamar GL on every tier-pair axis: both
opponent-IV modes, energy leads 0/1/2, an @51 grid) are what
``deep_dive.main`` would render. Their grids come out of
``deep_dive._page_calls`` / ``_mode_sweeps`` / ``iv_sweep_batch`` (the
quads, the tier probe, sparse PvPoke-tier storage, signature dedup) and
the mirror population out of ``mirror_population.bake``'s strat-only
batch. Here every grid key of every moveset, at a sample of spreads, and
every population column are recomputed from one fresh ``simulate()`` per
cell (tests/strat_literal.py), with the opponents' IVs re-derived from
the league rules, never read from the sweep.

Grid layout is the page contract (``tier_diff``, ``sandbox_cells``):
``grid[iv * n_scen * n_opp + si * n_opp + oi]``.
"""
import pytest

from tests import strat_literal as L


def _moves(label):
    """(fast, [charged]) of a moveset label 'FAST / C1, C2'."""
    fast, rest = label.split(' / ')
    return fast, rest.split(', ')


def _sample(md, n_cells, keys, k=5, k_diff=2):
    """Spread indices to check: evenly spaced, plus the first spreads where
    a strat key differs from its PvPoke twin (so copied and re-simmed
    cells are both checked)."""
    n_iv = len(md['meta'])
    out = list(range(0, n_iv, max(1, n_iv // k)))[:k]
    for pk, sk in keys:
        a, b = md['scores'][pk], md['scores'][sk]
        diff = [i for i in range(n_iv)
                if a[i * n_cells:(i + 1) * n_cells]
                != b[i * n_cells:(i + 1) * n_cells]]
        out += diff[:k_diff]
    return sorted(set(out))


def _tier_keys(md):
    return [(k.replace(':pogodives', ''), k) for k in md['scores']
            if k.endswith(':pogodives')
            and k.replace(':pogodives', '') in md['scores']]


def _check_grids(state, suffix='', k=5, k_diff=2):
    """Every key of every moveset's grids (``scores{suffix}`` /
    ``energy{suffix}``, meta ``meta{suffix}``) at the sampled spreads ==
    literal battles. Returns (cells checked, cells where tiers differ)."""
    league = state['league']
    shadow = bool(state.get('shadow'))
    scen = state['shield_scenarios']
    names = state['opponent_names']
    n_opp = len(names)
    n_cells = len(scen) * n_opp
    opps = {}
    n_checked = n_diff = 0
    for md in state['moveset_data']:
        if 'scores' + suffix not in md:
            continue
        fmoves = _moves(md['label'])
        meta = md['meta' + suffix]
        grids, energy = md['scores' + suffix], md['energy' + suffix]
        keys = _tier_keys(md)
        assert keys, md['label']
        for iv in _sample(md, n_cells, keys, k, k_diff):
            a, d, s, lv, _cp, atk, dfn, hp = meta[iv][:8]
            focal = L.make_pokemon(state['species'], (a, d, s), lv, shadow)
            # The stats the grid was simmed with are the stats of these IVs.
            assert (focal.atk, focal.def_, focal.hp) == (atk, dfn, hp)
            for mode, grid in grids.items():
                base = L.parse(mode)[0]
                for oi, name in enumerate(names):
                    if (oi, base) not in opps:
                        opps[(oi, base)] = L.opponent(
                            name, league, base,
                            moves=state['opp_movesets'][oi])
                    opk, of, oc = opps[(oi, base)]
                    for si, sc in enumerate(scen):
                        at = iv * n_cells + si * n_opp + oi
                        want = L.cell(focal, fmoves, opk, (of, oc), sc, mode,
                                      league)
                        assert (grid[at], energy[mode][at]) == (
                            want['score'], want['energy']), (
                                md['label'], mode + suffix, (a, d, s),
                                sc, name)
                        n_checked += 1
            for pk, sk in keys:
                lo = iv * n_cells
                n_diff += sum(x != y for x, y in zip(
                    grids[pk][lo:lo + n_cells], grids[sk][lo:lo + n_cells]))
    return n_checked, n_diff


def test_both_tier_dive_grids_equal_literal_battles(both_tier_state):
    """Every moveset (3), every key (PvPoke and strat, bait and no-bait)."""
    n, n_diff = _check_grids(both_tier_state)
    assert n >= 3 * 4 * 5 * 54
    assert n_diff >= 5          # the tiers differ at the checked spreads


def test_axes_dive_grids_equal_literal_battles(both_tier_axes_state):
    """Both opponent-IV modes, energy leads 1 and 2, both tiers, both bait
    modes, and the @51 grids (Malamar GL does not move at L51, so its @51
    grids must equal battles at the L50 levels)."""
    st = both_tier_axes_state
    keys = {k for md in st['moveset_data'] for k in md['scores']}
    for part in ('rank1', ':e1', ':e2', ':nobait', ':pogodives'):
        assert any(part in k for k in keys), part
    n, n_diff = _check_grids(st, k=2, k_diff=1)
    assert n >= 24 * 2 * 45 and n_diff >= 5
    assert any('scores_l51' in md for md in st['moveset_data'])
    n51, _d = _check_grids(st, '_l51', k=1, k_diff=1)
    assert n51 >= 24 * 1 * 45


def test_mirror_population_scores_equal_literal_battles(both_tier_state):
    """``state['mirror_population']``: each arm's [iv, scenario, member]
    scores at sampled spreads == literal battles of the arm's moveset
    against each member (its own IVs, level and moveset) under the
    population's bait modes, which are on the analysis (strat) tier."""
    st = both_tier_state
    mp = st['mirror_population']
    assert mp is not None
    assert set(mp['bait_modes']) == {'bait', 'nobait'}
    assert all(L.parse(m)[3] == 'pogodives' for m in mp['bait_modes'].values())
    members = mp['members']
    for m in members:
        sp, _sh = L.split_name(m['species'])
        assert m['level'] == L._ref_level(sp, st['league'], *m['ivs'])
    shadow = bool(st.get('shadow'))
    n_checked = n_strat_moves = 0
    for mi, arm in enumerate(mp['arms']):
        if arm is None:
            continue
        md = st['moveset_data'][mi]
        fmoves = _moves(md['label'])
        n_iv = len(md['meta'])
        for iv in range(0, n_iv, max(1, n_iv // 4)):
            a, d, s, lv = md['meta'][iv][:4]
            focal = L.make_pokemon(st['species'], (a, d, s), lv, shadow)
            for c, m_idx in enumerate(arm['members']):
                m = members[m_idx]
                opk = L.make_pokemon(m['species'], tuple(m['ivs']),
                                     m['level'], bool(m['shadow']))
                omoves = (m['fast'], list(m['charged']))
                for tag, mode in mp['bait_modes'].items():
                    grid = arm['scores'][tag]
                    for si, sc in enumerate(st['shield_scenarios']):
                        want = L.cell(focal, fmoves, opk, omoves, sc, mode,
                                      st['league'])['score']
                        assert int(grid[iv, si, c]) == want, (
                            md['label'], tag, (a, d, s), m['ivs'], sc)
                        n_checked += 1
                    if tag == 'bait':
                        pv = [L.cell(focal, fmoves, opk, omoves, sc,
                                     'pvpoke', st['league'])['score']
                              for sc in st['shield_scenarios']]
                        n_strat_moves += pv != [int(x)
                                                for x in grid[iv, :, c]]
    assert n_checked >= 3 * 4 * 21 * 18
    # Non-trivial: on this mirror the strat moves some columns.
    assert n_strat_moves >= 1


@pytest.mark.parametrize('fixture', ['both_tier_state', 'both_tier_axes_state'])
def test_strat_seats_marker(fixture, request):
    """The grids above are the both-seat strat tier (the marker the
    certifier and the blob guards read)."""
    assert request.getfixturevalue(fixture)['strat_seats'] == 'both'
