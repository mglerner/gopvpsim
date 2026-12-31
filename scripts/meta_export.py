#!/usr/bin/env python
"""Export replay blobs as per-dive ``.pgdx`` files for the meta-report page.

Two files per (dive, moveset, level-cap variant), both always written:

* CORE (``<slug>.m<k>[.l51].core.<sha8>.pgdx``): the spread table, the
  opponent table, win / tie / loss for every spread x opponent x scenario x
  mode, and the exact scores of the reference spreads (stat-product rank 1,
  PvPoke default IVs).
* SCORES (``<slug>.m<k>[.l51].scores.<sha8>.pgdx``): every score, exact,
  as outcome codes (the GPXR encoding). Decoding it needs its CORE file.

``manifest.json`` in the export directory lists every file. The byte layout
is specified in docs/meta_export_format.md; ``read_core`` / ``read_scores``
here are the reference decoders.

Usage::

    python scripts/meta_export.py Melmetal_great Quagsire_great --verify
    python scripts/meta_export.py --all --since 20261205 --verify
    python scripts/meta_export.py --all --glob '*_great*' --movesets primary

``--all`` exports the newest blob of every slug in userdata/replay (inside
the optional ``--since`` / ``--until`` window of blob time stamps and the
optional ``--glob`` over slugs). Output goes to userdata/meta_export/ unless
``--out`` says otherwise. Exporting a slug replaces all of that slug's files.
"""
import argparse
import fnmatch
import functools
import glob
import gzip
import hashlib
import json
import logging
import os
import pickle
import re
import struct
import sys
import time
import zlib
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / 'src', REPO / 'scripts'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from gopvpsim import pokemon as P                       # noqa: E402
from gopvpsim.pokemon import CPM, LEAGUE_CAPS, Pokemon  # noqa: E402
import sweep_cache                                      # noqa: E402
from deep_dive_lib import opponents as O                # noqa: E402

logger = logging.getLogger('meta_export')

MAGIC = b'PGDX'
TRAILER_TAG = b'PEND'
CONTAINER_VERSION = 1
PREAMBLE = 20                     # magic + 4 x u32
TRAILER = 8                       # u32 total length + 'PEND'
# v2 (PLAN2 P5): strat-tier modes appended after the PvPoke-tier ones, each
# mode record carries ``policy``; headers carry default_policy, strat_seats
# and tier_diff. meta_report_engine.js FORMAT_VERSION must match.
CORE_FORMAT, SCORES_FORMAT, FORMAT_VERSION = 'pgdx-core', 'pgdx-scores', 2
MANIFEST_FORMAT = 'pgdx-manifest'
WIN_SCORE = 500                   # > 500 win, == 500 tie, < 500 loss
REFERENCES = ('sp_rank_1', 'pvpoke_default')
CELL_ORDER = 'opponent-major: cell = opponent_index * n_scenarios + scenario_index'
DTYPES = {'u8': '<u1', 'u16': '<u2', 'i16': '<i2', 'u32': '<u4', 'f64': '<f8'}

# Outcome codes (SCORES file): code = class << 12 | value.
TIE, WIN, LOSS, ESC = 0, 1, 2, 3
SHIFT, VMASK = 12, 0xFFF
SAME = 0xFFFF                     # nobait mode: "same code as the bait mode"
ORDER_KEYS = [None, 'dah', 'adh', 'dha', 'hda', 'ahd']

DEFAULT_OUT = REPO / 'userdata' / 'meta_export'
REPLAY_DIR = REPO / 'userdata' / 'replay'
BLOB_RE = re.compile(r'^(\d{8}_\d{6})_(.+)\.replay\.pkl\.gz$')


class PgdxError(ValueError):
    """A .pgdx file is malformed, truncated, corrupted or mismatched."""


class ExportError(RuntimeError):
    """The exporter refuses this blob (missing stamp, gamemaster drift, ...)."""


# --------------------------------------------------------------- container

def _align8(x):
    return x + (-x % 8)


def pack(header, sections):
    """Container bytes. ``sections``: list of (name, dtype, shape, raw bytes)."""
    entries, payload, off = [], [], 0
    for name, dtype, shape, raw in sections:
        stored = zlib.compress(raw, 9)
        entries.append({'name': name, 'dtype': dtype, 'shape': [int(x) for x in shape],
                        'offset': off, 'stored_bytes': len(stored),
                        'raw_bytes': len(raw), 'crc32': zlib.crc32(raw)})
        payload.append(stored + b'\0' * (-len(stored) % 8))
        off += len(payload[-1])
    header = dict(header, sections=entries, data_bytes=off)
    hjson = json.dumps(header, separators=(',', ':'), ensure_ascii=True,
                       allow_nan=False).encode('ascii')
    hz = zlib.compress(hjson, 9)
    pre = MAGIC + struct.pack('<IIII', CONTAINER_VERSION, len(hz), len(hjson),
                              zlib.crc32(hjson)) + hz
    pre += b'\0' * (-len(pre) % 8)
    total = len(pre) + off + TRAILER
    return pre + b''.join(payload) + struct.pack('<I', total) + TRAILER_TAG


def _inflate(stored, what):
    d = zlib.decompressobj()
    try:
        raw = d.decompress(bytes(stored)) + d.flush()
    except zlib.error as e:
        raise PgdxError(f'{what}: deflate stream corrupt ({e})') from None
    if not d.eof or d.unused_data:
        raise PgdxError(f'{what}: deflate stream incomplete or has trailing bytes')
    return raw


