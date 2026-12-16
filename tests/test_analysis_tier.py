"""The dive's analysis tier (``deep_dive.py --analysis-tier``, PLAN2 A2).

The analysis (moveset screen, the Phase-2 sweep whose ``results`` feed the
auto thresholds and the slayer floor) runs on one policy tier, recorded in
the blob as ``state['analysis_mode']``. ``--analysis-tier pvpoke`` (the
default) is output-neutral: the render fixture's page is byte-identical
to the page before the flag existed (MEASURED when the flag landed; the
pins here are the contracts that make it so).

Pairing (``deep_dive._page_calls``): every Phase-2 sweep is one ordered
call list, per moveset in ``_composite_modes`` order, so the base mode's
strat twins form a quad with its PvPoke twins whichever tier the analysis
is on. FAILING-FIRST: with the strat analysis call run first (the old
"Phase 2, then the re-sweeps" order) no quad forms for the base mode and
the strat bait sweep sims every cell.
"""
import functools
import multiprocessing
import sys
import types

import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()                # puts scripts/ on sys.path
from deep_dive_lib import sweep as S     # noqa: E402
import deep_dive_rendering as R          # noqa: E402

from gopvpsim.battle import (BattlePokemon, pogodives_dp,   # noqa: E402
                             pvpoke_dp, simulate)
from gopvpsim.data import get_default_moveset              # noqa: E402
from gopvpsim.moves import get_moves                       # noqa: E402
from gopvpsim.pokemon import LEAGUE_CAPS, Pokemon, get_species   # noqa: E402

LEAGUE = 'great'
NINE = [(a, b) for a in range(3) for b in range(3)]
RESERVE = max(0, multiprocessing.cpu_count() - 4)
STRAT = 'pvpoke:pogodives'
# The page modes of a `--bait both --policy both` dive, _composite_modes
# order (PvPoke tier before its strat twin).
MODES = ['pvpoke', 'pvpoke:pogodives', 'pvpoke:nobait',
         'pvpoke:nobait:pogodives']


