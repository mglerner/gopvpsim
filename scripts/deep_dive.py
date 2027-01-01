#!/usr/bin/env python
"""
IV deep dive: sim all 4096 IV spreads of a focal species against meta opponents.

The user can specify as much or as little of the focal mon's moveset as they want:
  - Full moveset (fast + 2 charged): use exactly that.
  - Fast move only: try all legal charged move pairs.
  - One charged move: try all legal fast moves × all partners for the other slot.
  - Nothing: try all legal moveset combinations.

Opponents can come from:
  - Top N of PvPoke rankings (default)
  - A PvPoke custom group (--group championshipseries)

Two-phase approach:
  Phase 1: Quick screen - sim rank-1 IVs in 1v1 shields against a few opponents
           to prune hopeless movesets down to the top N.
  Phase 2: Full 4096-IV sweep for surviving movesets across all opponents.

Usage:
    python scripts/deep_dive.py <species> [--fast FAST] [--charged MOVE1[,MOVE2]]
                                [--league great|ultra|master]
                                [--opponents N] [--top-movesets N]
                                [--shield-scenario S1,S2]
                                [--shadow]
                                [--group NAME]
                                [--thresholds FILE.json]
                                [--html output.html]

Examples:
    # Full auto: try all movesets, top 20 opponents
    python scripts/deep_dive.py Medicham

    # Tinkaton with upcoming Gigaton Hammer vs Championship Series meta
    python scripts/deep_dive.py Tinkaton --fast FAIRY_WIND \\
        --charged GIGATON_HAMMER,PLAY_ROUGH \\
        --group championshipseries --thresholds thresholds/tinkaton.json \\
        --html tinkaton_gh.html

    # Interactive HTML output
    python scripts/deep_dive.py Medicham --fast COUNTER --charged DYNAMIC_PUNCH,ICE_PUNCH \\
        --html med.html
"""
import argparse
import itertools
import json
import os
from pathlib import Path
import sys
import time
import tomllib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from gopvpsim.pokemon import (
    Pokemon, find_pokemon_entry, get_pokemon_entry, get_species, iv_rank,
    CPM,
    LEAGUE_CAPS, LEAGUE_MAX_LEVEL, MAX_CPM_LEVEL, bestbuddy_caps,
    pvpoke_default_ivs, mega_level,
)
from gopvpsim.moves import get_moves
from gopvpsim.attribution import PVPOKE_ATTRIBUTION_HTML, support_footer_html
from gopvpsim.theme import (
    GRUVBOX_CREDIT_HTML,
    DEFAULT_THEME,
    _THEME_ORDER,
    _TOKENS as _THEME_TOKENS,
    data_theme_attr,
    theme_css,
    theme_head_script,
    theme_picker_html,
)
from gopvpsim.data import (
    load_gamemaster, get_default_moveset,
    sprite_data_uri, load_group as fetch_group,
    cup_pretty_name, get_rankings_for, rankings_cache_path,
    DEFAULT_CUP_ENV,
)
from gopvpsim.moves import parse_types
from gopvpsim.battle import WIN_RATING
from gopvpsim.thresholds import (
    load_file as load_threshold_file, as_legacy_dict,
    stale_reason as stale_threshold_reason,
)
from gopvpsim.anchors import resolve_anchors, build_auto_anchors
from gopvpsim.display import apply_dive_title_override, pretty_species
from gopvpsim.efficiency import efficient_frontier
sys.path.insert(0, os.path.dirname(__file__))
import deep_dive_analysis as analysis
import deep_dive_rendering as rendering
import deep_dive_slayer as slayer
import pvpoke_links
from deep_dive_logging import init_logger, get_logger
# Extracted deep-dive modules (DRY review 2026-08-05 entry 12 split). Every
# name they took with them is re-exported below at the point it used to be
# defined, so `import deep_dive` keeps resolving all of them. sys.path is set
# up above at IMPORT time, not in main(), because a spawn-mode worker child
# imports deep_dive_lib.sweep directly (review section G, invariant 22).
# The imports ABOVE that the split left unused in this file were pruned
# 2026-09-25 after a reader scan (no `deep_dive.<name>`, `from deep_dive
# import <name>` or getattr use anywhere). The one unused import kept on
# purpose is get_rankings_for: tests/test_opp_meta_ranks.py reads it as
# deep_dive.get_rankings_for.
from deep_dive_lib import (categories, mirror_population, opponents, render,
                           robustness, sandbox_cells, score_pack, sweep,
                           tier_diff)

logger = get_logger()


# ---------------------------------------------------------------------------
# Form-change explainer notes
# ---------------------------------------------------------------------------
# Rendered near the top of a form-changing species' dive page so a reader
# understands the dive's STARTING form and how the form switches in battle.
# Keyed by focal speciesName. Kept qualitative on purpose (no per-form stat
# numbers) so nothing here can drift out of sync with the sim. Extend for
# Mimikyu / Morpeko when those dives want a note. This is code, not a
# thresholds/articles ship-mode narrative TOML.
def _form_change_callout(body_html: str) -> str:
    return (
        '<div style="background:var(--callout-bg);color:var(--callout-fg);'
        'padding:12px 16px;border-radius:0;margin:10px 0;'
        'border:1px solid var(--callout-auto)">'
        f'<b>Form change:</b> {body_html}</div>\n'
    )


_FORM_CHANGE_NOTES = {
    'Aegislash (Shield)': _form_change_callout(
        'This dive is the real Aegislash. It <b>starts in Shield</b> form '
        '(bulky, very low attack) using a zero-damage fast move that only '
        'builds energy, then swaps to <b>Blade</b> form (glassy, high attack) '
        'on its first charged move for the rest of the fight. If it uses a '
        'shield it reverts to Shield form. The sim models this natively from '
        'the gamemaster form-change data.'),
    'Aegislash (Blade)': _form_change_callout(
        'The real Aegislash always <em>starts</em> a battle in Shield form and '
        'only becomes Blade after its first charged move. This dive is a '
        'hypothetical that <b>starts in Blade</b> form (glassy, high attack) '
        'from turn one, to isolate Blade-form offense: a starting state you '
        'cannot reach in an actual battle. The form change is still live: if '
        'it shields, it reverts to Shield form. For the realistic build, see '
        'the Aegislash (Shield) dive.'),
    'Mimikyu': _form_change_callout(
        'Mimikyu starts in its <b>Disguise</b> form. The first unshielded '
        'charged move it takes is absorbed (reduced to 1 damage), busting the '
        'disguise; from then on Mimikyu is in <b>Busted</b> form with a '
        'permanent -1 defense for the rest of the battle. This dive simulates '
        'the Disguise-intact start, with the bust modeled natively from the '
        'gamemaster form-change data.'),
    'Mimikyu (Busted)': _form_change_callout(
        'The real Mimikyu always <em>starts</em> a battle in its Disguise '
        'form; only after the disguise is busted by the first unshielded '
        'charged hit does it enter <b>Busted</b> form with a permanent -1 '
        'defense. This dive is a hypothetical that <b>starts in Busted</b> '
        'form from turn one (the -1 defense applied immediately), to isolate '
        'the post-bust state -- a starting state you cannot reach in an '
        'actual battle. For the realistic Disguise-intact start, see the '
        'Mimikyu dive.'),
    'Minior (Core)': _form_change_callout(
        'This dive is the real Minior. You power up and CP-cap the '
        '<b>Core</b> form (the stored form, 218 attack / 131 defense), but it '
        '<b>enters every battle as Meteor</b> (116 attack / 194 defense: a '
        'bulky shell) at a higher battle level that keeps its CP under the '
        'cap, and <b>drops to Core one way</b> as soon as its HP falls below '
        '50% (a fast move can trigger it). HP is Core&#39;s throughout. The '
        'sim models this as PvPoke does, including PvPoke&#39;s Meteor-level '
        'rule (whole-level steps) and its AI: both sides hold charged energy '
        'while the shell is up. The exact in-game Meteor level is still being '
        'pinned down by the community; the rule used here differs from the '
        'measured readings by at most about two Meteor levels, a few percent '
        'of the shell&#39;s attack and defense (the Core phase is untouched). '
        'For a Minior that re-enters a battle already in Core form, see the '
        'Minior (Core only) dive.'),
    'Minior (Core only)': _form_change_callout(
        'The real Minior <em>enters</em> a battle as its bulky <b>Meteor</b> '
        'shell and drops to <b>Core</b> below 50% HP; once it has dropped, '
        'the shell does not come back for the rest of that battle, even '
        'after a switch. This dive is that <b>already-dropped Core</b>: the '
        'Minior that returns from the bench after flipping earlier, fighting '
        'as Core (218 attack / 131 defense) from turn one. The IV spreads are '
        'the same stored Core spreads as the realistic dive, so every build '
        'here is one you could actually bring. For the realistic enters-as-'
        'Meteor fight, see the Minior (Core) dive.'),
    'Cramorant': _form_change_callout(
        'After using <b>Dive</b> or <b>Surf</b>, Cramorant surfaces holding '
        'prey: <b>Gulping</b> form (Arrokuda) above 50% HP, <b>Gorging</b> '
        'form (Pikachu) at 50% or less; it cannot change prey while already '
        'holding one. While it holds prey, any <em>unshielded</em> charged '
        'attack against it triggers <b>Gulp Missile</b>: an automatic, '
        'unshieldable counterattack dealing flat damage equal to 1 + 15% of '
        'the attacker&#39;s maximum HP (unaffected by stats or typing), '
        'debuffing the attacker (-1 defense from Arrokuda, -2 attack from '
        'Pikachu), and returning Cramorant to base form. It fires even if '
        'the triggering attack knocks Cramorant out -- which can turn a '
        'loss into a simultaneous-KO tie. The sim models all of this '
        'natively from the gamemaster form-change data, mirroring PvPoke.'),
}


# ---------------------------------------------------------------------------
# PvPoke custom group loading (via cached fetch from GitHub)
# ---------------------------------------------------------------------------

# Known PvPoke custom groups (from pvpoke/src/data/groups/).
# This list is for --help display; any name can be tried at runtime.
KNOWN_GROUPS = [
    'battlefrontiermaster', 'bayou', 'bfretro', 'catch', 'championshipseries',
    'chrono', 'electric', 'equinox', 'fantasy', 'great', 'jungle',
    'laic2025remix', 'little', 'littlegeneral', 'maelstrom', 'master', 'mega',
    'megagreat', 'megaultra',
    'premiermaster', 'premierultra', 'remix', 'retro', 'spellcraft', 'spring',
    'ultra',
]


def _build_species_id_to_name():
    """Build a mapping from PvPoke speciesId -> speciesName."""
    gm = load_gamemaster()
    return {m['speciesId']: m['speciesName'] for m in gm['pokemon']}


def load_group(group_name):
    """
    Load a PvPoke custom group (fetched from GitHub, cached locally) and
    return list of (speciesName, fast_move_id, [charged_move_ids], is_shadow).
    """
    entries = fetch_group(group_name)

    id_to_name = _build_species_id_to_name()
    result = []
    skipped = []
    for entry in entries:
        sid = entry['speciesId']
        is_shadow = entry.get('shadowType') == 'shadow'
        if sid not in id_to_name:
            base_sid = sid.replace('_shadow', '')
            if base_sid + '_shadow' in id_to_name:
                sid = base_sid + '_shadow'
            elif base_sid in id_to_name and is_shadow:
                sid = base_sid
            else:
                skipped.append(entry['speciesId'])
                continue

        species_name = id_to_name[sid]
        fast_move = entry['fastMove']
        charged_moves = entry['chargedMoves']
        result.append((species_name, fast_move, charged_moves, is_shadow))

    if skipped:
        logger.warning(f"skipped {len(skipped)} group entries not in gamemaster: "
                       f"{', '.join(skipped[:5])}{'...' if len(skipped) > 5 else ''}")

    return result


# ---------------------------------------------------------------------------
# Threshold classification
# ---------------------------------------------------------------------------

discover_slayer_thresholds = slayer.discover_slayer_thresholds


iterative_slayer_discovery = slayer.iterative_slayer_discovery


build_slayer_archetypes = slayer.build_slayer_archetypes

IVCategory = rendering.IVCategory
parse_mode = rendering.parse_mode
parse_energy = rendering.parse_energy
parse_policy = rendering.parse_policy
compose_mode = rendering.compose_mode
mode_pretty_label = rendering.mode_pretty_label
# Py<->JS wire strings (DRY review 2026-08-05 entry 5): written once in
# deep_dive_rendering, baked into DATA below, read back by the page JS.
score_key = rendering.score_key
scenario_label = rendering.scenario_label
parse_moveset_label = rendering.parse_moveset_label
tier_slug = rendering.tier_slug


# Moved to deep_dive_lib/categories.py (DRY review 2026-08-05 entry 12
# split); re-exported here so existing importers keep working.
build_iv_categories = categories.build_iv_categories


def auto_discover_thresholds(results, n_tiers=2):
    """
    Discover threshold tiers automatically from simulation results.

    Analyzes the top-performing IVs to find stat values that distinguish
    them from the rest. For each stat, if the top group's 25th percentile
    is notably above the population median, that stat becomes a floor
    threshold. We use the 25th percentile (not minimum) to be robust to
    outliers.

    results: list of dicts from iv_sweep (sorted by avg_score desc)
    n_tiers: number of tiers to generate (default 2)
    """
    if not results or len(results) < 50:
        return {}

    n = len(results)

    # Tier 1: "Top 5%" - top 5% by avg score (renamed from "Premium" to
    # avoid clashing with the community use of "premium" in IV deep dives,
    # which means something more specific than a top-percentile bucket).
    # Tier 2: "Good" - top 20% by score
    tier_cuts = [max(5, n // 20), max(20, n // 5)][:n_tiers]
    tier_names = ['Top 5%', 'Good'][:n_tiers]

    # Population stats (medians)
    pop_atk = sorted(r['atk'] for r in results)
    pop_def = sorted(r['def_'] for r in results)
    pop_hp = sorted(r['hp'] for r in results)
    pop_atk_med = pop_atk[n // 2]
    pop_def_med = pop_def[n // 2]
    pop_hp_med = pop_hp[n // 2]

    thresholds = {}
    for cut, name in zip(tier_cuts, tier_names):
        top = results[:cut]

        # 25th percentile of top group (robust floor)
        top_atk = sorted(r['atk'] for r in top)
        top_def = sorted(r['def_'] for r in top)
        top_hp = sorted(r['hp'] for r in top)
        p25 = max(0, len(top) // 4)
        top_atk_p25 = top_atk[p25]
        top_def_p25 = top_def[p25]
        top_hp_p25 = top_hp[p25]

        thresh = {'attack': 0, 'defense': 0, 'stamina': 0}

        # A stat is a meaningful threshold if the top group's p25 is above
        # the population median by more than 1%
        if top_atk_p25 > pop_atk_med * 1.01:
            thresh['attack'] = round(top_atk_p25, 2)
        if top_def_p25 > pop_def_med * 1.01:
            thresh['defense'] = round(top_def_p25, 2)
        if top_hp_p25 > pop_hp_med + 1:
            thresh['stamina'] = int(top_hp_p25)

        if any(v > 0 for v in thresh.values()):
            thresholds[name] = thresh

    return thresholds


def meets_threshold(thresh, atk, dfn, hp):
    """THE tier meets-rule (D14, DRY review 2026-08-05 entry 12).

    A threshold is met when every NON-ZERO stat requirement is satisfied as
    a ``>=`` comparison; a zero requirement is "unset" and always passes:
      - attack  >= thresh['attack']  (if > 0)
      - defense >= thresh['defense'] (if > 0)
      - stamina >= thresh['stamina'] (if > 0)

    Callers MUST pass the UNROUNDED effective stats. Classifying on the 2dp
    display-rounded arrays colors spreads the page's own paste-box scanner
    then rejects (Annihilape 0/9/14, def 102.9982 rounded up to the 103.0
    threshold; DRY review 2026-08-05 entry 1).

    ``classify_iv`` and ``classify_tier_indices`` are thin wrappers over
    this -- they differ only in what they return (first NAME vs ALL
    positional indices), never in the rule.
    """
    if thresh['attack'] > 0 and atk < thresh['attack']:
        return False
    if thresh['defense'] > 0 and dfn < thresh['defense']:
        return False
    if thresh['stamina'] > 0 and hp < thresh['stamina']:
        return False
    return True


def classify_iv(result, thresholds):
    """
    Return the name of the most restrictive threshold this IV spread meets,
    or None if it doesn't meet any. Thresholds are checked in order (most
    restrictive first); membership is ``meets_threshold``.
    """
    for name, thresh in thresholds.items():
        if meets_threshold(thresh, result['atk'], result['def_'],
                           result['hp']):
            return name
    return None


def classify_tier_indices(atk, dfn, hp, thresholds):
    """Return positional indices of ALL thresholds this spread meets, in order.

    Same ``meets_threshold`` rule as classify_iv, returning indices for the
    DATA build's iv_all_tiers / iv_tiers arrays.
    """
    return [ti for ti, thresh in enumerate(thresholds.values())
            if meets_threshold(thresh, atk, dfn, hp)]


def sp_rank_array(meta):
    """Return 1-based stat-product ranks for a canonical_meta list.

    ``meta`` entries are the canonical tuples
    ``(atk_iv, def_iv, sta_iv, level, cp, atk, def_, hp)``; the returned
    list is parallel to ``meta`` and becomes ``DATA.spRanks``.

    The sort key MUST match ``gopvpsim.pokemon.iv_rank``
    (src/gopvpsim/pokemon.py:415-421): the UNROUNDED stat product
    descending, ties broken by IV sum descending. That is PvPoke's
    convention, and it is the same convention the page's off-grid
    ``DATA.collection.rankLookup`` carries (built from ``iv_rank`` via
    ``user_collection.compute_rank_lookup``) -- so the on-grid and
    off-grid SP-rank paths in deep_dive_engine.js agree cell for cell.
    (One gap remains, deliberately: on a ``--species-iv-floor`` dive the
    grid is a SUBSET, so these ranks are dense 1..n over the pruned rows
    while ``rankLookup`` stays a global 1..4096 rank. Same convention,
    different scale -- see the comment at deep_dive_engine.js:1270.)

    The ``iv_sp``/``ivSp`` arrays are rounded to 0.1 for DISPLAY only and
    must never be used as the ranking key: rounding creates ties that
    aren't real and then breaks them by enumeration order (lowest a/d/s),
    which is neither PvPoke's answer nor ours (33-81% of rows differed on
    the species we measured, and the rank-1 marker landed on x/15/14
    instead of x/15/15).
    """
    order = sorted(range(len(meta)),
                   key=lambda i: (meta[i][5] * meta[i][6] * meta[i][7],
                                  meta[i][0] + meta[i][1] + meta[i][2]),
                   reverse=True)
    ranks = [0] * len(meta)
    for rank, idx in enumerate(order):
        ranks[idx] = rank + 1
    return ranks


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_legal_moves(species_name):
    """Return (fast_move_ids, charged_move_ids) that a species can learn.

    ``extraChargedMoves`` is part of the legal charged pool, not a curiosity:
    it is where a mega's mega-EXCLUSIVE attack lives (the 13 ``*_PLUS`` ids),
    and where Cramorant's Gulp Missiles live. Reading only ``chargedMoves``
    made ``--charged OUTRAGE_PLUS,X`` merely warn "not in the move pool" and
    then run a full dive anyway.
    """
    entry = get_pokemon_entry(species_name)
    _, charged_db = get_moves()
    charged = (list(entry['chargedMoves'])
               + list(entry.get('extraChargedMoves') or []))
    # Drop moves flagged ``unlisted`` in the gamemaster. These are granted by
    # the battle itself, never chosen at the moveset screen, so enumerating
    # them as selectable produces movesets no player can bring. The whole set
    # is Cramorant's two Gulp Missiles and Ditto's TRANSFORM; every mega
    # ``*_PLUS`` move is listed and therefore survives this filter.
    #
    # They also all have energy 0, which divided by zero in the DP cache's
    # dpe computation and crashed the Cramorant GL dive outright.
    # Excluding them here does NOT remove Gulp Missile from the fight: the
    # form-change machinery grants it off ``formChange.moveId`` when Dive or
    # Surf triggers the form swap.
    return (entry['fastMoves'],
            [m for m in charged if not charged_db.get(m, {}).get('unlisted')])


def enumerate_movesets(species_name, user_fast=None, user_charged=None,
                       cd_prep_fast=None, cd_prep_charged=None,
                       no_single_charged=False):
    """
    Enumerate moveset combinations based on what the user specified.

    user_fast:    a single fast move ID, or None
    user_charged: list of 1 or 2 charged move IDs, or None
    cd_prep_fast: list of fast move IDs to inject into legal_fast
                  (validated against gamemaster; used when a species'
                  threshold TOML has a [Species.cd_prep] table so pre-CD
                  dives include the incoming move even when PvPoke's
                  gamemaster hasn't added it to the species pool yet).
    cd_prep_charged: parallel list for charged moves.

    Returns list of (fast_id, [charged_id1, charged_id2]) tuples.
    Single charged move movesets are included too (some mons only need one)
    unless no_single_charged is set (``--no-single-charged``: a dive whose
    one-charged-move pages are not wanted, e.g. Minior UL 2026-10-25).

    User-specified moves are validated against the gamemaster move database
    (not the species' legal list), allowing unreleased CD moves etc.
    """
    legal_fast, legal_charged = get_legal_moves(species_name)
    fast_moves_db, charged_moves_db = get_moves()

    # Extend legal lists with cd_prep moves (deduplicated, gamemaster-
    # validated). Logged loudly so the HTML output's CLI-comment / log
    # file make it obvious which moves came from the TOML vs the
    # species' native legal list.
    if cd_prep_fast:
        for mv in cd_prep_fast:
            if mv not in fast_moves_db:
                sys.exit(f"cd_prep fast move {mv!r} not in gamemaster")
            if mv not in legal_fast:
                legal_fast = list(legal_fast) + [mv]
                logger.info(
                    f"  cd_prep: injected fast move {mv} (not in "
                    f"{species_name}'s current legal pool)")
    if cd_prep_charged:
        for mv in cd_prep_charged:
            if mv not in charged_moves_db:
                sys.exit(f"cd_prep charged move {mv!r} not in gamemaster")
            if mv not in legal_charged:
                legal_charged = list(legal_charged) + [mv]
                logger.info(
                    f"  cd_prep: injected charged move {mv} (not in "
                    f"{species_name}'s current legal pool)")

    # Determine fast move candidates
    if user_fast:
        if user_fast not in fast_moves_db:
            sys.exit(f"Unknown fast move {user_fast!r} (not in gamemaster)")
        if user_fast not in legal_fast:
            logger.warning(f"{user_fast} is not in {species_name}'s current move pool "
                           f"(CD/legacy move?)")
        fast_candidates = [user_fast]
    else:
        fast_candidates = list(legal_fast)

    # Determine charged move candidates
    if user_charged and len(user_charged) in (2, 3):
        # Full charged moveset specified - validate against gamemaster, not species.
        # THREE is legal only for a mega: PvPoke's hasThirdChargedMove() is
        # `hasTag("mega")` (Pokemon.js:2593, flipped in 574aeb0da), and the
        # third slot is filled from extraChargedMovePool. Before 2026-09-02 a
        # 3-element --charged fell through to the all-pairs `else` below and
        # silently ran hours of unrequested enumeration.
        if len(user_charged) == 3 and mega_level(species_name) is None:
            sys.exit(f"{species_name} cannot hold three charged moves: only "
                     f"mega-tagged species have a third slot "
                     f"(PvPoke hasThirdChargedMove()). Got {user_charged!r}.")
        for cm in user_charged:
            if cm not in charged_moves_db:
                sys.exit(f"Unknown charged move {cm!r} (not in gamemaster)")
            if cm not in legal_charged:
                logger.warning(f"{cm} is not in {species_name}'s current move pool "
                               f"(CD/legacy move?)")
        charged_pairs = [tuple(sorted(user_charged))]
    elif user_charged and len(user_charged) > 3:
        sys.exit(f"--charged takes at most 3 moves (3 only for a mega); got "
                 f"{len(user_charged)}: {user_charged!r}")
    elif user_charged and len(user_charged) == 1:
        # One charged move specified - pair it with all legal partners
        fixed = user_charged[0]
        if fixed not in charged_moves_db:
            sys.exit(f"Unknown charged move {fixed!r} (not in gamemaster)")
        if fixed not in legal_charged:
            logger.warning(f"{fixed} is not in {species_name}'s current move pool "
                           f"(CD/legacy move?)")
        # Include the fixed move in the partner pool
        all_charged = list(set(legal_charged) | {fixed})
        charged_pairs = []
        for other in sorted(all_charged):
            if other == fixed:
                continue  # skip duplicate (e.g. GH paired with itself)
            pair = tuple(sorted([fixed, other]))
            if pair not in charged_pairs:
                charged_pairs.append(pair)
    else:
        # No charged moves specified - all pairs from legal list
        charged_pairs = list(itertools.combinations(sorted(legal_charged), 2))
        if not no_single_charged:
            for cm in sorted(legal_charged):
                charged_pairs.append((cm,))

    movesets = []
    seen = set()
    for fast in fast_candidates:
        for pair in charged_pairs:
            key = (fast, pair)
            if key not in seen:
                seen.add(key)
                movesets.append((fast, list(pair)))
    return movesets


# Moved to deep_dive_lib/sweep.py (DRY review 2026-08-05 entry 12
# split); re-exported here so existing importers keep working.
make_battle_pokemon = sweep.make_battle_pokemon


def _read_best_buddy_toml(species, shadow):
    """Read ``[<Species>.best_buddy]`` from the species threshold TOML.

    Returns ``{'compute': bool, 'default_display': int}`` with only the keys
    present in the file (empty dict if no file / table). Independent of the
    threshold registry -- a raw tomllib read mirroring the cd_prep / article
    pattern, so the best-buddy intent persists per species across re-dives.
    """
    slug = species.lower().replace(' ', '_').replace('(', '').replace(')', '')
    if shadow:
        slug += '_shadow'
    path = Path(__file__).resolve().parent.parent / 'thresholds' / f'{slug}.toml'
    if not path.exists():
        return {}
    key = species + (' (Shadow)' if shadow else '')
    try:
        with open(path, 'rb') as f:
            raw = tomllib.load(f)
        bb = raw.get(key, {}).get('best_buddy', {})
        out = {}
        if 'compute' in bb:
            out['compute'] = bool(bb['compute'])
        if 'default_display' in bb:
            out['default_display'] = int(bb['default_display'])
        return out
    except Exception:  # noqa: BLE001
        return {}


# Ship default for the dive-card opponent-IV robustness cohort (top-N
# stat-product IVs per opponent). Single source for the argparse default and
# the render_dive_html .get fallbacks (an old replay blob lacks the key).
DEFAULT_CARD_ROBUST_K = 512

# Moved to deep_dive_lib/robustness.py (Worlds 2026 robustness split,
# session 2); re-exported here so existing importers keep working. The
# cache alias is the SAME dict object (tests clear it through this name).
_FORM_CHANGE_SPECIES_CACHE = robustness._FORM_CHANGE_SPECIES_CACHE
_species_has_form_change = robustness._species_has_form_change
opp_iv_robustness = robustness.opp_iv_robustness
_opp_robustness_groups = robustness._opp_robustness_groups


def _compute_card_robustness(species, focal_fast, focal_charged, focal_shadow,
                             focal_ivs, league, opponent_names,
                             shield_scenarios, opp_movesets=None,
                             k=DEFAULT_CARD_ROBUST_K, mechanics='new',
                             focal_max_level=None, policy_tier='pvpoke'):
    """Aggregate opp_iv_robustness for ONE focal IV across the curated pool.

    When ``opp_movesets`` (parallel to ``opponent_names``, each a
    ``(fast_id, [charged_ids])`` tuple) is supplied, reuse the dive's
    ALREADY-resolved opponent loadouts -- base species via
    parse_opponent_spec + that resolved moveset -- so EVERY opponent the dive
    simmed is covered, including the self-mirror and annotated alt-move
    variants (the card's single-IV and robustness numbers then share a
    denominator). Without it, falls back to get_default_moveset(base), which
    skips unresolvable names (legacy callers / old replay blobs). Returns
    {'frac','pool','k','scenarios'} or None if nothing resolved.

    ``policy_tier`` is the policy on both seats ('pvpoke' or 'pogodives',
    sweep.tier_policies): the dive passes its analysis tier, so the card's
    robustness % is on the same play as its single-IV win %.
    """
    from gopvpsim.data import get_default_moveset
    wins = total = 0.0
    n_ok = 0
    _movesets = (opp_movesets if opp_movesets is not None
                 else [None] * len(opponent_names))
    for name, ms in zip(opponent_names, _movesets):
        try:
            if ms is not None:
                base, _variant, oshadow = parse_opponent_spec(name)
                of, oc = ms
            else:
                base, oshadow = name, False
                if base.endswith(' (Shadow)'):
                    base, oshadow = base[:-len(' (Shadow)')], True
                of, oc = get_default_moveset(base, league=league, shadow=oshadow)
            r = opp_iv_robustness(species, focal_fast, focal_charged,
                                  focal_shadow, focal_ivs, base, of, oc,
                                  oshadow, league, shield_scenarios, k=k,
                                  mechanics=mechanics,
                                  focal_max_level=focal_max_level,
                                  policy_tier=policy_tier)
        except Exception as e:  # noqa: BLE001
            logger.debug(f"  card robustness: skipping {name} ({e})")
            r = None
        if not r:
            continue
        w, t = r
        wins += w
        total += t
        n_ok += 1
    if not n_ok or total == 0:
        return None
    return {'frac': wins / total, 'pool': n_ok, 'k': k,
            'scenarios': len(shield_scenarios)}


# Moved to deep_dive_lib/opponents.py (DRY review 2026-08-05 entry 12
# split); re-exported here so existing importers keep working.
get_top_opponents = opponents.get_top_opponents
resolve_opp_ivs = opponents.resolve_opp_ivs
_OPPONENT_VARIANT_REGISTRY = opponents._OPPONENT_VARIANT_REGISTRY
register_opponent_variant = opponents.register_opponent_variant
parse_opponent_spec = opponents.parse_opponent_spec
build_opp_meta_ranks = opponents.build_opp_meta_ranks
rankings_snapshot_date = opponents.rankings_snapshot_date
_parse_opponent_pool_line = opponents._parse_opponent_pool_line
_apply_active_variants = opponents._apply_active_variants
variant_ivs = opponents.variant_ivs
expand_opponents_with_variants = opponents.expand_opponents_with_variants


# Moved to deep_dive_lib/sweep.py (DRY review 2026-08-05 entry 12
# split); re-exported here so existing importers keep working.
moveset_label = sweep.moveset_label
moveset_label_raw = sweep.moveset_label_raw
screen_movesets = sweep.screen_movesets


# Moved to deep_dive_lib/sweep.py (DRY review 2026-08-05 entry 12
# split); re-exported here so existing importers keep working.
compute_iv_metadata = sweep.compute_iv_metadata

slayer.compute_iv_metadata = compute_iv_metadata


# Moved to deep_dive_lib/render.py (DRY review 2026-08-05 entry 12
# split); re-exported here so existing importers keep working.
base_form_focal = render.base_form_focal


# Moved to deep_dive_lib/sweep.py (DRY review 2026-08-05 entry 12
# split); re-exported here so existing importers keep working.
# SweepConfig (D9) is the run-wide knob block main() passes to iv_sweep.
_sweep_worker_init = sweep._sweep_worker_init
_sweep_worker = sweep._sweep_worker
SweepConfig = sweep.SweepConfig
iv_sweep = sweep.iv_sweep


# ---------------------------------------------------------------------------
# HTML output with threshold highlighting
# ---------------------------------------------------------------------------

# Colors for threshold tiers - the ordered --tier-1..--tier-8 palette, indexed
# mod 8 (most restrictive first). These flow as theme-aware 'var(--tier-N)'
# STRINGS everywhere (CSS badge renders them as tier-color TEXT on
# var(--surface-2)); the Plotly-marker injection boundary also resolves them to
# DEFAULT_THEME hex via _TIER_VAR_TO_HEX, which since the theme shim landed is
# the FALLBACK rather than the live value: deep_dive_engine.js re-resolves each
# 'var(--tier-N)' against the ACTIVE theme with getComputedStyle at chart-build
# time (see __THEME_FALLBACK_JS__ below). "Other" (no threshold) uses the
# Viridis colorscale.
THRESHOLD_COLORS = [f'var(--tier-{i})' for i in range(1, 9)]

# var->hex resolver for the single Plotly-marker injection boundary. Built from
# the SAME theme.py _TOKENS values at the DEFAULT_THEME column so badge == marker.
_DEFAULT_THEME_IDX = _THEME_ORDER.index(DEFAULT_THEME)
_TIER_VAR_TO_HEX = {
    f'var(--tier-{i})': _THEME_TOKENS[f'--tier-{i}'][_DEFAULT_THEME_IDX]
    for i in range(1, 9)
}
# Mirror tier shares the same var->hex resolution path (deep_dive_analysis
# emits 'var(--tier-mirror)'); resolve it here so no raw var string leaks into
# the Plotly-marker injection (__TIER_COLORS_JS__).
_TIER_VAR_TO_HEX['var(--tier-mirror)'] = (
    _THEME_TOKENS['--tier-mirror'][_DEFAULT_THEME_IDX])

# Non-tier theme tokens the Plotly chrome shim reads (deep_dive_engine.js
# themeColor()). The LIVE value comes from getComputedStyle on the active
# [data-theme] block; this map is the DEFAULT_THEME fallback injected as
# __THEME_FALLBACK_JS__, so a canvas can never fall back to a literal that is
# not a theme.py value (palette_governance.md section 1: _TOKENS is the only
# sanctioned home for palette hex).
#
# Keep this list in sync with the themeColor('--x') call sites in the JS --
# tests/test_plotly_theme_shim.py asserts the two agree in both directions.
_PLOT_THEME_TOKENS = (
    '--surface',       # legend panel fill
    '--surface-2',     # plotting-area fill, hover panel, marker separation ring
    '--border-2',      # grid / zero line / legend border
    '--text',          # global chart font, high-contrast neutral marks
    '--text-muted',    # recessive neutral marks, reference lines, hover border
    '--notable',       # slayer-overlay gold (theme.py names this exact role)
    '--cat-anchors',   # anchor-overlay ring (the anchors category hue)
)
_THEME_FALLBACK_HEX = {
    tok: _THEME_TOKENS[tok][_DEFAULT_THEME_IDX] for tok in _PLOT_THEME_TOKENS
}


# The strategy page (scripts/render_strat_page.py --site), linked from the
# strategy note of a page that bakes both strategies.
STRAT_PAGE_SLUG = 'pogodives-strat'
PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"
PLOTLY_FILENAME = "plotly-2.35.2.min.js"
PLOTLY_DOWNLOAD_TIMEOUT = 60        # seconds per attempt
PLOTLY_DOWNLOAD_BACKOFF = (1, 5, 15)  # retry sleep schedule (3 attempts total)
PLOTLY_CACHE_DIR = Path.home() / '.cache' / 'gopvpsim'


def _download_plotly_with_retry():
    """Fetch plotly.min.js bytes with timeout + retry-with-backoff.

    Returns:
        bytes on success; ``None`` on persistent failure (callers
        should fall back to the CDN ``<script src>`` reference).

    Bounded-time semantics: each attempt has a 60s socket timeout, so
    a slow CDN can't block the dive indefinitely. The three attempts
    are spaced 1s / 5s / 15s apart, total worst-case ~3 minutes before
    giving up — enough to ride out brief network hiccups (DNS flake,
    transient TCP reset, CDN edge-node issue) without committing to
    an indefinite wait.

    Surfaced 2026-06-03 / 2026-06-04 overnight chain: an internet
    outage during the Jumpluff GL render killed the dive with
    ``socket.gaierror`` ("nodename nor servname provided"). Original
    code had no timeout, no retry, no fallback — single transient
    network event lost the entire dive run.
    """
    import urllib.request
    import urllib.error
    import ssl
    import socket
    import time
    import certifi
    ctx = ssl.create_default_context(cafile=certifi.where())
    last_err = None
    for attempt, backoff in enumerate(PLOTLY_DOWNLOAD_BACKOFF, start=1):
        try:
            with urllib.request.urlopen(
                    PLOTLY_CDN, context=ctx,
                    timeout=PLOTLY_DOWNLOAD_TIMEOUT) as r:
                return r.read()
        except (urllib.error.URLError, socket.timeout, ConnectionError) as e:
            last_err = e
            if attempt < len(PLOTLY_DOWNLOAD_BACKOFF):
                logger.warning(
                    f"  Plotly.js download attempt {attempt} failed: {e}; "
                    f"retrying in {backoff}s")
                time.sleep(backoff)
            else:
                logger.warning(
                    f"  Plotly.js download attempt {attempt} failed: {e}; "
                    f"giving up after {len(PLOTLY_DOWNLOAD_BACKOFF)} attempts")
    logger.warning(
        f"  Plotly.js fetch failed persistently ({last_err}); the dive HTML "
        f"will fall back to the CDN <script src> reference (online-only). "
        f"Re-render later from the cached scores if you need standalone.")
    return None


def _plotly_bytes_cached():
    """Return plotly.min.js bytes, preferring the local version-keyed cache.

    ``PLOTLY_CDN`` pins an exact version, so the cache file (keyed by
    ``PLOTLY_FILENAME`` under ``PLOTLY_CACHE_DIR``) can never go stale:
    bumping the pinned version changes the filename, which misses the
    cache and forces a fresh download. Returns ``None`` when the cache
    is cold and the download fails persistently (callers fall back to
    the CDN ``<script src>`` reference).
    """
    cache_path = Path(PLOTLY_CACHE_DIR) / PLOTLY_FILENAME
    if cache_path.exists():
        return cache_path.read_bytes()
    logger.info(f"  Plotly.js cache cold; downloading to {cache_path}")
    data = _download_plotly_with_retry()
    if data is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix('.tmp')
        tmp.write_bytes(data)
        tmp.replace(cache_path)  # atomic: a killed run can't leave a torn cache
    return data


def _plotly_script_tag(standalone, shared_plotly_dir=None, html_path=None):
    """Return the <script> tag for Plotly.js.

    Three modes, picked in order:
      shared_plotly_dir set: write plotly.min.js there once (idempotent)
        and emit a relative <script src=...> referencing it. Saves
        ~4.35 MB per dive file vs --standalone; keeps offline operation
        as long as the shared dir travels with the dives. Overrides
        `standalone`.
      standalone=True: download and inline plotly.min.js (~4.35 MB
        inline blob; file works in isolation).
      otherwise: emit a CDN <script src=...> reference.

    Robustness: both embedding paths source bytes from
    ``_plotly_bytes_cached`` — a local version-keyed cache backed by
    ``_download_plotly_with_retry`` (60s timeout/attempt, 1s/5s/15s
    backoff). On a cold cache with persistent download failure it
    returns None — callers then fall back to the plain CDN
    ``<script src>`` reference so the dive still ships (just
    online-only instead of offline-portable).
    """
    if shared_plotly_dir is not None:
        shared = Path(shared_plotly_dir)
        shared.mkdir(parents=True, exist_ok=True)
        plotly_path = shared / PLOTLY_FILENAME
        if not plotly_path.exists():
            logger.info(f"  Writing Plotly.js to shared dir: {plotly_path}")
            plotly_bytes = _plotly_bytes_cached()
            if plotly_bytes is None:
                return f'<script src="{PLOTLY_CDN}"></script>'
            plotly_path.write_bytes(plotly_bytes)
        if html_path:
            rel = os.path.relpath(
                str(plotly_path),
                os.path.dirname(os.path.abspath(html_path)),
            )
        else:
            rel = str(plotly_path)
        return f'<script src="{rel}"></script>'
    if not standalone:
        return f'<script src="{PLOTLY_CDN}"></script>'
    plotly_bytes = _plotly_bytes_cached()
    if plotly_bytes is None:
        return f'<script src="{PLOTLY_CDN}"></script>'
    return f'<script>{plotly_bytes.decode()}</script>'


_threshold_desc = rendering.threshold_desc


# Moved to deep_dive_lib/render.py (DRY review 2026-08-05 entry 12
# split); re-exported here so existing importers keep working.
resolve_reference_moveset = render.resolve_reference_moveset


# ---------------------------------------------------------------------------
# Deep dive analysis (banding, clusters, flips, volatility)
# ---------------------------------------------------------------------------

# Aliases for extracted analysis functions (deep_dive_analysis.py)
_pretty_moveset = analysis.pretty_moveset
_aggregate_flips_by_anchor = analysis.aggregate_flips_by_anchor
_auto_derive_tiers = analysis.auto_derive_tiers



# Moved to deep_dive_lib/render.py (DRY review 2026-08-05 entry 12
# split); re-exported here so existing importers keep working.
_rename_plotly_tiers = render._rename_plotly_tiers
_promote_flavors_to_paste_tiers = render._promote_flavors_to_paste_tiers
_recompute_tier_assignments = render._recompute_tier_assignments
_generate_narrative_for_moveset = render._generate_narrative_for_moveset
generate_analysis_sections = render.generate_analysis_sections


# ---------------------------------------------------------------------------
# Interactive HTML output
# ---------------------------------------------------------------------------

def _moveset_slug(label: str) -> str:
    """Slugify a moveset label for use in a filename.

    "COUNTER / CLOSE_COMBAT, PAYBACK" → "counter_close_combat_payback"
    """
    import re
    slug = label.lower()
    slug = re.sub(r'[^a-z0-9]+', '_', slug)
    return slug.strip('_')


def _filter_moveset_data_for_split(moveset_data, current_idx, reference_idx):
    """Return (filtered_moveset_data, new_reference_idx) for a split-mode file.

    Each split file embeds only the moveset being displayed. The "vs Ref"
    hover diff is intentionally dropped in split mode - the ref moveset's
    scores would need all opp-iv/bait modes embedded to cover mode
    switches, roughly doubling each non-reference file's size (~24 MB →
    ~47 MB for a GL 61-opponent dive). Since these files are for "pick
    a mon to build", and cross-moveset comparisons belong in the
    write-up prose rather than an inline hover diff, skipping the embed
    keeps disk usage roughly flat with the pre-split single file.

    Always returns (``[current_md]``, -1). The helper exists so the
    caller site stays readable and so any future policy change (e.g.
    re-enabling a lightweight single-mode ref embed) has one place to
    live.
    """
    return [moveset_data[current_idx]], -1


def _build_split_file_list(moveset_data, reference_idx, base_html_path):
    """Plan per-moveset output files for --split-movesets.

    Returns a list of dicts, one per moveset, in the order of ``moveset_data``:
        {'url': '...', 'label': '...', 'pretty_label': '...',
         'path': '...',                    # absolute filesystem path
         'moveset_idx': int,                # index into original moveset_data
         'is_reference': bool}

    Naming: moveset 0 (the top-scoring moveset from the Phase 2 ranking)
    always becomes ``{stem}.html``; all others become
    ``{stem}_m{moveset_idx}_{slug}.html``. URLs are relative filenames so
    the dropdown navigates correctly regardless of where the files are
    opened from.

    Landing is decoupled from ``reference_idx`` on purpose: for CD-prep
    dives the reference is typically the *pre-CD* moveset (the
    comparison baseline for "vs Ref" hovers), which is exactly what we
    *don't* want as the landing page - the reader is here to see the
    CD move. moveset 0 is the top-scoring moveset by the same Phase 2
    ordering ``--top-movesets`` uses, which for CD dives is the
    CD-move variant and for non-CD dives is the meta-standard moveset
    (typically equal to reference). The ``is_reference`` flag stays on
    whichever moveset matches ``reference_idx`` so the dropdown can
    tag it, and the "vs Ref" comparison in non-landing files still
    resolves correctly.
    """
    import os as _os
    directory = _os.path.dirname(base_html_path) or '.'
    stem, ext = _os.path.splitext(_os.path.basename(base_html_path))
    landing_idx = 0
    files = []
    for mi, md in enumerate(moveset_data):
        pretty = _pretty_moveset(md['label'])
        ref_tag = ' (reference)' if mi == reference_idx else ''
        if mi == landing_idx:
            fname = f'{stem}{ext}'
        else:
            fname = f'{stem}_m{mi}_{_moveset_slug(md["label"])}{ext}'
        files.append({
            'url': fname,                            # relative - same dir
            'path': _os.path.join(directory, fname),
            'label': md['label'],
            'pretty_label': f'{pretty}{ref_tag}',
            'moveset_idx': mi,
            'is_reference': (mi == reference_idx),
        })
    return files


def _remove_stale_split_siblings(base_html_path, written_paths):
    """Delete ``{stem}_m*{ext}`` siblings left over from a previous dive.

    A re-dive whose moveset enumeration changed (rankings churn, a
    different ``--top-movesets``) writes differently-named split files,
    so the old ones survive as orphans carrying outdated data. Downstream
    consumers read every sibling in the directory — generate_article.py's
    freshness gate refuses to run on mixed vintages (this killed the
    2026-06-11 overnight chain) and publish would ship the stale pages.
    """
    import glob as _glob
    import os as _os
    directory = _os.path.dirname(base_html_path) or '.'
    stem, ext = _os.path.splitext(_os.path.basename(base_html_path))
    keep = {_os.path.abspath(p) for p in written_paths}
    pattern = _os.path.join(directory, _glob.escape(stem) + f'_m[0-9]*{ext}')
    for p in sorted(_glob.glob(pattern)):
        if _os.path.abspath(p) not in keep:
            _os.remove(p)
            logger.info(f"  Removed stale split sibling: "
                        f"{_os.path.basename(p)}")


def rankings_fingerprint(league):
    """Reproducibility fingerprint for a league's PvPoke rankings cache.

    Two dives with identical CLI args can produce different results when the
    underlying rankings cache drifts (see docs/TODO_backlog.md "Reproducibility"). This
    returns a dict capturing the drift-sensitive identity of the cache file:
    its path, mtime, a sha256 content hash, the rankings count, and the top-5
    species. Returns ``None`` if the cache file is missing/unreadable.

    Pure read-only (no logging, no mutation) so the same fingerprint can feed
    both the HTML footer and the run-start log.
    """
    import datetime
    import hashlib
    from gopvpsim import data as _gpdata
    cache_path = rankings_cache_path(league)
    if not cache_path.exists():
        return None
    raw = cache_path.read_bytes()
    content_hash = hashlib.sha256(raw).hexdigest()
    mtime = datetime.datetime.fromtimestamp(cache_path.stat().st_mtime)
    rk = _gpdata.load_rankings(league)
    top5 = [r.get('speciesName', r.get('speciesId', '?')) for r in rk[:5]]
    return {
        'cache_path': cache_path,
        'mtime': mtime,
        'mtime_str': mtime.strftime('%Y-%m-%d %H:%M:%S'),
        'content_hash': content_hash,
        'count': len(rk),
        'top5': top5,
    }


def log_run_start_fingerprint(league):
    """Emit the run-start rankings-cache reproducibility log line.

    Wraps :func:`rankings_fingerprint` with the ``logger.info`` emission so a
    dive's log alone pins which rankings vintage it ran against (the HTML
    footer carries the same fingerprint for the rendered page). Returns the
    fingerprint dict (or ``None`` when the cache is missing).
    """
    fp = rankings_fingerprint(league)
    if fp is not None:
        logger.info(
            f"  rankings cache: {fp['cache_path'].name} "
            f"mtime={fp['mtime_str']} sha256={fp['content_hash'][:12]} "
            f"first5={', '.join(fp['top5'])}")
    return fp


# Moved to deep_dive_lib/score_pack.py (DRY review 2026-08-05 entry 12,
# js-py-score-pack), which also owns the JS decoder this is the inverse of --
# encoder and decoder now change together, and the ML IV-guide chain packs
# with the same function. Re-exported here for the existing importers.
_pack_u16 = score_pack.pack_u16

# Most pack threads a page render starts. A page rendered on a pool worker
# (_speculative_page_job) sets this to 1: its cores are shared with the
# sweep chunks running beside it.
_PACK_THREADS = 8

# PLAN2 P4, owner decision O2 (open; the plan recommends yes): on a page
# that bakes both policy tiers, each PvPoke-tier grid ships as a sparse
# delta over its dense strat twin (score_pack.pack_sparse_u16) when that is
# smaller than the dense string. False ships every grid dense. A single-tier
# page has no twins, so it is byte-identical either way.
SPARSE_PVPOKE_TIER = True


def _sparse_pvpoke_tier(packed, arrays):
    """Replace, in ``packed`` (key -> dense packed string, from ``arrays``),
    every PvPoke-tier grid that has a strat twin by its sparse entry over
    that twin, where the entry is shorter. Returns True when any entry went
    sparse. Twins stay dense, so every sparse base is dense."""
    deltas = {}           # an aliased @51 pair is encoded once
    sparse = False
    for pk, sk in tier_diff.tier_pairs(arrays):
        ids = (id(arrays[pk]), id(arrays[sk]))
        if ids not in deltas:
            deltas[ids] = score_pack.pack_sparse_u16(arrays[pk], arrays[sk], sk)
        entry = {**deltas[ids], 'base': sk}
        if len(json.dumps(entry)) < len(json.dumps(packed[pk])):
            packed[pk] = entry
            sparse = True
    return sparse


def _pack_grids_async(*grid_dicts):
    """Start ``_pack_u16`` of every distinct grid object in ``grid_dicts``
    (a grid shared by two keys, such as an aliased @51 plane, is packed
    once) on a few threads; returns {id(grid): Future}. The dicts must keep
    their grids alive and unchanged until the results are read."""
    from concurrent.futures import ThreadPoolExecutor
    grids = {}
    for d in grid_dicts:
        for arr in d.values():
            grids.setdefault(id(arr), arr)
    if not grids:
        return {}
    ex = ThreadPoolExecutor(max_workers=min(_PACK_THREADS, len(grids)))
    futures = {k: ex.submit(_pack_u16, arr) for k, arr in grids.items()}
    ex.shutdown(wait=False)
    return futures


def build_collection_data(species, league, shadow, tier_info, best_buddy):
    """Build the ``DATA.collection`` support blob for the in-page IV scanner.

    Returns the dict that gets attached as ``data_obj['collection']`` (and
    emitted verbatim into the page's ``var DATA = ...``), or ``None`` when
    the focal species isn't in the pokemon index.

    Extracted from ``generate_interactive_html`` so the league-capped
    ``maxLevel`` single-source can be unit-tested without a full render
    (see tests/test_collection_data.py). Two properties are load-bearing:

    * The returned dict's literal key order is part of the rendered bytes
      (replay-vs-original diffing is byte-for-byte) -- don't reorder.
    * ``LEAGUE_MAX_LEVEL`` must be read HERE, at call time: ``main()``
      mutates it in place for ``--max-level``.
    """
    # Everything the browser-side JS port of user_collection.py needs to
    # parse the user's Poke Genie CSV and match it against this dive's
    # auto-derived tiers - without any server round-trip and without
    # loading the full gamemaster on the client. The JS module lives at
    # scripts/deep_dive_user_collection.js and is injected into the HTML
    # alongside the engine JS. Keys mirror the Python API 1:1.
    #
    # The shadow flag controls three things:
    #   * speciesKey: 'Tinkaton' vs 'Tinkaton (Shadow)' - this is the
    #     threshold-dict key the JS builds on CSV load. A user's shadow
    #     Tinkaton in the CSV resolves via get_species_name to
    #     'Tinkaton (Shadow)', which must match the speciesKey we picked
    #     for the dive.
    #   * which gamemaster entry supplies base stats (non-shadow and
    #     shadow share base stats in PvPoke's gamemaster, but we key on
    #     the same name consistently so the matcher's dict lookups work).
    #   * which shadow branch of the rank lookup we precompute.
    from gopvpsim.evolution_lines import _load_pre_to_finals
    from gopvpsim.pokemon import (
        CPM as _CPM, SHADOW_ATK_BONUS as _SAB, SHADOW_DEF_MULT as _SDM,
        get_pokemon_index as _get_pkidx,
    )
    from gopvpsim.user_collection import compute_rank_lookup as _rank_lookup
    _collection_species_key = f'{species} (Shadow)' if shadow else species
    _collection_data = None
    _pkidx = _get_pkidx()
    # Gender filter: when the focal species is gender-differentiated
    # (Oinkologne / Meowstic / Indeedee), CSV mons that resolve to a
    # final form via evolution walkup (e.g. Lechonk → Oinkologne or
    # Oinkologne (Female)) need to be filtered by their CSV-recorded
    # gender so the wrong-gender form doesn't false-positive on the
    # focal dive. PvPoke's gamemaster ships Lechonk's evolutions list
    # as ['oinkologne', 'oinkologne'] (both Male) so the female form
    # only reaches the matcher via the sibling-form pass in
    # evolution_lines._build_evolution_lines.
    _require_gender = None
    if _collection_species_key.endswith(' (Female)'):
        _require_gender = 'female'
    elif f'{_collection_species_key} (Female)' in _pkidx:
        _require_gender = 'male'
    if _collection_species_key in _pkidx:
        _base = _pkidx[_collection_species_key]
        # Pre-evo subset: only keys whose list of possible final forms
        # includes THIS dive's species. For a Tinkaton dive, that gives
        # {Tinkatink: [Tinkaton], Tinkatuff: [Tinkaton], Tinkaton: [Tinkaton]}.
        # Branching pre-evos (Eevee → 8 eeveelutions) contribute only if
        # the dive is one of the branches - e.g. an Umbreon dive gets
        # {Eevee: [Umbreon], Umbreon: [Umbreon]} rather than the full 8.
        _pre_to_finals_full = _load_pre_to_finals()
        _pre_to_finals_subset = {}
        for _pre, _finals in _pre_to_finals_full.items():
            _relevant = [_f for _f in _finals if _f == _collection_species_key]
            if _relevant:
                _pre_to_finals_subset[_pre] = _relevant
        # A middle evolution (Wartortle) is nobody's final form, so the loop
        # above finds nothing: add its own pre-evolutions (Squirtle).
        for _pre in _pre_evolutions(_collection_species_key):
            _pre_to_finals_subset.setdefault(_pre, [_collection_species_key])
        # Rank lookup: {'normal' or 'shadow' → {ivKey → rank}}. The JS
        # matcher reads from this to populate stats.rank, which in turn
        # powers the hover display and any 'onlytop' target in the
        # future. Scope is small (one species, 4096 IVs).
        _ranked = _rank_lookup(
            _collection_species_key, league=league,
            max_level=LEAGUE_MAX_LEVEL.get(league, MAX_CPM_LEVEL), shadow=shadow)
        _rank_shadow_key = 'shadow' if shadow else 'normal'
        _rank_table = {f'{a},{d},{s}': r for (a, d, s), r in _ranked.items()}
        # Best-buddy: an off-grid mon's stat-product rank differs at the alt cap
        # (level-capped IVs climb past the default), so bake a parallel alt-cap
        # table the JS uses in the L51 view. On-grid mons already read the
        # toggle-aware DATA.spRanks; this only matters for OFF-grid mons (IV
        # triples this dive didn't simulate -- only possible on a --species-iv-
        # floor dive), e.g. a raid-only mon dived with a floor, later scanned
        # from a wild-release event with low IVs, before a re-dive.
        _rank_table_alt = None
        if best_buddy and best_buddy.get('active') and best_buddy.get('alt_cap'):
            if best_buddy.get('noop'):
                # No-op best-buddy: the alt-cap stat-product ranks are provably
                # identical to the default-cap ones (no IV's level changes), so
                # alias rather than re-rank at the alt cap (no extra compute).
                _rank_table_alt = _rank_table
            else:
                _ranked_alt = _rank_lookup(
                    _collection_species_key, league=league,
                    max_level=best_buddy['alt_cap'], shadow=shadow)
                _rank_table_alt = {f'{a},{d},{s}': r
                                   for (a, d, s), r in _ranked_alt.items()}
        # Build the threshold dict in the same shape Python's match_mons
        # expects, from the tier info already computed above. This is
        # the dict the JS constructs at CSV-load time; we could build
        # it in JS instead but pre-baking here keeps the JS simpler and
        # guarantees identical behavior to match_mons' dict-schema path.
        _league_label = league.capitalize()
        _collection_thresholds = {
            _collection_species_key: {
                _league_label: {
                    t['name']: {
                        'attack':  t['attack'],
                        'defense': t['defense'],
                        'stamina': t['stamina'],
                    }
                    for t in tier_info
                }
            }
        }
        _collection_data = {
            'speciesKey':      _collection_species_key,
            'isShadow':        shadow,
            'leagueLabel':     _league_label,
            'leagueCap':       LEAGUE_CAPS[league],
            # Single-source the scanner's level ceiling from the canonical
            # per-league table -- gopvpsim.pokemon.LEAGUES is the one place
            # the numbers live (LEAGUE_MAX_LEVEL is its derived view), so
            # don't restate them here. A bare 51.0 showed GL/UL owned mons
            # one level too high in the IV scanner (best-buddy override only
            # uses this as a fallback, so that path is unaffected).
            'maxLevel':        LEAGUE_MAX_LEVEL.get(league, MAX_CPM_LEVEL),
            'shadowAtkBonus':  _SAB,
            'shadowDefMult':   _SDM,
            # CPM table: keys are stringified floats so json.dumps emits
            # a regular JS object. The JS module's cpmAt() handles both
            # '50' and '50.0' key variants.
            'cpm':             {str(k): v for k, v in _CPM.items()},
            'pokemonIndex': {
                _collection_species_key: {
                    'atk': _base['atk'], 'def': _base['def'], 'hp': _base['hp'],
                }
            },
            'preToFinals':     _pre_to_finals_subset,
            'rankLookup':      {_collection_species_key: {_rank_shadow_key: _rank_table}},
            'thresholds':      _collection_thresholds,
            'tierNames':       [t['name'] for t in tier_info],
            'requireGender':   _require_gender,
        }
        _collection_data.update(_mons_hash_species(
            _collection_species_key, _pre_to_finals_subset, shadow))
        if _rank_table_alt is not None:
            _collection_data['rankLookupAlt'] = {
                _collection_species_key: {_rank_shadow_key: _rank_table_alt}}
    return _collection_data


def _mega_cap_note(species, league):
    """On a Mega page in a CP-capped league: say which level the page gives
    a Mega and what it assumes about an over-cap one. '' everywhere else."""
    if mega_level(species) is None or LEAGUE_CAPS[league] >= LEAGUE_CAPS['master']:
        return ''
    return (
        '    <div class="collection-instructions" id="mega-cap-note">\n'
        f'      <b>Mega and the CP cap.</b> Every spread here is {species} at '
        'the highest level where the Mega\u2019s own CP fits under '
        f'{LEAGUE_CAPS[league]}, the way PvPoke places it. The game lowers '
        'an over-cap Mega\u2019s CP for the battle. We take that to mean '
        'its level drops to the highest one that fits; the exact rule is not '
        'confirmed and we have not tested it.\n'
        '    </div>\n')


def _pre_evolutions(species_key):
    """Names of the species that evolve into ``species_key``, at any depth.

    Read from the gamemaster's forward ``family.evolutions`` lists, the same
    links ``evolution_lines`` walks (its ``family.parent`` links are not
    reliable: Raticate's names Alolan Rattata). Empty unless ``species_key``
    itself evolves further: a final form's pre-evolutions come from
    ``_load_pre_to_finals``."""
    from gopvpsim.data import load_gamemaster
    from gopvpsim.pokemon import find_pokemon_entry
    own = find_pokemon_entry(species_key)
    if not own or not (own.get('family') or {}).get('evolutions'):
        return []
    out, ids = [], [own['speciesId']]
    while ids:
        target = ids.pop()
        for mon in load_gamemaster()['pokemon']:
            if (target in ((mon.get('family') or {}).get('evolutions') or [])
                    and mon['speciesName'] not in out):
                out.append(mon['speciesName'])
                ids.append(mon['speciesId'])
    return sorted(out)


def _mons_hash_species(species_key, pre_to_finals, shadow):
    """The species a ``#mons=`` link may name on this page, by PvPoke id.

    ``speciesIds`` maps a speciesId to the page's own key for it: the dive's
    species and each pre-evolution the collection loader already walks up
    from. ``megaBaseIds`` lists the plain species counted as this page's
    Mega (docs/mons_hash_format.md); a Shadow cannot Mega Evolve, so a
    shadow id never maps there.
    """
    import re
    from gopvpsim.pokemon import find_pokemon_entry
    ids, mega_base = {}, []
    for key in [species_key] + sorted(pre_to_finals):
        entry = find_pokemon_entry(key)
        if entry:
            ids[entry['speciesId']] = key
    own = find_pokemon_entry(species_key)
    if own and 'mega' in (own.get('tags') or []) and not shadow:
        base = re.sub(r'_mega(_[xyz])?$', '', own['speciesId'])
        if base != own['speciesId'] and base not in ids:
            ids[base] = species_key
            mega_base.append(base)
    return {'speciesIds': ids, 'megaBaseIds': mega_base}


def generate_interactive_html(species, league, moveset_data, html_path,
                              thresholds=None, opponent_label=None,
                              shield_scenarios=None, opponent_names=None,
                              opp_iv_modes=None, reference_idx=-1,
                              standalone=False, slayer_iter_result=None,
                              cli_args_str=None, has_toml_tiers=False,
                              shadow=False, split_info=None,
                              article_slug='',
                              threshold_registry=None,
                              species_narrative=None,
                              shared_plotly_dir=None,
                              card_out_path=None,
                              card_robust_k=DEFAULT_CARD_ROBUST_K,
                              opp_movesets=None, mechanics='new',
                              best_buddy=None, slayer_iter_result_l51=None,
                              cup=None, cup_label=None,
                              which_build_html=None,
                              which_build_presets=None,
                              which_build_cards=None,
                              which_build_html_l51=None,
                              which_build_cards_l51=None,
                              write_file=True,
                              bb_split=None,
                              analysis_mode=None,
                              strat_seats=None,
                              sandbox=None,
                              ):
    """Generate a single-page interactive HTML with JS-driven dropdowns.

    write_file: False returns the page's text instead of writing it to
        ``html_path`` (render_dive_html's concurrent split pages, which the
        caller writes with ``_write_dive_html``).

    bb_split: None renders the page. On a page with a best-buddy (L51)
        pass, and with write_file False, 'l50' renders it with placeholders
        where the L51 pass's output goes and 'l51' renders only that output,
        so the two can run side by side; ``_bb_join`` puts them together.

    moveset_data: list of dicts, each with:
        'label': str (e.g. "COUNTER / DYNAMIC_PUNCH, ICE_PUNCH")
        'scores': dict of opp_iv_mode -> flat score list (canonical order)
        'meta': canonical_meta list (shared across modes for same moveset)

    split_info: optional dict for --split-movesets mode. When present, the
        moveset dropdown is replaced with a URL-navigating selector that
        jumps between sibling per-moveset HTML files. Shape:
          {'files':  [{'url': '...', 'label': '...', 'pretty_label': '...'}],
           'current': int}    # index into 'files' of the file being written
        The caller is responsible for pre-filtering ``moveset_data`` down to
        this file's slice (typically [current] for the reference file, or
        [current, reference] for non-reference files so the "vs Ref" hover
        diff keeps working).

    which_build_html: optional pre-rendered "Which one to build?" section for
        THIS file's moveset (scripts/deep_dive_which_build.py). Rendered by
        the caller, which is the only layer holding the replay blob the brief
        is computed from; emitted verbatim just above the scatter controls.
        None = the section is omitted, which is what a dive with no replay
        blob path gets.

    which_build_cards: optional list of dive-card spreads taken from THIS
        moveset's builds (scripts/deep_dive_which_build.card_specs). When
        present the card headlines one spread per named build plus the two
        standouts, and the same spreads drive the scatter's "Spec Card
        Spreads" overlay and the opponent-threat chips. None (or []) falls
        back to the composite-score top picks (the stat-extreme POLES this
        used to fall back to were retired 2026-09-17).

    which_build_html_l51 / which_build_cards_l51: the same two, computed at
        the best-buddy cap. When present the section is emitted as a
        ``#dd-bb-wb-host`` + ``<template id="dd-bb-wb-tmpl">`` pair and the
        toggle swaps the whole block; the L51 card then shows ITS level's
        build spreads instead of the league cap's, so the card's "pinned"
        note is not printed. Both None on a dive with no best-buddy grid,
        and on one whose L51 brief failed a guard.

    analysis_mode: the blob's ``state['analysis_mode']`` (None for a blob
        baked before it). The analysis sections, the narrative, the anchor
        overlay and the card's robustness read the analysis tier's modes
        only (deep_dive_rendering.analysis_modes); None renders every page
        mode, as before the field.

    strat_seats: the blob's ``state['strat_seats']`` (``'both'`` when its
        strat grids are both-seat; None for a blob baked before the
        marker). Emitted as ``DATA.stratSeats`` on a two-tier page only.

    sandbox: this page's ``sandbox_cells.page_payload`` (verified PvPoke
        sandbox scripts of the named spreads, PLAN2 X2), or None. Emitted
        as ``DATA.sandbox`` (plus ``e0``, the energy-lead keys' start
        energy) on a two-tier page only, with deep_dive_sandbox.js, the
        page's link rule (PLAN2 X3); other pages carry neither.

    """
    opp_iv_modes = opp_iv_modes or ['pvpoke']
    shield_scenarios = shield_scenarios or [(1, 1)]
    opponent_names = opponent_names or []
    n_ivs = len(moveset_data[0]['meta']) if moveset_data else 0
    n_scenarios = len(shield_scenarios)
    n_opponents = len(opponent_names)

    # Reset so each emitted HTML file has its own tooltip lookup; a
    # prior file's entries must not leak into this one.
    rendering.reset_tooltip_registry()
    # Same per-page reset for opponent anchor ids: each id="opp-<slug>"
    # is emitted once per file by whichever section renders first, so the
    # registry must start empty (otherwise split/replay pages 2+ would
    # suppress every id).
    rendering.reset_opp_anchor_registry()

    # Shadow focal: re-derive the legacy stat-cutoff thresholds from the
    # registry under the shadow-suffixed species key. A shadow / constructed
    # focal must only inherit tiers authored for "<Species> (Shadow)" - never
    # the non-shadow base species' tiers. The base species' gobattlekit-default
    # expert cutoffs (e.g. HomeSliceHenry / SwagTips def floors) are numerically
    # invalid for the shadow form (x1.2 atk / x0.833 def shift the floors) and
    # would falsely credit those experts with analyzing an unreleased mon. If
    # the registry has no shadow-authored spreads, the result is empty and the
    # Expert-Analysis zone is correctly absent (pre-release). Authored shadow
    # spreads (e.g. Drapion (Shadow), Quagsire (Shadow)) are preserved because
    # they live under the shadow key. Runs on replay blobs too, where the
    # leak is baked into `thresholds` but the registry still exposes the
    # (wrong) base-species key, so the shadow-key lookup drops it.
    if shadow and threshold_registry is not None:
        thresholds = as_legacy_dict(
            threshold_registry, f'{species} (Shadow)', league.capitalize(),
        ) or None

    # Build threshold tier info
    tier_names = list(thresholds.keys()) if thresholds else []
    tier_info = []
    for i, name in enumerate(tier_names):
        color = THRESHOLD_COLORS[i % len(THRESHOLD_COLORS)]
        thresh = thresholds[name]
        tier_info.append({
            'name': name,
            'color': color,
            'attack': thresh['attack'],
            'defense': thresh['defense'],
            'stamina': thresh['stamina'],
            'desc': _threshold_desc(thresh),
            'source': thresh.get('source', ''),
            'toml_description': thresh.get('description', ''),
        })

    # Build the DATA object for JS
    # IV metadata: shared across all movesets (same species = same valid IVs)
    meta = moveset_data[0]['meta']
    iv_a = [m[0] for m in meta]
    iv_d = [m[1] for m in meta]
    iv_s = [m[2] for m in meta]
    iv_lv = [m[3] for m in meta]
    iv_cp = [m[4] for m in meta]
    iv_atk = [round(m[5], 2) for m in meta]
    iv_def = [round(m[6], 2) for m in meta]
    iv_hp = [m[7] for m in meta]
    iv_sp = [round(m[5] * m[6] * m[7], 1) for m in meta]

    # orgodemir's "efficient IV" frontier (u/orgodemir,
    # reddit.com/r/TheSilphArena/comments/yxzg7f/): an IV spread is efficient
    # iff no OTHER spread dominates it on all three scaled stats (>= on each,
    # strictly > on at least one). Threshold-independent, so compute the global
    # frontier once over the displayed (rounded) ivAtk/ivDef/ivHp arrays and
    # reuse everywhere. For a shadow dive these are shadow-boosted, so the
    # frontier lives in shadow-effective space (correct).
    iv_efficient = efficient_frontier(list(zip(iv_atk, iv_def, iv_hp)))

    # Compute stat product ranks (same for all movesets). Ranked off the
    # UNROUNDED meta stats with the IV-sum tiebreak, so DATA.spRanks agrees
    # with the off-grid DATA.collection.rankLookup (iv_rank / PvPoke
    # convention); iv_sp above is the 0.1-rounded DISPLAY array only.
    sp_ranks = sp_rank_array(meta)

    # Classify IVs by threshold tier
    # iv_tiers: primary tier (most restrictive match, for coloring) - -1 = none
    # iv_all_tiers: list of ALL matching tier indices (for filtering and tables)
    iv_tiers = [-1] * n_ivs
    iv_all_tiers = [[] for _ in range(n_ivs)]
    if thresholds:
        for i in range(n_ivs):
            # Classify on the UNROUNDED meta stats; iv_atk/iv_def are the
            # 2dp display arrays and rounding here colored spreads the
            # page's own paste-box scanner rejects (see helper docstring).
            iv_all_tiers[i] = classify_tier_indices(
                meta[i][5], meta[i][6], iv_hp[i], thresholds)
            if iv_all_tiers[i]:
                iv_tiers[i] = iv_all_tiers[i][0]  # most restrictive, for coloring

    # Find canonical IV indices for the reference IV spreads
    # PvPoke default IVs for this species
    pvpoke_ref_iv_idx = -1
    rank1_ref_iv_idx = -1
    try:
        # shadow= matters: ~37 species have divergent shadow defaultIVs
        # (pokemon.py pvpoke_default_ivs); without it a shadow dive's
        # "PvPoke default" reference is the non-shadow spread (review F3
        # 2026-08-09 -- latent, 0 shipped shadow dives diverge today).
        _lv, da, dd, ds = pvpoke_default_ivs(species, league=league,
                                             shadow=shadow)
        for i in range(n_ivs):
            if iv_a[i] == da and iv_d[i] == dd and iv_s[i] == ds:
                pvpoke_ref_iv_idx = i
                break
    except (ValueError, KeyError):
        pass
    # Rank 1 by stat product
    if n_ivs > 0:
        rank1_ref_iv_idx = min(range(n_ivs), key=lambda i: sp_ranks[i])

    # Battle-link data for the "Comparing builds" compare panels: enough for the
    # client to rebuild each per-build-vs-opponent pvpoke.com battle. Faithful to
    # the sim -- opponent (level, IVs) are resolved with the SAME functions
    # iv_sweep uses (variant_ivs / resolve_opp_ivs + Pokemon.at_best_level), once
    # per available opp-IV mode, and the opponent moveset is the sim's resolved
    # one (opp_movesets). Focal speciesId encodes shadow; the client fills focal
    # level (DATA.ivLv / ivL51 by best-buddy toggle) + candidate IVs + active
    # moveset. None -> that piece renders unlinked (best-effort, never fatal).
    # NB: opponent level uses the default league cap (opp_max_level=None); the
    # rare ML opponent-over-level seam is not plumbed into this renderer.
    def _opp_by_mode(oi, modes):
        """``{mode: {'lvl', 'ivs'}}`` of opponent ``oi`` over ``modes``."""
        opp_clean, variant, opp_is_shadow = parse_opponent_spec(opponent_names[oi])
        vi = variant_ivs(opp_clean, variant, league, threshold_registry)
        by_mode = {}
        for mode in modes:
            oa, od, os_ = vi if vi is not None else resolve_opp_ivs(
                opp_clean, league, opp_is_shadow, mode)
            op = Pokemon.at_best_level(opp_clean, oa, od, os_, league=league,
                                       shadow=opp_is_shadow)
            by_mode[mode] = {'lvl': op.level, 'ivs': [oa, od, os_]}
        return by_mode

    def _opp_link_data(oi):
        opp_clean, variant, opp_is_shadow = parse_opponent_spec(opponent_names[oi])
        sid = pvpoke_links.species_id(opp_clean, opp_is_shadow)
        ms = opp_movesets[oi] if opp_movesets and oi < len(opp_movesets) else None
        # One move-segment grammar (and one "needs 2 charged moves" guard) for
        # every battle-link builder (DRY review 2026-08-05 entry 8). We pass the
        # sim's resolved moveset rather than calling opponent_link_data, which
        # would re-derive the default master moveset instead.
        moves = pvpoke_links.moveset_segment(ms[0], ms[1]) if ms else None
        if not sid or not moves:
            return None
        return {'id': sid, 'moves': moves,
                'byMode': _opp_by_mode(oi, opp_iv_modes)}

    def _opp_spec(oi):
        """Opponent ``oi`` as the sim played it, link or not (PLAN2 P1
        ``DATA.oppSpecs``): a one-charged-move opponent has no battle link
        (``oppLinks[oi]`` is None), so tools that re-sim a page's opponents
        read this instead of parsing links. IVs and level per opponent-IV
        mode (``pvpoke`` / ``rank1``: the policy, bait and energy axes do
        not move them), resolved as the links resolve them (same opponent
        level-cap caveat as above)."""
        opp_clean, _variant, opp_is_shadow = parse_opponent_spec(
            opponent_names[oi])
        ms = opp_movesets[oi] if opp_movesets and oi < len(opp_movesets) else None
        bases = list(dict.fromkeys(parse_mode(m)[0] for m in opp_iv_modes))
        return {'species': opp_clean, 'shadow': opp_is_shadow,
                'id': pvpoke_links.species_id(opp_clean, opp_is_shadow),
                'fast': ms[0] if ms else None,
                'charged': list(ms[1]) if ms else None,
                'byOppIv': _opp_by_mode(oi, bases)}

    _fsid = pvpoke_links.species_id(species, shadow)
    focal_link = {'id': _fsid} if _fsid else None
    opp_links = [_opp_link_data(_oi) for _oi in range(n_opponents)]

    data_obj = {
        'species': species,
        'league': league,
        'cpCap': LEAGUE_CAPS[league],
        'focalLink': focal_link,
        'oppLinks': opp_links,
        'nIvs': n_ivs,
        'nScenarios': n_scenarios,
        'nOpponents': n_opponents,
        'scenarios': [[s0, s1] for s0, s1 in shield_scenarios],
        # Canonical '{a}v{b}' label per scenario, baked alongside the tuple
        # so no JS site re-forms it (DRY review 2026-08-05 entry 5). It is
        # the matchup-cluster payload's scenario key, where a divergent
        # form silently disables the cluster overlay.
        'scenarioLabels': [scenario_label(s) for s in shield_scenarios],
        # Level ceilings for this league, from pokemon.bestbuddy_caps /
        # MAX_CPM_LEVEL, so the page JS never hardcodes 50/51 (entry 9).
        # `maxCpm` is the hard CPM-table ceiling used to validate
        # hand-entered levels; `default`/`alt` are the league's
        # non-best-buddy / best-buddy caps.
        'levelCaps': dict(zip(('default', 'alt'), bestbuddy_caps(league)),
                          maxCpm=MAX_CPM_LEVEL),
        # Win/tie boundary, from gopvpsim.battle.WIN_RATING. A rating of
        # EXACTLY this value is a TIE, not a win, so every page-side win test
        # is strictly `>`. The page reads it through winRating()/isWin() in
        # cmp_panels.js; that file's WIN_RATING_FALLBACK literal covers hosts
        # whose blob predates this field, and tests/test_win_boundary.py pins
        # the two together.
        'winRating': WIN_RATING,
        'opponents': opponent_names,
        # Parallel-aligned display strings: same order as `opponents`,
        # each name rewritten via `pretty_species` so shadow/regional
        # tags read as a leading prefix ("Shadow Forretress" instead
        # of "Forretress (Shadow)") and the bare male form picks up
        # a "(Male)" qualifier when a Female sibling exists. JS code
        # uses this for display; `opponents` stays in gamemaster
        # format for any lookup-by-name path. Tag suffixes that
        # `pretty_species` doesn't recognize (e.g. "(atk-weighted)")
        # pass through unchanged.
        'opponentsDisplay': [
            pretty_species(_n) for _n in opponent_names
        ],
        # Indices into opponent_names whose species matches the focal
        # species (i.e., the mirror entry, or both forms when a pool
        # carries both normal + shadow of self). Used client-side by
        # the "Matchups Kept" column to exclude mirror matchups from
        # the denominator; the mirror axis is already covered by
        # Mirror Slayer CMP %, and counting it in Matchups Kept double-
        # counts the same tradeoff.
        'mirrorOppIdxs': [
            _i for _i, _n in enumerate(opponent_names)
            if parse_opponent_spec(_n)[0] == species
        ],
        'oppIvModes': opp_iv_modes,
        'opponentLabel': opponent_label or 'PvPoke rankings',
        # Per-opponent PvPoke meta rank (1=best) or null, parallel to
        # `opponents`. Powers the client-side opponent filter panel: the
        # checkbox list sorts by this (unranked -> end) and the Top 10/20/50
        # buttons select entries with a non-null rank <= N. `rankSnapshot` is
        # the vintage of the rankings these came from, so the UI can label the
        # cut honestly ("top N per PvPoke rankings as of YYYY-MM-DD") rather
        # than implying the pool is live-current (it's a curated snapshot).
        # For a cup dive, meta ranks + snapshot come from the cup rankings, so
        # the top-N buttons mean "top N in the cup" and the banner date is the
        # cup rankings vintage.
        'oppMetaRank': build_opp_meta_ranks(opponent_names, league, cup=cup),
        'rankSnapshot': rankings_snapshot_date(league, cup=cup),
        # Cup identity for a limited-cup dive (None for a normal league dive).
        # `cupLabel` is the human name ("Equinox Cup") the card/page/banner show
        # alongside the snapshot date (keep-as-archive policy).
        'cup': cup,
        'cupLabel': cup_label,
        'referenceIdx': reference_idx,
        'tiers': tier_info,
        # `label` stays the raw 'FAST / CM1, CM2' display string; `fast` +
        # `charged` are the SAME split done once here (parse_moveset_label)
        # so the page's pvpoke-link builder reads move ids straight out of
        # DATA instead of re-splitting the label (entry 5).
        'movesets': [{'label': md['label'], 'prettyLabel': _pretty_moveset(md['label']),
                      'fast': parse_moveset_label(md['label'])[0],
                      'charged': parse_moveset_label(md['label'])[1],
                      **({'energyMoves': md['energy_moves']}
                         if md.get('energy_moves') is not None else {})}
                     for md in moveset_data],
        # Reference IV indices (for matchup diff in hover text)
        'pvpokeRefIvIdx': pvpoke_ref_iv_idx,
        'rank1RefIvIdx': rank1_ref_iv_idx,
        # IV metadata
        'ivA': iv_a, 'ivD': iv_d, 'ivS': iv_s,
        'ivLv': iv_lv, 'ivCp': iv_cp,
        'ivAtk': iv_atk, 'ivDef': iv_def, 'ivHp': iv_hp,
        'ivEfficient': iv_efficient,
        'ivSp': iv_sp, 'spRanks': sp_ranks, 'ivTiers': iv_tiers, 'ivAllTiers': iv_all_tiers,
    }
    # The analysis readers find the analysis tier through the data object
    # (deep_dive_rendering.analysis_modes / analysis_page_mode). Dropped
    # again before DATA is written: the page does not carry it yet.
    if analysis_mode:
        data_obj['analysisMode'] = analysis_mode
    # The page modes the analysis reads, and the one it renders from.
    tier_modes = rendering.analysis_modes(data_obj)
    page_analysis_mode = rendering.analysis_page_mode(
        data_obj, default=opp_iv_modes[0])

    # ---- Best-buddy / L51 level metadata (only when the toggle is active) ----
    # The level-dependent IV arrays at the alt cap, parallel to the top-level
    # (L50) ones. ivA/ivD/ivS are level-invariant (same IV set) so they are NOT
    # duplicated; the JS reads them straight from the top level for both views.
    # When best-buddy is inactive nothing is emitted, so a feature-off dive is
    # byte-identical.
    def _level_meta_arrays(meta_lvl):
        """JS-facing level-dependent arrays for one level's canonical_meta."""
        a_lv = [m[3] for m in meta_lvl]
        c_lv = [m[4] for m in meta_lvl]
        atk_lv = [round(m[5], 2) for m in meta_lvl]
        def_lv = [round(m[6], 2) for m in meta_lvl]
        hp_lv = [m[7] for m in meta_lvl]
        sp_lv = [round(m[5] * m[6] * m[7], 1) for m in meta_lvl]
        # Same convention as the L50 grid above -- unrounded SP, IV-sum
        # tiebreak; sp_lv is display-only. See sp_rank_array's docstring.
        sp_ranks_lv = sp_rank_array(meta_lvl)
        eff_lv = efficient_frontier(list(zip(atk_lv, def_lv, hp_lv)))
        tiers_lv = [-1] * len(meta_lvl)
        all_tiers_lv = [[] for _ in range(len(meta_lvl))]
        if thresholds:
            for i in range(len(meta_lvl)):
                # THE meets-rule, on UNROUNDED stats -- this was the third
                # (and last) hand-copied chain, and the only one still
                # classifying on the 2dp display arrays, so the L51 view
                # could tier-color a spread the L50 view rejects (found by
                # the D14 adversarial verify, 2026-08-06).
                all_tiers_lv[i] = classify_tier_indices(
                    meta_lvl[i][5], meta_lvl[i][6], hp_lv[i], thresholds)
                if all_tiers_lv[i]:
                    tiers_lv[i] = all_tiers_lv[i][0]
        rank1_lv = min(range(len(meta_lvl)), key=lambda i: sp_ranks_lv[i]) if meta_lvl else -1
        return {
            'ivLv': a_lv, 'ivCp': c_lv,
            'ivAtk': atk_lv, 'ivDef': def_lv, 'ivHp': hp_lv,
            'ivSp': sp_lv, 'spRanks': sp_ranks_lv,
            'ivEfficient': eff_lv, 'ivTiers': tiers_lv, 'ivAllTiers': all_tiers_lv,
            'rank1RefIvIdx': rank1_lv,
        }

    _bb_active = bool(best_buddy and best_buddy.get('active')
                      and moveset_data and moveset_data[0].get('meta_l51'))
    # Only surface to the client when there's something to show -- an active
    # toggle, or a "best-buddy changes nothing here" note. A plain dive with the
    # toggle off (or league no-op) emits nothing, so it stays byte-identical.
    if _bb_active or (best_buddy and best_buddy.get('note')):
        # Carry the toggle metadata (and the no-op note) to the client even
        # when inactive, so the UI can show "best-buddy changes nothing here".
        data_obj['bestBuddy'] = {
            'active': _bb_active,
            'defaultDisplay': best_buddy.get('default_display'),
            'defaultCap': best_buddy.get('default_cap'),
            'altCap': best_buddy.get('alt_cap'),
            'note': best_buddy.get('note'),
        }
    if _bb_active:
        data_obj['ivL51'] = _level_meta_arrays(moveset_data[0]['meta_l51'])

    # Score arrays: one per (moveset_idx, opp_iv_mode). When best-buddy is
    # active each moveset also carries an L51 grid, keyed '{mi}_{mode}@51'.
    # energy_arrays mirrors score_arrays EXACTLY (same keys incl. @51), but only
    # when --compare-energy populated md['energy']; empty otherwise -> embeds
    # nothing (byte-identical).
    score_arrays = {}
    energy_arrays = {}
    for mi, md in enumerate(moveset_data):
        for mode in opp_iv_modes:
            key = score_key(mi, mode)
            score_arrays[key] = md['scores'][mode]
            if _bb_active and md.get('scores_l51') and mode in md['scores_l51']:
                score_arrays[score_key(mi, mode, l51=True)] = md['scores_l51'][mode]
            if md.get('energy') and mode in md['energy']:
                energy_arrays[key] = md['energy'][mode]
                if (_bb_active and md.get('energy_l51')
                        and mode in md['energy_l51']):
                    energy_arrays[score_key(mi, mode, l51=True)] = md['energy_l51'][mode]
    # Where the two policy tiers differ (PLAN2 4.1, P1): {} on a page that
    # bakes one tier. Read by the header's Play toggle (P2) and written
    # into DATA below.
    _td = tier_diff.tier_diff(score_arrays, energy_arrays, n_scenarios,
                              n_opponents, data_obj['mirrorOppIdxs'])
    # Pack the grids for the embed below on threads while the page renders
    # (zlib releases the GIL); nothing writes them in between.
    # (An 'l51' render embeds no grids, so it packs none.)
    _packed = (None if bb_split == 'l51'
               else _pack_grids_async(score_arrays, energy_arrays))

    # Item 5: base-form score arrays (only the movesets that carry a
    # 'scores_base' -- currently moveset 0 on shadow/Female-sex focals).
    # Old replay blobs lack the key entirely, so this stays empty and the
    # downstream census line is silently omitted (graceful degrade).
    scores_base_arrays = {}
    base_form_info = None
    for mi, md in enumerate(moveset_data):
        sb = md.get('scores_base')
        if not sb:
            continue
        if base_form_info is None:
            base_form_info = md.get('base_form')
        for mode in opp_iv_modes:
            if mode in sb:
                scores_base_arrays[score_key(mi, mode)] = sb[mode]

    # (The clusterGaps computation + dashed scatter overlay were retired
    # 2026-07 with the experimental banding/gap-cluster section, replaced by
    # the matchup-fingerprint clusters section in the Dive Analysis block.)

    # Slayer IV overlay: extract canonical IV indices that landed in any
    # slayer archetype (Anchors-First / CMP-First) from
    # build_slayer_archetypes. Rendered as a separate legend entry on the
    # scatter plot with a distinct marker shape (star-diamond) so users
    # can see what avg-score trade a "slayer-quality" spread costs vs the
    # avg-score-optimal cluster. Archetype membership is a different
    # optimization target than avg score (anchor coverage / CMP first),
    # so the two often don't coincide - visualizing the gap is the point.
    # The slayer iteration stores ``iv`` as a (a_iv, d_iv, s_iv) triple
    # (see line ~529 in iterative_slayer_discovery), but the JS plot
    # indexes IVs by their canonical position in iv_a/iv_d/iv_s. Build a
    # reverse lookup so we can translate triples → canonical indices.
    iv_idx_by_triple = {(iv_a[i], iv_d[i], iv_s[i]): i for i in range(n_ivs)}
    slayer_cats_by_idx: dict = {}
    if slayer_iter_result and slayer_iter_result.get('categories'):
        for cat_name, cat_rows in slayer_iter_result['categories'].items():
            for r in (cat_rows or []):
                iv_triple = r.get('iv')
                if iv_triple is None:
                    continue
                idx = iv_idx_by_triple.get(tuple(iv_triple))
                if idx is None:
                    continue
                slayer_cats_by_idx.setdefault(idx, []).append(cat_name)
    data_obj['slayerIvs'] = sorted(slayer_cats_by_idx.keys())
    # Stringify keys so json.dumps emits a clean JS object (JS treats
    # both numeric and string keys identically for object access).
    data_obj['slayerCatsByIv'] = {
        str(idx): sorted(set(cats)) for idx, cats in slayer_cats_by_idx.items()
    }

    # Mirror CMP cohort: atk values of the Nash-converged survivor pool
    # from --mirror-slayer. Used by the JS to compute each IV's
    # "Mirror CMP %" (fraction of cohort members this IV beats at CMP).
    # Sorted ascending for binary-search-friendly lookup. Emits an empty
    # list when --mirror-slayer wasn't requested or converged to nothing;
    # the JS guards on length so absent data silently skips the CMP column.
    mirror_cohort_atk = []
    if slayer_iter_result and slayer_iter_result.get('final'):
        mirror_cohort_atk = sorted(
            float(s['atk']) for s in slayer_iter_result['final']
            if s.get('atk') is not None
        )
    data_obj['mirrorCohortAtk'] = mirror_cohort_atk
    # Best-buddy view needs a LIKE-FOR-LIKE cohort so the CMP pill compares
    # best-buddy attack vs a best-buddy cohort -- not an L50.5/51 attack against
    # an L50 cohort (wrong in the sub-IV band where the half-level CPM tips the
    # simultaneous-charge tiebreak).
    #   (b) authoritative: a cohort re-converged at the best-buddy cap (both
    #       mirror sides best-buddied) -- slayer_iter_result_l51.
    #   (a) fallback: recompute the L50-converged survivors' attack at the cap
    #       (no re-convergence) if the L51 slayer pass is unavailable.
    if _bb_active and mirror_cohort_atk:
        _alt = best_buddy.get('alt_cap')
        _c51 = []
        if slayer_iter_result_l51 and slayer_iter_result_l51.get('final'):
            _c51 = sorted(
                float(s['atk']) for s in slayer_iter_result_l51['final']
                if s.get('atk') is not None)
        if not _c51:
            for s in slayer_iter_result['final']:
                iv = s.get('iv')
                if iv is None:
                    continue
                _c51.append(Pokemon.at_best_level(
                    species, iv[0], iv[1], iv[2],
                    league=league, max_level=_alt, shadow=shadow).atk)
            _c51 = sorted(_c51)
        data_obj['mirrorCohortAtk51'] = _c51

    # Anchor-clear IV overlay: union the canonical IV indices that pass
    # any anchor for which _aggregate_flips_by_anchor emitted a record.
    # The aggregator runs again inside generate_analysis_sections for
    # the bullet rendering - running it here too is cheap and avoids
    # plumbing its output through a side channel. Per-IV "which anchors
    # cleared" data populates the hover tooltip.
    #
    # Only fires when slayer iteration is on (resolved_anchors come from
    # slayer_iter_result); without --mirror-slayer the anchor-clear
    # overlay is silently empty. See TODO entry "RyanSwag-style matchup
    # flip annotations" for the longer-term plan to surface anchors
    # without requiring a slayer iteration.
    # Selectivity gate: an anchor counts toward overlay membership only
    # if it's "actually selective" - i.e., passed by less than half the
    # IV pool. The bullets layer keeps all emitted anchors (an
    # easy-to-clear breakpoint is still informational about where the
    # damage tier lands), but for the overlay, "every IV clears
    # something" is degenerate noise. Without this filter, e.g. a
    # Lickilicky Hyper Beam bulkpoint at def 96.62 - which essentially
    # every spread satisfies - would mark every point on the scatter
    # as anchor-cleared and defeat the highlighting purpose.
    SELECTIVITY_MAX_PASS_RATE = 0.5
    anchor_cleared_by_idx: dict = {}
    if slayer_iter_result:
        ra = slayer_iter_result.get('resolved_anchors', []) or []
        if ra:
            mset_key = score_key(0, page_analysis_mode)
            sf = score_arrays.get(mset_key, [])
            if sf:
                # Build a stub data_obj-shaped dict the aggregator can read.
                # It only needs ivAtk/ivDef.
                stub = {'ivAtk': iv_atk, 'ivDef': iv_def}
                records = _aggregate_flips_by_anchor(
                    sf, n_ivs, n_scenarios, n_opponents,
                    ra, stub, shield_scenarios, opponent_names,
                )
                for rec in records:
                    passing = rec.get('passing_ivs', [])
                    if not passing:
                        continue
                    pass_rate = len(passing) / n_ivs if n_ivs else 0.0
                    if pass_rate > SELECTIVITY_MAX_PASS_RATE:
                        continue  # too easy - skip for overlay purposes
                    label = (rec['anchor'].parent_display_name
                             or rec['anchor'].label
                             or rec['anchor'].parent)
                    for iv in passing:
                        anchor_cleared_by_idx.setdefault(iv, set()).add(label)
    data_obj['anchorClearIvs'] = sorted(anchor_cleared_by_idx.keys())
    data_obj['anchorClearByIv'] = {
        str(idx): sorted(labels) for idx, labels in anchor_cleared_by_idx.items()
    }

    # ---- Wins-based y-axis data ----
    # The interactive scatter's y-axis defaults to avg battle score, but
    # users want alternative metrics that count *how many matchups
    # this IV wins* under different opponent assumptions. Slayer IVs in
    # particular don't appear at the top of the avg-score-ranked plot
    # (they optimize a different target - mirror-match wins under
    # even-strict), so a wins-based axis makes that cohort visible.
    #
    # Three wins modes are exposed in addition to avg score:
    #   * winsPvpoke: count of (opp, scenario) pairs the IV wins vs the
    #     PvPoke-default opponent IV cohort. Always available.
    #   * winsRank1: same but vs rank-1-stat-product opponents. Only
    #     available if --opp-ivs is rank1 or both.
    #   * winsMirror: mirror-match wins vs the slayer iteration's final
    #     opponent population. DENSE since the 2026-06 redesign — the
    #     iteration's last round scores every focal IV, exported as
    #     'all_scores' (triple -> (total_wins, frac_wins, avg_score,
    #     n_pairs)). Falls back to the sparse final-pool data for old
    #     replay blobs that predate all_scores.
    mirror_wins_by_idx: dict = {}
    mirror_wins_max = 0
    if slayer_iter_result and slayer_iter_result.get('all_scores'):
        for iv_triple, mw in slayer_iter_result['all_scores'].items():
            idx = iv_idx_by_triple.get(tuple(iv_triple))
            if idx is None:
                continue
            wins = mw[0]
            mirror_wins_by_idx[idx] = wins
            if wins > mirror_wins_max:
                mirror_wins_max = wins
    elif slayer_iter_result and slayer_iter_result.get('final'):
        for r in slayer_iter_result['final']:
            iv_triple = r.get('iv')
            wins = r.get('total_wins', 0)
            if iv_triple is None:
                continue
            idx = iv_idx_by_triple.get(tuple(iv_triple))
            if idx is None:
                continue
            mirror_wins_by_idx[idx] = wins
            if wins > mirror_wins_max:
                mirror_wins_max = wins
    data_obj['mirrorWinsByIv'] = {
        str(idx): wins for idx, wins in mirror_wins_by_idx.items()
    }
    data_obj['mirrorWinsMax'] = mirror_wins_max

    # Build the y-axis mode list. Each entry: (id, label, max_value).
    # max_value is the theoretical max wins so hover text can show
    # "X / N" for the wins modes. avgScore has no max in that sense.
    y_axis_modes = [
        {'id': 'avgScore', 'label': 'Avg Battle Score', 'maxValue': None},
    ]
    # The wins axes read the bait-on, cold-start grid of the SHOWN play
    # (deep_dive_engine.js winsScoreMode), so a page of either tier offers
    # them; a PvPoke-only page is unchanged.
    def _has_wins_grid(base):
        return any(compose_mode(base, policy=_p) in opp_iv_modes
                   for _p in ('pvpoke', 'pogodives'))
    if _has_wins_grid('pvpoke'):
        y_axis_modes.append({
            'id': 'winsPvpoke',
            'label': 'Wins vs PvPoke default',
            'maxValue': n_scenarios * n_opponents,
        })
    if _has_wins_grid('rank1'):
        y_axis_modes.append({
            'id': 'winsRank1',
            'label': 'Wins vs rank 1',
            'maxValue': n_scenarios * n_opponents,
        })
    if mirror_wins_by_idx:
        y_axis_modes.append({
            'id': 'winsMirror',
            'label': 'Wins vs mirror cohort',
            'maxValue': mirror_wins_max,
        })
    data_obj['yAxisModes'] = y_axis_modes

    opp_desc = opponent_label or 'PvPoke rankings'
    shield_desc = ', '.join(scenario_label(s) for s in shield_scenarios)

    # Bait-mode meta annotation for the page header. Three cases:
    #  - all bait-on        → empty string, header unchanged
    #  - all bait-off       → " | Bait: off" (whole-dive mode)
    #  - mixed (axis active) → " | Bait: on/off selector" (driven by dropdown)
    _bait_axis_values = {parse_mode(m)[1] for m in (opp_iv_modes or ['pvpoke'])}
    if _bait_axis_values == {'nobait'}:
        _bait_meta = ' | <b style="color:var(--title)">Bait: OFF</b>'
    else:
        _bait_meta = ''

    # The Play toggle (PLAN2 4.1 / P2; CRITIQUE2 F3). On a page that bakes
    # both policy tiers the header's policy entry is the page's one Play
    # control (id policy-sel: updateView and the W3 fallback read it), and
    # it opens on the play the analysis was computed on, which the line
    # under the header names. Identical tiers get a static sentence, no
    # select. A strat-only page names its play; a PvPoke-only page is
    # unchanged.
    _play_note = ''
    if _td:
        _play_default = parse_policy(page_analysis_mode)
        if tier_diff.no_difference(_td):
            _play_meta = (' | Strategy: PoGoDives and PvPoke strategies give '
                          'identical results on this page')
        else:
            _play_opts = ''.join(
                f'<option value="{_p}"'
                f'{" selected" if _p == _play_default else ""}>'
                f'{rendering.PLAY_LABELS[_p]}</option>'
                for _p in ('pogodives', 'pvpoke'))
            _play_meta = (f' | <label title="{rendering.PLAY_HELP}">Strategy: '
                          f'<select id="policy-sel" onchange="playChanged()">'
                          f'{_play_opts}</select></label>')
        # The strategy page's link, only when the page is on the site (as
        # the article link below: no dead link on a site without it).
        _strat_link = ''
        if (Path(html_path).resolve().parent.parent / 'articles'
                / STRAT_PAGE_SLUG / 'index.html').exists():
            _strat_link = (f' <a id="strat-page-link" href="../articles/'
                           f'{STRAT_PAGE_SLUG}/">What the PoGoDives '
                           'strategy is</a>.')
        _play_note = (
            '<p class="meta" id="play-note">Cards, tiers, builds and the '
            'written analysis on this page are computed on '
            f'{rendering.PLAY_COMPUTED_ON[_play_default]}, played by both '
            f'sides.{_strat_link}'
            '<span id="play-view-note"></span></p>\n')
    elif {parse_policy(m) for m in opp_iv_modes} == {'pogodives'}:
        _play_meta = (' | Strategy: '
                      f'{rendering.PLAY_NAMES["pogodives"]} (both sides)')
    else:
        _play_meta = ' | Policy: pvpoke_dp'

    # ---- User-collection support data ----
    # Built by the module-level build_collection_data() helper so the
    # league-capped maxLevel single-source is unit-testable without a
    # render (tests/test_collection_data.py).
    _collection_data = build_collection_data(
        species, league, shadow, tier_info, best_buddy)
    data_obj['collection'] = _collection_data

    # --- Build HTML ---
    plotly_tag = _plotly_script_tag(standalone, shared_plotly_dir, html_path)
    # Embed the equivalent CLI invocation as an HTML comment near the top so
    # `grep '<!-- CLI:' file.html` works for forensic comparison without
    # adding visible page chrome.
    cli_comment = ''
    if cli_args_str:
        from html import escape as _esc_cmt
        cli_comment = f'<!-- CLI: {_esc_cmt(cli_args_str)} -->\n'

    # Display-rename: focal species name in the title and H1 banner
    # goes through pretty_species so "Forretress (Shadow)" reads as
    # "Shadow Forretress", "Oinkologne" gets a "(Male)" suffix when
    # there's a Female sibling, etc. The internal `species` variable
    # stays in gamemaster format for any lookup. Shadow is tracked
    # via a separate flag; reconstruct the gamemaster-format name
    # before pretty_species so shadow-form dives render correctly.
    _species_for_display = f'{species} (Shadow)' if shadow else species
    species_pretty = apply_dive_title_override(pretty_species(_species_for_display))

    # Cup dives are mechanically the given league but labeled with the cup name
    # (keep-as-archive policy): the title/H1 read "<Cup> (<League> League)" so
    # no page silently presents as a bare open-league dive.
    # Shared with the dive card's header line (deep_dive_card) so the two
    # renderings of the same fact can't drift.
    from deep_dive_card import cup_label_and_snapshot as _cup_hdr
    _league_title, _snap_txt = _cup_hdr(
        cup_label, f'{league.title()} League',
        rankings_snapshot_date(league, cup=cup) if cup_label else None)

    # Prominent cup banner: the cup name + the rankings snapshot date, so a
    # reader landing on an ended cup's page isn't misled into thinking it's
    # live. It used to also promise the dive was "kept as a dated archive";
    # that was false (a recurring cup regenerates its dive in place) and was
    # removed 2026-08-31. Empty string for a normal league dive.
    _cup_banner_html = ''
    if cup_label:
        _cup_banner_html = (
            '<div style="background: var(--surface); '
            'border-left: 3px solid var(--accent); padding: 8px 12px; '
            'margin: 0 0 15px; border-radius: 2px; font-size: 13px; '
            'color: var(--text);">'
            f'<b>{cup_label}</b> &middot; {_snap_txt}. '
            'Limited-time cup meta - the cup may not be currently '
            'playable. Opponents '
            'use their cup movesets; meta ranks and the Top-N opponent '
            'filter reflect the cup rankings.</div>\n')

    html = f"""<!DOCTYPE html>
{cli_comment}<html {data_theme_attr()}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{theme_head_script()}
<title>{species_pretty} {_league_title} IV Dive</title>
{plotly_tag}
<style>{theme_css()}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         margin: 20px; background: var(--bg); color: var(--text); }}
  h1 {{ color: var(--title); }}
  .meta {{ color: var(--text-muted); font-size: 13px; margin-bottom: 15px; }}
  details.meta {{ cursor: pointer; }}
  details.meta summary {{ color: var(--text-muted); font-size: 13px; }}
  .controls {{ background: var(--surface); padding: 10px 14px; border-radius: 2px;
               margin-bottom: 15px; display: flex; gap: 18px; align-items: center;
               flex-wrap: wrap; }}
  .controls label {{ font-size: 13px; color: var(--text-muted); }}
  .controls select {{ background: var(--surface-2); color: var(--text); border: 1px solid var(--border-2);
                      padding: 4px 8px; border-radius: 2px; font-size: 13px; }}
  .plot-container {{ margin-bottom: 20px; }}
  .summary {{ background: var(--surface); padding: 12px; border-radius: 2px;
              margin-bottom: 20px; font-size: 13px; overflow-x: auto; }}
  .summary table {{ border-collapse: collapse; width: 100%; }}
  .summary th, .summary td {{ text-align: left; padding: 3px 8px;
                               border-bottom: 1px solid var(--border); }}
  .summary td {{ white-space: nowrap; }}
  .summary th {{ color: var(--title); white-space: normal; vertical-align: bottom; }}
  .tier-badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px;
                 font-size: 11px; font-weight: bold; }}
  .threshold-info {{ background: var(--surface); padding: 10px; border-radius: 2px;
                     margin-bottom: 15px; font-size: 13px; }}
  .threshold-info span {{ font-weight: bold; }}
  .methodology {{ color: var(--text-muted); font-size: 12px; max-width: 800px;
                  margin: 10px 0 30px 0; line-height: 1.6; }}
  details.collection-panel {{ background: var(--surface); padding: 10px 14px;
                              border-radius: 2px; margin-bottom: 15px; }}
  details.collection-panel > summary {{ cursor: pointer; color: var(--text);
                                         font-size: 13px; }}
  .collection-body {{ margin-top: 10px; }}
  .collection-instructions {{ font-size: 12px; color: var(--text-muted);
                              margin-bottom: 8px; line-height: 1.5; }}
  #collection-csv {{ width: 100%; background: var(--surface-2); color: var(--text);
                     border: 1px solid var(--border-2); border-radius: 2px;
                     padding: 6px 8px; font-size: 11px;
                     font-family: monospace; resize: vertical;
                     box-sizing: border-box; }}
  .collection-buttons {{ display: flex; gap: 8px; align-items: center;
                         margin-top: 8px; flex-wrap: wrap; }}
  .collection-buttons button {{ background: var(--surface-2); color: var(--text);
                                border: 1px solid var(--border-2); border-radius: 2px;
                                padding: 4px 10px; font-size: 12px;
                                cursor: pointer; }}
  .collection-buttons button:hover {{ background: var(--border-2); }}
  .collection-matches {{ margin-top: 12px; }}
  .collection-matches h5 {{ margin: 8px 0 4px 0; font-size: 12px;
                             color: var(--text); font-weight: 600; }}
  .collection-matches table {{ border-collapse: collapse; font-size: 11px;
                                color: var(--text); width: auto; }}
  .collection-matches th, .collection-matches td {{ padding: 2px 10px 2px 0;
                                                     text-align: left; }}
  /* Body cells stay on one line by default (keeps numeric columns tidy);
     headers wrap so long labels like "Top-Mirror CMP %" don't blow the
     column width out. Column widths are set by the body cells. */
  .collection-matches td {{ white-space: nowrap; }}
  .collection-matches th {{ color: var(--text-muted); font-weight: 500;
                             border-bottom: 1px solid var(--border);
                             white-space: normal;
                             vertical-align: bottom; }}
  /* Opt-in wrap class for prose-heavy columns (Slayer type, Also in).
     Applied via the extras 'cls' hint so only the targeted columns wrap.
     No word-break override so "Jirachi" stays "Jirachi", not "Jir\\nachi". */
  .collection-matches td.wrap {{ white-space: normal; max-width: 22em; }}
  .collection-matches tr.lucky td {{ color: var(--tie); }}
  .collection-matches tr.shadow td {{ color: var(--accent); }}
  .collection-matches td.rank {{ color: var(--accent); font-weight: 600; }}
  .collection-matches td.rank-sp {{ color: var(--text-muted); }}
  .collection-matches tr.matches-hidden-row {{ display: none; }}
  .matches-toggle-btn {{ background: var(--surface-2); color: var(--accent);
                         border: 1px solid var(--border-2); border-radius: 2px;
                         padding: 3px 10px; font-size: 11px; cursor: pointer;
                         margin: 4px 0 8px 0; }}
  .matches-toggle-btn:hover {{ background: var(--border-2); }}
  span.user-anchor-hits {{ font-size: 11px; font-style: italic;
                           margin-left: 6px; }}
  /* "Compare candidates" widget */
  .cmp-section {{ background:var(--surface); border:1px solid var(--border); border-radius:2px;
    padding:6px 16px 14px; margin:14px 0; }}
  .cmp-section.cmp-wide {{ width:96vw; max-width:1560px; position:relative;
    left:50%; transform:translateX(-50%); }}
  .cmp-summary {{ cursor:pointer; font-size:0.95rem; padding:6px 0; }}
  .cmp-note {{ font-size:0.78rem; color:var(--text-muted); font-weight:400; }}
  .cmp-entry {{ display:flex; flex-wrap:wrap; gap:7px; align-items:center;
    font-size:0.82rem; color:var(--text); margin:6px 0 4px; }}
  .cmp-entry input {{ width:46px; font-size:0.82rem; }}
  .cmp-entry button {{ font-size:0.78rem; padding:3px 10px; border-radius:2px;
    border:1px solid var(--border-2); background:var(--surface-2); color:var(--text); cursor:pointer; }}
  .cmp-entry button.cmp-clear {{ border-color:var(--loss); }}
  .cmp-cap {{ color:var(--text-muted); font-size:0.74rem; margin-left:4px; }}
  .cmp-status {{ font-size:0.74rem; }}
  .cmp-empty {{ font-size:0.82rem; color:var(--text-muted); margin:8px 2px; }}
  .cmp-cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr));
    gap:10px; margin:12px 0; }}
  .cmp-card {{ background:var(--surface-2); border:1px solid var(--border-2); border-radius:2px; padding:10px 12px; }}
  .cmp-iv {{ font-size:1.15rem; font-weight:800; color:var(--heading); display:flex;
    justify-content:space-between; align-items:center; }}
  .cmp-x {{ background:none; border:none; color:var(--text-muted); font-size:1.05rem; cursor:pointer;
    line-height:1; padding:0 2px; }}
  .cmp-x:hover {{ color:var(--loss); }}
  .cmp-sub {{ font-size:0.73rem; color:var(--text-muted); margin:2px 0 4px; }}
  .cmp-row {{ display:flex; justify-content:space-between; font-size:0.8rem;
    border-top:1px solid var(--border-2); padding:4px 0; }}
  .cmp-row b {{ color:var(--text); }}
  .cmp-good {{ color:var(--win); }} .cmp-mid {{ color:var(--tie); }} .cmp-bad {{ color:var(--loss); }}
  .cmp-pill {{ display:inline-block; font-size:0.68rem; padding:1px 7px; border-radius:4px;
    background:var(--surface-2); color:var(--energy); margin-top:6px; }}
  .cmp-pill-lose {{ color:var(--tie); }}
  /* Panels/table below are single-sourced (they are also emitted by the ML IV
     guide): rendering.CMP_PANEL_CSS, scripts/deep_dive_rendering.py. The dive
     adds no overrides -- its values ARE the shared ones. */
{rendering.CMP_PANEL_CSS}
  /* Section sidenav. Mirrors the ML IV-guide pages
     (scripts/render_iv_envelope_article.py): sticky side column at wide
     widths, horizontal bar at the top of the content below the 820px
     breakpoint. The .layout wrapper begins AFTER the dive card so the
     infographic stays the first content block; at narrow width the nav
     stacks under the card (it is the first child of .layout), never
     above it. */
  .dd-layout {{ display: flex; gap: 28px; align-items: flex-start; }}
  /* Compact sticky side-nav: short, readable labels (full phrase on hover via
     title=). Width HUGS the content (fit-content) instead of a fixed column, so
     the box is exactly as wide as its longest item (the header, or the
     best-buddy label when shown) + padding -- no dead space -- and reclaims the
     rest of the left gutter for the main content. max-width caps it defensively. */
  nav.dd-toc {{ position: sticky; top: 14px;
                flex: 0 0 auto; width: fit-content; max-width: 200px;
                font-size: 12px; line-height: 1.25; background: var(--surface);
                border-radius: 2px; padding: 9px 11px;
                max-height: calc(100vh - 28px); overflow-y: auto; }}
  nav.dd-toc strong {{ color: var(--title); display: block; margin-bottom: 5px;
                       font-size: 11px;
                       letter-spacing: .04em; }}
  nav.dd-toc a {{ display: block; color: var(--accent); padding: 1px 0;
                  text-decoration: none; }}
  nav.dd-toc a:hover {{ text-decoration: underline; }}
  /* Best-buddy toggle: a distinct separated block below the jump links. */
  .dd-toc-bb {{ margin-top: 8px; padding-top: 7px;
                border-top: 1px solid var(--border-2); }}
  .dd-toc-bb label {{ display: flex; flex-wrap: wrap; align-items: flex-start;
                      gap: 5px; cursor: pointer; font-size: 0.78rem;
                      color: var(--text); line-height: 1.3; }}
  .dd-toc-bb input {{ margin-top: 2px; }}
  .dd-toc-bb b {{ font-weight: 600; }}
  .dd-toc-bb-note {{ font-size: 0.78rem; color: var(--text-muted); }}
  .dd-toc-bb-noop {{ flex-basis: 100%; font-size: 0.72rem;
                     color: var(--text-muted); }}
  .dd-main {{ flex: 1; min-width: 0; }}
  @media (max-width: 820px) {{
    .dd-layout {{ flex-direction: column; }}
    /* In column mode width is the cross axis; align-items:flex-start (from
       the row-mode rule) would size .dd-main to its max-content width and
       overflow the viewport, so Plotly tracks an inflated container. Pin it
       to the container width so #plot and all Plotly SVGs follow the viewport. */
    .dd-main {{ width: 100%; }}
    /* Collapsed into the main column: span the FULL width (override the
       hug-content fit-content + max-width cap from the wide-mode rule, and use
       border-box so 100% + padding doesn't overflow), flow the links onto one
       row that wraps only when very skinny, and STICK to the top on scroll
       (top:0) so the section jumps stay reachable. align-items must be reset to
       stretch -- the wide-mode .dd-layout uses flex-start, which in a column
       flex would otherwise size the nav to its content instead of full width. */
    .dd-layout {{ align-items: stretch; }}
    nav.dd-toc {{ position: sticky; top: 0; z-index: 5;
                  flex: none; width: 100%; max-width: none;
                  box-sizing: border-box; max-height: none; overflow: visible;
                  display: flex; flex-wrap: wrap; gap: 2px 16px;
                  align-items: center; }}
    nav.dd-toc strong {{ width: 100%; margin-bottom: 2px; }}
    nav.dd-toc a {{ display: inline-block; padding: 2px 0; }}
    .dd-toc-bb {{ width: 100%; }}
  }}
</style>
</head>
<body>
{theme_picker_html()}
<h1>{species_pretty} - {_league_title} IV Dive</h1>
{_cup_banner_html}<p class="meta">Opponents: {opp_desc}
| Shield scenario(s): {shield_desc}{_play_meta}{_bait_meta}</p>
{_play_note}<!-- DIVE_CARD_SLOT -->
<!-- DD_LAYOUT_OPEN -->
"""

    # Form-change explainer near the top, for form-changing focal species
    # (Aegislash today). Keyed by focal speciesName; silent no-op otherwise.
    _fc_note = _FORM_CHANGE_NOTES.get(species)
    if _fc_note:
        html += _fc_note
    # Ultra League Minior (2026-10-25): the shell's battle level is not
    # pinned. PvPoke's UL formula (which we port) puts the shell at the top of
    # the level table for every Core in this dive (ours 52, PvPoke's 55), and
    # the three in-game readings taken 2026-10-25 (Core L15 / L25 / L28 ->
    # shell L24.5 / L37.5 / L46.0) fit that formula at one of the three
    # levels. docs/validations/2026-10-25_minior_ul_level_readings.md.
    if species == 'Minior (Core)' and league == 'ultra':
        html += _form_change_callout(
            '<b>Ultra League caveat.</b> Nobody has pinned the shell&#39;s '
            'battle level in Ultra League. This page uses PvPoke&#39;s level '
            'rule, which puts the shell at the top of the level table for '
            'every spread here (level 52 in our table, 55 in PvPoke&#39;s, a '
            'gap that alone changes about 4 cells in 10 against this pool). '
            'Three in-game readings from 2026-10-25 agree with that rule at '
            'one Core level out of three, so treat the shell phase on this '
            'page as unconfirmed. The Core phase, and the Minior (Core only) '
            'dive, are unaffected.')

    # Related article link (bidirectional link contract: docs/article_schema.md).
    # Gate emission on the built article dir EXISTING: a retired/deleted article
    # (built dir removed, but article_slug still baked in older replay blobs) must
    # not leave a dead ../articles/<slug>/ link on a blob re-render.
    # (oinkologne-cd-2026-05 retirement, 2026-06-25.)
    _articles_dir = (Path(html_path).resolve().parent.parent / 'articles' / article_slug) if article_slug else None
    if article_slug and _articles_dir.exists():
        _article_link = f'../articles/{article_slug}/'
        _article_meta = _articles_dir / 'meta.toml'
        if _article_meta.exists():
            import tomllib as _tl
            with open(_article_meta, 'rb') as _f:
                _am = _tl.load(_f)
            _article_title = _am.get('title', 'Community Day Article')
            _authorship = _am.get('authorship', 'auto')
        else:
            _article_title = f'{species} Community Day Article'
            _authorship = 'auto'
        # Label and color match the article's authorship level
        if _authorship == 'expert':
            _link_label = 'Expert Analysis'
            _border_color = 'var(--callout-expert)'  # gold
        elif _authorship == 'both':
            _link_label = 'Analysis'
            _border_color = 'var(--callout-both)'  # green
        else:
            _link_label = 'Related Article'
            _border_color = 'var(--callout-auto)'  # blue
        html += (
            '<div style="background:var(--callout-bg);color:var(--callout-fg);'
            'padding:12px 16px;border-radius:0;'
            f'margin:10px 0;border:1px solid {_border_color}">'
            f'{_link_label}: <a href="{_article_link}">{_article_title}</a>'
            '</div>\n'
        )

    # Opponent list
    if opponent_names:
        html += '<details class="meta"><summary>Opponent list '
        html += f'({len(opponent_names)} mons)</summary><p style="margin:4px 0 8px 12px">'
        html += ', '.join(opponent_names)
        html += '</p></details>\n'

    # Species narrative (Shape 2 migration): free-form expert-authored
    # prose sourced from thresholds/<species>.toml's
    # [Species.intro] / [Species.meta_role] / [Species.verdict] blocks.
    # Renders above the dashboard so a reader gets the "why should I
    # care" before the interactive scatter (RyanSwag-style). Silent
    # no-op when no blocks are populated - most species today.
    if species_narrative:
        html += rendering.render_species_narrative(species_narrative)

    # Threshold info folded into controls (legend shows tier name + desc)
    # No separate threshold-info box needed - graph legend has full detail

    # Best-buddy / L51 toggle -- rendered into the page sidenav (built farther
    # below) so it stays reachable while scrolled down. When best-buddy is a
    # no-op for this species/league, the nav shows the explanatory note instead.
    # setBestBuddyLevel() lives in deep_dive_engine.js. ``_bb_nav_ctrl`` is
    # injected into ``_nav_html``.
    _bb_nav_ctrl = ''
    if _bb_active:
        from html import escape as _bb_esc  # noqa: F401
        _bb_alt = best_buddy.get('alt_cap')
        _bb_checked = (' checked'
                       if int(best_buddy.get('default_display') or 0) == int(_bb_alt)
                       else '')
        # The toggle renders on every GL/UL dive for a consistent UI. When
        # best-buddy provably changes nothing for this mon (_bb_noop), toggling
        # is a true no-op; we say so in the title + a small hint so it reads as
        # honest (not a dead affordance).
        _bb_is_noop = bool(best_buddy.get('noop'))
        _bb_title = (
            "Best-buddy (+1 level) doesn't change any spread for this mon -- "
            "every IV is already CP-capped below L%g, so toggling is a no-op."
            % _bb_alt
            if _bb_is_noop else
            "Recompute the whole dive as if this mon were your best buddy "
            "(+1 level).")
        _bb_hint = (' <span class="dd-toc-bb-noop">(no change for this mon)</span>'
                    if _bb_is_noop else '')
        _bb_nav_ctrl = (
            '<div class="dd-toc-bb">\n'
            f'  <label title="{_bb_esc(_bb_title)}"><input type="checkbox" '
            'id="dd-bb-toggle" '
            'onchange="setBestBuddyLevel(this.checked ? \'51\' : \'50\')"'
            f'{_bb_checked}> <b>Allow best-buddy (L{_bb_alt:g})</b>{_bb_hint}'
            '</label>\n'
            '</div>\n')
    elif best_buddy and best_buddy.get('note'):
        from html import escape as _bb_esc
        _bb_nav_ctrl = (
            '<div class="dd-toc-bb dd-toc-bb-note">'
            f'{_bb_esc(best_buddy["note"])}</div>\n')

    # "Which one to build?" -- the build brief, collapsed, directly above the
    # scatter controls (docs/expert_verdict_plan.md; the placement is
    # Michael's 2026-09-13 decision). Pre-rendered by the caller because the
    # brief is computed from the replay blob, which this function never sees.
    if which_build_html:
        # A marker, not the section: when best buddy is active the section is
        # rendered at BOTH levels and the pair is assembled farther down,
        # beside the level bodies that supply each half's clusters.
        html += '<!-- WHICH_BUILD_SLOT -->'

    # "Matchup clusters" -- round 9 (Michael's 2026-09-19 decision (b)): no
    # longer a section of its own. The slot it fills is emitted INSIDE the
    # "Which one to build?" section, in its "Why these regions" expander
    # (deep_dive_which_build.CLUSTERS_SLOT), so the content lands there and
    # the page's top level carries one collapsible instead of two. The
    # fallback below keeps a page with no build brief (no replay blob) from
    # losing the clusters entirely.
    if not which_build_html:
        html += '<!-- MATCHUP_CLUSTERS_SLOT -->'

    # Controls
    # The Build-criteria presets this page's section actually produced, in
    # the preset table's own order. Empty when there is no section, or when
    # the section rendered but compute_builds failed: the knob and the
    # weighted Shields entry both hang off this, never off "a section exists".
    _live_presets = [k for k, _l, _s, _t in _build_presets()
                     if k in set(which_build_presets or ())]
    html += '<div class="controls" id="dd-scatter">\n'
    if split_info is not None:
        # URL-navigating dropdown: onchange jumps to a sibling HTML file
        # for the selected moveset. Uses a distinct id ('moveset-nav-sel')
        # so the engine's updateView() - which looks up 'moveset-sel' and
        # parseInt()'s its value - stays quiet and leaves state.movesetIdx
        # at its default (0, the current-file moveset). The CSV paste-box
        # state lives in this page's DOM and is lost on navigation; we
        # flag that inline next to the selector rather than trying to
        # persist it across files.
        cur = split_info['current']
        html += '  <label>Moveset: <select id="moveset-nav-sel" onchange="if(this.value)window.location.href=this.value+window.location.hash">\n'
        for fi, finfo in enumerate(split_info['files']):
            sel = ' selected' if fi == cur else ''
            html += (f'    <option value="{finfo["url"]}"{sel}>'
                     f'{finfo["pretty_label"]}</option>\n')
        html += '  </select></label>\n'
        html += ('  <span style="font-size:11px;color:var(--text-muted)">'
                 'Switching movesets reloads the page; pasted CSV will need to be re-loaded.'
                 '</span>\n')
    elif len(moveset_data) > 1:
        html += '  <label>Moveset: <select id="moveset-sel" onchange="updateView()">\n'
        for mi, md in enumerate(moveset_data):
            ref_tag = ' (reference)' if mi == reference_idx else ''
            html += f'    <option value="{mi}">{_pretty_moveset(md["label"])}{ref_tag}</option>\n'
        html += '  </select></label>\n'

    if n_scenarios > 1:
        html += '  <label>Shields: <select id="scenario-sel" onchange="updateView()">\n'
        # 'avg' is the unchanged all-nine-equal entry, renamed so the second
        # entry below cannot be read as the same thing: the weighted one
        # follows the page's Build criteria preset, this one never moves.
        html += '    <option value="avg">All (equal weight)</option>\n'
        html += _wbavg_option(_live_presets)
        for si, scen in enumerate(shield_scenarios):
            sel = ' selected' if n_scenarios == 1 else ''
            html += (f'    <option value="{si}"{sel}>'
                     f'{scenario_label(scen)}</option>\n')
        html += '  </select></label>\n'
        html += _build_criteria_select(_live_presets)

    if len(opp_iv_modes) > 1:
        _base_modes = list(dict.fromkeys(
            parse_mode(m)[0] for m in opp_iv_modes))
        _has_bait_axis = ('nobait' in _bait_axis_values
                          and 'bait' in _bait_axis_values)
        _has_oppiv_axis = len(_base_modes) > 1
        if _has_oppiv_axis:
            html += ('  <label>Opponent IVs: '
                     '<select id="oppiv-sel" onchange="updateView()">\n')
            _oppiv_labels = {'pvpoke': 'PvPoke Defaults',
                             'rank1': 'Rank 1'}
            for base in _base_modes:
                lbl = _oppiv_labels.get(base, base)
                html += f'    <option value="{base}">{lbl}</option>\n'
            html += '  </select></label>\n'
        if _has_bait_axis:
            html += ('  <label>Bait: '
                     '<select id="bait-sel" onchange="updateView()">\n')
            html += '    <option value="bait">Selective</option>\n'
            html += '    <option value="nobait">Never</option>\n'
            html += '  </select></label>\n'
        # The policy axis is the header's Play toggle (above), not a
        # control here (PLAN2 4.1).
        _energy_values = sorted({parse_energy(m) for m in opp_iv_modes})
        if len(_energy_values) > 1:
            html += ('  <label>Energy lead: '
                     '<select id="energy-sel" onchange="updateView()">\n')
            for _ev in _energy_values:
                if _ev == 0:
                    _ev_label = 'None (cold start)'
                else:
                    _ev_label = (f'+{_ev} fast move'
                                 f'{"s" if _ev > 1 else ""}')
                html += f'    <option value="{_ev}">{_ev_label}</option>\n'
            html += '  </select></label>\n'
    if len(y_axis_modes) > 1:
        html += '  <label>Y-axis: <select id="yaxis-sel" onchange="updateView()">\n'
        for ym in y_axis_modes:
            html += f'    <option value="{ym["id"]}">{ym["label"]}</option>\n'
        html += '  </select></label>\n'
    html += '  <label>Color: <select id="color-sel" onchange="updateView()">\n'
    html += '    <option value="threshold">Threshold tiers</option>\n'
    html += '    <option value="hp">HP</option>\n'
    html += '    <option value="def">Defense</option>\n'
    html += '    <option value="atk">Attack</option>\n'
    html += '    <option value="score">Score</option>\n'
    # Cluster labels are baked per-section (moveset 0, default opp-IV
    # mode) by deep_dive_matchup_clusters; the engine falls back to a
    # neutral trace with a legend note on any other moveset/mode.
    html += '    <option value="cluster">Matchup cluster</option>\n'
    html += '  </select></label>\n'
    # Anchor IVs overlay mode: 'filled' is the shipped subdued cyan blob;
    # 'outline' swaps fill for ring markers so the envelope edge reads
    # clearly and named-category traces riding the top/bottom show up
    # against it instead of fighting the fill.
    html += '  <label>Anchors: <select id="anchor-display-sel" onchange="updateView()">\n'
    html += '    <option value="filled">Filled</option>\n'
    html += '    <option value="outline">Outline</option>\n'
    html += '  </select></label>\n'
    # (Highlight IVs input lives directly below the plot, right-aligned
    # under the legend, so the user's eye doesn't jump from the plot
    # back up to the control strip to pin a specific IV.)
    # (Top-IVs table controls live next to the table itself - see the
    # control strip rendered just before <div id="summary"> below.)
    html += _build_criteria_note(_live_presets)
    if thresholds:
        html += '  <span style="font-size:11px;color:var(--text-muted);margin-left:8px">Threshold tiers (e.g. GH Great / GH Good) are expert stat-cutoff regions defined in <a href="#dd-threshold-tiers" style="color:var(--accent)">Threshold Tiers</a> below. Hover legend to isolate; click to lock.</span>\n'
    html += '</div>\n'

    # ---- Opponent filter panel (client-side subset selector) ----
    # A collapsible, scrollable checkbox list of every opponent, populated by
    # initOppFilter() in the engine JS (ordered by meta rank, unranked last).
    # All-checked by default, so a shipped page's default view is byte-identical
    # in behavior to before this feature. Checking a subset recomputes the
    # scatter / Top-IVs table / histograms over just those opponents; the banner
    # below appears on any partial selection to keep the full-pool sections
    # (card, tiers, Top Picks, narrative) honestly labeled. Convenience buttons
    # select the PvPoke top-10/20/50 by embedded DATA.oppMetaRank.
    html += '<details id="opp-filter-panel" style="margin:6px 0;border:1px solid var(--border);border-radius:4px;padding:6px 10px">\n'
    html += '  <summary style="cursor:pointer;font-size:13px"><b>Filter opponents</b> <span id="opp-filter-summary" style="font-size:11px;color:var(--text-muted)">(all shown)</span></summary>\n'
    html += '  <div style="margin-top:8px">\n'
    html += '    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px">\n'
    html += '      <button type="button" onclick="oppFilterAll()">All</button>\n'
    html += '      <button type="button" onclick="oppFilterNone()">None</button>\n'
    html += '      <button type="button" onclick="oppFilterTopN(10)">Top 10</button>\n'
    html += '      <button type="button" onclick="oppFilterTopN(20)">Top 20</button>\n'
    html += '      <button type="button" onclick="oppFilterTopN(50)">Top 50</button>\n'
    html += '    </div>\n'
    html += ('    <div id="opp-filter-list" style="max-height:220px;overflow-y:auto;'
             'display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));'
             'gap:2px 12px;padding:6px;border:1px solid var(--border);border-radius:4px"></div>\n')
    html += '  </div>\n'
    html += '</details>\n'
    html += ('<div id="opp-filter-banner" style="display:none;margin:8px 0;padding:8px 12px;'
             'border-radius:4px;background:rgba(210,160,40,0.15);'
             'border:1px solid rgba(210,160,40,0.6);font-size:13px;line-height:1.4"></div>\n')

    # "Your collection" paste-box. Hidden (display:none) until DOMContentLoaded
    # - the engine JS reveals it only if DATA.collection was populated
    # (i.e. the dive species was found in the gamemaster). Privacy note
    # reinforces that no upload happens; the textarea + FileReader both
    # run fully client-side.
    if _collection_data is not None:
        html += (
            '<details id="collection-panel" class="collection-panel" open>\n'
            '  <summary><b>Check my collection</b> '
            '<span style="font-size:11px;color:var(--text-muted)">'
            '- Your collection stays in your browser; nothing is uploaded.'
            '</span></summary>\n'
            '  <div class="collection-body">\n'
            '    <div class="collection-instructions">\n'
            '      Paste your Poke Genie CSV export below, or click '
            '<b>Choose file\u2026</b> to load one from disk. '
            'You\u2019ll see which of your '
            f'{species}{"s" if not species.endswith("s") else ""} '
            '(and pre-evolutions) qualify for each tier, overlaid on the '
            'scatter plot.\n'
            '    </div>\n'
            + _mega_cap_note(species, league) +
            '    <textarea id="collection-csv" rows="4" '
            'placeholder="Paste CSV here (first row: Name,Form,CP,...)"></textarea>\n'
            '    <div class="collection-buttons">\n'
            '      <button id="collection-load-btn" type="button">Load</button>\n'
            '      <button id="collection-file-btn" type="button">Choose file\u2026</button>\n'
            '      <input id="collection-file-input" type="file" accept=".csv,text/csv" '
            'style="display:none">\n'
            '      <button id="collection-clear-btn" type="button">Clear</button>\n'
            '      <label style="font-size:12px;color:var(--text-muted)">'
            '<input type="checkbox" id="collection-only-chk"> Show only my mons'
            '</label>\n'
            '      <span id="collection-status" '
            'style="font-size:12px;color:var(--text-muted);margin-left:6px"></span>\n'
            '    </div>\n'
            '    <div class="collection-manual" '
            'style="margin-top:10px;border-top:1px solid var(--border-2);padding-top:10px">\n'
            '      <div style="font-size:12px;color:var(--text-muted);margin-bottom:6px">\n'
            '        <b>Or enter one at a time</b> - Atk/Def/HP IVs (0-15), '
            'level, shadow flag. Same format as PvPoke / PvPIVs.\n'
            '      </div>\n'
            '      <div style="display:flex;flex-wrap:wrap;gap:8px;'
            'align-items:center;font-size:12px">\n'
            '        <label>Species <select id="manual-species" '
            'style="font-size:12px"></select></label>\n'
            '        <label>Atk <input id="manual-atk" type="number" '
            'min="0" max="15" value="0" style="width:48px"></label>\n'
            '        <label>Def <input id="manual-def" type="number" '
            'min="0" max="15" value="15" style="width:48px"></label>\n'
            '        <label>HP <input id="manual-hp" type="number" '
            'min="0" max="15" value="15" style="width:48px"></label>\n'
            '        <label>Level <input id="manual-level" type="number" '
            'min="1" max="51" step="0.5" placeholder="current" '
            'title="Current level, optional. Blank = the highest level under '
            'this league\'s cap, which is what the page assumes." '
            'style="width:64px"></label>\n'
            '        <label><input id="manual-shadow" type="checkbox"> '
            'Shadow</label>\n'
            '        <button id="manual-add-btn" type="button">Add</button>\n'
            '      </div>\n'
            '      <div id="manual-list" '
            'style="margin-top:6px;font-size:12px;color:var(--text)"></div>\n'
            '    </div>\n'
            '    <div id="collection-matches" class="collection-matches"></div>\n'
            '  </div>\n'
            '</details>\n'
        )
    else:
        # No collection data: the focal isn't matchable yet (a shadow /
        # pre-release / constructed focal whose gamemaster key carries no
        # rank lookup). Emit a one-line placeholder so the section doesn't
        # silently vanish - readers know the paste-box returns post-release.
        html += (
            '<div id="collection-panel" class="collection-panel" '
            'style="padding:10px 14px">\n'
            f'  <b>Check my collection</b> <span style="font-size:12px;'
            f'color:var(--text-muted)">- Collection check returns once {species_pretty} '
            'is ranked (post-release).</span>\n'
            '</div>\n'
        )

    # "Compare candidates" widget -- a separate, bounded N-way comparison of
    # focal IV spreads YOU enter (manual; no auto "top N"). Small until used;
    # breaks out toward full-bleed as candidates accumulate (JS adds .cmp-wide).
    # All compute is client-side off the embedded grid (no new sims). Always
    # emitted -- it only needs DATA.iv* + the score grid, which every dive has.
    #
    # INTENTIONAL UI divergence from the ML IV-guides: this dive widget uses
    # per-stat Atk/Def/HP + Lvl spinners (the dive sweeps a real level range and
    # the focal can be shadow, so a candidate needs a level), while the guide's
    # "Check my IVs" box (render_iv_envelope_article.py) is a comma-separated
    # paste-box -- a guide is fixed L50/L51 Master with no shadow toggle, so
    # there is nothing per-candidate to twiddle. Both feed the SAME shared
    # cmp_panels.js flip/margin panels; only the input affordance differs.
    html += (
        '<details id="cmp-section" class="cmp-section" open>\n'
        '  <summary class="cmp-summary"><b>Compare candidates</b> '
        '<span class="cmp-note">- up to 7 of your IV spreads, side by '
        'side: wins, mirror, and the close calls that decide the build</span>'
        '</summary>\n'
        '  <div class="cmp-entry">\n'
        '    <b style="color:var(--accent)">Add a spread:</b>\n'
        '    Atk <input id="cmp-a" type="number" min="0" max="15" value="15">\n'
        '    Def <input id="cmp-d" type="number" min="0" max="15" value="15">\n'
        '    HP <input id="cmp-s" type="number" min="0" max="15" value="15">\n'
        '    <button id="cmp-add" type="button">+ Add</button>\n'
        '    <button type="button" class="cmp-clear" onclick="cmpClear()">'
        'Clear all</button>\n'
        '    <span id="cmp-cap" class="cmp-cap">0 / 7 added</span>\n'
        '    <span id="cmp-status" class="cmp-status"></span>\n'
        '  </div>\n'
        '  <div id="cmp-body"></div>\n'
        '</details>\n'
    )

    # Plot first, then summary table below
    html += '<div id="plot" class="plot-container" style="height:550px;"></div>\n'
    # Highlight-IVs strip, right-aligned directly below the plot so it
    # sits under the legend column visually. Enter applies, Escape
    # clears (keydown handler on the input); buttons are mouse-friendly
    # fallbacks. Accepts a comma-separated list of triples in "a/d/s"
    # form (also "-" or whitespace separated). Matching IVs render as
    # red diamonds on top and the rest of the plot dims to ~30% opacity.
    # Orthogonal to the collection paste-box - this is an ad-hoc "pin
    # these to the plot" tool, not a persistent user collection.
    html += (
        '<div class="highlight-strip" '
        'style="display:flex;justify-content:flex-end;align-items:center;'
        'gap:4px;margin:6px 20px 0 0;font-size:12px;color:var(--text)">\n'
    )
    # (The all-scenarios small-multiples toggle used to live here, left-
    # aligned in this strip, with its 3x3 grid below it. Round 7 moved it
    # into the Matchup clusters section; round 9 merged that grid with the
    # "Which one to build?" section's own into ONE grid, which is now the
    # third tab of that section's one figure --
    # deep_dive_which_build.plotbox_html + deep_dive_engine.js `_wbAllScen`,
    # parameterised by a Y mode and a colour mode. The old ids
    # (#allscen-toggle, #allscen-grid), the checkbox and
    # `_allscen_figure` are all deleted.)
    html += (
        '  <label style="display:flex;align-items:center;gap:4px">'
        'Highlight IVs: '
        '<input id="highlight-input" type="text" '
        'placeholder="e.g. 15/11/11, 15/14/8" '
        'style="width:200px;font-size:12px" '
        'onkeydown="if(event.key===\'Enter\'){applyHighlight();event.preventDefault();} '
        'else if(event.key===\'Escape\'){clearHighlight();event.preventDefault();}">'
        '</label>\n'
        '  <button type="button" onclick="applyHighlight()" '
        'style="font-size:11px;padding:2px 8px">Apply</button>\n'
        '  <button type="button" onclick="clearHighlight()" '
        'style="font-size:11px;padding:2px 8px">Clear</button>\n'
        '  <span id="highlight-status" '
        'style="font-size:11px;color:var(--text-muted);margin-left:8px"></span>\n'
        '</div>\n'
    )
    # Top-IVs table controls. Sit immediately above the table they
    # affect (the #summary div). The "Sort by" UX is column-header
    # clicks (see _summarySortClick in deep_dive_engine.js); only the
    # row-count selector lives here.
    html += '<div class="summary-controls" style="margin:10px 0 4px 0;font-size:0.9rem;color:var(--text)">\n'
    html += '  <b style="color:var(--accent)">Top IVs</b>\n'
    html += '  <label style="margin-left:12px">Rows: <select id="summary-n-sel" onchange="updateSummaryTable()">\n'
    html += '    <option value="10">10</option>\n'
    html += '    <option value="25">25</option>\n'
    html += '    <option value="50">50</option>\n'
    html += '    <option value="100">100</option>\n'
    html += '  </select></label>\n'
    html += ('  <span style="margin-left:10px;font-size:11px;color:var(--text-muted)">'
             "Ranked by this dive's battle simulation (not fetched from "
             'PvPoke). Click any column header to sort.</span>\n')
    html += '</div>\n'
    html += '<div id="summary" class="summary"></div>\n'

    # Methodology footer
    html += '<div id="methodology" class="methodology"></div>\n'

    # Battle-rating histogram. One block per moveset, but only the
    # active moveset is visible at any time (mirrors the narrative-zone
    # display-swap at dd-narrative-moveset). Bins the reference IV's
    # per-matchup scores (opponent x scenario, under the active
    # Shields/Opponent-IVs/Bait state) so the shape is comparable to
    # PvPoke's multi-battle histogram. Anchor ids (`histogram-<slug>`)
    # stay per-moveset so articles can deep-link, and a small hook on
    # page load switches the moveset dropdown to the anchored moveset.
    html += ('<section class="histogram-section" '
             'style="margin:20px 0">\n')
    html += ('<h3 style="color:var(--accent-2);margin:0 0 6px 0;'
             'font-size:1.0rem">Battle-Rating Distribution</h3>\n')
    html += ('<p style="font-size:12px;color:var(--text-muted);margin:0 0 10px 0">'
             'Per-matchup battle-rating distribution for the reference '
             'IV (PvPoke default or Rank 1, matching the Opponent-IVs '
             'dropdown) across the opponent pool, under the currently-'
             'selected Shields / Opponent-IVs / Bait.</p>\n')
    for _mi, _md in enumerate(moveset_data):
        _slug = _moveset_slug(_md['label'])
        _pretty = _pretty_moveset(_md['label'])
        _vis = 'block' if _mi == 0 else 'none'
        # max-width keeps the plot from stretching across the full page
        # on wide monitors - narrower histograms read better and match
        # PvPoke's visual density.
        html += (
            f'<div id="histogram-{_slug}" class="dd-histogram-moveset" '
            f'data-moveset="{_mi}" data-moveset-slug="{_slug}" '
            f'style="display:{_vis};scroll-margin-top:20px;'
            'max-width:600px;margin:0 auto">\n'
            f'  <div style="text-align:center;color:var(--text);'
            f'margin:0 0 4px 0;font-size:0.9rem">{_pretty}</div>\n'
            f'  <div class="dd-histogram-plot" '
            'style="height:260px"></div>\n'
            f'  <div class="dd-histogram-caption" '
            'style="text-align:center;margin:6px 0 0 0;font-size:12px;'
            'color:var(--text)"></div>\n'
            '</div>\n'
        )
    html += '</section>\n'

    # Pre-compute moveset 0's narrative so we know its flavor names
    # before render_threshold_tier_cards emits the tier-card badges.
    # Historically the rename ran *after* the analysis render, so the
    # tier cards showed the auto-derived name ("Lapras Atk") while the
    # Plotly legend showed the flavor name ("Lapras Slayer"); this
    # pre-compute unifies both surfaces on the flavor name. The output
    # is cached for reuse in the per-moveset narrative loop below so we
    # don't double-render moveset 0.
    scenarios_list = [tuple(s) for s in data_obj['scenarios']]
    _resolved_anchors = None
    if slayer_iter_result:
        _resolved_anchors = slayer_iter_result.get('resolved_anchors') or None
    # Shadow focal: strip expert-source attribution from any resolved anchor
    # unless the registry carries thresholds authored for "<Species> (Shadow)".
    # A shadow / constructed focal that resolved its anchors against the
    # non-shadow base species' registry (e.g. the auto-discover bug, or an old
    # replay blob baked before the fix) inherits that base species'
    # gobattlekit-default expert credit (HomeSliceHenry / SwagTips). The
    # anchors' numeric thresholds are still valid shadow-form sims, so we keep
    # them - but demote them to the simulation zone by clearing the false
    # attribution, so the Expert Analysis header never credits those experts
    # with an unreleased mon. Legitimately shadow-authored anchors (registry
    # has the "<Species> (Shadow)" key) keep their sources.
    if shadow and _resolved_anchors:
        _has_shadow_authored = (
            threshold_registry is not None
            and threshold_registry.species(f'{species} (Shadow)') is not None
        )
        if not _has_shadow_authored:
            for _a in _resolved_anchors:
                if getattr(_a, 'source', None):
                    _a.source = ''
    import time as _time
    import deep_dive_card as _ddcard

    def _render_level_body(dobj, sarr, *, write_card_out, robust_max_level,
                           base_scores, base_info, builds_pinned=False,
                           card_builds=None):
        """Render one level's prose sections + dive card from
        (data_obj, score_arrays). Mutates ``dobj`` (narrative flavors / tier
        renames, pops _cardCtx). Returns
        ``(results_html, analysis_html, card_section, analysis_css, sink)``.
        The caller decides what to do with the css/sink and how to inject the
        card -- the level-default pass keeps the historical behavior; the
        best-buddy pass goes into a <template> for the toggle. ``write_card_out``
        gates the standalone --card-out file (level-default only);
        ``robust_max_level`` is the focal cap for the opponent-IV robustness
        sim (None = league default; the alt cap for the L51 card)."""
        _n0 = _time.time()
        # One memo per pass: moveset 0's narrative and analysis share their
        # aggregator and boundary results through it (render._pass_memo_get).
        pass_memo = {}
        ms0_nar, ms0_flavors = _generate_narrative_for_moveset(
            dobj, sarr, 0, scenarios_list, opponent_names or [],
            tier_modes,
            has_toml_tiers, resolved_anchors=_resolved_anchors,
            species=species, focal_shadow=shadow, pass_memo=pass_memo)
        logger.info(f"  Moveset 0 narrative (pre-render for rename) in "
                    f"{_time.time() - _n0:.1f}s")
        sink = {}
        mc_sink = {}
        a_css, r_html, an_html = generate_analysis_sections(
            dobj, sarr, 0, page_analysis_mode, shield_scenarios,
            opponent_names,
            slayer_iter_result=slayer_iter_result, has_toml_tiers=has_toml_tiers,
            anchor_passing_sink=sink, threshold_registry=threshold_registry,
            moveset0_flavors_for_rename=ms0_flavors, focal_shadow=shadow,
            scores_base_arrays=base_scores, base_form_info=base_info,
            # Each pass gets ITS OWN level's spreads, because each pass now
            # renders its own level's "Which one to build?" section (the
            # 2026-09-20 pre-dive grid, lens 5: a toggled page used to show
            # L51 clusters under an L50 headline). ``builds_pinned`` prints
            # the card's "pinned to the league cap" note and is therefore
            # only set when the L51 section did NOT compute -- the card must
            # never quietly show spreads from a level the section below it
            # is not about. Passing None here instead left the RETIRED
            # stat-extreme poles ("MATCHUP HUNTER" / "MAX BULK") as the
            # best-buddy card, above an L50 builds section, with none of the
            # guarantee lines (2026-09-16 round-3 review).
            card_builds=(which_build_cards if card_builds is None
                         else card_builds),
            card_builds_pinned=builds_pinned,
            # Round 7: the Matchup clusters section comes back HERE instead
            # of inside an_html, so this function's caller can drop it into
            # the slot above the scatter controls.
            clusters_sink=mc_sink, pass_memo=pass_memo)
        if split_info is not None:
            _expected = f"Moveset: {_pretty_moveset(dobj['movesets'][0]['label'])}"
            assert _expected in r_html, (
                f"split-mode analysis subheader mismatch: expected '{_expected}' "
                f"in the Deep Dive Results section of {html_path}")
        # Stash the anchor-passing sets on dobj here (before narratives /
        # pasteTiers) so the embedded DATA key order matches the historical
        # single-pass layout exactly.
        dobj['anchorFlipSets'] = sink
        # Per-moveset narrative zones (moveset 0 reuses the pre-render).
        nblocks = []
        n_ms = len(dobj.get('movesets', [{}]))
        for mi in range(n_ms):
            if mi == 0:
                nh = ms0_nar
            else:
                nh, _ = _generate_narrative_for_moveset(
                    dobj, sarr, mi, scenarios_list, opponent_names or [],
                    tier_modes,
                    has_toml_tiers, resolved_anchors=None,
                    species=species, focal_shadow=shadow)
            if nh:
                vis = 'block' if mi == 0 else 'none'
                nblocks.append(
                    f'<div class="dd-narrative-moveset" data-moveset="{mi}" '
                    f'style="display:{vis}">\n{nh}\n</div>')
        if ms0_flavors and 'tiers' in dobj:
            _rename_plotly_tiers(dobj, ms0_flavors)
        if ms0_flavors:
            _promote_flavors_to_paste_tiers(dobj, ms0_flavors)
        if nblocks:
            nc = '\n'.join(nblocks)
            if '<!-- NARRATIVE_ZONE_PLACEHOLDER -->' in r_html:
                r_html = r_html.replace('<!-- NARRATIVE_ZONE_PLACEHOLDER -->', nc, 1)
            else:
                _sm = '<div class="dd-sim-zone">'
                if _sm in r_html:
                    r_html = r_html.replace(_sm, nc + _sm, 1)
        # Dive card from the analysis context stashed on dobj.
        cctx = dobj.pop('_cardCtx', None)
        card_section = ''
        if cctx is not None:
            try:
                _mon = find_pokemon_entry(species)
                _types = parse_types(_mon) if _mon else []
                _sprite = sprite_data_uri(species, shadow=shadow,
                                          warn=logger.warning)
            except Exception as _e:  # noqa: BLE001
                logger.warning(f"  dive card: type/sprite lookup failed ({_e})")
                _types, _sprite = [], None
            _is_landing = split_info is None or split_info.get('current', 0) == 0
            _robust = None
            if card_out_path and _is_landing and dobj.get('movesets'):
                _ri = cctx['rec_idx']
                _label = dobj['movesets'][0].get('label', '')
                if ' / ' in _label:
                    _ff, _cc = _label.split(' / ', 1)
                    logger.info("  dive card: computing opponent-IV robustness "
                                f"(top-{card_robust_k}, {len(shield_scenarios)} "
                                "shield scenarios)...")
                    _robust = _compute_card_robustness(
                        species, _ff.strip(),
                        [c.strip() for c in _cc.split(',')], shadow,
                        (dobj['ivA'][_ri], dobj['ivD'][_ri], dobj['ivS'][_ri]),
                        league, opponent_names or [], shield_scenarios,
                        opp_movesets=opp_movesets, k=card_robust_k,
                        mechanics=mechanics, focal_max_level=robust_max_level,
                        policy_tier=parse_policy(page_analysis_mode))
            _cm = _ddcard.build_card_model(
                dobj, cctx, types=_types, shadow=shadow,
                robust_winrate=_robust, sprite_uri=_sprite,
                has_author_notes=rendering.narrative_has_human_content(
                    species_narrative))
            card_section = _ddcard.render_card_html(_cm, standalone=False)
            if write_card_out and card_out_path and _is_landing:
                try:
                    _co = os.path.abspath(card_out_path)
                    os.makedirs(os.path.dirname(_co) or '.', exist_ok=True)
                    with open(_co, 'w') as _f:
                        _f.write(_ddcard.render_card_html(_cm, standalone=True))
                    logger.info(f"  Dive card written to {card_out_path}")
                except OSError as _e:  # noqa: BLE001
                    logger.warning(f"  dive card: could not write "
                                   f"{card_out_path}: {_e}")
        return (r_html, an_html, card_section, a_css, sink,
                mc_sink.get('html', ''))

    # Snapshot a CLEAN L51 data_obj + score arrays BEFORE the level-default
    # pass mutates data_obj (tier renames, pasteTiers, _cardCtx). Done here so
    # the L51 prose runs on the original tiers, not the renamed ones.
    import copy as _copy
    # The best-buddy (L51) render pass runs only when best buddy is ACTIVE and
    # NOT a no-op. On a no-op dive (every IV CP-capped below the alt cap) the
    # L51 grids are aliases of the L50 grids, so the second pass re-rendered
    # the same fight with renumbered ids plus a misleading "builds pinned to
    # the league cap" card note, at ~30 s per page (~4.6 h per full bake,
    # docs/perf/2026-09-25_bake_attribution_and_cruft_scout.md R3). Michael's
    # 2026-09-25 decision (Q3): skip the pass and ship no L51 <template>s.
    # The hosts stay (unstyled wrappers) and the sidenav toggle stays (the
    # consistent-UI decision of 2026-06-28, with its "no change for this mon"
    # hint): _bbInitHost skips a host with no template, so the toggle only
    # rebinds DATA to the aliased L51 arrays -- a true no-op, no console
    # error. Same gate as _bb_section_active for the which-build section.
    _bb_pass2 = _bb_active and not best_buddy.get('noop')
    _dobj51 = _sarr51 = None
    if _bb_pass2:
        _dobj51 = _copy.deepcopy(data_obj)
        _dobj51.update(_dobj51.pop('ivL51'))   # override level-dependent arrays
        _dobj51.pop('bestBuddy', None)
        # Keyed WITHOUT the '@51' suffix on purpose: this dict feeds the
        # L51 render pass, where the best-buddy grids ARE the base grids.
        _sarr51 = {score_key(mi, mode): md['scores_l51'][mode]
                   for mi, md in enumerate(moveset_data)
                   if md.get('scores_l51')
                   for mode in tier_modes if mode in md['scores_l51']}

    _bb_split = bb_split if _bb_pass2 and not write_file else None
    if _bb_split == 'l51':
        # Only the L51 pass, from the clean snapshot: its toggle ids from
        # _BB51_ID_BASE, and the tooltips this pass adds to the page's
        # (those registered so far keep their ids) as numbered tokens, so
        # _bb_join can give both the numbers the serial render gives them.
        _reg = rendering._TOOLTIPS
        _n_pre = len(_reg._ordered)
        _enc = _reg._encode
        _reg._encode = (lambda n: _enc(n) if n < _n_pre
                        else f'{_BB51_TIP}{n - _n_pre}x')
        rendering._flip_toggle_seq, _ddcard._toggle_seq = _BB51_ID_BASE
        try:
            rendering.reset_opp_anchor_registry()
            (_results51, _analysis51, _card51_html, _, _,
             _clusters51) = _render_level_body(
                _dobj51, _sarr51, write_card_out=False,
                robust_max_level=best_buddy.get('alt_cap'),
                base_scores=None, base_info=None,
                builds_pinned=which_build_cards_l51 is None,
                card_builds=which_build_cards_l51)
        finally:
            del _reg._encode
        return ((_results51 + _analysis51, _card51_html, _clusters51 or ''),
                list(_reg._ordered[:_n_pre]), list(_reg._ordered[_n_pre:]),
                rendering._flip_toggle_seq - _BB51_ID_BASE[0],
                _ddcard._toggle_seq - _BB51_ID_BASE[1])

    # ---- Level-default pass: drives the embedded DATA + scatter ----
    (results_html, analysis_html, _card50_html, analysis_css, _sink50,
     _clusters50) = \
        _render_level_body(
            data_obj, score_arrays, write_card_out=True, robust_max_level=None,
            base_scores=scores_base_arrays, base_info=base_form_info)
    # (anchorFlipSets was set on data_obj inside the helper, matching the
    # historical key order in the embedded DATA blob.)
    # Inject analysis CSS into the style block (replace closing tag we already emitted)
    html = html.replace('</style>\n</head>', analysis_css + '\n</style>\n</head>', 1)

    # ---- Best-buddy (L51) pass: rendered into <template>s for the toggle ----
    _results51 = _analysis51 = _card51_html = _clusters51 = ''
    if _bb_split == 'l50':
        # The L51 pass renders elsewhere ('l51'): placeholders in its place,
        # and where the counters and the tooltip table stood at this point.
        _results51, _card51_html, _clusters51 = _BB51_SLOTS[:3]
        _bb51_at = (rendering._flip_toggle_seq, _ddcard._toggle_seq,
                    len(rendering._TOOLTIPS._ordered))
    elif _bb_pass2:
        # The L51 body is a second, independent copy of the prose, so it needs
        # its own id="opp-<slug>" set: without this reset the first-mention-wins
        # registry (already fully claimed by the L50 pass) suppresses every
        # opponent id in the <template>, and each of its #opp- links dangles
        # once the toggle swaps the template into the host. Legal against the
        # dup-id guard because opponent ids only ever live inside
        # #dd-bb-prose-host / #dd-bb-prose-tmpl, never at document level, so
        # each guard view still sees exactly one copy per slug.
        rendering.reset_opp_anchor_registry()
        (_results51, _analysis51, _card51_html, _, _,
         _clusters51) = _render_level_body(
            _dobj51, _sarr51, write_card_out=False,
            robust_max_level=best_buddy.get('alt_cap'),
            base_scores=None, base_info=None,
            builds_pinned=which_build_cards_l51 is None,
            card_builds=which_build_cards_l51)

    # ---- Dive card injection (host + optional L51 template for the toggle) ----
    if _card50_html:
        if _bb_active:
            _card_block = (
                f'<div id="dd-bb-card-host" class="dd-bb-host">{_card50_html}</div>'
                + (f'<template id="dd-bb-card-tmpl">{_card51_html}</template>'
                   if _bb_pass2 else ''))
        else:
            _card_block = _card50_html
        html = html.replace('<!-- DIVE_CARD_SLOT -->', _card_block, 1)
        html = html.replace('</style>\n</head>',
                            _ddcard.CARD_CSS + '\n</style>\n</head>', 1)

    # Drop the marker if no card was injected (card disabled) so no stray
    # comment ships.
    html = html.replace('<!-- DIVE_CARD_SLOT -->', '', 1)

    # ---- "Which one to build?" + Matchup clusters injection ----
    # Same host/<template> shape the prose and the card use, for the same
    # reason: the L51 pass renders a second copy, with its own element ids,
    # and only one of the two is ever in the document. The pair is registered
    # in deep_dive_engine.js (_bbInitHost), which is where
    # tests/test_dive_dom_ids.py reads the host list from.
    #
    # The clusters sit INSIDE the section (deep_dive_which_build.CLUSTERS_SLOT)
    # when there is one, so the SECTION is what gets the host/template pair
    # and each half is filled with its own level's clusters. Until 2026-09-20
    # only the clusters swapped, which left a toggled page showing L51
    # clusters under an L50 headline, an L50 answer strip and an L50 table.
    # The clusters keep their own pair for the blob-free fallback, where they
    # render as a sibling above the scatter and there is no section to carry
    # them.
    if which_build_html:
        _wb50 = which_build_html.replace('<!-- MATCHUP_CLUSTERS_SLOT -->',
                                         _clusters50 or '', 1)
        if _bb_pass2 and which_build_html_l51:
            _wb51 = which_build_html_l51.replace(
                '<!-- MATCHUP_CLUSTERS_SLOT -->', _clusters51 or '', 1)
            _wb_block = (
                f'<div id="dd-bb-wb-host" class="dd-bb-host">{_wb50}</div>'
                f'<template id="dd-bb-wb-tmpl">{_wb51}</template>')
        else:
            _wb_block = _wb50
        html = html.replace('<!-- WHICH_BUILD_SLOT -->', _wb_block, 1)
    elif _clusters50:
        if _bb_active:
            _mc_block = (
                f'<div id="dd-bb-clusters-host" class="dd-bb-host">'
                f'{_clusters50}</div>'
                + (f'<template id="dd-bb-clusters-tmpl">{_clusters51}</template>'
                   if _bb_pass2 else ''))
        else:
            _mc_block = _clusters50
        html = html.replace('<!-- MATCHUP_CLUSTERS_SLOT -->', _mc_block, 1)
    html = html.replace('<!-- WHICH_BUILD_SLOT -->', '', 1)
    html = html.replace('<!-- MATCHUP_CLUSTERS_SLOT -->', '', 1)

    # Results section is always visible; analysis is behind a toggle. When the
    # best-buddy toggle is active the L50 prose is live and the L51 prose rides
    # in an inert <template> (its element ids don't collide); the JS swaps the
    # host's innerHTML between the two on toggle.
    if _bb_active:
        html += (f'<div id="dd-bb-prose-host" class="dd-bb-host">'
                 f'{results_html}{analysis_html}</div>')
        if _bb_pass2:
            html += (f'<template id="dd-bb-prose-tmpl">'
                     f'{_results51}{_analysis51}</template>')
    else:
        html += results_html
        html += analysis_html

    # ---- Section sidenav (mirrors the ML IV-guide pages) ----
    # Candidate nav items in the on-page section order. Each entry is only
    # emitted when its target id is actually present in the assembled body
    # (e.g. #dd-opp-threats / #dd-slayer-builds are absent on some dives),
    # so every href resolves to a real anchor (zero dangling links). The
    # .dd-layout wrapper begins right after the dive card so the
    # infographic stays the first content block; at narrow widths the nav
    # stacks under the card, never above it.
    # (sid, short label for the compact nav, full phrase for the hover title).
    # 'IV Recommendations' -> 'Recs' (not 'IV picks') so only 'IV finder' keeps
    # the 'IV' prefix -- no two-row scan collision.
    _nav_candidates = [
        ('dd-scatter', 'Scatter', 'Scatter &amp; controls'),
        ('dd-recommendations', 'Recs', 'IV Recommendations'),
        ('dd-opp-threats', 'Threats', 'Threats where your build matters'),
        ('dd-notable-ivs', 'IV finder', 'Per-matchup IV finder'),
        ('dd-stat-thresholds', 'Thresholds', 'Key Matchup Thresholds'),
        ('dd-slayer-builds', 'Mirror / Slayer', 'Mirror / Slayer builds'),
    ]
    _nav_links = ''.join(
        f'<a href="#{sid}" title="{full}">{label}</a>\n'
        for sid, label, full in _nav_candidates
        if f'id="{sid}"' in html
    )
    if _bb_split == 'l50':
        # The L51 output is not in html yet: _bb_join refuses the page when
        # it carries an id the nav looked for and did not find.
        _bb51_nav_missing = [sid for sid, _, _ in _nav_candidates
                             if f'id="{sid}"' not in html]
    _nav_html = (f'<nav class="dd-toc"><strong>On this page</strong>\n'
                 f'{_nav_links}{_bb_nav_ctrl}</nav>\n')
    # Open the flex layout right after the card (DD_LAYOUT_OPEN marker) and
    # close it just before the embedded-data script below.
    html = html.replace('<!-- DD_LAYOUT_OPEN -->',
                        f'<div class="dd-layout">\n{_nav_html}'
                        '<main class="dd-main">', 1)
    html += '</main>\n</div>\n'

    # Embed data. Scores are packed as little-endian uint16, gzip-
    # compressed, then base64-encoded for inline embedding. The JS
    # decoder inflates via DecompressionStream and reads the result
    # as a Uint16Array.
    packed_scores = {key: _packed[id(arr)].result()
                     for key, arr in score_arrays.items()}
    # Energy grid: same uint16/gzip/base64 pipeline as scores, keyed identically
    # (incl. @51). Empty unless --compare-energy populated energy_arrays, in
    # which case ZERO new bytes are emitted below (byte-identical when off).
    packed_energy = {key: _packed[id(arr)].result()
                     for key, arr in energy_arrays.items()}
    _sparse_scores = (SPARSE_PVPOKE_TIER
                      and _sparse_pvpoke_tier(packed_scores, score_arrays))
    _sparse_energy = (SPARSE_PVPOKE_TIER
                      and _sparse_pvpoke_tier(packed_energy, energy_arrays))
    # Dedup'd tooltip table: renderers register tooltip text as they
    # emit data-t="<sid>" attrs; we dump {sid: text} here and a
    # DOMContentLoaded pass (below) populates el.title from the
    # lookup. Saves ~18 MB on an Oinkologne-shape dive by collapsing
    # 87k repeated title= values to 1.6k unique strings.
    data_obj['tooltips'] = (_BB51_SLOTS[3] if _bb_split == 'l50'
                            else rendering.dump_tooltip_registry())
    # Tier-card anchor slugs, stamped LAST so they reflect the final tier
    # names (the analysis pass renames tiers and stashes the pre-rename name
    # in `original_name`, which is what the card anchor slugs off). The JS
    # paste-box reads these instead of re-deriving the slug (entry 5).
    for _tiers_key in ('tiers', 'pasteTiers'):
        for _t in (data_obj.get(_tiers_key) or []):
            _t['slug'] = tier_slug(_t.get('original_name') or _t.get('name') or '')
    data_obj.pop('analysisMode', None)
    # The two-tier toggle's data (PLAN2 4.1, P1), on a page that bakes both
    # policy tiers only: a single-tier page's DATA is unchanged. Counted
    # from the page's own grids (page-local moveset indices; ``_td`` above).
    if _td:
        # Without a recorded analysis mode (a blob baked before the field)
        # the page analysed opp_iv_modes[0] (rendering.analysis_mode). The
        # default play follows the analysis tier (CRITIQUE2 F3), so a page
        # whose cards are computed on PvPoke play opens on PvPoke play.
        _am = analysis_mode or opp_iv_modes[0]
        data_obj['analysisMode'] = _am
        data_obj['defaultPolicy'] = parse_policy(_am)
        if strat_seats:
            data_obj['stratSeats'] = strat_seats
        data_obj['tierDiff'] = _td
        data_obj['oppSpecs'] = [_opp_spec(_oi) for _oi in range(n_opponents)]
        # Only the grids this page embeds (a best-buddy no-op page carries
        # no @51 keys).
        if sandbox:
            data_obj['sandbox'] = {
                **sandbox,
                **{_t: {_k: _v for _k, _v in sandbox[_t].items()
                        if _k in score_arrays} for _t in ('acts', 'none')}}
            # The focal start energy of each energy-lead key (the hp/energy
            # pair its sandbox URL carries, PLAN2 X3); absent with no lead.
            _e0 = sandbox_cells.page_start_energy(
                data_obj['sandbox']['acts'], moveset_data)
            if _e0:
                data_obj['sandbox']['e0'] = _e0
    html += f'<script>var DATA = {json.dumps(data_obj)};\n'
    html += f'var SCORES_GZ = {json.dumps(packed_scores)};\n'
    if packed_energy:
        html += f'var ENERGY_GZ = {json.dumps(packed_energy)};\n'
    html += """
// -------------------------------------------------------------------
// How SCORES_GZ works (for the curious / paranoid):
//
// Each value in SCORES_GZ is a base64 string that encodes gzip-
// compressed battle-simulation scores.  The pipeline that created it:
//
//   Python side (scripts/deep_dive.py):
//     1. Simulate every IV spread vs every opponent in every shield
//        scenario.  Each sim produces an integer score 0-1000.
//     2. Pack the scores as little-endian unsigned 16-bit integers
//        (2 bytes each, same byte order your browser uses natively).
//     3. Gzip-compress the packed bytes (shrinks ~5-8x).
//     4. Base64-encode the gzip output so it can live inside HTML
//        (browsers can't embed raw binary in a <script> tag).
//
//   JS side (right here, runs when the page loads):
//     1. Base64-decode each string back to raw bytes.
//     2. Gzip-decompress via the browser's built-in DecompressionStream.
//     3. Interpret the result as a Uint16Array (the original scores).
//     4. Copy into a plain Array so the rest of the page can use it.
//
// Nothing is hidden or obfuscated -- the compression is purely to keep
// file sizes manageable (a full deep dive with 60+ opponents would be
// ~100 MB uncompressed).  You can verify the scores by running the
// same deep_dive.py command shown in the footer of this page and
// comparing the output.
// -------------------------------------------------------------------

"""
    if _sparse_scores or _sparse_energy:
        html += """\
// On this page a PvPoke-play grid can ship as {"base": <its PoGoDives
// strat twin>, "idx": ..., "val": ...}: only the cells where the two
// differ (idx = gaps between cell indices, uint32; val = the PvPoke-play
// values, uint16), written into a copy of the twin before the page reads
// any grid.

"""
    # ONE decoder, emitted from deep_dive_lib/score_pack.py -- the module that
    # also owns _pack_u16, so the page's decode and the bake's encode cannot
    # drift (DRY review 2026-08-05 entry 12, js-py-score-pack). The scores and
    # energy blocks were two hand-maintained literals of the same 20 lines.
    html += score_pack.decoder_js('_unpackU16')
    html += score_pack.decode_map_js('SCORES_GZ', 'SCORES', '_scoresReady',
                                     '_unpackU16', sparse=_sparse_scores)
    # Parallel ENERGY decode -- emitted ONLY when --compare-energy embedded a
    # grid (an energy-off dive gets no ENERGY var and no second loop).
    if packed_energy:
        html += score_pack.decode_map_js('ENERGY_GZ', 'ENERGY', '_energyReady',
                                         '_unpackU16', sparse=_sparse_energy)
        html += """\
// Re-render the compare widget once energy is decoded, so the margin panel
// picks up the "+N energy" detail even if candidates were added during decode.
_energyReady.then(function() { if (window.cmpRender) window.cmpRender(); });
"""
    html += """
// Populate title= attributes from DATA.tooltips lookup.
// Every element with data-t="<sid>" gets its title set from
// DATA.tooltips[sid]. Runs at DOMContentLoaded so native browser
// tooltips work without further JS on hover. Decouples per-element
// tooltip bulk from the HTML source (~18 MB saved on Oinkologne
// -shape dives; ~300 KB on Tinkaton-shape). See
// docs/s11_html_size_audit.md.
(function() {
  if (!DATA.tooltips) return;
  var tips = DATA.tooltips;
  var populate = function() {
    var nodes = document.querySelectorAll('[data-t]');
    for (var i = 0; i < nodes.length; i++) {
      var tip = tips[nodes[i].getAttribute('data-t')];
      if (tip) nodes[i].setAttribute('title', tip);
    }
  };
  // Exposed so anything that injects data-t markup into the document AFTER
  // load can re-hydrate it. document.querySelectorAll does NOT descend into
  // <template> content (it is an inert DocumentFragment, not part of the
  // document tree), so the best-buddy L51 prose/card templates are invisible
  // to the pass below; setBestBuddyLevel calls this right after it swaps a
  // template into its host. Idempotent -- re-setting an already-correct
  // title is a no-op.
  window.ddPopulateTooltips = populate;
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', populate);
  } else {
    populate();
  }
})();
"""
    html += '</script>\n'

    # User-collection JS module (POGOCollection global). Injected BEFORE
    # the engine so the engine can reference POGOCollection.parseCsvText
    # etc. on init. Kept as a separate <script> block - if the module
    # file is missing (dev moved it, etc.) the engine still loads and
    # the paste-box simply stays hidden via the DATA.collection null
    # guard in the engine init.
    _uc_js_path = os.path.join(os.path.dirname(__file__),
                               'deep_dive_user_collection.js')
    try:
        with open(_uc_js_path) as _ucf:
            html += '<script>\n' + _ucf.read() + '\n</script>\n'
    except FileNotFoundError:
        pass

    # Shared compare-table functions (cmpVal/cmpHp/cmpScenLabel/cmpCellLink/
    # cmpBarHtml/cmpCellHtml/cmpUnifiedTable). Injected as a plain <script>
    # BEFORE the engine so its globals exist when the compare widget renders; the
    # ML IV-guide pages load the same file, keeping the table single-sourced. If the file is missing
    # the engine falls back gracefully only insofar as the compare widget errors
    # on use -- but it is committed alongside the engine, so this is belt-and-braces.
    _cmp_js_path = os.path.join(os.path.dirname(__file__), 'cmp_panels.js')
    try:
        with open(_cmp_js_path) as _cmpf:
            html += '<script>\n' + _cmpf.read() + '\n</script>\n'
    except FileNotFoundError:
        pass

    # JS engine - wrapped in an async IIFE that waits for gzip
    # decompression of score arrays to finish before initializing.
    html += '<script>\n'
    html += '(async function() {\nawait _scoresReady;\n'
    # Use data_obj['tiers'] (may have been updated by generate_analysis_sections
    # with auto-derived tiers) rather than the original tier_info.
    final_tier_info = data_obj.get('tiers', tier_info) or tier_info
    html += _interactive_js_engine(n_scenarios, n_opponents, opp_iv_modes,
                                   reference_idx, final_tier_info, opp_desc,
                                   league, shield_scenarios,
                                   default_mode=(page_analysis_mode if _td
                                                 else None))
    # PvPoke sandbox links (PLAN2 X3): only a page with DATA.sandbox gets the
    # link rule, inside the engine's closure; every other page keeps its bytes.
    if 'sandbox' in data_obj:
        with open(_JS_SANDBOX_PATH) as _sbf:
            html += '\n' + _sbf.read()
    html += '\n})();\n'
    html += '</script>\n'

    # One-line pointer to the Reader's Guide, above the About / Credits
    # details block so a first-time reader sees it before the
    # methodology deep-dive. Relative path reaches the guides landing
    # from both a dive landing (oinkologne-great-league/) and a
    # split-moveset sibling (same directory).
    html += ('<p style="margin-top:30px;color:var(--text-muted);font-size:12px">'
             'New here? The <a href="../guides/">Reader\'s Guide</a> '
             'explains tier cards, envelope shapes, and the IV flavor '
             'guide in plain language.</p>\n')

    # About / Credits section
    # Always-visible PvPoke attribution (the collapsible credits below
    # add detail, but the core credit must show without a click).
    html += ('<p style="margin-top:30px;border-top:1px solid var(--border);'
             'padding-top:12px;font-size:0.85rem;color:var(--text-muted);'
             'line-height:1.6">' + PVPOKE_ATTRIBUTION_HTML + '</p>\n')
    html += ('<p style="margin-top:6px;font-size:0.78rem;color:var(--text-muted)">'
             + GRUVBOX_CREDIT_HTML + '</p>\n')
    html += '<details class="meta" style="margin-top:10px;border-top:1px solid var(--border);padding-top:10px">'
    html += '<summary>About &amp; Credits</summary>'
    html += '<div style="margin:8px 0;font-size:0.85rem;color:var(--text-muted);line-height:1.6">'
    html += '<p><b>PoGo PvP IV Dive</b> - a stat-threshold analysis tool '
    html += 'for Pokemon GO PvP IVs.</p>'
    html += '<p><b>Data &amp; Simulation Reference</b></p>'
    html += '<ul style="margin:4px 0 8px 20px">'
    html += '<li><b>PvPoke</b> (pvpoke.com) - this project is built on PvPoke. '
    html += "Our battle simulator is a Python port of PvPoke's open-source battle "
    html += 'logic, and all game data (gamemaster.json, move stats, type chart, '
    html += 'and meta rankings) comes from PvPoke. PvPoke is by Empoleon_Dynamite '
    html += 'and is MIT-licensed: github.com/pvpoke/pvpoke. This project would not '
    html += 'exist without it.</li>'
    html += '<li><b>RyanSwag</b> - mirror slayer IV framework '
    html += '(the inspiration for the slayer-archetype analysis).</li>'
    html += '</ul>'
    html += '<p><b>Methodology</b></p>'
    html += '<ul style="margin:4px 0 8px 20px">'
    html += '<li>Damage formula: floor(0.5 x 1.3 x Power x Atk/Def x Effectiveness x STAB) + 1</li>'
    html += '<li>Breakpoints and bulkpoints are derived from the damage formula; '
    html += 'matchup-flipping boundaries are found by sweeping stat thresholds against full battle simulations.</li>'
    html += '<li>Mirror slayer iteration uses Nash-style convergence to discover IVs '
    html += 'that beat the mirror matchup.</li>'
    html += '</ul>'
    html += '</div></details>\n'

    # Footer: equivalent CLI invocation + rankings data fingerprint, kept
    # at the bottom of the page so they're discoverable but don't compete
    # with the actual analysis content. The fingerprint addresses the
    # reproducibility gap noted in docs/TODO_backlog.md "Reproducibility": two dives
    # with identical CLI args can produce different results when the
    # underlying PvPoke rankings cache drifts. Fingerprint = the cache
    # mtime + first-5 species so a reader can spot drift between dives.
    if cli_args_str:
        from html import escape as _esc
        html += '<details class="meta" style="margin-top:30px;border-top:1px solid var(--border);padding-top:10px">'
        html += '<summary>Run parameters (CLI invocation)</summary>'
        html += '<pre style="margin:8px 0;background:var(--surface);'
        html += 'padding:10px;border-radius:4px;color:var(--text);font-size:12px;'
        html += 'white-space:pre-wrap;word-break:break-all">'
        html += _esc(cli_args_str)
        html += '</pre></details>\n'

    # Rankings fingerprint
    try:
        fp = rankings_fingerprint(league)
        if fp is not None:
            top5 = ', '.join(fp['top5'])
            html += '<details class="meta" style="margin-top:8px">'
            html += '<summary>Rankings data fingerprint</summary>'
            html += '<pre style="margin:8px 0;background:var(--surface);'
            html += 'padding:10px;border-radius:4px;color:var(--text);font-size:12px;'
            html += 'white-space:pre-wrap;word-break:break-all">'
            html += f'cache file: {fp["cache_path"]}\n'
            html += f'cache mtime: {fp["mtime_str"]}\n'
            html += f'content sha256: {fp["content_hash"]}\n'
            html += f'rankings count: {fp["count"]}\n'
            html += f'top 5 species: {top5}'
            html += '</pre></details>\n'
    except Exception as _e:
        # Fingerprint is best-effort - don't break HTML generation
        # if the cache file is missing or unreadable.
        pass

    # Sitewide support / credits footer. A dive lives at <dive>/index.html, one
    # level below the website root, so support.html resolves at ../support.html.
    html += support_footer_html('../')

    html += '</body>\n</html>\n'

    if _bb_split == 'l50':
        return html, {'at': _bb51_at,
                      'texts': list(rendering._TOOLTIPS._ordered),
                      'nav_missing': _bb51_nav_missing}
    if not write_file:
        return html
    _write_dive_html(html, html_path)


def _write_dive_html(html, html_path):
    import time as _time
    _write_start = _time.time()
    logger.info(f"  Writing HTML ({len(html) / 1024 / 1024:.1f} MB) "
                f"to {html_path}...")
    with open(html_path, 'w') as f:
        f.write(html)
    logger.result(f"  Interactive HTML written to {html_path} "
                  f"({_time.time() - _write_start:.1f}s)")


_JS_ENGINE_PATH = os.path.join(os.path.dirname(__file__), 'deep_dive_engine.js')
_JS_SANDBOX_PATH = os.path.join(os.path.dirname(__file__), 'deep_dive_sandbox.js')


def _interactive_js_engine(n_scenarios, n_opponents, opp_iv_modes, reference_idx,
                           tier_info, opp_desc, league, shield_scenarios,
                           default_mode=None):
    """Return the JS code for the interactive deep dive page.

    ``default_mode`` is the mode the page opens on (``state.oppIvMode``):
    a two-tier page passes the mode its analysis was computed on (PLAN2
    P2, CRITIQUE2 F3), so the chart opens on the play the cards describe;
    None keeps ``opp_iv_modes[0]``.

    The JS body lives in ``scripts/deep_dive_engine.js`` so it can be
    edited as plain JavaScript (with syntax highlighting, no Python
    f-string brace escaping). Ten placeholders inside that file get
    replaced at runtime with the per-dive values below.
    """
    # __TIER_COLORS_JS__ is the Plotly markers' DEFAULT_THEME FALLBACK: resolve
    # each 'var(--tier-N)' to its DEFAULT_THEME hex here (the single injection
    # boundary), and the JS shim re-resolves the parallel __TIER_VARS_JS__
    # entry against the active theme when getComputedStyle is available.
    # t['color'] itself stays 'var(--tier-N)' for the theme-aware
    # badges. Non-var literals (e.g. the mirror-tier hex) pass through unchanged.
    # Guard the injection boundary: every tier color must resolve, either via
    # _TIER_VAR_TO_HEX or as a literal '#hex'. An unmapped tier color would
    # silently leak a raw 'var(...)' string into the Plotly hex array; fail
    # LOUD instead.
    for t in tier_info:
        _c = t['color']
        if _c not in _TIER_VAR_TO_HEX and not (
                isinstance(_c, str) and _c.startswith('#')):
            raise ValueError(
                f"Tier {t['name']!r} color {_c!r} does not resolve: not in "
                f"_TIER_VAR_TO_HEX and not a literal '#hex'. An unmapped tier "
                f"color would leak a raw var string into the Plotly hex array "
                f"(__TIER_COLORS_JS__).")
    tier_colors_js = json.dumps(
        [_TIER_VAR_TO_HEX.get(t['color'], t['color']) for t in tier_info])
    # __TIER_VARS_JS__ feeds the theme-aware summary-table tier badges: the RAW
    # 'var(--tier-N)' strings, in the SAME order over the SAME tier_info as
    # __TIER_COLORS_JS__. The badge reads tierVars[i] (theme-aware) which thus
    # parallels the Plotly marker's tierColors[i] (resolved hex) for every tier
    # -- including the mirror tier -- with no index reconstruction.
    tier_vars_js = json.dumps([t['color'] for t in tier_info])
    tier_names_js = json.dumps([t['name'] for t in tier_info])
    scenario_mode_default = '"avg"' if n_scenarios > 1 else '"0"'
    shield_desc_default = scenario_label(shield_scenarios[0])
    opp_desc_escaped = opp_desc.replace("'", "\\'")

    with open(_JS_ENGINE_PATH) as _f:
        body = _f.read()
    substitutions = {
        '__SCENARIO_MODE_DEFAULT__': scenario_mode_default,
        '__OPP_IV_MODE_DEFAULT__': default_mode or opp_iv_modes[0],
        '__TIER_COLORS_JS__': tier_colors_js,
        '__TIER_VARS_JS__': tier_vars_js,
        '__TIER_NAMES_JS__': tier_names_js,
        '__THEME_FALLBACK_JS__': json.dumps(_THEME_FALLBACK_HEX, sort_keys=True),
        '__SHIELD_DESC_DEFAULT__': shield_desc_default,
        '__LEAGUE_TITLE__': league.title(),
        '__LEAGUE_CP_CAP__': str(LEAGUE_CAPS[league]),
        '__OPP_DESC_ESCAPED__': opp_desc_escaped,
    }
    for placeholder, value in substitutions.items():
        body = body.replace(placeholder, value)
    # Match the original f-string output: one leading newline (already
    # in the extracted body) and one trailing newline.
    return body + '\n'


def format_cli_args(args, parser) -> str:
    """Build the *fully-resolved* equivalent command from a parsed Namespace.

    Walks the parser's actions in declaration order and emits **every** flag
    with its actual value, including flags whose value happens to equal the
    current parser default. This is intentional: defaults can change between
    runs, so a string that omits "default" flags becomes ambiguous when read
    later - you can't tell whether `--mirror-slayer-pool` was unset (and got
    today's default) or set to today's default explicitly.

    The fully-resolved form is verbose but unambiguous: re-reading the HTML
    next month after a default has changed still tells you exactly what value
    was used. This output is the forensic record, not necessarily a
    convenient copy-paste - though it IS pasteable and will reproduce the
    same run.

    Boolean flags are emitted only when True (False is the implicit absence),
    since there's no `--no-X` form for store_true / store_false flags here.
    ``BooleanOptionalAction`` flags (which DO have a `--no-X` form) always
    emit explicitly - `--flag` for True, `--no-flag` for False - so the
    record round-trips through argparse on paste-back. Flags whose value
    is None are skipped because there's no syntax for "explicitly set to
    None" on the command line.
    """
    parts = ["python scripts/deep_dive.py"]
    positional: list[str] = []
    flags: list[str] = []
    for action in parser._actions:
        # Skip the implicit help action
        if action.dest == 'help':
            continue
        val = getattr(args, action.dest, None)
        # Positional args (no option strings)
        if not action.option_strings:
            if val is not None:
                positional.append(_shell_quote(str(val)))
            continue
        flag = action.option_strings[0]
        if isinstance(action, argparse.BooleanOptionalAction):
            # Emit the matching --flag or --no-flag form from the action's
            # own option_strings; the raw value is a bool that argparse
            # rejects as a positional on paste-back.
            want_negative = not val
            for opt in action.option_strings:
                is_negative = opt.startswith('--no-')
                if is_negative == want_negative:
                    flags.append(opt)
                    break
            continue
        if isinstance(action, argparse._StoreTrueAction):
            # store_true: only emit when True (False = absent on the cmdline)
            if val:
                flags.append(flag)
            continue
        if isinstance(action, argparse._StoreFalseAction):
            # store_false: emit only when explicitly False
            if not val:
                flags.append(flag)
            continue
        # None means "not set and no default to record"
        if val is None:
            continue
        if action.nargs in (None, '?', 0) or action.nargs == argparse.OPTIONAL:
            if isinstance(val, list):
                # action='append' - emit one occurrence per value
                for item in val:
                    flags.append(f'{flag} {_shell_quote(str(item))}')
            else:
                flags.append(f'{flag} {_shell_quote(str(val))}')
        else:
            # nargs='+', '*', or numeric - join with spaces
            if isinstance(val, (list, tuple)):
                joined = ' '.join(_shell_quote(str(v)) for v in val)
            else:
                joined = _shell_quote(str(val))
            flags.append(f'{flag} {joined}')
    return ' '.join(parts + positional + flags)


def _shell_quote(s: str) -> str:
    """Quote a string for shell display only when needed."""
    # Conservative: quote anything containing shell-meaningful characters.
    if not s:
        return "''"
    safe = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-./,=:")
    if all(c in safe for c in s):
        return s
    # Use single quotes; escape any embedded single quotes the POSIX way.
    return "'" + s.replace("'", "'\"'\"'") + "'"


# ---------------------------------------------------------------------------
# Replay-from-saved-state (arc S4)
# ---------------------------------------------------------------------------
# The HTML render tail is factored out of main() and driven by a plain
# state dict so the exact same code path serves two callers: the live
# dive (which dumps the state right after sims complete) and
# scripts/replay_analysis.py (which loads the dump and re-renders after
# renderer/analysis code changes, without re-simming).

def _write_replay_gz(fh, path, data):
    """gzip ``data`` (pickled state bytes) into the open file ``fh``.

    Same container as ``gzip.open(path, 'wb', compresslevel=4)`` + a
    streamed ``pickle.dump``: the header names ``path`` and deflate's output
    does not depend on how the input is split, so the file's bytes are the
    same. Fed in slices so no second full-size copy is made.
    """
    import gzip
    step = 8 << 20
    view = memoryview(data)
    with fh, gzip.GzipFile(filename=path, mode='wb', compresslevel=4,
                           fileobj=fh) as f:
        for i in range(0, len(view), step):
            f.write(view[i:i + step])


def dump_replay_state(state, path=None, background=False):
    """Pickle+gzip the render-input state; return the path (or None).

    Best-effort: a dump failure must never kill a completed dive, so
    errors degrade to a warning. Default path is under userdata/replay/
    (gitignored, never published by publish_website.sh).

    With ``background=True`` the state is pickled to bytes here (so a
    later mutation of it cannot reach the blob) and the file opened here,
    but the gzip deflate and the write run on a helper thread; zlib drops
    the GIL, so they overlap the render. Returns ``(path, wait)``: ``wait()``
    joins the thread, logs the warning if the write failed, and must be
    called before the dive reports Done. Nothing in the render reads the
    blob's bytes (compute_brief uses only its file name).
    """
    import pickle
    from datetime import datetime
    try:
        # The variant registry is process-local state populated by pool
        # loading in main(); a replay process never runs that, so without
        # it parse_opponent_spec mis-reads variant display names
        # ('Forretress (Bug Bite)') and their opp-info entries silently
        # vanish from the replayed render (review finding D4).
        state = {**state,
                 'opponent_variant_registry': dict(_OPPONENT_VARIANT_REGISTRY)}
        if path is None:
            ts = datetime.now().strftime('%Y%m%d_%H%M%S')
            slug = (state['species'].replace(' ', '_')
                    .replace('(', '').replace(')', ''))
            shadow_tag = '_shadow' if state.get('shadow') else ''
            # A cup dive's blob carries the cup after the league
            # ('Guzzlord_great_euic2027'), so it never passes for the plain
            # league dive of the same species (meta_export.state_slug is the
            # same rule; the two are pinned together by a test).
            cup_tag = f"_{state['cup']}" if state.get('cup') else ''
            path = os.path.join(
                'userdata', 'replay',
                f"{ts}_{slug}_{state['league']}{cup_tag}{shadow_tag}.replay.pkl.gz")
        data = pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        fh = open(path, 'wb')
        if not background:
            _write_replay_gz(fh, path, data)
            return path
    except Exception as e:
        logger.warning(f"replay state dump failed ({e}); dive output is "
                       f"unaffected, but this run can't be replayed")
        return (None, lambda: None) if background else None
    import threading
    err = []

    def _run(blob):
        try:
            _write_replay_gz(fh, path, blob)
        except Exception as e:  # reported by wait() in the main thread
            err.append(e)

    t = threading.Thread(target=_run, args=(data,), name='replay-dump')
    t.start()

    def wait():
        t.join()
        if err:
            logger.warning(f"replay state dump failed ({err[0]}); dive "
                           f"output is unaffected, but this run can't be "
                           f"replayed")
    return path, wait


def load_replay_state(path):
    """Load a replay state blob written by dump_replay_state.

    Restores the process-local opponent-variant registry from the blob
    so the replayed render resolves variant display names exactly like
    the live dive did. Blobs from before 2026-06-11 carry no registry;
    they load fine, and a variant opponent then logs the opp_info_cache
    warning instead of silently disappearing.
    """
    import gzip
    import pickle
    with gzip.open(path, 'rb') as f:
        state = pickle.load(f)
    # Transport bookkeeping, not render state: restore the global and
    # remove the key so the returned dict matches what the caller dumped.
    reg = state.pop('opponent_variant_registry', None)
    if reg:
        _OPPONENT_VARIANT_REGISTRY.clear()
        _OPPONENT_VARIANT_REGISTRY.update(reg)
    return state


def article_slug_from_thresholds(species, shadow=False, thresholds_dir=None):
    """Resolve a species' related-article slug from its thresholds TOML.

    `[<Species>.article] slug` in `thresholds/<species>.toml` is the DURABLE
    home of the dive->article link (docs/article_schema.md, "Bidirectional
    link contract"). It is dive metadata, not threshold data, so it is read
    even when no threshold registry is loaded (--no-thresholds) and when
    re-rendering a replay blob baked before the article existed. Returns ''
    when the file, the table, or the key is absent; the renderer separately
    gates emission on the built article dir existing, so a stale slug can
    never produce a dead link.

    (main()'s thresholds auto-discover path reads the same table inline off
    its already-parsed TOML, alongside cd_prep / narrative.)
    """
    _dir = (Path(thresholds_dir) if thresholds_dir
            else Path(__file__).resolve().parent.parent / 'thresholds')
    _stem = species.lower().replace(' ', '_').replace('(', '').replace(')', '')
    if shadow:
        _stem += '_shadow'
    _path = _dir / f'{_stem}.toml'
    if not _path.exists():
        return ''
    try:
        import tomllib as _tomllib
        with open(_path, 'rb') as _f:
            _raw = _tomllib.load(_f)
    except Exception:
        return ''
    _key = species + (' (Shadow)' if shadow else '')
    return _raw.get(_key, {}).get('article', {}).get('slug', '')


def _build_presets():
    """The three Build-criteria presets, from their one definition.

    ``scripts/deep_dive_builds.PRESETS`` owns the table -- the section ranks
    builds with it, the clusters section bakes one combined partition per
    entry, and this dropdown lists it. A literal list here would be a fourth
    copy of the same three strings.
    """
    import deep_dive_builds
    return deep_dive_builds.PRESETS


def _bc_esc(s):
    from html import escape
    return escape(str(s), quote=True)


# The three Build-criteria surfaces in the controls strip, as functions of
# the presets THIS PAGE'S section actually built. Split out of
# generate_interactive_html so the emitted markup is testable without a full
# dive render: the 2026-09-16 review found the knob offering presets the
# payload had dropped, which left the section, the clusters view and the
# Shields entry in three different states with nothing on the page saying so.

def _wbavg_option(live_presets):
    """The Shields dropdown's weighted entry. 'avg' above it never moves."""
    if not live_presets:
        return ''
    return '    <option value="wbavg">All (by build criteria)</option>\n'


def _build_criteria_select(live_presets):
    """The knob, listing only the presets this page can actually switch to."""
    if not live_presets:
        return ''
    out = ('  <label>Build criteria: <select id="build-criteria-sel" '
           'onchange="wbSetPreset(this.value)">\n')
    for key, label, _scens, _tag in _build_presets():
        if key not in live_presets:
            continue
        out += f'    <option value="{key}">{_bc_esc(label)}</option>\n'
    return out + '  </select></label>\n'


def _build_criteria_note(live_presets):
    """What the knob drives, in one line, right where the knob is.

    The closing sentence used to read "every other section counts all nine
    shield scenarios equally", which is not true of Threats / Rank Volatility
    / Matchup clusters -- each has its own per-scenario views. What IS true
    is that nothing else re-weights by this knob.
    """
    if not live_presets:
        return ''
    return ('  <span style="font-size:11px;color:var(--text-muted);'
            'margin-left:8px;flex-basis:100%">Build criteria weights '
            'shield scenarios in: Which one to build?, the all-scenarios '
            'clusters, and Shields = All (by build criteria). Nothing else '
            'on this page is re-weighted by it.</span>\n')


def _bb_section_active(state):
    """True when this dive renders a second, best-buddy (L51) section.

    ``generate_interactive_html``'s ``_bb_active`` (the toggle is on for this
    species/league AND the blob carries the L51 grid), MINUS the no-op case.
    Duplicated rather than imported because the section is pre-rendered one
    layer up, before that function is called at all.

    The extra ``noop`` condition is this function's own. When best buddy is
    provably a no-op for a species -- every IV already CP-capped below the
    alt level, which the nav's own hint says out loud -- the L51 grid is the
    L50 grid, so the second section would be a byte-identical copy: a wasted
    ``prepare()`` (seconds per arm, on every arm) and ~140 KB per file, for
    a swap that cannot change a character. The card, prose and clusters still
    duplicate on a no-op dive; they are cheap and the pairs predate this.
    """
    bb = state.get('best_buddy')
    md = state.get('moveset_data') or []
    return bool(bb and bb.get('active') and not bb.get('noop')
                and md and md[0].get('meta_l51'))


def _which_build_sections(state):
    """Pre-render the "Which one to build?" section for every moveset.

    Returns ``({arm index: html}, {arm index: [live preset key]},
    {arm index: [card spec]}, {arm index: L51 html}, {arm index: L51 card
    spec})``. The last two are empty for a dive with no best-buddy grid;
    when they are populated the caller puts the L50 section in a
    ``#dd-bb-wb-host`` and the L51 one in the matching ``<template>``, so
    the toggle swaps the WHOLE section -- headline, answer strip, table,
    figures and the clusters nested inside it -- and not just the clusters
    (2026-09-20 pre-dive grid, lens 5). The third map -- every build's membership,
    for the retired "Top Picks" cards' "in Build 1" / "in no build" label --
    went with those cards on 2026-09-17 (round 8 item 2). The preset keys are
    what the controls
    strip's Build-criteria dropdown offers: a preset that weights no
    scenario this dive baked never reaches the payload, so an option for it
    would leave three surfaces in a state nothing on the page explains. The
    card specs are the dive card's spreads, taken from the same builds the
    section prints (2026-09-16 review item 6), so the card at the top of the
    page and the section below it cannot name different spreads.

    The brief is computed from the replay
    BLOB (scripts/deep_dive_brief.py reads the whole score cube out of it),
    so this is the only layer that can build it: ``generate_interactive_html``
    sees one file's slice of the moveset data and never the blob.

    Three honest no-ops, each logged rather than silent, because a missing
    section is a section a reader can see is missing:

    * no blob path on the state (``--no-replay-dump``, or a caller that did
      not record which file it replayed) -- the brief's provenance field
      quotes the blob by name and date, so there is nothing to compute from;
    * a guard failure inside the brief -- the brief's whole contract is that
      a printed number was re-derived, so a page that swallowed a guard and
      rendered anyway would be the one outcome worse than no section;
    * the blob named on the state is gone from disk -- same shape as having
      no path at all, just discovered one layer later.

    Nothing else degrades. This used to catch ``Exception``, and on
    2026-09-20 the pre-dive grid measured what that bought: a plain
    ``KeyError`` in :func:`deep_dive_which_build.compute_masks` (B1) became
    one WARNING and shipped the merge's flagship section as ABSENT on 4 of
    13 sampled Great League pages and 3 of 17 Ultra League ones, with the
    dive exiting 0 and the chain printing SUCCESS. A code bug must stop the
    dive; only a missing input or a failed guard may be rendered around.
    """
    blob_path = state.get('replay_blob_path')
    if not blob_path:
        logger.info("  Which one to build?: skipped (no replay blob path on "
                    "this render; the brief is computed from the blob)")
        return {}, {}, {}, {}, {}
    # How many movesets each FILE will embed. Split mode gives every file
    # exactly one; a single-file dive embeds them all behind a Moveset
    # dropdown this section does not follow, and the note under the panel
    # says which moveset it is about in that case.
    per_file = (1 if (state['split_movesets']
                      and len(state['moveset_data']) > 1)
                else len(state['moveset_data']))
    import deep_dive_which_build as which_build
    from deep_dive_brief import GuardError
    # The analysis tier's grid (deep_dive_rendering.analysis_page_mode; an
    # old blob keeps the 'pvpoke' grid it rendered from).
    mode = rendering.analysis_page_mode(state)

    def _pass(level):
        facts = which_build.prepare(state, blob_path, mode=mode, level=level)
        # An arm whose brief failed a guard carries a placeholder instead of
        # facts (which_build.failed_arm_facts): it gets no section, prepare
        # has already logged it, and the arms around it keep theirs.
        live = [arm for arm in range(len(facts))
                if not facts[arm].get('_failed')]
        html = {arm: which_build.section_html(facts, arm, moveset_idx=0,
                                              mode=mode,
                                              page_movesets=per_file)
                for arm in live}
        cards = {arm: which_build.card_specs(facts[arm],
                                             facts[arm].get('_builds'))
                 for arm in live}
        return facts, html, cards

    import which_build_export
    try:
        all_facts, html, cards = _pass('l50')
        presets = {arm: list((all_facts[arm].get('_builds') or {})
                             .get('presets', {}))
                   for arm in html}
    except (GuardError, FileNotFoundError) as e:
        logger.warning(f"  Which one to build?: omitted "
                       f"({type(e).__name__}: {e})")
        which_build_export.write_sidecars(state, [])
        return {}, {}, {}, {}, {}
    # The same builds as JSON beside the page, for other programs (the
    # gobattlekit app): docs/which_build_export_format.md. League-cap level
    # only. Written from the facts the section above was rendered from.
    if state.get('html_path'):
        if per_file == 1 and len(state['moveset_data']) > 1:
            wb_pages = {f['moveset_idx']: os.path.basename(f['path'])
                        for f in _build_split_file_list(
                            state['moveset_data'], state.get('reference_idx'),
                            state['html_path'])}
        else:
            wb_pages = {arm: os.path.basename(state['html_path'])
                        for arm in range(len(state['moveset_data']))}
        which_build_export.write_sidecars(state, all_facts, wb_pages)
    if not _bb_section_active(state):
        return html, presets, cards, {}, {}
    # The best-buddy half. It is NOT allowed to take the whole section down
    # with it: a page whose L51 brief fails a guard still ships its L50
    # section (and its toggle then leaves the section at L50, which the card
    # says out loud via the pinned note), because losing the flagship block
    # on both levels is strictly worse than losing the swap on one.
    try:
        _facts51, html51, cards51 = _pass('l51')
    except (GuardError, FileNotFoundError) as e:
        logger.warning(f"  Which one to build?: best-buddy (L51) half "
                       f"omitted, section stays at the league cap "
                       f"({type(e).__name__}: {e})")
        return html, presets, cards, {}, {}
    return html, presets, cards, html51, cards51


VINTAGE_FILE = 'vintage.toml'


def bake_stamp():
    """Engine + gamemaster hashes of this (simulating) process.

    Stored as ``state['bake_stamp']`` in the replay blob so a reader knows
    what the blob's scores were BAKED under; vintage.toml is a render-time
    stamp and a replay re-render rewrites it. scripts/meta_export.py stamps
    its exports from this (falling back to ``state['mirror_population']``).
    """
    import sweep_cache
    return {'engine_hash': sweep_cache.engine_hash(),
            'gamemaster_hash': sweep_cache.gamemaster_hash()}


def write_vintage_stamp(html_path, league, cup=None, mirror_population=None):
    """Record WHICH DATA this page was rendered against, beside the page.

    Nothing used to. A dive's scores come frozen out of the replay blob, but
    the render reads the LIVE gamemaster and the LIVE rankings every time
    (deep_dive_brief.build_opp_meta_ranks -> data.get_rankings_for), and a
    24h-TTL refetch part-way through a multi-day bake changes opponent ranks
    -- and therefore VERDICTS -- between one page and the next with no sim
    change at all. That happened on 2026-09-12. The TTL keeper in
    overnight_redive.sh prevents it; this is what NOTICES when the keeper was
    not in the loop, because nothing else can: the pages themselves look
    fine. ``verify_overnight.py`` asserts one distinct value of each across
    the dirs a chain wrote.

    Its own file, NOT ``meta.toml``. meta.toml is the site index's authored
    channel (build_website_index.py requires title/description/landing there
    and treats a dir that has one as CURATED); dive dirs deliberately carry
    none and are titled from their slug. Writing one to carry a build stamp
    would either break the index (missing required keys) or silently change
    how every dive renders on it. Like meta.toml, this file is local-only --
    publish_website.sh excludes it.

    ``mirror_population`` is the blob's ``state['mirror_population']`` when
    it carries one: its BAKE-time engine and gamemaster hashes are stamped
    too, so a page whose mirror paragraph was swept under another vintage
    than the one it is rendered with says so. A blob without one adds
    nothing, which keeps those pages' stamps unchanged.

    Best-effort: a dive that renders is worth more than a dive that dies
    stamping itself, so a failure logs and returns rather than raising.
    """
    import datetime
    try:
        import sweep_cache
        from gopvpsim.data import rankings_cache_path
        out = Path(html_path).parent / VINTAGE_FILE
        rk = rankings_cache_path(league, cup)
        lines = [
            '# Written by deep_dive.py at render time; read by',
            '# scripts/verify_overnight.py, which goes red when one bake',
            '# wrote more than one distinct engine or gamemaster hash.',
            '# Not published (publish_website.sh excludes it) and not part',
            '# of the meta.toml site-index schema.',
            f'engine_hash     = "{sweep_cache.engine_hash()}"',
            f'gamemaster_hash = "{sweep_cache.gamemaster_hash()}"',
            f'rankings_file   = "{rk.name}"',
            # The rankings blob has no hash of its own anywhere in the
            # codebase; its cache file's mtime IS the documented vintage
            # handle (data.rankings_cache_path). -1 when it has never been
            # fetched, which is itself worth seeing.
            f'rankings_mtime  = {int(rk.stat().st_mtime) if rk.exists() else -1}',
            f'rendered_at     = "{datetime.datetime.now().isoformat(timespec="seconds")}"',
        ]
        if mirror_population:
            lines += [
                'mirror_population_engine_hash     = '
                f'"{mirror_population.get("engine_hash")}"',
                'mirror_population_gamemaster_hash = '
                f'"{mirror_population.get("gamemaster_hash")}"',
            ]
        out.write_text('\n'.join(lines) + '\n')
    except Exception as e:                                    # noqa: BLE001
        logger.warning(f"  vintage stamp not written "
                       f"({type(e).__name__}: {e})")


# Split pages after the landing one render on the dive's long-lived worker
# pool (sweep.pool_imap_unordered), concurrently with the landing page. Two
# module-global counters number the pages' "+N more" toggle ids and run on
# from one page to the next (deep_dive_rendering._flip_toggle_seq and
# deep_dive_card._toggle_seq), so a worker numbers its page from a sentinel
# base and the parent renumbers those ids once it knows where the pages
# before it left the counters. A sentinel in a place no toggle id puts it
# (not right after a letter) makes the parent render that page itself.
_SPLIT_ID_BASE = (7310000000000000000, 7320000000000000000)


def _render_split_page_job(blob):
    """Worker side of ``_render_split_pages``: render one page from its
    pickled arguments, numbering toggle ids from ``_SPLIT_ID_BASE``."""
    import pickle
    import deep_dive_card
    args, kwargs, registry = pickle.loads(blob)
    _OPPONENT_VARIANT_REGISTRY.clear()
    _OPPONENT_VARIANT_REGISTRY.update(registry)
    rendering._flip_toggle_seq, deep_dive_card._toggle_seq = _SPLIT_ID_BASE
    html = generate_interactive_html(*args, write_file=False, **kwargs)
    return (html, rendering._flip_toggle_seq - _SPLIT_ID_BASE[0],
            deep_dive_card._toggle_seq - _SPLIT_ID_BASE[1])


def _renumber_split_page_ids(html, used, offsets):
    """Replace a worker page's sentinel toggle ids with the numbers the
    serial render would have given them; None when any sentinel is not an
    id the counters made."""
    import re
    out = []
    pos = 0
    for m in re.finditer(r'73([12])(\d{16})(?![0-9])', html):
        c = int(m.group(1)) - 1
        k = int(m.group(2))
        st = m.start()
        if not (st and html[st - 1].isascii() and html[st - 1].isalpha()
                and 1 <= k <= used[c]):
            return None
        out.append(html[pos:st])
        out.append(str(offsets[c] + k))
        pos = m.end()
    out.append(html[pos:])
    return ''.join(out)


def _render_split_pages(pages):
    """``generate_interactive_html(*args, **kwargs)`` for each page in order,
    the pages after the first on the dive's worker pool when one is alive
    (spawn/forkserver dives); same files, same bytes as the serial loop."""
    import pickle
    import deep_dive_card
    pool = sweep._shared_pool[1] if sweep._shared_pool is not None else None
    # The job is pickled by name: when this file runs under a wrapper such
    # as `python -m cProfile`, its module is not the one registered as
    # __main__, the name does not resolve, and the pages render serially.
    if pool is not None and getattr(
            sys.modules.get(_render_split_page_job.__module__),
            '_render_split_page_job', None) is not _render_split_page_job:
        pool = None
    jobs = []
    if pool is not None:
        registry = dict(_OPPONENT_VARIANT_REGISTRY)
        # Pickled here, before the first page renders, so every worker gets
        # the inputs exactly as the serial loop handed them to page one.
        jobs = [pool.apply_async(_render_split_page_job, (pickle.dumps(
                    (args, kwargs, registry),
                    protocol=pickle.HIGHEST_PROTOCOL),))
                for args, kwargs in pages[1:]]
    for i, (args, kwargs) in enumerate(pages):
        if i == 0 or pool is None:
            generate_interactive_html(*args, **kwargs)
            continue
        html, n_flip, n_card = jobs[i - 1].get()
        html = _renumber_split_page_ids(
            html, (n_flip, n_card),
            (rendering._flip_toggle_seq, deep_dive_card._toggle_seq))
        if html is None:
            logger.info(f"  {args[3]}: re-rendered in the parent (an id "
                        f"sentinel occurs outside a toggle id)")
            generate_interactive_html(*args, **kwargs)
            continue
        _write_dive_html(html, args[3])
        rendering._flip_toggle_seq += n_flip
        deep_dive_card._toggle_seq += n_card


# Speculative split pages (``_speculate_pages``). The pages read nothing the
# mirror population, the blob or the which-build pass makes except the five
# which-build inputs, and of those only the section's HTML needs the
# population. So once the population is chosen, every page is rendered on
# the pool while its sweeps run, with the section's place held by a marker
# pair around the clusters the page puts in it; the render then checks each
# page's inputs against its own and writes only the pages whose inputs all
# match, with the real section put in the marker's place.
_SPEC_OPEN, _SPEC_CLOSE = '<!--dd-spec-wb-->', '<!--/dd-spec-wb-->'
# The same pair for a best-buddy dive's L51 section (in its <template>).
_SPEC_OPEN51, _SPEC_CLOSE51 = '<!--dd-spec-wb51-->', '<!--/dd-spec-wb51-->'
# Everything the page's assembly reads in its own text after the section is
# in place: the slot and layout markers it replaces once, and the ids its
# section nav looks for. A section carrying one of them is not swapped in.
_SPEC_UNSAFE = ('<!-- WHICH_BUILD_SLOT -->', '<!-- MATCHUP_CLUSTERS_SLOT -->',
                '<!-- DD_LAYOUT_OPEN -->', _SPEC_OPEN, _SPEC_CLOSE,
                _SPEC_OPEN51, _SPEC_CLOSE51,
                'id="dd-scatter"', 'id="dd-recommendations"',
                'id="dd-opp-threats"', 'id="dd-notable-ivs"',
                'id="dd-stat-thresholds"', 'id="dd-slayer-builds"')
_SPEC = {'state': None}


def _speculative_page_job(blob, wb, bb_split=None):
    """Worker side of ``_speculate_pages``: one page with its which-build
    inputs ``wb`` (a marker section), ids numbered from ``_SPLIT_ID_BASE``;
    with ``bb_split``, that half of a best-buddy page (``_bb_join``), whose
    'l50' half returns ``(html, n_flip, n_card, meta)``.
    Packs its grids on one thread: sweep chunks share this worker's cores."""
    import pickle
    import deep_dive_card
    global _PACK_THREADS
    _PACK_THREADS = 1
    args, kwargs, registry = pickle.loads(blob)
    kwargs.update(wb)
    _OPPONENT_VARIANT_REGISTRY.clear()
    _OPPONENT_VARIANT_REGISTRY.update(registry)
    rendering._flip_toggle_seq, deep_dive_card._toggle_seq = _SPLIT_ID_BASE
    html = generate_interactive_html(*args, write_file=False,
                                     bb_split=bb_split, **kwargs)
    if bb_split == 'l51':
        return html if isinstance(html, tuple) else None
    meta = None
    if isinstance(html, tuple):
        html, meta = html
    out = (html, rendering._flip_toggle_seq - _SPLIT_ID_BASE[0],
           deep_dive_card._toggle_seq - _SPLIT_ID_BASE[1])
    return out + (meta,) if bb_split else out


# A best-buddy page in two halves (``generate_interactive_html``'s
# ``bb_split``): the 'l50' half holds a placeholder for each L51 output (the
# prose, the card, the clusters) and for the tooltip table; the 'l51' half
# numbers its toggle ids from _BB51_ID_BASE (above every id of the 'l50'
# half, in the same sentinel form) and the tooltips it adds as
# _BB51_TIP<n>x.
_BB51_SLOTS = ('<!--dd-bb51-prose-->', '<!--dd-bb51-card-->',
               '<!--dd-bb51-clusters-->', 'dd-bb51-tooltips')
_BB51_OFF = 5000000000000000
_BB51_ID_BASE = (_SPLIT_ID_BASE[0] + _BB51_OFF, _SPLIT_ID_BASE[1] + _BB51_OFF)
_BB51_TIP = 'ddbb51tip'
# Text the 'l50' half's assembly still replaces or counts after the L51
# output's place: an L51 output carrying one is not put in. (The ids the
# section nav looks for are checked against what it did not find.)
_BB51_UNSAFE = tuple(t for t in _SPEC_UNSAFE if not t.startswith('id=')) + \
    _BB51_SLOTS + ('<!-- DIVE_CARD_SLOT -->',)


def _bb_join(r50, r51):
    """One best-buddy page from its two halves, as ``(html, n_flip,
    n_card)`` with ids in ``_SPLIT_ID_BASE`` form, the same text the serial
    render gives; None when they cannot be joined exactly. ``r51`` is None
    when the page has no L51 pass, and then the 'l50' half is the page."""
    import re
    html, n_flip, n_card, meta = r50
    if meta is None or r51 is None:
        return None if (meta is None) != (r51 is None) else (html, n_flip,
                                                              n_card)
    parts, pre_texts, new_texts, m_flip, m_card = r51
    a_flip, a_card, n_at = meta['at']
    a = (a_flip - _SPLIT_ID_BASE[0], a_card - _SPLIT_ID_BASE[1])
    n, m = (n_flip, n_card), (m_flip, m_card)
    texts = meta['texts']
    # The serial table: the 'l50' half's, then the L51 pass's new texts.
    if len(texts) != n_at or texts[:len(pre_texts)] != pre_texts:
        return None
    unsafe = _BB51_UNSAFE + tuple(f'id="{s}"' for s in meta['nav_missing'])
    if any(t in p for p in parts for t in unsafe) or _BB51_TIP in html:
        return None
    enc = rendering._TooltipRegistry._encode
    sid = {t: enc(i) for i, t in enumerate(texts)}
    merged = list(texts)
    local = []
    for t in new_texts:
        if t not in sid:
            sid[t] = enc(len(merged))
            merged.append(t)
        local.append(sid[t])
    tip = re.compile(r'data-t="' + _BB51_TIP + r'(\d+)x"')
    out = []
    for slot, p in zip(_BB51_SLOTS, parts):
        if html.count(slot) > 1 or len(tip.findall(p)) != p.count(_BB51_TIP):
            return None
        try:
            p = tip.sub(lambda mt: f'data-t="{local[int(mt.group(1))]}"', p)
        except IndexError:
            return None
        out.append((slot, p))
    tt = json.dumps(_BB51_SLOTS[3])
    if html.count(tt) != 1:
        return None
    for slot, p in out:
        html = html.replace(slot, p, 1)
    html = html.replace(tt, json.dumps(
        {enc(i): t for i, t in enumerate(merged)}), 1)
    # Toggle ids: the 'l50' half's up to the L51 pass, then the L51 pass's,
    # then the 'l50' half's after it.
    res = []
    pos = 0
    for mt in re.finditer(r'73([12])(\d{16})(?![0-9])', html):
        c = int(mt.group(1)) - 1
        k = int(mt.group(2))
        st = mt.start()
        if not (st and html[st - 1].isascii() and html[st - 1].isalpha()):
            return None
        if 1 <= k <= a[c]:
            pass
        elif a[c] < k <= n[c]:
            k += m[c]
        elif _BB51_OFF < k <= _BB51_OFF + m[c]:
            k = a[c] + k - _BB51_OFF
        else:
            return None
        res.append(html[pos:st])
        res.append(f'73{c + 1}{k:016d}')
        pos = mt.end()
    res.append(html[pos:])
    return ''.join(res), n[0] + m[0], n[1] + m[1]


_WB_KEYS = ('which_build_html', 'which_build_presets', 'which_build_cards',
            'which_build_html_l51', 'which_build_cards_l51')


def _page_inputs(pages, registry):
    """Per page: the pickled ``(args, kwargs, registry)`` with the five
    which-build inputs set to None, and the pickled which-build inputs the
    page reads (the two sections only by whether they exist). The latter
    are pickled without the memo, so the same values of the same types give
    the same bytes whichever objects they share: on a best-buddy dive the
    selection's inputs and the render's are equal, of the same types, and
    still pickled to different bytes with the memo."""
    import io
    import pickle
    hp = pickle.HIGHEST_PROTOCOL

    def flat(obj):
        buf = io.BytesIO()
        p = pickle.Pickler(buf, protocol=hp)
        p.fast = True
        p.dump(obj)
        return buf.getvalue()
    out = []
    for args, kwargs in pages:
        base = dict(kwargs)
        for k in _WB_KEYS:
            base[k] = None
        wb = (bool(kwargs['which_build_html']),
              kwargs['which_build_presets'], kwargs['which_build_cards'],
              bool(kwargs['which_build_html_l51']),
              kwargs['which_build_cards_l51'])
        out.append((pickle.dumps((args, base, registry), protocol=hp),
                    flat(wb)))
    return out


def _speculate_pages(state):
    """Render a split dive's pages on the pool now, from the selection's
    builds, for ``render_dive_html`` to check and use. Does nothing for a
    dive the render would not split, one with a dive card file, or without
    an idle spawn pool. A best-buddy dive's L51 section gets a marker pair
    of its own, and its pages queue behind the population's sweeps rather
    than ahead of them: there the population is short and the two
    which-build passes after the blob are long, so the pages render beside
    those passes."""
    import hashlib
    _SPEC['state'] = None
    md = state['moveset_data']
    split = state['split_movesets'] and len(md) > 1
    if state.get('card_path'):
        return
    bb = _bb_section_active(state)
    # A one-page dive's page is rendered the same way when it is a
    # best-buddy page: its two level passes on the pool beside the
    # which-build passes, instead of one after the other in the parent.
    if not (split or bb):
        return
    pool = sweep._shared_pool[1] if sweep._shared_pool is not None else None
    if pool is None or getattr(
            sys.modules.get(_speculative_page_job.__module__),
            '_speculative_page_job', None) is not _speculative_page_job:
        return
    early = mirror_population.early_inputs(state)
    if early is None:
        return
    early51 = mirror_population.early_cards_l51(state) if bb else {}
    slug = state.get('article_slug') or article_slug_from_thresholds(
        state['species'], state.get('shadow', False))
    wb = ({}, {}, {}, {}, {})
    for arm, (cards, presets) in early.items():
        wb[0][arm] = _SPEC_OPEN + '<!-- MATCHUP_CLUSTERS_SLOT -->' + _SPEC_CLOSE
        wb[1][arm] = presets
        wb[2][arm] = cards
        if arm in early51:
            wb[3][arm] = (_SPEC_OPEN51 + '<!-- MATCHUP_CLUSTERS_SLOT -->'
                          + _SPEC_CLOSE51)
            wb[4][arm] = early51[arm]
    if split:
        split_files = _build_split_file_list(md, state['reference_idx'],
                                             state['html_path'])
        pages = _split_pages(dict(state, article_slug=slug), split_files, wb)
    else:
        pages = [_single_page(dict(state, article_slug=slug), wb)]
    label = 'Split pages' if split else 'One-page dive'
    registry = dict(_OPPONENT_VARIANT_REGISTRY)
    calls, keys = [], []
    for (args, kwargs), (blob, wbp) in zip(pages,
                                           _page_inputs(pages, registry)):
        calls.append((blob, {k: kwargs[k] for k in _WB_KEYS}))
        keys.append((hashlib.blake2b(blob).digest(), wbp))
    # Sweeps still running on the pool's stream (the population's): the
    # pages go on that stream ahead of their queued chunks; otherwise
    # straight onto the pool, ahead of the sweeps to come. A best-buddy
    # dive's go straight onto the pool, which starts them once the stream
    # ends (the population waits for its stream's tasks, not for these).
    jobs = None if bb else sweep.submit_background(_speculative_page_job,
                                                   calls)
    if jobs is None:
        # A best-buddy page's two level passes are its two halves
        # (_bb_join), each its own task, so they render side by side.
        jobs = [(pool.apply_async(_speculative_page_job, c + ('l50',)),
                 pool.apply_async(_speculative_page_job, c + ('l51',)))
                if bb else pool.apply_async(_speculative_page_job, c)
                for c in calls]
    _SPEC.update(state=state, pool=pool, jobs=jobs, keys=keys)
    if bb:
        logger.info(f"  {label}: {len(jobs)} queued on the pool behind "
                    f"the mirror population (best-buddy dive)")
    else:
        logger.info(f"  Split pages: {len(jobs)} rendering on the pool "
                    f"beside the mirror population")


def _spec_put_sections(html, wb50, wb51):
    """A speculative page with its real which-build section(s) in place of
    the marker pair(s), each filled with the clusters the page put between
    its markers; None when a pair is not where it should be (exactly once
    each, the L51 pair after the L50 one and only when ``wb51``) or a
    section carries a token the assembly reads."""
    pairs = [(_SPEC_OPEN, _SPEC_CLOSE, wb50)]
    if wb51:
        pairs.append((_SPEC_OPEN51, _SPEC_CLOSE51, wb51))
    elif html.count(_SPEC_OPEN51) or html.count(_SPEC_CLOSE51):
        return None
    out, pos = [], 0
    for op, cl, sec in pairs:
        a = html.find(op)
        b = html.find(cl)
        if (a < pos or b < a or html.count(op) != 1
                or html.count(cl) != 1):
            return None
        sec = sec.replace('<!-- MATCHUP_CLUSTERS_SLOT -->',
                          html[a + len(op):b], 1)
        if any(t in sec for t in _SPEC_UNSAFE):
            return None
        out += [html[pos:a], sec]
        pos = b + len(cl)
    out.append(html[pos:])
    return ''.join(out)


def _finish_speculative_pages(state, pages, label='Split pages'):
    """Write ``pages`` from the speculative renders where each page's inputs
    match the ones it was rendered with, and render the others here, in page
    order; False (nothing written) when there are no speculative renders
    for this state."""
    import hashlib
    import deep_dive_card
    if _SPEC.get('state') is not state:
        return False
    spec = dict(_SPEC)
    _SPEC.clear()
    _SPEC['state'] = None
    if (sweep._shared_pool is None or sweep._shared_pool[1] is not spec['pool']
            or len(spec['jobs']) != len(pages)):
        return False
    registry = dict(_OPPONENT_VARIANT_REGISTRY)
    n_spec = n_bb_joined = n_bb_refused = 0
    for i, ((args, kwargs), (blob, wbp)) in enumerate(
            zip(pages, _page_inputs(pages, registry))):
        html = None
        if (hashlib.blake2b(blob).digest(), wbp) == spec['keys'][i]:
            try:
                job = spec['jobs'][i]
                if isinstance(job, tuple):
                    got = _bb_join(job[0].get(), job[1].get())
                    if got is None:
                        n_bb_refused += 1
                    else:
                        n_bb_joined += 1
                    got, n_flip, n_card = got or (None, 0, 0)
                else:
                    got, n_flip, n_card = job.get()
            except Exception:                            # noqa: BLE001
                got = None      # rendered here instead, raising there too
            if got is not None:
                html = _renumber_split_page_ids(
                    got, (n_flip, n_card),
                    (rendering._flip_toggle_seq, deep_dive_card._toggle_seq))
            del got
        if html is not None and kwargs['which_build_html']:
            html = _spec_put_sections(html, kwargs['which_build_html'],
                                      kwargs['which_build_html_l51'])
        if html is None:
            generate_interactive_html(*args, **kwargs)
            continue
        n_spec += 1
        _write_dive_html(html, args[3])
        rendering._flip_toggle_seq += n_flip
        deep_dive_card._toggle_seq += n_card
    logger.info(f"  {label}: {n_spec} of {len(pages)} from the "
                f"speculative render, {len(pages) - n_spec} re-rendered")
    if n_bb_joined or n_bb_refused:
        logger.info(f"  {label}: {n_bb_joined} best-buddy pages joined "
                    f"from their two level passes, {n_bb_refused} refused")
    return True


def _split_pages(state, split_files, wb):
    """``[(args, kwargs)]`` of ``generate_interactive_html`` for each split
    file, with ``wb`` the five maps ``_which_build_sections`` returns."""
    (which_build, which_build_presets, which_build_cards, which_build_l51,
     which_build_cards_l51) = wb
    moveset_data = state['moveset_data']
    reference_idx = state['reference_idx']
    pages = []
    for finfo in split_files:
        mi = finfo['moveset_idx']
        filtered_md, filtered_ref_idx = _filter_moveset_data_for_split(
            moveset_data, mi, reference_idx,
        )
        split_info = {'files': split_files, 'current': mi}
        pages.append(((state['species'], state['league'], filtered_md,
                       finfo['path']), dict(
            thresholds=state['thresholds'],
            opponent_label=state['opponent_label'],
            shield_scenarios=state['shield_scenarios'],
            opponent_names=state['opponent_names'],
            opp_iv_modes=state['opp_iv_modes'],
            reference_idx=filtered_ref_idx,
            standalone=state['standalone'],
            slayer_iter_result=state['slayer_iter_result'],
            cli_args_str=state['cli_args_str'],
            has_toml_tiers=state['has_toml_tiers'],
            shadow=state['shadow'],
            split_info=split_info,
            article_slug=state['article_slug'],
            threshold_registry=state['threshold_registry'],
            species_narrative=state['species_narrative'],
            shared_plotly_dir=state['shared_plotly_dir'],
            card_out_path=state.get('card_path'),
            card_robust_k=state.get('card_robust_k', DEFAULT_CARD_ROBUST_K),
            opp_movesets=state.get('opp_movesets'),
            mechanics=state.get('mechanics', 'new'),
            best_buddy=state.get('best_buddy'),
            slayer_iter_result_l51=state.get('slayer_iter_result_l51'),
            cup=state.get('cup'),
            cup_label=state.get('cup_label'),
            analysis_mode=state.get('analysis_mode'),
            strat_seats=state.get('strat_seats'),
            sandbox=sandbox_cells.page_payload(state.get('sandbox'), [mi]),
            which_build_html=which_build.get(mi),
            which_build_presets=which_build_presets.get(mi),
            which_build_cards=which_build_cards.get(mi),
            which_build_html_l51=which_build_l51.get(mi),
            which_build_cards_l51=which_build_cards_l51.get(mi),
        )))
    return pages


def _single_page(state, wb):
    """``(args, kwargs)`` of ``generate_interactive_html`` for a dive's one
    page, with ``wb`` the five maps ``_which_build_sections`` returns."""
    (which_build, which_build_presets, which_build_cards, which_build_l51,
     which_build_cards_l51) = wb
    return ((state['species'], state['league'], state['moveset_data'],
             state['html_path']), dict(
        thresholds=state['thresholds'],
        opponent_label=state['opponent_label'],
        shield_scenarios=state['shield_scenarios'],
        opponent_names=state['opponent_names'],
        opp_iv_modes=state['opp_iv_modes'],
        reference_idx=state['reference_idx'],
        standalone=state['standalone'],
        slayer_iter_result=state['slayer_iter_result'],
        cli_args_str=state['cli_args_str'],
        has_toml_tiers=state['has_toml_tiers'],
        shadow=state['shadow'],
        article_slug=state['article_slug'],
        threshold_registry=state['threshold_registry'],
        species_narrative=state['species_narrative'],
        shared_plotly_dir=state['shared_plotly_dir'],
        card_out_path=state.get('card_path'),
        card_robust_k=state.get('card_robust_k', DEFAULT_CARD_ROBUST_K),
        opp_movesets=state.get('opp_movesets'),
        mechanics=state.get('mechanics', 'new'),
        best_buddy=state.get('best_buddy'),
        slayer_iter_result_l51=state.get('slayer_iter_result_l51'),
        cup=state.get('cup'),
        cup_label=state.get('cup_label'),
        analysis_mode=state.get('analysis_mode'),
        strat_seats=state.get('strat_seats'),
        sandbox=sandbox_cells.page_payload(
            state.get('sandbox'), list(range(len(state['moveset_data'])))),
        which_build_html=which_build.get(0),
        which_build_presets=which_build_presets.get(0),
        which_build_cards=which_build_cards.get(0),
        which_build_html_l51=which_build_l51.get(0),
        which_build_cards_l51=which_build_cards_l51.get(0),
    ))


def write_strat_summary(state):
    """Write the per-dive strat sidecar (``tier_diff.STRAT_SUMMARY_FILE``,
    PLAN2 P1) beside the page of a dive that bakes both policy tiers; the
    strategy page reads it. A single-tier dive writes none, and a stale one
    left by an earlier two-tier render of the same dir is removed. Not
    published (publish_website.sh excludes it, like vintage.toml)."""
    out = Path(state['html_path']).parent / tier_diff.STRAT_SUMMARY_FILE
    summary = tier_diff.strat_summary(state)
    if summary is None:
        out.unlink(missing_ok=True)
        return
    out.write_text(json.dumps(summary, indent=1) + '\n')


def render_dive_html(state):
    """Render the interactive HTML output (split or single) from a
    replayable state dict. Keys mirror generate_interactive_html's
    kwargs plus the few main()/CLI fields the tail needs."""
    # A replayed cup blob must resolve default movesets as its dive did
    # (see main(): the cup rankings, via the environment).
    if state.get('cup'):
        os.environ[DEFAULT_CUP_ENV] = state['cup']
    else:
        os.environ.pop(DEFAULT_CUP_ENV, None)
    # Replay / rebake fallback: a blob baked before its species' article was
    # registered carries article_slug=''. The slug's durable home is the
    # thresholds TOML, so re-resolve it here instead of requiring a
    # hand-injected state['article_slug'] before every re-render
    # (Cramorant, 2026-08-27). Dir-existence gating still applies downstream.
    if not state.get('article_slug'):
        state['article_slug'] = article_slug_from_thresholds(
            state['species'], state.get('shadow', False))
    moveset_data = state['moveset_data']
    reference_idx = state['reference_idx']
    (which_build, which_build_presets, which_build_cards,
     which_build_l51, which_build_cards_l51) = _which_build_sections(state)
    if state['split_movesets'] and len(moveset_data) > 1:
        # Per-moveset split: emit N files, one per moveset. The
        # filesystem plan is computed up-front so every file
        # knows every sibling's URL for its navigation dropdown.
        split_files = _build_split_file_list(
            moveset_data, reference_idx, state['html_path'],
        )
        logger.info(f"  Split mode: emitting {len(split_files)} per-moveset HTML files")
        # Each file computes its own analysis sections: the
        # filtered moveset_data puts THIS file's moveset at index
        # 0, so the anchor aggregator + boundary sweeps genuinely
        # differ per file. (A cross-file analysis cache lived here
        # 2026-04-12..06-10 on the wrong premise that the results
        # were identical — every non-landing split file shipped
        # moveset-0's analysis. If split render time ever hurts,
        # re-optimize INSIDE generate_analysis_sections with
        # moveset-keyed caching, never by sharing rendered HTML
        # across files.)
        pages = _split_pages(state, split_files,
                             (which_build, which_build_presets,
                              which_build_cards, which_build_l51,
                              which_build_cards_l51))
        if not _finish_speculative_pages(state, pages):
            _render_split_pages(pages)
        _remove_stale_split_siblings(
            state['html_path'], [f['path'] for f in split_files])
        write_vintage_stamp(state['html_path'], state['league'],
                            state.get('cup'),
                            state.get('mirror_population'))
        write_strat_summary(state)
    else:
        if state['split_movesets']:
            logger.warning("--split-movesets: only one moveset surviving - "
                           "writing a single file")
        _remove_stale_split_siblings(state['html_path'], [])
        args, kwargs = _single_page(state, (
            which_build, which_build_presets, which_build_cards,
            which_build_l51, which_build_cards_l51))
        if not _finish_speculative_pages(state, [(args, kwargs)],
                                         'One-page dive'):
            generate_interactive_html(*args, **kwargs)
        write_vintage_stamp(state['html_path'], state['league'],
                            state.get('cup'),
                            state.get('mirror_population'))
        write_strat_summary(state)


def _composite_modes(args, opp_iv_mode):
    """The interactive page's composite (opp_iv, bait, energy, policy)
    modes, in the order the re-sweeps and the page use them, and the bait
    modes they span."""
    if args.opp_ivs == 'both':
        _base_opp_modes = ['pvpoke', 'rank1']
    else:
        _base_opp_modes = [opp_iv_mode]
    if args.bait == 'both':
        _bait_modes = ['bait', 'nobait']
    elif args.bait == 'off':
        _bait_modes = ['nobait']
    else:
        _bait_modes = ['bait']
    # Energy-lead values are fast-move MULTIPLES (0 = cold start);
    # iv_sweep converts to raw energy per moveset and caps at the
    # reachable bound, so the mode strings stay uniform across
    # movesets with different fast moves.
    _energy_leads = [0, 1, 2] if args.energy_lead == 'on' else [0]
    if args.policy == 'both':
        _policy_tiers = ['pvpoke', 'pogodives']
    else:
        _policy_tiers = [args.policy]
    # Policy tier is the INNERMOST loop and the pvpoke tier collapses
    # in compose_mode, so opp_iv_modes_to_run[0] stays the bare base
    # mode -- load-bearing: analysis sections, the anchor overlay and
    # the JS default all read modes[0].
    return [
        compose_mode(om, bm, el, pol)
        for om in _base_opp_modes
        for bm in _bait_modes
        for el in _energy_leads
        for pol in _policy_tiers
    ], _bait_modes


def _page_calls(args, movesets, analysis_mode, opp_iv_modes_to_run,
                opponents, opp_movesets_full, shield_scenarios, sweep_kwargs):
    """Every Phase-2 sweep of the dive as ONE ordered list of (moveset
    index, mode, iv_sweep keyword dict): per moveset, the page's modes in
    ``_composite_modes`` order (each PvPoke-tier mode before its strat
    twin), the analysis mode first only when the page lacks it. Only the
    ``analysis_mode`` call wants ``results`` (the analysis reads them); the
    page keeps (n, scores, energy) of the rest. ``want_results`` is a
    pair-free key (sweep._PAIR_FREE_KEYS), so when the analysis mode is a
    page mode (e.g. ``--bait both``), whichever tier the analysis is on,
    the PvPoke bait call comes first and its no-bait and strat twins
    later, and the four form a quad (sweep._quad_pair) in both
    iv_sweep_batch and background_sweeps. When the page lacks the
    analysis mode (``--bait off`` with ``--analysis-tier pogodives``) it
    goes first and that moveset forms no base-mode quad: more sims, same
    values."""
    modes = list(opp_iv_modes_to_run)
    if analysis_mode not in modes:
        modes.insert(0, analysis_mode)
    out = []
    for mi, (fast_id, charged_ids) in enumerate(movesets):
        for mode in modes:
            out.append((mi, mode, dict(
                species=args.species, fast_id=fast_id,
                charged_ids=charged_ids, league=args.league,
                shadow=args.shadow, opponents=opponents,
                opp_movesets=opp_movesets_full,
                shield_scenarios=shield_scenarios,
                opp_iv_mode=mode,
                capture_energy=args.compare_energy,
                want_results=(mode == analysis_mode),
                **sweep_kwargs,
            )))
    return out


def _page_take(analysis_mode, mode):
    """What a ``_page_calls`` result keeps: all of the analysis mode's,
    (n_sims, scores, energy) of every other mode's."""
    if mode == analysis_mode:
        return lambda r: r
    return lambda r: (r[1], r[2], r[4])


def _mode_calls(modes, **kw):
    """One iv_sweep keyword dict per mode of ``modes``, in that order, the
    rest of ``kw`` shared (``_mode_sweeps`` runs them)."""
    return [dict(kw, opp_iv_mode=mode) for mode in modes]


def _mode_sweeps(calls, what):
    """Run ``calls`` (iv_sweep keyword dicts, one per (moveset, mode); the
    reference moveset's sweeps, the base-form census, the best-buddy pass)
    as ONE ``sweep.iv_sweep_batch`` and return each one's (n_sims, scores,
    meta, energy), in order. Listed in ``_composite_modes`` order, each
    PvPoke-tier mode's strat twins come after it and form a quad with it
    (sweep._quad_pair) that shares the battles the strat cannot change;
    one ``iv_sweep`` call per mode never pairs, so the strat tier cost a
    full tier here (CRITIQUE2 F2). Same values either way. ``what``
    prefixes the total line ("base", "L51", "" for the reference) that the
    bake dashboard and timing report parse."""
    t0 = time.time()
    out = sweep.iv_sweep_batch(calls, take=lambda r: (r[1], r[2], r[3], r[4]))
    elapsed = time.time() - t0
    for kw, (n, *_) in zip(calls, out):
        logger.info(f"    {moveset_label(kw['fast_id'], kw['charged_ids'])} "
                    f"({mode_pretty_label(kw['opp_iv_mode'])}): {n:,} sims")
    total = sum(r[0] for r in out)
    if what:
        logger.info(f"    {what} {total:,} sims in {elapsed:.1f}s "
                    f"({len(calls)} sweeps)")
    else:
        rate = total / elapsed if elapsed > 0 else 0
        logger.info(f"    {total:,} sims in {elapsed:.1f}s "
                    f"({rate:,.0f} sims/s)")
    return out


def _splice_rows(full, sub, moved, blk):
    """``full`` (a whole-grid plane, IV-major, ``blk`` cells per IV) with
    the rows of the IVs ``moved`` replaced by ``sub``, an ``iv_subset``
    sweep's plane over just those IVs, in the same order."""
    out = list(full)
    for j, i in enumerate(moved):
        out[i * blk:(i + 1) * blk] = sub[j * blk:(j + 1) * blk]
    return out


def main():
    parser = argparse.ArgumentParser(
        description='IV deep dive: sim all 4096 IV spreads against meta opponents.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument('species', help='Focal species name (e.g. Medicham, Tinkaton)')
    parser.add_argument('--fast', default=None, metavar='MOVE',
                        help='Fast move ID (if omitted, try all legal fast moves)')
    parser.add_argument('--charged', default=None, metavar='MOVE[,MOVE]',
                        help='One or two charged move IDs, comma-separated. '
                             'Moves not yet in the species pool (CD moves) are allowed.')
    parser.add_argument('--league', default='great',
                        choices=['great', 'ultra', 'master'])
    parser.add_argument('--cup', default=None, metavar='NAME',
                        help='Limited-cup dive (e.g. equinox). A cup dive is '
                             'mechanically the given --league (CP cap, opponent '
                             'IVs, cache keys all stay league-native); --cup is '
                             'a labeling + rankings-source overlay: meta ranks '
                             'and the top-N filter buttons come from the cup '
                             'rankings, and the card/page/replay are labeled '
                             'with the cup name + rankings snapshot date. Pair '
                             'with --opponents-file <cup pool> and '
                             '--no-active-variants.')
    parser.add_argument('--max-level', type=float, default=None, metavar='LVL',
                        help='Override the league max level for BOTH focal and '
                        'opponents (e.g. 50 for "regular" vs the default 51 '
                        'best-buddy in Master, where the CP cap never binds). '
                        'Default: the league default in LEAGUE_MAX_LEVEL.')
    parser.add_argument('--best-buddy', choices=['auto', 'on', 'off'],
                        default='auto',
                        help='Compute a second focal sweep one level higher '
                        '(best-buddy = +1 level) so the dive can toggle between '
                        'the league-default level and best-buddy L51. '
                        '"auto" (default) computes it for Great + Ultra; '
                        'Master/Little already cap at 51 so the toggle is a '
                        'no-op there. When no IV can actually climb a level the '
                        'toggle still renders (consistent UI) but is a provable '
                        'no-op -- no extra sims are run.')
    parser.add_argument('--best-buddy-display', type=int, choices=[50, 51],
                        default=None,
                        help='Which level the dive opens on when the best-buddy '
                        'toggle is active (default: the league-default level, '
                        'i.e. 50 for Great/Ultra).')
    parser.add_argument('--opponents', type=int, default=20, metavar='N',
                        help='Number of top meta opponents from rankings (default: 20). '
                             'Ignored if --group is used.')
    parser.add_argument('--group', default=None, metavar='NAME',
                        help='Use a PvPoke custom group as opponents '
                             '(e.g. championshipseries). Fetched from GitHub, '
                             'cached locally. Known groups: '
                             f'{", ".join(KNOWN_GROUPS[:8])}...')
    parser.add_argument('--opponents-file', default=None, metavar='FILE',
                        help='Read opponent species names from a file, one '
                             'per line (blank lines and # comments ignored). '
                             'Used instead of --opponents/--group when you '
                             'need a custom opponent pool (e.g. top-50 rankings '
                             'union championshipseries). Species must match '
                             'the PvPoke speciesName exactly, e.g. '
                             '"Tinkaton" or "Altaria (Shadow)". Per-line '
                             'moveset overrides are also supported via '
                             '`Forretress | fast=BUG_BITE` syntax — see '
                             '_parse_opponent_pool_line. Movesets without '
                             'overrides are resolved via PvPoke default.')
    parser.add_argument('--no-active-variants', action='store_true',
                        help='Skip the opponent_pools/active_variants.toml '
                             'auto-merge. Default behavior reads that file '
                             '(if present) and appends each variant whose '
                             'base species is already in the loaded opponent '
                             'pool, so e.g. Forretress (Bug Bite) appears '
                             'alongside the default Forretress without '
                             'editing every dive\'s pool file. Use this flag '
                             'to reproduce a clean baseline pool.')
    parser.add_argument('--top-movesets', type=int, default=5, metavar='N',
                        help='Keep top N movesets after Phase 1 screening (default: 5). '
                             'Screening sims the stat-product rank 1 IV against '
                             'opponents for each candidate moveset, then keeps the '
                             'top N by average score. Only the survivors go through '
                             'the full 4096-IV sweep. Set to 0 to skip screening '
                             'and sweep all candidate movesets.')
    parser.add_argument('--union-with-form', choices=['shadow', 'plain'], default=None,
                        help='Also screen the OTHER form of this species (shadow or '
                             'plain) and render the union of both forms\' surviving '
                             'movesets, own survivors first. Lets a shadow/plain '
                             'pair of pages share one moveset set (dive_registry '
                             '"MOVESET RULES", rule 3). The partner is screened '
                             'under its own pins, given via --union-fast / '
                             '--union-charged / --union-reference, so the partner '
                             'page reproduces the same set from its side.')
    parser.add_argument('--union-fast', default=None, metavar='MOVE',
                        help='Partner form\'s pinned --fast for --union-with-form '
                             '(omit when the partner is unpinned).')
    parser.add_argument('--union-charged', default=None, metavar='MOVES',
                        help='Partner form\'s pinned --charged (comma-separated) for '
                             '--union-with-form (omit when unpinned).')
    parser.add_argument('--union-reference', default='auto', metavar='REF',
                        help='Partner form\'s --reference for --union-with-form '
                             '(default: auto = its PvPoke default moveset).')
    parser.add_argument('--shield-scenario', default='1,1', metavar='S1,S2',
                        help='Shield scenario as focal,opponent (default: 1,1). '
                             'Use "all" for all 9 scenarios (0v0 through 2v2), '
                             'or "even" for 0v0+1v1+2v2.')
    parser.add_argument('--shadow', action='store_true',
                        help='Focal species is shadow')
    parser.add_argument('--opp-ivs', default='pvpoke', choices=['pvpoke', 'rank1', 'both'],
                        help='Opponent IV selection: pvpoke (PvPoke default IVs, '
                             'what pvpoke.com uses), rank1 (stat product rank 1), '
                             'or both (run both, selectable in interactive HTML). '
                             'Default: pvpoke.')
    parser.add_argument('--thresholds', default=None, metavar='FILE',
                        help='Threshold file with spreads (stat-cutoff or IV-list) '
                             'and anchors (cmp, damage_breakpoint) for the species. '
                             'Accepts .toml (full schema; see docs/threshold_schema.md) '
                             'or legacy .json (flat stat-cutoff form, no anchors). '
                             'Extension auto-detected.')
    parser.add_argument('--no-thresholds', action='store_true',
                        help='Skip the thresholds/<species>.toml auto-load. '
                             'Use for "clean" dives that rely only on '
                             'auto-derived tiers + anchor discovery from '
                             'opponent analysis, no TOML-prescribed spreads. '
                             'Has no effect if --thresholds is passed.')
    parser.add_argument('--species-iv-floor', default=None, metavar='ATK,DEF,STA',
                        help='Prune focal species IVs below this floor at '
                             'enumeration time. Comma-separated (e.g. "13,13,13" '
                             'for UL tight-spread dives - trims 4096 IVs to 27). '
                             'Applies ONLY to the focal species; opponents still '
                             'use their default / rank1 / cohort selection. The '
                             'scatter plot, tier derivation, and anchor analysis '
                             'all operate on the pruned set; the paste-box '
                             'matches list will not find user mons below the '
                             'floor even if owned.')
    parser.add_argument('--anchor-file', default=None, metavar='FILE', action='append',
                        dest='anchor_files',
                        help='Additional threshold file merged on top of --thresholds. '
                             'Repeatable; later files win on name collision. '
                             'Use for one-off anchor experiments without editing '
                             'the canonical per-species file.')
    parser.add_argument('--anchor', default=None, metavar='SPEC', action='append',
                        dest='inline_anchors',
                        help='Inline anchor definition, format '
                             '"name:kind=K,key=value,...". Repeatable; last wins '
                             'on name collision. For inline cmp cohorts use '
                             'ivs=15/3/2;15/2/4;...  For Level 3 damage_breakpoint '
                             'moves filter use moves=COUNTER;LOW_KICK. '
                             'See docs/threshold_schema.md for full key reference.')
    parser.add_argument('--html', default=None, metavar='FILE',
                        help='Write interactive HTML plot to FILE')
    parser.add_argument('--card-out', default=None, metavar='PATH',
                        help='Also write a self-contained, screenshot-able '
                             '"dive card" (compact spec sheet) to PATH. '
                             'Triggers the opponent-IV robustness headline '
                             '(a short extra sim over the curated pool).')
    parser.add_argument('--card-robust-k', type=int, default=DEFAULT_CARD_ROBUST_K, metavar='N',
                        help='Opponent-IV cohort size for the card robustness '
                             'headline: each opponent is swept across its top-N '
                             'stat-product IVs across ALL shield scenarios '
                             '(default 512, the ship value). Lower it (e.g. 32) '
                             'for fast smoke iterations -- it samples fewer '
                             'opponent IVs without dropping any shield scenario.')
    parser.add_argument('--interactive', action='store_true',
                        help='Generate interactive HTML with dropdowns for moveset, '
                             'shield scenario, and opp IV mode switching. '
                             'Runs all shield scenarios and reference moveset. '
                             'Implied by --html (the former static HTML mode '
                             'was removed 2026-06-12).')
    parser.add_argument('--reference', default='auto', metavar='SPEC',
                        help='Reference moveset for comparison: auto (PvPoke default, '
                             'shown in interactive mode), none (skip), or '
                             'FAST,CHARGED1,CHARGED2. Default: auto.')
    parser.add_argument('--standalone', action='store_true',
                        help='Inline Plotly.js into the HTML so the file works '
                             'offline with no CDN dependency (~4MB larger)')
    parser.add_argument('--shared-plotly', metavar='DIR', default=None,
                        help='Write Plotly.js once to DIR and emit a '
                             '<script src=...> reference relative to the '
                             'HTML output. Saves ~4.35 MB per dive vs '
                             '--standalone when rendering multiple dives '
                             'that share a sibling directory (e.g. a '
                             'website tree). Overrides --standalone. '
                             'Example: --shared-plotly userdata/website/_shared')
    parser.add_argument('--screen-opponents', type=int, default=None, metavar='N',
                        help='Use only top N opponents for phase 1 screen '
                             '(default: same as --opponents)')
    parser.add_argument('--mirror-slayer', action=argparse.BooleanOptionalAction,
                        default=True,
                        help='Run iterative slayer discovery for the focal species '
                             '(Nash-style mirror match iteration). Produces the '
                             'mirror opponent population behind the Slayer Builds '
                             'archetypes (Anchors-First / CMP-First) and the mirror '
                             'CMP/wins columns. Results are cached on disk for fast '
                             're-runs. ENABLED by default; pass --no-mirror-slayer '
                             'to skip.')
    parser.add_argument('--mirror-population', action=argparse.BooleanOptionalAction,
                        default=True,
                        help='Sweep every moveset against the MIRROR POPULATION '
                             '(PvPoke\'s top-20 IV rank list for the focal, plus '
                             'the page\'s own builds\' most-winning members and '
                             'SP1) as extra opponent columns, both bait modes, '
                             'and store it in the replay blob for the "Which '
                             'one to build?" mirror paragraph. ENABLED by '
                             'default; pass --no-mirror-population to skip it '
                             '(the paragraph then falls back to the '
                             'mirror-slayer cohort).')
    parser.add_argument('--mirror-slayer-metric', default='all',
                        choices=['all', 'even', 'even-strict'],
                        help='Slayer iteration metric (graded: per-opponent credit '
                             'is fractional, with avg-score tiebreak): "all" credits '
                             'scenarios won / 9 (default), "even" only 0v0/1v1/2v2, '
                             '"even-strict" full credit only when ALL 3 even '
                             'scenarios are won.')
    parser.add_argument('--mirror-slayer-rounds', type=int, default=4,
                        help='Max rounds for mirror slayer iteration (default 4). '
                             'Set to 1 for "beat the typical opponent" mode (no '
                             'Nash iteration).')
    parser.add_argument('--mirror-slayer-pool', type=int, default=30,
                        help='Number of survivors to keep per iteration round '
                             '(default 30). Honored exactly except on exact '
                             'metric ties. Larger = broader mirror population '
                             'for the CMP/wins columns.')
    parser.add_argument('--mirror-slayer-show', type=int, default=20,
                        help='Number of IVs in the CMP-First Slayer archetype '
                             'and shown per category in console output '
                             '(default 20).')
    parser.add_argument('--no-cache', action='store_true',
                        help='Disable disk cache for slayer iteration')
    parser.add_argument('--no-single-charged', action='store_true',
                        help='Do not enumerate one-charged-move movesets '
                             '(only matters when --charged is not given). '
                             'Two-move builds still screen as usual.')
    parser.add_argument('--split-movesets', action='store_true',
                        help='Emit one HTML file per moveset instead of one '
                             'big multi-moveset file. The moveset dropdown '
                             'navigates between files via window.location '
                             'rather than swapping data in-page. Reference '
                             'moveset becomes the landing page ({base}.html); '
                             'other movesets get {base}_m{idx}_{slug}.html. '
                             'Per-file size drops ~4x on multi-moveset dives. '
                             'Non-reference files still embed the reference '
                             'moveset scores so the "vs Ref" hover diff keeps '
                             'working. Ignored for single-moveset dives. '
                             'Interactive mode only.')
    parser.add_argument('--bait', default='both', choices=['on', 'off', 'both'],
                        help="Focal-side bait-shields policy: "
                             "'on' uses PvPoke simulate-mode DP "
                             "with baiting enabled. "
                             "'off' runs with pvpoke_dp bait_shields=False "
                             "(focal never baits; opponent still baits). "
                             "'both' (default) runs both modes in a single "
                             "dive, adds a bait selector to the interactive "
                             "HTML, and annotates bait-dependent matchup "
                             "flips. Doubles compute time. "
                             "Interactive mode only.")
    parser.add_argument('--policy', default='pvpoke',
                        choices=['pvpoke', 'pogodives', 'both'],
                        help="Strategy tier, played by BOTH seats: 'pvpoke' "
                             "(default) is PvPoke's simulate-mode DP; "
                             "'pogodives' is the PoGoDives strat (PvPoke's "
                             "DP plus universal rule U1 for every species, "
                             "plus the tuned Cramorant rules; its sweep "
                             "columns are cached apart from the PvPoke "
                             "tier's); 'both' runs both tiers and adds the "
                             "Strategy toggle to the interactive HTML. The "
                             "website registry runs every dive with 'both' "
                             "(dive_registry.DEFAULT_POLICY). See "
                             "docs/pogodives_strat_universal_rules.md. "
                             "Interactive mode only.")
    # default None (not 'pvpoke') so the CLI echo of a dive that does not
    # pass the flag stays the same; main() resolves None to 'pvpoke'.
    parser.add_argument('--analysis-tier', default=None,
                        choices=['pvpoke', 'pogodives'],
                        help="Policy tier the analysis is computed from: the "
                             "moveset screen, the Phase-2 sweep and what "
                             "reads its results (auto thresholds, slayer "
                             "floor and categories). 'pvpoke' (default) or "
                             "'pogodives' (needs --policy pogodives or "
                             "both). Recorded in the replay blob as "
                             "state['analysis_mode'].")
    parser.add_argument('--sandbox-links', action='store_true',
                        help="Two-tier dives (--policy both): at the end of "
                             "the bake, re-sim the cells where the tiers "
                             "differ at the page's named spreads, transcribe "
                             "them into pvpoke.com sandbox scripts and verify "
                             "each offline (node + ../pvpoke); stored as "
                             "state['sandbox'] / DATA.sandbox. Fails the dive "
                             "when node or ../pvpoke is unusable. Off by "
                             "default.")
    parser.add_argument('--energy-lead', default='off',
                        choices=['off', 'on'],
                        help="Energy-lead sim axis (safe-switch / closer "
                             "carry-over): 'on' additionally sweeps the "
                             "focal with 1 and 2 fast moves of stored "
                             "energy (capped at the reachable bound for "
                             "the moveset), adds an Energy lead selector "
                             "to the interactive HTML, and annotates "
                             "energy-gated matchup flips. Opponent always "
                             "starts at 0. Triples compute time. "
                             "Interactive mode only. Default: off.")
    parser.add_argument('--compare-energy', action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Capture the focal's POST-MATCH energy per matchup "
                             "and embed it (parallel to scores) so the 'Compare "
                             "my candidates' widget shows the banked-energy line "
                             "('+N energy', ~N charged moves). Default: ON. "
                             "Energy is persisted as a cache plane alongside "
                             "score (sweep_cache v6), so this serves warm from "
                             "the disk cache just like a score-only run; adds "
                             "~4%% to the HTML. Pass --no-compare-energy to drop "
                             "the energy line (slightly smaller HTML).")
    parser.add_argument('--verbose', action='store_true',
                        help='Route DEBUG-level aggregator diagnostics to the '
                             'log file (stdout unchanged).')
    parser.add_argument('--quiet', action='store_true',
                        help='Suppress INFO-level progress on stdout. WARNINGs '
                             'and the final Top-20 table still appear. The log '
                             'file is unaffected.')
    parser.add_argument('--log-file', default=None, metavar='PATH',
                        help='Explicit per-run log file. Use /dev/null to '
                             'disable file logging entirely. Default: '
                             'userdata/logs/YYYY-MM/YYYYMMDD_HHMMSS_<species>_<league>.log.')
    parser.add_argument('--log-dir', default=None, metavar='DIR',
                        help='Root directory for per-run log files. Monthly '
                             'subdirs and the YYYYMMDD_HHMMSS_<species>_<league>.log '
                             'filename are derived from this base. Ignored when '
                             '--log-file is given. Default: userdata/logs/.')
    parser.add_argument('--reserve-cpus', type=int, default=0, metavar='N',
                        help='Leave N CPUs idle so other local work stays '
                             'responsive. Default 0 (use cpu_count - N workers, '
                             'capped by the sweep chunk count). Applies to both '
                             'the per-moveset sim sweep and the slayer iteration '
                             'pool.')
    parser.add_argument('--no-signature-dedup', action='store_true',
                        help='Disable per-opponent damage-signature dedup in '
                             'the IV sweep (sim every stat profile vs every '
                             'opponent). The dedup is provably exact; this '
                             'flag exists for verification runs '
                             '(scripts/verify_signature_dedup.py) and debugging.')
    parser.add_argument('--no-sweep-cache', action='store_true',
                        help='Disable the per-opponent-column sweep disk '
                             'cache (~/.cache/gopvpsim/sweep/). The key '
                             'includes engine source + gamemaster hashes, '
                             'so hits are bit-identical; this flag forces '
                             'a fresh sim for timing runs and debugging.')
    parser.add_argument('--no-replay-dump', action='store_true',
                        help='Skip writing the replay state blob '
                             '(userdata/replay/) that lets '
                             'scripts/replay_analysis.py re-render this '
                             'dive\'s HTML without re-simming.')
    parser.add_argument('--mechanics', choices=['legacy', 'new'], default='new',
                        help='Turn-resolution model. DEFAULT IS new: the '
                             'turn system the live game runs, and the one '
                             'PvPoke master implements since 2026-09-09 '
                             '(cross-checked by '
                             'scripts/audit_oracle_harness.py). legacy models '
                             'the pre-2026-09-02 system, which neither the '
                             'game nor PvPoke master implements any more -- '
                             'it is retained only to keep the port-fidelity '
                             'history runnable.')

    args = parser.parse_args()
    if args.analysis_tier == 'pogodives' and args.policy == 'pvpoke':
        parser.error('--analysis-tier pogodives needs the strat grids: '
                     'pass --policy pogodives or --policy both')
    # Sandbox links verify through node + ../pvpoke at the END of the bake:
    # check both are usable now, not after hours of sims.
    _sandbox_commit = None
    if args.sandbox_links:
        if args.policy != 'both':
            parser.error('--sandbox-links links the cells where the two '
                         'tiers differ: pass --policy both')
        try:
            _sandbox_commit = sandbox_cells.preflight()
        except sandbox_cells.SandboxBuildError as e:
            parser.error(str(e))
    # A cup dive reads every default moveset (focal, opponents, mirror, page
    # links) from the cup rankings; the environment carries that to the
    # spawned workers too. Cleared for a league dive so a stray value in the
    # shell cannot turn it into a cup dive.
    if args.cup:
        os.environ[DEFAULT_CUP_ENV] = args.cup
    else:
        os.environ.pop(DEFAULT_CUP_ENV, None)

    # Fail-fast: ensure --html output directory exists (and is writable)
    # BEFORE running any simulation. Without this, a fresh dive slug
    # like "aegislash-blade-great-league/" whose parent dir doesn't
    # exist yet crashes only after 1-6 minutes of simulation when the
    # final HTML write fails. makedirs(exist_ok=True) is a no-op when
    # the dir already exists; a permission/typo/bad-mount issue
    # surfaces immediately here with a clear error.
    if args.html:
        _html_parent = os.path.dirname(os.path.abspath(args.html))
        if _html_parent:
            try:
                os.makedirs(_html_parent, exist_ok=True)
            except OSError as _e:
                parser.error(
                    f'Cannot create --html output directory '
                    f'{_html_parent!r}: {_e}'
                )
    if args.card_out:
        _card_parent = os.path.dirname(os.path.abspath(args.card_out))
        if _card_parent:
            try:
                os.makedirs(_card_parent, exist_ok=True)
            except OSError as _e:
                parser.error(
                    f'Cannot create --card-out directory '
                    f'{_card_parent!r}: {_e}'
                )

    # Parse --species-iv-floor "ATK,DEF,STA" into a (atk, def, sta) tuple
    # of ints. Empty / None stays None (no floor applied).
    _iv_floor = None
    if args.species_iv_floor:
        try:
            _parts = [int(p) for p in args.species_iv_floor.split(',')]
            if len(_parts) != 3 or any(p < 0 or p > 15 for p in _parts):
                parser.error(
                    '--species-iv-floor must be ATK,DEF,STA with three '
                    'integers in [0, 15] (e.g. "13,13,13")')
            _iv_floor = tuple(_parts)
        except ValueError:
            parser.error('--species-iv-floor must parse as three integers '
                         '(e.g. "13,13,13")')
    args.iv_floor = _iv_floor

    # --max-level: override the league's max build level for BOTH focal and
    # opponents. Every mon-build site (compute_iv_metadata's focal grid,
    # iv_sweep's opp_cache, generate_analysis_sections' opp rebuild, the
    # collection rank lookup, and the library's own at_best_level/iv_rank
    # defaults) reads LEAGUE_MAX_LEVEL.get(league, ...), and they ALL run in
    # the main process during setup/render -- workers only consume the
    # precomputed stat dicts. So mutating the entry once here, before any
    # build, cleanly threads the override through all of them. Only meaningful
    # where the CP cap doesn't bind (Master), so the level is what sets stats.
    if args.max_level is not None:
        if args.max_level not in CPM:
            parser.error(
                f'--max-level {args.max_level} is not a valid level (must be a '
                f'half-level in [1.0, 51.0], e.g. 50 or 51)')
        LEAGUE_MAX_LEVEL[args.league] = args.max_level

    # Initialize the per-run logger BEFORE anything else emits output. The
    # file handler is opened before the first CLI echo so `tail -f` on
    # userdata/logs/latest.log catches the whole run.
    _, log_path = init_logger(
        args.species, args.league, shadow=args.shadow,
        verbose=args.verbose, quiet=args.quiet,
        log_file=args.log_file, log_dir=args.log_dir,
    )
    if log_path is not None:
        logger.info(f"Log file: {log_path}")
        # Copy-paste monitor recipes for a second terminal (Michael's
        # standing ask on every dive kick).
        logger.info("Monitor: watch -c -n 5 scripts/chain_status.py "
                    "--chain single   (or: tail -f userdata/logs/latest.log)")

    # Capture the equivalent command line for forensic reproducibility.
    # Printed to console and embedded in HTML output so any future reader can
    # see exactly what flags produced a given dive (including defaults that
    # have since changed).
    cli_args_str = format_cli_args(args, parser)
    logger.info(f"CLI: {cli_args_str}")
    if args.iv_floor is not None:
        logger.info(f"  IV floor: atk>={args.iv_floor[0]}, def>={args.iv_floor[1]}, "
                    f"sta>={args.iv_floor[2]} (focal species only)")

    # Parse shield scenarios
    ALL_NINE = [(s0, s1) for s0 in range(3) for s1 in range(3)]
    EVEN_THREE = [(0, 0), (1, 1), (2, 2)]
    if args.shield_scenario == 'all':
        shield_scenarios = ALL_NINE
    elif args.shield_scenario == 'even':
        shield_scenarios = EVEN_THREE
    else:
        parts = args.shield_scenario.split(',')
        if len(parts) != 2:
            sys.exit("--shield-scenario must be S1,S2 (e.g. 1,1), 'all', or 'even'")
        shield_scenarios = [(int(parts[0]), int(parts[1]))]

    # Static (non-interactive) HTML mode was deleted in the 2026-06-12 S7
    # cleanup — it had been broken (NameError) since well before, with
    # nobody noticing. --html now implies --interactive.
    if args.html and not args.interactive:
        logger.info("  --html implies --interactive (static HTML mode "
                    "was removed)")
        args.interactive = True

    # Interactive mode always renders all 9 scenarios, so expand BEFORE any
    # simulation — Phase 2, threshold auto-discovery, the mirror-slayer
    # iteration, and the slayer archetypes must all see the same scenario
    # set the page displays. (Until 2026-06-11 the expansion happened after
    # Phase 2, so the slayer iteration and archetype tables were computed
    # on the 1v1 scenario only, and the graded round metric degenerated to
    # 0/1 — the tie-explosion fix's pool cap was blown ~40x.)
    if args.interactive and shield_scenarios == [(1, 1)]:
        logger.info("  Interactive mode: expanding to all 9 shield scenarios")
        shield_scenarios = ALL_NINE

    # Parse charged moves
    user_charged = None
    if args.charged:
        user_charged = [c.strip() for c in args.charged.split(',')]

    # Load thresholds.
    #
    # Two parallel representations are maintained during the transition from
    # the legacy flat-JSON format to the richer TOML spreads+anchors schema:
    #   - `threshold_registry`: full TOML-backed ThresholdRegistry (used by
    #     the new slayer anchor system via gopvpsim.anchors).
    #   - `thresholds`: legacy flat dict {name: {attack, defense, stamina}}
    #     that the existing tier-coloring / classify_iv / HTML tier rendering
    #     code paths expect. For TOML files we derive this via
    #     as_legacy_dict() from the registry; stat-cutoff spreads map 1:1,
    #     IV-list spreads are skipped (they have no stat-cutoff equivalent).
    thresholds = None
    threshold_registry = None
    _article_slug = ''
    _cd_prep_fast: list[str] = []
    _cd_prep_charged: list[str] = []
    _species_narrative: dict = {}
    # Species key for all registry / raw-TOML lookups. A shadow focal's
    # tables are keyed "<Species> (Shadow)", so it never matches (and never
    # inherits) the non-shadow base species' tiers, narrative, or anchors.
    _thr_species = args.species + (' (Shadow)' if args.shadow else '')
    # A threshold file marked `stale = "..."` is reference material, not
    # input: auto-discovery treats it as --no-thresholds (the narrative and
    # article-link blocks are still read on that path). An explicit
    # --thresholds PATH is a deliberate override and still loads.
    _thr_dir = Path(__file__).resolve().parent.parent / 'thresholds'
    if args.thresholds:
        _why = stale_threshold_reason(args.thresholds)
        if _why:
            logger.warning(f"--thresholds {args.thresholds} is marked stale "
                           f"({_why}); loading it anyway (explicit path)")
    elif not args.no_thresholds:
        _why = stale_threshold_reason(
            _thr_dir / (_thr_species.lower().replace(' ', '_')
                        .replace('(', '').replace(')', '') + '.toml'))
        if _why:
            logger.info(f"  thresholds file is marked stale; not loading it ({_why})")
            args.no_thresholds = True
    if args.thresholds:
        try:
            threshold_registry = load_threshold_file(
                args.thresholds, species=args.species, league=args.league.capitalize(),
            )
        except Exception as e:
            logger.warning(f"failed to load {args.thresholds}: {e}")
            threshold_registry = None
        # Extract species narrative from the explicit TOML too.
        try:
            import tomllib as _tomllib
            with open(args.thresholds, 'rb') as _f:
                _raw_toml = _tomllib.load(_f)
            _sp = _raw_toml.get(_thr_species, {})
            for _key in ('intro', 'meta_role', 'verdict'):
                if _key in _sp and isinstance(_sp[_key], dict):
                    _species_narrative[_key] = _sp[_key]
        except Exception:
            _species_narrative = {}
    elif args.no_thresholds:
        # Explicit opt-out: no TOML registry load. Falls through to the
        # auto-derive path which reads anchor records from opponent
        # analysis only. The species-narrative blocks (Shape 2 migration)
        # are orthogonal to the threshold-registry payload - they're raw
        # TOML prose extracted alongside, not threshold data - so the
        # --no-thresholds opt-out should NOT suppress them. Read the
        # same file the auto-discover path would find, extract just
        # narrative, leave threshold_registry None. The [article] slug is
        # orthogonal for the same reason (it's the dive->article link's
        # durable home, not threshold data), so it's read here too - a
        # --no-thresholds dive still gets its article link on a plain CLI
        # rebake (Cramorant, 2026-08-27).
        logger.info('  --no-thresholds: skipping threshold registry load')
        _species_lower = args.species.lower().replace(' ', '_').replace('(', '').replace(')', '')
        if args.shadow:
            _species_lower += '_shadow'
        _narr_toml = Path(__file__).resolve().parent.parent / 'thresholds' / f'{_species_lower}.toml'
        if _narr_toml.exists():
            try:
                import tomllib as _tomllib
                with open(_narr_toml, 'rb') as _f:
                    _raw_toml = _tomllib.load(_f)
                _sp = _raw_toml.get(_thr_species, {})
                for _key in ('intro', 'meta_role', 'verdict'):
                    if _key in _sp and isinstance(_sp[_key], dict):
                        _species_narrative[_key] = _sp[_key]
                if _species_narrative:
                    _nkeys = ', '.join(sorted(_species_narrative.keys()))
                    logger.info(f"  Species narrative blocks: {_nkeys}")
            except Exception as _e:
                logger.warning(f"narrative load from {_narr_toml.name} failed: {_e}")
        _article_slug = article_slug_from_thresholds(args.species, args.shadow)
        if _article_slug:
            logger.info(f"  Article link: articles/{_article_slug}/")
    else:
        # Auto-discover: look for thresholds/<species>.toml (case-insensitive)
        # so the user doesn't have to remember --thresholds every run. A
        # shadow focal discovers thresholds/<species>_shadow.toml instead,
        # whose tables are keyed "<Species> (Shadow)" - so it never inherits
        # the non-shadow base species' (gobattlekit-default) expert tiers.
        _species_lower = args.species.lower().replace(' ', '_').replace('(', '').replace(')', '')
        if args.shadow:
            _species_lower += '_shadow'
        _auto_toml = Path(__file__).resolve().parent.parent / 'thresholds' / f'{_species_lower}.toml'
        if _auto_toml.exists():
            try:
                threshold_registry = load_threshold_file(
                    str(_auto_toml), species=args.species,
                    league=args.league.capitalize(),
                )
                logger.info(f"  Auto-loaded thresholds: {_auto_toml.name}")
            except Exception as e:
                logger.warning(f"auto-load {_auto_toml.name} failed: {e}")
                threshold_registry = None
            # Extract article slug if the TOML has a [Species.article] section
            try:
                import tomllib as _tomllib
                with open(_auto_toml, 'rb') as _f:
                    _raw_toml = _tomllib.load(_f)
                _article_table = _raw_toml.get(_thr_species, {}).get('article', {})
                _article_slug = _article_table.get('slug', '')
                if _article_slug:
                    logger.info(f"  Article link: articles/{_article_slug}/")
            except Exception:
                _article_slug = ''
            # Extract optional species narrative blocks (Shape 2 migration).
            # Same raw-TOML re-read pattern as cd_prep / article - the
            # ThresholdRegistry parser silently ignores species-level
            # sub-tables that aren't leagues, so these live outside the
            # registry and are threaded through to the renderer directly.
            _species_narrative = {}
            try:
                _sp = _raw_toml.get(_thr_species, {})
                for _key in ('intro', 'meta_role', 'verdict'):
                    if _key in _sp and isinstance(_sp[_key], dict):
                        _species_narrative[_key] = _sp[_key]
                if _species_narrative:
                    _nkeys = ', '.join(sorted(_species_narrative.keys()))
                    logger.info(f"  Species narrative blocks: {_nkeys}")
            except Exception:
                _species_narrative = {}
            # Extract cd_prep block so pre-CD dives include the
            # incoming move even when PvPoke's gamemaster hasn't added
            # it yet. The actual injection happens in enumerate_movesets
            # below; logging here lets the reader see the event / fast /
            # charged trio that drove the moveset enumeration.
            _cd_prep = _raw_toml.get(_thr_species, {}).get('cd_prep', {})
            if _cd_prep:
                _event = _cd_prep.get('event', '').strip()
                _cd_prep_fast = list(_cd_prep.get('fast_moves') or [])
                _cd_prep_charged = list(_cd_prep.get('charged_moves') or [])
                if _event:
                    logger.info(f"  cd_prep: {_event}")
                if _cd_prep_fast:
                    logger.info(f"  cd_prep fast moves: {', '.join(_cd_prep_fast)}")
                if _cd_prep_charged:
                    logger.info(f"  cd_prep charged moves: {', '.join(_cd_prep_charged)}")

    # Auto-load cross-species shared spreads / anchors from thresholds/_shared.toml
    # so per-species TOMLs (and the opponent-pool variant expansion below) can
    # reference shared entries. Skipped when --no-thresholds opts out explicitly.
    if not args.no_thresholds:
        _shared_toml = Path(__file__).resolve().parent.parent / 'thresholds' / '_shared.toml'
        if _shared_toml.exists() and not stale_threshold_reason(_shared_toml):
            try:
                from gopvpsim.thresholds import load_toml as _load_shared
                _shared_reg = _load_shared(str(_shared_toml))
                if threshold_registry is None:
                    threshold_registry = _shared_reg
                else:
                    threshold_registry = threshold_registry.merge(_shared_reg)
                logger.info(f"  Auto-loaded shared thresholds: {_shared_toml.name}")
            except Exception as e:
                logger.warning(f"auto-load {_shared_toml.name} failed: {e}")

    # Overlay --anchor-file files on top (repeatable; later wins on collision)
    if threshold_registry is not None and args.anchor_files:
        from gopvpsim.thresholds import load_toml as _load_toml_overlay
        for overlay_path in args.anchor_files:
            try:
                overlay = _load_toml_overlay(overlay_path)
                threshold_registry = threshold_registry.merge(overlay)
                logger.info(f"  Merged anchor-file overlay: {overlay_path}")
            except Exception as e:
                logger.warning(f"failed to merge {overlay_path}: {e}")

    # Allow --anchor / --anchor-file to work without --thresholds by
    # starting from an empty registry.
    if threshold_registry is None and (args.anchor_files or args.inline_anchors):
        from gopvpsim.thresholds import ThresholdRegistry as _TR
        threshold_registry = _TR()

    # Apply --anchor inline flags (repeatable; last wins on collision)
    if threshold_registry is not None and args.inline_anchors:
        from gopvpsim.thresholds import (
            parse_inline_anchor, SpeciesThresholds, LeagueThresholds,
            ThresholdRegistry, IvListSpread, CmpAnchor,
        )
        # We build a synthetic one-species overlay containing all inline
        # anchors for this species/league, then merge it in.
        lt_overlay = LeagueThresholds(league=args.league.capitalize())
        for spec in args.inline_anchors:
            try:
                a_name, anchor = parse_inline_anchor(spec)
            except Exception as e:
                logger.warning(f"--anchor {spec!r}: {e}")
                continue
            # If an inline cmp anchor carried its own IV list, inject a
            # synthetic spread that the anchor points at.
            inline_ivs = getattr(anchor, '_inline_ivs', None)
            if isinstance(anchor, CmpAnchor) and inline_ivs:
                spread_name = anchor.spread  # "__inline__<name>"
                lt_overlay.spreads[spread_name] = IvListSpread(
                    name=spread_name,
                    ivs=tuple(tuple(iv) for iv in inline_ivs),
                    description=f"Inline cohort for --anchor {a_name}",
                )
            lt_overlay.anchors[a_name] = anchor
            logger.info(f"  Inline anchor: {a_name} ({anchor.kind})")
        if lt_overlay.spreads or lt_overlay.anchors:
            sp_overlay = SpeciesThresholds(
                species=args.species,
                leagues={args.league.capitalize(): lt_overlay},
            )
            overlay_reg = ThresholdRegistry(by_species={args.species: sp_overlay})
            threshold_registry = threshold_registry.merge(overlay_reg)

    # Derive the legacy flat dict for tier-coloring paths that still expect it.
    _toml_tiers_loaded = False
    if threshold_registry is not None:
        thresholds = as_legacy_dict(
            threshold_registry, _thr_species, args.league.capitalize(),
        ) or None
        if thresholds:
            _toml_tiers_loaded = True
        n_spreads = len(thresholds) if thresholds else 0
        n_anchors = 0
        sp = threshold_registry.species(_thr_species)
        if sp is not None:
            lt = sp.leagues.get(args.league.capitalize())
            if lt is not None:
                n_anchors = len(lt.anchors)
        if args.thresholds:
            logger.info(f"  Thresholds: {n_spreads} stat-cutoff spread(s), "
                        f"{n_anchors} anchor(s) (from {args.thresholds})")

    logger.result('')
    logger.result('=' * 60)
    logger.result(f"  {args.species}{'  (Shadow)' if args.shadow else ''} - "
                  f"{args.league.title()} League IV Deep Dive")
    logger.result('=' * 60)
    logger.result('')

    # Enumerate movesets. cd_prep_fast/charged come from the focal
    # species' [cd_prep] TOML block (populated when the species is in CD
    # prep and PvPoke's gamemaster may lag on the incoming move); an
    # empty list here is the default no-op.
    movesets = enumerate_movesets(args.species, args.fast, user_charged,
                                  cd_prep_fast=_cd_prep_fast,
                                  cd_prep_charged=_cd_prep_charged,
                                  no_single_charged=args.no_single_charged)
    logger.info(f"  {len(movesets)} moveset combination(s) to evaluate")

    # Get opponents - from group or rankings
    # Always include the focal species so we can do mirror slayer analysis.
    opponent_label = None
    if args.group and args.opponents_file:
        parser.error('--group and --opponents-file are mutually exclusive')
    if args.group:
        group_entries = load_group(args.group)
        focal_in_opponents = False
        opponents = []
        opp_movesets_full = []
        for species_name, fast_move, charged_moves, is_shadow in group_entries:
            opponents.append(species_name)
            opp_movesets_full.append((fast_move, charged_moves))
            if species_name == args.species:
                focal_in_opponents = True
        # Append focal species if not already in group
        if not focal_in_opponents:
            try:
                focal_fast, focal_charged = get_default_moveset(
                    args.species, league=args.league, shadow=args.shadow)
                opponents.append(args.species)
                opp_movesets_full.append((focal_fast, focal_charged))
                focal_in_opponents = True
                logger.info(f"  (added {args.species} to opponents for mirror analysis)")
            except (KeyError, ValueError):
                pass
        opponent_label = f"PvPoke group: {args.group} ({len(opponents)} mons)"
        logger.info(f"  Opponents: {opponent_label}")
    elif args.opponents_file:
        # Read a custom opponent list from a text file. One opponent per
        # non-blank, non-comment line. See `_parse_opponent_pool_line` for
        # the per-line format (bare speciesName, or pipe-delimited overrides
        # like 'Forretress | fast=BUG_BITE'). Focal species appended for
        # mirror analysis if not already present.
        path = args.opponents_file
        opponents = []
        opp_movesets_full = []
        n_variants = 0
        with open(path) as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith('#'):
                    continue
                try:
                    display, base, is_shadow, fast_ov, charged_ov = (
                        _parse_opponent_pool_line(line))
                except ValueError as _e:
                    logger.warning(f"skipping malformed pool line: {_e}")
                    continue

                # Resolve missing pieces from the PvPoke default moveset.
                if fast_ov is None or charged_ov is None:
                    try:
                        d_fast, d_charged = get_default_moveset(
                            base, league=args.league, shadow=is_shadow)
                    except (KeyError, ValueError) as _e:
                        logger.warning(f"skipping {display}: {_e}")
                        continue
                else:
                    d_fast, d_charged = None, None
                fast_id = fast_ov if fast_ov is not None else d_fast
                charged_ids = (
                    list(charged_ov) if charged_ov is not None else list(d_charged))

                opponents.append(display)
                opp_movesets_full.append((fast_id, charged_ids))
                if fast_ov is not None or charged_ov is not None:
                    register_opponent_variant(display, base, is_shadow)
                    n_variants += 1

        # The mirror entry must match the focal's FORM: a shadow focal's
        # mirror is '<species> (Shadow)' (shadow stats + shadow-rankings
        # moveset). Appending the plain name would sim a chimera mirror
        # (shadow moveset on non-shadow stats).
        _mirror_name = args.species + (' (Shadow)' if args.shadow else '')
        if _mirror_name not in opponents:
            try:
                focal_fast, focal_charged = get_default_moveset(
                    args.species, league=args.league, shadow=args.shadow)
            except (KeyError, ValueError) as _e:
                # Unranked focal (e.g. a pre-release shadow): no rankings
                # default for the self-mirror. Fall back to the focal's
                # EXPLICIT moveset so the mirror still sims (constructed stats
                # + focal moveset) instead of being silently dropped. The
                # mirror's IVs resolve fine -- resolve_opp_ivs uses the ranked
                # BASE species, only the shadow-form moveset lookup fails.
                if args.fast and args.charged:
                    focal_fast = args.fast
                    focal_charged = [c.strip() for c in args.charged.split(',')]
                    logger.info(f"  (mirror {_mirror_name}: no rankings default, "
                                f"using explicit focal moveset)")
                else:
                    focal_fast = None
                    logger.warning(f"could not append focal species for mirror: {_e}")
            if focal_fast is not None:
                opponents.append(_mirror_name)
                opp_movesets_full.append((focal_fast, focal_charged))
                logger.info(f"  (added {_mirror_name} to opponents for mirror analysis)")
        opponent_label = (f"Custom pool from {os.path.basename(path)} "
                          f"({len(opponents)} mons)")
        if n_variants:
            opponent_label += f", incl. {n_variants} moveset variant(s)"
        logger.info(f"  {len(opponents)} opponents from {path}"
                    + (f" (+{n_variants} moveset variant(s))"
                       if n_variants else ""))
    else:
        # Run-start reproducibility log: record the rankings-cache identity
        # (mtime + content hash + first-5 species) at the moment opponents are
        # resolved, so a dive's log alone pins which rankings vintage it used
        # (the HTML footer carries the same fingerprint for the rendered page).
        log_run_start_fingerprint(args.league)
        opponents = get_top_opponents(args.league, args.opponents)
        # Always include focal species for mirror analysis (append if not in
        # top N). Form-matched: a shadow focal's mirror is the shadow entry.
        _mirror_name = args.species + (' (Shadow)' if args.shadow else '')
        if _mirror_name not in opponents:
            opponents.append(_mirror_name)
            logger.info(f"  (added {_mirror_name} to opponents for mirror analysis)")
        opponent_label = f"Top {len(opponents)} from {args.league} rankings"
        logger.info(f"  {len(opponents)} meta opponents (top from {args.league} rankings)")

        # Resolve opponent movesets from rankings defaults
        opp_movesets_full = []
        to_remove = []
        for opp in opponents:
            try:
                opp_fast, opp_charged = get_default_moveset(opp, league=args.league)
                opp_movesets_full.append((opp_fast, opp_charged))
            except KeyError:
                logger.warning(f"skipping {opp} (no default moveset)")
                to_remove.append(opp)
        for opp in to_remove:
            idx = opponents.index(opp)
            opponents.pop(idx)

    # Auto-include opponents named by TOML anchors so anchor-flip matching
    # works even when those opponents aren't in the top-N rankings. Only
    # fires when a threshold_registry is loaded (explicit or auto-discovered).
    if threshold_registry is not None:
        _sp_for_opps = threshold_registry.species(_thr_species)
        if _sp_for_opps is not None:
            _lt_for_opps = _sp_for_opps.leagues.get(args.league.capitalize())
            if _lt_for_opps is not None:
                _toml_opps = set()
                for _a in _lt_for_opps.anchors.values():
                    _opp = getattr(_a, 'opponent', None) or getattr(_a, 'opponent_species', None)
                    if _opp and _opp not in opponents:
                        _toml_opps.add(_opp)
                for _opp in sorted(_toml_opps):
                    try:
                        _opp_fast, _opp_charged = get_default_moveset(
                            _opp, league=args.league)
                        opponents.append(_opp)
                        opp_movesets_full.append((_opp_fast, _opp_charged))
                    except (KeyError, ValueError):
                        logger.warning(f"TOML anchor opponent {_opp} "
                                       f"has no default moveset, skipping")
                if _toml_opps:
                    _added = sorted(_toml_opps & set(opponents))
                    if _added:
                        logger.info(f"  (added {len(_added)} TOML anchor opponent(s): "
                                    f"{', '.join(_added)})")

    # Append attack-weighted opponent variants for any species that has a
    # `<species>_atk_weighted` shared spread defined. This is how RyanSwag-style
    # atk-weighted sweeps surface alongside rank-1 defaults without editing
    # each per-species TOML. See docs/ryanswag_methodology_gap_analysis.md §1 T9.
    opponents, opp_movesets_full, _atk_added = expand_opponents_with_variants(
        opponents, opp_movesets_full, threshold_registry, args.league,
    )
    if _atk_added:
        logger.info(f"  (added {len(_atk_added)} atk-weighted variant(s): "
                    f"{', '.join(_atk_added)})")

    # Apply project-wide alt-moveset opponent variants from
    # opponent_pools/active_variants.toml (e.g. Forretress (Bug Bite) so
    # every dive sees both fast-move forms without per-pool edits). Skipped
    # via --no-active-variants for clean-baseline reproductions.
    _active_added = _apply_active_variants(
        opponents, opp_movesets_full, args.league,
        skip=args.no_active_variants,
    )
    if _active_added:
        logger.info(f"  (added {len(_active_added)} active alt-moveset "
                    f"variant(s) from active_variants.toml: "
                    f"{', '.join(_active_added)})")

    opp_iv_labels = {'pvpoke': 'PvPoke defaults', 'rank1': 'rank 1 (stat product)', 'both': 'both (PvPoke + rank 1)'}
    opp_iv_label = opp_iv_labels.get(args.opp_ivs, args.opp_ivs)
    logger.info(f"  Shield scenario(s): {shield_scenarios}")
    logger.info(f"  Opponent IVs: {opp_iv_label}")
    if thresholds:
        for name, thresh in thresholds.items():
            logger.info(f"  Threshold: {name} - {_threshold_desc(thresh)}")

    # Determine screen opponents
    if args.group:
        screen_opponents = opponents
        screen_opp_movesets = opp_movesets_full
    else:
        screen_n = args.screen_opponents or args.opponents
        screen_opponents = opponents[:screen_n]
        screen_opp_movesets = opp_movesets_full[:screen_n]

    # Phase 1: Screen movesets
    # For screening and the initial sweep, use 'pvpoke' when 'both' is requested
    opp_iv_mode = 'pvpoke' if args.opp_ivs == 'both' else args.opp_ivs
    # The tier the analysis is computed from (--analysis-tier): the screen,
    # the Phase-2 sweep whose results feed thresholds and the slayer floor,
    # and the blob's state['analysis_mode'].
    analysis_tier = args.analysis_tier or 'pvpoke'
    analysis_mode = compose_mode(opp_iv_mode, policy=analysis_tier)
    # Resolve the reference (meta) moveset up front so the screen can prefer it
    # for the landing slot on a near-tie. Deterministic lookup, no sim.
    _ref_for_screen = resolve_reference_moveset(
        args.species, args.league, args.shadow, args.reference)
    surviving = screen_movesets(
        args.species, movesets, args.league, args.shadow,
        screen_opponents, screen_opp_movesets, shield_scenarios,
        args.top_movesets, opp_iv_mode=opp_iv_mode,
        threshold_registry=threshold_registry,
        mechanics=args.mechanics,
        reference_moveset=_ref_for_screen,
        policy_tier=analysis_tier,
    )

    # Rule 3 (dive_registry "MOVESET RULES"): a shadow/plain pair renders the
    # union of both forms' screened sets. Screen the partner form here, under
    # the partner's own pins, exactly as its own dive does (same enumeration,
    # same screen inputs, so the result is deterministic and the partner page
    # lands on the same union from its side). Own survivors keep their order;
    # the landing moveset (index 0) is unchanged.
    if args.union_with_form:
        _partner_shadow = args.union_with_form == 'shadow'
        if _partner_shadow == bool(args.shadow):
            sys.exit(f"--union-with-form {args.union_with_form} names this dive's "
                     f"own form; the partner must be the other form")
        _p_charged = ([c.strip() for c in args.union_charged.split(',')]
                      if args.union_charged else None)
        _p_movesets = enumerate_movesets(args.species, args.union_fast, _p_charged,
                                         cd_prep_fast=_cd_prep_fast,
                                         cd_prep_charged=_cd_prep_charged,
                                         no_single_charged=args.no_single_charged)
        _p_ref = resolve_reference_moveset(
            args.species, args.league, _partner_shadow, args.union_reference)
        logger.info(f"  Union with {args.union_with_form} form: screening its "
                    f"{len(_p_movesets)} candidate moveset(s)")
        _p_surviving = screen_movesets(
            args.species, _p_movesets, args.league, _partner_shadow,
            screen_opponents, screen_opp_movesets, shield_scenarios,
            args.top_movesets, opp_iv_mode=opp_iv_mode,
            threshold_registry=threshold_registry,
            mechanics=args.mechanics,
            reference_moveset=_p_ref,
            policy_tier=analysis_tier,
        )
        if _p_ref is not None:
            _p_surviving = sweep.union_movesets(_p_surviving, [list(_p_ref)])
        _before = len(surviving)
        surviving = sweep.union_movesets(surviving, _p_surviving)
        logger.info(f"  Union with {args.union_with_form} form: "
                    f"{len(surviving) - _before} moveset(s) added "
                    f"({_before} own + partner set of {len(_p_surviving)})")

    # D9 (DRY review 2026-08-05 entry 12): ONE resolved knob block for every
    # iv_sweep call below (Phase 2, the extra composite modes, the reference
    # sweep, the base-form census, the best-buddy pass). Everything in it is
    # constant for the whole dive; only the moveset, the composite mode, and
    # the two opt-in axes (capture_energy / focal_max_level) vary per call.
    # Both inputs are final by here: log_path is set once at init_logger, and
    # threshold_registry took its last merge in the threshold-loading block.
    sweep_kwargs = SweepConfig.from_args(
        args, log_path=log_path,
        threshold_registry=threshold_registry).as_kwargs()
    # Without the disk cache, a column that two sweeps of this run share
    # (same focal and column keys) is simmed once and served from memory.
    if args.no_sweep_cache:
        sweep_kwargs['column_memo'] = {}

    # Phase 2: Full IV sweep for each surviving moveset
    all_moveset_results = []
    main_slayer_iter_result = None  # populated by first moveset's --mirror-slayer pass
    # (fast, charged, shields, cache data) of that pass: seeds the L51 pass.
    _l50_slayer_seed = None
    # Every Phase-2 sweep (each moveset's analysis mode and, for the page,
    # its other modes) as one ordered list, run beside the slayer when it
    # runs (sweep.background_sweeps), else as one iv_sweep_batch at moveset
    # 0. _page_out: {(moveset index, mode): _page_take's part of the result}.
    _page = _page_calls(
        args, surviving, analysis_mode,
        _composite_modes(args, opp_iv_mode)[0] if args.html else [],
        opponents, opp_movesets_full, shield_scenarios, sweep_kwargs)
    _page_takes = [_page_take(analysis_mode, mode) for _, mode, _ in _page]
    _page_out = None
    for mi, (fast_id, charged_ids) in enumerate(surviving):
        label = moveset_label(fast_id, charged_ids)
        logger.info(f"  Phase 2 [{mi+1}/{len(surviving)}]: {label}")
        logger.info(f"    Simming 4096 IVs × {len(opponents)} opponents "
                    f"× {len(shield_scenarios)} scenario(s)...")
        slayer_iter_result = None
        if mi == 0:
            # Prefer the form-matched mirror entry (shadow focal -> shadow
            # opponent); fall back to a form-stripped match so a plain
            # focal still finds a shadow-only pool entry.
            _mirror_name = args.species + (' (Shadow)' if args.shadow else '')
            mirror_idx = None
            for oi, opp_name in enumerate(opponents):
                if opp_name == _mirror_name:
                    mirror_idx = oi
                    break
            if mirror_idx is None:
                for oi, opp_name in enumerate(opponents):
                    if opp_name.replace(' (Shadow)', '') == args.species:
                        mirror_idx = oi
                        break
            # Moveset 0's sweep runs beside the slayer too: the slayer
            # reads none of its results (only mirror_idx, from the
            # opponent list), and they are post-processed below once
            # both are done.
            if args.mirror_slayer and mirror_idx is not None:
                logger.info(f"  Mirror slayer iteration (metric={args.mirror_slayer_metric}, "
                            f"max_rounds={args.mirror_slayer_rounds}):")
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                from slayer_cache import SlayerCache, compute_cache_key
                from sweep_cache import normalize_policy_for_pair
                base = get_species(args.species)
                base_stats_dict = {'atk': base['atk'], 'def': base['def'], 'hp': base['hp']}
                fast_moves_db, charged_moves_db = get_moves()
                # The slayer iteration builds its mirror cohort at the league's
                # effective focal level cap (iterative_slayer_discovery passes
                # focal_max_level=None, so build_focal_meta falls back to this
                # global — which --max-level mutates at parse time). Key on it so
                # two runs at different --max-level can't serve each other's stale
                # scores (bug #4, 2026-06-27).
                _slayer_focal_cap = LEAGUE_MAX_LEVEL.get(args.league, MAX_CPM_LEVEL)
                cache_key = compute_cache_key(
                    args.species, args.league, args.shadow,
                    fast_moves_db.get(fast_id, {}),
                    [charged_moves_db.get(cid, {}) for cid in charged_ids],
                    base_stats_dict,
                    shield_scenarios=shield_scenarios,
                    iv_floor=args.iv_floor,
                    focal_max_level=_slayer_focal_cap,
                    mechanics=args.mechanics,
                    policy_tier=analysis_tier,
                )
                # The turn-mechanics model is part of cache_key as of 2026-09-02
                # (compute_cache_key, keyed so 'legacy' contributes nothing and no
                # existing file was invalidated), so a 'new'-mechanics run keys
                # distinctly and can be cached like any other. This used to
                # force-disable the disk cache under --mechanics new, which made
                # every new-mechanics re-dive cold forever.
                slayer_cache = SlayerCache(
                    cache_key=cache_key,
                    disk=not args.no_cache,
                    # Scenario fields for the v5 sidecar -> let migrate_cache apply
                    # a predicate (e.g. bandaid[910] self-debuff) without unpickling.
                    # Slayer is a MIRROR, so the focal moveset IS both sides.
                    # A strat-tier mirror adds 'policy' (the sweep column
                    # tag), absent for PvPoke as in column_key_fields.
                    scenario={'species': args.species, 'league': args.league,
                              'shadow': bool(args.shadow), 'fast': fast_id,
                              'charged': list(charged_ids),
                              **({} if analysis_tier == 'pvpoke' else
                                 {'policy': normalize_policy_for_pair(
                                     analysis_tier, args.species,
                                     args.species)})})

                # The first slayer round's opponent: PvPoke default
                try:
                    _lv, da, dd, ds = pvpoke_default_ivs(args.species, league=args.league)
                    initial_opp_iv = (da, dd, ds)
                except (KeyError, ValueError):
                    initial_opp_iv = None

                if initial_opp_iv:
                    t_iter = time.time()
                    # The slayer reads none of the sweeps below (the Phase 2
                    # movesets and the page's re-sweeps), and they read
                    # nothing it produces, so they fill the pool beside its
                    # rounds instead of each running alone after it.
                    slayer_iter_result, _bg_outs = sweep.background_sweeps(
                        [kw for *_, kw in _page], list(_page_takes),
                        lambda: iterative_slayer_discovery(
                            args.species, args.league, args.shadow,
                            fast_id, charged_ids, shield_scenarios,
                            initial_opp_iv,
                            max_rounds=args.mirror_slayer_rounds,
                            top_per_round=args.mirror_slayer_pool,
                            cache=slayer_cache,
                            metric=args.mirror_slayer_metric,
                            iv_floor=args.iv_floor,
                            log_path=log_path, verbose=args.verbose,
                            reserve_cpus=args.reserve_cpus,
                            mechanics=args.mechanics,
                            policy_tier=analysis_tier,
                        ))
                    _l50_slayer_seed = (fast_id, list(charged_ids),
                                        list(shield_scenarios),
                                        slayer_cache.data)
                    _page_out = dict(zip(
                        ((m, mode) for m, mode, _ in _page), _bg_outs))
        t0 = time.time()

        if _page_out is None:
            # No slayer to run beside: the same list as one batch.
            _page_out = dict(zip(
                ((m, mode) for m, mode, _ in _page),
                sweep.iv_sweep_batch([kw for *_, kw in _page],
                                     take=_page_takes)))
        (results, n_sims, canonical_scores, canonical_meta,
         canonical_energy) = _page_out.pop((mi, analysis_mode))

        elapsed = time.time() - t0
        rate = n_sims / elapsed if elapsed > 0 else 0
        logger.info(f"    {n_sims:,} sims in {elapsed:.1f}s ({rate:,.0f} sims/s)")

        # Auto-discover thresholds from the first moveset if none provided
        if thresholds is None and mi == 0:
            auto = auto_discover_thresholds(results)
            if auto:
                thresholds = auto
                logger.info(f"    Auto-discovered {len(thresholds)} threshold tier(s):")
                for name, thresh in thresholds.items():
                    logger.info(f"      {name}: {_threshold_desc(thresh)}")

        # Slayer discovery: always check for mirror slayer thresholds on first moveset
        if mi == 0:
            if mirror_idx is not None:
                slayer_thresh, slayer_scored = discover_slayer_thresholds(
                    results, mirror_idx, len(shield_scenarios)
                )
                if slayer_scored:
                    # Community nicknames for slayer builds. Default = full species name.
                    SLAYER_NICKNAMES = {
                        'Annihilape': 'Ape',
                        'Galarian Stunfisk': 'GFisk',
                        'Stunfisk (Galarian)': 'GFisk',
                    }
                    short = SLAYER_NICKNAMES.get(args.species, args.species)
                    slayer_name = f'{short} Slayer'

                    max_wins = slayer_scored[0][0]
                    n_winners = sum(1 for w, _, _ in slayer_scored if w == max_wins)
                    n_total = len(slayer_scored)
                    n_scen = len(shield_scenarios)

                    if slayer_thresh and any(v > 0 for v in slayer_thresh.values()):
                        logger.info(f"    {slayer_name}: {n_winners}/{n_total} IVs win {max_wins}/{n_scen} mirror scenarios")
                        logger.info(f"      Required floor: {_threshold_desc(slayer_thresh)}")
                        # Cost analysis: best slayer IV's avg score vs best avg score IV
                        top_slayer = slayer_scored[0][2]
                        top_avg_iv = results[0]
                        avg_diff = top_slayer['avg_score'] - top_avg_iv['avg_score']
                        logger.info(f"      Best slayer IV: {top_slayer['atk_iv']}/{top_slayer['def_iv']}/{top_slayer['sta_iv']} "
                                    f"(avg score {top_slayer['avg_score']:.1f}, "
                                    f"vs avg-best {top_avg_iv['avg_score']:.1f}, cost {avg_diff:+.1f})")
                        if thresholds is None:
                            thresholds = {}
                        if slayer_name not in thresholds:
                            new_thresholds = {slayer_name: slayer_thresh}
                            new_thresholds.update(thresholds)
                            thresholds = new_thresholds
                    elif max_wins == n_scen:
                        logger.info(f"    {slayer_name}: all IVs win the mirror - no slayer threshold needed")
                    elif max_wins == 0:
                        logger.info(f"    {slayer_name}: no IV beats the mirror")
                    else:
                        logger.info(f"    {slayer_name}: {n_winners}/{n_total} IVs win {max_wins}/{n_scen} mirror scenarios "
                                    f"but no clear stat floor distinguishes them")

        # Iterative slayer discovery (Nash-style) on the first moveset
        if mi == 0 and args.mirror_slayer and mirror_idx is not None:
            if initial_opp_iv:
                # Early-exit shapes from iterative_slayer_discovery return
                # a dict with only an 'error' key (e.g. when the initial
                # opponent IV is pruned by --species-iv-floor). Convert
                # to an empty-but-valid stub so the downstream slayer
                # processing block runs as a no-op rather than crashing
                # on missing keys ('rounds_run', 'history', etc.).
                if 'error' in slayer_iter_result:
                    logger.warning(f"Slayer iteration skipped: "
                                   f"{slayer_iter_result['error']}")
                    slayer_iter_result = {
                        'history': [], 'final': [],
                        'rounds_run': 0, 'converged': False,
                        'cache_stats': '(skipped)',
                        'resolved_anchors': [],
                        'categories': {},
                    }
                # Stash the metric/rounds for HTML rendering
                slayer_iter_result['metric'] = args.mirror_slayer_metric
                slayer_iter_result['max_rounds_arg'] = args.mirror_slayer_rounds
                slayer_cache.save()
                elapsed_iter = time.time() - t_iter
                logger.info(f"    {slayer_iter_result['rounds_run']} rounds in {elapsed_iter:.1f}s "
                            f"({'converged' if slayer_iter_result['converged'] else 'max rounds'})")
                logger.info(f"    {slayer_iter_result['cache_stats']}")
                # Show per-round top counts
                for ri, top in enumerate(slayer_iter_result['history']):
                    if not top:
                        continue
                    max_w = top[0]['total_wins']
                    n_at_max = sum(1 for r in top if r['total_wins'] == max_w)
                    # How many unique stat profiles (deduped opponents for next round)
                    n_unique = len({(round(r['atk'], 4), round(r['def_'], 4), int(r['hp'])) for r in top})
                    logger.info(f"    Round {ri}: {len(top)} IVs in pool "
                                f"({n_unique} unique stat profiles, "
                                f"{n_at_max} at max wins {max_w}, "
                                f"top avg score: {top[0]['avg_score']:.1f})")

                # Resolve anchors so build_slayer_archetypes can tag each IV
                # with what it clears. Two layers feed the resolver:
                #   1. Explicit anchors from --thresholds + --anchor-file +
                #      --anchor (already in threshold_registry).
                #   2. Auto-generated fallback anchors (built per-run from
                #      the dive's opponent set + survivor cohort) for any
                #      anchor kind the user did NOT explicitly provide.
                survivors = slayer_iter_result['final']
                resolved = []
                if survivors:
                    try:
                        # Raises on miss exactly like the bare next() this
                        # replaced; the enclosing except turns either into
                        # the "anchor resolution failed" warning.
                        focal_entry_for_anchors = get_pokemon_entry(args.species)
                        focal_types_for_anchors = parse_types(focal_entry_for_anchors)
                        fm_dict = fast_moves_db.get(fast_id) or {}
                        cm_dicts = [charged_moves_db[c] for c in charged_ids
                                    if c in charged_moves_db]
                        moves_for_anchors = []
                        if fm_dict:
                            moves_for_anchors.append(fm_dict)
                        moves_for_anchors.extend(cm_dicts)
                        # The BP scan range should span the full possible
                        # focal atk space for this species, not the cohort
                        # range. With a converged cohort atk range collapses
                        # to almost a single point and Level 3 enumeration
                        # finds nothing - the interesting BPs lie BELOW the
                        # cohort (already cleared by every survivor), and we
                        # want to tag each survivor with which ones it passes.
                        all_ivs = iv_rank(
                            args.species, league=args.league, shadow=args.shadow,
                        )
                        all_atks = [iv['atk'] for iv in all_ivs]
                        atk_min = min(all_atks)
                        atk_max = max(all_atks)
                        all_defs = [iv['def_'] for iv in all_ivs]
                        def_min = min(all_defs)
                        def_max = max(all_defs)

                        # Determine which anchor kinds the user already
                        # provided so the auto-fallback only fills gaps.
                        existing_kinds: set[str] = set()
                        if threshold_registry is not None:
                            sp_explicit = threshold_registry.species(_thr_species)
                            if sp_explicit is not None:
                                lt_explicit = sp_explicit.leagues.get(
                                    args.league.capitalize()
                                )
                                if lt_explicit is not None:
                                    for a in lt_explicit.anchors.values():
                                        existing_kinds.add(a.kind)

                        survivor_iv_tuples = [r['iv'] for r in survivors]
                        auto_overlay = build_auto_anchors(
                            species=_thr_species,
                            league=args.league,
                            opponent_species=list(opponents),
                            fast_move_id=fast_id,
                            survivor_ivs=survivor_iv_tuples,
                            existing_anchor_kinds=existing_kinds,
                            shadow=args.shadow,
                        )
                        # Merge: auto is the base, explicit overlays it so
                        # any user-provided anchor wins on collision (we
                        # already gate by kind so collisions shouldn't
                        # happen, but defense in depth).
                        if threshold_registry is None:
                            effective_registry = auto_overlay
                        else:
                            effective_registry = auto_overlay.merge(threshold_registry)

                        # Count how many auto vs explicit for the log line
                        n_auto_anchors = 0
                        sp_auto = auto_overlay.species(_thr_species)
                        if sp_auto is not None:
                            lt_auto = sp_auto.leagues.get(
                                args.league.capitalize()
                            )
                            if lt_auto is not None:
                                n_auto_anchors = len(lt_auto.anchors)

                        resolved = resolve_anchors(
                            effective_registry, _thr_species, args.league,
                            moves_for_anchors, focal_types_for_anchors,
                            atk_min, atk_max,
                            def_min=def_min, def_max=def_max,
                            focal_shadow=args.shadow,
                        )
                        if resolved:
                            n_parents = len({r.parent for r in resolved})
                            n_auto_parents = len({
                                r.parent for r in resolved
                                if r.parent.startswith('auto_')
                            })
                            logger.info(f"    Resolved {len(resolved)} anchors "
                                        f"({n_parents} parents, "
                                        f"{n_auto_parents} auto-generated)")
                    except Exception as e:
                        logger.warning(f"anchor resolution failed: {e}")
                        resolved = []

                # Stash on the iter_result for HTML rendering
                slayer_iter_result['resolved_anchors'] = resolved

                categories = build_slayer_archetypes(
                    results, resolved_anchors=resolved,
                    iter_result=slayer_iter_result,
                    cmp_first_n=args.mirror_slayer_show,
                )
                # Build cross-category map (IV -> set of category names)
                iv_categories = {}
                for cn, civs in categories.items():
                    for r in civs:
                        iv_categories.setdefault(r['iv'], set()).add(cn)
                CAT_AB = {'Anchors-First Slayer': 'AF', 'CMP-First Slayer': 'CF'}
                logger.info(f"    IV space classified into "
                            f"{sum(1 for v in categories.values() if v)} "
                            f"archetypes: "
                            + ', '.join(f"{cn} ({len(civs)})"
                                        for cn, civs in categories.items()
                                        if civs))
                for cat_name, cat_ivs in categories.items():
                    if not cat_ivs:
                        continue
                    # Console view: show top `mirror_slayer_show` per category
                    shown = cat_ivs[:args.mirror_slayer_show]
                    logger.debug(f"      {cat_name} ({len(shown)} of {len(cat_ivs)}):")
                    for r in shown:
                        a, d, s = r['iv']
                        others = sorted(iv_categories.get(r['iv'], set()) - {cat_name})
                        also = ' [+' + ''.join(CAT_AB.get(o, '?') for o in others) + ']' if others else ''
                        tag_bits = []
                        for parent, subs in sorted(r.get('_anchor_tags', {}).items()):
                            labels = [a.label or a.name for a in subs]
                            tag_bits.append(f"{parent}[{','.join(labels)}]")
                        tag_str = ' ' + ' '.join(tag_bits) if tag_bits else ''
                        cmp_str = (f" cmp {r['top_mirror_cmp']:.0f}%"
                                   if r.get('top_mirror_cmp') is not None else '')
                        logger.debug(f"        {a:2d}/{d:2d}/{s:2d}  "
                                     f"atk={r['atk']:.2f} def={r['def_']:.2f} hp={r['hp']}  "
                                     f"anchors {r['n_parents_cleared']}/"
                                     f"{r['n_counted_parents']}{cmp_str} "
                                     f"avg {r['avg_score']:.1f}{also}{tag_str}")
                # Stash for HTML rendering
                slayer_iter_result['categories'] = categories
                main_slayer_iter_result = slayer_iter_result

        # Classify by thresholds if provided
        if thresholds:
            for r in results:
                r['_tier'] = classify_iv(r, thresholds)
            tier_counts = {}
            for r in results:
                t = r.get('_tier')
                if t:
                    tier_counts[t] = tier_counts.get(t, 0) + 1
            logger.info(f"    Threshold hits: {tier_counts if tier_counts else 'none'}")

        # Emit the top-20 table as RESULT records so the console output
        # stays column-aligned (no timestamp prefix); the file handler
        # still captures each line with full detail.
        logger.result('')
        logger.result(f"    Top 20 IV spreads by average battle score:")
        hdr = (f"    {'Rank':>4s}  {'IVs':>8s}  {'Lvl':>5s}  {'CP':>4s}  "
               f"{'Atk':>7s}  {'Def':>7s}  {'HP':>3s}  "
               f"{'SP Rank':>7s}  {'Avg Score':>9s}")
        if thresholds:
            hdr += f"  {'Tier':>12s}"
        logger.result(hdr)
        logger.result(f"    {'-' * (70 + (14 if thresholds else 0))}")
        for r in results[:20]:
            line = (f"    {r['battle_rank']:4d}  "
                    f"{r['atk_iv']:2d}/{r['def_iv']:2d}/{r['sta_iv']:2d}  "
                    f"{r['level']:5.1f}  {r['cp']:4d}  "
                    f"{r['atk']:7.2f}  {r['def_']:7.2f}  {r['hp']:3d}  "
                    f"{'#'+str(r['sp_rank']):>7s}  {r['avg_score']:9.1f}")
            if thresholds:
                tier = r.get('_tier', '')
                line += f"  {tier or '':>12s}"
            logger.result(line)
        logger.result('')

        all_moveset_results.append((fast_id, charged_ids, results,
                                     canonical_scores, canonical_meta,
                                     canonical_energy))

    # HTML output
    if args.html:
        # Interactive HTML (the only mode since the 2026-06-12 S7
        # cleanup deleted static generate_html).
        # Interactive mode: embed all data, JS-driven dropdowns.
        # Determine composite (opp_iv, bait, energy) modes to run. The
        # axis is 3D: opp-IVs × bait-shields × energy-lead. Composite
        # modes are encoded as a string ('pvpoke', 'pvpoke:nobait',
        # 'rank1:e1', 'rank1:nobait:e2', ...) so score_arrays key
        # format ``f'{mi}_{mode}'`` doesn't need schema changes.
        opp_iv_modes_to_run, _bait_modes = _composite_modes(args, opp_iv_mode)

        # Scenario expansion for interactive mode happens BEFORE Phase 2
        # (see the parse block after format_cli_args), so Phase 2 already
        # ran with the right scenarios. Repack its results and file the
        # page's other composite modes (extra opp-IV mode, bait, energy,
        # policy), which ran in the same _page_calls list. The cached Phase
        # 2 result is the analysis mode's (``analysis_mode``, bait-on).
        cached_mode = analysis_mode
        assert len(_page_out) == len(_page) - len(all_moveset_results)
        for _mi, mode, _kw in _page:
            if mode != analysis_mode:
                logger.info(f"  Running "
                            f"{moveset_label(_kw['fast_id'], _kw['charged_ids'])} "
                            f"({mode_pretty_label(mode)})...")
        new_results = []
        for mi, (fast_id, charged_ids, results, cs, cm, ce) in enumerate(
                all_moveset_results):
            scores_by_mode = {cached_mode: cs}
            energy_by_mode = {cached_mode: ce} if ce is not None else None
            for mode in opp_iv_modes_to_run:
                if mode in scores_by_mode:
                    continue
                n2, cs2, ce2 = _page_out.pop((mi, mode))
                logger.info(f"    {moveset_label(fast_id, charged_ids)} "
                            f"({mode_pretty_label(mode)}): {n2:,} sims")
                scores_by_mode[mode] = cs2
                if energy_by_mode is not None:
                    energy_by_mode[mode] = ce2
            new_results.append((fast_id, charged_ids, results,
                                scores_by_mode, cm, energy_by_mode))
        all_moveset_results = new_results

        # Resolve and run reference moveset
        reference_idx = -1
        ref_moveset = resolve_reference_moveset(
            args.species, args.league, args.shadow, args.reference)
        if ref_moveset:
            ref_fast, ref_charged = ref_moveset
            ref_label = moveset_label(ref_fast, ref_charged)
            # Check if reference is already a surviving moveset.
            # Compare canonical (fast, sorted-charged) tuples, NOT label
            # strings: screened movesets carry sorted charged pairs but
            # --reference / rankings order is arbitrary, and a label
            # mismatch on the same pair re-sweeps the reference AND
            # emits a duplicate moveset page (2026-06-02 incident,
            # previously patched only by a comment-enforced ordering
            # convention in run_website_dives.py).
            ref_key = (ref_fast, tuple(sorted(ref_charged)))
            for mi, entry in enumerate(all_moveset_results):
                if (entry[0], tuple(sorted(entry[1]))) == ref_key:
                    reference_idx = mi
                    break
            if reference_idx < 0:
                # Run reference sweep
                logger.info(f"  Reference sweep: {ref_label}")
                ref_scores_by_mode = {}
                ref_energy_by_mode = {} if args.compare_energy else None
                ref_meta = None
                # One batch (_mode_sweeps). Nothing reads the reference's
                # per-IV results (its all_moveset_results slot), so no
                # sweep keeps them.
                _ref_out = _mode_sweeps(_mode_calls(
                    opp_iv_modes_to_run,
                    species=args.species, fast_id=ref_fast,
                    charged_ids=ref_charged, league=args.league,
                    shadow=args.shadow, opponents=opponents,
                    opp_movesets=opp_movesets_full,
                    shield_scenarios=shield_scenarios,
                    capture_energy=args.compare_energy,
                    want_results=False, **sweep_kwargs), '')
                for mode, (_n, ref_cs, ref_cm, ref_ce) in zip(
                        opp_iv_modes_to_run, _ref_out):
                    ref_scores_by_mode[mode] = ref_cs
                    if ref_energy_by_mode is not None:
                        ref_energy_by_mode[mode] = ref_ce
                    if ref_meta is None:
                        ref_meta = ref_cm
                reference_idx = len(all_moveset_results)
                all_moveset_results.append((ref_fast, ref_charged, None,
                                            ref_scores_by_mode, ref_meta,
                                            ref_energy_by_mode))

        # Build moveset_data for interactive HTML
        moveset_data = []
        for entry in all_moveset_results:
            fast_id, charged_ids = entry[0], entry[1]
            scores_by_mode = entry[3]
            meta = entry[4]
            energy_by_mode = entry[5] if len(entry) > 5 else None
            _md = {
                'label': moveset_label_raw(fast_id, charged_ids),
                'scores': scores_by_mode,
                'meta': meta,
            }
            if energy_by_mode is not None:
                # mode -> flat energy list (same shape/order as 'scores'); plus
                # per-move energy so the compare widget can break leftover energy
                # into fast-move-equivalents + fractions of each charged move.
                _fm_db, _cm_db = get_moves()
                _md['energy'] = energy_by_mode
                # ONE abbreviation rule (deep_dive_analysis.move_abbr):
                # id-derived, never label-derived -- gamemaster labels
                # truncate ('Weather Ball (Fire)' -> 'WB(') and collide
                # (both AURA_WHEELs read 'Aura Wheel').
                def _mv_abbr(mid):
                    return analysis.move_abbr(mid)
                _md['energy_moves'] = {
                    'fast': {'abbr': _mv_abbr(fast_id),
                             'gain': _fm_db[fast_id].get('energyGain', 0)},
                    'charged': [{'abbr': _mv_abbr(cid), 'cost': _cm_db[cid]['energy']}
                                for cid in charged_ids],
                }
            moveset_data.append(_md)

        # ---- Item 5: base-form sim pass (shadow / Female-sex focals only) ----
        # The dive card's "N newly guaranteed vs base form" line needs a SECOND
        # focal sim at base stats over the SAME opponents + scenarios + modes +
        # 4096 IV grid. The shadow boost (or sibling base stats) reshapes
        # win/loss MEMBERSHIP, so the base census can't be scaled from the
        # shadow set -- it's a real re-sim. Only moveset 0 feeds the card, so
        # we re-sim only that moveset. Opponents are unchanged, so the existing
        # opponent cache / sweep machinery is reused (no opponent re-sim).
        _base_focal = base_form_focal(args.species, args.shadow)
        if _base_focal and moveset_data:
            _base_species, _base_shadow, _base_disp = _base_focal
            _b_fast, _b_charged = all_moveset_results[0][0], all_moveset_results[0][1]
            logger.info(f"  Base-form census pass: {_base_disp} "
                        f"(item 5; reuses opponent cache)")
            # Only the analysis tier's modes: the census is analysis (its
            # render loop reads rendering.analysis_modes), so a both-tier
            # dive's other tier would be swept for nothing (CRITIQUE2 F2).
            _base_modes = rendering.analysis_modes(
                {'opp_iv_modes': opp_iv_modes_to_run,
                 'analysis_mode': analysis_mode})
            # No capture_energy here on purpose: the census discards
            # everything but the score array.
            _base_out = _mode_sweeps(_mode_calls(
                _base_modes,
                species=_base_species, fast_id=_b_fast,
                charged_ids=_b_charged, league=args.league,
                shadow=_base_shadow, opponents=opponents,
                opp_movesets=opp_movesets_full,
                shield_scenarios=shield_scenarios,
                want_results=False, **sweep_kwargs), 'base')
            moveset_data[0]['scores_base'] = {
                mode: _bcs for mode, (_bn, _bcs, _, _) in zip(_base_modes,
                                                               _base_out)}
            moveset_data[0]['base_form'] = {
                'species': _base_species, 'shadow': _base_shadow,
            }

        # ---- Best-buddy / L51 pass: a second focal sweep one level higher ----
        # When best-buddy is enabled and actually changes some IV's level, run
        # the WHOLE sweep again at the alt cap (focal-only -- opponents stay at
        # their league level, so opponent columns are reused). Both grids are
        # carried on moveset_data so the dive can toggle the entire view (card +
        # scatter + prose) between league-default and best-buddy L51. The
        # base-form census pass above is the template (reuses the opponent cache).
        from gopvpsim.pokemon import bestbuddy_caps as _bestbuddy_caps
        _bb_default_cap, _bb_alt_cap = _bestbuddy_caps(args.league)
        # Per-species [Species.best_buddy] TOML override (persists across
        # re-dives, like cd_prep). Resolution precedence (high -> low):
        #   --best-buddy on/off  >  TOML compute  >  league policy (GL + UL on)
        #   --best-buddy-display >  TOML default_display  >  league default cap
        _bb_toml = _read_best_buddy_toml(args.species, args.shadow)
        if args.best_buddy == 'on':
            _bb_want = True
        elif args.best_buddy == 'off':
            _bb_want = False
        elif _bb_toml.get('compute') is not None:
            _bb_want = bool(_bb_toml['compute'])
        else:  # auto: default-on for Great + Ultra; Master/Little no-op
            # Great mirrors Ultra (2026-06-28): the focal best-buddy pass only
            # runs the expensive L51 sweep when it actually changes a spread
            # (_bb_active); CP-capped GL focals just do the cheap metadata no-op
            # check and show the "best-buddy changes nothing here" note.
            _bb_want = args.league in ('great', 'ultra')
        _bb_active = False
        _bb_note = None
        if _bb_want and _bb_alt_cap != _bb_default_cap and moveset_data:
            # Cheap metadata-time no-op check: if no IV's level moves between the
            # two caps, best-buddy changes nothing -- skip the second sweep.
            _md_def = compute_iv_metadata(args.species, args.league,
                                          shadow=args.shadow, iv_floor=args.iv_floor,
                                          focal_max_level=_bb_default_cap)
            _md_alt = compute_iv_metadata(args.species, args.league,
                                          shadow=args.shadow, iv_floor=args.iv_floor,
                                          focal_max_level=_bb_alt_cap)
            _bb_active = any(a['level'] != b['level']
                             for a, b in zip(_md_def, _md_alt))
            if not _bb_active:
                _bb_note = (
                    f"Best-buddy doesn't change any spread for "
                    f"{pretty_species(args.species)} in {args.league.title()} "
                    f"League -- every IV is already CP-capped below level "
                    f"{_bb_alt_cap:g}.")
        if _bb_active:
            logger.info(f"  Best-buddy pass: focal at L{_bb_alt_cap:g} "
                        f"(everything-toggles; reuses opponent cache)")
            # The L51 meta, in the canonical order every sweep returns.
            _meta_alt = [(m['atk_iv'], m['def_iv'], m['sta_iv'], m['level'],
                          m['cp'], m['atk'], m['def_'], m['hp'])
                         for m in _md_alt]
            _blk = len(shield_scenarios) * len(opponents)
            # Every moveset's L51 sweeps run as ONE batch (_mode_sweeps), so
            # each strat mode pairs with its PvPoke twin; then each moveset
            # files its own.
            _bb_calls, _bb_moved = [], []
            for mi, md in enumerate(moveset_data):
                _bb_f, _bb_c = all_moveset_results[mi][0], all_moveset_results[mi][1]
                # An IV whose level is the same at both caps has the same
                # stats, and opponents do not depend on the focal cap, so its
                # L51 rows are its L50 rows: sweep only the IVs that move and
                # take the rest from this moveset's L50 planes. Not with the
                # disk sweep cache, whose columns hold the whole IV grid:
                # there the full sweep below gets base_max_level and builds
                # each missing L51 column from the cached L50 one instead.
                _moved = None
                if (not sweep_kwargs.get('use_sweep_cache')
                        and len(md['meta']) == len(_meta_alt)
                        and all(a[:3] == b[:3]
                                for a, b in zip(md['meta'], _meta_alt))):
                    _moved = [i for i, (a, b) in enumerate(zip(md['meta'],
                                                                _meta_alt))
                              if a[3] != b[3]] or None
                _bb_moved.append(_moved)
                if _moved is not None:
                    _kw = dict(sweep_kwargs, column_memo=None,
                               iv_subset=_moved)
                else:
                    _kw = dict(sweep_kwargs, base_max_level=_bb_default_cap)
                _bb_calls += _mode_calls(
                    opp_iv_modes_to_run,
                    species=args.species, fast_id=_bb_f, charged_ids=_bb_c,
                    league=args.league, shadow=args.shadow,
                    opponents=opponents, opp_movesets=opp_movesets_full,
                    shield_scenarios=shield_scenarios,
                    focal_max_level=_bb_alt_cap,
                    capture_energy=args.compare_energy,
                    want_results=False, **_kw)
            _bb_out = iter(_mode_sweeps(_bb_calls, f"L{_bb_alt_cap:g}"))
            for md, _moved in zip(moveset_data, _bb_moved):
                _bb_scores = {}
                _bb_energy = {} if args.compare_energy else None
                _bb_meta = None
                for mode in opp_iv_modes_to_run:
                    _bn51, _bcs51, _bcm51, _bce51 = next(_bb_out)
                    if _moved is not None:
                        assert _bcm51 == [_meta_alt[i] for i in _moved]
                        assert len(md['scores'][mode]) == len(_meta_alt) * _blk
                        _bcs51 = _splice_rows(md['scores'][mode], _bcs51,
                                              _moved, _blk)
                        if args.compare_energy:
                            _bce51 = _splice_rows(md['energy'][mode], _bce51,
                                                  _moved, _blk)
                        _bcm51 = _meta_alt
                    _bb_scores[mode] = _bcs51
                    if _bb_energy is not None:
                        _bb_energy[mode] = _bce51
                    if _bb_meta is None:
                        _bb_meta = _bcm51
                md['scores_l51'] = _bb_scores
                md['meta_l51'] = _bb_meta
                if _bb_energy is not None:
                    md['energy_l51'] = _bb_energy
        # default display level: CLI > TOML > league default cap.
        if args.best_buddy_display is not None:
            _bb_display = int(args.best_buddy_display)
        elif _bb_toml.get('default_display') is not None:
            _bb_display = int(_bb_toml['default_display'])
        else:
            _bb_display = int(_bb_default_cap)
        # No-op best-buddy toggle (Michael 2026-06-28: consistent UI -- the
        # toggle appears on every GL/UL page). When best-buddy is wanted for this
        # league but provably changes no IV's level (every IV CP-capped below the
        # alt cap), L51 is byte-identical to L50, so alias the L50 grids as the
        # L51 grids -- ZERO extra sims. The expensive L51 recomputes (the focal
        # sweep above, the slayer cohort below, the collection rankLookupAlt) all
        # stay gated on the *real* _bb_active, so no-op dives cost nothing extra;
        # only the cheap grid aliases + the toggle render are added.
        _bb_noop = bool(_bb_want and _bb_alt_cap != _bb_default_cap
                        and moveset_data and not _bb_active)
        if _bb_noop:
            for md in moveset_data:
                md['scores_l51'] = md['scores']
                md['meta_l51'] = md['meta']
                if md.get('energy'):
                    md['energy_l51'] = md['energy']
        best_buddy = {
            'active': _bb_active or _bb_noop,   # emit flag (drives the toggle)
            'noop': _bb_noop,                   # true => toggling is a no-op
            'default_display': _bb_display,
            'default_cap': _bb_default_cap,
            'alt_cap': _bb_alt_cap,
            'note': _bb_note,
        }

        # (b) Re-converge the mirror cohort AT the best-buddy cap, so the compare
        # widget's CMP pill is like-for-like in best-buddy view (both mirror
        # sides best-buddied) rather than a best-buddy attack vs an L50 cohort.
        # One extra slayer pass, only when best-buddy is active and the L50
        # --mirror-slayer pass actually ran. cache=None, NOT slayer_cache: that
        # SlayerCache is keyed on the L50 focal cap (compute_cache_key's
        # focal_max_level, slayer cache v4+) and stores scores by
        # (focal_idx, opp_idx) alone, so reusing it here would serve L50 scores
        # as L51 ones. None gives iterative_slayer_discovery a throwaway
        # in-memory SlayerCache(disk=False), so this pass re-sims on every
        # bake. Since v4 a second SlayerCache keyed with
        # focal_max_level=_bb_alt_cap could persist it; not wired up.
        # What it does reuse, as ``seed``: the L50 pass's entries for pairs
        # whose two sides have the same IVs, stats and level at both caps
        # (the same battle), when that pass ran this same moveset and
        # shields; iterative_slayer_discovery checks the pairs.
        main_slayer_iter_result_l51 = None
        if _bb_noop and main_slayer_iter_result:
            # No-op: the mirror cohort is identical at L51, so alias it (no
            # extra slayer pass) -- keeps the L51-view CMP pill correct.
            main_slayer_iter_result_l51 = main_slayer_iter_result
        elif _bb_active and main_slayer_iter_result and args.mirror_slayer \
                and all_moveset_results:
            try:
                _lv, _da, _dd, _ds = pvpoke_default_ivs(args.species,
                                                        league=args.league)
                _bb_init_opp = (_da, _dd, _ds)
            except (KeyError, ValueError):
                _bb_init_opp = None
            if _bb_init_opp:
                _bb_f0, _bb_c0 = all_moveset_results[0][0], all_moveset_results[0][1]
                _bb_seed = None
                if (_l50_slayer_seed is not None
                        and _l50_slayer_seed[:3] == (_bb_f0, list(_bb_c0),
                                                     list(shield_scenarios))):
                    # The L50 call passed focal_max_level=None.
                    _bb_seed = (_l50_slayer_seed[3], None)
                logger.info(f"  Mirror slayer re-convergence at L{_bb_alt_cap:g} "
                            f"(best-buddy cohort for the compare-widget CMP pill)...")
                _t_bb = time.time()
                main_slayer_iter_result_l51 = iterative_slayer_discovery(
                    args.species, args.league, args.shadow,
                    _bb_f0, _bb_c0, shield_scenarios, _bb_init_opp,
                    max_rounds=args.mirror_slayer_rounds,
                    top_per_round=args.mirror_slayer_pool,
                    cache=None,
                    metric=args.mirror_slayer_metric,
                    iv_floor=args.iv_floor,
                    log_path=log_path, verbose=args.verbose,
                    reserve_cpus=args.reserve_cpus,
                    focal_max_level=_bb_alt_cap,
                    mechanics=args.mechanics,
                    seed=_bb_seed,
                    policy_tier=analysis_tier,
                )
                logger.info(f"    L{_bb_alt_cap:g} cohort in "
                            f"{time.time() - _t_bb:.1f}s")

        # All render inputs are now in hand: snapshot them so
        # scripts/replay_analysis.py can re-render this dive after
        # renderer/analysis code changes without re-simming.
        state = {
            'species': args.species,
            'league': args.league,
            'shadow': args.shadow,
            'html_path': args.html,
            'split_movesets': args.split_movesets,
            'standalone': args.standalone,
            'shared_plotly_dir': args.shared_plotly,
            'moveset_data': moveset_data,
            'thresholds': thresholds,
            'opponent_label': opponent_label,
            'shield_scenarios': shield_scenarios,
            'opponent_names': opponents,
            'opp_iv_modes': opp_iv_modes_to_run,
            # The analysis' mode (deep_dive_rendering.analysis_mode reads
            # it; blobs without it analysed opp_iv_modes[0]).
            'analysis_mode': analysis_mode,
            'reference_idx': reference_idx,
            'slayer_iter_result': main_slayer_iter_result,
            'slayer_iter_result_l51': main_slayer_iter_result_l51,
            'cli_args_str': cli_args_str,
            'has_toml_tiers': _toml_tiers_loaded,
            'article_slug': _article_slug,
            'threshold_registry': threshold_registry,
            'species_narrative': _species_narrative,
            'card_path': args.card_out,
            'card_robust_k': args.card_robust_k,
            'opp_movesets': opp_movesets_full,
            'mechanics': args.mechanics,
            'best_buddy': best_buddy,
            # Limited-cup labeling (None for a normal league dive). Carried in
            # the replay blob so a cup dive is self-identifying downstream
            # (threshold export routes cup blobs to a non-*_great.toml name).
            'cup': args.cup,
            'cup_label': cup_pretty_name(args.cup),
            'bake_stamp': bake_stamp(),
        }
        # The strat grids are both-seat (sweep.tier_policies); blobs baked
        # before that hold focal-only strat grids under the same mode
        # strings and carry no marker.
        if any(parse_policy(m) == 'pogodives' for m in opp_iv_modes_to_run):
            state['strat_seats'] = 'both'
        # Where the two tiers differ (PLAN2 4.1, P1): only on a dive that
        # bakes both, so a single-tier blob gains no field.
        _state_td = tier_diff.state_tier_diff(state)
        if _state_td:
            state['tier_diff'] = _state_td
        # Verified PvPoke sandbox scripts where the tiers differ at the named
        # spreads (PLAN2 X2): before the blob dump, so a re-render from the
        # blob needs no node. Off by default.
        if args.sandbox_links:
            _sandbox = sandbox_cells.build(
                state, [sp_rank_array(md['meta'])
                        for md in state['moveset_data']],
                commit=_sandbox_commit)
            if _sandbox:
                state['sandbox'] = _sandbox
        # The mirror population (docs/expert_verdict_plan.md "Mirror
        # population: decision of record"):
        # needs the finished state (it reads the page's own builds off it),
        # so it runs here, after every other sweep and BEFORE the blob is
        # dumped and the page rendered. The analysis tier only, because
        # that is the mode the "Which one to build?" section reads. Skipped
        # without a blob: the section is computed FROM the blob, so a
        # --no-replay-dump render has no reader for the population.
        if args.mirror_population and not args.no_replay_dump:
            state['mirror_population'] = mirror_population.bake(
                state,
                [(e[0], e[1]) for e in all_moveset_results],
                {bm: compose_mode('pvpoke', bm, policy=parse_policy(
                    mirror_population.render_mode(state)))
                 for bm in _bait_modes},
                sweep.iv_sweep_batch, sweep_kwargs,
                on_select=lambda: _speculate_pages(state))
        _replay_wait = None
        if not args.no_replay_dump:
            _replay_path, _replay_wait = dump_replay_state(state,
                                                           background=True)
            if _replay_path:
                state['replay_blob_path'] = os.path.abspath(_replay_path)
                logger.info(f"  Replay state: {_replay_path}")
                logger.info(f"    (re-render without re-simming: "
                            f"python scripts/replay_analysis.py "
                            f"{_replay_path})")
        try:
            render_dive_html(state)
        finally:
            # The blob's gzip + write overlapped the render; it is on disk
            # before the dive says Done.
            if _replay_wait is not None:
                _replay_wait()

    logger.info("Done.")
    # Run as the script (not imported, not under a wrapper such as
    # `python -m cProfile`, which writes its output after main returns).
    if __name__ == '__main__' and getattr(
            sys.modules.get('__main__'), 'main', None) is main:
        _exit_now()


def _exit_now():
    """End the script as a normal exit does, but without the interpreter's
    teardown: wait for the other non-daemon threads, run the exit hooks
    (the worker pool's shutdown, logging's flush and close,
    multiprocessing's finalizers), flush stdout and stderr, then
    ``os._exit(0)``. Every file is written and closed before this; what
    is skipped is freeing the run's multi-GB heap object by object, which
    writes nothing. Returns (a normal exit follows) on an interpreter
    without ``atexit._run_exitfuncs``."""
    import atexit
    import threading
    run_hooks = getattr(atexit, '_run_exitfuncs', None)
    if run_hooks is None:
        return
    me = threading.current_thread()
    for t in threading.enumerate():
        if t is not me and not t.daemon:
            t.join()
    sweep._discard_shared_pool()
    run_hooks()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == '__main__':
    main()
