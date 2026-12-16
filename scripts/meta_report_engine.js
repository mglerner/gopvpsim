/* meta_report_engine.js -- the meta-report page's data layer (no DOM).
 *
 * (a) .pgdx decoder: a port of read_core / read_scores / unpack /
 *     compatibility_problems in scripts/meta_export.py, with the same checks
 *     and the same refusal messages (docs/meta_export_format.md is the spec).
 * (b) analysis: a port of scripts/meta_analysis.py; compileMetaReport returns
 *     the same data structure as meta_analysis.compile_meta_report.
 * (c) URL state: parseQuery / serializeQuery (docs/meta_report_page.md), the
 *     redesign's view keys parseView / serializeView / mapOldHash.
 * (d) pipeline: manifest -> CORE -> CAP pairs and damage steps -> report;
 *     SCORES on demand (loadFocalScores); the spread check.
 *
 * The page is split by concern; the builder inlines, in this order:
 * meta_report_engine.js (this file, namespace MR), meta_report_common.js
 * and the views meta_report_landing.js / _pair.js / _mine.js (namespace
 * MRV, string renderers), meta_report_app.js (the DOM controller, which
 * only starts when a document with the page's config block exists).
 * Everything here is pure and reachable from node: require() returns MR.
 * Tests: tests/test_meta_report_js.py.
 */
