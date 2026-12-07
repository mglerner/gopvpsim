#!/usr/bin/env python
"""Build the meta-report page: one static index.html (+ an optional data/ dir).

The page (scripts/meta_report_engine.js, inlined) fetches .pgdx export files
from ``data/`` next to it and compiles the meta report in the browser. Named
metas come from ``metas/*.toml`` and are embedded in the page. See
docs/meta_report_page.md.

Usage::

    python scripts/build_meta_report_page.py
    python scripts/build_meta_report_page.py --data-dir userdata/meta_export --link

``--out`` defaults to userdata/dives/meta_page_test/meta/ (never the website).
``--data-dir`` copies manifest.json and every file it lists into <out>/data/
(``--link`` makes <out>/data a symlink to the export directory instead).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / 'src', REPO / 'scripts'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from gopvpsim.attribution import PVPOKE_ATTRIBUTION_HTML, support_footer_html  # noqa: E402
from gopvpsim.theme import (data_theme_attr, theme_css, theme_head_script,  # noqa: E402
                            theme_picker_html)
import dive_registry  # noqa: E402

ENGINE = REPO / 'scripts' / 'meta_report_engine.js'
METAS_DIR = REPO / 'metas'
DEFAULT_OUT = REPO / 'userdata' / 'dives' / 'meta_page_test' / 'meta'
WEBSITE_DIR = REPO / 'userdata' / 'website'
LEAGUES = ('great', 'ultra', 'master')
META_ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]*$')
DATA_PATH = 'data/'


class MetaError(ValueError):
    """A metas/*.toml file breaks the named-meta schema."""


def mon_id(species, shadow):
    """'Corsola (Galarian)', False -> 'corsola_galarian': the export slug
    (meta_export.state_slug) without its league token, lower-cased."""
    s = species.replace(' ', '_').replace('(', '').replace(')', '')
    return (s + ('_shadow' if shadow else '')).lower()


def load_meta(path):
    """One named meta, validated (docs/meta_report_page.md 'Named metas')."""
    path = Path(path)
    with open(path, 'rb') as f:
        d = tomllib.load(f)
    allowed = {'id', 'title', 'league', 'source', 'entries'}
    if set(d) - allowed:
        raise MetaError(f'{path.name}: unknown key(s) {sorted(set(d) - allowed)}')
    if not isinstance(d.get('id'), str) or not META_ID_RE.match(d['id']) or d['id'] != path.stem:
        raise MetaError(f'{path.name}: id must match the file name and [a-z0-9-]')
    if not isinstance(d.get('title'), str) or not d['title'].strip():
        raise MetaError(f'{path.name}: title is required')
    if d.get('league') not in LEAGUES:
        raise MetaError(f'{path.name}: league must be one of {LEAGUES}')
    if 'source' in d and not isinstance(d['source'], str):
        raise MetaError(f'{path.name}: source must be a string')
    entries = d.get('entries')
    if not isinstance(entries, list) or not entries:
        raise MetaError(f'{path.name}: needs at least one [[entries]]')
    out, seen = [], set()
    for i, e in enumerate(entries):
        if set(e) - {'species', 'shadow'} or not isinstance(e.get('species'), str):
            raise MetaError(f'{path.name}: entry {i}: keys are species (required), shadow')
        shadow = e.get('shadow', False)
        if not isinstance(shadow, bool):
            raise MetaError(f'{path.name}: entry {i}: shadow must be true or false')
        key = (e['species'], shadow)
        if key in seen:
            raise MetaError(f'{path.name}: entry {i}: {key} listed twice')
        seen.add(key)
        out.append({'species': e['species'], 'shadow': shadow, 'mon': mon_id(e['species'], shadow)})
    meta = {'id': d['id'], 'title': d['title'], 'league': d['league'], 'entries': out}
    if 'source' in d:
        meta['source'] = d['source']
    return meta


def load_metas(metas_dir=METAS_DIR):
    return [load_meta(p) for p in sorted(Path(metas_dir).glob('*.toml'))]


def existing_dives(website_dir=WEBSITE_DIR):
    """Dive directories that exist (link only what resolves), or None when
    there is no website directory to check against."""
    w = Path(website_dir)
    if not w.is_dir():
        return None
    return sorted(p.name for p in w.iterdir() if (p / 'index.html').is_file()
                  and re.search(r'-(great|ultra|master)-league$', p.name))


def move_names():
    """{move id: display name} for every gamemaster move, through the dive
    pages' one rule (auto_gen_narrative.move_display); the page falls back to
    the same tidied id for a move this map lacks."""
    from auto_gen_narrative import move_display
    from gopvpsim.data import load_gamemaster
    return {m['moveId']: move_display(m['moveId']) for m in load_gamemaster()['moves'] if m.get('moveId')}


def damage_data(data_dir):
    """The static move and type data the page's damage steps need
    (meta_analysis.damage_static_for_headers), for the species and moves
    named by the CORE files the page can load from ``data_dir`` (plain league
    dives, default level-cap variant: the files indexManifest keeps)."""
    import meta_analysis
    from meta_export import unpack
    data_dir = Path(data_dir)
    manifest = json.loads((data_dir / 'manifest.json').read_text())
    headers = [unpack((data_dir / f['file']).read_bytes())[0] for f in manifest['files']
               if f['kind'] == 'core' and f['variant'] == 'default' and f['cup'] is None]
    return meta_analysis.damage_static_for_headers(headers)


def slug_exceptions():
    """dive_registry.SLUG_EXCEPTIONS keyed the way the engine's diveSlug looks them up."""
    return {f'{sp}|{lg}|{int(sh)}': slug for (sp, lg, sh), slug in
            dive_registry.SLUG_EXCEPTIONS.items()}


PAGE_CSS = """
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         max-width: 1180px; margin: 32px auto; padding: 0 16px;
         background: var(--bg); color: var(--text); line-height: 1.45; }
  h1 { color: var(--title); margin-bottom: 4px; }
  h2 { color: var(--heading); border-bottom: 1px solid var(--border); padding-bottom: 4px;
       font-size: 1.15em; margin-top: 28px; }
  h3 { color: var(--heading); font-size: 1.02em; margin: 18px 0 4px; }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }
  .breadcrumb { font-size: 14px; color: var(--text-muted); }
  .picker { background: var(--surface); padding: 4px 10px; border-radius: 2px; margin: 6px 0; }
  .picker > summary { background: none; padding: 2px 0; line-height: 1.7; }
  .picker[open] > summary .chips { display: none; }
  .chip { display: inline-block; font-size: 12px; line-height: 1.5; padding: 0 6px; margin: 1px 0;
       background: var(--surface-2); border: 1px solid var(--border-2); border-radius: 9px; }
  .pk-edit { font-size: 13px; color: var(--accent); text-decoration: underline; margin-left: 4px; }
  .picker select, .picker input, .picker button, .check input, .check button {
       font: inherit; font-size: 14px; color: var(--text); background: var(--surface-2);
       border: 1px solid var(--border-2); border-radius: 2px; padding: 2px 6px; }
  .mon-row { margin: 4px 0; }
  .mon-id { width: 16em; max-width: 100%; }
  .check input { width: 4em; }
  .check { margin: 8px 0 4px; padding: 8px 10px; background: var(--surface); }
  table.t { border-collapse: collapse; font-size: 13px; margin: 6px 0 10px; width: 100%; }
  table.t th, table.t td { border-bottom: 1px solid var(--border); padding: 3px 6px;
       text-align: left; vertical-align: top; }
  table.t th { color: var(--heading); background: var(--surface); }
  td.num { font-variant-numeric: tabular-nums; white-space: nowrap; }
  .win { color: var(--win); } .loss { color: var(--loss); } .tie { color: var(--tie); }
  .muted { color: var(--text-muted); } .small { font-size: 13px; }
  .err { color: var(--loss); }
  .cav { color: var(--notable); font-weight: bold; cursor: help; }
  dl.howto dt { font-weight: bold; margin-top: 6px; }
  dl.howto dd { margin: 0 0 0 1.2em; color: var(--text-muted); font-size: 14px; }
  .about { color: var(--text-muted); font-size: 13px; margin-top: 30px;
       border-top: 1px solid var(--border); padding-top: 12px; }
  .scroll { overflow-x: auto; }
  details { margin: 6px 0; }
  details > summary { cursor: pointer; padding: 4px 6px; background: var(--surface); border-radius: 2px; }
  details[open] > summary { margin-bottom: 6px; }
  .gl { text-decoration: underline dotted var(--text-muted); text-underline-offset: 2px; cursor: help; }
  .headline { font-size: 16px; margin: 10px 0 4px; }
  .headline b { color: var(--title); }
  h3#findings { margin-top: 10px; }
  .glance h4 { color: var(--heading); font-size: 0.95em; margin: 8px 0 2px; }
  table.finds td { white-space: nowrap; }
  .sbar { display: inline-block; position: relative; width: 60px; height: 8px; vertical-align: middle;
       background: var(--bar-track); border-radius: 1px; }
  .sbar span { position: absolute; top: 0; bottom: 0; min-width: 2px; background: var(--accent); }
  .tag { font-size: 11px; padding: 0 4px; border: 1px solid var(--border-2); border-radius: 2px; color: var(--text-muted);
       white-space: nowrap; }
  /* rank-1-loses rows: tint + a solid left bar (not hue alone) */
  table.finds tr.r1loss td { background: color-mix(in srgb, var(--loss) 14%, var(--bg)); }
  table.finds tr.r1loss td:first-child { box-shadow: inset 4px 0 0 var(--loss); padding-left: 8px; font-weight: 600; }
  .hl-swatch { display: inline-block; width: 14px; height: 10px; vertical-align: middle;
       background: color-mix(in srgb, var(--loss) 14%, var(--bg)); box-shadow: inset 4px 0 0 var(--loss); }
  ul.shared { margin: 4px 0; padding-left: 1.2em; font-size: 14px; }
  ul.shared li { margin: 2px 0; }
  /* matchup grid: mini-cells, one class each, hue + glyph (+ hatch) */
  .mc { display: inline-flex; align-items: center; justify-content: center; width: 12px; height: 12px;
        font: bold 10px/1 ui-monospace, Menlo, Consolas, monospace; border-radius: 1px; }
  .c-win { background: var(--win); color: var(--bg); }
  .c-loss { background: var(--loss); color: var(--bg); }
  .c-tie { background: var(--catw-none); color: var(--bg); }
  .c-depends { background: var(--catw-bulk); color: var(--bg); }
  .c-bait { background: var(--catw-tilt); color: var(--bg); }
  .c-na { background: var(--text-muted); color: var(--bg); }
  .c-none { background: var(--bar-track); }
  .c-nosim { background: repeating-linear-gradient(45deg, var(--text-muted) 0 1px, transparent 1px 4px);
        outline: 1px solid var(--border); outline-offset: -1px; }
  .mg { display: inline-grid; grid-template-columns: repeat(3, 12px); gap: 2px; padding: 3px;
        border-radius: 2px; text-decoration: none; }
  a.mg:hover, a.mg:focus-visible { background: var(--surface); outline: 2px solid var(--accent); text-decoration: none; }
  table.mgrid { border-collapse: separate; border-spacing: 2px; font-size: 13px; }
  table.mgrid caption { caption-side: top; text-align: left; font-size: 13px; color: var(--text-muted); padding: 4px 0; }
  table.mgrid td { padding: 0; text-align: center; }
  .mg-corner { font-size: 12px; font-weight: normal; color: var(--text-muted); text-align: left; vertical-align: bottom; }
  .mg-col { vertical-align: bottom; font-weight: normal; padding: 0 0 4px; }
  .vt { writing-mode: vertical-rl; transform: rotate(180deg); white-space: nowrap; font-size: 12px; }
  .mg-row { position: sticky; left: 0; z-index: 1; background: var(--bg); text-align: left; font-weight: normal;
        white-space: nowrap; padding-right: 8px; }
  .mg-key { margin: 4px 0; }
  .kk { white-space: nowrap; margin-right: 10px; }
  /* charge-move priority matrix: hue + glyph; the pair panel's SVG */
  .cmp-wrap { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-start; }
  .cmp-wrap > .scroll { flex: 0 1 auto; max-width: 100%; }
  .cc { display: inline-flex; align-items: center; justify-content: center; min-width: 30px; height: 22px; padding: 0 2px;
        font: bold 11px/1 ui-monospace, Menlo, Consolas, monospace; color: var(--bg); border: 0; border-radius: 2px;
        cursor: pointer; }
  .cc.ck { min-width: 16px; height: 14px; cursor: default; vertical-align: middle; }
  .cc .cs { font-size: 9px; margin-left: 1px; }
  .cc:hover, .cc:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
  .cc[aria-pressed="true"] { outline: 2px solid var(--text); outline-offset: 1px; }
  .k-always { background: var(--win); }
  .k-never { background: var(--loss); }
  .k-depends { background: var(--catw-bulk); }
  .cmp-panel { flex: 1 1 360px; max-width: 600px; background: var(--surface); padding: 6px 10px; border-radius: 2px; }
  .cmp-head { font-size: 14px; }
  .cmp-close { font: inherit; font-size: 13px; color: var(--text); background: var(--surface-2);
       border: 1px solid var(--border-2); border-radius: 2px; padding: 0 6px; cursor: pointer; }
  .cmp-key { margin: 2px 0; }
  .sw { vertical-align: middle; margin-right: 2px; }
  .cmp-svg { display: block; max-width: 100%; height: auto; }
  .cmp-svg text { font-size: 10px; fill: var(--text-muted); }
  .cmp-svg .ax { stroke: var(--border-2); }
  .sa-top { fill: var(--opp-8); }
  .sa-rest { fill: var(--opp-8); fill-opacity: 0.3; }
  .hs { fill: var(--opp-2); }
  .hl { fill: var(--opp-2); fill-opacity: 0.5; }
  .sb-edge { stroke: var(--opp-2); stroke-width: 1.2; }
  .ma { stroke: var(--opp-8); stroke-width: 1.5; }
  .mb { stroke: var(--opp-2); stroke-width: 1.5; stroke-dasharray: 4 3; }
  .ma-d, .mb-d { stroke-width: 1; }
  .sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
       overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
