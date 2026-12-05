#!/usr/bin/env python
"""Hard-fail when a committed opponent pool has drifted from live rankings.

WHY THIS EXISTS
---------------
Opponent pools are the INPUT to every dive: `deep_dive.py --opponents-file`
reads them, and every score, threshold, spread and published page is computed
against whatever species they name. Nothing regenerated them and nothing
checked them -- `build_opponent_pool.py` appears in ZERO of
`overnight_redive.sh`, `run_website_dives.py`, `publish_website.sh` and
`phase2_preship.sh` (verified 2026-09-02). So a season-start bake against
stale pools is wrong everywhere at once, silently, with the chain exiting
SUCCESS.

This bites hardest at a REBALANCE, because new rankings change pool
MEMBERSHIP, not just order -- and a new opponent is a new cache column, so it
is not migrate-able either. The June 2026 rebalance pulled Umbreon, Milotic,
Dondozo and Primeape into the GL pool; nothing would have told us.

Per the lens-grid rule (CLAUDE.md): a cheap lens becomes a code-level guard
that cannot silently regress. This is the "input-freshness" cell.

WHAT IT CHECKS
--------------
* RECIPE-BACKED pools (`build_opponent_pool.RECIPES`): re-run the recipe
  against live data and diff MEMBERSHIP against the committed file. Any
  add/remove fails.
* RANKINGS-DERIVED pools with no recipe (`ul_top60`, `master_top60`): compare
  against the live top-N for that league. These were hand-built, so the check
  is a staleness signal rather than a regeneration.
* TOURNAMENT pools (`cs_*`): SKIPPED by design. They record which species were
  actually used at a past event -- a historical fact that cannot drift.

Ordering is deliberately NOT checked: dives iterate the whole pool, so order
is presentation. Membership is what changes the work.

Usage:
    python scripts/verify_opponent_pools.py            # check all, exit 1 on drift
    python scripts/verify_opponent_pools.py --quiet    # only report problems
    python scripts/verify_opponent_pools.py --json     # machine-readable
"""
from __future__ import annotations

import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'scripts'))

POOL_DIR = os.path.join(REPO, 'opponent_pools')

# Pools built from a past tournament's rosters. Historical facts; they do not
# track live rankings and must never be "refreshed".
TOURNAMENT_PREFIXES = ('cs_',)

# Hand-built pools with no recipe, checked against a live rankings top-N.
# (league, N). N is the size the file's own header claims it was built at.
RANKINGS_DERIVED = {
    'ul_top60.txt': ('ultra', 60),
    'master_top60.txt': ('master', 60),
}

# Hand-built pools checked against union(open top N, mega-cup top N), like
# the GL recipe (Michael, 2026-12-05). Master is NOT here: no Master dives
# exist, and its mega top 60 is 26 megas -- a separate decision.
MEGA_UNION_LEAGUES = {'ultra'}

# Species deliberately kept OUT of a pool, with the reason. Without this the
# guard reports an open curation decision as rot, and a guard that cries wolf
# is a guard nobody reads. An entry here is reported (so the decision stays
# visible) but does not fail.
#
# Add one ONLY for a decision someone actually made. "We have not looked at it
# yet" is drift, not an exclusion.
CURATED_EXCLUSIONS = {
    'gl_top50_plus_cs': {
        'Cramorant': ('open curation call (TODO.md, Cramorant accepted test '
                      'debt (b)): whether Cramorant enters the pool as an '
                      'OPPONENT for other species dives is Michael\'s to '
                      'decide; until then no shipped dive sims against it'),
    },
    'ul_top60.txt': {
        'Cramorant': ('same open curation call as the GL pool'),
    },
}

# Aegislash is excluded by the GENERATOR (build_opponent_pool.CURATED_EXCLUSIONS)
# so that a regeneration keeps it out. Fold those entries in here too, from the
# same table, so the checker reads one source rather than a hand-kept copy.
import build_opponent_pool as _bop  # noqa: E402  (sys.path set above)

for _pool, _entries in _bop.CURATED_EXCLUSIONS.items():
    CURATED_EXCLUSIONS.setdefault(_pool, {}).update(_entries)


