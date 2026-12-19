"""Derive the website dive list from the opponent pools.

WHY THIS EXISTS. Until 2026-09-09 the dive list was a 950-line hand-written
``DIVES`` literal in run_website_dives.py, maintained independently of the
opponent pools. The two drifted badly: of 71 GL pool species, 31 had no dive
page (everything the rebalance and ItsAxn's tier list brought in -- Deoxys
(Defense), Hydreigon (Shadow), Toxapex, Ninetales (Alolan), Rillaboom,
Spidops, ...), while 20 dive focals were absent from the pool (last season's
picks that have since fallen out: Greedent #197, Lickilicky #155, Wigglytuff
#107, Sealeo, Sliggoo). Nothing regenerated one from the other and nothing
warned when they diverged.

It also carried a lot of pure duplication: ``html_base`` is the constant
'index.html' on all 95 entries, ``opponents_file`` is 95 copies of 2 values,
and 9 of 13 ``reference`` movesets simply restated PvPoke's default -- which
means they go silently STALE when PvPoke rebalances (Oinkologne's default
moved to TAKE_DOWN this season and the pinned reference did not follow).

WHAT IS DERIVED vs OVERRIDDEN. Everything mechanical comes from the pool:
species, league, shadow, slug, html_base, opponents_file. Only genuinely
editorial content lives in the tables below -- moveset pins, non-default
reference lines, strategy-policy choices, how many movesets to show, and
whether hand-authored thresholds apply.

WIRED IN 2026-09-10 (run_website_dives.DIVES = all_dives()).

MOVESET RULES (2026-09-11). "Bake" must mean "bake with a legit set of
moves", so how many movesets a page renders is a RULE, not a per-slug fact:

1. Every dive renders DEFAULT_TOP_MOVESETS screened movesets. The old
   literal carried 42 per-slug ``top_movesets`` overrides (35 of them ``1``,
   a cheap-coverage setting from a 2026-06-25 bulk add) that were copied
   verbatim into this table by the equivalence gate. They made Sableye
   render ONE moveset and Shadow Sableye FOUR, so the two pages shared no
   moveset at all. ``top_movesets`` is no longer an override key.
2. PvPoke's default moveset is always a rendered page: deep_dive.py sweeps
   the ``--reference auto`` moveset and appends it when the screen prunes
   it (deep_dive.py "Reference sweep"). Nothing to configure here.
3. A shadow/plain PAIR renders the UNION of both members' screened sets
   (``pair_partner`` below; run_website_dives passes ``--union-with-form``
   plus the partner's pins so each dive can reproduce the partner's screen
   deterministically). Pairing requires the same species and league and
   either the same ``--fast`` pin or one side unpinned, so the Forretress
   fast-move split pages pair only with their like-fast shadow sibling.
"""
from __future__ import annotations

import os
import re

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Mechanical, and identical across every entry of the old literal.
HTML_BASE = 'index.html'
DEFAULT_OPPONENTS = {
    'great': 'opponent_pools/gl_top50_plus_cs.txt',
    'ultra': 'opponent_pools/ul_top60.txt',
}

# PvPoke writes regional forms as "Corsola (Galarian)"; the published slugs put
# the region FIRST ("galarian-corsola-great-league"). A rule, not exceptions --
# it covers 7 of the 11 slugs the naive rule got wrong.
_REGIONAL = re.compile(r'^(.*?)\s*\((Alolan|Galarian|Hisuian|Paldean)\)$')


def dive_slug(species, league, shadow=False):
    """The published slug for a dive. URL STABILITY DEPENDS ON THIS."""
    m = _REGIONAL.match(species)
    name = f'{m.group(2)} {m.group(1)}' if m else species
    if shadow:
        name = 'Shadow ' + name
    base = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
    return f'{base}-{league}-league'


# Slugs the rule cannot produce. Kept because the URLs are already published.
SLUG_EXCEPTIONS = {
    # Forretress GL shipped one page per FAST MOVE until 2026-12-05 and is
    # out of the GL pool since (no page). Kept so that, if it returns on
    # rank, it comes back at its published URL.
    ('Forretress', 'great', False): 'forretress-volt-switch-great-league',
    ('Forretress', 'great', True): 'forretress-shadow-volt-switch-great-league',
    # "Complete Forme" is shortened to "complete" in the published URL.
    ('Zygarde (Complete Forme)', 'ultra', False): 'zygarde-complete-ultra-league',
}

