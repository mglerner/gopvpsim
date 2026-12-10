#!/usr/bin/env python3
"""
Generate an opponent-pool text file for ``deep_dive.py --opponents-file``.

The committed pool files under ``opponent_pools/`` (e.g.
``gl_top50_plus_cs.txt``) are regeneratable via this script so they can
be refreshed when PvPoke's rankings or groups drift. Each pool file is
a newline-delimited list of PvPoke ``speciesName`` values; blank lines
and ``#`` comments are ignored by the deep_dive parser.

Usage::

    # Regenerate the default GL pool (top 50 rankings ∪ championshipseries).
    python scripts/build_opponent_pool.py gl_top50_plus_cs

    # Write to a custom path.
    python scripts/build_opponent_pool.py gl_top50_plus_cs \
        --out /tmp/pool.txt

List known recipes with ``--list``. The recipes are hardcoded here
rather than parameterized because "top 50 + championshipseries" is a
specific meta-analyst choice and the point of committing the resulting
file is to make the dives reproducible against a named pool.
"""
import argparse
import collections
import datetime
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from gopvpsim.data import (load_gamemaster, load_group, load_rankings,  # noqa: E402
                           load_cup_rankings)
from gopvpsim.pokemon import LEAGUE_CAPS  # noqa: E402  (canonical CP caps)


def _id_to_name_map():
    gm = load_gamemaster()
    return {m['speciesId']: m['speciesName'] for m in gm['pokemon']}


# ---------------------------------------------------------------------------
# Curated INCLUSIONS -- species that must be in a pool regardless of the cut
# ---------------------------------------------------------------------------
# The mirror of scripts/verify_opponent_pools.py's CURATED_EXCLUSIONS. An
# entry here is a deliberate hand-extension: a species we want dives to sim
# against even though it does not clear the recipe's rank cut.
#
# Recorded HERE, next to the recipes, so a regeneration applies it
# automatically -- and verify_opponent_pools.py imports this same table and
# FAILS when a required species is missing from a committed pool. Without
# that pairing, "remember to add X" is a note someone has to honour by hand
# every time the pools are rebuilt, which is how the pools went stale in the
# first place.
#
# Add one only with a stated reason. "It seems good" is a ranking argument --
# the recipe already handles those.

CURATED_INCLUSIONS = {
    'gl_top50_plus_cs': {
        'Sableye (Mega)': (
            'Michael, 2026-09-10. MEGAS CANNOT REACH ANY RANK CUT: PvPoke '
            'ranks them in their own cup, so a mega is absent from the open '
            'GL rankings however strong it is. Sableye (Mega) is #3 in the '
            'mega GL cup and unranked in `all`. Caleb Peng puts it in A tier '
            'and ItsAxn also flags it. Megas are legal for much of this '
            'season and users can filter them out in the dive UI, so it goes '
            'in the ordinary pool rather than getting a separate dive.'),
        'Malamar (Mega)': (
            'As above; #27 in the mega GL cup, and in ItsAxn\'s Meta row. '
            'A supermega, so it fields THREE charged moves. Sableye and '
            'Malamar are the only two worth carrying -- the next mega is '
            'Mawile at #181, so the tier drops off a cliff after these two.'),
        'Aegislash (Shield)': (
            'Michael, 2026-09-09. NB ItsAxn rates it LOW ("we have Aegislash '
            'down pretty low", 29:12) -- this entry is Michael\'s call, not his. '
            'It sits at GL #72, outside the top-50 cut, and used to arrive via '
            'PvPoke\'s '
            'championshipseries group; PvPoke has since DROPPED it from that '
            'group, so without this entry it leaves the pool silently. NB the '
            'rankings display it as "Aegislash (Blade)" under speciesId '
            'aegislash_shield -- the same display-name trap as Mimikyu, see '
            'resolvable_name().'),
        'Aegislash (Blade)': (
            'As above. Both forms are carried because the dive treats them as '
            'distinct opponents and each form-changes into the other mid-'
            'fight; Blade resolves through _DEFAULT_MOVESET_FALLBACK in '
            'data.py, which pins PSYCHO_CUT / SHADOW_BALL, GYRO_BALL.'),
        'Wartortle': (
            'Michael, 2026-12-05: "kinda meta actually", and he expects it '
            'to matter as an opponent. Plain form only (not Shadow). It sits '
            'at open GL #121 after the December move update, far outside '
            'the top-60 cut, and left the pool when the tier-list tables '
            'were removed the same day.'),
    },
}

