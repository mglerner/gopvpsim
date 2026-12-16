#!/usr/bin/env python
"""Owned-collection IV breakdown -- point the IV-guide breakdown at the mons you
actually OWN, to decide which to build/power up.

Given a species, a league, a moveset, and a list of owned IV spreads, this sims
each owned spread vs the league meta pool and reports, per owned mon: CP, level,
effective stats, how many matchups it wins, and the named matchups it gives up
versus the best-possible spread for that species in that league (rank-1 by stat
product -- which in GL/UL is usually NOT the hundo, because lower IVs reach a
higher level under the CP cap).

League-aware via Pokemon.at_best_level (the CP cap binds in GL/UL; Master runs
to level 51). Three shipped surfaces carry a "Gives up vs #1" number and none
is a port of another -- each answers a different question, so do NOT expect
matching numbers:

* THIS CLI -- matchups the STAT-PRODUCT rank-1 spread (from
  gopvpsim.pokemon.iv_rank) wins but this IV loses, over EVEN shields
  ((0,0)/(1,1)/(2,2)), sim'd fresh against 15/15/15 opponents.
* The dive page's collection-table column (scripts/deep_dive_engine.js,
  the "Gives up vs #1" block) -- reference is the #1 IV on the CURRENT
  y-axis metric (default "Avg Battle Score"), over the shields and opponent
  filter the USER has selected, replayed off the dive's baked grid (dive
  opponent IVs). Its "#1" is NOT the stat-product rank-1: on the shipped
  Azumarill GL dive the default view ranks 0/13/14 first while stat-product
  rank 1 is 0/15/15. (Exception: under the mirror-wins y-axis the same
  column shows a baked mirror-cohort win SHORTFALL count, which honors
  neither the shield nor the opponent selection.)
* The gobattlekit bundle (scripts/export_owned_breakdown_bundle.py) --
  stat-product rank-1 + even shields like this CLI, but the dive's
  opponents/IVs like the website; gobattlekit consumes it and has no sim.

MVP CLI takes IV spreads directly; PokeGenie-CSV input (via gopvpsim
user_collection) is the next wiring step.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gopvpsim.pokemon import (
    Pokemon, LEAGUE_CAPS, LEAGUE_MAX_LEVEL, battle_stats, get_species,
    cp as calc_cp, iv_rank,
)
from gopvpsim.moves import get_moves
from gopvpsim.battle import simulate, BattlePokemon
from gopvpsim.data import get_default_moveset
from gopvpsim.user_collection import (
    parse_csv_text, get_species_name, eligible_final_forms,
)
from gopvpsim.evolution_lines import get_final_forms
from gopvpsim.pokemon import get_pokemon_index
from deep_dive import _parse_opponent_pool_line
# Re-exported on purpose: bottle_cap_advisor.py imports EVEN_SHIELDS from
# here, and this module is its shieldset-shaped entry point.
from deep_dive_lib.shields import EVEN_SHIELDS
from deep_dive_lib.sweep import tier_policies

_FAST, _CHARGED = get_moves()

# Default meta pools per league (the same pools the dives/guides use).
DEFAULT_POOLS = {
    'great':  'opponent_pools/gl_top50_plus_cs.txt',
    'ultra':  'opponent_pools/ul_top60.txt',
    'master': 'opponent_pools/master_top60.txt',
}


def load_pool(path, league):
    opps = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            # base / is_shadow from _parse_opponent_pool_line are authoritative
            # (keeps forms like '(Female)', strips only ' (Shadow)'). Re-parsing
            # the auto-generated display string instead mangles the '|'-override
            # syntax used by the UL/ML pools, e.g. 'Cradily | fast=ACID ...' ->
            # display 'Cradily (Acid / ...)' -> a non-existent species key.
            display, base, is_shadow, fast_ov, charged_ov = _parse_opponent_pool_line(line)
            if fast_ov is None or charged_ov is None:
                d_fast, d_charged = get_default_moveset(base, league=league, shadow=is_shadow)
            fast = fast_ov if fast_ov is not None else d_fast
            charged = list(charged_ov) if charged_ov is not None else list(d_charged)
            opps.append({'display': display, 'base': base, 'shadow': is_shadow,
                         'fast': fast, 'charged': charged})
    return opps


def make_bp(species, fast, charged, ivs, shields, league, shadow, max_level):
    p = Pokemon.at_best_level(species, *ivs, league=league,
                              max_level=max_level, shadow=shadow)
    fm = dict(_FAST[fast])
    cms = [dict(_CHARGED[c]) for c in charged]
    bp = BattlePokemon.from_pokemon(p, fm, cms, shields=shields,
                                    league_cp=LEAGUE_CAPS[league])
    return bp, p


def won_set(species, fast, charged, ivs, shadow, opponents, league,
            my_level, opp_level, shieldset=EVEN_SHIELDS, tier='pvpoke'):
    """Set of (opp_display, (shf, sho)) this spread wins over shieldset.

    ``tier`` is the policy on both seats (``sweep.tier_policies``):
    'pvpoke' (PvPoke play, the default) or 'pogodives' (the PoGoDives
    strat)."""
    pol0, pol1 = tier_policies(tier, True)
    won = set()
    for o in opponents:
        for shf, sho in shieldset:
            bp0, _ = make_bp(species, fast, charged, ivs, shf, league, shadow, my_level)
            bp1, _ = make_bp(o['base'], o['fast'], o['charged'], (15, 15, 15),
                             sho, league, o['shadow'], opp_level)
            r = simulate(bp0, bp1, charged_policy_0=pol0, charged_policy_1=pol1)
            if r.pvpoke_score(0) > r.pvpoke_score(1):
                won.add((o['display'], (shf, sho)))
    return won


def rank1_spread(species, league, max_level):
    """IV spread (a, d, h) with the highest stat product at the league cap.

    Thin wrapper over gopvpsim.pokemon.iv_rank -- the canonical ranking.
    The previous hand-rolled loop diverged from it two ways (DRY review
    2026-08-05): ties kept the FIRST-enumerated (lowest-IV) spread where
    iv_rank prefers the higher IV sum (PvPoke's tie-break), and it
    missed the Aegislash (Blade) whole-level rounding -- 9 of the
    top-80 meta species disagreed with the website/bundle reference.
    """
    top = iv_rank(species, league=league, max_level=max_level)[0]
    return (top['atk_iv'], top['def_iv'], top['sta_iv'])


def describe(species, league, ivs, shadow, max_level):
    base = get_species(species)
    p = Pokemon.at_best_level(species, *ivs, league=league,
                              max_level=max_level, shadow=shadow)
    s = battle_stats(base['atk'], base['def'], base['hp'], *ivs, p.level)
    cp = calc_cp(base['atk'], base['def'], base['hp'], *ivs, p.level)
    return {'level': p.level, 'cp': cp,
            'stats': (round(s['atk'], 1), round(s['def'], 1), int(s['hp']))}


def breakdown(species, league, fast, charged, owned, shadow=False,
              pool_path=None, max_level=None, opp_level=None,
              shieldset=EVEN_SHIELDS):
    """Per owned spread: stats + wins + matchups dropped vs the rank-1 spread."""
    # League-aware level ceiling: the per-league value comes from
    # pokemon.LEAGUE_MAX_LEVEL (itself derived from the LEAGUES descriptor), so
    # this comment deliberately does NOT restate the numbers -- a copy here
    # would just be a second table to keep in sync.
    # A bare 51.0 here showed GL/UL mons one level too high -- e.g. Carbink
    # 0/0/0 at L51.0/CP1341 instead of L50.0 -- whenever the CP cap doesn't bind
    # before L50. Same class as the deep_dive.py:4602 IV-scanner fix.
    _ceiling = LEAGUE_MAX_LEVEL.get(league, 51.0)
    if max_level is None:
        max_level = _ceiling
    if opp_level is None:
        opp_level = _ceiling
    pool_path = pool_path or DEFAULT_POOLS[league]
    opponents = load_pool(pool_path, league)
    ref = rank1_spread(species, league, max_level)
    ref_won = won_set(species, fast, charged, ref, shadow, opponents, league,
                      max_level, opp_level, shieldset)

    rows = []
    for ivs in [ref] + [iv for iv in owned if tuple(iv) != tuple(ref)]:
        ivs = tuple(ivs)
        won = won_set(species, fast, charged, ivs, shadow, opponents, league,
                      max_level, opp_level, shieldset)
        dropped = sorted(f"{d} {s[0]}-{s[1]}" for (d, s) in (ref_won - won))
        d = describe(species, league, ivs, shadow, max_level)
        rows.append({'ivs': ivs, 'is_ref': ivs == tuple(ref),
                     'wins': len(won), 'total': len(opponents) * len(shieldset),
                     'dropped_vs_ref': dropped, **d})
    rows.sort(key=lambda r: (-r['wins'], r['dropped_vs_ref'] != []))
    return {'species': species, 'league': league, 'rank1': ref,
            'pool': pool_path, 'n_opp': len(opponents), 'rows': rows}


def _fmt(res):
    out = [f"{res['species']} ({res['league'].title()} League) -- rank-1 IV "
           f"{'/'.join(map(str, res['rank1']))}, {res['n_opp']} opponents, even shields"]
    for r in res['rows']:
        tag = '  [rank-1]' if r['is_ref'] else ''
        a, d, h = r['ivs']
        out.append(f"  {a}/{d}/{h}  L{r['level']}  CP{r['cp']}  "
                   f"({r['stats'][0]}/{r['stats'][1]}/{r['stats'][2]})  "
                   f"wins {r['wins']}/{r['total']}{tag}")
        drops = ', '.join(r['dropped_vs_ref']) or 'nothing (matches rank-1 win set)'
        out.append(f"        gives up vs rank-1: {drops}")
    return '\n'.join(out)


def collect_owned_spreads(mons, species, shadow, league, max_level):
    """(spreads, n_gender_skipped, n_overlevel_skipped) of rows that can
    actually BE ``species`` in ``league``.

    A row counts iff its shadow flag matches, ``species`` is one of its
    GENDER-ELIGIBLE final forms (eligible_final_forms — a male Lechonk is
    not an Oinkologne (Female)-to-be), and its current level does not
    exceed the league-capped level for its spread (power-ups are one-way;
    CP4 parity with user_collection's min_level guard). Spreads are
    deduped and sorted. DRY review 2026-08-05 entry 2.
    """
    idx = get_pokemon_index()
    keep, gender_skipped, over_skipped = [], 0, 0
    for m in mons:
        if m['is_shadow'] != shadow:
            continue
        base = get_species_name(m['name'], m['form'], False)
        if species not in get_final_forms(base):
            continue
        if species not in eligible_final_forms(m, idx):
            gender_skipped += 1
            continue
        p = Pokemon.at_best_level(species, m['atk_iv'], m['def_iv'],
                                  m['sta_iv'], league=league,
                                  max_level=max_level, shadow=shadow)
        if (m.get('level') or 1.0) > p.level:
            over_skipped += 1
            continue
        keep.append((m['atk_iv'], m['def_iv'], m['sta_iv']))
    return sorted(set(keep)), gender_skipped, over_skipped


def main():
    ap = argparse.ArgumentParser(description='Owned-mon IV breakdown.')
    ap.add_argument('species', help='PvPoke speciesName, base form (form OK, no '
                    '"(Shadow)" suffix -- use --shadow)')
    ap.add_argument('--league', default='great', choices=list(LEAGUE_CAPS))
    ap.add_argument('--shadow', action='store_true')
    ap.add_argument('--ivs', nargs='+',
                    help='owned spreads as a/d/h, e.g. --ivs 0/15/15 1/14/14')
    ap.add_argument('--csv', help='PokeGenie CSV export; owned copies of '
                    '<species> are pulled from it (use --ivs OR --csv)')
    ap.add_argument('--fast'); ap.add_argument('--charged', nargs='+')
    ap.add_argument('--pool')
    ap.add_argument('--top', type=int, default=12,
                    help='show only your best N spreads (+ rank-1); default 12')
    a = ap.parse_args()

    if a.fast and a.charged:
        fast, charged = a.fast, a.charged
    else:
        fast, charged = get_default_moveset(a.species.replace(' (Shadow)', ''),
                                            league=a.league, shadow=a.shadow)
        charged = list(charged)

    if a.csv:
        target = a.species + (' (Shadow)' if a.shadow else '')
        mons = parse_csv_text(open(a.csv, encoding='utf-8-sig').read())
        # Include pre-evolutions: IVs carry through evolution unchanged, so a
        # Tinkatink counts as an owned Tinkaton-to-be. Shadow status, gender,
        # and level carry through too — see collect_owned_spreads.
        ceiling = LEAGUE_MAX_LEVEL.get(a.league, 51.0)
        owned, gskip, oskip = collect_owned_spreads(
            mons, a.species, a.shadow, a.league, ceiling)
        if not owned:
            print(f"No owned {target} (or its pre-evos) found in {a.csv}.")
            return
        note = ''
        if gskip or oskip:
            parts = []
            if gskip:
                parts.append(f"{gskip} wrong-gender row(s)")
            if oskip:
                parts.append(f"{oskip} over-leveled-for-{a.league} row(s)")
            note = f" (skipped {', '.join(parts)})"
        print(f"Found {len(owned)} distinct owned {target} IV spreads "
              f"(incl. pre-evos){note}.\n")
    elif a.ivs:
        owned = [tuple(int(x) for x in s.split('/')) for s in a.ivs]
    else:
        ap.error('provide --csv or --ivs')

    res = breakdown(a.species, a.league, fast, charged, owned,
                    shadow=a.shadow, pool_path=a.pool)
    shown = len(res['rows'])
    res['rows'] = res['rows'][:max(1, a.top)]
    print(_fmt(res))
    if shown > len(res['rows']):
        print(f"  ... ({shown - len(res['rows'])} more distinct spreads; "
              f"--top {shown} to show all)")


if __name__ == '__main__':
    main()
