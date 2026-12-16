"""Packed uint16 grids: ONE Python encoder and ONE JS decoder template.

Both shipped chains embed large integer grids inline in HTML as
``base64(gzip(little-endian uint16))``:

* the deep dive -- ``SCORES_GZ`` (battle scores) and, under
  ``--compare-energy``, ``ENERGY_GZ`` (post-match leftover energy);
* the ML IV guide -- ``CMPDATA.grids`` / ``CMPDATA.energy_grids``,
  written by ``iv_envelope_analysis.py`` and decoded by the compare
  panels ``render_iv_envelope_article.py`` emits.

Before the DRY review 2026-08-05 (entry 12, ``js-py-score-pack``) that
wire format was written out five times: two Python encoders
(``deep_dive._pack_u16``, ``iv_envelope_analysis.pack_scores``) and
three JS decoders as hand-maintained string literals (scores, energy,
``decodeGrid``). Changing the packing -- widening to uint32, switching
compression -- meant editing five sites, and missing one decodes
garbage on a shipped page with no error. Everything now routes through
this module.

The format is a determinism contract (June 2026 review section G,
invariant 23): values are clamped into ``[0, 65535]``, packed
little-endian, gzip'd at level 9 with ``mtime=0`` (the gzip header's
default timestamp made byte-identical data produce different HTML
run-to-run -- caught by replay-vs-original diffing, arc S4), then
base64'd for inline embedding.

Sparse entries (PLAN2 P4): on a page that bakes both policy tiers, a
PvPoke-tier grid may ship as a delta over its dense strat twin
(:func:`pack_sparse_u16`), a JSON object in place of the string. The page
JS expands it before the grids' readiness promise resolves
(:func:`decode_map_js` with ``sparse=True``) and every offline reader
decodes through :func:`unpack_key`, so no reader sees the encoding.

Stdlib plus numpy only, and deliberately importable on its own: the
ML-guide renderer must not have to import the ~8k-line ``deep_dive``
module just to spell its decoder. That also keeps it outside the
``opponents -> sweep -> render`` import chain described in the package
docstring -- ``score_pack`` depends on nothing in the package.
"""
import base64
import gzip
import json
import struct

import numpy as np

# One decoder body. ``__FN__`` is substituted, not formatted, so the JS
# braces stay readable (an f-string / str.format template would have to
# double every one of them).
_DECODER_JS = """\
async function __FN__(b64) {
  var bin = Uint8Array.from(atob(b64), function(c) { return c.charCodeAt(0); });
  var ds = new DecompressionStream('gzip');
  var writer = ds.writable.getWriter();
  writer.write(bin);
  writer.close();
  var chunks = [];
  var reader = ds.readable.getReader();
  while (true) {
    var r = await reader.read();
    if (r.done) break;
    chunks.push(r.value);
  }
  var total = chunks.reduce(function(s, c) { return s + c.byteLength; }, 0);
  var merged = new Uint8Array(total);
  var offset = 0;
  for (var i = 0; i < chunks.length; i++) {
    merged.set(chunks[i], offset);
    offset += chunks[i].byteLength;
  }
  return Array.from(new Uint16Array(merged.buffer));
}
"""

# The "decode every blob in this object" loop the dive wraps around the
# decoder. Sequential ``await`` on purpose: the grids are decoded once at
# load and the page's readiness promise must not resolve early.
_DECODE_MAP_JS = """\
var __DST__ = {};
var __READY__ = (async function() {
  for (var key in __SRC__) {
    __DST__[key] = await __FN__(__SRC__[key]);
  }
})();
"""

# The same loop for a packed object that holds sparse entries (see
# :func:`pack_sparse_u16`): dense grids first, then each sparse grid as a
# copy of its dense base with the listed cells replaced, all before the
# readiness promise resolves. Every key is created in source order first,
# so ``for (k in __DST__)`` sees the order the page packed. The index list
# is uint32 LE, read here as uint16 pairs through the same decoder.
_DECODE_MAP_SPARSE_JS = """\
var __DST__ = {};
var __READY__ = (async function() {
  var sparse = [];
  for (var key in __SRC__) {
    __DST__[key] = null;
    if (typeof __SRC__[key] === 'string') __DST__[key] = await __FN__(__SRC__[key]);
    else sparse.push(key);
  }
  for (var i = 0; i < sparse.length; i++) {
    var e = __SRC__[sparse[i]];
    var out = __DST__[e.base].slice();
    var gaps = await __FN__(e.idx);
    var vals = await __FN__(e.val);
    if (gaps.length !== 2 * vals.length) {
      throw new Error('sparse grid ' + sparse[i] + ': index/value length mismatch');
    }
    var at = 0;
    for (var j = 0; j < vals.length; j++) {
      at += gaps[2 * j] + gaps[2 * j + 1] * 65536;
      out[at] = vals[j];
    }
    __DST__[sparse[i]] = out;
  }
})();
"""


def pack_u16(values):
    """Pack a numeric sequence as gzip'd little-endian uint16, base64'd.

    The inverse of :func:`decoder_js`'s output. Values are clamped into
    ``[0, 65535]`` and truncated toward zero; ``mtime=0`` keeps the
    output byte-stable run-to-run.

    A flat numeric array (every production caller: the score and energy
    grids) is clamped in numpy -- truncate, clip, cast to little-endian
    uint16 -- which is byte-identical to the per-value
    ``max(0, min(65535, int(v)))`` it replaced (2026-09-25: 0.35 s -> 0.26 s
    for a 2.3 M-value score list; gzip-9 is most of what is left).
    Anything else (NaN or inf, which ``int()`` rejects; nested or
    non-numeric input) takes that original per-value path, so it fails
    exactly as before (tests/test_pack_u16_numpy_parity.py).
    """
    return _gz64(_u16_bytes(values))