def unpack(buf):
    """bytes -> (header dict, {section name: raw bytes}, header CRC32).

    Checks, in order: magic, trailer + total length (truncation, before any
    inflating), container version, header CRC32, data length, then each
    section's length and CRC32.
    """
    buf = memoryview(bytes(buf))
    n = len(buf)
    if n < PREAMBLE + TRAILER or bytes(buf[:4]) != MAGIC:
        raise PgdxError('not a .pgdx file (bad magic)')
    if bytes(buf[-4:]) != TRAILER_TAG or struct.unpack_from('<I', buf, n - 8)[0] != n:
        raise PgdxError('truncated or extended file (trailer / total length mismatch)')
    ver, hs, hr, hcrc = struct.unpack_from('<IIII', buf, 4)
    if ver != CONTAINER_VERSION:
        raise PgdxError(f'unsupported container version {ver}')
    if PREAMBLE + hs > n - TRAILER:
        raise PgdxError('header length runs past the end of the file')
    hjson = _inflate(buf[PREAMBLE:PREAMBLE + hs], 'header')
    if len(hjson) != hr or zlib.crc32(hjson) != hcrc:
        raise PgdxError('header length / CRC32 mismatch')
    try:
        header = json.loads(hjson)
    except ValueError as e:
        raise PgdxError(f'header is not JSON ({e})') from None
    if not isinstance(header, dict):
        raise PgdxError('header is not JSON (not an object)')
    data0 = _align8(PREAMBLE + hs)
    if data0 + header.get('data_bytes', -1) + TRAILER != n:
        raise PgdxError('data length does not match the file length')
    if not isinstance(header.get('sections'), list):
        raise PgdxError('header has no section table')
    raw = {}
    for s in header['sections']:
        a, b = data0 + s['offset'], data0 + s['offset'] + s['stored_bytes']
        if s['offset'] < 0 or b > n - TRAILER:
            raise PgdxError(f"section {s['name']}: out of bounds")
        r = _inflate(buf[a:b], f"section {s['name']}")
        if len(r) != s['raw_bytes'] or zlib.crc32(r) != s['crc32']:
            raise PgdxError(f"section {s['name']}: length / CRC32 mismatch")
        raw[s['name']] = r
    # every byte outside the header stream and the section streams is padding
    # and must be zero (docs/meta_export_format.md, Container)
    pad, pos = [buf[PREAMBLE + hs:data0]], data0
    for s in sorted(header['sections'], key=lambda s: s['offset']):
        a = data0 + s['offset']
        if a > pos:
            pad.append(buf[pos:a])
        pos = max(pos, a + s['stored_bytes'])
    pad.append(buf[pos:n - TRAILER])
    if any(any(p) for p in pad):
        raise PgdxError('non-zero padding bytes')
    return header, raw, hcrc


def _array(entry, raw):
    shape = entry['shape']
    if entry['dtype'] == 'bits':
        rb = (shape[-1] + 7) // 8
        lead = int(np.prod(shape[:-1], dtype=np.int64))
        if len(raw) != lead * rb:
            raise PgdxError(f"section {entry['name']}: bit array size mismatch")
        a = np.frombuffer(raw, np.uint8).reshape(lead, rb)
        u = np.unpackbits(a, axis=1, bitorder='big')
        if u[:, shape[-1]:].any():          # rows are padded with zero bits
            raise PgdxError(f"section {entry['name']}: non-zero padding bits")
        return u[:, :shape[-1]].astype(bool).reshape(shape)
    if entry['dtype'] not in DTYPES:
        raise PgdxError(f"section {entry['name']}: unknown dtype {entry['dtype']!r}")
    if len(raw) != int(np.prod(shape, dtype=np.int64)) * np.dtype(DTYPES[entry['dtype']]).itemsize:
        raise PgdxError(f"section {entry['name']}: shape mismatch")
    return np.frombuffer(raw, DTYPES[entry['dtype']]).reshape(shape)


def _require(raw, names):
    missing = [x for x in names if x not in raw]
    if missing:
        raise PgdxError(f"missing section(s): {', '.join(missing)}")


def _arrays(header, raw):
    return {s['name']: _array(s, raw[s['name']]) for s in header['sections']}


def _check_format(header, fmt):
    if header.get('format') != fmt or header.get('version') != FORMAT_VERSION:
        raise PgdxError(f"expected {fmt} v{FORMAT_VERSION}, got "
                        f"{header.get('format')} v{header.get('version')}")


# ------------------------------------------------------------ blob -> parts

def blob_slug(path):
    """'20261206_004841_Melmetal_great.replay.pkl.gz' -> 'Melmetal_great'."""
    m = BLOB_RE.match(os.path.basename(str(path)))
    if not m:
        raise ExportError(f'not a replay blob name: {path}')
    return m.group(2)


def state_slug(state):
    """The slug dump_replay_state puts in a blob's file name."""
    s = state['species'].replace(' ', '_').replace('(', '').replace(')', '')
    cup = f"_{state['cup']}" if state.get('cup') else ''
    return f"{s}_{state['league']}{cup}" + ('_shadow' if state.get('shadow') else '')


def bake_stamps(state):
    """Bake-time engine + gamemaster hashes; hard-fails when the blob has none."""
    for key in ('bake_stamp', 'mirror_population'):
        rec = state.get(key) or {}
        if rec.get('engine_hash') and rec.get('gamemaster_hash'):
            return {'engine_hash': str(rec['engine_hash']),
                    'gamemaster_hash': str(rec['gamemaster_hash']), 'source': key}
    raise ExportError('blob carries no bake stamp (neither bake_stamp nor '
                      'mirror_population engine/gamemaster hashes)')


def check_gamemaster(stamps):
    """Opponent and spread stats are recomputed from the CURRENT gamemaster."""
    cur = sweep_cache.gamemaster_hash()
    if cur != stamps['gamemaster_hash']:
        raise ExportError(f"gamemaster drift: blob baked under {stamps['gamemaster_hash']}, "
                          f'current gamemaster is {cur}; refusing to recompute stats')


# Policy tiers (PLAN2 P5). The bare mode strings are PvPoke play
# (``pvpoke_dp`` on both seats); ``...:pogodives`` modes are the PoGoDives
# strat (``pogodives_dp`` on both seats). The file lists every PvPoke-tier
# mode first, in blob order, then every strat mode, so a PvPoke-tier mode
# keeps the index it has in a single-tier file.
PVPOKE_TIER, STRAT_TIER = 'pvpoke', 'pogodives'


def mode_policy(mode):
    return STRAT_TIER if STRAT_TIER in mode.split(':')[1:] else PVPOKE_TIER


def check_strat_seats(state):
    """Strat grids are exported only from a blob whose strat grids are
    both-seat (``state['strat_seats'] == 'both'``). Older blobs hold
    FOCAL-ONLY strat grids under the same mode strings; the export refuses
    such a blob rather than present them as the both-seat strat."""
    strat = [m for m in state['opp_iv_modes'] if mode_policy(m) == STRAT_TIER]
    if strat and state.get('strat_seats') != 'both':
        raise ExportError(f"strat modes {strat} but no strat_seats == 'both' marker "
                          '(focal-only strat grids); refusing to export them')


def mode_records(modes):
    ordered = ([m for m in modes if mode_policy(m) == PVPOKE_TIER]
               + [m for m in modes if mode_policy(m) == STRAT_TIER])
    out = []
    for i, m in enumerate(ordered):
        parts = m.split(':')
        if parts[0] not in ('pvpoke', 'rank1') or not set(parts[1:]) <= {'nobait', STRAT_TIER}:
            raise ExportError(f'unsupported opponent-IV mode {m!r}')
        out.append({'index': i, 'name': m, 'opp_iv_setting': parts[0],
                    'focal_baits': 'nobait' not in parts[1:], 'policy': mode_policy(m)})
    return out


def default_policy(state, modes):
    """The play the reader opens on: the blob's analysis tier when the file
    carries it, else PvPoke play."""
    am = state.get('analysis_mode')
    pol = mode_policy(am) if am else PVPOKE_TIER
    return pol if any(m['policy'] == pol for m in modes) else PVPOKE_TIER


