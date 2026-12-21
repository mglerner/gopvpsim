"""scripts/render_strat_page.py (PLAN2 S2): the PoGoDives strat page.

On tiny grids in a tmp dir (strat_grid.run_grid on small pools, no disk
cache): every number on the rendered page is recomputed here from the
grid JSON, its cells file and the per-dive sidecars (and the page carries
no number outside the checked tables); stale grid stamps and sidecars
baked under another engine are refused; the page renders with every owner
slot empty and with every slot filled, and refuses AI-authored or
unattributed slot text. With node and ../pvpoke, every example link
replays the score the page prints next to it.
"""
import copy
import html as H
import json
import re
import shutil

import pytest

from tests.conftest import load_script

G = load_script('strat_grid')
R = load_script('render_strat_page')

POOLS = {
    'great': ['melmetal', 'cramorant', 'quagsire', 'ninetales_shadow',
              'mimikyu', 'altaria_shadow'],
    'ultra': ['feraligatr_shadow', 'giratina_altered', 'jellicent',
              'cramorant', 'talonflame'],
    'master': ['dragonite_mega', 'mewtwo_mega_y', 'gyarados_mega', 'kyogre',
               'zacian_crowned_sword'],
}
BAIT_TAGS = ('on', 'off')


@pytest.fixture(scope='module')
def grid_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp('strat_grid')
    for pool, only in POOLS.items():
        for bait in (True, False):
            G.run_grid(pool, bait, only=only, workers=0, out_dir=out)
    return out


@pytest.fixture(scope='module')
def stamps(grid_dir):
    m = json.loads((grid_dir / 'great_on.json').read_text())
    return {'engine_hash': m['engine'], 'gamemaster_hash': m['gamemaster']}


def _sidecar(stamps, species, mirror_down, rank1, spearman, *,
             rank1_wins=None, no_difference=False,
             analysis='pvpoke:pogodives', key='0_pvpoke', n=(41, 3, 7)):
    """A sidecar in tier_diff.strat_summary's schema (one key)."""
    return {
        'version': 1, 'species': species, 'league': 'great', 'shadow': False,
        'cup': None, 'analysisMode': analysis,
        'defaultPolicy': 'pogodives', 'stratSeats': 'both',
        'bakeStamp': dict(stamps), 'nOpponents': 3,
        'noDifference': no_difference,
        'keys': {key: {
            'strategyKey': key + ':pogodives', 'cells': 2700, 'n': n[0],
            'up': n[1], 'down': n[2], 'opponentsDiffer': 2, 'rank1': rank1,
            'rank1Wins': rank1 if rank1_wins is None else rank1_wins,
            'mirrorDown': mirror_down, 'avgScoreSpearman': spearman}},
    }


# The headline grid of each fixture sidecar's one key, recomputed by hand:
# (opponent IVs, bait) as the dives table labels them.
KEY_LABELS = {'0_pvpoke': ('PvPoke default', 'bait on'),
              '0_rank1': ('Rank 1', 'bait on'),
              '0_pvpoke:nobait': ('PvPoke default', 'bait off')}


@pytest.fixture(scope='module')
def sidecar_root(tmp_path_factory, stamps):
    """Four dives: one of each shape the dives table must read. Azumarill
    has no difference and a rank-1 that differs only by wins (rank1Wins
    is not the column); Lanturn's analysis is on rank-1 opponent IVs;
    Swampert is a --bait off dive (analysis 'pvpoke', only a bait-off grid
    baked)."""
    root = tmp_path_factory.mktemp('site')
    for name, s in (
            ('malamar-great-league',
             _sidecar(stamps, 'Malamar', 2, {'pvpoke': 5, 'pogodives': 9},
                      0.9254)),
            ('azumarill-great-league',
             _sidecar(stamps, 'Azumarill', None,
                      {'pvpoke': 4, 'pogodives': 4}, None,
                      rank1_wins={'pvpoke': 4, 'pogodives': 7},
                      no_difference=True, n=(0, 0, 0))),
            ('lanturn-great-league',
             _sidecar(stamps, 'Lanturn', 0, {'pvpoke': 1, 'pogodives': 2},
                      0.5, analysis='rank1:pogodives', key='0_rank1')),
            ('swampert-great-league',
             _sidecar(stamps, 'Swampert', 1, {'pvpoke': 3, 'pogodives': 3},
                      0.75, analysis='pvpoke', key='0_pvpoke:nobait'))):
        (root / name).mkdir()
        (root / name / 'strat_summary.json').write_text(json.dumps(s))
    return root


