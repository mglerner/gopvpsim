#!/usr/bin/env python
"""Render the PoGoDives strat page (PLAN2 S2, owner decision D5): the rules
in force, what the strat gains and gives up against PvPoke play per league
x bait, its stated limits, and how to replay a line on PvPoke.

Every number on the page is filled from data:

- the top-N grids of ``scripts/strat_grid.py`` (``<pool>_<on|off>.json``
  in ``--grid-dir``, default ``userdata/strat_grid/``; all six are
  required), read through ``strat_grid.load_grid``, which refuses a grid
  whose engine or gamemaster stamp is not today's or whose cells file
  changed (so the six share today's stamps);
- the per-dive ``strat_summary.json`` sidecars (PLAN2 P1) under
  ``--sidecar-root`` (default ``userdata/website/``), when present. A
  sidecar whose bake stamp differs from the grids' engine or gamemaster,
  whose schema version is not ``tier_diff.STRAT_SUMMARY_VERSION``, or
  that has no moveset-0 key of its analysis's opponent IVs is refused (a
  page baked under another engine cannot share a table with them).

Prose is the owner's: ``articles/pogodives-strat.toml`` holds one slot per
section (ship-mode narrative policy). An empty slot omits its paragraph; a
filled slot needs ``authored_by`` "human" or "mixed". ``--publish``
refuses while any slot outside ``OPTIONAL_SLOTS`` is empty, and requires
the example links.

Layout: the intro and the two departures from PvPoke's play (the rule for
every Pokemon, the Cramorant sheet) are always visible; every table section
is a ``<details>`` the reader opens.

Example links (``--verify-links``): for the largest SP vs PP losses and
gains of each grid (Cramorant cells excluded), the cell is re-simulated
with a battle log and must reproduce the grid; the PvPoke-play link (a
plain pvpoke.com battle) and the strat link (a pvpoke.com sandbox that
replays our line) are each run through PvPoke's own Battle.js
(``pvpoke_sandbox.verify_urls``, node + ``../pvpoke``) and shown only when
the replay matches our battle; the number left out is logged. Without
the flag the page has no links.

Writes ``index.html`` into ``--out`` (no ``meta.toml``, so a copy there
is not on the site index). ``--site`` writes the site copy instead:
``userdata/website/articles/pogodives-strat/`` with its ``meta.toml``,
always with ``--publish`` and ``--verify-links``.

    python scripts/render_strat_page.py (--out DIR | --site) [--grid-dir DIR]
        [--sidecar-root DIR] [--slots TOML] [--verify-links] [--publish]
"""
from __future__ import annotations

import argparse
import html
import json
import logging
import re
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
sys.path.insert(0, str(REPO / 'scripts'))

from gopvpsim.attribution import (  # noqa: E402
    PVPOKE_ATTRIBUTION_HTML, support_footer_html)
from gopvpsim.theme import (  # noqa: E402
    data_theme_attr, theme_css, theme_head_script, theme_picker_html)
import strat_grid as G  # noqa: E402
from render_article import format_body  # noqa: E402

log = logging.getLogger('render_strat_page')

SLOTS_TOML = REPO / 'articles' / 'pogodives-strat.toml'
SIDECAR_ROOT = REPO / 'userdata' / 'website'
# The page's place on the site (--site).
SITE_DIR = SIDECAR_ROOT / 'articles' / 'pogodives-strat'
# The site index's entry (scripts/build_website_index.py); written by --site.
META_TOML = (
    'title       = "The PoGoDives strategy"\n'
    'description = "AI + human. What the PoGoDives strategy adds to '
    "PvPoke's battle AI: the Go down fighting rule and the Cramorant "
    'sheet, with tables of what they change per league, the stated limits '
    'and example battles to replay on PvPoke."\n'
    'authorship  = "both"\n'
    'landing     = "index.html"\n'
    # lists above the Cramorant article on the index (owner, 2026-12-21)
    'order       = 1\n')
SLOTS = ('intro', 'toggle', 'rules_u1', 'rules_cramorant', 'decisions',
         'gains', 'limit_can_ko', 'limit_shields_up', 'limit_mirrors',
         'limit_rankings', 'replay', 'methods')
