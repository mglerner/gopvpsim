"""Regression pin: IV-signature dedup on == off for the strat tier with BOTH
seats on the strat (commit 32f4629 put pogodives_dp on the opponent seat).

The signature groups never read the policy (deep_dive_signature.py), so a
group's members must fight their representative's battle on the strat tier
too. What the strat adds on the opponent seat is an opponent Cramorant on
the sheet and the opponent's U1 reads (HP, energies, damage at the current
stages), which the signature covers through the HP column, the damage tables
and the effective-attack sign column. Measured sound before this pin (lab
critique, userdata/lab/hold_bug/p5_pipeline/critique/dedup.py: 0 score and 0
energy mismatches of 723,600 cells each for Medicham, Malamar and Cramorant,
bait and no-bait, opponent patched onto pogodives_dp in the worker). This
test runs the production path instead (_sweep_prepare -> _sweep_worker ->
_sweep_finish, in-process), whose strat tier now plays both seats itself.

Focals: Malamar (U1-heavy, not Cramorant) and Cramorant (sheet). Opponents:
a Cramorant, a shadow (Quagsire), a self-debuff user (Hisuian Electrode,
Wild Charge) and a shadow self-debuff user (Malamar, Superpower). Compared:
canonical scores AND energies, plus the unrounded per-opponent rows, in both
bait modes.

Non-triviality, both asserted: the strat tier differs from the PvPoke tier
on this grid (else the pin would be a PvPoke dedup test), and dedup merged
profiles, including merged groups whose cells the strat changes (else
"on == off" holds vacuously). Floors are set below the measured counts.

The fast IV lists were picked from full 4,096-IV sweeps: per opponent, the
three multi-member signature groups with the most cells that differ between
the tiers (ties, and opponents with none such as the Cramorant mirror, by
group size), one IV per profile. The slow test takes every 4th IV.

Planted faults, each verified by hand to fail the fast test for both focals
(this is a regression pin of a measured-sound property, so there is no
pre-fix value): drop the signature's HP column; drop the opponent's charged
damage tables; drop the focal's; and, in the engine, let the OPPONENT's U1
throw on a read of the focal's raw defense (a stat the signature does not
carry), which only a both-seats strat sweep can see (pre-32f4629 sweeps ran
the opponent on pvpoke_dp; the opp_policy assertion below pins that). Not
caught on this grid: dropping the effective-attack sign column or narrowing
one stage axis to stage 0 (tests/test_signature_dedup_direction_aware.py
holds the pairs that catch those).
"""
import os

import pytest

from tests.conftest import load_deep_dive

deep_dive = load_deep_dive()

from deep_dive_lib import sweep  # noqa: E402
from deep_dive_logging import init_logger  # noqa: E402
from gopvpsim import battle  # noqa: E402
from gopvpsim.data import get_default_moveset  # noqa: E402

LEAGUE = 'great'
ALL_NINE = [(a, b) for a in range(3) for b in range(3)]
OPPONENTS = ['Cramorant', 'Quagsire (Shadow)', 'Electrode (Hisuian)',
             'Malamar (Shadow)']

FAST_IVS = {
    'Malamar': [
        (0, 12, 6), (0, 12, 9), (2, 14, 8), (2, 14, 11), (3, 1, 0),
        (5, 2, 1), (5, 2, 3), (5, 3, 1), (6, 11, 9), (8, 13, 11), (9, 0, 0),
        (9, 3, 0), (10, 0, 0), (10, 3, 0), (10, 7, 7), (10, 7, 9),
        (10, 8, 7), (10, 15, 14), (11, 0, 0), (11, 0, 5), (11, 5, 2),
        (11, 7, 7), (11, 7, 9), (11, 8, 7), (12, 0, 5), (12, 2, 0),
        (12, 2, 2), (12, 5, 2), (13, 0, 5), (13, 2, 2), (13, 9, 10),
        (13, 9, 11), (13, 10, 10), (14, 4, 1), (14, 4, 4), (15, 4, 4),
        (15, 11, 12), (15, 11, 14), (15, 12, 12)],
    'Cramorant': [
        (0, 1, 1), (0, 1, 2), (0, 1, 3), (1, 10, 7), (1, 10, 8), (2, 7, 2),
        (2, 7, 4), (2, 7, 5), (2, 8, 1), (2, 8, 2), (2, 8, 4), (2, 8, 5),
        (2, 9, 1), (2, 9, 2), (2, 9, 4), (2, 9, 5), (3, 4, 4), (3, 4, 5),
        (3, 4, 6), (3, 7, 1), (3, 7, 2), (3, 8, 1), (3, 8, 2), (6, 15, 12),
        (6, 15, 13), (7, 12, 6), (7, 12, 7), (7, 12, 9), (7, 12, 10),
        (7, 14, 6), (7, 14, 7), (7, 14, 9), (7, 14, 10), (8, 12, 6),
        (8, 12, 7), (14, 0, 0), (14, 0, 1), (14, 1, 0), (14, 1, 1),
        (14, 2, 0), (14, 2, 1)],
}

