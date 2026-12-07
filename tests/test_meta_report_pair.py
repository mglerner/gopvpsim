"""scripts/meta_report_pair.js: the meta report's pair card (SPEC sections 2.7-2.10).

The renderers return strings; they are run under node and the HTML / SVG is
parsed here. The engine's pair functions they call (quotableLines,
pairDamage, pairCells, topOnWinSide) are replaced in these tests by
hand-built results of the documented shapes, so every rendered number can be
traced to a known input; the CAP data comes from the real ``cmpPairs`` on
hand-built attack tables. Checked:

* the overlapping CAP histogram: both populations grow up from one axis (no
  bar below it), A filled and B hatched + outlined, the top-200 y-scale in
  "Top 200" mode and the totals with a top-200 sub-rect in "All" mode, the
  top-200 overlap band iff the two top ranges overlap, the mirror's single
  population, the per-bin readouts;
* the shares, tug bar and verdict chips; the quotable line of every kind and
  its clipboard text;
* damage per hit: every number equals its view, break before bulk, the fast
  move first, form-change status ``not_dealt_at_start`` never shown as a
  value, the shadow-boosted label, the narrow-segment key line;
* the shield grid: "!" exactly on SP-rank-1-loses cells, never on a cell
  that was not simulated, "Fresh 1v1" once, rule cards per setting;
* the pair's threshold rows, header, form caveat and footer;
* the real Vegas meta (local_artifacts), once the engine's pair functions
  exist: owner-checked numbers and a sweep of every ordered pair.
"""
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

import numpy as np
import pytest

from tests.conftest import REPO_ROOT, load_script, strip_js

MA = load_script('meta_analysis')
PAIR_JS = REPO_ROOT / 'scripts' / 'meta_report_pair.js'
EXPORT_DIR = REPO_ROOT / 'userdata' / 'meta_export'

pytestmark = pytest.mark.node

HARNESS = r"""
const dir = process.argv[2];
const MR = require(dir + '/meta_report_engine.js');
const MRV = require(dir + '/meta_report_pair.js');
const fs = require('fs');
const job = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const log = [];
for (const [name, src] of Object.entries(job.stubs || {})) {
  const f = new Function('return (' + src + ')')();
  MR[name] = function () { log.push([name].concat(Array.from(arguments).slice(1))); return f.apply(null, arguments); };
}
const model = job.model;
model.cmp = MR.cmpPairs(job.cmp_files);
const ctx = Object.assign({ model, index: job.index, facts: { tag: 'facts' }, summary: job.summary, cfg: job.cfg,
  query: job.query }, { view: job.view });
const out = job.calls.map(c => {
  const view = Object.assign({}, job.view, c.view || {});
  const cx = Object.assign({}, ctx, { view });
  try { return { ok: true, value: MRV[c.fn].apply(null, [cx].concat(c.args || [])) }; }
  catch (e) { return { ok: false, message: e.message }; }
});
process.stdout.write(JSON.stringify({ out, cmp: model.cmp, log }));
"""


@pytest.fixture(scope='module')
def node_pair(tmp_path_factory):
    d = tmp_path_factory.mktemp('pairjs')
    (d / 'harness.js').write_text(HARNESS)
    counter = [0]

    def run(job):
        counter[0] += 1
        jp = d / f'job{counter[0]}.json'
        jp.write_text(json.dumps(job))
        res = subprocess.run(['node', str(d / 'harness.js'), str(PAIR_JS.parent), str(jp)],
                             capture_output=True, text=True, timeout=120)
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
        got = json.loads(res.stdout)
        for o in got['out']:
            assert o['ok'], o
        return got
    return run


# ----------------------------------------------------------------- fixture

def _cmp_file(species, shadow, atk, rank, r1, pd, fc=False):
    return {'header': {'species': species, 'shadow': shadow, 'slug': species.lower(), 'focal': {'form_change': fc},
                       'references': [{'name': 'sp_rank_1', 'row': r1}, {'name': 'pvpoke_default', 'row': pd}]},
            'spreads': {'raw_atk': [float(v) for v in atk], 'sp_rank': [int(r) for r in rank]}}


def _cmp_files():
    """Cramorant (260 spreads, so its top 200 is a strict subset) overlaps
    Bb (Shadow) (150) in pre-shadow Attack; Cc (40) overlaps neither."""
    rng = np.random.default_rng(3)
    out = []
    for k, (sp, sh, n, lo, hi, fc) in enumerate([('Cramorant', False, 260, 100, 112, True),
                                                 ('Bb', True, 150, 108, 118, False),
                                                 ('Cc', False, 40, 130, 131, False)]):
        atk = np.round(rng.uniform(lo, hi, n) * 8) / 8
        rank = rng.permutation(n) + 1
        out.append(_cmp_file(sp, sh, atk, rank, int(np.argmin(rank)), 5, fc))
    return out


NAMES = ['Cramorant', 'Bb (Shadow)', 'Cc']
INDEX = {'mons': [
    {'i': 0, 'name': 'Cramorant', 'short': 'Cramorant', 'species': 'Cramorant', 'shadow': False, 'key': 'cramorant',
     'fi': 0, 'types': ['flying', 'water'], 'form_change': True, 'moveset_label': 'PECK / DIVE, SURF'},
    {'i': 1, 'name': 'Bb (Shadow)', 'short': 'Bb (S)', 'species': 'Bb', 'shadow': True, 'key': 'bb_shadow',
     'fi': 1, 'types': ['ground'], 'form_change': False, 'moveset_label': 'MUD_SHOT / EARTHQUAKE'},
    {'i': 2, 'name': 'Cc', 'short': 'Cc', 'species': 'Cc', 'shadow': False, 'key': 'cc',
     'fi': 2, 'types': ['fairy'], 'form_change': False, 'moveset_label': 'X / Y'}]}
REFS = [([0, 15, 14], [4, 15, 13]), ([1, 14, 15], [2, 13, 12]), ([0, 0, 15], [3, 3, 3])]


OPP_MS = [['PECK', ['SURF', 'FLY']], ['MUD_SHOT', ['EARTHQUAKE']], ['X', ['Y']]]   # each Pokemon as an opponent


def _files():
    return [{'core': {'header': {'tag': k, 'moveset': {'index': 1 if k == 2 else 0, 'label': INDEX['mons'][k]['moveset_label']},
                                 'opponents': [{'name': n, 'variant': None, 'moveset': ms} for n, ms in zip(NAMES, OPP_MS)],
                                 'references': [{'name': 'sp_rank_1', 'ivs': r1, 'row': 1},
                                                {'name': 'pvpoke_default', 'ivs': pd, 'row': 2}]}}}
            for k, (r1, pd) in enumerate(REFS)]