# Slots --publish does not require: an empty one only omits its section.
OPTIONAL_SLOTS = ('decisions',)
AUTHORED = ('human', 'mixed')
BAITS = (True, False)
# Examples shown per grid and direction (largest SP vs PP losses, gains).
EXAMPLES_SHOWN = 3
CRAMORANT_ARTICLE = '../cramorant-pogodives-strategy/'

POOL_LABELS = {'great': 'Great League', 'ultra': 'Ultra League',
               'master': 'Mega Master League'}
DIVE_LEAGUES = {'great': 'Great League', 'ultra': 'Ultra League',
                'master': 'Master League'}
BAIT_LABELS = {'on': 'bait on', 'off': 'bait off'}
# A dive grid's opponent IVs and bait (deep_dive_rendering.parse_mode).
DIVE_IV_LABELS = {'pvpoke': 'PvPoke default', 'rank1': 'Rank 1'}
DIVE_BAIT_TAGS = {'bait': 'on', 'nobait': 'off'}
VIEW_LABELS = {
    'SP_vs_PP': 'SP vs PP: the focal plays the PoGoDives strategy',
    'SS_vs_PP': 'SS vs PP: both sides play the PoGoDives strategy',
    'PS_vs_PP': 'PS vs PP: the opponent plays the PoGoDives strategy',
}
SCOPE_LABELS = {'mega_adopter': 'mega focal', 'vs_mega': 'mega opponent'}
SCEN = ['%d-%d' % s for s in G.SCENARIOS]
# Under the replay tables when a link is left out (example_links).
NO_LINK_NOTE = (
    '<p id="no-link-note">A dash means there is no link for that line: '
    'PvPoke\'s replay did not match our battle in every detail (score, HP '
    'and stat changes), so we leave it out. The score shown is still '
    'ours. PvPoke can reach the same score by a different sequence of '
    'moves.</p>\n')
# Battles linked under the GDF rule, always visible: (pool, focal sid,
# opponent sid, shields). The first two are the community reporter's own
# cases; the third is a Pokemon stacking energy against Cramorant.
SHOWCASE = (('great', 'rillaboom', 'mawile_shadow', (0, 0)),
            ('ultra', 'pangoro', 'tinkaton', (0, 0)),
            ('ultra', 'machamp_shadow', 'cramorant', (1, 1)))

# The rules in force: (rule, applies to, acts when, what it does). "Go down
# fighting" (GDF) is the page's name for the engine's rule U1.
RULES = [
    ('Go down fighting (GDF)', 'every Pokemon on the PoGoDives strategy',
     'it would use a fast move, has 0 shields, can afford a charged move, '
     'and the opponent can KO it with a charged move now',
     'throws its highest-damage affordable charged move'),
    ('GDF refinement: Disguise', 'GDF',
     "the opponent's charged move would hit an intact Disguise",
     'no throw (the hit deals 1)'),
    ('GDF refinement: Tempo', 'GDF',
     'the opponent is mid fast move and cannot act before its next decision',
     'no throw'),
    ('Cramorant sheet', 'Cramorant',
     'its start scenario has a sheet row', 'plays the sheet'),
    ('Mirror exemption', 'Cramorant sheet', 'the opponent is a Cramorant',
     'no sheet; PvPoke strategy + GDF'),
]


class StratPageError(RuntimeError):
    """An input the page cannot be built from (stale, missing, mixed)."""


def esc(s):
    return html.escape(str(s))


def fint(x):
    return f'{int(x):,}'


def fsign(x, nd=1):
    return f'{x:+.{nd}f}'


def per_k(count, battles):
    return f'{1000 * count / battles:.1f}'


def pct(part, whole):
    return f'{100 * part / whole:.2f}%' if whole else '-'


def display_name(ent):
    return ent['name'] + (' (Shadow)' if ent['shadow'] else '')


# ---------------------------------------------------------------- inputs
def load_slots(path=SLOTS_TOML):
    """{slot: body} with every slot present; refuses unknown or missing
    slots and a filled slot whose authored_by is not human / mixed."""
    data = tomllib.loads(Path(path).read_text())
    probs = [f'unknown slot [{k}]' for k in data if k not in SLOTS]
    probs += [f'missing slot [{k}]' for k in SLOTS if k not in data]
    out = {}
    for k in SLOTS:
        ent = data.get(k) or {}
        body = (ent.get('body') or '').strip()
        who = (ent.get('authored_by') or '').strip().lower()
        if body and who not in AUTHORED:
            probs.append(f'[{k}] has text but authored_by is {who!r} '
                         f'(must be one of {AUTHORED})')
        out[k] = body
    if probs:
        raise StratPageError(f'{path}: ' + '; '.join(probs))
    return out


