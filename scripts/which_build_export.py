#!/usr/bin/env python
"""The "Which one to build?" data of a dive page as JSON, for other programs.

A dive page prints its builds as prose and tables. This module writes the
same computed builds as one small JSON file per (dive, moveset), next to the
page, and a site-wide manifest that lists them. The contract (every key, the
member-mask encoding, what changes the version) is
``docs/which_build_export_format.md``; a change to the layout there bumps
``VERSION``.

The files are numbers and identifiers, not sentences: the one piece of text
is each rule as the page prints it, carried beside its structured form.

Written at render time (``deep_dive._which_build_sections``) from the builds
the page itself printed, so the two cannot disagree. The manifest is rebuilt
by ``scripts/publish_website.sh``::

    python scripts/which_build_export.py --site userdata/website
"""
import argparse
import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import numpy as np

FORMAT = 'pogodives-which-build'
MANIFEST_FORMAT = 'pogodives-which-build-manifest'
VERSION = 1
MANIFEST_DIR = 'which_build'
FILE_RE = re.compile(r'^which_build\.m(\d+)\.json$')
MASK_BITS = 4096
MASK_ENCODING = ('base64 of 512 bytes; bit index = atk_iv * 256 + def_iv * 16 '
                 '+ sta_iv; bit 7 of byte 0 is index 0')
_BLOB_TS = re.compile(r'^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})_')


def file_name(arm):
    return f'which_build.m{int(arm)}.json'


def simulated_at(blob_name):
    """'20261219_042411_Altaria_great.replay.pkl.gz' -> '2026-12-19T04:24:11'.

    The time the dive wrote its replay blob, in the baking machine's local
    time (no offset). None when the name carries no time stamp.
    """
    m = _BLOB_TS.match(os.path.basename(str(blob_name or '')))
    if not m:
        return None
    y, mo, d, h, mi, s = m.groups()
    return f'{y}-{mo}-{d}T{h}:{mi}:{s}'


def pack_mask(meta, mask):
    """A boolean row mask over ``meta`` as the 4096-bit IV mask (base64)."""
    bits = np.zeros(MASK_BITS, dtype=np.uint8)
    rows = np.nonzero(np.asarray(mask, dtype=bool))[0]
    iv = np.asarray(meta)[rows, :3].astype(np.int64)
    bits[iv[:, 0] * 256 + iv[:, 1] * 16 + iv[:, 2]] = 1
    return base64.b64encode(np.packbits(bits).tobytes()).decode('ascii')


def unpack_mask(text):
    """The inverse of :func:`pack_mask`: a sorted list of (atk, def, sta)."""
    bits = np.unpackbits(np.frombuffer(base64.b64decode(text), dtype=np.uint8))
    return [(int(i) >> 8, (int(i) >> 4) & 15, int(i) & 15)
            for i in np.nonzero(bits)[0]]


def find_entry_id(state):
    """PvPoke's speciesId for the dive's species (``golisopod_shadow``), or
    None when the gamemaster has no such entry."""
    from gopvpsim.pokemon import find_pokemon_entry
    entry = find_pokemon_entry(
        state['species'] + (' (Shadow)' if state.get('shadow') else ''))
    return entry['speciesId'] if entry else None


def _spread(meta, idx):
    a, d, s, lv = (meta[idx, k] for k in range(4))
    return {'iv': [int(a), int(d), int(s)], 'level': float(lv)}


