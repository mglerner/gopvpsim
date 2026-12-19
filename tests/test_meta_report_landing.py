"""The meta-report page's landing views (scripts/meta_report_landing.js and
the typeahead in meta_report_common.js), rendered under node.

What is pinned (rendered strings, parsed with html.parser / xml.etree):

* the four headline tiles print headlineCounts' numbers with their fixed
  labels, tile 3 follows the opponent-IV setting, tiles 1 and 4 wait for the
  report;
* the attack ladder: one row per Pokemon in top-200-median order, its bins
  equal a direct count, one top-200 path / diamond / ring per row, and its
  attack-threshold marks account for every attack finding exactly once (no
  damage-breakpoint marks on it);
* the matrix is the only pair picker: n x n cell buttons whose labels carry
  the cell's counts, "!" on exactly the cells where SP rank 1 loses, headers
  that open My Pokemon, no roster;
* the selection bar lists no Pokemon; the typeahead cases of the spec;
* every storyline kind renders its template with the record's numbers;
* no "NaN" / "undefined" / "Infinity", every SVG parses as XML, no British
  spellings.

The view context (index, facts, headline counts, storylines) of a model
loaded from export files (the 'model' op: the synthetic export and the real
Vegas meta) comes from the engine's own analysis functions, so the views are
pinned against the shapes the page really gets. Hand-built models (the
'hand' op) use small test-only fixtures of the same documented shapes
(FIXTURES below; not a reference implementation) so a test can set any
count it needs.
"""
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import REPO_ROOT, load_script, strip_js
from tests.test_meta_report_js import EXPORT_DIR, _real_manifest, _vegas_paths, synth_export  # noqa: F401

MA = load_script('meta_analysis')
ME = load_script('meta_export')

# the directory the page's JS is loaded from (a mutation run points it at a copy)
SCRIPTS_DIR = REPO_ROOT / 'scripts'

pytestmark = pytest.mark.node

# Test-only builders of the view context, per the documented shapes
# (INTERFACES.md / SPEC 3.1-3.3): metaIndex, pairFacts, headlineCounts,
# selectStorylines. They stand in for the engine's functions in this file.
FIXTURES = r"""
function fxShort(name) {
  const m = /^(.*) \((Galarian|Alolan|Hisuian|Paldean)\)$/.exec(name);
  if (m) return m[2][0] + '. ' + m[1];
  return name.replace(/ \(Shadow\)$/, ' (S)');
}
function fxIndex(MR, model) {
  const fname = h => h.species + (h.shadow ? ' (Shadow)' : '');
  const mons = model.cmp.pokemon.map((p, i) => {
    const fi = model.files.findIndex(f => fname(f.core.header) === p.name);
    const f = model.files[fi], h = f.core.header;
    return { i, name: p.name, short: fxShort(p.name), species: h.species, shadow: !!h.shadow,
      key: MR.monKey(f.id, f.moveset), fi, types: model.damage && model.damage.pokemon ? model.damage.pokemon[i].types : [],
      form_change: !!h.focal.form_change, moveset_label: h.moveset.label };
  });
  return { mons, byName: new Map(mons.map(m => [m.name, m])), byKey: new Map(mons.map(m => [m.key, m])) };
}
function fxFacts(MR, model, index) {
  const cmp = model.cmp, n = cmp.pokemon.length;
  const nz = a => a.filter(v => v > 0).length;
  const cells = [];
  for (let a = 0; a < n; a++) {
    const row = [];
    for (let b = 0; b < n; b++) {
      const fast = { pvpoke: 0, rank1: 0 };
      for (const e of (model.damage ? model.damage.entries : [])) {
        if (e.kind !== 'fast') continue;
        if (!((e.view === 'bulk' && e.defender === a && e.attacker === b) || (e.view === 'break' && e.attacker === a && e.defender === b))) continue;
        for (const s of ['pvpoke', 'rank1']) if (e.by_setting[s] && nz(e.by_setting[s].n_top) >= 2) fast[s]++;
      }
      let decided = null, r1loss = null, simulated = true;
      if (model.report) {
        const foc = model.report.focals[index.mons[a].fi], B = index.mons[b].name;
        decided = 0; r1loss = 0;
        simulated = foc.missing_opponents.indexOf(B) < 0;
        for (const c of foc.cells) {
          if (c.opponent !== B) continue;
          const cl = MR.cellClass(c);
          if (cl !== 'none') decided++;
          if (cl === 'loss') r1loss++;
        }
      }
      row.push({ cmp: cmp.pairs[a * n + b].top.class === 'depends', fast, decided, r1loss, simulated });
    }
    cells.push(row);
  }
  return { n, cells };
}
function fxHeadline(facts, summary) {
  const n = facts.n, C = facts.cells;
  let pairs = 0, nonmirror = 0, any = 0, cmpn = 0;
  const fe = { pvpoke: 0, rank1: 0 };
  for (let a = 0; a < n; a++) for (let b = a; b < n; b++) {
    pairs++;
    const x = C[a][b], y = C[b][a];
    if (a !== b) { nonmirror++; if (x.cmp) cmpn++; }
    if (x.cmp || ['pvpoke', 'rank1'].some(s => x.fast[s] > 0 || y.fast[s] > 0) || (x.decided || 0) + (y.decided || 0) > 0) any++;
  }
  for (let a = 0; a < n; a++) for (let b = 0; b < n; b++) if (a !== b) for (const s of ['pvpoke', 'rank1']) fe[s] += C[a][b].fast[s];
  return { pairs, nonmirror, pairs_any: summary ? any : null, cmp_nonmirror: cmpn, fast_entries: fe,
    decided: summary ? summary.headline.decided : null, r1_loses: summary ? summary.headline.rank1_loses : null,
    simulated: summary ? summary.headline.simulated : null };
}
function fxStories(MR, model, index, facts, setting) {
  const cmp = model.cmp, n = cmp.pokemon.length, C = facts.cells, out = [];
  const eq = (x, y) => x.length === y.length && x.every((v, k) => v === y[k]);
  const k1 = MR.cmpDefaultPair(cmp);
  if (k1 !== null) {
    let p = cmp.pairs[k1], q = cmp.pairs[p.b * n + p.a];
    if (q.top.pairs_first > p.top.pairs_first) [p, q] = [q, p];
    out.push({ kind: 'S1', a: p.a, b: p.b, cell: null, nums: { p_first: p.top.pairs_first, p_tie: p.top.pairs_tie,
      n_pairs: p.top.n_pairs, r1: p.rank1_vs_rank1 } });
  }
  if (model.report) {
    let best = null;
    const fsum = (a, b) => C[a][b].fast.pvpoke + C[b][a].fast.pvpoke;
    for (let a = 0; a < n; a++) for (let b = a + 1; b < n; b++) {
      const k = C[a][b].decided + C[b][a].decided;
      if (k >= 1 && (!best || k > best.k || (k === best.k && fsum(a, b) > best.f))) best = { a, b, k, f: fsum(a, b) };
    }
    if (best) out.push({ kind: 'S3', a: best.a, b: best.b, cell: null, nums: { ka: C[best.a][best.b].decided, kb: C[best.b][best.a].decided } });
    let r = null;
    for (let f = 0; f < n; f++) for (let o = 0; o < n; o++) if (f !== o && C[f][o].r1loss >= 1 && (!r || C[f][o].r1loss > r.k)) r = { f, o, k: C[f][o].r1loss };
    if (r) {
      const foc = model.report.focals[index.mons[r.f].fi];
      const sc = foc.cells.filter(c => c.opponent === index.mons[r.o].name && MR.cellClass(c) === 'loss').map(c => c.scenario);
      const ref = foc.references.find(x => x.name === 'sp_rank_1');
      out.push({ kind: 'S4', a: r.f, b: r.o, cell: sc[0], nums: { k: r.k, scenarios: sc, ivs: ref.ivs } });
    }
  }
  if (model.damage) {
    const E = model.damage.entries;
    let b5 = null;
    E.forEach((e, ix) => {
      if (e.kind !== 'fast' || e.attacker === e.defender) return;
      const v = e.view === 'bulk' ? e.defender : e.attacker, T = model.damage.pokemon[v].top_n, st = e.by_setting[setting];
      for (let k = 1; k < st.damage.length; k++) {
        const reach = st.n_top.slice(k).reduce((x, y) => x + y, 0);
        if (reach <= 0 || reach >= T) continue;
        const d = Math.abs(2 * reach - T);
        if (!b5 || d < b5.d) b5 = { d, e, ix, k, reach, T, st };
      }
    });
    if (b5) {
      const v = b5.e.view === 'bulk' ? b5.e.defender : b5.e.attacker, o = v === b5.e.attacker ? b5.e.defender : b5.e.attacker;
      out.push({ kind: 'S5', a: v, b: o, cell: null, nums: { entry: b5.ix, k: b5.k, reach: b5.reach, below: b5.T - b5.reach,
        d0: b5.st.damage[b5.k - 1], d1: b5.st.damage[b5.k], min: b5.st.min_stat[b5.k] } });
    }
    let b6 = null;
    E.forEach((e, ix) => {
      if (e.kind !== 'fast' || e.attacker === e.defender) return;
      const P = e.by_setting.pvpoke, R = e.by_setting.rank1;
      const reach = (st, j) => st.n_top.slice(j).reduce((x, y) => x + y, 0);
      for (let j = 1; j < P.damage.length; j++) {
        const jr = R.damage.indexOf(P.damage[j]);
        if (jr < 1) continue;
        const rp = reach(P, j), rr = reach(R, jr), sw = Math.abs(rp - rr);
        if (sw >= MR.MIN_STORY_SWING && (!b6 || sw > b6.sw)) b6 = { sw, e, ix, d: P.damage[j], rp, rr };
      }
    });
    if (b6) {
      const v = b6.e.view === 'bulk' ? b6.e.defender : b6.e.attacker, o = v === b6.e.attacker ? b6.e.defender : b6.e.attacker;
      out.push({ kind: 'S6', a: v, b: o, cell: null, nums: { entry: b6.ix, d: b6.d, rp: b6.rp, rr: b6.rr } });
    }
  }
  return out;
}
const REAL = { headlineCounts: null, selectStorylines: null };
/* real: the engine's metaIndex / pairFacts / headlineCounts / selectStorylines;
   else the fixtures (hand-built models) */
function fxInstall(MR, MRV, model, real) {
  if (REAL.headlineCounts === null) Object.assign(REAL, { headlineCounts: MR.headlineCounts, selectStorylines: MR.selectStorylines });
  if (real) {
    Object.assign(MR, REAL);
    return { index: MR.metaIndex(model), facts: MR.pairFacts(model) };
  }
  const index = fxIndex(MR, model), facts = fxFacts(MR, model, index);
  MR.headlineCounts = fxHeadline;
  MR.selectStorylines = (m, f, s) => fxStories(MR, m, index, f, s);
  return { index, facts };
}
"""

