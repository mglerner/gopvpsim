"""Every analysis reader reads the analysis tier (PLAN2 A4, CRITIQUE2 F1).

On a page that bakes both policy tiers (PvPoke play and the PoGoDives
strat, ``...:pogodives`` modes) the server-rendered analysis -- flip lines,
card census, anchor-flip records, matchup boundaries, the narrative's
flavor trade-offs, the brief, the builds, the which-build section, the
mirror population, the dive card's robustness % -- reads ONE tier: the
blob's ``state['analysis_mode']`` tier, through
``deep_dive_rendering.analysis_modes`` (the modes) and
``analysis_page_mode`` (the grid). Before A4 every one of those loops
iterated every page mode, so a both-tier page merged the two tiers' grids
under one label (dedup keys carry the bait mode, not the policy).

Old blobs (no ``analysis_mode``) render every page mode, as before
(MEASURED when A4 landed: HEAD and A4 render byte-identical pages from the
render fixture's state, a single-tier Malamar dive with slayer, best buddy
and which-build, and from both Malamar both-tier states with the field
removed; with the field, the render fixture and its single-tier twin are
byte-identical too, its two tiers being identical cell for cell).
"""
import ast
import copy
import json
import os
import re

from tests.conftest import load_deep_dive

dd = load_deep_dive()                    # puts scripts/ on sys.path
import deep_dive_analysis as analysis    # noqa: E402
import deep_dive_narrative as narrative  # noqa: E402
import deep_dive_rendering as R          # noqa: E402
from deep_dive_lib import robustness     # noqa: E402

from gopvpsim.battle import (pogodives_dp, pvpoke_dp,       # noqa: E402
                             simulate)
from gopvpsim.data import get_default_moveset               # noqa: E402
from gopvpsim.pokemon import iv_rank                        # noqa: E402

STRAT = 'pvpoke:pogodives'
BOTH = ['pvpoke', 'pvpoke:pogodives', 'pvpoke:nobait',
        'pvpoke:nobait:pogodives']
PVP = [m for m in BOTH if R.parse_policy(m) == 'pvpoke']
STR = [m for m in BOTH if R.parse_policy(m) == 'pogodives']
SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), 'scripts')


# ---------------------------------------------------------------------------
# The helpers
# ---------------------------------------------------------------------------

def test_analysis_modes_on_states_and_data_objects():
    # A both-tier blob reads its analysis tier only, in page order.
    st = {'opp_iv_modes': BOTH, 'analysis_mode': STRAT}
    assert R.analysis_modes(st) == STR
    assert R.analysis_page_mode(st) == STRAT
    st = {'opp_iv_modes': BOTH, 'analysis_mode': 'pvpoke'}
    assert R.analysis_modes(st) == PVP
    assert R.analysis_page_mode(st) == 'pvpoke'
    # The page data object carries the same two fields under page names.
    dobj = {'oppIvModes': BOTH, 'analysisMode': STRAT}
    assert R.analysis_modes(dobj) == STR
    assert R.analysis_page_mode(dobj) == STRAT
    # Old blob / old page: every mode, and the caller's legacy grid.
    assert R.analysis_modes({'opp_iv_modes': BOTH}) == BOTH
    assert R.analysis_page_mode({'opp_iv_modes': BOTH}) == 'pvpoke'
    assert R.analysis_page_mode({'oppIvModes': BOTH}, default='x') == 'x'
    assert R.analysis_modes({}, default_modes=['rank1']) == ['rank1']
    assert R.analysis_modes({}) == ['pvpoke']
    # --bait off: Phase 2 analysed bait-on, the page has no bait-on grid.
    st = {'opp_iv_modes': ['pvpoke:nobait', 'pvpoke:nobait:pogodives'],
          'analysis_mode': STRAT}
    assert R.analysis_page_mode(st) == 'pvpoke:nobait:pogodives'
    # --policy pogodives analysed on the default tier: no page mode of
    # that tier, so every page mode, as such a dive rendered before.
    st = {'opp_iv_modes': STR, 'analysis_mode': 'pvpoke'}
    assert R.analysis_modes(st) == STR
    assert R.analysis_page_mode(st) == STRAT


