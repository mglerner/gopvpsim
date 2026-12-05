"""Threshold files marked ``stale`` are reference material, not dive input
(docs/threshold_schema.md "Stale files").

Before the marker existed (to December 2026) a page with thresholds on
loaded whatever its file held: the Tinkaton and Thievul GL dives carried
expert tiers authored before two move updates, plus a
"Medicham (atk-weighted)" opponent column from ``_shared.toml`` that no
other dive had.
"""
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))

from gopvpsim.thresholds import load_toml, stale_reason  # noqa: E402
import dive_registry as dr  # noqa: E402

THRESHOLDS = REPO / 'thresholds'


def test_stale_reason_reads_the_top_level_marker(tmp_path):
    fresh = tmp_path / 'fresh.toml'
    fresh.write_text('[Tinkaton]\nsources = "x"\n')
    stale = tmp_path / 'stale.toml'
    stale.write_text('stale = "2026-12-05: old"\n\n[Tinkaton]\nsources = "x"\n')
    assert stale_reason(fresh) == ''
    assert stale_reason(stale) == '2026-12-05: old'
    assert stale_reason(tmp_path / 'missing.toml') == ''
    # A marker nested in the species table is NOT the marker: it must be
    # top-level, where load_toml ignores it.
    nested = tmp_path / 'nested.toml'
    nested.write_text('[Tinkaton]\nstale = "x"\n')
    assert stale_reason(nested) == ''


def test_a_stale_file_still_parses_for_deliberate_readers():
    """The gobattlekit exporter and --thresholds PATH open files directly."""
    marked = [p for p in sorted(THRESHOLDS.glob('*.toml')) if stale_reason(p)]
    assert marked, 'no stale file to exercise; use a synthetic one instead'
    for path in marked:
        reg = load_toml(path)
        assert 'stale' not in reg.by_species, path.name
        assert reg.by_species, path.name


def test_no_page_turns_thresholds_on_for_a_stale_file():
    """A thresholds flag on a stale file is a silent no-op -- the shape the
    plain-Stunfisk flag had for eight months. Resurrecting a file means
    deleting its marker AND setting the flag; this catches half a job."""
    checked = 0
    for d in dr.all_dives():
        stem = (d['species'].lower().replace(' ', '_')
                .replace('(', '').replace(')', ''))
        if d.get('shadow'):
            stem += '_shadow'
        path = THRESHOLDS / f'{stem}.toml'
        if not path.exists():
            assert d['no_thresholds'], (
                f"{d['slug']}: thresholds on but {path.name} does not exist")
            continue
        checked += 1
        if not d['no_thresholds']:
            assert not stale_reason(path), (
                f"{d['slug']}: thresholds on but {path.name} is marked stale")
    assert checked >= 20          # floor: the scan found real files


def test_deep_dive_skips_a_stale_file_on_auto_discovery():
    """The gate lives in deep_dive.main(); pin it at the source with a
    positive control on the helper it must call."""
    import ast
    src = (REPO / 'scripts' / 'deep_dive.py').read_text()
    tree = ast.parse(src)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name)
             and n.func.id == 'stale_threshold_reason']
    assert len(calls) >= 3        # explicit path, auto-discover, _shared
    import deep_dive
    assert deep_dive.stale_threshold_reason is stale_reason


def test_markers_are_top_level_strings():
    for path in sorted(THRESHOLDS.glob('*.toml')):
        marker = tomllib.load(open(path, 'rb')).get('stale')
        assert marker is None or (isinstance(marker, str) and marker.strip()), \
            path.name