HARNESS = r"""
const D = process.argv[2];
const MR = require(D + '/meta_report_engine.js');
const MRV = require(D + '/meta_report_landing.js');
const fs = require('fs');
const job = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
""" + FIXTURES + r"""
async function modelFrom(j) {
  const session = MR.createSession({ dataPath: j.data + '/', damageData: j.damage_data,
    fetchBytes: async p => new Uint8Array(fs.readFileSync(p)),
    fetchJson: async p => JSON.parse(fs.readFileSync(p, 'utf8')) });
  await session.loadManifest();
  session.loadScores = async () => ({});          // the landing needs no exact scores
  return MR.runMeta(session, MR.parseQuery(j.query), {});
}
/* a model from hand-built CORE-like tables: [{species, shadow, raw_atk, sp_rank, refs}] */
function handModel(spec) {
  const files = spec.map(s => ({ id: s.species.toLowerCase() + (s.shadow ? '_shadow' : ''), moveset: 0,
    core: { header: { species: s.species, shadow: s.shadow, slug: s.species, focal: { form_change: false },
      moveset: { label: 'A / B' }, references: [{ name: 'sp_rank_1', row: s.refs[0] }, { name: 'pvpoke_default', row: s.refs[1] }] },
      spreads: { raw_atk: Float64Array.from(s.raw_atk), sp_rank: Uint16Array.from(s.sp_rank) } } }));
  const model = { league: 'great', files, opponents: files.map(f => f.core.header.species + (f.core.header.shadow ? ' (Shadow)' : '')),
    report: null, damage: null, mons: [] };
  model.cmp = MR.cmpPairs(files.map(f => f.core));
  for (const f of files) f.core.header.opponent_names = model.opponents;      // every hand Pokemon is simulated vs every other
  return model;
}
function ctxFor(model, view, extra, real) {
  const fx = fxInstall(MR, MRV, model, real);
  MRV.sprites = extra && extra.sprites || {};
  return Object.assign({ model, index: fx.index, facts: fx.facts, summary: model.report ? MR.summarizeReport(model.report) : null,
    view: Object.assign({ pair: [null, null], cell: null, setting: 'pvpoke', hist: 'top', mode: null, mon: null, ivs: [], cmp: null }, view),
    cfg: { metas: extra && extra.metas || [], moveNames: extra && extra.moveNames || {} } }, extra && extra.query ? { query: extra.query } : {});
}
function renderAll(ctx, width) {
  const r = {};
  for (const [k, f] of [['masthead', () => MRV.renderMasthead(ctx)], ['tiles', () => MRV.renderTiles(ctx)],
    ['ladder', () => MRV.renderLadder(ctx, width)], ['matrix', () => MRV.renderMatrix(ctx)],
    ['selbar', () => MRV.renderSelectionBar(ctx)], ['stories', () => MRV.renderStorylines(ctx)]]) r[k] = f();
  return r;
}
function facts(ctx) {
  const LR = MRV.ladderRows(ctx.model);
  return { index: ctx.index.mons, facts: ctx.facts, ladder: LR, headline: MR.headlineCounts(ctx.facts, ctx.summary),
    findings: ctx.summary ? ctx.summary.findings : null, stories: ctx.summary ? MR.selectStorylines(ctx.model, ctx.facts, ctx.view.setting) : null,
    entries: ctx.model.damage ? ctx.model.damage.entries.map(e => ({ view: e.view, attacker: e.attacker, defender: e.defender, move: e.move })) : null,
    opponents: ctx.model.opponents, cmp_top: ctx.model.cmp.pairs.map(p => p.top) };
}
async function run(j) {
  if (j.op === 'hand') {
    const model = handModel(j.spec);
    if (j.damage) model.damage = j.damage;
    const ctx = ctxFor(model, j.view || {}, j.extra, j.real);
    if (j.summary) ctx.summary = j.summary;                 // hand-built findings / headline
    for (const [a, b, patch] of (j.patch_cells || [])) Object.assign(ctx.facts.cells[a][b], patch);
    if (j.stories) MR.selectStorylines = () => j.stories;   // hand-built storyline records
    return { facts: facts(ctx), html: renderAll(ctx, j.width || 1200) };
  }
  if (j.op === 'model') {
    const model = await modelFrom(j);
    const out = { renders: [] };
    for (const v of j.views) {
      const m = v.no_report ? Object.assign({}, model, { report: null }) : model;
      const ctx = ctxFor(m, v.view || {}, j.extra, true);
      out.renders.push({ html: renderAll(ctx, v.width || 1200), facts: facts(ctx) });
    }
    return out;
  }
  if (j.op === 'calls') {
    return j.calls.map(c => {
      try { return { ok: true, value: MRV[c.fn].apply(null, c.args) }; }
      catch (e) { return { ok: false, message: e.message }; }
    });
  }
  if (j.op === 'typeahead') {
    const index = { mons: j.mons };
    return j.texts.map(t => { const r = MRV.resolveTypeahead(t, index); return { res: r, list: MRV.renderTypeaheadList(r, index) }; });
  }
  throw new Error('unknown op ' + j.op);
}
run(job).then(r => process.stdout.write(JSON.stringify(r)),
  e => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack) })); process.exit(1); });
"""


