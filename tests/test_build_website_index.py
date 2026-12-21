"""Tests for ``scripts/build_website_index`` slug parsing + grouping.

The site-index card titles and the grouped Deep Dives section both
derive from dive directory slugs, so a regression in the slug rewrite
or the group-by-species collapse would break the public-facing landing
page silently. An HSH Discord member flagged the original "Forretress (Shadow)" →
"Shadow Forretress" rewrite (G4); ``_slug_to_pretty_title`` tests pin
that format. ``_parse_dive_slug`` / ``_group_dives`` tests pin the
group-by-species layout (one card per base species, variant chips).
"""
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / 'scripts'))

from build_website_index import (  # noqa: E402
    _slug_to_pretty_title,
    _parse_dive_slug,
    _group_dives,
    load_entries,
)


@pytest.mark.integration
@pytest.mark.parametrize("slug,expected", [
    # Plain species, no form / regional / shadow tags.
    ("tinkaton-great-league",            "Tinkaton (Great League)"),
    ("lapras-great-league",              "Lapras (Great League)"),

    # Regional / shadow: modifier hoists to a leading prefix per the
    # 2026-05-17 naming rewrite (an HSH Discord member G4).
    ("forretress-shadow-great-league",         "Shadow Forretress (Great League)"),
    ("corsola-galarian-great-league",          "Galarian Corsola (Great League)"),
    ("stunfisk-galarian-great-league",         "Galarian Stunfisk (Great League)"),
    ("ninetales-alolan-great-league",          "Alolan Ninetales (Great League)"),

    # Shadow + regional stacks: Shadow goes outermost.
    ("weezing-galarian-shadow-great-league",   "Shadow Galarian Weezing (Great League)"),

    # In-battle form changes keep their parenthetical (Shield/Blade/etc.
    # are sub-form tags, not regional flavors).
    ("aegislash-blade-great-league",     "Aegislash (Blade) (Great League)"),
    ("aegislash-shield-great-league",    "Aegislash (Shield) (Great League)"),

    # Gender disambiguation: Oinkologne has a Female sibling in the
    # gamemaster, so the bare slug gains "(Male)".
    ("oinkologne-great-league",          "Oinkologne (Male) (Great League)"),
    ("oinkologne-female-great-league",   "Oinkologne (Female) (Great League)"),

    # Compound slugs with moveset descriptors after the species.
    # The species portion goes through pretty_species_from_slug; the
    # remaining tokens are capitalized and appended verbatim.
    ("forretress-shadow-bug-bite-great-league",
        "Shadow Forretress Bug Bite (Great League)"),

    # Ultra and Master league suffixes.
    ("lapras-ultra-league",              "Lapras (Ultra League)"),
])
def test_slug_to_pretty_title(slug, expected):
    assert _slug_to_pretty_title(slug) == expected


def test_unrecognized_slug_returns_empty():
    """Slugs missing the trailing league suffix should return '' so the
    caller falls back to the HTML <title> tag."""
    assert _slug_to_pretty_title("forretress-shadow") == ''
    assert _slug_to_pretty_title("guides") == ''


# ---------------------------------------------------------------------------
# Grouped Deep Dives section (group-by-species with variant chips)
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.parametrize("slug,group_key,species,shadow,gender,variant,league", [
    # Moveset descriptor + infix shadow token.
    ("forretress-shadow-bug-bite-great-league",
     "forretress", "Forretress", True, None, ["Shadow", "Bug", "Bite"], "great"),
    ("forretress-bug-bite-great-league",
     "forretress", "Forretress", False, None, ["Bug", "Bite"], "great"),
    # Prefix shadow token (different slug order, same classification).
    ("shadow-jumpluff-great-league",
     "jumpluff", "Jumpluff", True, None, ["Shadow"], "great"),
    # Regional stays in the group key (different dex entry); prefix order.
    ("galarian-corsola-great-league",
     "corsola_galarian", "Galarian Corsola", False, None, [], "great"),
    # Gender is a variant axis; the group heading drops "(Male)/(Female)".
    ("oinkologne-female-great-league",
     "oinkologne", "Oinkologne", False, "female", ["Female"], "great"),
    ("oinkologne-great-league",
     "oinkologne", "Oinkologne", False, None, [], "great"),
    # Alternate form is a variant axis.
    ("aegislash-shield-great-league",
     "aegislash", "Aegislash", False, None, ["Shield"], "great"),
    # League is recorded for the multi-league chip decision.
    ("tinkaton-ultra-league",
     "tinkaton", "Tinkaton", False, None, [], "ultra"),
])
def test_parse_dive_slug(slug, group_key, species, shadow, gender, variant, league):
    p = _parse_dive_slug(slug)
    assert p is not None
    assert p['group_key'] == group_key
    assert p['species_display'] == species
    assert p['shadow'] == shadow
    assert p['gender'] == gender
    assert p['variant_tokens'] == variant
    assert p['league_key'] == league


