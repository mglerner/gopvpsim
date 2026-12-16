#!/usr/bin/env python
"""Cramorant policy lab -- A/B candidate "PoGoDives strat" rules.

Plan of record: docs/cramorant_policy_plan.md. Runs the knob grid over
the standard GL/UL opponent pools (PvPoke default IVs both sides, all 9
shield cells x both focal bait modes per pair) and reports per-variant
win counts + cell flips vs the PvPoke-default baseline.

Everything goes through direct simulate() calls; the sweep cache is
NEVER touched (the knobs are battle.py module globals the cache does
not key on -- see the warning at their definitions). The baseline
variant is the all-defaults engine by construction; a post-run tripwire
re-runs a baseline sample to catch knob leakage between variants.

Usage:
  direnv exec . python scripts/cramorant_policy_lab.py --league both \\
      --out userdata/cramorant_lab/round1.json
  # Robustness round (plan H4/H5): opponents withhold charged moves vs a
  # prey-holder, and/or shield lethal Dives (the fixed upstream rule):
  ... --opponent-counter withhold --lethal-dive-fix
"""
import argparse
import functools
import itertools
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
sys.path.insert(0, str(REPO / 'scripts'))

import gopvpsim.battle as B  # noqa: E402
from gopvpsim.battle import BattlePokemon, pvpoke_dp, simulate  # noqa: E402
from gopvpsim.data import get_default_moveset  # noqa: E402
from gopvpsim.moves import get_moves  # noqa: E402
from gopvpsim.pokemon import Pokemon, pvpoke_default_ivs  # noqa: E402

from deep_dive_lib.opponents import _parse_opponent_pool_line  # noqa: E402

POOLS = {
    'great': REPO / 'opponent_pools' / 'gl_top50_plus_cs.txt',
    'ultra': REPO / 'opponent_pools' / 'ul_top60.txt',
}
KNOB_NAMES = ('_CRAM_DIVE_GATE_DPE', '_CRAM_DIVE_GATE_HP', '_CRAM_TANK_MULT',
              '_CRAM_DELAY_GORGING', '_CRAM_LETHAL_DIVE_SHIELD_FIX')
PVPOKE_DEFAULTS = {'_CRAM_DIVE_GATE_DPE': 1.5, '_CRAM_DIVE_GATE_HP': 1.3,
                   '_CRAM_TANK_MULT': 2.2, '_CRAM_DELAY_GORGING': False,
                   '_CRAM_LETHAL_DIVE_SHIELD_FIX': False}
SCENARIOS = [(a, b) for a in (0, 1, 2) for b in (0, 1, 2)]


def build_grid():
    """The round-1 knob grid (docs/cramorant_policy_plan.md)."""
    variants = {'baseline': dict(PVPOKE_DEFAULTS)}
    for dpe, hp, tank, delay in itertools.product(
            (0.0, 1.5, 3.0, 1e9), (1.0, 1.3),
            (1.4, 1.8, 2.2, 2.6, 1e9), (False, True)):
        knobs = {'_CRAM_DIVE_GATE_DPE': dpe, '_CRAM_DIVE_GATE_HP': hp,
                 '_CRAM_TANK_MULT': tank, '_CRAM_DELAY_GORGING': delay,
                 '_CRAM_LETHAL_DIVE_SHIELD_FIX': False}
        if knobs == variants['baseline']:
            continue   # identical to baseline; skip the duplicate
        name = (f"dpe{dpe:g}_hp{hp:g}_tank{tank:g}"
                f"{'_delayG' if delay else ''}")
        variants[name] = knobs
    return variants


def load_pool(league):
    """[(display, species, shadow, fast_id, charged_ids)] from the pool file,
    resolving default movesets; entries that fail to resolve are skipped
    with a note (e.g. cup-only species missing from league rankings)."""
    out, skipped = [], []
    for raw in POOLS[league].read_text().splitlines():
        line = raw.split('#', 1)[0].strip()
        if not line:
            continue
        display, base, shadow, fast_o, charged_o = \
            _parse_opponent_pool_line(line)
        try:
            fast, charged = get_default_moveset(base, league, shadow=shadow)
        except KeyError:
            skipped.append(display)
            continue
        # _parse_opponent_pool_line already returns the charged override as
        # a LIST (opponents.py); it was a comma string when this was written.
        # Splitting the list crashed load_pool('great') on the two Thievul
        # `charged=` rows added 2026-09-10 (21775e8) -- the GL half of the
        # strat certification was un-runnable until 2026-09-12.
        if isinstance(charged_o, str):
            charged_o = [c.strip() for c in charged_o.split(',') if c.strip()]
        out.append((display, base, shadow, fast_o or fast,
                    list(charged_o) if charged_o else charged))
    return out, skipped


