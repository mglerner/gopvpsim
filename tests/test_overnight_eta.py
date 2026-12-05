"""Per-slug cold-timing seed table for the overnight-chain ETA estimator
(scripts/overnight_eta.py, built 2026-06-28).

Pins the load-bearing properties of `_build_slug_timing_table`:

- A slug's seed is its time from the MOST-RECENT cold-chain run.
- "Most recent" is by the filename timestamp, not the path -- today's
  20260628 log can be filed under the 2026-04 month dir, so a path sort
  would order runs wrong across month dirs.
- Warm re-render runs (high aggregate sweep-cache hit ratio) are skipped
  entirely, so a warm re-render of the whole pool can't under-seed the
  next cold chain.
- The current run's own log is excluded from the table (its completed
  dives are read from its own banners; the table only seeds the
  not-yet-completed ones).
"""
import pytest
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import overnight_eta as oe  # noqa: E402


def _dive(idx, total, slug, minutes, cache_lines=()):
    """One dive block: a [N/M] banner, optional sweep-cache lines, a Done."""
    lines = [f"[{idx}/{total}] {slug}"]
    for hits, tot in cache_lines:
        lines.append(f"[02:00:00]       sweep cache: {hits}/{tot} opponent columns hit")
    lines.append(f"  Done in {minutes} min")
    return "\n".join(lines)


def _write_run(month_dir: Path, stamp: str, dives) -> Path:
    """Write an overnight_<stamp>.log under month_dir from a list of _dive()."""
    month_dir.mkdir(parents=True, exist_ok=True)
    path = month_dir / f"overnight_{stamp}.log"
    path.write_text("\n".join(dives) + "\n")
    return path


def test_agg_hit_ratio_cold_vs_warm():
    # No cache lines at all -> None (pre-cache-era or fully-cold all-miss).
    assert oe._agg_hit_ratio("[1/1] x-great-league\n  Done in 5 min\n") is None
    # A fully-cold chain prints a few hits (intra-chain sibling warming) but
    # stays well below the warm threshold.
    cold = "sweep cache: 1/87 opponent columns hit\nsweep cache: 6/522 opponent columns hit\n"
    r = oe._agg_hit_ratio(cold)
    assert r is not None and r < oe.WARM_RUN_HIT_RATIO
    # A warm re-render hits nearly every column.
    warm = "sweep cache: 62/62 opponent columns hit\nsweep cache: 74/74 opponent columns hit\n"
    assert oe._agg_hit_ratio(warm) > oe.WARM_RUN_HIT_RATIO


def test_most_recent_cold_run_wins(tmp_path):
    logs = tmp_path / "logs"
    apr = logs / "2026-04"
    # Two cold runs for the same slug; the later stamp must win.
    _write_run(apr, "20260601_000000",
               [_dive(1, 1, "medicham-great-league", "20.0")])
    _write_run(apr, "20260610_000000",
               [_dive(1, 1, "medicham-great-league", "11.0")])
    current = _write_run(apr, "20260628_000000",
                         [_dive(1, 1, "medicham-great-league", "99.0")])
    table = oe._build_slug_timing_table(current)
    # Current run excluded (not its own 99.0); most-recent prior cold = 11.0.
    assert table["medicham-great-league"] == 11.0


def test_warm_render_run_is_skipped(tmp_path):
    logs = tmp_path / "logs"
    apr = logs / "2026-04"
    # Older COLD run: the real cold time.
    _write_run(apr, "20260620_000000",
               [_dive(1, 1, "sableye-great-league", "49.0", cache_lines=[(1, 100)])])
    # Newer WARM re-render: fast, must NOT overwrite the cold seed.
    _write_run(apr, "20260624_000000",
               [_dive(1, 1, "sableye-great-league", "3.0", cache_lines=[(100, 100)])])
    current = _write_run(apr, "20260628_000000", [_dive(1, 1, "x-great-league", "5.0")])
    table = oe._build_slug_timing_table(current)
    assert table["sableye-great-league"] == 49.0


