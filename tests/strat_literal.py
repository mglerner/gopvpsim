"""Literal per-battle reference for the two-tier (PvPoke / PoGoDives strat)
tests: one fresh ``simulate()`` per cell, nothing shared.

Helper module for tests/test_strat_*_literal.py (not collected itself).
Every value the sweeps, the dive, the mirror population, the sandbox
builder and the Cramorant certifier store for a cell is, by contract, the
result of ONE battle between two freshly built Pokemon with:

- the tier's charged policy on BOTH seats (PvPoke play: ``pvpoke_dp`` x2;
  the strat: ``pogodives_dp`` x2), the focal's bait axis applied as
  ``functools.partial(policy, bait_shields=False)``, the opponent always
  baiting;
- the focal's energy lead (fast-move multiples x energy gain, capped at
  100 minus the cheapest charged move's cost);
- opponents at the league's default level cap with PvPoke-default IVs
  (``pvpoke`` mode), stat-product rank-1 IVs (``rank1``) or the given IVs.

This module re-derives all of that from the public library (``Pokemon``,
``BattlePokemon.from_pokemon``, ``simulate``, the policy functions), never
from the sweep code (``deep_dive_lib.sweep``), so a faster sweep that
shares, copies or caches battles is held to independently computed values.
The IV-table and rank-1 helpers come from tests/test_hotpath_sweep_reference.py,
which derives them from the published CP formula.
"""
import functools

from gopvpsim.battle import (BattlePokemon, pogodives_dp, pvpoke_dp,
                             simulate, strat_u1_dp)
from gopvpsim.data import get_default_moveset
from gopvpsim.moves import get_moves
from gopvpsim.pokemon import (LEAGUE_CAPS, Pokemon, get_species,
                              pvpoke_default_ivs)
from tests.test_hotpath_sweep_reference import (_ref_ivs, _ref_level,
                                                _ref_rank1)

ALL9 = [(a, b) for a in (0, 1, 2) for b in (0, 1, 2)]
ENERGY_CAP = 100
PLANES = ('score', 'energy', 'won', 'hp', 'max_hp', 'shields')


def split_name(name):
    """('Sableye', True) for 'Sableye (Shadow)'."""
    if name.endswith(' (Shadow)'):
        return name[:-len(' (Shadow)')], True
    return name, False


def parse(mode):
    """(opp-IV base, focal baits, energy-lead multiple, tier) of a
    composite mode string, parsed here without the renderer's parser."""
    parts = mode.split(':')
    lead = next((int(p[1:]) for p in parts[1:]
                 if len(p) > 1 and p[0] == 'e' and p[1:].isdigit()), 0)
    tier = 'pogodives' if 'pogodives' in parts[1:] else 'pvpoke'
    return parts[0], 'nobait' not in parts[1:], lead, tier


def policies(tier, bait):
    """(focal, opponent) charged policies: the tier on both seats."""
    base = pogodives_dp if tier == 'pogodives' else pvpoke_dp
    focal = base if bait else functools.partial(base, bait_shields=False)
    return focal, base


def u1_policies(bait):
    """The certifier's US config: U1 alone for the focal, the strat for the
    opponent."""
    focal = (strat_u1_dp if bait
             else functools.partial(strat_u1_dp, bait_shields=False))
    return focal, pogodives_dp


def lead_energy(lead, fast_id, charged_ids):
    fast_db, charged_db = get_moves()
    if not lead:
        return 0
    cap = ENERGY_CAP - min(charged_db[c]['energy'] for c in charged_ids)
    return min(lead * fast_db[fast_id].get('energyGain', 0), max(0, cap))


def make_pokemon(species, ivs, level, shadow=False):
    b = get_species(species)
    return Pokemon(species, b['atk'], b['def'], b['hp'], *ivs, level,
                   shadow=shadow)


def opponent(name, league, base='pvpoke', ivs=None, moves=None):
    """(Pokemon, fast, charged) of a pool opponent as the bake plays it."""
    sp, shadow = split_name(name)
    if ivs is None:
        ivs = (_ref_rank1(sp, league, shadow) if base == 'rank1'
               else tuple(pvpoke_default_ivs(sp, league=league,
                                             shadow=shadow)[1:]))
    fast, charged = moves or get_default_moveset(sp, league, shadow=shadow)
    lv = _ref_level(sp, league, *ivs)
    return make_pokemon(sp, ivs, lv, shadow), fast, list(charged)


def battle(focal, fmoves, opp, omoves, scen, pols, league, energy=0,
           log=False):
    """One battle between freshly built sides; returns (result, bp0, bp1).
    ``fmoves`` / ``omoves`` are (fast id, [charged ids])."""
    fast_db, charged_db = get_moves()
    cp = LEAGUE_CAPS[league]
    p0 = BattlePokemon.from_pokemon(
        focal, dict(fast_db[fmoves[0]]),
        [dict(charged_db[c]) for c in fmoves[1]], shields=scen[0],
        initial_energy=energy, league_cp=cp)
    p1 = BattlePokemon.from_pokemon(
        opp, dict(fast_db[omoves[0]]),
        [dict(charged_db[c]) for c in omoves[1]], shields=scen[1],
        league_cp=cp)
    r = simulate(p0, p1, charged_policy_0=pols[0], charged_policy_1=pols[1],
                 log=log)
    return r, p0, p1


def planes_of(r):
    """Every per-cell plane a sweep stores, from one result."""
    return {'score': r.pvpoke_score(0), 'energy': r.energy_remaining[0],
            'won': r.pvpoke_score(0) > r.pvpoke_score(1),
            'hp': max(0, r.hp_remaining[0]), 'max_hp': r.max_hp[0],
            'shields': r.shields_remaining[0]}


def cell(focal, fmoves, opp, omoves, scen, mode, league):
    """The planes of one cell under composite ``mode``."""
    _base, bait, lead, tier = parse(mode)
    r, _p0, _p1 = battle(focal, fmoves, opp, omoves, scen,
                         policies(tier, bait), league,
                         lead_energy(lead, *fmoves))
    return planes_of(r)


def focal_table(species, league, shadow, floor, max_level=None):
    """The focal IV table (iv_meta order) from the published CP formula."""
    return _ref_ivs(species, league, shadow, floor, max_level)
