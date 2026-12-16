#!/usr/bin/env python
"""Render the Cramorant PoGoDives-strategy article.

Output: userdata/website/articles/cramorant-pogodives-strategy/
(index.html + meta.toml). The Cramorant dive pages link here via the
standard related-article box (slug injected at render time -- see
docs/article_schema.md and the TODO note about a future
thresholds/cramorant.toml [Cramorant.article] entry).

AUTHORSHIP: AI + human (Michael's decision 2026-08-26) -- prose
drafted by Claude under Michael's direction and editorial guidance;
meta.toml carries authorship = "both" and the page banners the
provenance. Michael reviews/edits before any publish (publishing
always needs his explicit go). Writing guidelines: ASCII glyphs only
(no em/en dashes, arrows, curly quotes) per Michael's standing rule.

Page chrome (theme CSS, theme picker, footers) is lifted at render
time from a rendered ML-guide article so the styling never drifts
from the site's; Plotly is lifted from the standalone Cramorant dive
page. Both are hard requirements -- the script fails loudly if
either source is missing.

Data: every number is recomputed from the rendered dive pages'
embedded score tensors at render time, so the article can never
disagree with the dives it links.
"""
import glob
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WEBSITE = REPO_ROOT / 'userdata' / 'website'
OUT_DIR = WEBSITE / 'articles' / 'cramorant-pogodives-strategy'

sys.path.insert(0, str(REPO_ROOT / 'src'))
sys.path.insert(0, str(REPO_ROOT / 'scripts'))
from gopvpsim.attribution import (  # noqa: E402
    PVPOKE_ATTRIBUTION_SHORT,
    support_footer_html,
)
from gopvpsim.data import load_gamemaster  # noqa: E402
from gopvpsim.pokemon import Pokemon  # noqa: E402
from deep_dive_lib import score_pack  # noqa: E402
from deep_dive_lib.sweep import compute_iv_metadata  # noqa: E402
from deep_dive_lib.opponents import parse_opponent_spec, resolve_opp_ivs  # noqa: E402
from gopvpsim.battle import pogodives_dp, simulate  # noqa: E402
from cramorant_certify import (  # noqa: E402
    ARTIFACT_DIR,
    BAR,
    RECORD_VERSION,
    SLICES,
    ArtifactError,
    config_policies,
    load_artifact,
    load_page,
    page_key,
    simulate_command,
)
from cramorant_policy_lab import make_bp  # noqa: E402
from pvpoke_sandbox import (  # noqa: E402
    PokeSpec,
    _CHARGED_RE,
    plain_battle_url,
    sandbox_url,
    timeline_to_actions,
    verify_url,
)

SCEN_LABELS = ['0-0', '0-1', '0-2', '1-0', '1-1', '1-2', '2-0', '2-1', '2-2']


def _unpack(sc, key):
    """The flat grid of ``sc[key]`` (a page's SCORES_GZ) through the shared
    page decoder (a two-tier page may ship PvPoke-tier grids sparse)."""
    return tuple(score_pack.unpack_key(sc, key).tolist())


# The article is written around one build, in both leagues: Peck / Dive +
# Fly (Michael, 2026-12-06). The cheat sheet's "prey move" / "banked Fly"
# language assumes it. Since the December 2026 move update the Great League
# dive's main page is Peck / Dive + Surf and PvPoke's default there is Peck
# / Surf + Fly, so the page is found by its moveset, never by file name.
ARTICLE_MOVESET = ('PECK', ('DIVE', 'FLY'))
ARTICLE_MOVESET_LABEL = 'Peck / Dive + Fly'
CERT_RECORD = REPO_ROOT / 'userdata' / 'certify' / 'cramorant_record.json'
# The certifier's stride-1 US artifacts (U1 alone vs the strat): the
# baseline of the plan's own value, plan_{gl,ul}_{net,pts} (owner slots).
US_ARTIFACT_DIR = ARTIFACT_DIR
# The artifact slice holding the cells of the page's '0_pvpoke:pogodives'
# grid (opponent IVs pvpoke, bait, cap 50): the hero's cell set.
US_SLICE = SLICES.index(('pvpoke', 'bait', '', '50', ''))


def _dive_pages(league):
    return sorted((WEBSITE / f'cramorant-{league}-league').glob('index*.html'))


def _page_tensors(league):
    """(DATA, SCORES_GZ, file name) of the league's ARTICLE_MOVESET page."""
    fast, charged = ARTICLE_MOVESET
    for path in _dive_pages(league):
        html = path.read_text()
        m = re.search(r'<script>var DATA = (\{.*?\});\nvar SCORES_GZ = (\{.*?\});\n',
                      html, re.S)
        if not m:
            continue
        data = json.loads(m.group(1))
        ms = data['movesets'][0]
        if ms['fast'] == fast and sorted(ms['charged']) == sorted(charged):
            return data, json.loads(m.group(2)), path.name
    raise SystemExit(f'no {ARTICLE_MOVESET_LABEL} page under '
                     f'cramorant-{league}-league/')


def _us_grid(league, page_file):
    """The flat US grid (the page's cell order) of the league's article
    page on the hero's cells (US_SLICE), from its stride-1 artifact. A
    missing, unfinished, mis-stamped or coarser-stride artifact is refused
    with the certifier's own message, never read."""
    path = WEBSITE / f'cramorant-{league}-league' / page_file
    data, tensors = load_page(path)
    try:
        meta, arrays = load_artifact(data, league, tensors, US_ARTIFACT_DIR)
    except ArtifactError as e:
        raise SystemExit(str(e))
    if meta['stride'] != 1:
        raise SystemExit(f'{page_key(path)}: artifact stride {meta["stride"]}; '
                         f'a publishable record needs stride 1: '
                         + simulate_command(league, 1, US_ARTIFACT_DIR))
    return tuple(arrays['US'][US_SLICE].reshape(-1).tolist())


def _names(items):
    """'a', 'a and b', 'a, b and c'."""
    items = list(items)
    if len(items) <= 1:
        return ''.join(items)
    return ', '.join(items[:-1]) + ' and ' + items[-1]


def _scenario_stats(a, b, n_opp):
    """Per-scenario (net flips, mean rating delta, winrate_a, winrate_b)
    of tensors b vs a."""
    out = []
    cells = 4096 * n_opp
    for si in range(9):
        gained = lost = 0
        dr = 0
        wa = wb = 0
        for iv in range(4096):
            base = iv * 9 * n_opp + si * n_opp
            for oi in range(n_opp):
                x, y = a[base + oi], b[base + oi]
                dr += y - x
                if x < 500 <= y:
                    gained += 1
                elif x >= 500 > y:
                    lost += 1
                wa += x >= 500
                wb += y >= 500
        out.append({'net': gained - lost, 'gained': gained, 'lost': lost,
                    'mr': dr / cells, 'wr_a': wa / cells, 'wr_b': wb / cells})
    return out


def _per_iv_deltas(pv, pg, n_opp):
    """[9][4096] per-IV opponent-averaged deltas + [4096] scenario avg."""
    per_scen = []
    avg = [0.0] * 4096
    for si in range(9):
        row = []
        for iv in range(4096):
            base = iv * 9 * n_opp + si * n_opp
            s = 0
            for oi in range(n_opp):
                s += pg[base + oi] - pv[base + oi]
            d = s / n_opp
            row.append(round(d, 1))
            avg[iv] += d / 9
        per_scen.append(row)
    return per_scen, [round(x, 2) for x in avg]


def _cmp_boundaries(data, league):
    """Opponents whose (default-IV) attack stat falls inside Cramorant's
    IV attack range -- each is a CMP boundary the sheet's rules key on."""
    gm_by_id = {p['speciesId']: p['speciesName']
                for p in load_gamemaster()['pokemon']}
    names = set(gm_by_id.values())
    ivmeta = compute_iv_metadata('Cramorant', league)
    atk = [x['atk'] for x in ivmeta]
    lo, hi = min(atk), max(atk)
    bounds = []
    for oi, link in enumerate(data['oppLinks']):
        name = data['opponents'][oi]
        clean, _variant, shadow = parse_opponent_spec(name)
        if link is None:
            # No battle link (the dive leaves it None for an opponent PvPoke
            # cannot be linked to, e.g. a one-charged-move moveset: Pyukumuku
            # entered the GL pool 2026-12-10 and crashed this). Its Attack is
            # still a CMP boundary: the same default IVs the dive simulated.
            a, d_, s = resolve_opp_ivs(clean, league, shadow, 'pvpoke')
        else:
            if clean not in names:
                sid = link['id']
                if sid.endswith('_shadow'):
                    sid, shadow = sid[:-7], True
                clean = gm_by_id[sid]
            a, d_, s = link['byMode']['pvpoke']['ivs']
        op = Pokemon.at_best_level(clean, a, d_, s, league=league,
                                   shadow=shadow)
        if lo - 0.3 <= op.atk <= hi + 0.3:
            bounds.append({'name': name, 'atk': round(op.atk, 2)})
    bounds.sort(key=lambda b: b['atk'])
    return atk, bounds


def _lift_chrome():
    """Theme CSS + picker from a rendered ML-guide article."""
    guides = sorted(glob.glob(str(WEBSITE / 'articles' / '*-ml-iv-guide'
                                  / 'index.html')))
    if not guides:
        raise SystemExit('no rendered ML-guide article to lift chrome from')
    src = Path(guides[0]).read_text()
    style = re.search(r'(<style>.*?</style>)', src, re.S).group(1)
    picker = re.search(r'(<div class="theme-picker">.*?</script>)', src,
                       re.S).group(1)
    return style, picker