def _rule(d, envelope, planes):
    """The rule block: structured terms beside the printed text, or None
    (with the IV envelope) when no rule fits the member list.

    Every ``*printed`` key is the decimal the page prints for that number,
    as text. Read back as a number it selects the same spreads as the exact
    value beside it (``deep_dive_builds.print_thr``)."""
    import deep_dive_builds as builds

    def printed(ax, op, t):
        return builds.thr_text(builds.print_thr(t, planes[ax], op)[0])
    if d is None:
        return None, envelope
    out = {'family': d['family'], 'text': builds.display_rule(d['rule']),
           'exact': not (d.get('n_extra') or d.get('n_missing')),
           'n_rule': int(d['n_rule']), 'n_extra': int(d['n_extra']),
           'n_missing': int(d['n_missing']), 'jaccard': float(d['jaccard']),
           'terms': None, 'atk_floor': None, 'steps': None, 'trade': None}
    if d.get('terms') is not None:
        out['terms'] = [{'stat': ax, 'op': op, 'value': float(t),
                         'printed': printed(ax, op, t)}
                        for ax, op, t in d['terms']]
    if d.get('steps') is not None:
        out['atk_floor'] = float(d['atk_floor'])
        out['atk_floor_printed'] = printed('atk', '>=', d['atk_floor'])
        out['steps'] = [{'hp': float(h), 'def_floor': float(df),
                         'n_members': int(n), 'def_shortest': float(p),
                         'def_printed': builds.thr_text(p)}
                        for h, df, n, p in d['steps']]
    if d.get('trade_terms') is not None:
        t = d['trade_terms']
        out['trade'] = {'atk_floor': float(t['atk_floor']),
                        'hp_weight': float(t['k']), 'floor': float(t['c']),
                        'atk_floor_printed': builds.thr_text(t['atk_floor']),
                        'hp_weight_printed': f"{t['k']:g}",
                        'floor_printed': builds.thr_text(t['c'])}
    return out, None


def _region(ctx, b, n_scen):
    """One build (or the wide region) of one preset."""
    mw = b['most_winning_member']
    rule, env = _rule(b['description'], b.get('iv_envelope'),
                      ctx['planes'])
    hon = b['honesty']
    return {
        'role': b['role'],
        'size': int(b['size']),
        'members': pack_mask(ctx['meta'], b['_mask']),
        'rule': rule,
        'iv_envelope': env,
        'guaranteed': {
            'in_preset': int(b['n_guaranteed_weighted']),
            'all_shields': int(b['n_guaranteed']),
            'material': int(b['n_guaranteed_material']),
            'all_modes': int(hon['n_guaranteed_all_modes']),
            'n_modes': int(hon['n_modes']),
            'cells': sorted(int(r['ci']) for r in b['guaranteed']),
        },
        'gives_up': {'n': int(b['n_gives_up']),
                     'material': int(b['n_gives_up_material']),
                     'cells': sorted(int(r['ci']) for r in b['gives_up'])},
        'best_member': dict(
            _spread(ctx['meta'], mw['idx']), sp_rank=int(mw['sp_rank']),
            wins=int(mw['wins']), denominator=int(mw['denominator']),
            wins_all_shields=int(mw['wins_all']),
            denominator_all_shields=int(n_scen * ctx['n_opp'])),
        'holds_sp_rank1': bool(b['rank1_in']),
    }