def test_parse_dive_slug_unrecognized():
    assert _parse_dive_slug("forretress-shadow") is None  # no league suffix
    assert _parse_dive_slug("great-league") is None        # no species token


def _entry(slug):
    return {'slug': slug, 'title': slug, 'description': 'x', 'curated': False}


def _labels(groups, species):
    g = next(g for g in groups if g['species'] == species)
    return [r['label'] for r in g['entries']]


def test_group_dives_collapses_variants_and_orders_chips():
    dives = [_entry(s) for s in [
        "forretress-bug-bite-great-league",
        "forretress-volt-switch-great-league",
        "forretress-shadow-bug-bite-great-league",
        "forretress-shadow-volt-switch-great-league",
        "tinkaton-great-league",
        "tinkaton-ultra-league",
        "oinkologne-great-league",
        "oinkologne-female-great-league",
        "jumpluff-great-league",
        "shadow-jumpluff-great-league",
        "dewgong-great-league",
    ]]
    groups, leftovers = _group_dives(dives)
    assert leftovers == []
    species = [g['species'] for g in groups]
    # One group per base species, sorted alphabetically.
    assert species == ["Dewgong", "Forretress", "Jumpluff", "Oinkologne",
                       "Tinkaton"]
    # Non-shadow before shadow.
    assert _labels(groups, "Forretress") == [
        "Bug Bite", "Volt Switch", "Shadow Bug Bite", "Shadow Volt Switch"]
    # League becomes the chip label when a group spans leagues.
    assert _labels(groups, "Tinkaton") == ["Great League", "Ultra League"]
    # Genderless sibling of a Female form is labeled Male, and ordered first.
    assert _labels(groups, "Oinkologne") == ["Male", "Female"]
    # Bare form labeled "Regular" alongside its Shadow sibling.
    assert _labels(groups, "Jumpluff") == ["Regular", "Shadow"]
    # Single-variant species is its own one-entry group.
    assert _labels(groups, "Dewgong") == ["Regular"]


def test_group_dives_keeps_unparseable_as_leftovers():
    dives = [_entry("forretress-bug-bite-great-league"),
             {'slug': 'weird-no-league', 'title': 'Weird', 'description': 'x',
              'curated': False}]
    groups, leftovers = _group_dives(dives)
    assert [g['species'] for g in groups] == ["Forretress"]
    assert [d['title'] for d in leftovers] == ["Weird"]


# ---- load_entries() dropped-page completeness guard (F1, 2026-06-27) ----

def _make_page(base, name, *, index=True, meta=None):
    """Create base/name/ with an optional index.html and optional meta.toml."""
    d = base / name
    d.mkdir(parents=True)
    if index:
        (d / 'index.html').write_text('<html><title>T</title></html>')
    if meta is not None:
        d.joinpath('meta.toml').write_text(meta)
    return d


def test_load_entries_flags_dropped_rendered_page(tmp_path):
    # A dir with a rendered index.html but a meta.toml missing the required
    # 'title' key is a real page made unreachable -> must be recorded so the
    # builder can hard-fail instead of silently shipping it.
    _make_page(tmp_path, 'bad-great-league',
               meta='description = "d"\nlanding = "index.html"\n')
    dropped = []
    entries = load_entries(tmp_path, dropped_pages=dropped)
    assert entries == []
    assert dropped == ['{}/bad-great-league'.format(tmp_path.name)]


def test_load_entries_does_not_flag_non_page_dir(tmp_path):
    # A dir with NO index.html is not a rendered page; skipping it is correct
    # and must NOT be recorded as a dropped page (no false positive).
    _make_page(tmp_path, 'assets', index=False)
    dropped = []
    entries = load_entries(tmp_path, dropped_pages=dropped)
    assert entries == []
    assert dropped == []


def test_load_entries_valid_page_not_dropped(tmp_path):
    # A well-formed page is returned and never recorded as dropped.
    _make_page(tmp_path, 'good-great-league',
               meta='title = "Good"\ndescription = "d"\nlanding = "index.html"\n')
    dropped = []
    entries = load_entries(tmp_path, dropped_pages=dropped)
    assert [e['slug'] for e in entries] == ['good-great-league']
    assert dropped == []