def _twin(modes, m, policy):
    """The record with ``m``'s opponent-IV setting and bait flag on ``policy``."""
    return next((x for x in modes if x['policy'] == policy and x['focal_baits'] == m['focal_baits']
                 and x['opp_iv_setting'] == m['opp_iv_setting']), None)


def tier_diff(S, modes):
    """Per PvPoke-tier mode with a strat twin: ``{n, up, down}``, each a list
    over opponents of (scenario, spread) cells whose score differs between
    the tiers / that the focal wins only on the strat / only on PvPoke play
    (scores only: the export carries no energy). ``{}`` for a single-tier
    file. S is (mode, opponent, scenario, spread)."""
    out = {}
    for m in modes:
        t = _twin(modes, m, STRAT_TIER) if m['policy'] == PVPOKE_TIER else None
        if t is None:
            continue
        p, s = S[m['index']], S[t['index']]
        pw, sw = p > WIN_SCORE, s > WIN_SCORE
        out[m['name']] = {'strat_mode': t['name'],
                          'n': (p != s).sum(axis=(1, 2)).tolist(),
                          'up': (sw & ~pw).sum(axis=(1, 2)).tolist(),
                          'down': (pw & ~sw).sum(axis=(1, 2)).tolist()}
    return out


def has_form_change(species):
    """True when the gamemaster entry can switch form mid-battle (CMP caveat)."""
    return 'formChange' in P.get_pokemon_entry(species)


def opponent_table(state, settings):
    """Opponent stats per opponent-IV setting, by the sweep's own resolver path
    (variant registry -> variant_ivs / resolve_opp_ivs -> Pokemon.at_best_level)."""
    for disp, payload in (state.get('opponent_variant_registry') or {}).items():
        O.register_opponent_variant(disp, *payload)
    league = state['league']
    movesets = state.get('opp_movesets') or [None] * len(state['opponent_names'])
    out = []
    for i, (name, ms) in enumerate(zip(state['opponent_names'], movesets)):
        sp, variant, sh = O.parse_opponent_spec(str(name))
        rec = {'index': i, 'name': str(name), 'species': sp, 'shadow': bool(sh),
               'variant': variant, 'form_change': has_form_change(sp),
               'moveset': [ms[0], list(ms[1])] if ms else None, 'by_iv_setting': {}}
        vi = O.variant_ivs(sp, variant, league, state.get('threshold_registry'))
        if variant == 'atk_weighted' and vi is None:
            # resolve_opp_ivs would silently give default IVs, not the shared
            # spread the sweep used
            raise ExportError(f'{name!r}: atk-weighted opponent but the blob has no '
                              'threshold-registry spread for it')
        for setting in settings:
            a, d, s = vi if vi is not None else O.resolve_opp_ivs(sp, league, sh, setting)
            p = Pokemon.at_best_level(sp, a, d, s, league=league, shadow=sh)
            rec['by_iv_setting'][setting] = {
                'ivs': [int(a), int(d), int(s)], 'level': float(p.level), 'cp': int(p.cp),
                'hp': int(p.hp), 'raw_atk': float(p.raw_atk), 'atk': float(p.atk),
                'def': float(p.def_)}
        out.append(rec)
    return out


@functools.lru_cache(maxsize=8)
def _iv_rank_index(species, league, max_level, shadow):
    return {(e['atk_iv'], e['def_iv'], e['sta_iv']): e
            for e in P.iv_rank(species, league=league, max_level=max_level, shadow=shadow)}


def spread_table(state, meta, max_level):
    """Stored spread table, from the blob's meta rows, checked against gopvpsim."""
    meta = np.asarray(meta, np.float64)
    if meta.ndim != 2 or meta.shape[1] != 8 or len(meta) == 0:
        raise ExportError(f'unexpected meta shape {meta.shape}')
    ivs = meta[:, :3]
    if not (np.array_equal(ivs, np.rint(ivs)) and ivs.min() >= 0 and ivs.max() <= 15):
        raise ExportError('meta IV columns are not integers 0..15')
    a, d, s = (ivs[:, k].astype(np.int64) for k in range(3))
    if len(set(zip(a.tolist(), d.tolist(), s.tolist()))) != len(meta):
        raise ExportError('duplicate IV rows in meta')
    level = meta[:, 3]
    level_x2 = np.rint(level * 2).astype(np.int64)
    if not np.array_equal(level_x2 / 2, level):
        raise ExportError('non-half-integer level in meta')
    species, shadow = state['species'], bool(state['shadow'])
    base = P.get_species(species)
    cpm = np.array([CPM[x] for x in level.tolist()])
    raw_atk = (base['atk'] + a) * cpm
    raw_def = (base['def'] + d) * cpm
    atk, def_ = P.effective_stats(raw_atk, raw_def, shadow)
    if not (np.array_equal(atk, meta[:, 5]) and np.array_equal(def_, meta[:, 6])):
        raise ExportError('current base stats do not reproduce the blob meta atk/def')
    rank_ix = _iv_rank_index(species, state['league'], max_level, shadow)
    sp_rank = np.zeros(len(meta), np.int64)
    for i, key in enumerate(zip(a.tolist(), d.tolist(), s.tolist())):
        e = rank_ix.get(key)
        if e is None or (e['level'], e['atk'], e['def_'], e['hp'], e['cp']) != \
                (level[i], meta[i, 5], meta[i, 6], meta[i, 7], meta[i, 4]):
            raise ExportError(f'spread {key}: blob meta disagrees with iv_rank')
        sp_rank[i] = e['rank']
    return {'atk_iv': a, 'def_iv': d, 'hp_iv': s, 'level_x2': level_x2,
            'cp': meta[:, 4].astype(np.int64), 'hp': meta[:, 7].astype(np.int64),
            'atk': meta[:, 5].copy(), 'def': meta[:, 6].copy(), 'raw_atk': raw_atk,
            'sp_rank': sp_rank}


SPREAD_COLUMNS = [('atk_iv', 'u8'), ('def_iv', 'u8'), ('hp_iv', 'u8'), ('level_x2', 'u8'),
                  ('cp', 'u16'), ('hp', 'u16'), ('atk', 'f64'), ('def', 'f64'),
                  ('raw_atk', 'f64'), ('sp_rank', 'u16')]


def _variant_arrays(md, variant):
    sfx = '' if variant == 'default' else '_l51'
    return md['meta' + sfx], md['scores' + sfx]


def l51_exportable(state, mi):
    """D7: the best-buddy level-51 variant exists and is not a no-op."""
    md = state['moveset_data'][mi]
    bb = state.get('best_buddy') or {}
    return (bb.get('noop') is False and md.get('meta_l51') is not None
            and md.get('scores_l51') is not None)