def make_bp(species, league, shadow, fast_id, charged_ids, ivs=None):
    fm, cm = get_moves()
    if ivs is None:
        _lv, a, d, s = pvpoke_default_ivs(species, league=league,
                                          shadow=shadow)
        ivs = (a, d, s)
    p = Pokemon.at_best_level(species, *ivs, league=league, shadow=shadow)
    cp_cap = {'great': 1500, 'ultra': 2500}[league]
    return BattlePokemon.from_pokemon(
        p, dict(fm[fast_id]), [dict(cm[c]) for c in charged_ids],
        league_cp=cp_cap)


def make_withhold_policy():
    """Plan H5 counter-policy: the opponent withholds non-lethal charged
    moves while Cramorant holds prey (denying the missile a trigger)."""
    def withhold(attacker, defender, mechanics='new'):
        idx = pvpoke_dp(attacker, defender, mechanics=mechanics)
        if idx is not None and B._holding_prey(defender):
            move = attacker.charged_moves[idx]
            if attacker.charged_move_damage(move, defender) < defender.hp:
                return None
        return idx
    return withhold


def run_variant(name, knobs, league, pool, opponent_counter=None,
                progress=None, focal_ivs=None,
                focal_moveset=('PECK', ['DIVE', 'FLY']),
                focal_shield_policy=None, pogodives_focal=False,
                focal_charged_policy=None, pvpoke_scenarios=None,
                opp_policy=None):
    """All cells for one variant. Returns list of cell dicts.

    ``opp_policy``: the opponent's charged policy, default pvpoke_dp (so
    old rounds reproduce). Pass pogodives_dp for both-seat rounds (D6:
    the bake's strat tier, sweep.tier_policies); with
    ``focal_charged_policy=strat_u1_dp`` that is the certifier's US."""
    if opp_policy is not None and opponent_counter is not None:
        raise ValueError('opp_policy and opponent_counter are exclusive')
    for k, v in knobs.items():
        setattr(B, k, v)
    cells = []
    if opp_policy is None:
        opp_policy = (make_withhold_policy() if opponent_counter == 'withhold'
                      else pvpoke_dp)
    if focal_charged_policy is not None:
        focal_bait = focal_charged_policy
        nobait = functools.partial(focal_charged_policy, bait_shields=False)
    elif pogodives_focal:
        from gopvpsim.battle import pogodives_dp, pogodives_shield
        focal_bait = pogodives_dp
        nobait = functools.partial(pogodives_dp, bait_shields=False)
        if focal_shield_policy is None:
            # Round-6 wrappers arrive via focal_shield_policy and must
            # NOT be overwritten (the 2026-08-25 inert-wrapper bug:
            # every discriminator scored identical to the reference).
            focal_shield_policy = pogodives_shield
    else:
        focal_bait = pvpoke_dp
        nobait = functools.partial(pvpoke_dp, bait_shields=False)
    for display, species, shadow, fast_id, charged_ids in pool:
        try:
            cram = make_bp('Cramorant', league, False, focal_moveset[0],
                           list(focal_moveset[1]), ivs=focal_ivs)
            opp = make_bp(species, league, shadow, fast_id, charged_ids)
        except KeyError as e:
            cells.append({'opp': display, 'error': str(e)})
            continue
        for bait_label, focal_policy in (('bait', focal_bait),
                                         ('nobait', nobait)):
            for s1, s2 in SCENARIOS:
                cram.reset_for_battle(s1, opp)
                opp.reset_for_battle(s2, cram)
                sim_kw = {}
                _pol = focal_policy
                if focal_shield_policy is not None:
                    sim_kw['shield_policy_0'] = focal_shield_policy
                if pvpoke_scenarios and (s1, s2) in pvpoke_scenarios:
                    # Scenario-START conditioning: play plain PvPoke in
                    # these cells (the whole point -- a per-scenario
                    # strategy sheet is playable and cannot touch the
                    # other cells' lines).
                    _pol = (pvpoke_dp if bait_label == 'bait'
                            else functools.partial(pvpoke_dp,
                                                   bait_shields=False))
                    sim_kw.pop('shield_policy_0', None)
                r = simulate(cram, opp,
                             charged_policy_0=_pol,
                             charged_policy_1=opp_policy, **sim_kw)
                cells.append({'variant': name, 'league': league,
                              'opp': display, 's1': s1, 's2': s2,
                              'bait': bait_label,
                              'score': round(r.pvpoke_score(0), 1),
                              'winner': r.winner})
        if progress:
            progress()
    # Restore defaults so variants can't leak into each other (covers
    # the _POGODIVES_* constants too -- restore whatever was set).
    _restore = dict(PVPOKE_DEFAULTS)
    _restore['_POGODIVES_TANK_LEAD'] = 0.40
    for k in knobs:
        setattr(B, k, _restore.get(k, PVPOKE_DEFAULTS.get(k)))
    for k, v in PVPOKE_DEFAULTS.items():
        setattr(B, k, v)
    return cells



