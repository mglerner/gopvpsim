"""The two-tier sweep paths against literal battles (tests/strat_literal.py).

A ``--policy both`` dive runs each PvPoke-tier mode beside its strat twin
(``:pogodives``, ``pogodives_dp`` on both seats) through
``iv_sweep_batch`` / ``background_sweeps``, which share every battle the
strat provably cannot change (the quad, ``sweep._quad_pair``, and the
tier probe ``battle._TIER_PROBE``) and re-sim the rest. The mirror
population runs a strat-only batch with explicit per-column opponent IVs.
The sweep cache stores both tiers' columns under one key scheme.

Every test here holds those paths to one fresh ``simulate()`` per cell
with the tier's policies on both seats, never to another sweep: the
existing quad tests (tests/test_sweep_tier_quad.py) compare the shared
path with UNSHARED sweeps, which run the same worker code. Every plane a
sweep returns is compared (score, energy, won, hp, max_hp, shields, the
canonical lists and the IV metadata), on both tiers and both bait modes,
and every configuration asserts that its tiers really differ somewhere,
so the copy-vs-re-sim split is exercised.

Configurations: form changers as focal (Aegislash, Morpeko, Minior) and
in the pool, a shadow focal on rank-1 opponent IVs with an energy lead,
an Ultra League best-buddy (L51) focal, the Cramorant mirror, and the
mirror-population batch. Nothing writes outside tmp_path.
"""
import multiprocessing

import pytest

from tests import strat_literal as L
from tests.conftest import load_deep_dive

load_deep_dive()                         # scripts/ on sys.path
import sweep_cache                       # noqa: E402
from deep_dive_lib import sweep as S     # noqa: E402

RESERVE = max(0, multiprocessing.cpu_count() - 4)