def _context(state, mi, variant, blob=None):
    """Everything both files need for one (moveset, variant)."""
    if variant not in ('default', 'l51'):
        raise ExportError(f'unknown level-cap variant {variant!r}')
    if variant == 'l51' and not l51_exportable(state, mi):
        raise ExportError('no exportable l51 variant in this blob')
    stamps = bake_stamps(state)
    check_gamemaster(stamps)
    md = state['moveset_data'][mi]
    meta, scores = _variant_arrays(md, variant)
    bb = state.get('best_buddy') or {}
    max_level = float(bb['alt_cap']) if variant == 'l51' else None
    spreads = spread_table(state, meta, max_level)
    n = len(spreads['hp'])
    check_strat_seats(state)
    modes = mode_records(list(state['opp_iv_modes']))
    settings = sorted({m['opp_iv_setting'] for m in modes})
    scen = [(int(f), int(o)) for f, o in state['shield_scenarios']]
    names = [str(x) for x in state['opponent_names']]
    n_s, n_o = len(scen), len(names)
    S = np.empty((len(modes), n_o, n_s, n), np.int16)
    for m in modes:
        flat = np.asarray(scores[m['name']], np.int64)
        if flat.size != n * n_s * n_o:
            raise ExportError(f"mode {m['name']}: {flat.size} scores, expected {n * n_s * n_o}")
        if flat.min() < 0 or flat.max() > 1000:
            raise ExportError(f"mode {m['name']}: score outside 0..1000")
        S[m['index']] = flat.reshape(n, n_s, n_o).transpose(2, 1, 0)
    opps = opponent_table(state, settings)
    base = P.get_species(state['species'])
    rank1 = next(e for e in _iv_rank_index(state['species'], state['league'], max_level,
                                           bool(state['shadow'])).values() if e['rank'] == 1)
    dl, da, dd, ds = P.pvpoke_default_ivs(state['species'], state['league'],
                                          shadow=bool(state['shadow']))
    row_of = {k: i for i, k in enumerate(zip(spreads['atk_iv'].tolist(), spreads['def_iv'].tolist(),
                                             spreads['hp_iv'].tolist()))}
    r1 = (rank1['atk_iv'], rank1['def_iv'], rank1['sta_iv'])
    refs = [{'name': 'sp_rank_1', 'ivs': list(r1), 'row': row_of.get(r1)},
            {'name': 'pvpoke_default', 'ivs': [da, dd, ds], 'gamemaster_level': float(dl),
             'row': row_of.get((da, dd, ds))}]
    slug = blob_slug(blob) if blob else state_slug(state)
    common = {
        'slug': slug, 'league': state['league'], 'cp_cap': LEAGUE_CAPS[state['league']],
        'cup': state.get('cup'), 'species': state['species'], 'shadow': bool(state['shadow']),
        'focal': {'form_change': has_form_change(state['species']),
                  'base_stats': {'atk': base['atk'], 'def': base['def'], 'hp': base['hp']}},
        'moveset': {'index': mi, 'label': md['label'], 'is_primary': mi == 0,
                    'all_labels': [x['label'] for x in state['moveset_data']]},
        'level_cap': {'variant': variant, 'max_level': max_level},
        'stamps': stamps,
        'blob': ({'file': os.path.basename(str(blob)), 'bytes': os.path.getsize(blob),
                  'sha256': _sha256_file(blob)} if blob else None),
        'opponent_pool_label': state.get('opponent_label'),
        'n_spreads': n, 'n_opponents': n_o, 'n_scenarios': n_s, 'n_modes': len(modes),
        'cell_order': CELL_ORDER,
        'scenarios': [{'index': i, 'focal_shields': f, 'opponent_shields': o, 'label': f'{f}v{o}'}
                      for i, (f, o) in enumerate(scen)],
        'modes': modes,
        'default_policy': default_policy(state, modes),
        'strat_seats': state.get('strat_seats'),
        'tier_diff': tier_diff(S, modes),
        'mode_opp_iv_setting': {m['name']: m['opp_iv_setting'] for m in modes},
        'opponent_names': names,
        'win_rule': 'win = score > 500, tie = score == 500, loss = score < 500',
    }
    return {'common': common, 'spreads': spreads, 'S': S, 'opponents': opps, 'refs': refs}


@functools.lru_cache(maxsize=4)
def _sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------- CORE

def _core_bytes(ctx):
    c, sp, S = ctx['common'], ctx['spreads'], ctx['S']
    n = c['n_spreads']
    secs = []
    for name, dt in SPREAD_COLUMNS:
        v = np.asarray(sp[name])
        out = v.astype(DTYPES[dt])
        if not np.array_equal(out, v):
            raise ExportError(f'spread.{name} does not fit {dt}')
        secs.append((f'spread.{name}', dt, [n], out.tobytes()))
    # outcomes [opp][scen][plane: win, notloss][mode][spread] as bits
    planes = np.stack([S > WIN_SCORE, S >= WIN_SCORE], 0)          # (2, M, O, S, n)
    planes = planes.transpose(2, 3, 0, 1, 4)                         # (O, S, 2, M, n)
    secs.append(('outcomes', 'bits', list(planes.shape),
                 np.packbits(planes, axis=-1, bitorder='big').tobytes()))
    R = np.full((len(REFERENCES),) + S.shape[:3], -1, np.int16)     # (ref, M, O, S)
    for ri, ref in enumerate(ctx['refs']):
        if ref['row'] is not None:
            R[ri] = S[..., ref['row']]
    secs.append(('ref_scores', 'i16', list(R.shape), R.astype('<i2').tobytes()))
    header = dict(c, format=CORE_FORMAT, version=FORMAT_VERSION, kind='core',
                  opponents=ctx['opponents'], references=ctx['refs'])
    return pack(header, secs)


def build_core(state, mi, variant='default', blob=None):
    """CORE file bytes for moveset ``mi`` of a replay state."""
    return _core_bytes(_context(state, mi, variant, blob))