# TRIMMED 2026-12-05 (Michael) to Aegislash and the two megas, after the
# December move update: `verify_opponent_pools.py --curated-audit` showed
# Melmetal, Rillaboom and Deoxys (Defense) clearing every cut on rank, so
# their pins were spent. Dropped with them, knowingly: Oinkologne (Female)
# (GL #115) and the two explicit Thievul movesets -- the pool now carries the
# bare `Thievul` at PvPoke's default (Night Slash + Icy Wind), not the Play
# Rough variant. The megas also arrive through the mega-cup union in the GL
# recipe; they stay pinned here for the day they leave its top 60.
#
# Still true of Deoxys (Defense) as an opponent, pin or no pin: it fires
# Psycho Boost (self -2 attack) and then SWAPS OUT to shed the debuff. Our
# core never switches, so we sim it eating the -2 for the rest of the fight
# and UNDERSTATE it -- read a Deoxys (Defense) matchup score as a floor.

# NB the ranks above are the reason these entries are NOT self-maintaining.
# Every rank cited is from PRE-rebalance master unless marked post-; the
# post-rebalance figures come from origin/twilight-trails, whose move data is
# still partly PvPoke-guessed (17 of 27 changed moves carry inferred
# energies). Re-check them when the rebalance is public -- an entry that has
# become redundant is clutter, and one whose reasoning has gone stale is worse.


# ---------------------------------------------------------------------------
# Curated EXCLUSIONS -- species the recipe produces that we deliberately drop
# ---------------------------------------------------------------------------
# Lives here for the same reason CURATED_INCLUSIONS does: so a REGENERATION
# applies it. verify_opponent_pools.py keeps the matching entries so the
# absence reads as a decision rather than as drift. Before 2026-09-09 only the
# checker had a table, which meant a rebuild silently re-added anything
# excluded -- the exact "remember to redo it by hand" step the inclusion table
# was built to kill.
#
# An entry needs a reason someone actually decided. "Not looked at yet" is
# drift, not an exclusion.

CURATED_EXCLUSIONS = {
    # Empty since 2026-12-05: the bare-Thievul exclusion went with the two
    # Thievul moveset variants it made room for (see CURATED_INCLUSIONS).
    # AEGISLASH WAS EXCLUDED HERE ON 2026-09-09 AND THE EXCLUSION WAS
    # WITHDRAWN THE SAME DAY. Recorded because the reasoning is the point:
    #
    # The claim was "our engine sims Aegislash wrong -- it over-farms in Shield
    # form". What was actually measured is that our Aegislash banks 100 energy
    # and throws on T44 where PvPoke commits on T30. That is a real difference
    # in commit TIMING, but it is not evidence we are wrong:
    #   * all 6 diverging cells agree on the WINNER; only scores differ (50-142)
    #   * farming in Shield (1 dmg/fast, tanky) and bursting in Blade is
    #     Aegislash's actual gimmick, so our line is strategically coherent
    #   * PvPoke's rating is damage-weighted, so 25 turns of 1-damage farming
    #     depresses the score even in a fight we win
    #   * our own harness comment from 2026-06-12 concludes the OPPOSITE for
    #     these same cells -- that PvPoke's Aegislash makes the worse choice
    #
    # CLAUDE.md's bar is "does PvPoke produce a demonstrably better outcome?"
    # Same winner in all 6 means that bar was never cleared. Excluding a real
    # meta species on an unproven claim is the worse error, and if a future
    # investigation does change our behaviour, migrate_cache can re-sim just
    # the Aegislash columns (species is stored per column) rather than forcing
    # a cold re-dive. Michael's call, 2026-09-09.
    # NOT ul_top60.txt: Aegislash has been out of the UL pool since
    # 2026-06-25 for an unrelated reason (not UL-viable as an opponent -- see
    # that file's header). Adding it here would overwrite a correct, older
    # record with this one's reason.
}


def apply_exclusions(pool_key, names):
    """Drop any curated exclusions from ``names`` (order preserved)."""
    drop = set(CURATED_EXCLUSIONS.get(pool_key, {}))
    return [n for n in names if n not in drop]


# REMOVED 2026-12-05 (Michael): the ItsAxn tier-list tables (meta-or-better and
# strong spice, read off a September 2026 video) that used to be folded into
# the GL cut. They predate the December move update; the pool is now the rank
# union plus CURATED_INCLUSIONS, nothing else. Out with them went Hippowdon
# (Shadow), Morpeko (Full Belly), Ninetales (Alolan), Forretress, Spidops,
# Blastoise, Turtonator, Wartortle, Carbink and Bombirdier.