def _lift_plotly():
    """The inlined Plotly blob from the standalone Cramorant GL dive."""
    dive = (WEBSITE / 'cramorant-great-league' / 'index.html').read_text()
    m = re.search(r'(<script>/\*\*?\n?\* plotly\.js.*?</script>)', dive, re.S)
    if not m:
        # Fallback: the first multi-MB script tag is the bundle.
        for sm in re.finditer(r'<script>(.*?)</script>', dive, re.S):
            if len(sm.group(1)) > 3_000_000:
                return f'<script>{sm.group(1)}</script>'
        raise SystemExit('could not lift Plotly from the dive page')
    return m.group(1)


# "See it for yourself" showcases: (league, opponent as named on the dive
# page, start scenario, optional human-authored blurb). Everything else --
# spreads, movesets, scores, both pvpoke.com links and the charged-move
# sequences -- is COMPUTED at render time from the dive page's own
# opponent definition and score tensor, then gated:
#   * premise: the tensor cell must be a PvPoke loss (< 500) and a
#     PoGoDives win (> 500), or the render fails naming the cell (pick
#     another; the 2026-08-27 Jellicent 2-1 showcase died this way when
#     the Twilight Trails rebalance made PvPoke's own plan win it);
#   * consistency: a direct re-sim of the cell must reproduce the tensor
#     integer-exactly, so the article can never disagree with the dive;
#   * replay: both links are decoded from the URL string and run through
#     PvPoke's real Battle.js the way pvpoke.com runs them
#     (pvpoke_sandbox.verify_url); score and ending HP must match our
#     engine, or the render fails. This is
#     what the hardcoded 2026-08-27 links lacked -- PvPoke's turn-clock
#     change (its 442a4afe8, on pvpoke.com's master from 2026-09-08) broke their
#     replays until this was caught on 2026-09-12.
# The blurb is the only prose here and it is optional: leave it '' unless
# a human has read the CURRENT fight and vouches for every number in it.
# Talonflame's paragraph was re-checked line by line against the
# 2026-09-12 timelines (Dive shielded twice, Fly 67 eaten vs shielded,
# Brave Bird 109 vs shielded, closing Dive 139) and kept, minus one
# clause: "a loaded Gulp Missile it never gets to fire" was false --
# the missile fires on the fatal Brave Bird in both engines (Talonflame
# ends at 68 HP, not 94), so the sequence table right below would have
# contradicted it.
SHOWCASES = [
    # All four PROPOSED 2026-09-12, awaiting Michael's editorial pick. They
    # are the loss-to-win cells at PvPoke's default spread that survive the
    # page-faithful replay gate (pvpoke.com runs a sandbox link twice and
    # its un-reset `hasActed` flag drops odd-parity actions in the second
    # run -- see pvpoke_sandbox SANDBOX SEMANTICS); the 2026-08-27 set's
    # Azumarill 0-0 and Blastoise 2-2 replay as 547 and 515 on the live
    # site and are out until PvPoke fixes that. Candidate scan:
    # userdata/analysis/2026-09-12_cramorant_showcase_audit/
    # scan_candidates_faithful.py.
    ('great', 'Toxapex', '0-0', ''),
    ('great', 'Feraligatr', '1-1', ''),
    ('ultra', 'Feraligatr (Shadow)', '2-2', ''),
    ('ultra', 'Talonflame', '1-2',
     "The biggest swing in the set, and the difference is a single shield "
     "decision. Both plans open the same way - Dive, Talonflame shields, "
     "Dive again, Talonflame shields again. Then PvPoke shields Talonflame's "
     "Fly, and Brave Bird kills it for 109. PoGoDives "
     "<em>declines</em> that shield, eats 67, and the missile fires "
     "immediately - so the shield is still there for Brave Bird, and the "
     "follow-up Dive lands for 139 into the defense drop."),
]

_FORM_RE = re.compile(r'\s*\((Gulping|Gorging)\)')


def _charged_sequence(timeline):
    """The charged-move events of a timeline, in order, without turn
    numbers (our clock and PvPoke's differ by one turn per charged move
    already thrown, so quoting turns would mislead a reader replaying the
    link). E.g. 'Cramorant Dive (shielded)', 'Azumarill Ice Beam 46',
    'Gulp Missile 29'."""
    out = []
    for line in timeline:
        m = _CHARGED_RE.match(line)
        if not m:
            continue
        _turn, actor, move, dmg = m.groups()
        actor = _FORM_RE.sub('', actor)
        if move.startswith('Gulp Missile'):
            out.append(f'Gulp Missile {dmg}')
        elif dmg == 'SHIELDED':
            out.append(f'{actor} {move} (shielded)')
        else:
            out.append(f'{actor} {move} {dmg}')
    return out


def _ends(r, names):
    a, b = r.hp_remaining
    sa, sb = r.shields_remaining
    def side(name, hp, sh):
        s = f'{name} {hp} HP' if hp > 0 else f'{name} faints'
        return s + (f', {sh} shield{"s" if sh != 1 else ""} left' if sh else '')
    return f'{side(names[0], a, sa)}; {side(names[1], b, sb)}'


def _strat_config(data):
    """What a page's ``:pogodives`` tensors hold, in the certifier's
    config names: 'SS' (the strat on both seats) on a page whose
    DATA.stratSeats is 'both', else 'SP' (focal-only strat against a
    pvpoke_dp opponent: every page baked before the both-seat strat)."""
    return 'SS' if data.get('stratSeats') == 'both' else 'SP'


def _sim(cram, opp, shields, config):
    """One showcase battle under the certifier's ``config``: 'PP' and 'SS'
    are the bake's tiers (``sweep.tier_policies``, the same wiring as the
    dive sweep); 'SP' re-sims a focal-only page (``_strat_config``)."""
    cram.reset_for_battle(shields[0], opp)
    opp.reset_for_battle(shields[1], cram)
    pol = config_policies(config, 'bait')
    return simulate(cram, opp, charged_policy_0=pol[0],
                    charged_policy_1=pol[1], log=True)


def _showcase(n, league, opp_name, scen, blurb, data, pv, pg):
    n_opp = len(data['opponents'])
    cp = data['cpCap']
    oi = data['opponents'].index(opp_name)
    si = SCEN_LABELS.index(scen)
    ref = data['pvpokeRefIvIdx']
    cell = ref * 9 * n_opp + si * n_opp + oi
    cell_pv, cell_pg = pv[cell], pg[cell]
    tag = f'showcase {n} ({league} vs {opp_name} {scen})'
    if not cell_pv < 500 < cell_pg:
        raise SystemExit(
            f'{tag}: premise gone -- dive tensor says PvPoke {cell_pv}, '
            f'PoGoDives {cell_pg}; pick another cell')
    ms = data['movesets'][0]
    cram_ivs = (data['ivA'][ref], data['ivD'][ref], data['ivS'][ref])
    cram_lv = data['ivLv'][ref]
    link = data['oppLinks'][oi]
    opp_moves = link['moves'].split('-')
    opp_mode = link['byMode']['pvpoke']
    opp_ivs = tuple(opp_mode['ivs'])
    clean, _variant, shadow = parse_opponent_spec(opp_name)
    shields = tuple(int(x) for x in scen.split('-'))

    cram = make_bp('Cramorant', league, False, ms['fast'], ms['charged'],
                   ivs=cram_ivs)
    opp = make_bp(clean, league, shadow, opp_moves[0], opp_moves[1:],
                  ivs=opp_ivs)
    lv = (Pokemon.at_best_level('Cramorant', *cram_ivs, league=league).level,
          Pokemon.at_best_level(clean, *opp_ivs, league=league,
                                shadow=shadow).level)
    if lv != (cram_lv, opp_mode['lvl']):
        raise SystemExit(f'{tag}: level mismatch {lv} vs page '
                         f'{(cram_lv, opp_mode["lvl"])}')
    r_pv = _sim(cram, opp, shields, 'PP')
    r_pg = _sim(cram, opp, shields, _strat_config(data))
    got = (r_pv.pvpoke_score(0), r_pg.pvpoke_score(0))
    if got != (cell_pv, cell_pg):
        raise SystemExit(f'{tag}: re-sim {got} disagrees with the dive '
                         f'tensor {(cell_pv, cell_pg)}')

    spec0 = PokeSpec('cramorant', ms['fast'], list(ms['charged']),
                     ivs=cram_ivs, level=cram_lv)
    spec1 = PokeSpec(link['id'], opp_moves[0], opp_moves[1:],
                     ivs=opp_ivs, level=opp_mode['lvl'])
    plain = plain_battle_url(cp, spec0, spec1, shields)
    acts, _auto = timeline_to_actions(r_pg, cram, opp)
    sandbox = sandbox_url(cp, spec0, spec1, shields, acts)
    for url, r, what in ((plain, r_pv, "PvPoke's plan"),
                         (sandbox, r_pg, 'our line')):
        # verify_url emulates the PAGE (two runs for a sandbox link, see
        # pvpoke_sandbox SANDBOX SEMANTICS), so this is what a visitor
        # sees. Score and ending HP must match exactly. Remaining shields
        # are deliberately NOT gated: the page gives both sides 2 shields
        # when a sandbox link loads (Interface.js toggleSandboxMode), so
        # its end-shield count never means anything for a 0-1/1-2 start.
        rep = verify_url(url)
        ours = (r.pvpoke_score(0), r.hp_remaining)
        theirs = (round(rep['score'][0]), rep['hp'])
        if ours != theirs:
            raise SystemExit(f'{tag}: {what} link replays {theirs} on '
                             f'pvpoke.com but our engine says {ours}: {url}')
        # ...and the page's FIRST run must agree too, so the link stays
        # right the day PvPoke fixes the hasActed leak and the page starts
        # showing run 1 (a link that only works because of the bug is not
        # a link we publish).
        if rep['firstRun']['hp'] != r.hp_remaining:
            raise SystemExit(f'{tag}: {what} link replays our fight only '
                             f'on pvpoke.com\'s second run (first run ends '
                             f'{rep["firstRun"]["hp"]}, ours '
                             f'{r.hp_remaining}); pick a cell whose two '
                             f'runs agree: {url}')

    names = ('Cramorant', opp_name)
    league_name = {'great': 'Great League', 'ultra': 'Ultra League'}[league]
    disp = data['opponentsDisplay'][oi] if 'opponentsDisplay' in data else opp_name
    seq = lambda r: ' &middot; '.join(_charged_sequence(r.timeline))  # noqa: E731
    blurb_html = f'<p>{blurb}</p>\n' if blurb else ''
    return f"""
<h3>{n}. {league_name} vs {disp}, {scen} ({cell_pv} -> {cell_pg})</h3>
{blurb_html}<table class="ledger showcase">
<tr><th></th><th>Charged moves, in order</th><th>How it ends</th></tr>
<tr><td>PvPoke's plan</td><td>{seq(r_pv)}</td><td>{_ends(r_pv, names)}</td></tr>
<tr><td>PoGoDives line</td><td>{seq(r_pg)}</td><td>{_ends(r_pg, names)}</td></tr>
</table>
<p><a href="{plain}">PvPoke's plan (loses, {cell_pv})</a>
&middot; <a href="{sandbox}">our line (wins, {cell_pg})</a></p>
"""