def read_core(buf):
    """Decode a CORE file. Returns a dict with ``header``, ``spreads`` (column
    arrays), ``outcome`` (u8 [mode][opp][scen][spread]: 0 loss, 1 tie, 2 win),
    ``win`` / ``notloss`` (bool, same shape), ``ref_scores`` (i16
    [ref][mode][opp][scen], -1 = reference spread not in the file) and
    ``header_crc32``."""
    h, raw, hcrc = unpack(buf)
    _check_format(h, CORE_FORMAT)
    _require(raw, [f'spread.{c}' for c, _ in SPREAD_COLUMNS] + ['outcomes', 'ref_scores'])
    A = _arrays(h, raw)
    n, M, O_, S_ = h['n_spreads'], h['n_modes'], h['n_opponents'], h['n_scenarios']
    out = A['outcomes']
    if list(out.shape) != [O_, S_, 2, M, n]:
        raise PgdxError(f'outcomes shape {out.shape} does not match the header')
    win = out[:, :, 0].transpose(2, 0, 1, 3)
    notloss = out[:, :, 1].transpose(2, 0, 1, 3)
    if (win & ~notloss).any():
        raise PgdxError('win bit set where not-loss bit is clear')
    spreads = {}
    for name, _ in SPREAD_COLUMNS:
        v = A[f'spread.{name}']
        if v.shape != (n,):
            raise PgdxError(f'spread.{name} shape mismatch')
        spreads[name] = v.astype(np.float64) if v.dtype.kind == 'f' else v.astype(np.int64)
    if list(A['ref_scores'].shape) != [len(h['references']), M, O_, S_]:
        raise PgdxError('ref_scores shape does not match the header')
    return {'header': h, 'spreads': spreads, 'win': win, 'notloss': notloss,
            'outcome': (win.astype(np.uint8) + notloss.astype(np.uint8)),
            'ref_scores': A['ref_scores'].astype(np.int16), 'header_crc32': hcrc}


# ------------------------------------------------------------------- SCORES

def _score_win(D, FH, OH):
    """battle.py pvpoke_score with the opponent at 0 HP and the focal at FH - D."""
    return np.floor(500 * OH / OH + 500 * (FH - D) / FH).astype(np.int64)


def _score_loss(G, FH, OH):
    """battle.py pvpoke_score with the focal at 0 HP and damage G dealt."""
    return np.floor(500 * G / OH + 500 * 0 / FH).astype(np.int64)


def encode_outcomes(S, FH, OH):
    """S (C, n) scores, FH (n,) focal max HP, OH (C,) opponent max HP ->
    (codes (C, n) int64, number of escapes). Every non-escape code is checked
    to reproduce its score exactly."""
    S = S.astype(np.int64)
    FHb = np.broadcast_to(FH[None, :], S.shape).astype(np.int64)
    OHb = np.broadcast_to(OH[:, None], S.shape).astype(np.int64)
    codes = (ESC << SHIFT) | S
    done = S == WIN_SCORE
    codes[done] = TIE << SHIFT
    fr0 = np.ceil((S - 500) * FHb / 500.0).astype(np.int64)
    g0 = np.ceil(S * OHb / 500.0).astype(np.int64)
    for dd in (0, -1, 1, -2, 2):
        fr = fr0 + dd
        D = FHb - fr
        ok = (S > WIN_SCORE) & ~done & (fr >= 0) & (fr <= FHb) & (D <= VMASK) \
            & (_score_win(D, FHb, OHb) == S)
        codes[ok] = (WIN << SHIFT) | D[ok]
        done |= ok
    for dd in (0, -1, 1, -2, 2):
        G = g0 + dd
        ok = (S < WIN_SCORE) & ~done & (G >= 0) & (G <= OHb) & (G <= VMASK) \
            & (_score_loss(G, FHb, OHb) == S)
        codes[ok] = (LOSS << SHIFT) | G[ok]
        done |= ok
    return codes, int((~done).sum())


def decode_outcomes(codes, FH, OH):
    """Inverse of encode_outcomes (codes (C, n), FH (n,), OH (C,))."""
    codes = codes.astype(np.int64)
    cls, v = codes >> SHIFT, codes & VMASK
    FHb = np.broadcast_to(FH[None, :], codes.shape).astype(np.int64)
    OHb = np.broadcast_to(OH[:, None], codes.shape).astype(np.int64)
    out = np.where(cls == ESC, v, WIN_SCORE)
    out = np.where(cls == WIN, _score_win(v, FHb, OHb), out)
    out = np.where(cls == LOSS, _score_loss(v, FHb, OHb), out)
    if ((cls > ESC) | ((cls == TIE) & (v != 0))).any():
        raise PgdxError('invalid outcome code')
    return out


def spread_orders(atk, def_, hp):
    """The six spread permutations (docs/meta_export_format.md 'Orders')."""
    ar = np.arange(len(atk))
    col = {'a': atk, 'd': def_, 'h': hp}
    return [ar] + [np.lexsort((ar, col[k[2]], col[k[1]], col[k[0]])) for k in ORDER_KEYS[1:]]


def _encode_mode(codes, orders):
    """codes (C, n) -> (kind u8[C], K-1 u8[C], palettes u16[], {cell: stream})."""
    C = codes.shape[0]
    kind = np.zeros(C, np.uint8)
    km1 = np.zeros(C, np.uint8)
    pals, cells = [], {}
    for c in range(C):
        p, inv = np.unique(codes[c], return_inverse=True)
        if len(p) > 256:
            raise ExportError(f'cell {c}: {len(p)} distinct codes > 256')
        km1[c] = len(p) - 1
        pals.append(p.astype('<u2'))
        if len(p) == 1:
            continue
        inv = inv.astype(np.uint8)
        best = None
        for oi, perm in enumerate(orders):
            v = inv[perm]
            for delta in (0, 1):
                b = ((np.diff(v.astype(np.int16), prepend=0) & 0xFF).astype(np.uint8).tobytes()
                     if delta else v.tobytes())
                size = len(zlib.compress(b, 9))
                if best is None or size < best[0]:
                    best = (size, oi | (delta << 3), b)
        kind[c] = best[1]
        cells[c] = best[2]
    return kind, km1, np.concatenate(pals), cells


def _mode_refs(modes):
    """Index of the EARLIER mode each mode is coded against: a strat mode
    against its PvPoke-tier twin (the tiers mostly agree, so most cells
    collapse to the 0xFFFF marker), else a nobait mode against the bait mode
    of its opponent-IV setting and tier; None when there is no such mode."""
    refs = []
    for m in modes:
        t = _twin(modes, m, PVPOKE_TIER) if m['policy'] == STRAT_TIER else None
        if t is None and not m['focal_baits']:
            t = next((x for x in modes if x['focal_baits'] and x['policy'] == m['policy']
                      and x['opp_iv_setting'] == m['opp_iv_setting']), None)
        refs.append(None if t is None else t['index'])
    return [r if r is not None and r < i else None for i, r in enumerate(refs)]


def _opp_hp(opponents, modes, n_s):
    """OH per mode: (C,) opponent max HP under the mode's opponent-IV setting."""
    return [np.repeat(np.array([o['by_iv_setting'][m['opp_iv_setting']]['hp'] for o in opponents],
                               np.int64), n_s) for m in modes]


def scores_crc32(S):
    """CRC32 of decoded scores as i16 LE in [mode][opp][scen][spread] order."""
    return zlib.crc32(np.ascontiguousarray(S, '<i2').tobytes())