# ---------------------------------------------------------------------------
# Round 5: ADAPTIVE tank rules (Michael 2026-08-25) -- state-aware tank
# thresholds, implemented as focal-side shield-policy WRAPPERS (no engine
# change; the global is swapped around the delegated call, single-process
# only). CAVEAT: the wrapper adapts the ACTUAL shield decision; the DP's
# would_shield MODEL of it still sees whatever _CRAM_TANK_MULT holds
# (PvPoke default) -- a model/actual mismatch of the same class PvPoke
# itself carries. Good enough for A/B evidence; the shippable overlay
# would thread the rule into both sites.
# ---------------------------------------------------------------------------

def make_adaptive_shield_policy(choose_mult):
    """Focal-side shield policy: pick a tank multiplier from battle state,
    then delegate to pvpoke_simulate_shield under it."""
    from gopvpsim.battle import pvpoke_simulate_shield

    def policy(attacker, defender, move, mechanics='new'):
        old = B._CRAM_TANK_MULT
        B._CRAM_TANK_MULT = choose_mult(attacker, defender, move)
        try:
            return pvpoke_simulate_shield(attacker, defender, move,
                                          mechanics=mechanics)
        finally:
            B._CRAM_TANK_MULT = old
    return policy


def _lead(attacker, defender):
    """Cramorant's HP-fraction lead (defender = the shield-deciding cram)."""
    return defender.hp / defender.max_hp - attacker.hp / attacker.max_hp


ADAPTIVE_RULES = {
    # A: tank hard unless clearly ahead (then PvPoke's own 2.2).
    'adaptA_lead25': lambda a, d, m: 2.2 if _lead(a, d) > 0.25 else 1.4,
    'adaptA_lead33': lambda a, d, m: 2.2 if _lead(a, d) > 0.33 else 1.4,
    'adaptA_lead40': lambda a, d, m: 2.2 if _lead(a, d) > 0.40 else 1.4,
    'adaptA_lead50': lambda a, d, m: 2.2 if _lead(a, d) > 0.50 else 1.4,
    # B: tank hard unless eating THIS hit would leave cram under a floor
    # (then always-shield).
    'adaptB_floor20': lambda a, d, m: (
        1.4 if (d.hp - a.charged_move_damage(m, d)) / d.max_hp >= 0.20
        else 1e9),
    'adaptB_floor30': lambda a, d, m: (
        1.4 if (d.hp - a.charged_move_damage(m, d)) / d.max_hp >= 0.30
        else 1e9),
}



# ---------------------------------------------------------------------------
# Round 6: mechanism-derived discriminator DISCOVERY (docs/
# cramorant_policy_plan.md round-6 fence; Michael's go 2026-08-25).
# Decision-only wrappers over the shipped pogodives rule (round-5
# precedent: wrapper results reproduced almost exactly after threading);
# any survivor gets threaded + re-verified before shipping. All inputs
# are dedup-signature functions (damages, max_hp) per the pinned
# constraint. Holdout protocol: tune-on-one-league / validate-on-the-
# other happens in the ANALYSIS, so run leagues separately.
# ---------------------------------------------------------------------------