# Pages for species outside the pools. Minior only since 2026-12-05 (Michael):
# a species out of the normal union gets no page and no pinned moves. The
# Bug Bite Forretress and Oinkologne (Female) pages went on that rule.
EXTRA_DIVES = [
    # Minior (2026-10-24): outside the GL pool (PvPoke rank ~130), dived on
    # request in both battle forms. Rollout pinned (the Take Down line is
    # off-meta) so the three charged pairs -- Acrobatics+Power Gem (PvPoke's
    # default), Acrobatics+Ancient Power, Power Gem+Ancient Power -- all
    # render under DEFAULT_TOP_MOVESETS. 'Minior (Core only)' is the
    # synthetic stored-form variant (data.SPECIES_VARIANTS): same Core IV
    # spreads, no Meteor phase. PvPoke has no such species (its minior_core
    # always opens in Meteor), so no sandbox URL can replay a Core-only
    # battle: sandbox_links=False on both Core-only dives.
    dict(species='Minior (Core)', league='great', shadow=False,
         slug='minior-core-great-league',
         extra_args=['--fast', 'ROLLOUT'],
         reference='ROLLOUT,ACROBATICS,POWER_GEM'),
    dict(species='Minior (Core only)', league='great', shadow=False,
         slug='minior-core-only-great-league',
         sandbox_links=False,
         extra_args=['--fast', 'ROLLOUT'],
         reference='ROLLOUT,ACROBATICS,POWER_GEM'),
    # Minior UL (2026-10-25, on request; PvPoke UL rank ~550). Same pins as
    # GL plus --no-single-charged: Michael does not want the one-charged-move
    # pages the GL dives render (Minior has three charged moves, so the
    # screen kept two singles alongside the three pairs). NB our Meteor
    # level in UL is 52 where PvPoke's is 55 (docs/pvpoke_divergences.md
    # item 9): the shell phase runs ~1.8% weaker than PvPoke's, so UL cells
    # are not expected to be PvPoke-exact.
    dict(species='Minior (Core)', league='ultra', shadow=False,
         slug='minior-core-ultra-league',
         extra_args=['--fast', 'ROLLOUT', '--no-single-charged'],
         reference='ROLLOUT,ACROBATICS,POWER_GEM'),
    dict(species='Minior (Core only)', league='ultra', shadow=False,
         slug='minior-core-only-ultra-league',
         sandbox_links=False,
         extra_args=['--fast', 'ROLLOUT', '--no-single-charged'],
         reference='ROLLOUT,ACROBATICS,POWER_GEM'),
]

# Editorial per-dive settings, keyed by slug. Anything absent is derived.
#   extra_args    -- pin a specific moveset (form splits, off-meta builds)
#   reference     -- the comparison line on the page
#   policy        -- overrides DEFAULT_POLICY ('pvpoke' = one PvPoke tier)
#   analysis_tier -- overrides DEFAULT_ANALYSIS_TIER (two-tier dives only)
#   sandbox_links -- overrides DEFAULT_SANDBOX_LINKS ('both' dives only)
#   (top_movesets is deliberately NOT an override key: every dive renders
#    the same DEFAULT_TOP_MOVESETS, see the moveset rules below)
#   thresholds    -- True where hand-authored thresholds/*.toml apply; the old
#                    literal spelled this as no_thresholds=True on 90 of 95
#                    entries, i.e. thresholds are the EXCEPTION, not the rule
#
# Keys are checked against the emitted slugs by check_override_keys() below;
# the bake refuses to start on an orphan. Three were live and unreported on
# 2026-09-20: 'dewgong-great-league' (Dewgong left the GL pool) and
# 'mimikyu-busted-{great,ultra}-league' (the Busted pages were dropped in the
# pool-derived rewrite; their pins were copied here by the equivalence gate
# and never removed). Removed with that check.
DIVE_OVERRIDES = {
 # Aegislash: each form pins its own moves (Blade is not a ranked id, so
 # there is no rankings default to fall back on for a top-movesets pass).
 'aegislash-blade-great-league': {'extra_args': ['--fast', 'PSYCHO_CUT',
                                                 '--charged', 'SHADOW_BALL,GYRO_BALL']},
 'aegislash-shield-great-league': {'extra_args': ['--fast', 'AEGISLASH_CHARGE_PSYCHO_CUT',
                                                  '--charged', 'SHADOW_BALL,GYRO_BALL']},
 # Cramorant: pinned to both tiers whatever DEFAULT_POLICY says; the
 # certifier (cramorant_certify.py) and the strategy article read both.
 'cramorant-great-league': {'policy': 'both'},
 'cramorant-ultra-league': {'policy': 'both'}}