def _species_only(name):
    """Drop an inline `| fast=.. | charged=..` override.

    _read_pool normalises pool lines to bare species names, so a curated
    inclusion that CARRIES a moveset (both Thievul variants, 2026-09-10) must
    be normalised the same way before the two sets are compared -- otherwise
    the requirement can never be satisfied and the guard reports permanent
    drift on a pool that is actually correct.

    Consequence, stated because it is a real weakening: this checks that the
    SPECIES is present, not that each moveset variant is. The generator is
    what guarantees the variants, and test_recipes_actually_apply_their_
    inclusions pins that.
    """
    return name.split('|', 1)[0].strip()


def _required(pool_key):
    """Curated inclusions for a pool -- the table lives with the RECIPES.

    Shared with build_opponent_pool so a regeneration applies exactly what
    this checker enforces. Without that pairing "remember to add X" is a note
    someone has to honour by hand on every rebuild, which is how the pools
    went stale to begin with.
    """
    from build_opponent_pool import CURATED_INCLUSIONS
    # Keys are normalised to bare species names: an inclusion may carry an
    # inline moveset override (both Thievul variants), and _read_pool strips
    # those, so the two sides have to be compared in the same shape. See
    # _species_only.
    return {_species_only(k): v
            for k, v in CURATED_INCLUSIONS.get(pool_key, {}).items()}


def _read_pool(path):
    """Species names from a pool file, in file order.

    Mirrors deep_dive's reader: skip blanks and `#` comments, and take the
    part before any `|` override (`'Forretress | fast=BUG_BITE'`).
    """
    names = []
    with open(path) as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            names.append(line.split('|', 1)[0].strip())
    return names


def _live_top_n(league, n):
    from gopvpsim.data import load_rankings
    # resolvable_name, not speciesName: PvPoke displays some form-change
    # species under a name that maps to an UNRANKED gamemaster id, and a
    # pool written with the display name is silently undivable. Must match
    # what the recipes emit or every rebuild reads as drift.
    if league in MEGA_UNION_LEAGUES:
        return _bop.top_open_plus_mega(league, n)
    return [_bop.resolvable_name(r) for r in load_rankings(league)[:n]]


def check_recipe_pool(name, recipe):
    """Recompute a recipe pool and diff membership against the committed file."""
    path = os.path.join(POOL_DIR, f'{name}.txt')
    if not os.path.exists(path):
        return {'pool': name, 'status': 'MISSING', 'detail': path}
    committed = set(_read_pool(path))
    result = recipe()
    # recipes return either a name list or (names, header)
    live_names = result[0] if isinstance(result, tuple) else result
    live = {n.split('|', 1)[0].strip() for n in live_names}

    excluded = CURATED_EXCLUSIONS.get(name, {})
    required = _required(name)
    # THE failure direction: a species the pool does not contain but should --
    # either a live meta entrant, or a curated inclusion we decided to sim
    # against regardless of the rank cut. Both are opponents every dive would
    # otherwise be blind to.
    missing = sorted((live - committed - set(excluded))
                     | (set(required) - committed))
    # The other direction is informational: pool entries the recipe no longer
    # produces. Some are deliberate hand-extensions (dive focals that never
    # cleared the auto recipe -- see the pool headers), so this must NOT fail;
    # it only tells you what a regeneration would drop.
    extra = sorted(committed - live)
    return {
        'pool': name, 'status': 'DRIFT' if missing else 'OK',
        'committed': len(committed), 'live': len(live),
        'added': missing, 'removed': extra,
        'curated_out': sorted(set(excluded) & live),
        'reasons': excluded,
    }


def check_rankings_pool(fname, league, n):
    """Compare a hand-built pool against the live top-N of its league.

    Reported as membership drift rather than "wrong": these pools are curated
    (unions, hand-extensions), so extra entries are expected. What matters is
    live top-N species MISSING from the pool -- those are meta entrants a dive
    would never sim against.
    """
    path = os.path.join(POOL_DIR, fname)
    if not os.path.exists(path):
        return {'pool': fname, 'status': 'MISSING', 'detail': path}
    committed = set(_read_pool(path))
    live = set(_live_top_n(league, n))
    excluded = CURATED_EXCLUSIONS.get(fname, {})
    required = _required(fname)
    missing = sorted((live - committed - set(excluded))
                     | (set(required) - committed))
    return {
        'pool': fname, 'status': 'DRIFT' if missing else 'OK',
        'committed': len(committed), 'live': len(live),
        'added': missing,          # live top-N absent from the pool
        'removed': [],             # curated extras are not drift
        'curated_out': sorted(set(excluded) & live),
        'reasons': excluded,
    }


