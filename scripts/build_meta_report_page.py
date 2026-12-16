#!/usr/bin/env python
"""Build the meta-report page: one static index.html (+ an optional data/ dir).

The page (scripts/meta_report_*.js and *.css, inlined in the fixed order of
SCRIPT_FILES / CSS_FILES) fetches .pgdx export files from ``data/`` next to
it and compiles the meta report in the browser. Named metas come from
``metas/*.toml`` and are embedded in the page. See docs/meta_report_page.md.

Usage::

    python scripts/build_meta_report_page.py
    python scripts/build_meta_report_page.py --data-dir userdata/meta_export --link

``--out`` defaults to userdata/dives/meta_page_test/meta/ (never the website).
``--data-dir`` copies manifest.json and every file it lists into <out>/data/
(``--link`` makes <out>/data a symlink to the export directory instead) and
stages one sprite per species into <out>/sprites/ from the local sprite cache
(never the network; ``--no-sprites`` skips it and every sprite falls back to
its letters).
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

SCRIPTS_DIR = REPO / 'scripts'
# Inlined in this order into one <script> (each view file reads the
# namespaces of the files before it), and the CSS into the <style> after
# theme_css().
SCRIPT_FILES = ('meta_report_engine.js', 'meta_report_common.js', 'meta_report_landing.js',
                'meta_report_pair.js', 'meta_report_mine.js', 'meta_report_app.js')
CSS_FILES = ('meta_report_page.css', 'meta_report_landing.css', 'meta_report_pair.css',
             'meta_report_mine.css', 'meta_report_wide.css')
METAS_DIR = REPO / 'metas'
DEFAULT_OUT = REPO / 'userdata' / 'dives' / 'meta_page_test' / 'meta'
WEBSITE_DIR = REPO / 'userdata' / 'website'
LEAGUES = ('great', 'ultra', 'master')
META_ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]*$')
DATA_PATH = 'data/'
SPRITE_CACHE = Path.home() / 'Documents' / 'gopvpsim_cache' / 'sprites'
SPRITE_PX = 128          # staged size: sharp at 56-92 CSS px on 2x screens
SPRITE_COLORS = 128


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
    allowed = {'id', 'title', 'league', 'cup', 'source', 'entries'}
    if set(d) - allowed:
        raise MetaError(f'{path.name}: unknown key(s) {sorted(set(d) - allowed)}')
    if not isinstance(d.get('id'), str) or not META_ID_RE.match(d['id']) or d['id'] != path.stem:
        raise MetaError(f'{path.name}: id must match the file name and [a-z0-9-]')
    if not isinstance(d.get('title'), str) or not d['title'].strip():
        raise MetaError(f'{path.name}: title is required')
    if d.get('league') not in LEAGUES:
        raise MetaError(f'{path.name}: league must be one of {LEAGUES}')
    if 'cup' in d:
        from gopvpsim.data import cup_dive_league
        if not isinstance(d['cup'], str) or cup_dive_league(d['cup']) != d['league']:
            raise MetaError(f'{path.name}: cup must be a {d["league"]} league cup with '
                            'dives (gopvpsim.data.CUP_REGISTRY)')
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
    if 'cup' in d:
        meta['cup'] = d['cup']
    if 'source' in d:
        meta['source'] = d['source']
    return meta


def cup_names(metas):
    """{cup key: display name} for the cups the named metas use."""
    from gopvpsim.data import cup_pretty_name
    return {m['cup']: cup_pretty_name(m['cup']) for m in metas if m.get('cup')}


def load_metas(metas_dir=METAS_DIR):
    # league metas first: a bare address opens metas[0], and a cup meta
    # (dozens of Pokemon) is a heavy first page
    metas = [load_meta(p) for p in sorted(Path(metas_dir).glob('*.toml'))]
    # ... and a cup's metas smallest first (top 10, top 20, all)
    return sorted(metas, key=lambda m: ('cup' in m, len(m['entries']) if 'cup' in m else 0))


def existing_dives(website_dir=WEBSITE_DIR):
    """Dive directories that exist (link only what resolves), or None when
    there is no website directory to check against."""
    w = Path(website_dir)
    if not w.is_dir():
        return None
    return sorted(p.name for p in w.iterdir() if (p / 'index.html').is_file()
                  and re.search(r'-(great|ultra|master)-league$|-[a-z0-9]+-cup$', p.name))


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
    return meta_analysis.damage_static_for_headers(_plain_headers(data_dir))


def _plain_headers(data_dir):
    """Headers of the CORE files the page can load from ``data_dir`` (league
    and limited-cup dives, default level-cap variant: the files indexManifest
    keeps)."""
    from meta_export import unpack
    data_dir = Path(data_dir)
    manifest = json.loads((data_dir / 'manifest.json').read_text())
    return [unpack((data_dir / f['file']).read_bytes())[0] for f in manifest['files']
            if f['kind'] == 'core' and f['variant'] == 'default']


def sprite_species(data_dir):
    """Every species the page can show: the plain-league default CORE files'
    own species and their opponents', in first-seen order."""
    out = []
    for h in _plain_headers(data_dir):
        for sp in [h['species']] + [o['species'] for o in h['opponents']]:
            if sp not in out:
                out.append(sp)
    return out