def _u16_bytes(values):
    """The clamped little-endian uint16 bytes :func:`pack_u16` packs."""
    arr = np.asarray(values)
    if (arr.ndim == 1 and arr.dtype.kind in 'biuf'
            and (arr.dtype.kind != 'f' or np.isfinite(arr).all())):
        if arr.dtype.kind == 'f':
            arr = np.trunc(arr)
        elif arr.dtype.kind == 'b':
            arr = arr.astype(np.int64)
        return np.clip(arr, 0, 65535).astype('<u2').tobytes()
    clamped = [max(0, min(65535, int(v))) for v in values]
    return struct.pack(f'<{len(clamped)}H', *clamped)


def _gz64(raw):
    gz = gzip.compress(raw, compresslevel=9, mtime=0)
    return base64.b64encode(gz).decode('ascii')


def pack_sparse_u16(values, base_values, base_key):
    """``values`` as a delta over the dense grid ``base_values`` (packed
    under ``base_key`` in the same object): the JSON entry
    ``{"base": base_key, "idx": <packed>, "val": <packed>}``.

    ``idx`` is the gaps between the flat indices of the cells whose
    (clamped) values differ, the first counted from 0, as gzip'd uint32
    LE, base64'd; ``val`` is :func:`pack_u16` of ``values`` at those
    cells. Both grids are clamped exactly as :func:`pack_u16` clamps, so
    the decoded grid equals the dense decode of ``values``. The base must
    ship dense (:func:`unpack_key` refuses a sparse base).
    """
    a = np.frombuffer(_u16_bytes(values), dtype='<u2')
    b = np.frombuffer(_u16_bytes(base_values), dtype='<u2')
    if a.shape != b.shape:
        raise ValueError(f'sparse grid over {base_key}: {a.size} cells '
                         f'vs {b.size}')
    idx = np.flatnonzero(a != b)
    gaps = np.diff(idx, prepend=0).astype('<u4')
    return {'base': base_key, 'idx': _gz64(gaps.tobytes()),
            'val': _gz64(a[idx].tobytes())}


def unpack_u16(b64):
    """:func:`pack_u16`'s inverse: a read-only little-endian uint16 array."""
    return np.frombuffer(gzip.decompress(base64.b64decode(b64)), dtype='<u2')


def unpack_key(packed, key):
    """The flat uint16 grid of ``packed[key]``, where ``packed`` is one
    page object of packed grids (``SCORES_GZ`` / ``ENERGY_GZ``): a dense
    string or a :func:`pack_sparse_u16` entry over a dense key of the same
    object. THE Python decoder of page grids: every tool that reads them
    goes through here (or :func:`decode_grids` / :func:`page_grids`)."""
    v = packed[key]
    if isinstance(v, str):
        return unpack_u16(v)
    base = packed[v['base']]
    if not isinstance(base, str):
        raise ValueError(f'{key}: sparse base {v["base"]} is not dense')
    out = unpack_u16(base).copy()
    gaps = np.frombuffer(gzip.decompress(base64.b64decode(v['idx'])),
                         dtype='<u4')
    vals = unpack_u16(v['val'])
    if gaps.size != vals.size:
        raise ValueError(f'{key}: {gaps.size} indices vs {vals.size} values')
    out[np.cumsum(gaps, dtype=np.int64)] = vals
    return out


def decode_grids(packed):
    """``{key: flat uint16 grid}`` for every key of ``packed``, in its
    order (see :func:`unpack_key`)."""
    return {k: unpack_key(packed, k) for k in packed}


def page_var(html, name):
    """The JSON value a dive page assigns as ``var <name> = ...;\n``
    (the slice contract every offline reader uses); None when absent."""
    marker = f'var {name} = '
    i = html.find(marker)
    if i < 0:
        return None
    i += len(marker)
    return json.loads(html[i:html.index(';\n', i)])


def page_grids(html, name='SCORES_GZ'):
    """:func:`decode_grids` of a page's ``SCORES_GZ`` (or ``ENERGY_GZ``);
    ``{}`` when the page embeds no such object."""
    packed = page_var(html, name)
    return decode_grids(packed) if packed else {}


def _indent(text, prefix):
    """Prefix every non-empty line (blank lines stay blank -- no trailing
    whitespace in the emitted page)."""
    if not prefix:
        return text
    return ''.join(prefix + ln if ln.strip() else ln
                   for ln in text.splitlines(keepends=True))


def decoder_js(fn_name, indent=''):
    """JS source for one async ``fn_name(b64) -> Array`` decoder.

    ``fn_name`` is a parameter because the two chains want different
    names at different scopes: the dive declares a page-global
    ``_unpackU16``, the ML guide a ``decodeGrid`` local to its setup
    IIFE (whose two call sites predate this helper).
    """
    return _indent(_DECODER_JS.replace('__FN__', fn_name), indent)


def decode_map_js(packed_var, target_var, ready_var, fn_name, indent='',
                  sparse=False):
    """JS source that decodes every value of ``packed_var`` into
    ``target_var``, exposing ``ready_var`` as the completion promise.

    ``decoder_js(fn_name)`` must already have been emitted into the same
    scope. Emitted once per grid the dive ships (scores, energy).
    ``sparse=True`` (the object holds :func:`pack_sparse_u16` entries)
    emits the loop that also expands those; False emits the dense loop
    every page carried before sparse entries existed.
    """
    return _indent(
        (_DECODE_MAP_SPARSE_JS if sparse else _DECODE_MAP_JS)
        .replace('__SRC__', packed_var)
        .replace('__DST__', target_var)
        .replace('__READY__', ready_var)
        .replace('__FN__', fn_name),
        indent)
