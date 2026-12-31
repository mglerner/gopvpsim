"""Tests for scripts/deep_dive_builds.py -- the ported BUILDS computation.

The module is a render-time port of two analysis scripts that live outside
the repo, under ``userdata/analysis/``:

- ``2026-09-15_spread_sets/spread_sets.py`` (the five set generators)
- ``2026-09-16_builds/builds_lattice.py`` (the intersection lattice and the
  2-3 builds selected from it)

Those two are the REFERENCE IMPLEMENTATION, and their per-blob JSON output is
the oracle here: a parity test reads ``*_builds.json`` and compares the
port's default-preset numbers against it field by field. That is an oracle
comparison (the numbers come from a separate program, run before this module
existed), not a tautology against arrays this code just built.

Three further kinds of test:

- Preset behaviour. The reference re-counts a selected build's guaranteed
  cells under two shield priors and asks whether the LEADING build changes
  (``summarize_builds.py``'s ``prior_flip``); that post-hoc computation is
  reproduced here over the port's own default-preset builds and pinned to the
  answers the reference JSONs give. The port goes further -- it RE-SELECTS
  under each preset -- so a second test pins that the re-selection really
  moves the primary where the re-count said the lead moves.
- A synthetic win cube where the preset MUST flip the primary. No blob, so it
  runs in the fast tier and fails on a weight vector that is being ignored.
- Determinism: two computations of one arm produce byte-identical payload
  JSON (the section embeds it, and two renders of one blob must be
  byte-identical).

Blob- and reference-reading tests are marked ``local_artifacts`` and skip
when the analysis store is not on the machine.
"""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / 'scripts'
SABLEYE_SHADOW = '20260911_005150_Sableye_great_shadow'
SABLEYE_PLAIN = '20260911_051621_Sableye_great'
MEDICHAM = '20260911_071541_Medicham_great'
MELMETAL = '20260910_190103_Melmetal_great'
# The other three blobs the 2026-09-21 mirror prototype measured.
MELMETAL_ULTRA = '20260913_093847_Melmetal_ultra'
AZUMARILL = '20260912_224739_Azumarill_great'
# The blob whose cohort quantiles ARE the grid's top attack.
MIMIKYU_ULTRA = '20260911_153453_Mimikyu_ultra'

from tests.conftest import pin_data_vintage, require_blob  # noqa: E402

# The blobs and the reference JSONs are September 2026 analysis; the builds
# computation reads rankings and the gamemaster live, so on a later data
# vintage these pins drift (6 red on the 2026-11-17 data, 9 after the
# December 2026 move update, all 33 green on this one).
_data_vintage = pin_data_vintage('e87448291')


def _load(name):
    if name in sys.modules:
        return sys.modules[name]
    sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / f'{name}.py')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


B = _load('deep_dive_brief')
D = _load('deep_dive_builds')

# The reference implementation's own output, written by builds_lattice.py.
_REF_DIRS = [REPO_ROOT / 'userdata' / 'analysis' / '2026-09-16_builds',
             REPO_ROOT.parent / 'gopvpsim' / 'userdata' / 'analysis'
             / '2026-09-16_builds']


def require_reference(slug):
    for d in _REF_DIRS:
        p = d / f'{slug}_builds.json'
        if p.exists():
            return json.loads(p.read_text())
    pytest.skip(f"{slug}_builds.json (reference output) is not on this machine")


def _arm(slug, arm=0):
    path = require_blob(f'{slug}.replay.pkl.gz')
    state = B.load_blob(str(path))
    facts = B.compute_brief(state, arm, str(path))
    return D.compute_builds(state, arm, facts=facts)


# ---------------------------------------------------------------------------
# 1. Parity with the reference implementation (default preset)
# ---------------------------------------------------------------------------