def empty_slots(slots):
    return [k for k in SLOTS if not slots[k]]


def missing_slots(slots):
    """The empty slots --publish refuses."""
    return [k for k in empty_slots(slots) if k not in OPTIONAL_SLOTS]


def load_grids(grid_dir):
    """{(pool, bait tag): (meta, cells)} for every pool x bait; refuses a
    missing grid and a stale one (load_grid checks each against today's
    stamps, so the six cannot carry mixed stamps)."""
    grids = {}
    for pool in G.POOLS:
        for bait in BAITS:
            _npz, js = G.grid_paths(grid_dir, pool, bait)
            if not js.exists():
                raise StratPageError(f'grid {js} missing (run '
                                     f'scripts/strat_grid.py)')
            try:
                grids[pool, G.bait_tag(bait)] = G.load_grid(js)
            except G.GridStampError as e:
                raise StratPageError(str(e)) from e
    return grids


def load_sidecars(root, engine, gamemaster):
    """The per-dive strat summaries under ``root`` (sorted by path);
    refuses one whose bake stamp is missing or not the grids', whose
    schema version is not today's, or without a headline key."""
    from deep_dive_lib.tier_diff import (STRAT_SUMMARY_FILE,
                                         STRAT_SUMMARY_VERSION)
    out, probs = [], []
    for p in sorted(Path(root).glob(f'*/{STRAT_SUMMARY_FILE}')):
        s = json.loads(p.read_text())
        st = s.get('bakeStamp') or {}
        if (st.get('engine_hash'), st.get('gamemaster_hash')) != (
                engine, gamemaster):
            probs.append(f'{p}: bake stamp {st or None} is not the grids\' '
                         f'engine {engine} / gamemaster {gamemaster}')
        elif s.get('version') != STRAT_SUMMARY_VERSION:
            probs.append(f'{p}: version {s.get("version")!r}, not '
                         f'{STRAT_SUMMARY_VERSION}')
        elif headline_key(s) is None:
            probs.append(f'{p}: no moveset-0 key of analysis mode '
                         f'{s["analysisMode"]!r} in {sorted(s["keys"])}')
        else:
            out.append(s)
    if probs:
        raise StratPageError('sidecars refused: ' + '; '.join(probs))
    return out


def headline_key(summary):
    """The sidecar key the dives table reads: moveset 0 of the dive's
    analysis mode on the PvPoke tier (the mode without its strat tag);
    when the dive baked no such grid (a ``--bait off`` dive analyses
    bait-on but bakes only bait-off grids), the first moveset-0 key of
    the same opponent IVs, as deep_dive_rendering.analysis_page_mode
    picks; None when there is neither."""
    from deep_dive_rendering import (SCORE_KEY_L51_SUFFIX, SCORE_KEY_SEP,
                                     parse_mode)
    mode = ':'.join(p for p in summary['analysisMode'].split(':')
                    if p != 'pogodives')
    want = f'0{SCORE_KEY_SEP}{mode}'
    if want in summary['keys']:
        return want
    iv = parse_mode(mode)[0]
    for k in summary['keys']:
        mi, kmode = k.split(SCORE_KEY_SEP, 1)
        if (mi == '0' and not k.endswith(SCORE_KEY_L51_SUFFIX)
                and parse_mode(kmode)[0] == iv):
            return k
    return None


def example_specs(ros, i, j, bait):
    """The (focal, opponent) PokeSpecs of grid cell (i, j): the focal on
    the grid's bait axis, the opponent always baiting (the grid's column
    convention, strat_grid.config_policies)."""
    import pvpoke_sandbox as S
    return [S.PokeSpec(ent['sid'], ent['fast'], list(ent['charged']),
                       ivs=tuple(ent['ivs']), level=ent['level'],
                       bait_shields=1 if b else 0)
            for ent, b in ((ros[i], bait), (ros[j], True))]