@pytest.fixture(scope='module')
def page(grid_dir, sidecar_root, tmp_path_factory):
    # Empty slots, not the ship file: articles/pogodives-strat.toml fills
    # as the owner writes it (its methods slot since 2026-12-19).
    return R.render(grid_dir, sidecar_root,
                    _slots_file(tmp_path_factory.mktemp('slots')))


# ---------------------------------------------------------------- parsing
def _main(page):
    return page[page.index('<main>'):page.index('</main>')]


def _cell_text(c):
    return H.unescape(re.sub(r'<[^>]+>', '', c)).strip()


def _rows(page, tid):
    """Data rows (td cells, text) of the table with id ``tid``."""
    m = re.search(rf'<table[^>]*id="{tid}"[^>]*>(.*?)</table>', page, re.S)
    assert m, tid
    return [[_cell_text(c) for c in re.findall(r'<td>(.*?)</td>', tr, re.S)]
            for tr in re.findall(r'<tr>(.*?)</tr>', m.group(1), re.S)
            if '<td>' in tr]


# ------------------------------------------------- independent recompute
POOL = {'great': 'Great League', 'ultra': 'Ultra League',
        'master': 'Mega Master League'}
BAIT = {'on': 'bait on', 'off': 'bait off'}


def _n(x):
    return f'{int(x):,}'


def _view(v):
    share = f'{100 * v["changed"] / v["cells"]:.2f}%'
    return [_n(v['cells']), _n(v['changed']), share, _n(v['better']),
            _n(v['worse']), _n(v['wins_gained']), _n(v['wins_lost']),
            _n(v['points_gained']), _n(v['points_lost']),
            f'{v["mean_change"]:+.1f}']


def _meta(grid_dir, pool, tag):
    return json.loads((grid_dir / f'{pool}_{tag}.json').read_text())