def _scores_bytes(ctx, core_bytes, core_name):
    c, S = ctx['common'], ctx['S']
    M, n_o, n_s, n = S.shape
    C = n_o * n_s
    hp = ctx['spreads']['hp']
    orders = spread_orders(ctx['spreads']['atk'], ctx['spreads']['def'], hp)
    OH = _opp_hp(ctx['opponents'], c['modes'], n_s)
    refs = _mode_refs(c['modes'])
    codes, info = [], []
    for m in c['modes']:
        flat = S[m['index']].reshape(C, n)
        cd, n_esc = encode_outcomes(flat, hp, OH[m['index']])
        if not np.array_equal(decode_outcomes(cd, hp, OH[m['index']]), flat):
            raise ExportError(f"mode {m['name']}: outcome codes do not round-trip")
        codes.append(cd)
        info.append({'mode': m['name'], 'ref': None if refs[m['index']] is None
                     else c['modes'][refs[m['index']]]['name'], 'escapes': n_esc})
    head, cellmaps = [], []
    for m in c['modes']:
        cd = codes[m['index']]
        r = refs[m['index']]
        if r is not None:
            cd = np.where(cd == codes[r], SAME, cd)
        kind, km1, pal, cells = _encode_mode(cd.astype(np.uint16), orders)
        head += [kind.tobytes(), km1.tobytes(), pal.astype('<u2').tobytes()]
        cellmaps.append(cells)
        info[m['index']].update({'n_palette': int(len(pal)), 'stream_cells': len(cells)})
    streams = []
    for k in range(C):                      # opponent-major cells, then modes
        for cells in cellmaps:
            if k in cells:
                streams.append(cells[k])
    _, _, core_hcrc = unpack(core_bytes)
    header = dict(c, format=SCORES_FORMAT, version=FORMAT_VERSION, kind='scores',
                  core_file=core_name, core_header_crc32=core_hcrc,
                  order_keys=ORDER_KEYS, codes=info, decoded_scores_crc32=scores_crc32(S))
    return pack(header, [('codes', 'gpxr', [len(b''.join(head + streams))],
                          b''.join(head + streams))])


def build_scores(state, mi, variant='default', core_bytes=None, blob=None):
    """SCORES file bytes; ``core_bytes`` is the matching CORE file (built here if None)."""
    ctx = _context(state, mi, variant, blob)
    if core_bytes is None:
        core_bytes = _core_bytes(ctx)
    return _scores_bytes(ctx, core_bytes, file_name(ctx['common']['slug'], mi, variant,
                                                    'core', core_bytes))