def _assert_reference_parity(slug, arm=0):
    ref = require_reference(slug)['arms'][arm]
    res = _arm(slug, arm)
    flat = res['presets'][D.PRESET_FLAT]
    assert res['n_decision_cells'] == ref['n_decision_cells']
    assert res['n_material_cells'] == ref['n_material_cells']
    assert ([(s['key'], s['name'], s['size'], s['n_guaranteed'],
              s['n_guaranteed_material']) for s in flat['lattice_sets']]
            == [(s['key'], s['name'], s['size'], s['n_guaranteed'],
                 s['n_guaranteed_material']) for s in ref['lattice_sets']])
    assert len(flat['builds']) == len(ref['builds'])
    for got, want in zip(flat['builds'], ref['builds']):
        assert got['role'] == want['role']
        assert got['combo'] == want['combo']
        assert got['size'] == want['size']
        assert got['n_guaranteed'] == want['n_guaranteed']
        assert got['n_guaranteed_material'] == want['n_guaranteed_material']
        assert got['rank1_in'] == want['rank1_in']
        assert got['most_winning_member']['iv'] == want['most_winning_member']['iv']
        assert got['most_winning_member']['wins'] == want['most_winning_member']['wins']
        assert got['description_shape'] == want['description_shape']
        if want['description'] is None:
            assert got['description'] is None
        else:
            assert got['description']['rule'] == want['description']['rule']
        # Under the default preset every weight is 1, so the weighted count
        # IS the plain one. A weighted count that drifted from it here would
        # mean the default preset stopped being the reference behaviour.
        assert got['n_guaranteed_weighted'] == want['n_guaranteed']
    return res, ref


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_reference_parity_shadow_sableye():
    """Shadow Sableye GL arm 0: 87 decision cells, best single set 42 cells,
    primary DEF = 61 spreads / 55 cells, fork = the 114-spread rectangle
    ``def >= 101.4 and HP >= 125`` (41 cells) holding stat-product rank-1."""
    res, ref = _assert_reference_parity(SABLEYE_SHADOW)
    flat = res['presets'][D.PRESET_FLAT]
    assert res['n_decision_cells'] == 87
    assert max(s['n_guaranteed'] for s in flat['lattice_sets']) == 42
    primary, fork = flat['builds'][0], flat['builds'][1]
    assert (primary['role'], primary['size'], primary['n_guaranteed']) == (
        'primary', 61, 55)
    assert (fork['role'], fork['size'], fork['n_guaranteed']) == ('fork', 114, 41)
    assert fork['description']['rule'] == 'def >= 101.4 and HP >= 125'
    assert fork['rank1_in'] and not primary['rank1_in']
    obj = flat['objectives']
    assert obj['rank1_iv'] == '0/15/15@49.5'
    # The grid's most-winning spread is in NEITHER build -- the fact the
    # section prints as the honest caveat under the builds table.
    assert obj['global_most_winning']['iv'] == '7/2/14@49.5'
    assert obj['global_most_winning']['wins'] == 382
    assert obj['global_most_winning_in'] == []


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_reference_parity_plain_sableye():
    """Plain Sableye GL arm 0: primary AD = 318 spreads / 43 cells under
    ``atk >= 125 and Def + 1.9*HP >= 345.067``; fork = the 170-spread box
    ``def >= 120 and HP >= 125``, holding rank-1 and the most-winning
    0/13/15@50 (362 matchups)."""
    res, ref = _assert_reference_parity(SABLEYE_PLAIN)
    flat = res['presets'][D.PRESET_FLAT]
    primary, fork = flat['builds'][0], flat['builds'][1]
    assert (primary['size'], primary['n_guaranteed']) == (318, 43)
    assert primary['description']['rule'] == 'atk >= 125 and Def + 1.9*HP >= 345.067'
    assert (fork['size'], fork['n_guaranteed']) == (170, 31)
    assert fork['description']['rule'] == 'def >= 120 and HP >= 125'
    assert fork['rank1_in']
    assert fork['most_winning_member']['iv'] == '0/13/15@50'
    assert fork['most_winning_member']['wins'] == 362


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_reference_parity_melmetal_every_arm():
    """Every arm of a four-moveset blob, not just the one the page opens on."""
    ref = require_reference(MELMETAL)
    assert len(ref['arms']) >= 4
    for arm in range(len(ref['arms'])):
        _assert_reference_parity(MELMETAL, arm)


# ---------------------------------------------------------------------------
# 2. The presets
# ---------------------------------------------------------------------------

def _lead(builds, keep):
    """``summarize_builds.py``'s ``lead``: the build guaranteeing the most
    cells once the scenarios outside ``keep`` are dropped from the count."""
    best, bi = -1, None
    for b in builds:
        v = sum(len(v) for k, v in b['guaranteed_by_scenario'].items()
                if keep is None or k in keep)
        if v > best:
            best, bi = v, b['combo']
    return bi


@pytest.mark.parametrize('slug,arm,flips_even,flips_one', [
    # Read off the reference JSONs with summarize_builds.py's own lead():
    # plain Sableye arm 0 flips under 1v1 only; Melmetal arm 1 flips under
    # both; Medicham's two arms flip under neither.
    (SABLEYE_PLAIN, 0, False, True),
    (MELMETAL, 1, True, True),
    (MEDICHAM, 0, False, False),
    (MEDICHAM, 1, False, False),
])
@pytest.mark.slow
@pytest.mark.local_artifacts
def test_reference_lead_flips_reproduce(slug, arm, flips_even, flips_one):
    """Re-counting the DEFAULT preset's builds under each prior gives the
    reference's own flip answers."""
    require_reference(slug)
    builds = _arm(slug, arm)['presets'][D.PRESET_FLAT]['builds']
    flat = _lead(builds, None)
    assert (_lead(builds, {'0v0', '1v1', '2v2'}) != flat) is flips_even
    assert (_lead(builds, {'1v1'}) != flat) is flips_one


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_preset_reselects_the_primary_where_the_recount_flips():
    """Plain Sableye arm 0: the 1v1 preset does not merely re-rank the
    default preset's two builds, it selects a DIFFERENT region as primary.

    The reference only re-counts; this module re-runs the whole lattice under
    the preset's weights, so the test pins the stronger property. A preset
    whose weight vector was ignored would return the same region here.
    """
    res = _arm(SABLEYE_PLAIN, 0)
    flat = res['presets'][D.PRESET_FLAT]['builds'][0]
    one = res['presets'][D.PRESET_ONE]['builds'][0]
    assert not np.array_equal(flat['_mask'], one['_mask'])
    assert one['n_guaranteed_weighted'] <= flat['n_guaranteed']
    # Under its own preset the selected primary leads on the weighted count.
    for b in res['presets'][D.PRESET_ONE]['builds'][1:]:
        assert one['n_guaranteed_weighted'] >= b['n_guaranteed_weighted']


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_every_preset_selects_builds_and_weights_only_its_scenarios():
    res = _arm(SABLEYE_SHADOW, 0)
    assert set(res['presets']) == set(D.PRESET_KEYS)
    labels = res['ctx']['scen_labels']
    for key, block in res['presets'].items():
        assert block['builds'], f"{key} selected no build"
        live = {labels[i] for i, w in enumerate(block['weights']) if w > 0}
        want = D.PRESET_SCENS[key]
        assert live == (set(labels) if want is None else set(want) & set(labels))
        for b in block['builds']:
            # A weighted count can never exceed the unweighted one: every
            # weight is 0 or 1.
            assert b['n_guaranteed_weighted'] <= b['n_guaranteed']