def sidecar(state, arm, facts, page=None):
    """The JSON document for one arm, or None when it has no builds."""
    import deep_dive_builds as builds
    ab = facts.get('_builds') if facts and not facts.get('_failed') else None
    if not ab:
        return None
    ctx, frame = ab['ctx'], ab['frame']
    meta = ctx['meta']
    scen = list(ctx['scen_labels'])
    n_scen = len(scen)
    md = state['moveset_data'][arm]
    stamp = state.get('bake_stamp') or state.get('mirror_population') or {}
    blob = os.path.basename(str(state.get('replay_blob_path') or ''))
    slug = state['species'].replace(' ', '_').replace('(', '').replace(')', '')
    slug += f"_{state['league']}"
    slug += f"_{state['cup']}" if state.get('cup') else ''
    slug += '_shadow' if state.get('shadow') else ''
    from gopvpsim.pokemon import bestbuddy_caps
    # The opponents and the PvPoke rank each held when this page was
    # rendered: ranks are read live at render time, so this changes when
    # the rankings do even though the sims did not.
    pool = json.dumps([[n, c['rank']] for n, c in
                       zip(ctx['names'], ctx['cells'][:ctx['n_opp']])])
    cells = [{'opponent': ctx['names'][c['oi']], 'scenario': c['scenario'],
              'opponent_rank': (None if c['rank'] is None else int(c['rank'])),
              'grid_win_rate': round(float(c['wr']), 4),
              'material': bool(c['material'])} for c in frame['cells']]
    fam_rows, fam_index = [], {}

    def fam(f):
        key = f['_mask'].tobytes()
        if key not in fam_index:
            fam_index[key] = len(fam_rows)
            rule, _env = _rule(f['description'], None, ctx['planes'])
            g = np.asarray(f['_g'], dtype=bool)
            by = {}
            for pk in ab['presets']:
                w = builds.cell_weights(
                    frame['cells'], builds.preset_weights(pk, scen))
                by[pk] = int((g & (w > 0)).sum())
            fam_rows.append({
                'seed': dict(_spread(meta, f['seed_idx']),
                             kind=f['seed_kind']),
                'size': int(f['size']),
                'members': pack_mask(meta, f['_mask']),
                'rule': rule,
                'guaranteed': {
                    'all_shields': int(f['n_guaranteed']),
                    'by_preset': by,
                    # Counted at the page's own mode only: a family has no
                    # across-modes count (the page says so in a hover).
                    'n_modes': 1,
                    'cells': [int(i) for i in np.nonzero(g)[0]],
                },
                'holds_sp_rank1': bool(f['rank1_in']),
            })
        return fam_index[key]

    presets = []
    for pk in builds.PRESET_KEYS:
        bl = ab['presets'].get(pk)
        if bl is None:
            continue
        presets.append({
            'key': pk,
            'label': builds.PRESET_LABEL[pk],
            'scenarios': [scen[i] for i, w in enumerate(bl['weights'])
                          if w > 0],
            'n_decision_cells': int(bl['n_decision_weighted']),
            'n_material_cells': int(bl['n_decision_weighted_material']),
            'builds': [_region(ctx, b, n_scen) for b in bl['builds']],
            'wide': (None if not bl.get('wide')
                     else _region(ctx, bl['wide'], n_scen)),
            'families': [fam(f) for f in bl.get('families') or []],
        })
    r1 = int(np.argmin(ctx['sp_rank']))
    label = md['label']
    fast, _, charged = label.partition(' / ')
    return {
        'format': FORMAT, 'version': VERSION,
        'slug': slug,
        'page': page,
        'species': state['species'], 'shadow': bool(state.get('shadow')),
        'species_id': find_entry_id(state),
        'league': state['league'], 'cup': state.get('cup'),
        'moveset': {'index': int(arm), 'label': label, 'fast': fast,
                    'charged': [c.strip() for c in charged.split(',')
                                if c.strip()]},
        'level_cap': {'variant': 'default', 'max_level': None,
                      'league_max_level': float(
                          bestbuddy_caps(state['league'])[0])},
        'mode': ab['ctx']['mode'],
        'stamps': {'engine_hash': stamp.get('engine_hash'),
                   'gamemaster_hash': stamp.get('gamemaster_hash'),
                   'opponent_pool_hash': hashlib.sha256(
                       pool.encode()).hexdigest()[:12]},
        'simulated_at': simulated_at(blob),
        'blob': blob or None,
        'n_spreads': int(ctx['n_iv']), 'n_opponents': int(ctx['n_opp']),
        'scenarios': scen,
        'n_decision_cells': int(ab['n_decision_cells']),
        'n_material_cells': int(ab['n_material_cells']),
        'cells': cells,
        'mask_encoding': MASK_ENCODING,
        'sp_rank1': dict(_spread(meta, r1),
                         wins_all_shields=int(ctx['win2'][r1].sum()),
                         denominator_all_shields=int(n_scen * ctx['n_opp'])),
        'presets_identical': bool(ab['presets_identical']),
        'presets': presets,
        'families': fam_rows,
    }