def make_round6_shield_policy(rule):
    """Focal shield wrapper: adjust the _POGODIVES_* constants per-call
    from battle state, delegate to the real pogodives_shield."""
    from gopvpsim.battle import pogodives_shield

    def policy(attacker, defender, move, mechanics='new'):
        saved = (B._POGODIVES_TANK_AGGRESSIVE, B._POGODIVES_TANK_LEAD)
        try:
            rule(attacker, defender, move)
            return pogodives_shield(attacker, defender, move,
                                    mechanics=mechanics)
        finally:
            (B._POGODIVES_TANK_AGGRESSIVE, B._POGODIVES_TANK_LEAD) = saved
    policy._pogodives_marker = True
    return policy


def _d1_rule(frac):
    """D1: never tank a hit bigger than frac * max_hp (the big-hit
    mechanism hypothesized behind the five deterministic losers)."""
    def rule(attacker, defender, move):
        dmg = attacker.charged_move_damage(move, defender)
        if dmg > frac * defender.max_hp:
            # Force conservative for THIS decision.
            B._POGODIVES_TANK_AGGRESSIVE = B._POGODIVES_TANK_CONSERVATIVE
    return rule


def _d3_rule(h0):
    """D3: when frail (max_hp < h0), never switch to conservative (the
    5/5/5 give-back mechanism -- frail spreads under-lead)."""
    def rule(attacker, defender, move):
        if defender.max_hp < h0:
            B._POGODIVES_TANK_LEAD = 10.0   # never conservative
    return rule


ROUND6_RULES = {
    'pg_d1_frac35': _d1_rule(0.35),
    'pg_d1_frac45': _d1_rule(0.45),
    'pg_d1_frac55': _d1_rule(0.55),
    'pg_d3_hp110': _d3_rule(110),
    'pg_d3_hp120': _d3_rule(120),
    # 110/120 sit BELOW GL 5/5/5's 122 max HP -- the rule never fired
    # (2026-08-25 first pass). 125 splits frail 122 from default 126.
    'pg_d3_hp125': _d3_rule(125),
}



# ---------------------------------------------------------------------------
# Round 7: SHIELD-STATE conditioning (Michael 2026-08-25, from the per-IV
# delta report: the strat is uniformly better behind/even on shields and
# uniformly worse when shield-ahead). Live-state rule -- reads BOTH sides'
# current shields (in-battle observable; constant across IV spreads within
# a cell, so trivially inside the dedup fence). Decision-only wrappers;
# a survivor gets threaded + re-verified like lead40.
# ---------------------------------------------------------------------------

def make_round7_policies(tank_revert=True, gate_revert=True,
                         gate_off_at_00=False):
    """(charged_policy, shield_policy) pair implementing the shield-state
    switch over the shipped pogodives rule."""
    from gopvpsim.battle import pogodives_dp, pogodives_shield

    def ahead(cram, opp):
        return cram.shields > opp.shields

    def charged(attacker, defender, *, bait_shields=True, mechanics='new'):
        saved = B._POGODIVES_DIVE_GATE_DPE
        try:
            if gate_revert and ahead(attacker, defender):
                B._POGODIVES_DIVE_GATE_DPE = B._CRAM_DIVE_GATE_DPE
            if (gate_off_at_00 and attacker.shields == 0
                    and defender.shields == 0):
                B._POGODIVES_DIVE_GATE_DPE = B._CRAM_DIVE_GATE_DPE
            return pogodives_dp(attacker, defender,
                                bait_shields=bait_shields,
                                mechanics=mechanics)
        finally:
            B._POGODIVES_DIVE_GATE_DPE = saved
    charged._pogodives_marker = True

    def shield(attacker, defender, move, mechanics='new'):
        saved = B._POGODIVES_TANK_AGGRESSIVE
        try:
            if tank_revert and ahead(defender, attacker):
                B._POGODIVES_TANK_AGGRESSIVE = B._POGODIVES_TANK_CONSERVATIVE
            return pogodives_shield(attacker, defender, move,
                                    mechanics=mechanics)
        finally:
            B._POGODIVES_TANK_AGGRESSIVE = saved
    shield._pogodives_marker = True
    return charged, shield


ROUND7_VARIANTS = {
    'pgS_ahead_full': dict(tank_revert=True, gate_revert=True),
    'pgS_ahead_tankonly': dict(tank_revert=True, gate_revert=False),
    'pgS_ahead_full_00gate': dict(tank_revert=True, gate_revert=True,
                                  gate_off_at_00=True),
}