# ---------------------------------------------------------------------------
# 3. Synthetic cube: the preset MUST flip the primary
# ---------------------------------------------------------------------------

def _synthetic_ctx():
    """A 256-spread, 3-scenario, 4-opponent grid with two disjoint regions.

    Region L (the low half) wins six cells, all of them in scenarios 0v0 and
    2v2. Region H (the high half) wins four cells, all in 1v1. So the flat
    preset must lead with L and the 1v1-only preset with H, and a build
    selector that ignored its weight vector would return L for both.
    """
    n, n_sc, n_opp = 256, 3, 4
    atk = np.arange(n, dtype=np.float64)
    dfn = np.full(n, 100.0)
    hp = np.full(n, 120.0)
    low = atk < 128
    win = np.zeros((n, n_sc, n_opp), bool)
    # every cell is contested (some winners, some losers) and sits inside the
    # 2%-98% band, so all twelve are decision cells
    for oi in range(3):
        win[low, 0, oi] = True
        win[low, 2, oi] = True
    for oi in range(4):
        win[~low, 1, oi] = True
    # a sprinkle so no column is all-win / all-lose at the extremes
    win[0, 1, 3] = True
    win[n - 1, 0, 0] = True
    win2 = win.reshape(n, n_sc * n_opp)
    cells = []
    scen_labels = ['0v0', '1v1', '2v2']
    for si in range(n_sc):
        for oi in range(n_opp):
            k = si * n_opp + oi
            cells.append({'k': k, 'si': si, 'oi': oi,
                          'label': f'{scen_labels[si]} Opp{oi}',
                          'scenario': scen_labels[si], 'rank': 1 + oi,
                          'contested': True, 'degenerate': False, 'rep': True,
                          'wr': float(win2[:, k].mean())})
    planes = {'atk': atk, 'def': dfn, 'hp': hp}
    sp = atk * dfn * hp
    order = np.argsort(-sp, kind='stable')
    sp_rank = np.empty(n, int)
    sp_rank[order] = np.arange(1, n + 1)
    meta = np.zeros((n, 8))
    meta[:, 0] = np.arange(n) % 16
    meta[:, 3] = 50.0
    # Stand-in for the real ctx's mean battle score (build_ctx reads it off
    # the blob's score cube). Only its ARGMAX is load-bearing here -- it is
    # the section's "highest battle score" standout -- so a monotone
    # stand-in built from the same win cube is enough, and keeping the key
    # present is what stops this fixture drifting out of sync with
    # build_ctx's contract.
    avg_score = 500.0 + 50.0 * win2.astype(np.float64).mean(axis=1)
    return dict(win=win, win2=win2, planes=planes, atk=atk, dfn=dfn, hp=hp,
                sp=sp, sp_rank=sp_rank, n_iv=n, n_sc=n_sc, n_opp=n_opp,
                cells=cells, scen_labels=scen_labels, meta=meta,
                avg_score=avg_score, best_score=int(np.argmax(avg_score)),
                other_modes={}, names=[f'Opp{i}' for i in range(n_opp)],
                sc=D.Scanner(planes))


def test_synthetic_preset_flips_the_primary():
    ctx = _synthetic_ctx()
    sets = [{'name': 'L', 'generator': 'T', 'mask': ctx['atk'] < 128,
             'provenance': {}, 'aliases': []},
            {'name': 'H', 'generator': 'T', 'mask': ctx['atk'] >= 128,
             'provenance': {}, 'aliases': []}]
    frame = D.cell_frame(ctx)
    # Ten of the twelve columns are contested and inside the band; the two
    # 'Opp3' columns outside 1v1 are all-lose and are not decision cells.
    assert len(frame['cells']) == 10
    picks = {}
    for key in D.PRESET_KEYS:
        w = D.preset_weights(key, ctx['scen_labels'])
        L = D.arm_lattice(ctx, sets, frame, w)
        kept, _r1, _fi = D.select_builds(ctx, L)
        picks[key] = kept[0][1]['sets'][0]
    assert picks[D.PRESET_FLAT] == 'L'
    assert picks[D.PRESET_ONE] == 'H'
    # The even preset keeps 0v0 and 2v2, so it still leads with L; the test
    # would pass trivially if every preset agreed, which the 1v1 line rules out.
    assert picks[D.PRESET_EVEN] == 'L'