def test_sort_by_filename_stamp_across_month_dirs(tmp_path):
    logs = tmp_path / "logs"
    # The LATER run (20260628) is filed under an EARLIER month dir (2026-04),
    # mirroring the real-world misfiling; the EARLIER run (20260627) sits in
    # 2026-06. A path sort would pick 20260627; a stamp sort picks 20260628.
    _write_run(logs / "2026-06", "20260627_000000",
               [_dive(1, 1, "tinkaton-ultra-league", "30.0")])
    _write_run(logs / "2026-04", "20260628_000000",
               [_dive(1, 1, "tinkaton-ultra-league", "40.6")])
    current = _write_run(logs / "2026-04", "20260629_000000",
                         [_dive(1, 1, "x-great-league", "5.0")])
    table = oe._build_slug_timing_table(current)
    assert table["tinkaton-ultra-league"] == 40.6


def test_current_run_excluded(tmp_path):
    logs = tmp_path / "logs"
    apr = logs / "2026-04"
    current = _write_run(apr, "20260628_000000",
                         [_dive(1, 1, "only-here-great-league", "7.0")])
    table = oe._build_slug_timing_table(current)
    # The slug exists ONLY in the current run, which is excluded -> absent.
    assert "only-here-great-league" not in table


def test_old_logs_recover_silent_all_miss_sweeps():
    """Pre-2026-09-25 logs print no cache line for an all-miss sweep.

    Such a sweep is recovered from its "signature dedup ... x M opponents"
    line. Shape of the 2026-09-20 bake, scaled down: one partial-hit sweep
    and one silent all-miss sweep. Pre-fix the ratio counted only the
    partial sweep (6/10 = 0.6, over the warm cutoff, so the run was skipped
    as a warm re-render -- the real bake read 0.614 that way); counting the
    all-miss sweep's 10 columns gives 6/20 = 0.3, i.e. cold.
    """
    old_format = (
        "[01:00:00]       sweep cache: 6/10 opponent columns hit\n"
        "[01:00:00]       signature dedup: 2373 profiles x 4 opponents -> "
        "9000 representative pairs (1.05x)\n"
        "[01:05:00]       signature dedup: 2373 profiles x 10 opponents -> "
        "20000 representative pairs (1.19x)\n")
    assert oe._agg_hit_ratio(old_format) == 0.3
    assert oe._agg_hit_ratio(old_format) < oe.WARM_RUN_HIT_RATIO


def test_new_logs_are_not_double_counted():
    """Newer logs print 'sweep cache: 0/M' AND the dedup line for the same
    misses; the pair must count once. An all-hit sweep has no dedup line."""
    new_format = (
        "sweep cache: 6/10 opponent columns hit\n"
        "signature dedup: 2373 profiles x 4 opponents -> 9000 pairs (1.05x)\n"
        "sweep cache: 0/10 opponent columns hit\n"
        "signature dedup: 2373 profiles x 10 opponents -> 20000 pairs (1.19x)\n"
        "sweep cache: 10/10 opponent columns hit\n")
    assert oe._agg_hit_ratio(new_format) == 16 / 30


# ---- seed rescaling (2026-12-05) ---------------------------------------------

def test_seed_scale_follows_this_runs_pace():
    """Pre-fix the seeds were used at face value: at 3/148 dives of the
    2026-12-05 bake the ETA read 36h59m while the three finished dives had
    run about 4x faster than their seeds."""
    seeds = {'a-great-league': 8.0, 'b-great-league': 12.0,
             'c-great-league': 20.0, 'd-great-league': 40.0}
    done = {'a-great-league': 2.0, 'b-great-league': 3.0, 'c-great-league': 5.0}
    ratio, n = oe.seed_scale(done, seeds)
    assert n == 3
    assert ratio == pytest.approx(10.0 / 40.0)


def test_seed_scale_waits_for_enough_dives_and_is_clamped():
    seeds = {'a-great-league': 10.0, 'b-great-league': 10.0,
             'c-great-league': 10.0}
    # One calibrating dive: not enough, stay unscaled.
    assert oe.seed_scale({'a-great-league': 1.0}, seeds) == (1.0, 1)
    # A finished dive with no seed does not count toward n.
    assert oe.seed_scale({'a-great-league': 1.0,
                          'zzz-great-league': 1.0}, seeds) == (1.0, 1)
    lo, hi = oe.SEED_SCALE_CLAMP
    fast = {k: 0.01 for k in seeds}
    slow = {k: 500.0 for k in seeds}
    assert oe.seed_scale(fast, seeds) == (lo, 3)
    assert oe.seed_scale(slow, seeds) == (hi, 3)