# ---------------------------------------------------------------------------
# Round 8: COMPONENT DECOMPOSITION (Michael's overnight strict-bar directive
# 2026-08-25: every start scenario must be >= 0 on BOTH mean rating delta and
# net win flips). Knob-only variants -- each isolates or re-grades one
# component of the shipped rule. Per-START-scenario composition happens
# OFFLINE in the analysis (round-7 theorem: a per-start-scenario policy
# sheet composes exactly; a reverted cell IS the baseline cell), so one
# global run of each configuration prices EVERY per-scenario assignment.
# 'Tank off' = both multipliers at PvPoke's 2.2; 'gate off' = PvPoke's 1.5.
# The shieldier>2.2 variants test whether shield-AHEAD starts want MORE
# shielding than PvPoke, not less (the 2v1 failure direction).
# ---------------------------------------------------------------------------

def _round8_variants():
    G, A, C, L = ('_POGODIVES_DIVE_GATE_DPE', '_POGODIVES_TANK_AGGRESSIVE',
                  '_POGODIVES_TANK_CONSERVATIVE', '_POGODIVES_TANK_LEAD')

    def v(**over):
        # Carry the engine defaults for ALL pogodives knobs in every
        # variant: run_variant's restore maps knobs absent from
        # PVPOKE_DEFAULTS to None, so each variant must fully re-set
        # them or the next pg variant crashes on a None multiplier.
        d = dict(PVPOKE_DEFAULTS)
        d.update({G: 3.0, A: 1.4, C: 2.2, L: 0.40})
        d.update(over)
        return d
    return {
        'baseline': v(),
        'pg_ref': v(),                       # shipped: 3.0 / 1.4|2.2 lead40
        'pg8_gateonly': v(**{A: 2.2}),       # gate 3.0, tank off
        'pg8_gateonly20': v(**{G: 2.0, A: 2.2}),
        'pg8_tankonly': v(**{G: 1.5}),       # gate off, tank 1.4|2.2 lead40
        'pg8_tankonly18': v(**{G: 1.5, A: 1.8}),
        'pg8_tank18': v(**{A: 1.8}),
        'pg8_gate20': v(**{G: 2.0}),
        'pg8_gate25': v(**{G: 2.5}),
        'pg8_lead25': v(**{L: 0.25}),
        'pg8_lead15': v(**{L: 0.15}),
        'pg8_shieldy': v(**{A: 3.5, C: 3.5}),          # shield MORE than pvpoke
        'pg8_shieldy_gateoff': v(**{G: 1.5, A: 3.5, C: 3.5}),
        'pg8_shieldy28': v(**{A: 2.8, C: 2.8}),
    }