"""


def render_page(metas, dives, engine_js, exceptions, moves=None, damage=None):
    """The page's HTML. The engine is inlined; the config (named metas, the
    dive directories to link, the data path, move display names, the damage
    steps' static move / type data or null) is embedded as JSON."""
    if re.search(r'</script', engine_js, re.I):
        raise ValueError('engine source contains "</script"; it cannot be inlined')
    cfg = {'dataPath': DATA_PATH, 'metas': metas, 'existingDives': dives,
           'slugExceptions': exceptions, 'moveNames': moves or {}, 'damageData': damage}
    cfg_json = json.dumps(cfg, sort_keys=True, ensure_ascii=True,
                          separators=(',', ':')).replace('<', '\\u003c')
    return f"""<!DOCTYPE html>
<html {data_theme_attr()}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{theme_head_script()}
<title>Meta report - pogo-dives</title>
<style>{theme_css()}{PAGE_CSS}</style>
</head>
<body>
{theme_picker_html()}
<p class="breadcrumb"><a href="../index.html">pogo-dives</a> / meta report</p>
<h1>Meta report</h1>
<p class="muted small">Auto-generated from simulation data.</p>
<noscript><p class="err">This page needs JavaScript.</p></noscript>
<div id="meta-app"></div>
<div id="meta-status" class="muted" role="status" aria-live="polite"></div>
<div id="meta-report"></div>
<p class="about">{PVPOKE_ATTRIBUTION_HTML}</p>
{support_footer_html('../')}<script type="application/json" id="meta-config">{cfg_json}</script>
<script>
{engine_js}
</script>
</body>
</html>
"""


