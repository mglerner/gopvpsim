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
const MR = require(process.argv[2]);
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
/* A minimal fake DOM that drives the page controller (startPage): the picker
   and report are innerHTML strings; inputs are read back from that HTML. */
async function domScenario(j) {
  const urls = [];
  const loc = { search: j.query, hash: '' };
  const el = id => ({ id, innerHTML: '', textContent: '', listeners: {},
    addEventListener(t, f) { this.listeners[t] = f; }, querySelector: () => null, querySelectorAll: () => [] });
  const root = el('meta-app'), status = el('meta-status'), report = el('meta-report');
  const unq = v => v.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
  const input = (cls, v) => ({ value: unq(v), classList: { contains: c => c === cls } });
  let cacheHtml = null, cache = null;
  const picker = () => {
    if (cacheHtml !== root.innerHTML) {
      cacheHtml = root.innerHTML;
      const lg = /<select id="pick-league">[\s\S]*?<option value="(\w+)" selected/.exec(cacheHtml);
      cache = { ids: [...cacheHtml.matchAll(/<input class="mon-id"[^>]*value="([^"]*)"/g)].map(m => input('mon-id', m[1])),
        league: { id: 'pick-league', value: lg ? lg[1] : '', classList: { contains: () => false } } };
    }
    return cache;
  };
  root.querySelectorAll = s => (s === '.mon-id' ? picker().ids : []);
  root.querySelector = s => (s === '#pick-league' ? picker().league : null);
  const els = { 'meta-config': Object.assign(el('meta-config'), { textContent: JSON.stringify(j.config) }),
    'meta-app': root, 'meta-status': status, 'meta-report': report };
  const docListeners = {};
  global.document = { getElementById: id => els[id] || null, addEventListener: (t, f) => { docListeners[t] = f; } };
  global.window = { location: loc, history: { replaceState: (a, b, u) => { urls.push(u); loc.search = u.replace(/#.*$/, ''); } } };
  global.fetch = async p => {
    const b = fs.readFileSync(j.data + '/' + p.replace(/^data\//, ''));
    return { ok: true, status: 200, json: async () => JSON.parse(b),
      arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.length) };
  };
  MR.startPage(global.document, global.window);
  if (j.picker_only) {
    await until(() => root.innerHTML !== '', 'the picker');
    return { picker: root.innerHTML };
  }
  const ready = () => report.innerHTML.includes('data-action="check"');
  await until(ready, 'the first report');
  const out = { named_before: root.innerHTML.includes(`<option value="${j.meta_id}" selected`),
    source_before: root.innerHTML.includes('Source:'), picker_before: root.innerHTML };
  // the CMP pair panel: hover / focus show, click pins, hover leaves a pin alone, Escape and close unpin
  const panel = { innerHTML: '' }, cell = { dataset: { cmp: '0' }, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } };
  report.querySelector = s => (s === '#cmp-panel' ? panel : null);
  report.querySelectorAll = s => (s === '[data-cmp]' ? [cell] : []);
  const tgt = sel => ({ dataset: {}, closest: q => (q === sel ? cell : null) });
  const closeT = { dataset: {}, closest: q => (q === '[data-cmp-close]' ? {} : null) };
  const snap = () => ({ html: panel.innerHTML, pressed: cell.attrs['aria-pressed'] || null });
  out.cmp_initial = report.innerHTML.slice(report.innerHTML.indexOf('<h3 id="cmp">'), report.innerHTML.indexOf('<h3 id="mgrid">'));
  out.cmp = [];
  report.listeners.mouseover({ target: tgt('[data-cmp]') }); out.cmp.push(snap());
  panel.innerHTML = 'reset'; report.listeners.focusin({ target: tgt('[data-cmp]') }); out.cmp.push(snap());
  report.listeners.click({ target: tgt('[data-cmp]') }); out.cmp.push(snap());
  panel.innerHTML = 'pinned'; report.listeners.mouseover({ target: tgt('[data-cmp]') }); out.cmp.push(snap());
  docListeners.keydown({ key: 'Escape' }); out.cmp.push(snap());
  report.listeners.click({ target: tgt('[data-cmp]') }); out.cmp.push(snap());
  report.listeners.click({ target: closeT }); out.cmp.push(snap());
  report.listeners.click({ target: tgt('[data-cmp]') }); report.listeners.click({ target: tgt('[data-cmp]') }); out.cmp.push(snap());
  report.querySelector = () => null; report.querySelectorAll = () => [];
  const p = picker();
  p.ids[0].value = j.edit_id;
  root.listeners.change({ target: p.ids[0] });
  out.url_after_edit = urls[urls.length - 1];
  out.named_after = root.innerHTML.includes(`<option value="${j.meta_id}" selected`);
  out.source_after = root.innerHTML.includes('Source:');
  report.innerHTML = '';
  await until(ready, 'the rebuilt report');
  out.checks = {};
  for (const vals of j.iv_inputs) {
    const o = { innerHTML: '' };
    const box = { dataset: { focal: '0' }, querySelectorAll: () => vals.map(v => ({ value: v })), querySelector: () => o };
    report.listeners.click({ target: { dataset: { action: 'check' }, closest: () => box } });
    out.checks[JSON.stringify(vals)] = o.innerHTML;
  }
  out.status_html = status.innerHTML;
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
    const r = await attempt(async () => { j.result = MR.compileMetaReport(cores, j.opponents); });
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
    const model = await MR.runMeta(session, q, {
      onCores: () => events.push('cores'), onReport: () => events.push('report'),
      onScores: (m, i, err) => events.push('scores' + i + (err ? ':' + err : '')) });
    const out = { events, refusal: model.refusal, report: model.report,
      mons: model.mons.map(m => ({ token: m.token, id: m.id, name: m.name || null, focal: !!m.entry,
        unknown: !!m.unknown, note: m.note || null, error: m.error, loadError: m.loadError || null })),
      files: model.files.map(m => m.entry.core.file), opponents: model.opponents,
      damage: model.damage === undefined ? 'unset' : model.damage, damage_error: model.damageError || null };
    if (model.report) {
      out.checks = model.files.map((m, i) => { const r = MR.checkModelSpread(model, i, j.ivs); return r && checkRows(r); });
      const ctx = { existingDives: new Set(), slugExceptions: {} };
      out.html = MR.renderReport(model, ctx, model.files.map(() => 'ready'));
      const cav = Object.assign({}, model, { report: JSON.parse(JSON.stringify(model.report)) });
      cav.report.focals.forEach(f => f.cells.forEach(c => { c.form_change_caveat = true; }));
      out.html_caveat = MR.renderReport(cav, ctx, model.files.map(() => 'ready'));
    } else if (model.files.length === 0) {
      out.html = MR.renderReport(model, { existingDives: new Set(), slugExceptions: {} }, []);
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
    let gen = 1, aReported;
    const reported = new Promise(r => { aReported = r; });
    const pA = MR.runMeta(session, MR.parseQuery(j.queryA), { isStale: () => gen !== 1, onReport: () => aReported() });
    await reported;
    await new Promise(r => setTimeout(r, 20));     // A is now waiting on the gate
    gen = 2; hold = false;
    const mB = await MR.runMeta(session, MR.parseQuery(j.queryB), { isStale: () => gen !== 2 });
    release();
    const mA = await pA;
    return { a_stale: mA === null, files: mB.files.map(m => m.entry.core.file),
      checks: mB.files.map((m, i) => checkRows(MR.checkModelSpread(mB, i, j.ivs))) };
  }
  if (j.op === 'dom') return domScenario(j);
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
        res = subprocess.run(['node', str(h), str(ENGINE), str(jp)], capture_output=True,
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
    cases['format_version'] = (_with_header(core_b, lambda hh: hh.update(version=2)), None, True)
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
    the opponent's (a CMP threshold), with ``flips`` random rows inverted."""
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
    table, and two 300-row tables with CMP-threshold scores (one exact, one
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
    # 300 spreads incl. (5, 10, 12); moveset 0 has exact CMP-threshold scores,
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
    html = js['html']
    assert 'undefined' not in html and 'NaN' not in html
    assert 'Charge-move-priority attack thresholds, by opponent' in html and 'unknown id "bogus_mon"' in html
    assert 'Check a spread' in html and '<td>Registeel</td>' in html
    # every paired column names its opponent-IV setting order; section 2's
    # attack thresholds are in that fixed order (PvPoke IVs first), not sorted
    for hdr in ('Attack to clear', 'Spreads clearing', 'SP rank 1 clears', 'Spreads winning',
                'SP rank 1 score', 'PvPoke default score'):
        assert f'<th>{hdr} (PvPoke IVs / rank 1 IVs)</th>' in html, hdr
    pairs = [r['thresholds'] for f in js['report']['focals'] for c in f['cells'] for r in c['robust']
             if r['stat'] == 'atk' and r['cmp'] != 'none']
    assert pairs and any(a != b for a, b in pairs)
    for a, b in pairs:
        assert f'<td class="num">{MA.display_fixed(a)} / {MA.display_fixed(b)}</td>' in html
    # terms: a pointer before the first section that uses them, the defs at the end
    assert html.index('href="#how-to-read"') < html.index('Charge-move-priority attack thresholds') \
        < html.index('id="how-to-read"')
    for term in ('Focal Pokemon', 'PvPoke default (spread)', 'Pre-shadow attack', 'Bake',
                 'Moveset suffix (:m1, :m2, ...)', 'Attack to clear', 'Scenarios won'):
        assert f'<dt>{term}</dt>' in html, term
    # each table scrolls on its own (the report container does not)
    assert html.count('<table') >= 3 and html.count('<table') == html.count('<div class="scroll"><table')
    # live region for the spread check; the caveat mark carries readable text
    assert 'class="check-out" role="status" aria-live="polite"' in html
    assert '(form change)' not in html and '<span class="sr-only"> (form change)</span>' in js['html_caveat']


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
    assert js['html'].count('could not load:') == 2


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


def test_page_controller_named_meta_edit_and_spread_check(node_run, synth_export, tmp_path):
    """Drives startPage through a fake DOM: with a named meta loaded the
    picker is collapsed to its one-line summary; editing a Pokemon id turns
    the picker to "(custom)" and drops its Source line; the spread check
    refuses blank IV boxes (they used to read as 0) and names the spread it
    checked."""
    md = tmp_path / 'metas'
    md.mkdir()
    (md / 'test-meta.toml').write_text('id = "test-meta"\ntitle = "Test meta"\nleague = "great"\n'
                                       'source = "a test source"\n[[entries]]\nspecies = "Azumarill"\n'
                                       '[[entries]]\nspecies = "Registeel"\n')
    cfg = {'dataPath': 'data/', 'metas': BP.load_metas(md), 'existingDives': [], 'slugExceptions': {}}
    js = node_run({'op': 'dom', 'data': str(synth_export), 'config': cfg, 'query': '?meta=test-meta', 'meta_id': 'test-meta',
                   'edit_id': 'azumarill:m1',
                   'iv_inputs': [['', '', ''], ['5', '10', ''], [' ', '10', '12'], ['5', '10', '12'],
                                 ['1.5', '2', '3']]})
    assert js['named_before'] and js['source_before']                  # positive control
    assert js['picker_before'].startswith('<details class="picker"><summary><b>Test meta</b>')
    assert '<span class="chip">Azumarill</span> <span class="chip">Registeel</span>' in js['picker_before']
    assert js['url_after_edit'] == '?league=great&mons=azumarill:m1,registeel'
    assert not js['named_after'] and not js['source_after']
    ch = js['checks']
    for bad in (['', '', ''], ['5', '10', ''], [' ', '10', '12'], ['1.5', '2', '3']):
        assert 'Enter three IVs from 0 to 15' in ch[json.dumps(bad, separators=(',', ':'))], bad
    good = ch[json.dumps(['5', '10', '12'], separators=(',', ':'))]
    assert 'Spread 5/10/12 (attack / defense / HP IVs), SP rank' in good and '<table' in good
    # CMP section: one Pokemon with a file (Azumarill) -> one mirror square, Registeel named as left out;
    # the only pair is a mirror, so the panel starts with the prompt line
    ini = js['cmp_initial']
    assert ini.count('data-cmp="') == 1 and 'Not shown, no export file: Registeel.' in ini
    assert 'Hover, focus or select a square' in ini and 'class="cmp-svg"' not in ini
    head = '<div class="cmp-head"><b>Azumarill vs Azumarill</b>'
    unpinned, pinned = (lambda c: c['html'].startswith(head) and 'data-cmp-close' not in c['html'] and 'cmp-svg' in c['html'],
                        lambda c: c['html'].startswith(head) and 'data-cmp-close' in c['html'])
    hover, focus, click, hover_pinned, esc, click2, close, toggle = js['cmp']
    assert unpinned(hover) and hover['pressed'] == 'false'
    assert unpinned(focus)                                   # focus re-renders over 'reset'
    assert pinned(click) and click['pressed'] == 'true'
    assert hover_pinned['html'] == 'pinned'                  # hover does not replace a pinned pair
    assert unpinned(esc) and esc['pressed'] == 'false'
    assert pinned(click2) and unpinned(close)
    assert unpinned(toggle)                                  # clicking the pinned square again unpins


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


def test_built_page_has_engine_metas_and_no_outside_urls(synth_export, tmp_path):
    import re
    from gopvpsim.attribution import PVPOKE_ATTRIBUTION_HTML
    from gopvpsim.theme import GRUVBOX_CREDIT_HTML
    out = tmp_path / 'site' / 'meta'
    page, n = BP.build(out, data_dir=synth_export)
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
    assert '<div id="meta-report"></div>' in text      # tables scroll one by one, not the report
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
    BP.build(out, data_dir=synth_export)         # back to a copy; the export is untouched
    assert not (out / 'data').is_symlink() and (synth_export / 'manifest.json').is_file()


# ------------------------------------------------------ real exports (local)

def _real_manifest():
    p = EXPORT_DIR / 'manifest.json'
    if not p.is_file():
        pytest.skip('no userdata/meta_export/manifest.json')
    return json.loads(p.read_text())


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


# ----------------------------------------------- charge-move priority pairs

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


def test_identical_bait_pairs_collapse_to_one_row(node_run):
    """F1 vs A 0v0: the focal-baits yes and no rows show the same numbers ->
    one row "bait or no bait"; 1v0: they differ -> two rows (yes, no)."""
    rep = glance_report()
    rows = _tbody_rows(node_run({'op': 'calls', 'calls': [
        {'fn': 'renderFocal', 'args': [glance_model(rep), 0, 'loading', {'moveNames': {}}]}]})[0]['value'])
    cols = [r.split('</td><td>')[:3] for r in rows]
    assert len(rows) == 7
    assert cols[0] == ['<td>A', '0v0', 'bait or no bait'] and sum('bait or no bait' in r for r in rows) == 1
    assert [c[2] for c in cols if c[1] == '1v0'] == ['yes', 'no']
    # the same pair with one score changed no longer collapses
    rep['focals'][0]['cells'][0]['modes']['pvpoke:nobait']['wins'] = 41
    rows = _tbody_rows(node_run({'op': 'calls', 'calls': [
        {'fn': 'renderFocal', 'args': [glance_model(rep), 0, 'loading', {'moveNames': {}}]}]})[0]['value'])
    assert len(rows) == 8 and not any('bait or no bait' in r for r in rows)


GLANCE_CTX = {'existingDives': None, 'slugExceptions': {},
              'moveNames': {'MUD_SHOT': 'Mud Shot', 'WEATHER_BALL_FIRE': 'Weather Ball (Fire)'}}


def _render(node_run, *reports):
    got = node_run({'op': 'calls', 'calls': [{'fn': 'renderReport', 'args': [glance_model(r), GLANCE_CTX, ['loading', 'loading']]}
                                             for r in reports]})
    assert all(g['ok'] for g in got), got
    return [g['value'] for g in got]


def test_report_leads_with_headline_and_findings(node_run):
    import re
    html, = _render(node_run, glance_report())
    assert 'undefined' not in html and 'NaN' not in html and '%)' not in html.split('<h2 id="details">')[0]
    order = ['<section id="at-a-glance"', '<p class="headline">', '<h3 id="findings">', '<p class="small hl-key">',
             '<h4 id="findings-attack">', '<h4 id="findings-defhp">', '<h3 id="mgrid">', 'href="#how-to-read"',
             '<h2 id="details">', '<details id="detail-meta">', '<details id="detail-targets">',
             '<details class="focal" id="focal-0">']
    pos = [html.index(x) for x in order]
    assert pos == sorted(pos), list(zip(order, pos))
    assert html.count('<details') == 4          # meta, targets, two focals: the findings are not collapsed
    assert 'class="quiet"' not in html and 'findings-other' not in html
    # headline: the four numbers with their denominators, one paragraph
    hl = re.sub(r'<[^>]+>', '', re.search(r'<p class="headline">(.*?)</p>', html).group(1))
    assert hl == ('6 of 27 simulated matchups in this meta are decided by IVs (2 focal Pokemon x 3 opponents x 9 '
                  'shield scenarios; 3 focal-opponent pairs not in an opponent pool, not counted) - 3 on charge-move '
                  'priority. In 1 of those 6 the SP rank 1 spread loses under both opponent-IV settings.')
    # one merged section: heading counts rows, the key counts highlighted rows
    assert '<h3 id="findings">Matchups decided by IVs (6 rows)</h3>' in html
    key = re.sub(r'<[^>]+>', '', re.search(r'<p class="small hl-key">(.*?)</p>', html).group(1))
    assert key == ' 2 highlighted rows: the SP rank 1 spread loses under both opponent-IV settings and another spread wins.'
    glance = html[:html.index('<h3 id="mgrid">')]
    assert re.findall(r'<h4 id="([^"]+)">([^<]*)</h4>', glance) == [('findings-attack', 'Attack thresholds (4)'),
                                                                    ('findings-defhp', 'Defense / HP thresholds (2)')]
    assert '<th>Needs</th>' not in html and 'reakpoints (' not in html
    assert ('<th>Pokemon</th><th><span class="gl" title="threshold: the best single-stat split of wins from losses; '
            'see How to read this">Attack threshold</span></th><th>Wins vs (shields)</th><th>Spreads that win</th>'
            '<th>SP rank 1</th><th></th>') in glance
    brk, blk = glance[glance.index('<h4 id="findings-attack">'):].split('<h4 id="findings-defhp">')
    assert '>Attack threshold</span></th>' in brk and '>Defense / HP threshold</span></th>' in blk
    # within a Pokemon: highlighted (rank 1 loses) first, then share of winning spreads ascending
    assert [_cells(r) for r in _tbody_rows(brk)] == [
        ['F1', 'Attack >= 100.00 (101.00 vs rank 1-IV opponent)', 'A 1v0', '10.0-15.0%', '- loses', 'CMP'],
        ['F1', 'Attack >= 102.00 (103.00 vs rank 1-IV opponent)', 'A 1v1', '50.0-70.0%', '- loses', ''],
        ['F1', 'Attack >= 100.00 (101.00 vs rank 1-IV opponent)', 'A 0v0 1v0', '20.0-60.0%', '+ wins', 'CMP'],
        ['F1', 'Attack >= 104.00', 'A 0v1', '30.0-35.0%', '~ wins vs PvPoke IVs, loses vs rank 1 IVs', 'CMP, one setting']]
    # the highlight class on exactly the rank-1-loses rows
    trs = re.findall(r'<tr( class="r1loss")?><td><a', glance)
    assert trs == [' class="r1loss"', ' class="r1loss"', '', '', '', '']
    assert '<a href="#f0-o0">F1</a>' in brk and '<tr id="f0-o0">' in html and '<tr id="f0-o1">' in html
    # defense / HP thresholds: the stat named in the cell, "<=" kept visible
    assert [_cells(r) for r in _tbody_rows(blk)] == [
        ['F1', 'Defense >= 80.00 (81.00 vs rank 1-IV opponent)', 'A 2v2', '45.0%', '= ties', ''],
        ['F1', 'HP <= 150.00', 'B 2v0', '90.0-95.0%', '? not in the export', '']]
    assert '(on this page)' not in html and 'may or may not coincide with a damage breakpoint or bulkpoint' in html
    # one focal in several scenarios is not a shared target: no section
    assert 'id="shared"' not in html and 'id="cards"' not in html and 'class="dp' not in html
    # move names from the embedded map, tidied ids where the map has none
    assert 'Mud Shot / Weather Ball (Fire), Zzz Unknown Move' in html
    assert 'WEATHER BALL FIRE' not in html and 'WEATHER_BALL_FIRE' not in html
    assert node_run({'op': 'calls', 'calls': [{'fn': 'movesetName', 'args': [
        'MUD_SHOT / WEATHER_BALL_FIRE, ZZZ_UNKNOWN_MOVE', {}]}]})[0]['value'] == 'Mud Shot / Weather Ball Fire, Zzz Unknown Move'
    # every table after the glance sits inside a <details>
    d = html.index('<h2 id="details">')
    depth, tables = 0, 0
    for m in re.finditer(r'<(/?)(details|table)\b', html[d:html.index('id="how-to-read"')]):
        if m.group(2) == 'details':
            depth += -1 if m.group(1) else 1
        elif not m.group(1):
            tables += 1
            assert depth > 0
    assert tables >= 3


def test_shared_targets_and_trimmed_grid(node_run):
    import re
    base, two, same = _render(node_run, glance_report(), with_f2_beating_a(glance_report()),
                              with_f2_beating_a(glance_report(), 'F1'))
    # the grid drops focal rows and opponent columns with no IV-decided square, and names them
    grid = base[base.index('<h3 id="mgrid">'):base.index('href="#how-to-read"')]
    assert '<th scope="row" class="mg-row">F1</th>' in grid and '>F2</th>' not in grid
    assert '<span class="vt">A</span>' in grid and '<span class="vt">B</span>' in grid and '>C</span>' not in grid
    assert ('Not shown, no square decided by IVs: 1 of 2 focal Pokemon (F2); 1 of 3 opponents (C).') in grid
    assert grid.index('</table>') < grid.index('class="mg-key small"')          # the key sits below the grid
    assert 'class="mc c-bait"' in grid and 'class="mc c-na"' in grid
    # with F2 decided vs A, its row is back and its unsimulated B square is hatched, not a loss
    g2 = two[two.index('<h3 id="mgrid">'):]
    assert '>F2</th>' in g2 and 'aria-label="F2 vs B: not simulated (not in the opponent pool)"' in g2
    assert 'Not shown, no square decided by IVs: 1 of 3 opponents (C).' in g2
    # shared targets: two different focals out-attack A; one focal twice (F1, F1) is not shared
    assert 'id="shared"' not in same
    line = re.sub(r'<[^>]+>', '', re.search(r'<ul class="shared"><li>(.*?)</li></ul>', two).group(1))
    assert line == ('A (pre-shadow attack 99.50 / 98.50, PvPoke IVs / rank 1 IVs) - F1: 0v0 CMP, 0v1 CMP, 1v0 CMP, '
                    '1v1; F2: 0v0 CMP')
    assert two.index('id="shared"') < two.index('<h3 id="mgrid">')
    # the attack table ends with F2's finding (list order before highlight and share)
    att = two[two.index('<h4 id="findings-attack">'):two.index('<h4 id="findings-defhp">')]
    assert _cells(_tbody_rows(att)[-1])[:3] == ['F2', 'Attack >= 99.60', 'A 0v0']


def test_picker_collapses_with_a_meta_and_opens_without(node_run, synth_export):
    cfg = {'dataPath': 'data/', 'metas': [], 'existingDives': [], 'slugExceptions': {}}
    st = {'meta': None, 'league': 'great', 'errors': [], 'mons': [
        {'token': 'quagsire_shadow', 'id': 'quagsire_shadow', 'moveset': 0, 'error': None},
        {'token': 'melmetal:m1', 'id': 'melmetal', 'moveset': 1, 'error': None}]}
    got = node_run({'op': 'calls', 'calls': [
        {'fn': 'renderPickerHtml', 'args': [{'state': st, 'metas': [], 'known': [], 'moveNames': {},
                                             'names': ['Quagsire (Shadow)', None], 'open': False}]}]})[0]['value']
    assert got.startswith('<details class="picker"><summary><b>Custom meta</b> <span class="muted">great league</span> '
                          '<span class="chips"><span class="chip">Quagsire (Shadow)</span> <span class="chip">melmetal:m1</span>')
    assert 'usage' not in got and 'class="mon-id"' in got and 'The address bar always holds the current meta' in got
    # the controller: no meta in the URL -> open; a named meta -> collapsed (test above)
    js = node_run({'op': 'dom', 'data': str(synth_export), 'config': cfg, 'query': '', 'picker_only': True})
    assert js['picker'].startswith('<details class="picker" open><summary><b>Custom meta</b>')


def _cmp_page_model():
    """The hand-built report's model with a CMP block: F1 (208 spreads, the top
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


def test_cmp_section_matrix_and_lazy_panel(node_run):
    import re
    model, cmp = _cmp_page_model()
    got = node_run({'op': 'calls', 'calls': [
        {'fn': 'renderReport', 'args': [model, GLANCE_CTX, ['loading', 'loading']]},
        {'fn': 'renderCmpPanel', 'args': [cmp, 2, True]},
        {'fn': 'cmpDefaultPair', 'args': [cmp]}]})
    assert all(g['ok'] for g in got), got
    html, panel, default = (g['value'] for g in got)
    # placement: after shared targets, before the matchup grid
    assert html.index('id="shared"') < html.index('<h3 id="cmp">') < html.index('<h3 id="mgrid">')
    sec = html[html.index('<h3 id="cmp">'):html.index('<h3 id="mgrid">')]
    # one square per ordered pair, row-major; top-200 class and number, all-spreads glyph raised where it differs
    cells = re.findall(r'<button type="button" class="cc (k-\w+)" data-cmp="(\d+)" aria-label="([^"]*)">'
                       r'<span aria-hidden="true">(.*?)</span></button>', sec)
    assert [int(c[1]) for c in cells] == list(range(9))
    assert [(c[0], re.sub(r'<[^>]+>', '|', c[3])) for c in cells] == [
        ('k-depends', '~|0|'), ('k-always', '+|~|'), ('k-depends', '~|100|'),
        ('k-never', '-|~|'), ('k-depends', '~|50|'), ('k-depends', '~|50|'),
        ('k-depends', '~|33|'), ('k-depends', '~|100|'), ('k-depends', '~|67|')]
    assert cells[6][2] == ("H vs F1, top 200 by stat product: H depends on IVs; 1 of H&#39;s top 3 spreads (33%) are above "
                           "rank 1 F1&#39;s pre-shadow attack (1 tie). All spreads: depends on IVs. Shows the distributions.")
    assert cells[1][2] == 'F1 vs F2, top 200 by stat product: F1 always first. All spreads: depends on IVs. Shows the distributions.'
    assert ('Top 200: always first 1, never first 1, depends on IVs 7; all spreads: 0, 0, 9 of 9 ordered pairs.') in sec
    assert 'raised glyph: the class over all spreads, where it differs' in sec
    assert 'Not shown, no export file: Z.' in sec and 'Not shown, no export file: Z, ' not in sec
    # the panel is in an aria-live region and starts with the default pair, the only SVG rendered
    assert default == 2 and '<div id="cmp-panel" class="cmp-panel" aria-live="polite">' in sec
    assert html.count('class="cmp-svg"') == 1 and '<b>F1 vs H</b>' in sec
    # the pair panel, rendered on demand: names, close control when pinned, stacked shared bins
    assert panel.startswith('<div class="cmp-head"><b>F1 vs H</b> <button type="button" class="cmp-close" data-cmp-close="1"')
    assert 'F1, row (filled, solid lines)' in panel and 'H, column (hatched, dashed lines)' in panel
    assert 'Strong shade: top 200 by stat product; light shade: all other spreads.' in panel
    assert '16 bins of 1.' in panel                       # 40..55: width 1, the same 16 bins for both
    L, bw = 46, (560 - 46 - 14) / 16
    rects = {}
    for x, y, h_, cls in re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="[\d.]+" height="([\d.]+)" class="([\w-]+)"',
                                   panel[panel.index('<svg class="cmp-svg"'):]):
        k = (float(x) - L - 0.5) / bw
        assert abs(k - round(k)) < 1e-6, (x, cls)          # every bar sits on the shared bin grid
        rects.setdefault(cls, []).append((round(k), float(y), float(h_)))
    assert sorted(b for b, _, _ in rects['sa-top']) == [10] and sorted(b for b, _, _ in rects['sa-rest']) == [0, 10]
    assert sorted(b for b, _, _ in rects['sb-top']) == [5, 10, 15] and 'sb-rest' not in rects
    assert sorted(b for b, _, _ in rects['sb-edge']) == [5, 10, 15]
    # bin 10 stacks F1's 200 top spreads under its 3 others: the rest bar sits directly on the top bar
    (_, ty, th), = [r for r in rects['sa-top'] if r[0] == 10]
    (_, ry, rh), = [r for r in rects['sa-rest'] if r[0] == 10]
    assert abs(ry + rh - ty) < 0.02 and abs(th / rh - 200 / 3) < 0.5
    for words in ('F1 rank 1 50', 'F1 default 40', 'H rank 1 45', 'H default 55'):
        assert words in panel, words
    text = re.sub(r'<[^>]+>', '', panel[panel.rindex('<p class="small">'):])
    assert text == ('All spreads: 203 of 208 F1 spreads out-prioritize rank 1 H (0 tie); F1: depends on IVs. '
                    'Top 200 by stat product: 200 of 200 F1 spreads out-prioritize rank 1 H (0 tie); F1: depends on IVs. '
                    'Rank 1 F1 vs rank 1 H: wins; PvPoke default F1 vs PvPoke default H: loses.')
    # the glossary entry
    assert '<dt>Charge-move priority between Pokemon</dt>' in html and 'independent of the simulated matchups' in html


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
        files.append({'header': {'format': 'pgdx-core', 'version': 1, 'league': 'great', 'cup': None,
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