# ---------------------------------------------------------------- links
def example_links(meta, cells, examples, bait, pvpoke_root=None):
    """{(i, j, k): {'PP': url, 'SP': url}} for the examples whose links
    replay our battle on PvPoke (a link that does not is left out)."""
    import pvpoke_sandbox as S
    from gopvpsim.battle import simulate
    from gopvpsim.pokemon import LEAGUE_CAPS
    ros, league = meta['roster_entries'], meta['league']
    ix = {c: n for n, c in enumerate(G.CONFIGS)}
    pending = []    # (cell, config, url, result, bp0, bp1)
    for ex in examples:
        i, j, k = ex['i'], ex['j'], ex['k']
        shields = G.SCENARIOS[k]
        specs = example_specs(ros, i, j, bait)
        for config in ('PP', 'SP'):
            p0, p1 = G.make_bp(ros[i], league), G.make_bp(ros[j], league)
            p0.reset_for_battle(shields[0], opponent=p1)
            p1.reset_for_battle(shields[1], opponent=p0)
            pol = G.config_policies(config, bait)
            r = simulate(p0, p1, charged_policy_0=pol[0],
                         charged_policy_1=pol[1], log=True)
            want = cells['score'][ix[config], i, j, k].tolist()
            if [r.pvpoke_score(0), r.pvpoke_score(1)] != want:
                raise StratPageError(
                    f'{meta["pool"]} {meta["bait"]} {config} {i},{j},{k}: '
                    f're-sim {r.pvpoke_score(0)} != grid {want[0]}')
            try:
                if config == 'PP':
                    url = S.plain_battle_url(LEAGUE_CAPS[league], *specs,
                                             shields, move_ids=True)
                else:
                    acts, _auto = S.timeline_to_actions(
                        r, p0, p1, partial_buffs=S.PAGE_LINK_PARTIAL_BUFFS)
                    url = S.sandbox_url(LEAGUE_CAPS[league], *specs,
                                        shields, acts, move_ids=True)
            except ValueError:      # SandboxLinkRefused is a ValueError
                continue
            pending.append(((i, j, k), config, url, r, p0, p1))
    reps = S.verify_urls([p[2] for p in pending], pvpoke_root=pvpoke_root)
    out = {}
    for (cell, config, url, r, p0, p1), rep in zip(pending, reps):
        if not S.replay_mismatches(rep, r, p0, p1):
            out.setdefault(cell, {})[config] = url
    shown = sum(len(v) for v in out.values())
    if shown < 2 * len(examples):
        log.warning('%s bait %s: %d of %d example links left out (not '
                    'built or not replayed by PvPoke)', meta['pool'],
                    meta['bait'], 2 * len(examples) - shown,
                    2 * len(examples))
    return out


# ---------------------------------------------------------------- html
def table(headers, rows, cls='num', tid=None):
    head = ''.join(f'<th>{esc(h)}</th>' for h in headers)
    body = ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in r) + '</tr>\n'
                   for r in rows)
    idattr = f' id="{tid}"' if tid else ''
    return (f'<table class="{cls}"{idattr}>\n<tr>{head}</tr>\n{body}'
            '</table>\n')


def slot_html(slots, name):
    """A slot's passage; ``[text](url)`` in it becomes a link."""
    body = slots[name]
    if not body:
        return ''
    inner = re.sub(r'\[([^\]]+)\]\(([^)\s]+)\)', r'<a href="\2">\1</a>',
                   format_body(body))
    return f'<div class="slot" data-slot="{name}">{inner}</div>\n'


def section(title, sid, inner):
    """A detail section: closed until the reader opens it."""
    return (f'<details class="fold" id="{sid}">\n'
            f'<summary>{esc(title)}</summary>\n{inner}</details>\n')


def showcase_cells(grids):
    """SHOWCASE resolved against the bait-on grids: {pool: [(i, j, k)]},
    leaving out a battle whose Pokemon left the pool."""
    out = {}
    for pool, focal, opp, shields in SHOWCASE:
        sids = [e['sid'] for e in grids[pool, 'on'][0]['roster_entries']]
        if focal in sids and opp in sids:
            out.setdefault(pool, []).append(
                (sids.index(focal), sids.index(opp),
                 G.SCENARIOS.index(shields)))
    return out


