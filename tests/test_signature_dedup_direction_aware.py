"""Brute-force check of the direction-aware signature dedup (commit 0019d27).

``deep_dive_signature.stage_ranges`` keys each stage axis on the stages its
sources can actually reach (sign-aware), and ``_signature_groups`` adds an
effective-attack sign column. Each clause is load-bearing on only a few
real pairs, so a whole-pool differential at the top of the meta misses
two of the five clause-dropping faults (``nodpclause``, ``noshieldproj``).
This test sims EVERY focal stat profile (every IV for form changers) of a
handful of pairs chosen so that dropping any one clause merges profiles
whose battles differ, and asserts every member of every signature group
fights the same battle as its representative: all 9 shield-scenario
scores and energies, through the production sweep worker in-process.

Planted faults, each verified by hand to fail this test (the units that
catch each are listed in CATCHES):
  nopos        span(): hi = 0           (positive stages dropped)
  noneg        span(): lo = 0           (negative stages dropped)
  noeffatk     effective-attack sign column dropped
  nodpclause   _cm_buff_delta clause dropped (DP-plan attack stages)
  noshieldproj would_shield decider-def clause dropped (fast rows)
"""
import os

import pytest

from tests.conftest import load_deep_dive

deep_dive = load_deep_dive()

import deep_dive_signature as sig  # noqa: E402
from deep_dive_lib import sweep  # noqa: E402
from deep_dive_lib.sweep import parse_opponent_spec, resolve_opp_ivs  # noqa: E402
from deep_dive_logging import init_logger  # noqa: E402
from deep_dive_rendering import parse_mode, parse_policy  # noqa: E402
from gopvpsim.data import get_default_moveset  # noqa: E402
from gopvpsim.moves import get_moves, parse_types  # noqa: E402
from gopvpsim.pokemon import LEAGUE_CAPS, Pokemon, get_pokemon_entry  # noqa: E402

LEAGUE = 'great'
ALL_NINE = [(a, b) for a in range(3) for b in range(3)]

# (focal, focal shadow, focal moveset or None for PvPoke's default,
#  opponent spec, opponent moveset or None, opp-IV/bait/tier mode)
CRAM = ('PECK', ['SURF', 'FLY'])
UNITS = {
    'vigoroth-carbink': ('Vigoroth', False, None, 'Carbink', None, 'pvpoke'),
    'azumarill-sh_dragonair': ('Azumarill', False, None, 'Dragonair (Shadow)',
                               None, 'pvpoke'),
    'tinkaton-sh_malamar': ('Tinkaton', False, None, 'Malamar (Shadow)', None,
                            'pvpoke'),
    'tinkaton-sh_malamar-rank1_nobait': ('Tinkaton', False, None,
                                         'Malamar (Shadow)', None,
                                         'rank1:nobait'),
    # Wild Charge's self def debuff, seen through would_shield's
    # decider-def projection (fast rows only since 4514183)
    'carbink-toxtricity': ('Carbink', False, None, 'Toxtricity', None,
                           'pvpoke'),
    'galarian_corsola-raikou': ('Corsola (Galarian)', False, None, 'Raikou',
                                None, 'pvpoke'),
    'cramorant-sh_altaria-pogodives': ('Cramorant', False, CRAM,
                                       'Altaria (Shadow)', None,
                                       'pvpoke:pogodives'),
    'cramorant-sh_altaria-nobait_pogodives': ('Cramorant', False, CRAM,
                                              'Altaria (Shadow)', None,
                                              'pvpoke:nobait:pogodives'),
    # The early self-buff throw (pvpoke a8d512b52) at its 0.6 dpe gate:
    # Kyurem's Glaciate fires against Dondozo at only some IVs (100 of
    # 4096 spreads at 1-1), so profiles on either side of the gate must
    # not share a group. A seventh field names a non-Great league.
    'kyurem-dondozo-ultra': ('Kyurem', False, None, 'Dondozo', None,
                             'pvpoke', 'ultra'),
}
# Which units fail under each planted fault (verified by hand on the tree
# this test was written against). Every fault but noeffatk is caught by at
# least two independent species pairs; noeffatk (a shadow-vs-Cramorant
# pogodives rule) by one pair in two bait modes, the only catcher in the
# top-meta opponent pool the search-time checker used for its Cramorant
# case. The would_shield clause is rare: in a GL top 120 x top 120 search
# only Tinkaton vs shadow Malamar caught it; a partial top-250 search
# (stopped early) found 17 more, mostly against Wild Charge users
# (Toxtricity, Raikou, Dubwool), of which two are kept here.
CATCHES = {
    'nopos': ['vigoroth-carbink', 'azumarill-sh_dragonair'],
    'noneg': ['vigoroth-carbink', 'azumarill-sh_dragonair',
              'tinkaton-sh_malamar', 'tinkaton-sh_malamar-rank1_nobait',
              'carbink-toxtricity', 'galarian_corsola-raikou'],
    'noeffatk': ['cramorant-sh_altaria-pogodives',
                 'cramorant-sh_altaria-nobait_pogodives'],
    'nodpclause': ['vigoroth-carbink', 'azumarill-sh_dragonair'],
    'noshieldproj': ['tinkaton-sh_malamar',
                     'tinkaton-sh_malamar-rank1_nobait',
                     'carbink-toxtricity', 'galarian_corsola-raikou'],
}
# Floor on multi-member groups per unit (measured 580-1114 when written),
# so the check cannot pass on a grouping that merges nothing.
MIN_MERGED_GROUPS = 200