def _expected(grid_dir, sidecar_root):
    """{table id: rows} recomputed from the JSON / cells / sidecars."""
    import numpy as np
    exp = {'activity-table': [], 'limit-can-ko': [], 'limit-shields': [],
           'gains-megas': [], 'methods-table': []}
    labels = {'SP_vs_PP': 'SP vs PP: the focal plays the PoGoDives strategy',
              'SS_vs_PP': 'SS vs PP: both sides play the PoGoDives strategy',
              'PS_vs_PP': 'PS vs PP: the opponent plays the PoGoDives strategy'}
    for pool in POOLS:
        exp[f'gains-{pool}'] = []
        for tag in BAIT_TAGS:
            m = _meta(grid_dir, pool, tag)
            for c in ('PP', 'SS'):
                ct = m['counters'][c]
                t, h, b = sum(ct['u1_throws']), sum(ct['fainted_holding']), \
                    ct['battles']
                exp['activity-table'].append(
                    [POOL[pool], BAIT[tag], c, _n(b), _n(t),
                     f'{1000 * t / b:.1f}', _n(h), f'{1000 * h / b:.1f}'])
            for v in labels:
                exp[f'gains-{pool}'].append(
                    [BAIT[tag], labels[v]] + _view(m['views'][v]['all']))
            v = m['views']['SP_vs_PP']['excl_cramorant']
            exp['limit-can-ko'].append(
                [POOL[pool], BAIT[tag]] + [_n(v[k]) for k in (
                    'worse', 'points_lost', 'wins_lost', 'better',
                    'points_gained', 'wins_gained')])
            bs = m['by_opp_shields']['SP_vs_PP']
            exp['limit-shields'].append(
                [POOL[pool], BAIT[tag]]
                + [x for s in '012' for x in (
                    _n(bs[s]['changed']), f'{bs[s]["median_change"]:+.1f}')])
            lv = sorted({e['level'] for e in m['roster_entries']})
            exp['methods-table'].append(
                [POOL[pool], BAIT[tag], _n(m['n']), _n(m['n_mega']),
                 _n(m['counters']['PP']['battles']),
                 ', '.join(f'{x:g}' for x in lv) if pool == 'master'
                 else 'best under the CP cap',
                 m['rankings_date'], m['roster']])
            # Examples: names and scores from the roster and cells file.
            with np.load(grid_dir / m['cells_file']) as z:
                score = z['score']
            ros = m['roster_entries']
            rows = []
            ex = m['examples']['SP_vs_PP']
            for kind, lst in (('loss', ex['worst']), ('gain', ex['best'])):
                for e in lst[:3]:
                    i, j, k = e['i'], e['j'], e['k']
                    nm = [r['name'] + (' (Shadow)' if r['shadow'] else '')
                          for r in (ros[i], ros[j])]
                    pp, sp = score[0, i, j, k, 0], score[1, i, j, k, 0]
                    assert sp - pp == e['delta']
                    rows.append([kind, *nm, '%d-%d' % G.SCENARIOS[k],
                                 _n(pp), _n(sp), f'{e["delta"]:+d}'])
            if rows:
                exp[f'examples-{pool}-{tag}'] = rows
    for tag in BAIT_TAGS:
        m = _meta(grid_dir, 'master', tag)
        for v in ('SP_vs_PP', 'PS_vs_PP'):
            for scope, lab in (('mega_adopter', 'mega focal'),
                               ('vs_mega', 'mega opponent')):
                exp['gains-megas'].append(
                    [BAIT[tag], labels[v], lab]
                    + _view(m['views'][v][scope]))
    sides = sorted(sidecar_root.glob('*/strat_summary.json'))
    dives = []
    for p in sides:
        s = json.loads(p.read_text())
        (key, e), = s['keys'].items()
        sp, md = e['avgScoreSpearman'], e['mirrorDown']
        dives.append([f'{s["species"]}, Great League', *KEY_LABELS[key],
                      _n(e['cells']), _n(e['n']), _n(e['up']), _n(e['down']),
                      'yes' if e['rank1']['pvpoke'] != e['rank1']['pogodives']
                      else 'no', '-' if sp is None else f'{sp:.3f}',
                      'no mirror' if md is None else _n(md)])
    exp['dives-table'] = dives
    exp['dives-summary'] = [[
        _n(len(dives)),
        _n(sum(json.loads(p.read_text())['noDifference'] for p in sides)),
        _n(sum(d[7] == 'yes' for d in dives)),
        _n(sum(d[9] not in ('no mirror', '0') for d in dives))]]
    return exp


# ---------------------------------------------------------------- tests
def test_every_table_recomputes_from_the_json(page, grid_dir, sidecar_root):
    exp = _expected(grid_dir, sidecar_root)
    # Non-trivial: the views moved, U1 threw, the examples exist.
    gl = _meta(grid_dir, 'great', 'on')
    assert gl['views']['SP_vs_PP']['all']['changed'] > 0
    assert sum(gl['counters']['SS']['u1_throws']) > 0
    assert len(exp) >= 14 and exp['examples-great-on']
    # Every dives column is exercised both ways: all four dives read, one
    # with no difference, rank 1 differs in some but not all, a mirror
    # loss in some but not all, three distinct (IVs, bait) grids.
    assert exp['dives-summary'] == [['4', '1', '2', '2']]
    assert len({tuple(r[1:3]) for r in exp['dives-table']}) == 3
    for tid, rows in exp.items():
        assert _rows(page, tid) == rows, tid


