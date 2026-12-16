"""The meta report page's "My Pokemon" mode (scripts/meta_report_mine.js).

Node renders the view strings; Python parses them. The renderers draw what
``MR.copyLines`` returns (one result per copy card), so the fast tests feed
them hand-built results of the documented shape (SPEC 3.4) through a
replaced ``MR.copyLines`` and check every rendered numeral against the
result's ``counts`` / ``totals`` (cards, hero) or a Python recount with the
same definitions (the per-opponent table, which must add up to the cards):

* parsing: ``parseIvList`` separators, several copies, bad tokens;
* ``compareCopies`` = the two set differences of cleared lines;
* cards: A, B, ... then SP rank 1 and PvPoke default; numerals; the
  not-in-export card; the IV-entry error; the restore button; the exact
  scores button / loading / error / loaded states;
* rulers: a shadow Pokemon gets two Attack rulers and its breakpoints sit
  only on the effective one; a regular Pokemon gets one Attack ruler that
  carries its breakpoints; CAP and attack rules only on the pre-shadow axis;
* honesty: breakpoint text says "effective Attack", CAP text "pre-shadow";
  setting-dependent blocks name the setting; no stray punctuation in the
  hero; no NaN / undefined; every SVG parses as XML.

The real Vegas meta (local_artifacts) runs the engine's own ``copyLines``
and ``metaIndex`` (it skips, naming the function, if the engine throws
"not implemented"): card numerals = its ``counts``, table rows add up to
them, and the SPEC 6.2 Cramorant copy-card values.
"""
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

import pytest

from tests.conftest import REPO_ROOT, load_script

SCRIPTS = REPO_ROOT / 'scripts'       # the mutation check points this at a copy
EXPORT_DIR = REPO_ROOT / 'userdata' / 'meta_export'

pytestmark = pytest.mark.node

HARNESS = r"""
const dir = process.argv[2];
const fs = require('fs');
const MR = require(dir + '/meta_report_engine.js');
const MRV = require(dir + '/meta_report_mine.js');
const job = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
function ctxOf(j) {
  MR.copyLines = (model, i, ivs, s) => j.results[i + '|' + ivs.join('-') + '|' + s] || { row: -1 };
  MRV.sprites = j.sprites || {};
  return { model: j.model, index: j.index, facts: null, summary: null, view: j.view, cfg: j.cfg || {}, mine: j.mine };
}
async function vegas(j) {
  const session = MR.createSession({ dataPath: j.data + '/', damageData: j.damage_data,
    fetchBytes: async p => new Uint8Array(fs.readFileSync(p)),
    fetchJson: async p => JSON.parse(fs.readFileSync(p, 'utf8')) });
  await session.loadManifest();
  const meta = Object.assign(MR.parseQuery(j.query), { errors: [] });
  let model = null;
  await new Promise((res, rej) => { MR.runMeta(session, meta, { play: j.play, onReport: m => { model = m; res(); } }).catch(rej); });
  let index;
  try { index = MR.metaIndex(model); MR.copyLines(model, 0, [0, 0, 0], 'pvpoke'); }
  catch (e) { return { skip: e.message }; }
  const out = {};
  for (const c of j.cases) {
    const i = index.mons.findIndex(m => m.key === c.mon);
    const view = { mon: i, ivs: c.ivs, cmp: null, setting: c.setting, pair: [null, null], mode: 'mine' };
    const ctx = { model, index, facts: null, summary: null, view, cfg: { moveNames: {} }, mine: { zoom: 'all' } };
    const entries = MRV.copyEntries(ctx);
    out[c.mon + '|' + c.setting] = { html: MRV.renderMine(ctx), shadow: index.mons[i].shadow, play: model.play,
      entries, results: entries.map(e => MR.copyLines(model, i, e.ivs, c.setting)) };
  }
  return out;
}
async function run(j) {
  if (j.op === 'calls') {
    return j.calls.map(c => {
      try { return { ok: true, value: MRV[c.fn].apply(null, c.args) }; }
      catch (e) { return { ok: false, message: e.message }; }
    });
  }
  if (j.op === 'render') {
    const ctx = ctxOf(j);
    if (ctx.view.mon === null) return { html: MRV.renderMine(ctx) };
    const res = MRV.copyEntries(ctx).map(e => MR.copyLines(ctx.model, ctx.view.mon, e.ivs, ctx.view.setting));
    return { html: MRV.renderMine(ctx), cards: MRV.renderCopyCards(ctx, res), rulers_top: MRV.renderRulers(ctx, res, 'top') };
  }
  if (j.op === 'vegas') return vegas(j);
  throw new Error('unknown op ' + j.op);
}
run(job).then(r => process.stdout.write(JSON.stringify(r)),
  e => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack) })); process.exit(1); });
"""


@pytest.fixture(scope='module')
def node_run(tmp_path_factory):
    d = tmp_path_factory.mktemp('mrmine')
    h = d / 'harness.js'
    h.write_text(HARNESS)
    counter = [0]

    def run(job, timeout=300):
        counter[0] += 1
        jp = d / f'job{counter[0]}.json'
        jp.write_text(json.dumps(job))
        res = subprocess.run(['node', str(h), str(SCRIPTS), str(jp)], capture_output=True, text=True,
                             timeout=timeout)
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
        return json.loads(res.stdout)
    return run


# ------------------------------------------------------------ html helpers