def _showcases_html(pages):
    """pages: {league: (data, pv_tensor, pg_tensor)}."""
    return ''.join(
        _showcase(n, league, opp, scen, blurb, *pages[league])
        for n, (league, opp, scen, blurb) in enumerate(SHOWCASES, 1))


def _lead_guard_effect(opp_policy=None):
    """How much the far-ahead tank guard (_POGODIVES_TANK_LEAD) decides
    today: the policy-lab corpus (PvPoke-default IVs, Peck / Dive + Fly,
    both leagues, nine starts, both bait modes) run with the guard as
    shipped and with it switched off. Measured at render time so the
    article's sentence cannot outlive a pool or engine change.
    ``opp_policy``: the opponent's charged policy, as on the pages the
    article reads (pogodives_dp on both-seat pages; None = the lab's
    pvpoke_dp default, focal-only pages)."""
    import cramorant_policy_lab as lab
    import gopvpsim.battle as B
    assert ARTICLE_MOVESET == ('PECK', ('DIVE', 'FLY')), \
        'the lab corpus default moveset no longer matches the article'
    names = [n for n in dir(B)
             if n.startswith('_POGODIVES_') or n.startswith('_CRAM_')]
    snap = {n: getattr(B, n) for n in names}

    def restore():                    # run_variant leaves globals set
        for n, v in snap.items():
            setattr(B, n, v)

    def run():
        out = {}
        for lg in ('great', 'ultra'):
            pool, _ = lab.load_pool(lg)
            for c in lab.run_variant('x', dict(lab.PVPOKE_DEFAULTS), lg,
                                     pool, pogodives_focal=True,
                                     opp_policy=opp_policy):
                out[(lg, c['opp'], c['s1'], c['s2'], c['bait'])] = (
                    c['score'], c['winner'])
        return out

    try:
        base = run()
        restore()
        B._POGODIVES_TANK_LEAD = 10.0     # an HP lead cannot exceed 1.0
        off = run()
    finally:
        restore()
    return {'cells': len(base),
            'moved': sum(1 for k in base if base[k] != off[k]),
            'flips': sum((off[k][1] == 0) - (base[k][1] == 0) for k in base)}


# PLAN2 C4. Owner slots: article sentences that are true only of the data
# they were written for (focal-only pages, the version-1 bar "PoGoDives
# >= PvPoke in every cell"). When the data makes one false, build() prints
# the slot's text in its place (str.format over build()'s ``fields``: the
# hero numbers, ivsec, the record summary, gain11_gl / gain11_ul,
# n_pages_gl / n_pages_ul, ul_full_total; on both-seat pages also
# plan_gl_net / plan_ul_net / plan_gl_pts / plan_ul_pts, the plan's own
# value: net wins of SS over US (the certified bar) on the hero's cells,
# from the stride-1 US artifacts; or the fields a slot's comment
# names) and refuses to render while that slot is None, naming
# it: the blocked-claims list. `--check-claims` prints the list without
# rendering; it being empty is a pre-bake gate (CRITIQUE2 F6), so the
# chain never reaches a render that refuses. The text is the owner's: every slot below
# was approved by Michael on 2026-12-16 (drafted for his review); set a
# slot to None to block its claim again.
OWNER_SLOTS = {
    # Hero box; replaces everything after "<b>What you get.</b>".
    # Blocked on both-seat pages: "certified never worse than PvPoke's plan"
    # was the version-1 bar, and the matchup counts now include the
    # opponent's own strat.
    'hero': (
        "A plan for when to Dive-rush and when to tank with a fish, one rule per shield scenario. Followed as written, it wins <b>{plan_gl_net:+,}</b> extra (IV &times; opponent &times; shield scenario) matchups in Great League and <b>{plan_ul_net:+,}</b> in Ultra League over a Cramorant that does not follow it, with both battlers otherwise playing the same PoGoDives strategy. It is certified never worse than that in any of the nine shield scenarios, in either league, on every moveset page the dives carry ({n_pages_gl} in Great League, {n_pages_ul} in Ultra), on both net wins and average battle rating. Against PvPoke's default battle plan on both sides the pages show <b>{pv_gl_net:+,} / {pv_ul_net:+,}</b>; that figure also includes opponents playing better, so it is not the plan's value alone."),
    # Methods: replaces "The tuning bar, set by the developer, was strict:
    # ... below the bar). The loop that got there:". Blocked under a
    # version-2 record (the bar is SS vs US).
    'methods_bar': (
        "The plan was tuned against a strict bar: at-or-above PvPoke's plan in every single shield scenario. That is the bar the loop below worked to. Since then every Pokemon on the site plays one more rule (throw a charged move rather than faint holding the energy for it), opponents included, so the certification now asks a sharper question: <b>with that rule on both sides, does following this plan ever leave Cramorant worse off than not following it?</b> It is checked on both net wins and average battle rating, in each league, each opponent IV mode, each bait mode, each level cap (50 and 51), each shield scenario, and each moveset page the dives carry ({n_cells:,} cells in the current certification, {bar_failures} of them below the bar). The Cramorant mirror is left out: there the plan is switched off and both birds play the common rules. The loop that got there:"),
    # Ledger note on never-bait; replaces the note's last two sentences
    # ("At 2-0 and 2-1 the plan ... judged against."). Blocked on
    # both-seat pages when the note is shown.
    'nb_note_tail': (
        "At 2-0 and 2-1 Cramorant plays PvPoke's plan plus the one common rule, so a difference in those rows is close to PvPoke's plan against never-bait. The certification is not a comparison with never-bait: it checks that following this plan is never worse than not following it."),
    # "How good is it in Ultra League?" first paragraph. Blocked under a
    # version-2 record (the net-wins total is SS vs PP, not the bar).
    'ul_bar': (
        "The certification treats both leagues identically, and Ultra League passes it in every shield scenario. The table below is a different comparison, the one the dive pages show: both battlers on the PoGoDives strategy against both on PvPoke's plan, {ul_full_total:+,} net wins overall. Rows can be negative there without the plan being at fault, because the opponent's play improves too."),
    # UL flag "the 2-0 and 2-1 rows are zero by design ... future tuning
    # round" (the whole flag; fields net_10, mr_10 = the top-100 1-0 row).
    # Blocked when the UL 2-0 / 2-1 cells are not all identical.
    'ul_deference_flag': (
        "the plan defers to PvPoke's at 2-0 and 2-1, so what those rows show is the common rule on both sides and not this plan, and on the top-100 builds the 1-0 row comes to {net_10:+,} net wins ({mr_10:+.2f} rating). Those three starts are where a finer rule would have to earn its place in a future tuning round"),
    # "The flat 2-0 and 2-1 panels are the deference rule doing its job."
    # Blocked when the GL 2-0 / 2-1 cells are not all identical.
    'flat_panels': (
        "The 2-0 and 2-1 panels are the quiet ones: the plan defers to PvPoke's there, and what movement they show comes from the common rule, played by both sides."),
    # "Which IVs to build": replaces "<b>The short answer: max stat
    # product.</b>" and the mirror verdict's "Build rank 1" advice when
    # rank 1 is not the best-scoring spread (O6: the section stays, its
    # verdict computed; the advice is the owner's).
    'iv_short_answer': (
        '<b>The short answer: high stat product, though rank 1 itself is no longer the top scorer.</b>'),
    'iv_build_advice': (
        'Rank 1 (<b>{r1}</b>) is still a sound default; <b>{best}</b> averages slightly higher on this field.'),
    # "Which IVs to build", mirror paragraph: replaces "rank-1 sits just
    # below it. The best spread above it, ... clears it for about ...
    # points of overall average (...%) and" (the mirror verdict follows;
    # extra fields r1_minus_mb, mb_minus_r1, pct_cost). Blocked when rank 1's attack
    # is not below the mirror's or the mirror build out-scores rank 1
    # (the old rank-1 SystemExit kept both true).
    'iv_mirror_cost': (
        'the best spread at or above it is <b>{mb}</b> (stat-product rank {mb_rank}, attack {mb_atk:.2f}). It scores {mb_minus_r1:+.1f} points against rank 1 on overall average, and it'),
    # "How this relates to PvPoke's plan": replaces "Where our conditions
    # say "don't", the plan <em>is</em> PvPoke's, unchanged - and in the
    # two scenarios ... simply defers to PvPoke entirely." Blocked on
    # both-seat pages (the opponent plays the strat too) and when the
    # GL or UL 2-0 / 2-1 cells are not all identical.
    'pvpoke_defers': (
        'Where our conditions say "don\'t", Cramorant plays PvPoke\'s plan - and in the two scenarios where we couldn\'t beat it cleanly for every spread (2-0 and 2-1), it defers to PvPoke\'s plan entirely. The one thing layered on top, for every Pokemon on the site and not just this bird, is a single rule: if the opponent can knock you out with a charged move and you have no shields, throw what you have rather than faint holding it. So even the "deferred" rows can differ a little from a pure PvPoke battle, on either side of the field.'),
}


