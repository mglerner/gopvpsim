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

  /** compile_meta_report as a generator: yields after each (focal, opponent)
   *  so a caller can hand the event loop back; returns the report. */
  function* compileSteps(files, opponents) {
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
          const modes = {};
          for (const m of h.modes) modes[m.name] = analyzeCell(f, m.index, oi, si);
          foc.cells.push({ opponent: o, scenario: sc.label, form_change_caveat: caveat,
            modes, robust: robustness(modes, h.modes) });
        });
        yield;
      }
      report.focals.push(foc);
    }
    return report;
  }

  function compileMetaReport(files, opponents) {
    const it = compileSteps(files, opponents);
    for (;;) { const r = it.next(); if (r.done) return r.value; }
  }
  MR.compileMetaReport = compileMetaReport;

  // ---- charge-move priority pairs (meta_analysis.cmp_pairs) --------------
  // Pure stat arithmetic over the CORE spread tables, independent of every
  // simulated score: CMP goes to the higher pre-shadow attack, an exact tie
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

  /** CMP between every ordered pair of the files' Pokemon (first file per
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
  async function compileMetaReportAsync(files, opponents, budgetMs, isStale) {
    const it = compileSteps(files, opponents);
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

  /** '?meta=id' or '?league=..&mons=..' -> state; never drops a mon. A
   *  'usage' parameter (old links) is ignored. */
  function parseQuery(search) {
    const q = new URLSearchParams(search || '');
    const out = { meta: null, league: null, mons: [], errors: [] };
    if (q.has('meta')) { out.meta = q.get('meta'); return out; }
    const lg = q.get('league');
    if (lg !== null) {
      if (LEAGUES.indexOf(lg) >= 0) out.league = lg;
      else out.errors.push(`unknown league "${lg}"`);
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
    const mons = state.mons || [];
    if (mons.length) {
      parts.push('mons=' + mons.map(m => (m.error ? encodeURIComponent(m.token)
        : encodeURIComponent(m.id) + (m.moveset ? ':m' + m.moveset : ''))).join(','));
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
    const S = { manifest: null, index: null, cores: new Map(), damageData: opts.damageData || null };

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
    if (hooks.onCores) hooks.onCores(model);
    const probs = compatibilityProblems(files.map(m => m.core.header));
    if (probs.length) { model.refusal = probs; if (hooks.onReport) hooks.onReport(model); return model; }
    if (files.length) {
      model.report = await compileMetaReportAsync(files.map(m => m.core), names, 30, stale);
      if (model.report === null || stale()) return null;
      model.cmp = cmpPairs(files.map(m => m.core));
      // damage steps need the page's static move / type table (config damageData)
      model.damage = null;
      if (session.damageData) {
        try { model.damage = damageSteps(files.map(m => m.core), session.damageData); } catch (e) { model.damageError = e.message; }
      }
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
      return `<tr><td>${esc(species)}</td><td>${shadow ? 'yes' : ''}</td>` +
        `<td>${m.entry ? esc(movesetName(m.entry.label, ctx.moveNames)) + (m.entry.moveset ? ` (m${m.entry.moveset})` : '') : ''}</td>` +
        `<td>${esc(asOpp)}</td><td>${link}</td><td>${status}</td></tr>`;
    }).join('');
    return '<div class="scroll"><table class="t"><thead><tr><th>Pokemon</th><th>Shadow</th><th>Moveset (as focal)</th>' +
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

  /** Section 2 rows: CMP-labeled robust attack thresholds, by opponent. */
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
      const oppAtk = g.rows[0].oppAtk;
      const rows = g.rows.map(r => `<tr><td>${esc(r.focal)}${r.caveat ? ' ' + CAVEAT_MARK : ''}</td>` +
        `<td>${esc(baitText(r.baits))}</td><td class="num">${esc(displayFixed(r.thresholds[0]))} / ${esc(displayFixed(r.thresholds[1]))}</td>` +
        `<td>${esc(r.scenarios.join(' '))}</td>` +
        `<td class="num">${esc(displayPct(r.clear[0], r.n))}% / ${esc(displayPct(r.clear[1], r.n))}%</td>` +
        `<td>${esc(yesNo(r.rank1[0]))} / ${esc(yesNo(r.rank1[1]))}</td><td>${esc(r.cmp)}</td></tr>`).join('');
      return `<h3>${esc(g.opponent)}</h3>` +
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
      `: ${count}</summary>` +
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
    '<dt>Threshold</dt><dd>The single stat value that best separates the focal spreads that win a matchup from those that do not ' +
    '(listed only when it sorts at least 97% of spreads correctly under both opponent-IV settings; see Robust). Rule "&gt;=" means ' +
    'spreads at or above it win, "&lt;=" spreads at or below it. It may or may not coincide with a damage breakpoint or ' +
    'bulkpoint.</dd>' +
    '<dt>Robust</dt><dd>A threshold is listed only when, under both opponent-IV settings, between 2% and 98% of spreads win ' +
    'and the same-direction rule classifies at least 97% of spreads correctly.</dd>' +
    '<dt>Charge-move priority (CMP)</dt><dd>When both Pokemon throw a charged move on the same turn, the one with the higher ' +
    'pre-shadow attack goes first. CMP "both" means the attack threshold equals "outrank the opponent\'s attack" under both ' +
    'opponent-IV settings, "one" under one of them, "none" under neither.</dd>' +
    '<dt>Charge-move priority between Pokemon</dt><dd>Stat arithmetic, independent of the simulated matchups: for two ' +
    'Pokemon, which one has the higher pre-shadow attack over all IV spreads at the level cap of each Pokemon\'s dive ' +
    '(and over the top 200 spreads by stat product). An equal attack is a tie, decided at random in battle. Pre-shadow ' +
    'attack does not depend on shadow status, so a shadow Pokemon and its regular form have the same values. For a ' +
    'Pokemon that changes form in battle (e.g. Aegislash) the attack of the form it starts in is used; such pairs are ' +
    'flagged.</dd>' +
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
  // plain words on the surface, the definition one hover away
  const GLOSS = {
    focal: 'focal Pokemon: a Pokemon in the meta whose every IV spread was simulated',
    decided: 'decided by IVs: one stat threshold sorts at least 97% of the spreads into win / no win, under both opponent-IV settings',
    rank1: 'SP rank 1: the spread with the highest stat product (attack x defense x HP)',
    cmp: 'charge-move priority (CMP): on a same-turn charged move, the higher pre-shadow attack goes first',
    settings: 'opponent-IV settings: every matchup is simulated with the opponent at PvPoke default IVs and at its rank 1 IVs',
    atk: 'pre-shadow attack: the attack stat before the shadow multiplier',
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
  function needsText(f) {
    const t = f.thresholds;
    const rule = `${STAT_SHORT[f.stat]} ${f.direction === 1 ? '&gt;=' : '&lt;='} ${esc(displayFixed(t[0]))}`;
    return t[0] === t[1] ? rule : `${rule} (${esc(displayFixed(t[1]))} vs rank 1-IV opponent)`;
  }
  function cmpTag(cmp) {
    if (cmp === 'both') return `<span class="tag" title="${esc(GLOSS.cmp)}">CMP</span>`;
    if (cmp === 'one') return `<span class="tag" title="${esc(GLOSS.cmp + '; under one of the two opponent-IV settings')}">CMP, one setting</span>`;
    return '';
  }

  function renderHeadline(sum) {
    const h = sum.headline;
    return `<p class="headline"><b>${h.decided}</b> of ${h.simulated} simulated matchups in this meta are ` +
      `${gl('decided by IVs', 'decided')} (${h.focals} ${gl('focal Pokemon', 'focal')} x ${h.opponents} opponents x 9 shield scenarios` +
      (h.not_simulated_pairs ? `; ${h.not_simulated_pairs} focal-opponent pair${h.not_simulated_pairs === 1 ? '' : 's'} not in an opponent pool, not counted` : '') +
      `) - <b>${h.cmp}</b> on ${gl('charge-move priority', 'cmp')}. In <b>${h.rank1_loses}</b> of those ${h.decided} the ` +
      `${gl('SP rank 1', 'rank1')} spread loses under both ${gl('opponent-IV settings', 'settings')}.</p>`;
  }

  /** One findings table (merged findings, already in display order). */
  // the findings tables split by stat (single-stat thresholds only; there
  // is no two-stat "combination" analysis)
  const THRESHOLD_GLOSS = 'threshold: the best single-stat split of wins from losses; see How to read this';
  const KINDS = [
    { key: 'attack', title: 'Attack thresholds', header: 'Attack threshold', stats: ['atk'], gloss: THRESHOLD_GLOSS },
    { key: 'defhp', title: 'Defense / HP thresholds', header: 'Defense / HP threshold', stats: ['def', 'hp'], gloss: THRESHOLD_GLOSS },
  ];

  /** One sub-section per kind with rows (row order kept), each its own table. */
  function renderFindingKinds(list) {
    return KINDS.map(k => {
      const rows = list.filter(f => k.stats.indexOf(f.stat) >= 0);
      if (!rows.length) return '';
      return `<h4 id="findings-${k.key}">${esc(k.title)} (${rows.length})</h4>` + renderFindings(rows, k);
    }).join('');
  }

  function renderFindings(list, kind) {
    const rows = list.map(f => {
      const lo = (100 * f.win_lo[0] / f.win_lo[1]), hi = (100 * f.win_hi[0] / f.win_hi[1]);
      const bar = `<span class="sbar" aria-hidden="true"><span style="left:${lo.toFixed(2)}%;width:${(hi - lo).toFixed(2)}%"></span></span>`;
      return `<tr${f.highlight ? ' class="r1loss"' : ''}><td><a href="#f${f.focal_index}-o${f.opponent_index}">${esc(f.focal)}</a></td><td>${needsText(f)}</td>` +
        `<td>${esc(f.opponent)} ${esc(f.scenarios.join(' '))}</td><td class="num">${bar} ${esc(pctRange(f.win_lo, f.win_hi))}</td>` +
        `<td>${mini(f.rank1)} ${esc(rank1Text(f.rank1, f.rank1_outcomes))}</td><td>${cmpTag(f.cmp)}</td></tr>`;
    }).join('');
    return '<div class="scroll"><table class="t finds"><thead><tr><th>Pokemon</th>' +
      `<th><span class="gl" title="${esc(kind.gloss)}">${esc(kind.header)}</span></th><th>Wins vs (shields)</th>` +
      '<th>Spreads that win</th><th>SP rank 1</th><th></th></tr></thead><tbody>' + rows + '</tbody></table></div>';
  }

  function renderShared(sum) {
    if (!sum.shared.length) return '';
    const lines = sum.shared.map(s => {
      const oi = sum.opponents.indexOf(s.opponent);
      const who = s.focals.map(f => `<a href="#f${f.focal_index}-o${oi}">${esc(f.focal)}</a>: ` +
        f.scenarios.map(x => esc(x.scenario) + (x.cmp ? ' <span class="tag">CMP</span>' : '')).join(', ')).join('; ');
      return `<li><b>${esc(s.opponent)}</b> <span class="muted">(${gl('pre-shadow attack', 'atk')} ` +
        `${esc(displayFixed(s.opp_atk[0]))} / ${esc(displayFixed(s.opp_atk[1]))}, PvPoke IVs / rank 1 IVs)</span> - ${who}</li>`;
    }).join('');
    return '<h3 id="shared">Shared targets</h3><p class="small muted">Opponents that two or more different focal Pokemon ' +
      'need to out-attack (attack at or above a threshold wins), with the shield scenarios.</p>' +
      `<ul class="shared">${lines}</ul>`;
  }

  function renderGrid(sum) {
    const scen = [];
    for (let f = 0; f < 3; f++) for (let o = 0; o < 3; o++) scen.push(`${f}v${o}`);
    const decided = cl => DECIDED_CLASSES.indexOf(cl) >= 0;
    const rowsShown = sum.grid.map((r, fi) => [r, fi]).filter(([r]) => r.cells.some(g => g.classes.some(decided)));
    const colsShown = sum.opponents.map((o, oi) => oi).filter(oi => sum.grid.some(r => r.cells[oi].classes.some(decided)));
    const c = sum.counts;
    const dec = DECIDED_CLASSES.reduce((a, k) => a + c[k], 0);
    if (!dec) return '';
    const hiddenF = sum.grid.filter(r => !r.cells.some(g => g.classes.some(decided))).map(r => r.focal);
    const hiddenO = sum.opponents.filter((o, oi) => colsShown.indexOf(oi) < 0);
    const caption = `Rows: focal Pokemon; columns: opponents; both in the order listed. ` +
      `${dec} of ${sum.headline.simulated} simulated scenario matchups are decided by IVs: rank 1 wins ${c.win}, loses ${c.loss}, ` +
      `ties ${c.tie}, depends on opponent IVs ${c.depends}` + (c.bait ? `, depends on baiting ${c.bait}` : '') +
      (c.na ? `, rank 1 not in the export ${c.na}` : '') + '. Select a square for its threshold rows.';
    const head = '<tr><th scope="col" class="mg-corner">focal \\ opponent</th>' + colsShown.map(oi =>
      `<th scope="col" class="mg-col"><span class="vt">${esc(sum.opponents[oi])}</span></th>`).join('') + '</tr>';
    const body = rowsShown.map(([row, fi]) => `<tr><th scope="row" class="mg-row">${esc(row.focal)}</th>` + colsShown.map(oi => {
      const g = row.cells[oi];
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
      return `<td><a class="mg" href="${d ? `#f${fi}-o${oi}` : `#focal-${fi}`}" aria-label="${esc(label)}">` +
        g.classes.map((cl, k) => mini(cl, `${scen[k]}: ${CLASS_INFO[cl][1]}`)).join('') + '</a></td>';
    }).join('') + '</tr>').join('');
    const hidden = (hiddenF.length || hiddenO.length)
      ? '<p class="small muted">Not shown, no square decided by IVs: ' + [
        hiddenF.length ? `${hiddenF.length} of ${sum.grid.length} focal Pokemon (${esc(hiddenF.join(', '))})` : '',
        hiddenO.length ? `${hiddenO.length} of ${sum.opponents.length} opponents (${esc(hiddenO.join(', '))})` : '']
        .filter(x => x).join('; ') + '.</p>' : '';
    const keyCls = ['win', 'loss', 'tie', 'depends', 'bait', 'na', 'none', 'nosim']
      .filter(k => ['bait', 'na'].indexOf(k) < 0 || c[k] > 0);
    const key = '<p class="mg-key small">' + keyCls.map(k => `<span class="kk">${mini(k)} ${esc(CLASS_INFO[k][1])}</span>`).join(' ') +
      '<br>Each square holds the 9 shield scenarios: down, the focal Pokemon\'s shields (0, 1, 2); across, the ' +
      'opponent\'s (0, 1, 2). "1v2" = focal 1 shield, opponent 2.</p>';
    return '<h3 id="mgrid">Where IVs decide the matchup</h3>' +
      `<div class="scroll"><table class="mgrid"><caption>${esc(caption)}</caption>` +
      `<thead>${head}</thead><tbody>${body}</tbody></table></div>${key}${hidden}`;
  }

  // ---- charge-move priority between Pokemon: matrix + lazy pair panel ----
  const CMP_CLASS = {           // glyph, CSS class, words (row Pokemon's view)
    always: ['+', 'k-always', 'always first'],
    never: ['-', 'k-never', 'never first'],
    depends: ['~', 'k-depends', 'depends on IVs'],
  };
  const CMP_OUT = { wins: 'wins', ties: 'ties', loses: 'loses' };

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

  function cmpShare(p, A) {      // % of the row's top spreads above the column's rank 1
    return p.top.above_b_rank1 === null ? '?' : displayPct(p.top.above_b_rank1, A.top_n, 0);
  }

  function cmpCellLabel(cmp, p) {
    const A = cmp.pokemon[p.a], B = cmp.pokemon[p.b], top = CMP_CLASS[p.top.class][2], all = CMP_CLASS[p.class][2];
    const share = p.top.above_b_rank1 === null ? `rank 1 ${B.name} is not in the export`
      : `${p.top.above_b_rank1} of ${A.name}'s top ${A.top_n} spreads (${cmpShare(p, A)}%) are above rank 1 ` +
        `${B.name}'s pre-shadow attack (${p.top.tie_b_rank1} tie)`;
    return `${A.name} vs ${B.name}, top ${cmp.top_n} by stat product: ${A.name} ${top}` +
      (p.top.class === 'depends' ? `; ${share}` : '') + `. All spreads: ${all}.` +
      (p.form_change ? ' Form change: see the glossary.' : '') + ' Shows the distributions.';
  }

  /** The matrix of every ordered pair (rows go first against columns). */
  function renderCmp(model) {
    const cmp = model.cmp;
    if (!cmp || !cmp.pokemon.length) return '';
    const n = cmp.pokemon.length, T = cmp.top_n;
    const have = new Set(cmp.pokemon.map(m => m.name));
    const left = [];
    for (const m of model.mons) if (m.name && !have.has(m.name) && left.indexOf(m.name) < 0) left.push(m.name);
    const counts = { top: { always: 0, never: 0, depends: 0 }, all: { always: 0, never: 0, depends: 0 } };
    for (const p of cmp.pairs) { counts.top[p.top.class]++; counts.all[p.class]++; }
    const head = '<tr><th scope="col" class="mg-corner">row vs column</th>' + cmp.pokemon.map(m =>
      `<th scope="col" class="mg-col"><span class="vt">${esc(m.name)}</span></th>`).join('') + '</tr>';
    const body = cmp.pokemon.map((A, i) => `<tr><th scope="row" class="mg-row">${esc(A.name)}${A.form_change ? ' *' : ''}</th>` +
      cmp.pokemon.map((B, j) => {
        const k = i * n + j, p = cmp.pairs[k], c = CMP_CLASS[p.top.class];
        const num = p.top.class === 'depends' ? `<span class="cn">${esc(cmpShare(p, A))}</span>` : '';
        const sec = p.class !== p.top.class ? `<sup class="cs">${esc(CMP_CLASS[p.class][0])}</sup>` : '';
        return `<td><button type="button" class="cc ${c[1]}" data-cmp="${k}" aria-label="${esc(cmpCellLabel(cmp, p))}">` +
          `<span aria-hidden="true">${esc(c[0])}${num}${sec}</span></button></td>`;
      }).join('') + '</tr>').join('');
    const caption = `Rows vs columns, in the order listed: which Pokemon throws first on a same-turn charged move, by ` +
      `pre-shadow attack over the top ${T} spreads by stat product. Top ${T}: always first ${counts.top.always}, never ` +
      `first ${counts.top.never}, depends on IVs ${counts.top.depends}; all spreads: ${counts.all.always}, ` +
      `${counts.all.never}, ${counts.all.depends} of ${cmp.pairs.length} ordered pairs.`;
    const key = '<p class="mg-key small">' + ['always', 'never', 'depends'].map(c =>
      `<span class="kk"><span class="cc ${CMP_CLASS[c][1]} ck" aria-hidden="true">${CMP_CLASS[c][0]}</span> ${CMP_CLASS[c][2]}</span>`).join(' ') +
      `<br>Square: top ${T} spreads by stat product of both Pokemon; number: % of the row's top ${T} spreads above the ` +
      `column's SP rank 1 attack; raised glyph: the class over all spreads, where it differs.` +
      (cmp.pokemon.some(m => m.form_change) ? ' *: changes form in battle (see the glossary).' : '') + '</p>';
    const notIn = left.length ? `<p class="small muted">Not shown, no export file: ${esc(left.join(', '))}.</p>` : '';
    const d = cmpDefaultPair(cmp);
    return `<h3 id="cmp">${gl('Charge-move priority', 'cmp')} between Pokemon</h3>` +
      `<div class="cmp-wrap"><div class="scroll"><table class="mgrid cmpm"><caption>${esc(caption)}</caption>` +
      `<thead>${head}</thead><tbody>${body}</tbody></table></div>` +
      `<div id="cmp-panel" class="cmp-panel" aria-live="polite">` +
      (d === null ? '<p class="small muted">Hover, focus or select a square for the two attack distributions.</p>'
        : renderCmpPanel(cmp, d, false)) + '</div></div>' + key + notIn;
  }
  MR.renderCmp = renderCmp;

  function trimNum(v) { return String(+v.toFixed(2)); }

  /** One pair's panel: overlaid histograms on one pre-shadow-attack axis
   *  (row Pokemon filled, column Pokemon hatched and outlined; each bar
   *  stacked: top spreads strong, all other spreads light), reference
   *  markers, and the numbers in words. Rendered only when shown. */
  function renderCmpPanel(cmp, k, pinned) {
    const p = cmp.pairs[k], A = cmp.pokemon[p.a], B = cmp.pokemon[p.b], b = p.bins, T = cmp.top_n;
    const W = 560, H = 250, L = 46, R = 14, TOP = 40, BOT = 64, pw = W - L - R, ph = H - TOP - BOT;
    const x0 = b.start * b.width, span = b.n * b.width;
    const X = v => L + (v - x0) / span * pw;
    let ymax = 1;
    for (let i = 0; i < b.n; i++) ymax = Math.max(ymax, b.a[i], b.b[i]);
    const Y = c => TOP + ph - c / ymax * ph;
    const bw = pw / b.n, f2 = v => v.toFixed(2);
    const rect = (i, lo, hi, attrs) => hi > lo
      ? `<rect x="${f2(L + i * bw + 0.5)}" y="${f2(Y(hi))}" width="${f2(Math.max(bw - 1, 0.5))}" height="${f2(Y(lo) - Y(hi))}" ${attrs}/>` : '';
    let bars = '';
    for (let i = 0; i < b.n; i++) {
      bars += rect(i, 0, b.a_top[i], 'class="sa-top"') + rect(i, b.a_top[i], b.a[i], 'class="sa-rest"');
    }
    for (let i = 0; i < b.n; i++) {
      bars += rect(i, 0, b.b_top[i], 'class="sb-top" fill="url(#cmph-s)"') +
        rect(i, b.b_top[i], b.b[i], 'class="sb-rest" fill="url(#cmph-l)"') + rect(i, 0, b.b[i], 'class="sb-edge" fill="none"');
    }
    // x ticks: a multiple of the bin width, at most 8
    const step = [1, 2, 4, 5, 10, 20, 40].find(m => b.n / m <= 8) * b.width;
    let ticks = '';
    for (let t = Math.ceil(x0 / step - 1e-9) * step; t <= x0 + span + 1e-9; t += step) {
      const x = f2(X(t));
      ticks += `<line class="ax" x1="${x}" x2="${x}" y1="${TOP + ph}" y2="${TOP + ph + 4}"/>` +
        `<text x="${x}" y="${TOP + ph + 15}" text-anchor="middle">${trimNum(t)}</text>`;
    }
    const marks = [];
    const mark = (m, which, cls, y) => {
      const v = m[which];
      if (v === null) return;
      const x = Math.min(Math.max(X(v), L), L + pw);
      marks.push(`<line class="${cls}" x1="${f2(x)}" x2="${f2(x)}" y1="${TOP}" y2="${TOP + ph}"/>` +
        `<text x="${f2(Math.min(Math.max(x, L + 40), L + pw - 40))}" y="${y}" text-anchor="middle">` +
        `${esc(m.name)} ${which === 'sp_rank_1' ? 'rank 1' : 'default'} ${trimNum(v)}</text>`);
    };
    mark(A, 'sp_rank_1', 'ma', TOP - 22); mark(A, 'pvpoke_default', 'ma ma-d', TOP - 8);
    mark(B, 'sp_rank_1', 'mb', TOP + ph + 30); mark(B, 'pvpoke_default', 'mb mb-d', TOP + ph + 43);
    const defs = '<defs><pattern id="cmph-s" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">' +
      '<rect width="2.5" height="5" class="hs"/></pattern>' +
      '<pattern id="cmph-l" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">' +
      '<rect width="1" height="5" class="hl"/></pattern></defs>';
    const svg = `<svg class="cmp-svg" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="${esc(
      `Histogram of pre-shadow attack, ${A.name} filled, ${B.name} hatched; ${b.n} bins of ${trimNum(b.width)}.`)}">` + defs +
      `<line class="ax" x1="${L}" x2="${L + pw}" y1="${TOP + ph}" y2="${TOP + ph}"/>` +
      `<text x="${L - 4}" y="${TOP + 4}" text-anchor="end">${ymax}</text><text x="${L - 4}" y="${TOP + ph}" text-anchor="end">0</text>` +
      bars + ticks + marks.join('') +
      `<text x="${L + pw}" y="${H - 4}" text-anchor="end" class="yl">pre-shadow attack</text></svg>`;
    const sw = (cls, fill) => `<svg class="sw" width="22" height="12" aria-hidden="true">` +
      `<rect x="1" y="1" width="20" height="10" class="${cls}"${fill ? ` fill="url(#${fill})"` : ''}/></svg>`;
    const key = '<p class="small cmp-key">' +
      `<span class="kk">${sw('sa-top')}${sw('sa-rest')} ${esc(A.name)}, row (filled, solid lines)</span> ` +
      `<span class="kk">${sw('sb-top sb-edge', 'cmph-s')}${sw('sb-rest sb-edge', 'cmph-l')} ${esc(B.name)}, column (hatched, dashed lines)</span>` +
      `<br>Strong shade: top ${T} by stat product; light shade: all other spreads. Bar height: spreads per ` +
      `${trimNum(b.width)} of attack.</p>`;
    const vsRef = (st, who) => st.above_b_rank1 === null ? `rank 1 ${B.name} is not in the export`
      : `${st.above_b_rank1} of ${who} ${A.name} spreads out-prioritize rank 1 ${B.name} (${st.tie_b_rank1} tie)`;
    const ref = (o, what) => o === null ? `${what}: not in the export` : `${what}: ${CMP_OUT[o]}`;
    const sentence = `<p class="small">All spreads: ${esc(vsRef(p, A.n))}; ${esc(A.name)}: ${esc(CMP_CLASS[p.class][2])}. ` +
      `Top ${T} by stat product: ${esc(vsRef(p.top, A.top_n))}; ${esc(A.name)}: ${esc(CMP_CLASS[p.top.class][2])}. ` +
      `${esc(ref(p.rank1_vs_rank1, `Rank 1 ${A.name} vs rank 1 ${B.name}`))}; ` +
      `${esc(ref(p.default_vs_default, `PvPoke default ${A.name} vs PvPoke default ${B.name}`))}.` +
      (p.form_change ? ' Form change in battle: attack of the starting form (see the glossary).' : '') + '</p>';
    return `<div class="cmp-head"><b>${esc(A.name)} vs ${esc(B.name)}</b>` +
      (pinned ? ' <button type="button" class="cmp-close" data-cmp-close="1" aria-label="Unpin this pair">x</button>' : '') +
      `</div>${key}${svg}${sentence}`;
  }
  MR.renderCmpPanel = renderCmpPanel;

  /** The at-a-glance section for a model with a report: headline, the
   *  findings (rank-1-loses rows highlighted), shared targets, the trimmed
   *  grid, then the terms pointer. */
  function renderGlance(model) {
    const sum = summarizeReport(model.report);
    const st = model.report.stamps;
    const nHi = sum.findings.filter(f => f.highlight).length;
    return '<section id="at-a-glance" class="glance">' + renderHeadline(sum) +
      `<h3 id="findings">Matchups decided by IVs (${sum.findings.length} ${sum.findings.length === 1 ? 'row' : 'rows'})</h3>` +
      (sum.findings.length ? `<p class="small hl-key"><span class="hl-swatch" aria-hidden="true"></span> ${nHi} highlighted ` +
        `${nHi === 1 ? 'row' : 'rows'}: the ${gl('SP rank 1', 'rank1')} spread loses under both opponent-IV settings and ` +
        `another spread wins.</p>` + renderFindingKinds(sum.findings) : '<p class="muted">None in this meta.</p>') +
      '<p class="small muted">A threshold is the best single-stat split of wins from losses (at least 97% of spreads ' +
      'sorted correctly under both opponent-IV settings); it may or may not coincide with a damage breakpoint or bulkpoint. ' +
      '"&gt;=" means spreads at or above it win, "&lt;=" means spreads at or below it win. Spreads that win: the share of the focal\'s ' +
      'spreads that win, lowest to highest over the two opponent-IV settings (and the shield scenarios and baiting merged ' +
      'into the row).</p>' +
      renderShared(sum) + renderCmp(model) + renderGrid(sum) + TERMS_NOTE +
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
      out.push(renderGlance(model));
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

  const PICKER_HELP = '<p class="muted small">Pick a named meta or enter a league and a list of Pokemon. The report ' +
    'lists the single-stat thresholds that decide matchups inside that meta, computed in your browser from the exported ' +
    'simulation files. The address bar always holds the current meta: copy it to share the report.</p>';

  /** The picker as HTML: a <details> whose summary is one line (the named
   *  meta's title or "Custom meta", the league, the Pokemon as chips, "edit")
   *  and whose body is the full editor. p: {state, metas (config list),
   *  known (index entries of the league), moveNames, names (chip name per
   *  state.mons entry, or null), open}. */
  function renderPickerHtml(p) {
    const st = p.state;
    const nm = st.meta ? p.metas.find(m => m.id === st.meta) : null;
    const opts = ['<option value="">(custom)</option>'].concat(p.metas.map(m =>
      `<option value="${esc(m.id)}"${st.meta === m.id ? ' selected' : ''}>${esc(m.title)}</option>`)).join('');
    const lg = LEAGUES.map(l => `<option value="${l}"${st.league === l ? ' selected' : ''}>${l}</option>`).join('');
    const dl = p.known.map(e => `<option value="${esc(e.key)}">${esc(e.species + (e.shadow ? ' (Shadow)' : '') + ' - ' +
      movesetName(e.label, p.moveNames))}</option>`).join('');
    const tok = m => (m.error ? m.token : monKey(m.id, m.moveset));
    const rows = st.mons.map((m, i) => `<div class="mon-row" data-i="${i}"><input class="mon-id" list="mon-ids" value="${esc(tok(m))}" aria-label="Pokemon id"> ` +
      `<button type="button" data-action="remove" data-i="${i}" aria-label="remove ${esc(tok(m)) || `row ${i + 1}`}">remove</button></div>`).join('');
    const chips = st.mons.map((m, i) => (m.error && m.token.trim() === '' ? '' :
      `<span class="chip">${esc((p.names && p.names[i]) || tok(m))}</span>`)).join(' ');
    return `<details class="picker"${p.open ? ' open' : ''}><summary><b>${esc(nm ? nm.title : 'Custom meta')}</b> ` +
      `<span class="muted">${esc(st.league || '')} league</span> <span class="chips">${chips}</span> <span class="pk-edit">edit</span></summary>` +
      PICKER_HELP + `<label>Named meta <select id="pick-meta">${opts}</select></label> ` +
      `<label>League <select id="pick-league">${lg}</select></label>` +
      (nm && nm.source ? `<p class="muted small" id="meta-source">Source: ${esc(nm.source)}</p>` : '') +
      `<datalist id="mon-ids">${dl}</datalist><div class="mons">${rows}</div>` +
      '<button type="button" data-action="add">add a Pokemon</button></details>';
  }
  MR.renderPickerHtml = renderPickerHtml;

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
      dataPath: cfg.dataPath, damageData: cfg.damageData || null,
      fetchJson: async p => { const r = await fetch(p, { cache: 'no-cache' }); if (!r.ok) throw new Error(`${p}: HTTP ${r.status}`); return r.json(); },
      fetchBytes: async p => {
        const r = await fetch(p);
        if (!r.ok) throw new Error(`${p}: HTTP ${r.status} (the data may have been updated; reload the page)`);
        return new Uint8Array(await r.arrayBuffer());
      },
    });
    let gen = 0, model = null, scoresStates = [], timer = null;
    let state = null;   // {meta: id|null, league, mons: [parsed]}

    function stateFromUrl() {
      const q = parseQuery(win.location.search);
      if (q.meta !== null) {
        const nm = metas.get(q.meta);
        if (!nm) return { meta: null, league: 'great', mons: [], errors: [`unknown named meta "${q.meta}"`] };
        return { meta: nm.id, league: nm.league, errors: [], mons: nm.entries.map(e => parseMonToken(e.mon)) };
      }
      return { meta: null, league: q.league || 'great', mons: q.mons, errors: q.errors, fromUrl: true };
    }

    // picker rows still being typed (empty) stay in `state` so row indices
    // line up with the DOM, but never reach the URL or the report
    function committed() {
      const keep = state.mons.map((m, i) => i).filter(i => !(state.mons[i].error && state.mons[i].token.trim() === ''
        && !state.fromUrl));
      return { meta: state.meta, league: state.league, errors: state.errors || [],
        mons: keep.map(i => state.mons[i]) };
    }

    function writeUrl() {
      const s = state.meta ? { meta: state.meta } : committed();
      win.history.replaceState(null, '', serializeQuery(s) + win.location.hash);
    }

    // chip names: the named meta's entries, else the report's names, else
    // the export index, else the id
    function chipNames() {
      const nm = state.meta && metas.get(state.meta);
      const ix = (session.index && session.index[state.league]) || {};
      return state.mons.map((m, i) => {
        if (m.error) return null;
        const suf = m.moveset ? ` (m${m.moveset})` : '';
        if (nm && nm.entries[i]) return nm.entries[i].species + (nm.entries[i].shadow ? ' (Shadow)' : '') + suf;
        const r = model && model.mons.find(x => x.id === m.id && x.name);
        if (r) return r.name + suf;
        const e = ix[monKey(m.id, m.moveset)] || ix[monKey(m.id, 0)];
        return e ? e.species + (e.shadow ? ' (Shadow)' : '') + suf : null;
      });
    }

    // the picker starts open with no Pokemon and collapsed with a meta;
    // a re-render keeps whatever the reader set
    function renderPicker() {
      const cur = root.querySelector('details.picker');
      root.innerHTML = renderPickerHtml({ state, metas: cfg.metas, known: session.leagueMons(state.league),
        moveNames: cfg.moveNames, names: chipNames(), open: cur ? cur.open : !committed().mons.length });
    }

    function readPicker() {
      const ids = Array.from(root.querySelectorAll('.mon-id')).map(x => x.value);
      state = { meta: null, league: root.querySelector('#pick-league').value, fromUrl: false,
        mons: ids.map(parseMonToken), errors: [] };
    }

    function changed(rerenderPicker) {
      writeUrl();
      if (rerenderPicker) {
        const a = doc.activeElement;
        const row = a && a.closest && root.contains && root.contains(a) ? a.closest('.mon-row') : null;
        const cls = row ? ['mon-id'].find(c => a.classList.contains(c)) : null;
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
    let cmpPinned = null;          // the pinned CMP pair, or null
    function paint() {
      if (!model) return;
      cmpPinned = null;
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
        onCores: () => { if (!stale()) status.textContent = 'Analyzing...'; },
        onReport: m => {
          if (stale()) return;
          model = m; scoresStates = m.files.map(() => 'loading'); status.textContent = ''; paint();
          const pk = root.querySelector('details.picker');
          if (!pk || !pk.open) renderPicker();             // chips get the report's names
        },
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
          state = { meta: nm.id, league: nm.league, errors: [], mons: nm.entries.map(e => parseMonToken(e.mon)) };
        } else {
          state = Object.assign({}, state, { meta: null });
        }
        changed(true);
      } else if (t.id === 'pick-league') {
        readPicker(); changed(true);
      } else if (t.classList.contains('mon-id')) {
        // an edit turns a named meta into a custom one: re-render the picker
        // (select back to "(custom)", no Source line), keeping focus in place
        const wasNamed = state.meta !== null;
        readPicker(); changed(wasNamed);
      }
    });
    root.addEventListener('click', ev => {
      const t = ev.target;
      if (t.dataset.action === 'add') { readPicker(); state.mons.push(parseMonToken('')); renderPicker(); }
      else if (t.dataset.action === 'remove') {
        readPicker(); const i = +t.dataset.i; state.mons.splice(i, 1); changed(true);
      }
    });
    // CMP pair panel: hover or focus shows a pair unless one is pinned;
    // a click pins it (again: unpins); Escape or the close control unpins
    function showCmp(k, pin) {
      const panel = reportEl.querySelector('#cmp-panel');
      if (!model || !model.cmp || !panel) return;
      if (pin === undefined && cmpPinned !== null) return;
      if (pin !== undefined) cmpPinned = pin ? k : null;
      panel.innerHTML = renderCmpPanel(model.cmp, k, cmpPinned !== null);
      for (const c of reportEl.querySelectorAll('[data-cmp]')) {
        c.setAttribute('aria-pressed', String(cmpPinned !== null && +c.dataset.cmp === cmpPinned));
      }
    }
    const cmpCell = t => (t && t.closest) ? t.closest('[data-cmp]') : null;
    const onCmpHover = ev => { const c = cmpCell(ev.target); if (c) showCmp(+c.dataset.cmp); };
    reportEl.addEventListener('mouseover', onCmpHover);
    reportEl.addEventListener('focusin', onCmpHover);
    if (doc.addEventListener) doc.addEventListener('keydown', ev => {
      if (ev.key === 'Escape' && cmpPinned !== null) showCmp(cmpPinned, false);
    });

    reportEl.addEventListener('click', ev => {
      const t = ev.target;
      if (t.dataset.action !== 'check') {
        if (t.closest && t.closest('[data-cmp-close]')) { if (cmpPinned !== null) showCmp(cmpPinned, false); return; }
        const cc = cmpCell(t);
        if (cc) { const k = +cc.dataset.cmp; showCmp(k, cmpPinned !== k); return; }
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