def _opp_entry(spec, moveset, iv_mode, league=LEAGUE):
    fast, charged = get_moves()
    clean, _variant, shadow = parse_opponent_spec(spec)
    a, d, s = resolve_opp_ivs(clean, league, shadow, iv_mode)
    p = Pokemon.at_best_level(clean, a, d, s, league=league, shadow=shadow)
    mon = get_pokemon_entry(clean)
    fm, cms = moveset
    return {'species': clean, 'types': parse_types(mon), 'atk': p.atk,
            'def_': p.def_, 'hp': p.hp, 'fm': dict(fast[fm]),
            'cms': [dict(charged[c]) for c in cms], 'shadow': shadow,
            'mon': mon, 'ivs': (a, d, s), 'level': p.level,
            'fast_id': fm, 'charged_ids': list(cms)}


def brute_force_unit(focal, shadow, moveset, opp_spec, opp_moveset, mode,
                     league=LEAGUE):
    """Group every focal profile vs one opponent, sim every profile, and
    return (n_profiles, groups, mismatches) where mismatches lists
    (rep profile key, member profile key) pairs whose battles differ."""
    cp = LEAGUE_CAPS[league]
    init_logger('sig-dedup-direction', league, log_file=os.devnull)
    fast, charged = get_moves()
    if moveset is None:
        moveset = get_default_moveset(
            focal + (' (Shadow)' if shadow else ''), league=league)
    if opp_moveset is None:
        opp_moveset = get_default_moveset(opp_spec, league=league)
    iv_mode, bait_mode = parse_mode(mode)
    tier = parse_policy(mode)
    fm, cms = moveset
    fmon = get_pokemon_entry(focal)
    ftypes = parse_types(fmon)
    fm_t = dict(fast[fm])
    cms_t = [dict(charged[c]) for c in cms]
    opp = _opp_entry(opp_spec, opp_moveset, iv_mode, league)
    meta = sweep.compute_iv_metadata(focal, league, shadow=shadow)
    _p2i, pdata = sweep.group_ivs_by_stat_profile(
        meta, per_iv=fmon.get('formChange') is not None)
    plist = [(pk, *d) for pk, d in pdata.items()]
    groups = sig.signature_groups(
        sig.build_focal_side(fmon, ftypes, fm_t, cms_t, plist, cp, shadow),
        sig.build_opp_side(opp, cp))
    sweep._sweep_worker_init(
        focal, ftypes, fm_t, cms_t, [opp], ALL_NINE,
        focal_bait=bait_mode != 'nobait', focal_mon=fmon, league_cp=cp,
        focal_shadow=shadow, policy_tier=tier)
    res, energy, _m, _n = sweep._sweep_worker([(p, 0) for p in plist])
    out = [(res[(p[0], 0)], energy[(p[0], 0)]) for p in plist]
    bad = [(plist[rep][0], plist[pos][0])
           for rep, members in groups for pos in members
           if out[pos] != out[rep]]
    return len(plist), groups, bad


@pytest.mark.slow
@pytest.mark.parametrize('unit', sorted(UNITS))
def test_every_group_member_fights_its_representatives_battle(unit):
    n, groups, bad = brute_force_unit(*UNITS[unit])
    covered = sorted(p for _rep, members in groups for p in members)
    assert covered == list(range(n))
    merged = sum(len(members) > 1 for _rep, members in groups)
    assert merged >= MIN_MERGED_GROUPS, (unit, n, len(groups), merged)
    assert not bad, (
        f'{unit}: {len(bad)} profile(s) grouped with a representative that '
        f'fights a different battle (first: {bad[:3]}); a stage_ranges '
        f'clause or signature column is missing')