def test_preset_weights_are_zero_one_over_the_baked_scenarios():
    labels = ['0v0', '0v1', '1v1', '2v2']
    assert list(D.preset_weights(D.PRESET_FLAT, labels)) == [1, 1, 1, 1]
    assert list(D.preset_weights(D.PRESET_EVEN, labels)) == [1, 0, 1, 1]
    assert list(D.preset_weights(D.PRESET_ONE, labels)) == [0, 0, 1, 0]
    # A dive that baked no 1v1 leaves that preset with nothing to weight, and
    # the section must drop it rather than silently weight everything.
    assert not D.preset_is_live(D.PRESET_ONE, ['0v0', '2v2'])
    assert D.preset_is_live(D.PRESET_EVEN, ['0v0', '2v2'])


def test_cell_jaccard_is_unweighted_and_empty_safe():
    a = np.array([True, False, True])
    b = np.array([True, True, False])
    assert D.cell_jac(a, b) == pytest.approx(1 / 3)
    assert D.cell_jac(np.zeros(3, bool), np.zeros(3, bool)) == 0.0


# ---------------------------------------------------------------------------
# 4. Packing + payload
# ---------------------------------------------------------------------------

def test_pack_mask_is_lsb_first():
    import base64
    packed = D.pack_mask([True, False, True] + [False] * 5 + [True])
    assert base64.b64decode(packed) == bytes([0b00000101, 0b00000001])
    assert D.pack_mask([]) == ''


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_payload_is_deterministic_and_within_budget():
    res = _arm(SABLEYE_SHADOW, 0)
    blob = json.dumps(D.builds_payload(res, 0), sort_keys=True,
                      separators=(',', ':'))
    again = _arm(SABLEYE_SHADOW, 0)
    blob2 = json.dumps(D.builds_payload(again, 0), sort_keys=True,
                       separators=(',', ':'))
    assert blob == blob2
    # The render-time budget for this section, all three presets included.
    assert len(blob) < 60 * 1024, f"{len(blob)} bytes"


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_payload_regions_are_keyed_by_the_spreads_they_hold():
    """Two presets whose lattice letters mean different sets must not share a
    region entry, and a region two presets really do agree on must not be
    stored twice."""
    res = _arm(SABLEYE_SHADOW, 0)
    pay = D.builds_payload(res, 0)
    combos = {}
    for key in pay['presetKeys']:
        for col in pay['presets'][key]['cols']:
            combos.setdefault(col['combo'], set()).add(col['r'])
    # at least one combo string is reused across presets for DIFFERENT regions
    assert any(len(v) > 1 for v in combos.values()), (
        "no combo letter is reused across presets; the collision this keying "
        "exists to prevent cannot be observed on this blob")
    for key in pay['presetKeys']:
        for b in pay['presets'][key]['builds']:
            assert pay['regions'][b['region']]['mask'], (
                "a selected build's region carries no membership mask")
            assert pay['regions'][b['region']]['size'] == b['size']


# ---------------------------------------------------------------------------
# 5. The preset's own scale (2026-09-16 review)
#
# Everything the page prints about a build under a narrow preset has TWO
# possible denominators -- the scenarios the preset counts, and all nine --
# and the ranking used the first. The round-1 implementation picked the
# most-winning member on the second while plotting it on the first, and
# printed the second in the table with the first in the sentence under it.
# ---------------------------------------------------------------------------

def _synthetic_sets(ctx):
    return [{'name': 'L', 'generator': 'T', 'mask': ctx['atk'] < 128,
             'provenance': {}, 'aliases': []},
            {'name': 'H', 'generator': 'T', 'mask': ctx['atk'] >= 128,
             'provenance': {}, 'aliases': []}]


def synthetic_res():
    """A ``compute_builds``-shaped result over the synthetic cube.

    Blob-free, so the payload's field contract can be pinned in the fast
    tier and by tests/test_js_wire_contract.py, which reads the same shape
    the browser dereferences.
    """
    ctx = _synthetic_ctx()
    sets = _synthetic_sets(ctx)
    frame = D.cell_frame(ctx)
    presets = {k: D.run_preset(ctx, sets, frame, k) for k in D.PRESET_KEYS}
    sigs = {tuple((b['role'], b['_mask'].tobytes()) for b in p['builds'])
            for p in presets.values()}
    return dict(ctx=ctx, sets=sets, frame=frame, presets=presets,
                presets_identical=(len(sigs) == 1),
                n_decision_cells=len(frame['cells']),
                n_material_cells=int(frame['mat'].sum()),
                label='synthetic', arm=0)