def _cert_summary(cert, config):
    """What Methods may state from the certification record, for pages
    whose strat tensors are ``config`` ('SS' / 'SP', _strat_config).

    A version-1 record (written before the bar moved; no record_version)
    certified PvPoke vs the focal-only strat: it goes with SP pages only.
    A version-2 record certifies SS vs US (cramorant_certify.BAR) at some
    stride: it goes with SS pages only, and only at stride 1 (the article
    says full resolution). Any other pairing is refused rather than
    printing one bar's numbers under the other bar's sentence."""
    if cert['bar_failures'] or cert['exemption_violations']:
        raise SystemExit('the certification record has bar failures; the '
                         'article states there are none')
    legacy = 'record_version' not in cert and 'bar' not in cert
    if legacy:
        if config != 'SP':
            raise SystemExit('the certification record predates the bar '
                             f'{BAR!r} but the pages carry the strat on both '
                             'seats: re-certify (cramorant_certify.py --out)')
        return {'version': 1, 'n_cells': len(cert['cells']),
                'bar_failures': cert['bar_failures'], 'bar': None}
    if cert.get('record_version') != RECORD_VERSION or cert.get('bar') != BAR:
        raise SystemExit(f'certification record is bar {cert.get("bar")!r} '
                         f'(version {cert.get("record_version")}); this '
                         f'article reads bar {BAR!r} (version '
                         f'{RECORD_VERSION}) or a pre-bar record')
    if config != 'SS':
        raise SystemExit(f'the certification record is bar {BAR!r} (SS vs '
                         'US) but the pages carry a focal-only strat tier '
                         '(DATA.stratSeats != "both"): the record does not '
                         'describe these pages')
    if cert.get('stride') != 1:
        raise SystemExit(f'certification record stride is '
                         f'{cert.get("stride")}; the article needs a '
                         'stride-1 record')
    return {'version': RECORD_VERSION, 'n_cells': len(cert['cells']),
            'bar_failures': cert['bar_failures'], 'bar': cert['bar']}


def _iv_verdict(overall, sp_ranks):
    """The "Which IVs to build" verdict, computed (O6): the stat-product
    rank-1 spread, the best-scoring spread (rank 1 on a tie), and whether
    they are the same spread."""
    rank1 = sp_ranks.index(1)
    best = max(range(len(overall)), key=lambda i: (overall[i], i == rank1))
    return {'rank1': rank1, 'best': best, 'rank1_is_best': best == rank1}


def _rows_identical(pv, pg, n_opp, scenarios):
    """True when every (IV, opponent) cell of ``scenarios`` (labels) is
    equal in the two tensors."""
    for lab in scenarios:
        si = SCEN_LABELS.index(lab)
        for iv in range(4096):
            b = iv * 9 * n_opp + si * n_opp
            if pv[b:b + n_opp] != pg[b:b + n_opp]:
                return False
    return True


def _blocked_claims(conditions):
    """Owner slots a render needs but that are still None, in
    OWNER_SLOTS order. ``conditions``: slot -> the data makes the
    original sentence false."""
    return [k for k in OWNER_SLOTS if conditions.get(k) and OWNER_SLOTS[k] is None]


def _claim(slot, conditions, fields, original):
    """The original sentence, or the owner's slot text when the data
    makes the original false (build() has refused a None slot by then)."""
    if conditions.get(slot):
        return OWNER_SLOTS[slot].format(**fields)
    return original