def _entry(view, att, dfn, move, kind, status=None, turns=2, typ='ground'):
    return {'view': view, 'attacker': att, 'defender': dfn, 'move': move, 'kind': kind, 'turns': turns, 'type': typ,
            'form_change_status': status}


ENTRIES = [_entry('break', 0, 1, 'PECK', 'fast', 'starting_form', typ='flying'),
           _entry('bulk', 0, 1, 'PECK', 'fast', 'starting_form', typ='flying'),
           _entry('break', 0, 1, 'SURF', 'charged', 'not_dealt_at_start', typ='water'),
           _entry('break', 1, 0, 'MUD_SHOT', 'fast'),
           _entry('bulk', 1, 0, 'EARTHQUAKE', 'charged')]


def _view(view, entry, segs, steps, r1, pd, setting='pvpoke'):
    return {'view': view, 'entry': entry, 'setting': setting, 'other': 'rank1' if setting == 'pvpoke' else 'pvpoke',
            'steps': steps, 'segments': [{'d': d, 'n_top': k} for d, k in segs], 'sp_rank_1': r1, 'pvpoke_default': pd,
            'split': sum(1 for _, k in segs if k) > 1}


def _step(k, d_from, d_to, mn, reach, other=None):
    return {'k': k, 'd_from': d_from, 'd_to': d_to, 'min': mn, 'reach': reach, 'other': other}


# A's cards list the charged move first and the bulk view first: the card
# must still show the fast move first and the break view first.
PAIR_DAMAGE = {
    'ab': [{'move': 'SURF', 'kind': 'charged', 'views': [_view('break', 2, [(29, 100), (30, 100)],
                                                               [_step(1, 29, 30, 120.57, 100)], 29, 30)]},
           {'move': 'PECK', 'kind': 'fast', 'views': [
               _view('bulk', 1, [(3, 0), (4, 200)], [_step(1, 3, 4, 98.3, 200)], 4, 4),   # no top spread below
               _view('break', 0, [(3, 171), (4, 29)], [_step(1, 3, 4, 121.4927, 29)], 3, 3)]}],
    'ba': [{'move': 'MUD_SHOT', 'kind': 'fast', 'views': [
               _view('break', 3, [(2, 182), (3, 18), (4, 0)], [_step(1, 2, 3, 103.68, 18, {'min': 105.03, 'reach': 0}),
                                                               _step(2, 3, 4, 107.5, 0)], 2, None)]},
           {'move': 'EARTHQUAKE', 'kind': 'charged', 'views': [
               _view('bulk', 4, [(50, 150), (49, 50)], [_step(1, 50, 49, 120.08, 50, {'min': 118.7, 'reach': 120})], 50, 49)]}]}

MODES4 = ('pvpoke', 'pvpoke:nobait', 'rank1', 'rank1:nobait')


def _cell(opp, scen, r1, pd):
    return {'opponent': opp, 'scenario': scen,
            'modes': {m: {'ref_scores': {'sp_rank_1': r1[m.split(':')[0]], 'pvpoke_default': pd}} for m in MODES4}}


def _row(cell, baits, stat, t, correct, direction=1, cmp=None):
    rec = {'focal_baits': bool(baits), 'stat': stat, 'direction': direction, 'modes': ['pvpoke', 'rank1'],
           'thresholds': t, 'correct': correct, 'n': 4096}
    if stat == 'atk':
        rec['cmp'] = cmp
    return {'cell': cell, 'rec': rec, 'baits': baits}


A_ROW = _row(_cell('Bb (Shadow)', '0v0', {'pvpoke': 450, 'rank1': 450}, 520), None, 'atk', [103.68, 105.03],
             [4000, 3990], cmp='both')
B_ROW = _row(_cell('Cramorant', '1v0', {'pvpoke': 600, 'rank1': 610}, None), True, 'def', [90.5, 91.25],
             [4096, 4090], direction=-1)
B_LOSS_ROW = _row(_cell('Cramorant', '1v1', {'pvpoke': 400, 'rank1': 420}, 410), False, 'hp', [130.0, 131.0],
                  [4050, 4060], direction=1)


def _scell(scen, baseline='tie', a_rows=(), b_rows=(), a_class='none', b_class='none', simulated=True):
    return {'scen': scen, 'baseline': baseline, 'a_rows': list(a_rows), 'b_rows': list(b_rows),
            'a_class': a_class, 'b_class': b_class, 'simulated': simulated, 'b_simulated': b_class != 'nosim',
            'seat_checked': simulated and b_class != 'nosim'}


PAIR_CELLS = [_scell('0v0', 'A', [A_ROW], [], 'loss'),
              _scell('0v1', 'seat', [], [B_ROW], 'none', 'win'),
              _scell('0v2', 'B'),
              _scell('1v0'),
              _scell('1v1', 'B', [], [B_LOSS_ROW], 'none', 'loss'),
              _scell('1v2'),
              _scell('2v0'),
              _scell('2v1', None),
              _scell('2v2', None, [], [], 'loss', 'nosim', simulated=False)]   # never drawn as a loss


def _finding(fi, focal, opp, stat, t, scen, highlight, cmp=None, direction=1, rank1='win'):
    return {'focal': focal, 'focal_index': fi, 'opponent': opp, 'opponent_index': NAMES.index(opp), 'stat': stat,
            'direction': direction, 'thresholds': t, 'cmp': cmp, 'scenarios': scen,
            'rank1': 'loss' if highlight else rank1, 'rank1_outcomes': ['loss', 'loss'] if highlight else [rank1, rank1],
            'highlight': highlight, 'win_lo': [10, 100], 'win_hi': [20, 100]}


SUMMARY = {'findings': [
    _finding(0, 'Cramorant', 'Bb (Shadow)', 'atk', [103.68, 105.03], ['0v0', '1v0'], True, cmp='both'),
    _finding(1, 'Bb (Shadow)', 'Cramorant', 'def', [90.5, 91.25], ['1v0'], False, direction=-1),
    _finding(2, 'Cc', 'Cramorant', 'atk', [99.0, 99.0], ['0v0'], False),            # another pair
    _finding(0, 'Cramorant', 'Cc', 'hp', [150.0, 150.0], ['2v2'], False)]}           # another pair