# No page sets 'thresholds': True since 2026-12-05: every file under
# thresholds/ is marked stale (docs/threshold_schema.md "Stale files"), and
# tests/test_stale_thresholds.py fails a flag that points at a stale file.


# Rule 1: one moveset count for every dive (deep_dive.py's own default is 5;
# named here so the chain and the tests read one number).
DEFAULT_TOP_MOVESETS = 5

# The tier rule (PLAN2 R1, the owner's D2/D1 switch): every dive, cups
# included, bakes both policy tiers (PvPoke's battle AI and the PoGoDives
# strat), computes its analysis -- the moveset screen, thresholds, slayer,
# cards -- on the strat, so the page opens on the strat, and carries
# offline-verified pvpoke.com sandbox links for the cells where the tiers
# differ. run_website_dives.build_command applies these; a dive overrides
# one with a 'policy' / 'analysis_tier' / 'sandbox_links' key (DIVE_OVERRIDES
# or EXTRA_DIVES). The analysis tier and the links need both tiers, so a
# dive overridden to policy 'pvpoke' gets neither.
DEFAULT_POLICY = 'both'
DEFAULT_ANALYSIS_TIER = 'pogodives'
DEFAULT_SANDBOX_LINKS = True


def check_override_keys(dives, overrides=None):
    """Preflight: every DIVE_OVERRIDES key must name a dive we emit.

    The table is keyed by SLUG but the slugs are DERIVED from the opponent
    pools, so a pool regeneration that drops a species -- or a change to the
    slug rule -- silently strips that dive's editorial content (moveset pin,
    reference line, policy, hand-authored thresholds). The bake still runs
    and the page still renders; it just renders against a moveset nobody
    chose. That is the same class of miss as the cup-slug typo
    check_cup_slugs catches, so it fails the same way: loudly, in seconds,
    before any dive runs.

    Raises ValueError listing every key that matches no slug.
    """
    table = DIVE_OVERRIDES if overrides is None else overrides
    slugs = {d['slug'] for d in dives}
    orphans = sorted(k for k in table if k not in slugs)
    if orphans:
        raise ValueError(
            "DIVE_OVERRIDES preflight failed: these keys name no dive in the "
            "registry, so their editorial content is silently dropped:\n  "
            + "\n  ".join(orphans)
            + "\n\nEither rename the key to the slug the registry now emits "
              "(dive_slug / SLUG_EXCEPTIONS), or delete the entry if the "
              "dive is gone for good.")


def _pin(dive, flag):
    """Value of a pinned ``--fast`` / ``--charged`` in a dive's extra_args."""
    args = dive.get('extra_args') or []
    return args[args.index(flag) + 1] if flag in args else None


def pair_partner(dive, dives):
    """The shadow/plain sibling of ``dive`` in ``dives``, or None (rule 3).

    Same species and league, opposite shadow flag, and compatible fast-move
    pins: equal, or at most one side pinned. Cup dives never pair (their
    pools are cup-specific). Exactly one partner is expected; more than one
    is a registry error, not a choice to make silently.
    """
    if dive.get('cup'):
        return None
    my_fast = _pin(dive, '--fast')
    hits = []
    for other in dives:
        if other is dive or other.get('cup'):
            continue
        if (other['species'], other['league']) != (dive['species'], dive['league']):
            continue
        if bool(other.get('shadow')) == bool(dive.get('shadow')):
            continue
        their_fast = _pin(other, '--fast')
        if my_fast and their_fast and my_fast != their_fast:
            continue
        hits.append(other)
    if len(hits) > 1:
        raise ValueError(f"{dive['slug']}: {len(hits)} pair partners "
                         f"({[h['slug'] for h in hits]}); pins must disambiguate")
    return hits[0] if hits else None