def run():
    from build_opponent_pool import RECIPES
    rows = []
    for name, recipe in sorted(RECIPES.items()):
        if name.startswith(TOURNAMENT_PREFIXES):
            rows.append({'pool': name, 'status': 'SKIP',
                         'detail': 'tournament roster; historical, cannot drift'})
            continue
        try:
            rows.append(check_recipe_pool(name, recipe))
        except Exception as e:               # a recipe that cannot run is drift
            rows.append({'pool': name, 'status': 'ERROR',
                         'detail': f'{type(e).__name__}: {e}'})
    for fname, (league, n) in sorted(RANKINGS_DERIVED.items()):
        try:
            rows.append(check_rankings_pool(fname, league, n))
        except Exception as e:
            rows.append({'pool': fname, 'status': 'ERROR',
                         'detail': f'{type(e).__name__}: {e}'})
    return rows


def curated_audit():
    """One row per curated-table entry, classified against TODAY's rankings.

    Run after every pool rebuild that follows a move update (twice a year;
    docs/rebalance_checklist.md section D). Statuses:

      WORKING       the entry changes the pool (an inclusion the cut would
                    not produce, an exclusion the cut would)
      REDUNDANT     the cut produces the same pool without it; harmless as a
                    pin, but its recorded reason may have aged
      CONTRADICTED  an exclusion whose species IS in the committed pool file,
                    so the table and the pool disagree
    """
    import build_opponent_pool as bop
    from gopvpsim.data import load_rankings
    league_of = {'gl_top50_plus_cs': 'great', 'gl_top30_plus_cs_top100': 'great',
                 **{f: lg for f, (lg, _n) in RANKINGS_DERIVED.items()}}
    ranks = {}

    def rank(league, species):
        if league not in ranks:
            names = [bop.resolvable_name(r) for r in load_rankings(league)]
            ranks[league] = {n: i + 1 for i, n in reversed(list(enumerate(names)))}
        return ranks[league].get(species)

    def without_tables(pool):
        """The pool the cut alone produces (curated tables emptied)."""
        if pool in RANKINGS_DERIVED:
            league, n = RANKINGS_DERIVED[pool]
            return set(_live_top_n(league, n))
        saved = (bop.CURATED_INCLUSIONS, bop.CURATED_EXCLUSIONS,
                 bop.ITSAXN_META_PLUS, bop.ITSAXN_STRONG_SPICE)
        try:
            bop.CURATED_INCLUSIONS, bop.CURATED_EXCLUSIONS = {}, {}
            bop.ITSAXN_META_PLUS = type(saved[2])()
            bop.ITSAXN_STRONG_SPICE = type(saved[3])()
            result = bop.RECIPES[pool]()
        finally:
            (bop.CURATED_INCLUSIONS, bop.CURATED_EXCLUSIONS,
             bop.ITSAXN_META_PLUS, bop.ITSAXN_STRONG_SPICE) = saved
        names = result[0] if isinstance(result, tuple) else result
        return set(names)

    def committed(pool):
        # BARE lines only: 'Thievul | fast=...' is a moveset variant that
        # REPLACES the excluded bare 'Thievul', not a contradiction of it.
        fname = pool if pool.endswith('.txt') else f'{pool}.txt'
        with open(os.path.join(POOL_DIR, fname)) as fh:
            return {ln.strip() for ln in fh
                    if ln.strip() and not ln.startswith('#') and '|' not in ln}

    rows, bare = [], {}
    for pool in league_of:
        bare[pool] = without_tables(pool)
    for pool, table in bop.CURATED_INCLUSIONS.items():
        for entry in table:
            species = entry.split('|', 1)[0].strip()
            variant = '|' in entry
            rows.append({'table': 'inclusion', 'pool': pool, 'entry': entry,
                         'rank': rank(league_of[pool], species),
                         'status': 'WORKING' if variant or species not in bare[pool]
                         else 'REDUNDANT'})
    for label, table in (('itsaxn meta+', bop.ITSAXN_META_PLUS),
                         ('itsaxn strong spice', bop.ITSAXN_STRONG_SPICE)):
        pool = 'gl_top50_plus_cs'
        for species in table:
            rows.append({'table': label, 'pool': pool, 'entry': species,
                         'rank': rank('great', species),
                         'status': 'REDUNDANT' if species in bare[pool]
                         else 'WORKING'})
    for pool, table in CURATED_EXCLUSIONS.items():
        have = committed(pool)
        for species in table:
            status = ('CONTRADICTED' if species in have
                      else 'WORKING' if species in bare[pool] else 'REDUNDANT')
            rows.append({'table': 'exclusion', 'pool': pool, 'entry': species,
                         'rank': rank(league_of[pool], species), 'status': status})
    return rows


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--quiet', action='store_true',
                    help='only print pools with a problem')
    ap.add_argument('--json', action='store_true', help='machine-readable output')
    ap.add_argument('--curated-audit', action='store_true',
                    help='classify every curated-table entry against live '
                         'rankings (WORKING / REDUNDANT / CONTRADICTED); '
                         'exits 1 on any CONTRADICTED')
    args = ap.parse_args()

    if args.curated_audit:
        rows = curated_audit()
        if args.json:
            print(json.dumps(rows, indent=1))
        else:
            for r in sorted(rows, key=lambda r: (r['status'], r['table'],
                                                 r['pool'], r['entry'])):
                rk = f"#{r['rank']}" if r['rank'] else 'unranked'
                print(f"  {r['status']:13s}{r['table']:20s}{r['pool']:26s}"
                      f"{rk:10s}{r['entry']}")
            n = {k: sum(r['status'] == k for r in rows)
                 for k in ('WORKING', 'REDUNDANT', 'CONTRADICTED')}
            print(f"\n{len(rows)} curated entries: {n['WORKING']} working, "
                  f"{n['REDUNDANT']} redundant, {n['CONTRADICTED']} "
                  f"contradicted.")
        return 1 if any(r['status'] == 'CONTRADICTED' for r in rows) else 0

    rows = run()
    if args.json:
        print(json.dumps(rows, indent=1))
    else:
        for r in rows:
            if args.quiet and r['status'] in ('OK', 'SKIP'):
                continue
            head = f"  {r['status']:8s} {r['pool']}"
            if r['status'] in ('OK', 'DRIFT'):
                head += f"  ({r['committed']} committed, {r['live']} live)"
            print(head)
            if r.get('detail'):
                print(f"           {r['detail']}")
            for s_ in r.get('added') or []:
                print(f"           MISSING from pool (live now): {s_}")
            for s_ in r.get('curated_out') or []:
                print(f"           curated out: {s_}")
                print(f"             reason: {r['reasons'][s_]}")
            extras = r.get('removed') or []
            if extras and not args.quiet:
                print(f"           (informational) {len(extras)} pool entries "
                      f"the recipe no longer produces -- some are deliberate "
                      f"hand-extensions; a regeneration would drop them:")
                print(f"             {', '.join(extras)}")

    bad = [r for r in rows if r['status'] in ('DRIFT', 'MISSING', 'ERROR')]
    if bad:
        print(f"\nOPPONENT POOLS STALE: {len(bad)} of {len(rows)} need attention.")
        print("Pools are the INPUT to every dive -- a bake against these is "
              "wrong everywhere at once, and new opponents are new cache "
              "columns (not migrate-able).")
        print("Regenerate a recipe pool with:")
        for r in bad:
            if r['status'] == 'DRIFT' and not r['pool'].endswith('.txt'):
                print(f"    python scripts/build_opponent_pool.py {r['pool']}")
        print("Hand-built pools (ul_top60, master_top60) need a curation pass.")
        return 1
    print(f"\nAll {len(rows)} opponent pools match live rankings.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