STUBS = {
    'pairDamage': 'function () { return %s; }' % json.dumps(PAIR_DAMAGE),
    'pairCells': 'function () { return %s; }' % json.dumps(PAIR_CELLS),
    # encodes which focal's core and which setting it was asked about
    'topOnWinSide': 'function (core, rec, si) { return 30 + 10 * core.header.tag + si; }',
    'quotableLines': 'function () { return []; }',
}
CFG = {'moveNames': {'PECK': 'Peck', 'MUD_SHOT': 'Mud Shot', 'DIVE': 'Dive', 'SURF': 'Surf', 'FLY': 'Fly'},
       'metas': [{'id': 'vegas', 'title': 'Vegas day 2', 'league': 'great'}]}


def _job(calls, view=None, stubs=None, model=None, summary=SUMMARY):
    m = {'league': 'great', 'files': _files(), 'report': {'stamps': {'engine_hash': 'e0', 'gamemaster_hash': 'g0'}},
         'damage': {'top_n': 200, 'pokemon': [{'shadow': sh, 'opponent_moveset': ms}
                                              for sh, ms in zip((False, True, False), OPP_MS)],
                    'entries': ENTRIES}}
    m.update(model or {})
    return {'cmp_files': _cmp_files(), 'model': m, 'index': INDEX, 'summary': summary, 'cfg': CFG,
            'query': {'meta': 'vegas'}, 'stubs': dict(STUBS, **(stubs or {})),
            'view': dict({'pair': [0, 1], 'cell': None, 'setting': 'pvpoke', 'hist': None}, **(view or {})),
            'calls': calls}


# ----------------------------------------------------------------- parsing

class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def text_of(html):
    p = _Text()
    p.feed(html)
    return re.sub(r'\s+', ' ', ' '.join(p.parts))


def charts(html):
    """{'w': Element, 'n': Element}: the two chart layouts, parsed as XML."""
    out = {}
    for m in re.finditer(r'<svg class="pc-chart pc-chart-(\w)".*?</svg>', html, re.S):
        out[m.group(1)] = ET.fromstring(m.group(0))
    return out


def rects(svg, cls):
    return [r for r in svg.iter('rect') if r.get('class') == cls]


def section(html, hid):
    """The <section> whose aria-labelledby is ``hid`` (a pc-blk section holds no other section)."""
    i = html.index(f'aria-labelledby="{hid}"')
    return html[i:html.index('</section>', i)]


def pct(k, n):
    return MA.display_pct(k, n) + '%'


BAD = re.compile(r'NaN|undefined|Infinity|\[object')


def _clean(html):
    assert not BAD.search(html), BAD.search(html)
    for bad in ('holds at any point', 'mid-game', 'holds mid'):
        assert bad not in html.lower()


# --------------------------------------------------------------- the chart

def _check_chart(svg, cmp, a, b, hist):
    """Every bar grows up from the axis; counts and y-scale as specified."""
    n = len(cmp['pokemon'])
    p = cmp['pairs'][a * n + b]
    bins = p['bins']
    ax = float(svg.get('data-axis-y'))
    line = [ln for ln in svg.iter('line') if ln.get('class') == 'pc-ax' and ln.get('y1') == ln.get('y2')]
    assert len(line) == 1 and float(line[0].get('y1')) == ax
    # bars are the svg's own rects (the direct labels' swatches sit in a <g>)
    plot = [r for r in svg.findall('rect') if (r.get('class') or '').startswith('pc-b')]
    assert plot, 'no bars drawn'
    for r in plot:                                                  # no bar below the axis (no mirrored chart)
        assert float(r.get('y')) + float(r.get('height')) <= ax + 1e-6
    mirror = a == b
    tops = bins['a_top'] + ([] if mirror else bins['b_top'])
    alls = bins['a'] + ([] if mirror else bins['b'])
    ymax = max(1, max(tops if hist == 'top' else alls))
    ytext = [t.text for t in svg.iter('text') if t.get('text-anchor') == 'end' and t.text and t.text.isdigit()]
    assert str(ymax) in ytext
    ph = ax - min(float(r.get('y')) for r in plot)
    h = {c: sorted((float(r.get('x')), float(r.get('height')) / ph * ymax) for r in plot if r.get('class') == c)
         for c in ('pc-ba', 'pc-bal', 'pc-bb', 'pc-bbl', 'pc-be')}
    tol = 0.02 * ymax / ph

    def counts(cls):
        return [round(v, 6) for _, v in h[cls]]
    assert counts('pc-ba') == pytest.approx([c for c in bins['a_top'] if c], abs=tol)
    if hist == 'all':
        rest = [a_ - t for a_, t in zip(bins['a'], bins['a_top']) if a_ > t]
        assert counts('pc-bal') == pytest.approx(rest, abs=tol)
    else:
        assert not h['pc-bal'] and not h['pc-bbl']
    if mirror:
        assert not h['pc-bb'] and not h['pc-be']
    else:
        assert counts('pc-bb') == pytest.approx([c for c in bins['b_top'] if c], abs=tol)
        shown = bins['b'] if hist == 'all' else bins['b_top']
        assert counts('pc-be') == pytest.approx([c for c in shown if c], abs=tol)   # the outline: B's whole bar
        if hist == 'all':
            rest = [b_ - t for b_, t in zip(bins['b'], bins['b_top']) if b_ > t]
            assert counts('pc-bbl') == pytest.approx(rest, abs=tol)
        for r in plot:
            if r.get('class') == 'pc-bb':
                assert r.get('fill', '').startswith('url(#pc-hd-')  # hatched, not filled
    # tap targets: one per bin, left to right, each with its readout
    hits = rects(svg, 'pc-hit')
    assert [int(r.get('data-bin')) for r in hits] == list(range(bins['n']))
    xs = [float(r.get('x')) for r in hits]
    assert xs == sorted(xs)
    return hits