def test_the_payload_carries_the_preset_scale_fields():
    """Named here against the BUILDER's output, not grepped out of the JS.

    tests/test_js_wire_contract.py scans the engine for the same names; a
    rename on either side then fails on one of the two.
    """
    pay = D.builds_payload(synthetic_res(), 0)
    assert set(pay['presetKeys']) == set(D.PRESET_KEYS)
    for key in pay['presetKeys']:
        block = pay['presets'][key]
        for field in ('nDecW', 'nDecWMat', 'tie', 'weights', 'scens',
                      'builds', 'cols', 'lattice', 'objectives'):
            assert field in block, (key, field)
        assert block['nDecW'] <= pay['nDecision']
        for b in block['builds']:
            for field in ('nG', 'nGw', 'nGmat', 'mostWinning', 'region',
                          'desc', 'rank1In'):
                assert field in b, (key, field)
            for field in ('iv', 'idx', 'wins', 'winsAll', 'den', 'spRank'):
                assert field in b['mostWinning'], (key, field)
            assert b['nGw'] <= b['nG']
        if block['objectives']:
            for field in ('winGap', 'winDen', 'cellGap', 'cellGapAll'):
                assert field in block['objectives'], (key, field)
    for col in pay['presets'][D.PRESET_ONE]['cols']:
        assert col['nGw'] <= col['nG']


def test_the_weighted_denominator_is_the_presets_own_cell_count():
    res = synthetic_res()
    labels = res['ctx']['scen_labels']
    for key, block in res['presets'].items():
        live = {labels[i] for i, w in enumerate(block['weights']) if w > 0}
        want = sum(1 for c in res['frame']['cells'] if c['scenario'] in live)
        assert block['n_decision_weighted'] == want, key
    # the 1v1 preset counts strictly fewer cells than the flat one, so the
    # two denominators are genuinely different numbers on this cube
    assert (res['presets'][D.PRESET_ONE]['n_decision_weighted']
            < res['presets'][D.PRESET_FLAT]['n_decision_weighted'])


def test_a_ruleless_build_carries_an_iv_envelope_that_holds_its_members():
    """The envelope is printed instead of a bare "list of N spreads"; it must
    contain every member and own up to what else is inside it."""
    res = synthetic_res()
    seen = 0
    for block in res['presets'].values():
        for b in block['builds']:
            if b['description'] is not None:
                assert b['iv_envelope'] is None
                continue
            seen += 1
            env = b['iv_envelope']
            assert env and env['n_box'] >= b['size']
            assert env['n_outside'] == env['n_box'] - b['size']
            for ax, col in (('atk', 0), ('def', 1), ('hp', 2)):
                v = res['ctx']['meta'][b['_mask'], col]
                assert env[ax][0] == int(v.min())
                assert env[ax][1] == int(v.max())
    # positive control: this cube does produce at least one describable build
    assert any(b['description'] is not None
               for block in res['presets'].values() for b in block['builds'])


def test_display_rule_spells_one_stat_one_way_and_never_truncates():
    """Page spelling only -- the `rule` field itself stays byte-identical to
    the reference implementation's, which the parity tests compare."""
    assert (D.display_rule('atk >= 125 and Def + 1.9*HP >= 345.067')
            == 'Atk >= 125.00 and Def + 1.9*HP >= 345.067')
    assert (D.display_rule('def >= 101.4 and HP >= 125')
            == 'Def >= 101.40 and HP >= 125')
    # a threshold that needs three places keeps them: print_thr chose the
    # shortest decimal that selects exactly the same spreads
    assert D.display_rule('atk >= 148.125') == 'Atk >= 148.125'
    # HP is an integer stat and the fact strip has always printed it as one
    assert D.display_rule('hp >= 143') == 'HP >= 143'
    # the step count is not a threshold
    assert (D.display_rule('atk >= 150.24 and Def >= d(HP) [4 steps]')
            == 'Atk >= 150.24 and Def >= d(HP) [4 steps]')


def test_the_cluster_set_label_uses_the_clusters_sections_own_name():
    """The Matchup clusters section names its clusters C0..C(K-1); an
    off-by-one relabelling pointed the UpSet row "matchup cluster 5" at what
    that section calls C4 (2026-09-16 review)."""
    assert D.set_short_label('S1 1v0 cluster 4') == 'matchup cluster C4 (1v0)'
    assert D.set_short_label('S1 1v0 cluster 0') == 'matchup cluster C0 (1v0)'


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_the_most_winning_member_is_the_highest_point_of_its_own_build():
    """Picked on the PRESET-weighted win count -- the section plot's y axis.

    Pre-fix the member was the all-nine argmax while the plot drew the
    weighted count, so Shadow Sableye's 1v1 primary marked 8/7/5@50 at 38
    weighted wins while 11/4/4@49.5 of the same build reached 39, and the
    legend asserted something the plot contradicted.
    """
    res = _arm(SABLEYE_SHADOW, 0)
    ctx = res['ctx']
    for key, block in res['presets'].items():
        w = D.preset_weights(key, ctx['scen_labels'])
        wsum = D.weighted_wins(ctx, w)
        den = int(w.sum()) * ctx['n_opp']
        for b in block['builds']:
            mw = b['most_winning_member']
            assert mw['wins'] == int(wsum[b['_mask']].max()), (key, b['role'])
            assert int(wsum[mw['idx']]) == mw['wins']
            assert mw['denominator'] == den
    one = res['presets'][D.PRESET_ONE]['builds'][0]['most_winning_member']
    assert (one['iv'], one['wins'], one['denominator']) == ('11/4/4@49.5', 39, 76)
    # the all-nine choice this replaced is still carried, and is a DIFFERENT
    # spread here -- so the test would pass trivially if they coincided
    assert one['wins_all'] != res['presets'][D.PRESET_FLAT]['builds'][0][
        'most_winning_member']['wins']


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_a_shared_lead_is_reported_as_a_tie():
    """Under a narrow preset the primary is usually a tie-break, not a
    dominant region, and a page printing only the winner reads as though one
    region dominated."""
    res = _arm(SABLEYE_SHADOW, 0)
    assert res['presets'][D.PRESET_ONE]['top_tie'] == {
        'n': 9, 'weighted': 13, 'by': 'size', 'size': 292}
    assert res['presets'][D.PRESET_EVEN]['top_tie']['weighted'] == 29
    # recomputed independently from the lattice each preset ran
    for key, block in res['presets'].items():
        tie, top = block['top_tie'], block['inters'][0]
        n = sum(1 for d in block['inters'] if d['wg'] == top['wg'])
        assert (tie['n'] if tie else 1) == n, key
        if tie:
            assert tie['weighted'] == int(round(top['wg']))


