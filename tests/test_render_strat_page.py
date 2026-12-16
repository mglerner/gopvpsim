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


def _sidecar(stamps, species, mirror_down, rank1, spearman):
    """A sidecar in tier_diff.strat_summary's schema (one key)."""
    return {
        'version': 1, 'species': species, 'league': 'great', 'shadow': False,
        'cup': None, 'analysisMode': 'pvpoke:pogodives',
        'defaultPolicy': 'pogodives', 'stratSeats': 'both',
        'bakeStamp': dict(stamps), 'nOpponents': 3,
        'noDifference': False,
        'keys': {'0_pvpoke': {
            'strategyKey': '0_pvpoke:pogodives', 'cells': 2700, 'n': 41,
            'up': 3, 'down': 7, 'opponentsDiffer': 2, 'rank1': rank1,
            'rank1Wins': rank1, 'mirrorDown': mirror_down,
            'avgScoreSpearman': spearman}},
    }


@pytest.fixture(scope='module')
def sidecar_root(tmp_path_factory, stamps):
    root = tmp_path_factory.mktemp('site')
    for name, s in (
            ('malamar-great-league',
             _sidecar(stamps, 'Malamar', 2, {'pvpoke': 5, 'pogodives': 9},
                      0.9254)),
            ('azumarill-great-league',
             _sidecar(stamps, 'Azumarill', None,
                      {'pvpoke': 4, 'pogodives': 4}, None))):
        (root / name).mkdir()
        (root / name / 'strat_summary.json').write_text(json.dumps(s))
    return root


@pytest.fixture(scope='module')
def page(grid_dir, sidecar_root):
    return R.render(grid_dir, sidecar_root)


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
    labels = {'SP_vs_PP': 'SP vs PP: the focal plays the strat',
              'SS_vs_PP': 'SS vs PP: both sides play the strat',
              'PS_vs_PP': 'PS vs PP: the opponent plays the strat'}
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
        e = s['keys']['0_pvpoke']
        sp, md = e['avgScoreSpearman'], e['mirrorDown']
        dives.append([f'{s["species"]}, Great League', _n(e['cells']),
                      _n(e['n']), _n(e['up']), _n(e['down']),
                      'yes' if e['rank1']['pvpoke'] != e['rank1']['pogodives']
                      else 'no', '-' if sp is None else f'{sp:.3f}',
                      'no mirror' if md is None else _n(md)])
    exp['dives-table'] = dives
    exp['dives-summary'] = [[
        _n(len(dives)),
        _n(sum(json.loads(p.read_text())['noDifference'] for p in sides)),
        _n(sum(d[5] == 'yes' for d in dives)),
        _n(sum(d[7] not in ('no mirror', '0') for d in dives))]]
    return exp


# ---------------------------------------------------------------- tests
def test_every_table_recomputes_from_the_json(page, grid_dir, sidecar_root):
    exp = _expected(grid_dir, sidecar_root)
    # Non-trivial: the views moved, U1 threw, the examples exist.
    gl = _meta(grid_dir, 'great', 'on')
    assert gl['views']['SP_vs_PP']['all']['changed'] > 0
    assert sum(gl['counters']['SS']['u1_throws']) > 0
    assert len(exp) >= 14 and exp['examples-great-on']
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
    assert codes[:3] == [m['engine'], m['gamemaster'], '2']
    body = re.sub(r'<code>.*?</code>', '', body)
    body = re.sub(r'<table[^>]*id="rules-table".*?</table>', '', body,
                  flags=re.S)
    text = re.sub(r'<[^>]+>', ' ', re.sub(r'(href|id)="[^"]*"', '', body))
    assert re.findall(r'\d', text) == []


def test_stale_grid_stamp_refused(grid_dir, sidecar_root, tmp_path):
    bad = tmp_path / 'grid'
    shutil.copytree(grid_dir, bad)
    js = bad / 'ultra_off.json'
    m = json.loads(js.read_text())
    m['engine'] = 'deadbeef0000'
    js.write_text(json.dumps(m))
    with pytest.raises(R.StratPageError, match='engine'):
        R.render(bad, sidecar_root)
    js.unlink()
    with pytest.raises(R.StratPageError, match='missing'):
        R.render(bad, sidecar_root)


def test_sidecar_from_another_engine_refused(grid_dir, stamps, tmp_path):
    root = tmp_path / 'site'
    (root / 'x-great-league').mkdir(parents=True)
    s = _sidecar(dict(stamps, engine_hash='deadbeef0000'), 'X', 0,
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
    for sid in ('rules', 'gains', 'limits', 'replay', 'methods'):
        assert f'id="{sid}"' in page, sid
    with pytest.raises(R.StratPageError) as e:
        R.render(grid_dir, sidecar_root, _slots_file(tmp_path),
                 verify_links=True, publish=True)
    for k in R.SLOTS:
        assert k in str(e.value)


def test_filled_slots_render_once_each(grid_dir, sidecar_root, tmp_path):
    p = R.render(grid_dir, sidecar_root, _slots_file(
        tmp_path, lambda k: f'Text of {k}.\n\nSecond **para** of {k}.'))
    for k in R.SLOTS:
        blocks = re.findall(rf'<div class="slot" data-slot="{k}">(.*?)</div>',
                            p, re.S)
        assert blocks == [f'<p>Text of {k}.</p>\n<p>Second <strong>para'
                          f'</strong> of {k}.</p>'], k
    assert 'id="decisions"' in p
    with pytest.raises(R.StratPageError, match='needs --verify-links'):
        R.render(grid_dir, sidecar_root, _slots_file(
            tmp_path, lambda k: 'x'), publish=True)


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
    assert row[:5] == ['Malamar, Great League', _n(e['cells']), _n(e['n']),
                       _n(e['up']), _n(e['down'])]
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
    assert checked >= 10