def showcase_html(grids, show_links):
    """Battles to open on PvPoke, both ways, under the GDF rule. Only
    with verified links, and only a battle with both of them."""
    if show_links is None:
        return ''
    ix = {c: n for n, c in enumerate(G.CONFIGS)}
    rows = []
    for pool, cells_ in showcase_cells(grids).items():
        m, cells = grids[pool, 'on']
        ros = m['roster_entries']
        for i, j, k in cells_:
            got = show_links.get(pool, {}).get((i, j, k), {})
            if not ('PP' in got and 'SP' in got):
                continue
            rows.append(
                [esc(POOL_LABELS[pool]), esc(display_name(ros[i])),
                 esc(display_name(ros[j])), SCEN[k]]
                + [f'<a href="{esc(got[c])}">'
                   f'{fint(int(cells["score"][ix[c], i, j, k, 0]))}</a>'
                   for c in ('PP', 'SP')])
    if not rows:
        return ''
    return ('<p>See it on PvPoke. Each score is a link: the first opens '
            'the battle as PvPoke plays it, the second opens PvPoke\'s '
            'sandbox with the first Pokemon playing our strategy.</p>\n'
            + table(['League', 'Pokemon', 'Opponent', 'Shields',
                     'PvPoke strategy', 'PoGoDives strategy'], rows, 'num',
                    'showcase'))


def changes_html(slots, grids=None, show_links=None):
    """The always-visible part: the two rules, Go down fighting first."""
    return (
        '<h2 id="changes">The two rules</h2>\n'
        '<h3>Go down fighting (GDF)</h3>\n'
        + slot_html(slots, 'rules_u1')
        + showcase_html(grids, show_links)
        + '<h3>The Cramorant strategy</h3>\n'
        + (slot_html(slots, 'rules_cramorant')
           or f'<p><a href="{CRAMORANT_ARTICLE}">The Cramorant strategy '
              'article</a></p>\n'))


def rules_html(grids):
    rows = [[esc(c) for c in r] for r in RULES]
    act = []
    for pool in G.POOLS:
        for tag in ('on', 'off'):
            m = grids[pool, tag][0]
            for c in ('PP', 'SS'):
                ct = m['counters'][c]
                thr = sum(ct['u1_throws'])
                hold = sum(ct['fainted_holding'])
                act.append([esc(POOL_LABELS[pool]), esc(BAIT_LABELS[tag]),
                            c, fint(ct['battles']), fint(thr),
                            per_k(thr, ct['battles']), fint(hold),
                            per_k(hold, ct['battles'])])
    return section('The rules in force', 'rules', (
        table(['Rule', 'Applies to', 'Acts when', 'What it does'], rows,
              'rules', 'rules-table')
        + '<h3>How often the rules act</h3>\n'
        + table(['League', 'Bait', 'Config', 'Battles', 'GDF throws',
                 'GDF throws per 1,000 battles',
                 'Fainted holding energy (symptom count)',
                 'Fainted holding per 1,000 battles'], act, 'num',
                'activity-table')))


def view_row(v):
    return [fint(v['cells']), fint(v['changed']),
            pct(v['changed'], v['cells']), fint(v['better']),
            fint(v['worse']), fint(v['wins_gained']), fint(v['wins_lost']),
            fint(v['points_gained']), fint(v['points_lost']),
            fsign(v['mean_change'])]


VIEW_HEADERS = ['Cells', 'Changed', 'Changed share', 'Better', 'Worse',
                'Wins gained', 'Wins lost', 'Points gained', 'Points lost',
                'Mean change (changed cells)']


def gains_html(grids, slots):
    out = []
    for pool in G.POOLS:
        rows = []
        for tag in ('on', 'off'):
            m = grids[pool, tag][0]
            for view in VIEW_LABELS:
                rows.append([esc(BAIT_LABELS[tag]), esc(VIEW_LABELS[view])]
                            + view_row(m['views'][view]['all']))
        out.append(f'<h3>{esc(POOL_LABELS[pool])}</h3>\n'
                   + table(['Bait', 'View'] + VIEW_HEADERS, rows, 'num',
                           f'gains-{pool}'))
    rows = []
    for tag in ('on', 'off'):
        m = grids['master', tag][0]
        for view in ('SP_vs_PP', 'PS_vs_PP'):
            for scope in SCOPE_LABELS:
                rows.append([esc(BAIT_LABELS[tag]), esc(VIEW_LABELS[view]),
                             esc(SCOPE_LABELS[scope])]
                            + view_row(m['views'][view][scope]))
    out.append('<h3>Mega Master League: megas</h3>\n'
               + table(['Bait', 'View', 'Cells with'] + VIEW_HEADERS, rows,
                       'num', 'gains-megas'))
    return section('Gains and costs against the PvPoke strategy', 'gains',
                   slot_html(slots, 'gains') + ''.join(out))