def test_no_number_outside_the_checked_tables(page, grid_dir, sidecar_root):
    """Every number the page shows sits in a table checked above or in a
    provenance <code> (checked here): strip those, and no digit is left
    in the page body."""
    body = _main(page)
    ids = _expected(grid_dir, sidecar_root)
    for tid in ids:
        body, n = re.subn(rf'<table[^>]*id="{tid}".*?</table>', '', body,
                          flags=re.S)
        assert n == 1, tid
    m = _meta(grid_dir, 'great', 'on')
    codes = re.findall(r'<code>(.*?)</code>', body)
    assert codes[:3] == [m['engine'], m['gamemaster'], '4']
    body = re.sub(r'<code>.*?</code>', '', body)
    body = re.sub(r'<table[^>]*id="rules-table".*?</table>', '', body,
                  flags=re.S)
    text = re.sub(r'<[^>]+>', ' ', re.sub(r'(href|id)="[^"]*"', '', body))
    assert re.findall(r'\d', text) == []


@pytest.mark.parametrize('field', ['engine', 'gamemaster'])
def test_stale_grid_stamp_refused(grid_dir, sidecar_root, tmp_path, field):
    bad = tmp_path / 'grid'
    shutil.copytree(grid_dir, bad)
    js = bad / 'ultra_off.json'
    m = json.loads(js.read_text())
    m[field] = 'deadbeef0000'
    js.write_text(json.dumps(m))
    with pytest.raises(R.StratPageError, match=field):
        R.render(bad, sidecar_root)
    js.unlink()
    with pytest.raises(R.StratPageError, match='missing'):
        R.render(bad, sidecar_root)


@pytest.mark.parametrize('field', ['engine_hash', 'gamemaster_hash'])
def test_sidecar_from_another_engine_refused(grid_dir, stamps, tmp_path,
                                             field):
    root = tmp_path / 'site'
    (root / 'x-great-league').mkdir(parents=True)
    s = _sidecar(dict(stamps, **{field: 'deadbeef0000'}), 'X', 0,
                 {'pvpoke': 0, 'pogodives': 0}, 1.0)
    (root / 'x-great-league' / 'strat_summary.json').write_text(
        json.dumps(s))
    with pytest.raises(R.StratPageError, match='deadbeef0000'):
        R.render(grid_dir, root)
    s['bakeStamp'] = None
    (root / 'x-great-league' / 'strat_summary.json').write_text(
        json.dumps(s))
    with pytest.raises(R.StratPageError, match='bake stamp None'):
        R.render(grid_dir, root)


@pytest.mark.parametrize('change, match', [
    # Before the S2 follow-up: version 99 rendered as version 1.
    ({'version': 99}, 'version 99'),
    # Before: a sidecar with no moveset-0 key of its analysis's opponent
    # IVs was skipped, so "Dives read" (3) disagreed with the provenance
    # line's per-dive summaries (4).
    ({'keys': {'1_pvpoke': {}, '0_rank1': {}}}, 'no moveset-0 key'),
])
def test_unreadable_sidecar_refused(grid_dir, stamps, tmp_path, change,
                                    match):
    root = tmp_path / 'site'
    (root / 'x-great-league').mkdir(parents=True)
    s = dict(_sidecar(stamps, 'X', 0, {'pvpoke': 0, 'pogodives': 0}, 1.0),
             **change)
    (root / 'x-great-league' / 'strat_summary.json').write_text(
        json.dumps(s))
    with pytest.raises(R.StratPageError, match=match):
        R.render(grid_dir, root)