# ---------------------------------------------------------------------------
# 5. The mirror-slayer cohort (round 11, 2026-09-22)
# ---------------------------------------------------------------------------
# The numbers below are RE-DERIVED from the blobs, not copied: the 2026-09-21
# prototype (userdata/analysis/2026-09-21_mirror_proto/report.md) measured the
# same four blobs and its JSONs are the cross-check, not the source. Where the
# two differ the difference is recorded in the test that finds it -- see
# test_the_grid_count_is_strict_on_the_raw_attack and
# test_spearman_shares_the_ranks_of_tied_values.


def _mirror(slug, arm=0, preset=None):
    res = _arm(slug, arm)
    return res, res['mirror'][preset or D.PRESET_FLAT]


def test_spearman_shares_the_ranks_of_tied_values():
    """Averaged ranks, not ordinal ones.

    The prototype's ``_spearman`` was ``np.argsort(np.argsort(x))``, which
    breaks ties by ARRAY POSITION. On surfaces like these -- the mirror rate
    takes 31 distinct values over 4096 spreads and the win count takes ten --
    that is not Spearman's rho at all: it reports a number that changes when
    the rows are permuted. Pinned here as permutation invariance, which the
    ordinal version fails and the averaged-rank one cannot.
    """
    x = np.array([1.0, 1.0, 1.0, 2.0, 2.0, 3.0])
    y = np.array([0.0, 1.0, 1.0, 1.0, 2.0, 2.0])
    base = D.spearman(x, y)
    rng = np.random.default_rng(7)
    for _ in range(5):
        p = rng.permutation(len(x))
        assert D.spearman(x[p], y[p]) == pytest.approx(base)
    # Monotone data is rho = 1 either way; the tie handling is what differs.
    assert D.spearman(np.arange(5.0), np.arange(5.0) * 3) == pytest.approx(1.0)
    assert D.spearman(np.arange(5.0), -np.arange(5.0)) == pytest.approx(-1.0)
    assert D.spearman(np.ones(4), np.arange(4.0)) is None