def _downscale(src, dst):
    """Crop to content, pad square, SPRITE_PX px, SPRITE_COLORS-color palette PNG."""
    from PIL import Image
    im = Image.open(src).convert('RGBA')
    box = im.getbbox()
    if box:
        im = im.crop(box)
    side = max(im.size)
    sq = Image.new('RGBA', (side, side), (0, 0, 0, 0))
    sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    sq = sq.resize((SPRITE_PX, SPRITE_PX), Image.LANCZOS)
    sq.quantize(colors=SPRITE_COLORS, method=Image.Quantize.FASTOCTREE).save(dst, optimize=True)


def stage_sprites(out, species, cache_dir=SPRITE_CACHE, warn=None):
    """Write <out>/sprites/{key}.png for each species found in the local
    sprite cache (gopvpsim.data's: ``{key}.png``, else ``{key}-home.png``;
    key = species_id(species) with '_' -> '-'); never fetches. Downscaled with
    Pillow when it imports, else copied as is (``warn`` gets one message).
    -> {species: 'sprites/{key}.png'} for the species found."""
    from gopvpsim.data import species_id
    out_dir = Path(out) / 'sprites'
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    try:
        import PIL  # noqa: F401
        pil = True
    except ImportError:
        pil = False
        if warn:
            warn('Pillow is not installed: sprites are copied at full size')
    found = {}
    for sp in species:
        key = species_id(sp, shadow=False).replace('_', '-')
        src = next((Path(cache_dir) / n for n in (f'{key}.png', f'{key}-home.png')
                    if (Path(cache_dir) / n).is_file()), None)
        if src is None:
            continue
        dst = out_dir / f'{key}.png'
        if not dst.exists():
            if pil:
                _downscale(src, dst)
            else:
                shutil.copy2(src, dst)
        found[sp] = f'sprites/{key}.png'
    return found


def slug_exceptions():
    """dive_registry.SLUG_EXCEPTIONS keyed the way the engine's diveSlug looks them up."""
    return {f'{sp}|{lg}|{int(sh)}': slug for (sp, lg, sh), slug in
            dive_registry.SLUG_EXCEPTIONS.items()}


def read_sources(names, directory=SCRIPTS_DIR):
    """[(file name, text)] for ``names`` in that order."""
    return [(n, (Path(directory) / n).read_text()) for n in names]


def _inline(sources, names, closer, what):
    """Join the files for one inline <script> / <style>: exactly ``names`` in
    that order; none may contain ``closer`` (it would end the element)."""
    if [n for n, _ in sources] != list(names):
        raise ValueError(f'{what} files must be {list(names)} in that order, got {[n for n, _ in sources]}')
    for n, text in sources:
        if re.search(closer, text, re.I):
            raise ValueError(f'{n} contains "{closer}"; it cannot be inlined')
        if what == 'script' and not text.rstrip().endswith(';'):
            # the files are concatenated: "})()" + "(function" would call the first
            raise ValueError(f'{n} must end with ";" to be concatenated safely')
    return '\n'.join(text for _, text in sources)