class _Tree(HTMLParser):
    """Flat list of (tag, attrs, text-inside) for every start tag."""

    VOID = {'img', 'input', 'br', 'hr', 'meta', 'link', 'image', 'rect', 'line', 'circle', 'path'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.els, self.stack, self.texts = [], [], []

    def handle_starttag(self, tag, attrs):
        el = {'tag': tag, 'attrs': dict(attrs), 'text': []}
        self.els.append(el)
        if tag not in self.VOID:
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        self.els.append({'tag': tag, 'attrs': dict(attrs), 'text': []})

    def handle_endtag(self, tag):
        for k in range(len(self.stack) - 1, -1, -1):
            if self.stack[k]['tag'] == tag:
                del self.stack[k:]
                break

    def handle_data(self, data):
        self.texts.append(data)
        for el in self.stack:
            el['text'].append(data)


def parse(html):
    t = _Tree()
    t.feed(html)
    return t


def text_of(el):
    return re.sub(r'\s+', ' ', ' '.join(el['text'])).strip()


def by_class(tree, cls):
    return [e for e in tree.els if cls in (e['attrs'].get('class') or '').split()]


def section(html, start_marker, end_marker=None):
    i = html.index(start_marker)
    j = html.index(end_marker, i) if end_marker else len(html)
    return html[i:j]


def assert_clean(html):
    for bad in ('NaN', 'undefined', 'Infinity', '[object'):
        assert bad not in html, bad
    for svg in re.findall(r'<svg[\s\S]*?</svg>', html):
        ET.fromstring(svg)                    # every SVG is well-formed XML


# ------------------------------------------------------------ the fixture
# Three Pokemon; the subject's lines, report cells and outcome bits are
# built here, and counts / totals follow the engine copyLines' definitions,
# so the renderers are checked against that shape.

N = 300
MODES = ['pvpoke', 'pvpoke:nobait', 'rank1', 'rank1:nobait']
SCENS = [f'{a}v{b}' for a in range(3) for b in range(3)]
MONS = [('Alpha', 'Alpha', False), ('Beta (Shadow)', 'Beta', True), ('Gamma', 'Gamma', False)]
RB = (N + 7) // 8


def _rank_by(x):
    """SP rank = rank by x, high first (so the top 200 sit high on the Attack axis)."""
    order = sorted(range(N), key=lambda r: (-x[r], r))
    rank = [0] * N
    for k, r in enumerate(order):
        rank[r] = k + 1
    return rank


def _spreads(shadow):
    rows = [(i % 16, (i * 7) % 16, (i * 11) % 16) for i in range(N)]
    rows[0], rows[1], rows[2], rows[3] = (2, 14, 7), (0, 15, 14), (0, 15, 15), (1, 15, 14)
    raw = [100 + 30 * ((i * 37) % N) / N for i in range(N)]
    dfn = [90 + 30 * ((i * 53) % N) / N for i in range(N)]
    raw[:4], dfn[:4] = [116.0, 111.0, 112.0, 119.0], [105.0, 101.0, 99.0, 106.0]   # R1 ties CAP line 0
    return {'atk_iv': [r[0] for r in rows], 'def_iv': [r[1] for r in rows], 'hp_iv': [r[2] for r in rows],
            'raw_atk': raw, 'atk': [x * 1.2 if shadow else x for x in raw], 'def': dfn,
            'hp': [100 + i % 50 for i in range(N)], 'sp_rank': _rank_by(raw),
            'level_x2': [50] * N, 'cp': [1490 + i % 10 for i in range(N)]}


def _others(subject):
    return [j for j in range(3) if j != subject]


def _cells(subject):
    """The subject's report cells: (opponent, scenario, SP rank 1 score, robust
    rows (stat, direction, thresholds, focal_baits, cmp), winning rows per mode).
    The 0v0 rule exists only without baiting, and its baiting-mode outcome
    differs from the rule's mode (copyLines counts the baiting mode). Rows in
    `ties` tie (not-loss without win): a tie is not a win."""
    o1, o2 = _others(subject)
    return [(o1, '1v1', 480, [('atk', 1, [110.0, 111.0], True, 'both'), ('def', 1, [100.0, 100.5], True, None)],
             {'pvpoke': {0, 3}, 'pvpoke:nobait': {0, 3}, 'rank1': {0}, 'rank1:nobait': {0}}, {'pvpoke': {1}}),
            (o2, '0v0', 520, [('hp', -1, [120.0, 121.0], False, None)],
             {'pvpoke': {1}, 'pvpoke:nobait': {0, 1, 2}, 'rank1': {0, 1}, 'rank1:nobait': {0}}, {}),
            (o2, '2v2', 300, [], {}, {})]


def _report_cell(subject, cell):
    opp, scen, r1, rows, _, _ = cell
    rec = []
    for stat, d, t, baits, cmp in rows:
        r = {'focal_baits': baits, 'stat': stat, 'direction': d, 'thresholds': t, 'correct': [N, N], 'n': N,
             'modes': ['pvpoke', 'rank1'] if baits else ['pvpoke:nobait', 'rank1:nobait']}
        if stat == 'atk':
            r['cmp'] = cmp
        rec.append(r)
    return {'opponent': MONS[opp][0], 'scenario': scen, 'form_change_caveat': False, 'robust': rec,
            'modes': {m: {'mode': m, 'n': N, 'wins': 10, 'ties': 0, 'contested': True,
                          'ref_scores': {'sp_rank_1': r1, 'pvpoke_default': 520}} for m in MODES}}


def _bits(subject):
    bits = [0] * (3 * 9 * 2 * 4 * RB)
    for opp, scen, _, _, wins, ties in _cells(subject):
        s = SCENS.index(scen)
        for planes, rows_by_mode in (((0, 1), wins), ((1,), ties)):     # win = both planes; tie = not-loss only
            for mode, rows in rows_by_mode.items():
                m = MODES.index(mode)
                for row in rows:
                    for plane in planes:
                        bits[(((opp * 9 + s) * 2 + plane) * 4 + m) * RB + (row >> 3)] |= 1 << (7 - (row & 7))
    return bits


def _model():
    files, idx = [], []
    for i, (name, species, shadow) in enumerate(MONS):
        h = {'species': species, 'shadow': shadow, 'focal': {'form_change': i == 0},
             'moveset': {'index': 0, 'label': 'FAST_A / CH_A, CH_B'},
             'references': [{'name': 'sp_rank_1', 'ivs': [0, 15, 15], 'row': 2},
                            {'name': 'pvpoke_default', 'ivs': [1, 15, 14], 'row': 3}],
             'opponent_names': [m[0] for m in MONS], 'scenarios': [{'label': x} for x in SCENS],
             'modes': [{'name': n, 'index': k} for k, n in enumerate(MODES)], 'n_scenarios': 9, 'n_modes': 4}
        files.append({'name': name, 'entry': {'moveset': 0},
                      'core': {'header': h, 'spreads': _spreads(shadow), 'bits': _bits(i), 'rb': RB}})
        idx.append({'i': i, 'name': name, 'short': name.replace(' (Shadow)', ' (S)'), 'species': species,
                    'shadow': shadow, 'key': species.lower() + ('_shadow' if shadow else ''), 'fi': i,
                    'types': ['water', 'ground'], 'form_change': i == 0, 'moveset_label': 'FAST_A / CH_A, CH_B'})
    focals = [{'name': n, 'cells': [_report_cell(k, c) for c in _cells(k)]} for k, (n, _, _) in enumerate(MONS)]
    model = {'files': files, 'report': {'focals': focals}, 'cmp': {'top_n': 200}, 'damage': {'entries': []},
             'scores': []}
    return model, {'mons': idx}


def _line(kind, opp, col, value, move=None, move_kind=None, direction=1, frm=None, to=None, in_top=True):
    return {'kind': kind, 'opponent': opp, 'opponent_name': MONS[opp][0], 'move': move, 'move_kind': move_kind,
            'stat_column': col, 'direction': direction, 'value': value, 'from': frm, 'to': to, 'scenario': None,
            'cmp_tag': None, 'r1_loses': False, 'baits': None, 'won': None, 'in_top': in_top,
            'top_clear': 50, 'all_clear': 120}


def _lines_for(subject, si):
    """The subject's lines at setting index si (values on its stat columns)."""
    o1, o2 = _others(subject)
    k = 1.2 if subject == 1 else 1.0
    out = [_line('cmp', 0, 'raw_atk', 112.0), _line('cmp', 1, 'raw_atk', 118.5, in_top=False),
           _line('cmp', 2, 'raw_atk', 104.25),                      # below the top-200 zoom
           _line('break', o1, 'atk', k * 115.0, move='FAST_A', move_kind='fast', frm=5, to=6),
           _line('break', o2, 'atk', k * 108.0, move='CH_A', move_kind='charged', frm=40, to=41),
           _line('bulk', o2, 'def', 104.0, move='FAST_B', move_kind='fast', frm=7, to=6),
           dict(_line('bulk', o1, 'def', 96.0, move='FAST_B', move_kind='fast', frm=4, to=3, in_top=False),
                all_clear=N, top_clear=200)]                     # every spread clears: not on a ruler
    col = {'atk': 'raw_atk', 'def': 'def', 'hp': 'hp'}
    for opp, scen, r1, rows, _, _ in _cells(subject):
        for stat, d, t, baits, cmp in rows:
            ln = _line('threshold', opp, col[stat], t[si], direction=d)
            ln.update(scenario=scen, cmp_tag=cmp if stat == 'atk' else None, r1_loses=r1 < 500, baits=baits,
                      mode=(['pvpoke', 'rank1'][si] + ('' if baits else ':nobait')))
            out.append(ln)
    return out


def _won(subject, opp, scen, mode, row):
    for o, s, _, _, wins, _ in _cells(subject):
        if (o, s) == (opp, scen):
            return row in wins.get(mode, set())
    raise KeyError((opp, scen))


def _result(model, subject, ivs, setting):
    sp = model['files'][subject]['core']['spreads']
    rows = [r for r in range(N) if [sp['atk_iv'][r], sp['def_iv'][r], sp['hp_iv'][r]] == list(ivs)]
    if not rows:
        return {'row': -1, 'ivs': list(ivs)}
    r, si = rows[0], ['pvpoke', 'rank1'].index(setting)
    stats = {k: sp[k][r] for k in ('raw_atk', 'atk', 'def', 'hp')}
    lines = []
    for ln in _lines_for(subject, si):
        x, v = stats[ln['stat_column']], ln['value']
        if ln['kind'] == 'cmp':
            ln['clears'] = True if x > v else ('tie' if x == v else False)
        else:
            ln['clears'] = x >= v if ln['direction'] == 1 else x <= v
        if ln['kind'] == 'threshold':
            ln['won'] = 'win' if _won(subject, ln['opponent'], ln['scenario'], ln.pop('mode'), r) else 'loss'
        lines.append(ln)
    decided = [c for c in _cells(subject) if c[3]]
    grp = {'cmp': lambda x: x['kind'] == 'cmp', 'fast': lambda x: x['move_kind'] == 'fast',
           'charged': lambda x: x['move_kind'] == 'charged', 'threshold': lambda x: x['kind'] == 'threshold'}
    totals = {g: {'lines': sum(map(f, lines)), 'in_top': sum(f(x) and x['in_top'] for x in lines)} for g, f in grp.items()}
    totals.update(decided=len(decided), r1_loses=sum(c[2] < 500 for c in decided))
    cm = [x for x in lines if grp['cmp'](x)]
    counts = {'cmp': {'first': sum(x['clears'] is True for x in cm), 'tie': sum(x['clears'] == 'tie' for x in cm),
                      'of': len(cm)}}
    for g in ('fast', 'charged'):
        L = [x for x in lines if grp[g](x) and x['in_top']]
        counts[g] = {'reached': sum(bool(x['clears']) for x in L), 'of': len(L)}
    th = [x for x in lines if grp['threshold'](x)]
    counts['threshold'] = {'cleared': sum(bool(x['clears']) for x in th), 'of': len(th)}
    counts['decided'] = {'won': sum(_won(subject, c[0], c[1], setting, r) for c in decided), 'of': len(decided)}
    return {'row': r, 'ivs': list(ivs), 'level': sp['level_x2'][r] / 2, 'cp': sp['cp'][r],
            'sp_rank': sp['sp_rank'][r], 'stats': stats, 'lines': lines, 'counts': counts, 'totals': totals}


def per_opponent(subject, res, j, setting):
    """Python reference of the table's numbers against opponent j."""
    steps = [x for x in res['lines'] if x['opponent'] == j and x['move_kind'] == 'fast' and x['in_top']]
    cells = [c for c in _cells(subject) if c[0] == j and c[3]]
    return {'steps': sum(x['clears'] is True for x in steps), 'steps_n': len(steps),
            'won': sum(_won(subject, c[0], c[1], setting, res['row']) for c in cells), 'decided': len(cells),
            'r1': sum(c[2] < 500 for c in cells)}


def _job(subject, copies, setting='pvpoke', cmp=None, mine=None):
    model, index = _model()
    results = {}
    for ivs in list(copies) + [[0, 15, 15], [1, 15, 14]]:
        results[f'{subject}|{"-".join(map(str, ivs))}|{setting}'] = _result(model, subject, ivs, setting)
    return {'op': 'render', 'model': model, 'index': index, 'results': results,
            'view': {'mon': subject, 'ivs': [list(c) for c in copies], 'cmp': cmp, 'setting': setting,
                     'pair': [None, None], 'mode': 'mine'},
            'cfg': {'moveNames': {'FAST_A': 'Fast A', 'FAST_B': 'Fast B', 'CH_A': 'Charge A', 'CH_B': 'Charge B'}},
            'mine': dict({'zoom': 'all', 'width': 900}, **(mine or {}))}


def _key(ln):
    num = lambda x: float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else x   # noqa: E731
    return json.dumps([num(ln[k]) for k in ('kind', 'opponent', 'move', 'stat_column', 'direction', 'value', 'from',
                                            'to', 'scenario')])


# ------------------------------------------------------------------ tests

def test_parse_iv_list(node_run):
    cases = ['2/14/7', '2 14 7', '2-14-7', '2.14.7', ' 2/14/7 , 0 15 14,15-15-15 ', '2/16/7', '2/14',
             'abc, 1/2/3', '', '0/0/0,', '1/2/3/4', '-1/2/3']
    got = node_run({'op': 'calls', 'calls': [{'fn': 'parseIvList', 'args': [c]} for c in cases]})
    want = [([[2, 14, 7]], []), ([[2, 14, 7]], []), ([[2, 14, 7]], []), ([[2, 14, 7]], []),
            ([[2, 14, 7], [0, 15, 14], [15, 15, 15]], []), ([], ['2/16/7']), ([], ['2/14']),
            ([[1, 2, 3]], ['abc']), ([], []), ([[0, 0, 0]], []), ([], ['1/2/3/4']), ([], ['-1/2/3'])]
    for c, g, (ivs, errs) in zip(cases, got, want):
        assert g['ok'] and g['value'] == {'ivs': ivs, 'errors': errs}, (c, g)


def test_compare_copies_is_the_two_set_differences(node_run):
    model, _ = _model()
    a, b = _result(model, 0, [2, 14, 7], 'pvpoke'), _result(model, 0, [0, 15, 14], 'pvpoke')
    k = next(i for i, (x, y) in enumerate(zip(a['lines'], b['lines'])) if x['clears'] is True and y['clears'] is False)
    a['lines'][k]['clears'] = 'tie'                       # a tie is not a clear (B does not clear it either)
    j = next(i for i, x in enumerate(a['lines']) if x['clears'] is False)
    b['lines'][j]['clears'] = True                        # B clears one line A misses
    b['lines'].reverse()                                  # identity by content, not position
    got = node_run({'op': 'calls', 'calls': [{'fn': 'compareCopies', 'args': [a['lines'], b['lines']]}]})[0]['value']
    ca = {_key(ln) for ln in a['lines'] if ln['clears'] is True}
    cb = {_key(ln) for ln in b['lines'] if ln['clears'] is True}
    assert [_key(ln) for ln in got['a_only']] == [_key(ln) for ln in a['lines'] if _key(ln) in ca - cb]
    assert [_key(ln) for ln in got['b_only']] == [_key(ln) for ln in b['lines'] if _key(ln) in cb - ca]
    assert got['a_only'] and got['b_only']                # the fixture is non-trivial both ways
    assert _key(a['lines'][k]) not in [_key(x) for x in got['a_only']]


def test_no_damage_steps_says_unavailable_not_null(node_run):
    """Without damage steps (model.damage null): the hero's step count and
    each card's step line say n/a / unavailable, never "null"; the positive
    control with damage steps shows the counts."""
    job = _job(0, [[2, 14, 7]])
    job['model']['damage'] = None
    plain = lambda html: re.sub(r'\s+', ' ', ' '.join(parse(html).texts)).strip()
    t = plain(node_run(job)['html'])
    assert 'null' not in t and 'undefined' not in t and 'NaN' not in t
    assert 'n/a fast-move lines inside the top 200' in t and '(damage steps unavailable)' in t
    assert t.count('n/a fast-move steps (damage steps unavailable)') == 3          # A, R1, PD
    ok = plain(node_run(_job(0, [[2, 14, 7]]))['html'])
    assert 'unavailable' not in ok and 'fast-move steps reached' in ok


def test_cards_numerals_compare_hero_and_table(node_run):
    job = _job(0, [[2, 14, 7], [0, 15, 14]])
    out = node_run(job)
    html = out['html']
    assert_clean(html)
    t = parse(html)
    cards = by_class(t, 'mine-card')
    assert [c['attrs']['data-copy'] for c in cards] == ['A', 'B', 'R1', 'PD']
    model, _ = _model()
    res = [_result(model, 0, ivs, 'pvpoke') for ivs in ([2, 14, 7], [0, 15, 14], [0, 15, 15], [1, 15, 14])]
    for c, r in zip(cards, res):
        C, txt = r['counts'], text_of(c)
        assert f'{C["cmp"]["first"]} / {C["cmp"]["of"]} wins CAP' in txt, txt
        assert (f'{C["cmp"]["tie"]} tie' in txt) == (C['cmp']['tie'] > 0), txt
        assert f'{C["fast"]["reached"]} / {C["fast"]["of"]} fast-move steps reached' in txt, txt
        assert f'{C["decided"]["won"]} / {C["decided"]["of"]} IV-decided scenarios won' in txt, txt
        assert f'SP rank {r["sp_rank"]} of {N}' in txt and 'vs PvPoke-default-IV opponents, baiting on' in txt
    assert out['cards'] == section(html, '<div class="mine-cards"', '<section class="mine-cmp"')
    # the counts differ between copies (else the zip above proves little); R1 has a CAP tie
    assert len({json.dumps(r['counts']) for r in res}) >= 3 and res[2]['counts']['cmp']['tie'] == 1
    # baselines labeled; remove only on the reader's copies; compare pressed on SP rank 1 by default
    assert 'SP rank 1' in text_of(cards[2]) and 'PvPoke default' in text_of(cards[3])
    rm = [e['attrs']['data-copy'] for e in t.els if e['attrs'].get('data-action') == 'remove-copy']
    assert rm == ['A', 'B']
    pressed = [e['attrs']['data-copy'] for e in t.els if e['attrs'].get('data-action') == 'compare'
               and e['attrs'].get('aria-pressed') == 'true']
    assert pressed == ['R1']
    # compare: A vs R1 lists = the set differences, charged steps under their own disclosure
    cmp = section(html, '<section class="mine-cmp"', '<section class="mine-rulers"')
    ca = {_key(ln) for ln in res[0]['lines'] if ln['clears'] is True}
    cr = {_key(ln) for ln in res[2]['lines'] if ln['clears'] is True}
    heads = [text_of(e) for e in parse(cmp).els if e['tag'] == 'h4']
    assert heads == [f'A 2/14/7 clears, R1 0/15/15 does not ({len(ca - cr)})',
                     f'R1 0/15/15 clears, A 2/14/7 does not ({len(cr - ca)})']
    assert len(ca - cr) + len(cr - ca) >= 2
    assert cmp.count('<li>') == len(ca - cr) + len(cr - ca)
    # hero: three numeral blocks, copy-independent
    hero = section(html, '<section class="mine-hero"', '<div class="mine-iv"')
    T = res[0]['totals']
    ht = text_of(parse(hero).els[0])
    assert f'{T["fast"]["in_top"]} fast-move lines inside the top 200' in ht
    assert f'{T["cmp"]["in_top"]} of {T["cmp"]["lines"]} CAP lines inside the top 200' in ht
    assert f'{T["decided"]} IV-decided fresh-1v1 scenarios' in ht and f'! SP rank 1 loses {T["r1_loses"]}' in ht
    assert T['r1_loses'] >= 1 and T['fast']['in_top'] != T['fast']['lines'] and 'vs PvPoke-default-IV opponents' in ht
    assert 'Alpha changes form in battle: its numbers use its starting form.' in ht
    assert 'Fast A | Charge A, Charge B (primary moveset)' in ht
    # no stray punctuation-only text in the hero (the prep mockup's broken sentence)
    stray = [s.strip() for s in parse(hero).texts if s.strip() in (')', ',', '-', '(', '.')]
    assert not stray
    # per-opponent table: one row per meta Pokemon, list order, each opening the pair
    pairs = [e['attrs']['data-pair'] for e in t.els if e['attrs'].get('data-pair')]
    assert pairs == ['0,0', '0,1', '0,2']
    tb = section(html, '<section class="mine-table"')
    trs = re.findall(r'<tr(?: class="r1loss")?><th scope="row">[\s\S]*?</tr>', tb)
    assert len(trs) == 3
    won = [0] * len(res)
    keys = ['A', 'B', 'R1', 'PD']
    for j, tr in enumerate(trs):
        tds = [text_of(parse(x).els[0]) for x in re.findall(r'<td>[\s\S]*?</td>', tr)]
        assert len(tds) == 4
        cells = [per_opponent(0, r, j, 'pvpoke') for r in res]
        cmp = [next(x for x in r['lines'] if x['kind'] == 'cmp' and x['opponent'] == j)['clears'] for r in res]
        word = {True: '1st', 'tie': 'tie', False: '2nd'}
        assert tds[0].startswith(' '.join(f'{k} {word[c]}' for k, c in zip(keys, cmp))), tds[0]
        assert tds[1] == (' '.join(f'{k} {c["steps"]}/{c["steps_n"]}' for k, c in zip(keys, cells))
                          if cells[0]['steps_n'] else '-'), tds[1]
        assert tds[2] == (' '.join(f'{k} {c["won"]}/{c["decided"]}' for k, c in zip(keys, cells))
                          if cells[0]['decided'] else '-'), tds[2]
        if cells[0]['decided']:
            won = [w + int(x) for w, x in zip(won, re.findall(r'\w+ (\d+)/\d+', tds[2]))]
        assert tds[3] == (f'! {cells[0]["r1"]}' if cells[0]['r1'] else '')
        assert tr.startswith('<tr class="r1loss">') == (cells[0]['r1'] > 0)
    assert '(mirror)' in trs[0] and '(mirror)' not in trs[1]
    # the rendered rows add up to the cards' numerals (same definitions: baiting mode, exact outcome; a tie
    # is not a win: B ties Beta 1v1)
    assert won == [r['counts']['decided']['won'] for r in res] and len(set(won)) >= 2
    assert _won(0, 1, '1v1', 'pvpoke', 1) is False and 1 in _cells(0)[0][5]['pvpoke']
    # the 0v0 rule is no-bait only; its line says A wins it, the baiting-mode outcome (counted) is a loss
    zero = [x for x in res[0]['lines'] if x['kind'] == 'threshold' and x['scenario'] == '0v0']
    assert zero[0]['won'] == 'win' and not _won(0, 2, '0v0', 'pvpoke', 0)


def _rulers(html):
    out = {}
    for m in re.finditer(r'<div class="rl" data-axis="(\w+)">([\s\S]*?)</svg>', html):
        heads = re.findall(r'data-line="(\d+)" aria-label="([^"]*)"', m.group(2))
        out[m.group(1)] = {'html': m.group(2), 'heads': [(int(k), a) for k, a in heads]}
    return out


@pytest.mark.parametrize('subject,shadow', [(0, False), (1, True)])
def test_rulers_put_breakpoints_on_the_right_attack_axis(node_run, subject, shadow):
    out = node_run(_job(subject, [[2, 14, 7]]))
    html = out['html']
    assert_clean(html)
    R = _rulers(html)
    model, _ = _model()
    lines = _result(model, subject, [2, 14, 7], 'pvpoke')['lines']
    kinds = {ax: sorted(lines[k]['kind'] + ':' + lines[k]['stat_column'] for k, _ in r['heads']) for ax, r in R.items()}
    if shadow:
        assert list(R) == ['raw_atk', 'atk', 'def']
        assert 'Pre-shadow Attack</h4>' in R['raw_atk']['html']
        assert 'Effective Attack (shadow-boosted)</h4>' in R['atk']['html']
        assert kinds['atk'] == ['break:atk']                        # the fast breakpoint, only here
        assert kinds['raw_atk'] == ['cmp:raw_atk'] * 3 + ['threshold:raw_atk']    # zoom 'all'
    else:
        assert list(R) == ['raw_atk', 'def']
        assert 'Attack (pre-shadow = effective for this Pokemon)</h4>' in R['raw_atk']['html']
        assert kinds['raw_atk'] == ['break:atk'] + ['cmp:raw_atk'] * 3 + ['threshold:raw_atk']
    assert kinds['def'] == ['bulk:def', 'threshold:def']
    # charged-move steps are not on the rulers (FAST only); HP rules are table-only
    every = [k for r in R.values() for k, _ in r['heads']]
    assert all(lines[k]['move'] in (None, 'FAST_A', 'FAST_B') and lines[k]['stat_column'] != 'hp' for k in every)
    # honesty: breakpoint labels say effective Attack, CAP / attack-rule labels pre-shadow
    for r in R.values():
        for k, label in r['heads']:
            if lines[k]['kind'] == 'break':
                assert 'effective Attack' in label, label
            if lines[k]['stat_column'] == 'raw_atk':
                assert 'pre-shadow Attack' in label, label
    # tapping a marker: the readout names the line, the setting, and every copy's margin
    k = next(i for i, x in enumerate(lines) if x['kind'] == 'break' and x['move_kind'] == 'fast')
    job = _job(subject, [[2, 14, 7]], mine={'sel': k})
    ro = section(node_run(job)['html'], '<div class="rl-readout"', '</div>')
    ln, opp = lines[k], MONS[lines[k]['opponent']][0]
    assert f'<b>Breakpoint: {opp} Fast A 5 -&gt; 6</b>' in ro
    assert f'effective Attack &gt;= {ln["value"]:.2f} (vs PvPoke-default {opp})' in ro
    model, _ = _model()
    for key, ivs in (('A', [2, 14, 7]), ('R1', [0, 15, 15]), ('PD', [1, 15, 14])):
        x = _result(model, subject, ivs, 'pvpoke')['stats']['atk'] - ln['value']
        assert f'>{key}</b> {"clears" if x >= 0 else "misses"} by {abs(x):.2f}</span>' in ro, (key, x, ro)
    assert '50 of top 200 . 120 of 300 clear it' in ro
    # the top-200 zoom moves out-of-range lines into the "more lines" counts
    top = _rulers(out['rulers_top'])
    more = [int(x) for x in re.findall(r'(\d+) more lines? (?:below|above)', out['rulers_top'])]
    assert sum(len(r['heads']) for r in top.values()) + sum(more) == len(every) and sum(more) >= 1


def test_entry_errors_missing_copy_restore_and_exact_scores(node_run):
    # bad input: the fixed message and the token; a triple not in the export gets its own card
    out = node_run(_job(0, [[15, 15, 14], [2, 14, 7]], mine={'error': ['2/16/7']}))
    html = out['html']
    assert_clean(html)
    assert 'Enter three IVs from 0 to 15, like 2/14/7. Not read: 2/16/7' in html
    t = parse(html)
    cards = by_class(t, 'mine-card')
    assert [c['attrs']['data-copy'] for c in cards] == ['A', 'B', 'R1', 'PD']
    assert text_of(cards[0]).startswith('A 15/15/14') and \
        '15/15/14: not in this export (level cap 50 file)' in text_of(cards[0])
    assert 'Restore saved' not in html
    # restore only when the URL has no copies and storage has some
    out = node_run(_job(0, [], mine={'saved': 2}))
    assert 'data-action="restore-ivs">Restore saved copies (2)</button>' in out['html']
    assert [c['attrs']['data-copy'] for c in by_class(parse(out['html']), 'mine-card')] == ['R1', 'PD']
    assert 'Restore saved' not in node_run(_job(0, [[2, 14, 7]], mine={'saved': 2}))['html']
    # max copies: the input and Add are disabled
    six = node_run(_job(0, [[2, 14, 7]] * 6))['html']
    assert re.search(r'<input id="mine-iv-in"[^>]* disabled>', six) and 'data-action="add-ivs" disabled' in six
    assert '6 copies: remove one to add another.' in six and 'remove one to add' not in out['html']
    # exact scores: button, loading, error, loaded (SCORES retained cells via MR.checkSpread)
    job = _job(0, [[2, 14, 7]])
    assert node_run(job)['html'].count('data-action="exact-scores"') == 3
    job['mine']['scores'] = 'loading'
    assert node_run(job)['html'].count('Loading exact scores...') == 3
    job['mine']['scores'] = {'error': 'HTTP 404'}
    assert node_run(job)['html'].count('Exact scores unavailable: HTTP 404') == 3
    job['mine']['scores'] = None
    job['model']['scores'] = [{'0|1|4': [400 + 50 * r for r in range(N)], '2|1|4': [600 - r for r in range(N)],
                               '1|2|0': [450] * N, '3|2|0': [550] * N}]
    html = node_run(job)['html']
    assert 'data-action="exact-scores"' not in html
    got = re.findall(r'<li>Beta \(Shadow\) 1v1: <span class="(\w+)">(\d+)</span> \((\w+)\) \. SP rank 1: '
                     r'<span class="loss">480</span></li>', html)
    assert got == [('loss', '400', 'loss'), ('tie', '500', 'tie'), ('win', '550', 'win')]     # A, R1, PD
    assert html.count('<li>Gamma 0v0, no baiting: <span class="loss">450</span> (loss)') == 3
    job['view']['setting'] = 'rank1'
    job['results'] = _job(0, [[2, 14, 7]], setting='rank1')['results']
    html = node_run(job)['html']
    assert re.findall(r'1v1: <span class="\w+">(\d+)</span>', html) == ['600', '598', '597']
    assert html.count('<li>Gamma 0v0, no baiting: <span class="win">550</span> (win)') == 3
    assert 'vs SP-rank-1-IV opponents' in html and 'PvPoke-default-IV' not in html


def test_chooser_lists_the_meta_in_order_without_cards(node_run):
    job = _job(0, [])
    job['view']['mon'] = None
    out = node_run(job)
    t = parse(out['html'])
    assert [e['attrs']['data-mon'] for e in t.els if 'data-mon' in e['attrs']] == ['0', '1', '2']
    assert 'Your Pokemon' in out['html'] and 'mine-card' not in out['html']
    assert [e['attrs']['aria-label'] for e in t.els if 'data-mon' in e['attrs']][1] == 'Beta (Shadow): open My Pokemon'


@pytest.mark.local_artifacts
def test_vegas_cramorant_and_shadow_quagsire(node_run):
    from tests.test_meta_report_js import _real_manifest
    _real_manifest()                      # skips: no export, or one older than the format
    load_script('meta_export')                         # puts src/ on sys.path for the builder
    BP = load_script('build_meta_report_page')
    cases = [{'mon': 'cramorant', 'ivs': [[2, 14, 7], [0, 15, 14]], 'setting': s} for s in ('pvpoke', 'rank1')]
    cases.append({'mon': 'quagsire_shadow', 'ivs': [[0, 15, 15]], 'setting': 'pvpoke'})
    out = node_run({'op': 'vegas', 'data': str(EXPORT_DIR), 'query': '?league=great&mons=melmetal,quagsire,'
                    'quagsire_shadow,lopunny,cramorant,florges,ninetales,ninetales_shadow,corsola_galarian,'
                    'hydreigon_shadow,clefable,clodsire,altaria,guzzlord',
                    'damage_data': BP.damage_data(EXPORT_DIR), 'cases': cases}, timeout=600)
    if 'skip' in out:
        pytest.skip('engine function missing: ' + out['skip'])
    for key, o in out.items():
        html = o['html']
        assert_clean(html)
        t = parse(html)
        cards = by_class(t, 'mine-card')
        assert [c['attrs']['data-copy'] for c in cards] == [e['key'] for e in o['entries']]
        for c, r in zip(cards, o['results']):
            C, txt = r['counts'], text_of(c)
            assert f'{C["cmp"]["first"]} / {C["cmp"]["of"]} wins CAP' in txt
            assert f'{C["fast"]["reached"]} / {C["fast"]["of"]} fast-move steps reached' in txt
            assert f'{C["decided"]["won"]} / {C["decided"]["of"]} IV-decided scenarios won' in txt
        # the per-opponent rows add up to each card's IV-decided numeral and fast steps
        tb = section(html, '<section class="mine-table"')
        for e, r in zip(o['entries'], o['results']):
            got = [tuple(map(int, x)) for x in re.findall(rf'<b>{e["key"]}</b> (\d+)/(\d+)', tb)]
            assert sum(w for w, _ in got) == r['counts']['decided']['won'] + r['counts']['fast']['reached']
            assert sum(d for _, d in got) == r['counts']['decided']['of'] + r['counts']['fast']['of']
        R = _rulers(html)
        assert list(R) == (['raw_atk', 'atk', 'def'] if o['shadow'] else ['raw_atk', 'def'])
        assert len(re.findall(r'<tr(?: class="r1loss")?><th scope="row">', tb)) == 14
        if key.startswith('cramorant'):
            assert 'Gulp Missile damage is not in the damage steps.' in html
            assert sum(len(r['heads']) for r in R.values()) >= 10
    # SPEC 6.2 copy-card values (prep mockup), confirmed by the engine's copyLines (vs PvPoke-default opponents)
    cr = {e['key']: r['counts'] for e, r in zip(out['cramorant|pvpoke']['entries'], out['cramorant|pvpoke']['results'])}
    assert {k: (c['cmp']['first'], c['cmp']['of'], c['fast']['reached'], c['fast']['of']) for k, c in cr.items()
            if k != 'PD'} == {'A': (13, 14, 10, 10), 'B': (10, 14, 5, 10), 'R1': (11, 14, 6, 10)}


def test_mine_on_the_strat_play_counts_the_strat(node_run, tmp_path):
    """A meta whose file carries both plays, shown on the strat: each card's
    'IV-decided scenarios won' and the per-opponent table read the strat's
    baiting mode, so both equal the strat-only file's numbers. Pre-fix the
    card (copyLines) counted the PvPoke play's outcome (MEASURED: B =
    7/13/4 at the pvpoke setting showed 4 / 4, 0 / 4 on the strat), and a
    per-opponent lookup by the bare setting name finds no mode on a strat
    report (TypeError)."""
    import copy
    import numpy as np
    from tests.test_meta_export import _write_blob, make_state
    from tests.test_meta_report_js import ME, MA, _random_ivs, _shifted_scores, _with_strat
    refs = [(0, 15, 15), (4, 15, 13)]                     # SP rank 1 and the PvPoke default
    ivs = [iv for iv in _random_ivs(300, 3) if iv not in refs][:298] + refs
    core = ME.read_core(ME.build_core(make_state(ivs=ivs), 0))
    pv, stv = _shifted_scores(core, 0.0), _shifted_scores(core, 3.0)
    out = tmp_path / 'export'
    (tmp_path / 'b').mkdir()
    ME.export_blob(_write_blob(tmp_path / 'b', _with_strat(make_state(ivs=ivs, scores=copy.deepcopy(pv)), stv)), out)
    ME.write_manifest(out)
    strat = ME.read_core(ME.build_core(make_state(ivs=ivs, scores=stv), 0))
    rep = MA.compile_meta_report([strat], ['Azumarill', 'Registeel'])
    ms = {'report': rep, 'cmp': MA.cmp_pairs([strat]), 'damage': None, 'files': [strat]}
    sp, h = strat['spreads'], strat['header']
    top = int(np.argmax(sp['raw_atk']))
    copies = [[int(sp[k][top]) for k in ('atk_iv', 'def_iv', 'hp_iv')], [7, 13, 4]]

    def mirror_won(ivs, setting):
        """(won, decided) against Azumarill on the strat-only file, the setting's baiting mode."""
        row = next(r for r in range(len(sp['atk_iv'])) if [sp['atk_iv'][r], sp['def_iv'][r], sp['hp_iv'][r]] == ivs)
        m = next(x['index'] for x in h['modes'] if x['name'] == setting)
        cells = [c for c in rep['focals'][0]['cells'] if c['opponent'] == 'Azumarill' and MA.cell_class(c) != 'none']
        sc = [x['label'] for x in h['scenarios']]
        return (sum(bool(strat['win'][m, h['opponent_names'].index('Azumarill'), sc.index(c['scenario']), row])
                    for c in cells), len(cells))
    cases = [{'mon': 'azumarill', 'ivs': copies, 'setting': s} for s in ('pvpoke', 'rank1')]
    res = node_run({'op': 'vegas', 'data': str(out), 'query': '?league=great&mons=azumarill,registeel',
                    'play': 'pogodives', 'cases': cases})
    assert 'skip' not in res, res
    won = []
    for key, o in res.items():
        setting = key.split('|')[1]
        assert o['play'] == 'pogodives'
        html = o['html']
        assert_clean(html)
        cards = by_class(parse(html), 'mine-card')
        assert [c['attrs']['data-copy'] for c in cards] == ['A', 'B', 'R1', 'PD']
        tb = section(html, '<section class="mine-table"')
        for c, e, r in zip(cards, o['entries'], o['results']):
            C = r['counts']
            assert f'{C["decided"]["won"]} / {C["decided"]["of"]} IV-decided scenarios won' in text_of(c)
            want = MA.copy_lines(ms, 0, e['ivs'], setting)['counts']['decided']
            assert C['decided'] == want, (key, e['key'], C['decided'], want)
            # the table's mirror row (the only meta Pokemon with a file) = the strat-only recount
            got = [tuple(map(int, x)) for x in re.findall(rf'<b>{e["key"]}</b> (\d+)/(\d+)', tb)]
            assert got == [mirror_won(e['ivs'], setting)], (key, e['key'], got)
            won.append(C['decided']['won'])
    # non-trivial: IV-decided cells exist and the copies' wins differ
    assert min(r['counts']['decided']['of'] for o in res.values() for r in o['results']) >= 4
    assert len(set(won)) >= 2 and max(won) >= 1