# GL rank cut for the main pool. Raised 50 -> 60 on 2026-09-09 (Michael):
# dropping the championshipseries union left the 51-70 band moth-eaten -- #52
# and #53 were in via ItsAxn while #51 Hydreigon (Shadow) and #54 Medicham were
# out, which is arbitrary rather than curated. 60 pulls in Hydreigon (Shadow)
# #51, Medicham #54, Moltres (Galarian) #56 and Dragonair (Shadow) #58, all of
# which CS used to supply. Pool 67 -> 71.
GL_CUT = 60


def resolvable_name(row):
    """The pool name for a rankings row that the DIVE can actually resolve.

    PvPoke ranks some form-change species under the BASE speciesId while
    displaying the CHANGED form's name: `Mimikyu (Busted)` is the display name
    for sid `mimikyu`, and `Morpeko (Hangry)` for sid `morpeko_full_belly`.
    Writing the rankings' speciesName into a pool therefore produces an entry
    the dive cannot look up -- `get_default_moveset` maps the name back through
    the GAMEMASTER (giving `mimikyu_busted`), which is not a ranked id, so the
    opponent is dropped with a warning.

    Found 2026-09-09: a pool regeneration wrote display names and silently cost
    every GL dive its Mimikyu and Morpeko columns -- Mimikyu being ItsAxn's #1
    meta-defining pick. Always route a rankings row through here.
    """
    sid = row.get('speciesId')
    name = _id_to_name_map().get(sid) if sid else None
    return name or row['speciesName']


def top_open_plus_mega(league, n):
    """Top ``n`` of the open rankings, then the top ``n`` of the mega cup's.

    Michael, 2026-12-05: this season's GBL rotation has no open Great League,
    only its mega edition, and mega pools are everywhere. The mega cup ranks
    the ordinary meta PLUS megas, so its top n is mostly the open top n: at
    n=60 the union adds 6 names in GL (two megas) and 4 in UL (one). Default
    movesets agree between the two rankings for every shared species
    (checked at pvpoke 25cfce538). Open order first, mega-only names after.
    """
    names = [resolvable_name(r) for r in load_rankings(league)[:n]]
    have = set(names)
    for r in load_cup_rankings('mega', LEAGUE_CAPS[league])[:n]:
        name = resolvable_name(r)
        if name not in have:
            names.append(name); have.add(name)
    return names


def apply_inclusions(pool_key, names):
    """Append any curated inclusions missing from ``names`` (order preserved)."""
    out = list(names)
    have = set(out)
    for species in CURATED_INCLUSIONS.get(pool_key, {}):
        if species not in have:
            out.append(species)
    return out


def recipe_gl_top50_plus_cs():
    """Top GL_CUT (60) of the open GL rankings unioned with the mega cup's.

    NAME IS NOW HISTORICAL: the "_plus_cs" championshipseries union was
    DROPPED 2026-09-09 (Michael), and "top50" has been a top-60 cut since the
    same day. The filename is kept because run_website_dives.py and the
    committed pool files reference it by path.
    """
    top50 = top_open_plus_mega('great', GL_CUT)
    seen, union = set(), []
    for n in top50:
        if n not in seen:
            seen.add(n)
            union.append(n)
    union = apply_exclusions('gl_top50_plus_cs',
                             apply_inclusions('gl_top50_plus_cs', union))
    return union, (f'Top {GL_CUT} GL overall rankings (PvPoke) unioned with the '
                   f'top {GL_CUT} of the mega cup. {len(union)} unique species.')


# --- Championship-series tournament pools ---
#
# Dracoviz publishes per-team rosters (see scripts/fetch_dracoviz_tournament.py);
# we snapshot one JSON dump per tournament under docs/tournament_data/. These
# recipes consume a dump and emit an opponent pool ordered by in-practice
# usage frequency, filtered by `final_rank <= cutoff`. Useful for questions
# like "what should I actually prep against?" where PvPoke's curated
# championshipseries group is too broad or stale. No tournament recipe is
# registered right now (the three Orlando 2026 pools were deleted 2026-12-05,
# unused); add one as `lambda: _tournament_pool(dump, cutoff, label)`.

# Dracoviz encodes regional/form variants as "[<name> [<form> Form]]" or
# "[<name> [<form> Forme]]". Extract the inner form name.
_FORM_RE = re.compile(r'^\[[^[]+\[(.+?) (?:Form|Forme)\]\]$')

