"""scripts/meta_report_engine.js against its Python references.

The meta-report page decodes .pgdx files and compiles the meta report in the
browser. Everything it computes is pinned here against Python, run under
node on the same bytes:

* decoder: every decoded plane, spread column, reference score and exact
  score equals ``meta_export.read_core`` / ``read_scores``, and every
  corrupted input that Python refuses the JS refuses too (same message for
  the format's own checks; for a broken deflate stream only the refusal);
* analysis: ``compileMetaReport`` deep-equals
  ``meta_analysis.compile_meta_report`` (types checked: counts stay integers,
  thresholds stay the exact doubles), on synthetic files and on the real
  exports (local_artifacts);
* the mix refusal (``compatibility_problems``), the display rounding, the
  URL contract, mon ids and dive-page slugs;
* the page pipeline (manifest -> CORE -> report -> SCORES -> spread check)
  on a synthetic export directory;
* the redesign's analysis (pairFacts, headlineCounts, selectStorylines,
  quotableLines, topOnWinSide, copyLines) against meta_analysis.py, the
  Vegas headline numbers, the URL view keys and the on-demand SCORES path;
* the built page: engine inlined, named metas embedded, no absolute or
  outside-site URL besides the fixed attribution links.
"""
import bisect
import copy
import json
import shutil
import subprocess

import numpy as np
import pytest

from tests.conftest import REPO_ROOT, load_script
from tests.test_meta_export import (OPPS, SCEN, _with_header,
                                    _with_outcomes, _write_blob, make_state)

ME = load_script('meta_export')
MA = load_script('meta_analysis')
BP = load_script('build_meta_report_page')

from gopvpsim import pokemon as P  # noqa: E402  (after meta_export put src/ on sys.path)

ENGINE = REPO_ROOT / 'scripts' / 'meta_report_engine.js'
EXPORT_DIR = REPO_ROOT / 'userdata' / 'meta_export'

pytestmark = pytest.mark.node

HARNESS = r"""
// the page's namespaces merged: engine (MR), views (MRV: common + every view), controller
const MR = Object.assign({}, require(process.argv[2] + '/meta_report_engine.js'),
  require(process.argv[2] + '/meta_report_common.js'), require(process.argv[2] + '/meta_report_landing.js'),
  require(process.argv[2] + '/meta_report_pair.js'), require(process.argv[2] + '/meta_report_mine.js'),
  require(process.argv[2] + '/meta_report_app.js'));
const fs = require('fs');
const job = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const buf = a => Buffer.from(a.buffer, a.byteOffset, a.byteLength);
async function attempt(fn) {
  try { await fn(); return { ok: true }; }
  catch (e) { return { ok: false, name: e.name, message: e.message }; }
}
async function decode(j) {
  const core = await MR.readCore(fs.readFileSync(j.core));
  const p = MR.unpackPlanes(core);
  fs.writeFileSync(j.out + '/win.bin', p.win);
  fs.writeFileSync(j.out + '/notloss.bin', p.notloss);
  for (const k of Object.keys(core.spreads)) {
    fs.writeFileSync(j.out + '/spread_' + k + '.bin', buf(Float64Array.from(core.spreads[k])));
  }
  fs.writeFileSync(j.out + '/ref_scores.bin', buf(core.refScores));
  const res = { header_crc32: core.headerCrc32, header: core.header };
  if (j.scores) {
    const s = await MR.readScores(fs.readFileSync(j.scores), core);
    fs.writeFileSync(j.out + '/scores.bin', buf(s.scores));
    res.scores_header = s.header;
  }
  return res;
}
function checkRows(r) {
  return { row: r.row, ivs: r.ivs, rows: r.rows.map(x => ({ opponent: x.cell.opponent, scenario: x.cell.scenario,
    modes: x.rec.modes, scores: x.scores, rank1: x.rank1 })) };
}
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function until(pred, what) {
  for (let t = 0; t < 600; t++) { if (pred()) return; await sleep(25); }
  throw new Error('timed out waiting for ' + what);
}
/* The redesign's analysis over decoded cores (a runMeta-shaped model). */
async function wp1(j) {
  const cores = [];
  for (const p of j.cores) cores.push(await MR.readCore(fs.readFileSync(p)));
  const report = MR.compileMetaReport(cores, j.opponents, j.policy);
  const model = { files: cores.map(c => ({ core: c })), report, opponents: j.opponents,
    cmp: MR.cmpPairs(cores), damage: MR.damageSteps(cores, j.static), play: j.policy };
  for (const k of j.undealt || []) model.damage.entries[k].form_change_status = 'not_dealt_at_start';
  const facts = MR.pairFacts(model);
  const pre = Object.assign({}, model, { report: null });
  const out = { facts, headline: MR.headlineCounts(facts, MR.summarizeReport(report)),
    facts_pre: MR.pairFacts(pre), headline_pre: MR.headlineCounts(MR.pairFacts(pre), null),
    stories: {}, quotes: j.quotes.map(([a, b, s]) => MR.quotableLines(model, facts, a, b, s)),
    top: report.focals.map((f, fi) => f.cells.map(c => c.robust.map(r => [0, 1].map(k => MR.topOnWinSide(cores[fi], r, k))))),
    copies: j.copies.map(([i, ivs, s]) => MR.copyLines(model, i, ivs, s)),
    pair_damage: j.pair_damage.map(([a, b, s]) => MR.pairDamage(model, a, b, s)),
    pair_cells: (j.pair_cells || []).map(([a, b, s]) => MR.pairCells(model, a, b, s)) };
  for (const s of ['pvpoke', 'rank1']) out.stories[s] = MR.selectStorylines(model, facts, s);
  const ix = MR.metaIndex(model);
  out.index = { mons: ix.mons, by_name: Array.from(ix.byName.keys()), by_key: Array.from(ix.byKey, ([k, m]) => [k, m.i]) };
  return out;
}
/* parseView / serializeView / mapOldHash over a hand-built model's index. */
function viewCases(j) {
  const index = MR.metaIndex(j.model);
  return { parse: j.parse.map(q => MR.parseView(q, index)),
    round: j.round.map(v => { const q = MR.serializeView(v, index); return { q, back: MR.parseView(q, index) }; }),
    hash: j.hash.map(h => MR.mapOldHash(h, j.model)) };
}
/* runMeta's hook order and the on-demand SCORES path, with a fetch spy. */
async function onDemand(j) {
  const fetched = [];
  let gen = 1, flipOnScores = false;
  const session = MR.createSession({ dataPath: j.data + '/', damageData: j.damage_data,
    fetchJson: async p => JSON.parse(fs.readFileSync(p, 'utf8')),
    fetchBytes: async p => {
      fetched.push(p.slice(p.lastIndexOf('/') + 1));
      if (flipOnScores && p.includes('.scores.')) gen = 2;     // the meta changes while this file loads
      return new Uint8Array(fs.readFileSync(p));
    } });
  await session.loadManifest();
  const events = [];
  const model = await MR.runMeta(session, MR.parseQuery(j.query), { isStale: () => gen !== 1,
    onCores: m => events.push(['cores', !!m.cmp, m.report !== null]),
    onPairs: m => events.push(['pairs', !!m.cmp && m.damage !== undefined, m.report !== null]),
    onReport: m => events.push(['report', !!m.cmp, m.report !== null]) });
  const out = { events, after_run: fetched.filter(f => f.includes('.scores.')).length };
  const got = await MR.loadFocalScores(session, model, 0);
  out.loaded = { keys: Object.keys(got).sort(), stored: model.scores[0] === got,
    cells: MR.listedCells(model.report.focals[0], model.files[0].core).map(c => c.join('|')).sort(),
    fetched: fetched.filter(f => f.includes('.scores.')).length,
    check: checkRows(MR.checkModelSpread(model, 0, j.ivs)) };
  flipOnScores = true;
  const late = await MR.loadFocalScores(session, model, 1);
  out.stale = { returned: late, stored: model.scores[1] === undefined ? 'unset' : 'set',
    fetched: fetched.filter(f => f.includes('.scores.')).length };
  return out;
}
async function run(j) {
  if (j.op === 'decode') return decode(j);
  if (j.op === 'refuse') {
    const out = {};
    for (const c of j.cases) {
      out[c.name] = await attempt(async () => {
        const core = await MR.readCore(fs.readFileSync(c.core));
        if (c.scores) await MR.readScores(fs.readFileSync(c.scores), core);
      });
    }
    return out;
  }
  if (j.op === 'report') {
    const cores = [];
    for (const p of j.cores) cores.push(await MR.readCore(fs.readFileSync(p)));
    const r = await attempt(async () => { j.result = MR.compileMetaReport(cores, j.opponents, j.policy); });
    return r.ok ? { ok: true, report: j.result } : r;
  }
  if (j.op === 'cmp') {
    const cores = [];
    for (const p of j.cores) cores.push(await MR.readCore(fs.readFileSync(p)));
    return MR.cmpPairs(cores);
  }
  if (j.op === 'damage') {
    const cores = [];
    for (const p of j.cores) cores.push(await MR.readCore(fs.readFileSync(p)));
    const t0 = process.hrtime.bigint();
    const out = MR.damageSteps(cores, j.static);
    return { out, ms: Number(process.hrtime.bigint() - t0) / 1e6 };
  }
  if (j.op === 'calls') {
    return j.calls.map(c => {
      try { return { ok: true, value: MR[c.fn].apply(null, c.args) }; }
      catch (e) { return { ok: false, name: e.name, message: e.message }; }
    });
  }
  if (j.op === 'pipeline') {
    const session = MR.createSession({ dataPath: j.data + '/', damageData: j.damage_data,
      fetchBytes: async p => new Uint8Array(fs.readFileSync(p)),
      fetchJson: async p => JSON.parse(fs.readFileSync(p, 'utf8')) });
    await session.loadManifest();
    const q = MR.parseQuery(j.query);
    const events = [];
    const model = await MR.runMeta(session, q, { play: j.play,
      onCores: () => events.push('cores'), onReport: () => events.push('report') });
    // SCORES on demand, every focal in turn (what "Show exact scores" does for one)
    if (model.report) {
      for (let i = 0; i < model.files.length; i++) {
        try { await MR.loadFocalScores(session, model, i); events.push('scores' + i); }
        catch (e) { events.push('scores' + i + ':' + e.message); }
      }
    }
    const out = { events, refusal: model.refusal, report: model.report,
      mons: model.mons.map(m => ({ token: m.token, id: m.id, name: m.name || null, focal: !!m.entry,
        unknown: !!m.unknown, note: m.note || null, error: m.error, loadError: m.loadError || null })),
      files: model.files.map(m => m.entry.core.file), opponents: model.opponents,
      play: model.play === undefined ? null : model.play, play_info: model.playInfo || null,
      scores: model.scores.map(x => (x ? Object.keys(x).sort() : null)),
      damage: model.damage === undefined ? 'unset' : model.damage, damage_error: model.damageError || null };
    if (model.report) {
      out.checks = model.files.map((m, i) => { const r = MR.checkModelSpread(model, i, j.ivs); return r && checkRows(r); });
      out.html = MR.renderDetail({ model, index: MR.metaIndex(model), summary: MR.summarizeReport(model.report),
        cfg: { existingDives: [], slugExceptions: {} } });
    } else {
      out.html = MR.renderDetail({ model, index: null, summary: null, cfg: {} });
    }
    return out;
  }
  if (j.op === 'yields') {
    const core = await MR.readCore(fs.readFileSync(j.core));
    let n = 0;
    const s = await MR.readScores(fs.readFileSync(j.scores), core,
      { budgetMs: 0, yieldFn: async () => { n++; } });
    fs.writeFileSync(j.out + '/scores.bin', buf(s.scores));
    return { yields: n };
  }
  if (j.op === 'race') {
    // run A waits on its SCORES fetch until run B (the current one) is done
    let hold = true, release;
    const gate = new Promise(r => { release = r; });
    const session = MR.createSession({ dataPath: j.data + '/',
      fetchJson: async p => JSON.parse(fs.readFileSync(p, 'utf8')),
      fetchBytes: async p => {
        const b = new Uint8Array(fs.readFileSync(p));
        if (hold && p.includes('.scores.')) await gate;
        return b;
      } });
    await session.loadManifest();
    let gen = 1;
    const mA = await MR.runMeta(session, MR.parseQuery(j.queryA), { isStale: () => gen !== 1 });
    const pA = MR.loadFocalScores(session, mA, 0);            // "Show exact scores" in run A ...
    await new Promise(r => setTimeout(r, 20));                // ... now waiting on the gate
    gen = 2; hold = false;
    const mB = await MR.runMeta(session, MR.parseQuery(j.queryB), { isStale: () => gen !== 2 });
    for (let i = 0; i < mB.files.length; i++) await MR.loadFocalScores(session, mB, i);
    release();
    const lateA = await pA;
    return { a_stale: lateA === null && mA.scores[0] === undefined, files: mB.files.map(m => m.entry.core.file),
      checks: mB.files.map((m, i) => checkRows(MR.checkModelSpread(mB, i, j.ivs))) };
  }
  if (j.op === 'wp1') return wp1(j);
  if (j.op === 'view') return viewCases(j);
  if (j.op === 'ondemand') return onDemand(j);
  if (j.op === 'detail') {
    const m = j.model;
    return MR.renderDetail({ model: m, index: m.cmp ? MR.metaIndex(m) : null,
      summary: m.report ? MR.summarizeReport(m.report) : null, cfg: j.cfg });
  }
  throw new Error('unknown op ' + j.op);
}
run(job).then(r => process.stdout.write(JSON.stringify(r)),
  e => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack) })); process.exit(1); });
"""


@pytest.fixture(scope='module')
def node_run(tmp_path_factory):
    d = tmp_path_factory.mktemp('mrjs')
    h = d / 'harness.js'
    h.write_text(HARNESS)
    counter = [0]

    def run(job, timeout=300):
        counter[0] += 1
        jp = d / f'job{counter[0]}.json'
        jp.write_text(json.dumps(job))
        res = subprocess.run(['node', str(h), str(ENGINE.parent), str(jp)], capture_output=True,
                             text=True, timeout=timeout)
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
        return json.loads(res.stdout)
    return run


def strict_equal(a, b, path='$'):
    """Python value ``a`` vs the JS value ``b`` (after JSON): same structure,
    bools stay bools, ints stay integral, floats bit-equal."""
    if isinstance(a, dict):
        assert isinstance(b, dict) and set(a) == set(b), (path, sorted(a), b and sorted(b))
        for k in a:
            strict_equal(a[k], b[k], f'{path}.{k}')
    elif isinstance(a, (list, tuple)):
        assert isinstance(b, list) and len(a) == len(b), (path, a, b)
        for i, (x, y) in enumerate(zip(a, b)):
            strict_equal(x, y, f'{path}[{i}]')
    elif isinstance(a, bool) or a is None or isinstance(a, str):
        assert type(b) is type(a) and a == b, (path, a, b)
    elif isinstance(a, (int, np.integer)):
        assert type(b) is int and b == a, (path, a, b)
    else:
        assert type(b) in (int, float) and not isinstance(b, bool) and float(b) == float(a), (path, a, b)


def _jsonable(x):
    return json.loads(json.dumps(x, default=lambda v: v.item() if hasattr(v, 'item') else v))


# ------------------------------------------------------------- synthetic files

@pytest.fixture(scope='module')
def synth(tmp_path_factory):
    d = tmp_path_factory.mktemp('synth')
    st = make_state()
    core_b = ME.build_core(st, 0)
    sc_b = ME.build_scores(st, 0, core_bytes=core_b)
    (d / 'core.pgdx').write_bytes(core_b)
    (d / 'scores.pgdx').write_bytes(sc_b)
    return d, core_b, sc_b


def _compare_decode(node_run, core_p, scores_p, out):
    out.mkdir(exist_ok=True)
    core = ME.read_core(core_p.read_bytes())
    dec = ME.read_scores(scores_p.read_bytes(), core)
    r = node_run({'op': 'decode', 'core': str(core_p), 'scores': str(scores_p), 'out': str(out)})
    assert r['header_crc32'] == core['header_crc32']
    assert r['header'] == core['header'] and r['scores_header'] == dec['header']
    win = np.fromfile(out / 'win.bin', np.uint8).reshape(core['win'].shape)
    nl = np.fromfile(out / 'notloss.bin', np.uint8).reshape(core['win'].shape)
    assert np.array_equal(win, core['win']) and np.array_equal(nl, core['notloss'])
    for k, v in core['spreads'].items():
        assert np.array_equal(np.fromfile(out / f'spread_{k}.bin', '<f8'), v.astype(np.float64)), k
    assert np.array_equal(np.fromfile(out / 'ref_scores.bin', '<i2').reshape(core['ref_scores'].shape),
                          core['ref_scores'])
    js = np.fromfile(out / 'scores.bin', '<i2').reshape(dec['scores'].shape)
    assert np.array_equal(js, dec['scores'])
    # non-trivial: wins, ties and losses all occur; scores span the range
    assert {0, 1, 2} <= set(np.unique(core['outcome']).tolist())
    assert js.min() < 500 < js.max()
    return core, dec


def test_decoder_matches_python_on_a_synthetic_export(node_run, synth, tmp_path):
    d, _, _ = synth
    _compare_decode(node_run, d / 'core.pgdx', d / 'scores.pgdx', tmp_path / 'o')


def _repack(buf, header_edit=None, raw_edit=None, hdr_pad=None):
    """Re-pack a file with its header (minus the section table) and/or raw
    sections edited; every stream valid, every CRC recomputed."""
    h, raw, _ = ME.unpack(buf)
    secs = [(s['name'], s['dtype'], s['shape'], raw[s['name']]) for s in h['sections']]
    if raw_edit:
        secs = raw_edit(secs)
    hdr = {k: v for k, v in h.items() if k not in ('sections', 'data_bytes')}
    if header_edit:
        header_edit(hdr)
    return ME.pack(hdr, secs)


def _pack_with_stream(core_b, name, stored_edit):
    """Re-pack ``core_b`` with section ``name``'s stored zlib stream edited
    (CRC / raw length still those of the true raw bytes)."""
    h, raw, _ = ME.unpack(core_b)
    entries, payload, off = [], [], 0
    for s in h['sections']:
        r = raw[s['name']]
        stored = ME.zlib.compress(r, 9)
        if s['name'] == name:
            stored = stored_edit(stored)
        entries.append(dict(s, offset=off, stored_bytes=len(stored)))
        payload.append(stored + b'\0' * (-len(stored) % 8))
        off += len(payload[-1])
    hdr = dict(h, sections=entries, data_bytes=off)
    hjson = json.dumps(hdr, separators=(',', ':')).encode('ascii')
    hz = ME.zlib.compress(hjson, 9)
    pre = ME.MAGIC + ME.struct.pack('<IIII', 1, len(hz), len(hjson), ME.zlib.crc32(hjson)) + hz
    pre += b'\0' * (-len(pre) % 8)
    body = b''.join(payload)
    return pre + body + ME.struct.pack('<I', len(pre) + len(body) + 8) + ME.TRAILER_TAG


