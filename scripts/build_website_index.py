#!/usr/bin/env python3
"""Regenerate userdata/website/index.html from per-dive and article meta.toml files.

Scans userdata/website/*/meta.toml for deep dives and
userdata/website/articles/*/meta.toml for articles. Emits a single
landing page with separate sections for each content type.

Dive/article metadata schema (per subdir ``meta.toml``):

    title       = "Tinkaton - Great League IV Dive"
    description = "Free text, can be multi-line."
    landing     = "tinkaton_gl_toml.html"   # relative to the subdir

Deleting a subdir automatically removes its index entry next run. The
script is idempotent; re-running without adding anything writes the
same bytes.

Usage:
    python scripts/build_website_index.py
"""
from __future__ import annotations

import argparse
import html
import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
from gopvpsim.attribution import (  # noqa: E402
    PVPOKE_ATTRIBUTION_HTML,
    support_footer_html,
)
from gopvpsim.theme import (  # noqa: E402
    GRUVBOX_CREDIT_HTML,
    data_theme_attr,
    theme_css,
    theme_head_script,
    theme_picker_html,
)
from gopvpsim.data import (  # noqa: E402
    CUP_REGISTRY,
    cup_pretty_name,
    cup_slug_suffix,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
WEBSITE_DIR = REPO_ROOT / 'userdata' / 'website'
ARTICLES_DIR = WEBSITE_DIR / 'articles'
COMPARISONS_DIR = WEBSITE_DIR / 'comparisons'
GUIDES_DIR = WEBSITE_DIR / 'guides'
INDEX_PATH = WEBSITE_DIR / 'index.html'
SUPPORT_PATH = WEBSITE_DIR / 'support.html'


_LEAGUE_SUFFIXES = {
    'great-league': 'Great League',
    'ultra-league': 'Ultra League',
    'master-league': 'Master League',
}

# Slug tokens that classify as variant axes (not part of the base-species
# group key). Regional tags stay in the group key (a Galarian form is a
# different dex entry); shadow / gender / alternate-form tokens are
# variants of the same species and collapse under one group.
_REGIONAL = {'galarian', 'alolan', 'hisuian', 'paldean'}
_FORM_PAREN = {'blade', 'shield', 'busted', 'disguised',
               'super', 'large', 'small', 'average', 'hangry'}
_LEAGUE_ORDER = {'great': 0, 'ultra': 1, 'master': 2}

# Limited-cup slug suffixes, DERIVED from the one cup registry in
# gopvpsim.data (cup key, mechanical league, display name all live there).
# A cup slug is FLAT `<species>-<cup>-cup` (the cup implies league/CP).
# Value = (league_key, cup_key, cup_pretty). Cup dives are routed OUT of the
# evergreen league lists onto a separate cup-index page, so `league_key` here
# is only the mechanical league (for CP/opponent-IV parity); it never groups
# the dive into the main league lists. Only cups with dive plumbing (a
# registry `dive_league`) get a slug suffix.
_CUP_SUFFIXES = {
    cup_slug_suffix(key): (info.dive_league, key, cup_pretty_name(key))
    for key, info in CUP_REGISTRY.items() if info.dive_league
}

_KNOWN_SPECIES_SLUGS: set[str] | None = None


def _known_species_slugs() -> set[str]:
    """Gamemaster speciesNames as lowercase-underscore slugs, for
    longest-prefix species matching in dive slugs. Multi-word species
    (Mr. Mime, Tapu Fini, Porygon-Z) span several hyphen tokens; the
    old first-token-is-the-species rule split them into a bogus
    species + variant (2026-06-11 review, W8)."""
    global _KNOWN_SPECIES_SLUGS
    if _KNOWN_SPECIES_SLUGS is None:
        import re
        import sys as _sys
        _sys.path.insert(0, str(REPO_ROOT / 'src'))
        from gopvpsim.data import load_gamemaster
        _KNOWN_SPECIES_SLUGS = {
            re.sub(r'[^a-z0-9]+', '_', p['speciesName'].lower()).strip('_')
            for p in load_gamemaster()['pokemon']
        }
    return _KNOWN_SPECIES_SLUGS


def _slug_to_pretty_title(slug: str) -> str:
    """Convert a dive dir slug to a human-readable title.

    Pure FORMATTING of ``_parse_dive_slug``'s output -- there is one slug
    parser on this page, not two. (The retired second parser had its own
    copies of the league/cup suffix map and the regional/form token sets, it
    never got the longest-known-species-prefix fix, and its
    "always take the first token as the species" rule rendered
    ``shadow-sableye-great-league`` as "Shadow  Sableye" with a doubled space.)

    Example inputs -> outputs:
      ``oinkologne-great-league`` -> ``"Oinkologne (Male) (Great League)"``
      ``oinkologne-female-great-league`` -> ``"Oinkologne (Female) (Great League)"``
      ``forretress-shadow-bug-bite-great-league`` ->
          ``"Shadow Forretress Bug Bite (Great League)"``
      ``aegislash-blade-ultra-league`` -> ``"Aegislash (Blade) (Ultra League)"``
      ``corviknight-equinox-cup`` -> ``"Corviknight (Equinox Cup)"``

    Returns empty string when the slug doesn't parse (no league/cup suffix,
    or no species token) -- caller falls back to the HTML title.
    """
    p = _parse_dive_slug(slug)
    if p is None:
        return ''
    # Split the variant axes by how each RENDERS: shadow is a leading
    # prefix, form/gender tags are parentheticals, moveset descriptors
    # trail the name.
    form_parens: list[str] = []
    trailing: list[str] = []
    for t in p['variant_tokens']:
        low = t.lower()
        if low == 'shadow':
            continue
        elif low in _FORM_PAREN or low in ('male', 'female'):
            form_parens.append(t)
        else:
            trailing.append(t)
    # The group heading drops the gender parenthetical (the group spans both
    # genders); a title keeps it -- from the parsed gender when the slug names
    # one, else from the species name itself ("Oinkologne (Male)").
    name = p['species_display'] if p['gender'] else p['species_display_full']
    if p['shadow']:
        name = f'Shadow {name}'
    for fp in form_parens:
        name = f'{name} ({fp})'
    if trailing:
        name = ' '.join([name] + trailing)
    return f'{name} ({p["league_pretty"]})'


def _fallback_meta_from_html(sub: Path) -> dict | None:
    """Derive ({title, description, landing}) by scanning the dir's index.html.

    Called when ``meta.toml`` is absent — lets freshly-generated deep
    dives appear on the index without deep_dive.py needing to emit a
    separate meta.toml alongside the HTML. Title comes from the slug
    (parsed into species + form + variant + league) when the slug
    shape is recognisable; falls back to the HTML ``<title>`` tag
    otherwise. Slug-based titling disambiguates Forretress-style
    multi-variant dirs that all share the same HTML ``<title>``.

    Returns None when the dir has no index.html (nothing to surface).
    """
    index_path = sub / 'index.html'
    if not index_path.exists():
        return None
    title = _slug_to_pretty_title(sub.name)
    if not title:
        # Slug didn't match the expected pattern; try the HTML title.
        try:
            head = index_path.read_text(errors='replace')[:8192]
        except Exception:
            return None
        import re as _re
        m = _re.search(r'<title>\s*([^<]+?)\s*</title>', head,
                       _re.IGNORECASE)
        if not m:
            return None
        title = m.group(1).strip()
    # Default description for auto-discovered dives. Good enough for
    # the landing page; curate by authoring a real meta.toml when the
    # dive deserves a richer blurb.
    description = ('Interactive IV / moveset dive. '
                   'Per-opponent matchup data, IV-tier recommendations, '
                   'and a scatter plot of 4,096 IVs by stat product.')
    return {
        'title': title,
        'description': description,
        'landing': 'index.html',
        '_fallback': True,  # debug only; stripped before use
    }


def load_entries(base_dir: Path, *, href_prefix: str = '',
                 exclude: frozenset[str] = frozenset(),
                 dropped_pages: list | None = None) -> list[dict]:
    """Return one dict per valid subdir, sorted by title.

    Prefers ``meta.toml`` (authored schema) when present; falls back
    to deriving title + landing from the dir's ``index.html`` for
    dives that don't carry a meta.toml yet. Dirs with neither are
    skipped. ``exclude`` holds subdir basenames to skip wholesale
    (used to exclude the ``articles/`` / ``comparisons/`` / ``guides/``
    container subdirs when scanning the site root for dives).

    ``dropped_pages``: if provided, append ``"<base>/<sub>"`` for every
    dir that gets skipped DESPITE containing a rendered ``index.html`` --
    i.e. a real page made unreachable from the index nav (malformed/partial
    meta.toml, unparseable title). A dir with no ``index.html`` is not a
    page, so its skip is not recorded. main() uses this to hard-fail rather
    than silently ship an unreachable page (the F1 silent-incompleteness
    lens, baked into the producer).
    """
    def _note_dropped(sub: Path) -> None:
        if dropped_pages is not None and (sub / 'index.html').exists():
            dropped_pages.append(f'{base_dir.name}/{sub.name}')
    if not base_dir.exists():
        return []
    entries = []
    for sub in sorted(base_dir.iterdir()):
        if not sub.is_dir():
            continue
        if sub.name in exclude:
            continue
        meta_path = sub / 'meta.toml'
        meta: dict | None = None
        if meta_path.exists():
            with open(meta_path, 'rb') as f:
                meta = tomllib.load(f)
            missing = [k for k in ('title', 'description', 'landing')
                       if k not in meta]
            if missing:
                print(f"  skip {sub.name}/: meta.toml missing {missing}",
                      file=sys.stderr)
                _note_dropped(sub)
                continue
        else:
            meta = _fallback_meta_from_html(sub)
            if meta is None:
                print(f"  skip {sub.name}/: no meta.toml and no index.html "
                      f"title to fall back on", file=sys.stderr)
                _note_dropped(sub)
                continue
        landing_path = sub / meta['landing']
        if not landing_path.exists():
            # Fall back to index.html when the authored meta.toml points
            # at a stale filename (previous naming convention, renamed
            # after a re-dive, etc.). Keeps the curated title +
            # description while pointing at whatever landing the dive
            # currently emits.
            default_landing = sub / 'index.html'
            if default_landing.exists():
                print(f"  note {sub.name}/: meta.toml landing "
                      f"{meta['landing']!r} is stale, "
                      f"falling back to index.html",
                      file=sys.stderr)
                meta['landing'] = 'index.html'
                landing_path = default_landing
            else:
                print(f"  skip {sub.name}/: landing file "
                      f"{meta['landing']!r} does not exist",
                      file=sys.stderr)
                continue
        entries.append({
            'slug': sub.name,
            'title': meta['title'],
            'description': meta['description'].strip(),
            'landing': meta['landing'],
            'href': f"{href_prefix}{sub.name}/{meta['landing']}",
            # Curated = an authored meta.toml exists (vs HTML-derived
            # fallback). Drives whether the grouped dives list surfaces
            # the description as a hover tooltip.
            'curated': meta_path.exists(),
            # Frozen dated snapshot written by scripts/archive_article.py
            # ({of, vintage, stamp?}), or None for a live entry. See
            # docs/article_archive_plan.md.
            'archive': (meta.get('archive') or None) if meta else None,
            # Optional meta.toml ``order``: lower lists first; entries
            # without one keep the title order after those with one.
            'order': meta.get('order', 100) if meta else 100,
        })
    entries.sort(key=lambda d: (d['order'], d['title'].lower()))
    return entries


def _empty_placeholder_card() -> str:
    """A styled card (same rectangular ``li.dive`` look as real entries)
    shown when a section has no entries, so an empty section reads as a
    deliberate "nothing here yet" rather than a missing / blank block."""
    return ('  <li class="dive empty">'
            '<i>Nothing here yet.</i>'
            '</li>')


def split_articles(articles: list[dict]) -> tuple[list, list, list]:
    """Split loaded article entries into (archived, iv_guides, live).

    ORDER MATTERS and is the whole point of this function existing at
    module scope: the IV-guide split matches ``-ml-iv-guide`` as a
    SUBSTRING, so an archived guide ("florges-ml-iv-guide-2026-08-31")
    matches it too. Archived entries must come out FIRST or every
    snapshot floods the live chip row. Pinned by
    tests/test_article_archive.py.
    """
    archived = [a for a in articles if a.get('archive')]
    live = [a for a in articles if not a.get('archive')]
    iv_guides = [a for a in live if '-ml-iv-guide' in a['slug']]
    live = [a for a in live if '-ml-iv-guide' not in a['slug']]
    return archived, iv_guides, live


def _render_archive_block(entries: list[dict],
                          live_slugs: frozenset[str] = frozenset()) -> str:
    """Collapsed <details> listing of archived article snapshots.

    Archived entries stay REACHABLE from the index on purpose: a rendered
    page with an index.html that no nav links to trips load_entries'
    dropped_pages hard-fail. Collapsed, so N seasons of snapshots do not
    swamp the live listing.
    """
    if not entries:
        return ''
    # Newest vintage first, then title A-Z within a vintage. Sorting once
    # with reverse=True would reverse the TITLE too, and at a rebalance every
    # snapshot shares one vintage -- so the whole block would read Z-A.
    ordered = sorted(entries, key=lambda e: e['title'].lower())
    ordered.sort(key=lambda e: str(e['archive'].get('vintage', '')),
                 reverse=True)
    items = []
    for d in ordered:
        vintage = html.escape(str(d['archive'].get('vintage', 'undated')))
        stamp = d['archive'].get('stamp')
        stamp_html = (f' <span class="stamp">gamemaster '
                      f'{html.escape(str(stamp))}</span>') if stamp else ''
        # Deleting the bare slug is a supported outcome of the regen triage,
        # so "see the current version above" must not be asserted blindly --
        # that would be a known-wrong claim on a public page.
        supersede = ('Superseded - see the current version above.'
                     if d['archive'].get('of') in live_slugs
                     else 'Retired - no current version.')
        items.append(
            '  <li class="dive">\n'
            f'    <a href="{html.escape(d["href"])}">'
            f'<b>{html.escape(d["title"])}</b></a>\n'
            f'    <p>Snapshot of the {vintage} data.{stamp_html} '
            f'{supersede}</p>\n'
            '  </li>')
    return (
        '<details class="archive">\n'
        f'<summary>Archive ({len(entries)} superseded '
        f'{"snapshot" if len(entries) == 1 else "snapshots"})</summary>\n'
        '<p class="section-intro">Frozen copies kept for reference after a '
        'move rebalance or meta shift. Their numbers were correct for the '
        'data vintage named on each; the live article above supersedes '
        'them.</p>\n'
        f'<ul>\n{chr(10).join(items)}\n</ul>\n'
        '</details>\n')


def _parse_dive_slug(slug: str) -> dict | None:
    """Split a dive slug into base species (group key) + variant axes.

    Returns None when the slug has no recognised league suffix or no
    species token (caller falls back to rendering it ungrouped).

    Group key = bare species + regional tags (Galarian etc.) — same dex
    entry. Variant axes = shadow flag, gender, alternate form (Blade/
    Shield/...), moveset tokens, and league. Examples:

      forretress-shadow-bug-bite-great-league
        → species "Forretress", variant ["Shadow", "Bug", "Bite"], great
      tinkaton-ultra-league
        → species "Tinkaton", variant [], ultra
      galarian-corsola-great-league
        → species "Galarian Corsola", variant [], great
      oinkologne-female-great-league
        → species "Oinkologne", gender "female", great
    """
    import sys as _sys
    _sys.path.insert(0, str(REPO_ROOT / 'src'))
    from gopvpsim.display import pretty_species_from_slug  # type: ignore[import-not-found]

    core = league_key = league_pretty = None
    cup = cup_pretty = None
    # Cup suffixes first (a cup slug never matches a `-league` suffix). For a
    # cup dive `league_pretty` is the cup name, so any incidental league-style
    # rendering still reads as the cup, not a bare "Great League".
    for suffix, (lk, ck, cp) in _CUP_SUFFIXES.items():
        if slug.endswith('-' + suffix):
            core = slug[:-(len(suffix) + 1)]
            league_key = lk
            league_pretty = cp
            cup, cup_pretty = ck, cp
            break
    if core is None:
        for suffix, pretty in _LEAGUE_SUFFIXES.items():
            if slug.endswith('-' + suffix):
                core = slug[:-(len(suffix) + 1)]
                league_key = suffix.split('-')[0]
                league_pretty = pretty
                break
    if core is None:
        return None

    shadow = False
    gender = None
    regional: list[str] = []
    forms: list[str] = []
    name_tokens: list[str] = []
    for t in core.split('-'):
        if t == 'shadow':
            shadow = True
        elif t in _REGIONAL:
            regional.append(t)
        elif t in ('female', 'male'):
            gender = t
        elif t in _FORM_PAREN:
            forms.append(t)
        else:
            name_tokens.append(t)
    if not name_tokens:
        return None

    # Longest known-species prefix wins (mr-mime, tapu-fini, porygon-z
    # span multiple tokens); a single token needs no lookup — that's
    # the historical behavior and the fallback for unknown names.
    bare_k = 1
    if len(name_tokens) > 1:
        known = _known_species_slugs()
        for k in range(len(name_tokens), 1, -1):
            cand = '_'.join(name_tokens[:k])
            if cand in known or (regional
                                 and '_'.join(name_tokens[:k] + regional) in known):
                bare_k = k
                break
    bare = '_'.join(name_tokens[:bare_k])
    moveset_tokens = name_tokens[bare_k:]
    group_slug = '_'.join([bare] + regional)
    species_display_full = pretty_species_from_slug(group_slug)
    # Drop the gender parenthetical for the group heading — the group
    # spans both genders; the per-variant chip carries Male/Female.
    # `species_display_full` keeps it for callers that title a single dive
    # (_slug_to_pretty_title).
    species_display = species_display_full
    for g in (' (Male)', ' (Female)'):
        if species_display.endswith(g):
            species_display = species_display[: -len(g)]
            break

    variant_tokens: list[str] = []
    if shadow:
        variant_tokens.append('Shadow')
    variant_tokens += [f.capitalize() for f in forms]
    if gender:
        variant_tokens.append(gender.capitalize())
    variant_tokens += [t.capitalize() for t in moveset_tokens]

    return {
        'group_key': group_slug,
        'species_display': species_display,
        'species_display_full': species_display_full,  # gender parenthetical kept
        'shadow': shadow,
        'gender': gender,
        'variant_tokens': variant_tokens,
        'league_key': league_key,
        'league_pretty': league_pretty,
        'cup': cup,              # cup key (e.g. 'equinox') or None for a league dive
        'cup_pretty': cup_pretty,
    }


def _group_dives(dives: list[dict]) -> tuple[list[dict], list[dict]]:
    """Collapse per-variant dive entries under one base-species group.

    Returns (groups, leftovers). Each group is
    ``{'species': str, 'entries': [{'entry', 'label'}, ...]}`` sorted by
    species; leftovers are entries whose slug didn't parse (rendered
    ungrouped with their full title).
    """
    groups: dict[str, dict] = {}
    leftovers: list[dict] = []
    for d in dives:
        p = _parse_dive_slug(d['slug'])
        if p is None:
            leftovers.append(d)
            continue
        g = groups.setdefault(
            p['group_key'],
            {'species': p['species_display'], 'rows': []})
        g['rows'].append({'entry': d, 'parse': p})

    from gopvpsim.display import DIVE_CHIP_OVERRIDES
    result: list[dict] = []
    for g in groups.values():
        rows = g['rows']
        multi_league = len({r['parse']['league_key'] for r in rows}) > 1
        has_female = any(r['parse']['gender'] == 'female' for r in rows)
        for r in rows:
            p = r['parse']
            toks = list(p['variant_tokens'])
            # A genderless sibling in a group that also has a Female form
            # is the Male form (Oinkologne etc.).
            if has_female and p['gender'] is None and not toks:
                toks = ['Male']
            label = ' '.join(toks)
            if multi_league:
                label = (f'{label} ({p["league_pretty"]})'.strip()
                         if label else p['league_pretty'])
            r['label'] = label or 'Regular'
            # Dive-identity label override (Blade -> "Starts Blade"); keyed by
            # the dive's slug. See display.DIVE_CHIP_OVERRIDES.
            _slug = r['entry'].get('href', '').split('/')[0]
            r['label'] = DIVE_CHIP_OVERRIDES.get(_slug, r['label'])
        rows.sort(key=lambda r: (
            _LEAGUE_ORDER.get(r['parse']['league_key'], 9),
            r['parse']['shadow'],
            1 if r['parse']['gender'] == 'female' else 0,  # Male before Female
            r['label'].lower()))
        result.append({'species': g['species'], 'entries': rows})
    result.sort(key=lambda g: g['species'].lower())
    leftovers.sort(key=lambda d: d['title'].lower())
    return result, leftovers


def _render_dives_grouped(dives: list[dict]) -> str:
    if not dives:
        return _empty_placeholder_card()
    groups, leftovers = _group_dives(dives)
    items: list[str] = []
    for g in groups:
        species = html.escape(g['species'])
        rows = g['entries']
        if len(rows) == 1:
            r = rows[0]
            d = r['entry']
            p = r['parse']
            # Render like the multi-variant case for visual consistency: plain
            # species name followed by a link labelled by the variant (default
            # "Regular"), never the species name itself as the link. Matches the
            # Empoleon-style "name + Regular/Shadow links" rather than a bare
            # "Dewgong" link.
            suffix = ('' if p['league_key'] == 'great'
                      else f' ({html.escape(p["league_pretty"])})')
            title_attr = (f' title="{html.escape(d["description"])}"'
                          if d.get('curated') else '')
            items.append(
                '  <li class="dive">'
                f'<span class="species">{species}</span>'
                f'<span class="variants"><a class="chip" '
                f'href="{html.escape(d["href"])}"{title_attr}>'
                f'{html.escape(r["label"])}</a></span>{suffix}'
                '</li>')
        else:
            chips = []
            for r in rows:
                d = r['entry']
                title_attr = (f' title="{html.escape(d["description"])}"'
                              if d.get('curated') else '')
                chips.append(
                    f'<a class="chip" href="{html.escape(d["href"])}"'
                    f'{title_attr}>{html.escape(r["label"])}</a>')
            items.append(
                '  <li class="dive">'
                f'<span class="species">{species}</span>'
                f'<span class="variants">{"".join(chips)}</span>'
                '</li>')
    for d in leftovers:
        items.append(
            '  <li class="dive">'
            f'<b><a href="{html.escape(d["href"])}">'
            f'{html.escape(d["title"])}</a></b>'
            '</li>')
    return '\n'.join(items)


def _index_css() -> str:
    """Stylesheet for the landing pages (main index + cup index).

    ONE rule set, not two hand-kept copies: both pages render their dive
    listings through the same ``_render_dives_grouped`` output, so the cup
    index needs the same ``.dives-box`` / ``.dives-scroll`` / ``.scroll-hint``
    / ``li.dive.empty`` rules -- its copied-down stylesheet omitted them, so
    that markup would have rendered unstyled there.
    """
    return theme_css() + """
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
         sans-serif; max-width: 760px; margin: 40px auto; padding: 0 20px;
         background: var(--bg); color: var(--text); line-height: 1.5; }
  h1 { color: var(--title); }
  h2 { color: var(--heading); border-bottom: 1px solid var(--border);
        padding-bottom: 6px; font-size: 1.15em; font-weight: 700;
        letter-spacing: .02em; }
  details.archive { margin: 18px 0 6px; border-top: 1px solid var(--border);
        padding-top: 10px; }
  details.archive > summary { color: var(--heading); font-size: 1.08rem;
        font-weight: 600; cursor: pointer; padding: 4px 0; }
  details.archive > summary:hover { color: var(--title); }
  details.archive .stamp { font-family: ui-monospace, SFMono-Regular,
        Menlo, monospace; font-size: .85em; opacity: .75; }
  h3 { color: var(--heading); margin: 20px 0 6px; font-size: 1.08rem;
        font-weight: 700; }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }
  ul { list-style: none; padding: 0; }
  li.dive { background: var(--surface); padding: 14px 18px; border-radius: 2px;
             margin-bottom: 14px; }
  li.dive p { margin: 6px 0 0 0; color: var(--text-muted); font-size: 14px; }
  li.dive.empty { color: var(--text-muted); }
  .dives-box { position: relative; }
  .dives-scroll { max-height: 395px; overflow-y: auto; border: 1px solid var(--border);
                   border-radius: 4px; padding: 10px 14px 2px; background: var(--bg); }
  .dives-scroll ul { margin: 0; }
  .dives-scroll li.dive:last-child { margin-bottom: 12px; }
  .dives-box::after { content: ""; position: absolute; left: 1px; right: 1px; bottom: 1px;
                       height: 30px; pointer-events: none; border-radius: 0 0 4px 4px;
                       background: linear-gradient(transparent, var(--bg)); }
  .scroll-hint { color: var(--text-muted); font-size: 13px; margin: 4px 0 14px 0;
                  font-style: italic; }
  .section-intro { color: var(--text-muted); font-size: 14px; margin: 0 0 14px 0; }
  .species { font-weight: bold; color: var(--text); margin-right: 10px; }
  a.chip { display: inline-block; background: var(--surface-2); color: var(--accent);
            padding: 2px 10px; border-radius: 4px; margin: 3px 6px 3px 0;
            font-size: 13px; }
  a.chip:hover { background: var(--border-2); text-decoration: none; }
  .about { color: var(--text-muted); font-size: 13px; margin-top: 30px;
            border-top: 1px solid var(--border); padding-top: 12px; }
"""


def _page_shell(*, title: str, heading: str, intro_html: str, body_html: str,
                extra_about_html: str = '', extra_css: str = '') -> str:
    """Wrap a landing page's body in the shared document chrome.

    Theme head script + picker, the shared stylesheet, the PvPoke attribution
    footer and the support footer, in one place -- the main index and the cup
    index carried near-identical copies of all of it. ``extra_css`` appends
    page-specific rules AFTER the shared sheet (the Worlds pages' badge/matrix
    rules live with their renderer, not here).
    """
    return f"""<!DOCTYPE html>
<html {data_theme_attr()}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{theme_head_script()}
<title>{title}</title>
<style>{_index_css()}{extra_css}</style>
</head>
<body>
{theme_picker_html()}
<h1>{heading}</h1>
{intro_html}
{body_html}
<p class="about">{PVPOKE_ATTRIBUTION_HTML}</p>
{extra_about_html}{support_footer_html("")}</body>
</html>
"""


# Variant-token labels the slug parser cannot produce on its own.
_VARIANT_LABEL = {('minior_core', 'Only'): 'Core only'}

# The chip a limited-cup page gets on its species' row of the league board
# (the cup's display name when it has no short form here).
_CUP_CHIP = {'euic2027': 'EUIC'}


def _league_rows(dives: list[dict]) -> tuple[dict[str, list[dict]], list[dict]]:
    """The dive listing of the league board: ``({league_key: [row]}, leftovers)``.

    One row per species per league: ``{'name', 'pages': [(label, entry)]}``,
    the regular page first (label ``''``), then Shadow, then the other
    variants A-Z. A Mega dive is a "Mega" variant of its base species' row,
    not a species of its own. Leftovers are entries whose slug did not parse.
    """
    from gopvpsim.display import DIVE_CHIP_OVERRIDES
    rows: dict[tuple, dict] = {}
    leftovers: list[dict] = []
    for d in dives:
        p = _parse_dive_slug(d['slug'])
        if p is None:
            leftovers.append(d)
            continue
        key, name = p['group_key'], p['species_display']
        toks = [t for t in p['variant_tokens'] if t != 'Shadow']
        if key.endswith('_mega'):
            key, toks = key[:-len('_mega')], ['Mega'] + toks
            name = name[:-len(' Mega')] if name.endswith(' Mega') else name
        label = ' '.join(_VARIANT_LABEL.get((key, t), t) for t in toks)
        if p['shadow']:
            label = f'Shadow {label}'.strip()
        label = DIVE_CHIP_OVERRIDES.get(d['slug'], label)
        cup_chip = None
        if p['cup']:
            # A cup page is a chip on the species' row of the cup's league
            # ("Guzzlord  EUIC"), led by the cup: "EUIC", "EUIC Shadow".
            cup_chip = _CUP_CHIP.get(p['cup'], p['cup_pretty'])
            label = f'{cup_chip} {label}'.strip()
        r = rows.setdefault((p['league_key'], key),
                            {'name': name, 'pages': [], 'female': False})
        r['female'] = r['female'] or p['gender'] == 'female'
        r['pages'].append((label, d))
        if cup_chip:
            r.setdefault('cup_labels', set()).add(label)
    out: dict[str, list[dict]] = {}
    for (league, _key), r in rows.items():
        # A genderless sibling of a Female form is the Male form (Oinkologne).
        if r['female']:
            r['pages'] = [('Male' if lab == '' else lab, e) for lab, e in r['pages']]
        # regular page, then cup pages, then Shadow, then the rest A-Z
        cups = r.pop('cup_labels', set())
        r['pages'].sort(key=lambda le: (le[0] != '', le[0] not in cups,
                                        le[0] != 'Shadow', le[0].lower()))
        out.setdefault(league, []).append(r)
    for rs in out.values():
        rs.sort(key=lambda r: r['name'].lower())
    leftovers.sort(key=lambda d: d['title'].lower())
    return out, leftovers


def _guide_rows(guides: list[dict]) -> list[dict]:
    """Master League IV guides as board rows: regular and Shadow guides of
    one species share a row."""
    rows: dict[str, dict] = {}
    for g in guides:
        label = g['title'].replace(' Master League IV Guide', '').strip()
        shadow = label.endswith(' (Shadow)')
        base = label[:-len(' (Shadow)')] if shadow else label
        r = rows.setdefault(base, {'name': base, 'pages': []})
        r['pages'].append(('Shadow' if shadow else '', g))
    for r in rows.values():
        r['pages'].sort(key=lambda le: le[0] != '')
    return sorted(rows.values(), key=lambda r: r['name'].lower())


def _board_link(entry: dict, text: str, cls: str = '') -> str:
    tip = (f' title="{html.escape(entry["description"][:200])}"'
           if entry.get('description') and entry.get('curated', True) else '')
    c = f' class="{cls}"' if cls else ''
    return (f'<a{c} href="{html.escape(entry["href"])}"{tip}>'
            f'{html.escape(text)}</a>')


def _render_board_rows(rows: list[dict]) -> str:
    """One <li> per species: the name links the regular page (or, when there
    is none, the first page that exists, so no name is dead text); every
    non-regular page is a chip. ``data-q`` is what the Find box matches."""
    items = []
    for r in rows:
        pages = r['pages']
        name = _board_link(pages[0][1], r['name'], 'sp')
        chips = ''.join(
            _board_link(e, lab, 'chip sh' if lab == 'Shadow' else 'chip')
            for lab, e in pages if lab)
        q = ' '.join([r['name']] + [lab for lab, _ in pages if lab]).lower()
        items.append(f'<li data-q="{html.escape(q)}">{name}{chips}</li>')
    return '\n'.join(items)


def _tool_tile(href: str, title: str, sub: str, tip: str = '') -> str:
    t = f' title="{html.escape(tip)}"' if tip else ''
    return (f'<a class="tool" href="{html.escape(href)}"{t}>'
            f'<b>{html.escape(title)}</b><span>{html.escape(sub)}</span></a>')


def _matchup_web_league(entry: dict) -> str:
    """'matchups' is the Great League web; 'matchups-<league>' the others."""
    slug = entry['slug']
    return slug.split('-', 1)[1] if '-' in slug else 'great'


_BOARD_CSS = """
  * { box-sizing: border-box; }
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    margin: 0 auto; padding: 14px 24px 24px; max-width: 1920px;
    background: var(--bg); color: var(--text); line-height: 1.35; font-size: 14px; }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }
  a:focus-visible, input:focus-visible { outline: 2px solid var(--title); outline-offset: 1px; }
  ul { list-style: none; margin: 0; padding: 0; }
  .top { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 18px;
    padding-right: 150px; margin-bottom: 12px; }
  h1 { color: var(--title); font-size: 1.45rem; margin: 0; }
  .tag { margin: 0; color: var(--text-muted); font-size: 13px; flex: 1 1 380px; }
  .find { display: flex; align-items: center; gap: 8px; flex: 0 1 auto; }
  .find label { font-weight: 600; font-size: 13px; }
  .find input { font: inherit; width: 230px; padding: 4px 8px; color: var(--text);
    background: var(--surface-2); border: 1px solid var(--border-2); border-radius: 3px; }
  .jump { display: none; gap: 10px; font-size: 13px; }
  .board { display: grid; gap: 14px 18px; align-items: start;
    grid-template-columns: minmax(0, 1.35fr) minmax(0, 1.35fr) minmax(0, 1fr) 210px; }
  section.league, .side { background: var(--surface); border-radius: 3px; padding: 10px 12px 12px; }
  h2 { color: var(--heading); font-size: 1.05rem; margin: 0 0 8px;
    padding-bottom: 5px; border-bottom: 1px solid var(--border-2);
    display: flex; justify-content: space-between; align-items: baseline; }
  h2 .ct { font-size: 12px; font-weight: 400; color: var(--text-muted); }
  .tools { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
    gap: 8px; margin-bottom: 10px; }
  a.tool { display: block; background: var(--surface-2); border: 1px solid var(--border-2);
    border-left: 3px solid var(--title); border-radius: 3px; padding: 6px 9px; }
  a.tool b { display: block; font-size: 14px; }
  a.tool span { display: block; color: var(--text-muted); font-size: 12px; line-height: 1.3; }
  a.tool:hover { text-decoration: none; border-color: var(--accent); }
  .lede { margin: 0 0 10px; font-size: 12px; color: var(--text-muted); }
  ul.rows { columns: 205px; column-gap: 16px; }
  #master ul.rows { columns: 150px; }
  ul.rows li { break-inside: avoid; padding: 2px 0; display: flex; flex-wrap: wrap;
    align-items: baseline; gap: 2px 5px; border-bottom: 1px dotted var(--border-2); }
  .sp { font-weight: 600; margin-right: auto; }
  a.chip { font-size: 12px; padding: 0 6px; border-radius: 3px;
    background: var(--surface-2); line-height: 1.6; }
  a.chip.sh { color: var(--text); background: var(--border-2); }
  a.chip:hover { text-decoration: none; outline: 1px solid var(--accent); }
  li[hidden] { display: none !important; }
  .none { color: var(--text-muted); font-style: italic; margin: 6px 0 0; }
  .side h2 { font-size: .95rem; margin-top: 12px; }
  .side h2:first-child { margin-top: 0; }
  .side li { padding: 3px 0; font-size: 13px; }
  .side li p { margin: 2px 0 0; color: var(--text-muted); font-size: 12px; }
  details.archive > summary { cursor: pointer; color: var(--text-muted); font-size: 13px; }
  details.archive .section-intro { color: var(--text-muted); font-size: 12px; margin: 4px 0; }
  details.archive .stamp { font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: .85em; opacity: .75; }
  .foot { margin-top: 18px; font-size: 12px; color: var(--text-muted); }
  .about { margin: 4px 0; }
  @media (max-width: 1279px) {
    .board { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  }
  @media (max-width: 760px) {
    body { padding: 10px 12px 20px; }
    .top { padding-right: 0; padding-top: 26px; }
    .board { grid-template-columns: minmax(0, 1fr); }
    .find { flex: 1 1 100%; flex-wrap: wrap; }
    .find input { flex: 1 1 160px; width: auto; }
    .jump { display: flex; }
    ul.rows li { padding: 4px 0; }
    a.chip { line-height: 1.9; }
  }
"""

# Find box: filters the rows of every league at once. Focused on load where
# there is a real pointer (on a phone that would pop the keyboard); Enter
# moves to the first match, Esc clears, "/" returns to the box.
_BOARD_JS = r"""
(function () {
  var q = document.getElementById('q');
  var secs = document.querySelectorAll('section.league');
  function apply() {
    var t = q.value.trim().toLowerCase();
    secs.forEach(function (s) {
      var shown = 0;
      s.querySelectorAll('ul.rows li').forEach(function (li) {
        var hit = !t || li.getAttribute('data-q').indexOf(t) >= 0;
        li.hidden = !hit; if (hit) shown++;
      });
      s.querySelector('.none').hidden = shown > 0;
    });
  }
  q.addEventListener('input', apply);
  q.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { q.value = ''; apply(); }
    if (e.key === 'Enter') {
      var first = document.querySelector('ul.rows li:not([hidden]) a');
      if (first) { e.preventDefault(); first.focus(); }
    }
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === '/' && document.activeElement !== q
        && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) {
      e.preventDefault(); q.focus();
    }
  });
  if (window.matchMedia && window.matchMedia('(pointer: fine)').matches) q.focus();
})();
"""

_LEAGUE_TITLES = (('great', 'Great League'), ('ultra', 'Ultra League'),
                  ('master', 'Master League'))


def render_index(dives: list[dict],
                 articles: list[dict],
                 comparisons: list[dict],
                 *,
                 matchup_web: list[dict] | None = None,
                 meta_explorer: dict | None = None,
                 iv_guides: list[dict] | None = None,
                 guides_landing: dict | None = None,
                 cups: list[dict] | None = None,
                 worlds: dict | None = None,
                 archived: list[dict] | None = None,
                 iv_robustness: dict | None = None) -> str:
    """The landing page: a league board (Great | Ultra | Master | reading).

    Each league column leads with its interactive tools (that league's
    matchup web; the Meta Explorer sits in the league of its first named
    meta, Great), then one row per species: the name opens the regular page,
    chips open the Shadow / form variants. The Master column lists the IV
    guides the same way. Articles, comparisons, the archive, the one-off
    cards (Worlds, IV robustness, cups) and the Reader's Guide share the
    narrow last column. Nothing is hidden in a scroll box; descriptions are
    hover titles.
    """
    # Cup pages sit on their species' league row as chips, and are also
    # listed per cup on cups.html.
    by_league, leftovers = _league_rows(list(dives) + list(cups or []))
    webs = {_matchup_web_league(w): w for w in (matchup_web or [])}

    def n_pages(rows):
        return sum(len(r['pages']) for r in rows)

    sections = []
    for league, title in _LEAGUE_TITLES:
        rows = by_league.get(league, [])
        guide_rows = _guide_rows(iv_guides or []) if league == 'master' else []
        tools = ''
        if league in webs:
            w = webs[league]
            m = re.search(r'(\d+) species', w.get('description', ''))
            sub = (f'{m.group(1)} meta picks head to head, 9 shield scenarios'
                   if m else 'Meta picks head to head, 9 shield scenarios')
            tools += _tool_tile(w['href'], 'Matchup web', sub,
                                w.get('description', ''))
        if league == 'great' and meta_explorer:
            tools += _tool_tile(meta_explorer['href'], meta_explorer['title'],
                                meta_explorer['description'])
        if not (rows or guide_rows or tools):
            continue
        counts = []
        if rows:
            counts.append(f'{n_pages(rows)} dives')
        if guide_rows:
            counts.append(f'{n_pages(guide_rows)} IV guides')
        lede = ''
        if guide_rows:
            lede = ('<p class="lede">XehrFelrose-style IV guides for the '
                    'PvPoke top-60: attack breakpoints, defense bulkpoints, '
                    'CMP and the matchups each IV gives up from 15 down to '
                    '12, across the best-buddy grid. AI-drafted, pending '
                    'human review.</p>\n')
        body = _render_board_rows(rows + guide_rows)
        sections.append(
            f'<section class="league" id="{league}" aria-labelledby="h-{league}">\n'
            f'<h2 id="h-{league}">{title}'
            f'<span class="ct">{", ".join(counts)}</span></h2>\n'
            + (f'<div class="tools">{tools}</div>\n' if tools else '')
            + lede
            + f'<ul class="rows">\n{body}\n</ul>\n'
            f'<p class="none" hidden>No match in {title}.</p>\n'
            '</section>')

    def ent_list(entries):
        return ''.join(f'<li>{_board_link(e, e["title"])}</li>' for e in entries)

    side = []
    if articles:
        side.append(f'<h2>Articles</h2>\n<ul>{ent_list(articles)}</ul>\n')
    # Superseded snapshots (scripts/archive_article.py) stay reachable from
    # nav, collapsed. See docs/article_archive_plan.md.
    side.append(_render_archive_block(
        archived or [],
        live_slugs=frozenset(a['slug'] for a in articles)
        | frozenset(g['slug'] for g in (iv_guides or []))))
    if comparisons:
        side.append(f'<h2>Comparisons</h2>\n<ul>{ent_list(comparisons)}</ul>\n')
    # One-off cards, each retire-able in one commit (drop the page and the
    # card disappears): the Worlds 2026 hub, the joint-IV robustness pages,
    # the limited-cup index.
    more = []
    if worlds:
        more.append('<li><a href="worlds.html">Worlds 2026 hub '
                    f'({worlds["n_entries"]} meta entries)</a></li>')
    if iv_robustness:
        for o in [iv_robustness] + list(iv_robustness.get('others', [])):
            more.append(f'<li><a href="{o["href"]}">{o["title"]}</a></li>')
    if cups:
        n_cups = len({_parse_dive_slug(d['slug']).get('cup')
                      for d in cups if _parse_dive_slug(d['slug'])})
        more.append('<li><a href="cups.html">Limited cups '
                    f'({len(cups)} dive(s) across {n_cups} cup(s))</a></li>')
    if leftovers:
        more += [f'<li>{_board_link(d, d["title"])}</li>' for d in leftovers]
    if more:
        side.append(f'<h2>More</h2>\n<ul>{"".join(more)}</ul>\n')
    if guides_landing:
        g_title = html.escape(guides_landing.get('title') or "Reader's Guide")
        g_href = html.escape(guides_landing.get('href') or 'guides/')
        g_tip = html.escape(guides_landing.get('description') or '')
        subs = ''.join(
            f'<li><a href="{html.escape(h)}">{html.escape(t)}</a></li>'
            for h, t in guides_landing.get('subpages', []))
        side.append(f'<h2><a href="{g_href}" title="{g_tip}">{g_title}</a></h2>\n'
                    f'<ul>{subs}</ul>\n')
    side_html = ''.join(x for x in side if x)
    if side_html:
        sections.append('<aside class="side" id="read" '
                        f'aria-label="Articles and guides">\n{side_html}</aside>')

    jump = ''.join(f'<a href="#{lg}">{t.split()[0]}</a>'
                   for lg, t in _LEAGUE_TITLES if f'id="{lg}"' in ''.join(sections))
    if side_html:
        jump += '<a href="#read">Read</a>'
    board = '\n'.join(sections)
    return f"""<!DOCTYPE html>
<html {data_theme_attr()}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{theme_head_script()}
<title>Pokemon Go PvP Dives</title>
<style>{theme_css()}{_BOARD_CSS}</style>
</head>
<body>
{theme_picker_html()}
<header class="top">
<h1>Pokemon Go PvP Dives</h1>
<p class="tag">Every IV against the meta, all 9 shield scenarios, from a
homebrew battle simulator that matches PvPoke's simulate-mode scores. A name
opens that Pokemon's page; chips open its other variants.</p>
<div class="find">
<label for="q">Find</label>
<input id="q" type="search" placeholder="Species, e.g. lapras" autocomplete="off">
<nav class="jump" aria-label="Jump to">{jump}</nav>
</div>
</header>
<main class="board">
{board}
</main>
<div class="foot">
<p class="about">{PVPOKE_ATTRIBUTION_HTML}</p>
<p class="about">If you find something broken or surprising, reach out on Discord: <a href="https://discord.com/users/460510521112920105">TitanTrainers15</a>.</p>
{support_footer_html("")}</div>
<script>{_BOARD_JS}</script>
</body>
</html>
"""


def _cup_active_formats() -> dict:
    """Cups PvPoke currently DISPLAYS, from the gamemaster `formats` array.

    Returns {cup_key: title} for every format whose `showFormat` is truthy on
    the current gamemaster pull -- i.e. exactly the cups in PvPoke's live
    Rankings dropdown. This is the auto-derived, zero-maintenance signal for
    "is this cup live right now": when a cup rotates out PvPoke clears
    showFormat (or drops the entry), so the next index build flips it to
    archived with no hand-edited rotation list. Returns {} if the gamemaster
    can't be loaded (offline, no cache) so the index still builds -- callers
    then fall back to a neutral archive label.
    """
    import sys as _sys
    _sys.path.insert(0, str(REPO_ROOT / 'src'))
    try:
        from gopvpsim.data import load_gamemaster
    except Exception:
        return {}
    try:
        out = {}
        for f in load_gamemaster().get('formats', []):
            cup = f.get('cup')
            if cup and f.get('showFormat'):
                # Keyed by (cup, cp), NOT cup alone: PvPoke's cup <-> format
                # cardinality is not 1:1. The "mega" cup carries THREE live
                # formats (Mega Great/Ultra/Master League at 1500/2500/10000);
                # keying by cup alone kept only the last and made the other two
                # look archived.
                out[(cup, f.get('cp'))] = f.get('title') or cup
        return out
    except Exception:
        return {}


def _format_key(cup_key: str):
    """Our registry key -> the (cup, cp) pair PvPoke's formats array uses.

    Two indirections at once: our key may differ from PvPoke's rankings cup
    (the three mega editions all map to "mega"), and the CP cap comes from the
    cup's registered dive_league. Returns (cup_key, None) when the cup has no
    registered league, which matches nothing -- the correct answer for a cup
    we do not dive.
    """
    import sys as _sys
    _sys.path.insert(0, str(REPO_ROOT / 'src'))
    from gopvpsim.data import cup_rankings_key, cup_dive_league
    from gopvpsim.pokemon import LEAGUE_CP
    league = cup_dive_league(cup_key)
    return (cup_rankings_key(cup_key),
            LEAGUE_CP[league] if league else None)


def _cup_status_line(cup_key: str, active_formats: dict) -> str:
    """Archive-status line for a cup on the cup-index page.

    'Currently live' vs 'archived' is DERIVED from PvPoke's active formats
    (``_cup_active_formats``) -- not a hand-maintained rotation list. When the
    gamemaster is unavailable, ``active_formats`` is empty and we fall back to a
    neutral, non-overclaiming archive label rather than asserting "past".
    """
    if not active_formats:
        avail = ('Availability tracks PvPoke\'s active formats (could not be '
                 'checked at build time).')
    elif _format_key(cup_key) in active_formats:
        avail = ("Currently active in PvPoke's Rankings (as of this build's "
                 "gamemaster pull).")
    else:
        avail = "Not in PvPoke's current active formats - archived snapshot."
    # NB: no retention promise here. We do NOT keep multiple dated snapshots
    # of a cup -- a recurring cup's dive is regenerated in place, overwriting
    # the previous one. The claim that we did was removed 2026-08-31; the
    # per-dive snapshot DATE below is real and rendered by deep_dive.py.
    return (f'{avail} Open a dive for its exact rankings snapshot date and '
            f'cup movesets.')


def render_cup_index(cup_dives: list[dict]) -> str:
    """Standalone cup-index page, published at the site ROOT as cups.html.

    Grouped by cup, archive-friendly (each cup carries a live/archived status
    line). Kept separate from the main index so rotating cup content stays out
    of the evergreen league lists. Published as a root-level FILE (not a
    cups/ subdir) so every dive link is a same-directory `<slug>/index.html`
    path -- the exact navigation the main index uses. A cups/ subdirectory
    forced cross-directory `../` links, which browsers block for
    file:// navigation (the local-review path), so those links dead-ended.
    """
    by_cup: dict[str, list[dict]] = {}
    for d in cup_dives:
        p = _parse_dive_slug(d['slug'])
        if p and p.get('cup'):
            by_cup.setdefault(p['cup'], []).append(d)

    # PvPoke's live "which formats are displayed" set, derived once per build.
    active_formats = _cup_active_formats()

    sections: list[str] = []
    for cup_key in sorted(by_cup):
        # Stable heading name (matches the cup name baked into the dive pages);
        # the LIVE/archived status below is what's auto-derived from PvPoke.
        pretty = html.escape(cup_pretty_name(cup_key))
        # Same-directory hrefs (`<slug>/index.html`), as load_entries produced
        # them for a root page -- no cross-directory `../` (see docstring).
        listing = _render_dives_grouped(by_cup[cup_key])
        sections.append(
            f'\n<h2>{pretty}</h2>\n'
            f'<p class="section-intro">{_cup_status_line(cup_key, active_formats)}</p>\n'
            f'<ul>\n{listing}\n</ul>\n')
    body = ''.join(sections) or (
        '<p class="section-intro">No cup dives are currently published.</p>')

    return _page_shell(
        title='Limited Cup Dives',
        heading='Limited Cup Dives',
        intro_html="""<p>Deep dives for rotating limited cups (restricted-type formats). A cup dive
is mechanically its base league but scored against the cup meta, with each
opponent on its cup moveset. <a href="index.html">Back to all dives</a>.</p>""",
        body_html=body,
    )


# Static support / credits page, published at the website root as
# support.html. Attribution lives here now (the sitewide footer on every dive,
# the index, articles, and ML guides links here). userdata/website/ is
# gitignored, so this script owns the canonical source: re-running the index
# build re-emits it. ASCII only (no em-dashes) so it renders cleanly as UI
# text. Keep the credits block current when a new data/concept source is added.
SUPPORT_PAGE_HTML = """<!DOCTYPE html>
<html lang="en" data-theme="gruvbox-light">
<head>
<meta charset="utf-8">
<!--THEME_HEAD-->
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Support pogo-dives</title>
<style><!--THEME_CSS-->
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         max-width: 760px; margin: 40px auto; padding: 0 20px;
         background: var(--bg); color: var(--text); line-height: 1.6; }
  h1 { color: var(--title); }
  h2 { color: var(--heading); border-bottom: 1px solid var(--border); padding-bottom: 6px;
       margin-top: 36px; font-size: 1.15em; font-weight: 700; letter-spacing: .02em; }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }
  p { margin: 16px 0; }
  .btn { display: inline-block; background: var(--title); color: var(--on-title);
         font-size: 1.05em; font-weight: bold; padding: 12px 28px;
         border-radius: 2px; text-decoration: none; margin: 8px 0; }
  .btn:hover { filter: brightness(1.1); text-decoration: none; }
  .credits { color: var(--text-muted); font-size: 14px; line-height: 1.7; }
  .credits a { color: var(--accent); }
  .disclaimer { color: var(--text-muted); font-size: 13px; margin-top: 30px;
                border-top: 1px solid var(--border); padding-top: 12px; }
</style>
</head>
<body>
<!--THEME_PICKER-->
<h1>Support pogo-dives</h1>

<p>
  pogo-dives is free because the Pokemon GO PvP community runs on shared work.
  These deep dives stand on PvPoke's open-source battle engine and on the IV
  research that so many people give away. If they have helped you build a
  better team, a small tip is always appreciated.
</p>

<a href="https://venmo.com/u/mglerner" class="btn">Tip via Venmo @mglerner</a>

<p>
  You can also support the project by sharing it with your PvP friends.
</p>

<h2>Contact</h2>
<p>
  Questions, bug reports, or feedback? The best way to reach me is on Discord:
  <a href="https://discord.com/users/460510521112920105">TitanTrainers15</a>.
</p>

<h2>Credits</h2>
<div class="credits">
<p>
  Game data, meta rankings, and the battle engine come from
  <a href="https://pvpoke.com">PvPoke</a> by EmpoleonDynamite, released under
  the MIT license. The simulator here is a Python port of PvPoke's open-source
  battle logic and would not exist without it.
</p>
<p>
  IV research and methodology draw on the work of
  <a href="https://www.youtube.com/@SwagTips">Ryan Swag</a>, JRE47,
  DragapultSim, and HomeSliceHenry.
</p>
<p>
  The efficient-IV concept (no other spread beats a given IV on attack,
  defense, and HP at once) is from
  <a href="https://www.reddit.com/user/orgodemir">u/orgodemir</a>
  (<a href="https://www.reddit.com/r/TheSilphArena/comments/yxzg7f/">original
  post</a>).
</p>
<p>
  The IV spectrum graph is inspired by
  <a href="https://www.reddit.com/user/poops_all_berries">u/poops_all_berries</a>'s
  r/TheSilphArena
  <a href="https://www.reddit.com/r/TheSilphArena/comments/z11xr0/theorycrafting_iv_spectrum_graphs/">IV
  Spectrum Graphs</a> post.
</p>
<p>
  pogo-dives has a sibling app,
  <a href="https://mglerner.com/gobattlekit/">GoBattleKit</a>, a Pokemon GO
  PvP companion for iOS.
</p>
<p><!--GRUVBOX_CREDIT--></p>
</div>

<p class="disclaimer">
  pogo-dives is an unofficial fan project. It is not affiliated with Niantic,
  Nintendo, The Pokemon Company, Game Freak, PvPoke, or PokeGenie.
</p>
</body>
</html>
"""


def _guide_subpages() -> list[tuple[str, str]]:
    """(href, title) of each Reader's Guide page, in the order the guides
    landing page lists them; only pages that exist on disk."""
    landing = GUIDES_DIR / 'index.html'
    if not landing.is_file():
        return []
    out = []
    for sub, title in re.findall(r'<a href="([a-z0-9-]+)/">([^<]+)</a>',
                                 landing.read_text()):
        if (GUIDES_DIR / sub / 'index.html').is_file():
            out.append((f'guides/{sub}/index.html', html.unescape(title).strip()))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Rebuild the top-level website index.')
    parser.add_argument('--allow-skipped', action='store_true',
                        help='build the index even if a rendered page dir '
                             '(has index.html) is dropped for a malformed/'
                             'missing meta.toml (default: hard-fail so a '
                             'partial render cannot silently ship a page '
                             'that is unreachable from the index nav)')
    args = parser.parse_args()

    if not WEBSITE_DIR.exists():
        print(f"error: {WEBSITE_DIR} does not exist", file=sys.stderr)
        return 1
    dropped_pages: list = []
    dives = load_entries(
        WEBSITE_DIR,
        exclude=frozenset({'articles', 'comparisons', 'guides', 'cups', 'meta'}),
        dropped_pages=dropped_pages,
    )
    # The matchup web lives at the site root (userdata/website/matchups/) with
    # no meta.toml, so load_entries() picks it up as a "dive". It is not a
    # per-species dive, so split it out by slug into its own section.
    # Prefix match, not equality: there is one matchup web PER LEAGUE as of
    # 2026-09-10 ('matchups' = Great, 'matchups-ultra' = Ultra). An exact
    # 'matchups' test would let the UL page fall through and render as if it
    # were a per-species dive.
    _is_mw = lambda d: d['slug'] == 'matchups' or d['slug'].startswith('matchups-')
    matchup_web = [d for d in dives if _is_mw(d)]
    dives = [d for d in dives if not _is_mw(d)]
    # Limited-cup dives (`<species>-<cup>-cup`) route onto a SEPARATE cup-index
    # page, not the evergreen league lists. Split them out by slug so they
    # neither pollute the main "Dives" list nor silently fall through as
    # ungrouped leftovers.
    def _dive_cup(slug):
        p = _parse_dive_slug(slug)
        return p.get('cup') if p else None
    cup_dives = [d for d in dives if _dive_cup(d['slug'])]
    dives = [d for d in dives if not _dive_cup(d['slug'])]
    articles = load_entries(ARTICLES_DIR, href_prefix='articles/',
                            dropped_pages=dropped_pages)
    # Archived snapshots, ML IV guides, and editorial articles. The split
    # ORDER is load-bearing and lives in split_articles() so a test can pin
    # it -- see that docstring.
    archived, iv_guides, articles = split_articles(articles)
    comparisons = load_entries(COMPARISONS_DIR, href_prefix='comparisons/',
                               dropped_pages=dropped_pages)

    # Completeness guard (F1, 2026-06-27): a rendered page (dir with an
    # index.html) that gets dropped from the index is unreachable from site
    # nav but still on disk -- the same WARN-not-FAIL silent-incompleteness
    # shape as build_matchup_web / the ML tail. Hard-fail rather than ship a
    # partial index at exit 0; --allow-skipped overrides.
    if dropped_pages and not args.allow_skipped:
        print(f"[FAIL] index: {len(dropped_pages)} rendered page(s) dropped "
              f"(unreachable from nav): {', '.join(sorted(dropped_pages))}. "
              f"Fix the meta.toml/render or pass --allow-skipped.",
              file=sys.stderr)
        return 1

    # Guides landing-page entry. build_guides.py writes
    # guides/meta.toml with {title, description, landing}; surface a
    # single "Reader's Guide" link on the top-level index when present.
    guides_landing: dict | None = None
    guides_meta = GUIDES_DIR / 'meta.toml'
    if guides_meta.is_file():
        try:
            with open(guides_meta, 'rb') as f:
                meta = tomllib.load(f)
            guides_landing = {
                'title': meta.get('title') or "Reader's Guide",
                'description': meta.get('description') or '',
                'href': 'guides/' + (meta.get('landing') or 'index.html'),
                'subpages': _guide_subpages(),
            }
        except tomllib.TOMLDecodeError:
            guides_landing = None

    # Worlds 2026 card: shown iff the hub page exists (built separately by
    # scripts/build_worlds_pages.py, which publish_website.sh runs BEFORE
    # this script). Entry count read from the meta of record.
    worlds_info = None
    if (WEBSITE_DIR / 'worlds.html').exists():
        worlds_meta_path = REPO_ROOT / 'worlds' / 'meta.toml'
        with open(worlds_meta_path, 'rb') as f:
            worlds_info = {
                'n_entries': len(tomllib.load(f)['entries']),
            }

    # IV-robustness card: shown iff the Lickilicky page is present.
    iv_rob = None
    _iv_rob_page = WEBSITE_DIR / 'thievul-lickilicky-robustness.html'
    if _iv_rob_page.exists():
        iv_rob = {
            'href': _iv_rob_page.name,
            'title': ('Thievul vs Lickilicky: how much do IVs matter? '
                      '(4096 x 4096 matchups, Community Day)'),
        }
        # Every OTHER published joint-IV page is listed too (the kit
        # generalized 2026-08-19); links only against files on disk.
        try:
            import sys as _sys
            _sys.path.insert(0, str(REPO_ROOT / 'scripts'))
            from build_worlds_pages import joint_iv_link_map
            _others = sorted(
                (slug, label)
                for slug, label in joint_iv_link_map(WEBSITE_DIR).values()
                if slug != _iv_rob_page.name)
            iv_rob['others'] = [
                {'href': s, 'title': f'{t}: the same full joint-IV '
                                     'treatment'} for s, t in _others]
        except Exception:
            iv_rob['others'] = []

    # Meta Explorer: a single built page at meta/index.html (not a dive).
    meta_explorer = None
    if (WEBSITE_DIR / 'meta' / 'index.html').exists():
        meta_explorer = {
            'href': 'meta/index.html', 'title': 'Meta Explorer',
            'description': 'Which IVs matter inside a meta. Starts on the '
                           '2027 Las Vegas regional, day 2 top 12.'}
    index_html = render_index(dives, articles, comparisons,
                              matchup_web=matchup_web,
                              meta_explorer=meta_explorer,
                              iv_guides=iv_guides,
                              guides_landing=guides_landing,
                              cups=cup_dives,
                              worlds=worlds_info,
                              archived=archived,
                              iv_robustness=iv_rob)
    INDEX_PATH.write_text(index_html)

    # Separate cup-index page (only when cup dives exist). Written as a
    # root-level FILE (cups.html), NOT a cups/ subdir, so its dive links are
    # same-directory `<slug>/index.html` paths (no cross-directory `../`,
    # which browsers block for file:// navigation). Linked from the "Limited
    # Cups" card. A stale cups/ subdir from an older build is removed so it
    # can't be mis-scanned as a dropped dive.
    stale_cups_dir = WEBSITE_DIR / 'cups'
    if stale_cups_dir.is_dir():
        import shutil
        shutil.rmtree(stale_cups_dir)
    cups_path = WEBSITE_DIR / 'cups.html'
    if cup_dives:
        cups_path.write_text(render_cup_index(cup_dives))
        print(f"Wrote {cups_path} ({len(cup_dives)} cup dive(s))")
        for d in cup_dives:
            print(f"  - [cup-dive] {d['title']} -> {d['href']}")
    elif cups_path.exists():
        # Every cup dive was retired. cups.html links its dives as
        # same-directory <slug>/index.html paths, so leaving the file behind
        # publishes a page of dead links -- rsync --delete mirrors the tree,
        # it does not know the file is orphaned. The index drops its "Limited
        # Cups" card in the same build (cups_section is '' when empty), so
        # nothing links here either. Remove it. (2026-08-31)
        cups_path.unlink()
        print(f"Removed {cups_path} (no cup dives remain)")
    # SUPPORT_PAGE_HTML is a plain (non-f) string with literal CSS braces,
    # so theme output is spliced in via inert HTML-comment sentinels rather
    # than f-string / .format() (which would require escaping every brace).
    support_html = (
        SUPPORT_PAGE_HTML
        .replace('data-theme="gruvbox-light"', data_theme_attr())
        .replace('<!--THEME_HEAD-->', theme_head_script())
        .replace('<!--THEME_CSS-->', theme_css())
        .replace('<!--THEME_PICKER-->', theme_picker_html())
        .replace('<!--GRUVBOX_CREDIT-->', GRUVBOX_CREDIT_HTML)
    )
    SUPPORT_PATH.write_text(support_html)
    print(f"Wrote {SUPPORT_PATH}")
    print(f"Wrote {INDEX_PATH} ({len(dives)} dive(s), "
          f"{len(articles)} article(s), {len(iv_guides)} IV guide(s), "
          f"{len(comparisons)} comparison(s))")
    for d in dives:
        print(f"  - [dive] {d['title']} -> {d['href']}")
    for m in matchup_web:
        print(f"  - [matchup-web] {m['title']} -> {m['href']}")
    for a in articles:
        print(f"  - [article] {a['title']} -> {a['href']}")
    for c in comparisons:
        print(f"  - [comparison] {c['title']} -> {c['href']}")
    if guides_landing:
        print(f"  - [guides] {guides_landing['title']} -> {guides_landing['href']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