def limits_html(grids, sidecars, slots):
    ko = []
    sh = []
    for pool in G.POOLS:
        for tag in ('on', 'off'):
            m = grids[pool, tag][0]
            v = m['views']['SP_vs_PP']['excl_cramorant']
            ko.append([esc(POOL_LABELS[pool]), esc(BAIT_LABELS[tag]),
                       fint(v['worse']), fint(v['points_lost']),
                       fint(v['wins_lost']), fint(v['better']),
                       fint(v['points_gained']), fint(v['wins_gained'])])
            b = m['by_opp_shields']['SP_vs_PP']
            sh.append([esc(POOL_LABELS[pool]), esc(BAIT_LABELS[tag])]
                      + [x for s in '012' for x in
                         (fint(b[s]['changed']),
                          fsign(b[s]['median_change']))])
    parts = [
        '<h3>Can KO is not will KO</h3>\n', slot_html(slots, 'limit_can_ko'),
        table(['League', 'Bait', 'Worse cells', 'Points lost', 'Wins lost',
               'Better cells', 'Points gained', 'Wins gained'], ko, 'num',
              'limit-can-ko'),
        '<p class="note">SP vs PP, Cramorant cells excluded: every cell '
        'where the focal scores lower, not classified by cause.</p>\n',
        "<h3>Shields up</h3>\n", slot_html(slots, 'limit_shields_up'),
        table(['League', 'Bait', 'Changed, opponent 0 shields',
               'Median change', 'Changed, opponent 1 shield',
               'Median change', 'Changed, opponent 2 shields',
               'Median change'], sh, 'num', 'limit-shields'),
        '<p class="note">SP vs PP, by the opponent\'s starting shields.</p>\n',
    ]
    from deep_dive_rendering import SCORE_KEY_SEP, parse_mode
    dives = []
    for s in sidecars:
        key = headline_key(s)
        e = s['keys'][key]
        iv, bait = parse_mode(key.split(SCORE_KEY_SEP, 1)[1])
        r1 = e['rank1']
        sp = e['avgScoreSpearman']
        md = e['mirrorDown']
        label = (s['species'] + (' (Shadow)' if s['shadow'] else '')
                 + ', ' + DIVE_LEAGUES.get(s['league'], s['league'])
                 + (f', {s["cup"]}' if s['cup'] else ''))
        dives.append(dict(
            row=[esc(label), esc(DIVE_IV_LABELS.get(iv, iv)),
                 esc(BAIT_LABELS[DIVE_BAIT_TAGS[bait]]),
                 fint(e['cells']), fint(e['n']), fint(e['up']),
                 fint(e['down']),
                 'yes' if r1['pvpoke'] != r1['pogodives'] else 'no',
                 '-' if sp is None else f'{sp:.3f}',
                 'no mirror' if md is None else fint(md)],
            nodiff=s['noDifference'], r1=r1['pvpoke'] != r1['pogodives'],
            mirror=bool(md)))
    summary = table(
        ['Dives read', 'No difference', 'Avg-score rank 1 differs',
         'A spread wins fewer mirror cells'],
        [[fint(len(dives)), fint(sum(d['nodiff'] for d in dives)),
          fint(sum(d['r1'] for d in dives)),
          fint(sum(d['mirror'] for d in dives))]], 'num', 'dives-summary')
    parts += ['<h3>Mirrors</h3>\n', slot_html(slots, 'limit_mirrors'),
              '<h3>IV rankings</h3>\n', slot_html(slots, 'limit_rankings'),
              '<h3>The dives</h3>\n', summary]
    if dives:
        parts.append(table(
            ['Dive', 'Opponent IVs', 'Bait', 'Cells', 'Cells that differ',
             'Wins gained', 'Wins lost', 'Avg-score rank 1 differs',
             'Avg-score rank correlation (Spearman)',
             'Spreads with fewer mirror wins'],
            [d['row'] for d in dives], 'num', 'dives-table'))
        parts.append('<p class="note">SS vs PP, first moveset of each '
                     'dive.</p>\n')
    return section('Stated limits', 'limits', ''.join(parts))