# Species where Dracoviz drops the form distinction but PvPoke treats
# forms as separate entries; default to the GL-competitive pick.
_FORM_DEFAULTS = {
    'Gourgeist':  'Super',     # Super is the GL meta size
    'Aegislash':  'Shield',    # GL registers in Shield form (Blade triggers mid-battle)
}


def _dracoviz_to_pvpoke_name(mon):
    """Convert a Dracoviz roster entry to a PvPoke speciesName string."""
    name = mon['name']
    form = mon.get('form', '')
    if form:
        m = _FORM_RE.match(form)
        base = f'{name} ({m.group(1)})' if m else name
    elif name in _FORM_DEFAULTS:
        base = f'{name} ({_FORM_DEFAULTS[name]})'
    else:
        base = name
    if mon.get('shadow', False):
        base = f'{base} (Shadow)'
    return base


def _load_tournament_rosters(dump_name):
    path = os.path.join(REPO, 'docs', 'tournament_data', f'{dump_name}.json')
    with open(path) as f:
        return json.load(f)


def _tournament_pool(dump_name, rank_cutoff, label):
    """Order species by in-tournament appearance count (desc), filtered to
    teams with ``final_rank <= rank_cutoff`` (``None`` = all teams).

    Entries whose normalized name isn't in PvPoke's gamemaster (off-meta
    picks the sim can't score) are skipped with a warning — those teams
    still contribute their other five members to the pool.
    """
    rosters = _load_tournament_rosters(dump_name)
    if rank_cutoff is not None:
        rosters = [r for r in rosters
                   if r.get('final_rank', 10**9) <= rank_cutoff]

    gm = load_gamemaster()
    known = {m['speciesName'] for m in gm['pokemon']}

    counts = collections.Counter()
    skipped = collections.Counter()
    for r in rosters:
        for mon in r['roster']:
            nm = _dracoviz_to_pvpoke_name(mon)
            if nm in known:
                counts[nm] += 1
            else:
                skipped[nm] += 1

    if skipped:
        print(f'[warn] {sum(skipped.values())} mon entries '
              f'({len(skipped)} unique names) not in PvPoke gamemaster, '
              f'skipped:', file=sys.stderr)
        for nm, n in skipped.most_common():
            print(f'  {n:3d}  {nm!r}', file=sys.stderr)

    names = [n for n, _ in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]
    header = (f'{label}. {len(names)} unique species from {len(rosters)} '
              f'teams, ordered by appearance count (most-used first).')
    return names, header


# --- Limited-cup meta pools ---
#
# A cup dive is mechanically Great League (CP 1500), but its opponent pool is
# the cup meta, and each opponent uses the cup's recommended moveset (which can
# differ from the open-GL moveset). Membership comes from PvPoke's curated
# `groups/<cup>.json` meta (plan Decision 4: the ~20-species curated meta, not
# a rankings top-N slice); movesets are baked from the cup rankings (Decision
# 6) as inline `| fast= | charged=` overrides so deep_dive.py needs no cup
# awareness to sim the pool. active_variants is intentionally NOT merged for
# cup dives (the cup DIVE must pass --no-active-variants).


def recipe_cup_meta(cup, league, cup_pretty):
    """Curated cup meta as an opponent pool, movesets baked from cup rankings."""
    cp = LEAGUE_CAPS[league]
    id_to_name = _id_to_name_map()
    rankings = load_cup_rankings(cup, cp)
    rank = {r['speciesId']: i + 1 for i, r in enumerate(rankings)}
    mv = {r['speciesId']: r['moveset'] for r in rankings}
    rows = []
    for e in load_group(cup):
        if isinstance(e, dict):
            sid = e.get('speciesId') or e.get('id')
        else:
            sid = e
        name = id_to_name.get(sid, sid)
        if sid in mv:
            fast, charged = mv[sid][0], mv[sid][1:]
        elif isinstance(e, dict):  # unranked in cup rankings: use the group moveset
            fast, charged = e.get('fastMove'), e.get('chargedMoves', [])
        else:
            raise ValueError(f'{sid!r} in {cup} group has no moveset source')
        rows.append((rank.get(sid, 10**9),
                     f"{name} | fast={fast} | charged={','.join(charged)}"))
    lines = [line for _, line in sorted(rows, key=lambda x: (x[0], x[1]))]
    header = (
        f'{cup_pretty} ({league.capitalize()} League CP {cp}) curated meta '
        f'({len(lines)} species), ordered by cup rank; movesets baked from the '
        f'{cup} cup rankings. Lines carry inline "| fast= | charged=" overrides '
        f'(one opponent per line); active_variants intentionally NOT merged '
        f'(dive with --no-active-variants).')
    return lines, header


