"""rerender_dive_cards.py refuses more concurrent renders than fit in RAM.

Pre-guard (2026-12-20): --jobs 12 on a 64 GB machine ran 12 renders of up
to 12.1 GB each, swapped, and took 244 min for 188 dives.
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))

import rerender_dive_cards as RR  # noqa: E402


def test_max_jobs_fits_ram():
    assert RR.max_jobs(64) == 5          # 12 was what swapped
    assert RR.max_jobs(64) * RR.RENDER_PEAK_GB <= 64
    assert RR.max_jobs(8) == 1           # a small machine still renders
    assert RR.max_jobs() >= 1


def test_cli_refuses_too_many_jobs():
    r = subprocess.run([sys.executable, str(REPO / 'scripts' /
                                            'rerender_dive_cards.py'),
                        '--jobs', '100000', '--dry-run'],
                       capture_output=True, text=True)
    assert r.returncode == 2 and 'fit in this machine' in r.stderr