def _check_chart_layout(svg, mirror):
    """No collisions: B's marker heads sit in their own row above B's marker
    labels (11 px text, so a label's top is its baseline - 9), and no direct
    label (swatch + name, 6.5 px a character) spans one of A's marker lines,
    which cross the label row, unless the plot has no such spot for it (then
    the label keeps its place over its bar: a known, flagged limit, seen on
    the narrow mirror chart of a long name)."""
    cls = lambda e: e.get('class', '').split()
    ax = float(svg.get('data-axis-y'))
    axis = next(e for e in svg.iter('line') if 'pc-ax' in cls(e) and e.get('y1') == e.get('y2') == svg.get('data-axis-y'))
    left, right = float(axis.get('x1')), float(axis.get('x2'))
    a_lines = [float(e.get('x1')) for e in svg.iter('line') if 'pc-ma' in cls(e)]
    assert len(a_lines) == 2
    clear = lambda x0, x1: not any(x0 - 3 < m < x1 + 3 for m in a_lines)
    placed = 0
    for g in svg.iter('g'):
        if 'pc-dl' in cls(g):
            x0 = float(g.find('rect').get('x'))
            x1 = float(g.find('text').get('x')) + 6.5 * len(g.find('text').text)
            room = any(clear(x, x + x1 - x0) for x in np.arange(left, right - (x1 - x0) + 0.5, 0.5))
            assert clear(x0, x1) or not room, (g.find('text').text, x0, x1, a_lines)
            placed += clear(x0, x1)
    if mirror:
        return placed
    heads = []
    for e in svg.iter():
        if 'pc-mb' in cls(e) and 'pc-mh' in cls(e):
            heads += [float(pt.split(',')[1]) for pt in re.findall(r'[\d.]+,[\d.]+', e.get('d'))]
        elif 'pc-mb' in cls(e) and 'pc-mr' in cls(e):
            heads.append(float(e.get('cy')) + float(e.get('r')))
    b_labels = [float(t.get('y')) for t in svg.iter('text') if 'pc-ml' in cls(t) and float(t.get('y')) > ax]
    assert len(heads) >= 2 and len(b_labels) == 2
    assert max(heads) < min(b_labels) - 9, (heads, b_labels)
    return placed


def test_chart_both_populations_grow_up_from_one_axis(node_pair):
    calls = [{'fn': 'renderCmpChart', 'args': [a, b, hist]}
             for a, b in [(0, 1), (1, 0), (0, 2), (1, 1)] for hist in ('top', 'all')]
    got = node_pair(_job(calls))
    cmp = got['cmp']
    T = cmp['top_n']
    # non-triviality: Cramorant's top 200 is a strict subset; the pair (0, 1) overlaps, (0, 2) does not
    assert cmp['pokemon'][0]['n'] > T and cmp['pokemon'][0]['top_n'] == T
    placed = 0
    for (a, b, hist), res in zip([(c['args'][0], c['args'][1], c['args'][2]) for c in calls], got['out']):
        html = res['value']
        _clean(html)
        svgs = charts(html)
        assert set(svgs) == {'w', 'n'}
        A, B = cmp['pokemon'][a], cmp['pokemon'][b]
        lo, hi = max(A['top_min'], B['top_min']), min(A['top_max'], B['top_max'])
        for v, svg in svgs.items():
            hits = _check_chart(svg, cmp, a, b, hist)
            band = rects(svg, 'pc-ovl')
            texts = [t.text for t in svg.iter('text')]
            if hi >= lo:
                assert len(band) == 1
                assert ('top-200 overlap: IVs decide' if v == 'w' else 'overlap') in texts
            else:
                assert not band and f'no top-{T} overlap' in texts
            # direct labels
            if a == b:
                assert f'{NAMES[a]} (both copies)' in texts
            else:
                assert NAMES[a] in texts and NAMES[b] in texts
            # markers: SP rank 1 and default per side (A only in a mirror), labeled with their values
            marks = [t for t in texts if t and (' SP rank 1 ' in t or ' default ' in t)]
            assert len(marks) == (2 if a == b else 4)
            assert f"{NAMES[a]} SP rank 1 {MA.display_fixed(A['sp_rank_1'])}" in marks
            placed += _check_chart_layout(svg, a == b)
            # a readout names both sides' counts of the bin
            k = max(range(len(hits)), key=lambda i: cmp['pairs'][a * 3 + b]['bins']['a_top'][i])
            bn = cmp['pairs'][a * 3 + b]['bins']
            assert f"{NAMES[a]} {bn['a_top'][k]} of top {T} ({bn['a'][k]} of {A['n']})" in hits[k].get('data-readout')
            assert hits[k].find('title').text == hits[k].get('data-readout')
        # the toggle
        assert f'aria-checked="true" data-hist="{hist}"' in html
        assert html.count('role="radio"') == 2 and 'role="radiogroup"' in html
        assert ('Strong: top 200 by SP' in html) == (hist == 'all')
    assert placed >= 24                       # of 28 direct labels (26 today): all but the narrow long-name mirror clear A's lines


def test_chart_refuses_an_unknown_population(node_pair):
    with pytest.raises(AssertionError, match='hist must be'):
        node_pair(_job([{'fn': 'renderCmpChart', 'args': [0, 1, 'mirrored']}]))


# ------------------------------------------------- shares, chips, quotable

def test_cmp_block_shares_tug_and_chips(node_pair):
    got = node_pair(_job([{'fn': 'renderPairCard'}]))
    html = got['out'][0]['value']
    _clean(html)
    cmp = got['cmp']
    p, q = cmp['pairs'][0 * 3 + 1], cmp['pairs'][1 * 3 + 0]
    t, N = p['top'], p['top']['n_pairs']
    assert 0 < t['pairs_first'] < N and t['pairs_tie'] > 0          # a real race, with ties
    blk = text_of(section(html, 'pc-cmp-h'))
    for k, cap in [(t['pairs_first'], 'Cramorant wins CAP'), (t['pairs_tie'], 'exact tie'),
                   (q['top']['pairs_first'], 'Bb (Shadow) wins CAP')]:
        assert f'{MA.display_pct(k, N)} % {cap}' in blk
    assert t['pairs_first'] + t['pairs_tie'] + q['top']['pairs_first'] == N
    A, B = cmp['pokemon'][0], cmp['pokemon'][1]
    verdict = {'wins': 'Cramorant wins CAP', 'loses': 'Bb (Shadow) wins CAP', 'ties': 'exact tie'}
    assert (f"SP rank 1 vs SP rank 1: {verdict[p['rank1_vs_rank1']]} "
            f"({MA.display_fixed(A['sp_rank_1'])} vs {MA.display_fixed(B['sp_rank_1'])})") in blk
    assert f"PvPoke default vs default: {verdict[p['default_vs_default']]}" in blk
    all_ = f"All {A['n']} x {B['n']}: {pct(p['pairs_first'], p['n_pairs'])} / {pct(q['pairs_first'], q['n_pairs'])}"
    assert all_ in blk
    # tug bar: one segment per non-empty share, flex = the count, text inside only when >= 14% wide
    tug = re.search(r'<div class="pc-tug".*?</div></div>', html, re.S).group(0)
    segs = re.findall(r'<div class="pc-(\w)" style="flex:(\d+) 1 0">([^<]*)</div>', tug)
    assert [(c, int(k)) for c, k, _ in segs] == [('a', t['pairs_first']), ('t', t['pairs_tie']),
                                                 ('b', q['top']['pairs_first'])]
    for c, k, label in segs:
        assert bool(label) == (100 * int(k) >= 14 * N)