@pytest.fixture(scope='module')
def node_land(tmp_path_factory):
    d = tmp_path_factory.mktemp('mrland')
    h = d / 'harness.js'
    h.write_text(HARNESS)
    counter = [0]

    def run(job, timeout=300):
        counter[0] += 1
        jp = d / f'job{counter[0]}.json'
        jp.write_text(json.dumps(job))
        res = subprocess.run(['node', str(h), str(SCRIPTS_DIR), str(jp)], capture_output=True,
                             text=True, timeout=timeout)
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
        return json.loads(res.stdout)
    return run


# ------------------------------------------------------------------ helpers

class _Tags(HTMLParser):
    """Every start tag with its attributes, and the text, of an HTML string."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.tags, self.text = [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


def tags(html, tag=None, **attr):
    """Start tags of ``html`` (optionally named ``tag`` and having every
    attribute in ``attr``; value None = present with any value)."""
    out = []
    for t, a in _Tags(html).tags:
        if tag and t != tag:
            continue
        if all(k.replace('_', '-') in a and (v is None or a[k.replace('_', '-')] == v) for k, v in attr.items()):
            out.append(a)
    return out


def text_of(html):
    return ' '.join(' '.join(_Tags(html).text).split())


def svgs(html):
    return re.findall(r'<svg\b.*?</svg>', html, re.S)


def check_clean(html_by_part):
    """No NaN / undefined / Infinity / null text anywhere; every SVG is XML."""
    n_svg = 0
    for part, html in html_by_part.items():
        for bad in ('NaN', 'undefined', 'Infinity', '[object'):
            assert bad not in html, (part, bad, html[max(0, html.find(bad) - 200):html.find(bad) + 100])
        assert not re.search(r'\bnull\b', text_of(html)), part
        for s in svgs(html):
            ET.fromstring(s)
            n_svg += 1
    return n_svg


# a three-Pokemon hand model: two species with overlapping top-200 attack
# ranges (a CAP race), one far below; 400 spreads each, top 200 = rank 0..199
def _hand_spec():
    rng = np.random.default_rng(3)
    spec = []
    for species, shadow, mu in (('Alpha', False, 120.0), ('Beta', False, 119.5), ('Gamma', True, 100.0)):
        raw = np.round(mu + rng.normal(0, 2.0, 400), 3)
        rank = rng.permutation(400)
        spec.append({'species': species, 'shadow': shadow, 'raw_atk': raw.tolist(), 'sp_rank': rank.tolist(),
                     'refs': [int(np.argmin(rank)), 7]})
    return spec


def _py_ladder(spec, top_n=200):
    """The ladder rows computed directly with numpy (the test's reference)."""
    allx = np.concatenate([np.array(s['raw_atk']) for s in spec])
    lo, hi = int(np.floor(allx.min())) - 1, int(np.ceil(allx.max())) + 1
    width = 1.0 if hi - lo > 80 else 0.5
    nb = int(np.ceil((hi - lo) / width))
    rows = []
    for s in spec:
        x, rank = np.array(s['raw_atk']), np.array(s['sp_rank'])
        order = np.lexsort((np.arange(len(x)), rank))[:top_n]
        top = x[order]
        b_all = np.minimum(nb - 1, np.floor((x - lo) / width).astype(int))
        b_top = np.minimum(nb - 1, np.floor((top - lo) / width).astype(int))
        rows.append({'bins_all': np.bincount(b_all, minlength=nb).tolist(),
                     'bins_top': np.bincount(b_top, minlength=nb).tolist(),
                     'median_top': float(np.sort(top)[len(top) // 2])})
    return lo, hi, width, rows


# ------------------------------------------------------------- hand model

def test_ladder_rows_equal_a_direct_count(node_land):
    spec = _hand_spec()
    js = node_land({'op': 'hand', 'spec': spec})
    lad = js['facts']['ladder']
    lo, hi, width, rows = _py_ladder(spec)
    assert (lad['lo'], lad['hi'], lad['bin']) == (lo, hi, width)
    assert [r['i'] for r in lad['rows']] == [0, 1, 2]
    for r, p in zip(lad['rows'], rows):
        assert r['bins_all'] == p['bins_all'] and r['bins_top'] == p['bins_top']
        assert r['median_top'] == p['median_top']
        assert sum(r['bins_all']) == 400 and sum(r['bins_top']) == 200
    med = [p['median_top'] for p in rows]
    assert [r['order'] for r in lad['rows']] == [sorted(range(3), key=lambda i: (-med[i], i)).index(i) for i in range(3)]
    # Alpha and Beta race in the top 200; Gamma races nobody
    assert lad['rows'][0]['partners'] == [1] and lad['rows'][1]['partners'] == [0] and lad['rows'][2]['partners'] == []
    # wide spans switch to 1.0-wide bins
    wide = [dict(s) for s in spec]
    wide[2] = dict(wide[2], raw_atk=[v - 60 for v in wide[2]['raw_atk']])
    lad2 = node_land({'op': 'hand', 'spec': wide})['facts']['ladder']
    assert lad2['bin'] == 1.0 and (lad2['lo'], lad2['hi'], lad2['bin']) == _py_ladder(wide)[:3]


def test_ladder_svg_rows_marks_and_focus(node_land):
    spec = _hand_spec()
    js = node_land({'op': 'hand', 'spec': spec})
    lad, html = js['facts']['ladder'], js['html']['ladder']
    svg = svgs(html)
    assert len(svg) >= 1
    main = ET.fromstring(max(svg, key=len))
    rows = [g for g in main.iter('g') if g.get('data-focus') is not None]
    by_order = sorted(lad['rows'], key=lambda r: r['order'])
    assert [int(g.get('data-focus')) for g in rows] == [r['i'] for r in by_order]
    assert all(g.get('role') == 'button' and g.get('tabindex') == '0' for g in rows)
    assert html.count('class="lad-top"') == 3 and html.count('class="lad-all"') == 3
    assert html.count('<rect class="lad-r1"') == 3 + 1 and html.count('<circle class="lad-pd"') == 3 + 1   # + legend
    assert 'coin-flip CAP partners (top 200)' in html and 'Rows sorted by top-200 median pre-shadow Attack' in html
    # aria label: range, references, partners
    g0 = next(g for g in rows if g.get('data-focus') == '0')
    assert re.match(r'Alpha: top 200 pre-shadow Attack \d+\.\d\d-\d+\.\d\d; SP rank 1 \d+\.\d\d; PvPoke default \d+\.\d\d; '
                    r'1 coin-flip partner$', g0.get('aria-label'))
    # with A chosen: the right column is "A first in" with A's band and lines
    js2 = node_land({'op': 'hand', 'spec': spec, 'view': {'pair': [0, None]}})
    h2 = js2['html']['ladder']
    assert 'Alpha wins CAP in' in h2 and 'class="lad-band"' in h2 and 'class="lad-fr1"' in h2
    assert 'coin-flip CAP partners' not in h2
    assert re.search(r'>\d+\.\d%</text>', h2)
    assert '>always</text>' in h2                     # Alpha vs Gamma: Alpha's whole top 200 is above
    # phone width: count-only right column, short names
    h3 = node_land({'op': 'hand', 'spec': spec, 'width': 390})['html']['ladder']
    assert 'viewBox="0 0 390 ' in h3 and 'CAP coin flips' in h3 and 'class="lad-pn"' in h3
    check_clean(js['html'])
    check_clean(js2['html'])


def test_matrix_and_selection_bar_on_the_hand_model(node_land):
    spec = _hand_spec()
    # (0, 2): Gamma not in Alpha's pool -- never drawn as a loss even if a count says so
    js = node_land({'op': 'hand', 'spec': spec, 'view': {'pair': [0, 1]},
                    'patch_cells': [[0, 2, {'simulated': False, 'decided': 2, 'r1loss': 1}]]})
    mx, sel = js['html']['matrix'], js['html']['selbar']
    cells = tags(mx, 'button', data_pair=None)
    ns = cells[2]
    assert 'nosim' in ns['class'].split() and 'r1l' not in ns['class'].split()
    assert ns['aria-label'].endswith("not simulated (Gamma (Shadow) is not in Alpha's opponent pool). Opens the pair.")
    ns_svg = re.search(r'data-pair="0,2".*?</button>', mx, re.S).group(0)
    assert '>n/s</text>' in ns_svg and 'g-bang' not in ns_svg and 'g-num' not in ns_svg
    cells = cells[:2] + cells[3:]
    assert len(cells) == 8 and [c['data-pair'] for c in cells] == [f'{a},{b}' for a in range(3) for b in range(3) if (a, b) != (0, 2)]
    pressed = [c['data-pair'] for c in cells if c['aria-pressed'] == 'true']
    assert pressed == ['0,1']
    assert [c['data-pair'] for c in cells if 'mirsel' in c['class'].split()] == ['1,0']
    assert [c['data-pair'] for c in cells if 'mir' in c['class'].split()] == ['0,0', '1,1', '2,2']
    assert [c['data-pair'] for c in cells if c['tabindex'] == '0'] == ['0,1']
    # no report yet: no numerals, the label says so
    assert all('IV-decided scenarios not computed yet' in c['aria-label'] for c in cells)
    assert 'CAP race in the top 200' in cells[1]['aria-label'] and 'no CAP race' in cells[4]['aria-label']   # (0,1); (1,2)
    heads = tags(mx, 'button', data_mon=None)
    assert sorted(int(h['data-mon']) for h in heads) == [0, 0, 1, 1, 2, 2]
    assert all(h['aria-label'].endswith(': open My Pokemon') for h in heads)
    # selection bar: both slots filled, swap and clear enabled, typeahead combobox, no Pokemon list
    assert [b['data-mon'] for b in tags(sel, 'button', data_mon=None)] == ['0', '1']
    swap = tags(sel, 'button', data_action='swap')[0]
    assert swap['aria-label'] == 'Swap A and B' and 'disabled' not in swap
    inp = tags(sel, 'input')[0]
    assert inp['role'] == 'combobox' and inp['aria-autocomplete'] == 'list' and inp['aria-controls'] == 'ta-list'
    assert inp['placeholder'] == 'Type two names, e.g. qua cle'
    assert 'Gamma' not in text_of(sel) and 'Gamma' not in sel
    # empty and A-only bars
    e = node_land({'op': 'hand', 'spec': spec})['html']['selbar']
    assert text_of(e).count('pick in the matrix') == 2 and not tags(e, 'button', data_mon=None)
    assert 'disabled' in tags(e, 'button', data_action='swap')[0] and 'disabled' in tags(e, 'button', data_action='clear')[0]
    a = node_land({'op': 'hand', 'spec': spec, 'view': {'pair': [2, None]}})
    assert 'Pick B in the matrix' in a['html']['selbar']
    assert 'row-a' in [t.get('class') for t in tags(a['html']['matrix'], 'tr')]


def _finding(opp, t, direction, cmp='none', highlight=False, scen=('1v1',)):
    return {'focal': 'Alpha', 'focal_index': 0, 'opponent': opp, 'opponent_index': 1, 'stat': 'atk',
            'direction': direction, 'thresholds': [t, t + 1.0], 'cmp': cmp, 'scenarios': list(scen),
            'rank1': 'loss' if highlight else 'win', 'rank1_outcomes': ['win', 'win'], 'highlight': highlight,
            'win_lo': [1, 2], 'win_hi': [1, 2]}


HAND_HEADLINE = {'decided': 3, 'rank1_loses': 1, 'simulated': 27}

# fake damage entries: only the fields the storyline text reads
HAND_DAMAGE = {'entries': [{'view': 'break', 'attacker': 0, 'defender': 1, 'move': 'MUD_SHOT'},
                           {'view': 'bulk', 'attacker': 2, 'defender': 1, 'move': 'COUNTER'}]}

HAND_STORIES = [
    {'kind': 'S1', 'a': 1, 'b': 0, 'cell': None, 'nums': {'p_first': 18000, 'p_tie': 4000, 'n_pairs': 40000, 'r1': 'ties'}},
    {'kind': 'S3', 'a': 0, 'b': 2, 'cell': None, 'nums': {'ka': 3, 'kb': 1}},
    {'kind': 'S4', 'a': 2, 'b': 0, 'cell': '2v1', 'nums': {'k': 1, 'scenarios': ['2v1'], 'ivs': [0, 15, 14]}},
    {'kind': 'S5', 'a': 0, 'b': 1, 'cell': None, 'nums': {'entry': 0, 'k': 1, 'reach': 88, 'below': 112, 'd0': 3, 'd1': 4,
                                                          'min': 121.034}},
    {'kind': 'S6', 'a': 1, 'b': 2, 'cell': None, 'nums': {'entry': 1, 'd': 7, 'rp': 40, 'rr': 155}},
]


def test_storyline_s4_without_rank1_ivs(node_land):
    """The engine's S4 record carries ivs: null when the SP rank 1 spread's
    IVs are unknown; the card then names no IVs (it used to throw on join)."""
    s4 = dict(HAND_STORIES[2], nums=dict(HAND_STORIES[2]['nums'], ivs=None))
    js = node_land({'op': 'hand', 'spec': _hand_spec(), 'damage': HAND_DAMAGE, 'stories': [s4],
                    'summary': {'findings': [], 'headline': HAND_HEADLINE}})
    check_clean(js['html'])
    body = text_of(js['html']['stories'].split('data-story="S4"')[1].split('</button>')[0].split('>', 1)[1])
    assert body.endswith('Fresh 1v1 vs Alpha: SP rank 1 Gamma (Shadow) loses 1 scenario (2v1) that other Gamma (Shadow) '
                         'spreads win, under both opponent-IV settings.')


def test_tiles_without_damage_steps_say_unavailable_not_null(node_land):
    """No damage steps (the damage table failed to load): the real
    headlineCounts gives fast_entries null; tile 3 shows n/a, tile 1 says it
    counted without them, and the pair-state line says so too. Never the
    word "null" (the bug: "null fast-move steps")."""
    spec = _hand_spec()
    land = node_land({'op': 'hand', 'spec': spec, 'real': True})
    pair = node_land({'op': 'hand', 'spec': spec, 'real': True, 'view': {'mode': 'mine'}})
    t, line = text_of(land['html']['tiles']), text_of(pair['html']['tiles'])
    assert 'null' not in t and 'null' not in line and 'undefined' not in t + line
    assert 'n/a fast-move damage steps inside a top 200' in t and 'damage steps unavailable' in t
    assert 'pairings (without damage steps)' in line and 'damage steps unavailable' in line
    # positive control: with damage steps the same tiles show a number
    withd = node_land({'op': 'hand', 'spec': spec})
    assert 'n/a' not in text_of(withd['html']['tiles']) and 'unavailable' not in text_of(withd['html']['tiles'])


def test_storyline_templates_and_mark_merging_on_hand_records(node_land):
    """Every storyline kind's template on hand records (ties, singulars, both
    damage views), and the ladder's mark merging (same direction within 4 px
    merges; the other direction never does)."""
    finds = [_finding('Beta', 120.0, 1, 'both'), _finding('Beta', 120.05, -1), _finding('Gamma (Shadow)', 120.1, 1, highlight=True),
             _finding('Beta', 125.0, 1)]
    js = node_land({'op': 'hand', 'spec': _hand_spec(), 'damage': HAND_DAMAGE, 'stories': HAND_STORIES,
                    'summary': {'findings': finds, 'headline': HAND_HEADLINE}, 'view': {'setting': 'rank1'},
                    'extra': {'moveNames': {'MUD_SHOT': 'Mud Shot'}}})
    h = js['html']
    check_clean(h)
    cards = {c['data-story']: c for c in tags(h['stories'], 'button', data_story=None)}
    assert list(cards) == ['S1', 'S3', 'S4', 'S5', 'S6'] and cards['S4']['data-cell'] == '2v1'
    assert 'data-cell' not in cards['S1']
    body = {k: text_of(h['stories'].split(f'data-story="{k}"')[1].split('</button>')[0].split('>', 1)[1]) for k in cards}
    # (no sprite files staged: each card's two sprite discs show three letters first)
    assert body['S1'] == ('Closest CAP race Bet Alp Beta / Alpha 45.0% wins CAP Beta wins CAP in 45.0% of top-200 x top-200 '
                          'pairings with Alpha; exact ties 10.0%. SP rank 1 vs SP rank 1: exact tie.')
    assert body['S3'].endswith('4 of 18 Fresh 1v1: one stat decides 4 of the 18 shield scenarios of Alpha vs Gamma (Shadow) '
                               "(3 with Alpha's IVs, 1 with Gamma (Shadow)'s).")
    assert body['S4'].endswith('1 scenario Fresh 1v1 vs Alpha: SP rank 1 Gamma (Shadow) (0/15/14) loses 1 scenario (2v1) '
                               'that other Gamma (Shadow) spreads win, under both opponent-IV settings.')
    # the figure names what each side does (88 do 4, 112 do 3), not a bare "112 / 88"
    assert body['S5'].endswith("88 do 4 . 112 do 3 (top 200) Alpha's Mud Shot does 4 instead of 3 per hit to Beta at "
                               'effective Attack >= 121.03: 88 of its top 200 (vs SP-rank-1-IV Beta).')
    assert body['S6'].endswith('40 -> 155 of top 200 Beta takes 7 or less per Counter from Gamma (Shadow) with 40 of its top '
                               '200 vs PvPoke-default Gamma (Shadow) and 155 vs SP-rank-1-IV Gamma (Shadow).')
    # marks: 120.0 / 120.1 (right) merge; 120.05 (left) stays apart; 125 alone. Thresholds at the rank1 index (+1.0)
    marks = _ladder_marks(h['ladder'])
    got = sorted((m['n'], [t for _, t, _ in m['members']], m['members'][0][2]) for m in marks)
    assert got == [(1, ['121.05'], '<='), (1, ['126.00'], '>='), (2, ['121.00', '121.10'], '>=')]
    poly = {int(p['data-n']): p for p in tags(h['ladder'], 'polygon', data_n=None)}
    assert poly[2]['class'] == 'lad-tri cmp loss' and poly[2]['data-pair'] == '0,1' and poly[2]['data-cell'] == '1v1'
    assert "'!' = SP rank 1 loses it" in h['ladder']
    # the loss mark carries a drawn '!' (a glyph, not only a color); the others do not
    assert h['ladder'].count('class="lad-bang"') == sum('loss' in p['class'].split() for p in poly.values()) == 1


def test_grid_keyboard_moves(node_land):
    calls = [{'fn': 'gridMove', 'args': [k, 1, 1, 3]} for k in
             ('ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'Enter')]
    calls += [{'fn': 'gridMove', 'args': ['ArrowLeft', 0, 0, 3]}, {'fn': 'gridMove', 'args': ['ArrowDown', 2, 2, 3]}]
    got = [c['value'] for c in node_land({'op': 'calls', 'calls': calls})]
    assert got == [[1, 0], [1, 2], [0, 1], [2, 1], [1, 0], [1, 2], None, [0, 0], [2, 2]]


# ------------------------------------------------------------- typeahead

VEGAS_NAMES = ['Melmetal', 'Quagsire', 'Quagsire (Shadow)', 'Lopunny', 'Cramorant', 'Florges', 'Ninetales',
               'Ninetales (Shadow)', 'Corsola (Galarian)', 'Hydreigon (Shadow)', 'Clefable', 'Clodsire',
               'Altaria', 'Guzzlord']


def _ta_mons():
    def key(n):
        return n.lower().replace(' (shadow)', '_shadow').replace(' (galarian)', '_galarian')
    return [{'i': i, 'name': n, 'shadow': '(Shadow)' in n, 'key': key(n)} for i, n in enumerate(VEGAS_NAMES)]


def test_name_keys_and_typeahead_cases(node_land):
    mons = _ta_mons()
    keys = node_land({'op': 'calls', 'calls': [{'fn': 'nameKeys', 'args': [mons[2]]}, {'fn': 'nameKeys', 'args': [mons[8]]}]})
    assert keys[0]['value'] == ['quagsire', 'shadow', 'quagsire_shadow']
    assert keys[1]['value'] == ['corsola', 'galarian', 'corsola_galarian']
    ix = {n: i for i, n in enumerate(VEGAS_NAMES)}
    cases = {
        'qua cle': (ix['Quagsire'], ix['Clefable'], []),
        'qua qua': (ix['Quagsire'], ix['Quagsire (Shadow)'], []),
        'qua sha cle': (ix['Quagsire (Shadow)'], ix['Clefable'], []),
        'qua s cle': (ix['Quagsire (Shadow)'], ix['Clefable'], []),
        'Quagsire, Clefable': (ix['Quagsire'], ix['Clefable'], []),
        'cram/alt': (ix['Cramorant'], ix['Altaria'], []),
        'cramorant vs melmetal': (ix['Cramorant'], ix['Melmetal'], []),
        'nine nine': (ix['Ninetales'], ix['Ninetales (Shadow)'], []),
        'alt alt': (ix['Altaria'], ix['Altaria'], []),                  # one Altaria: a mirror
        'corsola_galarian guz': (ix['Corsola (Galarian)'], ix['Guzzlord'], []),
        'hydreigon': (ix['Hydreigon (Shadow)'], None, []),
        'xyz cle': (ix['Clefable'], None, ['xyz']),
        '': (None, None, []),
    }
    got = node_land({'op': 'typeahead', 'mons': mons, 'texts': list(cases)})
    for (text, (a, b, unres)), g in zip(cases.items(), got):
        assert (g['res']['a'], g['res']['b'], g['res']['unresolved']) == (a, b, unres), text
    # one partial token: up to 6 matches as options, list order
    one = node_land({'op': 'typeahead', 'mons': mons, 'texts': ['q', 'cl', 'c']})
    assert one[0]['res']['options'] == [ix['Quagsire'], ix['Quagsire (Shadow)']]
    assert one[1]['res']['options'] == [ix['Clefable'], ix['Clodsire']]
    assert len(one[2]['res']['options']) == 4         # Cramorant, Corsola (G), Clefable, Clodsire
    assert [o['data-pair'] for o in tags(one[1]['list']['options'], 'li', role='option')] == [str(ix['Clefable']), str(ix['Clodsire'])]
    lists = {t: g['list'] for t, g in zip(cases, got)}
    assert text_of(lists['qua cle']['options']) == 'Quagsire vs Clefable'
    assert tags(lists['qua cle']['options'], 'li')[0]['data-pair'] == f"{ix['Quagsire']},{ix['Clefable']}"
    assert lists['xyz cle']['message'] == 'No Pokemon in this meta matches &#39;xyz&#39;'
    assert lists['']['options'] == '' and lists['']['message'] == ''


# ------------------------------------------------------------- synthetic export

def _damage_data(out):
    man = json.loads((out / 'manifest.json').read_text())
    hdrs = [ME.unpack((out / f['file']).read_bytes())[0] for f in man['files']
            if f['kind'] == 'core' and f['variant'] == 'default' and f['cup'] is None]
    return MA.damage_static_for_headers(hdrs)


def test_landing_on_the_synthetic_export(node_land, synth_export):
    out = synth_export
    js = node_land({'op': 'model', 'data': str(out), 'damage_data': _damage_data(out),
                    'query': '?league=great&mons=azumarill,azumarill:m1,registeel',
                    'views': [{'view': {}}, {'view': {}, 'no_report': True}]})
    full, early = js['renders']
    h = full['html']
    n_svg = check_clean(h) + check_clean(early['html'])
    assert n_svg >= 4
    # one display name: a 1 x 1 matrix (the mirror); Registeel has no export file
    assert len(tags(h['matrix'], 'button', data_pair=None)) == 1
    assert 'Not in the matrix (no export file): Registeel. They appear as opponents in the threshold tables.' in h['matrix']
    hc = full['facts']['headline']
    tiles = text_of(h['tiles'])
    assert f"{hc['pairs_any']} / {hc['pairs']} pairings where IVs change something" in tiles
    assert f"{hc['r1_loses']} / {hc['decided']} IV-decided fresh 1v1s where SP rank 1 loses" in tiles
    # before the report: tiles 1 and 4 wait; tiles 2 and 3 are there
    et = early['html']['tiles']
    assert len(tags(et, 'div', aria_busy='true')) == 2
    assert f"{hc['cmp_nonmirror']} / {hc['nonmirror']} pairings where who wins CAP" in text_of(et)
    assert 'aria-busy="true"' in early['html']['stories']
    # masthead without a named meta
    assert '>Custom meta</h1>' in h['masthead'] and 'Great League . 1 Pokemon' in text_of(h['masthead'])


# ------------------------------------------------------------- the real Vegas meta

def _vegas_job(views, extra=None):
    paths = _vegas_paths(_real_manifest())
    cores = [ME.read_core(p.read_bytes()) for p in paths]
    st = MA.damage_static_for_headers([c['header'] for c in cores])
    return {'op': 'model', 'data': str(EXPORT_DIR), 'damage_data': st, 'query': '?meta=vegas-2027-day2',
            'views': views, 'extra': extra or {}}


VEGAS_META = {'id': 'vegas-2027-day2', 'title': '2027 Las Vegas regional, day 2', 'league': 'great'}


@pytest.fixture(scope='module')
def vegas(node_land):
    import tomllib
    meta = tomllib.loads((REPO_ROOT / 'metas' / 'vegas-2027-day2.toml').read_text())
    job = _vegas_job([{'view': {}}, {'view': {'setting': 'rank1'}}, {'view': {'pair': [4, 12]}},
                      {'view': {'pair': [4, None]}, 'width': 390}, {'view': {}, 'no_report': True},
                      {'view': {'mode': 'mine'}}],
                     {'metas': [VEGAS_META], 'query': {'meta': 'vegas-2027-day2', 'league': 'great', 'mons': []}})
    # parseQuery resolves a named meta from the page config: give runMeta the list instead
    job['query'] = '?league=great&mons=' + ','.join(
        e['species'].lower().replace(' ', '_').replace('(', '').replace(')', '') + ('_shadow' if e.get('shadow') else '')
        for e in meta['entries'])
    return node_land(job, timeout=600)


@pytest.mark.local_artifacts
def test_vegas_tiles_show_the_acceptance_numbers(vegas):
    land, rank1, pair, phone, early, mine = vegas['renders']
    t = text_of(land['html']['tiles'])
    assert '79 / 105 pairings where IVs change something' in t
    assert '91 pairings + 14 mirrors.' in t
    assert '16 / 91 pairings where who wins CAP depends on IVs' in t
    assert '88 fast-move damage steps inside a top 200' in t and 'PvPoke-default fixed side' in t
    # the page counts on the play it opens on, the PoGoDives strat since the
    # 2026-12-19 two-tier bake: 19 / 44 (PvPoke play, the 2026-12-10 pin: 20 / 46,
    # still pinned in test_meta_report_js's headline)
    assert '! 19 / 44 IV-decided fresh 1v1s where SP rank 1 loses' in t
    assert 'of 1764 simulated Pokemon x opponent x shield 1v1s, 44 are decided by one stat' in t
    t1 = text_of(rank1['html']['tiles'])
    assert '76 fast-move damage steps inside a top 200' in t1 and 'SP-rank-1-IV fixed side' in t1
    # pair state: one line
    assert text_of(mine['html']['tiles']) == ('79 / 105 pairings . 16 / 91 CAP races . 88 fast-move steps . '
                                             'SP rank 1 loses 19 / 44')
    assert text_of(early['html']['tiles']).count('...') == 2
    # masthead: the named meta's title on its own line, league line, switch state
    mh = land['html']['masthead']
    assert '<h1 class="mh-title">2027 Las Vegas regional, day 2</h1>' in mh
    assert 'Great League . 14 Pokemon' in text_of(mh)
    assert [b['aria-pressed'] for b in tags(mh, 'button', data_setting=None)] == ['true', 'false']
    assert [b['aria-pressed'] for b in tags(rank1['html']['masthead'], 'button', data_setting=None)] == ['false', 'true']
    # one masthead in every state (the matrix must not move on a click)
    assert 'compact' in tags(pair['html']['masthead'], 'header')[0]['class']
    assert 'compact' in tags(land['html']['masthead'], 'header')[0]['class']
    assert 'compact' in tags(mine['html']['masthead'], 'header')[0]['class']


def pair_ladder_rows(html):
    """[(row i, right-column big text, small text or None)] of a ladder SVG."""
    out = []
    for part in html.split('<g class="lad-row')[1:]:
        i = int(re.search(r'data-focus="(\d+)"', part).group(1))
        big = re.search(r'class="lad-rn num"[^>]*>([^<]*)<', part).group(1)
        sub = re.search(r'class="lad-rs"[^>]*>([^<]*)<', part)
        out.append((i, big, sub.group(1) if sub else None))
    return out


def _ladder_marks(html):
    """The ladder's threshold marks: [{row, n, x, members: [(opponent, threshold text, op)]}]."""
    import html as H
    out = []
    for part in html.split('<g class="lad-row')[1:]:
        row = int(re.search(r'data-focus="(\d+)"', part).group(1))
        for m in re.finditer(r'<polygon class="lad-tri[^"]*" data-n="(\d+)"[^>]*points="([\d.]+),[^"]*">'
                             r'<title>(.*?)</title>', part, re.S):
            mem = [re.search(r'wins a fresh 1v1 vs (.+?) \((?:\dv\d ?)+\) at pre-shadow Attack (>=|<=) (\d+\.\d\d) ', ln).groups()
                   for ln in H.unescape(m.group(3)).split('\n')]
            out.append({'row': row, 'n': int(m.group(1)), 'x': float(m.group(2)),
                        'members': [(o, t, op) for o, op, t in mem]})
    return out


@pytest.mark.local_artifacts
def test_vegas_ladder(vegas):
    land, rank1, pair, phone, _ = vegas['renders'][:5]
    f, html = land['facts'], land['html']['ladder']
    n = len(f['index'])
    assert n == 14
    # median order, checked against the CORE files directly
    paths = _vegas_paths(_real_manifest())
    med = []
    for p in paths:
        c = ME.read_core(p.read_bytes())
        x, rank = np.asarray(c['spreads']['raw_atk']), np.asarray(c['spreads']['sp_rank'])
        top = x[np.lexsort((np.arange(len(x)), rank))[:200]]
        med.append(float(np.sort(top)[100]))
    want = sorted(range(n), key=lambda i: (-med[i], i))
    assert [int(a['data-focus']) for a in tags(html, 'g', data_focus=None)] == want
    assert html.count('class="lad-top"') == n and html.count('class="lad-all"') == n
    assert html.count('<rect class="lad-r1"') == n + 1 and html.count('<circle class="lad-pd"') == n + 1
    # every attack finding of a first-file focal is drawn once (merged marks carry their count)
    fi = {m['fi'] for m in f['index']}
    atk = [x for x in f['findings'] if x['stat'] == 'atk' and x['focal_index'] in fi]
    marks = tags(html, 'polygon', data_n=None)
    assert len(atk) >= 10 and sum(int(m['data-n']) for m in marks) == len(atk)
    assert len(marks) <= len(atk)
    filled = [m for m in marks if 'cmp' in m['class'].split()]
    assert filled and len(filled) < len(marks)
    assert any('loss' in m['class'].split() for m in marks)
    # pre-shadow Attack only: no damage-breakpoint marks or wording on the ladder
    assert 'effective Attack' not in html and 'breakpoint' not in html.lower() and 'lad-bp' not in html
    titles = re.findall(r'<title>(.*?)</title>', html, re.S)
    assert titles and all('pre-shadow Attack' in t for t in titles)
    assert all('vs PvPoke-default' in t for t in titles)
    assert all('vs SP-rank-1-IV' in t for t in re.findall(r'<title>(.*?)</title>', rank1['html']['ladder'], re.S))
    # each mark lists its findings at the setting's threshold; merged members lie within one triangle
    # width (10 px) of the mark, and two marks of one direction in one row are more than 10 px apart
    # (they no longer overlap; at 4 px, overlapping triangles hid each other)
    lad = f['ladder']
    scale = (1200 - 130 - 8 - 158) / (lad['hi'] - lad['lo'])          # width 1200: plot 158..1062 px
    for r, si in ((land, 0), (rank1, 1)):
        marks = _ladder_marks(r['html']['ladder'])
        assert sorted((o, v) for m in marks for o, v, _ in m['members']) == \
            sorted((x['opponent'], MA.display_fixed(x['thresholds'][si])) for x in atk)
        for m in marks:
            assert len(m['members']) == m['n']
            assert all(abs(float(v) - float(m['members'][0][1])) * scale <= 10.1 for _, v, _ in m['members'])
        for row in {m['row'] for m in marks}:
            for d in ('>=', '<='):
                xs = sorted(m['x'] for m in marks if m['row'] == row and m['members'][0][2] == d)
                assert all(b - a > 9.9 for a, b in zip(xs, xs[1:]))
        assert any(m['n'] > 1 for m in marks)
        lh = r['html']['ladder']
        assert lh.count('class="lad-bang"') == len(re.findall(r'<polygon class="lad-tri[^"]*\bloss\b', lh)) > 0
    # coin-flip partners = the top-200 CAP races of the row
    cells = f['facts']['cells']
    assert all(r['partners'] == [j for j in range(n) if j != r['i'] and cells[r['i']][j]['cmp']] for r in lad['rows'])
    assert sum(len(r['partners']) for r in lad['rows']) == 2 * 16
    # Cramorant focused: every row's "first in" share (and tie) from its top-200 CAP record
    a = 4
    for part in pair_ladder_rows(vegas['renders'][2]['html']['ladder']):
        j, big, sub = part
        t = f['cmp_top'][a * n + j]
        want = {'always': 'always', 'never': 'never'}.get(t['class'], f"{MA.display_pct(t['pairs_first'], t['n_pairs'])}%")
        assert big == want, (j, big, want)
        assert sub == (f"{MA.display_pct(t['pairs_tie'], t['n_pairs'])}% tie" if t['class'] == 'depends' and t['pairs_tie'] else None)
    ph = phone['html']['ladder']
    assert 'Cramorant wins CAP in' in ph and 'viewBox="0 0 390 ' in ph
    rows = {int(a['data-focus']): a for a in tags(ph, 'g', data_focus=None)}
    assert set(rows) == set(range(n))
    assert '>61.5%</text>' in ph
    for r in (land, rank1, pair, phone):
        check_clean(r['html'])


@pytest.mark.local_artifacts
def test_vegas_matrix(vegas):
    land, rank1, pair, _, early = vegas['renders'][:5]
    f = land['facts']
    n, cells = f['facts']['n'], f['facts']['cells']
    names = [m['name'] for m in f['index']]
    html = land['html']['matrix']
    btn = tags(html, 'button', data_pair=None)
    assert len(btn) == n * n == 196
    by = {tuple(map(int, b['data-pair'].split(','))): b for b in btn}
    n_loss = n_dec = n_fast = 0
    for (a, b), el in by.items():
        c, lab = cells[a][b], el['aria-label']
        assert lab.startswith(f'{names[a]} vs {names[b]}: ') and lab.endswith('Opens the pair.')
        assert (('no CAP race in the top 200' in lab) != c['cmp'])
        k = c['fast']['pvpoke']
        assert f"{k} fast-move damage step{'' if k == 1 else 's'} in {names[a]}'s top 200 (vs PvPoke-default {names[b]})" in lab
        assert f"IV-decided in {c['decided']} of 9 fresh-1v1 shield scenarios" in lab
        assert (f"SP rank 1 {names[a]} loses {c['r1loss']} of them" in lab) == (c['r1loss'] > 0)
        cls = el['class'].split()
        assert ('r1l' in cls) == (c['r1loss'] > 0)                 # the "!" cells are exactly r1loss > 0
        n_loss += c['r1loss'] > 0
        n_dec += c['decided'] > 0
        n_fast += k > 0
    assert n_loss >= 5 and n_dec >= 20 and n_fast >= 20
    # the "!" glyph count equals the loss cells (+ the legend's one)
    assert html.count('class="g-bang"') == n_loss + 1
    # numerals: one per decided cell (+ legend)
    assert html.count('class="g-num"') == n_dec + 1
    # rank1 dots follow the setting
    r1 = {tuple(map(int, b['data-pair'].split(','))): b for b in tags(rank1['html']['matrix'], 'button', data_pair=None)}
    diff = [(a, b) for a in range(n) for b in range(n) if cells[a][b]['fast']['pvpoke'] != cells[a][b]['fast']['rank1']]
    assert diff
    for a, b in diff:
        assert f"{cells[a][b]['fast']['rank1']} fast-move damage step" in r1[(a, b)]['aria-label']
    # the dots follow the setting too (at most 3 drawn, then "+")
    for name, mxh, s in (('pvpoke', html, 'pvpoke'), ('rank1', rank1['html']['matrix'], 'rank1')):
        for m in re.finditer(r'data-pair="(\d+),(\d+)".*?</button>', mxh, re.S):
            a, b = int(m.group(1)), int(m.group(2))
            assert m.group(0).count('class="g-dot"') == min(cells[a][b]['fast'][s], 3), (name, a, b)
            # rings: the column's steps against the row, after the row's dots (2026-12-10; before, a
            # pair whose only step was in the column's top 200 showed an empty cell, e.g. Swalot vs
            # Shadow Greninja in the EUIC meta)
            kc = 0 if a == b else cells[b][a]['fast'][s]
            assert m.group(0).count('class="g-ring"') == min(kc, 3 - min(cells[a][b]['fast'][s], 3)), (name, a, b)
    rings = sum(1 for a in range(n) for b in range(n) if a != b and cells[b][a]['fast']['pvpoke'] and not cells[a][b]['fast']['pvpoke'])
    assert rings >= 5                                     # cells that only the rings mark exist
    lab = by[(1, 0)]['aria-label']
    assert f"{cells[0][1]['fast']['pvpoke']} in {names[0]}'s top 200 (vs PvPoke-default {names[1]})" in lab
    # headers open My Pokemon; the corner names the axes; no roster anywhere on the landing
    heads = tags(html, 'button', data_mon=None)
    assert len(heads) == 2 * n and {int(h['data-mon']) for h in heads} == set(range(n))
    assert 'row vs column' in html
    every = ''.join(land['html'][k] for k in land['html'] if k not in ('matrix',))
    assert 'data-roster' not in every and not tags(every, data_mon=None)
    # pair state: (Cramorant, Altaria) pressed, its mirror dashed
    pb = tags(pair['html']['matrix'], 'button', aria_pressed='true')
    assert [b['data-pair'] for b in pb] == ['4,12']
    assert [b['data-pair'] for b in tags(pair['html']['matrix'], 'button', data_pair=None) if 'mirsel' in b['class']] == ['12,4']
    # every meta Pokemon has an export: no "Not in the matrix" line
    assert 'Not in the matrix' not in html
    # before the report: no numerals, no "!" cells
    eh = early['html']['matrix']
    assert eh.count('class="g-num"') == 1 and eh.count('class="g-bang"') == 1 and 'r1l' not in eh


@pytest.mark.local_artifacts
def test_vegas_storylines(vegas):
    land, rank1, *_ = vegas['renders']
    stories = land['facts']['stories']
    names = [m['name'] for m in land['facts']['index']]
    kinds = [s['kind'] for s in stories]
    assert kinds == ['S1', 'S3', 'S4', 'S5', 'S6']
    html = land['html']['stories']
    cards = tags(html, 'button', data_story=None)
    assert [c['data-story'] for c in cards] == kinds
    assert [c['data-pair'] for c in cards] == [f"{s['a']},{s['b']}" for s in stories]
    txt = text_of(html)
    s1 = stories[0]
    X, Y = names[s1['a']], names[s1['b']]
    p = MA.display_pct(s1['nums']['p_first'], s1['nums']['n_pairs'])
    assert (X, Y, p) == ('Cramorant', 'Melmetal', '61.5')
    assert f'{X} wins CAP in {p}% of top-200 x top-200 pairings with {Y}' in txt
    s4 = stories[2]
    assert tags(html, 'button', data_story='S4')[0]['data-cell'] == s4['cell'] == s4['nums']['scenarios'][0]
    assert (f"SP rank 1 {names[s4['a']]} ({'/'.join(map(str, s4['nums']['ivs']))}) loses {s4['nums']['k']}" in txt)
    s5 = stories[3]
    e5 = land['facts']['entries'][s5['nums']['entry']]
    fig = 'take' if e5['view'] == 'bulk' else 'do'
    assert f"{s5['nums']['reach']} {fig} {s5['nums']['d1']} . {s5['nums']['below']} {fig} {s5['nums']['d0']} (top 200)" in txt
    assert f"instead of {s5['nums']['d0']}" in txt and MA.display_fixed(s5['nums']['min']) in txt
    if e5['view'] == 'bulk':
        assert f"at Defense >= {MA.display_fixed(s5['nums']['min'])}" in txt
    else:
        assert f"at effective Attack >= {MA.display_fixed(s5['nums']['min'])}" in txt
    s6 = stories[4]
    assert f"{s6['nums']['rp']} -> {s6['nums']['rr']} of top 200" in txt
    assert f"with {s6['nums']['rp']} of its top 200 vs PvPoke-default" in txt
    s3 = stories[1]
    assert f"{s3['nums']['ka'] + s3['nums']['kb']} of 18" in txt
    # S5 follows the setting
    s5_rank1 = rank1['html']['stories'].split('data-story="S5"')[1].split('</button>')[0]
    assert 'vs SP-rank-1-IV' in s5_rank1 and 'vs PvPoke-default' not in s5_rank1
    assert len(svgs(html)) == 0 and html.count('class="spr"') == 2 * len(cards)


# ------------------------------------------------------------- source scans

BRITISH = ('colour', 'prioritis', 'favour', 'analys' + 'e', 'centre', 'grey', 'behaviour', 'labelled')


def test_landing_source_is_american_ascii_and_has_no_roster():
    src = (SCRIPTS_DIR / 'meta_report_landing.js').read_text()
    css = (SCRIPTS_DIR / 'meta_report_landing.css').read_text()
    for text in (src, css):
        low = text.lower().replace('aria-labelledby', '')      # the HTML attribute's own spelling
        assert not [w for w in BRITISH if w in low]
        assert all(ord(ch) < 128 for ch in text)
    assert 'pre-shadow Attack' in src                # control: the scan reads the real file
    code = strip_js(src)
    assert 'document' not in code and 'window' not in code.replace("window.MetaReport", '')
    assert 'roster' not in code.lower() and 'roster' not in src.lower()