def recipe_cup_pool(cup, league, cup_pretty):
    """Curated cup meta as plain species names, in cup-rank order.

    Unlike ``recipe_cup_meta`` the lines carry no moveset: a cup dive runs
    with ``--cup``, which makes the cup rankings the default-moveset source
    for the whole dive (gopvpsim.data.DEFAULT_CUP_ENV), so an opponent keeps
    its plain name -- the name its own dive and the Meta Explorer know it by.
    The one exception is a species PvPoke lists twice in the group with two
    movesets (EUIC 2027 Swalot): the entry whose moveset is not the cup
    rankings' gets an inline-override line, i.e. an extra opponent variant.
    """
    cp = LEAGUE_CAPS[league]
    id_to_name = _id_to_name_map()
    rankings = load_cup_rankings(cup, cp)
    rank = {r['speciesId']: i + 1 for i, r in enumerate(rankings)}
    mv = {r['speciesId']: r['moveset'] for r in rankings}
    rows, seen = [], set()
    for e in load_group(cup):
        sid = e['speciesId']
        # PvPoke marks a shadow either in the id or by shadowType on the
        # base id (EUIC 2027 'greninja'); both mean the shadow entry.
        if e.get('shadowType') == 'shadow' and not sid.endswith('_shadow'):
            sid += '_shadow'
        if sid not in rank:
            raise ValueError(f'{sid!r} is in the {cup} group but not its rankings')
        shadow = sid.endswith('_shadow')
        name = id_to_name[sid[:-len('_shadow')] if shadow else sid]
        if shadow:
            name += ' (Shadow)'
        if sid not in seen:
            seen.add(sid)
            rows.append((rank[sid], 0, name))
            continue
        moves = [e['fastMove']] + list(e['chargedMoves'])
        if moves == mv[sid]:
            raise ValueError(f'{sid!r} is in the {cup} group twice with one moveset')
        rows.append((rank[sid], 1, f"{name} | fast={moves[0]} | charged={','.join(moves[1:])}"))
    lines = [line for _, _, line in sorted(rows)]
    header = (
        f'{cup_pretty} ({league.capitalize()} League CP {cp}): PvPoke\'s curated '
        f'{cup} meta group ({len(lines)} entries), ordered by cup rank. Dive '
        f'with --cup {cup} --no-active-variants: default movesets then come '
        f'from the {cup} cup rankings. An inline "| fast= | charged=" line is '
        f'a second moveset of a species the group lists twice.')
    return lines, header


def recipe_euic2027_great():
    """PvPoke's EUIC 2027 cup meta group, plain names in cup-rank order."""
    return recipe_cup_pool('euic2027', 'great', 'EUIC 2027')


RECIPES = {
    'gl_top50_plus_cs': recipe_gl_top50_plus_cs,
    'euic2027_great': recipe_euic2027_great,
}


def write_pool(names, header, out_path):
    with open(out_path, 'w') as f:
        f.write(f'# {header}\n')
        f.write(f'# Generated {datetime.date.today()} by '
                f'scripts/build_opponent_pool.py\n')
        f.write('# Format: one PvPoke speciesName per line; '
                'blank lines and # comments ignored.\n\n')
        for n in names:
            f.write(n + '\n')


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('recipe', nargs='?',
                   help='Recipe name (see --list).')
    p.add_argument('--out', metavar='PATH',
                   help='Override output path (default: opponent_pools/<recipe>.txt).')
    p.add_argument('--list', action='store_true', help='List available recipes.')
    args = p.parse_args()

    if args.list or not args.recipe:
        print('Available recipes:')
        for name, fn in RECIPES.items():
            doc = (fn.__doc__ or '').strip().splitlines()[0]
            print(f'  {name:25s} {doc}')
        return 0

    if args.recipe not in RECIPES:
        print(f'Unknown recipe: {args.recipe}', file=sys.stderr)
        print(f'Available: {", ".join(sorted(RECIPES))}', file=sys.stderr)
        return 2

    names, header = RECIPES[args.recipe]()
    out = args.out or os.path.join(REPO, 'opponent_pools', f'{args.recipe}.txt')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    write_pool(names, header, out)
    print(f'Wrote {len(names)} species to {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
