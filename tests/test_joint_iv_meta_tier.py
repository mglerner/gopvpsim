"""joint_iv_meta.extract reads ONE policy tier of a dive blob.

Output keys carry (oppiv, bait) only. Before the tier filter, a blob that
bakes both tiers (``pvpoke`` and ``pvpoke:pogodives``, the Cramorant dives
today) let the later strat cube overwrite the PvPoke cube under the same
key, so the "PvPoke" meta-wins arrays silently held strat wins. MEASURED
on the real Cramorant GL blob before the fix: 16 of 36 wins__ arrays came
from the strat grid.

The synthetic state below is small (2 opponents, 1 scenario) but real
enough for extract(): 4096 canonical IVs, a real species for iv_rank.
"""
import sys
import types
from pathlib import Path

import numpy as np
import pytest

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / 'scripts'))

import joint_iv_meta  # noqa: E402

FOCAL = 'Medicham'
SC = (1, 1)
KEY = f'wins__m0__pvpoke__bait__{SC[0]}-{SC[1]}'
# Pre-fix value, recorded: with the strat grid listed after the PvPoke one,
# KEY summed to the STRAT wins (STRAT_WINS_SUM below), not PVPOKE_WINS_SUM.
PVPOKE_WINS_SUM = 4096        # PvPoke grid: opp 0 a win, opp 1 a loss
STRAT_WINS_SUM = 2048         # strat grid: even canonical rows win opp 0


def _grids():
    n = 4096
    pv = np.empty((n, 1, 2), dtype=np.int32)
    pv[:, 0, 0], pv[:, 0, 1] = 600, 400
    st = np.full_like(pv, 300)
    st[::2, 0, 0] = 700
    return pv.ravel().tolist(), st.ravel().tolist()


def _state(modes, scores):
    canon = [(a, d, s) for a in range(16) for d in range(16) for s in range(16)]
    return {
        'shield_scenarios': [SC],
        'opponent_names': ['Azumarill', FOCAL],
        'opp_iv_modes': list(modes),
        'moveset_data': [{
            'label': 'COUNTER / ICE_PUNCH, PSYCHIC',
            'meta': canon,
            'scores': dict(scores),
            'scores_l51': dict(scores),
        }],
        'cli_args_str': 'Medicham --league great',
        'opponent_label': 'test pool',
        'best_buddy': {},
    }


def _cfg():
    g = types.SimpleNamespace(label='m0_bait', focal_fast='COUNTER',
                              focal_charged=['ICE_PUNCH', 'PSYCHIC'])
    return types.SimpleNamespace(
        grids=[g], focal=FOCAL, league='great', focal_shadow=False,
        replay_blob=_ROOT / 'userdata' / 'replay' / 'synthetic.replay.pkl.gz',
        section=lambda name: {})


@pytest.fixture(scope='module')
def states():
    pv, st = _grids()
    both = _state(['pvpoke', 'pvpoke:pogodives'],
                  {'pvpoke': pv, 'pvpoke:pogodives': st})
    pv_only = _state(['pvpoke'], {'pvpoke': pv})
    return both, pv_only


def test_both_tier_blob_extracts_the_pvpoke_cube(states):
    both, _ = states
    arrays, prov = joint_iv_meta.extract(_cfg(), both)
    pv_rows = arrays[KEY]
    assert int(pv_rows.sum()) == PVPOKE_WINS_SUM   # pre-fix: STRAT_WINS_SUM
    assert set(np.unique(pv_rows).tolist()) == {1}
    assert [m['blob_key'] for m in prov['opp_iv_modes']] == ['pvpoke']


def test_both_tier_equals_pvpoke_only_blob(states):
    """Differential: a both-tier blob extracts exactly what the same blob
    stripped to its PvPoke modes extracts (arrays and provenance)."""
    both, pv_only = states
    a_both, p_both = joint_iv_meta.extract(_cfg(), both)
    a_pv, p_pv = joint_iv_meta.extract(_cfg(), pv_only)
    assert a_both.keys() == a_pv.keys()
    assert sum(k.startswith('wins__') for k in a_both) >= 1
    for k in a_both:
        assert np.array_equal(a_both[k], a_pv[k]), k
    assert p_both == p_pv


def test_strat_tier_needs_the_both_seats_marker(states):
    both, _ = states
    with pytest.raises(ValueError, match='strat_seats'):
        joint_iv_meta.extract(_cfg(), both, tier='pogodives')
    marked = dict(both, strat_seats='both')
    arrays, _ = joint_iv_meta.extract(_cfg(), marked, tier='pogodives')
    strat = arrays[KEY]
    assert int(strat.sum()) == STRAT_WINS_SUM
    pv_arrays, _ = joint_iv_meta.extract(_cfg(), marked)
    # The two tiers' cubes differ on half the rows (non-triviality floor).
    assert int((strat != pv_arrays[KEY]).sum()) >= 1000


def test_missing_tier_is_refused(states):
    _, pv_only = states
    marked = dict(pv_only, strat_seats='both')
    with pytest.raises(ValueError, match='no .pogodives.-tier modes'):
        joint_iv_meta.extract(_cfg(), marked, tier='pogodives')