QUOTES = [
    ([{'kind': 'cmp', 'nums': {'x': 1, 'y': 0, 'p_first': 123, 'p_tie': 7, 'n_pairs': 200, 'r1': 'loses'}},
      {'kind': 'step', 'nums': {'entry': 3, 'k': 1, 'reach': 18, 'below': 182, 'd0': 2, 'd1': 3, 'min': 103.68}}],
     ['Charged-move tie: Bb (Shadow) wins CAP in 61.5% of top-200 x top-200 pairings (exact ties 3.5%); '
      'SP rank 1 vs SP rank 1: Cramorant wins CAP.',
      "Bb (Shadow)'s Mud Shot does 3 instead of 2 per hit to Cramorant at effective Attack >= 103.68: "
      '18 of its top 200 (vs PvPoke-default Cramorant).']),
    ([{'kind': 'cmp_mirror', 'nums': {'p_first': 90, 'p_tie': 20, 'n_pairs': 200}},
      {'kind': 'step', 'nums': {'entry': 4, 'k': 1, 'reach': 50, 'below': 150, 'd0': 50, 'd1': 49, 'min': 120.08}}],
     ['Mirror: either copy wins CAP in 45.0% of top-200 x top-200 pairings, exact ties 10.0%.',
      'Cramorant takes 49 instead of 50 per Earthquake from Bb (Shadow) at Defense >= 120.08: '
      '50 of its top 200 (vs PvPoke-default Bb (Shadow)).']),
    ([{'kind': 'cmp_settled', 'nums': {'x': 2, 'y': 0, 'lo': 130.0, 'hi': 131.0, 'lo2': 100.125, 'hi2': 111.875}},
      {'kind': 'rule', 'nums': {'f': 0, 'o': 1, 'scenario': '1v0', 'stat': 'atk', 'direction': 1, 't': 103.68,
                                't2': 105.03, 'cmp': 'both', 'r1_loses': True, 'baits': None}}],
     ['Cc wins CAP in every top-200 x top-200 pairing (pre-shadow Attack 130.00-131.00 vs 100.13-111.88).',
      "Fresh 1v1, Cramorant 1 shield, Bb (Shadow) 0: Cramorant wins at pre-shadow Attack >= 103.68 "
      "vs PvPoke-default Bb (Shadow) (105.03 vs SP-rank-1-IV Bb (Shadow)), the first Attack above Bb (Shadow)'s (CAP); "
      'SP rank 1 Cramorant loses it.']),
]


@pytest.mark.parametrize('case', range(len(QUOTES)))
def test_quotable_lines_render_each_kind_and_the_clipboard_text(node_pair, case):
    lines, want = QUOTES[case]
    got = node_pair(_job([{'fn': 'renderPairCard'}, {'fn': 'renderPairCard', 'view': {'setting': 'rank1'}}],
                         stubs={'quotableLines': 'function () { return %s; }' % json.dumps(lines)}))
    html = got['out'][0]['value']
    _clean(html)
    say = re.search(r'<div class="pc-say">.*?</button></div></div>', html, re.S).group(0)
    assert re.findall(r'<p class="pc-(?:line|also)">([^<]*)</p>', say) == [
        w.replace('&', '&amp;').replace("'", '&#39;').replace('>', '&gt;') for w in want]
    clip = re.search(r'data-quote="([^"]*)"', say).group(1).replace('&#39;', "'").replace('&gt;', '>')
    assert clip == ' '.join(want) + ' (Vegas day 2, Great League; simulated; pogodives meta report)'
    assert 'data-action="copy-line"' in say
    # quotableLines gets (facts, a, b, setting) and follows the switch
    calls = [c for c in got['log'] if c[0] == 'quotableLines']
    assert calls == [['quotableLines', {'tag': 'facts'}, 0, 1, 'pvpoke'], ['quotableLines', {'tag': 'facts'}, 0, 1, 'rank1']]
    if lines[1]['kind'] == 'step':
        assert 'vs SP-rank-1-IV' in text_of(got['out'][1]['value'].split('pc-say')[1].split('</div></div>')[0])


def test_no_quotable_block_without_lines(node_pair):
    html = node_pair(_job([{'fn': 'renderPairCard'}]))['out'][0]['value']
    assert 'pc-say' not in html and 'data-action="copy-line"' not in html


# -------------------------------------------------------------- damage