def _board_fixture():
    import build_website_index as bwi

    def dive(slug):
        return {'slug': slug, 'href': f'{slug}/index.html', 'title': slug,
                'description': 'd', 'curated': True}
    dives = [dive(x) for x in (
        'florges-great-league', 'florges-ultra-league',
        'shadow-machamp-great-league',
        'aegislash-shield-great-league', 'aegislash-blade-great-league',
        'greninja-ultra-league', 'shadow-greninja-ultra-league',
        'greninja-mega-ultra-league')]
    webs = [{'slug': 'matchups', 'href': 'matchups/index.html', 'title': 'GL web',
             'description': 'x. 69 species, 42,228 simulations.'},
            {'slug': 'matchups-ultra', 'href': 'matchups-ultra/index.html',
             'title': 'UL web', 'description': 'x. 76 species.'}]
    art = [{'slug': 'a', 'href': 'articles/a/index.html', 'title': 'An article', 'description': 'd'}]
    comp = [{'slug': 'c', 'href': 'comparisons/c/index.html', 'title': 'A comparison', 'description': 'd'}]
    guides = [{'slug': f'{x}-ml-iv-guide', 'href': f'articles/{x}-ml-iv-guide/index.html',
               'title': f'{t} Master League IV Guide', 'description': 'd'}
              for x, t in (('florges', 'Florges'), ('dialga', 'Dialga'),
                           ('dialga-shadow', 'Dialga (Shadow)'),
                           ('mewtwo-shadow', 'Mewtwo (Shadow)'))]
    me = {'href': 'meta/index.html', 'title': 'Meta Explorer', 'description': 'd'}
    gl = {'title': "Reader's Guide", 'href': 'guides/index.html', 'description': 'd',
          'subpages': [('guides/how-this-works/index.html', 'How This Works')]}
    out = bwi.render_index(dives, art, comp, matchup_web=webs, meta_explorer=me,
                           iv_guides=guides, guides_landing=gl)
    return bwi, out, dives + webs + art + comp + guides + [me]


def _section(out, league):
    start = out.index(f'<section class="league" id="{league}"')
    return out[start:out.index('</section>', start)]


def test_league_board_links_every_page_and_orders_the_columns():
    """The index is a league board (owner request 2026-12-07; it was one
    760 px column with the dives in a five-row scroll box). Every page given
    to render_index is linked, the columns run Great, Ultra, Master, reading,
    and the sub-guides are one click away."""
    bwi, out, entries = _board_fixture()
    for e in entries:
        assert f'href="{e["href"]}"' in out, e['href']
    order = [out.index(x) for x in ('id="great"', 'id="ultra"', 'id="master"', 'id="read"')]
    assert order == sorted(order)
    assert 'dives-scroll' not in out
    assert 'href="guides/how-this-works/index.html"' in out
    assert 'AI-drafted, pending human review' in _section(out, 'master')


def test_league_board_rows_names_chips_megas_and_tools():
    bwi, out, _ = _board_fixture()
    great, ultra, master = (_section(out, x) for x in ('great', 'ultra', 'master'))
    # a species is listed once per league it has a page in
    assert 'href="florges-great-league/index.html"' in great
    assert 'href="florges-ultra-league/index.html"' in ultra
    # no dead names: a Shadow-only species' name links its Shadow page
    assert '<a class="sp" href="shadow-machamp-great-league/index.html"' in great
    assert '<a class="sp" href="articles/mewtwo-shadow-ml-iv-guide/index.html"' in master
    assert 'class="sp nolink"' not in out
    # the regular page is the name; Shadow and forms are chips on its row
    row = next(ln for ln in ultra.splitlines() if 'greninja' in ln)
    assert row.count('<li') == 1 and '>Mega</a>' in row and '>Shadow</a>' in row
    assert '<a class="sp" href="greninja-ultra-league/index.html"' in row
    assert 'Greninja Mega' not in out
    assert '>Starts Blade</a>' in great
    dialga = next(ln for ln in master.splitlines() if '>Dialga</a>' in ln)
    assert 'articles/dialga-shadow-ml-iv-guide/index.html' in dialga
    # tools: each league's own matchup web; the Meta Explorer once, in Great
    assert 'href="matchups/index.html"' in great and '69 meta picks' in great
    assert 'href="matchups-ultra/index.html"' in ultra and 'matchups/index.html' not in ultra
    assert out.count('href="meta/index.html"') == 1 and 'href="meta/index.html"' in great
    # the Find box matches on the data-q text
    assert 'data-q="greninja shadow mega"' in row


def test_league_board_empty_and_optional_blocks():
    import build_website_index as bwi
    out = bwi.render_index([], [], [])
    assert '<section class="league"' not in out and 'id="q"' in out
    art = [{'slug': 'a', 'href': 'articles/a/index.html', 'title': 'An article', 'description': 'd'}]
    out = bwi.render_index([], art, [], worlds={'n_entries': 7},
                           iv_robustness={'href': 'r.html', 'title': 'Robustness'})
    assert 'href="worlds.html"' in out and 'href="r.html"' in out and '<h2>More</h2>' in out


def test_meta_order_lists_an_entry_ahead_of_the_title_sort(tmp_path):
    """meta.toml ``order`` beats the title sort (pre-change: title only,
    so 'Playing ...' listed above 'The ...'); entries without it keep
    the title order."""
    for slug, title, extra in (('a', 'Playing X', ''), ('b', 'The Y', 'order = 1\n'),
                               ('c', 'Alpha', '')):
        d = tmp_path / slug
        d.mkdir()
        (d / 'index.html').write_text('<html><title>t</title></html>')
        (d / 'meta.toml').write_text(
            f'title = "{title}"\ndescription = "d"\nlanding = "index.html"\n'
            + extra)
    assert [e['title'] for e in load_entries(tmp_path)] == [
        'The Y', 'Alpha', 'Playing X']