def build(out_dir=OUT_DIR, check_claims=False):
    """Render the article into ``out_dir`` (default: the live site path).

    ``check_claims``: stop before the showcases, the lead-guard sims and
    the render, and return the blocked-claims list (OWNER_SLOTS the data
    needs that are still None); [] means a render will not refuse on them.

    ``--out`` exists so the post-bake re-render can be REHEARSED into a
    scratch directory. The Cramorant post-bake runbook calls for exactly
    that, and until 2026-09-20 this script had no argparse at all: the only
    way to run it was straight onto
    userdata/website/articles/cramorant-pogodives-strategy/, i.e. the live
    page, which is not a thing to find out mid-bake.
    """
    out_dir = Path(out_dir)
    data_gl, sc_gl, gl_file = _page_tensors('great')
    data_ul, sc_ul, ul_file = _page_tensors('ultra')
    gl_href = '../../cramorant-great-league/' + ('' if gl_file == 'index.html' else gl_file)
    ul_href = '../../cramorant-ultra-league/' + ('' if ul_file == 'index.html' else ul_file)
    n_pages_gl, n_pages_ul = len(_dive_pages('great')), len(_dive_pages('ultra'))
    if not CERT_RECORD.exists():
        raise SystemExit(f'no certification record at {CERT_RECORD}; run '
                         'cramorant_certify.py --out first (runbook: '
                         'docs/cramorant_policy_plan.md)')
    cert = json.loads(CERT_RECORD.read_text())
    config = _strat_config(data_gl)
    if _strat_config(data_ul) != config:
        raise SystemExit('the Great and Ultra League pages carry different '
                         'strat tiers (DATA.stratSeats); re-render both')
    cert_sum = _cert_summary(cert, config)
    n_gl = len(data_gl['opponents'])
    n_ul = len(data_ul['opponents'])
    pv_gl, pg_gl, nb_gl = (_unpack(sc_gl, '0_pvpoke'),
                           _unpack(sc_gl, '0_pvpoke:pogodives'),
                           _unpack(sc_gl, '0_pvpoke:nobait'))
    pv_ul, pg_ul, nb_ul = (_unpack(sc_ul, '0_pvpoke'),
                           _unpack(sc_ul, '0_pvpoke:pogodives'),
                           _unpack(sc_ul, '0_pvpoke:nobait'))

    vs_pv_gl = _scenario_stats(pv_gl, pg_gl, n_gl)
    vs_pv_ul = _scenario_stats(pv_ul, pg_ul, n_ul)
    vs_nb_gl = _scenario_stats(nb_gl, pg_gl, n_gl)
    vs_nb_ul = _scenario_stats(nb_ul, pg_ul, n_ul)
    scen_deltas, avg_deltas = _per_iv_deltas(pv_gl, pg_gl, n_gl)
    cram_atk, cmp_bounds = _cmp_boundaries(data_gl, 'great')

    # IV-build analysis (GL): scenario-averaged absolute score per IV
    # under the strat; rank-1 SP vs the best mirror-CMP build.
    ivmeta_gl = compute_iv_metadata('Cramorant', 'great')
    sp_gl = data_gl['spRanks']
    mi = data_gl['opponents'].index('Cramorant')
    overall = [0.0] * 4096
    for iv in range(4096):
        s = 0
        for si in range(9):
            b = iv * 9 * n_gl + si * n_gl
            for oi in range(n_gl):
                s += pg_gl[b + oi]
        overall[iv] = s / (9 * n_gl)
    import statistics as _st
    iv_corr_sp = _st.correlation(overall, [-r for r in sp_gl])
    iv_corr_atk = _st.correlation(overall, [x['atk'] for x in ivmeta_gl])
    rank1 = sp_gl.index(1)
    mirror_atk = next(b['atk'] for b in cmp_bounds
                      if b['name'] == 'Cramorant')
    mirror_build = max((i for i in range(4096)
                        if ivmeta_gl[i]['atk'] >= mirror_atk),
                       key=lambda i: overall[i])
    def _wins(i):
        return sum(1 for si in range(9)
                   if pg_gl[i * 9 * n_gl + si * n_gl + mi] >= 500)
    def _spread(i):
        mv = ivmeta_gl[i]
        return f"{mv['atk_iv']}/{mv['def_iv']}/{mv['sta_iv']}"
    verdict = _iv_verdict(overall, sp_gl)
    best = verdict['best']
    ivsec = {
        'corr_sp': iv_corr_sp, 'corr_atk': iv_corr_atk,
        'r1': _spread(rank1), 'r1_score': overall[rank1],
        'r1_wins': _wins(rank1), 'r1_atk': ivmeta_gl[rank1]['atk'],
        'mb': _spread(mirror_build), 'mb_rank': sp_gl[mirror_build],
        'mb_score': overall[mirror_build], 'mb_wins': _wins(mirror_build),
        'mb_atk': ivmeta_gl[mirror_build]['atk'],
        'mirror_atk': mirror_atk,
        'best': _spread(best), 'best_rank': sp_gl[best],
        'best_score': overall[best],
    }
    assert sp_gl[rank1] == 1

    # Rows where the plan is NOT ahead of never-bait (the bar is vs PvPoke).
    def _nb_behind(rows):
        return [f"{lab} ({r['net']:+,} net wins, {r['mr']:+.1f} rating)"
                for lab, r in zip(SCEN_LABELS, rows)
                if r['net'] < 0 or r['mr'] < 0]
    nb_parts = [f"{lg}: {_names(x)}" for lg, x in
                (('Great League', _nb_behind(vs_nb_gl)),
                 ('Ultra League', _nb_behind(vs_nb_ul))) if x]

    # PLAN2 C4: the data-bound sentences this data makes false
    # (OWNER_SLOTS), decided here, before the showcase replays and the
    # lead-guard sims, so --check-claims stays cheap.
    r1_minus_mb = ivsec['r1_score'] - ivsec['mb_score']
    pct_cost = r1_minus_mb / ivsec['r1_score'] * 100
    conditions = {
        'hero': config == 'SS',
        'methods_bar': cert_sum['version'] != 1,
        'nb_note_tail': config == 'SS' and bool(nb_parts),
        'ul_bar': cert_sum['version'] != 1,
        'ul_deference_flag': not _rows_identical(pv_ul, pg_ul, n_ul,
                                                 ('2-0', '2-1')),
        'flat_panels': not _rows_identical(pv_gl, pg_gl, n_gl,
                                           ('2-0', '2-1')),
        'iv_short_answer': not verdict['rank1_is_best'],
        'iv_build_advice': not verdict['rank1_is_best'],
        'iv_mirror_cost': ivsec['r1_atk'] >= mirror_atk or r1_minus_mb < 0,
    }
    conditions['pvpoke_defers'] = (config == 'SS'
                                   or conditions['flat_panels']
                                   or conditions['ul_deference_flag'])
    blocked = _blocked_claims(conditions)
    if check_claims:
        return blocked
    if blocked:
        raise SystemExit('blocked claims: the data makes these article '
                         'sentences false and their owner slots are empty '
                         '(OWNER_SLOTS in this script): ' + ', '.join(blocked))
    scen_deltas_ul, avg_deltas_ul = _per_iv_deltas(pv_ul, pg_ul, n_ul)
    cram_atk_ul, cmp_bounds_ul = _cmp_boundaries(data_ul, 'ultra')

    def total(rows):
        return sum(r['net'] for r in rows)

    def pts(rows, n_opp):
        return total(rows) / (4096 * n_opp * 9) * 100

    hero = {
        'pv_gl_net': total(vs_pv_gl), 'pv_ul_net': total(vs_pv_ul),
        'pv_gl_pts': pts(vs_pv_gl, n_gl), 'pv_ul_pts': pts(vs_pv_ul, n_ul),
        'nb_gl_net': total(vs_nb_gl), 'nb_ul_net': total(vs_nb_ul),
        'nb_gl_pts': pts(vs_nb_gl, n_gl), 'nb_ul_pts': pts(vs_nb_ul, n_ul),
    }
    # The plan's own value (SS over US, what the version-2 record
    # certifies) on the hero's cells, for the owner slots. Only on
    # both-seat pages (_cert_summary pairs a version-2 record with them).
    plan = {}
    if cert_sum['version'] == RECORD_VERSION:
        vs_us_gl = _scenario_stats(_us_grid('great', gl_file), pg_gl, n_gl)
        vs_us_ul = _scenario_stats(_us_grid('ultra', ul_file), pg_ul, n_ul)
        plan = {'plan_gl_net': total(vs_us_gl), 'plan_ul_net': total(vs_us_ul),
                'plan_gl_pts': pts(vs_us_gl, n_gl),
                'plan_ul_pts': pts(vs_us_ul, n_ul)}

    # Win-rate gain in points, per scenario, vs PvPoke's plan.
    def gain(rows, si):
        return (rows[si]['wr_b'] - rows[si]['wr_a']) * 100
    s11 = SCEN_LABELS.index('1-1')

    # Mirror build: which mirror scenarios it wins that rank 1 does not.
    def _mirror_won(i):
        return [SCEN_LABELS[si] for si in range(9)
                if pg_gl[i * 9 * n_gl + si * n_gl + mi] >= 500]
    mb_extra = [x for x in _mirror_won(mirror_build)
                if x not in _mirror_won(rank1)]
    if ivsec['mb_wins'] > ivsec['r1_wins']:
        mirror_verdict = (
            f"converts the Cramorant mirror from {ivsec['r1_wins']}/9 "
            f"scenarios won to <b>{ivsec['mb_wins']}/9</b> (it adds "
            f"{_names(mb_extra)}). Pushing attack higher buys nothing more "
            f"in the mirror while steadily bleeding bulk. "
            + _claim('iv_build_advice', conditions, ivsec,
                     "Build rank 1 by default; build the mirror tech if you "
                     "expect Cramorant mirrors."))
    else:
        mirror_verdict = (
            f"wins the same {ivsec['r1_wins']}/9 mirror scenarios rank 1 "
            f"already wins, so on today's data the extra attack buys "
            f"nothing in the mirror. "
            + _claim('iv_build_advice', conditions, ivsec,
                     "<b>Build rank 1.</b>"))

    # CMP steps: for each opponent whose attack falls inside Cramorant's IV
    # attack range, how far the pool-averaged delta of a scenario moves
    # between the spreads that lose CMP to it and the spreads that win it.
    def _cmp_steps(data, pv, pg, atk, bounds, si):
        n = len(data['opponents'])
        lo_a, hi_a = min(atk), max(atk)
        out = []
        for b in bounds:
            if not lo_a < b['atk'] <= hi_a or b['name'] not in data['opponents']:
                continue
            oi = data['opponents'].index(b['name'])
            above, below = [], []
            for iv in range(4096):
                c = iv * 9 * n + si * n + oi
                (above if atk[iv] >= b['atk'] else below).append(pg[c] - pv[c])
            if above and below:
                out.append(((sum(above) / len(above)
                             - sum(below) / len(below)) / n, b))
        return sorted(out, key=lambda x: -abs(x[0]))
    disp_gl = dict(zip(data_gl['opponents'],
                       data_gl.get('opponentsDisplay', data_gl['opponents'])))
    steps00 = [x for x in _cmp_steps(data_gl, pv_gl, pg_gl, cram_atk,
                                     cmp_bounds, 0) if abs(x[0]) >= 0.05]
    n_inside = sum(1 for b in cmp_bounds
                   if min(cram_atk) < b['atk'] <= max(cram_atk))
    def _step(x):
        return (f"{disp_gl[x[1]['name']]} ({x[1]['atk']:.1f}, "
                f"{x[0]:+.1f})")
    steps_txt = _names(_step(x) for x in steps00[:4])
    ups = [x for x in steps00 if x[0] > 0]
    downs = [x for x in steps00 if x[0] < 0]
    either_way = ''
    if ups and downs:
        either_way = (
            f" A step can go either way: winning CMP against "
            f"{disp_gl[ups[0][1]['name']]} makes the dive-rush profitable "
            f"there (step up); winning it against "
            f"{disp_gl[downs[0][1]['name']]} turns the rule on in a fight "
            f"where the rush doesn't pay (step down). This is also why "
            f"shadow variants behave differently from their normal forms "
            f"- the shadow attack bonus moves the boundary.")

    nb_note = ''
    if nb_parts:
        nb_note = (
            '<p class="note">The plan is not ahead of never-bait in every '
            'row. ' + '; '.join(nb_parts) + '. '
            + _claim('nb_note_tail', conditions, {},
                     'At 2-0 and 2-1 the plan '
                     '<em>is</em> PvPoke\'s plan, so a difference in those '
                     'rows is PvPoke\'s plan against never-bait. The '
                     'certified no-negative-cells guarantee is versus '
                     'PvPoke\'s plan, which is the baseline both this plan '
                     'and never-bait should be judged against.')
            + '</p>')

    showcases_html = _showcases_html(
        {'great': (data_gl, pv_gl, pg_gl), 'ultra': (data_ul, pv_ul, pg_ul)})
    lead = _lead_guard_effect(pogodives_dp if config == 'SS' else None)
    print(f"far-ahead guard off: {lead['moved']} of {lead['cells']} corpus cells change, {lead['flips']:+d} wins")
    style, picker = _lift_chrome()
    plotly = _lift_plotly()

    # UL quality view: shipped vs a per-opponent selection ceiling, full
    # grid and top-100-SP restricted (what UL players actually build).
    sp_ul = data_ul['spRanks']
    def _ul_rows(sel_idx):
        rows = []
        for si in range(9):
            g = l = 0; dr = 0
            n_cells = 0
            for iv in sel_idx:
                base = iv * 9 * n_ul + si * n_ul
                for oi in range(n_ul):
                    x, y = pv_ul[base + oi], pg_ul[base + oi]
                    dr += y - x; n_cells += 1
                    if x < 500 <= y: g += 1
                    elif x >= 500 > y: l += 1
            rows.append({'net': g - l, 'mr': dr / n_cells})
        return rows
    all_idx = list(range(4096))
    top_idx = [i for i in all_idx if sp_ul[i] <= 100]
    ul_full = _ul_rows(all_idx)
    ul_top = _ul_rows(top_idx)
    ul_full_total = sum(r['net'] for r in ul_full)
    ul_flags = []
    for si, lab in enumerate(SCEN_LABELS):
        r = ul_top[si]
        if r['net'] < 0 or r['mr'] < 0:
            ul_flags.append(
                f"the {lab} row is negative on the top-100 builds "
                f"({r['net']:+,} net wins over {len(top_idx) * n_ul:,} "
                f"cells, {r['mr']:+.2f} rating): if you run a max-bulk "
                f"Cramorant, treat that row's rule as a wash at best")
    s10 = SCEN_LABELS.index('1-0')
    ul_flags.append(_claim(
        'ul_deference_flag', conditions,
        {'net_10': ul_top[s10]['net'], 'mr_10': ul_top[s10]['mr']},
        f"the 2-0 and 2-1 rows are zero by design (the plan defers to "
        f"PvPoke there), and on the top-100 builds the 1-0 row adds almost "
        f"nothing ({ul_top[s10]['net']:+,} net wins, "
        f"{ul_top[s10]['mr']:+.2f} rating). Those three starts are where a "
        f"finer rule would have to earn its place in a future tuning round"))
    ul_flags_html = ('<p class="note"><b>Honest flags for Ultra League.</b> '
                     + '; '.join(x[0].upper() + x[1:] for x in ul_flags)
                     + '.</p>')
    ul_rows_html = '\n'.join(
        f'<tr><td>{lab}</td>'
        f'<td class="num">{ul_full[si]["net"]:+,}</td>'
        f'<td class="num">{ul_full[si]["mr"]:+.2f}</td>'
        f'<td class="num">{ul_top[si]["net"]:+,}</td>'
        f'<td class="num">{ul_top[si]["mr"]:+.2f}</td></tr>'
        for si, lab in enumerate(SCEN_LABELS))

    def ledger_rows(rows_pv, rows_nb):
        out = []
        for si, lab in enumerate(SCEN_LABELS):
            p, n = rows_pv[si], rows_nb[si]
            out.append(
                f'<tr><td>{lab}</td>'
                f'<td class="num">{p["net"]:+,}</td>'
                f'<td class="num">{p["mr"]:+.2f}</td>'
                f'<td class="num">{p["wr_a"] * 100:.1f} -> '
                f'{p["wr_b"] * 100:.1f}%</td>'
                f'<td class="num">{n["net"]:+,}</td>'
                f'<td class="num">{n["mr"]:+.2f}</td></tr>')
        return '\n'.join(out)

    fields = {**hero, **plan, **ivsec, **cert_sum,
              'gain11_gl': gain(vs_pv_gl, s11),
              'gain11_ul': gain(vs_pv_ul, s11),
              'n_pages_gl': n_pages_gl, 'n_pages_ul': n_pages_ul,
              'ul_full_total': ul_full_total,
              'r1_minus_mb': r1_minus_mb, 'mb_minus_r1': -r1_minus_mb,
              'pct_cost': pct_cost}
    if verdict['rank1_is_best']:
        r1_clause = (f"the rank-1\nstat-product spread <b>{ivsec['r1']}</b> "
                     f"is the outright best build\n(average score "
                     f"{ivsec['r1_score']:.1f})")
    else:
        r1_clause = (f"the rank-1\nstat-product spread <b>{ivsec['r1']}</b> "
                     f"averages {ivsec['r1_score']:.1f}, below the "
                     f"best-scoring spread, <b>{ivsec['best']}</b> "
                     f"(stat-product rank {ivsec['best_rank']}, average "
                     f"{ivsec['best_score']:.1f})")

    html = f"""<!DOCTYPE html>
<html lang="en" data-theme="gruvbox-light">
<head>
<meta charset="utf-8">
<script>(function(){{try{{var t=localStorage.getItem('pogo-theme');if(t)document.documentElement.setAttribute('data-theme',t);}}catch(e){{}}}})();</script>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Playing Cramorant: The PoGoDives Strategy</title>
{style}
<style>
.article-main {{ max-width: 60em; margin: 0 auto; padding: 0 1.2em 2em; }}
.hero {{ background: var(--surface); border: 1px solid var(--border);
  border-left: 5px solid var(--accent); padding: 14px 18px; margin: 1em 0;
  border-radius: 6px; }}
.hero b {{ color: var(--callout-strong); }}
.cheat {{ border-collapse: collapse; width: 100%; margin: 1em 0; }}
.cheat th, .cheat td {{ border: 1px solid var(--border); padding: 6px 10px;
  text-align: left; vertical-align: top; }}
.cheat th {{ background: var(--surface-2); }}
.cheat td.sc {{ white-space: nowrap; font-weight: 600; }}
.ledger {{ border-collapse: collapse; margin: 1em 0; font-size: 0.92em; }}
.ledger th, .ledger td {{ border: 1px solid var(--border);
  padding: 4px 10px; }}
.ledger th {{ background: var(--surface-2); }}
.ledger td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
.showcase td:nth-child(2) {{ font-size: 0.9em; }}
.grid3 {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }}
.panel {{ height: 250px; }}
.wide {{ height: 340px; }}
.note {{ background: var(--callout-bg); color: var(--callout-fg);
  border-left: 4px solid var(--callout-auto); padding: 10px 14px;
  margin: 1em 0; border-radius: 4px; font-size: 0.95em; }}
h2 {{ margin-top: 1.6em; }}
</style>
</head>
<body>
{picker}
<div class="topbar">
<h1>Playing Cramorant: The PoGoDives Strategy</h1>
<p class="sub">A shield-scenario-by-shield-scenario battle plan for
Cramorant's Gulp Missile, tuned and verified across every IV spread and
the full Great and Ultra League metas.</p>
<div class="banner"><strong>AI + human:</strong> drafted by the lab
AI under the developer's direction and editorial guidance. Every number is recomputed from the same
simulations that power the <a href="{gl_href}">Great
League</a> and <a href="{ul_href}">Ultra League</a>
dives; the strategy itself is what the dives' "PoGoDives
strat" dropdown simulates.</div>
</div>
<main class="article-main">

<div class="hero">
<b>What you get.</b> {_claim('hero', conditions, fields, f"""Followed as written, this plan wins
<b>{hero['pv_gl_net']:+,}</b> extra (IV &times; opponent &times; shield
scenario) matchups in Great League and <b>{hero['pv_ul_net']:+,}</b> in
Ultra League versus playing PvPoke's default battle plan - about
<b>+{hero['pv_gl_pts']:.1f} / +{hero['pv_ul_pts']:.1f} points of
absolute win rate</b> overall, rising to <b>+{gain(vs_pv_gl, s11):.1f} /
+{gain(vs_pv_ul, s11):.1f} points in the 1-1 scenario</b>. Versus a
never-bait plan it is worth <b>{hero['nb_gl_net']:+,} /
{hero['nb_ul_net']:+,}</b> (+{hero['nb_gl_pts']:.1f} /
+{hero['nb_ul_pts']:.1f} points). And it is certified never worse than
PvPoke's plan in <em>any</em> of the nine shield scenarios, in either
league, on every moveset page the dives carry ({n_pages_gl} in Great
League, {n_pages_ul} in Ultra) - on both net wins and average battle
rating.""")}</div>

<div class="note">The numbers on this page are for one build,
<b>{ARTICLE_MOVESET_LABEL}</b>, in both leagues. In Great League that is
not the dive's main page since the December 2026 move update (our
screening now puts Peck / Dive + Surf first, and PvPoke's default is Peck
/ Surf + Fly); the Great League links here go to the
{ARTICLE_MOVESET_LABEL} page. The plan itself is the same on every
build.</div>

<div class="note">Baseline credit where it is due: the comparison line
here is <a href="https://pvpoke.com">PvPoke</a>'s battle AI, which is an
excellent general-purpose player and the engine this whole project is
built on. This page describes a Cramorant-specialized refinement of that
plan, not a replacement for it - in most scenarios most of what
you do is exactly what PvPoke would do.</div>

<h2>The cheat sheet</h2>
<p>Scenarios are written <b>your shields - their shields</b> at
the moment the fight starts. Two moves matter: your <b>prey move</b>
(Dive, or Surf) which loads a fish and arms the free, unshieldable Gulp
Missile, and your <b>banked move</b> (Fly on this page's build).
"Dive-rush" means throwing the prey move the moment you have
the energy, even though Fly hits harder. "Tanking" means
deliberately <em>not shielding</em> while you hold a fish, so their hit
triggers your missile.</p>

<table class="cheat">
<tr><th>Start</th><th>Move choice</th><th>Shielding</th></tr>
<tr><td class="sc">0-0</td>
<td>Dive-rush if you <b>win CMP</b> (your Attack stat is at least
theirs - the dive pages mark this per IV) <em>and</em> none of their
charged moves costs less than 40 energy. Also rush, CMP or not, when
your Dive alone hits for at least a missile's worth (15% of their max
HP) and the missile is worth more than four of your Pecks. Otherwise
play normal PvPoke move choices: bank Fly.</td>
<td>You have no shields; nothing to decide.</td></tr>
<tr><td class="sc">0-1</td>
<td>Dive-rush <b>only if you win CMP</b>. If you lose CMP, play normal
PvPoke move choices: bank Fly. With Surf as the prey move,
against an opponent where Fly deals 2.25x or more of Surf's damage per
energy (e.g. Araquanid, Jumpluff, Kingdra), Surf-rush only while your HP
percentage is below theirs.</td>
<td>You have no shields; nothing to decide.</td></tr>
<tr><td class="sc">0-2</td>
<td>Dive-rush always.</td>
<td>Nothing to decide.</td></tr>
<tr><td class="sc">1-0</td>
<td>No dive-rush - normal PvPoke move choices.</td>
<td>Tank a little more bravely than usual while holding a fish: eat a
hit that leaves you above roughly half your current HP, but only while
the opponent stays loaded (see 2-2).
Shield the big stuff, and shield anything if your own charged move
would knock them out now or within two Pecks.</td></tr>
<tr><td class="sc">1-1, 1-2</td>
<td>Dive-rush always.</td>
<td>Tank hard while holding a fish: eat anything that won't take you
below about 30% of your current HP.</td></tr>
<tr><td class="sc">2-0, 2-1</td>
<td colspan="2">Play plain PvPoke. You are already heavily favored;
every tweak we tested here only gave rating back.</td></tr>
<tr><td class="sc">2-2</td>
<td>Dive-rush always.</td>
<td>The <b>loaded-opponent rule</b>: while holding a fish, refuse the
shield (eat hits up to about 60% of your current HP) <em>only while the
opponent stays loaded</em> - that is, only if the move they are
throwing still leaves them enough energy for another charged move. If
this throw empties their bar, take the shield: nothing will punish them
for a long time, so the HP buys you nothing. Also shield normally on
your last shield against an opponent whose fast move barely scratches
you (1 damage per turn or less).</td></tr>
</table>
<p><b>What "shield normally" means, and one rule you can skip.</b>
PvPoke's own Cramorant already tanks a little: while it holds a fish it
lets through any charged move that costs less than about 45% of its
current HP. This plan raises that line (to roughly 50% at 1-0, 60% at
2-2 and 70% at 1-1 and 1-2) under the conditions in the table. The
simulated plan also carries a "far ahead" guard: with an HP lead of
more than 40 percentage points it drops back to PvPoke's 45% line.
On today's Great and Ultra League opponents that guard decides almost
nothing: switching it off changes {lead['moved']} of {lead['cells']:,}
test battles (net {lead['flips']:+d} wins), so you can leave it out at
the table.</p>


<h2>Which IVs to build</h2>
<p>{_claim('iv_short_answer', conditions, fields,
          "<b>The short answer: max stat product.</b>")} Under this plan, the
scenario-averaged battle score across all 4096 Great League spreads
correlates with stat product at <b>{ivsec['corr_sp']:.2f}</b> (and
negatively with attack, {ivsec['corr_atk']:.2f}), and {r1_clause}. The plan's biggest-value
scenarios are tank-driven, and tanking loves bulk.</p>
<p><b>The one tech candidate: the mirror build.</b> The CMP staircase
(next section's plots) means specific attack thresholds buy discrete
wins in the CMP-gated scenarios, and the natural threshold to try is
the mirror's own attack stat ({ivsec['mirror_atk']:.2f}): {_claim('iv_mirror_cost', conditions, fields, f"""rank-1 sits
just below it. The best spread above it, <b>{ivsec['mb']}</b>
(stat-product rank {ivsec['mb_rank']}, attack {ivsec['mb_atk']:.2f}),
clears it for about
{r1_minus_mb:.1f} points of overall average ({pct_cost:.1f}%) and""")}
{mirror_verdict}</p>
<h2>Why this works (the three mechanisms)</h2>
<p><b>1. The missile is only free if your Dive isn't punished.</b>
Dive-rushing trades your efficient Fly for tempo: a fish in the mouth
and an unshieldable ~15%-of-their-bar missile with a guaranteed debuff.
That trade goes bad exactly when the opponent's own charged move crosses
yours - which is why the no-shield rows (0-0, 0-1) gate the rush on
<b>winning CMP</b>. This is also why the per-IV plots on the dive show
two sharp populations: whole IV blocks flip behavior at an Attack
breakpoint.</p>
<p><b>2. A shield you refuse must buy a missile that matters.</b>
Tanking converts HP into missile tempo. The HP price is real; the
missile's value is capped around 15% of their bar. So the plan tanks
hard when the game is close (1-1, 1-2, 2-2), gently when you're a
shield up (1-0), and never when you're two shields up on a cornered
opponent (2-0, 2-1).</p>
<p><b>3. Only feed on a loaded opponent.</b> The 2-2 discovery that
closed out the tuning campaign: refusing a shield is only profitable
while the opponent still has another charged move behind the one you're
eating. If their bar is emptying, shield it - you keep the HP and
lose nothing, because the missile can wait.</p>

<h2>How this relates to PvPoke's plan</h2>
<p>We love PvPoke - this project is a Python port of its
open-source engine, its data, and its rankings, and its battle AI is
the reference we verify against, cell by cell. PvPoke's plan for
Cramorant already includes a dive-rush rule and a fish-tanking rule;
what this page adds is <em>conditioning</em>: the same two levers,
switched per shield scenario, per CMP, and per the opponent's energy
state. {_claim('pvpoke_defers', conditions, fields, """Where our conditions say "don't", the plan
<em>is</em> PvPoke's, unchanged - and in the two scenarios where
we couldn't beat it cleanly for every spread (2-0 and 2-1), the plan
simply defers to PvPoke entirely.""")} The one
philosophical difference is small and honest: PvPoke optimizes each
fight in isolation with a general rule set; we allowed ourselves nine
scenario-specific rule rows for one very unusual bird.</p>



<h2>See it for yourself, on PvPoke</h2>
<p>PvPoke's Sandbox mode replays an exact scripted line instead of its
AI - which makes it the perfect neutral referee. For each battle below,
the first link is the plain matchup (PvPoke's own plan plays it, and
loses); the second is a sandbox link that forces <em>our</em> line,
turn for turn. Cramorant runs {ARTICLE_MOVESET_LABEL} at PvPoke's
default spread; each opponent uses PvPoke's default moveset and spread
for the league, exactly as the dive pages do, and every link pins those
moves and IVs. The links are machine-verified each time this page is built: we
decode each URL the way pvpoke.com's own interface does and run it
through PvPoke's engine the way the page does, confirming that the
plain link reproduces our simulator's PvPoke-plan score and that the
sandbox link reproduces our line's score and ending HP exactly.</p>
{showcases_html}
<h2>Caveats</h2>
<p>The conditions above carry a few tuned constants (the 40-energy
bound, the tank thresholds, the fast-move-chip bound, the far-ahead
guard). They were fitted
on the current Great and Ultra metas and verified at full resolution
across every IV spread, all nine scenarios, both leagues, and every
moveset page of the dives - but a move rebalance can move them, and this
project's tripwires re-open the verification when that happens. Details
and the full disclosure list live in the repo's validation docs.</p>

<h2>Methods: how the strategy was built</h2>
<p>{_claim('methods_bar', conditions, fields, f"""The tuning bar, set by the developer, was strict: <b>the plan had to
be at-or-above PvPoke's in every single shield scenario</b> - on
both net wins and average battle rating, in each league, each opponent
IV mode, each bait mode, each level cap (50 and 51), and each moveset
page the dives carry ({cert_sum['n_cells']:,} cells in the current
certification, {cert_sum['bar_failures']} of them below the bar). The loop
that got there:""")}</p>
<ol>
<li><b>Cell map.</b> Score every (IV &times; opponent &times; scenario)
cell of the uniform starting rule against PvPoke's plan, from the dive
pages' own score tensors, and list the failing cells.</li>
<li><b>Per-opponent oracle.</b> Compute the ceiling a perfect
opponent-conditioned rule could reach - this said the failing
scenarios were fixable before any search began.</li>
<li><b>Trace the losses.</b> Agents re-ran individual losing fights
under both plans and diffed the decision logs; the CMP mechanism, the
missile's 15% value bound, and the loaded-opponent rule all came out of
reading actual fights, not from curve-fitting.</li>
<li><b>Targeted re-simulation.</b> Candidate rules were evaluated by
re-simulating exact tensor slices (one scenario &times; all opponents
&times; sampled IVs) through the production battle path, verified
integer-exact against the shipped pages before use. Final candidates
were certified at full 4096-IV resolution - sampled screens
turned out to alias the HP-IV axis.</li>
<li><b>Adversarial review.</b> Independent skeptic agents attacked the
result twice, and both mattered: one caught a rule that failed the bar
on a moveset outside the original test set; the other proved one
"load-bearing" constant was dead code. The shipped plan is
what survived them.</li>
</ol>

<h3>The per-scenario deltas (Great League, {ARTICLE_MOVESET_LABEL})</h3>
<p>Each point is one of the 4096 IV spreads; y is the PoGoDives plan's
pool-average battle rating minus PvPoke's plan's, x is stat-product
rank (rank 1 at the left). {_claim('flat_panels', conditions, fields, """The flat 2-0 and 2-1 panels are the
deference rule doing its job.""")}</p>
<div class="grid3" id="scatters"></div>
<h3>Delta histograms</h3>
<div class="grid3" id="histos"></div>
<h3>Scenario-averaged</h3>
<div class="grid3">
  <div class="panel wide" id="avg-scatter" style="grid-column:span 2"></div>
  <div class="panel wide" id="avg-histo"></div>
</div>


<h3 id="humps">Anatomy of the humps</h3>
<p>The histograms above are lumpy, and the lumps are not noise. Replot
the same per-IV deltas against Cramorant's <em>attack stat</em> instead
of stat-product rank and the humps resolve into a staircase: the delta
is piecewise-constant in attack, and every hump in a histogram is one
tread of the staircase projected sideways. Two different mechanisms cut
the steps:</p>
<p><b>CMP boundaries (rule-driven).</b> {n_inside} of the Great League
pool's opponents have an attack stat that falls <em>inside</em>
Cramorant's own IV attack range ({min(cram_atk):.1f}-{max(cram_atk):.1f}).
For the CMP-conditioned scenarios (0-0, 0-1), crossing one opponent's
attack value can switch the dive-rush rule on against exactly that
opponent - a discrete step in the pool-averaged delta. In the 0-0
panel below, the largest steps (opponent's attack, then the change in
pool-average rating delta between the spreads below and above it) are
{steps_txt}.{either_way}</p>
<p><b>Damage breakpoints (fight-driven).</b> The 2-2 scenario's gate
has no CMP condition, yet its staircase has steps too (and 0-1 has
steps at attack values matching no opponent). Those treads are ordinary
damage tiers: an attack threshold where Peck, Dive, Fly, or an
opponent's answer changes by one damage point, shifting how a whole
block of IV spreads experiences the missile trade. The strategy's
value is piecewise-constant over breakpoint cells - which is
exactly why the dives report per-IV numbers rather than one average.</p>
<p>Practical upshot: <b>which hump your Cramorant sits in is knowable
before you queue</b>. Check your IVs' attack stat on the dive page; the
per-IV plot there tells you whether you're on the high tread or the low
one, and the CMP markers tell you which specific mirror-zone opponents
flip for your spread.</p>
<div class="grid3">
  <div class="panel wide" id="hump-00" style="grid-column:span 3;height:380px"></div>
</div>
<div class="grid3">
  <div class="panel wide" id="hump-22" style="grid-column:span 3;height:380px"></div>
</div>
<h3>The ledger (both leagues)</h3>
<p>Net wins, mean rating delta, and win rate (PvPoke -> PoGoDives)
per start scenario versus PvPoke's plan, plus the same net/rating
versus the never-bait plan. Counts are over all 4096 IVs &times; the
full opponent pool.</p>
<h4>Great League</h4>
<table class="ledger">
<tr><th>Start</th><th>net vs PvPoke</th><th>&Delta;rating</th>
<th>win rate</th><th>net vs never-bait</th><th>&Delta;rating</th></tr>
{ledger_rows(vs_pv_gl, vs_nb_gl)}
</table>
<h4>Ultra League</h4>
<table class="ledger">
<tr><th>Start</th><th>net vs PvPoke</th><th>&Delta;rating</th>
<th>win rate</th><th>net vs never-bait</th><th>&Delta;rating</th></tr>
{ledger_rows(vs_pv_ul, vs_nb_ul)}
</table>
{nb_note}

<h2>How good is it in Ultra League?</h2>
<p>{_claim('ul_bar', conditions, fields, f"""The certification bar treated both leagues identically, and Ultra
League passes it everywhere: {ul_full_total:+,} net wins overall, with
the even-shield endgames (1-1, 1-2, 2-2) carrying most of it.""")}</p>
<p>Because Ultra League Cramorants are usually built from good IVs, the
table below also restricts to the top-100 stat-product spreads:</p>
<table class="ledger">
<tr><th>Start</th><th>net (all 4096 IVs)</th><th>&Delta;rating</th>
<th>net (top-100 SP)</th><th>&Delta;rating</th></tr>
{ul_rows_html}
</table>
<h3>The Ultra League graphs</h3>
<p>The same views as the Great League showpiece, for the Ultra League
{ARTICLE_MOVESET_LABEL} page: per-scenario per-IV deltas, their histograms,
the scenario average, and the two attack-staircase panels (the CMP
boundary lines are Ultra League opponents here).</p>
<div class="grid3" id="scatters-ul"></div>
<h4>Delta histograms</h4>
<div class="grid3" id="histos-ul"></div>
<h4>Scenario-averaged</h4>
<div class="grid3">
  <div class="panel wide" id="avg-scatter-ul" style="grid-column:span 2"></div>
  <div class="panel wide" id="avg-histo-ul"></div>
</div>
<div class="grid3">
  <div class="panel wide" id="hump-00-ul" style="grid-column:span 3;height:380px"></div>
</div>
<div class="grid3">
  <div class="panel wide" id="hump-22-ul" style="grid-column:span 3;height:380px"></div>
</div>
{ul_flags_html}

<footer style="margin-top:30px;border-top:1px solid var(--border);padding-top:12px;font-size:0.85rem;color:var(--text-muted)">{PVPOKE_ATTRIBUTION_SHORT}</footer>
{support_footer_html('../../')}
</main>
{plotly}
<script>
var D = {json.dumps({'labels': SCEN_LABELS, 'ranks': data_gl['spRanks'],
                     'scen': scen_deltas, 'avg': avg_deltas,
                     'atk': [round(a, 2) for a in cram_atk],
                     'bounds': cmp_bounds})};
var DU = {json.dumps({'labels': SCEN_LABELS, 'ranks': data_ul['spRanks'],
                      'scen': scen_deltas_ul, 'avg': avg_deltas_ul,
                      'atk': [round(a, 2) for a in cram_atk_ul],
                      'bounds': cmp_bounds_ul})};
function mkScatter(el, y, title, DD) {{
  DD = DD || D;
  Plotly.newPlot(el, [{{x: DD.ranks, y: y, mode: 'markers', type: 'scattergl',
    marker: {{size: 3, opacity: 0.45}}}}],
    {{title: {{text: title, font: {{size: 13}}}},
     margin: {{l: 42, r: 8, t: 30, b: 30}}, showlegend: false,
     paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
     xaxis: {{autorange: 'reversed', title: {{text: 'SP rank', font: {{size: 9}}}}}},
     yaxis: {{zeroline: true}}, font: {{size: 10}}}},
    {{displayModeBar: false, responsive: true}});
}}
function mkHisto(el, y, title) {{
  Plotly.newPlot(el, [{{x: y, type: 'histogram', nbinsx: 60}}],
    {{title: {{text: title, font: {{size: 13}}}},
     margin: {{l: 42, r: 8, t: 30, b: 30}}, showlegend: false,
     paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
     font: {{size: 10}}}},
    {{displayModeBar: false, responsive: true}});
}}
D.labels.forEach(function(lab, si) {{
  var s = document.createElement('div'); s.className = 'panel';
  document.getElementById('scatters').appendChild(s);
  mkScatter(s, D.scen[si], lab);
  var h = document.createElement('div'); h.className = 'panel';
  document.getElementById('histos').appendChild(h);
  mkHisto(h, D.scen[si], lab);
}});
mkScatter(document.getElementById('avg-scatter'), D.avg, 'Scenario-averaged delta');
mkHisto(document.getElementById('avg-histo'), D.avg, 'Scenario-averaged delta');
function mkAtkPlot(elId, si, title, DD) {{
  DD = DD || D;
  var shapes = DD.bounds.map(function(b) {{
    return {{type: 'line', x0: b.atk, x1: b.atk, yref: 'paper', y0: 0, y1: 1,
            line: {{width: 1, dash: 'dot', color: '#999'}}}};
  }});
  var ann = DD.bounds.map(function(b, i) {{
    return {{x: b.atk, yref: 'paper', y: (i % 2 ? 1.0 : 0.94), text: b.name,
            showarrow: false, font: {{size: 8}}, textangle: -60,
            xanchor: 'left'}};
  }});
  Plotly.newPlot(document.getElementById(elId),
    [{{x: DD.atk, y: DD.scen[si], mode: 'markers', type: 'scattergl',
      marker: {{size: 3, opacity: 0.4}}, name: 'per-IV delta'}}],
    {{title: {{text: title, font: {{size: 13}}}},
     margin: {{l: 46, r: 8, t: 60, b: 34}}, showlegend: false,
     paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
     xaxis: {{title: {{text: "Cramorant attack stat", font: {{size: 10}}}}}},
     yaxis: {{zeroline: true, title: {{text: 'delta', font: {{size: 10}}}}}},
     shapes: shapes, annotations: ann, font: {{size: 10}}}},
    {{displayModeBar: false, responsive: true}});
}}
mkAtkPlot('hump-00', 0, '0-0 delta vs attack -- steps land on CMP boundaries (dotted lines, labeled)');
mkAtkPlot('hump-22', 8, '2-2 delta vs attack -- no CMP condition; steps are damage breakpoints');
DU.labels.forEach(function(lab, si) {{
  var s = document.createElement('div'); s.className = 'panel';
  document.getElementById('scatters-ul').appendChild(s);
  mkScatter(s, DU.scen[si], lab, DU);
  var h = document.createElement('div'); h.className = 'panel';
  document.getElementById('histos-ul').appendChild(h);
  mkHisto(h, DU.scen[si], lab);
}});
mkScatter(document.getElementById('avg-scatter-ul'), DU.avg, 'UL scenario-averaged delta', DU);
mkHisto(document.getElementById('avg-histo-ul'), DU.avg, 'UL scenario-averaged delta');
mkAtkPlot('hump-00-ul', 0, 'UL 0-0 delta vs attack (CMP boundaries labeled)', DU);
mkAtkPlot('hump-22-ul', 8, 'UL 2-2 delta vs attack', DU);
</script>
</body>
</html>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'index.html').write_text(html)
    (out_dir / 'meta.toml').write_text(
        'title       = "Playing Cramorant: The PoGoDives Strategy"\n'
        'description = "AI + human (drafted by the lab AI under the '
        'developer\'s direction and editorial guidance, 2026-08-26). The '
        'per-shield-scenario Cramorant battle plan behind the dives\' '
        'PoGoDives strat dropdown, written for human players: cheat '
        'sheet, mechanisms, and a methods section with the per-IV delta '
        'plots. All numbers recomputed from the dive tensors at render '
        'time."\n'
        'authorship  = "both"\n'
        'landing     = "index.html"\n')
    print(f'wrote {out_dir}/index.html ({len(html):,} chars) + meta.toml')


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    ap.add_argument('--out', default=str(OUT_DIR), metavar='PATH',
                    help='directory to write index.html + meta.toml into '
                         '(default: the live site path, %(default)s). Point '
                         'it at a scratch dir to rehearse the re-render '
                         'without touching the published page.')
    ap.add_argument('--check-claims', action='store_true',
                    help='render nothing; print the blocked claims (article '
                         'sentences the current pages and record make '
                         'false whose OWNER_SLOTS entry is empty) and exit '
                         '1 if there are any. A pre-bake gate.')
    args = ap.parse_args(argv)
    if args.check_claims:
        blocked = build(args.out, check_claims=True)
        for k in blocked:
            print(f'  BLOCKED: {k}')
        print('blocked claims: ' + ('none' if not blocked else str(len(blocked))))
        sys.exit(1 if blocked else 0)
    build(args.out)


if __name__ == '__main__':
    main()