def test_damage_numbers_equal_the_views(node_pair):
    got = node_pair(_job([{'fn': 'renderDamage', 'args': [0, 1]},
                          {'fn': 'renderDamage', 'args': [0, 0]},
                          {'fn': 'renderDamage', 'args': [0, 1], 'view': {'setting': 'rank1'}}]))
    html, mirror, r1 = (o['value'] for o in got['out'])
    _clean(html)
    t = text_of(html)
    assert 'Per-hit damage from stats at the start of battle (no buffs or debuffs); not a simulated battle.' in t
    cols = re.split(r'<div class="pc-dcol ', html)[1:]
    assert len(cols) == 2 and text_of(cols[0]).startswith('a"> Cramorant hits Bb (Shadow)') is False
    assert 'Cramorant hits Bb (Shadow)' in text_of(cols[0]) and 'Bb (Shadow) hits Cramorant' in text_of(cols[1])
    a = text_of(cols[0])
    # fast move first although its card came second; break view before bulk
    assert a.index('Peck') < a.index('Surf')
    assert a.index("Cramorant's IVs vary") < a.index("Bb (Shadow)'s IVs vary")
    # each view names the moveset it uses: the dive moveset (break), the opponent moveset (bulk)
    assert "Cramorant's IVs vary (vs PvPoke-default Bb (Shadow); Cramorant's dive moveset Peck / Dive, Surf)" in a
    assert 'does 4 instead of 3 at effective Attack >= 121.49: 29 of top 200' in a
    assert '(vs SP-rank-1-IV Bb (Shadow): no step from 3 to 4)' in a
    assert 'SP rank 1 (0/15/14): 3 . PvPoke default (4/15/13): 3' in a
    assert ("Bb (Shadow)'s IVs vary (vs PvPoke-default Cramorant; Cramorant's moveset as an opponent Peck / Surf, Fly) "
            "All 200 top-200 spreads: 4 per hit taken.") in a
    assert 'SP rank 1 (1/14/15): 4 . PvPoke default (2/13/12): 4' in a
    assert 'takes 4 instead of 3' not in a and '98.30' not in a     # a step with no top spread on one side
    # segments: wide ones labeled inside, narrow ones (< 20%) in the key line
    assert '>3 dmg . 171<' in cols[0] and '<p class="pc-segkey">4 dmg . 29</p>' in cols[0]
    assert re.findall(r'class="pc-s\d" style="flex:(\d+) 1 0"', cols[0])[:2] == ['171', '29']
    # not_dealt_at_start: no value of that move anywhere, the summary says so
    assert 'Surf not shown (tap)' in a and 'Not shown: with a form change' in a
    assert '29 dmg' not in a and '120.57' not in a
    b = text_of(cols[1])
    assert 'does 3 instead of 2 at effective Attack (shadow-boosted) >= 103.68: 18 of top 200 (vs SP-rank-1-IV Cramorant: 105.03, 0/200)' in b
    assert 'PvPoke default (2/13/12): not in the export' in b
    assert 'does 4 instead of 3' not in b and '107.50' not in b       # no top spread reaches it
    assert "Earthquake 49-50 per hit (Cramorant's IVs vary) (tap)" in b                     # whose spreads the range spans
    assert 'takes 49 instead of 50 at Defense >= 120.08: 50 of top 200 (vs SP-rank-1-IV Bb (Shadow): 118.70, 120/200)' in b
    # every rendered damage number is one of the views'
    nums = {d for side in PAIR_DAMAGE.values() for mc in side for v in mc['views'] for d in
            [s['d'] for s in v['segments']] + [v['sp_rank_1'], v['pvpoke_default']] if d is not None}
    assert {int(x) for x in re.findall(r'(\d+) dmg', html)} <= nums
    # the honesty pins: breakpoints say effective Attack, never a bare "Attack >="
    assert not re.search(r'(?<!effective )(?<!pre-shadow )Attack (\(shadow-boosted\) )?&gt;=', html)
    # the mirror has one column; pairDamage gets the setting of the switch
    assert len(re.split(r'<div class="pc-dcol ', mirror)) == 2
    assert [c[3] for c in got['log'] if c[0] == 'pairDamage'] == ['pvpoke', 'pvpoke', 'rank1']
    assert 'vs SP-rank-1-IV Bb (Shadow)' in text_of(r1)


def test_damage_unavailable_without_damage_data(node_pair):
    got = node_pair(_job([{'fn': 'renderDamage', 'args': [0, 1]}], model={'damage': None, 'damageError': 'no table'}))
    assert 'Damage steps unavailable: no table' in got['out'][0]['value']
    assert not [c for c in got['log'] if c[0] == 'pairDamage']


# ---------------------------------------------------------- shield grid

def _sgrid_cells(html):
    return re.findall(r'<button type="button" class="([^"]*)" data-pair="0,1" data-cell="(\dv\d)" aria-pressed="(\w+)" '
                      r'aria-label="([^"]*)">(.*?)</button>', html)


def test_shield_grid_marks_and_rule_cards(node_pair):
    got = node_pair(_job([{'fn': 'renderShieldGrid', 'args': [0, 1, '0v0']},
                          {'fn': 'renderShieldGrid', 'args': [0, 1, '0v0'], 'view': {'setting': 'rank1'}},
                          {'fn': 'renderShieldGrid', 'args': [0, 1, '0v1']},
                          {'fn': 'renderShieldGrid', 'args': [0, 1, '2v2']},
                          {'fn': 'renderShieldGrid', 'args': [0, 1, None]}]))
    pv, rk, b01, ns, none = (o['value'] for o in got['out'])
    for h in (pv, rk, b01, ns, none):
        _clean(h)
        assert text_of(h).count('Fresh 1v1') == 1
    cells = _sgrid_cells(pv)
    assert [c[1] for c in cells] == [f'{i}v{j}' for i in range(3) for j in range(3)]
    by = {c['scen']: c for c in PAIR_CELLS}
    for cls, scen, pressed, label, inner in cells:
        c = by[scen]
        loss = c['simulated'] and 'loss' in (c['a_class'], c['b_class'])
        assert ('pc-r1l' in cls.split()) == loss, scen
        assert ('<b>!</b>' in inner) == loss, scen
        assert ('pc-dec' in cls.split()) == bool(c['a_rows'] or c['b_rows'])
        assert ("A's IVs" in inner) == bool(c['a_rows']) and ("B's IVs" in inner) == bool(c['b_rows'])
        assert (pressed == 'true') == (scen == '0v0')
        assert ('pc-nosim' in cls.split()) == (not c['simulated'])
    words = {scen: text_of(label) for _, scen, _, label, _ in cells}
    assert words['0v0'].startswith('Cramorant 0 shields, Bb (Shadow) 0 shields: Cramorant wins')
    assert 'SP rank 1 Cramorant loses' in words['0v0']
    assert 'depends on seat' in words['0v1'] and 'Bb (Shadow) wins' in words['0v2'] and ': tie' in words['1v0']
    assert 'no score' in words['2v1'] and 'not simulated' in words['2v2'] and 'loses' not in words['2v2']
    assert sum('loses' in w for w in words.values()) == 2           # two "!" cells, as the classes say
    t = text_of(pv)
    assert "Rows: Cramorant's shields. Columns: Bb (Shadow)'s shields." in t
    assert ('Cramorant wins at pre-shadow Attack >= 103.68 vs PvPoke-default Bb (Shadow) '
            '(105.03 vs SP-rank-1-IV Bb (Shadow))') in t
    assert 'Sorts 4000 of 4096 spreads correctly (97.7%; best single-stat split)' in t
    assert 'Top 200 on the winning side: 30 of 200' in t                    # focal A's core, setting index 0
    assert 'SP rank 1 (0/15/14): 450 (loss) . PvPoke default (4/15/13): 520 (win)' in t
    assert 'with or without baiting' in t and 'SP rank 1 Cramorant loses' in t
    assert '<span class="pc-tg pc-cmp">CAP</span>' in pv and 'pc-rule pc-r1loss' in pv
    tr = text_of(rk)
    assert ('Cramorant wins at pre-shadow Attack >= 105.03 vs SP-rank-1-IV Bb (Shadow) '
            '(103.68 vs PvPoke-default Bb (Shadow))') in tr
    assert 'Sorts 3990 of 4096' in tr and 'Top 200 on the winning side: 31 of 200' in tr
    # the caption names both movesets: A's dive moveset, B's moveset as A's opponent
    assert ('Each cell: PvPoke-default Cramorant (Peck / Dive, Surf) vs SP-rank-1-IV Bb (Shadow) (Mud Shot / Earthquake); '
            '"depends on seat" when Bb (Shadow)\'s own simulations (the same matchup) disagree.') in tr
    tb = text_of(b01)
    assert 'Bb (Shadow) wins at Defense <= 90.50 vs PvPoke-default Cramorant (91.25 vs SP-rank-1-IV Cramorant)' in tb
    assert 'Top 200 on the winning side: 40 of 200' in tb and 'Bb (Shadow) baits' in tb   # focal B's core
    assert 'SP rank 1 (1/14/15): 600 (win) . PvPoke default (2/13/12): not in the export' in tb
    assert 'pc-r1loss' not in b01.split('pc-sdetail')[1] and 'pc-cmp' not in b01
    assert "Not simulated: Bb (Shadow) is not in Cramorant's opponent pool." in ns
    assert 'Tap a cell for its rules.' in none and 'pc-rule' not in none
    assert [c[3] for c in got['log'] if c[0] == 'pairCells'] == ['pvpoke', 'rank1', 'pvpoke', 'pvpoke', 'pvpoke']


