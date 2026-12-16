#!/usr/bin/env python3
"""Compare two or more Pokemon loadouts via their deep-dive win-rate data.

Usage: python scripts/compare_loadouts.py <spec.toml>

See comparisons/oinkologne-male-vs-female.toml for the canonical TOML
schema example (slug, title, league, [[loadouts]] blocks). Output lands
under userdata/website/comparisons/<slug>/.

The rendered HTML fragment is also exposed via build_comparison_fragment
so generate_article.py can inline the same content into a CD-article
section without re-reading the file.

Design notes:
* Data model is loadouts: list[LoadoutSpec] (not A/B-keyed). Pairwise
  deltas are computed with itertools.combinations so N=3 / N=4 are a
  renderer extension, not a data-model rewrite.
* Win rate is the consumer-facing metric (fraction of matchups with
  battle-rating > 500; 500 = tie), matching the dive scatter's winsPvpoke y-axis
  and the article verdict line.
* Opponents are aligned by display name. Only opponents present in
  every loadout's dive are shown.
"""
from __future__ import annotations

import argparse
import dataclasses
import html
import itertools
import json
import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
from deep_dive_lib import score_pack  # type: ignore[import-not-found]  # noqa: E402
from gopvpsim.attribution import PVPOKE_ATTRIBUTION_SHORT, support_footer_html  # type: ignore[import-not-found]
from gopvpsim.theme import (  # type: ignore[import-not-found]  # noqa: E402
    data_theme_attr,
    theme_css,
    theme_head_script,
    theme_picker_html,
)