def test_mirror_split_needs_a_real_gap_and_two_real_sides():
    """One outlier is not a split cohort."""
    assert D.mirror_split([1, 1, 1, 2, 9, 9, 9, 10])['n_lo'] == 4
    # A big gap with one member past it -- Melmetal Ultra's 162.80 -- is not.
    assert D.mirror_split([1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 9]) is None
    # An even ramp has no gap worth naming.
    assert D.mirror_split(list(range(10))) is None


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_melmetal_great_cmp_quantiles():
    """Re-derived from the blob. Cross-checks the prototype's Melmetal GL
    table: a_50 = 125.17, a_75 = 125.70, 46 and 20 grid spreads strict, no
    build member clearing a_50, the closest at 124.12."""
    res, mf = _mirror(MELMETAL)
    c50, c75 = mf['cmp']
    assert (c50['q'], c75['q']) == (0.50, 0.75)
    assert round(c50['T'], 2) == 125.17
    assert round(c75['T'], 2) == 125.70
    assert (c50['n_grid_strict'], c75['n_grid_strict']) == (46, 20)
    # The tie-inclusive counts deep_dive_slayer._cmp_pct would report.
    assert (c50['n_grid_ties'], c75['n_grid_ties']) == (87, 46)
    assert mf['n_final'] == 30 and mf['n_pairs'] == 25
    # n_pairs is the number of opponents each spread was actually SCORED
    # against -- the deduped set of the round that produced ``all_scores`` --
    # and it is the denominator of the rate surface. It is NOT the number of
    # distinct stat profiles in the final cohort, which is 22 here: the
    # prototype's report glosses the two as one number and they differ.
    assert mf['n_profiles'] == 22
    assert mf['tilt'] == 'atk' and mf['split'] is None
    assert mf['sp_rank_med'] == 1854
    assert [b['size'] for b in mf['builds']] == [55, 64]
    assert [b['n_clear'] for b in mf['builds']] == [[0, 0], [0, 0]]
    assert round(max(b['atk_max'] for b in mf['builds']), 2) == 124.12
    # Re-derived a second way: the cohort attacks straight off the blob.
    atks = sorted(float(s['atk'])
                  for s in res['ctx']['state']['slayer_iter_result']['final'])
    assert round(atks[14], 2) == 125.17        # nearest-rank 50th of 30
    assert round(atks[22], 2) == 125.70        # nearest-rank 75th of 30
    assert int((res['ctx']['atk'] > atks[14]).sum()) == 46
    # Why the block prints ``line`` and not the threshold itself: the grid's
    # attack values sit about 0.002 apart, so the ROUNDED threshold is not a
    # selector for it -- "> 125.17" holds 87 spreads where "> 125.174318"
    # holds 46. ``line`` is the lowest grid attack above the threshold, so
    # ``>= line`` is exactly ``> T``.
    assert int((res['ctx']['atk'] > round(atks[14], 2)).sum()) == 87
    assert int((res['ctx']['atk'] >= c50['line']).sum()) == 46
    assert float(f"{c50['line']:.{c50['line_dp']}f}") <= c50['line']
    # The second measured disagreement with the prototype. Its report gives
    # Spearman -0.045 and Pearson +0.043 for this pair; the PEARSON agrees
    # here to four places, which localises the difference to the rank
    # function -- see test_spearman_shares_the_ranks_of_tied_values.
    assert mf['spearman'] == pytest.approx(0.0834, abs=5e-4)
    ois = [m['oi'] for m in mf['opponents']]
    ks = [si * res['ctx']['n_opp'] + oi
          for si in range(res['ctx']['n_sc']) for oi in ois]
    wins = res['ctx']['win2'][:, ks].sum(axis=1).astype(float)
    rate = D.mirror_surface(res['ctx'])['rate']
    ok = np.isfinite(rate)
    pearson = float(np.corrcoef(rate[ok], wins[ok])[0, 1])
    assert pearson == pytest.approx(0.0426, abs=5e-4)


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_the_grid_count_is_strict_on_the_raw_attack():
    """Melmetal Ultra a_75: 2035 spreads, not the prototype's 1984.

    The prototype rounded BOTH sides to 2 dp before comparing
    (``np.round(ctx['atk'], 2) > round(need, 2)``), which drops the 51
    spreads whose attack is above 158.0302568 and still prints as 158.03.
    ``battle.BattlePokemon.cmp_atk`` is the raw float, so the engine gives
    those 51 the priority and the rounded count understates it.
    """
    res, mf = _mirror(MELMETAL_ULTRA)
    c50, c75 = mf['cmp']
    assert round(c50['T'], 2) == 156.79
    assert c50['n_grid_strict'] == 2891          # agrees with the prototype
    assert round(c75['T'], 2) == 158.03
    assert c75['n_grid_strict'] == 2035          # prototype said 1984
    atk = res['ctx']['atk']
    rounded = int((np.round(atk, 2) > round(c75['T'], 2)).sum())
    assert rounded == 1984 and c75['n_grid_strict'] - rounded == 51


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_melmetal_ultra_fork_clears_both_thresholds_with_every_member():
    """The one page in the study where the CMP line SPLITS the builds."""
    _res, mf = _mirror(MELMETAL_ULTRA)
    assert mf['tilt'] == 'bulk' and mf['sp_rank_med'] == 193
    by_role = {b['role']: b for b in mf['builds']}
    assert by_role['fork']['size'] == 113
    assert by_role['fork']['n_clear'] == [113, 113]
    assert by_role['primary']['n_clear'] == [0, 0]
    assert by_role['rank1']['n_clear'] == [0, 0]


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_shadow_sableye_mirror_covers_both_forms():
    """A shadow focal's mirror is BOTH pool entries, and the cohort is
    split in two -- which is why it is not called attack-first."""
    res, mf = _mirror(SABLEYE_SHADOW)
    assert [o['name'] for o in mf['opponents']] == ['Sableye (Shadow)',
                                                    'Sableye']
    assert {c['name'] for c in mf['cells']} == {'Sableye (Shadow)', 'Sableye'}
    c50 = mf['cmp'][0]
    assert round(c50['T'], 2) == 155.90
    assert c50['n_grid_strict'] == 9
    assert mf['tilt'] == 'atk'          # the median alone says attack-first
    assert mf['split'] == {'n_lo': 12, 'n_hi': 18,
                           'lo_lo': pytest.approx(141.755758, abs=1e-5),
                           'lo_hi': pytest.approx(143.907838, abs=1e-5),
                           'hi_lo': pytest.approx(155.900158, abs=1e-5),
                           'hi_hi': pytest.approx(156.836158, abs=1e-5)}
    assert mf['l51_is_l50'] is False


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_azumarill_builds_lose_priority_to_every_cohort_member():
    """The builds top out BELOW the cohort's floor, while half the grid
    clears its median. Both halves are what the block says out loud."""
    _res, mf = _mirror(AZUMARILL)
    c50 = mf['cmp'][0]
    assert round(c50['T'], 2) == 96.27
    assert c50['n_grid_strict'] == 2091
    assert max(b['atk_max'] for b in mf['builds']) < mf['atk_lo']
    assert round(max(b['atk_max'] for b in mf['builds']), 2) == 95.28
    assert round(mf['atk_lo'], 2) == 96.13


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_the_l51_cohort_is_the_l50_object_on_most_blobs():
    """Identity, not equality: ``mirror_surface(level='l51')`` silently
    returns the L50 surface wherever the bake stored one object under both
    keys, which is two of the four prototype blobs."""
    for slug, same in ((MELMETAL, True), (MELMETAL_ULTRA, True),
                       (SABLEYE_SHADOW, False), (AZUMARILL, False)):
        res = _arm(slug)
        state = res['ctx']['state']
        assert (state['slayer_iter_result_l51']
                is state['slayer_iter_result']) is same, slug
        assert res['mirror'][D.PRESET_FLAT]['l51_is_l50'] is same, slug
        if same:
            s50 = D.mirror_surface(res['ctx'], level='l50')
            s51 = D.mirror_surface(res['ctx'], level='l51')
            assert np.array_equal(s50['rate'], s51['rate'], equal_nan=True)


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_a_cohort_quantile_can_be_the_grids_own_top_attack():
    """Mimikyu Ultra: both quantiles are 161.33759808, which IS the grid
    maximum, so nothing a reader can build out-prioritises half the cohort.

    Pre-fix the renderer formatted ``line`` unconditionally and raised
    TypeError on the None, taking the whole section off every Mimikyu Ultra
    file (it surfaced through the best-buddy render test, not through the
    four prototype blobs, none of which has this shape).
    """
    res = _arm(MIMIKYU_ULTRA)
    mf = res['mirror'][D.PRESET_FLAT]
    atk = res['ctx']['atk']
    for row in mf['cmp']:
        assert row['T'] == pytest.approx(float(atk.max()))
        assert row['line'] is None and row['line_printed'] is None
        assert row['n_grid_strict'] == 0
        assert row['n_grid_ties'] > 0
    assert D.mirror_payload(res) is None


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_no_cohort_and_no_mirror_cell_each_switch_the_block_off():
    """The absence pin, both gates, on a blob that HAS a mirror block.

    Pre-gate the renderer would have printed a cohort sentence with no
    cohort behind it, and a CMP line about a matchup the IV choice does not
    decide.
    """
    res = _arm(MELMETAL)
    ctx, frame = res['ctx'], res['frame']
    block = res['presets'][D.PRESET_FLAT]
    assert D.mirror_facts(ctx, frame, block) is not None      # the control
    # (c) no baked cohort: a blob dived without --mirror-slayer.
    state = ctx['state']
    kept = state.pop('slayer_iter_result')
    try:
        assert D.mirror_facts(ctx, frame, block) is None
    finally:
        state['slayer_iter_result'] = kept
    # (b) the mirror is in the pool but decides nothing: no decision cell
    # carries it.
    ois = {m['oi'] for m in D.mirror_opponents(ctx)}
    assert ois
    bare = dict(frame, cells=[c for c in frame['cells'] if c['oi'] not in ois])
    assert len(bare['cells']) < len(frame['cells'])
    assert D.mirror_facts(ctx, bare, block) is None


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_mirror_payload_is_one_mask_and_three_scalars():
    """The plot's extra trace costs a packed mask, not a member list, and
    starts switched off where no build reaches the threshold."""
    res = _arm(MELMETAL)
    pay = D.mirror_payload(res)
    assert set(pay) == {'cut', 'n', 'on', 'mask'}
    assert pay['n'] == 46 and pay['on'] is False
    assert len(pay['mask']) == 684          # 4096 bits, base64
    assert len(json.dumps(pay)) < 800
    mf = res['mirror'][D.PRESET_FLAT]
    assert int(mf['clear50'].sum()) == pay['n']
    # The cut is a valid >= selector for exactly those spreads.
    assert int((res['ctx']['atk'] >= float(pay['cut'])).sum()) == pay['n']
    assert D.mirror_payload({}) is None