def _sha256(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def stage_data(data_dir, out_data, link=False):
    """Copy manifest.json + every file it lists into ``out_data`` (verified
    against the manifest's SHA-256), or symlink ``out_data`` to ``data_dir``.
    Never writes inside ``data_dir``."""
    data_dir, out_data = Path(data_dir).resolve(), Path(out_data)
    man_path = data_dir / 'manifest.json'
    manifest = json.loads(man_path.read_text())
    if manifest.get('format') != 'pgdx-manifest':
        raise ValueError(f'{man_path}: not a pgdx manifest')
    if out_data.is_symlink():
        out_data.unlink()
    elif out_data.exists():
        if out_data.resolve() == data_dir:
            raise ValueError(f'refusing to replace {out_data}: it is the export directory')
        shutil.rmtree(out_data)
    if link:
        out_data.symlink_to(data_dir, target_is_directory=True)
        return len(manifest['files'])
    out_data.mkdir(parents=True)
    for f in manifest['files']:
        src = data_dir / f['file']
        if _sha256(src) != f['sha256']:
            raise ValueError(f'{src}: content does not match the manifest (export still running?)')
        shutil.copy2(src, out_data / f['file'])
    shutil.copy2(man_path, out_data / 'manifest.json')
    return len(manifest['files'])


def build(out, data_dir=None, link=False, metas_dir=METAS_DIR, website_dir=WEBSITE_DIR):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    page = render_page(load_metas(metas_dir), existing_dives(website_dir),
                       ENGINE.read_text(), slug_exceptions(), move_names(),
                       damage_data(data_dir) if data_dir else None)
    tmp = out / '.index.html.tmp'
    tmp.write_text(page)
    os.replace(tmp, out / 'index.html')
    n = stage_data(data_dir, out / 'data', link) if data_dir else None
    return out / 'index.html', n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--out', default=str(DEFAULT_OUT), help='output directory (index.html, data/)')
    ap.add_argument('--data-dir', help='export directory holding manifest.json + .pgdx files')
    ap.add_argument('--link', action='store_true', help='symlink <out>/data to --data-dir instead of copying')
    ap.add_argument('--metas-dir', default=str(METAS_DIR))
    ap.add_argument('--website-dir', default=str(WEBSITE_DIR),
                    help='published site, read to decide which dive pages to link')
    a = ap.parse_args(argv)
    if a.link and not a.data_dir:
        ap.error('--link needs --data-dir')
    page, n = build(a.out, a.data_dir, a.link, a.metas_dir, a.website_dir)
    print(f'wrote {page}' + ('' if n is None else
                             f"; data: {n} files {'linked' if a.link else 'copied'}"))
    return 0


if __name__ == '__main__':
    sys.exit(main())