def test_shield_caption_when_the_two_files_hold_different_matchups(node_pair):
    """With different movesets (or the rank1 setting) B's file is a different
    matchup: pairCells never says 'seat' and the caption says the files are
    not compared (no "depends on seat")."""
    cells = [dict(c, seat_checked=False, baseline='B' if c['baseline'] == 'seat' else c['baseline']) for c in PAIR_CELLS]
    got = node_pair(_job([{'fn': 'renderShieldGrid', 'args': [0, 1, None]}],
                         stubs={'pairCells': 'function () { return %s; }' % json.dumps(cells)}))
    t = text_of(got['out'][0]['value'])
    assert ("Each cell: PvPoke-default Cramorant (Peck / Dive, Surf) vs PvPoke-default Bb (Shadow) (Mud Shot / Earthquake); "
            "Bb (Shadow)'s own simulations are a different matchup here and are not compared.") in t
    assert 'depends on seat' not in t


def test_shield_grid_waits_for_the_report(node_pair):
    got = node_pair(_job([{'fn': 'renderShieldGrid', 'args': [0, 1, None]}], model={'report': None}))
    h = got['out'][0]['value']
    assert 'aria-busy="true"' in h and text_of(h).count('Fresh 1v1') == 1 and 'pc-scell' not in h
    assert not got['log']


# ------------------------------------------------------------ the card

def test_pair_card_header_caveat_rules_and_footer(node_pair):
    got = node_pair(_job([{'fn': 'renderPairCard'},
                          {'fn': 'renderPairCard', 'view': {'pair': [2, 2]}},
                          {'fn': 'renderPairCard', 'view': {'pair': [0, None]}},
                          {'fn': 'renderPairCard', 'view': {'pair': [1, 2], 'setting': 'rank1'}}]))
    card, mirror, half, other = (o['value'] for o in got['out'])
    for h in (card, mirror, other):
        _clean(h)
    assert half == ''
    assert card.startswith('<section id="pair" class="pc" aria-live="polite" aria-labelledby="pair-h">')
    t = text_of(card)
    top = text_of(re.sub(r'<span class="spr".*?</span></span>|<span class="spr".*?</span>', '', card[:card.index('pc-caveat')]))
    assert top.startswith('Cramorant vs Bb (Shadow) A Cramorant flying / water vs swap B Bb (Shadow) ground'), top
    assert 'data-action="swap"' in card and card.count('class="pc-gq" data-action="gloss"') >= 3
    # form caveat: species-keyed note, only for sides that change form
    assert ('Cramorant changes form in battle: its numbers use its starting form. '
            'Gulp Missile damage is not in the damage steps.') in t
    assert 'changes form' not in text_of(other)
    assert 'Cc (other copy)' in text_of(mirror)
    # the order of the blocks
    order = [card.index(k) for k in ('pc-top', 'pc-caveat', 'pc-cmp-h', 'pc-dmg-h', 'pc-sh-h', 'pc-rules-h', 'pc-foot')]
    assert order == sorted(order)
    # this pair's threshold rows, both directions, nothing from other pairs
    rules = section(card, 'pc-rules-h')
    rows = re.findall(r'<tr class="(r1loss|)"><td><button type="button" class="rowlink" data-pair="0,1" data-cell="(\dv\d)">',
                      rules)
    assert rows == [('r1loss', '0v0'), ('', '0v1')]          # B's 1v0 opens A-first 0v1
    assert 'tabindex' not in rules                            # the button is the row's one focus stop
    tr = text_of(rules)
    assert 'Attack thresholds (1)' in tr and 'Defense / HP thresholds (1)' in tr
    assert 'Cramorant (A) pre-shadow Attack >= 103.68 (105.03 vs SP-rank-1-IV Bb (Shadow))' in tr
    assert 'Bb (Shadow) (B) Defense <= 90.50 (91.25 vs SP-rank-1-IV Cramorant)' in tr
    assert '99.00' not in tr and '150.00' not in tr
    assert '<b aria-hidden="true">!</b> loses' in rules
    assert 'Cramorant (A) pre-shadow Attack >= 105.03 (103.68 vs PvPoke-default Bb (Shadow))' not in tr
    # the footer, with the stamps and each side's moveset
    foot = text_of(card[card.index('pc-foot'):])
    assert ("Simulated with gopvpsim (engine e0, gamemaster g0). Great League, level cap 50, no best buddy. "
            "Each Pokemon uses its dive's primary moveset;") in foot
    assert "Bb (Shadow) uses its dive's primary moveset and Cc its dive's m1 moveset" in text_of(other)
    # hist: the view's 'top' switches the chart; anything else is all spreads
    assert 'aria-checked="true" data-hist="all"' in card


def test_pair_card_without_the_report_yet(node_pair):
    got = node_pair(_job([{'fn': 'renderPairCard'}], model={'report': None}, summary=None))
    h = got['out'][0]['value']
    _clean(h)
    assert h.count('aria-busy="true"') == 2 and 'Simulated with gopvpsim.' in text_of(h)