# ---------------------------------------------------------------------------
# Fast synthetic both-tier page: the narrative / probe readers
# ---------------------------------------------------------------------------

N_IV, N_SC, N_OPP = 8, 1, 2
ATK = [100.0 + i for i in range(N_IV)]
DEF = [100.0 + i for i in range(N_IV)]
HP = [120] * N_IV


def _grid(winners):
    """Flat (iv, scenario, opp) scores: opponent ``oi`` is won (600) by the
    spreads ``winners[oi]`` and lost (400) by every other."""
    out = []
    for i in range(N_IV):
        for _si in range(N_SC):
            for oi in range(N_OPP):
                out.append(600 if i in winners[oi] else 400)
    return out


# The PvPoke tier: the top half (by Def) beats opponent 0, the bottom half
# opponent 1. The strat tier: the other way round.
TOP = set(range(N_IV // 2, N_IV))
LOW = set(range(N_IV // 2))
GRIDS = {'pvpoke': _grid([TOP, LOW]),
         'pvpoke:nobait': _grid([TOP, LOW]),
         'pvpoke:pogodives': _grid([LOW, TOP]),
         'pvpoke:nobait:pogodives': _grid([LOW, TOP])}
OPPS = ['Opp0', 'Opp1']
SCEN = [(1, 1)]


def _page(modes, analysis_mode=None):
    dobj = {'nIvs': N_IV, 'ivAtk': ATK, 'ivDef': DEF, 'ivHp': HP,
            'oppIvModes': list(modes)}
    if analysis_mode:
        dobj['analysisMode'] = analysis_mode
    arrays = {f'0_{m}': GRIDS[m] for m in modes}
    return dobj, arrays


def _readers(dobj, arrays):
    """The three narrative / probe readers that loop over modes."""
    cut = DEF[N_IV // 2]
    probe = analysis.probe_tier_cutoff_flips(dobj, arrays, 0, 0, cut, 0,
                                             SCEN, OPPS)
    probe = sorted((r['opponent'], r['opp_iv_mode']) for r in probe)
    flavor = {'atk_cut': 0, 'def_cut': cut, 'hp_cut': 0}    # the top half
    general = {'atk_cut': 0, 'def_cut': 0, 'hp_cut': 0}     # every spread
    losses = narrative._find_losses_vs_general(
        flavor, general, dobj, arrays, 0, SCEN, OPPS)
    wr = narrative._flavor_max_winrates(flavor, dobj, arrays, 0, SCEN, OPPS)
    return probe, sorted(losses), wr.tolist()


def test_probe_and_narrative_readers_read_the_analysis_tier():
    both = _readers(*_page(BOTH, STRAT))
    strat_only = _readers(*_page(STR, STRAT))
    pvpoke_only = _readers(*_page(PVP, 'pvpoke'))
    # The strat analysis of the both-tier page IS the single-tier strat
    # analysis, and it is not the PvPoke one (non-trivial: the probe names
    # an opponent, and the win-rate planes differ).
    assert both == strat_only
    assert both == ([('Opp1', 'pvpoke:nobait:pogodives'),
                     ('Opp1', 'pvpoke:pogodives')], ['Opp0'], [[0.0, 1.0]])
    assert pvpoke_only == ([('Opp0', 'pvpoke'), ('Opp0', 'pvpoke:nobait')],
                           ['Opp1'], [[1.0, 0.0]])
    assert _readers(*_page(BOTH, 'pvpoke')) == pvpoke_only
    # FAILING-FIRST: before A4 the readers looped over every page mode, so
    # the both-tier page's probe listed both tiers' flips, the losses both
    # opponents, and the win rate was the MAX over both tiers. That is
    # what an old blob (no analysis_mode) still renders.
    pre = _readers(*_page(BOTH))
    assert len(pre[0]) == 4
    assert pre[1] == ['Opp0', 'Opp1']
    assert pre[2] == [[1.0, 1.0]]


# ---------------------------------------------------------------------------
# Census: no analysis loop iterates every page mode
# ---------------------------------------------------------------------------

# The analysis modules, scanned whole. deep_dive.py builds the page as well
# (score arrays, the mode selects, the JS), so only its analysis pass is
# scanned there: _render_level_body and the anchor overlay, both inside
# generate_interactive_html -- see _DEEP_DIVE_FUNCS.
ANALYSIS_MODULES = [
    'deep_dive_lib/render.py', 'deep_dive_analysis.py',
    'deep_dive_narrative.py', 'deep_dive_brief.py', 'deep_dive_builds.py',
    'deep_dive_which_build.py', 'deep_dive_lib/mirror_population.py',
]
_DEEP_DIVE_FUNCS = ('_render_level_body',)
# Names and keys that hold EVERY page mode.
ALL_MODE_NAMES = {'opp_iv_modes', 'all_modes', 'opp_iv_modes_to_run'}
ALL_MODE_KEYS = {'opp_iv_modes', 'oppIvModes'}
# Names that hold the analysis tier's modes.
TIER_NAMES = {'tier_modes'}
TIER_CALLS = {'analysis_modes'}


def _reads_all_modes(node):
    """``node`` (a loop's iterable, or a list()/sorted() wrapped one) reads
    every page mode: a name in ALL_MODE_NAMES, ``x['oppIvModes']`` or
    ``x.get('oppIvModes', ...)``."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id in ('list', 'sorted', 'tuple') and node.args:
        return _reads_all_modes(node.args[0])
    if isinstance(node, ast.Name):
        return node.id in ALL_MODE_NAMES
    if isinstance(node, ast.Subscript):
        sl = node.slice
        return isinstance(sl, ast.Constant) and sl.value in ALL_MODE_KEYS
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
            and node.func.attr == 'get' and node.args:
        a0 = node.args[0]
        return isinstance(a0, ast.Constant) and a0.value in ALL_MODE_KEYS
    return False


def _reads_tier(node):
    if isinstance(node, ast.Name):
        return node.id in TIER_NAMES
    if isinstance(node, ast.Call):
        f = node.func
        name = f.id if isinstance(f, ast.Name) else getattr(f, 'attr', '')
        return name in TIER_CALLS
    return False


def census(tree):
    """``(violations, tier_loops, state_mode_literals)`` of a module tree:
    loops / comprehensions over every page mode or assignments of every
    page mode to a name, loops over the analysis tier, and functions taking
    ``state`` whose ``mode`` defaults to a literal."""
    bad, tier, lit = [], 0, []
    for node in ast.walk(tree):
        iters = []
        if isinstance(node, (ast.For, ast.comprehension)):
            iters.append(node.iter)
        if isinstance(node, ast.Assign) and _reads_all_modes(node.value) \
                and not isinstance(node.value, ast.Name):
            bad.append(node.lineno)
        for it in iters:
            if _reads_all_modes(it):
                bad.append(getattr(it, 'lineno', -1))
            elif _reads_tier(it):
                tier += 1
        if isinstance(node, ast.FunctionDef):
            args = node.args
            names = [a.arg for a in args.args + args.kwonlyargs]
            if 'state' in names and 'mode' in names:
                pos = args.args
                defaults = dict(zip([a.arg for a in pos[len(pos)
                                                        - len(args.defaults):]],
                                    args.defaults))
                d = defaults.get('mode')
                if isinstance(d, ast.Constant) and isinstance(d.value, str):
                    lit.append(node.name)
    return bad, tier, lit


def _deep_dive_trees():
    src = open(os.path.join(SCRIPTS, 'deep_dive.py')).read()
    tree = ast.parse(src)
    out = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
           and n.name in _DEEP_DIVE_FUNCS]
    assert len(out) == len(_DEEP_DIVE_FUNCS)
    return out


def test_census_planted_controls():
    """The scanner sees every shape it is meant to (positive controls)."""
    planted = '''
def a(state, data_obj, opp_iv_modes, mode='pvpoke'):
    for m in state['opp_iv_modes']:
        pass
    xs = [m for m in data_obj.get('oppIvModes', ['pvpoke'])]
    all_modes = data_obj['oppIvModes']
    for m in sorted(opp_iv_modes):
        pass
    for m in tier_modes:
        pass
    for m in analysis_modes(state):
        pass
'''
    bad, tier, lit = census(ast.parse(planted))
    assert sorted(bad) == [3, 5, 6, 7]
    assert tier == 2
    assert lit == ['a']


def test_no_analysis_loop_reads_every_page_mode():
    total_tier = 0
    for rel in ANALYSIS_MODULES:
        tree = ast.parse(open(os.path.join(SCRIPTS, rel)).read())
        bad, tier, lit = census(tree)
        assert not bad, f'{rel}: loops over every page mode at lines {bad}'
        assert not lit, (f'{rel}: {lit} default mode to a literal; take '
                         f'None -> deep_dive_rendering.analysis_page_mode')
        total_tier += tier
    for fn in _deep_dive_trees():
        bad, tier, _ = census(fn)
        assert not bad, f'deep_dive.{fn.name}: all-mode loops at {bad}'
    # Floor, below today's count (MEASURED 16 tier loops when A4 landed):
    # the loops moved to the tier, they did not disappear. Pre-A4 the same
    # scan found 20 all-mode reads in these modules and 7 functions
    # defaulting mode to 'pvpoke' (MEASURED on the parent commit).
    assert total_tier >= 12


def test_page_passes_the_tier_to_its_analysis_pass():
    """generate_interactive_html hands the narrative the tier's modes and
    the sections, the anchor overlay and the card the analysis grid."""
    src = open(os.path.join(SCRIPTS, 'deep_dive.py')).read()
    gih = next(n for n in ast.walk(ast.parse(src))
               if isinstance(n, ast.FunctionDef)
               and n.name == 'generate_interactive_html')
    calls = {}
    for n in ast.walk(gih):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            calls.setdefault(n.func.id, []).append(n)
    narr = calls['_generate_narrative_for_moveset']
    assert len(narr) == 2
    assert all(isinstance(c.args[5], ast.Name) and c.args[5].id == 'tier_modes'
               for c in narr)
    (gas,) = calls['generate_analysis_sections']
    assert gas.args[3].id == 'page_analysis_mode'
    (card,) = calls['_compute_card_robustness']
    kw = {k.arg: k.value for k in card.keywords}
    assert ast.unparse(kw['policy_tier']) == 'parse_policy(page_analysis_mode)'


# ---------------------------------------------------------------------------
# Card robustness on the analysis tier
# ---------------------------------------------------------------------------

def _direct_plane(focal_ivs, k, tier):
    """Direct both-seat sims of Malamar vs the top-k Malamar spreads."""
    from deep_dive_lib.sweep import make_battle_pokemon
    fast, charged = get_default_moveset('Malamar', 'great')
    pol = pogodives_dp if tier == 'pogodives' else pvpoke_dp
    ranked = iv_rank('Malamar', league='great')[:k]
    out = []
    for r in ranked:
        for s0 in range(3):
            for s1 in range(3):
                f = make_battle_pokemon('Malamar', fast, charged, 'great', 2,
                                        *focal_ivs)
                o = make_battle_pokemon('Malamar', fast, charged, 'great', 2,
                                        r['atk_iv'], r['def_iv'],
                                        r['sta_iv'])
                f.reset_for_battle(s0, opponent=o)
                o.reset_for_battle(s1, opponent=f)
                res = simulate(f, o, charged_policy_0=pol,
                               charged_policy_1=pol)
                out.append(res.pvpoke_score(0))
    return out


def test_opp_iv_robustness_plays_the_requested_tier():
    fast, charged = get_default_moveset('Malamar', 'great')
    nine = [(a, b) for a in range(3) for b in range(3)]
    k, ivs = 6, (0, 15, 15)
    got = {}
    for tier in ('pvpoke', 'pogodives'):
        won, _sc, _r, _n = robustness.opp_plane(
            'Malamar', fast, charged, False, ivs, 'Malamar', fast, charged,
            False, 'great', nine, k=k, policy_tier=tier)
        direct = _direct_plane(ivs, k, tier)
        assert _sc.reshape(-1).tolist() == direct
        got[tier] = won.reshape(-1).tolist()
        assert got[tier] == [x > 500 for x in direct]
        got[tier + '_score'] = direct
    # Non-trivial: the two tiers' mirror scores differ (pre-fix the strat
    # request got the PvPoke plane).
    n = sum(a != b for a, b in zip(got['pvpoke_score'],
                                   got['pogodives_score']))
    assert n >= 1
    w, t = robustness.opp_iv_robustness(
        'Malamar', fast, charged, False, ivs, 'Malamar', fast, charged,
        False, 'great', nine, k=k, policy_tier='pogodives')
    assert (w, t) == (float(sum(got['pogodives'])), float(k * 9))


def test_card_robustness_passes_its_tier(monkeypatch):
    seen = []

    def spy(*a, **kw):
        seen.append(kw.get('policy_tier'))
        return (1.0, 2.0)
    monkeypatch.setattr(dd, 'opp_iv_robustness', spy)
    out = dd._compute_card_robustness(
        'Malamar', 'PSYWAVE', ['FOUL_PLAY'], False, (0, 15, 15), 'great',
        ['Azumarill'], [(1, 1)], k=4, policy_tier='pogodives')
    assert seen == ['pogodives'] and out['frac'] == 0.5
    seen.clear()
    dd._compute_card_robustness(
        'Malamar', 'PSYWAVE', ['FOUL_PLAY'], False, (0, 15, 15), 'great',
        ['Azumarill'], [(1, 1)], k=4)
    assert seen == ['pvpoke']


# ---------------------------------------------------------------------------
# A real both-tier dive (tests/conftest.py both_tier_state)
# ---------------------------------------------------------------------------

def single_tier(state, tier):
    """The same dive as if it had baked only ``tier``: the other tier's
    modes and grids dropped."""
    st = copy.deepcopy(state)
    keep = [m for m in st['opp_iv_modes'] if R.parse_policy(m) == tier]
    st['opp_iv_modes'] = keep
    for md in st['moveset_data']:
        for key in ('scores', 'scores_l51', 'energy', 'scores_base'):
            if isinstance(md.get(key), dict):
                md[key] = {m: v for m, v in md[key].items() if m in keep}
    return st


# The page DATA fields the analysis pass writes (tiers, anchor-flip sets,
# per-spread tier and slayer tags, the mirror columns).
ANALYSIS_DATA_KEYS = ('tiers', 'pasteTiers', 'anchorFlipSets', 'ivTiers',
                      'ivAllTiers', 'envelopePositions', 'anchorClearIvs',
                      'anchorClearByIv', 'slayerCatsByIv', 'mirrorWinsByIv',
                      'recIvs', 'recNames', 'effectiveTierCount')
_REAL_GAS = dd.generate_analysis_sections
_REAL_NARRATIVE = dd._generate_narrative_for_moveset


def analysis_output(state, tmp_path, monkeypatch):
    """Everything the page's analysis pass renders from ``state``: each
    call's (css, results, analysis) of generate_analysis_sections, each
    moveset narrative, and the which-build sections and card specs."""
    import deep_dive_card
    got = {'sections': [], 'narratives': []}
    real_gas = _REAL_GAS
    real_nar = _REAL_NARRATIVE

    def gas(*a, **kw):
        out = real_gas(*a, **kw)
        got['sections'].append(out)
        return out

    def nar(*a, **kw):
        out = real_nar(*a, **kw)
        got['narratives'].append(out[0])
        return out
    monkeypatch.setattr(dd, 'generate_analysis_sections', gas)
    monkeypatch.setattr(dd, '_generate_narrative_for_moveset', nar)
    st = copy.deepcopy(state)
    tmp_path.mkdir(parents=True, exist_ok=True)
    st['html_path'] = str(tmp_path / 'page.html')
    st['split_movesets'] = False
    monkeypatch.setattr(R, '_flip_toggle_seq', 0)
    monkeypatch.setattr(deep_dive_card, '_toggle_seq', 0)
    dd.render_dive_html(st)
    wb = dd._which_build_sections(st)
    got['which_build'] = (wb[0], wb[2])
    html = (tmp_path / 'page.html').read_text()
    data = json.loads(re.search(r'var DATA = (\{.*?\});\n', html).group(1))
    got['data'] = {k: data.get(k) for k in ANALYSIS_DATA_KEYS}
    return got


def test_both_tier_analysis_equals_the_single_tier_analysis(
        both_tier_state, tmp_path, monkeypatch):
    """The strat analysis of the both-tier dive is the analysis of the same
    dive baked on the strat only; the PvPoke analysis of the same blob is
    the single-tier PvPoke one; and the two differ (Malamar's tiers do).
    MEASURED pre-fix (the commit before A4, the same dive): the both-tier
    page's analysis sections differed from the single-tier strat page's
    (the loops merged both tiers), and the single-tier strat page's
    which-build section raised KeyError 'pvpoke' (it read a literal
    'pvpoke' grid)."""
    st = both_tier_state
    assert st['analysis_mode'] == STRAT and st['strat_seats'] == 'both'
    md = st['moveset_data'][0]['scores']
    n_diff = sum(a != b for a, b in zip(md['pvpoke'], md[STRAT]))
    assert n_diff >= 20          # the tiers differ (MEASURED 180)
    both_s = analysis_output(st, tmp_path / 'a', monkeypatch)
    one_s = analysis_output(single_tier(st, 'pogodives'), tmp_path / 'b',
                            monkeypatch)
    assert both_s['sections'] and both_s['which_build'][0]
    assert both_s == one_s
    pv = copy.deepcopy(st)
    pv['analysis_mode'] = 'pvpoke'
    both_p = analysis_output(pv, tmp_path / 'c', monkeypatch)
    one_p = analysis_output(single_tier(pv, 'pvpoke'), tmp_path / 'd',
                            monkeypatch)
    assert both_p == one_p
    assert both_p['sections'] != both_s['sections']


def test_dive_card_robustness_uses_the_analysis_tier(
        both_tier_state, tmp_path, monkeypatch):
    seen = []

    def spy(*a, **kw):
        seen.append(kw['policy_tier'])
        return None
    monkeypatch.setattr(dd, '_compute_card_robustness', spy)
    st = copy.deepcopy(both_tier_state)
    st['html_path'] = str(tmp_path / 'page.html')
    st['split_movesets'] = False
    st['card_path'] = str(tmp_path / 'card.html')
    dd.render_dive_html(st)
    assert seen == ['pogodives']
    del st['analysis_mode']      # an old blob: the PvPoke card, as before
    seen.clear()
    dd.render_dive_html(st)
    assert seen == ['pvpoke']


# ---------------------------------------------------------------------------
# The other tier's grids never reach the analysis (review of A4, finding 2)
# ---------------------------------------------------------------------------

def invert_other_tier(state):
    """``state`` with every grid of the NON-analysis tier replaced by its
    mirror image about 500 (each win a loss, each loss a win). A reader
    that reads only the analysis tier renders the same analysis from it."""
    st = copy.deepcopy(state)
    tier = R.parse_policy(st['analysis_mode'])
    other = [m for m in st['opp_iv_modes'] if R.parse_policy(m) != tier]
    assert other
    for md in st['moveset_data']:
        for key in ('scores', 'scores_l51', 'scores_base'):
            grids = md.get(key)
            if isinstance(grids, dict):
                for m in other:
                    if m in grids:
                        grids[m] = [1000 - x for x in grids[m]]
    return st


def test_other_tier_grids_do_not_reach_the_analysis(
        both_tier_state, tmp_path, monkeypatch):
    """Inverting every grid of the other tier changes nothing the analysis
    renders: sections (flip lines, census, anchor flips, boundaries, tier
    cards, the mirror tier), narratives, which-build, and the analysis
    fields of DATA -- on the strat analysis and on the PvPoke one.

    MEASURED with single reverting mutations of A4 and its review fix: the
    sections' tier_modes, the narrative's tier_modes, the brief's other
    views, the tier cards' grid, the anchor overlay's grid, the probe and
    narrative readers and the bait cards' no-bait twin each make this test
    fail. The old-blob control below shows the inversion reaches a reader
    that reads every mode."""
    for amode in (STRAT, 'pvpoke'):
        st = copy.deepcopy(both_tier_state)
        st['analysis_mode'] = amode
        base = analysis_output(st, tmp_path / f'{amode}_a', monkeypatch)
        inv = analysis_output(invert_other_tier(st), tmp_path / f'{amode}_b',
                              monkeypatch)
        assert base['sections'] and base['narratives']
        assert base['which_build'][0] and base['data']['anchorFlipSets']
        assert base == inv, amode
    # Positive control: an old blob (no analysis_mode) analyses every page
    # mode, so the same inversion of the PvPoke tier changes its analysis.
    st = copy.deepcopy(both_tier_state)
    inv = invert_other_tier(st)
    del st['analysis_mode'], inv['analysis_mode']
    old = analysis_output(st, tmp_path / 'old_a', monkeypatch)
    old_inv = analysis_output(inv, tmp_path / 'old_b', monkeypatch)
    assert old['sections'] != old_inv['sections']


def test_mirror_population_is_baked_and_read_on_the_analysis_tier(
        both_tier_state):
    """The dive bakes the mirror population on the analysis tier, and the
    builds read it only for a grid of that tier. Pre-A4 (CODE-READ) the
    bake swept {'bait': 'pvpoke', 'nobait': 'pvpoke:nobait'}; reverting it
    left every A4 test green (review) and fails this one (MEASURED). Before
    the guard (MEASURED) population_arm returned the strat population for a
    PvPoke-tier grid."""
    import deep_dive_builds as builds
    import numpy as np
    pop = both_tier_state['mirror_population']
    assert pop['render_mode'] == STRAT
    assert pop['bait_modes'] == {'bait': STRAT,
                                 'nobait': 'pvpoke:nobait:pogodives'}
    arm = next(i for i, a in enumerate(pop['arms']) if a is not None)
    n_iv, n_sc, _m = np.asarray(pop['arms'][arm]['scores']['bait']).shape
    for mode, want in ((STRAT, True), ('pvpoke:nobait:pogodives', True),
                       ('pvpoke', False), ('pvpoke:nobait', False)):
        ctx = {'state': both_tier_state, 'arm': arm, 'mode': mode,
               'n_iv': n_iv, 'n_sc': n_sc}
        assert (builds.population_arm(ctx) is not None) is want, mode


_BAIT_CARD = re.compile(r'Beats PvPoke default ([^<>"\\]+?) in the '
                        r'([^<>"\\]+?) (with bait|no bait) only')


def bait_cards(out):
    """The bait-differential cards ('Per-matchup IV finder') in the
    analysis sections, as a sorted list of (opponent, scenario, bait)."""
    txt = json.dumps(out['sections'])
    return sorted(set(_BAIT_CARD.findall(txt)))


def test_bait_differential_cards_compare_within_the_tier(
        both_tier_state, tmp_path, monkeypatch):
    """The bait-differential cards compare the analysis grid with ITS
    no-bait twin. Planted: the strat no-bait grid equals the strat bait
    grid except against opponent 0 in scenario 0, where half the spreads
    flip. The strat analysis then names that one matchup, on the both-tier
    page and on its single-tier twin alike.

    MEASURED pre-fix (the twin was compose_mode(base, 'nobait'), which
    drops the tier): no card on either page. The both-tier page compared
    the strat bait grid with the PvPoke no-bait grid, which the plant does
    not touch, and the single-tier strat page found no no-bait grid at all
    (the review's Cramorant UL blob: 3 such cards on the page, 1 on the
    strat tier alone)."""
    st = copy.deepcopy(both_tier_state)
    assert st['analysis_mode'] == STRAT
    n_sc = len(st['shield_scenarios'])
    n_opp = len(st['opponent_names'])
    for md in st['moveset_data']:
        bait = md['scores'][STRAT]
        nb = list(bait)
        n_iv = len(nb) // (n_sc * n_opp)
        for iv in range(0, n_iv, 2):
            nb[iv * n_sc * n_opp] = 1000 - nb[iv * n_sc * n_opp]
        md['scores']['pvpoke:nobait:pogodives'] = nb
    both = bait_cards(analysis_output(st, tmp_path / 'a', monkeypatch))
    one = bait_cards(analysis_output(single_tier(st, 'pogodives'),
                                     tmp_path / 'b', monkeypatch))
    assert both, 'no bait-differential card: the plant did not take'
    assert {c[0] for c in both} == {st['opponent_names'][0]}
    assert both == one


def test_other_tier_grids_do_not_reach_the_l51_analysis(
        both_tier_bb_state, tmp_path, monkeypatch):
    """The same inversion on the best-buddy dive: the L51 pass's analysis
    (its own generate_analysis_sections call, from the L51 score arrays)
    reads the analysis tier too, with the energy-lead and rank-1 twins on
    the page. (MEASURED: building the L51 score arrays from every page mode
    leaves this green, because every reader of them filters by tier; that
    narrowing is pinned by the census only.)"""
    st = both_tier_bb_state
    assert st['best_buddy']['active'] and not st['best_buddy']['noop']
    assert any(md.get('scores_l51') for md in st['moveset_data'])
    base = analysis_output(st, tmp_path / 'a', monkeypatch)
    inv = analysis_output(invert_other_tier(st), tmp_path / 'b', monkeypatch)
    # Two passes per page (L50, then L51), each with its sections.
    assert len(base['sections']) >= 2 and all(base['sections'])
    assert base == inv


def test_mirror_synth_scores_reads_the_given_grid(both_tier_state, tmp_path,
                                                  monkeypatch):
    """The mirror-tier synthesis reads the analysis grid: the helper takes
    the grid it is given (pre-A4 it took a literal '{mi}_pvpoke'), and both
    of its callers (the sections and the narrative) pass the analysis
    page mode."""
    from deep_dive_lib import render
    arrays = {'0_pvpoke': [1], f'0_{STRAT}': [2], '1_rank1': [3]}
    assert render._mirror_synth_scores(arrays, 0, STRAT) == [2]
    assert render._mirror_synth_scores(arrays, 0, 'pvpoke') == [1]
    assert render._mirror_synth_scores(arrays, 1, 'pvpoke') == [3]
    seen = []
    real = render._mirror_synth_scores

    def spy(score_arrays, moveset_idx, mode):
        seen.append(mode)
        return real(score_arrays, moveset_idx, mode)
    monkeypatch.setattr(render, '_mirror_synth_scores', spy)
    analysis_output(both_tier_state, tmp_path, monkeypatch)
    assert len(seen) >= 2 and set(seen) == {STRAT}


def test_builds_other_views_are_the_analysis_tier(both_tier_state):
    """The builds' 'holds in N of M views' counts run over the analysis
    tier's other grids only. MEASURED pre-fix shape: other_modes held the
    three other page modes, two of them PvPoke grids."""
    import deep_dive_builds as builds
    for amode, want in ((STRAT, ['pvpoke:nobait:pogodives']),
                        ('pvpoke', ['pvpoke:nobait'])):
        st = copy.deepcopy(both_tier_state)
        st['analysis_mode'] = amode
        ctx = builds.build_ctx(st, 0)
        assert ctx['mode'] == amode
        assert sorted(ctx['other_modes']) == want


def test_l51_pass_gets_the_analysis_tier_arrays(both_tier_bb_state, tmp_path,
                                                monkeypatch):
    """The L51 pass hands its analysis the analysis tier's L51 grids only
    (the L50 pass gets the page's arrays, which the page also embeds).
    MEASURED pre-A4: the L51 arrays held every page mode (24 per moveset
    here); the readers' own tier filter hides that from the output, so this
    pins the hand-off itself."""
    seen = []
    real = _REAL_GAS

    def spy(*a, **kw):
        seen.append(sorted(a[1]))
        return real(*a, **kw)
    monkeypatch.setattr(dd, 'generate_analysis_sections', spy)
    st = copy.deepcopy(both_tier_bb_state)
    st['html_path'] = str(tmp_path / 'page.html')
    st['split_movesets'] = False
    dd.render_dive_html(st)
    assert len(seen) == 2
    l50, l51 = seen
    assert sum(R.parse_policy(k.split('_', 1)[1]) == 'pvpoke'
               for k in l50) >= 4
    assert len(l51) >= 4
    assert all(R.parse_policy(k.split('_', 1)[1]) == 'pogodives'
               for k in l51)
