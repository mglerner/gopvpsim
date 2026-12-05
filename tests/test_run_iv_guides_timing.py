"""run_iv_guides.py timing lines: seconds + sweep-cache hits per guide.

Before these lines the chain log held only '(0.0 min)' per guide and one
total, with nothing to say whether a run was warm or cold: the 2026-12-05
cold bake could not price its Master step from the 3.4 min of history.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
import run_iv_guides as rig  # noqa: E402

# The patterns the other tools apply to the driver's output (chain_status.py,
# iv_guides_status.py, overnight_eta.py): the new lines must not match them.
_ROW = re.compile(r'^\[(\d+)/(\d+)\]\s+(OK|FAIL)\s+(.+?)\s+\(([\d.]+)\s*min\)\s*(.*)$')
_DONE = re.compile(r'Done in ([\d.]+) min: (\d+) ok, (\d+) failed')


def _log(tmp_path, species, body):
    (tmp_path / f'{rig.json_slug(species)}.log').write_text(body)


def test_cache_hits_are_summed_over_the_guide_log(tmp_path):
    _log(tmp_path, 'Dialga (Origin)',
         '[t] INFO deep_dive:       sweep cache: 47/60 opponent columns hit\n'
         '[t] INFO deep_dive: [detail 1/4] nobb_vs_nonbb: done\n'
         '[t] INFO deep_dive:       sweep cache: 0/60 opponent columns hit\n')
    assert rig.guide_cache_hits('Dialga (Origin)', tmp_path) == (47, 120)


def test_missing_or_empty_log_reads_as_zero_not_an_error(tmp_path):
    assert rig.guide_cache_hits('Metagross', tmp_path) == (0, 0)
    _log(tmp_path, 'Metagross', 'no cache lines here\n')
    assert rig.guide_cache_hits('Metagross', tmp_path) == (0, 0)
    assert rig.guide_cache_hits('Metagross', tmp_path / 'nope') == (0, 0)


def test_timing_line_has_seconds_and_hits_and_is_invisible_to_parsers():
    line = rig.timing_line('Dialga (Origin)', 3.44, 47, 120)
    assert '3.4s' in line and '47/120 columns hit' in line
    assert 'Dialga (Origin)' in line
    assert 'no cache lines' in rig.timing_line('Metagross', 2.0, 0, 0)
    for text in (line, rig.timing_line('Metagross', 2.0, 0, 0),
                 'ML timing: 204.3s for 60 guides, sweep cache 1/2 columns hit (50%)'):
        assert not _ROW.match(text) and not _DONE.search(text)
    # Positive control: the real row and total formats still match.
    assert _ROW.match('[4/60] OK   Metagross (0.0 min) metagross-ml-iv-guide')
    assert _DONE.search('Done in 3.4 min: 60 ok, 0 failed.')