(function () {
  'use strict';
  const MR = {};

  // =================================================================== (a)
  const PREAMBLE = 20, TRAILER = 8, CONTAINER_VERSION = 1;
  // v2 (PLAN2 P5): strat-tier modes and their header fields; bumps with
  // meta_export.FORMAT_VERSION (tests/test_meta_export.py pins the two).
  const CORE_FORMAT = 'pgdx-core', SCORES_FORMAT = 'pgdx-scores', FORMAT_VERSION = 2;
  const WIN_SCORE = 500;
  const TIE = 0, WIN = 1, LOSS = 2, ESC = 3, SHIFT = 12, VMASK = 0xFFF, SAME = 0xFFFF;
  const ORDER_KEYS = [null, 'dah', 'adh', 'dha', 'hda', 'ahd'];
  const DTYPE_SIZE = { u8: 1, u16: 2, i16: 2, u32: 4, f64: 8 };
  const SPREAD_COLUMNS = [['atk_iv', 'u8'], ['def_iv', 'u8'], ['hp_iv', 'u8'], ['level_x2', 'u8'],
    ['cp', 'u16'], ['hp', 'u16'], ['atk', 'f64'], ['def', 'f64'], ['raw_atk', 'f64'],
    ['sp_rank', 'u16']];

  class PgdxError extends Error {
    constructor(message) { super(message); this.name = 'PgdxError'; }
  }
  MR.PgdxError = PgdxError;

  const CRC_TABLE = (function () {
    const t = new Uint32Array(256);
    for (let i = 0; i < 256; i++) {
      let c = i;
      for (let k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
      t[i] = c >>> 0;
    }
    return t;
  })();

  function crc32Update(crc, bytes) {
    let c = crc;
    for (let i = 0; i < bytes.length; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xFF] ^ (c >>> 8);
    return c;
  }
  function crc32(bytes) { return (crc32Update(0xFFFFFFFF, bytes) ^ 0xFFFFFFFF) >>> 0; }
  MR.crc32 = crc32;

  function adler32(bytes) {
    let a = 1, b = 0;
    for (let i = 0; i < bytes.length;) {
      const end = Math.min(i + 5552, bytes.length);
      for (; i < end; i++) { a += bytes[i]; b += a; }
      a %= 65521; b %= 65521;
    }
    return ((b * 65536) + a) >>> 0;
  }

  function u32(b, off) {
    return (b[off] | (b[off + 1] << 8) | (b[off + 2] << 16) | (b[off + 3] << 24)) >>> 0;
  }
  function ascii(b, a, n) { return String.fromCharCode.apply(null, b.subarray(a, a + n)); }
  function align8(x) { return x + ((8 - (x % 8)) % 8); }

  // Python repr / str of the JSON values the refusal messages print
  function pyStrRepr(s) {
    const q = (s.indexOf("'") >= 0 && s.indexOf('"') < 0) ? '"' : "'";
    let out = q;
    for (const ch of s) {
      if (ch === '\\') out += '\\\\';
      else if (ch === q) out += '\\' + ch;
      else if (ch === '\n') out += '\\n';
      else if (ch === '\r') out += '\\r';
      else if (ch === '\t') out += '\\t';
      else out += ch;
    }
    return out + q;
  }
  function pyRepr(v) {
    if (v === null || v === undefined) return 'None';
    if (typeof v === 'string') return pyStrRepr(v);
    if (typeof v === 'boolean') return v ? 'True' : 'False';
    return String(v);
  }
  function pyStr(v) { return typeof v === 'string' ? v : pyRepr(v); }
  function pyShape(shape) {
    return '(' + shape.join(', ') + (shape.length === 1 ? ',)' : ')');
  }

  /** Inflate one zlib stream. DecompressionStream does the work; the Adler-32
   *  trailer check makes "incomplete or has trailing bytes" deterministic
   *  across engines (a zlib stream that ends exactly at its stored length
   *  ends with the Adler-32 of its output). */
  async function inflate(stored, what) {
    let out;
    try {
      const s = new Blob([stored]).stream().pipeThrough(new DecompressionStream('deflate'));
      out = new Uint8Array(await new Response(s).arrayBuffer());
    } catch (e) {
      throw new PgdxError(`${what}: deflate stream corrupt (${e && e.message})`);
    }
    const L = stored.length;
    const tail = L >= 6 ? (((stored[L - 4] << 24) | (stored[L - 3] << 16) |
      (stored[L - 2] << 8) | stored[L - 1]) >>> 0) : -1;
    if (tail !== adler32(out)) {
      throw new PgdxError(`${what}: deflate stream incomplete or has trailing bytes`);
    }
    return out;
  }

  /** bytes -> {header, raw: {section name: Uint8Array}, hcrc}; meta_export.unpack. */
  async function unpack(buf) {
    if (!(buf instanceof Uint8Array)) buf = new Uint8Array(buf);
    const n = buf.length;
    if (n < PREAMBLE + TRAILER || ascii(buf, 0, 4) !== 'PGDX') {
      throw new PgdxError('not a .pgdx file (bad magic)');
    }
    if (ascii(buf, n - 4, 4) !== 'PEND' || u32(buf, n - 8) !== n) {
      throw new PgdxError('truncated or extended file (trailer / total length mismatch)');
    }
    const ver = u32(buf, 4), hs = u32(buf, 8), hr = u32(buf, 12), hcrc = u32(buf, 16);
    if (ver !== CONTAINER_VERSION) throw new PgdxError(`unsupported container version ${ver}`);
    if (PREAMBLE + hs > n - TRAILER) throw new PgdxError('header length runs past the end of the file');
    const hjson = await inflate(buf.subarray(PREAMBLE, PREAMBLE + hs), 'header');
    if (hjson.length !== hr || crc32(hjson) !== hcrc) {
      throw new PgdxError('header length / CRC32 mismatch');
    }
    let header;
    try {
      header = JSON.parse(new TextDecoder().decode(hjson));
    } catch (e) {
      throw new PgdxError(`header is not JSON (${e.message})`);
    }
    if (header === null || typeof header !== 'object' || Array.isArray(header)) {
      throw new PgdxError('header is not JSON (not an object)');
    }
    const data0 = align8(PREAMBLE + hs);
    const db = header.data_bytes === undefined ? -1 : header.data_bytes;
    if (data0 + db + TRAILER !== n) throw new PgdxError('data length does not match the file length');
    if (!Array.isArray(header.sections)) throw new PgdxError('header has no section table');
    const raw = {};
    for (const s of header.sections) {
      const a = data0 + s.offset, b = data0 + s.offset + s.stored_bytes;
      if (s.offset < 0 || b > n - TRAILER) throw new PgdxError(`section ${s.name}: out of bounds`);
      const r = await inflate(buf.subarray(a, b), `section ${s.name}`);
      if (r.length !== s.raw_bytes || crc32(r) !== s.crc32) {
        throw new PgdxError(`section ${s.name}: length / CRC32 mismatch`);
      }
      raw[s.name] = r;
    }
    // every byte outside the header stream and the section streams is zero padding
    const pads = [[PREAMBLE + hs, data0]];
    let pos = data0;
    const sorted = header.sections.slice().sort((x, y) => x.offset - y.offset);
    for (const s of sorted) {
      const a = data0 + s.offset;
      if (a > pos) pads.push([pos, a]);
      pos = Math.max(pos, a + s.stored_bytes);
    }
    pads.push([pos, n - TRAILER]);
    for (const [a, b] of pads) {
      for (let i = a; i < b; i++) {
        if (buf[i] !== 0) throw new PgdxError('non-zero padding bytes');
      }
    }
    return { header, raw, hcrc };
  }
  MR.unpack = unpack;

  function prod(a) { let p = 1; for (const x of a) p *= x; return p; }

  function typed(dtype, raw) {
    const n = raw.length / DTYPE_SIZE[dtype];
    const dv = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
    let out;
    switch (dtype) {
      case 'u8': return raw;
      case 'u16': out = new Uint16Array(n); for (let i = 0; i < n; i++) out[i] = dv.getUint16(2 * i, true); return out;
      case 'i16': out = new Int16Array(n); for (let i = 0; i < n; i++) out[i] = dv.getInt16(2 * i, true); return out;
      case 'u32': out = new Uint32Array(n); for (let i = 0; i < n; i++) out[i] = dv.getUint32(4 * i, true); return out;
      default: out = new Float64Array(n); for (let i = 0; i < n; i++) out[i] = dv.getFloat64(8 * i, true); return out;
    }
  }

  /** meta_export._array: a typed array (or, for 'bits', the packed rows). */
  function sectionArray(entry, raw) {
    const shape = entry.shape;
    if (entry.dtype === 'bits') {
      const rb = Math.ceil(shape[shape.length - 1] / 8);
      if (raw.length !== prod(shape.slice(0, -1)) * rb) {
        throw new PgdxError(`section ${entry.name}: bit array size mismatch`);
      }
      const tail = shape[shape.length - 1] % 8;
      if (tail) {                       // rows are padded with zero bits
        const pad = 0xFF >> tail;
        for (let j = rb - 1; j < raw.length; j += rb) {
          if (raw[j] & pad) throw new PgdxError(`section ${entry.name}: non-zero padding bits`);
        }
      }
      return { shape, bits: raw, rb };
    }
    if (!(entry.dtype in DTYPE_SIZE)) {
      throw new PgdxError(`section ${entry.name}: unknown dtype ${pyRepr(entry.dtype)}`);
    }
    if (raw.length !== prod(shape) * DTYPE_SIZE[entry.dtype]) {
      throw new PgdxError(`section ${entry.name}: shape mismatch`);
    }
    return { shape, data: typed(entry.dtype, raw) };
  }

  function checkFormat(h, fmt) {
    if (h.format !== fmt || h.version !== FORMAT_VERSION) {
      throw new PgdxError(`expected ${fmt} v${FORMAT_VERSION}, got ${pyStr(h.format)} v${pyStr(h.version)}`);
    }
  }

  function requireSections(raw, names) {
    const missing = names.filter(x => !(x in raw));
    if (missing.length) throw new PgdxError(`missing section(s): ${missing.join(', ')}`);
  }

  function shapeEq(a, b) { return a.length === b.length && a.every((x, i) => x === b[i]); }

  const POPCOUNT = (function () {
    const t = new Uint8Array(256);
    for (let i = 0; i < 256; i++) t[i] = (i & 1) + t[i >> 1];
    return t;
  })();

  /** Decode a CORE file. Returns {header, spreads: {column: typed array},
   *  bits: packed outcome rows, rb: bytes per row, refScores: Int16Array
   *  [ref][mode][opp][scen], headerCrc32}. */
  async function readCore(buf) {
    const { header: h, raw, hcrc } = await unpack(buf);
    checkFormat(h, CORE_FORMAT);
    requireSections(raw, SPREAD_COLUMNS.map(c => 'spread.' + c[0]).concat(['outcomes', 'ref_scores']));
    const A = {};
    for (const s of h.sections) A[s.name] = sectionArray(s, raw[s.name]);
    const n = h.n_spreads, M = h.n_modes, O = h.n_opponents, S = h.n_scenarios;
    const out = A.outcomes;
    if (!out.bits || !shapeEq(out.shape, [O, S, 2, M, n])) {
      throw new PgdxError(`outcomes shape ${pyShape(out.shape)} does not match the header`);
    }
    const rb = out.rb, bits = out.bits;
    for (let o = 0; o < O; o++) {
      for (let s = 0; s < S; s++) {
        for (let m = 0; m < M; m++) {
          const w = (((o * S + s) * 2 + 0) * M + m) * rb, nl = (((o * S + s) * 2 + 1) * M + m) * rb;
          for (let j = 0; j < rb; j++) {
            if (bits[w + j] & ~bits[nl + j]) {
              throw new PgdxError('win bit set where not-loss bit is clear');
            }
          }
        }
      }
    }
    const spreads = {};
    for (const [name] of SPREAD_COLUMNS) {
      const v = A['spread.' + name];
      if (!v.data || !shapeEq(v.shape, [n])) throw new PgdxError(`spread.${name} shape mismatch`);
      spreads[name] = v.data;
    }
    const R = A.ref_scores;
    if (!R.data || !shapeEq(R.shape, [h.references.length, M, O, S])) {
      throw new PgdxError('ref_scores shape does not match the header');
    }
    return { header: h, spreads, bits, rb, refScores: R.data, headerCrc32: hcrc };
  }
  MR.readCore = readCore;

  function rowOffset(core, plane, m, o, s) {
    const h = core.header;
    return (((o * h.n_scenarios + s) * 2 + plane) * h.n_modes + m) * core.rb;
  }
  function bitAt(bits, off, i) { return (bits[off + (i >> 3)] >> (7 - (i & 7))) & 1; }

  /** Outcome class (0 loss, 1 tie, 2 win) of spread i in (mode, opp, scen). */
  function outcomeAt(core, m, o, s, i) {
    return bitAt(core.bits, rowOffset(core, 0, m, o, s), i) + bitAt(core.bits, rowOffset(core, 1, m, o, s), i);
  }
  MR.outcomeAt = outcomeAt;

  /** All win / not-loss bits as Uint8Array [mode][opp][scen][spread] (tests). */
  function unpackPlanes(core) {
    const h = core.header, n = h.n_spreads;
    const win = new Uint8Array(h.n_modes * h.n_opponents * h.n_scenarios * n);
    const notloss = new Uint8Array(win.length);
    for (let m = 0; m < h.n_modes; m++) {
      for (let o = 0; o < h.n_opponents; o++) {
        for (let s = 0; s < h.n_scenarios; s++) {
          const base = ((m * h.n_opponents + o) * h.n_scenarios + s) * n;
          const w = rowOffset(core, 0, m, o, s), nl = rowOffset(core, 1, m, o, s);
          for (let i = 0; i < n; i++) {
            win[base + i] = bitAt(core.bits, w, i);
            notloss[base + i] = bitAt(core.bits, nl, i);
          }
        }
      }
    }
    return { win, notloss };
  }
  MR.unpackPlanes = unpackPlanes;

  /** The six spread permutations (format doc 'Orders'). */
  function spreadOrders(atk, def, hp) {
    const n = atk.length;
    const col = { a: atk, d: def, h: hp };
    const ident = new Int32Array(n);
    for (let i = 0; i < n; i++) ident[i] = i;
    const out = [ident];
    for (const k of ORDER_KEYS.slice(1)) {
      const x = col[k[0]], y = col[k[1]], z = col[k[2]];
      out.push(Int32Array.from(ident).sort((a, b) => (x[a] - x[b]) || (y[a] - y[b]) || (z[a] - z[b]) || (a - b)));
    }
    return out;
  }
  MR.spreadOrders = spreadOrders;

  function deepEqual(a, b) {
    if (a === b) return true;
    if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') return false;
    if (Array.isArray(a) !== Array.isArray(b)) return false;
    if (Array.isArray(a)) return a.length === b.length && a.every((x, i) => deepEqual(x, b[i]));
    const ka = Object.keys(a), kb = Object.keys(b);
    return ka.length === kb.length && ka.every(k => Object.prototype.hasOwnProperty.call(b, k) && deepEqual(a[k], b[k]));
  }

  const tick = () => new Promise(r => setTimeout(r, 0));

  /** A cooperative-yield helper (P6): `due()` is true once `budgetMs` has
   *  passed since the last yield; `pause()` hands the event loop back. */
  function makePauser(opts) {
    const budget = opts && opts.budgetMs !== undefined ? opts.budgetMs : 30;
    const yieldFn = (opts && opts.yieldFn) || tick;
    let t0 = Date.now();
    return { due: () => Date.now() - t0 >= budget,
      pause: async () => { await yieldFn(); t0 = Date.now(); } };
  }

  /** Decode a SCORES file against its decoded CORE (readCore output).
   *  Returns {header, scores: Int16Array [mode][opp][scen][spread]}.
   *  Yields to the event loop every opts.budgetMs (default 30) so a phone
   *  does not freeze; opts.yieldFn replaces the yield (tests). */
  async function readScores(buf, core, opts) {
    const P = makePauser(opts);
    const { header: h, raw } = await unpack(buf);
    checkFormat(h, SCORES_FORMAT);
    requireSections(raw, ['codes']);
    const ch = core.header;
    if (h.core_header_crc32 !== core.headerCrc32) {
      throw new PgdxError('SCORES file does not belong to this CORE file (core header CRC32)');
    }
    for (const k of ['slug', 'league', 'stamps', 'n_spreads', 'n_opponents', 'n_scenarios',
      'n_modes', 'modes', 'opponent_names', 'scenarios', 'moveset', 'level_cap']) {
      if (h[k] === undefined || !deepEqual(h[k], ch[k])) {
        throw new PgdxError(`SCORES / CORE header mismatch in ${pyRepr(k)}`);
      }
    }
    const n = h.n_spreads, M = h.n_modes, nO = h.n_opponents, nS = h.n_scenarios, C = nO * nS;
    const body = raw.codes;
    let off = 0;
    function take(nb) {
      if (off + nb > body.length) throw new PgdxError('codes section ends early');
      const a = body.subarray(off, off + nb);
      off += nb;
      return a;
    }
    const metas = [];
    for (let mi = 0; mi < M; mi++) {
      const kind = take(C), km1 = take(C);
      const po = new Int32Array(C + 1);
      for (let k = 0; k < C; k++) po[k + 1] = po[k] + km1[k] + 1;
      const pb = take(2 * po[C]);
      const pal = new Uint16Array(po[C]);
      for (let i = 0; i < pal.length; i++) pal[i] = pb[2 * i] | (pb[2 * i + 1] << 8);
      for (let k = 0; k < C; k++) {
        if ((kind[k] & 7) >= ORDER_KEYS.length || (kind[k] & 0xF0)) throw new PgdxError('invalid cell kind');
      }
      metas.push({ kind, km1, pal, po, cells: new Array(C) });
    }
    for (let k = 0; k < C; k++) {
      for (const mt of metas) if (mt.km1[k] > 0) mt.cells[k] = take(n);
    }
    if (off !== body.length) throw new PgdxError('codes section has trailing bytes');
    const sp = core.spreads;
    const orders = spreadOrders(sp.atk, sp.def, sp.hp);
    const OH = ch.modes.map(m => ch.opponents.map(o => o.by_iv_setting[m.opp_iv_setting].hp));
    const modeIx = {};
    ch.modes.forEach(m => { modeIx[m.name] = m.index; });
    const codesT = h.codes;
    if (!Array.isArray(codesT) || !codesT.every(c => c !== null && typeof c === 'object' && !Array.isArray(c) && 'ref' in c) ||
        !deepEqual(codesT.map(c => (c.mode === undefined ? null : c.mode)), ch.modes.map(m => m.name))) {
      throw new PgdxError('codes table does not follow the mode order');
    }
    for (const c of codesT) {
      if (c.ref !== null && (typeof c.ref !== 'string' || !Object.prototype.hasOwnProperty.call(modeIx, c.ref))) {
        throw new PgdxError(`codes table names an unknown mode ${pyRepr(c.ref)}`);
      }
    }
    const refs = codesT.map(c => (c.ref === null ? null : modeIx[c.ref]));
    if (refs.some((r, i) => r !== null && r >= i)) throw new PgdxError('a mode references a later mode');
    const referenced = new Set(refs.filter(r => r !== null));
    const keep = new Array(M);
    const FH = sp.hp;
    const scores = new Int16Array(M * C * n);
    for (let mi = 0; mi < M; mi++) {
      const { kind, km1, pal, po, cells } = metas[mi];
      const cd = new Uint16Array(C * n);
      for (let k = 0; k < C; k++) {
        if (P.due()) await P.pause();
        const K = km1[k] + 1, p0 = po[k], base = k * n;
        if (K === 1) { cd.fill(pal[p0], base, base + n); continue; }
        const t = cells[k], ord = orders[kind[k] & 7], delta = kind[k] & 8;
        let acc = 0;
        for (let j = 0; j < n; j++) {
          let v = t[j];
          if (delta) { acc = (acc + v) & 0xFF; v = acc; }
          if (v >= K) throw new PgdxError('palette index out of range');
          cd[base + ord[j]] = pal[p0 + v];
        }
      }
      if (refs[mi] !== null) {
        const rc = keep[refs[mi]];
        for (let i = 0; i < cd.length; i++) if (cd[i] === SAME) cd[i] = rc[i];
      }
      if (referenced.has(mi)) keep[mi] = cd;
      for (let k = 0; k < C; k++) {
        if (P.due()) await P.pause();
        const oh = OH[mi][Math.floor(k / nS)], base = k * n, sbase = (mi * C + k) * n;
        for (let i = 0; i < n; i++) {
          const code = cd[base + i], cls = code >> SHIFT, v = code & VMASK;
          let score;
          if (cls === ESC) score = v;
          else if (cls === TIE) {
            if (v !== 0) throw new PgdxError('invalid outcome code');
            score = WIN_SCORE;
          } else if (cls === WIN) score = Math.floor(500 * oh / oh + 500 * (FH[i] - v) / FH[i]);
          else if (cls === LOSS) score = Math.floor(500 * v / oh + 500 * 0 / FH[i]);
          else throw new PgdxError('invalid outcome code');
          scores[sbase + i] = score;
        }
      }
    }
    let c = 0xFFFFFFFF;
    const two = new Uint8Array(2);
    for (let i = 0; i < scores.length; i++) {
      if ((i & 0xFFFF) === 0 && P.due()) await P.pause();
      two[0] = scores[i] & 0xFF; two[1] = (scores[i] >> 8) & 0xFF;
      c = CRC_TABLE[(c ^ two[0]) & 0xFF] ^ (c >>> 8);
      c = CRC_TABLE[(c ^ two[1]) & 0xFF] ^ (c >>> 8);
    }
    if (((c ^ 0xFFFFFFFF) >>> 0) !== h.decoded_scores_crc32) throw new PgdxError('decoded scores CRC32 mismatch');
    for (let m = 0; m < M; m++) {
      for (let o = 0; o < nO; o++) {
        if (P.due()) await P.pause();
        for (let s = 0; s < nS; s++) {
          const w = rowOffset(core, 0, m, o, s), nl = rowOffset(core, 1, m, o, s);
          const sbase = ((m * nO + o) * nS + s) * n;
          for (let i = 0; i < n; i++) {
            const sc = scores[sbase + i];
            const cls = sc > WIN_SCORE ? 2 : (sc === WIN_SCORE ? 1 : 0);
            if (cls !== bitAt(core.bits, w, i) + bitAt(core.bits, nl, i)) {
              throw new PgdxError('decoded scores disagree with the CORE win/tie/loss planes');
            }
          }
        }
      }
    }
    return { header: h, scores };
  }
  MR.readScores = readScores;

  function canonicalJson(v) {
    if (Array.isArray(v)) return '[' + v.map(canonicalJson).join(',') + ']';
    if (v !== null && typeof v === 'object') {
      return '{' + Object.keys(v).sort().map(k => JSON.stringify(k) + ':' + canonicalJson(v[k])).join(',') + '}';
    }
    return JSON.stringify(v === undefined ? null : v);
  }

  /** meta_export.compatibility_problems: reasons headers must not be combined. */
  function compatibilityProblems(headers) {
    const probs = [];
    if (!headers.length) return probs;
    for (const h of headers) {
      if ((h.format !== CORE_FORMAT && h.format !== SCORES_FORMAT) || h.version !== FORMAT_VERSION) {
        probs.push(`${pyStr(h.slug)}: unsupported format ${pyStr(h.format)} v${pyStr(h.version)}`);
      }
    }
    for (const key of ['league', 'cup']) {
      const vals = Array.from(new Set(headers.map(h => pyRepr(h[key])))).sort();
      if (vals.length > 1) probs.push(`mixed ${key}: ${vals.join(', ')}`);
    }
    const st = new Map();
    for (const h of headers) {
      const t = [h.stamps.engine_hash, h.stamps.gamemaster_hash];
      st.set(JSON.stringify(t), t);
    }
    if (st.size > 1) {
      const list = Array.from(st.values()).sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 :
        a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0));
      probs.push('mixed bake stamps (engine, gamemaster): [' +
        list.map(t => `(${pyRepr(t[0])}, ${pyRepr(t[1])})`).join(', ') + ']');
    }
    const byName = new Map();
    for (const h of headers) {
      for (const o of (h.opponents || [])) {
        const sig = canonicalJson([o.moveset, o.by_iv_setting]);
        if (!byName.has(o.name)) byName.set(o.name, [sig, h.slug]);
        const prev = byName.get(o.name);
        if (prev[0] !== sig) {
          probs.push(`opponent ${pyRepr(o.name)} differs between ${pyStr(prev[1])} and ${pyStr(h.slug)}`);
          byName.set(o.name, [sig, h.slug]);
        }
      }
    }
    // a report shows one play (policy tier); it must be in every file
    const plays = headers.filter(h => h.modes && h.modes.length)
      .map(h => new Set(h.modes.map(m => m.policy || 'pvpoke')));
    if (plays.length && !Array.from(plays[0]).some(p => plays.every(x => x.has(p)))) {
      probs.push('no strategy (policy tier) is in every file');
    }
    return probs;
  }
  MR.compatibilityProblems = compatibilityProblems;

  // =================================================================== (b)
  const REPORT_FORMAT = 'pgdx-meta-report', REPORT_VERSION = 1;
  const STATS = ['atk', 'def', 'hp'];
  const STAT_COLUMN = { atk: 'raw_atk', def: 'def', hp: 'hp' };
  const ROBUST_MIN_PCT = 97;
  MR.STATS = STATS;
  MR.STAT_COLUMN = STAT_COLUMN;

  /** Integer-exact floor division for non-negative safe integers. */
  function idiv(a, b) { return (a - (a % b)) / b; }

  /** meta_analysis.display_pct: 100 * correct / n, half up, integer arithmetic. */
  function displayPct(correct, n, decimals) {
    if (decimals === undefined) decimals = 1;
    const scale = Math.pow(10, decimals);
    const q = idiv(2 * 100 * scale * correct + n, 2 * n);
    const whole = idiv(q, scale), frac = q % scale;
    return decimals ? `${whole}.${String(frac).padStart(decimals, '0')}` : String(whole);
  }
  /** meta_analysis.display_fixed: the exact binary value, half up (toFixed is exact). */
  function displayFixed(x, decimals) {
    return x.toFixed(decimals === undefined ? 2 : decimals);
  }
  MR.displayPct = displayPct;
  MR.displayFixed = displayFixed;

  function isContested(wins, n) { return 50 * wins >= n && 50 * wins <= 49 * n; }
  MR.isContested = isContested;

  /** One stat column sorted once: the stable argsort, the sorted values and
   *  the first index of every run of equal values (P6: the threshold search
   *  over a cell is then linear). */
  function sortedColumn(x) {
    const n = x.length;
    const order = new Int32Array(n);
    for (let i = 0; i < n; i++) order[i] = i;
    order.sort((a, b) => (x[a] - x[b]) || (a - b));
    const xs = new Float64Array(n);
    for (let j = 0; j < n; j++) xs[j] = x[order[j]];
    const st = [];
    for (let j = 0; j < n; j++) if (j === 0 || xs[j] !== xs[j - 1]) st.push(j);
    return { order, xs, starts: Int32Array.from(st), cw: new Int32Array(n + 1) };
  }

  /** meta_analysis.best_split over a pre-sorted column; win(i) gives spread
   *  i's win bit. Returns [correct, threshold, direction]. */
  function bestSplitSorted(col, win) {
    const { order, xs, starts, cw } = col;
    const n = order.length;
    for (let j = 0; j < n; j++) cw[j + 1] = cw[j] + win(order[j]);
    const tot = cw[n];
    let bge = -1, bt = 0;
    for (let k = 0; k < starts.length; k++) {
      const s = starts[k];
      const ge = (s - cw[s]) + (tot - cw[s]);
      if (ge > bge) { bge = ge; bt = xs[s]; }
    }
    let ble = -1, blt = 0;
    for (let k = 0; k < starts.length; k++) {
      const e = k + 1 < starts.length ? starts[k + 1] : n;
      const le = cw[e] + ((n - e) - (tot - cw[e]));
      if (le > ble) { ble = le; blt = xs[e - 1]; }
    }
    return ble > bge ? [ble, blt, -1] : [bge, bt, 1];
  }

  function bestSplit(x, wins) {
    return bestSplitSorted(sortedColumn(Float64Array.from(x)), i => (wins[i] ? 1 : 0));
  }
  MR.bestSplit = bestSplit;

  /** True when the attack rule is exactly 'outrank the opponent's attack'. */
  function cmpLabelSorted(col, threshold, direction, oppRawAtk) {
    const xs = col.xs;
    let lo = 0, hi = xs.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (xs[mid] > oppRawAtk) hi = mid; else lo = mid + 1; }
    return direction === 1 && lo < xs.length && threshold === xs[lo];
  }
  function cmpLabel(rawAtk, threshold, direction, oppRawAtk) {
    return cmpLabelSorted(sortedColumn(Float64Array.from(rawAtk)), threshold, direction, oppRawAtk);
  }
  MR.cmpLabel = cmpLabel;

  function prepFocal(core) {
    if (!core._prep) {
      const p = {};
      for (const s of STATS) p[s] = sortedColumn(core.spreads[STAT_COLUMN[s]]);
      core._prep = p;
    }
    return core._prep;
  }
  MR.prepFocal = prepFocal;

  function countBits(bits, off, rb) {
    let c = 0;
    for (let j = 0; j < rb; j++) c += POPCOUNT[bits[off + j]];
    return c;
  }

  function splitRecord(r, n) {
    return { correct: r[0], n, accuracy: r[0] / n, accuracy_display: displayPct(r[0], n),
      threshold: r[1], threshold_display: displayFixed(r[1]), direction: r[2] };
  }

  /** meta_analysis.analyze_cell. */
  function analyzeCell(core, mi, oi, si) {
    const h = core.header, n = h.n_spreads, mode = h.modes[mi];
    const wOff = rowOffset(core, 0, mi, oi, si), nlOff = rowOffset(core, 1, mi, oi, si);
    const nw = countBits(core.bits, wOff, core.rb);
    const refScores = {};
    h.references.forEach((r, ri) => {
      refScores[r.name] = r.row === null ? null :
        core.refScores[((ri * h.n_modes + mi) * h.n_opponents + oi) * h.n_scenarios + si];
    });
    const rec = { mode: mode.name, n, wins: nw, ties: countBits(core.bits, nlOff, core.rb) - nw,
      ref_scores: refScores, contested: isContested(nw, n) };
    if (rec.contested) {
      const prep = prepFocal(core), bits = core.bits;
      const win = i => (bits[wOff + (i >> 3)] >> (7 - (i & 7))) & 1;
      rec.splits = {};
      for (const s of STATS) rec.splits[s] = splitRecord(bestSplitSorted(prep[s], win), n);
      const opp = h.opponents[oi].by_iv_setting[mode.opp_iv_setting];
      const a = rec.splits.atk;
      rec.opp_raw_atk = opp.raw_atk;
      rec.cmp = cmpLabelSorted(prep.atk, a.threshold, a.direction, opp.raw_atk);
    }
    return rec;
  }
  MR.analyzeCell = analyzeCell;

  /** meta_analysis.robustness. */
  function robustness(cellModes, modes) {
    const out = [];
    for (const baits of [true, false]) {
      const pair = modes.filter(m => m.focal_baits === baits)
        .sort((x, y) => (x.opp_iv_setting < y.opp_iv_setting ? -1 : x.opp_iv_setting > y.opp_iv_setting ? 1 : 0));
      if (pair.length !== 2) continue;
      const a = cellModes[pair[0].name], b = cellModes[pair[1].name];
      if (!(a.contested && b.contested)) continue;
      for (const s of STATS) {
        const x = a.splits[s], y = b.splits[s];
        if (x.direction !== y.direction || 100 * x.correct < ROBUST_MIN_PCT * x.n ||
            100 * y.correct < ROBUST_MIN_PCT * y.n) continue;
        const rec = { focal_baits: baits, stat: s, direction: x.direction,
          modes: pair.map(m => m.name), thresholds: [x.threshold, y.threshold],
          correct: [x.correct, y.correct], n: x.n };
        if (s === 'atk') rec.cmp = ['both', 'one', 'none'][2 - ((a.cmp ? 1 : 0) + (b.cmp ? 1 : 0))];
        out.push(rec);
      }
    }
    return out;
  }
  MR.robustness = robustness;

  function focalName(h) { return h.species + (h.shadow ? ' (Shadow)' : ''); }

  // ---- the play (policy tier) a report is compiled on (PLAN2 4.1 / P5) ----
  // A v2 file lists PvPoke-play modes, then (on a both-tier dive) the
  // PoGoDives-strat modes. A report shows ONE play: robustness pairs exactly
  // two modes per bait flag, so the other tier's modes stay out.
  const PLAYS = ['pvpoke', 'pogodives'];
  const PLAY_STORE_KEY = 'pgd.play';      // the dive pages' key: one choice across the site
  MR.PLAYS = PLAYS;
  MR.PLAY_STORE_KEY = PLAY_STORE_KEY;
  /** meta_analysis.mode_policy. */
  function modePolicy(m) { return m.policy || 'pvpoke'; }
  MR.modePolicy = modePolicy;
  /** The mode name for (opponent-IV setting, focal baits, play), as
   *  deep_dive_rendering.compose_mode spells it. */
  function modeName(setting, baits, play) {
    return setting + (baits ? '' : ':nobait') + (play === 'pogodives' ? ':pogodives' : '');
  }
  MR.modeName = modeName;
  /** The plays every file carries (PLAYS order), the play a meta opens on
   *  (the strat when every file's analysis was on it, else PvPoke play) and
   *  `same`: both plays present and every file's tier_diff counts are 0 (the
   *  page then shows a sentence, not a switch). */
  function playInfo(cores) {
    const has = p => cores.length > 0 && cores.every(c => c.header.modes.some(m => modePolicy(m) === p));
    const plays = PLAYS.filter(has);
    const dflt = plays.indexOf('pogodives') >= 0 && cores.every(c => c.header.default_policy === 'pogodives')
      ? 'pogodives' : (plays.indexOf('pvpoke') >= 0 ? 'pvpoke' : plays[0] || 'pvpoke');
    const same = plays.length === 2 && cores.every(c =>
      Object.keys(c.header.tier_diff || {}).every(k => c.header.tier_diff[k].n.every(x => x === 0)));
    return { plays, dflt, same };
  }
  MR.playInfo = playInfo;
  function playFromUrl(s) {
    const m = String(s || '').match(/[?#&]play=([^&#]*)/);
    let v = null;
    // a malformed escape (a hand-edited link) is ignored
    if (m) { try { v = decodeURIComponent(m[1]); } catch (e) { v = null; } }
    return PLAYS.indexOf(v) >= 0 ? v : null;
  }
  /** The play asked for: `play=` in the query, else in the hash (the dive
   *  pages' form), else the stored choice, else dflt. Unknown values are
   *  ignored. */
  function playWanted(search, hash, stored, dflt) {
    return playFromUrl(search) || playFromUrl(hash) || (PLAYS.indexOf(stored) >= 0 ? stored : null) || dflt;
  }
  MR.playWanted = playWanted;
  /** The play a run shows: the wanted one when every file carries it and the
   *  plays differ, else the meta's default. */
  function pickPlay(info, want) {
    return !info.same && want && info.plays.indexOf(want) >= 0 ? want : info.dflt;
  }
  MR.pickPlay = pickPlay;

  /** compile_meta_report as a generator: yields after each (focal, opponent)
   *  so a caller can hand the event loop back; returns the report. */
  function* compileSteps(files, opponents, policy) {
    policy = policy || 'pvpoke';
    const headers = files.map(f => f.header);
    const probs = compatibilityProblems(headers);
    if (probs.length) throw new Error('incompatible export files: ' + probs.join('; '));
    const report = { format: REPORT_FORMAT, version: REPORT_VERSION,
      league: headers.length ? headers[0].league : null,
      stamps: headers.length ? headers[0].stamps : null,
      opponents: opponents.map(o => ({ name: o })),
      rules: { win: 'score > 500', contested: '50*wins >= n and 50*wins <= 49*n',
        robust_min_pct: ROBUST_MIN_PCT, stats: Object.assign({}, STAT_COLUMN) },
      focals: [] };
    for (const f of files) {
      const h = f.header, sp = f.spreads, name = focalName(h);
      const idx = new Map(h.opponent_names.map((o, i) => [o, i]));
      const refs = h.references.map(r => ({ name: r.name, ivs: r.ivs, row: r.row,
        sp_rank: r.row === null ? null : sp.sp_rank[r.row],
        raw_atk: r.row === null ? null : sp.raw_atk[r.row] }));
      const foc = { name, slug: h.slug,
        moveset_index: h.moveset.index, moveset_label: h.moveset.label,
        level_cap_variant: h.level_cap.variant, form_change: h.focal.form_change,
        references: refs, missing_opponents: opponents.filter(o => !idx.has(o)), cells: [] };
      for (const o of opponents) {
        if (!idx.has(o)) continue;
        const oi = idx.get(o);
        const caveat = h.focal.form_change || h.opponents[oi].form_change;
        h.scenarios.forEach((sc, si) => {
          const modes = {}, shown = h.modes.filter(m => modePolicy(m) === policy);
          for (const m of shown) modes[m.name] = analyzeCell(f, m.index, oi, si);
          foc.cells.push({ opponent: o, scenario: sc.label, form_change_caveat: caveat,
            modes, robust: robustness(modes, shown) });
        });
        yield;
      }
      report.focals.push(foc);
    }
    return report;
  }

  function compileMetaReport(files, opponents, policy) {
    const it = compileSteps(files, opponents, policy);
    for (;;) { const r = it.next(); if (r.done) return r.value; }
  }
  MR.compileMetaReport = compileMetaReport;

  // ---- charged attack priority pairs (meta_analysis.cmp_pairs) --------------
  // Pure stat arithmetic over the CORE spread tables, independent of every
  // simulated score: CAP goes to the higher pre-shadow attack, an exact tie
  // is random. Mirrors cmp_pairs exactly (parity-tested).
  const CMP_BIN_WIDTHS = [0.25, 0.5, 1.0, 2.0, 5.0, 10.0], CMP_MAX_BINS = 25;
  const CMP_TOP_N = 200;      // the "top spreads": this many lowest stat-product ranks

  function cmpOutcome(a, b) {
    if (a === null || b === null) return null;
    return a > b ? 'wins' : (a === b ? 'ties' : 'loses');
  }
  function arrMin(x) { let m = Infinity; for (const v of x) if (v < m) m = v; return m; }
  function arrMax(x) { let m = -Infinity; for (const v of x) if (v > m) m = v; return m; }

  function cmpBins(xa, xb) {
    const lo = Math.min(arrMin(xa), arrMin(xb)), hi = Math.max(arrMax(xa), arrMax(xb));
    const w = CMP_BIN_WIDTHS.find(w => (hi - lo) / w <= CMP_MAX_BINS) || CMP_BIN_WIDTHS[CMP_BIN_WIDTHS.length - 1];
    const k0 = Math.floor(lo / w), nb = Math.floor(hi / w) - k0 + 1;
    const count = x => { const c = new Array(nb).fill(0); for (const v of x) c[Math.floor(v / w) - k0]++; return c; };
    return { width: w, start: k0, n: nb, count };
  }

  function lowerBound(xs, v, strict) {     // count of xs < v (strict) or <= v
    let lo = 0, hi = xs.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (strict ? xs[m] < v : xs[m] <= v) lo = m + 1; else hi = m; }
    return lo;
  }

  function cmpStats(xa, xb, rb1, rbd) {
    const xbs = Float64Array.from(xb).sort();
    let first = 0, tie = 0;
    for (const v of xa) { const l = lowerBound(xbs, v, true); first += l; tie += lowerBound(xbs, v, false) - l; }
    const above = t => { if (t === null) return null; let k = 0; for (const v of xa) if (v > t) k++; return k; };
    const equal = t => { if (t === null) return null; let k = 0; for (const v of xa) if (v === t) k++; return k; };
    const cls = arrMin(xa) > arrMax(xb) ? 'always' : (arrMax(xa) < arrMin(xb) ? 'never' : 'depends');
    return { class: cls, n_pairs: xa.length * xb.length, pairs_first: first, pairs_tie: tie,
      above_b_rank1: above(rb1), tie_b_rank1: equal(rb1), above_b_default: above(rbd), tie_b_default: equal(rbd) };
  }

  /** CAP between every ordered pair of the files' Pokemon (first file per
   *  display name; attack does not depend on the moveset), all spreads and
   *  top vs top (the CMP_TOP_N lowest sp_rank, ties by row). */
  function cmpPairs(files) {
    const mons = [], seen = new Set();
    for (const f of files) {
      const h = f.header, name = focalName(h);
      if (seen.has(name)) continue;
      seen.add(name);
      const x = Array.from(f.spreads.raw_atk, Number), rank = f.spreads.sp_rank;
      const order = x.map((_, i) => i).sort((p, q) => (rank[p] - rank[q]) || (p - q));
      const top = order.slice(0, CMP_TOP_N).map(i => x[i]);
      const rows = new Map(h.references.map(r => [r.name, r.row]));
      const val = k => (rows.get(k) === undefined || rows.get(k) === null) ? null : x[rows.get(k)];
      mons.push({ info: { name, slug: h.slug, n: x.length, min: arrMin(x), max: arrMax(x),
        top_n: top.length, top_min: arrMin(top), top_max: arrMax(top),
        sp_rank_1: val('sp_rank_1'), pvpoke_default: val('pvpoke_default'),
        form_change: !!h.focal.form_change }, x, top });
    }
    const pairs = [];
    mons.forEach(({ info: A, x: xa, top: ta }, i) => {
      mons.forEach(({ info: B, x: xb, top: tb }, j) => {
        const bins = cmpBins(xa, xb), count = bins.count;
        delete bins.count;
        Object.assign(bins, { a: count(xa), b: count(xb), a_top: count(ta), b_top: count(tb) });
        pairs.push(Object.assign({ a: i, b: j }, cmpStats(xa, xb, B.sp_rank_1, B.pvpoke_default), {
          top: cmpStats(ta, tb, B.sp_rank_1, B.pvpoke_default),
          rank1_vs_rank1: cmpOutcome(A.sp_rank_1, B.sp_rank_1),
          default_vs_default: cmpOutcome(A.pvpoke_default, B.pvpoke_default),
          form_change: A.form_change || B.form_change, bins }));
      });
    });
    return { format: 'pgdx-cmp-pairs', version: 1, top_n: CMP_TOP_N, pokemon: mons.map(m => m.info), pairs };
  }
  MR.cmpPairs = cmpPairs;

  // ---- damage steps ---------------------------------------------------
  // Per-hit damage arithmetic, independent of every simulated score.
  // Mirrors meta_analysis.damage_steps exactly (parity-tested): damage =
  // floor(K * atk / def) + 1 with K = 0.5 * bonus * power * stab * eff * mega
  // in gopvpsim.moves.damage_constant's operand order (float multiplication
  // is not associative; do not reorder). Damage is monotone in the varied
  // stat, so each Pokemon's stat column is sorted once and every damage
  // value's run of spreads is found by binary search.
  const DAMAGE_VIEWS = {
    bulk: { varied: 'defender', stat: 'effective_def', stat_column: 'def' },
    break: { varied: 'attacker', stat: 'effective_atk', stat_column: 'atk' } };

  /** meta_analysis.form_change_status (see its docstring). */
  function formChangeStatus(flag, trigA, trigB, kind) {
    if (!flag) return null;
    if (trigA === 'battle_start' || trigB === 'battle_start' ||
        (kind === 'charged' && (trigA === 'activate_charged' || trigB === 'charged_move_damage'))) return 'not_dealt_at_start';
    return 'starting_form';
  }

  function parseMovesetLabel(label) {
    const parts = String(label).split(' / ');
    if (parts.length !== 2 || !parts[0] || !parts[1]) throw new Error(`moveset label "${label}" is not "FAST / CHARGED, ..."`);
    return [parts[0], parts[1].split(', ')];
  }

  /** Stat column sorted ascending (stable), with prefix counts of top spreads. */
  function sortedStat(x, top) {
    const n = x.length, o = new Int32Array(n);
    for (let i = 0; i < n; i++) o[i] = i;
    o.sort((p, q) => (x[p] - x[q]) || (p - q));
    const xs = new Float64Array(n), topc = new Int32Array(n + 1);
    for (let k = 0; k < n; k++) { xs[k] = x[o[k]]; topc[k + 1] = topc[k] + top[o[k]]; }
    return { xs, topc };
  }

  /** Damage runs over a sorted stat column; dmgAt(v) is the damage at stat v. */
  function damageRuns(col, dmgAt) {
    const xs = col.xs, n = xs.length;
    const rec = { damage: [], min_stat: [], n_all: [], n_top: [] };
    let i = 0;
    while (i < n) {
      const d = dmgAt(xs[i]);
      let lo = i + 1, hi = n;
      while (lo < hi) { const m = (lo + hi) >> 1; if (dmgAt(xs[m]) === d) lo = m + 1; else hi = m; }
      rec.damage.push(d); rec.min_stat.push(xs[i]);
      rec.n_all.push(lo - i); rec.n_top.push(col.topc[lo] - col.topc[i]);
      i = lo;
    }
    return rec;
  }

  /** Damage steps between every ordered pair of the cores' Pokemon (first
   *  file per display name). staticData: the page config's damageData
   *  (meta_analysis.damage_static_data). Pure; same output as
   *  meta_analysis.damage_steps. */
  function damageSteps(cores, staticData) {
    const SP = staticData.species, MV = staticData.moves, C = staticData.constants, EFF = staticData.effectiveness;
    const spOf = s => { if (!Object.prototype.hasOwnProperty.call(SP, s)) throw new Error(`no type data for "${s}"`); return SP[s]; };
    const mvOf = m => { if (!Object.prototype.hasOwnProperty.call(MV, m)) throw new Error(`no move data for "${m}"`); return MV[m]; };
    const opp = new Map();
    for (const f of cores) {
      for (const o of f.header.opponents) if (o.variant === null && !opp.has(o.name)) opp.set(o.name, o);
    }
    const mons = [], seen = new Set();
    for (const f of cores) {
      const h = f.header, name = focalName(h);
      if (seen.has(name)) continue;
      seen.add(name);
      const sp = f.spreads, n = sp.def.length, rank = sp.sp_rank;
      const order = Array.from({ length: n }, (_, i) => i).sort((p, q) => (rank[p] - rank[q]) || (p - q));
      const top = new Uint8Array(n);
      for (const i of order.slice(0, CMP_TOP_N)) top[i] = 1;
      const o = opp.get(name);
      const refs = new Map(h.references.map(r => [r.name, r.row]));
      const stats = o ? {} : null;
      if (o) for (const s of Object.keys(o.by_iv_setting)) stats[s] = { atk: o.by_iv_setting[s].atk, def: o.by_iv_setting[s].def };
      const info = { name, slug: h.slug, species: h.species, shadow: !!h.shadow,
        types: spOf(h.species).types.slice(), form_change: !!h.focal.form_change,
        n, top_n: Math.min(n, CMP_TOP_N), moveset: parseMovesetLabel(h.moveset.label),
        opponent_moveset: o && o.moveset ? o.moveset : null, opponent_stats: stats };
      const atk = Float64Array.from(sp.atk), def = Float64Array.from(sp.def);
      mons.push({ info, x: { atk, def }, sorted: { atk: sortedStat(atk, top), def: sortedStat(def, top) }, refs });
    }
    const entries = [];
    mons.forEach((PA, i) => {
      const A = PA.info, ml = spOf(A.species).mega_level;
      mons.forEach((PB, j) => {
        const B = PB.info;
        const views = [['bulk', A.opponent_moveset, A.opponent_stats, PB], ['break', A.moveset, B.opponent_stats, PA]];
        for (const [view, ms, fixed, V] of views) {
          if (ms === null || fixed === null) continue;
          const vw = DAMAGE_VIEWS[view], colName = vw.stat_column, x = V.x[colName], col = V.sorted[colName];
          for (const mid of [ms[0]].concat(ms[1])) {
            const mv = mvOf(mid);
            let eff = 1.0;
            for (const t of B.types) eff *= EFF[mv.type][t];
            const stab = A.types.indexOf(mv.type) >= 0;
            const mm = (ml !== null && mv.mega_move) ? C.mega_bonus[ml - 1] : 1.0;
            const K = 0.5 * C.bonus * mv.power * (stab ? C.stab : 1.0) * eff * mm;
            const e = { view, attacker: i, defender: j, move: mid, kind: mv.kind, turns: mv.turns, type: mv.type,
              power: mv.power, stab, effectiveness: eff, stat: vw.stat, stat_column: colName, varied: vw.varied,
              form_change: A.form_change || B.form_change,
              form_change_status: formChangeStatus(A.form_change || B.form_change, spOf(A.species).form_change_trigger,
                spOf(B.species).form_change_trigger, mv.kind),
              by_setting: {} };
            for (const s of Object.keys(fixed)) {
              const fs = view === 'bulk' ? fixed[s].atk : fixed[s].def;
              const dmgAt = view === 'bulk' ? (v => Math.floor(K * fs / v) + 1) : (v => Math.floor(K * v / fs) + 1);
              const rec = Object.assign({ fixed_stat: fs }, damageRuns(col, dmgAt));
              for (const k of ['sp_rank_1', 'pvpoke_default']) {
                const r = V.refs.get(k);
                rec[k] = (r === undefined || r === null) ? null : dmgAt(x[r]);
              }
              e.by_setting[s] = rec;
            }
            entries.push(e);
          }
        }
      });
    });
    return { format: 'pgdx-damage-steps', version: 1, top_n: CMP_TOP_N, views: JSON.parse(JSON.stringify(DAMAGE_VIEWS)),
      pokemon: mons.map(m => m.info), entries };
  }
  MR.damageSteps = damageSteps;
  MR.parseMovesetLabel = parseMovesetLabel;
  MR.formChangeStatus = formChangeStatus;

  /** compileMetaReport, yielding to the event loop every ~budgetMs (P6). */
  async function compileMetaReportAsync(files, opponents, budgetMs, isStale, policy) {
    const it = compileSteps(files, opponents, policy);
    let t0 = Date.now();
    for (;;) {
      const r = it.next();
      if (r.done) return r.value;
      if (Date.now() - t0 >= (budgetMs || 30)) {
        await tick();
        if (isStale && isStale()) return null;
        t0 = Date.now();
      }
    }
  }
  MR.compileMetaReportAsync = compileMetaReportAsync;

  // =================================================================== (c)
  const LEAGUES = ['great', 'ultra', 'master'];
  MR.LEAGUES = LEAGUES;
  const TOKEN_RE = /^([^,:]+?)(?::m(\d+))?$/;

  /** 'Corsola (Galarian)', false -> 'corsola_galarian' (meta_export.state_slug
   *  without the league token, lower-cased). */
  function monIdFromSpecies(species, shadow) {
    return (species.split(' ').join('_').replace(/[()]/g, '') + (shadow ? '_shadow' : '')).toLowerCase();
  }
  /** 'Quagsire_great_shadow', 'great' -> 'quagsire_shadow'; a cup file's
   *  slug carries the cup after the league: 'Hydreigon_great_euic2027_shadow',
   *  'great', 'euic2027' -> 'hydreigon_shadow'. */
  function monIdFromSlug(slug, league, cup) {
    const t = slug.split('_');
    const i = t.lastIndexOf(league);
    if (i < 0) return null;
    if (cup && t[i + 1] !== cup) return null;
    t.splice(i, cup ? 2 : 1);
    return t.join('_').toLowerCase();
  }
  /** The key one set of comparable files is indexed under: a league, or a
   *  limited cup of it ('great/euic2027'). */
  function scopeKey(league, cup) { return cup ? `${league}/${cup}` : league; }
  MR.scopeKey = scopeKey;
  function monKey(id, moveset) { return moveset ? `${id}:m${moveset}` : id; }
  MR.monIdFromSpecies = monIdFromSpecies;
  MR.monIdFromSlug = monIdFromSlug;
  MR.monKey = monKey;

  function parseMonToken(token) {
    const t = token.trim();
    if (!t) return { token, id: null, moveset: null, error: 'empty mon id' };
    const m = TOKEN_RE.exec(t);
    if (!m) return { token, id: null, moveset: null, error: `"${t}" is not a valid mon id` };
    return { token, id: m[1].toLowerCase(), moveset: m[2] === undefined ? 0 : parseInt(m[2], 10), error: null };
  }

  /** '?meta=id' or '?league=..[&cup=..]&mons=..' -> state; never drops a
   *  mon. A 'usage' parameter (old links) is ignored. */
  function parseQuery(search) {
    const q = new URLSearchParams(search || '');
    const out = { meta: null, league: null, cup: null, mons: [], errors: [] };
    if (q.has('meta')) { out.meta = q.get('meta'); return out; }
    const lg = q.get('league');
    if (lg !== null) {
      if (LEAGUES.indexOf(lg) >= 0) out.league = lg;
      else out.errors.push(`unknown league "${lg}"`);
    }
    const cup = q.get('cup');
    if (cup !== null) {
      if (/^[a-z0-9]+$/.test(cup)) out.cup = cup;
      else out.errors.push(`unknown cup "${cup}"`);
    }
    const ms = q.get('mons');
    if (ms) out.mons = ms.split(',').map(parseMonToken);
    return out;
  }
  MR.parseQuery = parseQuery;

  /** Inverse of parseQuery (for a state parseQuery produced or the picker built). */
  function serializeQuery(state) {
    if (state.meta) return '?meta=' + encodeURIComponent(state.meta);
    const parts = [];
    if (state.league) parts.push('league=' + encodeURIComponent(state.league));
    if (state.cup) parts.push('cup=' + encodeURIComponent(state.cup));
    const mons = state.mons || [];
    if (mons.length) {
      parts.push('mons=' + mons.map(m => (m.error ? encodeURIComponent(m.token)
        : encodeURIComponent(m.id) + (m.moveset ? ':m' + m.moveset : ''))).join(','));
    }
    return '?' + parts.join('&');
  }
  MR.serializeQuery = serializeQuery;

  /** dive_registry.dive_slug (+ SLUG_EXCEPTIONS, passed in by the builder);
   *  with a cup, dive_registry.cup_dive_slug ('<species>-<cup>-cup'). */
  function diveSlug(species, league, shadow, exceptions, cup) {
    const key = `${species}|${league}|${shadow ? 1 : 0}`;
    if (!cup && exceptions && Object.prototype.hasOwnProperty.call(exceptions, key)) return exceptions[key];
    const m = /^(.*?)\s*\((Alolan|Galarian|Hisuian|Paldean)\)$/.exec(species);
    let name = m ? `${m[2]} ${m[1]}` : species;
    if (shadow) name = 'Shadow ' + name;
    const base = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
    return cup ? `${base}-${cup}-cup` : `${base}-${league}-league`;
  }
  MR.diveSlug = diveSlug;

  // =================================================================== (d)
  // ---- pipeline (pure; fetchers injected so node can drive it) ----------

  /** Index a manifest: {scopeKey: {monKey: {id, moveset, species, shadow,
   *  core, scores}}}; default level-cap variant only. A limited cup's files
   *  are their own scope, apart from the plain league dives. */
  function indexManifest(manifest) {
    if (!manifest || manifest.format !== 'pgdx-manifest' || manifest.version !== FORMAT_VERSION) {
      throw new Error(`manifest.json is not a pgdx-manifest v${FORMAT_VERSION}`);
    }
    const idx = {};
    const byFile = new Map(manifest.files.map(f => [f.file, f]));
    for (const f of manifest.files) {
      if (f.kind !== 'core' || f.variant !== 'default') continue;
      const id = monIdFromSlug(f.slug, f.league, f.cup);
      if (id === null) continue;
      const key = monKey(id, f.moveset_index), sk = scopeKey(f.league, f.cup);
      (idx[sk] = idx[sk] || {})[key] = { key, id, moveset: f.moveset_index,
        species: f.species, shadow: f.shadow, label: f.moveset_label, core: f, scores: null };
    }
    for (const f of manifest.files) {
      if (f.kind !== 'scores') continue;
      const c = byFile.get(f.core_file);
      if (!c || c.kind !== 'core' || c.variant !== 'default') continue;
      const id = monIdFromSlug(c.slug, c.league, c.cup), sk = scopeKey(c.league, c.cup);
      const e = idx[sk] && idx[sk][monKey(id, c.moveset_index)];
      if (e) e.scores = f;
    }
    return idx;
  }
  MR.indexManifest = indexManifest;

  /** A page session: decoded CORE files cached by file name. SCORES are
   *  never held whole: loadScores returns only the cells the report lists,
   *  and runMeta keeps those in its own model (model.scores), so a run that
   *  went stale cannot overwrite the current run's cells. */
  function createSession(opts) {
    const fetchBytes = opts.fetchBytes, fetchJson = opts.fetchJson;
    const dataPath = opts.dataPath === undefined ? 'data/' : opts.dataPath;
    const S = { manifest: null, index: null, cores: new Map(), damageData: opts.damageData || null };

    S.loadManifest = async function () {
      S.manifest = await fetchJson(dataPath + 'manifest.json');
      S.index = indexManifest(S.manifest);
      return S.index;
    };

    S.leagueMons = function (league, cup) {
      const ix = (S.index && S.index[scopeKey(league, cup)]) || {};
      return Object.keys(ix).sort().map(k => ix[k]);
    };

    /** Resolve parsed mons; each gets entry (a focal file) or an error. */
    S.resolve = function (league, mons, cup) {
      const ix = (S.index && S.index[scopeKey(league, cup)]) || {};
      return mons.map(m => {
        if (m.error) return Object.assign({}, m, { entry: null });
        const e = ix[monKey(m.id, m.moveset)] || null;
        let note = null;
        if (!e) {
          note = ix[monKey(m.id, 0)] ? `no moveset m${m.moveset} in the export for "${m.id}"`
            : `no export file for "${m.id}" in ${cup ? `the ${cup} cup` : `${league} league`}`;
        }
        return Object.assign({}, m, { entry: e, note });
      });
    };

    S.loadCore = async function (entry) {
      const f = entry.core;
      if (S.cores.has(f.file)) return S.cores.get(f.file);
      const bytes = await fetchBytes(dataPath + f.file);
      if (bytes.length !== f.bytes) throw new Error(`${f.file}: ${bytes.length} bytes, manifest says ${f.bytes} (stale data; reload)`);
      const core = await readCore(bytes);
      if (core.headerCrc32 !== f.header_crc32) throw new Error(`${f.file}: header CRC32 does not match the manifest (stale data; reload)`);
      S.cores.set(f.file, core);
      return core;
    };

    /** Drop decoded files not used by the current meta. */
    S.prune = function (files) {
      const keep = new Set(files);
      for (const k of Array.from(S.cores.keys())) if (!keep.has(k)) S.cores.delete(k);
    };

    /** Decode a SCORES file and keep only `cells` ([[mode, opp, scen], ...]):
     *  {cellKey: Int16Array(n)}. The full decode is dropped right after. */
    S.loadScores = async function (entry, core, cells) {
      const f = entry.scores;
      if (!f) throw new Error('no SCORES file in the manifest');
      const bytes = await fetchBytes(dataPath + f.file);
      if (bytes.length !== f.bytes) throw new Error(`${f.file}: ${bytes.length} bytes, manifest says ${f.bytes} (stale data; reload)`);
      const dec = await readScores(bytes, core, opts.scoresOpts);
      const h = core.header, n = h.n_spreads, out = {};
      for (const [m, o, s] of cells) {
        const a = ((m * h.n_opponents + o) * h.n_scenarios + s) * n;
        out[`${m}|${o}|${s}`] = dec.scores.slice(a, a + n);
      }
      return out;
    };
    return S;
  }
  MR.createSession = createSession;

  /** Opponent display name for a meta mon: from its focal file, else from
   *  any loaded CORE's opponent table (variant-free entries only). */
  function opponentNameFor(mon, cores) {
    if (mon.entry) return mon.entry.species + (mon.entry.shadow ? ' (Shadow)' : '');
    for (const c of cores) {
      for (const o of c.header.opponents) {
        if (o.variant === null && monIdFromSpecies(o.species, o.shadow) === mon.id) return o.name;
      }
    }
    return null;
  }

  /** Cells the per-focal table lists: [[mode index, opp index, scen index]]. */
  function listedCells(focal, core) {
    const h = core.header, out = [], seen = new Set();
    const oi = new Map(h.opponent_names.map((o, i) => [o, i]));
    const si = new Map(h.scenarios.map((s, i) => [s.label, i]));
    const mi = new Map(h.modes.map(m => [m.name, m.index]));
    for (const c of focal.cells) {
      for (const r of c.robust) {
        for (const mname of r.modes) {
          const k = [mi.get(mname), oi.get(c.opponent), si.get(c.scenario)];
          if (!seen.has(k.join('|'))) { seen.add(k.join('|')); out.push(k); }
        }
      }
    }
    return out;
  }
  MR.listedCells = listedCells;

  /** The whole pipeline for one meta (used by the page and by node):
   *  resolve -> CORE files -> compatibility -> CAP pairs and damage steps
   *  (CORE-only) -> report. Callbacks: onCores(model), onPairs(model) (cmp and
   *  damage set, report not yet), onReport(model), isStale(); hooks.play is
   *  the play asked for (model.play is the one shown, pickPlay). SCORES files
   *  load only on demand (loadFocalScores). Returns the model (null when stale). */
  async function runMeta(session, meta, hooks) {
    hooks = hooks || {};
    const stale = hooks.isStale || (() => false);
    const model = { league: meta.league, cup: meta.cup || null,
      mons: session.resolve(meta.league, meta.mons, meta.cup || null),
      errors: (meta.errors || []).slice(), refusal: null, report: null, files: [], scores: [] };
    const withFile = model.mons.filter(m => m.entry);
    const seenFile = new Set();
    await Promise.all(withFile.map(async m => {
      try { m.core = await session.loadCore(m.entry); } catch (e) { m.loadError = e.message; }
    }));
    if (stale()) return null;
    const cores = [];
    for (const m of withFile) {
      if (m.core && !seenFile.has(m.entry.core.file)) { seenFile.add(m.entry.core.file); cores.push(m.core); }
    }
    session.prune(Array.from(seenFile));
    // names, opponent-only mons and unknown ids
    const seenName = new Set();
    for (const m of model.mons) {
      if (m.error) continue;
      m.name = m.loadError ? null : opponentNameFor(m, cores);
      if (!m.name && m.entry && m.loadError) m.name = m.entry.species + (m.entry.shadow ? ' (Shadow)' : '');
      if (!m.name) m.unknown = true;
      else if (seenName.has(m.name) && !m.entry) m.duplicate = true;
      if (m.name) seenName.add(m.name);
    }
    // list order throughout: opponents and focals as the meta lists them
    const names = Array.from(seenName);
    const focalMons = withFile.filter(m => m.core);
    const files = [];
    const fileSeen = new Set();
    for (const m of focalMons) {
      if (!fileSeen.has(m.entry.core.file)) { fileSeen.add(m.entry.core.file); files.push(m); }
    }
    model.files = files;
    model.opponents = names;
    model.isStale = stale;
    model.playInfo = playInfo(files.map(m => m.core));
    model.play = pickPlay(model.playInfo, hooks.play);
    if (hooks.onCores) hooks.onCores(model);
    const probs = compatibilityProblems(files.map(m => m.core.header));
    if (probs.length) { model.refusal = probs; if (hooks.onReport) hooks.onReport(model); return model; }
    if (files.length) {
      model.cmp = cmpPairs(files.map(m => m.core));
      // damage steps need the page's static move / type table (config damageData)
      model.damage = null;
      if (session.damageData) {
        try { model.damage = damageSteps(files.map(m => m.core), session.damageData); } catch (e) { model.damageError = e.message; }
      }
      if (hooks.onPairs) hooks.onPairs(model);
      if (stale()) return null;
      model.report = await compileMetaReportAsync(files.map(m => m.core), names, 30, stale, model.play);
      if (model.report === null || stale()) return null;
    }
    if (hooks.onReport) hooks.onReport(model);
    return model;
  }
  MR.runMeta = runMeta;

  /** One focal's SCORES file, on demand: decodes it and keeps the cells its
   *  robust rows list ({cellKey: Int16Array}). Stored in model.scores[fi] and
   *  returned only while `model` is still current (model.isStale, set by
   *  runMeta); a run that went stale gets null and its model is not touched. */
  async function loadFocalScores(session, model, fi) {
    const m = model.files[fi];
    const cells = listedCells(model.report.focals[fi], m.core);
    const got = await session.loadScores(m.entry, m.core, cells);
    if (model.isStale && model.isStale()) return null;
    model.scores[fi] = got;
    return got;
  }
  MR.loadFocalScores = loadFocalScores;

  /** Row of an IV triple in a focal's spread table, or -1. */
  function findSpread(core, a, d, s) {
    const sp = core.spreads;
    for (let i = 0; i < sp.atk_iv.length; i++) {
      if (sp.atk_iv[i] === a && sp.def_iv[i] === d && sp.hp_iv[i] === s) return i;
    }
    return -1;
  }
  MR.findSpread = findSpread;

  /** "check a spread": for every listed robust row, the spread's exact score
   *  under both modes beside SP rank 1's (from the CORE reference scores). */
  function checkSpread(focal, core, retained, ivs) {
    const row = findSpread(core, ivs[0], ivs[1], ivs[2]);
    if (row < 0) return { row: -1, rows: [], ivs: ivs.slice(0, 3) };
    const h = core.header;
    const oi = new Map(h.opponent_names.map((o, i) => [o, i]));
    const si = new Map(h.scenarios.map((s, i) => [s.label, i]));
    const mi = new Map(h.modes.map(m => [m.name, m.index]));
    const rows = [];
    for (const c of focal.cells) {
      for (const r of c.robust) {
        rows.push({ cell: c, rec: r, scores: r.modes.map(mn => {
          const k = `${mi.get(mn)}|${oi.get(c.opponent)}|${si.get(c.scenario)}`;
          return retained[k][row];
        }), rank1: r.modes.map(mn => c.modes[mn].ref_scores.sp_rank_1) });
      }
    }
    return { row, rows, sp_rank: core.spreads.sp_rank[row], ivs: ivs.slice(0, 3) };
  }
  MR.checkSpread = checkSpread;

  /** checkSpread for focal fi of a runMeta model, from that run's own
   *  retained cells (null until its SCORES file has landed). */
  function checkModelSpread(model, fi, ivs) {
    if (!model.scores[fi]) return null;
    return checkSpread(model.report.focals[fi], model.files[fi].core, model.scores[fi], ivs);
  }
  MR.checkModelSpread = checkModelSpread;

  /** The check-a-spread box's three input strings -> [atk, def, hp] IVs, or
   *  null unless each is a whole number 0-15 (an empty box is not 0). */
  function parseIvInputs(values) {
    if (values.length !== 3) return null;
    const ivs = values.map(v => (String(v).trim() === '' ? NaN : Number(v)));
    return ivs.every(v => Number.isInteger(v) && v >= 0 && v <= 15) ? ivs : null;
  }
  MR.parseIvInputs = parseIvInputs;

  // ---- views over a compiled report (pure; used by the renderers) -------
  function countAtLeast(col, t) {
    let c = 0;
    for (let i = 0; i < col.length; i++) if (col[i] >= t) c++;
    return c;
  }

  /** What a detail row shows besides its focal-baits flag: direction,
   *  thresholds, CAP label and, per mode, wins / n and every reference score. */
  function rowSignature(c, r) {
    return JSON.stringify([r.direction, r.thresholds, r.cmp === undefined ? null : r.cmp,
      r.modes.map(m => [c.modes[m].wins, c.modes[m].n, c.modes[m].ref_scores])]);
  }

  /** One focal's robust rows in report order, with each focal-baits yes / no
   *  pair of the same cell and stat merged into one row when everything the
   *  row shows is identical: [{cell, rec, baits: true | false | null}], null
   *  meaning "bait or no bait" (the rec is the baiting one). */
  function focalRows(foc) {
    const out = [];
    for (const c of foc.cells) {
      const used = new Set();
      c.robust.forEach((r, i) => {
        if (used.has(i)) return;
        const sig = rowSignature(c, r);
        const j = c.robust.findIndex((q, k) => k > i && !used.has(k) && q.stat === r.stat &&
          q.focal_baits !== r.focal_baits && rowSignature(c, q) === sig);
        if (j >= 0) used.add(j);
        out.push({ cell: c, rec: r, baits: j >= 0 ? null : r.focal_baits });
      });
    }
    return out;
  }
  MR.focalRows = focalRows;

  /** CAP-labeled robust attack thresholds, by opponent. Unused by the page
   *  since the redesign (its table was dropped); kept as an analysis view. */
  function attackTargets(model) {
    const byOpp = new Map();
    model.report.focals.forEach((foc, fi) => {
      const core = model.files[fi].core;
      const groups = new Map();
      for (const { cell: c, rec: r, baits } of focalRows(foc)) {
        if (r.stat !== 'atk' || r.cmp === 'none') continue;
        const key = [c.opponent, baits, r.thresholds[0], r.thresholds[1], r.cmp].join('|');
        if (!groups.has(key)) {
          const rank1 = foc.references.find(x => x.name === 'sp_rank_1');
          groups.set(key, { opponent: c.opponent, focal: foc.name, focalIndex: fi, baits,
            thresholds: r.thresholds, cmp: r.cmp, scenarios: [], caveat: c.form_change_caveat,
            oppAtk: r.modes.map(mn => c.modes[mn].opp_raw_atk),
            clear: r.thresholds.map(t => countAtLeast(core.spreads.raw_atk, t)), n: r.n,
            rank1: r.thresholds.map(t => (rank1 && rank1.raw_atk !== null ? rank1.raw_atk >= t : null)) });
        }
        groups.get(key).scenarios.push(c.scenario);
      }
      for (const g of groups.values()) {
        if (!byOpp.has(g.opponent)) byOpp.set(g.opponent, []);
        byOpp.get(g.opponent).push(g);
      }
    });
    return model.opponents.filter(o => byOpp.has(o)).map(o => ({ opponent: o, rows: byOpp.get(o) }));
  }
  MR.attackTargets = attackTargets;

  // ---- at a glance: one pure summary over the compiled report ----------
  const SCEN_RE = /^(\d+)v(\d+)$/;

  function outcomeOf(s) {
    if (s === null || s === undefined) return null;
    return s > WIN_SCORE ? 'win' : (s === WIN_SCORE ? 'tie' : 'loss');
  }
  /** SP rank 1's result in a robust row's two modes, [PvPoke IVs, rank 1 IVs]. */
  function rank1Outcomes(c, r) { return r.modes.map(m => outcomeOf(c.modes[m].ref_scores.sp_rank_1)); }
  function rank1Class(o) {
    if (o.some(x => x === null)) return 'na';
    return o[0] === o[1] ? o[0] : 'depends';
  }
  /** Class of one (focal, opponent, scenario) cell: 'none' (no robust row),
   *  else SP rank 1's result in the modes its robust rows use: 'win' /
   *  'loss' / 'tie' (the same under both opponent-IV settings), 'depends'
   *  (the settings differ), 'bait' (the focal-baits yes and no rows differ),
   *  'na' (rank 1 is not in the export). */
  function cellClass(c) {
    if (!c.robust.length) return 'none';
    const os = c.robust.map(r => rank1Outcomes(c, r));
    if (os.some(o => o.some(x => x === null))) return 'na';
    if (new Set(os.map(o => o.join('|'))).size > 1) return 'bait';
    return rank1Class(os[0]);
  }
  function fracLess(a, b) { return a[0] * b[1] < b[0] * a[1]; }
  function addOnce(list, x) { if (list.indexOf(x) < 0) list.push(x); }

  /** The at-a-glance numbers, a pure view over a compiled report (no DOM, no
   *  new analysis): headline counts, the focal x opponent grid of 3x3
   *  shield-scenario classes, the merged findings (rows of focalRows, i.e.
   *  identical bait pairs merged, then merged across scenarios and baiting
   *  when opponent, stat, rule, thresholds and rank 1 results agree; flag
   *  ``highlight`` when SP rank 1 loses under both settings), sorted by
   *  focal in list order, then highlighted first, then by the lowest share
   *  of winning spreads; and
   *  the shared attack targets (opponents that two or more differently named
   *  focals must out-attack). */
  function summarizeReport(report) {
    const opps = report.opponents.map(o => o.name);
    const oppIx = new Map(opps.map((o, i) => [o, i]));
    const head = { focals: report.focals.length, opponents: opps.length, scenarios: 9,
      possible: report.focals.length * opps.length * 9, simulated: 0, not_simulated_pairs: 0,
      decided: 0, cmp: 0, rank1_loses: 0 };
    const counts = { win: 0, loss: 0, tie: 0, depends: 0, bait: 0, na: 0, none: 0, nosim: 0 };
    const grid = [], findings = [], shared = new Map();
    report.focals.forEach((foc, fi) => {
      const byOpp = new Map();
      for (const c of foc.cells) {
        if (!byOpp.has(c.opponent)) byOpp.set(c.opponent, new Array(9).fill('nosim'));
        const m = SCEN_RE.exec(c.scenario);
        if (!m || +m[1] > 2 || +m[2] > 2) throw new Error(`shield scenario "${c.scenario}" does not fit the 3x3 grid`);
        const cl = cellClass(c);
        byOpp.get(c.opponent)[3 * +m[1] + +m[2]] = cl;
        head.simulated++;
        if (cl !== 'none') {
          head.decided++;
          if (c.robust.some(r => r.stat === 'atk' && r.cmp !== 'none')) head.cmp++;
          if (cl === 'loss') head.rank1_loses++;
        }
      }
      head.not_simulated_pairs += foc.missing_opponents.length;
      const row = { focal: foc.name, cells: opps.map(o => ({ opponent: o, simulated: byOpp.has(o),
        classes: byOpp.get(o) || new Array(9).fill('nosim') })) };
      for (const g of row.cells) for (const cl of g.classes) counts[cl]++;
      grid.push(row);
      const finds = new Map();
      for (const { cell: c, rec: r } of focalRows(foc)) {
        const o = rank1Outcomes(c, r);
        const ws = r.modes.map(mn => [c.modes[mn].wins, c.modes[mn].n]);
        const isCmp = r.stat === 'atk' && r.cmp !== 'none';
        const fk = JSON.stringify([c.opponent, r.stat, r.direction, r.thresholds, o]);
        if (!finds.has(fk)) {
          finds.set(fk, { focal: foc.name, focal_index: fi, opponent: c.opponent, opponent_index: oppIx.get(c.opponent),
            stat: r.stat, direction: r.direction, thresholds: r.thresholds.slice(),
            cmp: r.stat === 'atk' ? r.cmp : null, scenarios: [], rank1: rank1Class(o), rank1_outcomes: o,
            highlight: rank1Class(o) === 'loss', win_lo: ws[0], win_hi: ws[0] });
        }
        const f = finds.get(fk);
        addOnce(f.scenarios, c.scenario);
        for (const w of ws) {
          if (fracLess(w, f.win_lo)) f.win_lo = w;
          if (fracLess(f.win_hi, w)) f.win_hi = w;
        }
        if (r.stat !== 'atk' || r.direction !== 1) continue;
        // shared attack targets: who must out-attack this opponent, and where
        if (!shared.has(c.opponent)) {
          shared.set(c.opponent, { opponent: c.opponent, opp_atk: r.modes.map(mn => c.modes[mn].opp_raw_atk),
            cmp: false, focals: new Map() });
        }
        const sh = shared.get(c.opponent);
        sh.cmp = sh.cmp || isCmp;
        if (!sh.focals.has(fi)) sh.focals.set(fi, { focal: foc.name, focal_index: fi, scenarios: [] });
        const sc = sh.focals.get(fi).scenarios;
        const prev = sc.find(x => x.scenario === c.scenario);
        if (prev) prev.cmp = prev.cmp || isCmp; else sc.push({ scenario: c.scenario, cmp: isCmp });
      }
      const all = Array.from(finds.values());
      all.slice().sort((a, b) => ((b.highlight ? 1 : 0) - (a.highlight ? 1 : 0)) ||
        (fracLess(a.win_lo, b.win_lo) ? -1 : fracLess(b.win_lo, a.win_lo) ? 1 : 0) ||
        (all.indexOf(a) - all.indexOf(b))).forEach(f => findings.push(f));
    });
    const sharedOut = Array.from(shared.values())
      .map(s => ({ opponent: s.opponent, opp_atk: s.opp_atk, cmp: s.cmp, focals: Array.from(s.focals.values()) }))
      .filter(s => new Set(s.focals.map(f => f.focal)).size >= 2)
      .sort((a, b) => ((b.cmp ? 1 : 0) - (a.cmp ? 1 : 0)) ||
        (new Set(b.focals.map(f => f.focal)).size - new Set(a.focals.map(f => f.focal)).size) ||
        (oppIx.get(a.opponent) - oppIx.get(b.opponent)));
    return { headline: head, counts, opponents: opps, grid, findings, shared: sharedOut };
  }
  MR.summarizeReport = summarizeReport;

  /** The default pair: top-200 class "depends on IVs", the two attack
   *  distributions not identical (skips mirrors and shadow / regular forms
   *  of one species), and the top-vs-top first-plus-half-tie share closest
   *  to one half (first in list order on a tie); null when there is none. */
  function cmpDefaultPair(cmp) {
    const same = (x, y) => x.length === y.length && x.every((v, i) => v === y[i]);
    let best = null, bestD = null;
    cmp.pairs.forEach((p, k) => {
      if (p.top.class !== 'depends' || (same(p.bins.a, p.bins.b) && same(p.bins.a_top, p.bins.b_top))) return;
      const d = [Math.abs(2 * p.top.pairs_first + p.top.pairs_tie - p.top.n_pairs), p.top.n_pairs];   // 2 |share - 1/2|
      if (best === null || fracLess(d, bestD)) { best = k; bestD = d; }
    });
    return best;
  }
  MR.cmpDefaultPair = cmpDefaultPair;
  MR.cellClass = cellClass;
  MR.parseMonToken = parseMonToken;
  MR.WIN_SCORE = WIN_SCORE;

  // ---- redesign analysis (SPEC.md section 3; Python references in
  // scripts/meta_analysis.py, parity-tested in tests/test_meta_report_js.py)
  // Index i: a Pokemon of model.cmp.pokemon (= model.damage.pokemon: the
  // first file per display name, in file order); fi: a file / report focal.
  const SETTINGS = ['pvpoke', 'rank1'];   // opponent-IV settings; index = a robust row's setting index
  const MIN_STORY_SWING = 10;             // storyline S6: the smallest |rp - rr| told
  const MIN_QUOTE_MINORITY = 10;          // quotable step line: the smallest minority side
  MR.MIN_STORY_SWING = MIN_STORY_SWING;
  MR.MIN_QUOTE_MINORITY = MIN_QUOTE_MINORITY;
  MR.SETTINGS = SETTINGS;

  function settingIndex(setting) {
    const k = SETTINGS.indexOf(setting);
    if (k < 0) throw new Error(`unknown opponent-IV setting "${setting}"`);
    return k;
  }

  /** The files' display names deduped in file order -> [{name, fi}] (the
   *  order of cmpPairs / damageSteps). */
  function firstFiles(model) {
    const out = [], seen = new Set();
    model.files.forEach((f, fi) => {
      const name = focalName(f.core.header);
      if (!seen.has(name)) { seen.add(name); out.push({ name, fi }); }
    });
    return out;
  }

  const REGION_SHORT = { Alolan: 'A.', Galarian: 'G.', Hisuian: 'H.', Paldean: 'P.' };
  /** 'Quagsire (Shadow)' -> 'Quagsire (S)'; 'Corsola (Galarian)' -> 'G. Corsola'. */
  function shortName(species, shadow) {
    const m = /^(.*?) \((Alolan|Galarian|Hisuian|Paldean)\)$/.exec(species);
    return (m ? `${REGION_SHORT[m[2]]} ${m[1]}` : species) + (shadow ? ' (S)' : '');
  }

  /** Presentation glue: one record per Pokemon (index i), maps by display
   *  name and by mon key (every file's key, so ':m<k>' ids resolve too). */
  function metaIndex(model) {
    const byName = new Map(), byKey = new Map();
    const keyOf = f => (f.id !== undefined && f.id !== null ? monKey(f.id, f.moveset)
      : monKey(monIdFromSpecies(f.core.header.species, f.core.header.shadow), f.core.header.moveset.index));
    const mons = firstFiles(model).map(({ name, fi }, i) => {
      const f = model.files[fi], h = f.core.header;
      const dp = model.damage && model.damage.pokemon[i];
      const m = { i, name, short: shortName(h.species, !!h.shadow), species: h.species, shadow: !!h.shadow,
        key: keyOf(f), fi, types: dp ? dp.types.slice() : null, form_change: !!h.focal.form_change,
        moveset_label: h.moveset.label };
      byName.set(name, m);
      return m;
    });
    model.files.forEach(f => {
      const m = byName.get(focalName(f.core.header));
      if (!byKey.has(keyOf(f))) byKey.set(keyOf(f), m);
    });
    return { mons, byName, byKey };
  }

  function nTopNonzero(r) { let k = 0; for (const c of r.n_top) if (c) k++; return k; }
  function sum(a, from) { let s = 0; for (let k = from || 0; k < a.length; k++) s += a[k]; return s; }
  function variedOf(e) { return e.view === 'bulk' ? e.defender : e.attacker; }
  function fixedOf(e) { return e.view === 'bulk' ? e.attacker : e.defender; }
  /** False for an entry whose stored stats do not give the damage dealt at
   *  the start of a battle (form_change_status 'not_dealt_at_start'): the
   *  pair-level counts, storylines, quotable lines and copy lines skip it. */
  function dealtAtStart(e) { return e.form_change_status !== 'not_dealt_at_start'; }

  /** meta_analysis.pair_facts: per ordered pair (row a, column b): cmp (top-200
   *  attack ranges overlap), fast[setting] (fast-move damage entries with a as
   *  the varied side that split a's top 200), decided / r1loss (a's focal cells
   *  against b: IV-decided / SP rank 1 loses; null before the report) and
   *  simulated (b is in a's opponent table). */
  function pairFacts(model) {
    const ff = firstFiles(model), n = ff.length;
    const cells = [];
    for (let a = 0; a < n; a++) {
      const h = model.files[ff[a].fi].core.header;
      const foc = model.report ? model.report.focals[ff[a].fi] : null;
      const row = [];
      for (let b = 0; b < n; b++) {
        let decided = null, r1loss = null;
        if (foc) {
          decided = 0; r1loss = 0;
          for (const c of foc.cells) {
            if (c.opponent !== ff[b].name) continue;
            const cl = cellClass(c);
            if (cl !== 'none') decided++;
            if (cl === 'loss') r1loss++;
          }
        }
        row.push({ cmp: model.cmp.pairs[a * n + b].top.class === 'depends',
          fast: model.damage ? { pvpoke: 0, rank1: 0 } : { pvpoke: null, rank1: null },
          decided, r1loss, simulated: h.opponent_names.indexOf(ff[b].name) >= 0 });
      }
      cells.push(row);
    }
    if (model.damage) {
      for (const e of model.damage.entries) {
        if (e.kind !== 'fast' || !dealtAtStart(e)) continue;
        const a = variedOf(e), b = fixedOf(e);
        for (const s of Object.keys(e.by_setting)) if (nTopNonzero(e.by_setting[s]) >= 2) cells[a][b].fast[s]++;
      }
    }
    return { n, cells };
  }

  /** meta_analysis.headline_counts: the four headline tiles' numbers. */
  function headlineCounts(facts, summary) {
    const n = facts.n, C = facts.cells;
    let cmpNon = 0, fastKnown = true;
    const fe = { pvpoke: 0, rank1: 0 };
    for (let a = 0; a < n; a++) {
      for (let b = 0; b < n; b++) {
        if (a < b && C[a][b].cmp) cmpNon++;
        for (const s of SETTINGS) {
          if (C[a][b].fast[s] === null) fastKnown = false;
          else if (a !== b) fe[s] += C[a][b].fast[s];
        }
      }
    }
    const out = { pairs: n * (n + 1) / 2, nonmirror: n * (n - 1) / 2, pairs_any: null, cmp_nonmirror: cmpNon,
      fast_entries: fastKnown ? fe : { pvpoke: null, rank1: null }, decided: null, r1_loses: null, simulated: null };
    if (!summary) return out;
    const fast = (a, b) => SETTINGS.some(s => (C[a][b].fast[s] || 0) > 0);
    let any = 0;
    for (let a = 0; a < n; a++) {
      for (let b = a; b < n; b++) {
        if (C[a][b].cmp || fast(a, b) || fast(b, a) || C[a][b].decided + C[b][a].decided > 0) any++;
      }
    }
    out.pairs_any = any;
    out.decided = summary.headline.decided;
    out.r1_loses = summary.headline.rank1_loses;
    out.simulated = summary.headline.simulated;
    return out;
  }

  /** The most even split of the varied side's top spreads over the fast
   *  entries `indices` (meta_analysis._even_step). */
  function evenStep(damage, indices, setting) {
    let best = null, bestV = null;
    for (const ei of indices) {
      const e = damage.entries[ei], r = e.by_setting[setting];
      if (!r) continue;
      const T = damage.pokemon[variedOf(e)].top_n;
      for (let k = 1; k < r.damage.length; k++) {
        const reach = sum(r.n_top, k);
        if (reach > 0 && reach < T && (bestV === null || Math.abs(2 * reach - T) < bestV)) {
          bestV = Math.abs(2 * reach - T);
          best = { entry: ei, k, reach, below: T - reach, d0: r.damage[k - 1], d1: r.damage[k], min: r.min_stat[k] };
        }
      }
    }
    return best;
  }

  /** meta_analysis.select_storylines: S1..S6 in order, numbers only. */
  function selectStorylines(model, facts, setting) {
    settingIndex(setting);
    const cmp = model.cmp, damage = model.damage, report = model.report;
    const n = facts.n, C = facts.cells, P = cmp.pokemon, ff = firstFiles(model);
    const out = [];
    const k = cmpDefaultPair(cmp);
    if (k !== null) {
      const a = Math.floor(k / n), b = k % n;
      const [x, y] = cmp.pairs[b * n + a].top.pairs_first > cmp.pairs[a * n + b].top.pairs_first ? [b, a] : [a, b];
      const px = cmp.pairs[x * n + y];
      out.push({ kind: 'S1', a: x, b: y, cell: null, nums: { p_first: px.top.pairs_first, p_tie: px.top.pairs_tie,
        n_pairs: px.top.n_pairs, r1: px.rank1_vs_rank1 } });
    }
    if (report) {
      let best = null, bk = -1, bf = -1;
      for (let a = 0; a < n; a++) {
        for (let b = a + 1; b < n; b++) {
          const kk = C[a][b].decided + C[b][a].decided;
          const kf = (C[a][b].fast.pvpoke || 0) + (C[b][a].fast.pvpoke || 0);
          if (kk >= 1 && (kk > bk || (kk === bk && kf > bf))) { best = [a, b]; bk = kk; bf = kf; }
        }
      }
      if (best) {
        const [a, b] = best;
        out.push({ kind: 'S3', a, b, cell: null, nums: { k: bk, ka: C[a][b].decided, kb: C[b][a].decided } });
      }
      best = null;
      for (let f = 0; f < n; f++) {
        for (let o = 0; o < n; o++) {
          if (f !== o && C[f][o].r1loss >= 1 && (best === null || C[f][o].r1loss > C[best[0]][best[1]].r1loss)) best = [f, o];
        }
      }
      if (best) {
        const [f, o] = best, foc = report.focals[ff[f].fi];
        const scen = foc.cells.filter(c => c.opponent === P[o].name && cellClass(c) === 'loss').map(c => c.scenario);
        const r1 = foc.references.find(r => r.name === 'sp_rank_1');
        out.push({ kind: 'S4', a: f, b: o, cell: scen[0], nums: { k: scen.length, scenarios: scen, ivs: r1 ? r1.ivs : null } });
      }
    }
    if (damage) {
      const fast = [];
      damage.entries.forEach((e, ei) => { if (e.kind === 'fast' && e.attacker !== e.defender && dealtAtStart(e)) fast.push(ei); });
      const st = evenStep(damage, fast, setting);
      if (st) {
        const e = damage.entries[st.entry];
        out.push({ kind: 'S5', a: variedOf(e), b: fixedOf(e), cell: null, nums: st });
      }
      let best = null, bestV = null;
      for (const ei of fast) {
        const e = damage.entries[ei], rp = e.by_setting.pvpoke, rr = e.by_setting.rank1;
        if (!rp || !rr) continue;
        for (let kp = 1; kp < rp.damage.length; kp++) {
          const d = rp.damage[kp], kr = rr.damage.indexOf(d);
          if (kr < 1) continue;
          const vp = sum(rp.n_top, kp), vr = sum(rr.n_top, kr);
          if (Math.abs(vp - vr) >= MIN_STORY_SWING && (bestV === null || Math.abs(vp - vr) > bestV)) {
            bestV = Math.abs(vp - vr);
            best = { entry: ei, d, rp: vp, rr: vr };
          }
        }
      }
      if (best) {
        const e = damage.entries[best.entry];
        out.push({ kind: 'S6', a: variedOf(e), b: fixedOf(e), cell: null, nums: best });
      }
    }
    return out;
  }

  /** meta_analysis.quotable_lines: the pair card's 'From the numbers' lines. */
  function quotableLines(model, facts, a, b, setting) {
    const si = settingIndex(setting);
    const cmp = model.cmp, damage = model.damage, report = model.report, P = cmp.pokemon, n = P.length;
    const p = cmp.pairs[a * n + b], q = cmp.pairs[b * n + a];
    const out = [];
    if (a === b) {
      out.push({ kind: 'cmp_mirror', nums: { p_first: p.top.pairs_first, p_tie: p.top.pairs_tie, n_pairs: p.top.n_pairs } });
    } else if (p.top.class === 'depends') {
      const [x, y] = q.top.pairs_first > p.top.pairs_first ? [b, a] : [a, b];
      const px = cmp.pairs[x * n + y];
      out.push({ kind: 'cmp', nums: { x, y, p_first: px.top.pairs_first, p_tie: px.top.pairs_tie,
        n_pairs: px.top.n_pairs, r1: px.rank1_vs_rank1 } });
    } else {
      const [x, y] = p.top.class === 'always' ? [a, b] : [b, a];
      out.push({ kind: 'cmp_settled', nums: { x, y, lo: P[x].top_min, hi: P[x].top_max, lo2: P[y].top_min, hi2: P[y].top_max } });
    }
    if (damage) {
      const idx = [];
      damage.entries.forEach((e, ei) => {
        if (e.kind === 'fast' && dealtAtStart(e) &&
            ((e.attacker === a && e.defender === b) || (e.attacker === b && e.defender === a))) idx.push(ei);
      });
      const st = evenStep(damage, idx, setting);
      if (st && Math.min(st.reach, st.below) >= MIN_QUOTE_MINORITY) { out.push({ kind: 'step', nums: st }); return out; }
    }
    if (!report) return out;
    const ff = firstFiles(model);
    const fis = Array.from(new Set([ff[a].fi, ff[b].fi])).sort((x, y) => x - y);
    const rankOf = { both: 0, one: 1 };
    let best = null, bestKey = null;
    for (const fi of fis) {
      const foc = report.focals[fi];
      const f = foc.name === P[a].name ? a : b, o = f === a ? b : a;
      for (const { cell: c, rec: r, baits } of focalRows(foc)) {
        if (c.opponent !== P[o].name) continue;
        const r1l = rank1Class(rank1Outcomes(c, r)) === 'loss';
        const key = [r1l ? 0 : 1, r.cmp in rankOf ? rankOf[r.cmp] : 2];
        if (bestKey === null || key[0] < bestKey[0] || (key[0] === bestKey[0] && key[1] < bestKey[1])) {
          bestKey = key;
          best = { f, o, scenario: c.scenario, stat: r.stat, direction: r.direction, t: r.thresholds[si],
            t2: r.thresholds[1 - si], cmp: r.cmp === undefined ? null : r.cmp, r1_loses: r1l, baits };
        }
      }
    }
    if (best) out.push({ kind: 'rule', nums: best });
    return out;
  }

  /** The top spreads (CMP_TOP_N lowest sp_rank, ties by row) as a 0/1 mask. */
  function topMask(spRank) {
    const n = spRank.length, o = new Int32Array(n), top = new Uint8Array(n);
    for (let i = 0; i < n; i++) o[i] = i;
    o.sort((p, q) => (spRank[p] - spRank[q]) || (p - q));
    for (let k = 0; k < Math.min(n, CMP_TOP_N); k++) top[o[k]] = 1;
    return top;
  }

  /** meta_analysis.top_on_win_side: top spreads on the winning side of a
   *  robust row's threshold under setting index 0 (pvpoke) / 1 (rank1). */
  function topOnWinSide(core, rec, setIx) {
    const x = core.spreads[STAT_COLUMN[rec.stat]], t = rec.thresholds[setIx], top = topMask(core.spreads.sp_rank);
    let k = 0;
    for (let i = 0; i < x.length; i++) if (top[i] && (rec.direction === 1 ? x[i] >= t : x[i] <= t)) k++;
    return k;
  }

  /** One copyLines line (meta_analysis._line). */
  function statLine(kind, opponent, name, statColumn, direction, value, x, top, row, strict, extra) {
    let tc = 0, ac = 0, T = 0;
    const ok = strict ? (v => v > value) : (direction === 1 ? (v => v >= value) : (v => v <= value));
    for (let i = 0; i < x.length; i++) {
      if (top[i]) T++;
      if (ok(x[i])) { ac++; if (top[i]) tc++; }
    }
    const clears = strict ? (x[row] > value ? true : (x[row] === value ? 'tie' : false)) : ok(x[row]);
    return Object.assign({ kind, opponent, opponent_name: name, move: null, move_kind: null, stat_column: statColumn,
      direction, value, from: null, to: null, scenario: null, cmp_tag: null, r1_loses: false, baits: null, won: null,
      in_top: tc > 0 && tc < T, clears, top_clear: tc, all_clear: ac }, extra || {});
  }

  const OUTCOME_NAME = ['loss', 'tie', 'win'];

  /** meta_analysis.copy_lines: every stat line of Pokemon i and where one
   *  copy (IVs [atk, def, hp]) sits on it, at one opponent-IV setting.
   *  Needs model.report. {row: -1, ivs} when the triple is not in the export. */
  function copyLines(model, i, ivs, setting) {
    const si = settingIndex(setting);
    const ff = firstFiles(model), names = ff.map(f => f.name), fi = ff[i].fi;
    const core = model.files[fi].core, foc = model.report.focals[fi], h = core.header, sp = core.spreads;
    ivs = ivs.slice(0, 3).map(Number);
    const row = findSpread(core, ivs[0], ivs[1], ivs[2]);
    if (row < 0) return { row: -1, ivs };
    const top = topMask(sp.sp_rank);
    const opp = new Map();
    for (const f of model.files) {
      for (const o of f.core.header.opponents) if (o.variant === null && !opp.has(o.name)) opp.set(o.name, o);
    }
    const lines = [];
    names.forEach((nm, j) => {
      const o = opp.get(nm);
      if (o) lines.push(statLine('cmp', j, nm, 'raw_atk', 1, o.by_iv_setting[setting].raw_atk, sp.raw_atk, top, row, true));
    });
    if (model.damage) {
      for (const e of model.damage.entries) {
        const r = e.by_setting[setting];
        if (variedOf(e) !== i || !r || !dealtAtStart(e)) continue;
        const kind = e.view === 'bulk' ? 'bulk' : 'break', sc = e.view === 'bulk' ? 'def' : 'atk', j = fixedOf(e);
        for (let k = 1; k < r.damage.length; k++) {
          lines.push(statLine(kind, j, names[j], sc, 1, r.min_stat[k], sp[sc], top, row, false,
            { move: e.move, move_kind: e.kind, from: r.damage[k - 1], to: r.damage[k] }));
        }
      }
    }
    const mi = new Map(h.modes.map(m => [m.name, m.index]));
    const oi = new Map(h.opponent_names.map((o, k) => [o, k]));
    const sci = new Map(h.scenarios.map((s, k) => [s.label, k]));
    const outcome = (mode, c) => OUTCOME_NAME[outcomeAt(core, mi.get(mode), oi.get(c.opponent), sci.get(c.scenario), row)];
    for (const { cell: c, rec: r, baits } of focalRows(foc)) {
      const sc = STAT_COLUMN[r.stat], j = names.indexOf(c.opponent);
      lines.push(statLine('threshold', j < 0 ? null : j, c.opponent, sc, r.direction, r.thresholds[si], sp[sc], top, row, false,
        { scenario: c.scenario, cmp_tag: r.cmp === undefined ? null : r.cmp,
          r1_loses: rank1Class(rank1Outcomes(c, r)) === 'loss', baits, won: outcome(r.modes[si], c) }));
    }
    const groups = { cmp: x => x.kind === 'cmp', fast: x => x.move_kind === 'fast',
      charged: x => x.move_kind === 'charged', threshold: x => x.kind === 'threshold' };
    const decided = foc.cells.filter(c => cellClass(c) !== 'none');
    const totals = {};
    for (const g of Object.keys(groups)) {
      totals[g] = { lines: lines.filter(groups[g]).length, in_top: lines.filter(x => groups[g](x) && x.in_top).length };
    }
    totals.decided = decided.length;
    totals.r1_loses = decided.filter(c => cellClass(c) === 'loss').length;
    const cm = lines.filter(groups.cmp);
    const counts = { cmp: { first: cm.filter(x => x.clears === true).length, tie: cm.filter(x => x.clears === 'tie').length,
      of: cm.length } };
    for (const g of ['fast', 'charged']) {
      const L = lines.filter(x => groups[g](x) && x.in_top);
      counts[g] = { reached: L.filter(x => x.clears).length, of: L.length };
    }
    const th = lines.filter(groups.threshold);
    counts.threshold = { cleared: th.filter(x => x.clears).length, of: th.length };
    const bm = modeName(setting, true, model.play);       // the setting's baiting mode on the shown play
    counts.decided = { won: decided.filter(c => outcome(bm, c) === 'win').length, of: decided.length };
    return { row, ivs, level: sp.level_x2[row] / 2, cp: sp.cp[row], sp_rank: sp.sp_rank[row],
      stats: { raw_atk: sp.raw_atk[row], atk: sp.atk[row], def: sp.def[row], hp: sp.hp[row] }, lines, counts, totals };
  }

  /** Presentation regrouping of model.damage for the pair card (no new
   *  arithmetic): column ab = a hits b (break: a's dive moveset, a varies;
   *  bulk: a's opponent moveset, b varies), ba the reverse; per move one
   *  card, fast moves first, then entry order. */
  function pairDamage(model, a, b, setting) {
    const si = settingIndex(setting), other = SETTINGS[1 - si];
    if (!model.damage) return { ab: [], ba: [] };
    const column = (x, y) => {
      const cards = [], byMove = new Map();
      model.damage.entries.forEach((e, ei) => {
        if (e.attacker !== x || e.defender !== y || !e.by_setting[setting]) return;
        if (!byMove.has(e.move)) { const c = { move: e.move, kind: e.kind, views: [] }; byMove.set(e.move, c); cards.push(c); }
        const r = e.by_setting[setting], ro = e.by_setting[other] || null;
        const steps = [];
        for (let k = 1; k < r.damage.length; k++) {
          let oth = null;
          if (ro) {
            for (let j = 1; j < ro.damage.length; j++) {
              if (ro.damage[j - 1] === r.damage[k - 1] && ro.damage[j] === r.damage[k]) {
                oth = { min: ro.min_stat[j], reach: sum(ro.n_top, j) };
                break;
              }
            }
          }
          steps.push({ k, d_from: r.damage[k - 1], d_to: r.damage[k], min: r.min_stat[k], reach: sum(r.n_top, k), other: oth });
        }
        byMove.get(e.move).views.push({ view: e.view, entry: ei, setting, other, steps,
          segments: r.damage.map((d, k) => ({ d, n_top: r.n_top[k] })), sp_rank_1: r.sp_rank_1,
          pvpoke_default: r.pvpoke_default, split: nTopNonzero(r) >= 2 });
      });
      return cards.filter(c => c.kind === 'fast').concat(cards.filter(c => c.kind !== 'fast'));
    };
    return { ab: column(a, b), ba: column(b, a) };
  }

  const SCEN_LABELS = ['0v0', '0v1', '0v2', '1v0', '1v1', '1v2', '2v0', '2v1', '2v2'];

  /** Presentation: the pair card's 3 x 3 shield grid, A's shields first.
   *  a_rows / b_rows: focalRows of A's focal (opponent B, scenario xvy) and of
   *  B's focal (opponent A, scenario yvx); a_class / b_class: cellClass, or
   *  'nosim' when that file has no such opponent. baseline: PvPoke-default A
   *  vs B in A's file (mode `setting`, baits): 'A' | 'B' | 'tie'; null when
   *  A's file has no score. seat_checked: B's file holds the same matchup (the
   *  pvpoke setting, and each side's dive moveset equals its moveset as the
   *  other file's opponent); then a disagreement makes the baseline 'seat'.
   *  With different movesets the two files simulate different matchups and
   *  are never compared. */
  function pairCells(model, a, b, setting) {
    settingIndex(setting);
    const ff = firstFiles(model), rep = model.report;
    const fa = rep.focals[ff[a].fi], fb = rep.focals[ff[b].fi], nA = ff[a].name, nB = ff[b].name;
    const hA = model.files[ff[a].fi].core.header, hB = model.files[ff[b].fi].core.header;
    const asOpp = (h, name) => { const o = (h.opponents || []).find(x => x.name === name && x.variant === null); return o ? o.moveset : null; };
    const msKey = ms => JSON.stringify([ms[0], ms[1].slice().sort()]);     // charged moves in any order
    const sameMs = (h, oppMs) => oppMs !== null && oppMs !== undefined && msKey(parseMovesetLabel(h.moveset.label)) === msKey(oppMs);
    const seatChecked = setting === 'pvpoke' && sameMs(hA, asOpp(hB, nA)) && sameMs(hB, asOpp(hA, nB));
    const bm = modeName(setting, true, model.play);
    const rowsA = focalRows(fa), rowsB = focalRows(fb);
    const find = (foc, opp, scen) => foc.cells.find(c => c.opponent === opp && c.scenario === scen) || null;
    const res = (score, mine) => (score === null || score === undefined ? null
      : score > WIN_SCORE ? mine : (score === WIN_SCORE ? 'tie' : (mine === 'A' ? 'B' : 'A')));
    return SCEN_LABELS.map(scen => {
      const m = SCEN_RE.exec(scen), mirror = `${m[2]}v${m[1]}`;
      const ca = find(fa, nB, scen), cb = find(fb, nA, mirror);
      let baseline = ca ? res(ca.modes[bm].ref_scores.pvpoke_default, 'A') : null;
      if (baseline !== null && seatChecked && cb) {
        const other = res(cb.modes[bm].ref_scores.pvpoke_default, 'B');
        if (other !== null && other !== baseline) baseline = 'seat';
      }
      return { scen, a_rows: rowsA.filter(x => x.cell === ca && ca !== null),
        b_rows: rowsB.filter(x => x.cell === cb && cb !== null),
        a_class: ca ? cellClass(ca) : 'nosim', b_class: cb ? cellClass(cb) : 'nosim',
        baseline, simulated: ca !== null, b_simulated: cb !== null, seat_checked: seatChecked && cb !== null };
    });
  }

  // ---- view state in the URL (SPEC.md section 4.4) -----------------------
  const CELL_RE = /^[0-2]v[0-2]$/, IVS_RE = /^(\d{1,2})-(\d{1,2})-(\d{1,2})$/;
  const MAX_COPIES = 6;
  const COMPARE_KEYS = ['A', 'B', 'C', 'D', 'E', 'F', 'R1', 'PD'];

  function emptyView() {
    return { pair: [null, null], cell: null, setting: 'pvpoke', hist: 'all', mode: 'board',
      mon: null, ivs: [], cmp: null, play: null };
  }
  MR.emptyView = emptyView;

  /** The redesign's view keys of a query string (parseQuery reads the meta
   *  keys); index = metaIndex(model). Every invalid value is dropped with a
   *  message: {view, errors}. */
  function parseView(search, index) {
    const q = new URLSearchParams(search || '');
    const view = emptyView(), errors = [];
    const mon = (tok, what) => {
      const t = parseMonToken(tok);
      const m = t.error ? null : index.byKey.get(monKey(t.id, t.moveset));
      if (!m) { errors.push(`${what}: no Pokemon "${tok.trim()}" in this meta`); return null; }
      return m.i;
    };
    if (q.has('pair')) {
      const toks = q.get('pair').split(',');
      if (toks.length > 2) errors.push(`pair: at most two Pokemon, got ${toks.length}`);
      const got = toks.slice(0, 2).map(t => mon(t, 'pair'));
      if (got[0] === null && got[1] !== undefined && got[1] !== null) { got[0] = got[1]; got[1] = null; }
      view.pair = [got[0], got[1] === undefined ? null : got[1]];
    }
    if (q.has('cell')) {
      const c = q.get('cell');
      if (!CELL_RE.test(c)) errors.push(`cell: "${c}" is not a shield scenario (0v0 to 2v2)`);
      else if (view.pair[1] === null) errors.push('cell: needs a pair of two Pokemon');
      else view.cell = c;
    }
    const enumKey = (key, ok, set, label = key) => {
      if (!q.has(key)) return;
      const v = q.get(key);
      if (ok.indexOf(v) >= 0) set(v); else errors.push(`${label}: unknown value "${v}"`);
    };
    enumKey('setting', ['pvpoke', 'rank1'], v => { view.setting = v; });
    enumKey('play', PLAYS, v => { view.play = v; }, 'strategy');
    enumKey('hist', ['top', 'all'], v => { view.hist = v; });
    enumKey('mode', ['board', 'mine'], v => { view.mode = v; });
    if (q.has('mon')) {
      const m = mon(q.get('mon'), 'mon');
      if (m !== null) { view.mon = m; view.mode = 'mine'; }
    }
    if (q.has('ivs')) {
      if (view.mon === null) errors.push('ivs: needs mon');
      else {
        for (const t of q.get('ivs').split(',')) {
          const m = IVS_RE.exec(t.trim());
          const v = m ? [+m[1], +m[2], +m[3]] : null;
          if (!v || v.some(x => x > 15)) errors.push(`ivs: "${t}" is not three IVs from 0 to 15 (like 2-14-7)`);
          else if (view.ivs.length >= MAX_COPIES) errors.push(`ivs: at most ${MAX_COPIES} copies; "${t}" dropped`);
          else view.ivs.push(v);
        }
      }
    }
    if (q.has('cmp')) {
      const c = q.get('cmp'), k = COMPARE_KEYS.indexOf(c);
      if (view.mon === null) errors.push('cmp: needs mon');
      else if (k < 0 || (k < MAX_COPIES && k >= view.ivs.length)) errors.push(`cmp: no copy "${c}"`);
      else view.cmp = c;
    }
    return { view, errors };
  }

  /** Inverse of parseView: '&key=value...' to append to serializeQuery's
   *  output (empty for the default view). */
  function serializeView(view, index) {
    const id = i => encodeURIComponent(index.mons[i].key).replace(/%3A/gi, ':');
    const parts = [];
    const pair = (view.pair || []).filter(x => x !== null && x !== undefined);
    if (pair.length) parts.push('pair=' + pair.map(id).join(','));
    if (view.cell && pair.length === 2) parts.push('cell=' + view.cell);
    if (view.setting === 'rank1') parts.push('setting=rank1');
    if (view.play) parts.push('play=' + view.play);
    if (view.hist === 'top') parts.push('hist=top');
    if (view.mode === 'mine') parts.push('mode=mine');
    if (view.mon !== null && view.mon !== undefined) {
      parts.push('mon=' + id(view.mon));
      if (view.ivs && view.ivs.length) parts.push('ivs=' + view.ivs.map(v => v.join('-')).join(','));
      if (view.cmp) parts.push('cmp=' + view.cmp);
    }
    return parts.map(p => '&' + p).join('');
  }

  const OLD_SECTIONS = ['findings', 'findings-attack', 'findings-defhp', 'how-to-read'];
  const OLD_LANDING = ['cmp', 'mgrid', 'shared', 'detail-targets'];
  /** The current page's hash anchors -> {pair, mode, mon, scroll} (the app
   *  applies it once and drops the hash); null for any other hash.
   *  '#f{fi}-o{oi}': fi a report focal (model.files), oi an index into
   *  model.opponents (an opponent without an export file leaves B empty). */
  function mapOldHash(hash, model) {
    const h = String(hash || '').replace(/^#/, '');
    const index = metaIndex(model);
    const out = { pair: null, mode: null, mon: null, scroll: null };
    const byFi = fi => (model.files[fi] ? index.byName.get(focalName(model.files[fi].core.header)) : null);
    let m = /^f(\d+)-o(\d+)$/.exec(h);
    if (m) {
      const a = byFi(+m[1]), o = model.opponents[+m[2]], b = o === undefined ? null : index.byName.get(o);
      if (!a) return null;
      out.pair = [a.i, b ? b.i : null];
      return out;
    }
    m = /^focal-(\d+)$/.exec(h);
    if (m) {
      const a = byFi(+m[1]);
      if (!a) return null;
      out.mode = 'mine'; out.mon = a.i;
      return out;
    }
    if (OLD_SECTIONS.indexOf(h) >= 0) { out.scroll = h; return out; }
    if (OLD_LANDING.indexOf(h) >= 0) return out;
    return null;
  }

  MR.metaIndex = metaIndex;
  MR.shortName = shortName;
  MR.pairFacts = pairFacts;
  MR.headlineCounts = headlineCounts;
  MR.selectStorylines = selectStorylines;
  MR.quotableLines = quotableLines;
  MR.pairDamage = pairDamage;
  MR.pairCells = pairCells;
  MR.topOnWinSide = topOnWinSide;
  MR.copyLines = copyLines;
  MR.parseView = parseView;
  MR.serializeView = serializeView;
  MR.mapOldHash = mapOldHash;

  if (typeof module !== 'undefined' && module.exports) module.exports = MR;
  if (typeof window !== 'undefined') window.MetaReport = MR;
})();