def render_page(metas, dives, scripts, styles, exceptions, moves=None, damage=None, sprites=None):
    """The page's HTML. ``scripts`` / ``styles``: [(file name, text)] of
    SCRIPT_FILES / CSS_FILES (read_sources), inlined in that fixed order (the
    styles after theme_css()); the config (named metas, the dive directories
    to link, the data path, move display names, the damage steps' static
    move / type data or null, the staged sprites {species: path}) is
    embedded as JSON. The page's regions are filled by meta_report_app.js."""
    js = _inline(scripts, SCRIPT_FILES, '</script', 'script')
    css = _inline(styles, CSS_FILES, '</style', 'style')
    cfg = {'dataPath': DATA_PATH, 'metas': metas, 'existingDives': dives,
           'slugExceptions': exceptions, 'moveNames': moves or {}, 'damageData': damage,
           'sprites': sprites or {}, 'cupNames': cup_names(metas)}
    cfg_json = json.dumps(cfg, sort_keys=True, ensure_ascii=True,
                          separators=(',', ':')).replace('<', '\\u003c')
    return f"""<!DOCTYPE html>
<html {data_theme_attr()}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{theme_head_script()}
<title>Meta Explorer - pogo-dives</title>
<style>{theme_css()}
{css}</style>
</head>
<body>
{theme_picker_html()}
<div id="meta-head"><p class="mh-crumb"><a href="../index.html">pogodives</a> / meta explorer</p></div>
<noscript><p class="err">This page needs JavaScript.</p></noscript>
<div id="meta-app" hidden></div>
<div id="meta-status" class="muted" role="status" aria-live="polite"></div>
<main id="meta-report"></main>
<div id="meta-pop" hidden></div>
<p class="about">Auto-generated from simulation data. {PVPOKE_ATTRIBUTION_HTML}</p>
{support_footer_html('../')}<script type="application/json" id="meta-config">{cfg_json}</script>
<script>
{js}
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


def check_export_version(data_dir):
    """The page's reader takes one pgdx version (meta_export.FORMAT_VERSION,
    pinned to meta_report_engine.js); an export of another version would
    give a page that refuses its own data. The manifest and every file it
    lists are checked (a manifest of the right version can list a file of
    another), before anything is written, so the earlier page and data stay
    as they were."""
    from meta_export import FORMAT_VERSION, unpack
    man_path = Path(data_dir) / 'manifest.json'
    man = json.loads(man_path.read_text())
    v = man.get('version')
    if v != FORMAT_VERSION:
        raise ValueError(f'{man_path}: pgdx v{v}, the page reads v{FORMAT_VERSION}; '
                         're-run scripts/meta_export.py --all first')
    other = []
    for f in man['files']:
        p = Path(data_dir) / f['file']
        if p.exists():                  # a missing file is stage_data's refusal
            fv = unpack(p.read_bytes())[0].get('version')
            if fv != FORMAT_VERSION:
                other.append(f"{f['file']} (v{fv})")
    if other:
        raise ValueError(f'{man_path}: {len(other)} listed file(s) not pgdx v{FORMAT_VERSION}: '
                         f'{", ".join(other)}; re-export or delete them, then re-run meta_export.write_manifest')


def build(out, data_dir=None, link=False, metas_dir=METAS_DIR, website_dir=WEBSITE_DIR,
          sprites=True, sprite_cache=SPRITE_CACHE, warn=None):
    if data_dir:
        check_export_version(data_dir)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    staged = (stage_sprites(out, sprite_species(data_dir), sprite_cache, warn)
              if data_dir and sprites else {})
    if not staged and (out / 'sprites').is_dir():          # none named in the config: none on disk
        shutil.rmtree(out / 'sprites')
    page = render_page(load_metas(metas_dir), existing_dives(website_dir),
                       read_sources(SCRIPT_FILES), read_sources(CSS_FILES), slug_exceptions(),
                       move_names(), damage_data(data_dir) if data_dir else None, staged)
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
    ap.add_argument('--no-sprites', action='store_true',
                    help='stage no sprites (every sprite shows its letters)')
    a = ap.parse_args(argv)
    if a.link and not a.data_dir:
        ap.error('--link needs --data-dir')
    page, n = build(a.out, a.data_dir, a.link, a.metas_dir, a.website_dir, sprites=not a.no_sprites,
                    warn=lambda m: print(f'warning: {m}', file=sys.stderr))
    print(f'wrote {page}' + ('' if n is None else
                             f"; data: {n} files {'linked' if a.link else 'copied'}"))
    return 0


if __name__ == '__main__':
    sys.exit(main())