@pytest.mark.parametrize('analysis, keys, want', [
    ('pvpoke:pogodives', ['0_pvpoke', '0_rank1'], '0_pvpoke'),
    ('rank1:pogodives', ['0_pvpoke', '0_rank1'], '0_rank1'),
    ('rank1:nobait:pogodives', ['0_rank1', '0_rank1:nobait'],
     '0_rank1:nobait'),
    # --bait off: analysis bait-on, only bait-off grids baked.
    ('pvpoke', ['0_rank1:nobait', '0_pvpoke:nobait@51', '1_pvpoke:nobait',
                '0_pvpoke:nobait'], '0_pvpoke:nobait'),
    ('pvpoke', ['0_rank1', '1_pvpoke'], None),
])
def test_headline_key(analysis, keys, want):
    assert R.headline_key({'analysisMode': analysis,
                           'keys': dict.fromkeys(keys)}) == want


def test_example_specs_follow_the_grid_seats(grid_dir):
    """Focal on the grid's bait axis, opponent always baiting, as
    strat_grid.config_policies seats them."""
    m, _cells = R.load_grids(grid_dir)['great', 'off']
    for bait in (True, False):
        focal, opp = R.example_specs(m['roster_entries'], 0, 1, bait)
        assert (focal.bait_shields, opp.bait_shields) == (int(bait), 1)
        assert focal.species_id == m['roster_entries'][0]['sid']


def test_example_link_refuses_a_cell_the_resim_does_not_reproduce(
        grid_dir):
    m, cells = R.load_grids(grid_dir)['great', 'on']
    exs = m['examples']['SP_vs_PP']
    ex = (exs['worst'] + exs['best'])[0]
    bad = {k: v.copy() for k, v in cells.items()}
    bad['score'][1, ex['i'], ex['j'], ex['k'], 0] += 1
    with pytest.raises(R.StratPageError, match='re-sim'):
        R.example_links(m, bad, [ex], True)


def _slots_file(tmp_path, fill=None, who='human'):
    lines = []
    for k in R.SLOTS:
        body = '' if fill is None else fill(k)
        lines += [f'[{k}]', f'body = {json.dumps(body)}',
                  f'authored_by = {json.dumps(who if body else "")}', '']
    p = tmp_path / 'slots.toml'
    p.write_text('\n'.join(lines))
    return p


def test_empty_slots_render_no_slot_and_publish_refuses(page, grid_dir,
                                                        sidecar_root,
                                                        tmp_path):
    assert 'data-slot=' not in page
    assert 'id="decisions"' not in page       # a slot-only section
    # Every table section is folded (closed <details>); the two changes
    # are not.
    for sid in ('rules', 'gains', 'limits', 'replay', 'methods'):
        assert f'<details class="fold" id="{sid}">' in page, sid
    assert '<details class="fold" id="decisions">' not in page
    shown = re.sub(r'<details.*?</details>', '', page, flags=re.S)
    assert '<table' in page and '<table' not in shown
    assert 'id="changes"' in shown
    with pytest.raises(R.StratPageError) as e:
        R.render(grid_dir, sidecar_root, _slots_file(tmp_path),
                 verify_links=True, publish=True)
    for k in R.SLOTS:
        assert (k in str(e.value)) == (k not in R.OPTIONAL_SLOTS), k


def test_filled_slots_render_once_each(grid_dir, sidecar_root, tmp_path):
    p = R.render(grid_dir, sidecar_root, _slots_file(
        tmp_path, lambda k: f'Text of {k}.\n\nSecond **para** of {k}.'))
    for k in R.SLOTS:
        blocks = re.findall(rf'<div class="slot" data-slot="{k}">(.*?)</div>',
                            p, re.S)
        assert blocks == [f'<p>Text of {k}.</p>\n<p>Second <strong>para'
                          f'</strong> of {k}.</p>'], k
    assert 'id="decisions"' in p
    folded = ''.join(re.findall(r'<details.*?</details>', p, re.S))
    for k in ('intro', 'toggle', 'rules_u1', 'rules_cramorant'):
        assert f'data-slot="{k}"' not in folded, k     # always visible
    with pytest.raises(R.StratPageError, match='needs --verify-links'):
        R.render(grid_dir, sidecar_root, _slots_file(
            tmp_path, lambda k: 'x'), publish=True)


