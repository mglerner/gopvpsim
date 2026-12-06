#!/usr/bin/env python
"""Read-only Rich dashboard for the overnight bake (scripts/overnight_redive.sh).

    scripts/bake_dashboard.py                 # print the full layout once
    scripts/bake_dashboard.py --watch [N]     # live full screen; data re-read every N s (default 5),
                                              #   clock and the live pulse every 1 s
    scripts/bake_dashboard.py --oneline       # one plain line (tmux status bar, quick check)
    scripts/bake_dashboard.py --html [FILE]   # the full layout as an HTML page (default: userdata/dashboard/)
    scripts/bake_dashboard.py --ascii         # ASCII-only boxes, bars and LEDs
    scripts/bake_dashboard.py --root DIR      # another repo root / a fake bake directory (tests)
    scripts/bake_dashboard.py --log FILE      # a specific wrapper log (default: the newest one)
    scripts/bake_dashboard.py --width W --height H   # force the size (tests, --html)
    scripts/bake_dashboard.py --focus SLUG    # print one dive's focus view once
    scripts/bake_dashboard.py --select SLUG   # print once with that dive selected (the selected-dive block)
        ... --chart [2] [--moveset K]         #   and build its chart summary first if it is not cached
    scripts/bake_dashboard.py --browse [--replay-dir DIR] [--watch] [--select SLUG]
                                              # the finished dives' replay blobs by stat-product gap (below)

The code is the package scripts/bake_dashboard_lib/; its __init__ docstring describes the keys, the
mouse, every panel and the layout rules, and lists the modules.
"""
import sys

from bake_dashboard_lib.app import main

if __name__ == "__main__":
    sys.exit(main())
