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
        })
    entries.sort(key=lambda d: d['title'].lower())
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


def _render_entry_list(entries: list[dict]) -> str:
    items = []
    for d in entries:
        items.append(
            '  <li class="dive">\n'
            f'    <a href="{html.escape(d["href"])}">'
            f'<b>{html.escape(d["title"])}</b></a>\n'
            f'    <p>{html.escape(d["description"])}</p>\n'
            '  </li>'
        )
    if not items:
        items.append(_empty_placeholder_card())
    return '\n'.join(items)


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


def _render_iv_guides(guides: list[dict]) -> str:
    """Compact chip grid for the ML IV guides. There are ~60 (one per top-60
    meta species), so a chip per species beats a wall of description cards; the
    shared methodology lives in the section intro, the per-guide description in
    each chip's hover title."""
    chips = []
    for g in sorted(guides, key=lambda d: d['title'].lower()):
        label = g['title'].replace(' Master League IV Guide', '').strip()
        chips.append(
            f'<a class="chip" href="{html.escape(g["href"])}" '
            f'title="{html.escape(g["description"][:160])}">'
            f'{html.escape(label)}</a>')
    return ' '.join(chips)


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
    dives_html = _render_dives_grouped(dives)
    articles_html = _render_entry_list(articles)
    comparisons_html = _render_entry_list(comparisons)
    matchup_web_html = _render_entry_list(matchup_web or [])

    # Dedicated "Matchup Web" section. The Great League matchup web is an
    # interactive opponent-vs-opponent grid, not a per-species deep dive, so it
    # gets its own labeled section rather than being buried among the dives.
    matchup_web_section = (
        '\n<h2>Matchup Web</h2>\n'
        '<p class="section-intro">An interactive grid of how the meta picks '
        'fare against each other - pick a row and column to read the '
        'head-to-head.</p>\n'
        '<ul>\n'
        f'{matchup_web_html}\n'
        '</ul>\n'
    )

    # Meta Explorer (scripts/build_meta_report_page.py -> meta/): one
    # interactive page, listed right under the matchup web. Absent until built.
    meta_explorer_section = ''
    if meta_explorer:
        meta_explorer_section = (
            '\n<h2>Meta Explorer</h2>\n'
            '<p class="section-intro">Pick a meta (a league and a list of '
            'Pokemon) and see which IVs matter inside it: who wins CAP, the '
            'damage breakpoints and bulkpoints, and the shield scenarios one '
            'stat decides, for every pairing.</p>\n'
            f'<ul>\n{_render_entry_list([meta_explorer])}\n</ul>\n'
        )

    # The ML IV guides are their own section, above the articles (they live
    # at articles/<species>-ml-iv-guide; archived ones stay in the Articles
    # archive block below).
    iv_guides_section = ''
    if iv_guides:
        iv_guides_section = (
            '\n<h2>Master League IV Guides</h2>\n'
            '<p class="section-intro">XehrFelrose-style "what IVs do you '
            'actually need" guides for the Master League meta (PvPoke '
            'top-60): attack breakpoints, defense bulkpoints, CMP, and the '
            'exact matchups each IV gives up from 15 down to 12, across the '
            'full best-buddy grid. AI-drafted from this project\'s '
            'simulator, pending human review.</p>\n'
            f'<p>{_render_iv_guides(iv_guides)}</p>\n')

    parts = [
        '\n<h2>Articles</h2>\n',
        '<p class="section-intro">Editorial writeups: Community Day move '
        'analyses, form-change guides, and other one-off pieces. Each links '
        'to the relevant interactive dive(s) for the full per-IV '
        'detail.</p>\n',
    ]
    if articles:
        parts.append(f'<ul>\n{articles_html}\n</ul>\n')
    if not articles:
        parts.append(f'<ul>\n{articles_html}\n</ul>\n')
    # Superseded snapshots (scripts/archive_article.py) render last, inside a
    # collapsed <details>, so they stay reachable from nav without swamping
    # the live listing. See docs/article_archive_plan.md.
    parts.append(_render_archive_block(
        archived or [],
        live_slugs=frozenset(a['slug'] for a in articles)
        | frozenset(g['slug'] for g in (iv_guides or []))))
    articles_section = ''.join(parts)

    comparisons_section = (
        '\n<h2>Comparisons</h2>\n'
        '<p class="section-intro">Head-to-head pieces pitting two builds, '
        'forms, or movesets against each other across the meta.</p>\n'
        '<ul>\n'
        f'{comparisons_html}\n'
        '</ul>\n'
    )

    # "Limited Cups" card: a single link to the separate cup-index page. Kept
    # out of the evergreen "Dives" list so rotating cup content is easy to find
    # and easy to retire when a cup ends.
    # "Worlds 2026" card: one link to the season-scoped robustness hub
    # (docs/worlds_prep_plan.md product 1). Retire-able in one commit: drop
    # the card + worlds*.html and the section disappears.
    worlds_section = ''
    if worlds:
        worlds_section = (
            '\n<h2>Worlds 2026</h2>\n'
            '<p class="section-intro">IV-robustness analysis for the Worlds '
            '2026 open Great League meta (old battle system): who beats whom '
            'across the opponent\'s plausible IV spreads, per shield '
            'scenario.</p>\n'
            '<ul>\n'
            '  <li class="dive"><a href="worlds.html">'
            f'Worlds 2026 hub ({worlds["n_entries"]} meta entries, '
            'matrix + per-species cheat sheets)</a></li>\n'
            '</ul>\n')

    # "IV robustness" card: the Thievul CD one-off. The LICKILICKY page is
    # the card (that is what "Licki" means in the GL meta); the Lickitung
    # page is reachable from it rather than taking a second card, since it
    # is the secondary reading. Retire-able in one commit: drop the card +
    # the two thievul-lick*.html files and the section disappears.
    iv_rob_section = ''
    if iv_robustness:
        iv_rob_section = (
            '\n<h2>IV robustness</h2>\n'
            '<p class="section-intro">Every IV spread of one Pokemon '
            'simulated against every IV spread of another, per shield '
            'scenario: how much the matchup actually turns on IVs.</p>\n'
            '<ul>\n'
            '  <li class="dive"><a href="'
            + iv_robustness['href'] + '">'
            + iv_robustness['title'] + '</a></li>\n'
            + ''.join('  <li class="dive"><a href="' + o['href'] + '">'
                      + o['title'] + '</a></li>\n'
                      for o in iv_robustness.get('others', []))
            + '</ul>\n')

    cups_section = ''
    if cups:
        n_cups = len({_parse_dive_slug(d['slug']).get('cup')
                      for d in cups
                      if _parse_dive_slug(d['slug'])})
        cups_section = (
            '\n<h2>Limited Cups</h2>\n'
            '<p class="section-intro">Deep dives for rotating limited cups '
            '(restricted-type formats) - scored against the cup meta on cup '
            'movesets. Dated archives kept when a cup ends.</p>\n'
            '<ul>\n'
            '  <li class="dive"><a href="cups.html">'
            f'Cup dives ({len(cups)} dive(s) across {n_cups} cup(s))</a></li>\n'
            '</ul>\n')

    guides_section = ''
    if guides_landing:
        title = html.escape(guides_landing.get('title') or "Reader's Guide")
        desc = html.escape(guides_landing.get('description') or '')
        href = html.escape(guides_landing.get('href') or 'guides/')
        desc_html = f'<p>{desc}</p>' if desc else ''
        guides_section = (
            '\n<h2>Reader\'s Guide</h2>\n'
            '<p class="section-intro">Background and how-to-read explainers for '
            'the dives and IV guides.</p>\n'
            '<ul>\n'
            f'<li class="dive"><a href="{href}">{title}</a>\n'
            f'{desc_html}\n'
            '</li>\n'
            '</ul>\n'
        )

    return _page_shell(
        title='Pokemon Go PvP Dives',
        heading='Pokemon Go PvP Dives',
        intro_html="""<p>Interactive IV / moveset dives generated from a homebrew battle
simulator that matches PvPoke's simulate-mode scores. Click a title to
open the dive. Each page is self-contained and runs in your browser.</p>""",
        body_html=f"""<h2>Dives</h2>
<p class="section-intro">Each dive simulates all 4,096 IVs against the meta
across all 9 shield scenarios, with per-opponent matchup data, IV-tier
recommendations, and an interactive stat-product scatter. Pick a variant to
open it.</p>
<p class="scroll-hint">Scroll within the box below for the full list of dives.</p>
<div class="dives-box">
<div class="dives-scroll">
<ul>
{dives_html}
</ul>
</div>
</div>
{matchup_web_section}{meta_explorer_section}{worlds_section}{iv_rob_section}{cups_section}{iv_guides_section}{articles_section}{comparisons_section}{guides_section}""",
        extra_about_html='<p class="about">If you find something broken or '
                         'surprising, reach out on Discord: '
                         '<a href="https://discord.com/users/460510521112920105">'
                         'TitanTrainers15</a>.</p>\n',
    )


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
            'description': 'Starts on the top 12 of day 2 of the 2027 Las '
                           'Vegas regional; any list of Pokemon with a dive '
                           'page works.'}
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