def replay_html(grids, links, slots):
    parts = [slot_html(slots, 'replay')]
    all_rows = []
    for pool in G.POOLS:
        for tag in ('on', 'off'):
            m, cells = grids[pool, tag]
            ros = m['roster_entries']
            ix = {c: n for n, c in enumerate(G.CONFIGS)}
            rows = []
            exs = m['examples']['SP_vs_PP']
            for kind, lst in (('loss', exs['worst']), ('gain', exs['best'])):
                for ex in lst[:EXAMPLES_SHOWN]:
                    i, j, k = ex['i'], ex['j'], ex['k']
                    pp = int(cells['score'][ix['PP'], i, j, k, 0])
                    sp = int(cells['score'][ix['SP'], i, j, k, 0])
                    row = [kind, esc(display_name(ros[i])),
                           esc(display_name(ros[j])), SCEN[k], fint(pp),
                           fint(sp), f'{ex["delta"]:+d}']
                    if links is not None:
                        got = links.get((pool, tag), {}).get((i, j, k), {})
                        row += [f'<a href="{esc(got[c])}">{lab}</a>'
                                if c in got else '-'
                                for c, lab in (('PP', 'PvPoke strategy'),
                                               ('SP', 'PoGoDives strategy'))]
                    rows.append(row)
            if not rows:
                continue
            all_rows += rows
            heads = ['', 'Focal', 'Opponent', 'Shields', 'PvPoke strategy',
                     'PoGoDives strategy (focal)', 'Change']
            if links is not None:
                heads += ['Replay: PvPoke strategy',
                          'Replay: PoGoDives strategy']
            parts.append(f'<h3>{esc(POOL_LABELS[pool])}, '
                         f'{esc(BAIT_LABELS[tag])}</h3>\n'
                         + table(heads, rows, 'num',
                                 f'examples-{pool}-{tag}'))
    if any('-' in r[7:] for r in all_rows):
        parts.append(NO_LINK_NOTE)
    return section('Replay a line on PvPoke', 'replay', ''.join(parts))


def methods_html(grids, n_sidecars, slots):
    rows = []
    for pool in G.POOLS:
        for tag in ('on', 'off'):
            m = grids[pool, tag][0]
            lv = sorted({e['level'] for e in m['roster_entries']})
            rows.append([esc(POOL_LABELS[pool]), esc(BAIT_LABELS[tag]),
                         fint(m['n']), fint(m['n_mega']),
                         fint(m['counters']['PP']['battles']),
                         esc(', '.join(f'{x:g}' for x in lv))
                         if pool == 'master' else 'best under the CP cap',
                         f'<code>{esc(m["rankings_date"])}</code>',
                         f'<code>{esc(m["roster"])}</code>'])
    m0 = grids['great', 'on'][0]
    return section('Methods and provenance', 'methods', (
        slot_html(slots, 'methods')
        + table(['League', 'Bait', 'Roster (PvPoke rankings, default IVs '
                 'and movesets)', 'Megas', 'Battles per config', 'Level',
                 'Rankings snapshot', 'Roster fingerprint'], rows, 'num',
                'methods-table')
        + '<p class="note">Configs, focal first: P = PvPoke strategy, '
          'S = PoGoDives strategy. Shields: focal-opponent.</p>\n'
        + f'<p class="prov">engine <code>{esc(m0["engine"])}</code> '
          f'gamemaster <code>{esc(m0["gamemaster"])}</code> '
          f'per-dive summaries <code>{n_sidecars}</code></p>\n'
        + f'<p class="credit">{PVPOKE_ATTRIBUTION_HTML}</p>\n'))


PAGE_CSS = """
  body { margin: 0 auto; padding: 24px 20px 60px; max-width: 1180px;
         background: var(--bg); color: var(--text);
         font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI',
                      Helvetica, Arial, sans-serif; line-height: 1.5; }
  h1 { color: var(--title); margin: 0 0 6px; font-size: 26px; }
  h2 { color: var(--heading); margin: 34px 0 6px; font-size: 20px;
       border-bottom: 1px solid var(--border); padding-bottom: 4px; }
  h3 { color: var(--heading); margin: 20px 0 6px; font-size: 16px; }
  a { color: var(--accent); }
  table { border-collapse: collapse; margin: 8px 0; font-size: 13px; }
  th, td { border: 1px solid var(--border); padding: 3px 8px;
           vertical-align: top; }
  th { background: var(--surface); text-align: left; }
  table.num td { text-align: right; }
  table.num td:first-child, table.num td:nth-child(2) { text-align: left; }
  .note, .prov { color: var(--text-muted); font-size: 12.5px; }
  details.fold { margin: 14px 0; border-top: 1px solid var(--border);
                 padding-top: 8px; overflow-x: auto; }
  details.fold > summary { color: var(--heading); font-size: 18px;
                           font-weight: 600; cursor: pointer; }
"""