from gopvpsim.data import (  # type: ignore[import-not-found]
    load_gamemaster,
    get_default_moveset,
)
from gopvpsim.moves import parse_types  # type: ignore[import-not-found]
from gopvpsim.pokemon import LEAGUE_CP  # type: ignore[import-not-found]
from deep_dive_rendering import opp_slug  # type: ignore[import-not-found]
from render_article import (  # type: ignore[import-not-found]
    render_authorship_banner,
    sidebar_css,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
WEBSITE_DIR = REPO_ROOT / 'userdata' / 'website'
COMPARISONS_DIR = WEBSITE_DIR / 'comparisons'


@dataclasses.dataclass(frozen=True)
class LoadoutSpec:
    """A single loadout to include in the comparison.

    ``label`` is the display name (column header). ``dive_slug`` points at
    an existing deep-dive directory under ``userdata/website/``; the
    comparator reads the moveset HTML matching ``fast_move`` +
    ``charged_moves`` inside that directory.
    """
    label: str
    species: str
    dive_slug: str
    fast_move: str
    charged_moves: tuple[str, ...]
    shadow: bool = False

    @property
    def moveset_label(self) -> str:
        return f'{self.fast_move} / {", ".join(self.charged_moves)}'


def _extract_js_assignment(content: str, var_name: str) -> str:
    marker = f'var {var_name} = '
    i = content.find(marker)
    if i < 0:
        marker = f'{var_name} = '
        i = content.find(marker)
        if i < 0:
            raise ValueError(f'{var_name} assignment not found')
    start = i + len(marker)
    end = content.index(';\n', start)
    return content[start:end]


def _decompress_scores(scores_gz: dict, key: str) -> list[int]:
    # Through the shared page decoder: a two-tier page may ship its
    # PvPoke-tier grids as sparse deltas over the strat (PLAN2 P4).
    return score_pack.unpack_key(scores_gz, key).tolist()


def _moveset_slug(fast_move: str, charged_moves: tuple[str, ...]) -> str:
    parts = [fast_move.lower()] + [c.lower() for c in charged_moves]
    return '_'.join(parts)


def _label_key(label: str) -> tuple:
    """Canonicalize ``FAST / C1, C2`` with charged moves as a set.

    Charged-move order in dive output follows PvPoke's rankings, which
    reorder on rebalances; it never affects the sim, so loadout matching
    must not depend on it.
    """
    fast, _, charged = label.partition(' / ')
    return fast.strip(), frozenset(c.strip() for c in charged.split(','))


def _find_moveset_file(dive_dir: Path, spec: LoadoutSpec) -> Path:
    """Find the split-movesets HTML for this loadout's exact moveset.

    Matches on filename slug (``mud_slap_body_slam_trailblaze``), which is
    how ``deep_dive.py --split-movesets`` composes the suffix. Falls back
    to scanning ``DATA.movesets[0].label`` when the slug convention does
    not hit (e.g. reference / landing file). Charged-move order is
    ignored in both paths.
    """
    for perm in itertools.permutations(spec.charged_moves):
        slug = _moveset_slug(spec.fast_move, perm)
        for candidate in sorted(dive_dir.glob(f'index_m*_{slug}.html')):
            return candidate
    want = _label_key(spec.moveset_label)
    for candidate in sorted(dive_dir.glob('index*.html')):
        try:
            content = candidate.read_text()
            data_blob = _extract_js_assignment(content, 'DATA')
        except (ValueError, OSError):
            continue
        data = json.loads(data_blob)
        movesets = data.get('movesets') or []
        if not movesets:
            continue
        ms_label = movesets[0].get('label') or ''
        if _label_key(ms_label) == want:
            return candidate
    raise FileNotFoundError(
        f'No dive HTML in {dive_dir} matches loadout '
        f'{spec.label!r}: {spec.moveset_label}')


def load_loadout_data(spec: LoadoutSpec) -> dict:
    """Parse one loadout's dive HTML into aligned win-rate arrays."""
    dive_dir = WEBSITE_DIR / spec.dive_slug
    if not dive_dir.is_dir():
        sys.exit(f'Loadout {spec.label!r}: dive directory not found: {dive_dir}')
    path = _find_moveset_file(dive_dir, spec)
    content = path.read_text()
    data = json.loads(_extract_js_assignment(content, 'DATA'))
    scores_gz = json.loads(_extract_js_assignment(content, 'SCORES_GZ'))
    if '0_pvpoke' not in scores_gz:
        raise ValueError(f'{path}: SCORES_GZ missing "0_pvpoke"')
    scores = _decompress_scores(scores_gz, '0_pvpoke')

    n_ivs = data['nIvs']
    n_s = data['nScenarios']
    n_o = data['nOpponents']
    expected = n_ivs * n_s * n_o
    if len(scores) != expected:
        raise ValueError(
            f'{path}: score length {len(scores)} != nIvs*nS*nO={expected}')

    per_scenario_wins = [0] * n_s
    per_opponent_wins = [0] * n_o
    total_wins = 0
    for iv in range(n_ivs):
        base_iv = iv * n_s * n_o
        for si in range(n_s):
            base = base_iv + si * n_o
            for oi in range(n_o):
                if scores[base + oi] > 500:  # 500 = tie, not a win
                    per_scenario_wins[si] += 1
                    per_opponent_wins[oi] += 1
                    total_wins += 1

    per_scenario_rate = [w / (n_ivs * n_o) for w in per_scenario_wins]
    per_opponent_rate = [w / (n_ivs * n_s) for w in per_opponent_wins]
    win_rate = total_wins / expected

    movesets = data.get('movesets') or []
    pretty = spec.moveset_label
    if movesets and movesets[0].get('prettyLabel'):
        pretty = movesets[0]['prettyLabel']

    return {
        'spec': spec,
        'path': path,
        # Dives emit id="opp-<slug>" only for opponents with at least one
        # matchup-flip boundary bullet; deep links must check membership
        # or they 404 on never-flips opponents.
        'opp_anchor_ids': set(re.findall(r'id="opp-([a-z0-9-]+)"', content)),
        'win_rate': win_rate,
        'per_scenario_win_rate': per_scenario_rate,
        'per_opponent_win_rate': per_opponent_rate,
        'scenarios': data['scenarios'],
        'opponents': data['opponents'],
        'opponent_label': data.get('opponentLabel') or '',
        'pretty_label': pretty,
        'n_ivs': n_ivs,
    }


def _align_opponents(loadouts_data: list[dict]) -> list[str]:
    """Intersect opponent lists across loadouts, preserving first-loadout order."""
    first = loadouts_data[0]['opponents']
    shared = set(first)
    for ld in loadouts_data[1:]:
        shared &= set(ld['opponents'])
    return [name for name in first if name in shared]


def _sweep_dims_phrase(ld: dict) -> str:
    """"N focal IVs x M shield scenarios" for one parsed dive.

    Every rendered mention of the sweep dimensions goes through here, so
    the page can't carry a stale hardcoded "4096 x 9" in a tooltip next
    to the real numbers in the methodology block. Same derivation the
    methodology block has used since 3c766ab: ``n_ivs`` and the parsed
    ``scenarios`` list, both filled in by load_loadout_data.
    """
    n_ivs = ld.get('n_ivs', 0)
    n_scenarios = len(ld.get('scenarios') or [])
    return f'{n_ivs:,} focal IVs x {n_scenarios} shield scenarios'


def _moveset_fast_move(label: str) -> str:
    return label.split('/', 1)[0].strip()


def _species_base_stats(gm: dict, species_name: str) -> dict | None:
    target = species_name.strip().lower()
    for p in gm['pokemon']:
        if (p.get('speciesName') or '').lower() == target:
            return p.get('baseStats')
    return None


def _species_id(gm: dict, species_name: str) -> str | None:
    target = species_name.strip().lower()
    for p in gm['pokemon']:
        if (p.get('speciesName') or '').lower() == target:
            return p.get('speciesId')
    return None


# ---- pvpoke.com link builders -------------------------------------------
# These live here (not in generate_article.py) because generate_article
# already imports from this module; the pair used to carry byte-equivalent
# copies of all of them (DRY review 2026-08-05 entry 8).


def _species_move_pools(gm: dict, species_id: str) -> tuple[list[str], list[str]]:
    """Return (fastMovePool, chargedMovePool) sorted by moveId ascending.

    Mirrors PvPoke's Pokemon.js sort at the bottom of the pool setup, which
    determines the moveset indices used in battle/multi URLs.
    """
    for p in gm['pokemon']:
        if p.get('speciesId') == species_id:
            fm = sorted(p.get('fastMoves') or [])
            cm = sorted(p.get('chargedMoves') or [])
            return fm, cm
    return [], []


def _pvpoke_move_segment(gm: dict, species_id: str,
                         fast_move_id: str,
                         charged_move_ids: list[str]) -> str | None:
    """Build the '<fm>-<cm1>-<cm2>' segment PvPoke uses in battle URLs.

    Default encoding: fast index is 0-based into the sorted
    fastMovePool; charged indices are 1-based into the sorted
    chargedMovePool (PvPoke reserves 0 as the empty slot). Whenever a
    move isn't in the species' pool - typical for unreleased CD moves
    that haven't been added to the gamemaster upstream - PvPoke falls
    back to embedding the moveId string directly (Pokemon.js:2102-2117,
    the ``isCustom || hardMovesetLinks`` branch). The rendered CD-move
    segment looks like ``MUD_SLAP-1-3`` instead of ``0-1-3``; the
    server-side router accepts both forms. Returns None only when the
    species pool itself can't be resolved.

    NB: this is the *index* encoding, keyed to a species' gamemaster pool.
    ``pvpoke_links.moveset_segment`` builds the hard-moveset (move-id)
    form used by the client-side compare panels; both are valid PvPoke
    grammars and they intentionally differ.
    """
    fm_pool, cm_pool = _species_move_pools(gm, species_id)
    if not fm_pool or not cm_pool:
        return None
    if fast_move_id in fm_pool:
        fm_part = str(fm_pool.index(fast_move_id))
    else:
        fm_part = fast_move_id  # custom / unreleased: moveId string
    cm_parts: list[str] = []
    for cm in charged_move_ids:
        if cm in cm_pool:
            cm_parts.append(str(cm_pool.index(cm) + 1))
        else:
            cm_parts.append(cm)
    while len(cm_parts) < 2:
        cm_parts.append('0')
    return f'{fm_part}-{cm_parts[0]}-{cm_parts[1]}'


def pvpoke_multi_battle_url(gm: dict, species_id: str, league: str,
                            shields: tuple[int, int],
                            fast_move_id: str,
                            charged_move_ids: list[str]) -> str | None:
    """Build a pvpoke.com battle/multi URL for this species + moveset.

    URL shape follows PvPoke's own RankingInterface.js construction:
        battle/multi/<cp>/all/<species>/<shields>/<fm>-<cm1>-<cm2>/2-1/
    where:
        - cp is league-capped (1500 / 2500 / 10000)
        - shields concatenates both starting shield counts (e.g. "11")
        - moveset segment is built by ``_pvpoke_move_segment``, which
          embeds moveIds directly for unreleased/custom moves
        - "2-1" = chargedMoveCount=2, shieldBaiting=1 (copied from
          PvPoke's own rankings link, so the landed page matches what
          users see from the rankings UI)

    Returns None only when the species' move pool can't be resolved.
    """
    cp = LEAGUE_CP.get(league)
    if cp is None:
        return None
    move_str = _pvpoke_move_segment(gm, species_id, fast_move_id, charged_move_ids)
    if move_str is None:
        return None
    shields_str = f'{shields[0]}{shields[1]}'
    return (f'https://pvpoke.com/battle/multi/{cp}/all/'
            f'{species_id}/{shields_str}/{move_str}/2-1/')


def _resolve_opponent(name: str) -> tuple[str, str, bool]:
    """Split an opponent row label into (url_species_id, base_species_name, is_shadow).

    - "Steelix"                  -> ("steelix", "Steelix", False)
    - "Steelix (Shadow)"         -> ("steelix_shadow", "Steelix", True)
    - "Medicham (atk-weighted)"  -> ("medicham", "Medicham", False)
    The URL species id matches PvPoke's aliasId for the battle page. The
    base species name is the one we feed to ``get_default_moveset`` to
    look up the reference moveset.
    """
    base = name
    if base.endswith(' (atk-weighted)'):
        base = base[:-len(' (atk-weighted)')]
    is_shadow = base.endswith(' (Shadow)')
    if is_shadow:
        base = base[:-len(' (Shadow)')]
    slug = base.lower().replace(' ', '_').replace('(', '').replace(')', '')
    if is_shadow:
        slug += '_shadow'
    return slug, base, is_shadow


def pvpoke_single_battle_url(gm: dict, league: str, shields: tuple[int, int],
                             focal_species_id: str,
                             focal_fast_id: str,
                             focal_charged_ids: list[str],
                             opp_species_id: str,
                             opp_fast_id: str,
                             opp_charged_ids: list[str]) -> str | None:
    """Build a pvpoke.com single-battle URL for a specific 1v1 at default IVs.

    Shape mirrors PvPoke's RankingInterface.js:1090:
        battle/<cp>/<focal>/<opp>/<shields>/<fm1-cm1-cm2>/<fm2-cm1-cm2>/
    Both move index triples follow the same encoding as multi-battle
    URLs (fast 0-based, charged 1-based) but sourced from each species'
    own sorted move pool. Returns None if any pool lookup fails.
    """
    cp = LEAGUE_CP.get(league)
    if cp is None:
        return None
    focal_seg = _pvpoke_move_segment(
        gm, focal_species_id, focal_fast_id, focal_charged_ids)
    opp_seg = _pvpoke_move_segment(
        gm, opp_species_id, opp_fast_id, opp_charged_ids)
    if focal_seg is None or opp_seg is None:
        return None
    return (f'https://pvpoke.com/battle/{cp}/{focal_species_id}/'
            f'{opp_species_id}/{shields[0]}{shields[1]}/'
            f'{focal_seg}/{opp_seg}/')


def _format_move_stats(move: dict, species_types: list[str]) -> dict:
    power = move.get('power', 0)
    energy_gain = move.get('energyGain', 0)
    cooldown_ms = move.get('cooldown', 500)
    turns = move.get('turns')
    if turns is None:
        turns = max(1, int(round(cooldown_ms / 500)))
    dpt = power / turns if turns else 0.0
    ept = energy_gain / turns if turns else 0.0
    move_type = (move.get('type') or '').lower()
    return {
        'name': move.get('name', move.get('moveId', '')),
        'type': move_type,
        'power': power,
        'energy_gain': energy_gain,
        'turns': turns,
        'dpt': dpt,
        'ept': ept,
        'stab': move_type in species_types,
    }


def _lookup_move(gm: dict, move_id: str) -> dict | None:
    target = move_id.strip().lower()
    for m in gm['moves']:
        if m.get('moveId', '').lower() == target or m.get('name', '').lower() == target:
            return m
    return None


def _types_for(gm: dict, species_name: str) -> list[str]:
    target = species_name.strip().lower()
    for p in gm['pokemon']:
        if (p.get('speciesName') or '').lower() == target:
            return parse_types(p)
    return []


def _render_base_stats_table(loadouts_data: list[dict], gm: dict) -> str:
    rows: list[tuple[str, list[str]]] = []
    atks = [_species_base_stats(gm, ld['spec'].species) or {} for ld in loadouts_data]
    rows.append(('Attack', [str(s.get('atk', '')) for s in atks]))
    rows.append(('Defense', [str(s.get('def', '')) for s in atks]))
    rows.append(('Stamina', [str(s.get('hp', '')) for s in atks]))
    header = (
        '<thead><tr>'
        '<th scope="col">Base Stat</th>'
        + ''.join(f'<th scope="col">{html.escape(ld["spec"].label)}</th>'
                  for ld in loadouts_data)
        + '</tr></thead>'
    )
    body = []
    for label, vals in rows:
        body.append(
            f'<tr><th scope="row">{html.escape(label)}</th>'
            + ''.join(f'<td>{html.escape(v)}</td>' for v in vals)
            + '</tr>'
        )
    return (
        '<table class="base-stat-compare">'
        + header
        + '<tbody>' + ''.join(body) + '</tbody>'
        + '</table>'
    )


def _render_moveset_table(loadouts_data: list[dict], gm: dict) -> str:
    """Fast-move + charged-move stat side-by-side, one column per loadout."""
    col_bundles = []
    for ld in loadouts_data:
        spec = ld['spec']
        types = _types_for(gm, spec.species)
        fast = _lookup_move(gm, spec.fast_move)
        charged = [_lookup_move(gm, c) for c in spec.charged_moves]
        fast_stats = _format_move_stats(fast, types) if fast else None
        charged_stats = [_format_move_stats(c, types) if c else None
                         for c in charged]
        col_bundles.append((ld, fast_stats, charged_stats, types))

    header = (
        '<thead><tr>'
        '<th scope="col">Move</th>'
        + ''.join(f'<th scope="col">{html.escape(ld["spec"].label)}</th>'
                  for ld in loadouts_data)
        + '</tr></thead>'
    )

    def fmt_fast(stats: dict | None) -> str:
        if not stats:
            return 'unknown'
        stab = ' (STAB)' if stats['stab'] else ''
        return (f'{html.escape(stats["name"])}{stab} '
                f'<span class="move-aside">{stats["power"]} pwr, '
                f'{stats["energy_gain"]} eg, {stats["turns"]}t '
                f'({stats["dpt"]:.2f} DPT, {stats["ept"]:.2f} EPT)</span>')

    def fmt_charged(stats: dict | None) -> str:
        if not stats:
            return 'unknown'
        stab = ' (STAB)' if stats['stab'] else ''
        energy = stats.get('energy', 0) if hasattr(stats, 'get') else 0
        return (f'{html.escape(stats["name"])}{stab} '
                f'<span class="move-aside">{stats["power"]} pwr'
                + (f', {energy} energy' if energy else '') + '</span>')

    rows = ['<tr><th scope="row">Fast</th>'
            + ''.join(f'<td>{fmt_fast(s)}</td>' for _, s, _, _ in col_bundles)
            + '</tr>']
    max_cm = max(len(s[2]) for s in col_bundles)
    for idx in range(max_cm):
        cells = []
        for _, _, cms, _ in col_bundles:
            if idx < len(cms):
                cells.append(f'<td>{fmt_charged(cms[idx])}</td>')
            else:
                cells.append('<td>-</td>')
        label = f'Charged {idx + 1}'
        rows.append(
            f'<tr><th scope="row">{html.escape(label)}</th>' + ''.join(cells) + '</tr>'
        )

    return (
        '<table class="moveset-compare">'
        + header
        + '<tbody>' + ''.join(rows) + '</tbody>'
        + '</table>'
    )


def _loadout_abbrev(label: str) -> str:
    """Shorten a loadout label for compact all-in-row table headers.

    Strategy: strip a leading ``Shadow `` modifier into an ``S`` prefix,
    then reduce the remaining content to word-initials (or the first
    letter if it's a single word). Used only by the all-in-row matchup
    table - the Base Stats / Moveset tables at the top of a comparison
    keep the full labels since they have fewer columns.

    Examples:
      ``Shadow Volt Switch`` -> ``S VS``
      ``Volt Switch``        -> ``VS``
      ``Bug Bite``           -> ``BB``
      ``Mud Slap``           -> ``MS``
      ``Female``             -> ``F``
    """
    if label.startswith('Shadow '):
        return 'S ' + _loadout_abbrev(label[len('Shadow '):])
    words = label.split()
    if not words:
        return label
    if len(words) == 1:
        return words[0][:1].upper()
    return ''.join(w[:1].upper() for w in words)


def _render_abbreviation_note(labels: list[str], abbrevs: list[str],
                              sweep_phrase: str) -> str:
    """Collapsible explainer for the all-in-row table's abbreviations.

    Lists each loadout label with its abbreviation, plus the standing
    abbreviations the table header uses (``WR``, ``Flip``).

    ``sweep_phrase`` comes from ``_sweep_dims_phrase`` -- this note has no
    loadout dicts of its own, and spelling the dimensions by hand here is
    how the page ended up claiming 4096 x 9 beside a methodology block
    that had already been taught to derive them.
    """
    pairs = []
    seen = set()
    for lbl, abbr in zip(labels, abbrevs):
        if abbr in seen:
            continue
        seen.add(abbr)
        pairs.append((abbr, lbl))
    pairs.sort(key=lambda p: p[0])
    items = ''.join(
        f'<li><strong>{html.escape(a)}</strong> = {html.escape(l)}</li>'
        for a, l in pairs
    )
    return (
        '<details class="abbrev-note">'
        '<summary>Abbreviations used in the table below</summary>'
        '<ul class="abbrev-list">'
        f'{items}'
        f'<li><strong>WR</strong> = win rate (fraction of {sweep_phrase} '
        'where the loadout scores &gt; 500; 500 = tie)</li>'
        '<li><strong>Flip</strong> = loadouts disagree on win/loss for '
        'this opponent. "No flip (W)" or "No flip (L)" = all loadouts '
        'land on the same side of the 50% line.</li>'
        '</ul></details>'
    )


def _render_all_in_row_matchup_table(
    loadouts_data: list[dict],
    shared_opponents: list[str],
    gm: dict,
    league: str,
) -> tuple[str, int]:
    """All-N-in-row matchup delta table for 3+ loadout comparisons.

    One row per shared opponent. Columns: opponent name, one WR column
    per loadout (color-coded green >= 50%, red < 50%), one Flip column
    that either reads "No flip (W)" / "No flip (L)" when every loadout
    lands on the same side of the 50% line, or N per-loadout W/L
    badges when the split is non-trivial.

    Returns ``(table_html, disagreement_count)``. Caller emits a summary
    line from the count.

    Headers use the short ``_loadout_abbrev`` form; the full label is
    available in each column's ``title`` tooltip and in the sibling
    abbreviation-note collapsible.
    """
    labels = [ld['spec'].label for ld in loadouts_data]
    abbrevs = [_loadout_abbrev(lbl) for lbl in labels]
    maps = [dict(zip(ld['opponents'], ld['per_opponent_win_rate']))
            for ld in loadouts_data]

    # Sort opponents by number of loadouts that win (desc), then by
    # the best loadout's WR (desc). Keeps the "who flips?" rows toward
    # the middle and the "always wins" / "always loses" blocks at the
    # ends.
    def _sort_key(name):
        wrs = [m[name] for m in maps]
        n_wins = sum(1 for wr in wrs if wr >= 0.5)
        return (-n_wins, -max(wrs))
    sorted_opps = sorted(shared_opponents, key=_sort_key)

    rows = []
    disagree_count = 0
    for name in sorted_opps:
        wrs = [m[name] for m in maps]
        wins = [wr >= 0.5 for wr in wrs]
        all_win = all(wins)
        all_lose = not any(wins)
        is_flip = not (all_win or all_lose)
        if is_flip:
            disagree_count += 1

        cells = [f'<td>{html.escape(name)}</td>']
        for wr, is_win, lbl in zip(wrs, wins, labels):
            cls = 'delta-pos' if is_win else 'delta-neg'
            cells.append(
                f'<td class="{cls}" title="{html.escape(lbl)}: '
                f'{100 * wr:.1f}% ({"win" if is_win else "loss"})">'
                f'{100 * wr:.1f}%</td>'
            )
        if is_flip:
            badges = []
            # Per-loadout #opp-<slug> deep link into each loadout's own
            # dive. Matches the pairwise-table precedent: each badge is a
            # jumping-off point for the reader to drill into "why does
            # this loadout win/lose this matchup?" on the richer per-
            # loadout anchor + threshold-tier evidence in the dive.
            opp_anchor = opp_slug(name)
            for ld, abbr, is_win in zip(loadouts_data, abbrevs, wins):
                spec = ld['spec']
                badge_cls = 'flip-pos' if is_win else 'flip-neg'
                wl = 'W' if is_win else 'L'
                href = None
                if (spec.dive_slug and opp_anchor
                        and opp_anchor in ld['opp_anchor_ids']):
                    href = (f'../../{spec.dive_slug}/index.html'
                            f'#opp-{opp_anchor}')
                if href:
                    badges.append(
                        f'<a class="flip-badge {badge_cls}" '
                        f'href="{html.escape(href)}" '
                        f'title="{html.escape(spec.label)} {wl} vs '
                        f'{html.escape(name)} - jump to this '
                        f'matchup in the {html.escape(spec.label)} '
                        f'dive">'
                        f'{html.escape(abbr)} {wl}</a>'
                    )
                else:
                    badges.append(
                        f'<span class="flip-badge {badge_cls}" '
                        f'title="{html.escape(spec.label)} {wl}">'
                        f'{html.escape(abbr)} {wl}</span>'
                    )
            flip_cell = (
                f'<td class="matchup-all-flip">{"".join(badges)}</td>'
            )
        else:
            overall = 'W' if all_win else 'L'
            tip = ('All loadouts win this matchup (green row).'
                   if all_win
                   else 'All loadouts lose this matchup (red row).')
            flip_cell = (
                f'<td class="flip-badge flip-none" '
                f'title="{html.escape(tip)}">No flip ({overall})</td>'
            )
        row_cls = 'matchup-delta-flip' if is_flip else ''
        rows.append(
            f'<tr class="{row_cls}">' + ''.join(cells) + flip_cell + '</tr>'
        )

    header_cells = [
        '<th scope="col" data-sort="str">Opponent</th>'
    ]
    for lbl, abbr in zip(labels, abbrevs):
        header_cells.append(
            f'<th scope="col" data-sort="pct" '
            f'title="{html.escape(lbl)} win rate. Green = win (&ge;50%), '
            f'red = loss (&lt;50%).">'
            f'{html.escape(abbr)}</th>'
        )
    header_cells.append(
        '<th scope="col" data-sort="str" '
        'title="\'No flip (W/L)\' when all loadouts agree; otherwise '
        'per-loadout W/L badges show which loadouts win and which lose '
        'this matchup.">'
        'Flip</th>'
    )
    header = '<thead><tr>' + ''.join(header_cells) + '</tr></thead>'
    body = '<tbody>' + ''.join(rows) + '</tbody>'
    table = (
        '<table class="matchup-delta matchup-all">'
        f'{header}{body}</table>'
    )
    return table, disagree_count


def _render_pairwise_table(a: dict, b: dict, shared_opponents: list[str],
                           gm: dict, league: str) -> tuple[str, int]:
    a_map = dict(zip(a['opponents'], a['per_opponent_win_rate']))
    b_map = dict(zip(b['opponents'], b['per_opponent_win_rate']))

    a_spec: LoadoutSpec = a['spec']
    b_spec: LoadoutSpec = b['spec']
    a_label = html.escape(a_spec.label)
    b_label = html.escape(b_spec.label)

    a_sid = _species_id(gm, a_spec.species)

    # Rank entries by signed delta so the biggest A-wins-over-B deltas lead.
    entries = []
    shields = (1, 1)
    for name in shared_opponents:
        a_r = a_map[name]
        b_r = b_map[name]
        delta_pp = 100.0 * (a_r - b_r)
        entries.append((name, a_r, b_r, delta_pp))
    entries.sort(key=lambda e: e[3], reverse=True)

    rows = []
    flip_count = 0
    for name, a_r, b_r, delta_pp in entries:
        a_wins = a_r >= 0.5
        b_wins = b_r >= 0.5
        flip = a_wins != b_wins
        if flip:
            flip_count += 1
            flip_dir = 'pos' if delta_pp > 0 else 'neg'
            row_cls = f'matchup-delta-flip matchup-delta-flip-{flip_dir}'
            badge_cls = f'flip-badge flip-{flip_dir}'
            if delta_pp > 0:
                badge_label = f'+{a_spec.label}'
                tooltip = (f'{a_spec.label} wins this matchup where '
                           f'{b_spec.label} loses it (aggregate win rate '
                           f'crosses the 50% line).')
            else:
                badge_label = f'+{b_spec.label}'
                tooltip = (f'{b_spec.label} wins this matchup where '
                           f'{a_spec.label} loses it (aggregate win rate '
                           f'crosses the 50% line).')
        else:
            row_cls = ''
            badge_cls = 'flip-badge flip-none'
            badge_label = 'No flip'
            if a_r >= 0.5 and b_r >= 0.5:
                tooltip = 'Both loadouts win this matchup on aggregate (both above 50%).'
            elif a_r < 0.5 and b_r < 0.5:
                tooltip = 'Both loadouts lose this matchup on aggregate (both below 50%).'
            else:
                tooltip = 'No flip across the 50% line.'

        opp_slug, opp_base, opp_is_shadow = _resolve_opponent(name)
        opp_url = None
        if a_sid is not None:
            try:
                opp_fast_id, opp_charged_ids = get_default_moveset(
                    opp_base, league, shadow=opp_is_shadow)
            except KeyError:
                opp_fast_id, opp_charged_ids = None, None
            if opp_fast_id:
                opp_url = pvpoke_single_battle_url(
                    gm, league, shields,
                    focal_species_id=a_sid,
                    focal_fast_id=a_spec.fast_move,
                    focal_charged_ids=list(a_spec.charged_moves),
                    opp_species_id=opp_slug,
                    opp_fast_id=opp_fast_id,
                    opp_charged_ids=list(opp_charged_ids or []),
                )

        if opp_url:
            badge_html = (
                f'<a class="{badge_cls}" href="{html.escape(opp_url)}" '
                f'target="_blank" rel="noopener" '
                f'title="{html.escape(tooltip)}">{html.escape(badge_label)}</a>'
            )
        else:
            badge_html = (
                f'<span class="{badge_cls} flip-unlinked" '
                f'title="{html.escape(tooltip)}">{html.escape(badge_label)}</span>'
            )

        delta_cls = 'delta-pos' if delta_pp > 0 else 'delta-neg' if delta_pp < 0 else ''
        rows.append(
            f'<tr class="{row_cls}">'
            f'<td>{html.escape(name)}</td>'
            f'<td>{100 * a_r:.1f}%</td>'
            f'<td>{100 * b_r:.1f}%</td>'
            f'<td class="{delta_cls}">{delta_pp:+.1f}</td>'
            f'<td>{badge_html}</td>'
            f'</tr>'
        )

    table = (
        '<table class="matchup-delta" '
        'data-default-sort="3" data-default-dir="desc">'
        '<thead><tr>'
        '<th scope="col" data-sort="str">Opponent</th>'
        f'<th scope="col" data-sort="pct" '
        f'title="Win rate with {a_label}. Varies all {_sweep_dims_phrase(a)}; '
        f'opponent fixed at PvPoke-default IVs. Win = battle rating '
        f'&gt; 500 (500 = tie).">{a_label} Win Rate</th>'
        f'<th scope="col" data-sort="pct" '
        f'title="Win rate with {b_label}. Varies all {_sweep_dims_phrase(b)}; '
        f'opponent fixed at PvPoke-default IVs.">{b_label} Win Rate</th>'
        '<th scope="col" data-sort="num" '
        'title="Change in win rate in percentage points (first column minus second).'
        '">&#916; (pp)</th>'
        '<th scope="col" data-sort="bool" '
        'title="Whether the matchup crosses the 50% win line between the '
        'two loadouts.">Flip?</th>'
        '</tr></thead>'
        '<tbody>' + ''.join(rows) + '</tbody>'
        '</table>'
    )
    return table, flip_count


def _render_verdict(loadouts_data: list[dict]) -> str:
    """Win-rate framing for the lead line, matching the CD article."""
    parts = []
    for ld in loadouts_data:
        spec: LoadoutSpec = ld['spec']
        parts.append(
            f'<code>{html.escape(spec.label)}</code> wins '
            f'<strong>{100 * ld["win_rate"]:.1f}%</strong> of simulated '
            f'matchups'
        )
    joined = '; '.join(parts)
    return f'<p class="verdict-line">{joined}.</p>'


def _authored_by_class(authored_by: str) -> str:
    """Map the optional ``authored_by`` enum to a CSS modifier class.

    Mirrors ``deep_dive_rendering._authored_by_class``; kept local so
    this module doesn't have to import from the dive renderer. Values:
    ``human``/``mixed`` (gold), ``ai`` (orange), ``auto`` (blue).
    Unknown or empty → empty string (no modifier; falls back to the
    default green ``compare-summary`` look).
    """
    val = (authored_by or '').strip().lower()
    if val in {'human', 'ai', 'mixed', 'auto'}:
        return f' authored-{val}'
    return ''


def _authorship_banner_html(authored_by: str) -> str:
    """Render the prominent top authorship banner for a comparison page.

    Maps the comparison ``authored_by`` enum (``human``/``ai``/``mixed``/
    ``auto``) onto the article banner vocabulary so the standalone page
    carries the same colored "who wrote this" bar that deep dives and CD
    articles show at the top. ``human`` -> expert (gold), ``mixed`` ->
    both (green), ``auto`` -> auto (blue) all route through
    ``render_authorship_banner``. ``ai`` has no article-banner tier, so
    it's emitted directly (amber) to avoid silently stripping the AI
    attribution. Empty/unknown -> no banner (don't invent a tier).
    """
    val = (authored_by or '').strip().lower()
    mapping = {'human': 'expert', 'mixed': 'both', 'auto': 'auto'}
    if val in mapping:
        return render_authorship_banner(mapping[val])
    if val == 'ai':
        return (
            '<div class="authorship-banner ai">'
            "This page's framing was drafted by an LLM and "
            'has not been reviewed by a human expert.'
            '</div>\n'
        )
    return ''


def build_comparison_fragment(loadouts_data: list[dict], league: str,
                              gm: dict, title: str,
                              summary: str = '',
                              authored_by: str = '',
                              author: str = '',
                              include_matchup_delta: bool = True) -> str:
    """Return the HTML fragment for embedding in an article section.

    Contents: base-stat table, moveset-stat table, verdict, and (when
    ``include_matchup_delta`` is True) one matchup-delta table per
    unordered pair of loadouts plus a flip-count roll-up. Articles that
    already render per-form matchup-delta tables elsewhere should pass
    ``include_matchup_delta=False`` to avoid duplicating that content.

    ``authored_by`` is the enum (``human``/``ai``/``mixed``/``auto``);
    when set it colours the summary block's left-edge sidebar to match
    the dive's species-narrative palette so a reader can tell expert-
    authored framing from Claude-drafted framing at a glance. ``author``
    is the free-form attribution shown inline below the summary (e.g.
    ``"mglerner"``); rendered verbatim, HTML-escaped.
    """
    shared = _align_opponents(loadouts_data)

    bits: list[str] = []
    # Derive the sweep dimensions from the parsed dives rather than
    # hardcoding them: a dive with a different IV sweep or scenario set
    # would otherwise be described by a stale constant. The win boundary
    # is battle rating > 500 (500 = tie), matching the aggregation at
    # load_loadout_data and src/gopvpsim/battle.py WIN_RATING.
    bits.append(
        f'<details class="methodology-details compare-lead-details">'
        f'<summary>About these numbers</summary>'
        f'<p>{_sweep_dims_phrase(loadouts_data[0])} per '
        f'loadout; {len(shared)} opponents are common to all loadouts. '
        f'Win rate = fraction of those simulations with a battle rating '
        f'above 500 (500 is a tie). Methodology: '
        f'<a href="../../guides/how-this-works/'
        f'#we-sweep-every-iv-spread-not-just-the-top-ones">'
        f'How This Works guide</a>.</p>'
        f'</details>'
    )

    dive_items = []
    for ld in loadouts_data:
        label = html.escape(ld['spec'].label)
        slug = ld['spec'].dive_slug
        species = html.escape(ld['spec'].species)
        dive_items.append(
            f'<li><strong>{label}:</strong> {species} '
            f'(<a href="../../{slug}/">dive</a>)</li>'
        )
    bits.append('<ul class="compare-dives">' + ''.join(dive_items) + '</ul>')

    if summary:
        summary_html = html.escape(summary.strip()).replace('\n\n', '</p><p>')
        cls_suffix = _authored_by_class(authored_by)
        author_line = ''
        if author.strip():
            author_line = (
                '<p class="narrative-attribution"><em>'
                f'{html.escape(author.strip())}</em></p>'
            )
        bits.append(
            f'<div class="compare-summary{cls_suffix}">'
            f'<p>{summary_html}</p>{author_line}</div>'
        )

    bits.append('<h3>Base Stats</h3>')
    bits.append(_render_base_stats_table(loadouts_data, gm))

    bits.append('<h3>Moveset</h3>')
    bits.append(_render_moveset_table(loadouts_data, gm))

    bits.append('<h3>Verdict</h3>')
    bits.append(_render_verdict(loadouts_data))

    if include_matchup_delta:
        # For 3+ loadouts render a single all-in-row table rather than
        # C(N,2) pairwise tables (6 tables for N=4 is too much reading).
        # N=2 keeps the pairwise format because its inline Δ (pp) +
        # per-opponent PvPoke deep-link is still the best shape for a
        # two-way side-by-side.
        if len(loadouts_data) >= 3:
            bits.append('<h3>Matchup Delta</h3>')
            labels = [ld['spec'].label for ld in loadouts_data]
            abbrevs = [_loadout_abbrev(lbl) for lbl in labels]
            bits.append(_render_abbreviation_note(
                labels, abbrevs, _sweep_dims_phrase(loadouts_data[0])))
            table, disagree = _render_all_in_row_matchup_table(
                loadouts_data, shared, gm, league)
            bits.append(table)
            bits.append(
                f'<p class="matchup-delta-summary">{disagree} of '
                f'{len(shared)} opponents show a loadout split '
                f'(at least one loadout wins and at least one loses). '
                f'The remaining {len(shared) - disagree} opponent(s) '
                f'resolve the same way for every loadout.</p>'
            )
        else:
            pairs = list(itertools.combinations(loadouts_data, 2))
            per_pair_heading = len(pairs) > 1
            for a, b in pairs:
                if per_pair_heading:
                    pair_heading = f'{a["spec"].label} vs {b["spec"].label}'
                    bits.append(f'<h3>{html.escape(pair_heading)}</h3>')
                else:
                    bits.append('<h3>Matchup Delta</h3>')
                table, flips = _render_pairwise_table(a, b, shared, gm, league)
                bits.append(table)
                bits.append(
                    f'<p class="matchup-delta-summary">{flips} of {len(shared)} '
                    f'opponents flip across the 50% win line between '
                    f'{html.escape(a["spec"].label)} and '
                    f'{html.escape(b["spec"].label)}.</p>'
                )

    return '\n'.join(bits)


COMPARE_CSS = """
table.base-stat-compare, table.moveset-compare {
  border-collapse: collapse; margin: 12px 0; width: 100%; font-size: 14px;
}
table.base-stat-compare th, table.base-stat-compare td,
table.moveset-compare th, table.moveset-compare td {
  border: 1px solid var(--border); padding: 6px 10px; text-align: left;
}
table.base-stat-compare thead th, table.moveset-compare thead th {
  background: var(--surface); color: var(--heading);
}
table.base-stat-compare tbody th, table.moveset-compare tbody th {
  background: var(--surface-2); color: var(--text-muted); font-weight: 500;
}
table.base-stat-compare tbody td, table.moveset-compare tbody td {
  background: var(--surface-2); color: var(--text);
}
span.move-aside { color: var(--text-muted); font-size: 12px; }
p.compare-lead { font-size: 14px; color: var(--text-muted); }
div.compare-summary { --sidebar-color: var(--callout-both);
  font-size: 14px; color: var(--callout-fg); background: var(--callout-bg);
  padding: 10px 14px 10px 18px; border-radius: 2px; }
div.compare-summary p { margin: 0 0 6px 0; }
div.compare-summary p:last-child { margin-bottom: 0; }
/* Authorship palette mirrors the dive's Species narrative blocks so a
 * reader recognises gold=human, orange=AI, blue=auto across the site. */
div.compare-summary.authored-human,
div.compare-summary.authored-mixed { --sidebar-color: var(--callout-expert); }
div.compare-summary.authored-ai { --sidebar-color: var(--callout-ai); }
div.compare-summary.authored-auto { --sidebar-color: var(--callout-auto); }
div.compare-summary p.narrative-attribution { color: var(--text-muted);
  font-size: 0.82rem; margin: 6px 0 0 0; font-style: italic; }
ul.compare-dives { margin: 6px 0 10px 20px; padding: 0; font-size: 14px; }
ul.compare-dives li { margin: 2px 0; }
details.methodology-details { --sidebar-color: var(--callout-auto);
  background: var(--callout-bg); border-radius: 2px;
  padding: 8px 12px 8px 16px; font-size: 13px; color: var(--callout-fg);
  margin: 8px 0; }
details.methodology-details summary { cursor: pointer;
  color: var(--heading); font-weight: 500; }
details.methodology-details p { margin: 8px 0 0 0; }
"""


def render_standalone_html(title: str, description: str,
                           fragment: str, dive_links: list[tuple[str, str]],
                           authored_by: str = '',
                           authored_by_kind: str = '') -> str:
    """Wrap the fragment in a full HTML page for the comparisons/ URL.

    ``authored_by`` is the free-form attribution shown in the footer
    (e.g. ``"mglerner"``). ``authored_by_kind`` is the enum
    (``human``/``ai``/``mixed``/``auto``) that drives the prominent top
    authorship banner; empty/unknown renders no banner.
    """
    # Reuse the article stylesheet look-and-feel; duplicate the matchup-delta
    # styles so the standalone page renders correctly on its own.
    dive_link_html = ''
    if dive_links:
        items = ''.join(
            f'<li><a href="{html.escape(url)}">{html.escape(label)}</a></li>'
            for label, url in dive_links
        )
        dive_link_html = f'<div class="related"><strong>Source dives</strong><ul>{items}</ul></div>'

    _by = f'By {html.escape(authored_by)} &middot; ' if authored_by else ''
    author_html = (f'<footer><p>{_by}gopvpsim</p>'
                   f'<p>{PVPOKE_ATTRIBUTION_SHORT}</p></footer>'
                   # comparisons live at comparisons/<slug>/index.html -> root is two up
                   + support_footer_html('../../'))
    _sidebar_css = sidebar_css([
        '.related', 'p.verdict-line',
        'div.compare-summary', 'details.methodology-details',
    ])
    return f"""<!DOCTYPE html>
<html {data_theme_attr()}>
<head>
<meta charset="utf-8">
{theme_head_script()}
<title>{html.escape(title)}</title>
<style>{theme_css()}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
         sans-serif; max-width: 760px; margin: 40px auto; padding: 0 20px;
         background: var(--bg); color: var(--text); line-height: 1.6; }}
  h1 {{ color: var(--title); margin-bottom: 6px; }}
  h2, h3 {{ color: var(--heading); border-bottom: 1px solid var(--border);
        padding-bottom: 6px; margin-top: 30px; font-size: 1.15em;
        font-weight: 700; letter-spacing: .02em; }}
  h3 {{ border-bottom: none; margin-top: 18px; font-size: 1.05em; }}
  a {{ color: var(--accent); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  p {{ margin: 10px 0; }}
  code {{ background: var(--surface); padding: 2px 5px; border-radius: 2px;
          font-size: 0.9em; }}
  .related {{ --sidebar-color: var(--accent);
              background: var(--surface); padding: 12px 16px 12px 20px;
              border-radius: 2px; margin: 16px 0; }}
  .related ul {{ margin: 6px 0 0 0; padding-left: 20px; }}
  /* Callout: all-sides border carries the authorship tier (no left bar). */
  .authorship-banner {{ padding: 10px 14px; border-radius: 0;
                        margin-bottom: 16px; font-size: 14px;
                        background: var(--callout-bg); color: var(--callout-fg);
                        border: 1px solid var(--sidebar-color, var(--text-muted)); }}
  .authorship-banner.expert {{ --sidebar-color: var(--callout-expert); }}
  .authorship-banner.both {{ --sidebar-color: var(--callout-both); }}
  .authorship-banner.auto {{ --sidebar-color: var(--callout-auto); }}
  .authorship-banner.ai {{ --sidebar-color: var(--callout-ai); }}
  table.matchup-delta {{ border-collapse: collapse; margin: 10px 0;
                         width: 100%; font-size: 13px; }}
  table.matchup-delta th, table.matchup-delta td {{ border: 1px solid var(--border);
        padding: 5px 9px; text-align: left; }}
  table.matchup-delta thead th {{ background: var(--surface); color: var(--heading); }}
  table.matchup-delta tbody td {{ background: var(--surface-2); color: var(--text); }}
  table.matchup-delta td.delta-pos {{ color: var(--win); font-weight: 600; }}
  table.matchup-delta td.delta-neg {{ color: var(--loss); font-weight: 600; }}
  .flip-badge {{ display: inline-block; padding: 1px 8px; border-radius: 4px;
        font-size: 11px; font-weight: 600; text-transform: uppercase;
        text-decoration: none; }}
  a.flip-badge:hover {{ text-decoration: underline; filter: brightness(1.15); }}
  .flip-badge.flip-pos {{ background: var(--surface-2); color: var(--win);
        border: 1px solid var(--win); }}
  .flip-badge.flip-neg {{ background: var(--surface-2); color: var(--loss);
        border: 1px solid var(--loss); }}
  .flip-badge.flip-none {{ background: var(--surface-2); color: var(--text-muted);
        border: 1px solid var(--border-2); }}
  .flip-badge.flip-unlinked {{ opacity: 0.75; cursor: help; }}
  table.matchup-delta tr.matchup-delta-flip-pos td {{ background: var(--surface-2); }}
  table.matchup-delta tr.matchup-delta-flip-neg td {{ background: var(--surface-2); }}
  /* All-in-row matchup table (N>=3 loadouts): neutral row tint for
     opponents where loadouts disagree on W/L, since there's no single
     "winning side" to colour toward. */
  table.matchup-all tr.matchup-delta-flip td {{ background: var(--surface-2); }}
  table.matchup-all td.matchup-all-flip {{ padding: 3px 6px; }}
  table.matchup-all td.matchup-all-flip .flip-badge {{ margin: 1px 2px; }}
  details.abbrev-note {{ --sidebar-color: var(--callout-auto);
        background: var(--callout-bg); border-radius: 2px;
        padding: 8px 12px 8px 16px; font-size: 13px; color: var(--callout-fg);
        margin: 8px 0; }}
  details.abbrev-note summary {{ cursor: pointer; color: var(--heading);
        font-weight: 500; }}
  details.abbrev-note ul.abbrev-list {{ margin: 8px 0 0 0; padding-left: 20px; }}
  details.abbrev-note ul.abbrev-list li {{ margin: 3px 0; }}
  p.verdict-line {{ --sidebar-color: var(--callout-both);
                    background: var(--callout-bg); padding: 10px 14px 10px 18px;
                    color: var(--callout-fg); border-radius: 2px; }}
  p.matchup-delta-summary {{ font-size: 13px; color: var(--text-muted); margin-top: 8px; }}
  footer {{ color: var(--text-muted); font-size: 13px; margin-top: 40px;
            border-top: 1px solid var(--border); padding-top: 12px; }}
{COMPARE_CSS}
{_sidebar_css}
</style>
</head>
<body>
{theme_picker_html()}
<h1>{html.escape(title)}</h1>
{_authorship_banner_html(authored_by_kind)}<p>{html.escape(description)}</p>
{dive_link_html}
{fragment}
{author_html}
</body>
</html>
"""


def _toml_string(s: str) -> str:
    """Serialise a Python string to TOML basic-string form.

    Escapes backslashes and double-quotes so description fields
    containing quoted phrases round-trip correctly. Multi-line
    strings use triple-quoted form (which already handles inner
    single quotes) with any literal triple-quote run inside the
    content escaped defensively.
    """
    if '\n' in s:
        # Triple-quoted multi-line: only need to guard against a
        # literal triple-quote run inside the content.
        escaped = s.replace('"' * 3, '\\"\\"\\"')
        return f'"""\n{escaped}\n"""'
    escaped = s.replace('\\', '\\\\').replace('"', '\\"')
    return f'"{escaped}"'


def parse_spec(spec_path: Path) -> dict:
    with open(spec_path, 'rb') as f:
        data = tomllib.load(f)
    missing = [k for k in ('slug', 'title', 'league', 'loadouts') if k not in data]
    if missing:
        sys.exit(f'Spec TOML missing fields: {missing}')
    if len(data['loadouts']) < 2:
        sys.exit('Spec must declare at least 2 loadouts')
    if len(data['loadouts']) > 4:
        sys.exit('Spec declares more than 4 loadouts; MVP renderer caps at N=4')
    loadouts: list[LoadoutSpec] = []
    for raw in data['loadouts']:
        loadouts.append(LoadoutSpec(
            label=raw['label'],
            species=raw['species'],
            dive_slug=raw['dive_slug'],
            fast_move=raw['fast_move'],
            charged_moves=tuple(raw['charged_moves']),
            shadow=bool(raw.get('shadow', False)),
        ))

    # Optional `order = [label, ...]` field reorders loadouts for display
    # (column order in comparison tables, card order in IV recs, etc.).
    # Labels not present in `order` keep their relative declaration order
    # at the end, so a partial list still works. Unknown labels fail
    # loudly so typos don't silently no-op.
    order = data.get('order')
    if order is not None:
        if not isinstance(order, list) or not all(isinstance(x, str) for x in order):
            sys.exit(f"{spec_path}: 'order' must be a list of label strings.")
        known = {lo.label for lo in loadouts}
        unknown = [lbl for lbl in order if lbl not in known]
        if unknown:
            sys.exit(
                f"{spec_path}: 'order' references unknown label(s) "
                f"{unknown}; known labels: {sorted(known)}.")
        by_label = {lo.label: lo for lo in loadouts}
        ordered: list[LoadoutSpec] = []
        for lbl in order:
            ordered.append(by_label.pop(lbl))
        for lo in loadouts:
            if lo.label in by_label:
                ordered.append(lo)
                del by_label[lo.label]
        loadouts = ordered

    data['loadout_specs'] = loadouts
    return data


def run_comparison(spec: dict) -> tuple[str, list[dict]]:
    """Load data for every loadout and render the fragment. Return both."""
    loadouts_data = [load_loadout_data(s) for s in spec['loadout_specs']]
    gm = load_gamemaster()
    fragment = build_comparison_fragment(
        loadouts_data=loadouts_data,
        league=spec['league'],
        gm=gm,
        title=spec['title'],
        summary=spec.get('summary', ''),
        authored_by=spec.get('authored_by', ''),
        author=spec.get('author', ''),
    )
    return fragment, loadouts_data


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Compare two-or-more Pokemon loadouts by win rate.')
    parser.add_argument('spec_toml', type=Path, help='Comparison spec TOML.')
    parser.add_argument('--out-dir', type=Path, default=None,
                        help='Override default output dir.')
    args = parser.parse_args()

    spec = parse_spec(args.spec_toml)
    fragment, loadouts_data = run_comparison(spec)

    slug = spec['slug']
    out_dir = args.out_dir or (COMPARISONS_DIR / slug)
    out_dir.mkdir(parents=True, exist_ok=True)

    dive_links = [
        (ld['spec'].label, f'../../{ld["spec"].dive_slug}/')
        for ld in loadouts_data
    ]
    description = spec.get('summary', '') or spec['title']
    page = render_standalone_html(
        title=spec['title'],
        description=description,
        fragment=fragment,
        dive_links=dive_links,
        authored_by=spec.get('author', ''),
        authored_by_kind=spec.get('authored_by', ''),
    )
    index_path = out_dir / 'index.html'
    index_path.write_text(page)

    meta = (
        f'title = {_toml_string(spec["title"])}\n'
        f'description = {_toml_string(description.strip())}\n'
        f'landing = "index.html"\n'
    )
    (out_dir / 'meta.toml').write_text(meta)

    print(f'Wrote {index_path}')
    print(f'Wrote {out_dir / "meta.toml"}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