def summarize(cells_by_variant):
    """Per-variant W/D/L + flips vs baseline."""
    def key(c):
        return (c['league'], c['opp'], c['s1'], c['s2'], c['bait'])
    base = {key(c): c for c in cells_by_variant['baseline']
            if 'error' not in c}
    out = {}
    for name, cells in cells_by_variant.items():
        wins = sum(1 for c in cells if c.get('winner') == 0)
        draws = sum(1 for c in cells
                    if 'error' not in c and c.get('winner') is None)
        losses = sum(1 for c in cells if c.get('winner') == 1)
        gained, lost = [], []
        for c in cells:
            if 'error' in c:
                continue
            b = base.get(key(c))
            if b is None:
                continue
            bw, cw = b['winner'], c['winner']
            if (cw == 0 and bw != 0) or (cw is None and bw == 1):
                gained.append(key(c))
            elif (bw == 0 and cw != 0) or (bw is None and cw == 1):
                lost.append(key(c))
        out[name] = {'wins': wins, 'draws': draws, 'losses': losses,
                     'net_vs_baseline': len(gained) - len(lost),
                     'gained': gained, 'lost': lost}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--league', default='both',
                    choices=['great', 'ultra', 'both'])
    ap.add_argument('--out', default=None,
                    help='JSON output path (default: userdata/cramorant_lab/'
                         'lab_<timestamp>.json)')
    ap.add_argument('--variants', default=None,
                    help='comma-separated variant-name filter over the grid')
    ap.add_argument('--round8', action='store_true',
                    help='round-8 component decomposition for the per-start-'
                         'scenario strict-bar composition (baseline + shipped '
                         'reference + gate/tank isolations and re-grades)')
    ap.add_argument('--round7', action='store_true',
                    help='round-7 shield-state conditioning: baseline + '
                         'pg_lead40 reference + ROUND7_VARIANTS')
    ap.add_argument('--round6', action='store_true',
                    help='round-6 discriminator discovery: baseline + the '
                         'shipped pg_lead40 reference + the ROUND6_RULES '
                         'wrappers (run leagues separately for the '
                         'holdout analysis)')
    ap.add_argument('--pogodives-verify', action='store_true',
                    help='re-verification mode for the THREADED overlay: '
                         'baseline (plain pvpoke) + pogodives at lead '
                         '30/35/40/45 + never-conservative, using the real '
                         'pogodives_dp/pogodives_shield policies')
    ap.add_argument('--adaptive', action='store_true',
                    help='round 5: run the ADAPTIVE_RULES wrappers (plus '
                         'baseline and the two fixed-tank finalists at '
                         'dive gate 3.0) instead of the full grid')
    ap.add_argument('--opponent-counter', default=None,
                    choices=['withhold'],
                    help='robustness round: opponent counter-policy')
    ap.add_argument('--opp-policy', default='pvpoke',
                    choices=['pvpoke', 'pogodives'],
                    help="opponent's charged policy: pvpoke (default, the "
                         "historical rounds) or pogodives (both seats on "
                         "the strat, as the bake's strat tier)")
    ap.add_argument('--focal-moveset', default='PECK:DIVE,FLY',
                    metavar='FAST:CM1,CM2',
                    help='focal Cramorant moveset (default: PvPoke default '
                         'Peck / Dive + Fly); e.g. PECK:DIVE,SURF for the '
                         'build our dives rank #1')
    ap.add_argument('--focal-ivs', default=None, metavar='A/D/S',
                    help='override the Cramorant focal IVs (default: PvPoke '
                         'default IVs), e.g. 0/15/14 -- for the IV-spread '
                         'robustness round')
    ap.add_argument('--lethal-dive-fix', action='store_true',
                    help='robustness round: opponents shield lethal Dives '
                         '(the fixed upstream rule) in EVERY variant')
    args = ap.parse_args()

    for k, v in PVPOKE_DEFAULTS.items():
        assert getattr(B, k) == v, f'knob {k} not at PvPoke default at start'

    variants = build_grid()
    if args.round8:
        variants = _round8_variants()
    if args.round7:
        variants = {'baseline': dict(PVPOKE_DEFAULTS),
                    'pg_lead40': dict(PVPOKE_DEFAULTS)}
        for vname in ROUND7_VARIANTS:
            variants[vname] = dict(PVPOKE_DEFAULTS)
        variants['pgS_start_ahead'] = dict(PVPOKE_DEFAULTS)
    if args.round6:
        variants = {'baseline': dict(PVPOKE_DEFAULTS)}
        v = dict(PVPOKE_DEFAULTS)
        variants['pg_lead40'] = v          # the shipped rule, as reference
        for rule_name in ROUND6_RULES:
            variants[rule_name] = dict(PVPOKE_DEFAULTS)
    if args.pogodives_verify:
        variants = {'baseline': dict(PVPOKE_DEFAULTS)}
        for lead in (0.30, 0.35, 0.40, 0.45):
            v = dict(PVPOKE_DEFAULTS)
            v['_POGODIVES_TANK_LEAD'] = lead
            variants[f'pg_lead{int(lead * 100)}'] = v
        v = dict(PVPOKE_DEFAULTS)
        v['_POGODIVES_TANK_LEAD'] = 10.0   # never conservative == static 1.4
        variants['pg_static14'] = v
    if args.adaptive:
        keep = {'baseline', 'dpe3_hp1.3_tank1.4', 'dpe3_hp1.3_tank1.8'}
        variants = {k: v for k, v in variants.items() if k in keep}
        for rule_name in ADAPTIVE_RULES:
            v = dict(PVPOKE_DEFAULTS)
            v['_CRAM_DIVE_GATE_DPE'] = 3.0
            variants[rule_name] = v
    if args.variants:
        keep = set(args.variants.split(',')) | {'baseline'}
        variants = {k: v for k, v in variants.items() if k in keep}
    if args.lethal_dive_fix:
        for v in variants.values():
            v['_CRAM_LETHAL_DIVE_SHIELD_FIX'] = True

    if args.opp_policy == 'pogodives' and args.opponent_counter:
        ap.error('--opp-policy pogodives and --opponent-counter are exclusive')
    opp_pol = None
    if args.opp_policy == 'pogodives':
        from gopvpsim.battle import pogodives_dp
        opp_pol = pogodives_dp
    focal_ivs = (tuple(int(x) for x in args.focal_ivs.split('/'))
                 if args.focal_ivs else None)
    _fm_part, _cm_part = args.focal_moveset.split(':')
    focal_moveset = (_fm_part, [c.strip() for c in _cm_part.split(',')])
    leagues = ['great', 'ultra'] if args.league == 'both' else [args.league]
    out_path = Path(args.out) if args.out else (
        REPO / 'userdata' / 'cramorant_lab' /
        f'lab_{time.strftime("%Y%m%d_%H%M%S")}.json')
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cells_by_variant = {}
    t0 = time.time()
    for league in leagues:
        pool, skipped = load_pool(league)
        print(f'[{league}] pool: {len(pool)} opponents'
              + (f' (skipped: {skipped})' if skipped else ''), flush=True)
        for i, (name, knobs) in enumerate(variants.items()):
            _r7_charged = None
            _pv_scen = ({(1, 0), (2, 0), (2, 1)}
                        if name == 'pgS_start_ahead' else None)
            if name in ROUND7_VARIANTS:
                _r7_charged, wrapper = make_round7_policies(
                    **ROUND7_VARIANTS[name])
            elif name in ROUND6_RULES:
                wrapper = make_round6_shield_policy(ROUND6_RULES[name])
            elif name in ADAPTIVE_RULES:
                wrapper = make_adaptive_shield_policy(ADAPTIVE_RULES[name])
            else:
                wrapper = None
            cells = run_variant(name, knobs, league, pool,
                                opponent_counter=args.opponent_counter,
                                focal_ivs=focal_ivs,
                                focal_moveset=focal_moveset,
                                focal_shield_policy=wrapper,
                                pogodives_focal=name.startswith('pg'),
                                focal_charged_policy=_r7_charged,
                                pvpoke_scenarios=_pv_scen,
                                opp_policy=opp_pol)
            cells_by_variant.setdefault(name, []).extend(cells)
            print(f'[{league}] {i + 1}/{len(variants)} {name} '
                  f'({time.time() - t0:.0f}s)', flush=True)

    # Knob-leak tripwire: a baseline re-run sample must be bit-identical.
    league = leagues[0]
    pool, _ = load_pool(league)
    sample = run_variant('baseline_recheck', dict(PVPOKE_DEFAULTS),
                         league, pool[:3],
                         opponent_counter=args.opponent_counter,
                         focal_ivs=focal_ivs,
                         focal_moveset=focal_moveset,
                         opp_policy=opp_pol)
    orig = [c for c in cells_by_variant['baseline']
            if c.get('league') == league
            and c.get('opp') in {p[0] for p in pool[:3]}]
    recheck = [{**c, 'variant': 'baseline'} for c in sample]
    assert orig == recheck, 'KNOB LEAK: baseline no longer reproduces'
    print('baseline recheck: bit-identical (no knob leakage)', flush=True)

    summary = summarize(cells_by_variant)
    result = {
        'meta': {'leagues': leagues, 'n_variants': len(variants),
                 'opponent_counter': args.opponent_counter,
                 'opp_policy': args.opp_policy,
                 'lethal_dive_fix': args.lethal_dive_fix,
                 'focal': f'Cramorant {args.focal_moveset}, '
                          + (f'IVs {args.focal_ivs}' if args.focal_ivs
                             else 'PvPoke default IVs'),
                 'elapsed_s': round(time.time() - t0, 1)},
        'summary': summary,
        'cells': [c for cells in cells_by_variant.values() for c in cells],
    }
    out_path.write_text(json.dumps(result, indent=1))
    print(f'\nwrote {out_path}')
    ranked = sorted(summary.items(),
                    key=lambda kv: -kv[1]['net_vs_baseline'])
    print(f"{'variant':34s} {'W':>4s} {'D':>3s} {'L':>4s} {'net':>5s}")
    for name, s in ranked[:15]:
        print(f"{name:34s} {s['wins']:4d} {s['draws']:3d} {s['losses']:4d} "
              f"{s['net_vs_baseline']:+5d}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