def _pool_path(league):
    return DEFAULT_OPPONENTS[league]


# Limited cups with dives: cup key (gopvpsim.data.CUP_REGISTRY) -> its pool
# (build_opponent_pool recipe of the same name). Every species in the pool
# gets a page `<species>-<cup>-cup`; remove the entry here to take a cup's
# pages out of the bake (a take-down is not done until the roster entry goes).
CUP_POOLS = {
    # EUIC 2027 mock meta (Michael 2026-12-10): feeds the Meta Explorer's
    # `euic-2027-*` metas and puts an EUIC link on each species' index line.
    'euic2027': 'opponent_pools/euic2027_great.txt',
}


def cup_dive_slug(species, cup, shadow=False):
    """`<species>-<cup>-cup`, the species half by dive_slug's rule."""
    from gopvpsim.data import cup_slug_suffix
    return dive_slug(species, 'x', shadow)[:-len('x-league')] + cup_slug_suffix(cup)


def read_pool(league, path=None):
    """Species names from the league's opponent pool (or the pool at
    ``path``), in file order."""
    out = []
    with open(os.path.join(REPO_ROOT, path or _pool_path(league))) as fh:
        for raw in fh:
            entry = raw.split('#')[0].strip()
            if entry:
                out.append(entry.split('|')[0].strip())
    return out


def derive_dives(league):
    """Build the dive list for a league from its opponent pool.

    ONE dive per species, not per pool LINE. A species can appear on several
    lines with different inline movesets -- both Thievul variants are in the
    GL pool as separate OPPONENTS -- but that is a statement about who a dive
    faces, not about how many pages the species gets. Without the dedupe those
    lines mint two dives with the same slug.
    """
    dives = []
    seen_slugs = set()
    for name in read_pool(league):
        shadow = '(Shadow)' in name
        species = name.replace('(Shadow)', '').strip()
        key = (species, league, shadow)
        slug = SLUG_EXCEPTIONS.get(key) or dive_slug(species, league, shadow)
        if slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        d = dict(species=species, league=league, slug=slug,
                 html_base=HTML_BASE, opponents_file=_pool_path(league))
        if shadow:
            d['shadow'] = True
        ovr = dict(DIVE_OVERRIDES.get(slug, {}))
        thresholds = ovr.pop('thresholds', False)
        d['no_thresholds'] = not thresholds
        d.update(ovr)
        dives.append(d)
    for extra in EXTRA_DIVES:
        if extra['league'] != league:
            continue
        d = dict(species=extra['species'], league=league, slug=extra['slug'],
                 html_base=HTML_BASE, opponents_file=_pool_path(league))
        if extra.get('shadow'):
            d['shadow'] = True
        d['no_thresholds'] = True
        for f in ('extra_args', 'reference', 'policy', 'analysis_tier',
                  'sandbox_links'):
            if extra.get(f) is not None:
                d[f] = extra[f]
        dives.append(d)
    return dives


def derive_cup_dives(cup):
    """One dive per species of a cup's pool: mechanically its league's dive,
    with the cup's pool as opponents and `cup` set (run_website_dives then
    passes --cup, which makes the cup rankings the default-moveset source).
    Nothing is pinned, and DIVE_OVERRIDES does not apply."""
    from gopvpsim.data import cup_dive_league
    league = cup_dive_league(cup)
    dives, seen = [], set()
    for name in read_pool(league, CUP_POOLS[cup]):
        shadow = '(Shadow)' in name
        species = name.replace('(Shadow)', '').strip()
        slug = cup_dive_slug(species, cup, shadow)
        if slug in seen:
            continue
        seen.add(slug)
        d = dict(species=species, league=league, slug=slug, cup=cup,
                 html_base=HTML_BASE, opponents_file=CUP_POOLS[cup],
                 no_thresholds=True)
        if shadow:
            d['shadow'] = True
        dives.append(d)
    return dives


def all_dives():
    # Cup dives run FIRST (Michael 2026-12-10): they are few and small, and
    # a cup is the time-sensitive part of a bake.
    out = []
    for cup in CUP_POOLS:
        out += derive_cup_dives(cup)
    return out + derive_dives('great') + derive_dives('ultra')
