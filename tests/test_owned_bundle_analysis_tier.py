"""gobattlekit inputs on the dive's analysis tier (PLAN2 A5, CRITIQUE2 fix 15).

* ``export_owned_breakdown_bundle`` reads moveset 0 on the page's analysis
  mode (``DATA.analysisMode``): on a page analysed on the PoGoDives strat
  it exports ``0_pvpoke:pogodives``. Pre-fix it took the first key ending
  ``_pvpoke`` on every page, so ``0_pvpoke`` (the PvPoke tier) here.
* ``owned_breakdown.won_set`` takes a ``tier``. Pre-fix it had no such
  argument (TypeError) and always simmed ``pvpoke_dp`` on both seats.
* The two blob fields gobattlekit's ``export_thresholds.py`` reads,
  ``slayer_iter_result['resolved_anchors']`` and
  ``moveset_data[0]['meta']``, keep their schema on a strat-analysis blob
  (values may move with the tier; D2).
"""
import base64
import copy
import gzip
import importlib.util
import struct
from pathlib import Path

import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()                       # puts scripts/ on sys.path
import owned_breakdown as OB                # noqa: E402
from deep_dive_lib.sweep import tier_policies  # noqa: E402

from gopvpsim.battle import pogodives_dp, simulate  # noqa: E402
from gopvpsim.data import get_default_moveset  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    'export_owned_breakdown_bundle',
    ROOT / 'scripts' / 'export_owned_breakdown_bundle.py')
EX = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(EX)


# ---------------------------------------------------------------------------
# grid_key on synthetic DATA (fast)
# ---------------------------------------------------------------------------

BOTH = ['pvpoke', 'pvpoke:pogodives', 'pvpoke:nobait',
        'pvpoke:nobait:pogodives']


def _sgz(modes, n_ms=2):
    return {f'{i}_{m}': '' for i in range(n_ms) for m in modes}


def test_grid_key_follows_the_analysis_mode():
    sgz = _sgz(BOTH)
    strat = {'oppIvModes': BOTH, 'analysisMode': 'pvpoke:pogodives'}
    pv = {'oppIvModes': BOTH, 'analysisMode': 'pvpoke'}
    assert EX.grid_key(strat, sgz) == '0_pvpoke:pogodives'
    assert EX.grid_key(pv, sgz) == '0_pvpoke'
    # a single-tier page carries no analysisMode: the old rule
    assert EX.grid_key({'oppIvModes': BOTH[::2]}, _sgz(BOTH[::2])) == '0_pvpoke'
    assert EX.grid_key({}, _sgz(['pvpoke:nobait'])) == '0_pvpoke:nobait'


def test_grid_key_never_leaves_the_analysis_tier():
    """A bait-off strat page bakes no ``pvpoke:pogodives`` grid: the key is
    the first baked mode of the strat tier, not the PvPoke ``_pvpoke`` key."""
    modes = ['pvpoke:nobait', 'pvpoke:nobait:pogodives']
    data = {'oppIvModes': modes, 'analysisMode': 'pvpoke:pogodives'}
    assert EX.grid_key(data, _sgz(modes)) == '0_pvpoke:nobait:pogodives'


# ---------------------------------------------------------------------------
# A real strat-analysis page (tests/conftest.py both_tier_state: Malamar GL)
# ---------------------------------------------------------------------------

def _render(state, tmp_path):
    st = copy.deepcopy(state)
    tmp_path.mkdir(parents=True, exist_ok=True)
    st['html_path'] = str(tmp_path / 'index.html')
    st['split_movesets'] = False
    st['card_path'] = None
    st.pop('replay_blob_path', None)        # no which-build pass: faster
    dd.render_dive_html(st)
    return st['html_path']


@pytest.fixture(scope='module')
def strat_page(both_tier_state, tmp_path_factory):
    """The Malamar page with spread 0 winning every strat cell. On this
    subset the two tiers' bundles happen to agree (MEASURED: the tiers'
    grids differ, but not in an even-shield cell the rank-1 spread wins),
    so one strat edit makes the grid choice visible in the bundle."""
    st = copy.deepcopy(both_tier_state)
    assert st['analysis_mode'] == 'pvpoke:pogodives'
    g = st['moveset_data'][0]['scores']['pvpoke:pogodives']
    blk = len(st['shield_scenarios']) * len(st['opponent_names'])
    g[:blk] = [1000] * blk
    return _render(st, tmp_path_factory.mktemp('a5_strat'))