def write_sidecars(state, all_facts, pages=None):
    """Write one file per arm that has builds beside the dive page and
    remove every other ``which_build.m*.json`` there. ``pages`` maps an arm
    to its page's file name. Returns the names written."""
    if not state.get('html_path'):      # a state with no page to sit beside
        return []
    out_dir = Path(state['html_path']).parent
    written = []
    for arm, facts in enumerate(all_facts or []):
        doc = sidecar(state, arm, facts, (pages or {}).get(arm))
        if doc is None:
            continue
        name = file_name(arm)
        tmp = out_dir / (name + '.tmp')
        tmp.write_text(json.dumps(doc, separators=(',', ':')) + '\n')
        os.replace(tmp, out_dir / name)
        written.append(name)
    if out_dir.is_dir():
        for p in out_dir.iterdir():
            if FILE_RE.match(p.name) and p.name not in written:
                p.unlink()
    return written


def build_manifest(site):
    """Write ``<site>/which_build/manifest.json`` listing every sidecar.

    Raises ValueError on a file of another format or version: an app reads
    one version, so a mixed site must not be listed as if it were uniform.
    """
    site = Path(site)
    files = []
    # The Meta Explorer export of the same publish, when the site has one:
    # each sidecar names its .pgdx core file, and both manifests get one id.
    meta_path = site / 'meta' / 'data' / 'manifest.json'
    meta = json.loads(meta_path.read_text()) if meta_path.is_file() else None
    core = {(f['slug'], f['moveset_index']): f
            for f in (meta or {}).get('files', [])
            if f.get('kind') == 'core' and f.get('variant') == 'default'}
    for p in sorted(site.glob('*/which_build.m*.json')):
        if not FILE_RE.match(p.name):
            continue
        data = p.read_bytes()
        doc = json.loads(data)
        if doc.get('format') != FORMAT or doc.get('version') != VERSION:
            raise ValueError(
                f"{p}: {doc.get('format')} v{doc.get('version')}, expected "
                f"{FORMAT} v{VERSION}; re-render that dive")
        files.append({
            'url': f'{p.parent.name}/{p.name}',
            'page': (None if not doc.get('page')
                     else f"{p.parent.name}/{doc['page']}"),
            'slug': doc['slug'], 'species': doc['species'],
            'shadow': doc['shadow'], 'league': doc['league'],
            'cup': doc['cup'],
            'moveset_index': doc['moveset']['index'],
            'moveset_label': doc['moveset']['label'],
            'stamps': doc['stamps'], 'simulated_at': doc['simulated_at'],
            'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
            'species_id': doc.get('species_id'),
            'pgdx': (None if (doc['slug'], doc['moveset']['index']) not in core
                     else {k: core[doc['slug'], doc['moveset']['index']][k]
                           for k in ('file', 'sha256')}),
        })
    # Dive pages (a directory with a vintage stamp) that have no sidecar:
    # the page prints no builds there, so a missing file is not an error.
    have = {f['page'] for f in files}
    no_builds = sorted(
        f'{d.name}/{p.name}' for d in site.iterdir()
        if (d / 'vintage.toml').is_file()
        for p in d.glob('index*.html')
        if f'{d.name}/{p.name}' not in have)
    publish_id = hashlib.sha256(json.dumps(
        [[f['url'], f['sha256']] for f in files]
        + [[f['file'], f['sha256']] for f in (meta or {}).get('files', [])]
    ).encode()).hexdigest()[:16]
    if meta is not None:
        meta['publish_id'] = publish_id
        tmp = meta_path.with_name('manifest.json.tmp')
        tmp.write_text(json.dumps(meta, indent=1) + '\n')
        os.replace(tmp, meta_path)
    out = site / MANIFEST_DIR
    out.mkdir(exist_ok=True)
    doc = {'format': MANIFEST_FORMAT, 'version': VERSION,
           'publish_id': publish_id, 'no_builds': no_builds, 'files': files}
    tmp = out / 'manifest.json.tmp'
    tmp.write_text(json.dumps(doc, indent=1) + '\n')
    os.replace(tmp, out / 'manifest.json')
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--site', required=True,
                    help='the built site, e.g. userdata/website')
    a = ap.parse_args(argv)
    doc = build_manifest(a.site)
    sys.stdout.write(f"which_build manifest: {len(doc['files'])} file(s)\n")
    return 0


if __name__ == '__main__':
    sys.exit(main())