def test_a_printed_threshold_keeps_every_digit_print_thr_chose():
    # Shadow Golisopod Ultra, 2026-12-31: the floor 144.47985... needs four
    # decimals (144.47 lets other spreads in), and "%g" keeps six
    # SIGNIFICANT digits, so the rule printed "def >= 144.48" (pre-fix)
    # beside "fits exactly" and missed 11 of the build's 279 members.
    vals = np.array([144.4795, 144.47985697199837, 144.4801, 150.0])
    t = 144.47985697199837
    p, dp = D.print_thr(t, vals, '>=')
    assert (p, dp) == (144.4798, 4)
    planes = {'def': vals, 'hp': np.array([135.0, 135.0, 136.0, 137.0])}
    text = D.rule_str([('def', '>=', t), ('hp', '>=', 135.0)], planes)
    assert text == 'def >= 144.4798 and HP >= 135'
    printed = float(text.split()[2])
    assert ((vals >= printed) == (vals >= t)).all()
    assert not ((vals >= 144.48) == (vals >= t)).all()   # what %g printed
    # the page's two-decimal padding keeps the digits too
    assert D.display_rule(text) == 'Def >= 144.4798 and HP >= 135'
    # short thresholds print as before
    assert [D.thr_text(x) for x in (125.0, 101.4, 150.24)] == [
        '125', '101.4', '150.24']