def read_scores(buf, core):
    """Decode a SCORES file against its decoded CORE (``read_core`` output).
    Returns {'header', 'scores': i16 [mode][opp][scen][spread]}."""
    h, raw, _ = unpack(buf)
    _check_format(h, SCORES_FORMAT)
    _require(raw, ['codes'])
    ch = core['header']
    if h.get('core_header_crc32') != core['header_crc32']:
        raise PgdxError('SCORES file does not belong to this CORE file (core header CRC32)')
    for k in ('slug', 'league', 'stamps', 'n_spreads', 'n_opponents', 'n_scenarios',
              'n_modes', 'modes', 'opponent_names', 'scenarios', 'moveset', 'level_cap'):
        if k not in h or h[k] != ch.get(k):
            raise PgdxError(f'SCORES / CORE header mismatch in {k!r}')
    n, M, n_o, n_s = h['n_spreads'], h['n_modes'], h['n_opponents'], h['n_scenarios']
    C = n_o * n_s
    body = raw['codes']
    off = 0

    def take(nbytes, dt):
        nonlocal off
        if off + nbytes > len(body):
            raise PgdxError('codes section ends early')
        a = np.frombuffer(body, dt, nbytes // np.dtype(dt).itemsize, off)
        off += nbytes
        return a
    metas = []
    for _ in range(M):
        kind = take(C, np.uint8)
        K = take(C, np.uint8).astype(np.int64) + 1
        pal = take(2 * int(K.sum()), '<u2').astype(np.int64)
        if ((kind & 7) >= len(ORDER_KEYS)).any() or (kind & 0xF0).any():
            raise PgdxError('invalid cell kind')
        metas.append((kind, K, pal, np.concatenate([[0], np.cumsum(K)]), {}))
    for k in range(C):
        for kind, K, pal, po, cells in metas:
            if K[k] > 1:
                cells[k] = take(n, np.uint8)
    if off != len(body):
        raise PgdxError('codes section has trailing bytes')
    sp = core['spreads']
    orders = spread_orders(sp['atk'], sp['def'], sp['hp'])
    OH = _opp_hp(ch['opponents'], ch['modes'], n_s)
    mode_ix = {m['name']: m['index'] for m in ch['modes']}
    codes_t = h.get('codes')
    if (not isinstance(codes_t, list) or not all(isinstance(c, dict) and 'ref' in c for c in codes_t)
            or [c.get('mode') for c in codes_t] != [m['name'] for m in ch['modes']]):
        raise PgdxError('codes table does not follow the mode order')
    for c in codes_t:
        if c['ref'] is not None and (not isinstance(c['ref'], str) or c['ref'] not in mode_ix):
            raise PgdxError(f"codes table names an unknown mode {c['ref']!r}")
    refs = [None if c['ref'] is None else mode_ix[c['ref']] for c in codes_t]
    if any(r is not None and r >= i for i, r in enumerate(refs)):
        raise PgdxError('a mode references a later mode')
    codes = []
    scores = np.empty((M, n_o, n_s, n), np.int16)
    for mi_, (kind, K, pal, po, cells) in enumerate(metas):
        cd = np.empty((C, n), np.int64)
        for k in range(C):
            p = pal[po[k]:po[k + 1]]
            if K[k] == 1:
                cd[k] = p[0]
                continue
            v = cells[k].astype(np.int64)
            if kind[k] & 8:
                v = np.cumsum(v) & 0xFF
            if v.max() >= K[k]:
                raise PgdxError('palette index out of range')
            idx = np.empty(n, np.int64)
            idx[orders[kind[k] & 7]] = v
            cd[k] = p[idx]
        if refs[mi_] is not None:
            cd = np.where(cd == SAME, codes[refs[mi_]], cd)
        codes.append(cd)
        scores[mi_] = decode_outcomes(cd, sp['hp'], OH[mi_]).reshape(n_o, n_s, n)
    if scores_crc32(scores) != h.get('decoded_scores_crc32'):
        raise PgdxError('decoded scores CRC32 mismatch')
    cls = np.sign(scores.astype(np.int64) - WIN_SCORE) + 1
    if not np.array_equal(cls, core['outcome']):
        raise PgdxError('decoded scores disagree with the CORE win/tie/loss planes')
    return {'header': h, 'scores': scores}


# ----------------------------------------------------------------- files

def file_name(slug, mi, variant, kind, data):
    tag = '' if variant == 'default' else '.l51'
    return f'{slug}.m{mi}{tag}.{kind}.{hashlib.sha256(data).hexdigest()[:8]}.pgdx'


FILE_RE = re.compile(r'^(?P<slug>.+)\.m(?P<mi>\d+)(?P<l51>\.l51)?\.(?P<kind>core|scores)'
                     r'\.(?P<sha8>[0-9a-f]{8})\.pgdx$')


def _atomic_write(path, data):
    path = Path(path)
    tmp = path.with_name(f'.{path.name}.tmp-{os.getpid()}')
    try:
        with open(tmp, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def verify_against_state(core, scores, state, mi, variant):
    """Exact comparison of decoded files with the blob arrays; raises on any difference."""
    md = state['moveset_data'][mi]
    meta, sc = _variant_arrays(md, variant)
    meta = np.asarray(meta, np.float64)
    h, sp = core['header'], core['spreads']
    n, n_s, n_o = h['n_spreads'], h['n_scenarios'], h['n_opponents']
    if h['opponent_names'] != [str(x) for x in state['opponent_names']]:
        raise ExportError('verify: opponent names differ')
    if [(s['focal_shields'], s['opponent_shields']) for s in h['scenarios']] != \
            [tuple(map(int, s)) for s in state['shield_scenarios']]:
        raise ExportError('verify: scenarios differ')
    for col, k in (('atk_iv', 0), ('def_iv', 1), ('hp_iv', 2), ('cp', 4), ('hp', 7)):
        if not np.array_equal(sp[col], meta[:, k]):
            raise ExportError(f'verify: spread.{col} differs')
    if not (np.array_equal(sp['level_x2'] / 2, meta[:, 3]) and np.array_equal(sp['atk'], meta[:, 5])
            and np.array_equal(sp['def'], meta[:, 6])):
        raise ExportError('verify: spread level / atk / def differ')
    for m in h['modes']:
        B = np.asarray(sc[m['name']], np.int64).reshape(n, n_s, n_o).transpose(2, 1, 0)
        if not np.array_equal(scores['scores'][m['index']], B):
            raise ExportError(f"verify: scores differ in mode {m['name']}")
        if not np.array_equal(core['outcome'][m['index']], np.sign(B - WIN_SCORE) + 1):
            raise ExportError(f"verify: win/tie/loss differ in mode {m['name']}")
        for ri, ref in enumerate(h['references']):
            got = core['ref_scores'][ri, m['index']]
            ok = (np.array_equal(got, B[..., ref['row']]) if ref['row'] is not None
                  else bool((got == -1).all()))
            if not ok:
                raise ExportError(f"verify: reference scores differ ({ref['name']}, {m['name']})")


def export_blob(blob_path, out_dir, movesets='all', verify=False):
    """Write CORE + SCORES files for one replay blob; returns one record per file.

    Every (moveset, variant) pair is built (and, with ``verify``, decoded and
    compared) in memory before anything is written, so a failure leaves the
    slug's earlier files untouched. After the writes it removes the slug's
    files from earlier exports that this run did not write (so a directory
    never mixes two bakes of one slug). Does not write the manifest: call
    ``write_manifest`` once after all exports."""
    if movesets not in ('all', 'primary'):
        raise ValueError("movesets must be 'all' or 'primary'")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = blob_slug(blob_path)
    with gzip.open(blob_path, 'rb') as f:
        state = pickle.load(f)
    if state_slug(state) != slug:
        raise ExportError(f'blob name slug {slug!r} != state slug {state_slug(state)!r}')
    mis = range(len(state['moveset_data'])) if movesets == 'all' else [0]
    files, records = {}, []
    for mi in mis:
        for variant in ['default'] + (['l51'] if l51_exportable(state, mi) else []):
            t0 = time.time()
            ctx = _context(state, mi, variant, blob_path)
            core_b = _core_bytes(ctx)
            core_name = file_name(slug, mi, variant, 'core', core_b)
            sc_b = _scores_bytes(ctx, core_b, core_name)
            sc_name = file_name(slug, mi, variant, 'scores', sc_b)
            del ctx
            if verify:
                core = read_core(core_b)
                scores = read_scores(sc_b, core)
                verify_against_state(core, scores, state, mi, variant)
            dt = time.time() - t0
            for name, data, kind in ((core_name, core_b, 'core'), (sc_name, sc_b, 'scores')):
                files[name] = data
                records.append({'file': name, 'kind': kind, 'bytes': len(data), 'moveset_index': mi,
                                'variant': variant, 'seconds': round(dt, 2), 'verified': verify})
            logger.info(f'{slug} m{mi} {variant}: core {len(core_b)} B, scores {len(sc_b)} B, '
                        f"{dt:.1f} s{', verified' if verify else ''}")
    # content-hashed names: a file that already exists has these exact bytes
    new = [name for name in files if not (out_dir / name).exists()]
    try:
        for name in new:
            _atomic_write(out_dir / name, files[name])
        if verify:
            for name, data in files.items():
                if (out_dir / name).read_bytes() != data:
                    raise ExportError(f'verify: {name} on disk differs from the bytes written')
    except BaseException:
        for name in new:
            (out_dir / name).unlink(missing_ok=True)
        raise
    written = set(files)
    for p in out_dir.glob('*.pgdx'):
        m = FILE_RE.match(p.name)
        if m and m.group('slug') == slug and p.name not in written:
            p.unlink()
            logger.info(f'removed stale {p.name}')
    return records


def simulated_at(header):
    """When the dive wrote the replay blob a file was exported from, as
    'YYYY-MM-DDTHH:MM:SS' in the baking machine's local time (no offset),
    read from the blob name the header records. None when it records none."""
    m = BLOB_RE.match(((header.get('blob') or {}).get('file')) or '')
    if not m:
        return None
    ts = m.group(1)
    return f'{ts[:4]}-{ts[4:6]}-{ts[6:8]}T{ts[9:11]}:{ts[11:13]}:{ts[13:15]}'


def write_manifest(out_dir):
    """Write manifest.json (atomically) listing every .pgdx file in ``out_dir``.

    Refuses (nothing written) when a file is of another format version: the
    page reads one version, so a v2 manifest listing a v1 file would ship a
    page that fails on that Pokemon. Re-export or delete the files named."""
    out_dir = Path(out_dir)
    files, seen, other = [], {}, []
    for p in sorted(out_dir.glob('*.pgdx')):
        m = FILE_RE.match(p.name)
        if not m:
            raise ExportError(f'unexpected file name {p.name}')
        data = p.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha[:8] != m.group('sha8'):
            raise ExportError(f'{p.name}: content hash does not match its name')
        h, _, hcrc = unpack(data)
        if h.get('version') != FORMAT_VERSION:
            other.append(f"{p.name} (v{h.get('version')})")
            continue
        key = (h['slug'], h['moveset']['index'], h['level_cap']['variant'], h['kind'])
        if key in seen:
            raise ExportError(f'{p.name} duplicates {seen[key]}')
        seen[key] = p.name
        files.append({'file': p.name, 'kind': h['kind'], 'league': h['league'], 'cup': h['cup'],
                      'slug': h['slug'], 'species': h['species'], 'shadow': h['shadow'],
                      'moveset_index': h['moveset']['index'], 'moveset_label': h['moveset']['label'],
                      'variant': h['level_cap']['variant'], 'bytes': len(data), 'sha256': sha,
                      'stamps': h['stamps'], 'header_crc32': hcrc,
                      'core_file': h.get('core_file'),
                      'simulated_at': simulated_at(h)})
    if other:
        raise ExportError(f'{len(other)} file(s) not pgdx v{FORMAT_VERSION}: {", ".join(other)}; '
                          're-export or delete them')
    names = {f['file'] for f in files}
    for f in files:
        if f['kind'] == 'scores' and f['core_file'] not in names:
            raise ExportError(f"{f['file']}: its core file {f['core_file']} is missing")
    doc = {'format': MANIFEST_FORMAT, 'version': FORMAT_VERSION, 'files': files}
    _atomic_write(out_dir / 'manifest.json', (json.dumps(doc, indent=1) + '\n').encode())
    return doc


# ----------------------------------------------------------- mixing check

def compatibility_problems(headers):
    """Reasons a set of file headers must not be combined in one meta (empty = OK).

    Refuses mixed formats/versions, leagues, cups, bake stamps, an
    opponent that appears under one name with different stats or moveset,
    and files with no play (policy tier) in common."""
    probs = []
    if not headers:
        return probs
    for h in headers:
        if h.get('format') not in (CORE_FORMAT, SCORES_FORMAT) or h.get('version') != FORMAT_VERSION:
            probs.append(f"{h.get('slug')}: unsupported format {h.get('format')} v{h.get('version')}")
    for key in ('league', 'cup'):
        vals = sorted({repr(h.get(key)) for h in headers})
        if len(vals) > 1:
            probs.append(f'mixed {key}: {", ".join(vals)}')
    stamps = sorted({(h['stamps']['engine_hash'], h['stamps']['gamemaster_hash']) for h in headers})
    if len(stamps) > 1:
        probs.append(f'mixed bake stamps (engine, gamemaster): {stamps}')
    by_name = {}
    for h in headers:
        for o in h.get('opponents') or []:
            sig = json.dumps([o['moveset'], o['by_iv_setting']], sort_keys=True)
            prev = by_name.setdefault(o['name'], (sig, h['slug']))
            if prev[0] != sig:
                probs.append(f"opponent {o['name']!r} differs between {prev[1]} and {h['slug']}")
                by_name[o['name']] = (sig, h['slug'])
    # a report shows one play (policy tier); it must be in every file
    plays = [{m.get('policy', PVPOKE_TIER) for m in h['modes']} for h in headers if h.get('modes')]
    if plays and not set.intersection(*plays):
        probs.append('no strategy (policy tier) is in every file')
    return probs


# --------------------------------------------------------------------- CLI

def newest_blobs(replay_dir, slugs=None, since=None, until=None, pattern=None):
    """{slug: newest blob path} in a time-stamp window and/or slug glob."""
    best = {}
    for p in sorted(glob.glob(os.path.join(str(replay_dir), '*.replay.pkl.gz'))):
        m = BLOB_RE.match(os.path.basename(p))
        if not m:
            continue
        ts, slug = m.groups()
        if slugs is not None and slug not in slugs:
            continue
        if pattern and not fnmatch.fnmatchcase(slug, pattern):
            continue
        if (since and ts < since) or (until and ts > until):
            continue
        if slug not in best or ts > best[slug][0]:
            best[slug] = (ts, p)
    return {s: p for s, (_, p) in sorted(best.items())}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('slugs', nargs='*', help='dive slugs, e.g. Melmetal_great')
    ap.add_argument('--all', action='store_true', help='newest blob of every slug')
    ap.add_argument('--since', help='blob time stamp lower bound, YYYYMMDD[_HHMMSS]')
    ap.add_argument('--until', help='blob time stamp upper bound, YYYYMMDD[_HHMMSS]')
    ap.add_argument('--glob', help='only slugs matching this shell pattern (with --all)')
    ap.add_argument('--movesets', choices=('all', 'primary'), default='all')
    ap.add_argument('--out', default=str(DEFAULT_OUT))
    ap.add_argument('--replay-dir', default=str(REPLAY_DIR))
    ap.add_argument('--verify', action='store_true',
                    help='re-decode every written file and compare with the blob exactly')
    ap.add_argument('--manifest-only', action='store_true',
                    help='rewrite manifest.json from the files already in --out; export nothing')
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')
    if a.manifest_only:
        if a.all or a.slugs:
            ap.error('--manifest-only takes no slugs and no --all')
        try:
            doc = write_manifest(a.out)
        except (ExportError, PgdxError) as e:
            logger.error(f'manifest not written: {e}')
            return 1
        logger.info(f"manifest: {len(doc['files'])} file(s)")
        return 0
    if bool(a.all) == bool(a.slugs):
        ap.error('give slugs or --all (not both)')
    until = a.until + '_999999' if a.until and len(a.until) == 8 else a.until
    blobs = newest_blobs(a.replay_dir, None if a.all else set(a.slugs), a.since, until, a.glob)
    missing = [] if a.all else sorted(set(a.slugs) - set(blobs))
    if missing:
        ap.error(f'no blob for: {", ".join(missing)}')
    logger.info(f'exporting {len(blobs)} blob(s)')      # the bake dashboard's total for this step
    failed = []
    for slug, blob in blobs.items():
        t0 = time.time()
        try:
            recs = export_blob(blob, a.out, a.movesets, a.verify)
        except Exception as e:      # any per-blob failure (half-written blob, ...) skips it
            logger.error(f'{slug}: {type(e).__name__}: {e}')
            failed.append(slug)
            continue
        logger.info(f'{slug}: {len(recs)} files, {sum(r["bytes"] for r in recs)} B, '
                    f'{time.time() - t0:.1f} s ({os.path.basename(blob)})')
    try:
        write_manifest(a.out)
    except (ExportError, PgdxError) as e:
        logger.error(f'manifest not written: {e}')
        failed.append('manifest.json')
    if failed:
        logger.error(f'{len(failed)} slug(s) failed: {", ".join(failed)}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