def render(grid_dir=G.OUT_DIR, sidecar_root=SIDECAR_ROOT,
           slots_path=SLOTS_TOML, *, verify_links=False, publish=False,
           pvpoke_root=None):
    """The page's HTML. Refuses (StratPageError) stale or foreign inputs,
    and with ``publish`` any empty slot or a render without links."""
    slots = load_slots(slots_path)
    if publish:
        empty = missing_slots(slots)
        if empty:
            raise StratPageError('empty owner slots in '
                                 f'{slots_path}: ' + ', '.join(empty))
        if not verify_links:
            raise StratPageError('--publish needs --verify-links')
    grids = load_grids(grid_dir)
    m0 = grids['great', 'on'][0]
    sidecars = load_sidecars(sidecar_root, m0['engine'], m0['gamemaster'])
    links = show_links = None
    if verify_links:
        from deep_dive_lib.sandbox_cells import preflight
        preflight(pvpoke_root)
        links = {}
        for (pool, tag), (m, cells) in grids.items():
            exs = m['examples']['SP_vs_PP']
            links[pool, tag] = example_links(
                m, cells, exs['worst'][:EXAMPLES_SHOWN]
                + exs['best'][:EXAMPLES_SHOWN], tag == 'on', pvpoke_root)
        show_links = {
            pool: example_links(grids[pool, 'on'][0], grids[pool, 'on'][1],
                                [dict(i=i, j=j, k=k) for i, j, k in cells_],
                                True, pvpoke_root)
            for pool, cells_ in showcase_cells(grids).items()}
    body = (
        '<h1>The PoGoDives strategy</h1>\n'
        + slot_html(slots, 'intro') + slot_html(slots, 'toggle')
        + changes_html(slots, grids, show_links)
        + rules_html(grids)
        + (section('Some reasoning behind our changes', 'decisions', slot_html(slots, 'decisions'))
           if slots['decisions'] else '')
        + gains_html(grids, slots)
        + limits_html(grids, sidecars, slots)
        + replay_html(grids, links, slots)
        + methods_html(grids, len(sidecars), slots))
    return f"""<!DOCTYPE html>
<html {data_theme_attr()}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{theme_head_script()}
<title>The PoGoDives strategy</title>
<style>{theme_css()}{PAGE_CSS}</style>
</head>
<body>
{theme_picker_html()}
<main>
{body}</main>
{support_footer_html('../../')}
</body>
</html>
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument('--out', type=Path,
                       help='directory to write index.html into')
    where.add_argument('--site', action='store_true',
                       help='write the site copy (userdata/website/articles/'
                            'pogodives-strat/: index.html + meta.toml); '
                            'implies --publish '
                            'and --verify-links')
    ap.add_argument('--grid-dir', type=Path, default=G.OUT_DIR)
    ap.add_argument('--sidecar-root', type=Path, default=SIDECAR_ROOT)
    ap.add_argument('--slots', type=Path, default=SLOTS_TOML)
    ap.add_argument('--verify-links', action='store_true',
                    help='build example links and verify them on PvPoke '
                         '(node + ../pvpoke)')
    ap.add_argument('--publish', action='store_true',
                    help='refuse empty owner slots; requires --verify-links')
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    if args.site:
        args.out, args.publish, args.verify_links = SITE_DIR, True, True
    try:
        page = render(args.grid_dir, args.sidecar_root, args.slots,
                      verify_links=args.verify_links, publish=args.publish)
    except StratPageError as e:
        sys.exit(f'render_strat_page: {e}')
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'index.html').write_text(page)
    if args.site:
        (args.out / 'meta.toml').write_text(META_TOML)
    empty = empty_slots(load_slots(args.slots))
    if empty:
        log.info('empty owner slots (%d): %s', len(empty), ', '.join(empty))
    log.info('wrote %s', args.out / 'index.html')


if __name__ == '__main__':
    main()