def test_pair_view_source_never_touches_the_dom():
    src = PAIR_JS.read_text()
    code = strip_js(src[:src.index("if (typeof module !== 'undefined'")])   # the module wrapper names window
    assert 'MRV.renderPairCard = renderPairCard' in code            # positive control: the scan sees code
    assert not re.search(r'\b(document|window|localStorage|fetch)\b', code)


# ------------------------------------------------- the real Vegas meta

VEGAS = r"""
const dir = process.argv[2], fs = require('fs');
const MR = require(dir + '/meta_report_engine.js'), MRV = require(dir + '/meta_report_pair.js');
const job = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
(async () => {
  const session = MR.createSession({ dataPath: job.data + '/', damageData: job.damage,
    fetchBytes: async p => new Uint8Array(fs.readFileSync(p)), fetchJson: async p => JSON.parse(fs.readFileSync(p, 'utf8')) });
  await session.loadManifest();
  let model = null;
  await MR.runMeta(session, MR.parseQuery(job.query), { onReport: m => { model = m; }, isStale: () => model !== null });
  let index, facts;
  try { index = MR.metaIndex(model); facts = MR.pairFacts(model); }
  catch (e) { process.stdout.write(JSON.stringify({ missing: e.message })); return; }
  const summary = MR.summarizeReport(model.report);
  const id = n => index.mons.findIndex(m => m.name === n);
  const out = {};
  for (const c of job.cases) {
    const ctx = { model, index, facts, summary, cfg: { moveNames: job.moves, metas: [] }, query: null,
      view: { pair: [id(c.a), id(c.b)], cell: c.cell, setting: c.setting, hist: c.hist } };
    try { out[c.key] = MRV.renderPairCard(ctx); }
    catch (e) { if (/not implemented/.test(e.message)) { process.stdout.write(JSON.stringify({ missing: e.message })); return; } throw e; }
  }
  if (job.sweep) {
    out.sweep = [];
    const n = index.mons.length;
    for (let a = 0; a < n; a++) for (let b = 0; b < n; b++) for (const setting of ['pvpoke', 'rank1']) for (const hist of ['top', 'all']) {
      const ctx = { model, index, facts, summary, cfg: { moveNames: job.moves, metas: [] }, query: null,
        view: { pair: [a, b], cell: '1v1', setting, hist } };
      out.sweep.push(MRV.renderPairCard(ctx));
    }
    out.cmp = model.cmp;
  }
  process.stdout.write(JSON.stringify(out));
})().catch(e => { process.stdout.write(JSON.stringify({ fatal: String(e.stack) })); process.exit(1); });
"""


def _vegas(tmp_path, cases, sweep=False):
    bp = load_script('build_meta_report_page')
    if not (EXPORT_DIR / 'manifest.json').is_file():
        pytest.skip('no userdata/meta_export/manifest.json')
    meta = bp.load_meta(REPO_ROOT / 'metas' / 'vegas-2027-day2.toml')
    job = {'data': str(EXPORT_DIR), 'damage': bp.damage_data(EXPORT_DIR), 'moves': bp.move_names(), 'sweep': sweep,
           'query': '?league=great&mons=' + ','.join(e['mon'] for e in meta['entries']), 'cases': cases}
    (tmp_path / 'v.js').write_text(VEGAS)
    (tmp_path / 'job.json').write_text(json.dumps(job))
    res = subprocess.run(['node', str(tmp_path / 'v.js'), str(PAIR_JS.parent), str(tmp_path / 'job.json')],
                         capture_output=True, text=True, timeout=600)
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
    got = json.loads(res.stdout)
    if 'missing' in got:   # the engine's pair functions (WP1) are still stubs
        pytest.skip(f'engine pair functions not there yet: {got["missing"]}')
    return got


@pytest.mark.local_artifacts
def test_vegas_owner_checked_numbers(tmp_path):
    got = _vegas(tmp_path, [
        {'key': 'cm', 'a': 'Cramorant', 'b': 'Melmetal', 'cell': None, 'setting': 'pvpoke', 'hist': 'top'},
        {'key': 'ca', 'a': 'Cramorant', 'b': 'Altaria', 'cell': '1v1', 'setting': 'pvpoke', 'hist': 'top'},
        {'key': 'qc', 'a': 'Quagsire', 'b': 'Clefable', 'cell': '0v0', 'setting': 'rank1', 'hist': 'top'}])
    cm, ca, qc = (got[k] for k in ('cm', 'ca', 'qc'))
    for h in (cm, ca, qc):
        _clean(h)
    assert 'Cramorant wins CAP in 61.5%' in text_of(cm) and 'pc-ovl' in cm
    tca = text_of(ca)
    assert 'Gulp Missile damage is not in the damage steps.' in tca
    assert 'takes 2 instead of 3 at Defense >= 121.03: 96 of top 200 (vs SP-rank-1-IV Altaria: 118.70, 169/200)' in tca
    assert 'Altaria wins at pre-shadow Attack >= 103.68 vs PvPoke-default Cramorant (105.03 vs SP-rank-1-IV Cramorant)' in tca
    tqc = text_of(qc)
    assert 'Quagsire wins at pre-shadow Attack >= 115.35 vs SP-rank-1-IV Clefable (116.64 vs PvPoke-default Clefable)' in tqc
    rule = qc[qc.index('pc-sdetail'):]
    assert 'pc-r1loss' in rule and '<span class="pc-tg pc-cmp">CAP</span>' in rule


@pytest.mark.local_artifacts
@pytest.mark.slow                  # 14 x 14 pairs x 2 settings x 2 populations
def test_vegas_every_pair_renders_and_never_draws_below_the_axis(tmp_path):
    got = _vegas(tmp_path, [], sweep=True)
    cmp = got['cmp']
    n = len(cmp['pokemon'])
    assert len(got['sweep']) == n * n * 4 and n >= 10
    k = 0
    for a in range(n):
        for b in range(n):
            for _s in ('pvpoke', 'rank1'):
                for hist in ('top', 'all'):
                    html = got['sweep'][k]
                    k += 1
                    _clean(html)
                    for key in ('pc-top', 'pc-cmp-h', 'pc-dmg-h', 'pc-sh-h'):
                        assert key in html
                    assert text_of(section(html, 'pc-sh-h')).count('Fresh 1v1') == 1
                    for svg in charts(html).values():
                        _check_chart(svg, cmp, a, b, hist)