def test_slot_links(grid_dir, sidecar_root, tmp_path):
    p = R.render(grid_dir, sidecar_root, _slots_file(
        tmp_path, lambda k: 'See [the site](https://pvpoke.com/x?a=1&b=2).'
        if k == 'intro' else ''))
    assert ('<p>See <a href="https://pvpoke.com/x?a=1&amp;b=2">the site</a>.'
            '</p>') in p


@pytest.mark.parametrize('who', ['ai', '', 'claude'])
def test_slot_text_needs_a_human_author(tmp_path, who):
    with pytest.raises(R.StratPageError, match='authored_by'):
        R.load_slots(_slots_file(tmp_path, lambda k: 'x', who=who))


def test_unknown_or_missing_slot_refused(tmp_path):
    p = _slots_file(tmp_path)
    p.write_text(p.read_text() + '\n[extra]\nbody = ""\n')
    with pytest.raises(R.StratPageError, match=r'unknown slot \[extra\]'):
        R.load_slots(p)
    p.write_text('[intro]\nbody = ""\n')
    with pytest.raises(R.StratPageError, match=r'missing slot \[toggle\]'):
        R.load_slots(p)


def test_shipped_slots_file_loads():
    slots = R.load_slots()
    assert set(slots) == set(R.SLOTS)


def test_cli_writes_only_index(grid_dir, sidecar_root, tmp_path):
    out = tmp_path / 'out'
    R.main(['--out', str(out), '--grid-dir', str(grid_dir),
            '--sidecar-root', str(sidecar_root)])
    assert [p.name for p in out.iterdir()] == ['index.html']


def test_site_writes_the_index_entry_and_publishes(tmp_path, monkeypatch):
    """--site: the site dir, with meta.toml, always --publish and
    --verify-links (render is stubbed; its refusals are tested above)."""
    import tomllib
    seen = {}

    def fake(*a, **k):
        seen.update(k)
        return 'PAGE'
    monkeypatch.setattr(R, 'render', fake)
    monkeypatch.setattr(R, 'SITE_DIR', tmp_path / 'site')
    R.main(['--site'])
    assert seen == {'verify_links': True, 'publish': True}
    assert (tmp_path / 'site' / 'index.html').read_text() == 'PAGE'
    meta = tomllib.loads((tmp_path / 'site' / 'meta.toml').read_text())
    assert meta['landing'] == 'index.html' and meta['title']
    with pytest.raises(SystemExit):
        R.main(['--site', '--out', str(tmp_path / 'x')])


def test_real_sidecar_renders(grid_dir, both_tier_state, tmp_path):
    """A sidecar written by tier_diff.strat_summary itself (not the schema
    copy above) fills the dives table."""
    from deep_dive_lib import tier_diff as T
    s = T.strat_summary(copy.deepcopy(both_tier_state))
    root = tmp_path / 'site'
    (root / 'malamar-great-league').mkdir(parents=True)
    (root / 'malamar-great-league' / T.STRAT_SUMMARY_FILE).write_text(
        json.dumps(s))
    page = R.render(grid_dir, root)
    e = s['keys'][R.headline_key(s)]
    row, = _rows(page, 'dives-table')
    assert row[:7] == ['Malamar, Great League', 'PvPoke default', 'bait on',
                       _n(e['cells']), _n(e['n']), _n(e['up']),
                       _n(e['down'])]
    assert e['n'] > 0