# Floors per focal, summed over both bait modes, each below the value
# measured when written (in the comment):
#   tier_cells  cells where the strat score differs from the PvPoke score
#   merged      profiles dedup folded into another's representative
#   hot_merged  of those, profiles in a group with a cell the strat changes
# (tier_cells/merged/hot_merged measured: Malamar fast 430/78/67, Cramorant
# fast 222/194/50, Malamar slow 9167/584/272, Cramorant slow 4792/288/2.
# Every 4th IV meets few Cramorant groups the strat changes; the fast list
# targets them.)
FAST_FLOORS = {
    'Malamar': dict(tier_cells=300, merged=60, hot_merged=50),
    'Cramorant': dict(tier_cells=150, merged=150, hot_merged=35),
}
SLOW_FLOORS = {
    'Malamar': dict(tier_cells=7000, merged=450, hot_merged=200),
    'Cramorant': dict(tier_cells=3500, merged=220, hot_merged=1),
}


def _sweep(focal, mode, dedup, subset):
    """One production sweep of ``focal`` vs OPPONENTS over the IV indices
    ``subset``, run in-process. Returns (iv_sweep's result tuple, prep)."""
    fast, charged = get_default_moveset(focal, league=LEAGUE)
    msets = [(f, list(c)) for f, c in
             (get_default_moveset(o, league=LEAGUE) for o in OPPONENTS)]
    p = sweep._sweep_prepare(focal, fast, list(charged), LEAGUE, False,
                             OPPONENTS, msets, ALL_NINE, opp_iv_mode=mode,
                             use_sweep_cache=False, signature_dedup=dedup,
                             iv_subset=subset, capture_energy=True)
    sweep._sweep_worker_init(*p.initargs)
    if sweep.parse_policy(mode) == 'pogodives':
        # Both seats on the strat (else this pins focal-only battles).
        assert sweep._worker_state['opp_policy'] is battle.pogodives_dp
    for chunk in p.chunks:
        sweep._sweep_merge(p, sweep._sweep_worker(chunk))
    return sweep._sweep_finish(p), p


def _check(focal, subset, floors):
    init_logger('sig-dedup-both-strat', LEAGUE, log_file=os.devnull)
    n_iv, n_opp = len(subset), len(OPPONENTS)
    tier_cells = merged = hot_merged = 0
    for bait in ('pvpoke', 'pvpoke:nobait'):
        on, p_on = _sweep(focal, bait + ':pogodives', True, subset)
        off, _ = _sweep(focal, bait + ':pogodives', False, subset)
        assert len(off[2]) == n_iv * len(ALL_NINE) * n_opp
        assert on[2] == off[2], f'{focal} {bait}:pogodives scores'
        assert on[4] == off[4], f'{focal} {bait}:pogodives energies'
        assert ([r['per_opp'] for r in on[0]]
                == [r['per_opp'] for r in off[0]])
        assert ([r['per_opp_energy'] for r in on[0]]
                == [r['per_opp_energy'] for r in off[0]])

        pv, _ = _sweep(focal, bait, False, subset)
        # Canonical order: IV, then scenario, then opponent.
        differs = [a != b for a, b in zip(off[2], pv[2])]
        tier_cells += sum(differs)
        for oi, groups in p_on.groups_by_opp.items():
            for _rep, members in groups:
                if len(members) < 2:
                    continue
                merged += len(members) - 1
                rows = [row for pos in members for row in
                        p_on.profile_to_indices[p_on.profile_list[pos][0]]]
                if any(differs[(row * len(ALL_NINE) + si) * n_opp + oi]
                       for row in rows for si in range(len(ALL_NINE))):
                    hot_merged += len(members) - 1
    got = dict(tier_cells=tier_cells, merged=merged, hot_merged=hot_merged)
    assert all(got[k] >= v for k, v in floors.items()), (focal, got)


def _subset(focal, ivs):
    meta = sweep.compute_iv_metadata(focal, LEAGUE, False)
    index = {(m['atk_iv'], m['def_iv'], m['sta_iv']): i
             for i, m in enumerate(meta)}
    return sorted(index[t] for t in ivs)


@pytest.mark.parametrize('focal', sorted(FAST_IVS))
def test_dedup_on_equals_off_both_seats_strat_fast(focal):
    _check(focal, _subset(focal, FAST_IVS[focal]), FAST_FLOORS[focal])


@pytest.mark.slow
@pytest.mark.parametrize('focal', sorted(FAST_IVS))
def test_dedup_on_equals_off_both_seats_strat_wide(focal):
    _check(focal, list(range(0, 4096, 4)), SLOW_FLOORS[focal])