def _drops_from(path, key):
    """The bundle's per-IV drops recomputed from one named grid."""
    data, sgz = EX.parse_dive(path)
    raw = gzip.decompress(base64.b64decode(sgz[key]))
    scores = struct.unpack(f'<{len(raw) // 2}H', raw)
    nO, nS = data['nOpponents'], data['nScenarios']
    even = [si for si, sc in enumerate(data['scenarios'])
            if tuple(sc) in EX.EVEN]

    def winset(iv):
        b = iv * nS * nO
        return {(oi, si) for si in even for oi in range(nO)
                if scores[b + si * nO + oi] > 500}
    ref = winset(data['rank1RefIvIdx'])
    return {iv: ref - winset(iv) for iv in range(data['nIvs'])
            if ref - winset(iv)}


def test_bundle_reads_the_strat_grid_on_a_strat_analysis_page(strat_page):
    data, sgz = EX.parse_dive(strat_page)
    assert data['analysisMode'] == 'pvpoke:pogodives'
    *_, lost = EX._lost_cells(strat_page)
    strat = _drops_from(strat_page, '0_pvpoke:pogodives')
    pv = _drops_from(strat_page, '0_pvpoke')
    # pre-fix: lost == pv (the bundle read '0_pvpoke', the first key
    # ending _pvpoke)
    assert lost == strat
    assert EX.grid_key(data, sgz) == '0_pvpoke:pogodives'
    # non-trivial: spread 0 gives something up on PvPoke play only
    assert strat and 0 in pv and 0 not in strat
    drops = EX.breakdown_from_dive(strat_page)[2]['drops']
    assert drops and '4/14/14' not in drops        # spread 0


def test_bundle_stays_on_pvpoke_for_a_pvpoke_analysis_page(both_tier_state,
                                                           tmp_path):
    st = copy.deepcopy(both_tier_state)
    st['analysis_mode'] = 'pvpoke'
    page = _render(st, tmp_path)
    data, sgz = EX.parse_dive(page)
    assert data['analysisMode'] == 'pvpoke'
    assert EX.grid_key(data, sgz) == '0_pvpoke'


def test_gobattlekit_blob_fields_keep_their_schema(both_tier_state):
    """What ``export_thresholds.py`` reads from a strat-analysis blob."""
    blob = dd.load_replay_state(both_tier_state['replay_blob_path'])
    assert blob['analysis_mode'] == 'pvpoke:pogodives'
    anchors = (blob.get('slayer_iter_result') or {}).get('resolved_anchors')
    assert anchors and len(anchors) >= 50      # MEASURED 319 on this dive
    for a in anchors:
        assert isinstance(a.parent, str) and a.target_stat in ('atk', 'def')
        assert isinstance(a.threshold_value, float)
        assert isinstance(a.strict, bool)
        assert a.opponent is None or isinstance(a.opponent, str)
    meta = blob['moveset_data'][0]['meta']
    assert len(meta) >= 40                      # 48 spreads on this subset
    for row in meta:
        a, d, s, level, cp, atk, deff, hp = row
        assert all(isinstance(v, int) for v in (a, d, s, cp, hp))
        assert all(isinstance(v, float) for v in (level, atk, deff))


# ---------------------------------------------------------------------------
# owned_breakdown.won_set takes a tier (fast: 36 sims)
# ---------------------------------------------------------------------------

def _opps():
    out = []
    for name in ('Malamar', 'Azumarill', 'Medicham', 'Lanturn'):
        f, c = get_default_moveset(name, league='great')
        out.append({'display': name, 'base': name, 'shadow': False,
                    'fast': f, 'charged': list(c)})
    return out


def test_won_set_tier():
    f, c = get_default_moveset('Malamar', league='great')
    opps = _opps()
    args = ('Malamar', f, list(c), (4, 15, 15), False, opps, 'great',
            50.0, 50.0)
    pv = OB.won_set(*args)
    assert OB.won_set(*args, tier='pvpoke') == pv
    st = OB.won_set(*args, tier='pogodives')      # pre-fix: TypeError
    # MEASURED: the strat adds Medicham 1-1 for Malamar 4/15/15
    assert ('Medicham', (1, 1)) in st - pv
    # the tier is the policy on BOTH seats (sweep.tier_policies)
    assert tier_policies('pogodives', True) == (pogodives_dp, pogodives_dp)
    want = set()
    for o in opps:
        for shf, sho in OB.EVEN_SHIELDS:
            bp0, _ = OB.make_bp('Malamar', f, list(c), (4, 15, 15), shf,
                                'great', False, 50.0)
            bp1, _ = OB.make_bp(o['base'], o['fast'], o['charged'],
                                (15, 15, 15), sho, 'great', False, 50.0)
            r = simulate(bp0, bp1, charged_policy_0=pogodives_dp,
                         charged_policy_1=pogodives_dp)
            if r.pvpoke_score(0) > r.pvpoke_score(1):
                want.add((o['display'], (shf, sho)))
    assert st == want
