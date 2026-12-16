"""The reference-moveset, base-form and best-buddy (L51) sweeps run as one
batch per loop (PLAN2 A8; CRITIQUE2 F2 and fix 4).

Each loop used to call ``iv_sweep`` once per mode. Sequential calls never
pair, so on a ``--policy both`` dive every strat-tier sweep there simmed
every cell its PvPoke twin simmed: a full second tier (MEASURED in
CRITIQUE2 on the Cramorant UL log: the strat L51 sweeps alone were 31% of
the dive's wall). ``deep_dive._mode_sweeps`` runs a loop's calls as one
``sweep.iv_sweep_batch``, so each strat mode forms a quad with its PvPoke
twin (``sweep._quad_pair``) and re-sims only the cells the tier probe
flags. The base-form census, which only the analysis reads, sweeps only
the analysis tier's modes (``rendering.analysis_modes``).

Values do not move: the batch returns what sequential ``iv_sweep`` calls
return (scores, energy, meta, and the metric planes when captured),
including the L51 ``iv_subset`` path, whose sweep covers only the IVs
whose level moves and is spliced into the L50 planes (``_splice_rows``).
"""
import pytest

from tests.conftest import _capture_dive_state, load_deep_dive

dd = load_deep_dive()                    # puts scripts/ on sys.path
from deep_dive_lib import sweep as S     # noqa: E402

LEAGUE = 'great'
NINE = [(a, b) for a in range(3) for b in range(3)]
TIER_MODES = ['pvpoke', 'pvpoke:pogodives', 'pvpoke:nobait',
              'pvpoke:nobait:pogodives']


@pytest.fixture(autouse=True)
def _workers_read_the_pinned_cache(monkeypatch):
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


def test_splice_rows_replaces_only_the_moved_rows():
    full = list(range(12))                       # 4 IVs x 3 cells
    got = dd._splice_rows(full, [-1, -2, -3, -4, -5, -6], [1, 3], 3)
    assert got == [0, 1, 2, -1, -2, -3, 6, 7, 8, -4, -5, -6]
    assert full == list(range(12))               # input not changed


def _l51_subset_calls(capture_metrics=False):
    """A best-buddy pass's calls for shadow Wooper GL (every IV of the
    13/13/13 floor climbs to L51), as the dive builds them: the moved IVs
    only, no column memo, both tiers and both bait modes."""
    from gopvpsim.data import get_default_moveset
    opps = ['Azumarill', 'Medicham', 'Lanturn']
    msets = [(f, list(c)) for f, c in
             (get_default_moveset(o, LEAGUE) for o in opps)]
    l50 = S.compute_iv_metadata('Wooper', LEAGUE, True, iv_floor=(13, 13, 13))
    l51 = S.compute_iv_metadata('Wooper', LEAGUE, True, iv_floor=(13, 13, 13),
                                focal_max_level=51)
    moved = [i for i, (a, b) in enumerate(zip(l50, l51))
             if a['level'] != b['level']][::3]
    assert len(moved) >= 5
    return dd._mode_calls(
        TIER_MODES, species='Wooper', fast_id='MUD_SHOT',
        charged_ids=['DIG', 'MUD_BOMB'], league=LEAGUE, shadow=True,
        opponents=opps, opp_movesets=msets, shield_scenarios=NINE,
        focal_max_level=51, capture_energy=True,
        capture_metrics=capture_metrics, iv_subset=moved,
        iv_floor=(13, 13, 13), use_sweep_cache=False, column_memo=None,
        want_results=capture_metrics)


def test_mode_sweeps_equal_sequential_and_share_the_strat_tier():
    """FAST proof of both halves on the L51 subset path. Batch ==
    sequential ``iv_sweep`` per mode: scores, energy, meta, and every
    metric plane (``capture_metrics``, read from the per-IV results).
    Counted sims: sequential, each strat sweep sims exactly what its
    PvPoke twin sims (the pre-fix loops); batched, the strat bait sweep
    re-sims only probe-flagged cells, banded below half of the PvPoke bait
    sweep's (MEASURED here: the batched strat sweeps re-sim a few percent;
    on the dive-level Wooper run, L51 strat 108 vs PvPoke 9,786 sims)."""
    calls = _l51_subset_calls(capture_metrics=True)
    want = [S.iv_sweep(**kw) for kw in calls]
    got = dd._mode_sweeps(calls, 'L51')
    full = S.iv_sweep_batch(calls)
    for k, (w, g, f) in enumerate(zip(want, got, full)):
        assert g[1:] == (w[2], w[3], w[4]), TIER_MODES[k]
        assert f[2:] == w[2:], TIER_MODES[k]
        assert len(w[0]) == len(f[0]) and w[0] == f[0], TIER_MODES[k]
    # the metric planes are present (non-trivial) and compared above
    assert all('per_opp_won' in r for r in want[0][0])
    # pre-fix: sequential strat sweeps cost a full tier
    n_seq = [w[1] for w in want]
    assert n_seq[1] == n_seq[0] > 0 and n_seq[3] == n_seq[2] > 0
    n_pv, n_t = got[0][0], got[1][0]
    assert n_pv == n_seq[0]
    assert n_t < 0.5 * n_pv, (n_pv, n_t)