@pytest.mark.local_artifacts
def test_example_links_replay_the_printed_scores(grid_dir, sidecar_root):
    import pvpoke_sandbox as S
    from deep_dive_lib.sandbox_cells import SandboxBuildError, preflight
    try:
        preflight()
    except SandboxBuildError as e:
        pytest.skip(str(e))
    page = R.render(grid_dir, sidecar_root, verify_links=True)
    checked = 0
    for pool in POOLS:
        for tag in BAIT_TAGS:
            tid = f'examples-{pool}-{tag}'
            m = re.search(rf'<table[^>]*id="{tid}"[^>]*>(.*?)</table>', page,
                          re.S)
            if not m:
                continue
            for tr in re.findall(r'<tr>(.*?)</tr>', m.group(1), re.S):
                tds = re.findall(r'<td>(.*?)</td>', tr, re.S)
                if not tds:
                    continue
                for col, score_col in ((7, 4), (8, 5)):
                    a = re.search(r'href="([^"]+)"', tds[col])
                    if not a:
                        continue
                    rep = S.verify_url(H.unescape(a.group(1)))
                    assert round(rep['score'][0]) == int(
                        _cell_text(tds[score_col]).replace(',', '')), tr
                    checked += 1
    # 18 of the 20 possible links replay on these grids (MEASURED; the two
    # left out are Mega Master bait-off). Before the S2 follow-up the
    # floor was 10, so a focal PokeSpec forced to bait (16 links) passed.
    assert checked >= 17


def test_showcase_links_sit_under_the_rule_unfolded(grid_dir, sidecar_root,
                                                    monkeypatch):
    """The named battles show both PvPoke links above every fold; a
    battle missing a link, or a Pokemon outside the pool, shows no row."""
    a, b, c = POOLS['great'][:3]
    monkeypatch.setattr(R, 'SHOWCASE', (('great', a, b, (0, 0)),
                                        ('great', b, c, (1, 1)),
                                        ('great', 'no_such_mon', a, (0, 0))))
    grids = R.load_grids(grid_dir)
    (c1, c2), = R.showcase_cells(grids).values()
    assert c1[2] == 0 and c2[2] == G.SCENARIOS.index((1, 1))

    def fake(meta, cells, examples, bait, pvpoke_root=None):
        out = {(e['i'], e['j'], e['k']): {'PP': 'https://x/pp', 'SP': 'https://x/sp'}
               for e in examples}
        out.get(c2, {}).pop('SP', None)
        return out
    monkeypatch.setattr(R, 'example_links', fake)
    monkeypatch.setattr('deep_dive_lib.sandbox_cells.preflight',
                        lambda *a, **k: None)
    page = R.render(grid_dir, sidecar_root, verify_links=True)
    rows = _rows(page, 'showcase')
    assert len(rows) == 1
    ix = {n: k for k, n in enumerate(G.CONFIGS)}
    sc = grids['great', 'on'][1]['score']
    assert rows[0][4:] == [str(int(sc[ix[x], c1[0], c1[1], 0, 0]))
                           for x in ('PP', 'SP')]
    assert page.index('id="showcase"') < page.index('<details')
    assert 'https://x/pp' in page and 'https://x/sp' in page
    # without verified links there is no table at all
    assert 'id="showcase"' not in R.render(grid_dir, sidecar_root)


def test_a_left_out_replay_link_is_explained(grid_dir, sidecar_root,
                                             monkeypatch):
    """A dash in a replay table brings the note; no dash, no note
    (pre-change: a dash with no explanation)."""
    monkeypatch.setattr('deep_dive_lib.sandbox_cells.preflight',
                        lambda *a, **k: None)
    drop = []

    def fake(meta, cells, examples, bait, pvpoke_root=None):
        out = {(e['i'], e['j'], e['k']): {'PP': 'https://x/pp',
                                          'SP': 'https://x/sp'}
               for e in examples}
        if drop and out:
            next(iter(out.values())).pop('PP')
        return out
    monkeypatch.setattr(R, 'example_links', fake)
    assert 'id="no-link-note"' not in R.render(grid_dir, sidecar_root,
                                               verify_links=True)
    drop.append(1)
    page = R.render(grid_dir, sidecar_root, verify_links=True)
    assert page.count('id="no-link-note"') == 1
