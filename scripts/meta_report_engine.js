/* meta_report_engine.js -- the meta-report page, in one dependency-free file.
 *
 * (a) .pgdx decoder: a port of read_core / read_scores / unpack /
 *     compatibility_problems in scripts/meta_export.py, with the same checks
 *     and the same refusal messages (docs/meta_export_format.md is the spec).
 * (b) analysis: a port of scripts/meta_analysis.py; compileMetaReport returns
 *     the same data structure as meta_analysis.compile_meta_report.
 * (c) URL state: parseQuery / serializeQuery (docs/meta_report_page.md).
 * (d) page: pipeline (manifest -> CORE -> report -> SCORES), HTML rendering
 *     (pure string functions) and the DOM controller, which only starts when a
 *     document with the page's config block exists.
 *
 * (a)-(c), the pipeline and the renderers are pure and reachable from node:
 * require() returns the namespace object. Tests: tests/test_meta_report_js.py.
 */
(function () {
  'use strict';
  const MR = {};

  // =================================================================== (a)
  const PREAMBLE = 20, TRAILER = 8, CONTAINER_VERSION = 1;
  const CORE_FORMAT = 'pgdx-core', SCORES_FORMAT = 'pgdx-scores', FORMAT_VERSION = 1;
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

  /** meta_analysis.analyse_cell. */
  function analyseCell(core, mi, oi, si) {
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
  MR.analyseCell = analyseCell;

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
  function usageOf(usage, name) {
    return Object.prototype.hasOwnProperty.call(usage, name) ? usage[name] : null;
  }

  /** compile_meta_report as a generator: yields after each (focal, opponent)
   *  so a caller can hand the event loop back; returns the report. */
  function* compileSteps(files, opponents, usage) {
    const headers = files.map(f => f.header);
    const probs = compatibilityProblems(headers);
    if (probs.length) throw new Error('incompatible export files: ' + probs.join('; '));
    usage = usage || {};
    const report = { format: REPORT_FORMAT, version: REPORT_VERSION,
      league: headers.length ? headers[0].league : null,
      stamps: headers.length ? headers[0].stamps : null,
      opponents: opponents.map(o => ({ name: o, usage: usageOf(usage, o) })),
      rules: { win: 'score > 500', contested: '50*wins >= n and 50*wins <= 49*n',
        robust_min_pct: ROBUST_MIN_PCT, stats: Object.assign({}, STAT_COLUMN) },
      focals: [] };
    for (const f of files) {
      const h = f.header, sp = f.spreads, name = focalName(h);
      const idx = new Map(h.opponent_names.map((o, i) => [o, i]));
      const refs = h.references.map(r => ({ name: r.name, ivs: r.ivs, row: r.row,
        sp_rank: r.row === null ? null : sp.sp_rank[r.row],
        raw_atk: r.row === null ? null : sp.raw_atk[r.row] }));
      const foc = { name, slug: h.slug, usage: usageOf(usage, name),
        moveset_index: h.moveset.index, moveset_label: h.moveset.label,
        level_cap_variant: h.level_cap.variant, form_change: h.focal.form_change,
        references: refs, missing_opponents: opponents.filter(o => !idx.has(o)), cells: [] };
      for (const o of opponents) {
        if (!idx.has(o)) continue;
        const oi = idx.get(o);
        const caveat = h.focal.form_change || h.opponents[oi].form_change;
        h.scenarios.forEach((sc, si) => {
          const modes = {};
          for (const m of h.modes) modes[m.name] = analyseCell(f, m.index, oi, si);
          foc.cells.push({ opponent: o, scenario: sc.label, form_change_caveat: caveat,
            modes, robust: robustness(modes, h.modes) });
        });
        yield;
      }
      report.focals.push(foc);
    }
    return report;
  }

  function compileMetaReport(files, opponents, usage) {
    const it = compileSteps(files, opponents, usage);
    for (;;) { const r = it.next(); if (r.done) return r.value; }
  }
  MR.compileMetaReport = compileMetaReport;

  /** compileMetaReport, yielding to the event loop every ~budgetMs (P6). */
  async function compileMetaReportAsync(files, opponents, usage, budgetMs, isStale) {
    const it = compileSteps(files, opponents, usage);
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
  /** 'Quagsire_great_shadow', 'great' -> 'quagsire_shadow'. */
  function monIdFromSlug(slug, league) {
    const t = slug.split('_');
    const i = t.lastIndexOf(league);
    if (i < 0) return null;
    t.splice(i, 1);
    return t.join('_').toLowerCase();
  }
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

  /** '?meta=id' or '?league=..&mons=..&usage=..' -> state; never drops a mon. */
  function parseQuery(search) {
    const q = new URLSearchParams(search || '');
    const out = { meta: null, league: null, mons: [], usage: [], errors: [] };
    if (q.has('meta')) { out.meta = q.get('meta'); return out; }
    const lg = q.get('league');
    if (lg !== null) {
      if (LEAGUES.indexOf(lg) >= 0) out.league = lg;
      else out.errors.push(`unknown league "${lg}"`);
    }
    const ms = q.get('mons');
    if (ms) out.mons = ms.split(',').map(parseMonToken);
    const us = q.get('usage');
    if (us !== null && us !== '') {
      const vals = us.split(',');
      if (vals.length !== out.mons.length) {
        out.errors.push(`usage has ${vals.length} value(s) for ${out.mons.length} mon(s)`);
      }
      out.usage = out.mons.map((_, i) => {
        const v = vals[i];
        if (v === undefined || v.trim() === '') return null;
        const x = Number(v);
        if (!isFinite(x) || x < 0) { out.errors.push(`usage "${v}" is not a non-negative number`); return null; }
        return x;
      });
    } else {
      out.usage = out.mons.map(() => null);
    }
    return out;
  }
  MR.parseQuery = parseQuery;

  /** Inverse of parseQuery (for a state parseQuery produced or the picker built). */
  function serializeQuery(state) {
    if (state.meta) return '?meta=' + encodeURIComponent(state.meta);
    const parts = [];
    if (state.league) parts.push('league=' + encodeURIComponent(state.league));
    const mons = state.mons || [];
    if (mons.length) {
      parts.push('mons=' + mons.map(m => (m.error ? encodeURIComponent(m.token)
        : encodeURIComponent(m.id) + (m.moveset ? ':m' + m.moveset : ''))).join(','));
    }
    const usage = state.usage || [];
    if (usage.some(u => u !== null && u !== undefined)) {
      parts.push('usage=' + mons.map((_, i) => (usage[i] === null || usage[i] === undefined ? '' : String(usage[i]))).join(','));
    }
    return '?' + parts.join('&');
  }
  MR.serializeQuery = serializeQuery;

  /** dive_registry.dive_slug (+ SLUG_EXCEPTIONS, passed in by the builder). */
  function diveSlug(species, league, shadow, exceptions) {
    const key = `${species}|${league}|${shadow ? 1 : 0}`;
    if (exceptions && Object.prototype.hasOwnProperty.call(exceptions, key)) return exceptions[key];
    const m = /^(.*?)\s*\((Alolan|Galarian|Hisuian|Paldean)\)$/.exec(species);
    let name = m ? `${m[2]} ${m[1]}` : species;
    if (shadow) name = 'Shadow ' + name;
    const base = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
    return `${base}-${league}-league`;
  }
  MR.diveSlug = diveSlug;

  // =================================================================== (d)
  // ---- pipeline (pure; fetchers injected so node can drive it) ----------

  /** Index a manifest: {league: {monKey: {id, moveset, species, shadow, core,
   *  scores}}}; plain league dives, default level-cap variant only. */
  function indexManifest(manifest) {
    if (!manifest || manifest.format !== 'pgdx-manifest' || manifest.version !== 1) {
      throw new Error('manifest.json is not a pgdx-manifest v1');
    }
    const idx = {};
    const byFile = new Map(manifest.files.map(f => [f.file, f]));
    for (const f of manifest.files) {
      if (f.kind !== 'core' || f.variant !== 'default' || f.cup !== null) continue;
      const id = monIdFromSlug(f.slug, f.league);
      if (id === null) continue;
      const key = monKey(id, f.moveset_index);
      (idx[f.league] = idx[f.league] || {})[key] = { key, id, moveset: f.moveset_index,
        species: f.species, shadow: f.shadow, label: f.moveset_label, core: f, scores: null };
    }
    for (const f of manifest.files) {
      if (f.kind !== 'scores') continue;
      const c = byFile.get(f.core_file);
      if (!c || c.kind !== 'core' || c.variant !== 'default' || c.cup !== null) continue;
      const id = monIdFromSlug(c.slug, c.league);
      const e = idx[c.league] && idx[c.league][monKey(id, c.moveset_index)];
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
    const S = { manifest: null, index: null, cores: new Map() };

    S.loadManifest = async function () {
      S.manifest = await fetchJson(dataPath + 'manifest.json');
      S.index = indexManifest(S.manifest);
      return S.index;
    };

    S.leagueMons = function (league) {
      const ix = (S.index && S.index[league]) || {};
      return Object.keys(ix).sort().map(k => ix[k]);
    };

    /** Resolve parsed mons; each gets entry (a focal file) or an error. */
    S.resolve = function (league, mons) {
      const ix = (S.index && S.index[league]) || {};
      return mons.map(m => {
        if (m.error) return Object.assign({}, m, { entry: null });
        const e = ix[monKey(m.id, m.moveset)] || null;
        let note = null;
        if (!e) {
          note = ix[monKey(m.id, 0)] ? `no moveset m${m.moveset} in the export for "${m.id}"`
            : `no export file for "${m.id}" in ${league} league`;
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

  function byUsageDesc(items, usageOfItem) {
    return items.map((x, i) => [x, i]).sort((a, b) => {
      const ua = usageOfItem(a[0]), ub = usageOfItem(b[0]);
      const va = ua === null || ua === undefined ? -1 : ua, vb = ub === null || ub === undefined ? -1 : ub;
      return (vb - va) || (a[1] - b[1]);
    }).map(p => p[0]);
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
   *  resolve -> CORE files -> compatibility -> report -> SCORES (retained
   *  cells only). Callbacks: onCores(model), onReport(model), onScores(model,
   *  focalIndex, error). Returns the model. */
  async function runMeta(session, meta, hooks) {
    hooks = hooks || {};
    const stale = hooks.isStale || (() => false);
    const model = { league: meta.league, mons: session.resolve(meta.league, meta.mons),
      errors: (meta.errors || []).slice(), refusal: null, report: null, files: [], scores: [] };
    model.mons.forEach((m, i) => { m.usage = meta.usage ? (meta.usage[i] === undefined ? null : meta.usage[i]) : null; });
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
    const usageByName = {};
    for (const m of model.mons) {
      if (m.name && m.usage !== null && !(m.name in usageByName)) usageByName[m.name] = m.usage;
    }
    const names = byUsageDesc(Array.from(seenName), n => (n in usageByName ? usageByName[n] : null));
    const focalMons = byUsageDesc(withFile.filter(m => m.core), m => m.usage);
    const files = [];
    const fileSeen = new Set();
    for (const m of focalMons) {
      if (!fileSeen.has(m.entry.core.file)) { fileSeen.add(m.entry.core.file); files.push(m); }
    }
    model.files = files;
    model.opponents = names;
    model.usageByName = usageByName;
    if (hooks.onCores) hooks.onCores(model);
    const probs = compatibilityProblems(files.map(m => m.core.header));
    if (probs.length) { model.refusal = probs; if (hooks.onReport) hooks.onReport(model); return model; }
    if (files.length) {
      model.report = await compileMetaReportAsync(files.map(m => m.core), names, usageByName, 30, stale);
      if (model.report === null || stale()) return null;
    }
    if (hooks.onReport) hooks.onReport(model);
    for (let i = 0; i < files.length; i++) {
      const m = files[i];
      try {
        const cells = listedCells(model.report.focals[i], m.core);
        model.scores[i] = await session.loadScores(m.entry, m.core, cells);
      } catch (e) {
        model.scores[i] = null;
        if (hooks.onScores) hooks.onScores(model, i, e.message);
        continue;
      }
      if (stale()) return null;
      if (hooks.onScores) hooks.onScores(model, i, null);
    }
    return model;
  }
  MR.runMeta = runMeta;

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

  // ---- HTML rendering (pure strings) ------------------------------------

  function esc(s) {
    return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  MR.esc = esc;

  function fmtUsage(u) { return u === null || u === undefined ? '' : `${u}%`; }
  function scoreHtml(v) {
    if (v === null || v === undefined) return '<span class="muted">n/a</span>';
    const cls = v > WIN_SCORE ? 'win' : v === WIN_SCORE ? 'tie' : 'loss';
    return `<span class="${cls}">${esc(v)}</span>`;
  }
  function settingLabel(mode) { return mode.split(':')[0] === 'pvpoke' ? 'PvPoke IVs' : 'rank 1 IVs'; }
  /** A move id's display name: the page's embedded map (gamemaster names,
   *  built by build_meta_report_page.move_names), else the tidied id
   *  ('WEATHER_BALL_FIRE' -> 'Weather Ball Fire', the same fallback as
   *  auto_gen_narrative.move_display). */
  function moveName(id, names) {
    const k = String(id).trim();
    if (names && Object.prototype.hasOwnProperty.call(names, k)) return names[k];
    return k.split('_').join(' ').split(/\s+/).filter(w => w)
      .map(w => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()).join(' ');
  }
  /** 'FAST / CH1, CH2' -> 'Fast / Ch1, Ch2' in display names. */
  function movesetName(label, names) {
    const s = String(label);
    const i = s.indexOf('/');
    if (i < 0) return moveName(s, names);
    return moveName(s.slice(0, i), names) + ' / ' +
      s.slice(i + 1).split(',').map(x => x.trim()).filter(x => x).map(x => moveName(x, names)).join(', ');
  }
  MR.moveName = moveName;
  MR.movesetName = movesetName;
  function oppMovesetLabel(ms, names) {
    return ms ? `${moveName(ms[0], names)} / ${ms[1].map(x => moveName(x, names)).join(', ')}` : '';
  }

  function renderMetaTable(model, ctx) {
    const rows = model.mons.map(m => {
      let status = '';
      if (m.error) status = `<span class="err">${esc(m.error)}</span>`;
      else if (m.loadError) status = `<span class="err">could not load: ${esc(m.loadError)}</span>`;
      else if (m.unknown) status = `<span class="err">unknown id "${esc(m.id)}": not in the export and not in any loaded opponent table</span>`;
      else if (!m.entry) status = `<span class="muted">${esc(m.note)}; shown as an opponent only</span>`;
      else if (m.duplicate) status = '<span class="muted">listed twice</span>';
      else status = 'focal and opponent';
      let asOpp = '';
      for (const f of model.files) {
        const o = f.core.header.opponents.find(x => x.name === m.name);
        if (o) { asOpp = oppMovesetLabel(o.moveset, ctx.moveNames); break; }
      }
      const species = m.entry ? m.entry.species : (m.name ? m.name.replace(/ \(Shadow\)$/, '') : (m.token || m.id || ''));
      const shadow = m.entry ? m.entry.shadow : (m.name ? / \(Shadow\)$/.test(m.name) : false);
      let link = '';
      if (m.name && ctx.existingDives) {
        const slug = diveSlug(species, model.league, shadow, ctx.slugExceptions);
        if (ctx.existingDives.has(slug)) link = `<a href="../${esc(slug)}/index.html">dive page</a>`;
      }
      return `<tr><td>${esc(species)}</td><td>${shadow ? 'yes' : ''}</td><td class="num">${esc(fmtUsage(m.usage))}</td>` +
        `<td>${m.entry ? esc(movesetName(m.entry.label, ctx.moveNames)) + (m.entry.moveset ? ` (m${m.entry.moveset})` : '') : ''}</td>` +
        `<td>${esc(asOpp)}</td><td>${link}</td><td>${status}</td></tr>`;
    }).join('');
    return '<div class="scroll"><table class="t"><thead><tr><th>Pokemon</th><th>Shadow</th><th>Usage</th><th>Moveset (as focal)</th>' +
      '<th>Moveset (as opponent)</th><th>Dive</th><th>Status</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
  }

  function countAtLeast(col, t) {
    let c = 0;
    for (let i = 0; i < col.length; i++) if (col[i] >= t) c++;
    return c;
  }

  /** What a detail row shows besides its focal-baits flag: direction,
   *  thresholds, CMP label and, per mode, wins / n and every reference score. */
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
  function baitText(b) { return b === null ? 'bait or no bait' : (b ? 'yes' : 'no'); }

  /** Section 2 rows: CMP-labelled robust attack thresholds, by opponent. */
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

  // '*' plus text a screen reader reads (a title attribute alone is unreliable)
  const CAVEAT_MARK = '<span class="cav" title="form change: either side can change form mid-battle">*' +
    '<span class="sr-only"> (form change)</span></span>';
  function yesNo(v) { return v === null ? 'n/a' : (v ? 'yes' : 'no'); }

  function renderTargets(model) {
    const groups = attackTargets(model);
    if (!groups.length) return '<p class="muted">No charge-move-priority threshold is robust in this meta.</p>';
    return groups.map(g => {
      const u = model.usageByName[g.opponent];
      const oppAtk = g.rows[0].oppAtk;
      const rows = g.rows.map(r => `<tr><td>${esc(r.focal)}${r.caveat ? ' ' + CAVEAT_MARK : ''}</td>` +
        `<td>${esc(baitText(r.baits))}</td><td class="num">${esc(displayFixed(r.thresholds[0]))} / ${esc(displayFixed(r.thresholds[1]))}</td>` +
        `<td>${esc(r.scenarios.join(' '))}</td>` +
        `<td class="num">${esc(displayPct(r.clear[0], r.n))}% / ${esc(displayPct(r.clear[1], r.n))}%</td>` +
        `<td>${esc(yesNo(r.rank1[0]))} / ${esc(yesNo(r.rank1[1]))}</td><td>${esc(r.cmp)}</td></tr>`).join('');
      return `<h3>${esc(g.opponent)}${u !== undefined ? ` <span class="muted">(${esc(fmtUsage(u))})</span>` : ''}</h3>` +
        `<p class="muted small">Opponent pre-shadow attack: ${esc(displayFixed(oppAtk[0], 4))} (PvPoke IVs) / ` +
        `${esc(displayFixed(oppAtk[1], 4))} (rank 1 IVs)</p>` +
        '<div class="scroll"><table class="t"><thead><tr><th>Focal</th><th>Focal baits</th><th>Attack to clear (PvPoke IVs / rank 1 IVs)</th><th>Scenarios won</th>' +
        '<th>Spreads clearing (PvPoke IVs / rank 1 IVs)</th><th>SP rank 1 clears (PvPoke IVs / rank 1 IVs)</th><th>CMP</th></tr></thead><tbody>' +
        rows + '</tbody></table></div>';
    }).join('');
  }

  const STAT_NAME = { atk: 'attack (pre-shadow)', def: 'defense', hp: 'HP' };

  function renderFocal(model, fi, scoresState, ctx) {
    const foc = model.report.focals[fi];
    const core = model.files[fi].core;
    const oppIx = new Map(model.report.opponents.map((o, i) => [o.name, i]));
    const rows = [], anchored = new Set();
    for (const { cell: c, rec: r, baits } of focalRows(foc)) {
      const a = c.modes[r.modes[0]], b = c.modes[r.modes[1]];
      const pv = x => x.ref_scores.pvpoke_default;
      // the matchup grid links to the first row of each opponent
      const id = anchored.has(c.opponent) ? '' : ` id="f${fi}-o${oppIx.get(c.opponent)}"`;
      anchored.add(c.opponent);
      rows.push(`<tr${id}><td>${esc(c.opponent)}</td><td>${esc(c.scenario)}</td><td>${esc(baitText(baits))}</td>` +
        `<td>${esc(STAT_NAME[r.stat])}</td><td>${r.direction === 1 ? '&gt;=' : '&lt;='}</td>` +
        `<td class="num">${esc(displayFixed(r.thresholds[0]))}</td><td class="num">${esc(displayFixed(r.thresholds[1]))}</td>` +
        `<td class="num">${esc(displayPct(a.wins, a.n))}% / ${esc(displayPct(b.wins, b.n))}%</td>` +
        `<td class="num">${scoreHtml(a.ref_scores.sp_rank_1)} / ${scoreHtml(b.ref_scores.sp_rank_1)}</td>` +
        `<td class="num">${scoreHtml(pv(a))} / ${scoreHtml(pv(b))}</td>` +
        `<td>${r.stat === 'atk' ? esc(r.cmp) : ''}</td><td>${c.form_change_caveat ? CAVEAT_MARK : ''}</td></tr>`);
    }
    const r1 = foc.references.find(x => x.name === 'sp_rank_1');
    const pd = foc.references.find(x => x.name === 'pvpoke_default');
    const ivs = r => (r ? `${r.ivs.join('/')}${r.row === null ? ' (not in this export)' : ''}` : 'n/a');
    const missing = foc.missing_opponents.length
      ? `<p class="muted small">Not simulated for this focal (not in its opponent pool): ${esc(foc.missing_opponents.join(', '))}</p>` : '';
    const table = rows.length
      ? '<div class="scroll"><table class="t"><thead><tr><th>Opponent</th><th>Shields</th><th>Focal baits</th><th>Stat</th><th>Rule</th>' +
        '<th>Threshold (PvPoke IVs)</th><th>Threshold (rank 1 IVs)</th><th>Spreads winning (PvPoke IVs / rank 1 IVs)</th>' +
        '<th>SP rank 1 score (PvPoke IVs / rank 1 IVs)</th><th>PvPoke default score (PvPoke IVs / rank 1 IVs)</th><th>CMP</th><th>Caveat</th></tr></thead><tbody>' + rows.join('') + '</tbody></table></div>'
      : '<p class="muted">No robust single-stat threshold against this meta.</p>';
    let check;
    if (!rows.length) check = '';
    else if (scoresState === 'ready') {
      check = `<div class="check" data-focal="${fi}"><b>Check a spread</b> ` +
        '<label>Atk <input type="number" min="0" max="15" class="iv" data-iv="0"></label> ' +
        '<label>Def <input type="number" min="0" max="15" class="iv" data-iv="1"></label> ' +
        '<label>HP <input type="number" min="0" max="15" class="iv" data-iv="2"></label> ' +
        '<button type="button" data-action="check">Show scores</button><div class="check-out" role="status" aria-live="polite"></div></div>';
    } else if (scoresState && scoresState !== 'loading') {
      check = `<p class="err small">Exact scores unavailable: ${esc(scoresState)}</p>`;
    } else {
      check = '<p class="muted small">Loading exact scores for the spread check...</p>';
    }
    const count = rows.length ? `${rows.length} threshold row${rows.length === 1 ? '' : 's'}` : 'no robust threshold';
    return `<details class="focal" id="focal-${fi}"><summary><b>${esc(foc.name)}</b>` +
      `${foc.usage !== null ? ` <span class="muted">(${esc(fmtUsage(foc.usage))})</span>` : ''}: ${count}</summary>` +
      `<p class="muted small">Moveset: ${esc(movesetName(foc.moveset_label, ctx && ctx.moveNames))}. SP rank 1: ${esc(ivs(r1))}; ` +
      `PvPoke default: ${esc(ivs(pd))}. ${core.header.n_spreads} spreads.` +
      `${foc.form_change ? ' This Pokemon changes form mid-battle (caveat).' : ''}</p>` +
      missing + table + check + '</details>';
  }

  function renderCheckResult(res) {
    if (res.row < 0) return `<p class="err small">Spread ${esc(res.ivs.join('/'))} is not in this export.</p>`;
    // a focal-baits yes / no pair showing the same scores is one row
    const shown = x => JSON.stringify([x.scores, x.rank1]);
    const merged = new Set(), list = [];
    res.rows.forEach((x, i) => {
      if (merged.has(i)) return;
      const j = res.rows.findIndex((y, k) => k > i && !merged.has(k) && y.cell === x.cell && y.rec.stat === x.rec.stat &&
        y.rec.focal_baits !== x.rec.focal_baits && shown(y) === shown(x));
      if (j >= 0) merged.add(j);
      list.push({ x, baits: j >= 0 ? null : x.rec.focal_baits });
    });
    const rows = list.map(({ x, baits }) => `<tr><td>${esc(x.cell.opponent)}</td><td>${esc(x.cell.scenario)}</td>` +
      `<td>${esc(baitText(baits))}</td><td>${esc(STAT_NAME[x.rec.stat])}</td>` +
      `<td class="num">${scoreHtml(x.scores[0])} / ${scoreHtml(x.scores[1])}</td>` +
      `<td class="num">${scoreHtml(x.rank1[0])} / ${scoreHtml(x.rank1[1])}</td></tr>`).join('');
    return `<p class="small">Spread ${esc(res.ivs.join('/'))} (attack / defense / HP IVs), SP rank ${esc(res.sp_rank)}.</p><div class="scroll"><table class="t"><thead><tr><th>Opponent</th><th>Shields</th>` +
      '<th>Focal baits</th><th>Stat</th><th>This spread (PvPoke IVs / rank 1 IVs)</th><th>SP rank 1</th></tr></thead><tbody>' +
      rows + '</tbody></table></div>';
  }
  MR.renderCheckResult = renderCheckResult;
  MR.renderFocal = renderFocal;

  const HOW_TO_READ = '<h2 id="how-to-read">How to read this</h2><dl class="howto">' +
    '<dt>Focal Pokemon</dt><dd>The Pokemon whose spreads are varied: every spread of it is simulated against every ' +
    'opponent in its pool. Each Pokemon in the meta that has an export file is a focal; every Pokemon in the meta is an opponent.</dd>' +
    '<dt>Spread</dt><dd>One attack / defense / HP IV triple (0-15 each) at its highest level under the league CP cap.</dd>' +
    '<dt>Stat product (SP)</dt><dd>Attack x defense x HP of a spread. SP rank 1 is the spread with the highest stat product.</dd>' +
    '<dt>PvPoke default (spread)</dt><dd>The focal Pokemon\'s spread at PvPoke\'s default IVs for this league. ' +
    'Not the same as the opponent-IV setting "PvPoke IVs", which is about the opponent.</dd>' +
    '<dt>Pre-shadow attack</dt><dd>The attack stat before the shadow attack multiplier. Attack thresholds and ' +
    'charge-move priority on this page use it.</dd>' +
    '<dt>Score</dt><dd>PvPoke battle rating, 0-1000: above 500 is a win, exactly 500 a tie, below 500 a loss.</dd>' +
    '<dt>Shield scenario</dt><dd>"1v2" means the focal Pokemon has 1 shield and the opponent 2.</dd>' +
    '<dt>Opponent-IV settings</dt><dd>Every matchup is simulated twice: with the opponent at PvPoke\'s default IVs and at its SP rank 1 IVs.</dd>' +
    '<dt>Focal baits</dt><dd>Whether the focal Pokemon uses PvPoke\'s shield-baiting logic in that simulation.</dd>' +
    '<dt>Threshold</dt><dd>The single stat value that best separates the focal spreads that win a matchup from those that do not. ' +
    'Rule "&gt;=" means spreads at or above it win.</dd>' +
    '<dt>Robust</dt><dd>A threshold is listed only when, under both opponent-IV settings, between 2% and 98% of spreads win ' +
    'and the same-direction rule classifies at least 97% of spreads correctly.</dd>' +
    '<dt>Charge-move priority (CMP)</dt><dd>When both Pokemon throw a charged move on the same turn, the one with the higher ' +
    'pre-shadow attack goes first. CMP "both" means the attack threshold equals "outrank the opponent\'s attack" under both ' +
    'opponent-IV settings, "one" under one of them, "none" under neither.</dd>' +
    '<dt>IV-decided matchup</dt><dd>A focal Pokemon vs an opponent in one shield scenario where a robust threshold exists ' +
    '(see Robust): which spreads win is decided by one stat, under both opponent-IV settings.</dd>' +
    '<dt>Rank 1 wins / loses / ties</dt><dd>At a glance: the score of the focal\'s SP rank 1 spread in an IV-decided matchup, ' +
    'from the simulations its threshold rows come from. "Wins" and "loses" mean that result under both opponent-IV settings; ' +
    '"depends on opponent IVs" means the two settings give different results; "depends on baiting" means the focal-baits ' +
    'yes and no simulations give different results.</dd>' +
    '<dt>Bait or no bait</dt><dd>A detail row that holds for both focal-baits settings with every number shown identical.</dd>' +
    '<dt>Attack to clear</dt><dd>In "Charge-move-priority attack thresholds": the attack threshold under each opponent-IV setting ' +
    '(PvPoke IVs / rank 1 IVs). "SP rank 1 clears" says whether the focal\'s SP rank 1 spread has at least that attack.</dd>' +
    '<dt>Scenarios won</dt><dd>The shield scenarios in which the rule "attack at or above the threshold wins" is robust.</dd>' +
    '<dt>Caveat (*)</dt><dd>One side can change form mid-battle, so its starting attack may not be the attack that decides charge-move priority.</dd>' +
    '<dt>Not simulated</dt><dd>The opponent is not in that focal Pokemon\'s opponent pool; this is not a loss.</dd>' +
    '<dt>Usage</dt><dd>As entered with the meta. It only orders sections and rows; it changes no computed number.</dd>' +
    '<dt>Moveset suffix (:m1, :m2, ...)</dt><dd>In a Pokemon id, picks one of the export\'s other movesets for that ' +
    'Pokemon as a focal; no suffix is the export\'s primary moveset (m0).</dd>' +
    '<dt>Bake</dt><dd>The simulation run the files come from, identified by its engine and gamemaster stamps. ' +
    'Files from different bakes are never combined in one report.</dd>' +
    '</dl>';
  MR.HOW_TO_READ = HOW_TO_READ;
  const TERMS_NOTE = '<p class="small">SP = stat product; CMP = charge-move priority; the focal is the Pokemon whose ' +
    'spreads are varied. Every term is defined under <a href="#how-to-read">How to read this</a> at the end of the page.</p>';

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
   *  shield-scenario classes, the robust thresholds by stat and opponent, and
   *  per-focal findings. Rows are focalRows (identical bait pairs merged). */
  function summariseReport(report) {
    const opps = report.opponents.map(o => o.name);
    const oppIx = new Map(opps.map((o, i) => [o, i]));
    const head = { focals: report.focals.length, opponents: opps.length, scenarios: 9,
      possible: report.focals.length * opps.length * 9, simulated: 0, not_simulated_pairs: 0,
      decided: 0, cmp: 0, rank1_loses: 0 };
    const counts = { win: 0, loss: 0, tie: 0, depends: 0, bait: 0, na: 0, none: 0, nosim: 0 };
    const lanes = { atk: new Map(), def: new Map(), hp: new Map() };
    const grid = [], cards = [];
    report.focals.forEach((foc, fi) => {
      const byOpp = new Map();
      let decided = 0;
      for (const c of foc.cells) {
        if (!byOpp.has(c.opponent)) byOpp.set(c.opponent, new Array(9).fill('nosim'));
        const m = SCEN_RE.exec(c.scenario);
        if (!m || +m[1] > 2 || +m[2] > 2) throw new Error(`shield scenario "${c.scenario}" does not fit the 3x3 grid`);
        const cl = cellClass(c);
        byOpp.get(c.opponent)[3 * +m[1] + +m[2]] = cl;
        head.simulated++;
        if (cl !== 'none') {
          decided++;
          if (c.robust.some(r => r.stat === 'atk' && r.cmp !== 'none')) head.cmp++;
          if (cl === 'loss') head.rank1_loses++;
        }
      }
      head.decided += decided;
      head.not_simulated_pairs += foc.missing_opponents.length;
      const row = { focal: foc.name, cells: opps.map(o => ({ opponent: o, simulated: byOpp.has(o),
        classes: byOpp.get(o) || new Array(9).fill('nosim') })) };
      for (const g of row.cells) for (const cl of g.classes) counts[cl]++;
      grid.push(row);
      const rows = focalRows(foc), finds = new Map();
      for (const { cell: c, rec: r } of rows) {
        const o = rank1Outcomes(c, r), cls = rank1Class(o);
        const ws = r.modes.map(mn => [c.modes[mn].wins, c.modes[mn].n]);
        const fk = JSON.stringify([c.opponent, r.stat, r.direction, r.thresholds, o]);
        if (!finds.has(fk)) {
          finds.set(fk, { opponent: c.opponent, stat: r.stat, direction: r.direction, thresholds: r.thresholds.slice(),
            scenarios: [], rank1: cls, rank1_outcomes: o, win_lo: ws[0], win_hi: ws[0] });
        }
        const f = finds.get(fk);
        addOnce(f.scenarios, c.scenario);
        for (const w of ws) {
          if (fracLess(w, f.win_lo)) f.win_lo = w;
          if (fracLess(f.win_hi, w)) f.win_hi = w;
        }
        const L = lanes[r.stat];
        if (!L.has(c.opponent)) {
          L.set(c.opponent, { opponent: c.opponent, pairs: new Set(), marks: new Map(),
            opp_atk: r.stat === 'atk' ? r.modes.map(mn => c.modes[mn].opp_raw_atk) : null });
        }
        const lane = L.get(c.opponent);
        lane.pairs.add(fi + '|' + c.scenario);
        const mk = JSON.stringify([fi, r.direction, r.thresholds, o]);
        if (!lane.marks.has(mk)) {
          const mark = { focal: foc.name, focal_index: fi, direction: r.direction, thresholds: r.thresholds.slice(),
            rank1: cls, rank1_outcomes: o, scenarios: [] };
          if (r.stat === 'atk') mark.cmp = r.cmp;
          lane.marks.set(mk, mark);
        }
        addOnce(lane.marks.get(mk).scenarios, c.scenario);
      }
      const all = Array.from(finds.values());
      const order = all.slice().sort((a, b) => ((a.rank1 === 'loss' ? 0 : 1) - (b.rank1 === 'loss' ? 0 : 1)) ||
        (fracLess(a.win_lo, b.win_lo) ? -1 : fracLess(b.win_lo, a.win_lo) ? 1 : 0) || (all.indexOf(a) - all.indexOf(b)));
      cards.push({ focal: foc.name, focal_index: fi, usage: foc.usage, simulated: foc.cells.length, decided,
        rows: rows.length, n_findings: all.length, findings: order.slice(0, 3) });
    });
    const targets = STATS.filter(s => lanes[s].size).map(s => ({ stat: s,
      lanes: Array.from(lanes[s].values()).map(l => ({ opponent: l.opponent, opp_atk: l.opp_atk, pairs: l.pairs.size,
        marks: Array.from(l.marks.values()) }))
        .sort((a, b) => (b.pairs - a.pairs) || (oppIx.get(a.opponent) - oppIx.get(b.opponent))) }));
    return { headline: head, counts, opponents: opps, grid, targets, cards };
  }
  MR.summariseReport = summariseReport;

  // ---- at a glance: renderers (pure strings) -----------------------------
  const CLASS_INFO = {
    win: ['+', 'decided by IVs; rank 1 wins'],
    loss: ['-', 'decided by IVs; rank 1 loses'],
    tie: ['=', 'decided by IVs; rank 1 ties'],
    depends: ['~', 'decided by IVs; rank 1 result depends on opponent IVs'],
    bait: ['b', 'decided by IVs; rank 1 result depends on baiting'],
    na: ['?', 'decided by IVs; rank 1 spread not in the export'],
    none: ['', 'not decided by IVs'],
    nosim: ['', 'not simulated (not in the opponent pool)'],
  };
  const DECIDED_CLASSES = ['win', 'loss', 'tie', 'depends', 'bait', 'na'];
  const OUTCOME_WORD = { win: 'wins', loss: 'loses', tie: 'ties' };
  const STAT_SHORT = { atk: 'Attack', def: 'Defense', hp: 'HP' };
  const STAT_PLOT = { atk: 'Pre-shadow attack', def: 'Defense', hp: 'HP' };
  // plain words on the surface, the definition one hover away
  const GLOSS = {
    focal: 'focal Pokemon: a Pokemon in the meta whose every IV spread was simulated',
    decided: 'decided by IVs: one stat threshold sorts at least 97% of the spreads into win / no win, under both opponent-IV settings',
    rank1: 'rank 1: the spread with the highest stat product (attack x defense x HP)',
    cmp: 'charge-move priority (CMP): on a same-turn charged move, the higher pre-shadow attack goes first',
    settings: 'opponent-IV settings: every matchup is simulated with the opponent at PvPoke default IVs and at its rank 1 IVs',
  };
  function gl(text, key) { return `<span class="gl" title="${esc(GLOSS[key])}">${esc(text)}</span>`; }
  function mini(cl, title) {
    return `<span class="mc c-${cl}"${title ? ` title="${esc(title)}"` : ''} aria-hidden="true">${esc(CLASS_INFO[cl][0])}</span>`;
  }
  function rank1Text(cls, o) {
    if (cls === 'depends') return `${OUTCOME_WORD[o[0]]} vs PvPoke IVs, ${OUTCOME_WORD[o[1]]} vs rank 1 IVs`;
    return cls === 'na' ? 'not in the export' : OUTCOME_WORD[cls];
  }
  function pctRange(lo, hi) {
    const a = displayPct(lo[0], lo[1]), b = displayPct(hi[0], hi[1]);
    return a === b ? `${a}%` : `${a}-${b}%`;
  }
  function thresholdText(stat, direction, t) {
    const rule = `${STAT_SHORT[stat]} ${direction === 1 ? '&gt;=' : '&lt;='} ${esc(displayFixed(t[0]))}`;
    return t[0] === t[1] ? rule : `${rule} (${esc(displayFixed(t[1]))} if the opponent has rank 1 IVs)`;
  }

  function renderHeadline(sum) {
    const h = sum.headline;
    const item = (n, cap) => `<div class="hl-item"><div class="hl-num">${esc(n)}</div><div class="hl-cap">${cap}</div></div>`;
    const simCap = `matchups simulated: ${h.focals} ${gl('focal Pokemon', 'focal')} x ${h.opponents} opponents x 9 shield scenarios` +
      (h.not_simulated_pairs ? ` = ${h.possible} possible, minus ${h.not_simulated_pairs} focal-opponent pair${h.not_simulated_pairs === 1 ? '' : 's'} ` +
        'not in the focal\'s opponent pool (not simulated, not counted)' : '');
    return '<div class="hl">' +
      item(h.simulated, simCap) +
      item(h.decided, `of those ${h.simulated} are ${gl('decided by IVs', 'decided')}: one stat threshold sorts at least 97% of spreads ` +
        `into win / no win under both ${gl('opponent-IV settings', 'settings')}. <a href="#mgrid">Grid</a>`) +
      item(h.cmp, `of those ${h.decided} have an attack threshold equal to out-attacking the opponent ` +
        `(${gl('charge-move priority', 'cmp')}) under at least one setting. <a href="#detail-targets">Table</a>`) +
      item(h.rank1_loses, `of those ${h.decided}: the ${gl('rank 1', 'rank1')} spread (highest stat product) loses ` +
        'under both opponent-IV settings. <a href="#cards">Per Pokemon</a>') +
      '</div>';
  }

  function renderGridKey(sum) {
    const labels = [];
    for (let f = 0; f < 3; f++) for (let o = 0; o < 3; o++) labels.push(`<span class="kc">${f}v${o}</span>`);
    const cls = ['win', 'loss', 'tie', 'depends', 'bait', 'na', 'none', 'nosim']
      .filter(c => ['bait', 'na'].indexOf(c) < 0 || sum.counts[c] > 0);
    return '<div class="mg-key"><div class="mg-key-layout"><div class="mg-key-grid" aria-hidden="true">' + labels.join('') + '</div>' +
      '<p class="small">Each square holds the 9 shield scenarios: down, the focal Pokemon\'s shields (0, 1, 2); ' +
      'across, the opponent\'s shields (0, 1, 2). "1v2" = focal 1 shield, opponent 2.</p></div>' +
      '<ul class="mg-key-classes">' + cls.map(c => `<li>${mini(c)} ${esc(CLASS_INFO[c][1])} <span class="muted">(${sum.counts[c]})</span></li>`).join('') +
      '</ul></div>';
  }

  function renderGrid(sum, report) {
    const scen = [];
    for (let f = 0; f < 3; f++) for (let o = 0; o < 3; o++) scen.push(`${f}v${o}`);
    const usage = new Map(report.opponents.map(o => [o.name, o.usage]));
    const u = name => (usage.get(name) === null || usage.get(name) === undefined ? '' : ` (${fmtUsage(usage.get(name))})`);
    const c = sum.counts;
    const dec = DECIDED_CLASSES.reduce((a, k) => a + c[k], 0);
    const caption = `Rows: ${sum.grid.length} focal Pokemon; columns: ${sum.opponents.length} opponents; both by usage, most used first. ` +
      `${dec} of ${sum.headline.simulated} simulated scenario matchups are decided by IVs: rank 1 wins ${c.win}, loses ${c.loss}, ` +
      `ties ${c.tie}, depends on opponent IVs ${c.depends}` + (c.bait ? `, depends on baiting ${c.bait}` : '') +
      (c.na ? `, rank 1 not in the export ${c.na}` : '') + `. ${c.nosim} scenario matchups not simulated. ` +
      'Select a square for its threshold rows.';
    const head = '<tr><th scope="col" class="mg-corner">focal \\ opponent</th>' + sum.opponents.map(o =>
      `<th scope="col" class="mg-col"><span class="vt" title="${esc(o + u(o))}">${esc(o)}</span></th>`).join('') + '</tr>';
    const body = sum.grid.map((row, fi) => `<tr><th scope="row" class="mg-row">${esc(row.focal)}` +
      `<span class="muted small">${esc(u(row.focal))}</span></th>` + row.cells.map((g, oi) => {
      const what = `${row.focal} vs ${g.opponent}`;
      if (!g.simulated) {
        return `<td><span class="mg nosim" role="img" aria-label="${esc(what)}: not simulated (not in the opponent pool)">` +
          g.classes.map((cl, k) => mini(cl, `${scen[k]}: ${CLASS_INFO[cl][1]}`)).join('') + '</span></td>';
      }
      const n = {};
      g.classes.forEach(cl => { n[cl] = (n[cl] || 0) + 1; });
      const d = DECIDED_CLASSES.reduce((a, k) => a + (n[k] || 0), 0);
      const sim = 9 - (n.nosim || 0);
      const parts = DECIDED_CLASSES.filter(k => n[k]).map(k => `${CLASS_INFO[k][1].replace('decided by IVs; ', '')} ${n[k]}`);
      const label = d ? `${what}: decided by IVs in ${d} of ${sim} simulated shield scenarios (${parts.join(', ')}). Opens its threshold rows.`
        : `${what}: not decided by IVs in any of ${sim} simulated shield scenarios. Opens this Pokemon's details.`;
      const href = d ? `#f${fi}-o${oi}` : `#focal-${fi}`;
      return `<td><a class="mg" href="${href}" aria-label="${esc(label)}">` +
        g.classes.map((cl, k) => mini(cl, `${scen[k]}: ${CLASS_INFO[cl][1]}`)).join('') + '</a></td>';
    }).join('') + '</tr>').join('');
    return `<div id="mgrid">${renderGridKey(sum)}<div class="scroll"><table class="mgrid"><caption>${esc(caption)}</caption>` +
      `<thead>${head}</thead><tbody>${body}</tbody></table></div></div>`;
  }

  /** Round tick values for an axis over [lo, hi]. */
  function niceTicks(lo, hi, want) {
    const raw = (hi - lo) / want, p = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 5, 10].map(k => k * p).find(s => s >= raw);
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
    return out;
  }

  const PLOT_LANES = 8;

  function renderStatPlot(t, report) {
    const shown = t.lanes.slice(0, PLOT_LANES);
    const vals = [];
    for (const l of shown) {
      if (l.opp_atk) vals.push(...l.opp_atk);
      for (const m of l.marks) vals.push(...m.thresholds);
    }
    let lo = Math.min(...vals), hi = Math.max(...vals);
    const pad = Math.max((hi - lo) * 0.04, 0.5);
    lo -= pad; hi += pad;
    const x = v => (100 * (v - lo) / (hi - lo)).toFixed(2);
    const ticks = niceTicks(lo, hi, 6);
    const usage = new Map(report.opponents.map(o => [o.name, o.usage]));
    const axis = '<div class="dp-row dp-axis"><div class="dp-lab small muted">' + esc(STAT_PLOT[t.stat]) + '</div><div class="dp-track">' +
      ticks.map(v => `<span class="dp-tick" style="left:${x(v)}%">${esc(String(v))}</span>`).join('') + '</div></div>';
    const lanes = shown.map(l => {
      const n = l.marks.length;
      const u = usage.get(l.opponent);
      let head = `<div class="dp-lab dp-opp" style="grid-row:1"><b>${esc(l.opponent)}</b>` +
        `${u === null || u === undefined ? '' : ` <span class="muted small">(${esc(fmtUsage(u))})</span>`}` +
        ` <span class="muted small">${l.pairs} focal x scenario pair${l.pairs === 1 ? '' : 's'}</span>`;
      let guide = '';
      if (l.opp_atk) {
        const a = Math.min(...l.opp_atk), b = Math.max(...l.opp_atk);
        head += `<br><span class="small">its attack: ${esc(displayFixed(l.opp_atk[0]))} / ${esc(displayFixed(l.opp_atk[1]))}` +
          ' <span class="muted">(PvPoke IVs / rank 1 IVs)</span></span>';
        guide = `<div class="dp-guide" style="grid-row:1 / span ${n + 1}" aria-hidden="true">` +
          `<span class="dp-band" style="left:${x(a)}%;width:${(x(b) - x(a)).toFixed(2)}%"></span></div>`;
      }
      head += '</div><div class="dp-track dp-opp-track" style="grid-row:1"></div>';
      const marks = l.marks.map((m, k) => {
        const tt = m.thresholds, a = Math.min(...tt), b = Math.max(...tt);
        const dir = m.direction === 1 ? 'ge' : 'le';
        const rule = `${STAT_SHORT[t.stat]} ${m.direction === 1 ? '>=' : '<='}`;
        const tip = `${m.focal} vs ${l.opponent}, ${m.scenarios.join(' ')}: ${rule} ${displayFixed(tt[0])} (PvPoke IVs) / ` +
          `${displayFixed(tt[1])} (rank 1 IVs); rank 1 ${rank1Text(m.rank1, m.rank1_outcomes)}`;
        const mk = tt.map(v => v).filter((v, i) => i === 0 || v !== tt[0])
          .map(v => `<span class="dp-mk ${dir} c-${m.rank1}" style="left:${x(v)}%" title="${esc(tip)}"></span>`).join('');
        return `<div class="dp-lab" style="grid-row:${k + 2}"><a href="#focal-${m.focal_index}">${esc(m.focal)}</a> ` +
          `<span class="small">${esc(m.direction === 1 ? '>=' : '<=')} ${esc(m.scenarios.join(' '))}</span>` +
          `${m.cmp && m.cmp !== 'none' ? ' <span class="small muted">CMP</span>' : ''}` +
          ` <span class="small muted">rank 1 ${esc(rank1Text(m.rank1, m.rank1_outcomes))}</span></div>` +
          `<div class="dp-track" style="grid-row:${k + 2}">` +
          (a !== b ? `<span class="dp-seg" style="left:${x(a)}%;width:${(x(b) - x(a)).toFixed(2)}%"></span>` : '') + mk + '</div>';
      }).join('');
      return `<div class="dp-lane">${head}${guide}${marks}</div>`;
    }).join('');
    const more = t.lanes.length > shown.length
      ? `<p class="small">${shown.length} of ${t.lanes.length} opponents shown (most focal x scenario pairs first). ` +
        'All rows: <a href="#details">the per-Pokemon tables</a>.</p>' : '';
    return `<div class="dp" id="targets-${t.stat}"><h4>${esc(STAT_SHORT[t.stat])}</h4>${axis}${lanes}${more}</div>`;
  }

  function renderStatTargets(sum, report) {
    if (!sum.targets.length) return '<p class="muted">No stat threshold is decided by IVs in this meta.</p>';
    return '<p class="small">Only thresholds decided by IVs. One block per opponent; one line per focal Pokemon below it. ' +
      'Triangle pointing right: at or above the threshold wins; pointing left: at or below wins. Two triangles joined by a line: ' +
      'the threshold under the two opponent-IV settings. Triangle colour and the text beside each line: the rank 1 result. ' +
      'Shaded band (attack only): the opponent\'s own pre-shadow attack under the two settings.</p>' +
      sum.targets.map(t => renderStatPlot(t, report)).join('');
  }

  function renderCards(sum) {
    return '<div class="cards" id="cards">' + sum.cards.map(cd => {
      const fi = cd.focal_index;
      const u = cd.usage === null || cd.usage === undefined ? '' : ` <span class="muted small">(${esc(fmtUsage(cd.usage))})</span>`;
      let body;
      if (!cd.decided) body = `<p class="small">No matchup decided by IVs (${cd.simulated} simulated).</p>`;
      else {
        body = `<p class="small">Decided by IVs in <b>${cd.decided}</b> of ${cd.simulated} simulated matchups.</p><ul class="finds">` +
          cd.findings.map(f => `<li>${mini(f.rank1)} ${thresholdText(f.stat, f.direction, f.thresholds)}: wins vs ` +
            `${esc(f.opponent)} ${esc(f.scenarios.join(' '))} | ${esc(pctRange(f.win_lo, f.win_hi))} of spreads win | ` +
            `rank 1: ${esc(rank1Text(f.rank1, f.rank1_outcomes))}</li>`).join('') + '</ul>' +
          `<p class="small">${cd.findings.length < cd.n_findings ? `${cd.findings.length} of ${cd.n_findings} findings shown. ` : ''}` +
          `<a href="#focal-${fi}">all ${cd.rows} threshold row${cd.rows === 1 ? '' : 's'} -&gt;</a></p>`;
      }
      return `<div class="card"><h4><a href="#focal-${fi}">${esc(cd.focal)}</a>${u}</h4>${body}</div>`;
    }).join('') + '</div>';
  }

  /** The at-a-glance section for a model with a report. */
  function renderGlance(model, ctx) {
    const sum = summariseReport(model.report);
    const st = model.report.stamps;
    return '<section id="at-a-glance" class="glance"><h2>At a glance</h2>' + TERMS_NOTE + renderHeadline(sum) +
      '<h3>Where IVs decide the matchup</h3>' + renderGrid(sum, model.report) +
      '<h3>Stat targets</h3>' + renderStatTargets(sum, model.report) +
      '<h3>Per Pokemon</h3>' + renderCards(sum) +
      `<p class="muted small">League: ${esc(model.report.league)}. Bake: engine ${esc(st.engine_hash)}, ` +
      `gamemaster ${esc(st.gamemaster_hash)}.</p></section>`;
  }
  MR.renderGlance = renderGlance;

  /** The whole report body for a model: at a glance first, then the
   *  detail sections, each in a <details> (collapsed), then the glossary. */
  function renderReport(model, ctx, scoresStates) {
    const out = [];
    if (model.errors.length) out.push(`<div class="err">${model.errors.map(esc).join('<br>')}</div>`);
    const problems = model.mons.filter(m => m.error || m.loadError || m.unknown).length;
    const withFile = model.mons.filter(m => m.entry).length;
    const metaDetails = open => `<details id="detail-meta"${open ? ' open' : ''}><summary>The meta as entered: ` +
      `${model.mons.length} Pokemon, ${withFile} with an export file${problems ? `, ${problems} with a problem` : ''}</summary>` +
      renderMetaTable(model, ctx) + '</details>';
    if (model.refusal || !model.report) {
      out.push(metaDetails(true));
      if (model.refusal) {
        out.push('<div class="err"><b>These files cannot be combined in one report:</b><ul>' +
          model.refusal.map(p => `<li>${esc(p)}</li>`).join('') + '</ul></div>');
      } else {
        out.push('<p class="muted">No Pokemon in this meta has an export file, so there is no report.</p>');
      }
      out.push(HOW_TO_READ);
      return out.join('');
    }
    try {
      out.push(renderGlance(model, ctx));
    } catch (e) {
      out.push(`<p class="err">At a glance is unavailable: ${esc(e.message)}</p>`);
    }
    out.push('<h2 id="details">Details</h2>');
    out.push(metaDetails(problems > 0));
    const groups = attackTargets(model);
    const nT = groups.reduce((a, g) => a + g.rows.length, 0);
    out.push(`<details id="detail-targets"><summary>Charge-move-priority attack thresholds, by opponent: ${nT} row${nT === 1 ? '' : 's'}, ` +
      `${groups.length} opponent${groups.length === 1 ? '' : 's'}</summary>` + renderTargets(model) + '</details>');
    out.push('<h3>Thresholds per focal Pokemon</h3>');
    model.report.focals.forEach((_, fi) => out.push(renderFocal(model, fi, scoresStates ? scoresStates[fi] : 'loading', ctx)));
    out.push(HOW_TO_READ);
    return out.join('');
  }
  MR.renderReport = renderReport;

  // ---- DOM controller ----------------------------------------------------

  function startPage(doc, win) {
    const cfgEl = doc.getElementById('meta-config');
    const cfg = JSON.parse(cfgEl.textContent);
    const root = doc.getElementById('meta-app');
    const status = doc.getElementById('meta-status');
    const reportEl = doc.getElementById('meta-report');
    const ctx = { existingDives: cfg.existingDives ? new Set(cfg.existingDives) : null,
      slugExceptions: cfg.slugExceptions || {}, moveNames: cfg.moveNames || {} };
    const metas = new Map(cfg.metas.map(m => [m.id, m]));
    if (typeof DecompressionStream === 'undefined') {
      status.innerHTML = '<p class="err">This browser is too old for this page (it has no DecompressionStream). ' +
        'Any current version of Chrome, Edge, Firefox or Safari works.</p>';
      return;
    }
    const session = createSession({
      dataPath: cfg.dataPath,
      fetchJson: async p => { const r = await fetch(p, { cache: 'no-cache' }); if (!r.ok) throw new Error(`${p}: HTTP ${r.status}`); return r.json(); },
      fetchBytes: async p => {
        const r = await fetch(p);
        if (!r.ok) throw new Error(`${p}: HTTP ${r.status} (the data may have been updated; reload the page)`);
        return new Uint8Array(await r.arrayBuffer());
      },
    });
    let gen = 0, model = null, scoresStates = [], timer = null;
    let state = null;   // {meta: id|null, league, mons: [parsed], usage: []}

    function stateFromUrl() {
      const q = parseQuery(win.location.search);
      if (q.meta !== null) {
        const nm = metas.get(q.meta);
        if (!nm) return { meta: null, league: 'great', mons: [], usage: [], errors: [`unknown named meta "${q.meta}"`] };
        return { meta: nm.id, league: nm.league, errors: [],
          mons: nm.entries.map(e => parseMonToken(e.mon)), usage: nm.entries.map(e => (e.usage === undefined ? null : e.usage)) };
      }
      return { meta: null, league: q.league || 'great', mons: q.mons, usage: q.usage, errors: q.errors, fromUrl: true };
    }

    // picker rows still being typed (empty) stay in `state` so row indices
    // line up with the DOM, but never reach the URL or the report
    function committed() {
      const keep = state.mons.map((m, i) => i).filter(i => !(state.mons[i].error && state.mons[i].token.trim() === ''
        && !state.fromUrl));
      return { meta: state.meta, league: state.league, errors: state.errors || [],
        mons: keep.map(i => state.mons[i]), usage: keep.map(i => state.usage[i]) };
    }

    function writeUrl() {
      const s = state.meta ? { meta: state.meta } : committed();
      win.history.replaceState(null, '', serializeQuery(s) + win.location.hash);
    }

    function renderPicker() {
      const opts = ['<option value="">(custom)</option>'].concat(cfg.metas.map(m =>
        `<option value="${esc(m.id)}"${state.meta === m.id ? ' selected' : ''}>${esc(m.title)}</option>`)).join('');
      const lg = LEAGUES.map(l => `<option value="${l}"${state.league === l ? ' selected' : ''}>${l}</option>`).join('');
      const known = session.leagueMons(state.league);
      const dl = known.map(e => `<option value="${esc(e.key)}">${esc(e.species + (e.shadow ? ' (Shadow)' : '') + ' - ' + movesetName(e.label, cfg.moveNames))}</option>`).join('');
      const rows = state.mons.map((m, i) => `<div class="mon-row" data-i="${i}"><input class="mon-id" list="mon-ids" value="${esc(m.error ? m.token : monKey(m.id, m.moveset))}" aria-label="Pokemon id"> ` +
        `<input class="mon-usage" type="number" min="0" step="any" placeholder="usage %" value="${state.usage[i] === null || state.usage[i] === undefined ? '' : esc(state.usage[i])}" aria-label="usage percent"> ` +
        `<button type="button" data-action="remove" data-i="${i}" aria-label="remove ${esc(m.error ? m.token : monKey(m.id, m.moveset)) || `row ${i + 1}`}">remove</button></div>`).join('');
      const nm = state.meta && metas.get(state.meta);
      root.innerHTML = `<div class="picker"><label>Named meta <select id="pick-meta">${opts}</select></label> ` +
        `<label>League <select id="pick-league">${lg}</select></label>` +
        (nm && nm.source ? `<p class="muted small" id="meta-source">Source: ${esc(nm.source)}</p>` : '') +
        `<datalist id="mon-ids">${dl}</datalist><div class="mons">${rows}</div>` +
        '<button type="button" data-action="add">add a Pokemon</button></div>';
    }

    function readPicker() {
      const ids = Array.from(root.querySelectorAll('.mon-id')).map(x => x.value);
      const us = Array.from(root.querySelectorAll('.mon-usage')).map(x => (x.value.trim() === '' ? null : Number(x.value)));
      state = { meta: null, league: root.querySelector('#pick-league').value, fromUrl: false,
        mons: ids.map(parseMonToken), usage: us.map(u => (u === null || !isFinite(u) || u < 0 ? null : u)), errors: [] };
    }

    function changed(rerenderPicker) {
      writeUrl();
      if (rerenderPicker) {
        const a = doc.activeElement;
        const row = a && a.closest && root.contains && root.contains(a) ? a.closest('.mon-row') : null;
        const cls = row ? ['mon-id', 'mon-usage'].find(c => a.classList.contains(c)) : null;
        renderPicker();
        if (cls) {
          const el = root.querySelector(`.mon-row[data-i="${row.dataset.i}"] .${cls}`);
          if (el && el.focus) el.focus();
        }
      }
      clearTimeout(timer);
      timer = setTimeout(rebuild, 300);
    }

    // a link into a closed <details> opens every <details> around its target
    function openTo(id) {
      const el = id ? doc.getElementById(id) : null;
      for (let e = el; e; e = e.parentElement) if (e.tagName === 'DETAILS') e.open = true;
      return el;
    }
    let hashDone = false;
    function paint() {
      if (!model) return;
      reportEl.innerHTML = renderReport(model, ctx, scoresStates);
      if (!hashDone && win.location.hash.length > 1) {      // a shared link with a #target
        hashDone = true;
        const el = openTo(decodeURIComponent(win.location.hash.slice(1)));
        if (el && el.scrollIntoView) el.scrollIntoView();
      }
    }

    async function rebuild() {
      const my = ++gen;
      const stale = () => my !== gen;
      const meta = committed();
      if (!meta.mons.length) {
        model = null; reportEl.innerHTML = '';
        status.innerHTML = meta.errors.map(e => `<p class="err">${esc(e)}</p>`).join('') + 'Add Pokemon to build a report.';
        return;
      }
      status.textContent = 'Loading...';
      scoresStates = [];
      const res = await runMeta(session, meta, {
        isStale: stale,
        onCores: () => { if (!stale()) status.textContent = 'Analysing...'; },
        onReport: m => { if (stale()) return; model = m; scoresStates = m.files.map(() => 'loading'); status.textContent = ''; paint(); },
        onScores: (m, i, err) => {
          if (stale()) return;
          scoresStates[i] = err ? err : 'ready';
          const sec = reportEl.querySelector('#focal-' + i);
          if (sec) {
            const open = sec.open;           // keep a section the reader opened open
            sec.outerHTML = renderFocal(model, i, scoresStates[i], ctx);
            const now = reportEl.querySelector('#focal-' + i);
            if (open && now) now.open = true;
          } else paint();
        },
      }).catch(e => { if (!stale()) status.innerHTML = `<p class="err">${esc(e.message)}</p>`; return null; });
      if (res === null && !stale() && !model) status.textContent = '';
    }

    root.addEventListener('change', ev => {
      const t = ev.target;
      if (t.id === 'pick-meta') {
        const nm = metas.get(t.value);
        if (nm) {
          state = { meta: nm.id, league: nm.league, errors: [], mons: nm.entries.map(e => parseMonToken(e.mon)),
            usage: nm.entries.map(e => (e.usage === undefined ? null : e.usage)) };
        } else {
          state = Object.assign({}, state, { meta: null });
        }
        changed(true);
      } else if (t.id === 'pick-league') {
        readPicker(); changed(true);
      } else if (t.classList.contains('mon-id') || t.classList.contains('mon-usage')) {
        // an edit turns a named meta into a custom one: re-render the picker
        // (select back to "(custom)", no Source line), keeping focus in place
        const wasNamed = state.meta !== null;
        readPicker(); changed(wasNamed);
      }
    });
    root.addEventListener('click', ev => {
      const t = ev.target;
      if (t.dataset.action === 'add') { readPicker(); state.mons.push(parseMonToken('')); state.usage.push(null); renderPicker(); }
      else if (t.dataset.action === 'remove') {
        readPicker(); const i = +t.dataset.i; state.mons.splice(i, 1); state.usage.splice(i, 1); changed(true);
      }
    });
    reportEl.addEventListener('click', ev => {
      const t = ev.target;
      if (t.dataset.action !== 'check') {
        const a = t.closest ? t.closest('a[href^="#"]') : null;
        if (a) openTo(decodeURIComponent(a.getAttribute('href').slice(1)));
        return;
      }
      if (!model) return;
      const box = t.closest('.check');
      const fi = +box.dataset.focal;
      const ivs = parseIvInputs(Array.from(box.querySelectorAll('.iv')).map(x => x.value));
      const out = box.querySelector('.check-out');
      if (!ivs) { out.innerHTML = '<p class="err small">Enter three IVs from 0 to 15.</p>'; return; }
      const res = checkModelSpread(model, fi, ivs);
      out.innerHTML = res ? renderCheckResult(res) : '<p class="err small">Exact scores are not loaded yet.</p>';
    });

    if (win.addEventListener) win.addEventListener('hashchange', () => openTo(decodeURIComponent(win.location.hash.slice(1))));
    state = stateFromUrl();
    status.textContent = 'Loading the data index...';
    session.loadManifest().then(() => {
      status.textContent = '';
      renderPicker();
      if (state.mons.length) rebuild();
      else status.innerHTML = (state.errors || []).map(e => `<p class="err">${esc(e)}</p>`).join('') +
        'Pick a named meta or add Pokemon to build a report.';
    }, e => {
      status.innerHTML = `<p class="err">Could not load the data index (${esc(e.message)}). ` +
        'If you opened the file directly: this page must be served over HTTP to fetch its data.</p>';
    });
  }
  MR.startPage = startPage;

  if (typeof module !== 'undefined' && module.exports) module.exports = MR;
  if (typeof window !== 'undefined') window.MetaReport = MR;
  if (typeof document !== 'undefined' && document.getElementById && document.getElementById('meta-config')) {
    startPage(document, window);
  }
})();