def _recording(monkeypatch):
    """Wrap the dive's ``iv_sweep`` and ``sweep.iv_sweep_batch`` to record
    (call keywords, n_sims) of every sweep, on any revision of the dive."""
    seen = []
    real_one, real_batch = dd.iv_sweep, S.iv_sweep_batch

    def one(*a, **kw):
        r = real_one(*a, **kw)
        names = ('species', 'fast_id', 'charged_ids', 'league', 'shadow',
                 'opponents', 'opp_movesets', 'shield_scenarios')
        seen.append((dict(zip(names, a), **kw), r[1]))
        return r

    def batch(calls, take=None):
        takes = (list(take) if isinstance(take, (list, tuple))
                 else [take or (lambda r: r)] * len(calls))

        def rec(kw, tk):
            def f(r):
                seen.append((kw, r[1]))
                return tk(r)
            return f
        return real_batch(calls, take=[rec(kw, tk)
                                       for kw, tk in zip(calls, takes)])

    monkeypatch.setattr(dd, 'iv_sweep', one)
    monkeypatch.setattr(S, 'iv_sweep_batch', batch)
    return seen


# Shadow Wooper GL: a base form (Wooper), best buddy active (every spread
# of the 13/13/13 floor climbs to L51) and a reference moveset the screen
# does not keep, so all three loops run, on both tiers with the analysis on
# the strat. Cache off, no blob, log under the test's tmp dir.
WOOPER_ARGS = [
    'Wooper', '--shadow', '--league', 'great', '--opponents', '4',
    '--species-iv-floor', '13,13,13', '--top-movesets', '1',
    '--opp-ivs', 'both', '--energy-lead', 'on', '--no-thresholds',
    '--no-mirror-slayer', '--best-buddy', 'on',
    '--reference', 'MUD_SHOT,DIG,MUD_BOMB',
    '--policy', 'both', '--analysis-tier', 'pogodives',
    '--no-cache', '--no-sweep-cache', '--no-replay-dump', '--quiet',
]


def _loop(kw):
    if kw.get('opp_ivs') is not None:
        return 'population'
    if kw.get('focal_max_level'):
        return 'l51'
    if kw['shadow'] is False:
        return 'base'
    if kw['fast_id'] == 'MUD_SHOT':
        return 'ref'
    return 'phase2'


def _tier_sims(seen):
    out = {}
    for kw, n in seen:
        tier = S.parse_policy(kw['opp_iv_mode'])
        key = (_loop(kw), tier)
        out[key] = out.get(key, 0) + n
    return out


def test_dive_loops_pair_the_tiers_and_base_form_sweeps_the_analysis_tier(
        tmp_path, monkeypatch):
    """FAILING-FIRST, on a real dive. Pre-fix (MEASURED, this dive at
    335548b): every strat sweep of the three loops simmed what its PvPoke
    twin simmed (PvPoke / strat: reference 8,262 / 8,262, L51 17,010 /
    17,010, base form 7,290 / 7,290), and the base-form census swept both
    tiers. Now the
    reference and L51 strat sweeps fall below a band of their PvPoke twins
    (MEASURED 108 vs 4,131 and 108 vs 9,786), and the base form sweeps the
    analysis tier (here the strat) only."""
    seen = _recording(monkeypatch)
    log = tmp_path / 'dive.log'
    state = _capture_dive_state(tmp_path, WOOPER_ARGS
                                + ['--log-file', str(log)])
    sims = _tier_sims(seen)
    for loop in ('ref', 'l51'):
        pv, st = sims[(loop, 'pvpoke')], sims[(loop, 'pogodives')]
        assert pv > 1000, (loop, sims)
        assert st < 0.35 * pv, (loop, sims)
    base_modes = set(state['moveset_data'][0]['scores_base'])
    assert base_modes and all(S.parse_policy(m) == 'pogodives'
                              for m in base_modes)
    assert base_modes == {m for m in state['opp_iv_modes']
                          if S.parse_policy(m) == 'pogodives'}
    assert ('base', 'pvpoke') not in sims
    assert sims[('base', 'pogodives')] > 0


@pytest.mark.slow
def test_dive_batched_loops_equal_sequential_sweeps(tmp_path, monkeypatch):
    """Differential on a real both-tier dive: with ``iv_sweep_batch``
    replaced by one ``iv_sweep`` per call (what the loops did), every grid
    the three loops produce is the same: the reference moveset's scores,
    energy and meta, the base-form scores, and the L51 scores, energy and
    meta of every moveset (the L51 ``iv_subset`` splice path: cache off)."""
    (tmp_path / 'b').mkdir()
    batched = _capture_dive_state(tmp_path / 'b', WOOPER_ARGS + [
        '--log-file', str(tmp_path / 'b.log')])

    def sequential(calls, take=None):
        takes = (list(take) if isinstance(take, (list, tuple))
                 else [take or (lambda r: r)] * len(calls))
        return [tk(S.iv_sweep(**kw)) for kw, tk in zip(calls, takes)]

    monkeypatch.setattr(S, 'iv_sweep_batch', sequential)
    (tmp_path / 's').mkdir()
    seq = _capture_dive_state(tmp_path / 's', WOOPER_ARGS + [
        '--log-file', str(tmp_path / 's.log')])
    assert batched['reference_idx'] == seq['reference_idx'] >= 1
    md_b, md_s = batched['moveset_data'], seq['moveset_data']
    assert len(md_b) == len(md_s) >= 2
    n_l51 = 0
    for b, s in zip(md_b, md_s):
        for key in ('scores', 'energy', 'meta', 'scores_l51', 'energy_l51',
                    'meta_l51', 'scores_base'):
            assert b.get(key) == s.get(key), key
        n_l51 += len(b['scores_l51'])
    assert n_l51 >= 2 * len(batched['opp_iv_modes'])
    assert md_b[0]['scores_base']
    # the L51 grids differ from the L50 ones (the pass is not an alias)
    assert md_b[0]['scores_l51']['pvpoke'] != md_b[0]['scores']['pvpoke']