@pytest.fixture(autouse=True)
def _workers_read_the_pinned_cache(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


def _msets(opps):
    out = []
    for o in opps:
        shadow = o.endswith(' (Shadow)')
        f, c = get_default_moveset(o.replace(' (Shadow)', ''), LEAGUE,
                                   shadow=shadow)
        out.append((f, list(c)))
    return out


# ---------------------------------------------------------------------------
# The helper and the CLI
# ---------------------------------------------------------------------------

def test_analysis_mode_helper_reads_the_field_or_falls_back():
    assert R.analysis_mode({'analysis_mode': STRAT,
                            'opp_iv_modes': MODES}) == STRAT
    # A blob baked before the field analysed opp_iv_modes[0].
    assert R.analysis_mode({'opp_iv_modes': ['rank1', STRAT]}) == 'rank1'


# Every dd.main() run below keeps off the real caches, replay dir and log
# even if the refusal or the screen tripwire regresses (a review found the
# refusal test, mutated, ran a whole dive against the real sweep cache).
CACHE_OFF = ['--no-cache', '--no-sweep-cache', '--no-replay-dump',
             '--quiet', '--log-file', '/dev/null']


class _Stop(Exception):
    pass


def test_strat_analysis_without_strat_grids_is_refused(monkeypatch):
    def tripwire(*a, **kw):
        raise AssertionError('the refused dive reached the screen')

    monkeypatch.setattr(dd, 'screen_movesets', tripwire)
    monkeypatch.setattr(sys, 'argv', ['deep_dive.py', 'Azumarill',
                                      '--analysis-tier', 'pogodives',
                                      '--policy', 'pvpoke', *CACHE_OFF])
    with pytest.raises(SystemExit) as e:
        dd.main()
    assert e.value.code == 2


@pytest.mark.parametrize('tier', [None, 'pogodives'])
def test_the_dive_screens_both_forms_on_the_analysis_tier(tier, monkeypatch):
    """deep_dive.main hands the analysis tier to BOTH screen_movesets calls
    (own form and the --union-with-form partner); without the flag the
    real parser's default is None, so the CLI echo of an unflagged dive is
    unchanged, and the screen plays 'pvpoke'. Stops at the partner screen,
    before any sim. FAILING-FIRST (review of 82c068f): deleting
    ``policy_tier=analysis_tier`` from the two call sites, or defaulting
    the flag to 'pvpoke', passed every other test here."""
    import argparse
    calls, parsed = [], {}
    real_parse = argparse.ArgumentParser.parse_args

    def parse(self, *a, **kw):
        ns = real_parse(self, *a, **kw)
        if getattr(ns, 'species', None) == DIVE_FOCAL:
            parsed['args'], parsed['parser'] = ns, self
        return ns

    def screen(species, movesets, *a, **kw):
        calls.append((a[1], kw))            # (shadow, kwargs)
        if len(calls) == 2:
            raise _Stop
        return movesets[:1]

    monkeypatch.setattr(argparse.ArgumentParser, 'parse_args', parse)
    monkeypatch.setattr(dd, 'screen_movesets', screen)
    fast, charged = get_default_moveset(DIVE_FOCAL, LEAGUE)
    argv = ['deep_dive.py', DIVE_FOCAL, '--league', LEAGUE,
            '--fast', fast, '--charged', ','.join(charged),
            '--union-with-form', 'shadow', '--union-fast', fast,
            '--union-charged', ','.join(charged), '--policy', 'both',
            *CACHE_OFF]
    if tier:
        argv += ['--analysis-tier', tier]
    monkeypatch.setattr(sys, 'argv', argv)
    with pytest.raises(_Stop):
        dd.main()
    assert [sh for sh, _ in calls] == [False, True]
    assert [kw.get('policy_tier') for _, kw in calls] == \
        [tier or 'pvpoke'] * 2
    args, parser = parsed['args'], parsed['parser']
    assert args.analysis_tier == tier
    echo = dd.format_cli_args(args, parser)
    assert '--union-with-form shadow' in echo     # the echo is real
    if tier is None:
        assert '--analysis-tier' not in echo
    else:
        assert f'--analysis-tier {tier}' in echo


# ---------------------------------------------------------------------------
# The screen plays the analysis tier
# ---------------------------------------------------------------------------

SCREEN_OPPS = ['Gligar', 'Scizor']     # Gligar's U1 parts the tiers
SCREEN_SCEN = NINE       # the tiers part in 3 of 9 starts vs Gligar


@functools.lru_cache(maxsize=None)
def _rank1(species):
    from tests.test_hotpath_sweep_reference import _ref_rank1
    return _ref_rank1(species, LEAGUE, False)


def _direct(species, fast, charged, opp, s0, s1, policy):
    """One rank-1-IV sim, the tier's policy on both seats."""
    from tests.test_hotpath_sweep_reference import _ref_level
    from gopvpsim.pokemon import pvpoke_default_ivs
    fast_db, charged_db = get_moves()
    a, d, s = _rank1(species)
    b = get_species(species)
    pk = Pokemon(species, b['atk'], b['def'], b['hp'], a, d, s,
                 _ref_level(species, LEAGUE, a, d, s))
    ivs = pvpoke_default_ivs(opp, league=LEAGUE)[1:]
    ob = get_species(opp)
    opk = Pokemon(opp, ob['atk'], ob['def'], ob['hp'], *ivs,
                  _ref_level(opp, LEAGUE, *ivs))
    of, oc = get_default_moveset(opp, LEAGUE)
    p0 = BattlePokemon.from_pokemon(
        pk, dict(fast_db[fast]), [dict(charged_db[c]) for c in charged],
        shields=s0, league_cp=LEAGUE_CAPS[LEAGUE])
    p1 = BattlePokemon.from_pokemon(
        opk, dict(fast_db[of]), [dict(charged_db[c]) for c in oc],
        shields=s1, league_cp=LEAGUE_CAPS[LEAGUE])
    return simulate(p0, p1, charged_policy_0=policy,
                    charged_policy_1=policy).pvpoke_score(0)


def test_sim_score_and_screen_play_the_requested_tier():
    """sim_score(policy_tier=...) is the direct both-seat sim of that
    tier, and screen_movesets ranks by it. FAILING-FIRST: sim_score and
    screen_movesets took no policy_tier and always played pvpoke_dp on
    both seats (TypeError on the keyword)."""
    species = 'Medicham'
    fast, charged = get_default_moveset(species, LEAGUE)
    charged = list(charged)
    a, d, s = _rank1(species)
    n_diff = 0
    for opp in SCREEN_OPPS:
        of, oc = get_default_moveset(opp, LEAGUE)
        for s0, s1 in SCREEN_SCEN:
            got = {t: S.sim_score(species, fast, charged, LEAGUE, s0, s1,
                                  a, d, s, False, opp, of, list(oc),
                                  policy_tier=t)
                   for t in ('pvpoke', 'pogodives')}
            assert got['pvpoke'] == _direct(species, fast, charged, opp,
                                            s0, s1, pvpoke_dp)
            assert got['pogodives'] == _direct(species, fast, charged, opp,
                                               s0, s1, pogodives_dp)
            # The default is the PvPoke tier.
            assert S.sim_score(species, fast, charged, LEAGUE, s0, s1,
                               a, d, s, False, opp, of,
                               list(oc)) == got['pvpoke']
            n_diff += got['pvpoke'] != got['pogodives']
    assert n_diff >= 1          # the tiers really part on this sample

    # The screen orders by the tier's average (direct re-derivation).
    from gopvpsim.pokemon import get_pokemon_entry
    mon = get_pokemon_entry(species)
    cs = sorted(set(mon['chargedMoves']))[:4]
    movesets = [(fast, [c1, c2]) for i, c1 in enumerate(cs)
                for c2 in cs[i + 1:]]
    opp_ms = [(f, list(c)) for f, c in _msets(SCREEN_OPPS)]
    avgs = {}
    for tier, pol in (('pvpoke', pvpoke_dp), ('pogodives', pogodives_dp)):
        ref = sorted(((sum(_direct(species, f, c, o, s0, s1, pol)
                           for o in SCREEN_OPPS for s0, s1 in SCREEN_SCEN)
                       / (len(SCREEN_OPPS) * len(SCREEN_SCEN)), f, c)
                      for f, c in movesets), reverse=True)
        avgs[tier] = {(f, tuple(c)): v for v, f, c in ref}
        got = S.screen_movesets(species, movesets, LEAGUE, False,
                                SCREEN_OPPS, opp_ms, SCREEN_SCEN,
                                len(movesets), policy_tier=tier)
        assert got == [(f, c) for _, f, c in ref], tier
    assert len(movesets) >= 4
    assert sum(avgs['pvpoke'][k] != avgs['pogodives'][k]
               for k in avgs['pvpoke']) >= 1


# ---------------------------------------------------------------------------
# The call list: pairing and values
# ---------------------------------------------------------------------------

FOCAL = 'Azumarill'
OPPS = ['Gligar', 'Hydreigon (Shadow)', 'Medicham', 'Cramorant']
FLOOR = (13, 14, 14)


def _page(analysis_mode, dedup=True):
    fast, charged = get_default_moveset(FOCAL, LEAGUE)
    args = types.SimpleNamespace(species=FOCAL, league=LEAGUE, shadow=False,
                                 compare_energy=True)
    return dd._page_calls(
        args, [(fast, list(charged))], analysis_mode, MODES, list(OPPS),
        _msets(OPPS), NINE,
        dict(iv_floor=FLOOR, reserve_cpus=RESERVE,
             signature_dedup=dedup, use_sweep_cache=False))


def test_page_calls_order_and_want_results():
    """One call per page mode in _composite_modes order, the analysis
    mode's alone wanting results; a mode the page lacks goes first."""
    for am in ('pvpoke', STRAT):
        page = _page(am)
        assert [m for _, m, _ in page] == MODES
        assert [kw['want_results'] for *_, kw in page] == \
            [m == am for m in MODES]
        assert {mi for mi, _, _ in page} == {0}
    fast, charged = get_default_moveset(FOCAL, LEAGUE)
    args = types.SimpleNamespace(species=FOCAL, league=LEAGUE, shadow=False,
                                 compare_energy=False)
    page = dd._page_calls(args, [(fast, list(charged))] * 2, 'pvpoke',
                          ['pvpoke:nobait'], OPPS, _msets(OPPS), NINE, {})
    assert [(mi, m) for mi, m, _ in page] == [
        (0, 'pvpoke'), (0, 'pvpoke:nobait'),
        (1, 'pvpoke'), (1, 'pvpoke:nobait')]


def _old_order(page, analysis_mode):
    """The pre-A2 Phase-2 order: the analysis call first, then the page's
    re-sweeps (``_resweep_calls``)."""
    first = [c for c in page if c[1] == analysis_mode]
    return first + [c for c in page if c[1] != analysis_mode]


def test_strat_analysis_base_mode_forms_a_quad():
    """FAILING-FIRST (phrased on the call list, CRITIQUE2 fix 6): with the
    strat analysis call first, the base mode's strat bait sweep pairs only
    with its strat no-bait twin and sims every cell (MEASURED, Azumarill
    GL, 12 IVs x 4 opponents: strat bait 306 sims == PvPoke bait 306,
    strat no-bait 110). The _page_calls order forms the quad (MEASURED
    83 and 30), batch and background paths, with the same values as the
    old order."""
    page = _page(STRAT)
    idx = {m: i for i, (_, m, _) in enumerate(page)}
    kws = [kw for *_, kw in page]
    old = _old_order(page, STRAT)
    old_kws = [kw for *_, kw in old]
    old_idx = {m: i for i, (_, m, _) in enumerate(old)}

    got_old = S.iv_sweep_batch(old_kws)
    n_pv_old = got_old[old_idx['pvpoke']][1]
    assert n_pv_old >= 250
    assert got_old[old_idx[STRAT]][1] == n_pv_old      # unshared

    for label, got in (
            ('batch', S.iv_sweep_batch(kws)),
            ('background', S.background_sweeps(
                kws, [lambda r: r] * len(kws), lambda: None)[1])):
        n_pv, n_t = got[idx['pvpoke']][1], got[idx[STRAT]][1]
        assert n_pv == n_pv_old, label
        assert 40 <= n_t < 0.4 * n_pv, (label, n_pv, n_t)
        for m in MODES:
            g, w = got[idx[m]], got_old[old_idx[m]]
            assert g[2:] == w[2:], (label, m)
        assert got[idx[STRAT]][0] == got_old[old_idx[STRAT]][0]
        assert got[idx[STRAT]][0] is not None


@pytest.mark.parametrize('dedup', [True, False])
def test_page_calls_match_sequential_sweeps(dedup):
    """Every grid of the call list (scores, meta, energy; the analysis
    call's results too) equals one iv_sweep per mode, batch and
    background paths, signature dedup on and off; per-call takes keep
    what the dive keeps."""
    page = _page(STRAT, dedup=dedup)
    kws = [kw for *_, kw in page]
    want = [S.iv_sweep(**kw) for kw in kws]
    takes = [dd._page_take(STRAT, m) for _, m, _ in page]
    n_diff = sum(a != b for a, b in zip(want[0][2], want[1][2]))
    assert n_diff >= 1                  # the tiers part on this sample
    assert len(set(want[1][2])) >= 10
    for label, got in (
            ('batch', S.iv_sweep_batch(kws, take=takes)),
            ('background', S.background_sweeps(
                kws, list(takes), lambda: None)[1])):
        for (_, m, _), g, w in zip(page, got, want):
            if m == STRAT:
                assert g[0] == w[0] and g[2:] == w[2:], (label, m)
            else:
                # (n_sims, scores, energy); n_sims counts the sims this
                # sweep ran, which sharing lowers.
                assert len(g) == 3 and g[1:] == (w[2], w[4]), (label, m)


# ---------------------------------------------------------------------------
# A real dive on the strat analysis tier
# ---------------------------------------------------------------------------

DIVE_FOCAL = 'Medicham'


@pytest.mark.parametrize('slayer', [False, True])
def test_strat_dive_phase2_results_are_both_seat_strat_sims(
        slayer, tmp_path, monkeypatch):
    """deep_dive.main with --analysis-tier pogodives (cache off, a 12-IV
    floor): the Phase-2 results the analysis reads (auto thresholds) are
    the direct both-seat strat sims, they differ from the PvPoke tier in
    some cell, and the blob records the analysis mode and the
    strat-seats marker. Both Phase-2 paths: the batch and, with the
    mirror slayer, background_sweeps."""
    from tests.test_hotpath_sweep_reference import ALL9, _reference
    opp_file = tmp_path / 'opps.txt'
    opp_file.write_text('Gligar\nScizor\n')
    fast, charged = get_default_moveset(DIVE_FOCAL, LEAGUE)
    seen = {}
    real_auto, real_render = dd.auto_discover_thresholds, dd.render_dive_html

    def auto(results, *a, **kw):
        seen.setdefault('results', results)
        return real_auto(results, *a, **kw)

    def render(state):
        seen['state'] = state
        return real_render(state)

    monkeypatch.setattr(dd, 'auto_discover_thresholds', auto)
    monkeypatch.setattr(dd, 'render_dive_html', render)
    argv = ['deep_dive.py', DIVE_FOCAL, '--league', LEAGUE,
            '--fast', fast, '--charged', ','.join(charged),
            '--opponents-file', str(opp_file), '--no-active-variants',
            '--species-iv-floor', '13,14,14', '--policy', 'both',
            '--analysis-tier', 'pogodives', '--no-thresholds',
            '--mirror-slayer-rounds', '1', '--no-mirror-population',
            '--best-buddy', 'off',
            '--no-cache', '--no-sweep-cache', '--no-replay-dump',
            '--quiet', '--log-file', '/dev/null',
            '--reserve-cpus', str(RESERVE),
            '--html', str(tmp_path / 'dive.html')]
    if not slayer:
        argv.insert(-2, '--no-mirror-slayer')
    monkeypatch.setattr(sys, 'argv', argv)
    dd.main()

    state = seen['state']
    assert state['analysis_mode'] == STRAT
    assert state['strat_seats'] == 'both'
    assert R.analysis_mode(state) == STRAT
    opps = state['opponent_names']
    assert opps[:2] == ['Gligar', 'Scizor']
    cfg = dict(species=DIVE_FOCAL, league=LEAGUE, shadow=False,
               floor=(13, 14, 14), opponents=list(opps), mode=STRAT,
               fast=fast, charged=list(charged))
    assert state['shield_scenarios'] == ALL9
    metas, n_opp, ref = _reference(cfg)
    results = seen['results']
    assert len(results) == len(metas) >= 8 and n_opp >= 2
    idx_of = {(m['atk_iv'], m['def_iv'], m['sta_iv']): i
              for i, m in enumerate(metas)}
    cells = [(si, oi) for si in range(9) for oi in range(n_opp)]
    for r in results:
        i = idx_of[(r['atk_iv'], r['def_iv'], r['sta_iv'])]
        assert r['per_opp'] == {c: ref['score'][(i, *c)] for c in cells}
    # The analysis grid is the page's strat grid, and it is not the
    # PvPoke grid.
    scores = state['moveset_data'][0]['scores']
    order = [(i, si, oi) for i in range(len(metas)) for si in range(9)
             for oi in range(n_opp)]
    assert scores[STRAT] == [round(ref['score'][k]) for k in order]
    n_diff = sum(a != b for a, b in zip(scores[STRAT], scores['pvpoke']))
    assert n_diff >= 1