def _corruptions(core_b, sc_b):
    """name -> (core bytes, scores bytes or None, exact): ``exact`` means the
    refusal comes from the format's own checks and the messages must match."""
    core = ME.read_core(core_b)
    hs = int.from_bytes(core_b[8:12], 'little')
    h, _, _ = ME.unpack(core_b)
    data0 = (ME.PREAMBLE + hs + 7) // 8 * 8
    out = next(x for x in h['sections'] if x['name'] == 'outcomes')
    cases = {}

    def flip(off, val=None, xor=None):
        b = bytearray(core_b)
        if val is not None:
            b[off] = val
        else:
            b[off] ^= xor
        return bytes(b)
    cases['truncated'] = (core_b[:-1], None, True)
    cases['extended'] = (core_b + b'\0', None, True)
    cases['magic'] = (b'GPX1' + core_b[4:], None, True)
    cases['container_version'] = (flip(4, val=2), None, True)
    cases['header_raw_length'] = (flip(12, xor=1), None, True)
    cases['header_crc_field'] = (flip(16, xor=1), None, True)
    cases['header_byte'] = (flip(ME.PREAMBLE + hs // 2, xor=0x10), None, False)
    cases['section_byte'] = (flip(data0 + out['offset'] + out['stored_bytes'] // 2, xor=1), None, False)

    def bump_crc(hh):
        hh['sections'][0]['crc32'] = (hh['sections'][0]['crc32'] + 1) & 0xFFFFFFFF
    cases['section_crc'] = (_with_header(core_b, bump_crc), None, True)
    cases['data_length'] = (_with_header(core_b, lambda hh: hh.update(data_bytes=hh['data_bytes'] + 8)),
                            None, True)
    cases['format_version'] = (_with_header(core_b, lambda hh: hh.update(version=ME.FORMAT_VERSION - 1)), None, True)
    cases['no_section_table'] = (_with_header(core_b, lambda hh: hh.pop('sections')), None, True)

    def win_without_notloss(a):
        o, s_, m, i = map(int, np.argwhere(~a[:, :, 1])[0])
        a[o, s_, 0, m, i] = True
    cases['win_without_notloss'] = (_with_outcomes(core_b, win_without_notloss), None, True)
    hp = ME.PREAMBLE + hs
    if hp < data0:
        cases['header_padding'] = (flip(hp, val=1), None, True)
    s0 = next(x for x in h['sections'] if x['stored_bytes'] % 8)
    cases['section_padding'] = (flip(data0 + s0['offset'] + s0['stored_bytes'], val=1), None, True)
    drop = lambda name: (lambda secs: [s for s in secs if s[0] != name])
    cases['missing_ref_scores'] = (_repack(core_b, raw_edit=drop('ref_scores')), None, True)
    cases['unknown_dtype'] = (_repack(core_b, raw_edit=lambda secs: [
        (n, 'u64' if n == 'spread.cp' else dt, sh, r) for n, dt, sh, r in secs]), None, True)
    cases['ref_scores_shape'] = (_repack(core_b, raw_edit=lambda secs: [
        (n, dt, [sh[0], sh[1], sh[2] * sh[3]] if n == 'ref_scores' else sh, r)
        for n, dt, sh, r in secs]), None, True)
    cases['section_size'] = (_repack(core_b, raw_edit=lambda secs: [
        (n, dt, sh, r + b'\0' if n == 'spread.cp' else r) for n, dt, sh, r in secs]), None, True)
    hj = b'[1, 2]'
    hz = ME.zlib.compress(hj)
    pre = ME.MAGIC + ME.struct.pack('<IIII', 1, len(hz), len(hj), ME.zlib.crc32(hj)) + hz
    pre += b'\0' * (-len(pre) % 8)
    cases['header_not_object'] = (pre + ME.struct.pack('<I', len(pre) + 8) + ME.TRAILER_TAG, None, True)
    cases['stream_trailing_bytes'] = (_pack_with_stream(core_b, 'spread.cp', lambda z: z + b'\x03\x00'),
                                      None, False)
    cases['stream_truncated'] = (_pack_with_stream(core_b, 'spread.cp', lambda z: z[:-3]), None, False)

    # a set padding bit in the last byte of every outcome row (both planes);
    # before the check both readers accepted it and the JS popcount counted it
    rb = (core['header']['n_spreads'] + 7) // 8

    def pad_bits(secs):
        res = []
        for n_, dt, sh, r in secs:
            if n_ == 'outcomes':
                r = bytearray(r)
                for j in range(rb - 1, len(r), rb):
                    r[j] |= 1
                r = bytes(r)
            res.append((n_, dt, sh, r))
        return res
    cases['outcome_padding_bits'] = (_repack(core_b, raw_edit=pad_bits), None, True)

    # SCORES: each against the true CORE
    def sc(edit_h=None, edit_raw=None):
        return (core_b, _repack(sc_b, edit_h, edit_raw), True)
    cases['scores_crc'] = sc(lambda hh: hh.update(
        decoded_scores_crc32=(hh['decoded_scores_crc32'] + 1) & 0xFFFFFFFF))
    cases['scores_header_mismatch'] = sc(lambda hh: hh.update(slug='Other_great'))
    cases['scores_missing_codes'] = sc(edit_raw=lambda secs: [])
    cases['codes_trailing'] = sc(edit_raw=lambda secs: [(n, dt, [len(r) + 1], r + b'\0')
                                                        for n, dt, sh, r in secs])
    cases['codes_short'] = sc(edit_raw=lambda secs: [(n, dt, [len(r) - 1], r[:-1])
                                                     for n, dt, sh, r in secs])
    cases['codes_bad_kind'] = sc(edit_raw=lambda secs: [(n, dt, sh, bytes([r[0] | 0x10]) + r[1:])
                                                        for n, dt, sh, r in secs])
    # SCORES header edits (each reached a KeyError or had no case before)
    cases['scores_stamps'] = sc(lambda hh: hh['stamps'].update(engine_hash='deadbeef0000'))
    cases['scores_missing_key'] = sc(lambda hh: hh.pop('moveset'))
    cases['scores_missing_core_crc'] = sc(lambda hh: hh.pop('core_header_crc32'))
    cases['scores_missing_codes_table'] = sc(lambda hh: hh.pop('codes'))
    cases['codes_order'] = sc(lambda hh: hh['codes'].reverse())
    cases['codes_ref_later'] = sc(lambda hh: hh['codes'][0].update(ref=hh['codes'][1]['mode']))
    cases['codes_ref_unknown'] = sc(lambda hh: hh['codes'][1].update(ref='no_such_mode'))
    # codes-section body edits: a palette index past K, a TIE code with a value
    sh_ = ME.unpack(sc_b)[0]
    n_sp, C = sh_['n_spreads'], sh_['n_opponents'] * sh_['n_scenarios']
    body = ME.unpack(sc_b)[1]['codes']
    off, km1s = 0, []
    for _ in range(sh_['n_modes']):
        km1 = body[off + C:off + 2 * C]
        km1s.append(km1)
        off += 2 * C + 2 * (sum(km1) + C)
    first = off            # the first cell stream: lowest cell, first mode with K > 1
    k0 = min(k for k in range(C) if any(km1[k] for km1 in km1s))
    assert max(km1[k0] for km1 in km1s) < 255

    def body_edit(fn):
        return sc(edit_raw=lambda secs: [(n, dt, sh, fn(bytearray(r))) for n, dt, sh, r in secs])

    def palette_out_of_range(b):
        b[first] = 255
        return bytes(b)

    def tie_with_value(b):     # mode 0's first palette entry -> TIE class, value 5
        b[2 * C:2 * C + 2] = (5).to_bytes(2, 'little')
        return bytes(b)
    cases['codes_palette_index'] = body_edit(palette_out_of_range)
    cases['codes_tie_value'] = body_edit(tie_with_value)
    assert sh_['codes'][0]['ref'] is None   # mode 0 holds no SAME codes
    other = ME.build_core(make_state(seed=2), 0)
    cases['foreign_core'] = (other, sc_b, True)

    def loss_to_tie(a):
        o, s_, m, i = map(int, np.argwhere(~a[:, :, 1])[0])
        a[o, s_, 1, m, i] = True
    bad = _with_outcomes(core_b, loss_to_tie)
    cases['class_planes'] = (bad, _with_header(sc_b, lambda hh: hh.update(
        core_header_crc32=ME.read_core(bad)['header_crc32'])), True)
    assert core['header']['n_spreads'] % 8      # bit rows have padding bits
    return cases


def _python_refusal(core_b, sc_b):
    try:
        core = ME.read_core(core_b)
        if sc_b is not None:
            ME.read_scores(sc_b, core)
    except ME.PgdxError as e:
        return str(e)
    return None


def test_scores_decode_yields_to_the_event_loop(node_run, synth, tmp_path):
    """P6: readScores hands the event loop back inside its loops (before, it
    decoded a whole SCORES file in one synchronous stretch, ~160 ms on a real
    file on a Mac); with a 0 ms budget it yields at every check point and
    still decodes exactly what Python decodes."""
    d, core_b, sc_b = synth
    r = node_run({'op': 'yields', 'core': str(d / 'core.pgdx'), 'scores': str(d / 'scores.pgdx'),
                  'out': str(tmp_path)})
    h = ME.read_core(core_b)['header']
    M, C = h['n_modes'], h['n_opponents'] * h['n_scenarios']
    assert r['yields'] >= 2 * M * C                # every cell, in the decode and the score loops
    dec = ME.read_scores(sc_b, ME.read_core(core_b))
    assert np.array_equal(np.fromfile(tmp_path / 'scores.bin', '<i2').reshape(dec['scores'].shape),
                          dec['scores'])


def test_decoder_refuses_what_python_refuses(node_run, synth, tmp_path):
    _, core_b, sc_b = synth
    cases = _corruptions(core_b, sc_b)
    job = {'op': 'refuse', 'cases': []}
    for name, (cb, sb, _) in cases.items():
        (tmp_path / f'{name}.core').write_bytes(cb)
        c = {'name': name, 'core': str(tmp_path / f'{name}.core')}
        if sb is not None:
            (tmp_path / f'{name}.scores').write_bytes(sb)
            c['scores'] = str(tmp_path / f'{name}.scores')
        job['cases'].append(c)
    # positive control: the untouched pair decodes in both
    (tmp_path / 'ok.core').write_bytes(core_b)
    (tmp_path / 'ok.scores').write_bytes(sc_b)
    job['cases'].append({'name': 'ok', 'core': str(tmp_path / 'ok.core'),
                         'scores': str(tmp_path / 'ok.scores')})
    js = node_run(job)
    assert js['ok'] == {'ok': True} and _python_refusal(core_b, sc_b) is None
    assert len(cases) >= 30
    for name, (cb, sb, exact) in cases.items():
        py = _python_refusal(cb, sb)
        assert py is not None, f'{name}: Python accepted it'
        assert js[name]['ok'] is False and js[name]['name'] == 'PgdxError', (name, js[name])
        if exact:
            assert js[name]['message'] == py, (name, js[name]['message'], py)


# ------------------------------------------------------------------ analysis

def _threshold_scores(core, flips=0, seed=0):
    """Scores where the focal wins exactly when its pre-shadow attack outranks
    the opponent's (a CAP threshold), with ``flips`` random rows inverted."""
    rng = np.random.default_rng(seed)
    raw = core['spreads']['raw_atk']
    n = len(raw)
    out = {}
    for m in core['header']['modes']:
        S = np.empty((n, len(SCEN), len(OPPS)), int)
        for oi, o in enumerate(core['header']['opponents']):
            ora = o['by_iv_setting'][m['opp_iv_setting']]['raw_atk']
            col = np.where(raw > ora, 600, 400)
            col[rng.choice(n, flips, replace=False)] ^= (600 ^ 400) if flips else 0
            S[:, :, oi] = col[:, None]
        S[0, 0, 0] = 500
        out[m['name']] = S.reshape(-1).tolist()
    return out


def _random_ivs(k, seed):
    rng = np.random.default_rng(seed)
    allv = [(a, d, s) for a in range(16) for d in range(16) for s in range(16)]
    return [allv[i] for i in rng.choice(len(allv), k, replace=False)]


@pytest.fixture(scope='module')
def synth_cores(tmp_path_factory):
    """Three compatible synthetic CORE files: random scores on the 7-row
    table, and two 300-row tables with CAP-threshold scores (one exact, one
    with a few flipped rows, so some cells stay robust and some do not)."""
    d = tmp_path_factory.mktemp('cores')
    paths = []
    st = make_state()
    b = ME.build_core(st, 0)
    paths.append(b)
    r1 = P.iv_rank('Azumarill')[0]
    _, da, dd, ds = P.pvpoke_default_ivs('Azumarill', 'great')
    for flips, seed in ((0, 3), (6, 4)):
        ivs = _random_ivs(300, seed)
        if seed == 3:                  # this table holds both reference spreads
            ivs = [iv for iv in ivs if iv not in {(r1['atk_iv'], r1['def_iv'], r1['sta_iv']), (da, dd, ds)}]
            ivs += [(r1['atk_iv'], r1['def_iv'], r1['sta_iv']), (da, dd, ds)]
        st = make_state(ivs=ivs)
        core = ME.read_core(ME.build_core(st, 0))
        paths.append(ME.build_core(make_state(ivs=ivs, scores=_threshold_scores(core, flips, seed)), 0))
    out = []
    for i, b in enumerate(paths):
        p = d / f'c{i}.pgdx'
        p.write_bytes(b)
        out.append(p)
    return out


def _report_parity(node_run, paths, opponents):
    cores = [ME.read_core(p.read_bytes()) for p in paths]
    py = _jsonable(MA.compile_meta_report(cores, opponents))
    js = node_run({'op': 'report', 'cores': [str(p) for p in paths], 'opponents': opponents})
    assert js['ok'], js
    strict_equal(py, js['report'])
    return py


def _nontrivial(rep):
    cells = [c for f in rep['focals'] for c in f['cells']]
    modes = [m for c in cells for m in c['modes'].values()]
    contested = [m for m in modes if m['contested']]
    robust = [r for c in cells for r in c['robust']]
    return {'cells': len(cells), 'contested': len(contested), 'uncontested': len(modes) - len(contested),
            'robust': len(robust), 'cmp_true': sum(m['cmp'] for m in contested),
            'cmp_false': sum(not m['cmp'] for m in contested),
            'dir_minus': sum(m['splits'][s]['direction'] == -1 for m in contested for s in MA.STATS),
            'cmp_labels': {r['cmp'] for r in robust if 'cmp' in r},
            'missing': sum(len(f['missing_opponents']) for f in rep['focals'])}


def test_analysis_matches_python_on_synthetic_cores(node_run, synth_cores):
    rep = _report_parity(node_run, synth_cores, ['Registeel', 'Medicham', 'Azumarill'])
    k = _nontrivial(rep)
    assert k['cells'] == 3 * 2 * len(SCEN) and k['missing'] == 3
    assert k['contested'] >= 10 and k['uncontested'] >= 1 and k['robust'] >= 5
    assert k['cmp_true'] >= 5 and k['cmp_false'] >= 1 and k['dir_minus'] >= 1
    assert {'both'} <= k['cmp_labels']
    refs = [r for f in rep['focals'] for r in f['references']]
    assert any(r['row'] is None for r in refs) and any(r['row'] is not None for r in refs)


def test_mix_refusal_matches_python(node_run, synth_cores, tmp_path):
    base = synth_cores[0].read_bytes()
    h = ME.read_core(base)['header']
    variants = {
        'stamps': lambda hh: hh['stamps'].update(engine_hash='deadbeef0000'),
        'league': lambda hh: hh.update(league='ultra'),
        'cup': lambda hh: hh.update(cup='fantasy'),
        'opponent': lambda hh: hh['opponents'][1]['by_iv_setting']['pvpoke'].update(
            raw_atk=hh['opponents'][1]['by_iv_setting']['pvpoke']['raw_atk'] + 1e-9),
    }
    calls, expect = [], []
    for name, edit in variants.items():
        b = _repack(base, header_edit=edit)
        p = tmp_path / f'{name}.pgdx'
        p.write_bytes(b)
        hb = ME.read_core(b)['header']
        probs = ME.compatibility_problems([h, hb])
        assert probs, name
        calls.append({'fn': 'compatibilityProblems', 'args': [[h, hb]]})
        expect.append(probs)
        with pytest.raises(ValueError) as ei:
            MA.compile_meta_report([ME.read_core(base), ME.read_core(b)], ['Registeel'])
        js = node_run({'op': 'report', 'cores': [str(synth_cores[0]), str(p)],
                       'opponents': ['Registeel']})
        assert js['ok'] is False and js['message'] == str(ei.value), (name, js)
    calls.append({'fn': 'compatibilityProblems', 'args': [[h, copy.deepcopy(h)]]})
    expect.append([])
    got = node_run({'op': 'calls', 'calls': calls})
    assert [g['value'] for g in got] == expect


# ------------------------------------------------- rounding, URL, ids, slugs

def test_display_rounding_matches_python(node_run):
    pct = [(1, 8, 0), (1, 3, 1), (2, 3, 1), (97, 100, 1), (4096, 4096, 1), (1, 80, 1),
           (5, 8, 1), (3971, 4096, 1), (1, 16, 2), (0, 7, 1), (4095, 4096, 2)]
    fixed = [(0.125, 2), (1.005, 2), (2.675, 2), (150.0, 2), (119.38895006510001, 2),
             (0.5, 0), (2.5, 0), (4096.5, 0), (-0.125, 2), (100.123456789, 4), (1e-9, 2)]
    calls = [{'fn': 'displayPct', 'args': list(a)} for a in pct] + \
            [{'fn': 'displayFixed', 'args': list(a)} for a in fixed]
    got = [g['value'] for g in node_run({'op': 'calls', 'calls': calls})]
    want = [MA.display_pct(*a) for a in pct] + [MA.display_fixed(*a) for a in fixed]
    assert got == want
    # pinned values (numpy / Python round would give '12' and '1.2')
    assert want[0] == '13' and want[5] == '1.3' and want[len(pct) + 1] == '1.00'


def test_url_round_trip_and_unknown_tokens(node_run):
    qs = ['?meta=vegas-2027-day2',
          '?league=great&mons=quagsire_shadow,corsola_galarian:m2,melmetal',
          '?league=ultra&mons=malamar_shadow:m1',
          '?league=great&mons=no_such_mon,melmetal:m7']
    calls = [{'fn': 'parseQuery', 'args': [q]} for q in qs]
    parsed = [g['value'] for g in node_run({'op': 'calls', 'calls': calls})]
    assert parsed[0]['meta'] == 'vegas-2027-day2'
    m = parsed[1]['mons']
    assert [(x['id'], x['moveset']) for x in m] == [('quagsire_shadow', 0), ('corsola_galarian', 2),
                                                    ('melmetal', 0)]
    assert parsed[1]['errors'] == [] and 'usage' not in parsed[1]
    assert [(x['id'], x['moveset']) for x in parsed[3]['mons']] == [('no_such_mon', 0), ('melmetal', 7)]
    ser = [g['value'] for g in node_run({'op': 'calls', 'calls': [
        {'fn': 'serializeQuery', 'args': [p]} for p in parsed]})]
    assert ser == qs                                   # canonical strings serialize to themselves
    again = [g['value'] for g in node_run({'op': 'calls', 'calls': [
        {'fn': 'parseQuery', 'args': [s]} for s in ser]})]
    assert again == parsed
    # an old link's usage= is ignored: the same meta, serialized without it, no error
    old = node_run({'op': 'calls', 'calls': [{'fn': 'parseQuery', 'args': [qs[1] + '&usage=25.04,,75']},
                                             {'fn': 'parseQuery', 'args': ['?league=great&mons=melmetal&usage=x,-3']}]})
    assert old[0]['value'] == parsed[1] and old[1]['value']['errors'] == []
    assert node_run({'op': 'calls', 'calls': [{'fn': 'serializeQuery', 'args': [old[0]['value']]}]})[0]['value'] == qs[1]
    # malformed input: kept and reported, never silently dropped
    bad = node_run({'op': 'calls', 'calls': [
        {'fn': 'parseQuery', 'args': ['?league=great&mons=melmetal,,a:b:c']},
        {'fn': 'parseQuery', 'args': ['?league=little&mons=Melmetal']}]})
    b0, b1 = bad[0]['value'], bad[1]['value']
    assert len(b0['mons']) == 3 and b0['mons'][1]['error'] == 'empty mon id'
    assert 'not a valid mon id' in b0['mons'][2]['error']
    assert b0['errors'] == []
    assert b1['league'] is None and b1['errors'][0] == 'unknown league "little"'
    assert b1['mons'][0]['id'] == 'melmetal'
    rt = node_run({'op': 'calls', 'calls': [{'fn': 'serializeQuery', 'args': [b0]}]})[0]['value']
    assert rt.startswith('?league=great&mons=melmetal,,a%3Ab%3Ac')


SPECIES = [('Melmetal', 'great', False), ('Quagsire', 'great', True), ('Corsola (Galarian)', 'great', False),
           ('Aegislash (Shield)', 'great', False), ('Sableye (Mega)', 'great', False),
           ('Ninetales (Alolan)', 'ultra', True), ("Farfetch'd (Galarian)", 'great', False),
           ('Mr. Mime (Galarian)', 'ultra', False), ('Zygarde (Complete Forme)', 'ultra', False),
           ('Forretress', 'great', False), ('Forretress', 'great', True), ('Deoxys (Defense)', 'ultra', False),
           ('Electrode (Hisuian)', 'great', False), ('Giratina (Altered)', 'ultra', True)]


def test_mon_ids_and_dive_slugs_match_python(node_run):
    dr = load_script('dive_registry')
    exc = BP.slug_exceptions()
    calls = []
    for sp, lg, sh in SPECIES:
        slug = ME.state_slug({'species': sp, 'league': lg, 'shadow': sh})
        calls += [{'fn': 'monIdFromSlug', 'args': [slug, lg]},
                  {'fn': 'monIdFromSpecies', 'args': [sp, sh]},
                  {'fn': 'diveSlug', 'args': [sp, lg, sh, exc]}]
    got = [g['value'] for g in node_run({'op': 'calls', 'calls': calls})]
    want = []
    for sp, lg, sh in SPECIES:
        want += [BP.mon_id(sp, sh), BP.mon_id(sp, sh),
                 dr.SLUG_EXCEPTIONS.get((sp, lg, sh)) or dr.dive_slug(sp, lg, sh)]
    assert got == want
    assert 'forretress-volt-switch-great-league' in want and 'corsola_galarian' in want


# ------------------------------------------------------------------- pipeline

def _repoint_manifest_entry(out, src_name, new_bytes, moveset_index):
    """Write ``new_bytes`` as an extra CORE file in ``out`` and list it in the
    manifest as moveset ``moveset_index`` of the same slug (test-only)."""
    man = json.loads((out / 'manifest.json').read_text())
    src = next(f for f in man['files'] if f['file'] == src_name)
    name = f'Azumarill_great.m{moveset_index}.core.{ME.hashlib.sha256(new_bytes).hexdigest()[:8]}.pgdx'
    (out / name).write_bytes(new_bytes)
    _, _, hcrc = ME.unpack(new_bytes)
    man['files'].append(dict(src, file=name, moveset_index=moveset_index, bytes=len(new_bytes),
                             sha256=ME.hashlib.sha256(new_bytes).hexdigest(), header_crc32=hcrc))
    (out / 'manifest.json').write_text(json.dumps(man))
    return name


@pytest.fixture(scope='module')
def synth_export(tmp_path_factory):
    d = tmp_path_factory.mktemp('export')
    out = d / 'out'
    # 300 spreads incl. (5, 10, 12); moveset 0 has exact CAP-threshold scores,
    # moveset 1 the same with a few flipped rows, so both have robust cells
    ivs = [iv for iv in _random_ivs(300, 7) if iv != (5, 10, 12)] + [(5, 10, 12)]
    core = ME.read_core(ME.build_core(make_state(ivs=ivs), 0))
    st = make_state(ivs=ivs, scores=_threshold_scores(core, 0, 1))
    st['moveset_data'].append(dict(copy.deepcopy(st['moveset_data'][0]), label='BUBBLE / HYDRO_PUMP',
                                   scores=_threshold_scores(core, 5, 2)))
    ME.export_blob(_write_blob(d, st), out)
    ME.write_manifest(out)
    return out


def test_pipeline_on_a_synthetic_export(node_run, synth_export):
    out = synth_export
    js = node_run({'op': 'pipeline', 'data': str(out), 'ivs': [5, 10, 12],
                   'query': '?league=great&mons=azumarill,azumarill:m1,registeel,bogus_mon,azumarill:m9'
                            '&usage=40,,30,5,1'})
    assert js['refusal'] is None
    assert js['events'] == ['cores', 'report', 'scores0', 'scores1']
    mons = {m['token']: m for m in js['mons']}
    assert mons['azumarill']['focal'] and mons['azumarill:m1']['focal']
    assert mons['registeel']['name'] == 'Registeel' and not mons['registeel']['focal']
    assert mons['bogus_mon']['unknown'] and 'no export file' in mons['bogus_mon']['note']
    assert 'no moveset m9' in mons['azumarill:m9']['note'] and mons['azumarill:m9']['name'] == 'Azumarill'
    assert js['opponents'] == ['Azumarill', 'Registeel']         # list order, names deduped
    # the report is compile_meta_report's on the same files / opponents (usage= ignored)
    man = json.loads((out / 'manifest.json').read_text())
    by_mi = {f['moveset_index']: f['file'] for f in man['files']
             if f['kind'] == 'core' and f['variant'] == 'default'}
    assert js['files'] == [by_mi[0], by_mi[1]]
    cores = [ME.read_core((out / by_mi[k]).read_bytes()) for k in (0, 1)]
    py = _jsonable(MA.compile_meta_report(cores, ['Azumarill', 'Registeel']))
    strict_equal(py, js['report'])
    # spread check: exact scores of spread (5, 10, 12) in every listed cell
    sc = {k: ME.read_scores((out / next(f['file'] for f in man['files'] if f['kind'] == 'scores'
                                        and f['core_file'] == by_mi[k])).read_bytes(), cores[k])
          for k in (0, 1)}
    n_rows = 0
    for k, chk in enumerate(js['checks']):
        h = cores[k]['header']
        row = [tuple(x) for x in zip(cores[k]['spreads']['atk_iv'], cores[k]['spreads']['def_iv'],
                                     cores[k]['spreads']['hp_iv'])].index((5, 10, 12))
        assert chk['row'] == row
        mi = {m['name']: m['index'] for m in h['modes']}
        for r in chk['rows']:
            oi, si = h['opponent_names'].index(r['opponent']), [s['label'] for s in h['scenarios']].index(r['scenario'])
            assert r['scores'] == [int(sc[k]['scores'][mi[m], oi, si, row]) for m in r['modes']]
            n_rows += 1
        assert chk['ivs'] == [5, 10, 12]
    assert n_rows >= 1
    html = js['html']                   # the detail section (renderDetail) of the same model
    assert 'undefined' not in html and 'NaN' not in html
    assert 'unknown id "bogus_mon"' in html and '<td>Registeel</td>' in html
    assert html.index('id="findings"') < html.index('id="detail-meta"') < html.index('id="how-to-read"')
    for term in ('Spread', 'Top 200', 'Opponent-IV setting', 'Fresh 1v1', 'Damage step', 'Coin-flip partners',
                 'Bait or no bait', 'Bake', 'Moveset suffix (:m1, :m2, ...)'):
        assert f'<dt>{term}</dt>' in html, term
    for gone in ('Attack to clear', 'Scenarios won', 'Focal baits'):    # the dropped tables' terms
        assert f'<dt>{gone}</dt>' not in html, gone
    # each table scrolls on its own (the report container does not)
    assert html.count('<table') >= 1 and html.count('<table') == html.count('<div class="scroll"><table')


# ------------------------------------------------- both plays (PLAN2 P5)

def _with_strat(st, strat_scores, analysis='pvpoke:pogodives'):
    """A state with the PoGoDives-strat modes beside the PvPoke ones, as a
    --policy both dive bakes them (policy innermost, strat_seats marker)."""
    base = list(st['opp_iv_modes'])
    for m in base:
        st['moveset_data'][0]['scores'][m + ':pogodives'] = strat_scores[m]
    st['opp_iv_modes'] = [x for m in base for x in (m, m + ':pogodives')]
    st['strat_seats'] = 'both'
    st['analysis_mode'] = analysis
    return st


def _strat_name(m):
    return m[:-len(':pogodives')] if m.endswith(':pogodives') else m


def _strip_strat(rep):
    """A report with ':pogodives' dropped from every mode name (to compare a
    strat report with a single-tier one)."""
    rep = copy.deepcopy(rep)
    for f in rep['focals']:
        for c in f['cells']:
            c['modes'] = {_strat_name(k): dict(v, mode=_strat_name(v['mode'])) for k, v in c['modes'].items()}
            for r in c['robust']:
                r['modes'] = [_strat_name(m) for m in r['modes']]
    return rep


@pytest.fixture(scope='module')
def both_tier_cores(tmp_path_factory):
    """One 300-spread Azumarill file on both plays (CAP-threshold scores; the
    strat grid has flipped rows, so its robust rows differ) and the two
    single-tier files holding each play's grids."""
    d = tmp_path_factory.mktemp('both')
    ivs = _random_ivs(300, 3)
    core = ME.read_core(ME.build_core(make_state(ivs=ivs), 0))
    pv, stv = _threshold_scores(core, 0, 3), _threshold_scores(core, 6, 9)
    out = {}
    for name, st in (('both', _with_strat(make_state(ivs=ivs, scores=copy.deepcopy(pv)), stv)),
                     ('pvpoke', make_state(ivs=ivs, scores=pv)), ('strat', make_state(ivs=ivs, scores=stv))):
        out[name] = d / f'{name}.pgdx'
        out[name].write_bytes(ME.build_core(st, 0))
    return out


def test_robust_rows_on_a_both_tier_file_follow_the_play(node_run, both_tier_cores):
    """robustness pairs exactly two modes per bait flag; a both-tier file has
    four. Pre-fix (no play filter) every robust row of a both-tier file was
    silently dropped (0 rows); now each play's report equals the single-tier
    file's of the same grids, in Python and in the JS port."""
    opps = ['Azumarill', 'Registeel']
    c = {k: ME.read_core(p.read_bytes()) for k, p in both_tier_cores.items()}
    reps = {}
    for pol, single in (('pvpoke', 'pvpoke'), ('pogodives', 'strat')):
        py = _jsonable(MA.compile_meta_report([c['both']], opps, policy=pol))
        js = node_run({'op': 'report', 'cores': [str(both_tier_cores['both'])], 'opponents': opps, 'policy': pol})
        assert js['ok'], js
        strict_equal(py, js['report'])
        want = _jsonable(MA.compile_meta_report([c[single]], opps))
        assert _strip_strat(py) == want
        reps[pol] = py
        k = _nontrivial(py)
        assert k['robust'] >= 2 and k['contested'] >= 6, (pol, k)
    # the two plays' reports differ (the strat grid has flipped rows)
    assert _strip_strat(reps['pogodives']) != reps['pvpoke']
    # the pre-fix value: all four modes of a bait flag in one pairing -> no robust row
    h = c['both']['header']
    cells = reps['pvpoke']['focals'][0]['cells']
    hit = [k for k, x in enumerate(cells) if x['robust']]
    assert hit
    for k in hit:
        oi = h['opponent_names'].index(cells[k]['opponent'])
        si = [x['label'] for x in h['scenarios']].index(cells[k]['scenario'])
        cell = {m['name']: MA.analyze_cell(c['both'], m['index'], oi, si) for m in h['modes']}
        assert MA.robustness(cell, h['modes']) == []
    # no default argument change for a single-tier file
    strict_equal(_jsonable(MA.compile_meta_report([c['pvpoke']], opps)),
                 node_run({'op': 'report', 'cores': [str(both_tier_cores['pvpoke'])], 'opponents': opps})['report'])


def test_play_choice_precedence_and_rules(node_run, both_tier_cores):
    calls = [['?play=pvpoke', '#play=pogodives', 'pogodives', 'pogodives'],
             ['?pair=a', '#x&play=pvpoke', 'pogodives', 'pogodives'],
             ['', '', 'pvpoke', 'pogodives'], ['', '', 'junk', 'pogodives'],
             ['?play=%E0%A4%A', '', None, 'pvpoke'], ['?play=strat', '', None, None]]
    got = node_run({'op': 'calls', 'calls': [{'fn': 'playWanted', 'args': a} for a in calls]})
    assert [g['value'] for g in got] == ['pvpoke', 'pvpoke', 'pvpoke', 'pogodives', 'pvpoke', None]
    info = {'plays': ['pvpoke', 'pogodives'], 'dflt': 'pogodives', 'same': False}
    got = node_run({'op': 'calls', 'calls': [
        {'fn': 'pickPlay', 'args': [info, 'pvpoke']}, {'fn': 'pickPlay', 'args': [info, None]},
        {'fn': 'pickPlay', 'args': [dict(info, same=True), 'pvpoke']},
        {'fn': 'pickPlay', 'args': [dict(info, plays=['pvpoke'], dflt='pvpoke'), 'pogodives']},
        {'fn': 'modeName', 'args': ['rank1', False, 'pogodives']}, {'fn': 'modeName', 'args': ['pvpoke', True, 'pvpoke']},
        {'fn': 'modeName', 'args': ['pvpoke', True, None]}]})
    assert [g['value'] for g in got] == ['pvpoke', 'pogodives', 'pogodives', 'pvpoke',
                                         'rank1:nobait:pogodives', 'pvpoke', 'pvpoke']
    # modeName spells the exporter's names
    names = [m['name'] for m in ME.read_core(both_tier_cores['both'].read_bytes())['header']['modes']]
    assert set(names) == {'pvpoke', 'pvpoke:nobait', 'rank1', 'rank1:nobait', 'pvpoke:pogodives',
                          'pvpoke:nobait:pogodives', 'rank1:pogodives', 'rank1:nobait:pogodives'}


@pytest.fixture(scope='module')
def both_tier_export(tmp_path_factory):
    d = tmp_path_factory.mktemp('both_export')
    ivs = [iv for iv in _random_ivs(300, 7) if iv != (5, 10, 12)] + [(5, 10, 12)]
    core = ME.read_core(ME.build_core(make_state(ivs=ivs), 0))
    out = {}
    for name, stv in (('differ', _threshold_scores(core, 6, 2)), ('same', _threshold_scores(core, 0, 1))):
        st = _with_strat(make_state(ivs=ivs, scores=_threshold_scores(core, 0, 1)), stv)
        out[name] = d / name
        (d / f'b_{name}').mkdir()
        ME.export_blob(_write_blob(d / f'b_{name}', st), out[name])
        ME.write_manifest(out[name])
    return out


def test_pipeline_opens_on_the_analysis_play_and_switches(node_run, both_tier_export):
    """runMeta: a meta whose every file was analysed on the strat opens on it;
    a wanted play the files carry is shown; identical plays fall back to the
    default (the page shows a sentence, not a switch). SCORES on demand fetch
    the shown play's cells only."""
    q = '?league=great&mons=azumarill,registeel'
    d = both_tier_export['differ']
    man = json.loads((d / 'manifest.json').read_text())
    core_f = next(f['file'] for f in man['files'] if f['kind'] == 'core')
    cores = [ME.read_core((d / core_f).read_bytes())]
    by_mode = {m['name']: m['index'] for m in cores[0]['header']['modes']}
    for want, shown in ((None, 'pogodives'), ('pvpoke', 'pvpoke'), ('pogodives', 'pogodives')):
        js = node_run({'op': 'pipeline', 'data': str(d), 'ivs': [5, 10, 12], 'query': q, 'play': want})
        assert js['refusal'] is None and js['play'] == shown, (want, js['play'])
        assert js['play_info'] == {'plays': ['pvpoke', 'pogodives'], 'dflt': 'pogodives', 'same': False}
        py = _jsonable(MA.compile_meta_report(cores, ['Azumarill', 'Registeel'], policy=shown))
        strict_equal(py, js['report'])
        assert _nontrivial(py)['robust'] >= 1
        idx = {int(k.split('|')[0]) for k in js['scores'][0]}
        assert idx and all((i >= 4) == (shown == 'pogodives') for i in idx), (shown, idx)
        assert all(cores[0]['header']['modes'][i]['policy'] == shown for i in idx)
    assert by_mode['pvpoke:pogodives'] == 4
    js = node_run({'op': 'pipeline', 'data': str(both_tier_export['same']), 'ivs': [5, 10, 12], 'query': q,
                   'play': 'pvpoke'})
    assert js['play_info']['same'] is True and js['play'] == 'pogodives'


def _shifted_scores(core, delta):
    """CAP-threshold scores with the threshold moved up by ``delta`` raw
    attack (a strat grid that wins fewer rows than the PvPoke one)."""
    raw = core['spreads']['raw_atk']
    out = {}
    for m in core['header']['modes']:
        S = np.empty((len(raw), len(SCEN), len(OPPS)), int)
        for oi, o in enumerate(core['header']['opponents']):
            ora = o['by_iv_setting'][m['opp_iv_setting']]['raw_atk']
            S[:, :, oi] = np.where(raw > ora + delta, 600, 400)[:, None]
        out[m['name']] = S.reshape(-1).tolist()
    return out


@pytest.fixture(scope='module')
def strat_shift_cores(tmp_path_factory):
    """One 300-spread file on both plays (strat threshold 3 raw attack above
    the PvPoke one) and the single-tier file of the strat grids alone."""
    d = tmp_path_factory.mktemp('strat_shift')
    refs = [(0, 15, 15), (4, 15, 13)]                     # SP rank 1 and the PvPoke default
    ivs = [iv for iv in _random_ivs(300, 3) if iv not in refs][:298] + refs
    core = ME.read_core(ME.build_core(make_state(ivs=ivs), 0))
    pv, stv = _shifted_scores(core, 0.0), _shifted_scores(core, 3.0)
    out = {'ivs': ivs}
    for name, st in (('both', _with_strat(make_state(ivs=ivs, scores=copy.deepcopy(pv)), stv)),
                     ('strat', make_state(ivs=ivs, scores=stv))):
        out[name] = d / f'{name}.pgdx'
        out[name].write_bytes(ME.build_core(st, 0))
    return out


def test_copy_lines_and_pair_cells_count_the_shown_play(node_run, strat_shift_cores):
    """A both-tier file shown on the strat: copyLines' 'IV-decided scenarios
    won' (the Mine view's cards) and pairCells' baseline read the strat's
    baiting mode, so they equal the strat-only file's. Pre-fix copyLines
    counted the PvPoke-play outcome against the strat's decided cells
    (MEASURED here: 397 of 600 copies wrong; e.g. IV 7/13/4 at the pvpoke
    setting 'won 4 / 4' against 0 / 4), in Python and JS alike."""
    opps = ['Azumarill', 'Registeel']
    paths = strat_shift_cores
    both, strat = (ME.read_core(paths[k].read_bytes()) for k in ('both', 'strat'))
    static = MA.damage_static_for_headers([both['header']])

    def model(core, play):
        rep = MA.compile_meta_report([core], opps, policy=play or 'pvpoke')
        return {'report': rep, 'cmp': MA.cmp_pairs([core]), 'damage': MA.damage_steps([core], static),
                'files': [core], 'play': play}
    mb, ms = model(both, 'pogodives'), model(strat, None)
    copies = [[0, list(map(int, iv)), s] for iv in paths['ivs'] for s in MA.SETTINGS]
    py_b = [MA.copy_lines(mb, i, ivs, s) for i, ivs, s in copies]
    py_s = [MA.copy_lines(ms, i, ivs, s) for i, ivs, s in copies]
    assert [x['counts'] for x in py_b] == [x['counts'] for x in py_s]
    assert min(x['counts']['decided']['of'] for x in py_s) >= 4             # decided cells exist
    assert len({x['counts']['decided']['won'] for x in py_s}) >= 2
    # the pre-fix count (the PvPoke play's outcome on the strat report's cells) is wrong in many copies
    pre = [MA.copy_lines(dict(mb, play=None), i, ivs, s) for i, ivs, s in copies]
    assert sum(a['counts']['decided'] != b['counts']['decided'] for a, b in zip(pre, py_s)) >= 300
    # the JS port, on the strat play, equals the Python reference
    job = {'op': 'wp1', 'opponents': opps, 'static': static, 'quotes': [], 'copies': copies, 'pair_damage': [],
           'pair_cells': [[0, 0, s] for s in MA.SETTINGS]}
    js_b = node_run(dict(job, cores=[str(paths['both'])], policy='pogodives'))
    js_s = node_run(dict(job, cores=[str(paths['strat'])]))
    strict_equal(_jsonable(py_b), js_b['copies'])
    # pairCells: the mirror's baseline on the strat = the strat-only file's (pre-fix shape: modes['pvpoke']
    # of a strat report cell is undefined)
    base = [[c['scen'], c['baseline']] for cells in js_b['pair_cells'] for c in cells]
    assert base == [[c['scen'], c['baseline']] for cells in js_s['pair_cells'] for c in cells]
    assert sum(b is not None for _, b in base) >= 4
    js_p = node_run(dict(job, cores=[str(paths['both'])], policy='pvpoke'))
    assert base != [[c['scen'], c['baseline']] for cells in js_p['pair_cells'] for c in cells]


def test_play_switch_markup(node_run):
    both = {'plays': ['pvpoke', 'pogodives'], 'dflt': 'pogodives', 'same': False}
    got = node_run({'op': 'calls', 'calls': [
        {'fn': 'playSwitch', 'args': [{'playInfo': both, 'play': 'pogodives'}]},
        {'fn': 'playSwitch', 'args': [{'playInfo': dict(both, same=True), 'play': 'pogodives'}]},
        {'fn': 'playSwitch', 'args': [{'playInfo': {'plays': ['pvpoke'], 'dflt': 'pvpoke', 'same': False},
                                       'play': 'pvpoke'}]},
        {'fn': 'playSwitch', 'args': [{}]}]})
    sw, same, single, none = [g['value'] for g in got]
    assert '<button type="button" data-play="pogodives" aria-pressed="true">PoGoDives strategy</button>' in sw
    assert '<button type="button" data-play="pvpoke" aria-pressed="false">PvPoke strategy</button>' in sw
    assert sw.index('data-play="pogodives"') < sw.index('data-play="pvpoke"') and 'data-gloss="play"' in sw
    assert 'data-play' not in same and 'give identical results in this meta' in same
    assert single == '' and none == ''
    # the labels are the dive pages' (one toggle across the site)
    load_script('deep_dive_rendering')
    import deep_dive_rendering as R
    for k, v in R.PLAY_LABELS.items():
        assert f'>{v}</button>' in sw, k


def test_pipeline_reports_stale_files_per_mon(node_run, synth_export, tmp_path):
    """P4: a CORE file whose size or header CRC32 disagrees with the manifest
    is refused for that mon only ('stale data'); the rest still render."""
    out = tmp_path / 'stale'
    shutil.copytree(synth_export, out)
    man = json.loads((out / 'manifest.json').read_text())
    m0 = next(f['file'] for f in man['files'] if f['kind'] == 'core' and f['moveset_index'] == 0
              and f['variant'] == 'default')
    _repoint_manifest_entry(out, m0, (out / m0).read_bytes(), 5)     # a healthy third focal
    man = json.loads((out / 'manifest.json').read_text())
    for f in man['files']:
        if f['kind'] == 'core' and f['variant'] == 'default':
            if f['moveset_index'] == 0:
                f['bytes'] += 8
            elif f['moveset_index'] == 1:
                f['header_crc32'] ^= 1
    (out / 'manifest.json').write_text(json.dumps(man))
    js = node_run({'op': 'pipeline', 'data': str(out), 'ivs': [5, 10, 12],
                   'query': '?league=great&mons=azumarill,azumarill:m1,azumarill:m5,registeel'})
    mons = {m['token']: m for m in js['mons']}
    assert 'manifest says' in mons['azumarill']['loadError'] and 'stale data' in mons['azumarill']['loadError']
    assert 'header CRC32' in mons['azumarill:m1']['loadError'] and 'stale data' in mons['azumarill:m1']['loadError']
    assert mons['azumarill:m5']['loadError'] is None and len(js['files']) == 1
    assert js['report'] and js['report']['focals'][0]['cells']
    assert js['html'].count('could not load:') == 2 and 'with a problem' in js['html']


def test_stale_run_does_not_overwrite_the_current_runs_scores(node_run, synth_export):
    """A meta edited while a SCORES fetch is in flight: the outdated run's
    late SCORES must not replace the current run's cells (the old session-wide
    cache did, and the spread check then threw on the missing cells)."""
    js = node_run({'op': 'race', 'data': str(synth_export), 'ivs': [5, 10, 12],
                   'queryA': '?league=great&mons=azumarill',
                   'queryB': '?league=great&mons=azumarill,registeel'})
    assert js['a_stale'] and len(js['files']) == 1
    chk = js['checks'][0]
    assert chk['row'] >= 0 and chk['rows']
    man = json.loads((synth_export / 'manifest.json').read_text())
    core = ME.read_core((synth_export / js['files'][0]).read_bytes())
    sc = ME.read_scores((synth_export / next(f['file'] for f in man['files']
                                             if f.get('core_file') == js['files'][0])).read_bytes(), core)
    h = core['header']
    mi = {m['name']: m['index'] for m in h['modes']}
    for r in chk['rows']:
        assert r['opponent'] == 'Registeel'          # run A listed no cells for this file
        oi, si = h['opponent_names'].index(r['opponent']), [s['label'] for s in h['scenarios']].index(r['scenario'])
        assert r['scores'] == [int(sc['scores'][mi[m], oi, si, chk['row']]) for m in r['modes']]


def test_iv_inputs_parse(node_run):
    vals = [['', '', ''], ['0', '0', '0'], ['15', '15', ' 15 '], ['16', '0', '0'], ['-1', '0', '0'],
            ['1e1', '0', '0'], ['a', '0', '0'], ['1', '2']]
    got = [g['value'] for g in node_run({'op': 'calls', 'calls': [
        {'fn': 'parseIvInputs', 'args': [v]} for v in vals]})]
    assert got == [None, [0, 0, 0], [15, 15, 15], None, None, [10, 0, 0], None, None]


def test_pipeline_refuses_mixed_bakes(node_run, synth_export, tmp_path):
    out = tmp_path / 'mixed'
    shutil.copytree(synth_export, out)
    man = json.loads((out / 'manifest.json').read_text())
    m0 = next(f['file'] for f in man['files'] if f['kind'] == 'core' and f['moveset_index'] == 0
              and f['variant'] == 'default')
    other = _repack((out / m0).read_bytes(),
                    header_edit=lambda hh: hh['stamps'].update(engine_hash='deadbeef0000'))
    _repoint_manifest_entry(out, m0, other, 5)
    js = node_run({'op': 'pipeline', 'data': str(out), 'ivs': [0, 0, 0],
                   'query': '?league=great&mons=azumarill,azumarill:m5'})
    assert js['report'] is None and js['refusal'] and 'mixed bake stamps' in js['refusal'][0]
    assert js['events'] == ['cores', 'report']


# ---------------------------------------------------------------- built page

def test_named_meta_schema(tmp_path):
    vegas = BP.load_meta(REPO_ROOT / 'metas' / 'vegas-2027-day2.toml')
    assert vegas['league'] == 'great' and len(vegas['entries']) == 14
    by = {(e['species'], e['shadow']): e for e in vegas['entries']}
    assert [(e['species'], e['shadow']) for e in vegas['entries']][:4] == [
        ('Melmetal', False), ('Quagsire', False), ('Quagsire', True), ('Lopunny', False)]
    assert all(set(e) == {'species', 'shadow', 'mon'} for e in vegas['entries'])
    assert ('Hydreigon', False) not in by and by[('Hydreigon', True)]['mon'] == 'hydreigon_shadow'
    assert by[('Corsola (Galarian)', False)]['mon'] == 'corsola_galarian'
    bad = {
        'id': 'id = "other"\ntitle = "t"\nleague = "great"\n[[entries]]\nspecies = "A"\n',
        'league': 'id = "x"\ntitle = "t"\nleague = "little"\n[[entries]]\nspecies = "A"\n',
        'dup': 'id = "x"\ntitle = "t"\nleague = "great"\n[[entries]]\nspecies = "A"\n[[entries]]\nspecies = "A"\n',
        'usage': 'id = "x"\ntitle = "t"\nleague = "great"\n[[entries]]\nspecies = "A"\nusage = 2.5\n',
        'key': 'id = "x"\ntitle = "t"\nleague = "great"\n[[entries]]\nspecies = "A"\nnote = "n"\n',
    }
    for k, text in bad.items():
        (tmp_path / 'x.toml').write_text(text)
        with pytest.raises(BP.MetaError):
            BP.load_meta(tmp_path / 'x.toml')
    (tmp_path / 'x.toml').write_text(bad['usage'].replace('usage = 2.5', 'shadow = true'))
    assert BP.load_meta(tmp_path / 'x.toml')['entries'][0]['shadow'] is True      # positive control


def test_page_build_refuses_an_export_of_another_version(synth_export, tmp_path):
    """A v1 export (before PLAN2 P5) under the v2 reader would publish a
    page that refuses its own data (publish_website.sh rebuilds meta/ from
    the existing export). The builder refuses first and writes nothing."""
    old = tmp_path / 'old_export'
    shutil.copytree(synth_export, old)
    man = json.loads((old / 'manifest.json').read_text())
    (old / 'manifest.json').write_text(json.dumps(dict(man, version=ME.FORMAT_VERSION - 1)))
    out = tmp_path / 'site' / 'meta'
    out.mkdir(parents=True)
    (out / 'index.html').write_text('the earlier page')
    with pytest.raises(ValueError, match=f'pgdx v{ME.FORMAT_VERSION - 1}, the page reads v{ME.FORMAT_VERSION}'):
        BP.build(out, data_dir=old, sprites=False)
    assert (out / 'index.html').read_text() == 'the earlier page' and not (out / 'data').exists()
    page, n = BP.build(out, data_dir=synth_export, sprites=False)      # positive control
    assert n >= 2 and page.read_text() != 'the earlier page'


def test_built_page_has_engine_metas_and_no_outside_urls(synth_export, tmp_path):
    import re
    from gopvpsim.attribution import PVPOKE_ATTRIBUTION_HTML
    from gopvpsim.theme import GRUVBOX_CREDIT_HTML
    from PIL import Image
    out = tmp_path / 'site' / 'meta'
    cache = tmp_path / 'sprite_cache'          # one plain hit, one -home hit
    cache.mkdir()
    Image.new('RGBA', (256, 256), (200, 40, 40, 255)).save(cache / 'azumarill.png')
    Image.new('RGBA', (256, 200), (40, 40, 200, 255)).save(cache / 'registeel-home.png')
    page, n = BP.build(out, data_dir=synth_export, sprite_cache=cache)
    text = page.read_text()
    assert ENGINE.read_text() in text
    cfg = json.loads(re.search(r'<script type="application/json" id="meta-config">(.*?)</script>',
                               text, re.S).group(1))
    assert cfg['dataPath'] == 'data/'
    # move display names from the project's gamemaster rule (auto_gen_narrative.move_display)
    assert cfg['moveNames']['WEATHER_BALL_FIRE'] == 'Weather Ball (Fire)' and len(cfg['moveNames']) >= 300
    assert {m['id'] for m in cfg['metas']} >= {'vegas-2027-day2'}
    assert 'Auto-generated from simulation data.' in text
    assert '<div id="meta-status" class="muted" role="status" aria-live="polite"></div>' in text
    # the controller's regions, empty (tables scroll one by one, not the report)
    for region in ('<div id="meta-head">', '<div id="meta-app" hidden></div>', '<main id="meta-report"></main>',
                   '<div id="meta-pop" hidden></div>'):
        assert region in text, region
    # sprites: the config names only staged files, each a 128 px palette PNG
    assert cfg['sprites'] == {'Azumarill': 'sprites/azumarill.png', 'Registeel': 'sprites/registeel.png'}
    for rel in cfg['sprites'].values():
        im = Image.open(out / rel)
        assert im.size == (128, 128) and im.mode == 'P'
    assert sorted(x.name for x in (out / 'sprites').iterdir()) == ['azumarill.png', 'registeel.png']
    man = json.loads((out / 'data' / 'manifest.json').read_text())
    assert n == len(man['files']) >= 4 and all((out / 'data' / f['file']).is_file() for f in man['files'])
    url = re.compile(r'''https?://|\bhref\s*=\s*["']?(?:/|[a-z][a-z0-9+.-]*:)|\bsrc\s*=\s*["']?(?:/|[a-z]+:)''', re.I)
    assert len(url.findall(text)) >= 3          # positive control: the attribution links
    rest = text.replace(PVPOKE_ATTRIBUTION_HTML, '').replace(GRUVBOX_CREDIT_HTML, '')
    assert url.findall(rest) == []
    assert 'href="../support.html"' in rest and 'href="../index.html"' in rest
    # link mode: one symlink to the export directory, nothing copied
    BP.build(out, data_dir=synth_export, link=True)
    assert (out / 'data').is_symlink() and (out / 'data').resolve() == synth_export.resolve()
    BP.build(out, data_dir=synth_export, sprites=False)      # back to a copy; the export is untouched
    assert not (out / 'data').is_symlink() and (synth_export / 'manifest.json').is_file()
    # --no-sprites: an empty map; the old sprites directory is not left behind as if staged
    cfg2 = json.loads(re.search(r'id="meta-config">(.*?)</script>', (out / 'index.html').read_text(), re.S).group(1))
    assert cfg2['sprites'] == {} and not (out / 'sprites').exists()


# ------------------------------------------------------ real exports (local)

def _real_manifest():
    p = EXPORT_DIR / 'manifest.json'
    if not p.is_file():
        pytest.skip('no userdata/meta_export/manifest.json')
    man = json.loads(p.read_text())
    if man.get('version') != ME.FORMAT_VERSION:
        # an export older than the format (e.g. before the strat tier, v2):
        # the page refuses it too; a meta re-export brings these back
        pytest.skip(f"userdata/meta_export is pgdx v{man.get('version')}, the reader v{ME.FORMAT_VERSION}")
    return man


def _real_cores(man, league):
    fs = [f for f in man['files'] if f['kind'] == 'core' and f['variant'] == 'default'
          and f['moveset_index'] == 0 and f['league'] == league and f['cup'] is None]
    return [f for f in fs if (EXPORT_DIR / f['file']).is_file()]


@pytest.mark.local_artifacts
@pytest.mark.parametrize('slug', ['Quagsire_great', 'Aegislash_Shield_great', 'Vigoroth_great_shadow'])
def test_decoder_matches_python_on_real_exports(node_run, slug, tmp_path):
    man = _real_manifest()
    core = next((f for f in man['files'] if f['slug'] == slug and f['kind'] == 'core'
                 and f['moveset_index'] == 0 and f['variant'] == 'default'), None)
    if core is None:
        pytest.skip(f'{slug} not in the export')
    sc = next(f for f in man['files'] if f['core_file'] == core['file'])
    _compare_decode(node_run, EXPORT_DIR / core['file'], EXPORT_DIR / sc['file'], tmp_path / 'o')


@pytest.mark.local_artifacts
def test_analysis_matches_python_on_real_quagsire_melmetal(node_run):
    man = _real_manifest()
    fs = {f['slug']: f for f in _real_cores(man, 'great')}
    if not {'Quagsire_great', 'Melmetal_great'} <= set(fs):
        pytest.skip('Quagsire_great / Melmetal_great not exported')
    rep = _report_parity(node_run, [EXPORT_DIR / fs[s]['file'] for s in ('Quagsire_great', 'Melmetal_great')],
                         ['Quagsire', 'Melmetal'])
    k = _nontrivial(rep)
    assert k['cells'] == 2 * 2 * 9 and k['contested'] >= 1


@pytest.mark.local_artifacts
@pytest.mark.slow                  # grows with the export: every m0 file x every m0 focal
@pytest.mark.parametrize('league', ['great', 'ultra'])
def test_analysis_matches_python_on_all_real_exports(node_run, league):
    man = _real_manifest()
    fs = _real_cores(man, league)
    if not fs:
        pytest.skip(f'no {league} exports')
    names = [f['species'] + (' (Shadow)' if f['shadow'] else '') for f in fs]
    opponents = list(dict.fromkeys(names)) + ['Lopunny', 'Not A Pokemon']
    rep = _report_parity(node_run, [EXPORT_DIR / f['file'] for f in fs], opponents)
    k = _nontrivial(rep)
    assert k['cells'] >= len(fs) * 9 and k['missing'] >= len(fs)
    if league == 'great':
        assert k['contested'] >= 10 and k['robust'] >= 1


# ----------------------------------------------- charged attack priority pairs

def _cmp_dict(species, shadow, atk, rank, r1, pd, fc=False):
    return {'header': {'species': species, 'shadow': shadow, 'slug': species.lower(), 'focal': {'form_change': fc},
                       'references': [{'name': 'sp_rank_1', 'row': r1}, {'name': 'pvpoke_default', 'row': pd}]},
            'spreads': {'raw_atk': [float(v) for v in atk], 'sp_rank': [int(r) for r in rank]}}


def _cmp_nontrivial(out):
    """Guard against 'both empty': several Pokemon, all three classes, ties,
    and a top-spread subset that differs from all spreads somewhere."""
    assert len(out['pokemon']) >= 2 and len(out['pairs']) == len(out['pokemon']) ** 2
    assert any(p['pairs_tie'] for p in out['pairs'])
    assert any(m['top_n'] < m['n'] for m in out['pokemon'])
    assert any(p['top'] != {k: p[k] for k in p['top']} for p in out['pairs'])


def test_cmp_pairs_matches_python_on_synthetic_tables(node_run):
    rng = np.random.default_rng(11)
    files = []
    for k, (sp, sh, n, lo, hi) in enumerate([('Aa', False, 260, 100, 112), ('Aa', True, 260, 100, 112),
                                              ('Bb', False, 150, 108, 118), ('Cc', False, 40, 130, 131),
                                              ('Aa', False, 9, 0, 1)]):        # second Aa file: skipped
        atk = np.round(rng.uniform(lo, hi, n) * 8) / 8          # coarse grid: many exact ties
        rank = rng.permutation(n) + 1
        files.append(_cmp_dict(sp, sh, atk, rank, int(np.argmin(rank)), None if k == 2 else k, fc=(k == 3)))
    py = _jsonable(MA.cmp_pairs([dict(f, spreads={c: np.array(v) for c, v in f['spreads'].items()}) for f in files]))
    got = node_run({'op': 'calls', 'calls': [{'fn': 'cmpPairs', 'args': [files]}]})[0]
    assert got['ok'], got
    strict_equal(py, got['value'])
    _cmp_nontrivial(py)
    assert {p['class'] for p in py['pairs']} == {'always', 'never', 'depends'}
    # the bin-width boundary: exactly 25 widths of 0.25 keeps 0.25
    edge = [_cmp_dict('X', False, [10.0], [1], 0, 0), _cmp_dict('Y', False, [16.25], [1], 0, 0)]
    py = _jsonable(MA.cmp_pairs([dict(f, spreads={c: np.array(v) for c, v in f['spreads'].items()}) for f in edge]))
    got = node_run({'op': 'calls', 'calls': [{'fn': 'cmpPairs', 'args': [edge]}]})[0]
    strict_equal(py, got['value'])
    assert py['pairs'][1]['bins']['width'] == 0.25


def test_cmp_pairs_matches_python_on_decoded_cores(node_run, synth_cores):
    py = _jsonable(MA.cmp_pairs([ME.read_core(p.read_bytes()) for p in synth_cores]))
    js = node_run({'op': 'cmp', 'cores': [str(p) for p in synth_cores]})
    strict_equal(py, js)
    (m,) = py['pokemon']                       # three Azumarill files: the first (7 spreads) counts
    assert m['n'] == 7 and m['top_n'] == 7 and py['pairs'][0]['pairs_tie'] >= 7


@pytest.mark.local_artifacts
def test_cmp_pairs_matches_python_on_real_exports(node_run):
    man = _real_manifest()
    fs = _real_cores(man, 'great')
    if len(fs) < 2:
        pytest.skip('fewer than two great-league exports')
    paths = [EXPORT_DIR / f['file'] for f in fs]
    py = _jsonable(MA.cmp_pairs([ME.read_core(p.read_bytes()) for p in paths]))
    js = node_run({'op': 'cmp', 'cores': [str(p) for p in paths]})
    strict_equal(py, js)
    _cmp_nontrivial(py)


# ------------------------------------------------------------- at a glance

MODES4 = ('pvpoke', 'pvpoke:nobait', 'rank1', 'rank1:nobait')
GLANCE_OPP_ATK = {'pvpoke': 99.5, 'rank1': 98.5}


def _gcell(opp, scen, wins=None, r1=None, robust=()):
    """A compiled-report cell (only the fields the summary and renderers read):
    ``wins`` / ``r1`` map mode -> spreads winning of 100 / SP rank 1's score."""
    wins, r1 = wins or {}, r1 or {}
    modes = {m: {'mode': m, 'n': 100, 'wins': wins.get(m, 0), 'ties': 0, 'contested': m in wins,
                 'ref_scores': {'sp_rank_1': r1.get(m, 450), 'pvpoke_default': 450},
                 'opp_raw_atk': GLANCE_OPP_ATK[m.split(':')[0]]} for m in MODES4}
    return {'opponent': opp, 'scenario': scen, 'form_change_caveat': False, 'modes': modes, 'robust': list(robust)}


def _grob(baits, stat, t, cmp=None, direction=1):
    m = ['pvpoke', 'rank1'] if baits else ['pvpoke:nobait', 'rank1:nobait']
    r = {'focal_baits': baits, 'stat': stat, 'direction': direction, 'modes': m, 'thresholds': list(t),
         'correct': [99, 99], 'n': 100}
    if stat == 'atk':
        r['cmp'] = cmp
    return r


SCEN9 = [f'{f}v{o}' for f in range(3) for o in range(3)]


def glance_report():
    """F1 vs A holds one cell of every rank-1 class; F1 vs B one rank-1-not-in-
    export cell; F1 vs C and F2 vs B / C are not simulated."""
    a = {
        # an identical bait pair (collapses to one row); rank 1 wins both settings
        '0v0': dict(wins={'pvpoke': 40, 'rank1': 60, 'pvpoke:nobait': 40, 'rank1:nobait': 60},
                    r1={'pvpoke': 600, 'rank1': 610, 'pvpoke:nobait': 600, 'rank1:nobait': 610},
                    robust=[_grob(True, 'atk', (100, 101), 'both'), _grob(False, 'atk', (100, 101), 'both')]),
        # the two opponent-IV settings disagree about rank 1
        '0v1': dict(wins={'pvpoke': 30, 'rank1': 35}, r1={'pvpoke': 600, 'rank1': 400},
                    robust=[_grob(True, 'atk', (104, 104), 'one')]),
        # baiting and not baiting disagree about rank 1 (a differing pair: two rows)
        '1v0': dict(wins={'pvpoke': 20, 'rank1': 25, 'pvpoke:nobait': 10, 'rank1:nobait': 15},
                    r1={'pvpoke': 600, 'rank1': 600, 'pvpoke:nobait': 400, 'rank1:nobait': 400},
                    robust=[_grob(True, 'atk', (100, 101), 'both'), _grob(False, 'atk', (100, 101), 'both')]),
        '1v1': dict(wins={'pvpoke': 50, 'rank1': 70}, r1={'pvpoke': 400, 'rank1': 450},
                    robust=[_grob(True, 'atk', (102, 103), 'none')]),
        # exactly 500 is a tie, not a win
        '2v2': dict(wins={'pvpoke': 45, 'rank1': 45}, r1={'pvpoke': 500, 'rank1': 500},
                    robust=[_grob(True, 'def', (80, 81))]),
    }
    f1 = [_gcell('A', s, **a.get(s, {})) for s in SCEN9]
    f1 += [_gcell('B', s, **({'wins': {'pvpoke:nobait': 90, 'rank1:nobait': 95},
                              'robust': [_grob(False, 'hp', (150, 150), direction=-1)]} if s == '2v0' else {}))
           for s in SCEN9]
    for c in f1:                      # F1's rank 1 is missing from the B 2v0 cell's export
        if c['opponent'] == 'B' and c['scenario'] == '2v0':
            for m in c['modes'].values():
                m['ref_scores']['sp_rank_1'] = None
    refs = [{'name': 'sp_rank_1', 'ivs': [0, 15, 15], 'row': 1, 'sp_rank': 1, 'raw_atk': 99.0},
            {'name': 'pvpoke_default', 'ivs': [4, 15, 15], 'row': 2, 'sp_rank': 9, 'raw_atk': 101.0}]
    foc = lambda name, cells, missing: {
        'name': name, 'slug': name + '_great', 'moveset_index': 0,
        'moveset_label': 'MUD_SHOT / WEATHER_BALL_FIRE, ZZZ_UNKNOWN_MOVE', 'level_cap_variant': 'default',
        'form_change': False, 'references': refs, 'missing_opponents': missing, 'cells': cells}
    return {'format': 'pgdx-meta-report', 'version': 1, 'league': 'great',
            'stamps': {'engine_hash': 'e0', 'gamemaster_hash': 'g0'},
            'opponents': [{'name': 'A'}, {'name': 'B'}, {'name': 'C'}],
            'rules': {}, 'focals': [foc('F1', f1, ['C']), foc('F2', [_gcell('A', s) for s in SCEN9], ['B', 'C'])]}


def glance_model(report):
    atk = {'raw_atk': [95 + 0.1 * i for i in range(100)]}
    hdr = {'n_spreads': 100, 'opponents': [{'name': 'A', 'moveset': ['MUD_SHOT', ['WEATHER_BALL_FIRE']]}]}
    entry = {'species': 'F1', 'shadow': False, 'label': 'MUD_SHOT / WEATHER_BALL_FIRE, ZZZ_UNKNOWN_MOVE', 'moveset': 0}
    mons = [{'token': 'f1', 'id': 'f1', 'name': 'F1', 'entry': entry},
            {'token': 'f2', 'id': 'f2', 'name': 'F2', 'entry': dict(entry, species='F2')}]
    return {'league': 'great', 'errors': [], 'refusal': None, 'report': report, 'mons': mons,
            'files': [{'core': {'header': hdr, 'spreads': atk}}, {'core': {'header': hdr, 'spreads': atk}}],
            'opponents': ['A', 'B', 'C']}


def with_f2_beating_a(report, name='F2'):
    """The report with F2 (renamed ``name``) also needing to out-attack A in 0v0."""
    rep = copy.deepcopy(report)
    f2 = rep['focals'][1]
    f2['name'] = name
    f2['cells'][0] = _gcell('A', '0v0', wins={'pvpoke': 50, 'rank1': 50}, r1={'pvpoke': 600, 'rank1': 600},
                            robust=[_grob(True, 'atk', (99.6, 99.6), 'both')])
    return rep


def _find(focal, fi, opp, oi, stat, t, cmp, sc, r1, o, lo, hi, direction=1):
    return {'focal': focal, 'focal_index': fi, 'opponent': opp, 'opponent_index': oi, 'stat': stat,
            'direction': direction, 'thresholds': t, 'cmp': cmp, 'scenarios': sc, 'rank1': r1,
            'rank1_outcomes': o, 'highlight': r1 == 'loss', 'win_lo': [lo, 100], 'win_hi': [hi, 100]}


def test_summarize_report_on_a_hand_built_report(node_run):
    got = node_run({'op': 'calls', 'calls': [{'fn': 'summarizeReport', 'args': [glance_report()]},
                                             {'fn': 'summarizeReport', 'args': [with_f2_beating_a(glance_report())]},
                                             {'fn': 'summarizeReport', 'args': [with_f2_beating_a(glance_report(), 'F1')]}]})
    assert all(g['ok'] for g in got), got
    s, s2, s3 = (g['value'] for g in got)
    assert s['headline'] == {'focals': 2, 'opponents': 3, 'scenarios': 9, 'possible': 54, 'simulated': 27,
                             'not_simulated_pairs': 3, 'decided': 6, 'cmp': 3, 'rank1_loses': 1}
    assert s['counts'] == {'win': 1, 'loss': 1, 'tie': 1, 'depends': 1, 'bait': 1, 'na': 1, 'none': 21, 'nosim': 27}
    assert s['opponents'] == ['A', 'B', 'C']
    N, X = 'none', 'nosim'
    assert s['grid'] == [
        {'focal': 'F1', 'cells': [
            {'opponent': 'A', 'simulated': True, 'classes': ['win', 'depends', N, 'bait', 'loss', N, N, N, 'tie']},
            {'opponent': 'B', 'simulated': True, 'classes': [N, N, N, N, N, N, 'na', N, N]},
            {'opponent': 'C', 'simulated': False, 'classes': [X] * 9}]},
        {'focal': 'F2', 'cells': [
            {'opponent': 'A', 'simulated': True, 'classes': [N] * 9},
            {'opponent': 'B', 'simulated': False, 'classes': [X] * 9},
            {'opponent': 'C', 'simulated': False, 'classes': [X] * 9}]}]
    # merged findings (the 1v0 bait-yes row joins 0v0's; 1v0 bait-no stays apart),
    # by focal in list order, then rank-1-loses (highlighted) first, then lowest share of winning spreads
    ww, ll = ['win', 'win'], ['loss', 'loss']
    f1 = [_find('F1', 0, 'A', 0, 'atk', [100, 101], 'both', ['1v0'], 'loss', ll, 10, 15),
          _find('F1', 0, 'A', 0, 'atk', [102, 103], 'none', ['1v1'], 'loss', ll, 50, 70),
          _find('F1', 0, 'A', 0, 'atk', [100, 101], 'both', ['0v0', '1v0'], 'win', ww, 20, 60),
          _find('F1', 0, 'A', 0, 'atk', [104, 104], 'one', ['0v1'], 'depends', ['win', 'loss'], 30, 35),
          _find('F1', 0, 'A', 0, 'def', [80, 81], None, ['2v2'], 'tie', ['tie', 'tie'], 45, 45),
          _find('F1', 0, 'B', 1, 'hp', [150, 150], None, ['2v0'], 'na', [None, None], 90, 95, direction=-1)]
    assert s['findings'] == f1
    assert s2['findings'] == f1 + [_find('F2', 1, 'A', 0, 'atk', [99.6, 99.6], 'both', ['0v0'], 'win', ww, 50, 50)]
    # shared targets need two differently named focals: F1 alone in four
    # scenarios is none, and neither is a second F1 (another moveset)
    assert s['shared'] == [] and s3['shared'] == []
    assert s2['shared'] == [{'opponent': 'A', 'opp_atk': [99.5, 98.5], 'cmp': True, 'focals': [
        {'focal': 'F1', 'focal_index': 0, 'scenarios': [{'scenario': '0v0', 'cmp': True}, {'scenario': '0v1', 'cmp': True},
                                                       {'scenario': '1v0', 'cmp': True}, {'scenario': '1v1', 'cmp': False}]},
        {'focal': 'F2', 'focal_index': 1, 'scenarios': [{'scenario': '0v0', 'cmp': True}]}]}]


def _tbody_rows(html):
    import re
    return re.findall(r'<tr[^>]*>(.*?)</tr>', html.split('<tbody>', 1)[1].split('</tbody>', 1)[0])


def _cells(row):
    import re
    return [re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', c)).replace('&gt;', '>').replace('&lt;', '<').strip()
            for c in re.findall(r'<td[^>]*>(.*?)</td>', row)]


GLANCE_CTX = {'existingDives': None, 'slugExceptions': {},
              'moveNames': {'MUD_SHOT': 'Mud Shot', 'WEATHER_BALL_FIRE': 'Weather Ball (Fire)'}}


def _cmp_page_model():
    """The hand-built report's model with a CAP block: F1 (208 spreads, the top
    200 all at 50, five rank 201-205 at 40 and three rank 206-208 at 50.5), F2
    (two spreads), H (three), and a listed Z with no export file."""
    f1 = _cmp_dict('F1', False, [40.0] * 5 + [50.5] * 3 + [50.0] * 200,
                   list(range(201, 209)) + list(range(1, 201)), 8, 0)
    f2 = _cmp_dict('F2', False, [49.0, 40.0], [2, 1], 1, 0)
    h = _cmp_dict('H', False, [45.0, 50.0, 55.0], [1, 2, 3], 0, 2)
    cmp = _jsonable(MA.cmp_pairs([dict(f, spreads={c: np.array(v) for c, v in f['spreads'].items()})
                                  for f in (f1, f2, h)]))
    model = glance_model(with_f2_beating_a(glance_report()))
    model['mons'] += [{'token': 'h', 'id': 'h', 'name': 'H'}, {'token': 'z', 'id': 'z', 'name': 'Z'}]
    model['cmp'] = cmp
    return model, cmp


def _detail(node_run, model):
    """renderDetail with a metaIndex over the model's files (F1, F2)."""
    model = copy.deepcopy(model)
    for m in model['mons']:
        if 'entry' not in m:
            m['note'] = 'no export file'
    for f, sp in zip(model['files'], ('F1', 'F2')):
        f['id'], f['moveset'] = sp.lower(), 0
        f['core'] = dict(f['core'], header=dict(f['core']['header']))       # glance_model shares one header
        f['core']['header'].update(species=sp, shadow=False, focal={'form_change': False},
                                   moveset={'index': 0, 'label': 'MUD_SHOT / WEATHER_BALL_FIRE, ZZZ_UNKNOWN_MOVE'})
    return node_run({'op': 'detail', 'model': model, 'cfg': GLANCE_CTX})


def test_detail_section_threshold_tables_and_terms(node_run):
    """renderDetail on the hand-built report: one table per kind, rows in
    summarizeReport's order, the highlight on exactly the rank-1-loses rows,
    each row a button opening its pair (and scenario), the setting named."""
    import re
    model, _ = _cmp_page_model()
    model['report'] = glance_report()
    html = _detail(node_run, model)
    assert 'undefined' not in html and 'NaN' not in html
    order = ['<section id="detail"', '<h2 id="findings">', '<p class="small hl-key">', '<h4 id="findings-attack">',
             '<h4 id="findings-defhp">', '<details id="detail-meta">', '<h2 id="how-to-read">', 'Bake: engine e0']
    pos = [html.index(x) for x in order]
    assert pos == sorted(pos), list(zip(order, pos))
    assert '<h2 id="findings">IV thresholds (6 rows)</h2>' in html
    key = re.sub(r'<[^>]+>', '', re.search(r'<p class="small hl-key">(.*?)</p>', html).group(1))
    assert key == (' 2 highlighted rows: the SP rank 1 spread loses under both opponent-IV settings and another '
                   'spread wins ("!" on the board). Tap a row for its pair.')
    # the term help is a "?" button (keyboard and touch), not a hover-only title
    gq = lambda k, t: f'<button type="button" class="gq" data-action="gloss" data-gloss="{k}" aria-label="Explain: {t}">?</button>'
    assert (f'<th>Pokemon</th><th>Attack threshold {gq("threshold", "Threshold")} (vs PvPoke-default opponent)</th>'
            f'<th>Wins vs (shields)</th><th>Spreads that win {gq("winshare", "Spreads that win")}</th><th>SP rank 1</th>'
            '<th></th>') in html
    assert 'class="gl" title=' not in html
    brk, blk = html[html.index('<h4 id="findings-attack">'):html.index('<details id="detail-meta">')].split(
        '<h4 id="findings-defhp">')
    assert [_cells(r) for r in _tbody_rows(brk)] == [
        ['F1', 'pre-shadow Attack >= 100.00 (101.00 vs SP-rank-1-IV opponent)', 'A 1v0', '10.0-15.0%', '- loses', 'CAP'],
        ['F1', 'pre-shadow Attack >= 102.00 (103.00 vs SP-rank-1-IV opponent)', 'A 1v1', '50.0-70.0%', '- loses', ''],
        ['F1', 'pre-shadow Attack >= 100.00 (101.00 vs SP-rank-1-IV opponent)', 'A 0v0 1v0', '20.0-60.0%', '+ wins', 'CAP'],
        ['F1', 'pre-shadow Attack >= 104.00', 'A 0v1', '30.0-35.0%',
         '~ wins vs PvPoke-default opponent, loses vs SP-rank-1-IV opponent', 'CAP, one setting']]
    assert [_cells(r) for r in _tbody_rows(blk)] == [
        ['F1', 'Defense >= 80.00 (81.00 vs SP-rank-1-IV opponent)', 'A 2v2', '45.0%', '= ties', ''],
        ['F1', 'HP <= 150.00', 'B 2v0', '90.0-95.0%', '? not in the export', '']]
    # the highlight class on exactly the rank-1-loses rows
    assert re.findall(r'<tr( class="r1loss")?><td><button', brk) == [' class="r1loss"', ' class="r1loss"', '', '']
    # rows open their pair: F1 is index 0; A and B have no export file -> F1 alone, no scenario
    assert brk.count('<button type="button" class="rowlink" data-pair="0">F1</button>') == 4
    # move names from the embedded map, tidied ids where the map has none
    assert 'Mud Shot / Weather Ball (Fire), Zzz Unknown Move' in html and 'WEATHER_BALL_FIRE' not in html
    assert node_run({'op': 'calls', 'calls': [{'fn': 'movesetName', 'args': [
        'MUD_SHOT / WEATHER_BALL_FIRE, ZZZ_UNKNOWN_MOVE', {}]}]})[0]['value'] == 'Mud Shot / Weather Ball Fire, Zzz Unknown Move'
    # a finding against an opponent with a file opens both and the scenario
    rep = with_f2_beating_a(glance_report())
    rep['opponents'].append({'name': 'F1'})
    rep['focals'][1]['cells'][0]['opponent'] = 'F1'
    model['report'] = rep
    two = _detail(node_run, model)
    assert '<button type="button" class="rowlink" data-pair="1,0" data-cell="0v0">F2</button>' in two
    # before the report (no summary): no threshold tables, the meta table still there
    model['report'] = None
    pre = _detail(node_run, model)
    assert 'id="findings"' not in pre and '<details id="detail-meta" open>' in pre and 'id="how-to-read"' in pre


# ------------------------------------------------------------- damage steps

from tests.test_meta_analysis import DS_STATIC, _ds_files  # noqa: E402
from gopvpsim import moves as MV  # noqa: E402


def _ds_json(f):
    """A hand-built damage-steps file as plain JSON (lists for the spread columns)."""
    return dict(f, spreads={k: [float(x) if k != 'sp_rank' else int(x) for x in v] for k, v in f['spreads'].items()})


def _ds_nontrivial(out, no_step=True):
    """Guard against 'both empty': entries in both views, steps with three or
    more values (and, unless told otherwise, cells with no step)."""
    rs = [r for e in out['entries'] for r in e['by_setting'].values()]
    assert {e['view'] for e in out['entries']} == {'bulk', 'break'}
    assert sum(len(r['damage']) >= 3 for r in rs) >= 1
    assert not no_step or sum(len(r['damage']) == 1 for r in rs) >= 1
    return rs


def test_damage_steps_match_python_on_hand_built_tables(node_run):
    files = list(_ds_files())
    py = _jsonable(MA.damage_steps(files, DS_STATIC))
    got = node_run({'op': 'calls', 'calls': [{'fn': 'damageSteps', 'args': [[_ds_json(f) for f in files], DS_STATIC]}]})[0]
    assert got['ok'], got
    strict_equal(py, got['value'])
    rs = _ds_nontrivial(py)
    assert any(r['pvpoke_default'] is None for r in rs)


# real species and moves (a Mega Level 4 attacker with its mega-exclusive move,
# a shadow, super-effective and resisted moves); opponent stats are arbitrary
DS_MONS = [  # species, shadow, dive moveset, opponent moveset, {setting: (atk, def)}
    ('Clefable (Mega)', False, 'FAIRY_WIND / MOONBLAST_PLUS, PSYCHIC', ['CHARM', ['MOONBLAST_PLUS', 'METEOR_MASH']],
     {'pvpoke': (131.20718, 118.3301), 'rank1': (128.80551, 121.04402)}),
    ('Altaria', False, 'DRAGON_BREATH / SKY_ATTACK, MOONBLAST', ['DRAGON_BREATH', ['SKY_ATTACK', 'MOONBLAST']],
     {'pvpoke': (103.41226, 136.0715), 'rank1': (101.44083, 139.67252)}),
    ('Quagsire', True, 'MUD_SHOT / AQUA_TAIL, STONE_EDGE', ['MUD_SHOT', ['AQUA_TAIL', 'MUD_BOMB']],
     {'pvpoke': (127.9473, 96.87411), 'rank1': (124.31962, 99.80733)}),
]


def _ds_boundary_files():
    """Per Pokemon, defense and attack columns made of the exact floor
    boundaries (and +-1, +2 ulps) of every (opponent, setting, move) cell it
    is the varied side of: K * atk / D for defense, (D - 1) * def / K for
    attack (gopvpsim.breakpoints' solvers)."""
    from gopvpsim.pokemon import mega_level
    st = MA.damage_static_data([m[0] for m in DS_MONS],
                               {x for m in DS_MONS for x in [*MA.parse_moveset_label(m[2])[0:1],
                                                             *MA.parse_moveset_label(m[2])[1], m[3][0], *m[3][1]]})
    types = {m[0]: st['species'][m[0]]['types'] for m in DS_MONS}

    def K(att, mid, dfn):
        mv = st['moves'][mid]
        mm = MV.mega_multiplier({'moveId': mid, 'isMegaMove': mv['mega_move']}, mega_level(att))
        return MV.damage_constant(mv['power'], mv['type'], types[att], types[dfn], mm)

    def around(x):
        lo, hi = np.nextafter(x, -np.inf), np.nextafter(x, np.inf)
        return [float(lo), float(x), float(hi), float(np.nextafter(hi, np.inf))]
    opps = [{'name': sp + (' (Shadow)' if sh else ''), 'species': sp, 'shadow': sh, 'variant': None,
             'form_change': False, 'moveset': oms,
             'by_iv_setting': {s: {'atk': a, 'def': d} for s, (a, d) in stats.items()}}
            for sp, sh, _, oms, stats in DS_MONS]
    rng = np.random.default_rng(5)
    files = []
    for k, (sp, sh, label, _, _) in enumerate(DS_MONS):
        dfs, ats = [], []
        for asp, _, alabel, aoms, astats in DS_MONS:             # bulk: everyone's opponent moves into sp
            for a, _ in astats.values():
                for mid in [aoms[0], *aoms[1]]:
                    k_ = K(asp, mid, sp)
                    d0 = int(np.floor(k_ * a / 110.0)) + 1
                    for d in range(max(d0 - 1, 1), d0 + 2):
                        dfs += around(k_ * a / d)
        fast, ch = MA.parse_moveset_label(label)
        for dsp, _, _, _, dstats in DS_MONS:                   # break: sp's dive moves into everyone
            for _, d_ in dstats.values():
                for mid in [fast, *ch]:
                    k_ = K(sp, mid, dsp)
                    d0 = int(np.floor(k_ * 110.0 / d_)) + 1
                    for d in range(d0, d0 + 3):
                        ats += around((d - 1) * d_ / k_)
        n = max(len(dfs), len(ats))
        dfs = (dfs * 2)[:n]
        ats = (ats * 2)[:n]
        rank = (rng.permutation(n) + 1).tolist()
        files.append({'header': {'format': 'pgdx-core', 'version': ME.FORMAT_VERSION, 'league': 'great', 'cup': None,
                                 'stamps': {'engine_hash': 'e', 'gamemaster_hash': 'g'}, 'slug': sp,
                                 'species': sp, 'shadow': sh, 'focal': {'form_change': False},
                                 'moveset': {'label': label},
                                 'references': [{'name': 'sp_rank_1', 'row': rank.index(1)},
                                                {'name': 'pvpoke_default', 'row': None if k == 1 else 7}],
                                 'opponents': opps},
                      'spreads': {'atk': ats, 'def': dfs, 'raw_atk': ats, 'sp_rank': rank}})
    return files, st


def test_damage_steps_match_python_and_gopvpsim_on_floor_boundaries(node_run):
    files, st = _ds_boundary_files()
    py_out = MA.damage_steps([dict(f, spreads={c: np.array(v) for c, v in f['spreads'].items()}) for f in files], st)
    py = _jsonable(py_out)
    got = node_run({'op': 'calls', 'calls': [{'fn': 'damageSteps', 'args': [files, st]}]})[0]
    assert got['ok'], got
    strict_equal(py, got['value'])
    rs = _ds_nontrivial(py, no_step=False)          # every column is made of boundaries
    assert all(m['n'] > 200 and m['top_n'] == 200 for m in py['pokemon'])
    assert any(r['n_top'] != r['n_all'] for r in rs)
    # every spread's damage, read off the runs, is gopvpsim.moves.damage; and
    # the columns really sit on boundaries (K * atk / def an exact integer)
    from gopvpsim.pokemon import mega_level
    exact = 0
    for e in py['entries']:
        A, B = py['pokemon'][e['attacker']], py['pokemon'][e['defender']]
        mv = st['moves'][e['move']]
        mm = MV.mega_multiplier({'moveId': e['move'], 'isMegaMove': mv['mega_move']}, mega_level(A['species']))
        Kc = MV.damage_constant(mv['power'], mv['type'], A['types'], B['types'], mm)
        col = files[e['defender'] if e['view'] == 'bulk' else e['attacker']]['spreads'][e['stat_column']]
        for s, r in e['by_setting'].items():
            for v in col:
                a, d = (r['fixed_stat'], v) if e['view'] == 'bulk' else (v, r['fixed_stat'])
                want = MV.damage(mv['power'], a, d, mv['type'], A['types'], B['types'], mm)
                assert r['damage'][bisect.bisect_right(r['min_stat'], v) - 1] == want
                exact += (Kc * a / d) == int(Kc * a / d)
    assert exact >= 50
    assert any(e['move'] == 'MOONBLAST_PLUS' and e['attacker'] == 0 for e in py['entries'])


def test_damage_steps_match_python_on_decoded_cores(node_run, synth_cores):
    cores = [ME.read_core(p.read_bytes()) for p in synth_cores]
    st = MA.damage_static_for_headers([c['header'] for c in cores])
    py = _jsonable(MA.damage_steps(cores, st))
    js = node_run({'op': 'damage', 'cores': [str(p) for p in synth_cores], 'static': st})
    strict_equal(py, js['out'])
    assert len(py['entries']) == 2 * 3 and py['pokemon'][0]['n'] == 7     # Azumarill mirror, first file
    assert len(MA.damage_steps(cores[1:], st)['entries']) == 6           # the 300-row file


def _vegas_paths(man):
    import tomllib
    meta = tomllib.loads((REPO_ROOT / 'metas' / 'vegas-2027-day2.toml').read_text())
    fs = {(f['species'], f['shadow']): f for f in _real_cores(man, meta['league'])}
    keys = [(e['species'], e.get('shadow', False)) for e in meta['entries']]
    if not all(k in fs for k in keys):
        pytest.skip('the vegas-2027-day2 exports are not all present')
    return [EXPORT_DIR / fs[k]['file'] for k in keys]


@pytest.mark.local_artifacts
def test_damage_steps_match_python_on_the_vegas_meta(node_run):
    paths = _vegas_paths(_real_manifest())
    cores = [ME.read_core(p.read_bytes()) for p in paths]
    st = MA.damage_static_for_headers([c['header'] for c in cores])
    py = _jsonable(MA.damage_steps(cores, st))
    js = node_run({'op': 'damage', 'cores': [str(p) for p in paths], 'static': st})
    strict_equal(py, js['out'])
    _ds_nontrivial(py)
    assert len(py['pokemon']) == 14 and len(py['entries']) == 14 * 14 * 6
    assert js['ms'] < 2000          # measured ~15-20 ms in node; a per-spread loop would be ~100x


@pytest.mark.local_artifacts
@pytest.mark.slow                  # grows with the export: every m0 file x every m0 file
@pytest.mark.parametrize('league', ['great', 'ultra'])
def test_damage_steps_match_python_on_all_real_exports(node_run, league):
    fs = _real_cores(_real_manifest(), league)
    if len(fs) < 2:
        pytest.skip(f'fewer than two {league} exports')
    paths = [EXPORT_DIR / f['file'] for f in fs]
    cores = [ME.read_core(p.read_bytes()) for p in paths]
    st = MA.damage_static_for_headers([c['header'] for c in cores])
    py = _jsonable(MA.damage_steps(cores, st))
    js = node_run({'op': 'damage', 'cores': [str(p) for p in paths], 'static': st})
    strict_equal(py, js['out'])
    _ds_nontrivial(py)
    assert any(e['form_change_status'] == 'not_dealt_at_start' for e in py['entries']) or league != 'great'


def test_pipeline_stores_damage_steps_on_the_model(node_run, synth_export):
    man = json.loads((synth_export / 'manifest.json').read_text())
    core_files = [f['file'] for f in man['files'] if f['kind'] == 'core' and f['variant'] == 'default']
    cores = {f: ME.read_core((synth_export / f).read_bytes()) for f in core_files}
    st = MA.damage_static_for_headers([c['header'] for c in cores.values()])
    query = '?league=great&mons=azumarill,azumarill:m1,registeel'
    js = node_run({'op': 'pipeline', 'data': str(synth_export), 'ivs': [5, 10, 12], 'query': query,
                   'damage_data': st})
    py = _jsonable(MA.damage_steps([cores[f] for f in js['files']], st))
    strict_equal(py, js['damage'])
    assert js['damage_error'] is None and len(py['entries']) == 6
    assert py['pokemon'][0]['n'] > 200 and py['pokemon'][0]['top_n'] == 200
    # without the static table the model says so (null), and a table missing a move is an error, not a crash
    js = node_run({'op': 'pipeline', 'data': str(synth_export), 'ivs': [5, 10, 12], 'query': query})
    assert js['damage'] is None and js['damage_error'] is None and js['report'] is not None
    bad = copy.deepcopy(st)
    del bad['moves']['ICE_BEAM']
    js = node_run({'op': 'pipeline', 'data': str(synth_export), 'ivs': [5, 10, 12], 'query': query,
                   'damage_data': bad})
    assert js['damage'] is None and js['damage_error'] == 'no move data for "ICE_BEAM"' and js['report'] is not None


def test_built_page_embeds_the_damage_static_data(synth_export, tmp_path):
    import re
    page, _ = BP.build(tmp_path / 'site', data_dir=synth_export, link=True, metas_dir=REPO_ROOT / 'metas',
                       website_dir=tmp_path / 'nosite')
    html = page.read_text()
    cfg = json.loads(re.search(r'<script type="application/json" id="meta-config">(.*?)</script>', html, re.S).group(1))
    man = json.loads((synth_export / 'manifest.json').read_text())
    heads = [ME.read_core((synth_export / f['file']).read_bytes())['header'] for f in man['files']
             if f['kind'] == 'core' and f['variant'] == 'default' and f['cup'] is None]
    assert cfg['damageData'] == _jsonable(MA.damage_static_for_headers(heads))
    assert set(cfg['damageData']['species']) == {'Azumarill', 'Registeel'}
    assert {'BUBBLE', 'ICE_BEAM', 'PLAY_ROUGH', 'HYDRO_PUMP', 'LOCK_ON', 'FLASH_CANNON',
            'ZAP_CANNON'} == set(cfg['damageData']['moves'])
    page2, _ = BP.build(tmp_path / 'site2', metas_dir=REPO_ROOT / 'metas', website_dir=tmp_path / 'nosite')
    cfg2 = json.loads(re.search(r'id="meta-config">(.*?)</script>', page2.read_text(), re.S).group(1))
    assert cfg2['damageData'] is None


def test_form_change_status_matches_python(node_run):
    trig = [None, 'charged_move', 'activate_charged', 'activate_shield', 'battle_start', 'hp',
            'charged_move_damage', 'none']
    args = [[f, a, b, k] for f in (False, True) for a in trig for b in trig for k in ('fast', 'charged')]
    got = node_run({'op': 'calls', 'calls': [{'fn': 'formChangeStatus', 'args': x} for x in args]})
    want = [MA.form_change_status(*x) for x in args]
    assert [g['value'] for g in got] == want
    assert {'not_dealt_at_start', 'starting_form', None} == set(want)


# ------------------------------------------------- the split page (WP0)

# The redesign's frozen interface (userdata/analysis/meta_export/ux/
# INTERFACES.md): every name exists as a function, on the namespace it is
# listed under; the bodies may still be stubs.
MR_INTERFACE = ('metaIndex', 'pairFacts', 'headlineCounts', 'selectStorylines', 'quotableLines',
                'pairDamage', 'pairCells', 'topOnWinSide', 'copyLines', 'parseView', 'serializeView',
                'runMeta', 'loadFocalScores')
MRV_INTERFACE = ('renderMasthead', 'renderTiles', 'ladderRows', 'renderLadder', 'renderMatrix',
                 'renderSelectionBar', 'renderStorylines', 'renderPairCard', 'renderCmpChart',
                 'renderDamage', 'renderShieldGrid', 'renderMine', 'renderCopyCards', 'renderRulers',
                 'renderDetail', 'spriteHtml', 'resolveTypeahead', 'nameKeys', 'parseIvList',
                 'compareCopies', 'settingPhrase', 'settingAdj')

SPLIT_PROBE = r"""
const D = process.argv[1];
const MR = require(D + '/meta_report_engine.js');
const MRV = require(D + '/meta_report_common.js');
const views = ['landing', 'pair', 'mine'].map(v => require(D + '/meta_report_' + v + '.js'));
const APP = require(D + '/meta_report_app.js');
const fn = (o, k) => typeof o[k] === 'function';
const job = JSON.parse(process.argv[2]);
MRV.sprites = { Corsola: 'sprites/corsola.png' };
const out = {
  same_mrv: views.map(v => v === MRV), app_keys: Object.keys(APP).sort(),
  mr_missing: job.mr.filter(k => !fn(MR, k)), mrv_missing: job.mrv.filter(k => !fn(MRV, k)),
  phrases: [MRV.settingPhrase('pvpoke', 'Altaria'), MRV.settingPhrase('rank1', 'Altaria'),
    MRV.settingAdj('pvpoke'), MRV.settingAdj('rank1')],
  bad_setting: (() => { try { MRV.settingAdj('pvp'); return null; } catch (e) { return e.message; } })(),
  sprites: [MRV.spriteHtml({ species: 'Corsola', shadow: false }, 56),
    MRV.spriteHtml({ species: 'Quagsire', shadow: true }, 24),
    MRV.spriteHtml({ species: 'A"<b', shadow: false }, 24)],
  form_notes: MRV.FORM_NOTES,
};
process.stdout.write(JSON.stringify(out));
"""


def split_probe(scripts_dir):
    """Load the split page files from ``scripts_dir`` in node; see SPLIT_PROBE."""
    res = subprocess.run(['node', '-e', SPLIT_PROBE, str(scripts_dir),
                          json.dumps({'mr': MR_INTERFACE, 'mrv': MRV_INTERFACE})],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr[-3000:]
    return json.loads(res.stdout)


def check_split_probe(got):
    assert got['same_mrv'] == [True, True, True]          # the views extend one MRV object
    assert got['mr_missing'] == [] and got['mrv_missing'] == []
    assert 'startPage' in got['app_keys']
    assert got['phrases'] == ['vs PvPoke-default Altaria', 'vs SP-rank-1-IV Altaria',
                              'PvPoke-default', 'SP-rank-1-IV']
    assert got['bad_setting'] == 'unknown opponent-IV setting "pvp"'
    staged, shadow, odd = got['sprites']
    assert ('<img src="sprites/corsola.png" alt="" width="56" height="56"' in staged
            and 'spr-fb' not in staged and 'shb' not in staged)
    # no staged file: the first three letters on the disc; a shadow gets the badge and the sr text
    assert '<img' not in shadow and '>Qua</span>' in shadow
    assert '<b class="shb" aria-hidden="true">S</b><span class="sr-only"> (Shadow)</span>' in shadow
    assert '>A&quot;&lt;</span>' in odd
    assert got['form_notes'] == {'Cramorant': 'Gulp Missile damage is not in the damage steps.'}


def test_split_files_load_and_carry_the_frozen_interface():
    check_split_probe(split_probe(ENGINE.parent))


def test_builder_inlines_the_split_files_in_order_and_refuses_bad_sources(tmp_path):
    scripts, styles = BP.read_sources(BP.SCRIPT_FILES), BP.read_sources(BP.CSS_FILES)
    assert [n for n, _ in scripts] == list(BP.SCRIPT_FILES) and len(scripts) == 6 and len(styles) == 5
    assert BP.CSS_FILES[-1] == 'meta_report_wide.css'      # last: it overrides rules of equal specificity
    page = BP.render_page([], None, scripts, styles, {})
    pos = [page.index(text) for _, text in scripts]
    assert pos == sorted(pos) and page.index('<script>\n') < pos[0]
    css = [page.index(text) for _, text in styles]
    assert css == sorted(css) and page.index('<style>') < css[0] < css[-1] < page.index('</style>')
    with pytest.raises(ValueError, match='in that order'):
        BP.render_page([], None, scripts[::-1], styles, {})
    with pytest.raises(ValueError, match='in that order'):
        BP.render_page([], None, scripts[:-1], styles, {})
    bad = [(n, t + '\n// </script>' if n.endswith('_pair.js') else t) for n, t in scripts]
    with pytest.raises(ValueError, match='meta_report_pair.js contains "</script"'):
        BP.render_page([], None, bad, styles, {})
    bad = [(n, t.rstrip().rstrip(';') if n.endswith('_mine.js') else t) for n, t in scripts]
    with pytest.raises(ValueError, match='meta_report_mine.js must end with ";"'):
        BP.render_page([], None, bad, styles, {})
    bad = [(n, t + '</STYLE>' if n.endswith('_pair.css') else t) for n, t in styles]
    with pytest.raises(ValueError, match='meta_report_pair.css contains "</style"'):
        BP.render_page([], None, scripts, bad, {})


# ------------------------------------- redesign analysis (WP1, SPEC.md section 3)
#
# meta_report_engine.js pairFacts, headlineCounts, selectStorylines,
# quotableLines, topOnWinSide and copyLines against their Python references
# in meta_analysis.py (strict_equal), on synthetic CORE files and on the real
# Vegas meta; the presentation regroupings (metaIndex, pairDamage, pairCells)
# against the data they regroup; the URL view keys; runMeta's hook order and
# the on-demand SCORES path.

WP1_MONS = [  # species, shadow, dive moveset label, opponent moveset
    ('Azumarill', False, 'BUBBLE / ICE_BEAM, PLAY_ROUGH', ('BUBBLE', ['ICE_BEAM', 'HYDRO_PUMP'])),
    ('Registeel', False, 'LOCK_ON / FLASH_CANNON, ZAP_CANNON', ('LOCK_ON', ['FLASH_CANNON', 'FOCUS_BLAST'])),
    ('Medicham', False, 'COUNTER / ICE_PUNCH, PSYCHIC', ('COUNTER', ['ICE_PUNCH', 'PSYCHIC'])),
    ('Medicham', True, 'COUNTER / ICE_PUNCH, PSYCHIC', ('COUNTER', ['ICE_PUNCH', 'PSYCHIC'])),
]
WP1_NAMES = [sp + (' (Shadow)' if sh else '') for sp, sh, _, _ in WP1_MONS]
WP1_OPPONENTS = WP1_NAMES + ['Lickitung']           # an opponent without an export file
SCEN9_PAIRS = [(f, o) for f in range(3) for o in range(3)]


def _wp1_meta(species, shadow, ivs):
    ix = {(e['atk_iv'], e['def_iv'], e['sta_iv']): e for e in P.iv_rank(species, league='great', shadow=shadow)}
    return [[a, d, s, ix[(a, d, s)]['level'], ix[(a, d, s)]['cp'], ix[(a, d, s)]['atk'],
             ix[(a, d, s)]['def_'], ix[(a, d, s)]['hp']] for a, d, s in ivs]


def _wp1_scores(core, k):
    """Per (opponent, scenario) one rule, cycling with the focal index k: win
    iff pre-shadow attack beats the opponent's (a CAP threshold); attack above
    a quantile (baiting and not baiting differ); defense above / below a
    quantile; everything won; random. Exactly 500 once (a tie)."""
    rng = np.random.default_rng(20 + k)
    h, sp = core['header'], core['spreads']
    raw, df = sp['raw_atk'], sp['def']
    n = len(raw)
    noise = rng.integers(0, 2, size=(len(h['opponents']), 9, n))
    out = {}
    for m in h['modes']:
        st, baits = m['opp_iv_setting'], m['focal_baits']
        S = np.empty((n, 9, len(h['opponents'])), int)
        for oi, o in enumerate(h['opponents']):
            for si in range(9):
                code = (3 * k + oi + 2 * si) % 6
                if code == 0:
                    w = raw > o['by_iv_setting'][st]['raw_atk']
                elif code == 1:
                    w = raw >= np.quantile(raw, (0.55 if st == 'pvpoke' else 0.6) + (0 if baits else 0.1))
                elif code == 2:
                    w = df >= np.quantile(df, 0.5 if st == 'pvpoke' else 0.45)
                elif code == 3:
                    w = df <= np.quantile(df, 0.4)
                elif code == 4:
                    w = np.ones(n, bool)
                else:
                    w = noise[oi, si].astype(bool)
                S[:, si, oi] = np.where(w, 600, 400)
        if m['name'] == 'pvpoke':
            S[0, 0, 0] = 500
        out[m['name']] = S.reshape(-1).tolist()
    return out


@pytest.fixture(scope='module')
def wp1_synth(tmp_path_factory):
    """Four synthetic CORE files (a shadow / regular pair among them), all nine
    shield scenarios, 302 spreads each incl. both reference spreads; the
    Registeel file has no 'Medicham (Shadow)' opponent (not simulated);
    'Lickitung' is an opponent without a file. -> (paths, cores, static)."""
    d = tmp_path_factory.mktemp('wp1')
    base = make_state()
    paths = []
    for k, (sp, sh, label, _) in enumerate(WP1_MONS):
        refs = []                                   # both forms' reference spreads: the pair shares a table
        for shf in (False, True):
            r1 = next(e for e in P.iv_rank(sp, league='great', shadow=shf) if e['rank'] == 1)
            _, da, dd, ds = P.pvpoke_default_ivs(sp, 'great', shadow=shf)
            refs += [(r1['atk_iv'], r1['def_iv'], r1['sta_iv']), (da, dd, ds)]
        seed = 30 + [m[0] for m in WP1_MONS].index(sp)
        ivs = list(dict.fromkeys([iv for iv in _random_ivs(300, seed) if iv not in refs] + refs))
        opps = [o for o in WP1_OPPONENTS if not (sp == 'Registeel' and o == 'Medicham (Shadow)')]
        oms = {nm: ms for nm, (_, _, _, ms) in zip(WP1_NAMES, WP1_MONS)}
        oms['Lickitung'] = ('LICK', ['BODY_SLAM', 'POWER_WHIP'])
        st = dict(base, species=sp, shadow=sh, opponent_names=opps, opp_movesets=[oms[o] for o in opps],
                  shield_scenarios=SCEN9_PAIRS,
                  moveset_data=[{'label': label, 'meta': _wp1_meta(sp, sh, ivs), 'scores': _scores_placeholder(ivs, opps)}])
        core = ME.read_core(ME.build_core(st, 0))
        st['moveset_data'][0]['scores'] = _wp1_scores(core, k)
        p = d / f'c{k}.pgdx'
        p.write_bytes(ME.build_core(st, 0))
        paths.append(p)
    cores = [ME.read_core(p.read_bytes()) for p in paths]
    return paths, cores, MA.damage_static_for_headers([c['header'] for c in cores])


def _scores_placeholder(ivs, opps):
    flat = [500] * (len(ivs) * 9 * len(opps))
    return {m: flat for m in ('pvpoke', 'pvpoke:nobait', 'rank1', 'rank1:nobait')}


def _wp1_python(cores, opponents, static, undealt=()):
    rep = MA.compile_meta_report(cores, opponents)
    model = {'report': rep, 'cmp': MA.cmp_pairs(cores), 'damage': MA.damage_steps(cores, static), 'files': cores}
    for k in undealt:          # entries marked as not dealt at the start of a battle (a form change)
        model['damage']['entries'][k]['form_change_status'] = 'not_dealt_at_start'
    return model, MA.pair_facts(rep, model['cmp'], model['damage'])


def _wp1_parity(node_run, paths, cores, opponents, static, copies, pair_damage, undealt=(), pair_cells=()):
    """Run the JS analysis and the Python references on the same files;
    strict_equal every output. Returns (python model, facts, js output)."""
    model, facts = _wp1_python(cores, opponents, static, undealt)
    n = facts['n']
    quotes = [[a, b, s] for a in range(n) for b in range(n) for s in MA.SETTINGS]
    js = node_run({'op': 'wp1', 'cores': [str(p) for p in paths], 'opponents': opponents, 'static': static,
                   'quotes': quotes, 'copies': copies, 'pair_damage': pair_damage, 'undealt': list(undealt),
                   'pair_cells': list(pair_cells)})
    strict_equal(_jsonable(facts), js['facts'])
    strict_equal(_jsonable(MA.headline_counts(facts, model['report'])), js['headline'])
    strict_equal(_jsonable(MA.headline_counts(facts, None)), js['headline_pre'])
    for s in MA.SETTINGS:
        strict_equal(_jsonable(MA.select_storylines(model, facts, s)), js['stories'][s])
    strict_equal(_jsonable([MA.quotable_lines(model, facts, a, b, s) for a, b, s in quotes]), js['quotes'])
    strict_equal([[[[MA.top_on_win_side(cores[fi], r, k) for k in (0, 1)] for r in c['robust']] for c in f['cells']]
                  for fi, f in enumerate(model['report']['focals'])], js['top'])
    strict_equal(_jsonable([MA.copy_lines(model, i, ivs, s) for i, ivs, s in copies]), js['copies'])
    # before the report: CORE-only facts, decided / r1loss unknown, simulated already known
    for a, row in enumerate(js['facts_pre']['cells']):
        for b, c in enumerate(row):
            full = js['facts']['cells'][a][b]
            assert c['decided'] is None and c['r1loss'] is None
            assert {k: c[k] for k in ('cmp', 'fast', 'simulated')} == {k: full[k] for k in ('cmp', 'fast', 'simulated')}
    return model, facts, js


def _check_pair_damage(model, js, pair_damage):
    """pairDamage is a regrouping: every number is the entry's own."""
    dmg = model['damage']
    seen = 0
    for (a, b, s), got in zip(pair_damage, js['pair_damage']):
        other = 'rank1' if s == 'pvpoke' else 'pvpoke'
        for col, (x, y) in (('ab', (a, b)), ('ba', (b, a))):
            want = [ei for ei, e in enumerate(dmg['entries']) if e['attacker'] == x and e['defender'] == y]
            assert sorted(v['entry'] for c in got[col] for v in c['views']) == want
            kinds = [c['kind'] for c in got[col]]
            assert kinds == sorted(kinds, key=lambda k: k != 'fast')            # fast moves first
            for c in got[col]:
                for v in c['views']:
                    e = dmg['entries'][v['entry']]
                    r, ro = e['by_setting'][s], e['by_setting'][other]
                    assert (e['move'], e['kind'], e['view'], v['setting'], v['other']) == (c['move'], c['kind'], v['view'], s, other)
                    assert v['segments'] == [{'d': d, 'n_top': t} for d, t in zip(r['damage'], r['n_top'])]
                    assert (v['sp_rank_1'], v['pvpoke_default']) == (r['sp_rank_1'], r['pvpoke_default'])
                    assert v['split'] == (sum(t > 0 for t in r['n_top']) >= 2)
                    assert [st['k'] for st in v['steps']] == list(range(1, len(r['damage'])))
                    for st in v['steps']:
                        k = st['k']
                        assert (st['d_from'], st['d_to'], st['min'], st['reach']) == \
                            (r['damage'][k - 1], r['damage'][k], r['min_stat'][k], sum(r['n_top'][k:]))
                        j = next((j for j in range(1, len(ro['damage']))
                                  if (ro['damage'][j - 1], ro['damage'][j]) == (r['damage'][k - 1], r['damage'][k])), None)
                        assert st['other'] == (None if j is None else {'min': ro['min_stat'][j], 'reach': sum(ro['n_top'][j:])})
                        seen += st['other'] is not None
    return seen


def test_wp1_analysis_matches_python_on_synthetic_cores(node_run, wp1_synth):
    paths, cores, static = wp1_synth
    copies = [[i, ivs, s] for i in range(4) for ivs in ([15, 15, 15], [0, 14, 15], [5, 10, 12], [9, 9, 9])
              for s in MA.SETTINGS]
    copies = [c for c in copies if c[1] in [list(x) for x in zip(cores[c[0]]['spreads']['atk_iv'].tolist(),
                                                                   cores[c[0]]['spreads']['def_iv'].tolist(),
                                                                   cores[c[0]]['spreads']['hp_iv'].tolist())]][:12]
    copies += [[i, [int(v) for v in r['ivs']], s] for i in range(4) for r in cores[i]['header']['references']
               for s in MA.SETTINGS]
    pd = [[0, 1, 'pvpoke'], [1, 0, 'rank1'], [2, 3, 'pvpoke'], [3, 3, 'rank1']]
    model, facts, js = _wp1_parity(node_run, paths, cores, WP1_OPPONENTS, static, copies, pd)
    C = facts['cells']
    # non-trivial: every fact kind occurs, both ways, and the headline is not degenerate
    assert any(c['cmp'] for r in C for c in r) and not all(c['cmp'] for r in C for c in r)
    assert sum(c['fast']['pvpoke'] > 0 for r in C for c in r) >= 2
    assert any(c['decided'] for r in C for c in r) and any(c['r1loss'] for r in C for c in r)
    assert C[1][3]['simulated'] is False and sum(not c['simulated'] for r in C for c in r) == 1
    h = js['headline']
    assert 0 < h['pairs_any'] <= h['pairs'] == 10 and h['nonmirror'] == 6 and h['r1_loses'] >= 1
    kinds = {x['kind'] for s in MA.SETTINGS for x in js['stories'][s]}
    assert {'S3', 'S4', 'S5'} <= kinds and 'S2' not in kinds   # the shadow/regular card was cut
    qk = {q['kind'] for qs in js['quotes'] for q in qs}
    assert {'cmp_mirror', 'rule'} <= qk and qk & {'cmp', 'cmp_settled'}
    assert any(t != [0, 0] for f in js['top'] for c in f for t in c)
    # copy lines: every kind, both sides of some line, a tie on a CAP line is possible but not forced
    ok = [c for c in js['copies'] if c['row'] >= 0]
    assert len(ok) >= 8
    lines = [x for c in ok for x in c['lines']]
    assert {'cmp', 'break', 'bulk', 'threshold'} <= {x['kind'] for x in lines}
    assert any(x['clears'] is True for x in lines) and any(x['clears'] is False for x in lines)
    assert any(x['opponent'] is None for x in lines if x['kind'] == 'threshold')     # Lickitung: no file
    assert {x['won'] for x in lines if x['kind'] == 'threshold'} >= {'win', 'loss'}
    assert any(x['baits'] is None for x in lines) and any(x['baits'] is False for x in lines)
    assert _check_pair_damage(model, js, pd) >= 1
    # metaIndex: one record per display name, in file order, keyed by mon id
    ix = js['index']
    assert [m['name'] for m in ix['mons']] == WP1_NAMES and ix['by_name'] == WP1_NAMES
    assert [m['key'] for m in ix['mons']] == ['azumarill', 'registeel', 'medicham', 'medicham_shadow']
    assert [m['short'] for m in ix['mons']] == ['Azumarill', 'Registeel', 'Medicham', 'Medicham (S)']
    assert [m['fi'] for m in ix['mons']] == [0, 1, 2, 3] and ix['mons'][0]['types'] == ['water', 'fairy']


def _undealt_uses(js, dmg, undealt):
    """Damage entries the analysis output points at: storylines S5 / S6 and
    quotable step lines by entry index; copy lines by (move, opponent, view)."""
    used = {x['nums']['entry'] for s in MA.SETTINGS for x in js['stories'][s] if x['kind'] in ('S5', 'S6')}
    used |= {q['nums']['entry'] for qs in js['quotes'] for q in qs if q['kind'] == 'step'}
    return used & set(undealt)


def test_wp1_skips_damage_not_dealt_at_start(node_run, wp1_synth):
    """A damage entry whose stored stats do not give the damage dealt at the
    start of a battle (form_change_status 'not_dealt_at_start': Minior (Core)
    starts as Meteor, Aegislash (Shield) throws in Blade form, Mimikyu's first
    charged hit is absorbed) is never counted or told as a plain value: not in
    pairFacts' fast counts (tiles, dots), not in S5 / S6 or the quotable step
    line, not in copyLines. Here every entry with Azumarill (index 0) on
    either side is marked. Before the fix row / column 0 had fast counts and
    Azumarill's copy had break / bulk lines (asserted on the unmarked run)."""
    paths, cores, static = wp1_synth
    dmg = MA.damage_steps(cores, static)
    undealt = [k for k, e in enumerate(dmg['entries']) if 0 in (e['attacker'], e['defender'])]
    ivs = [int(v) for v in cores[0]['header']['references'][0]['ivs']]
    copies = [[0, ivs, s] for s in MA.SETTINGS] + [[1, [int(v) for v in cores[1]['header']['references'][0]['ivs']], 'pvpoke']]
    _, facts0, js0 = _wp1_parity(node_run, paths, cores, WP1_OPPONENTS, static, copies, [])
    model, facts, js = _wp1_parity(node_run, paths, cores, WP1_OPPONENTS, static, copies, [], undealt)
    C0, C = facts0['cells'], facts['cells']
    n = facts['n']
    fast0 = sum(C0[a][b]['fast'][s] for a in range(n) for b in range(n) if 0 in (a, b) for s in MA.SETTINGS)
    assert fast0 >= 1                                              # the unmarked run counts them ...
    assert all(C[a][b]['fast'][s] == 0 for a in range(n) for b in range(n) if 0 in (a, b) for s in MA.SETTINGS)
    assert all(C[a][b]['fast'] == C0[a][b]['fast'] for a in range(1, n) for b in range(1, n))     # ... the rest unchanged
    assert js['headline']['fast_entries']['pvpoke'] < js0['headline']['fast_entries']['pvpoke']
    assert _undealt_uses(js0, dmg, undealt) and not _undealt_uses(js, dmg, undealt)
    steps = lambda c: [x for x in c['lines'] if x['kind'] in ('break', 'bulk')]
    assert steps(js0['copies'][0]) and not any(steps(c) for c in js['copies'][:2])
    assert [x for x in steps(js['copies'][2]) if x['opponent'] == 0] == []                 # Registeel vs Azumarill
    assert steps(js['copies'][2]) == [x for x in steps(js0['copies'][2]) if x['opponent'] != 0]
    assert js['copies'][0]['totals']['fast']['lines'] == 0 < js0['copies'][0]['totals']['fast']['lines']


def test_wp1_copy_lines_rules_on_a_hand_checked_copy(node_run, wp1_synth):
    """The copy-line rules against a direct count, independent of both
    implementations: CAP is strict (> clears, == ties), damage steps are >=,
    top / all counts are the spreads on the clearing side."""
    paths, cores, static = wp1_synth
    model, facts = _wp1_python(cores, WP1_OPPONENTS, static)
    core = cores[2]                                                     # Medicham
    sp = core['spreads']
    row = 7
    ivs = [int(sp['atk_iv'][row]), int(sp['def_iv'][row]), int(sp['hp_iv'][row])]
    js = node_run({'op': 'wp1', 'cores': [str(p) for p in paths], 'opponents': WP1_OPPONENTS, 'static': static,
                   'quotes': [], 'copies': [[2, ivs, 'rank1']], 'pair_damage': []})['copies'][0]
    strict_equal(_jsonable(MA.copy_lines(model, 2, ivs, 'rank1')), js)
    assert js['row'] == row
    top = np.zeros(len(sp['sp_rank']), bool)
    top[np.lexsort((np.arange(len(top)), sp['sp_rank']))[:200]] = True
    raw = sp['raw_atk']
    opp = {o['name']: o for o in core['header']['opponents']}
    cm = [x for x in js['lines'] if x['kind'] == 'cmp']
    assert [x['opponent_name'] for x in cm] == WP1_NAMES               # mirror included, list order
    for x in cm:
        v = opp[x['opponent_name']]['by_iv_setting']['rank1']['raw_atk']
        assert x['value'] == v and x['top_clear'] == int((raw[top] > v).sum()) and x['all_clear'] == int((raw > v).sum())
        assert x['clears'] == (True if raw[row] > v else 'tie' if raw[row] == v else False)
    steps = [x for x in js['lines'] if x['kind'] in ('break', 'bulk')]
    assert steps
    for x in steps:
        col = sp['atk' if x['kind'] == 'break' else 'def']
        assert x['clears'] == bool(col[row] >= x['value']) and x['all_clear'] == int((col >= x['value']).sum())
        assert x['to'] > x['from'] if x['kind'] == 'break' else x['to'] < x['from']     # more dealt / less taken
    c = js['counts']
    assert c['cmp']['first'] == sum(x['clears'] is True for x in cm) and c['cmp']['of'] == len(cm)
    assert c['fast']['of'] == sum(x['move_kind'] == 'fast' and x['in_top'] for x in js['lines'])
    # a triple that is not in the export
    absent = next([a, d, h] for a in range(16) for d in range(16) for h in range(16)
                  if not ((sp['atk_iv'] == a) & (sp['def_iv'] == d) & (sp['hp_iv'] == h)).any())
    js2 = node_run({'op': 'wp1', 'cores': [str(p) for p in paths], 'opponents': WP1_OPPONENTS, 'static': static,
                    'quotes': [], 'copies': [[2, absent, 'pvpoke']], 'pair_damage': []})['copies'][0]
    assert js2 == {'row': -1, 'ivs': absent} == MA.copy_lines(model, 2, absent, 'pvpoke')


@pytest.mark.local_artifacts
def test_wp1_analysis_matches_python_on_the_vegas_meta(node_run):
    """Parity on the real Vegas meta, and the spec's acceptance values
    (SPEC.md section 5.2, WP1): the four headline tiles, the closest CAP
    race, Cramorant's owner-checked bulkpoints, the copy-card numbers."""
    import tomllib
    paths = _vegas_paths(_real_manifest())
    meta = tomllib.loads((REPO_ROOT / 'metas' / 'vegas-2027-day2.toml').read_text())
    names = [e['species'] + (' (Shadow)' if e.get('shadow') else '') for e in meta['entries']]
    cores = [ME.read_core(p.read_bytes()) for p in paths]
    static = MA.damage_static_for_headers([c['header'] for c in cores])
    cr = names.index('Cramorant')
    copies = [[cr, ivs, s] for ivs in ([2, 14, 7], [0, 15, 14], [0, 14, 11], [5, 15, 13]) for s in MA.SETTINGS]
    copies += [[names.index('Quagsire (Shadow)'), [0, 15, 15], 'pvpoke'], [names.index('Altaria'), [0, 14, 15], 'rank1']]
    pd = [[cr, names.index('Altaria'), 'pvpoke'], [names.index('Quagsire'), names.index('Clefable'), 'rank1']]
    pcs = [[a, b, 'pvpoke'] for a in range(len(names)) for b in range(len(names))]
    model, facts, js = _wp1_parity(node_run, paths, cores, names, static, copies, pd, pair_cells=pcs)
    # headline tiles: 79 / 105 pairings, 16 / 91 CAP races, 88 (76 at SP rank 1) fast-move steps, 20 / 46
    # (the 2026-12-10 bake: the GL pool went 69 -> 67 with the PvPoke sync and three Vegas dives'
    # screening winners changed with it -- Clodsire, Guzzlord, Shadow Quagsire; before: 78, 89, 22 / 49)
    assert js['headline'] == {'pairs': 105, 'nonmirror': 91, 'pairs_any': 79, 'cmp_nonmirror': 16,
                              'fast_entries': {'pvpoke': 88, 'rank1': 76}, 'decided': 46, 'r1_loses': 20,
                              'simulated': 1764}
    # every storyline kind; S1 is Cramorant first vs Melmetal in 61.5% of top-200 pairings
    for s in MA.SETTINGS:
        assert [x['kind'] for x in js['stories'][s]] == ['S1', 'S3', 'S4', 'S5', 'S6']
    s1 = js['stories']['pvpoke'][0]
    assert (names[s1['a']], names[s1['b']]) == ('Cramorant', 'Melmetal')
    assert MA.display_pct(s1['nums']['p_first'], s1['nums']['n_pairs']) == '61.5'
    s4 = js['stories']['pvpoke'][2]
    assert (names[s4['a']], names[s4['b']], s4['cell'], s4['nums']['k']) == ('Quagsire', 'Clefable', '0v0', 2)
    # Cramorant's owner-checked bulkpoints, pvpoke / rank1: Defense and top-200 reach
    want = {('Altaria', 'DRAGON_BREATH'): (('121.03', 96), ('118.70', 169)),
            ('Quagsire (Shadow)', 'MUD_SHOT'): (('122.17', 50), ('120.08', 135)),
            ('Clefable', 'FAIRY_WIND'): (('121.48', 74), ('119.89', 140))}
    for k, s in enumerate(MA.SETTINGS):
        got = {(x['opponent_name'], x['move']): (MA.display_fixed(x['value']), x['top_clear'])
               for x in js['copies'][k]['lines'] if x['kind'] == 'bulk' and x['move_kind'] == 'fast'
               and (x['opponent_name'], x['move']) in want}
        assert got == {key: v[k] for key, v in want.items()}
    # copy cards vs PvPoke-default opponents: CAP firsts and fast-move steps reached
    cards = {tuple(c['ivs']): c['counts'] for c in js['copies'][0:8:2]}
    assert {k: (v['cmp']['first'], v['cmp']['of'], v['fast']['reached'], v['fast']['of'])
            for k, v in cards.items()} == {(2, 14, 7): (13, 14, 10, 10), (0, 15, 14): (10, 14, 5, 10),
                                           (0, 14, 11): (11, 14, 6, 10), (5, 15, 13): (12, 14, 8, 10)}
    assert js['copies'][4]['sp_rank'] == 1
    assert _check_pair_damage(model, js, pd) >= 1
    assert [m['short'] for m in js['index']['mons']][8] == 'G. Corsola'
    # "depends on seat" only where both files hold the same matchup: each side's dive moveset equals
    # its moveset as the other file's opponent (5 of the 14 differ since the 2026-12-19 two-tier bake, 6 on 2026-12-10, 7 before; the old code said 'seat' in 182
    # cells, every one of them a moveset difference)
    def same(i, j):
        o = next(x for x in cores[j]['header']['opponents'] if x['name'] == names[i] and x['variant'] is None)
        f, ch = MA.parse_moveset_label(cores[i]['header']['moveset']['label'])
        return (f, sorted(ch)) == (o['moveset'][0], sorted(o['moveset'][1]))      # charged moves in any order
    differ = {i for i in range(len(names)) if not same(i, i)}
    assert len(differ) == 5 and names.index('Cramorant') in differ
    checked = 0
    for (a, b, _), cells in zip(pcs, js['pair_cells']):
        comparable = same(a, b) and same(b, a)
        assert all(c['seat_checked'] == comparable for c in cells), (names[a], names[b])
        checked += comparable
        assert comparable or not any(c['baseline'] == 'seat' for c in cells)
    assert checked == 9 * 9                                  # the comparable pairs are still compared
    ca = js['pair_cells'][cr * len(names) + names.index('Altaria')]
    assert [c['baseline'] for c in ca].count('seat') == 0 and not ca[0]['seat_checked']


ULTRA_FORMS = ['Cresselia', 'Registeel', 'Mimikyu', 'Minior (Core)', 'Cramorant', 'Clefable']


@pytest.mark.local_artifacts
def test_wp1_ultra_meta_with_form_changes_skips_damage_not_dealt_at_start(node_run):
    """Parity on a real Ultra meta with three form-change kinds: Minior (Core)
    starts as Meteor (every entry with it on either side is not dealt at the
    start), Mimikyu absorbs the first charged hit (charged moves into it),
    Cramorant keeps its starting form. No such entry is counted in the pair
    facts or told by a storyline, a quotable line or a copy line."""
    man = _real_manifest()
    fs = {(f['species'], f['shadow']): f for f in _real_cores(man, 'ultra')}
    keys = [(n, False) for n in ULTRA_FORMS]
    if not all(k in fs for k in keys):
        pytest.skip('the Ultra exports of this meta are not all present')
    paths = [EXPORT_DIR / fs[k]['file'] for k in keys]
    cores = [ME.read_core(p.read_bytes()) for p in paths]
    static = MA.damage_static_for_headers([c['header'] for c in cores])
    mi, mk = ULTRA_FORMS.index('Minior (Core)'), ULTRA_FORMS.index('Mimikyu')
    copies = [[i, [int(v) for v in cores[i]['header']['references'][0]['ivs']], s]
              for i in (mi, mk, ULTRA_FORMS.index('Cramorant')) for s in MA.SETTINGS]
    model, facts, js = _wp1_parity(node_run, paths, cores, ULTRA_FORMS, static, copies,
                                   [[ULTRA_FORMS.index('Cramorant'), mi, 'pvpoke']])
    ents = model['damage']['entries']
    undealt = {k for k, e in enumerate(ents) if e['form_change_status'] == 'not_dealt_at_start'}
    # non-trivial: some not-dealt fast entries split a top 200 (the old code counted them)
    split = [k for k in undealt if ents[k]['kind'] == 'fast'
             and any(sum(t > 0 for t in r['n_top']) >= 2 for r in ents[k]['by_setting'].values())]
    assert len(split) >= 5
    assert all(mi in (ents[k]['attacker'], ents[k]['defender']) or
               (ents[k]['defender'] == mk and ents[k]['kind'] == 'charged') for k in undealt)
    C = facts['cells']
    assert all(C[a][b]['fast'][s] == 0 for a in range(6) for b in range(6) if mi in (a, b) for s in MA.SETTINGS)
    assert sum(C[a][b]['fast']['pvpoke'] for a in range(6) for b in range(6) if a != b) == \
        js['headline']['fast_entries']['pvpoke'] >= 5
    assert not _undealt_uses(js, model['damage'], undealt)
    steps = lambda c: [x for x in c['lines'] if x['kind'] in ('break', 'bulk')]
    mn, mm, cr = js['copies'][0:2], js['copies'][2:4], js['copies'][4:6]
    assert all(c['row'] >= 0 for c in js['copies'])
    assert not any(steps(c) for c in mn)                                      # Minior: nothing dealt at the start
    assert all(x['opponent'] != mi for c in cr for x in steps(c)) and any(steps(c) for c in cr)
    assert not any(x['kind'] == 'bulk' and x['move_kind'] == 'charged' for c in mm for x in steps(c))
    assert any(x['kind'] == 'bulk' and x['move_kind'] == 'fast' for c in mm for x in steps(c))


def _pair_cells_model(f2_label='A / B'):
    """glance_report with F1's opponent A renamed F2 and F2's opponent A
    renamed F1, so F1 / F2 is a pair. F1's PvPoke-default spread loses
    everywhere (450); F2's wins everywhere (600) except its 1v0 (= F1's 0v1)."""
    rep = glance_report()
    for c in rep['focals'][0]['cells']:
        if c['opponent'] == 'A':
            c['opponent'] = 'F2'
    for c in rep['focals'][1]['cells']:
        c['opponent'] = 'F1'
        for m in c['modes'].values():
            m['ref_scores']['pvpoke_default'] = 450 if c['scenario'] == '1v0' else 600
    rep['focals'][1]['cells'][4]['robust'] = [_grob(True, 'def', (80, 81))]     # F2 vs F1 1v1: decided, rank 1 loses
    opps = [{'name': nm, 'variant': None, 'moveset': ['A', ['B']]} for nm in ('F1', 'F2')]
    hdr = lambda sp, lab: {'species': sp, 'shadow': False, 'focal': {'form_change': False},
                           'moveset': {'index': 0, 'label': lab}, 'opponent_names': ['F1', 'F2'], 'opponents': opps}
    return {'report': rep, 'files': [{'core': {'header': hdr('F1', 'A / B')}}, {'core': {'header': hdr('F2', f2_label)}}]}


def test_pair_cells_on_a_hand_built_report(node_run):
    m = _pair_cells_model()
    got = node_run({'op': 'calls', 'calls': [{'fn': 'pairCells', 'args': [m, 0, 1, s]} for s in ('pvpoke', 'rank1')]
                    + [{'fn': 'pairCells', 'args': [m, 1, 0, 'pvpoke']}, {'fn': 'pairCells', 'args': [m, 0, 1, 'pvp']},
                       {'fn': 'pairCells', 'args': [_pair_cells_model('A / C'), 0, 1, 'pvpoke']}]})
    pv, r1, rev, bad, other = got
    assert pv['ok'] and r1['ok'] and rev['ok'] and other['ok'], got
    pv, r1, rev, other = pv['value'], r1['value'], rev['value'], other['value']
    # F2's dive moveset (A / C) differs from its moveset as F1's opponent (A / B): F2's file holds a
    # different matchup, so it is never compared and no cell says 'seat'
    assert [c['baseline'] for c in other] == ['B'] * 9 and not any(c['seat_checked'] for c in other)
    assert all(c['seat_checked'] for c in pv) and not any(c['seat_checked'] for c in r1)
    assert [c['scen'] for c in pv] == SCEN9
    assert [c['a_class'] for c in pv] == ['win', 'depends', 'none', 'bait', 'loss', 'none', 'none', 'none', 'tie']
    assert [c['b_class'] for c in pv] == ['none'] * 4 + ['loss'] + ['none'] * 4     # F2's 1v1 seen from F1's 1v1
    assert [len(c['a_rows']) for c in pv] == [1, 1, 0, 2, 1, 0, 0, 0, 1]          # the 0v0 bait pair merged
    assert [len(c['b_rows']) for c in pv] == [0, 0, 0, 0, 1, 0, 0, 0, 0]
    assert pv[0]['a_rows'][0]['baits'] is None and pv[3]['a_rows'][0]['baits'] is True
    # A's file: PvPoke-default A loses everywhere -> 'B'. B's file agrees except at its 1v0 (A's
    # 0v1), where B loses too: the two seats disagree -> 'seat'. Under rank1 the two files hold
    # different matchups, so A's file alone decides.
    assert [c['baseline'] for c in pv] == ['B', 'seat', 'B', 'B', 'B', 'B', 'B', 'B', 'B']
    assert [c['baseline'] for c in r1] == ['B'] * 9
    assert all(c['simulated'] and c['b_simulated'] for c in pv)
    assert [c['a_class'] for c in rev] == ['none'] * 4 + ['loss'] + ['none'] * 4
    assert [c['baseline'] for c in rev] == ['A', 'A', 'A', 'seat', 'A', 'A', 'A', 'A', 'A']
    assert bad == {'ok': False, 'name': 'Error', 'message': 'unknown opponent-IV setting "pvp"'}


def test_short_names(node_run):
    cases = [('Quagsire', True, 'Quagsire (S)'), ('Corsola (Galarian)', False, 'G. Corsola'),
             ('Ninetales (Alolan)', True, 'A. Ninetales (S)'), ('Typhlosion (Hisuian)', False, 'H. Typhlosion'),
             ('Tauros (Paldean)', False, 'P. Tauros'), ('Aegislash (Shield)', False, 'Aegislash (Shield)'),
             ('Melmetal', False, 'Melmetal')]
    got = node_run({'op': 'calls', 'calls': [{'fn': 'shortName', 'args': [sp, sh]} for sp, sh, _ in cases]})
    assert [g['value'] for g in got] == [w for _, _, w in cases]


def _view_model():
    def f(sp, sh, mi, id_):
        return {'id': id_, 'moveset': mi, 'core': {'header': {'species': sp, 'shadow': sh, 'focal': {'form_change': False},
                                                              'moveset': {'index': mi, 'label': 'A / B'}}}}
    return {'files': [f('Quagsire', False, 0, 'quagsire'), f('Quagsire', True, 0, 'quagsire_shadow'),
                      f('Clefable', False, 0, 'clefable'), f('Quagsire', False, 1, 'quagsire'),
                      f('Corsola (Galarian)', False, 0, 'corsola_galarian')],
            'opponents': ['Quagsire', 'Quagsire (Shadow)', 'Clefable', 'Corsola (Galarian)', 'Lickitung'],
            'damage': None}


def test_view_url_round_trip_errors_and_old_hashes(node_run):
    V = lambda **kw: dict({'pair': [None, None], 'cell': None, 'setting': 'pvpoke', 'hist': 'all',
                           'mode': 'board', 'mon': None, 'ivs': [], 'cmp': None, 'play': None}, **kw)
    rounds = [V(), V(pair=[0, None]), V(pair=[0, 2], cell='1v2', setting='rank1', hist='top'),
              V(pair=[3, 3], cell='0v0'), V(mode='mine'), V(mode='mine', mon=1, ivs=[[2, 14, 7], [0, 15, 15]], cmp='B'),
              V(mode='mine', mon=2, cmp='R1'), V(play='pvpoke'), V(pair=[0, None], play='pogodives')]
    parse = ['', '?meta=x&pair=quagsire,clefable&cell=2v1&setting=rank1&hist=top',
             '?pair=quagsire:m1,quagsire_shadow',                          # a second moveset file: same Pokemon
             '?pair=quagsire,nope', '?pair=quagsire,clefable,clefable', '?pair=quagsire&cell=1v1', '?pair=quagsire,clefable&cell=3v0',
             '?setting=rank2&hist=some&view=tv&mode=mini', '?ivs=1-2-3', '?mon=clefable&ivs=1-2-3,1-16-3,x,4-5-6&cmp=C',
             '?mon=clefable&ivs=' + ','.join(['1-1-1'] * 7), '?mon=lickitung', '?cmp=A',
             '?pair=quagsire%3Am1,clefable', '?play=pogodives&setting=rank1', '?play=strat']
    hashes = ['#f0-o2', '#f3-o1', '#f2-o4', '#focal-1', '#focal-3', '#findings-defhp', '#how-to-read', '#cmp',
              '#detail-targets', '#f9-o0', '#nonsense', '']
    got = node_run({'op': 'view', 'model': _view_model(), 'parse': parse, 'round': rounds, 'hash': hashes})
    for v, r in zip(rounds, got['round']):
        assert r['back'] == {'view': v, 'errors': []}, (v, r)
    assert [r['q'] for r in got['round']] == [
        '', '&pair=quagsire', '&pair=quagsire,clefable&cell=1v2&setting=rank1&hist=top',
        '&pair=corsola_galarian,corsola_galarian&cell=0v0', '&mode=mine',
        '&mode=mine&mon=quagsire_shadow&ivs=2-14-7,0-15-15&cmp=B', '&mode=mine&mon=clefable&cmp=R1',
        '&play=pvpoke', '&pair=quagsire&play=pogodives']
    p = got['parse']
    assert p[0] == {'view': V(), 'errors': []}
    assert p[1] == {'view': V(pair=[0, 2], cell='2v1', setting='rank1', hist='top'), 'errors': []}
    assert p[2] == {'view': V(pair=[0, 1]), 'errors': []}
    assert p[3] == {'view': V(pair=[0, None]), 'errors': ['pair: no Pokemon "nope" in this meta']}
    assert p[4] == {'view': V(pair=[0, 2]), 'errors': ['pair: at most two Pokemon, got 3']}
    assert p[5] == {'view': V(pair=[0, None]), 'errors': ['cell: needs a pair of two Pokemon']}
    assert p[6]['errors'] == ['cell: "3v0" is not a shield scenario (0v0 to 2v2)'] and p[6]['view']['cell'] is None
    assert p[7] == {'view': V(), 'errors': ['setting: unknown value "rank2"', 'hist: unknown value "some"',
                                            'mode: unknown value "mini"']}
    assert p[8] == {'view': V(), 'errors': ['ivs: needs mon']}
    assert p[9] == {'view': V(mode='mine', mon=2, ivs=[[1, 2, 3], [4, 5, 6]]),
                    'errors': ['ivs: "1-16-3" is not three IVs from 0 to 15 (like 2-14-7)',
                               'ivs: "x" is not three IVs from 0 to 15 (like 2-14-7)', 'cmp: no copy "C"']}
    assert len(p[10]['view']['ivs']) == 6 and p[10]['errors'] == ['ivs: at most 6 copies; "1-1-1" dropped']
    assert p[11] == {'view': V(), 'errors': ['mon: no Pokemon "lickitung" in this meta']}
    assert p[12] == {'view': V(), 'errors': ['cmp: needs mon']}
    assert p[13] == {'view': V(pair=[0, 2]), 'errors': []}
    # the play (PLAN2 P5): a view key like setting; unknown values are dropped with a message
    assert p[14] == {'view': V(setting='rank1', play='pogodives'), 'errors': []}
    assert p[15] == {'view': V(), 'errors': ['strategy: unknown value "strat"']}
    h = got['hash']
    E = lambda **kw: dict({'pair': None, 'mode': None, 'mon': None, 'scroll': None}, **kw)
    assert h == [E(pair=[0, 2]), E(pair=[0, 1]), E(pair=[2, None]), E(mode='mine', mon=1), E(mode='mine', mon=0),
                 E(scroll='findings-defhp'), E(scroll='how-to-read'), E(), E(), None, None, None]


def test_run_meta_paints_pairs_first_and_loads_scores_on_demand(node_run, synth_export):
    """onPairs fires with cmp / damage and before the report; no SCORES file
    is fetched until loadFocalScores; that call fetches one file, keeps the
    listed cells and drops the result when the run went stale meanwhile."""
    man = json.loads((synth_export / 'manifest.json').read_text())
    heads = [ME.read_core((synth_export / f['file']).read_bytes())['header'] for f in man['files']
             if f['kind'] == 'core' and f['variant'] == 'default']
    js = node_run({'op': 'ondemand', 'data': str(synth_export), 'ivs': [5, 10, 12],
                   'query': '?league=great&mons=azumarill,azumarill:m1,registeel',
                   'damage_data': MA.damage_static_for_headers(heads)})
    assert js['events'] == [['cores', False, False], ['pairs', True, False], ['report', True, True]]
    assert js['after_run'] == 0
    ld = js['loaded']
    assert ld['fetched'] == 1 and ld['stored'] and ld['keys'] == ld['cells'] and len(ld['keys']) >= 1
    assert ld['check']['row'] >= 0 and ld['check']['rows']
    assert js['stale'] == {'returned': None, 'stored': 'unset', 'fetched': 2}


def test_wp1_editorial_constants_match_python():
    """SPEC.md section 7, item 10: the storyline swing and the quotable
    line's minority are 10 spreads, the same constants on both sides."""
    res = subprocess.run(['node', '-e', 'const MR = require(process.argv[1]); process.stdout.write(JSON.stringify('
                          '[MR.MIN_STORY_SWING, MR.MIN_QUOTE_MINORITY, MR.SETTINGS]))', str(ENGINE)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == [MA.MIN_STORY_SWING, MA.MIN_QUOTE_MINORITY, list(MA.SETTINGS)] == \
        [10, 10, ['pvpoke', 'rank1']]


def _edge_model():
    """A regular and a shadow X whose top-200 attack bins differ (no S2), no
    report, one fast entry that never splits the top 200 (all top spreads on
    one side under each setting) and whose step differs between the settings
    (4 -> 2 at PvPoke-default IVs, 3 -> 2 at rank 1). Python files are cores;
    the JS model wraps each as {core}."""
    hdr = lambda sh: {'species': 'X', 'shadow': sh, 'focal': {'form_change': False},
                      'moveset': {'index': 0, 'label': 'F / C'}, 'opponent_names': ['X', 'X (Shadow)']}
    bins = {'width': 1.0, 'start': 100, 'n': 2, 'a': [5, 0], 'b': [0, 5], 'a_top': [5, 0], 'b_top': [0, 5]}
    mirror = dict(bins, b=[5, 0], b_top=[5, 0])
    pk = lambda nm, lo: {'name': nm, 'top_min': lo, 'top_max': lo + 0.5}
    st = lambda d, m, t: {'fixed_stat': 100.0, 'damage': d, 'min_stat': m, 'n_all': [3000, 1096], 'n_top': t,
                          'sp_rank_1': d[0], 'pvpoke_default': d[0]}
    ent = {'view': 'bulk', 'attacker': 0, 'defender': 1, 'move': 'F', 'kind': 'fast',
           'by_setting': {'pvpoke': st([4, 2], [100.0, 110.0], [200, 0]), 'rank1': st([3, 2], [100.0, 108.0], [0, 200])}}
    cmp = {'pokemon': [pk('X', 100.0), pk('X (Shadow)', 101.0)],
           'pairs': [{'a': a, 'b': b, 'top': {'class': 'never' if a < b else 'always' if a > b else 'depends',
                                              'pairs_first': 0, 'pairs_tie': 25, 'n_pairs': 25},
                      'rank1_vs_rank1': None, 'bins': bins if a != b else mirror} for a in range(2) for b in range(2)]}
    damage = {'pokemon': [{'top_n': 200}, {'top_n': 200}], 'entries': [ent]}
    files = [{'header': hdr(False)}, {'header': hdr(True)}]
    return {'report': None, 'cmp': cmp, 'damage': damage, 'files': files}


def test_wp1_edges_no_split_no_padding_and_unmatched_steps(node_run):
    """A kind with no candidate is omitted, never padded: a step with every
    top spread on one side is no 'most even split' (S5, quotable step); S6
    still sees the 200-spread swing. A step from 4 to 2 has no counterpart
    in a setting that steps from 3 to 2."""
    py = _edge_model()
    js_model = dict(py, files=[{'core': f} for f in py['files']])
    facts = {'n': 2, 'cells': [[{'cmp': a == b, 'fast': {'pvpoke': 0, 'rank1': 0}, 'decided': None, 'r1loss': None,
                                 'simulated': True} for b in range(2)] for a in range(2)]}
    calls = [{'fn': 'selectStorylines', 'args': [js_model, facts, s]} for s in MA.SETTINGS]
    calls += [{'fn': 'quotableLines', 'args': [js_model, facts, 1, 0, s]} for s in MA.SETTINGS]
    calls += [{'fn': 'pairDamage', 'args': [js_model, 0, 1, s]} for s in MA.SETTINGS]
    got = node_run({'op': 'calls', 'calls': calls})
    assert all(g['ok'] for g in got), got
    stories, quotes, pdmg = [g['value'] for g in got[0:2]], [g['value'] for g in got[2:4]], [g['value'] for g in got[4:]]
    for k, s in enumerate(MA.SETTINGS):
        strict_equal(MA.select_storylines(py, facts, s), stories[k])
        strict_equal(_jsonable(MA.quotable_lines(py, facts, 1, 0, s)), quotes[k])
    assert stories[0] == [{'kind': 'S6', 'a': 1, 'b': 0, 'cell': None, 'nums': {'entry': 0, 'd': 2, 'rp': 0, 'rr': 200}}]
    assert quotes[0] == [{'kind': 'cmp_settled', 'nums': {'x': 1, 'y': 0, 'lo': 101.0, 'hi': 101.5, 'lo2': 100.0,
                                                          'hi2': 100.5}}]
    (card,) = pdmg[0]['ab']
    assert card['views'][0]['steps'] == [{'k': 1, 'd_from': 4, 'd_to': 2, 'min': 110.0, 'reach': 0, 'other': None}]
    assert pdmg[1]['ab'][0]['views'][0]['steps'] == [{'k': 1, 'd_from': 3, 'd_to': 2, 'min': 108.0, 'reach': 200,
                                                      'other': None}]
    assert pdmg[0]['ba'] == [] and card['views'][0]['split'] is False


def test_wp1_edges_with_a_report_mirrors_and_first_values(node_run):
    """S3 / S4 never pick a mirror (here the mirror has the most SP-rank-1
    losses); S6 compares reach only at damage values that are a step (index
    >= 1) under both settings: 3 is a step at PvPoke-default IVs (2 -> 3) but
    the first value at rank 1."""
    py = _edge_model()
    e0 = py['damage']['entries'][0]
    e0['by_setting']['rank1']['n_top'] = [190, 10]
    py['damage']['entries'].append(dict(e0, view='break', move='G', by_setting={
        'pvpoke': dict(e0['by_setting']['pvpoke'], damage=[2, 3], n_top=[150, 50]),
        'rank1': dict(e0['by_setting']['rank1'], damage=[3, 4], n_top=[100, 100])}))
    loss = _gcell('X (Shadow)', '0v0', wins={'pvpoke': 40, 'rank1': 40}, r1={'pvpoke': 400, 'rank1': 400},
                  robust=[_grob(True, 'atk', (100, 101), 'both')])
    foc = lambda nm, cells: {'name': nm, 'references': [{'name': 'sp_rank_1', 'ivs': [0, 1, 2]}], 'cells': cells,
                             'missing_opponents': []}
    py['report'] = {'focals': [foc('X', [loss]), foc('X (Shadow)', [])]}
    facts = {'n': 2, 'cells': [[{'cmp': False, 'fast': {'pvpoke': 0, 'rank1': 0}, 'simulated': True,
                                 'decided': [[3, 1], [0, 3]][a][b], 'r1loss': [[3, 1], [0, 0]][a][b]}
                                for b in range(2)] for a in range(2)]}
    js_model = dict(py, files=[{'core': f} for f in py['files']])
    got = node_run({'op': 'calls', 'calls': [{'fn': 'selectStorylines', 'args': [js_model, facts, s]}
                                             for s in MA.SETTINGS]})
    assert all(g['ok'] for g in got), got
    for g, s in zip(got, MA.SETTINGS):
        strict_equal(_jsonable(MA.select_storylines(py, facts, s)), g['value'])
    pv = {x['kind']: x for x in got[0]['value']}
    assert list(pv) == ['S3', 'S4', 'S5', 'S6']
    assert (pv['S3']['a'], pv['S3']['b'], pv['S3']['nums']) == (0, 1, {'k': 1, 'ka': 1, 'kb': 0})
    assert pv['S4'] == {'kind': 'S4', 'a': 0, 'b': 1, 'cell': '0v0', 'nums': {'k': 1, 'scenarios': ['0v0'], 'ivs': [0, 1, 2]}}
    assert pv['S5']['nums'] == {'entry': 1, 'k': 1, 'reach': 50, 'below': 150, 'd0': 2, 'd1': 3, 'min': 110.0}
    assert pv['S6'] == {'kind': 'S6', 'a': 1, 'b': 0, 'cell': None, 'nums': {'entry': 0, 'd': 2, 'rp': 0, 'rr': 10}}


def test_quotable_rule_prefers_cmp_both_over_an_earlier_one(node_run):
    """With no SP-rank-1 loss anywhere, the quotable rule is the row whose CAP
    label ranks best (both < one < none), not the first row: X vs X (Shadow)
    lists a 'one' row (0v0) before a 'both' row (1v1); JS and Python both
    quote the 'both' row. The edge model's damage step never splits the top
    200 at PvPoke-default IVs, so the rule line is what gets quoted."""
    py = _edge_model()
    win = dict(wins={'pvpoke': 40, 'rank1': 40}, r1={'pvpoke': 600, 'rank1': 600})
    cells = [_gcell('X (Shadow)', '0v0', **win, robust=[_grob(True, 'atk', (100, 101), 'one')]),
             _gcell('X (Shadow)', '1v1', **win, robust=[_grob(True, 'atk', (102, 103), 'both')])]
    foc = lambda nm, cells: {'name': nm, 'references': [{'name': 'sp_rank_1', 'ivs': [0, 1, 2]}], 'cells': cells,
                             'missing_opponents': []}
    py['report'] = {'focals': [foc('X', cells), foc('X (Shadow)', [])]}
    facts = {'n': 2, 'cells': [[{'cmp': False, 'fast': {'pvpoke': 0, 'rank1': 0}, 'simulated': True,
                                 'decided': 2, 'r1loss': 0} for b in range(2)] for a in range(2)]}
    js_model = dict(py, files=[{'core': f} for f in py['files']])
    got = node_run({'op': 'calls', 'calls': [{'fn': 'quotableLines', 'args': [js_model, facts, 0, 1, 'pvpoke']}]})
    assert got[0]['ok'], got
    strict_equal(_jsonable(MA.quotable_lines(py, facts, 0, 1, 'pvpoke')), got[0]['value'])
    (rule,) = [q for q in got[0]['value'] if q['kind'] == 'rule']
    assert (rule['nums']['scenario'], rule['nums']['cmp'], rule['nums']['r1_loses']) == ('1v1', 'both', False)


def test_cell_class_and_focal_rows_match_python(node_run):
    """meta_analysis.cell_class / focal_rows (the Python side of the WP1
    references) against the page's cellClass / focalRows, on the hand-built
    report that holds one cell of every class and a merged bait pair."""
    rep = glance_report()
    cells = [c for f in rep['focals'] for c in f['cells']]
    got = node_run({'op': 'calls', 'calls': [{'fn': 'cellClass', 'args': [c]} for c in cells]
                    + [{'fn': 'focalRows', 'args': [f]} for f in rep['focals']]})
    assert all(g['ok'] for g in got), got
    want = [MA.cell_class(c) for c in cells]
    assert [g['value'] for g in got[:len(cells)]] == want
    assert {'win', 'loss', 'tie', 'depends', 'bait', 'na', 'none'} == set(want)
    for f, g in zip(rep['focals'], got[len(cells):]):
        py = MA.focal_rows(f)
        assert [(r['cell']['opponent'], r['cell']['scenario'], r['rec'], r['baits']) for r in g['value']] == \
            [(c['opponent'], c['scenario'], r, b) for c, r, b in py]
    assert any(b is None for _, _, b in MA.focal_rows(rep['focals'][0]))


def test_identical_bait_pairs_collapse_to_one_row(node_run):
    """F1 vs A 0v0: the focal-baits yes and no rows show the same numbers ->
    one row (baits null, "bait or no bait"); 1v0: they differ -> two rows.
    One changed no-bait score splits the merged pair again (JS and Python)."""
    rep = glance_report()
    changed = copy.deepcopy(rep)
    changed['focals'][0]['cells'][0]['modes']['pvpoke:nobait']['wins'] = 41
    got = node_run({'op': 'calls', 'calls': [{'fn': 'focalRows', 'args': [r['focals'][0]]} for r in (rep, changed)]})
    assert all(g['ok'] for g in got), got
    for r, g in zip((rep, changed), got):
        py = [(c['scenario'], b) for c, _, b in MA.focal_rows(r['focals'][0]) if c['opponent'] == 'A']
        assert [(x['cell']['scenario'], x['baits']) for x in g['value'] if x['cell']['opponent'] == 'A'] == py
    rows = lambda g, sc: [x['baits'] for x in g['value'] if x['cell']['opponent'] == 'A' and x['cell']['scenario'] == sc]
    assert rows(got[0], '0v0') == [None] and rows(got[0], '1v0') == [True, False]
    assert rows(got[1], '0v0') == [True, False]


def test_picker_summary_chips_and_open_state(node_run):
    """The picker's one-line summary: the title (or "Custom meta"), the league
    and one chip per Pokemon (its name, else its id token); closed unless
    asked open."""
    st = {'meta': None, 'league': 'great', 'errors': [], 'mons': [
        {'token': 'quagsire_shadow', 'id': 'quagsire_shadow', 'moveset': 0, 'error': None},
        {'token': 'melmetal:m1', 'id': 'melmetal', 'moveset': 1, 'error': None}]}
    metas = [{'id': 'm', 'title': 'A meta', 'source': 'a source'}]
    arg = lambda **kw: dict({'state': st, 'metas': [], 'known': [], 'moveNames': {},
                             'names': ['Quagsire (Shadow)', None], 'open': False}, **kw)
    got = node_run({'op': 'calls', 'calls': [
        {'fn': 'renderPickerHtml', 'args': [arg()]}, {'fn': 'renderPickerHtml', 'args': [arg(open=True)]},
        {'fn': 'renderPickerHtml', 'args': [arg(state=dict(st, meta='m'), metas=metas)]}]})
    assert all(g['ok'] for g in got), got
    closed, opened, named = (g['value'] for g in got)
    assert closed.startswith('<details class="picker"><summary><b>Custom meta</b> <span class="muted">great league</span> '
                             '<span class="chips"><span class="chip">Quagsire (Shadow)</span> <span class="chip">melmetal:m1</span>')
    assert 'class="mon-id"' in closed and 'The address bar always ' in closed
    assert opened.startswith('<details class="picker" open><summary><b>Custom meta</b>')
    assert named.startswith('<details class="picker"><summary><b>A meta</b>') and 'Source: a source' in named


def test_wide_layout_rules_are_desktop_only_and_the_matrix_carries_its_size():
    """The laptop layout pass (2026-12-10, reference viewport 1288 x 759): every rule of
    meta_report_wide.css sits inside one min-width media query (phones and tablets keep their
    layout), and the matrix table carries --mxn (its cell-size rule divides by it)."""
    css = (ENGINE.parent / 'meta_report_wide.css').read_text()
    body = css[css.index('*/') + 2:].strip()
    assert body.startswith('@media (min-width: 1001px) {') and body.endswith('}')
    assert body.count('@media') == 1 and 'var(--mxn' in body and 'position: sticky' in body
    assert 'class="mx" style="--mxn:${n}"' in (ENGINE.parent / 'meta_report_landing.js').read_text()