@pytest.fixture(autouse=True)
def _workers_read_the_pinned_cache(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


def modes(base='pvpoke', lead=0):
    """The dive's order (deep_dive._composite_modes): bait outer, tier
    inner, each PvPoke-tier mode before its strat twin."""
    e = f':e{lead}' if lead else ''
    return [f'{base}{e}', f'{base}{e}:pogodives',
            f'{base}:nobait{e}', f'{base}:nobait{e}:pogodives']


# name -> config. ``floor`` keeps each focal grid at 8-27 IVs.
CONFIGS = {
    'aegislash_focal': dict(
        species='Aegislash (Shield)', league='great', shadow=False,
        floor=(14, 14, 14),
        opponents=['Medicham', 'Morpeko (Full Belly)', 'Malamar']),
    'morpeko_focal': dict(
        species='Morpeko (Full Belly)', league='great', shadow=False,
        floor=(14, 14, 14),
        opponents=['Primeape', 'Medicham', 'Aegislash (Shield)']),
    'minior_focal': dict(
        species='Minior (Core)', league='great', shadow=False,
        floor=(14, 14, 14), opponents=['Gligar', 'Scizor', 'Cramorant']),
    'shadow_rank1_lead': dict(
        species='Malamar', league='great', shadow=True, floor=(13, 14, 14),
        opponents=['Corviknight (Shadow)', 'Quagsire (Shadow)', 'Medicham'],
        base='rank1',
        lead=1),
    'ultra_l51': dict(
        species='Cramorant', league='ultra', shadow=False,
        floor=(14, 14, 14), opponents=['Lapras', 'Jellicent'],
        max_level=51.0),
    'cramorant_mirror': dict(
        species='Cramorant', league='great', shadow=False, floor=(13, 14, 14),
        opponents=['Cramorant', 'Feraligatr', 'Medicham']),
}


def _calls(cfg, cache=False):
    sp = cfg['species']
    fast, charged = L.get_default_moveset(sp, cfg['league'],
                                          shadow=cfg['shadow'])
    opp_ms = []
    for o in cfg['opponents']:
        name, shadow = L.split_name(o)
        f, c = L.get_default_moveset(name, cfg['league'], shadow=shadow)
        opp_ms.append((f, list(c)))
    return [dict(species=sp, fast_id=fast, charged_ids=list(charged),
                 league=cfg['league'], shadow=cfg['shadow'],
                 opponents=list(cfg['opponents']), opp_movesets=opp_ms,
                 shield_scenarios=L.ALL9, opp_iv_mode=m,
                 iv_floor=cfg['floor'], reserve_cpus=RESERVE,
                 focal_max_level=cfg.get('max_level'),
                 opp_ivs=cfg.get('opp_ivs'),
                 capture_energy=True, capture_metrics=True,
                 use_sweep_cache=cache)
            for m in modes(cfg.get('base', 'pvpoke'), cfg.get('lead', 0))]


def _reference(kw):
    """{plane: {(iv index, si, oi): value}} and the IV table, for one
    iv_sweep keyword dict, from literal battles."""
    league = kw['league']
    base = L.parse(kw['opp_iv_mode'])[0]
    opps = []
    for oi, (name, ms) in enumerate(zip(kw['opponents'], kw['opp_movesets'])):
        ivs = kw['opp_ivs'][oi] if kw.get('opp_ivs') else None
        pk, f, c = L.opponent(name, league, base, ivs=ivs, moves=ms)
        opps.append((pk, (f, c)))
    table = L.focal_table(kw['species'], league, kw['shadow'],
                          kw['iv_floor'], kw.get('focal_max_level'))
    fmoves = (kw['fast_id'], kw['charged_ids'])
    ref = {p: {} for p in L.PLANES}
    for i, m in enumerate(table):
        focal = L.make_pokemon(kw['species'],
                               (m['atk_iv'], m['def_iv'], m['sta_iv']),
                               m['level'], kw['shadow'])
        for oi, (opk, omoves) in enumerate(opps):
            for si, scen in enumerate(L.ALL9):
                got = L.cell(focal, fmoves, opk, omoves, scen,
                             kw['opp_iv_mode'], league)
                for p in L.PLANES:
                    ref[p][(i, si, oi)] = got[p]
    return table, ref


def _assert_matches(ret, kw, label, full=True):
    """``ret`` (an iv_sweep return) equals the literal reference on every
    returned field. ``full=False`` (the mirror population's
    want_results=False sweeps, which keep only the canonical scores)
    checks the canonical score list only."""
    results, _n, scores, meta, energy = ret
    table, ref = _reference(kw)
    n_iv, n_opp = len(table), len(kw['opponents'])
    assert n_iv >= 4 and n_opp >= 2, label
    order = [(i, si, oi) for i in range(n_iv) for si in range(9)
             for oi in range(n_opp)]
    assert len(scores) == len(order), label
    bad = [k for k, s in zip(order, scores) if s != round(ref['score'][k])]
    assert not bad, (label, 'score', len(bad), bad[:5])
    if not full:
        return ref
    assert [tuple(m[:4]) for m in meta] == [
        (t['atk_iv'], t['def_iv'], t['sta_iv'], t['level']) for t in table]
    assert len(energy) == len(order), label
    bad = [k for k, e in zip(order, energy) if e != round(ref['energy'][k])]
    assert not bad, (label, 'energy', len(bad), bad[:5])
    idx = {(t['atk_iv'], t['def_iv'], t['sta_iv']): i
           for i, t in enumerate(table)}
    assert len(results) == n_iv, label
    cells = [(si, oi) for si in range(9) for oi in range(n_opp)]
    for r in results:
        i = idx[(r['atk_iv'], r['def_iv'], r['sta_iv'])]
        assert r['per_opp'] == {c: ref['score'][(i, *c)] for c in cells}, (
            label, 'score', r['atk_iv'], r['def_iv'], r['sta_iv'])
        assert r['per_opp_energy'] == {c: ref['energy'][(i, *c)]
                                       for c in cells}, (label, 'energy')
        for p in ('won', 'hp', 'max_hp', 'shields'):
            assert r['per_opp_' + p] == {c: ref[p][(i, *c)] for c in cells}, (
                label, p)
    return ref


def _tiers_differ(refs):
    """Cells where the strat tier differs from its PvPoke twin, both bait
    modes together ((0, 1) and (2, 3) in ``modes`` order)."""
    n = 0
    for a, b in ((0, 1), (2, 3)):
        n += sum(refs[a]['score'][k] != refs[b]['score'][k]
                 or refs[a]['energy'][k] != refs[b]['energy'][k]
                 for k in refs[a]['score'])
    return n


@pytest.mark.parametrize('name', sorted(CONFIGS))
def test_batch_equals_literal_battles(name):
    """``iv_sweep_batch`` over a dive's four modes (both tiers x both bait
    modes) == one literal battle per cell, every plane."""
    cfg = CONFIGS[name]
    calls = _calls(cfg)
    got = S.iv_sweep_batch(calls)
    refs = [_assert_matches(g, kw, (name, kw['opp_iv_mode']))
            for g, kw in zip(got, calls)]
    assert _tiers_differ(refs) >= 1, name
    # Not one-sided: the battles go both ways.
    won = list(refs[1]['won'].values())
    assert any(won) and not all(won), name


def test_background_path_equals_literal_battles():
    """``background_sweeps`` (the dive's other quad path, sweeps running
    beside a priority phase) == literal battles, on the Cramorant mirror
    (the sheet is off against a Cramorant; U1 is not)."""
    cfg = CONFIGS['cramorant_mirror']
    calls = _calls(cfg)
    r, outs = S.background_sweeps(calls, [lambda x: x] * len(calls),
                                  lambda: 'fn ran')
    assert r == 'fn ran'
    refs = [_assert_matches(g, kw, ('background', kw['opp_iv_mode']))
            for g, kw in zip(outs, calls)]
    assert _tiers_differ(refs) >= 1


def test_mirror_population_batch_equals_literal_battles():
    """The mirror population's sweeps (``mirror_population.bake``): the
    analysis tier only (strat, both bait modes, no PvPoke twin in the
    batch), one column per population member with explicit opponent IVs,
    ``want_results=False``. Malamar GL against four Malamar spreads."""
    ivs = [(0, 15, 9), (4, 15, 15), (15, 15, 15), (10, 12, 14)]
    fast, charged = L.get_default_moveset('Malamar', 'great')
    calls = [dict(species='Malamar', fast_id=fast, charged_ids=list(charged),
                  league='great', shadow=False,
                  opponents=['Malamar'] * len(ivs),
                  opp_movesets=[(fast, list(charged))] * len(ivs),
                  shield_scenarios=L.ALL9, opp_iv_mode=m,
                  opp_ivs=ivs, want_results=False, iv_floor=(12, 14, 14),
                  reserve_cpus=RESERVE)
             for m in ('pvpoke:pogodives', 'pvpoke:nobait:pogodives')]
    got = S.iv_sweep_batch(calls, take=lambda r: r)
    refs = [_assert_matches(g, kw, ('mirror pop', kw['opp_iv_mode']),
                            full=False)
            for g, kw in zip(got, calls)]
    # The members' IVs matter (a sweep that dropped opp_ivs would play
    # PvPoke-default Malamars): columns of different spreads differ.
    cols = {oi: [refs[0]['score'][k] for k in sorted(refs[0]['score'])
                 if k[2] == oi] for oi in range(len(ivs))}
    assert len({tuple(v) for v in cols.values()}) == len(ivs)
    # And the strat tier is not the PvPoke tier on this mirror.
    _t, pv = _reference(dict(calls[0], opp_iv_mode='pvpoke'))
    assert pv['score'] != refs[0]['score']


# ---------------------------------------------------------------------------
# The sweep cache on the strat tier (a tmp cache root, never the real one)
# ---------------------------------------------------------------------------

@pytest.fixture
def cache_dir(tmp_path, monkeypatch):
    d = tmp_path / 'sweep'
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', d)
    return d


def test_cache_cold_warm_and_partial_equal_literal_on_both_tiers(
        cache_dir, monkeypatch):
    """The benchmark bakes cache-on from empty: a cold batch, a warm batch
    (every column served: no sims), and a partial hit (an earlier, smaller
    pool cached some columns) all return the literal values, both tiers."""
    cfg = dict(CONFIGS['shadow_rank1_lead'])
    calls = _calls(cfg, cache=True)
    cold = S.iv_sweep_batch(calls)
    refs = [_assert_matches(g, kw, ('cold', kw['opp_iv_mode']))
            for g, kw in zip(cold, calls)]
    assert _tiers_differ(refs) >= 1
    warm = S.iv_sweep_batch(calls)
    assert [w[1] for w in warm] == [0] * len(calls)
    for g, kw in zip(warm, calls):
        _assert_matches(g, kw, ('warm', kw['opp_iv_mode']))
    other = cache_dir.parent / 'partial'
    monkeypatch.setattr(sweep_cache, 'CACHE_DIR', other)
    small = dict(cfg, opponents=cfg['opponents'][::2])
    S.iv_sweep_batch(_calls(small, cache=True))
    part = S.iv_sweep_batch(calls)
    assert all(p[1] > 0 for p in part)       # the middle column was missed
    for g, kw in zip(part, calls):
        _assert_matches(g, kw, ('partial', kw['opp_iv_mode']))


def test_warm_pvpoke_tier_never_serves_the_strat_tier(cache_dir):
    """PvPoke-tier columns warm, then the strat sweeps alone (no twin in
    their batch, the mirror-population shape): every strat column is
    simmed and equals literal strat battles, which differ from the cached
    PvPoke ones."""
    cfg = CONFIGS['shadow_rank1_lead']
    calls = _calls(cfg, cache=True)
    pv = S.iv_sweep_batch([calls[0], calls[2]])
    strat = S.iv_sweep_batch([calls[1], calls[3]])
    assert all(s[1] > 0 for s in strat)
    for g, kw in zip(strat, (calls[1], calls[3])):
        _assert_matches(g, kw, ('strat after pvpoke', kw['opp_iv_mode']))
    assert pv[0][2] != strat[0][2] or pv[1][2] != strat[1][2]


@pytest.mark.parametrize('species,opponents', [
    # Every IV moves to L51 and the tiers differ.
    ('Cramorant', ['Lapras', 'Jellicent']),
    # Some IVs move and some are CP-capped (tiers equal on this pool).
    ('Talonflame', ['Registeel', 'Swampert'])])
def test_l51_strat_columns_seeded_from_cached_l50_equal_literal(
        cache_dir, species, opponents):
    """The best-buddy pass on the strat tier: L51 sweeps whose columns are
    built from the cached L50 ones (``base_max_level``) == literal L51
    battles, both tiers, both bait modes."""
    from gopvpsim.pokemon import bestbuddy_caps
    base_cap, alt_cap = bestbuddy_caps('ultra')
    cfg = dict(species=species, league='ultra', shadow=False,
               floor=(14, 14, 14), opponents=opponents)
    l50 = _calls(cfg, cache=True)
    S.iv_sweep_batch(l50)
    l51 = [dict(kw, focal_max_level=alt_cap, base_max_level=base_cap)
           for kw in l50]
    t50 = L.focal_table(species, 'ultra', False, cfg['floor'])
    t51 = L.focal_table(species, 'ultra', False, cfg['floor'], alt_cap)
    moved = sum(a['level'] != b['level'] for a, b in zip(t50, t51))
    got = S.iv_sweep_batch(l51)
    assert sum(g[1] for g in got) > 0         # the moving IVs were simmed
    refs = [_assert_matches(g, kw, ('L51 seeded', kw['opp_iv_mode']))
            for g, kw in zip(got, l51)]
    if species == 'Cramorant':
        assert moved == len(t51) and _tiers_differ(refs) >= 1
    else:
        assert 0 < moved < len(t51)
