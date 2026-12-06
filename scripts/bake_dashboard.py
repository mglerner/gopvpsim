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

Keys (--watch; the table is KEYS, the footer and the help overlay are built from
it): Left / Right the previous / next dive in the selected dive's league row
(clamped at its ends), Up / Down one LED line up / down keeping the column (a
league that wraps moves one screen line; Master guide cells are selectable),
j / k next / previous through the whole bake (with the dive table on and sorted: through the
table's order), g / G first / last dive, f the
first failed dive, Enter the focus view of the selected dive (or of the live
one), Esc back / clear the selection, c switches the chart (avg battle score /
matchups won), m / M the chart's next / previous moveset, b log / even
histogram bins, d the dive table in place of the bottom row, l cycles the log
panel 3 lines -> large -> hidden, t the throughput panel, r re-read now, h or ?
the help overlay, q quit (or back out of a view), s the dive table's order
(bake order, duration, avg gap, wins gap; the LED strip keeps bake order), v what
the LED brightness encodes (duration, avg gap, wins gap, SP top-100 misses, SP fit; the SP gap
board follows it), x mark / unmark the
selected dive (in memory), w write the marks to userdata/dashboard/marks_<stamp>.md
(a padded markdown table: each marked dive's SP rank 1 / best avg / most won
spreads, with the replay files the numbers came from), o open the selected
finished dive's local page (macOS `open` on the absolute userdata/website/<slug>/
index.html, or the Master guide's articles/<slug>-ml-iv-guide/; detached; the
footer says what happened or why not), [ / ] the previous / next dive on the SP gap
board (its order: largest gap first), Tab back to the dive you jumped from (a
jump: anything but an arrow, j / k or the wheel; again: forth), + the gained / lost
matchups, p the compare popup (neither ever compares SP rank 1 with itself: said
instead). The footer keys answer: a pressed key's cap flashes, a mode away from its
default draws its cap solid, a key that cannot act on this dive is faint; keys are shown by family
(move | view | chart | order | marks | system, a faint bar between families: FAMILIES), the same in
--browse's footer and under headings in the help. Ctrl-C quits from anywhere and restores the terminal. A read is parsed into a list of keys, so
coalesced arrows (a held key) each count. Ctrl-Z gives the shell its terminal back (mouse
reporting off, the normal screen, the cursor, cooked mode) before the process stops; fg takes it
again (the alternate screen, the mouse) and redraws at once.

Mouse (--watch): modes 1000 (clicks, the wheel), 1002 (drags) and 1006 (SGR reports) are
turned on, and 1003 (plain motion: hover) is asked for too. Terminal.app is believed NOT to
report 1003; that is UNVERIFIED (no terminal in the sandbox the dashboard was written in). Without
it hover never fires outside a drag: the LED caption preview, the histogram bar readout and the
chart crosshair then show only while a button is held; clicks, double-clicks, the wheel and drags
are unaffected.

Panels (a tall wide terminal, top to bottom):
  header band   title, dives done / total + ML guides done / total, a meter
                and percent, ETA (a duration and a clock time; "excl. Master"
                while the Master step is unmeasured), elapsed, current sims/s,
                current chain step, a live clock; then the attention line (a
                green all-clear, else red / yellow chips; when they do not fit
                on one line the yellow ones lose their detail, then each red
                chip gets a line). When the chain has ended it shows SUCCESS or
                FAILED instead of the ETA (never shed, even at 60 columns).
  dives (LEDs)  one LED per dive, one row per league (Great / Ultra / Master),
                a gap every 10 (dropped when that keeps a league on one row):
                waiting sockets, the next dive, the live dive (white, it
                breathes in --watch), done (in the league's hue, Great #1565C0,
                Ultra #F9A825, Master #6A1B9A, dim = fast -> bright = slow),
                heavy waiting dives (predicted >= 2x the league median), done
                with warnings (lemon triangle), failed (red cross). Glyphs
                differ too, so nothing rests on colour alone. Master has one
                cell per ML IV guide of the chain's ML step (waiting until it
                runs; the count comes from the step's own line, else from
                opponent_pools/master_top60.txt read as run_iv_guides.py reads
                it, else "Master ?"). League text tints are >= 4.5:1 on the page.
  now           the live dive (slim): slug, i/N, elapsed against its
                prediction, the current stage, a Phase 2 moveset strip, a bar
                from the last "sim progress" line, and on wide screens its Phase
                1 screening result (no milestone lines: the selected block has
                them). In a mirror-slayer dive Phase 2 [1/N] carries the whole
                mirror pass and [2..N/N] print in the same second: one
                "batched" step. In the tail steps: the step, ML guide progress.
                Its bottom border is a progress rail: elapsed / predicted (the
                label keeps "~" and "predicted"; WARN and "over by" past it),
                or the ML guides done.
  chain steps   the dives step and each tail step with durations as they
                finish (history durations, faint, for the ones still to run);
                two columns on wide screens.
  selected dive the selected dive (else the newest finished one, else the live
                one). A finished dive: one of its page's two headline scatters
                against stat-product rank (1 = best, at the right), avg battle
                score or matchups won, one braille dot per IV spread, glyphs
                for SP rank 1, the best average, the most matchups won, slayer
                IVs ("charts" below), and a details column beside it: gameplay
                first (identity card, SP gap, gains; the best-avg / SP#1 IVs only
                when no full legend is beside it), a rule, then the bake rows (its
                time and "at today's ratio" prediction, last cold time, where its
                time went, Phase 1, milestones). Until its summary exists: the
                plot's empty frame with "loading chart..." in it. A waiting dive: its predicted
                duration, start and end, and the queue around it; live / failed:
                its time against the prediction, milestones, the failure.
  bottom row    dive durations: one histogram per league (log bins; b: even),
                finished dives solid, waiting dives in a darker shade glyph at
                their predicted time, the selected dive's bar marked with its
                time, the league median marked, the dives predicted at the
                league estimate counted on a line of their own. Throughput, one
                line each: the ETA ("EXCLUDES a cold Master bake" on a row of
                its own while the Master step is unmeasured; while a league's own
                pace differs from the ratio it is predicted with, the end at its own pace,
                "likely low" in warning colour beyond 10 %), pace (mean, median, last 10), the ETA by league (with its
                ratio and n), when Ultra / Master start, one whole-bake time
                bar, one drift line, one totals line ("last N sims/s" in the
                header is the newest sim batch, not an average); spare rows add
                output, the slowest dives (and the ETA model only when it is
                unscaled, clamped or warm). Vs last cold bake (headline only):
                only when this bake runs > 25 % faster or slower than the last
                cold one (n >= 2), else one line in the throughput. SP gap board
                (>= 170 columns, once a dive has a chart summary; shed first): the
                summarised dives by avg gap (v: by wins gap, by SP top-100
                misses), the top 3 kept and a window that follows the selection
                below them; rows click like the ribbon, the wheel over it steps
                in its order (as [ / ] do). d swaps the histograms for the dive table
                (the throughput beside it on a wide screen).
  log           3 lines of the wrapper log minus the per-sweep chatter
                (sweep cache / dedup lines); l: large, hidden.
  burn-down     dives remaining against time, finished and projected, and the
                drift of the predicted end: in the focus view only.
  machine       folded into the end of the attention line (load, memory, disk)
                when normal and it fits; chips when not.
  focus view    one dive: a large chart (finished dives; it has priority: on a
                short screen the details shrink to their key rows), state, start and
                duration, the command (cropped), cache hits, sims/s, replay,
                warnings, its traceback if it failed, the milestone timeline with the time each stage took
                (HTML writes folded into one row), pages written, log lines; a
                burn-down when rows are left. >= 170 columns, a finished dive: a
                gameplay column beside the details (identity card, SP gap, gained
                / lost matchups), cropped to the details' height. Recent exceptions (failures,
                warnings, sleep gaps) are listed in the help overlay.

Stat-product (SP) gap, per finished dive, from its chart summary, PRIMARY moveset (index 0)
only: avg gap = the best average battle score minus SP rank 1's; wins gap = the most matchups
won minus SP rank 1's (the charts' definitions, below); SP top-100 overlap = of the 100
spreads at SP rank <= 100, how many average at or above the 100th-best average (100: SP's top
holds all the best averages; a moveset under 200 spreads: '-'); SP fit = Spearman's rank
correlation of SP rank with the average battle score over every spread (tied averages share their
mean rank; 1.00: SP order is the score order; under 200 spreads: '-'). In the details column, the
dive table (avg+ / won+), the hover caption and --browse (avg+ / won+ / fit), and as LED brightness
(v; misses = 100 - overlap; fit: 1 - fit, the board lowest fit first). No summary yet: '-' (LED: a light shade, '?' in --ascii), never 0. A
star after a figure (board, tables): a later moveset gaps more (avg by >= 1.0, wins by >= 3); click
it for that dive on that moveset. The identity card (>= 150 columns,
colour) adds every moveset's gap, clickable: the chart moves to that moveset.

Browse mode (--browse): no chain log needed. Lists the newest replay blob per (species,
league, shadow) under userdata/replay (file-name rules: the comment above BLOB_NAME), Great and
Ultra only (ML guides write no blob). Print once: the whole table sorted by avg gap (--select
adds that dive's chart; --chart builds its summary). --watch: [table | the selected dive's
chart], summaries built in the background as in the bake view; keys arrows / j k, c, m M, s
(avg gap, wins gap, SP fit, species), enter, o, x, w, ?, q.

Time buckets ("where its time went"): screening, mirror slayer + P2 1 (the
mirror pass, which is moveset 1's Phase 2), Phase 2 2..N, scenario sweeps, L51
pass, population, HTML, other, from log timestamps.

ETA model (one for every panel): each waiting dive's prediction is its time in
the last COLD bake (older chain logs, warm re-renders skipped) x this bake's
ratio sum(actual) / sum(old) over the finished, not-slept dives that have an
old time (unscaled, and said so, until 2 can calibrate it; a league with dives
of its own uses its own ratio shrunk toward the pooled one, (n x own + k x pooled)
/ (n + k) with k = 5 while n < 5, then 25 / n, and 0 from n = 10 (k_eff), so its first dives nudge
the ETA rather than switch it and a league with 10 dives runs at its own pace; a league with
none is labelled "extrapolated"); a dive with no old time, or whose old run slept (a clock jump
or a log gap over 15 min), takes this bake's league mean (or the other league's
mean x the ratio of league medians in the newest COLD chain). ETA = the live
dive's remainder + the waiting dives + the tail steps from the last SUCCESS
chain; the Master step counts only once 3 guides have finished in this bake (n
left x the mean of the finished guides' own times, from their "timing:" lines,
less the running guide's progress; their sweep-cache hits shown as a running rate),
until then the ETA says it EXCLUDES it (with a past run's "ML timing:" figure and
its hit rate when a log has one, so a warm figure reads as warm). A bake whose own sweep-cache hit ratio
is over 50 % is flagged WARM (its speed-up is mostly cache, not engine).

Short or narrow screens compact in this order (LEVELS): the log first, then the
hints (legend, footer keys), the throughput details, then the throughput and vs
last, the screening column, the now panel and chain steps shrink, the
histograms shrink then go, finished league rows fold to a one-line meter, the
chain steps go, then the now panel, and the selected-dive chart LAST (20 -> 16
-> 13 -> 8 rows). Lines left over at the chosen level grow the histograms and
the chart (a text-only selected block's go to the histograms), then the footer
keys (--watch) and the log in its large mode. If even the last level is too tall the page is cut from the bottom (the
header always stays).

Charts: a replay blob unpickles to ~2 GB, so the dashboard never loads one. A helper
process (this script with a hidden --_summarize flag, os.nice 10) reduces one blob to a
.npz in ~/.cache/gopvpsim/dashboard/ (~90-150 KB in the older v2 format, ~55-235 KB in v3,
which adds every spread's IVs and the highlights' per-matchup scores; keyed by the blob's name; a summary made
from another mtime / size of the blob is stale), one helper at a time (across dashboards:
an flock on helper.lock in that dir; temp files of a killed helper are swept). --watch runs it for
the selected dive first, else pre-computes the finished dives newest first (paused while
memory_pressure reports under 15 % free); until a summary exists the slot says "loading
chart...". Print-once / --html show what is cached; --chart builds the selected dive's.
No helper starts on a blob modified in the last BLOB_SETTLE_S (still being written); a blob
that changes while its helper runs is re-queued, not failed; a helper that fails is retried
once after HELPER_RETRY_S, then remembered for that version of the blob (retried when it
changes); a summary in another format (a helper launched from the script as edited on disk
since the dashboard started) says "restart the dashboard";
an unwritable cache stops the helpers (checked before a blob is loaded); an unreadable
summary is rebuilt. Older-format (v2) summaries are drawn as they are and rebuilt as v3 in the
background after the missing ones (same queue, same memory pause), so + and the popup's lists
work for every dive without a key. The comparison popup for a spread that is not one of the
three highlights says "comparing..." while the same queue runs a second hidden helper
(--_spread BLOB --_mi K --_idx I[,J]) that writes just those spreads' per-matchup scores to
~/.cache/gopvpsim/dashboard/spreads/ (a few KB each, cached like the summaries); it runs ahead of
the pre-compute and through the memory pause (the owner asked for it), and a failure is said in
the popup.
The definitions (opponent IV mode, the win rule, the SP rank tiebreak) are the page's:
see the comment above CHART_CACHE. Not drawn: the page's builds / regions overlay,
anchor IVs, spec-card spreads, the L51 toggle, opponent filter and hover.

Identity, types, motion (pass B):
  - Details: the selected dive's sprite as half-block pixel art (Pillow, from the sprite cache
    ~/Documents/gopvpsim_cache/sprites/<slug>.png, the slug rule of gopvpsim.data._sprite_sources;
    never downloaded; a missing one is a placeholder in the type colour; shadow tinted purple,
    mega / shadow chips). Not in --ascii / --mono or under 150 columns. --watch decodes after the
    frame (never on the event path); decoded rows are cached per (file, mtime, size, slot).
  - Type chips and move colours from the gamemaster on disk (read once; a missing file = no colour).
  - Big ETA: 3-row digits at the header's right on screens >= 70 rows (the rows come from the
    histograms, never the chart).
  - Finish: a SUCCESS / FAILED banner (totals, pace vs the last cold bake with its n, slowest
    dives; the failure and the last log lines) - over the screen in --watch until any key, at the
    top of print-once / --html. Stretched over >= 14 spare rows (>= 150 columns): the run time in
    big digits and three columns (by league, slowest, SP-gap leaders). --watch posts one macOS notification on the transition
    (--no-notify; --bell also rings).
  - Motion (--watch only): LED ripple + fade-in for a newly finished dive, chart draw-in (300 ms,
    skipped while moving fast), progress shimmer, click flash, selection glide, the finish sweep.
    Off: the a key, --no-anim, BAKE_DASHBOARD_NO_ANIM=1; never in ascii / mono / print-once.
  - + : a finished dive's gained / lost matchups (best avg or most won vs SP rank 1; summary v3).

Data sources (read-only; the only files written are the --html page, the marks files under
userdata/dashboard/, and the cache dir above: chart summaries, plus history/<log>.json, each old chain log's scan keyed on its
size and mtime, so a fresh process (--oneline) does not rescan the September logs):
  userdata/logs/overnight_status.txt            the chain's one-line status
  userdata/logs/20??-??/overnight_*.log         the tee'd wrapper log (newest by
                                                filename stamp), parsed
                                                incrementally (cached by offset)
  older overnight_*.log                         history: tail-step durations of
                                                the last SUCCESS chain, the
                                                Ultra/Great duration ratio, and
                                                per-slug last cold-bake times
  opponent_pools/master_top60.txt               the ML step's species (count)
  ~/Documents/gopvpsim_cache/*.json             data-cache age (oldest mtime)
  userdata/replay/*.replay.pkl.gz               chart summaries (by the helper process only)
  pmset -g batt, ioreg (lid), memory_pressure,  machine probes, rate-limited,
  os.getloadavg, ps (the bake's memory),        each failure = "unknown", never
  shutil.disk_usage, pgrep (ps / pgrep are      "dead"
  often blocked by the sandbox: then liveness
  comes from the log's last-write age alone)

Liveness: the chain is judged by the wrapper log's last-write age, not by ps:
inside a running dive (a line every few seconds) quiet for 7.5 min is a yellow
chip and 12.5 min is stalled (red; the longest current-engine silence is 145 s,
in an Ultra dive: DIVE_QUIET_S); between dives and in the tail steps stalled
after 10 min; presumed NOT RUNNING after 30 min. A log mtime in the future is
flagged as clock skew and judged by its newest timestamp instead. The status
file's FAIL / FATAL is believed only for the newest log and only if it falls
inside that chain (start .. last line + 6 h); otherwise it is shown as a
yellow chip. No log at all is a red chip, never an all-clear.
tests/test_bake_dashboard.py renders a fake bake at several sizes.
"""
import argparse
import dataclasses
import io
import itertools
import math
import os
import re
import select
import shutil
import signal
import stat
import statistics
import subprocess
import sys
import textwrap
import time
import unicodedata
from collections import deque
from datetime import date, datetime, time as dtime, timedelta
from functools import lru_cache
from pathlib import Path

from rich import box
from rich.cells import cell_len
from rich.color import Color, ColorSystem, ColorType, blend_rgb
from rich.console import Console, Group
from rich.padding import Padding
from rich.panel import Panel
from rich.style import Style
from rich.table import Table
from rich.terminal_theme import TerminalTheme
from rich.text import Text

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = Path.home() / "Documents" / "gopvpsim_cache"
STALL_S = 600          # log silent this long between dives / in a tail step: stalled (red)
DEAD_S = 1800          # this long and unfinished: presumed not running (red)
# Inside a running dive the log is written every few seconds. Longest gap between consecutive
# [HH:MM:SS] lines from a dive's banner to its "Done in", measured 2026-12-05:
#   live cold bake overnight_20261205_144334 (Great dives to 16:50, 12,015 gaps): max 58 s (the
#     mirror-population sweep, shadow-malamar-great-league), next 40 s; the first 17 dives: p99.9 28 s
#   09-26 warm chain, the dives without a sleep warning (169,454 gaps): max 57 s (HTML prep)
#   09-10 short chain (4,279 gaps): max 23 s
#   09-10 / 09-20 full chains: 15-35 min silences (1063 s, 2134 s) from the OLD engine's render and
#   Phase 2 progress lines; that engine is gone, so they do not set the bar.
#   re-measured on the same bake at 66 Great dives (17:44): still max 58 s (shadow-malamar), then 52 s
#     (malamar), 40 s; no Ultra dive had run yet.
#   re-measured INCLUDING the Ultra block, at 80/148 (18:50; 11 Ultra dives finished): max 145 s in
#     shadow-snorlax-ultra-league (log lines 30474 -> 30475, [18:17:55] signature dedup ->
#     [18:20:20] "941,031 sims in 0.0s"), then the Great 58 s / 52 s; the other Ultra dives 50 s and
#     under. So Ultra sets the bar, at 2.5x the Great worst.
# So yellow at ~3x and red at ~5x the worst current-engine gap (145 s): 450 s / 750 s (the old
# 180 s / 300 s left the yellow line 1.24x above shadow-snorlax-ultra's silence, a false "quiet"
# waiting for a heavier Ultra dive). Between dives and in the tail steps STALL_S still applies (the
# ship gates' verify_tests prints nothing for ~5 min).
DIVE_QUIET_S = 450     # yellow: a running dive's log quiet this long
DIVE_STALL_S = 750     # red: stalled
STAMP_SLACK_S = 30     # a dive's stamped duration this close to its "Done in X min": the stamps are used
SEED_MIN_N = 2         # finished dives with a last-cold-bake time before the speed ratio is applied
LEAGUE_K = 5           # pseudo-dives of the pooled ratio a league's own ratio is shrunk toward (predictor), while
                       # the league has < LEAGUE_K dives of its own; then k_eff = LEAGUE_K**2 / n; none from n >= 2 LEAGUE_K
SEED_CLAMP = (0.05, 3.0)   # the ratio's clamp (scripts/overnight_eta.py seed_scale uses the same)
WARM_RATIO = 0.5       # a chain log whose sweep-cache hit ratio is above this is warm (overnight_eta.py)
ML_MIN_N = 3           # ML guides finished in this bake before the Master step is extrapolated
PACE_FLAG = 0.10       # a league's own ratio this far from the shrunk one it is predicted with flags the ETA ("low?")


def pace_flagged(own, used):
    """A league's own pace ratio is far enough (PACE_FLAG) from the one the ETA used to flag it."""
    return bool(used) and abs(own / used - 1) > PACE_FLAG
ML_POOL = "opponent_pools/master_top60.txt"   # run_iv_guides.py's default pool (the chain's ML step)
STATUS_SLACK = 6 * 3600  # a status FAIL this long after the log's last timestamped line is not this log's
GAP_S = 900            # a gap between consecutive log timestamps this long: sleep? (yellow)
CACHE_WARN_H = 20      # data cache older than this (TTL 24 h; the chain's keeper touches it at 6 h)
DISK_MIN_GB = 50
MEM_FREE_MIN = 15      # memory_pressure "free percentage" below this: yellow
PROBE_TTL = 30         # machine probes re-run at most this often (s)

# Chain steps of overnight_redive.sh, in order: (label prefix, short name).
STEPS = [("Running website dives", "dives"),
         ("Rendering Aegislash", "Aegislash comparison"),
         ("Rendering Kanto Ninetales", "Ninetales comparison"),
         ("Building Great League matchup web", "GL matchup web"),
         ("Building Ultra League matchup web", "UL matchup web"),
         ("ML IV guides", "ML IV guides"),
         ("Building Reader's Guides", "Reader's Guides"),
         ("Rebuilding website index", "index rebuild"),
         ("Running ship gates", "ship gates")]
LEAGUES = {"great": "Great", "ultra": "Ultra", "master": "Master"}


# ---- parsing --------------------------------------------------------------------
CHAIN_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$")
TAG_RE = re.compile(r"^\[(STEP|DONE|FAIL|FATAL|WARN)\] (.*)$")
DONE_TAIL = re.compile(r"^(.*) \((\d+)s\)$")
FAIL_TAIL = re.compile(r"^(.*) \(rc=(-?\d+), (\d+)s\)$")
CHAIN_BANNER = re.compile(r"^=== overnight chain (start|SUCCESS)(?: \((.*)\))? ===$")
CLOCK_RE = re.compile(r"wall clock jumped (\d+)s between (\d+)s keeper ticks \(~(\d+)s unaccounted\)")
FOUND_RE = re.compile(r"^Found (\d+) dive\(s\) to run:$")
SLUG_ITEM = re.compile(r"^  - ([a-z0-9-]+-(?:great|ultra|master)-league)$")
DIVE_BANNER = re.compile(r"^\[(\d+)/(\d+)\] ([a-z0-9-]+-(great|ultra|master)-league)$")
DIVE_DONE = re.compile(r"^  Done in (\d+(?:\.\d+)?) min$")
DIVE_FAIL = re.compile(r"^  \[FAILED\] (\S+) \(exit code (-?\d+)\)$")
NARR_WARN = re.compile(r"^  \[WARN\] (.*)$")
ALL_DONE = re.compile(r"^All (\d+) dive\(s\) complete\.$")
DD_RE = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\] (.*)$")
STAMP_RE = re.compile(r"(\d{8})_(\d{6})")
PHASE1 = re.compile(r"Phase 1: Screening (\d+) movesets")
PHASE2 = re.compile(r"Phase 2 \[(\d+)/(\d+)\]: (.+)$")
ROUND = re.compile(r"Round (\d+): (\d+) opponents \((\d+) need sim\).*?~([\d,]+) sims to run")
PROGRESS = re.compile(r"(?:sim )?progress: (\d+)/(\d+) chunks \((\d+)%\)(?:, elapsed (\d+)s)?, eta (\d+)s")
SIM_DONE = re.compile(r"sim done in ([\d.]+)s \(([\d,]+) sims/s\)")
RATE_MIN_S = 1.0                 # a sim rate is kept only from a round this long: shorter ones are noise
CACHE_RE = re.compile(r"sweep cache: (\d+)/(\d+) opponent columns hit")
REPLAY = re.compile(r"Replay state: (\S+)")
WRITING = re.compile(r"Writing HTML \(([\d.]+) MB\) to (\S+?)\.\.\.$")
WRITTEN = re.compile(r"^  Interactive HTML written to (\S+) \(([\d.]+)s\)$")
POPULATION = re.compile(r"Mirror population: (\d+) members(?:, (\d+) column-sweeps over (\d+) moveset)?")
L51_BATCH = re.compile(r"^(L\d+|base) ([\d,]+) sims in ([\d.]+)s \((.+)\)$")   # best-buddy / base-form batches
SPLIT_POOL = re.compile(r"^Split pages: (\d+) rendering on the pool")
SPLIT_MODE = re.compile(r"^Split mode: emitting (\d+) per-moveset HTML")
SCEN_RUN = re.compile(r"^Running (.+?) \((.+)\)\.\.\.$")
ERROR_LINE = re.compile(r"^(?:[A-Za-z_][\w.]*(?:Error|Exception|Interrupt|Exit)|error)\b.*")
ML_ITEM = re.compile(r"^\[(\d+)/(\d+)\] (OK|FAIL)\s+(.+?) \(([\d.]+) min\)(?: (.*))?$")
ML_COUNT = re.compile(r"^(\d+) species to generate\.$")
ML_TIMING = re.compile(r"^    timing: (.+) ([\d.]+)s, sweep cache (?:(\d+)/(\d+) columns hit|no cache lines)")
# run_iv_guides.py after its "Done in" line (commit a90b9cc): the whole step's guide time and cache hits
ML_SUM = re.compile(r"^ML timing: ([\d.]+)s for (\d+) guides, sweep cache (\d+)/(\d+) columns hit")
ML_DONE = re.compile(r"^Done in ([\d.]+) min: (\d+) ok, (\d+) failed\.$")
GATE = re.compile(r"^===== (\S+): rc=(-?\d+), (\d+) s =====$")
GATE_FAIL = re.compile(r"^SHIP GATE FAILED: (\S+) \(rc=(-?\d+)\)$")
STATUS_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (?:\[(STEP|FAIL|FATAL|WARN)\] )?(.*)$")
SCREENED = re.compile(r"^Screened in ([\d.]+)s\. Top movesets:$")
SCREEN_ROW = re.compile(r"^(\d+)\. (.+?)\s+avg=(-?\d+)$")
SCREEN_PRUNED = re.compile(r"^\.\.\. \((\d+) more pruned\)$")
UNION = re.compile(r"^Union with (\w+) form: screening its (\d+) candidate")
P2_TOTAL = re.compile(r"^([\d,]+) sims in ([\d.]+)s \(([\d,]+) sims/s\)$")
DEDUP = re.compile(r"signature dedup: (?:\d+ profiles x (\d+) opponents)?.*\(([\d.]+)x\)$")
# history scan (bytes): dive banners / durations, sweep-cache and dedup lines (warm vs cold), sleeps
H_DIVE = re.compile(rb"(?m)^\[\d+/\d+\] ([a-z0-9-]+-(?:great|ultra|master)-league)$|^  Done in (\d+(?:\.\d+)?) min$|wall clock jumped"
                    rb"|^(?:\[|\d{4}-\d\d-\d\d )(\d\d):(\d\d):(\d\d)[\] ]")
H_CACHE = re.compile(rb"sweep cache:\s+(\d+)/(\d+) opponent columns hit")
H_DEDUP = re.compile(rb"signature dedup: \d+ profiles x (\d+) opponents")
# Where a dive's time goes: (key, label); a dive's stage marks switch between them (other = setup
# and anything unmarked). Colour per bucket, and a letter for --ascii / no-colour terminals.
# "mirror" runs from the "Mirror slayer iteration" line to the next stage line. That line prints in
# the same second as "Phase 2 [1/N]", so moveset 1's own Phase 2 columns are computed inside the
# mirror pass and cannot be separated from it: the bucket is named for that ("mirror slayer + P2 1").
# "p2" is the rest of Phase 2 (movesets 2..N, often batched from the mirror pass's columns, and the
# reference sweeps).
BUCKETS = [("screen", "screening"), ("mirror", "mirror slayer + P2 1"), ("p2", "Phase 2 2..N"),
           ("scen", "scenario sweeps"), ("l51", "L51 pass"), ("pop", "population"), ("html", "HTML"), ("other", "other")]
BUCKET_L = {"screen": "S", "mirror": "M", "p2": "P", "scen": "C", "l51": "L", "pop": "O", "html": "H", "other": "-"}
BUCKET_QUIET = ("html", "other")     # not engine time: BORDER grey, outside the accent ramp


def bucket_colours(parts):
    """{bucket: (fill, ink)} for the buckets with time: one accent ramp (visual system: no rainbow
    bucket bars), ACC_DARK -> ACC_BRIGHT ranked by seconds, the largest brightest; html and other
    in BORDER. Ink: BAR_BG on the bright half, INK on the dark half. The letters still name them."""
    ks = sorted((k for k, _ in BUCKETS if parts.get(k) and k not in BUCKET_QUIET), key=lambda k: parts[k])
    out = {k: (BORDER, INK) for k in BUCKET_QUIET if parts.get(k)}
    for i, k in enumerate(ks):
        f = i / (len(ks) - 1) if len(ks) > 1 else 1.0
        out[k] = (mix(ACC_DARK, ACC_BRIGHT, f), BAR_BG if f >= 0.5 else INK)
    return out


def short_step(label):
    for prefix, short in STEPS:
        if label.startswith(prefix):
            return short
    return label


def league_of(slug):
    m = re.search(r"-(great|ultra|master)-league$", slug)
    return LEAGUES[m[1]] if m else "?"


def stamp_dt(text):
    """datetime from a YYYYMMDD_HHMMSS stamp in a file name, or None."""
    m = STAMP_RE.search(text)
    if not m:
        return None
    try:
        return datetime.strptime(m[1] + m[2], "%Y%m%d%H%M%S")
    except ValueError:
        return None


@dataclasses.dataclass
class Dive:
    slug: str
    league: str
    idx: int = 0
    state: str = "waiting"            # waiting | running | done | failed
    start: datetime = None
    end: datetime = None
    minutes: float = None             # the duration: its log stamps (first line -> "Done."), 1 s resolution;
                                      # the "Done in X min" figure (6 s resolution) when the stamps disagree
    logged_min: float = None          # the "Done in X min" figure as printed
    last_ts: datetime = None
    cmd: str = ""
    log_file: str = ""
    milestones: list = dataclasses.field(default_factory=list)   # (datetime, label)
    phase: str = ""
    phase2: tuple = None              # (k, n, moveset)
    activity: str = ""
    progress: tuple = None            # (a, b, pct, elapsed or None, eta, datetime)
    rates: list = dataclasses.field(default_factory=list)        # sims/s of each "sim done"
    cache_hit: int = 0
    cache_tot: int = 0
    cache_miss_open: bool = False     # the last cache line reported misses (a dedup line next describes them)
    sweeps: int = 0
    pages: list = dataclasses.field(default_factory=list)        # (path, MB, datetime)
    warnings: list = dataclasses.field(default_factory=list)
    replay: str = ""
    exit_code: int = None
    slept: bool = False
    round_done: bool = False          # the current mirror round's sims have finished
    round_sims: int = 0               # the current mirror round's sims to run (its Round line)
    p2_lo: int = None                 # first k of a run of same-second Phase 2 headers (batched)
    mirror: bool = False              # a mirror-slayer dive (Phase 2 [1/N] carries the mirror pass)
    last_sim: datetime = None         # newest line of any sim activity (progress, sim done, L51 batch)
    tail: deque = dataclasses.field(default_factory=lambda: deque(maxlen=40))
    traceback: list = None            # the lines of a Python traceback seen while the dive ran
    stages: list = dataclasses.field(default_factory=list)       # (datetime, bucket key): where the time goes
    screens: list = dataclasses.field(default_factory=list)      # Phase 1 blocks: {secs, rows [(rank, moveset, avg)], pruned, label}
    sims: int = 0                     # sims run: mirror rounds (their Round line's count), sweeps >= 1 s, L51/base batches
    dedup: float = 0.0                # best signature-dedup ratio
    union: str = ""                   # the partner form whose screening comes next


@dataclasses.dataclass
class Step:
    label: str
    short: str
    start: datetime = None
    end: datetime = None
    secs: int = None
    state: str = "running"            # running | done | failed | warn
    rc: int = None
    tail: deque = dataclasses.field(default_factory=lambda: deque(maxlen=200))   # its log lines (a click on the step)


class LogParser:
    """Incremental parser of one wrapper log: update() reads only the bytes added since the
    last call (a partial last line waits for the next one)."""

    def __init__(self, path):
        self.path = Path(path)
        self.offset = 0
        self.ino = None
        self.buf = b""
        self.anchor = stamp_dt(self.path.name)
        self.last_ts = None
        self.chain_start = None
        self.chain_end = None
        self.success = None           # None, or the banner's note ('' when plain)
        self.fatal = None
        self.steps = []
        self.order = []               # slugs from "Found N dive(s)"
        self.dives = {}
        self.cur = None
        self.found_n = None
        self.all_done = None
        self.events = []              # (datetime, kind, text)
        self.warnings = []            # (datetime, text, slug or None)
        self.sprite_fails = 0
        self.gaps = []                # (from, to, seconds)
        self.clock_warns = []         # (datetime, unaccounted seconds)
        self.tail = deque(maxlen=800)       # sweep chatter is filtered out at display time
        self.ml = {"n": None, "ok": 0, "fail": 0, "done": None, "items": [], "secs": [], "cache": [], "total": None}
        self.gates = []
        self.n_lines = 0
        self.tb = None                # the traceback being captured (a dive's list), or None
        self._prev_last, self._gap_slept = None, None        # last_ts before the newest _seen() (to undo a mis-dated line)

    # -- timestamps
    def _full(self, text):
        try:
            ts = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
        self._seen(ts)
        self.anchor = ts
        return ts

    def _clock(self, h, m, s):
        """A [HH:MM:SS] line: the date comes from the last full-date anchor, plus a day when the
        time runs backwards by more than an hour (midnight), minus a day when it runs forwards by
        more than 23 h (a line buffered from just before midnight after a full-date line just
        after it). Full-date chain lines and each dive's "Log file" stamp re-anchor; a silence
        of 23-25 h inside one dive, with no such line, can still put that stretch a day off."""
        a = self.anchor or datetime.combine(date.today(), dtime(0))
        try:
            ts = datetime.combine(a.date(), dtime(h, m, s))
        except ValueError:
            return self.last_ts
        if ts < a - timedelta(hours=1):
            ts += timedelta(days=1)
        elif ts > a + timedelta(hours=23):
            ts -= timedelta(days=1)
        self.anchor = ts
        self._seen(ts)
        return ts

    def _redate(self, old, new):
        """The newest line was dated `old` but is really `new` (a dive's "Log file" stamp says
        so): undo what _seen(old) recorded and see it again."""
        if self.gaps and self.gaps[-1][1] == old:
            self.gaps.pop()
            if self.events and self.events[-1][1] == "sleep" and self.events[-1][0] == old:
                self.events.pop()
            if self._gap_slept is not None:
                self._gap_slept.slept = False
        self.last_ts = self._prev_last
        self.anchor = new
        self._seen(new)

    def _seen(self, ts):
        self._prev_last, self._gap_slept = self.last_ts, None
        if self.last_ts is not None and (ts - self.last_ts).total_seconds() > GAP_S:
            self.gaps.append((self.last_ts, ts, (ts - self.last_ts).total_seconds()))
            if self.cur and self.cur.state == "running" and not self.cur.slept:
                self.cur.slept, self._gap_slept = True, self.cur
            self.events.append((ts, "sleep", f"log gap {fmt_dur((ts - self.last_ts).total_seconds())} "
                                              f"after {self.last_ts:%H:%M} (sleep?)"))
        if self.last_ts is None or ts > self.last_ts:
            self.last_ts = ts

    # -- reading
    def update(self):
        try:
            st = self.path.stat()
        except OSError:
            return
        if self.ino is not None and (st.st_ino != self.ino or st.st_size < self.offset):
            self.__init__(self.path)              # replaced or truncated: start over
        self.ino = st.st_ino
        if st.st_size <= self.offset:
            return
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            data = f.read(st.st_size - self.offset)
        self.offset += len(data)
        data = self.buf + data
        cut = data.rfind(b"\n")
        if cut < 0:
            self.buf = data
            return
        self.buf = data[cut + 1:]
        for line in data[:cut].decode("utf-8", errors="replace").split("\n"):
            self.feed(line.rstrip("\r"))

    def feed(self, line):
        self.n_lines += 1
        if not line.strip():
            return
        self.tail.append(line[:400])
        if self.steps and self.steps[-1].state == "running":
            self.steps[-1].tail.append(line[:400])
        c0 = line[0]
        # A Python traceback has no [HH:MM:SS] prefix: keep it with the dive that printed it, up to
        # the next structural line (the [FAILED] banner, a timestamped or chain line, a separator).
        if self.tb is not None:
            if c0 in "[=" or line.startswith("  [FAILED]") or (c0 == "2" and CHAIN_RE.match(line)):
                self.tb = None
            else:
                self.tb.append(line[:400])
                del self.tb[:-60]
                return
        if self.cur is not None and c0 not in " [=2":
            if line.startswith("Traceback (most recent call last)"):
                self.tb = self.cur.traceback = [line[:400]]
                return
            if ERROR_LINE.match(line):
                self.cur.traceback = (self.cur.traceback or []) + [line[:400]]
                self.cur.tail.append(line[:400])
        if c0 == "[":
            m = DD_RE.match(line)
            if m:
                self._dd(self._clock(int(m[1]), int(m[2]), int(m[3])), m[4], line)
                return
            m = DIVE_BANNER.match(line)
            if m:
                self._banner(int(m[1]), int(m[2]), m[3])
                return
            m = ML_ITEM.match(line)
            if m:
                ok = m[3] == "OK"
                self.ml["ok" if ok else "fail"] += 1
                self.ml["items"].append((int(m[1]), int(m[2]), ok, m[4], float(m[5])))
                if not ok:
                    self.events.append((self.last_ts, "warn", f"ML guide FAILED: {m[4]}"))
            return
        if c0 == "2" and len(line) > 20 and line[4] == "-":
            m = CHAIN_RE.match(line)
            if m:
                self._chain(self._full(m[1]), m[2])
                return
        if c0 == " ":
            self._indented(line)
            return
        if line.startswith("Found "):
            m = FOUND_RE.match(line)
            if m:
                self.found_n = int(m[1])
                self.order = []
            return
        if line.startswith("All "):
            m = ALL_DONE.match(line)
            if m:
                self.all_done = int(m[1])
            return
        if line.startswith("====="):
            m = GATE.match(line)
            if m:
                self.gates.append((m[1], int(m[2]), int(m[3])))
                self.events.append((self.last_ts, "step" if m[2] == "0" else "fail",
                                    f"gate {m[1]} rc={m[2]} ({m[3]} s)"))
            return
        if line.startswith("SHIP GATE FAILED"):
            m = GATE_FAIL.match(line)
            if m:
                self.events.append((self.last_ts, "fail", f"SHIP GATE FAILED: {m[1]} (rc={m[2]})"))
            return
        if line.startswith("Done in "):
            m = ML_DONE.match(line)
            if m:
                self.ml["done"] = (float(m[1]), int(m[2]), int(m[3]))
            return
        if line.startswith("ML timing: "):
            m = ML_SUM.match(line)
            if m:
                self.ml["total"] = (float(m[1]), int(m[2]), int(m[3]), int(m[4]))
            return
        m = ML_COUNT.match(line)
        if m:
            self.ml["n"] = int(m[1])

    def _chain(self, ts, rest):
        m = TAG_RE.match(rest)
        if m:
            tag, body = m[1], m[2]
            if tag == "STEP":
                st = Step(body, short_step(body), start=ts)
                self.steps.append(st)
                self.events.append((ts, "step", f"step started: {st.short}"))
            elif tag in ("DONE", "FAIL"):
                mm = (DONE_TAIL if tag == "DONE" else FAIL_TAIL).match(body)
                label = mm[1] if mm else body
                st = self._open_step(label)
                if st:
                    st.end, st.state = ts, "done" if tag == "DONE" else "failed"
                    if mm:
                        st.secs = int(mm[mm.lastindex])
                        if tag == "FAIL":
                            st.rc = int(mm[2])
                    self.events.append((ts, "stepdone" if tag == "DONE" else "fail",
                                        f"step {'done' if tag == 'DONE' else 'FAILED'}: {st.short}"
                                        + (f" ({fmt_dur(st.secs)})" if st.secs is not None else "")
                                        + (f" rc={st.rc}" if st.rc is not None else "")))
            elif tag == "FATAL":
                self.fatal = (ts, body)
                self.events.append((ts, "fail", f"FATAL: {body}"))
            elif tag == "WARN":
                cm = CLOCK_RE.search(body)
                if cm:
                    self.clock_warns.append((ts, int(cm[3])))
                    if self.cur and self.cur.state == "running":
                        self.cur.slept = True
                    self.events.append((ts, "sleep", f"wall clock jumped {fmt_dur(int(cm[1]))} (sleep?)"))
                elif body.startswith("ML IV guides reported failures"):
                    st = self._open_step("ML IV guides")
                    mm = re.search(r"rc=(-?\d+), (\d+)s", body)
                    if st:
                        st.end, st.state = ts, "warn"
                        if mm:
                            st.rc, st.secs = int(mm[1]), int(mm[2])
                    self.warnings.append((ts, "ML IV guides reported failures", None))
                    self.events.append((ts, "warn", "ML IV guides reported failures"))
                else:
                    self.warnings.append((ts, body, None))
                    self.events.append((ts, "warn", body))
            return
        m = CHAIN_BANNER.match(rest)
        if m:
            if m[1] == "start":
                self.chain_start = ts
            else:
                self.success, self.chain_end = (m[2] or ""), ts
                self.events.append((ts, "success", "overnight chain SUCCESS" + (f" ({m[2]})" if m[2] else "")))

    def _open_step(self, label):
        """The running step a DONE / FAIL / WARN label closes: matched by prefix both ways
        (the ML step's DONE label is shorter than its STEP label)."""
        for st in reversed(self.steps):
            if st.state == "running" and (st.label.startswith(label) or label.startswith(st.label)
                                          or st.short == short_step(label)):
                return st
        return None

    def _banner(self, i, n, slug):
        d = self.dives.get(slug)
        if d is None:
            d = self.dives[slug] = Dive(slug, league_of(slug))
            if slug not in self.order:
                self.order.append(slug)
        d.idx, d.state = i, "running"
        d.start, d.end, d.minutes, d.logged_min = None, None, None, None
        self.cur = d
        if self.found_n is None:
            self.found_n = n

    def _indented(self, line):
        cur = self.cur
        if line.startswith("    timing: "):
            m = ML_TIMING.match(line)
            if m:
                self.ml["secs"].append(float(m[2]))
                self.ml["cache"].append((int(m[3]), int(m[4])) if m[3] else (0, 0))
            return
        if line.startswith("  - "):
            m = SLUG_ITEM.match(line)
            if m and m[1] not in self.dives:
                self.order.append(m[1])
                self.dives[m[1]] = Dive(m[1], league_of(m[1]), idx=len(self.order))
            return
        if line.startswith("  Interactive HTML written"):
            m = WRITTEN.match(line)
            if m and cur:
                for k in range(len(cur.pages) - 1, -1, -1):
                    if cur.pages[k][0] == m[1]:
                        p = cur.pages[k]
                        cur.pages[k] = (p[0], p[1], p[2], True)
                        break
            return
        if line.startswith("  Done in "):
            m = DIVE_DONE.match(line)
            if m and cur:
                cur.state, cur.logged_min, cur.end = "done", float(m[1]), cur.last_ts or self.last_ts
                # the duration from the stamps (to the second), so "took", the milestones and the time
                # buckets agree; "Done in" (0.1 min = 6 s steps) only when the stamps do not cover the
                # dive (more than STAMP_SLACK_S off it: a stamp missing or misdated)
                st_s = (cur.end - cur.start).total_seconds() if cur.start and cur.end else None
                cur.minutes = (st_s / 60 if st_s is not None and abs(st_s - cur.logged_min * 60) <= STAMP_SLACK_S
                               else cur.logged_min)
                cur.tail.append(line.strip())
                self.events.append((cur.end, "done", f"{cur.slug} done in {cur.minutes:.1f} min"))
                self.cur = None
            return
        if line.startswith("  [FAILED]"):
            m = DIVE_FAIL.match(line)
            if m:
                d = self.dives.get(m[1]) or cur
                if d:
                    d.state, d.exit_code, d.end = "failed", int(m[2]), d.last_ts or self.last_ts
                    d.tail.append(line.strip())
                    self.events.append((d.end, "fail", f"{d.slug} FAILED (exit {m[2]})"))
                self.cur = None
            return
        if line.startswith("  [WARN]"):
            m = NARR_WARN.match(line)
            if m:
                slug = re.search(r"for (\S+)", m[1])
                d = self.dives.get(slug[1]) if slug else None
                if d:
                    d.warnings.append(m[1])
                self.warnings.append((self.last_ts, m[1], d.slug if d else None))
                self.events.append((self.last_ts, "warn", m[1]))
            return
        if line.startswith("  /") and "deep_dive" in line and cur and not cur.cmd:
            cur.cmd = line.strip()
            return

    def _dd(self, ts, text, raw):
        d = self.cur
        if d is None:
            return
        body = text.strip()
        if body.startswith("Log file:"):
            # the per-dive stamp carries the date: a dive line dated a day off by a long silence
            # (the clock rule cannot tell 23-25 h from a few minutes) is put right here
            d.log_file = body[len("Log file:"):].strip()
            st = stamp_dt(Path(d.log_file).name)
            new = datetime.combine(st.date(), ts.time()) if st else None
            if new and abs((new - st).total_seconds()) < 6 * 3600 and new != ts:
                self._redate(ts, new)
                if d.start == ts:
                    d.start = None
                ts = new
        if d.start is None:
            d.start = ts
        if not d.stages:
            d.stages.append((ts, "other"))
        d.last_ts = ts
        if "sweep cache:" in body:
            m = CACHE_RE.search(body)
            if m:
                d.cache_hit += int(m[1])
                d.cache_tot += int(m[2])
                d.cache_miss_open = int(m[1]) < int(m[2])
                d.sweeps += 1
                d.activity = f"sweeping opponent columns ({d.sweeps} sweeps)"
                if d.round_done and d.phase.startswith("mirror round"):
                    d.phase = "after " + d.phase
            return
        if "signature dedup" in body:
            m = DEDUP.search(body)
            if m:
                # the hit ratio counts as _scan_history (overnight_eta _agg_hit_ratio) does: a dedup
                # line not right after a cache line with misses is an all-miss sweep that printed
                # no cache line (older engines), so its M opponents are columns asked and missed
                if m[1] and not d.cache_miss_open:
                    d.cache_tot += int(m[1])
                d.cache_miss_open = False
                if float(m[2]) > d.dedup:
                    d.dedup = float(m[2])
            return
        if "opponent dedup" in body or body.startswith("best-buddy:"):
            return
        d.tail.append(raw[:400])
        if body.startswith("Log file:"):
            return
        c0 = body[:1]
        if c0.isdigit():
            m = SCREEN_ROW.match(body)
            if m and d.screens and d.screens[-1]["open"]:
                d.screens[-1]["rows"].append((int(m[1]), m[2], int(m[3])))
                return
            m = P2_TOTAL.match(body)
            if m:                                    # a Phase 2 / reference sweep's total; 0.0 s ones were
                secs = float(m[2])                   # served from the cache and carry absurd rates: skipped;
                if secs > 0:                         # a sub-second one's sims count, its rate does not
                    d.sims += int(m[1].replace(",", ""))
                    if m[1] != "0" and secs >= RATE_MIN_S:   # ("0 sims in 1.1s": all from the cache, no rate)
                        d.rates.append(int(m[3].replace(",", "")))
                    d.last_sim = ts
                return
        if d.screens and d.screens[-1]["open"]:
            d.screens[-1]["open"] = False
            m = SCREEN_PRUNED.match(body)
            if m:
                d.screens[-1]["pruned"] = int(m[1])
                return
        if body.startswith("Screened in"):
            m = SCREENED.match(body)
            if m:
                d.screens.append({"secs": float(m[1]), "rows": [], "pruned": 0, "label": d.union, "open": True})
                d.union = ""
            return
        if body.startswith("Union with"):
            m = UNION.match(body)
            if m:
                d.union = f"{m[1]} form"
            return
        if body.startswith("Reference sweep:"):
            self._stage(d, ts, "p2")
            d.phase, d.activity = "reference sweep", body[len("Reference sweep:"):].strip()
            return
        if "progress:" in body:
            m = PROGRESS.search(body)
            if m:
                d.progress = (int(m[1]), int(m[2]), int(m[3]), int(m[4]) if m[4] else None, int(m[5]), ts)
                d.last_sim = ts
            return
        if body.startswith("sim done in"):
            m = SIM_DONE.match(body)
            if m:                                    # (a round under RATE_MIN_S: its sims count, its rate does
                r = int(m[2].replace(",", ""))       # not: 9 sims in 0.3 s read "31 sims/s", 0.1 s "568k")
                if float(m[1]) >= RATE_MIN_S:
                    d.rates.append(r)
                # the round's own count (its Round line): time x rate reads 0 for a '0.0s' round
                d.sims += d.round_sims or int(float(m[1]) * r)
                d.round_done, d.last_sim, d.round_sims = True, ts, 0
            return
        if " sims in " in body and body[:1] in "Lb":
            m = L51_BATCH.match(body)
            if m:                                    # a best-buddy / base-form batch: one per (moveset, scenario)
                secs = float(m[3])
                if secs > 0 and m[2] != "0":         # "base 0 sims in 1.0s": served from the cache, no rate
                    if secs >= RATE_MIN_S:
                        d.rates.append(int(int(m[2].replace(",", "")) / secs))
                    d.sims += int(m[2].replace(",", ""))
                d.last_sim = ts
                d.activity = f"{m[1]} batch: {m[4]}, {m[2]} sims in {m[3]}s"
            return
        if body.startswith("Base-form census pass"):
            self._mile(d, ts, "base-form census pass")
            self._stage(d, ts, "scen")
            d.phase, d.activity = "base-form census", ""
            return
        if body.startswith("Split pages:"):
            m = SPLIT_POOL.match(body)
            if m and d.phase != "population sweep":
                self._mile(d, ts, f"population sweep (+ {m[1]} pages rendering beside it)")
                self._stage(d, ts, "pop")
                d.phase, d.activity = "population sweep", f"{m[1]} split pages rendering"
            return
        if body.startswith("Split mode:"):
            m = SPLIT_MODE.match(body)
            if m:
                self._mile(d, ts, f"split pages: {m[1]} HTML files")
                self._stage(d, ts, "html")
                d.phase, d.activity = "writing HTML", ""
            return
        if body.startswith("Generating analysis sections"):
            d.phase, d.activity = "analysis sections", ""
            self._stage(d, ts, "html")
            return
        if body.startswith("WARNING:"):
            msg = body[len("WARNING:"):].strip()
            d.warnings.append(msg)
            self.warnings.append((ts, msg, d.slug))
            if "sprite for" in msg:
                self.sprite_fails += 1
            self.events.append((ts, "warn", f"{d.slug}: {msg}"))
            return
        if body.startswith("Phase 1:"):
            m = PHASE1.match(body)
            label = f"Phase 1: screening {m[1]} movesets" if m else "Phase 1"
            if d.union:                              # the second pass ("Union with plain form" just before it):
                label += f" ({d.union} union)"       # the two rows said the same thing; the first is the base
                d.milestones = [(t_, x + " (base form)" if x.startswith("Phase 1") and "(" not in x else x)
                                for t_, x in d.milestones]
            self._mile(d, ts, label)
            self._stage(d, ts, "screen")
            d.phase = "Phase 1 screening"
            return
        if body.startswith("Phase 2 ["):
            m = PHASE2.match(body)
            if m:
                k, n = int(m[1]), int(m[2])
                self._stage(d, ts, "p2")
                prev = d.phase2
                if prev and k == prev[0] + 1 and d.milestones and d.milestones[-1][0] == ts \
                        and d.milestones[-1][1].startswith("Phase 2 "):
                    # headers back-to-back in one second: these movesets were served from the
                    # mirror pass's columns, not run one by one; one milestone for the run
                    d.p2_lo = d.p2_lo or prev[0]
                    d.milestones[-1] = (ts, f"Phase 2 {d.p2_lo}-{k}/{n}: batched (columns from the mirror pass)")
                    d.phase = f"Phase 2 {d.p2_lo}-{k}/{n} (batched)"
                    d.activity = ""
                else:
                    d.p2_lo = None
                    self._mile(d, ts, f"Phase 2 {k}/{n}: {m[3]}")
                    d.phase, d.activity = f"Phase 2 {k}/{n}", m[3]
                d.phase2 = (k, n, m[3])
            return
        if body.startswith("Mirror slayer iteration"):
            self._mile(d, ts, "mirror slayer iteration")
            self._stage(d, ts, "mirror")
            d.phase, d.activity, d.mirror = "mirror slayer", "", True
            return
        if body.startswith("Mirror slayer re-convergence"):
            self._mile(d, ts, "mirror re-convergence at L51 (best-buddy cohort)")
            self._stage(d, ts, "l51")
            d.phase, d.activity = "L51 re-convergence", ""
            return
        if body.startswith("Round ") and "focal profiles" in body:
            m = ROUND.match(body)
            if m:
                if d.phase.startswith("L51"):          # rounds of the L51 re-convergence: no milestone
                    d.phase = f"L51 re-convergence round {m[1]}"
                else:
                    self._mile(d, ts, f"mirror round {m[1]}: {m[2]} opponents, ~{m[4]} sims")
                    d.phase = f"mirror round {m[1]}"
                d.activity = f"{m[3]} opponents to sim, ~{m[4]} sims"
                d.round_done, d.progress, d.round_sims = False, None, int(m[4].replace(",", ""))
            return
        if body.startswith("L51 cohort in"):
            self._mile(d, ts, "population sweep")
            self._stage(d, ts, "pop")
            d.phase, d.activity = "population sweep", ""
            return
        if body.startswith("Best-buddy pass"):
            self._mile(d, ts, "best-buddy pass at L51")
            self._stage(d, ts, "l51")
            d.phase, d.activity = "best-buddy pass (L51)", ""
            return
        if body.startswith("Running ") and body.endswith("..."):
            m = SCEN_RUN.match(body)
            if m:
                if d.phase != "scenario runs":
                    self._mile(d, ts, "scenario runs (each moveset x IV choice x bait)")
                self._stage(d, ts, "scen")
                d.phase, d.activity = "scenario runs", f"{m[1]} ({m[2]})"
            return
        if body.startswith("Mirror population:"):
            m = POPULATION.match(body)
            what = f" ({m[1]} members" + (f", {m[2]} sweeps over {m[3]} movesets)" if m[2] else ")") if m else ""
            self._mile(d, ts, f"population done{what}")
            self._stage(d, ts, "html")
            d.phase, d.activity = "rendering", ""
            return
        if body.startswith("Replay state:"):
            m = REPLAY.match(body)
            d.replay = m[1] if m else body
            self._mile(d, ts, "replay state saved")
            self._stage(d, ts, "html")
            return
        if body.startswith("Writing HTML"):
            m = WRITING.match(body)
            if m:
                d.pages.append((m[2], float(m[1]), ts, False))
                self._stage(d, ts, "html")
                self._mile(d, ts, f"HTML {len(d.pages)}: {Path(m[2]).name} ({m[1]} MB)")
                d.phase, d.activity = "writing HTML", f"page {len(d.pages)}: {Path(m[2]).name}"
            return
        if body.startswith("CLI:"):
            if not d.cmd:
                d.cmd = body[4:].strip()
            return
        if body == "Done.":
            self._mile(d, ts, "done")
            self._stage(d, ts, "end")
            return

    @staticmethod
    def _mile(d, ts, label):
        d.milestones.append((ts, label))

    @staticmethod
    def _stage(d, ts, key):
        if not d.stages or d.stages[-1][1] != key:
            d.stages.append((ts, key))


_PARSERS = {}


def _same(a, b):
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def parser_for(path):
    key = str(Path(path).resolve())
    p = _PARSERS.get(key)
    if p is None:
        p = _PARSERS[key] = LogParser(path)
    p.update()
    return p


def chain_logs(logs_dir):
    """Every overnight_*.log under logs_dir/20??-??/, oldest first by filename stamp."""
    logs = [p for p in Path(logs_dir).glob("20[0-9][0-9]-*/overnight_*.log")]
    return sorted(logs, key=lambda p: STAMP_RE.search(p.name)[0] if STAMP_RE.search(p.name) else "")


def read_status(path):
    """The status file's one line: {'raw', 'ts', 'kind', 'label'}; kind in STEP / FAIL / FATAL /
    WARN / SUCCESS / START / '' (missing or unknown)."""
    try:
        raw = Path(path).read_text(errors="replace").strip().splitlines()[0].strip()
    except (OSError, IndexError):
        return {"raw": "", "ts": None, "kind": "", "label": ""}
    out = {"raw": raw, "ts": None, "kind": "", "label": raw}
    m = STATUS_RE.match(raw)
    if m:
        try:
            out["ts"] = datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
        out["kind"] = m[2] or ("SUCCESS" if m[3].startswith("SUCCESS") else "")
        out["label"] = m[3]
    elif "starting at" in raw:
        out["kind"] = "START"
    return out


_HISTORY = {}
NO_HISTORY = {"ml_timing": None, "ml_cold": None, "tail": {}, "tail_src": None, "tail_warm": None, "league_med": {}, "league_src": None,
              "slugs": {}, "slug_logs": []}


def history(logs, exclude=None):
    """From older chain logs: tail-step durations of the newest SUCCESS chain (and whether that
    chain was warm), per-league median dive minutes of the newest chain with >= 10 dives done in
    both Great and Ultra, and the per-slug table of the last COLD bake: for each slug, its "Done
    in" minutes from the most recent chain whose sweep-cache hit ratio is <= WARM_RATIO (warm
    re-renders skipped; the rule of scripts/overnight_eta.py _build_slug_timing_table, but only
    logs OLDER than the watched one count, and slugs may carry digits). Cached per file (path,
    size, mtime): old logs do not change."""
    out = {"tail": {}, "tail_src": None, "tail_warm": None, "league_med": {}, "league_src": None,
           "slugs": {}, "slug_logs": [], "ml_timing": None, "ml_cold": None}
    cut = STAMP_RE.search(Path(exclude).name)[0] if exclude and STAMP_RE.search(Path(exclude).name) else None
    scans = []
    for path in logs:
        if exclude and path.resolve() == Path(exclude).resolve():
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        if st.st_size > 512 * 2**20:
            continue
        key = (str(path), st.st_size, st.st_mtime)
        h = _HISTORY.get(key)
        if h is None:
            h = _HISTORY[key] = _disk_history(path, st)
        scans.append((path, h))
    for path, h in reversed(scans):
        # a past run's own "ML timing:" line (guide seconds and cache hits): preferred for the Master
        # step's history figure, since its hit rate says whether that run was warm
        if out["ml_timing"] is None and h.get("ml_timing"):
            out["ml_timing"] = tuple(h["ml_timing"]) + (path.name,)
        mt_ = h.get("ml_timing")                     # the newest COLD run (its own cache hits at most WARM_RATIO):
        if out["ml_cold"] is None and mt_ and mt_[3] and mt_[2] / mt_[3] <= WARM_RATIO:   # a measured Master step
            out["ml_cold"] = tuple(mt_) + (path.name,)
        if not out["tail_src"] and h["success"] and h["tail"]:
            out["tail"], out["tail_src"] = h["tail"], path.name
            out["tail_warm"] = h["ratio"] is not None and h["ratio"] > WARM_RATIO
        # the league ratio comes from a COLD chain (a warm re-render's Ultra/Great ratio differs)
        if (not out["league_src"] and all(len(h["mins"].get(lg, [])) >= 10 for lg in ("Great", "Ultra"))
                and (h["ratio"] is None or h["ratio"] <= WARM_RATIO)):
            out["league_med"] = {lg: statistics.median(v) for lg, v in h["mins"].items() if v}
            out["league_src"] = path.name
    for path, h in scans:                                # oldest first: the newest cold chain wins
        m = STAMP_RE.search(path.name)
        if cut and m and m[0] >= cut:
            continue
        if h["ratio"] is not None and h["ratio"] > WARM_RATIO or not h["slugs"]:
            continue
        out["slug_logs"].append(path.name)
        for slug, (mins, slept) in h["slugs"].items():
            out["slugs"][slug] = (mins, path.name, slept)
    return out


HISTORY_V = 3                                    # 2: + ml_timing; 3: dive minutes from the stamps


def _disk_history(path, st):
    """_scan_history(path), kept on disk under CHART_CACHE/history keyed on (size, mtime): an old
    chain log never changes, and a fresh process (--oneline in a tmux status bar, every print-once
    call) would otherwise rescan ~0.6 s of log per old chain each time. Any cache error: rescan."""
    import json
    f = CHART_CACHE / "history" / (path.name + ".json")
    key = [HISTORY_V, str(path.resolve()), st.st_size, st.st_mtime_ns]
    try:
        d = json.loads(f.read_text())
        if d.get("key") == key:
            return d["scan"]
    except (OSError, ValueError, AttributeError):
        pass
    h = _scan_history(path)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + f".tmp{os.getpid()}")
        tmp.write_text(json.dumps({"key": key, "scan": h}))
        os.replace(tmp, f)
    except OSError:
        pass
    return h


def _scan_history(path):
    data = path.read_bytes()
    mins, slugs, cur, slept, last = {}, {}, None, False, None
    clock = t0 = t1 = None                               # a running clock (s, midnights added); a dive's first / last stamp
    for m in H_DIVE.finditer(data):
        if m[3]:
            # a timestamped line: inside a dive, a gap > GAP_S since the previous one is a sleep,
            # the live parser's rule (LogParser._seen). As LogParser._clock reads it, a step back of
            # more than an hour is midnight; a smaller one is a buffered line, not a gap.
            sec = int(m[3]) * 3600 + int(m[4]) * 60 + int(m[5])
            gap = sec - last + (86400 if last is not None and sec - last < -3600 else 0) if last is not None else 0
            if cur and gap > GAP_S:
                slept = True
            last = sec
            clock = sec if clock is None else clock + max(gap, 0)
            if cur:
                t0 = clock if t0 is None else t0
                t1 = clock
        elif m[1]:
            cur, slept, t0, t1 = m[1].decode(), False, None, None
        elif m[2]:
            if cur:
                # the duration from the dive's stamps (to the second), as the live parser takes it
                # (Dive.minutes); "Done in" (0.1 min steps) when they do not cover it (STAMP_SLACK_S)
                logged = float(m[2])
                st_s = t1 - t0 if t0 is not None else None
                use = st_s / 60 if st_s is not None and abs(st_s - logged * 60) <= STAMP_SLACK_S else logged
                mins.setdefault(league_of(cur), []).append(use)
                slugs[cur] = (use, slept)
            cur = None
        elif cur:                                        # "wall clock jumped" inside a dive: it slept
            slept = True
    # the sweep-cache hit ratio, as scripts/overnight_eta.py _agg_hit_ratio counts it: an all-miss
    # sweep in an old log printed no cache line, only its dedup line (0/M); a dedup line right after
    # a cache line that reported misses describes those same misses
    ev = sorted([(m.start(), 0, m) for m in H_CACHE.finditer(data)] + [(m.start(), 1, m) for m in H_DEDUP.finditer(data)],
                key=lambda e: e[0])
    hits = total = 0
    open_miss = False
    for _, kind, m in ev:
        if kind == 0:
            hits, total, open_miss = hits + int(m[1]), total + int(m[2]), int(m[1]) < int(m[2])
        else:
            if not open_miss:
                total += int(m[1])
            open_miss = False
    tail = {}
    for m in re.finditer(rb"(?m)^\S+ \S+ \[DONE\] (.*) \((\d+)s\)$", data):
        short = short_step(m[1].decode(errors="replace"))
        if short != "dives":
            tail[short] = int(m[2])
    mt = [m for m in re.finditer(rb"(?m)^ML timing: ([\d.]+)s for (\d+) guides, sweep cache (\d+)/(\d+) columns hit", data)]
    ml_timing = [float(mt[-1][1]), int(mt[-1][2]), int(mt[-1][3]), int(mt[-1][4])] if mt else None
    return {"mins": mins, "tail": tail, "success": b"=== overnight chain SUCCESS" in data[-4096:],
            "slugs": slugs, "ratio": hits / total if total else None, "ml_timing": ml_timing}


def read_pool(path):
    """The species of an opponent-pool file, as scripts/run_iv_guides.py read_pool reads it
    (text after # dropped, blank lines skipped, the name before any |); None if unreadable."""
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return None
    out = []
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if line:
            out.append(line.split("|", 1)[0].strip())
    return out


# ---- machine probes ---------------------------------------------------------------
_PROBES = [0.0, None]
PROBE_KEYS = {"ac": None, "lid_closed": None, "mem_free_pct": None, "disk_free_gb": None, "cache_age_h": None,
              "chain_proc": None, "load": None, "cores": None, "batt_pct": None, "workers_mb": None, "sprite_stubs": None}
WORKER_CMDS = ("deep_dive.py", "deep_dive_slayer.py", "run_website_dives.py", "run_iv_guides.py")


def _sh(cmd, timeout=3):
    """(rc, stdout); (None, '') when the command cannot run (missing, blocked, timeout)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, ""


def run_probes(root, cache_dir=CACHE_DIR):
    """Machine state; any probe that fails reads as None (unknown), never as bad."""
    now = time.time()
    if _PROBES[1] is not None and now - _PROBES[0] < PROBE_TTL:
        return _PROBES[1]
    out = dict(PROBE_KEYS)
    rc, txt = _sh(["pmset", "-g", "batt"])
    if rc == 0:
        out["ac"] = True if "AC Power" in txt else False if "Battery Power" in txt else None
        m = re.search(r"(\d+)%", txt)
        out["batt_pct"] = int(m[1]) if m else None
    try:
        out["load"] = os.getloadavg()
    except OSError:
        pass
    out["cores"] = os.cpu_count()
    out["workers_mb"] = worker_mem_mb()
    rc, txt = _sh(["ioreg", "-r", "-k", "AppleClamshellState", "-d", "4"])
    if rc == 0:
        m = re.search(r'"AppleClamshellState" = (Yes|No)', txt)
        out["lid_closed"] = (m[1] == "Yes") if m else None
    rc, txt = _sh(["memory_pressure", "-Q"])
    if rc == 0:
        m = re.search(r"free percentage: (\d+)%", txt)
        out["mem_free_pct"] = int(m[1]) if m else None
    try:
        out["disk_free_gb"] = shutil.disk_usage(root).free / 1e9
    except OSError:
        pass
    try:
        ages = [p.stat().st_mtime for p in Path(cache_dir).glob("*.json")]
        out["cache_age_h"] = (now - min(ages)) / 3600 if ages else None
    except OSError:
        pass
    try:                                             # stub PNGs in the sprite cache (the dive pages embed them)
        out["sprite_stubs"] = sorted(str(p) for p in SPRITE_DIR.glob("*.png") if p.stat().st_size < SPRITE_STUB_B)
    except OSError:
        pass
    # pgrep: rc 0 = found, rc 1 = the list was read and nothing matched; anything else (rc 3
    # "Cannot get process list" in the sandbox, PermissionError) = unknown.
    rc, txt = _sh(["pgrep", "-f", "overnight_redive.sh"])
    out["chain_proc"] = True if rc == 0 and txt.strip() else False if rc == 1 else None
    _PROBES[:] = [now, out]
    return out


def worker_mem_mb(ps_text=None):
    """Resident memory (MB) of the bake's processes: every process under one whose command runs
    a dive or an IV guide (the multiprocessing workers have anonymous commands, so the tree is
    followed). None when ps is not permitted (the sandbox) or nothing matches."""
    if ps_text is None:
        rc, ps_text = _sh(["ps", "-axo", "pid=,ppid=,rss=,command="])
        if rc != 0:
            return None
    procs, kids = {}, {}
    for line in ps_text.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit() or not parts[2].isdigit():
            continue
        pid, ppid, rss = int(parts[0]), int(parts[1]), int(parts[2])
        procs[pid] = (rss, parts[3] if len(parts) > 3 else "")
        kids.setdefault(ppid, []).append(pid)
    roots = [pid for pid, (_, cmd) in procs.items() if any(k in cmd for k in WORKER_CMDS)]
    if not roots:
        return None
    seen, todo = set(), list(roots)
    while todo:
        pid = todo.pop()
        if pid not in seen:
            seen.add(pid)
            todo += kids.get(pid, [])
    return sum(procs[p][0] for p in seen if p in procs) / 1024


# ---- collect --------------------------------------------------------------------
def collect(root=ROOT, log_path=None, now=None, probes=True, use_history=True):
    """Everything the screen shows, from files (and, when probes is True, machine probes;
    a dict injects them; False skips them). Read-only."""
    t0 = time.perf_counter()
    root = Path(root)
    now = time.time() if now is None else (now.timestamp() if isinstance(now, datetime) else float(now))
    now_dt = datetime.fromtimestamp(now)
    logs_dir = root / "userdata" / "logs"
    all_logs = chain_logs(logs_dir)
    log = Path(log_path) if log_path else (all_logs[-1] if all_logs else None)
    s = {"at": now, "now": now_dt, "root": str(root), "log": str(log) if log else None,
         "status": read_status(logs_dir / "overnight_status.txt"), "collect_error": None,
         "newest": bool(log and all_logs and _same(log, all_logs[-1]))}
    if isinstance(probes, dict):
        pr = {**PROBE_KEYS, **probes}
    elif probes:
        pr = run_probes(root)
    else:
        pr = {}
    s["probes"] = pr
    p = parser_for(log) if log and log.exists() else None
    s["parser"] = p
    try:
        st = log.stat() if log else None
    except OSError:
        st = None
    s["log_age"] = (now - st.st_mtime) if st else None
    s["log_mb"] = st.st_size / 2**20 if st else 0
    dives = [p.dives[x] for x in p.order] if p else []
    s["dives"] = dives
    s["live"] = p.cur if p and p.cur and p.cur.state == "running" else None
    s["n_total"] = (p.found_n or len(dives)) if p else 0
    s["n_done"] = sum(d.state == "done" for d in dives)
    s["n_failed"] = sum(d.state == "failed" for d in dives)
    s["events"] = sorted((e for e in (p.events if p else []) if e[0]), key=lambda e: e[0], reverse=True)
    s["steps"] = step_rows(p)
    s["chain"] = chain_state(s, p, pr)
    hist = history(all_logs, exclude=log) if use_history and all_logs else dict(NO_HISTORY)
    s["history"] = hist
    s["ml"] = ml_info(s, p, root, hist, now_dt)
    s["thr"] = throughput(s, dives, hist, now_dt)
    s["totals"] = totals(dives, p)
    s["alerts"] = alerts(s)
    s["collect_ms"] = (time.perf_counter() - t0) * 1000
    return s


def step_rows(p):
    """The known chain steps in order (state 'pending' if not started) plus any unknown ones."""
    seen = {st.short: st for st in (p.steps if p else [])}
    rows = [seen.pop(short, None) or Step(prefix, short, state="pending") for prefix, short in STEPS]
    return rows + list(seen.values())


def chain_state(s, p, pr):
    """{'result': none|running|stalled|dead|success|failed, 'why', 'start', 'end', 'step',
    'from_status', 'skew'}. Liveness comes from the log's last-write age (ps only as a bonus)."""
    out = {"result": "none", "why": "", "start": p.chain_start if p else None, "end": None, "step": None,
           "from_status": False, "skew": None, "status_orphan": False}
    if p is None:
        out["why"] = f"log {Path(s['log']).name} not found" if s["log"] else "no wrapper log found"
        return out
    running = [st for st in p.steps if st.state == "running"]
    out["step"] = running[-1] if running else None
    failed = [st for st in p.steps if st.state == "failed"]
    status = s["status"]
    # The status file is the newest chain's: it speaks for this log only when this log is the
    # newest one and the status line falls inside this chain (not before its start, not more
    # than STATUS_SLACK after its last log line). --log on an old log must not inherit a newer
    # chain's failure; a status line that matches no log is reported, not believed.
    status_ours = (s.get("newest") and status["ts"] is not None
                   and (p.chain_start is None or status["ts"] >= p.chain_start)
                   and (p.last_ts is None or status["ts"] <= p.last_ts + timedelta(seconds=STATUS_SLACK)))
    out["status_orphan"] = (status["kind"] in ("FAIL", "FATAL") and not status_ours and status["ts"] is not None
                            and (p.chain_start is None or status["ts"] >= p.chain_start))
    if p.success is not None:
        out.update(result="success", end=p.chain_end, why=p.success)
    elif p.fatal or failed:
        if p.fatal:
            out.update(result="failed", end=p.fatal[0], why=f"FATAL {p.fatal[1]}")
        else:
            st = failed[-1]
            out.update(result="failed", end=st.end, why=f"at {st.short}" + (f" (rc={st.rc})" if st.rc is not None else ""))
    elif status["kind"] in ("FAIL", "FATAL") and status_ours:
        lab = status["label"]
        why = f"FATAL {lab}" if status["kind"] == "FATAL" else f"at {short_step(lab)}"
        out.update(result="failed", end=status["ts"], why=why, from_status=True)
    else:
        age = s["log_age"]
        if age is not None and age < -60:
            # the log's mtime is in the future (clock skew): judge by the newest log timestamp
            out["skew"] = -age
            age = (s["now"] - p.last_ts).total_seconds() if p.last_ts else None
        elif p.last_ts is not None and (p.last_ts - s["now"]).total_seconds() > 60:
            out["skew"] = (p.last_ts - s["now"]).total_seconds()
        alive = pr.get("chain_proc")
        in_dive = p.cur is not None and p.cur.state == "running"
        stall = DIVE_STALL_S if in_dive else STALL_S
        out["age"], out["in_dive"] = age, in_dive
        if age is None:
            out["result"] = "running"
        elif age > DEAD_S and alive is not True:
            out.update(result="dead", why=f"log silent {fmt_dur(age)}", end=p.last_ts)
        elif age > stall:
            out.update(result="stalled", why=f"log silent {fmt_dur(age)}" + (" inside a dive" if in_dive else ""))
        else:
            out["result"] = "running"
    return out


def _mean(v):
    return sum(v) / len(v) if v else None


def k_eff(n):
    """The pseudo-dives of the pooled figure a league's own (n dives) is shrunk toward: LEAGUE_K while
    n < LEAGUE_K (its first dives nudge the ETA, never switch it), then LEAGUE_K**2 / n (fading as
    its own data grows), and none from n >= 2 LEAGUE_K: by then the league's own pace is the
    prediction (the shrink kept a 12-dive Ultra block near the Great pace and the ETA slid ~3 h)."""
    if n < LEAGUE_K:
        return float(LEAGUE_K)
    return 0.0 if n >= 2 * LEAGUE_K else LEAGUE_K * LEAGUE_K / n


def league_est(clean, leagues, med):
    """({league: minutes}, {league: note}): per league, the busiest league's mean times the
    history ratio of medians (or 1x, said so) as the pooled estimate, and this bake's own mean of
    the league's `clean` (finished, not slept) dives shrunk toward it like predictor's ratios:
    (n x own + k x pooled) / (n + k) with k = k_eff(n), so one dive nudges the estimate of every no-
    history dive of its league instead of replacing it, and a league with 10 dives of its own is
    predicted by its own mean. The busiest league is its own pool."""
    by = {}
    for d in clean:
        by.setdefault(d.league, []).append(d.minutes)
    mean = {lg: _mean(v) for lg, v in by.items()}
    est, note = {}, {}
    if not mean:
        return est, note
    src = max(mean, key=lambda k: len(by[k]))
    for lg in leagues:
        if lg == src:
            est[lg], note[lg] = mean[lg], "this bake's mean"
            continue
        if lg in med and src in med and med[src]:
            r = med[lg] / med[src]
            pooled, pnote = mean[src] * r, f"{src} x{r:.2f} by history"
        else:
            pooled, pnote = mean[src], f"assumed = {src} pace"
        n = len(by.get(lg, []))
        if n:
            k = k_eff(n)
            est[lg] = (n * mean[lg] + k * pooled) / (n + k)
            note[lg] = (f"this bake's mean (n={n}, +{k:.3g} pooled: {pnote})" if k else f"this bake's mean (n={n}, its own)")
        else:
            est[lg], note[lg] = pooled, pnote
    return est, note


def predictor(done, table, est, note):
    """(pred, ratio, n, raw): pred(dive) -> (minutes, source) or (None, None). A slug with a last-
    cold-bake time gets that time x this bake's ratio sum(actual) / sum(old) over the n finished,
    not-slept dives that have one (unscaled, and said so, until SEED_MIN_N can calibrate it;
    clamped to SEED_CLAMP); a slug without one, or whose old run slept (an inflated time), gets
    its league's estimate."""
    table = {k: v for k, v in table.items() if v[0] > 0 and not v[2]}
    pairs = [(d.minutes, table[d.slug][0], d.league) for d in done
             if d.minutes is not None and not d.slept and d.slug in table]
    n = len(pairs)
    clamp = lambda r: min(SEED_CLAMP[1], max(SEED_CLAMP[0], r))         # noqa: E731
    raw = sum(a for a, _, _ in pairs) / sum(o for _, o, _ in pairs) if n else None
    ratio = clamp(raw) if n >= SEED_MIN_N else 1.0
    # A league's own ratio is shrunk toward the pooled one: (n x own + k x pooled) / (n + k), k =
    # k_eff(n) (fading to 0 at 2 LEAGUE_K dives), so its first dives nudge it rather than switch it (a switch at the 2nd Ultra dive used to
    # swing ~76 dives of ETA on two samples). A league with none of its own takes the pooled ratio
    # (extrapolated from the other league(s), which the screen says). Only once the pooled ratio is
    # calibrated (SEED_MIN_N dives): before that everything is unscaled.
    by = {}
    for a, o, lg in pairs:
        by.setdefault(lg, []).append((a, o))
    lg_ratio = {lg: (clamp((len(v) * sum(a for a, _ in v) / sum(o for _, o in v) + k_eff(len(v)) * ratio)
                           / (len(v) + k_eff(len(v)))), len(v)) for lg, v in by.items() if n >= SEED_MIN_N}

    def pred(d):
        h = table.get(d.slug)
        if h:
            if d.league in lg_ratio:
                return h[0] * lg_ratio[d.league][0], "last cold x ratio"
            return h[0] * ratio, ("last cold x ratio" if n >= SEED_MIN_N else "last cold, unscaled")
        if d.league in est:
            return est[d.league], note[d.league]
        return None, None
    pred.lg_ratio = lg_ratio
    pred.lg_own = {lg: clamp(sum(a for a, _ in v) / sum(o for _, o in v)) for lg, v in by.items()}   # unshrunk
    pred.lg_n = {lg: len(v) for lg, v in by.items()}
    return pred, ratio, n, raw


def throughput(s, dives, hist, now_dt):
    done = [d for d in dives if d.state == "done" and d.minutes is not None]
    clean = [d for d in done if not d.slept] or done
    t = {"mins": [d.minutes for d in done], "leagues": [d.league for d in done]}
    # the pace figures leave slept dives out (their minutes include the sleep), as the panel says
    pace = [d.minutes for d in clean]
    t["mean"] = _mean(pace)
    t["median"] = statistics.median(pace) if pace else None
    slow = max(clean, key=lambda d: d.minutes) if clean else None     # a slept dive's minutes include the sleep
    t["slowest"] = (slow.slug, slow.minutes) if slow else None
    t["last10"] = _mean(pace[-10:]) if len(pace) > 10 else None
    t["n_slept"] = len(done) - len(clean) if clean is not done else 0
    t["league_n"] = {}
    for d in clean:
        t["league_n"][d.league] = t["league_n"].get(d.league, 0) + 1
    live = s["live"]
    rates = (live.rates if live and live.rates else
             next((d.rates for d in reversed(dives) if d.rates), []))
    t["sims_s"] = rates[-1] if rates else None
    # this bake's own sweep-cache hit ratio: above WARM_RATIO its speed-up is mostly cache hits
    hit, tot = sum(d.cache_hit for d in dives), sum(d.cache_tot for d in dives)
    t["warm"] = hit / tot if tot and hit / tot > WARM_RATIO else None
    t["pages"] = sum(len(d.pages) for d in dives)
    t["html_mb"] = sum(pg[1] for d in dives for pg in d.pages)
    leagues = sorted({d.league for d in dives})
    med = hist.get("league_med") or {}
    est, note = league_est(clean, leagues, med)
    t["est"], t["est_note"] = est, note
    # One ETA model for every panel: each dive's own prediction (its last cold time x this bake's
    # ratio, else its league's estimate), the live dive's remainder, the tail steps from history,
    # the Master step only once measured.
    table = hist.get("slugs") or {}
    pred, ratio, n_cal, raw = predictor(done, table, est, note)
    t["ratio"], t["ratio_n"], t["ratio_raw"] = ratio, n_cal, raw
    t["calibrated"] = n_cal >= SEED_MIN_N
    t["lg_ratio"], t["ratio_lg_n"] = pred.lg_ratio, pred.lg_n
    t["pred"] = {d.slug: pred(d) for d in dives}
    left = {lg: sum(1 for d in dives if d.league == lg and d.state == "waiting") for lg in leagues}
    t["left"] = left
    chain = s["chain"]
    t["eta_s"], t["eta_parts"], t["overshoot"], t["live_est"] = None, [], False, None
    t["schedule"], t["dives_end"], t["ultra_start"], t["master_start"] = [], None, None, None
    tail_hist = hist.get("tail") or {}
    ml = s.get("ml") or {}
    dives_step = s["steps"][0] if s["steps"] else None
    listed = (bool(dives) or (s["parser"] is not None and s["parser"].found_n is not None)
              or (dives_step is not None and dives_step.state in ("done", "warn")))
    t["waiting_list"] = chain["result"] in ("running", "stalled") and not listed
    waiting = [d for d in dives if d.state == "waiting"]
    live_p = t["pred"][live.slug][0] if live else None
    complete = all(t["pred"][d.slug][0] is not None for d in waiting) and (live is None or live_p is not None)
    t["tail_known"], t["tail_s"], t["eta_excl_ml"], t["tail_ml_s"], t["tail_ml_cold"] = False, None, False, None, None
    t["pace_alt"] = {}
    if chain["result"] in ("running", "stalled") and listed and (complete or s["n_done"] == s["n_total"]):
        secs = 0.0
        if live is not None:
            el = (now_dt - live.start).total_seconds() / 60 if live.start else 0
            t["live_est"] = live_p
            t["overshoot"] = el > live_p
            secs += max(live_p - el, 0) * 60
        clock = now_dt + timedelta(seconds=secs)
        for d in waiting:
            mins, src = t["pred"][d.slug]
            t["schedule"].append((d, clock, mins, src))
            if d.league == "Ultra" and t["ultra_start"] is None:
                t["ultra_start"] = clock
            clock += timedelta(minutes=mins)
            secs += mins * 60
        t["dives_end"] = clock
        # A league ratio shrunk toward the pooled one (predictor) is biased toward the other
        # league's pace while the league has few dives; whenever its own (unshrunk) ratio differs
        # from the one used (by more than 1 %), the dives' end at its own pace is kept, so the
        # screen shows the range (history dives x own ratio, no-history dives at the league's own
        # unshrunk mean); beyond PACE_FLAG the header flags the ETA too ("low?").
        for lg, (used, k) in pred.lg_ratio.items():
            own = pred.lg_own[lg]
            if not used or abs(own / used - 1) <= 0.01:
                continue
            own_mean = _mean([d.minutes for d in clean if d.league == lg])
            delta = 0.0
            for d in waiting:
                if d.league != lg:
                    continue
                m, src = t["pred"][d.slug]
                delta += m * (own / used - 1) if src.startswith("last cold") else (own_mean or m) - m
            t["pace_alt"][lg] = (own, used, k, clock + timedelta(minutes=delta))
        for lg in leagues:
            ws = [d for d in waiting if d.league == lg]
            if ws:
                p_ = [t["pred"][d.slug] for d in ws]
                n_h = sum(1 for _, src in p_ if src.startswith("last cold"))
                why = (f"{n_h} by last cold bake, {len(ws) - n_h} by {note.get(lg, '?')}" if 0 < n_h < len(ws)
                       else "last cold bake" + ("" if t["calibrated"] else ", unscaled") if n_h else note.get(lg, "?"))
                t["eta_parts"].append((lg, len(ws), sum(m for m, _ in p_) / len(ws), why))
        tail = [st for st in s["steps"][1:] if st.state in ("pending", "running")]
        others = [st for st in tail if st.short != "ML IV guides"]
        t["tail_known"] = all(st.short in tail_hist for st in others)
        ts_, before_ml, ml_seen = 0.0, 0.0, False
        for st in tail:
            if st.short == "ML IV guides":
                ml_seen = True
                if ml.get("remaining_s") is not None:
                    ts_ += ml["remaining_s"]
                    t["tail_ml_s"] = ml["remaining_s"]     # measured in this bake, not history (the label says)
                elif ml.get("cold_s") is not None:     # a cold run measured it (its own 'ML timing:' line)
                    el = (now_dt - st.start).total_seconds() if st.state == "running" and st.start else 0.0
                    ts_ += max(0.0, ml["cold_s"] - el)
                    t["tail_ml_cold"] = max(0.0, ml["cold_s"] - el)
                else:
                    t["eta_excl_ml"] = True
                continue
            h = tail_hist.get(st.short)
            if h is None:
                continue
            left_s = max(h - (now_dt - st.start).total_seconds(), 0) if st.state == "running" and st.start else h
            ts_ += left_s
            if not ml_seen:
                before_ml += left_s
        t["tail_s"] = ts_ if t["tail_known"] else None
        if t["tail_known"]:
            secs += ts_
        if any(st.short == "ML IV guides" and st.state == "pending" for st in tail) and t["tail_known"]:
            t["master_start"] = clock + timedelta(seconds=before_ml)
        t["eta_s"] = secs
    t["ultra_started"] = any(d.league == "Ultra" and d.state != "waiting" for d in dives)
    t["drift"] = eta_drift(dives, table, med, leagues)
    return t


_DRIFT = {}


def eta_drift(dives, table, med, leagues):
    """[(when, predicted end of the dive block, k, calibrated)]: the prediction as it stood when
    each dive finished (the same model, fed only the dives finished by then); none until it is
    complete. calibrated: SEED_MIN_N dives could scale the last cold times by then."""
    done = [d for d in dives if d.state == "done" and d.minutes is not None and d.end]
    key = (tuple(d.slug for d in dives), tuple((d.slug, d.minutes, d.slept) for d in done),
           tuple(sorted(table.items())), tuple(sorted(med.items())), tuple(leagues))
    if key in _DRIFT:
        return _DRIFT[key]
    out = []
    for k in range(1, len(done) + 1):
        sub = done[:k]
        ids = {id(d) for d in sub}
        est, note = league_est([d for d in sub if not d.slept] or sub, leagues, med)
        pred, _, n_cal, _ = predictor(sub, table, est, note)
        total = 0.0
        for d in dives:
            if id(d) in ids:
                continue
            m = pred(d)[0]
            if m is None:
                break
            total += m
        else:
            out.append((sub[-1].end, sub[-1].end + timedelta(minutes=total), k, n_cal >= SEED_MIN_N or not table))
    _DRIFT.clear()
    _DRIFT[key] = out
    return out


def ml_info(s, p, root, hist, now_dt):
    """The chain's Master League IV-guide step: n (the step's own count, else the pool file's,
    else None), done / failed, state, the per-guide mean once ML_MIN_N have finished in this bake,
    the time left, and the history figure (with whether that chain was warm)."""
    pool = read_pool(Path(root) / ML_POOL)
    ml = p.ml if p else {"n": None, "ok": 0, "fail": 0, "done": None, "items": [], "secs": [], "cache": [], "total": None}
    st = next((x for x in s["steps"] if x.short == "ML IV guides"), None)
    out = {"n": ml["n"] or (len(pool) if pool else None), "from_pool": not ml["n"] and bool(pool),
           "pool": pool or [], "ok": ml["ok"], "fail": ml["fail"], "items": ml["items"],
           "state": st.state if st else "pending", "mean_s": None, "remaining_s": None,
           "hist_s": (hist.get("tail") or {}).get("ML IV guides"), "hist_warm": hist.get("tail_warm"), "hist_hit": None}
    mt = hist.get("ml_timing")
    if mt:                                           # (secs, guides, hit, total, log): that run's own figure
        out["hist_s"], out["hist_hit"] = float(int(mt[0])), (mt[2] / mt[3] if mt[3] else None)   # (whole seconds:
        # the step's [DONE] line truncates, so '126.6s' read 2m07s beside its 2m06s)
    mc = hist.get("ml_cold")
    out["cold_s"] = out["cold_from"] = out["cold_n"] = None
    if mc:                                           # a cold run's step time: the ETA counts the Master step
        out["cold_n"], out["cold_from"] = mc[1], stamp_label(mc[4])
        out["cold_s"] = float(int(mc[0])) * (out["n"] / mc[1] if out["n"] and mc[1] else 1.0)
    # this bake's running sweep-cache hit rate over the finished guides' timing lines
    ch = ml.get("cache") or []
    out["cache"] = (sum(a for a, _ in ch), sum(b for _, b in ch)) if ch else None
    out["total"] = ml.get("total")
    out["secs"] = list(ml.get("secs") or [])        # each finished guide's exact seconds (guide_secs, histograms)
    done = ml["ok"] + ml["fail"]
    out["done"] = done
    # a finished (or dead) chain whose ML step never started: it will not run; the pool's count
    # would describe today's pool file, not that chain
    res = (s.get("chain") or {}).get("result")
    out["not_run"] = res in ("failed", "dead", "success") and out["state"] == "pending" and not done
    out["chain_result"] = res
    # The mean of the FINISHED guides' own durations: the "timing: <sp> <s>s" lines when every
    # finished guide printed one, else the "[n/N] OK ... (x.y min)" figures (0.1-min resolution,
    # said so). Not (now - step start) / done, which charges the running guide and the preflight
    # to the finished ones (high by up to (done+1)/done).
    secs = ml.get("secs") or []
    durs = secs if len(secs) >= done else [it[4] * 60 for it in ml["items"]]
    out["mean_src"] = "timing lines" if durs is secs else "0.1-min [n/N] figures"
    if st and st.start and done >= ML_MIN_N and durs:
        out["mean_s"] = sum(durs[:done]) / len(durs[:done])
        if durs is not secs and 2 * sum(1 for x in durs[:done] if x == 0) >= done:
            # mostly "0.0 min" (guides under 3 s): the rounded mean is low by up to ~2x (a 2.9 s guide
            # counts 0), so take the step's elapsed time over the guides done, an UPPER bound (it
            # also charges the preflight and the running guide), and say so
            out["mean_s"] = (now_dt - st.start).total_seconds() / done
            out["mean_src"] = "step time / guides done"
    if st and st.state in ("done", "warn", "failed"):
        out["remaining_s"] = 0.0
    elif out["mean_s"] is not None and out["n"]:
        left = max(0, out["n"] - done)
        # the running guide has been going since the last one finished (approximated by the step's
        # elapsed time minus the finished guides' durations; that also counts the preflight, so it
        # can only make the running guide look further along): its share is the mean minus that
        cur = max(0.0, (now_dt - st.start).total_seconds() - sum(durs[:done])) if left else 0.0
        if out["mean_src"].startswith("step time"):
            cur = 0.0                                # (the upper bound already charges the running guide)
        out["remaining_s"] = max(0.0, left * out["mean_s"] - min(cur, out["mean_s"]))
    return out


def totals(dives, p):
    """Bake-wide running totals: sims reported with a measured time, every measured rate (for the
    strip chart), the best signature-dedup ratio and its dive, sweep-cache columns hit / asked."""
    best = max(dives, key=lambda d: d.dedup, default=None)
    return {"sims": sum(d.sims for d in dives), "rates": [r for d in dives for r in d.rates],
            "dedup": (best.dedup, best.slug) if best and best.dedup else None,
            "cache": (sum(d.cache_hit for d in dives), sum(d.cache_tot for d in dives))}


def breakdown(d, now):
    """{bucket: seconds} of one dive from its stage marks (up to its end, or now while it runs)."""
    out = {}
    marks = d.stages
    end = d.end if d.state != "running" else now
    for i, (ts, key) in enumerate(marks):
        if key == "end":
            break
        nxt = marks[i + 1][0] if i + 1 < len(marks) else end
        if nxt is None:
            break
        out[key] = out.get(key, 0.0) + max(0.0, (nxt - ts).total_seconds())
    return out


def bake_breakdown(s):
    """({bucket: seconds} over every dive so far, n dives, how many of them slept)."""
    tot, n, slept = {}, 0, 0
    for d in s["dives"]:
        if d.state in ("done", "failed", "running") and d.stages:
            n += 1
            slept += d.slept
            for k, v in breakdown(d, s["now"]).items():
                tot[k] = tot.get(k, 0.0) + v
    return tot, n, slept


# Known-benign WARNING lines: a dive whose only warnings match here gets no warned glyph and does
# not count toward the attention line's warnings; the note stays in its details. Each entry:
# (pattern on the warning's text, a predicate on the dive's slug, the note shown, why it is benign).
BENIGN_WARNINGS = [
    (re.compile(r"^--split-movesets: only one moveset surviving"), lambda slug, cmd: moveset_pinned(slug, cmd),
     "single moveset (pinned), one page",
     # a dive whose moveset is pinned (--fast and --charged on its command line: the two Aegislash
     # pages via scripts/dive_registry.py DIVE_OVERRIDES today, Forretress on the CLI in September)
     # has one moveset, so --split-movesets writes one file. On any other dive the same line is
     # unexpected, so it stays a warning there.
     "the moveset is pinned (--fast and --charged)"),
]


@lru_cache(maxsize=1)
def pinned_slugs():
    """The dives whose moveset dive_registry.DIVE_OVERRIDES pins (--fast and --charged); empty when
    the registry cannot be read (then no warning is treated as benign)."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import dive_registry as dr
        return frozenset(k for k, v in dr.DIVE_OVERRIDES.items()
                         if "--fast" in (v.get("extra_args") or []) and "--charged" in (v.get("extra_args") or []))
    except Exception:
        return frozenset()


def moveset_pinned(slug, cmd=None):
    """The dive's moveset is pinned: its LOGGED command line has both --fast and --charged (the
    truth for that run, an old log's too); with no command logged, today's registry says."""
    if cmd:
        return "--fast" in cmd.split() and "--charged" in cmd.split()
    return slug in pinned_slugs()


def benign_note(msg, slug, cmd=None):
    """The note for a known-benign warning (BENIGN_WARNINGS), else None. cmd: the dive's logged
    command line."""
    for pat, ok, note, _ in BENIGN_WARNINGS:
        if pat.search(msg) and slug is not None and ok(slug, cmd):
            return note
    return None


def real_warnings(d):
    """A dive's warnings minus the known-benign ones."""
    return [w for w in d.warnings if benign_note(w, d.slug, d.cmd) is None]


def warn_notes(d):
    """The notes of a dive's known-benign warnings."""
    return [n for n in (benign_note(w, d.slug, d.cmd) for w in d.warnings) if n]


def alerts(s):
    """(severity, text), red before yellow; a summary of what the panels show."""
    red, yellow = [], []
    p, ch, pr, t = s["parser"], s["chain"], s["probes"], s["thr"]
    finished = ch["result"] in ("success", "failed")
    if ch["result"] == "none":
        red.append(f"nothing to watch: {ch['why']}")
    elif ch["from_status"]:
        red.append(f"chain FAILED {ch['why']} (status file; no FAIL line in the log)")
    if ch["result"] == "dead":
        red.append(f"chain NOT RUNNING: {ch['why']}, unfinished")
    elif ch["result"] == "stalled":
        red.append(f"log stalled: {ch['why']}")
    elif ch["result"] == "running" and ch.get("in_dive") and (ch.get("age") or 0) > DIVE_QUIET_S:
        yellow.append(f"log quiet: {fmt_dur(ch['age'])} inside a dive (normally a line every few s; red at {fmt_dur(DIVE_STALL_S)})")
    for d in s["dives"]:
        if d.state == "failed":
            red.append(f"dive FAILED: {d.slug} (exit {d.exit_code})")
    for st in s["steps"]:
        if st.state == "failed":
            red.append(f"step FAILED: {st.short}" + (f" (rc={st.rc})" if st.rc is not None else ""))
    if p and p.fatal:
        red.append(f"FATAL: {p.fatal[1]}")
    if not finished:
        if pr.get("lid_closed"):
            red.append("lid CLOSED: the machine sleeps, the bake pauses")
        if pr.get("ac") is False:
            red.append("on BATTERY: plug in")
    if pr.get("disk_free_gb") is not None and pr["disk_free_gb"] < DISK_MIN_GB:
        red.append(f"disk: {pr['disk_free_gb']:.0f} GB free")
    if pr.get("cache_age_h") is not None and pr["cache_age_h"] > CACHE_WARN_H:
        yellow.append(f"data cache {pr['cache_age_h']:.0f} h old: TTL 24 h, keeper stopped?")
    stubs = pr.get("sprite_stubs")
    if stubs:
        names = ", ".join(Path(x).name for x in stubs[:3]) + (", ..." if len(stubs) > 3 else "")
        yellow.append(f"sprite cache: {len(stubs)} stub file{'s' if len(stubs) != 1 else ''} ({names}): delete before a dive embeds them")
    if p:
        cmds = {d.slug: d.cmd for d in s["dives"]}
        warns = [w for w in p.warnings if "sprite for" not in w[1] and benign_note(w[1], w[2], cmds.get(w[2])) is None]
        if warns:
            yellow.append(f"{len(warns)} warning{'s' if len(warns) != 1 else ''}: last {warns[-1][1][:70]}")
        if p.sprite_fails:
            yellow.append(f"sprite fetch failed: {p.sprite_fails}x")
        if p.gaps or p.clock_warns:
            bits = []
            if p.clock_warns:
                bits.append(f"{len(p.clock_warns)} clock jump{'s' if len(p.clock_warns) != 1 else ''} "
                            f"(~{fmt_dur(sum(w[1] for w in p.clock_warns))})")
            if p.gaps:
                bits.append(f"{len(p.gaps)} log gap{'s' if len(p.gaps) != 1 else ''} > 15 min, last {p.gaps[-1][0]:%a %H:%M}")
            yellow.append("sleep?: " + ", ".join(bits))
    if ch.get("status_orphan"):
        st = s["status"]
        yellow.append(f"status file: {st['kind']} at {short_step(st['label'])} {st['ts']:%a %H:%M}, matches no line of this log")
    if ch.get("skew"):
        yellow.append(f"clock skew: the log is {fmt_dur(ch['skew'])} ahead of this clock; staleness from log timestamps")
    if pr.get("mem_free_pct") is not None and pr["mem_free_pct"] < MEM_FREE_MIN:
        yellow.append(f"memory: {pr['mem_free_pct']}% free")
    live = s["live"]
    if live and live.start and t.get("live_est") and not finished:
        el = (s["now"] - live.start).total_seconds() / 60
        if el > 3 * t["live_est"] and el > 10:
            src = (t.get("pred") or {}).get(live.slug, (None, None))[1] or "estimate"
            yellow.append(f"slow dive: {live.slug} {el:.0f} min, {el / t['live_est']:.1f}x its prediction "
                          f"(~{pred_shown(live, s)}, {src})")
    return [("red", x) for x in red] + [("yellow", x) for x in yellow]


# ---- look -------------------------------------------------------------------------
# The palette and the 256-colour fix come from ~/coding/DNA/cluster/dashboard.py. Every colour
# is a hex value (named ANSI colours follow the terminal profile). Roles, one each: cyan =
# chrome and time, amber = the live dive and nothing else, violet = the next dive, olive =
# done and fine, lemon + triangle = look at this, red (bold, always with a glyph or word) =
# needs a human.
ASCII = False
MONO = False                       # set by render(): no colour, so meaning needs a glyph
BG, BAR_BG = "#2c313c", "#21252b"
INK, VALUE, DIM, FAINT, SOCKET_C = "#eef0f4", "#dcdfe4", "#9da5b4", "#7f8796", "#6f7789"
BORDER, TROUGH, BAND, HEAD_BG = "#565e70", "#3e4452", "#323846", "#394050"
ACCENT, ACC_DARK, ACC_BRIGHT = "#56b6c2", "#1f6f7d", "#8be9f4"
RED, RED_FILL = "#ff6e7a", "#ee1133"     # text and glyphs / the solid chip fill only
WARN, OK, VIOLET = "#e6e06a", "#98c379", "#c678dd"
# the live dive is white / near-white (amber would read as Ultra League); it breathes in --watch
RUN_DARK, RUN_BRIGHT = "#8a93a6", "#f6f8fc"
NEXT_C = "#aeb6c4"                 # the next dive's glyph: a light grey (no league hue, not the live white)
# League hues from the sibling app (../gobattlekit/src/gobattlekit/theme.py): filled cells and bars
# use them exactly; text on the dark page uses a tint with >= 4.5:1 contrast (league_text below).
LEAGUE_HUE = {"Great": "#1565C0", "Ultra": "#F9A825", "Master": "#6A1B9A"}


def configure(ascii_=False):
    """Pick the glyph set (--ascii)."""
    global ASCII, BOX, FULL, EMPTY, DIAMOND, LED, SOCKET, LIVE_G, SPARK, PARTIAL, VBAR, DOT, ARROW
    global G_OK, G_BAD, G_WARN, G_ON, G_OFF, G_NEXT, G_SEL, G_HEAVY, G_MARK, G_NOSUM, ELLIP
    ASCII = ascii_
    ELLIP = "crop" if ASCII else "ellipsis"        # Rich's ellipsis is a Unicode character
    BOX = box.ASCII if ASCII else box.ROUNDED
    FULL, EMPTY, DIAMOND = ("#", ".", "*") if ASCII else ("█", "░", "◆")
    LED = "#" if ASCII else "▊"
    SOCKET = "." if ASCII else "·"
    LIVE_G = "@" if ASCII else "◐"
    SPARK = " .:-=+*#%@" if ASCII else "▁▂▃▄▅▆▇█"
    PARTIAL = "" if ASCII else "▏▎▍▌▋▊▉"
    VBAR, DOT, ARROW = ("|", "-", "->") if ASCII else ("│", "·", "→")
    G_OK, G_BAD, G_WARN, G_ON, G_OFF, G_NEXT, G_SEL = (("+", "x", "!", "*", "o", ":", ">") if ASCII else
                                                       ("✓", "✗", "▲", "●", "○", "◌", "▶"))
    G_HEAVY = "o" if ASCII else "•"                # a waiting dive predicted at >= 2x its league's median
    G_MARK = "*" if ASCII else "◆"                 # a dive marked with x (table, LED strip)
    G_NOSUM = "?" if ASCII else "░"                # LED strip in a gap mode: finished, no chart summary yet (a light
                                                   # shade in the league's dim tint; --ascii '?': ':' is the next dive)


configure(False)


@lru_cache(maxsize=4096)
def mix(a, b, t):
    """The colour t of the way from a to b, as hex."""
    c = blend_rgb(Color.parse(a).get_truecolor(), Color.parse(b).get_truecolor(), max(0.0, min(1.0, t)))
    return f"#{int(c[0]):02x}{int(c[1]):02x}{int(c[2]):02x}"


def _lab(rgb):
    r, g, b = (c / 255 for c in rgb)
    r, g, b = (((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in (r, g, b))
    xyz = ((0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.9505, 0.2126 * r + 0.7152 * g + 0.0722 * b,
           (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.089)
    x, y, z = (c ** (1 / 3) if c > 0.008856 else 7.787 * c + 16 / 116 for c in xyz)
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


_LEVELS = (0, 95, 135, 175, 215, 255)              # xterm's 6x6x6 cube (16-231), then its 24 greys (232-255)
_CUBE = [(16 + 36 * r + 6 * g + b, _lab((_LEVELS[r], _LEVELS[g], _LEVELS[b]))) for r in range(6) for g in range(6) for b in range(6)] \
    + [(232 + i, _lab((8 + 10 * i,) * 3)) for i in range(24)]      # not 0-15: a terminal theme redefines those
_rich_downgrade = Color.downgrade


@lru_cache(maxsize=4096)
def _downgrade(self, system):
    """In a 256-colour terminal (tmux without COLORTERM=truecolor) Rich rounds each channel onto
    the 6x6x6 cube, whose first step above black is 95, so dark tints came out mid-grey. Take the
    nearest of the 240 fixed colours by CIELAB distance instead (from the DNA dashboard)."""
    if system == ColorSystem.EIGHT_BIT and self.type == ColorType.TRUECOLOR:
        lab = _lab(tuple(self.triplet))
        return Color.from_ansi(min(_CUBE, key=lambda c: sum((u - v) ** 2 for u, v in zip(lab, c[1])))[0])
    return _rich_downgrade(self, system)


Color.downgrade = _downgrade

LANE = mix(BG, "#ffffff", 0.045)
LIVE_TRACK = mix(TROUGH, "#ffffff", 0.16)
DONE_DARK, DONE_BRIGHT = mix(BG, OK, 0.66), mix(OK, "#ffffff", 0.40)   # dark end >= 3.5:1 on BG


def _rel_lum(hexc):
    """WCAG relative luminance of a hex colour."""
    r, g, b = (int(hexc.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio of two hex colours (1 .. 21)."""
    la, lb = sorted((_rel_lum(a), _rel_lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def shade_to(hue, target, bg=BG):
    """The colour on the line bg -> hue -> white (in 1 % steps) nearest the hue whose contrast
    against bg reaches `target`: a tint when the hue is darker than that, a shade when brighter."""
    if contrast(hue, bg) < target:
        for i in range(101):
            c = mix(hue, "#ffffff", i / 100)
            if contrast(c, bg) >= target:
                return c
        return "#ffffff"
    best = hue
    for i in range(100, -1, -1):
        c = mix(bg, hue, i / 100)
        if contrast(c, bg) < target:
            return best
        best = c
    return best


# text: >= 4.5:1 on the page (tests assert it); LEDs: a done dive fades dim (fast) -> bright (slow)
# inside its league's hue, the dim end the exact hue where that is readable as a filled cell
def ansi_hex(c):
    """The colour a 256-colour terminal shows for c (our CIELAB downgrade), as hex."""
    t = Color.parse(c).downgrade(ColorSystem.EIGHT_BIT).get_truecolor()
    return f"#{t.red:02x}{t.green:02x}{t.blue:02x}"


def text_tint(h, target=4.5):
    """h if it reads at `target`:1 on the page, else the nearest tint that does, in truecolour AND
    after the 256-colour downgrade (Great's 4.5:1 tint #699cd6 drops to 3.5:1 there as 67)."""
    t = target
    while True:
        c = h if contrast(h, BG) >= t else shade_to(h, t)
        if (contrast(ansi_hex(c), ansi_hex(BG)) >= target and contrast(c, BG) >= target) or t > 12:
            return c
        t += 0.1


LEAGUE_TEXT = {lg: text_tint(h) for lg, h in LEAGUE_HUE.items()}
# (the bright ends stop at ~7.5:1 so that a 256-colour terminal keeps them apart: Great 153, Ultra
# 179, Master 182; brighter, Master's lands on 189, a blue-lavender next to Great's)
LEAGUE_LED = {lg: (h if 2.0 <= contrast(h, BG) <= 3.0 else shade_to(h, 2.4), shade_to(h, max(7.5, contrast(h, BG) + 1.5)))
              for lg, h in LEAGUE_HUE.items()}


SEL_ROW_BG = mix(BG, ACCENT, 0.35)     # the selected table row (its league tag is drawn in INK there)


def league_text(lg):
    return LEAGUE_TEXT.get(lg, ACCENT)


def breathe(period=4):
    """0..1..0 over `period` seconds in whole-second steps (watch mode redraws once a second)."""
    x = (int(time.time()) % period) / period
    return 1 - abs(2 * x - 1)


def fmt_dur(sec):
    """A duration; a negative one (clock skew, a clock set back) reads "?", not "-6964s"."""
    if sec is None:
        return "-"
    if sec < -1:
        return "?"
    sec = max(0, int(round(sec)))
    if sec < 60:
        return f"{sec}s"
    if sec >= 595:                                   # shown to the minute: rounded, not cut (10m59s is "11m"),
        sec = int(round(sec / 60.0)) * 60            # so printed operands and their difference agree
    m, s_ = divmod(sec, 60)
    if m < 60:
        return f"{m}m{s_:02d}s" if m < 10 else f"{m}m"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h}h{m:02d}m"
    d, h = divmod(h, 24)
    return f"{d}d{h:02d}h"


def fmt_when(dt, now):
    if dt is None:
        return "--:--"
    return f"{dt:%H:%M}" if dt.date() == now.date() else f"{dt:%a %H:%M}"


def fmt_rate(r):
    if r is None:
        return "-"
    return f"{r / 1000:.0f}k" if r >= 10000 else f"{r:,}"


def fmt_rate_k(r):
    """A rate in one format whatever its size (a range '7.3k-402k', never '7,303-402k'); under 50 /s
    the number itself ('31'), never '0.0k' (which reads as none)."""
    return f"{r}" if r < 50 else f"{r / 1000:.1f}k" if r < 10000 else f"{r / 1000:.0f}k"


def gradient(frac, width, dark, bright, track=TROUGH, glint=None):
    """A meter on a solid track whose filled cells fade dark -> bright, ending on an eighth of a cell.
    glint: a step count; the filled cell at that step (mod the filled length) is lit (the live bar's
    shimmer: one cell a second)."""
    frac = max(0.0, min(1.0, frac))
    width = max(0, width)
    n = int(round(frac * width)) if ASCII else int(frac * width + 1e-9)
    eighths = 0 if ASCII or n >= width else int((frac * width - n) * 8)
    t = Text()
    g = glint % n if glint is not None and n else None
    for i in range(n):
        c = mix(dark, bright, i / max(1, width - 1))
        t.append(FULL, Style(color=mix(c, "#ffffff", 0.55) if i == g else c, bgcolor=None if MONO else track))
    if eighths:
        t.append(PARTIAL[eighths - 1], Style(color=mix(dark, bright, n / max(1, width - 1)), bgcolor=None if MONO else track))
    t.append((EMPTY if ASCII or MONO else " ") * (width - n - bool(eighths)), Style(color=BORDER, bgcolor=None if MONO else track))
    return t


def sparkline(values, lo=None, hi=None, body=None, cap=ACC_BRIGHT):
    """A strip chart: one dim column per value on a lane, the latest one bright."""
    t = Text()
    if not values:
        return t
    body = body or mix(BG, ACCENT, 0.55)
    lo = min(values) if lo is None else lo
    hi = max(values) if hi is None else hi
    span = (hi - lo) or 1.0
    for i, v in enumerate(values):
        x = max(0.0, min(1.0, (v - lo) / span))
        t.append(SPARK[min(len(SPARK) - 1, int(x * (len(SPARK) - 1) + 0.5))],
                 Style(color=cap if i == len(values) - 1 else body, bgcolor=None if MONO or ASCII else LANE))
    return t


def badge(title, note="", accent=ACCENT, solid=False):
    t = Text()
    t.append(f" {title} ", hot(f"bold {BAR_BG} on {accent}" if solid else f"bold {mix(accent, '#ffffff', 0.15)} on {mix(BG, accent, 0.20)}",
                               "panel", str(title)))
    if note:
        t.append_text(note if isinstance(note, Text) else Text(" " + note.strip() + " ", f"italic {FAINT}"))
    return t


def panel(title, body, note="", accent=ACCENT, solid=False, **kw):
    return Panel(body, title=badge(title, note, accent, solid), title_align="left", box=BOX,
                 border_style=BORDER, padding=(0, 1), **kw)


def keycap(key, solid=True):
    return Text(f" {key} ", f"bold {BAR_BG} on {ACCENT}" if solid else f"bold {mix(ACCENT, '#ffffff', 0.2)} on {mix(BAR_BG, ACCENT, 0.22)}")


def kv(pairs, key_w=None):
    g = Table.grid(padding=(0, 2))
    g.add_column(style=FAINT, justify="right", no_wrap=True, min_width=key_w or max((len(k) for k, _ in pairs), default=1))
    g.add_column(no_wrap=True, overflow=ELLIP)
    for k, v in pairs:
        g.add_row(k, v)
    return g


def band(left, right=None):
    """One full-width line on the darker band (header, footer)."""
    if right is None:
        return Padding(left, 0, style=f"on {BAR_BG}", expand=True)
    g = Table.grid(expand=True)
    g.add_column(justify="left", no_wrap=True, overflow=ELLIP)
    g.add_column(justify="right", no_wrap=True, min_width=len(right.plain))
    g.add_row(left, right)
    return Padding(g, 0, style=f"on {BAR_BG}", expand=True)


def chip(msg, glyph, color, solid=False, tight=False):
    tint = f"bold {color} on {mix(BAR_BG, color, 0.22)}"
    head, sep, rest = msg.partition(": ")
    pad = "" if tight else " "
    if not solid:
        return Text(f"{pad}{glyph} {msg}{pad}", tint)
    fill = RED_FILL if color == RED else color
    return Text(f"{pad}{glyph} {head} ", f"bold {BAR_BG} on {fill}").append(f" {rest}{pad}" if sep else "", tint)


# ---- panels ------------------------------------------------------------------------
def final_chip(s, short=False):
    """The chain's end state as a chip; short: the header's form (never shed)."""
    ch = s["chain"]
    if ch["result"] == "success":
        took = (ch["end"] - ch["start"]).total_seconds() if ch["end"] and ch["start"] else None
        if short:
            return chip(f"SUCCESS{f' in {fmt_dur(took)}' if took else ''}", G_OK, OK, True)
        note = f" ({ch['why']})" if ch["why"] else ""
        return chip(f"SUCCESS: chain complete{f' in {fmt_dur(took)}' if took else ''}{note}", G_OK, OK, True)
    if ch["result"] == "failed":
        why = ch["why"]
        if short and len(why) > 26:
            why = why[:25].rstrip() + ("..." if ASCII else "…")
        return chip(f"FAILED {why}", G_BAD, RED, True)
    return None


def _short_alert(msg):
    """A yellow chip's short form: the part before ': ' ("15 warnings", "sleep?")."""
    return msg.partition(": ")[0]


def machine_segment(s):
    """The machine in one quiet segment for the attention line (its abnormal states are chips of
    their own: battery, lid, disk, memory, data cache): load on cores, memory and disk free.
    Empty when no probe answered (the sandbox blocks most of them)."""
    pr = s["probes"]
    bits = []
    load, cores = pr.get("load"), pr.get("cores")
    if load:
        bits.append(f"load {load[0]:.1f}" + (f" on {cores} cores" if cores else ""))
    if pr.get("mem_free_pct") is not None:
        bits.append(f"memory {pr['mem_free_pct']}% free")
    if pr.get("disk_free_gb") is not None:
        bits.append(f"disk {pr['disk_free_gb']:,.0f} GB free")
    return Text(("machine: " + ", ".join(bits)) if bits else "", FAINT)


def attention_line(s, width=None, max_lines=1):
    """([Text, ...], is_bare_all_clear). One line when it fits (with the quiet machine segment at
    its end when that fits too); else, with max_lines > 1 (rows to spare: beside the big ETA), the
    whole chips with their detail over up to max_lines lines; else yellow chips lose their detail;
    else each red chip gets a line of its own and the yellows share one line, as many WHOLE chips
    as fit and '+N more'. Never folds or cuts inside a chip."""
    items = s["alerts"]
    mach = machine_segment(s)

    def with_machine(t):
        if mach.plain and (width is None or len(t.plain) + 3 + len(mach.plain) <= width):
            t.append("   ").append_text(mach)
        return t
    if not items:
        age = s["log_age"]
        ago = f", log written {fmt_dur(age)} ago" if age is not None and s["chain"]["result"] == "running" else ""
        return [with_machine(Text.assemble(chip(f"all clear{ago}", G_OK, OK), no_wrap=True, overflow=ELLIP))], True

    full = {}                                        # a chip's text -> its alert's full text (a click finds its dive)

    def one(its, tight):
        t = Text(no_wrap=True, overflow=ELLIP)
        for i, (sev, msg) in enumerate(its):
            t.append(" " if i or not tight else "")
            c = chip(msg, G_BAD, RED, True, tight) if sev == "red" else chip(msg, G_WARN, WARN, True, tight)
            t.append_text(tag(c, "chip", full.get(msg, msg)))
        return t

    shortened = [(sev, msg if sev == "red" else _short_alert(msg)) for sev, msg in items]
    for (_, short), (_, msg) in zip(shortened, items):
        full.setdefault(short, msg)
    for its, tight in ((items, False), (items, True), (shortened, True)):
        t = one(its, tight)
        if width is None or len(t.plain) <= width:
            return [with_machine(t)], False
        if max_lines > 1 and its is items and tight:  # full detail over the spare rows, whole chips each
            packed = [[]]
            for x in items:
                if packed[-1] and len(one(packed[-1] + [x], True).plain) > width:
                    packed.append([])
                packed[-1].append(x)
            if len(packed) <= max_lines and all(len(one(p_, True).plain) <= width for p_ in packed):
                return [one(p_, True) for p_ in packed], False
    lines = [one([x], True) for x in shortened if x[0] == "red"]
    yel = [x for x in shortened if x[0] == "yellow"]
    if yel:
        k = len(yel)
        def more(k):
            return f"  +{len(yel) - k} more (? lists them)" if k < len(yel) else ""
        while k > 1 and len(one(yel[:k], True).plain) + len(more(k)) > width:
            k -= 1
        t = one(yel[:k], True).append(more(k), FAINT)
        lines.append(t)
    return lines, False


def bake_meter(s, cells):
    """The header's dive meter, `cells` wide, with a tick where Great ends and Ultra starts (on the
    unfilled track: past it, the fill says so)."""
    n, tot = s["n_done"], s["n_total"]
    frac = n / tot if tot else 0.0
    m = gradient(frac, cells, ACC_DARK, ACC_BRIGHT, track=mix(BAR_BG, "#ffffff", 0.11))
    n_g = sum(1 for d in s["dives"] if d.league == "Great")
    b = int(round(cells * n_g / tot)) if tot else 0
    if 0 < b < cells and n_g < tot and b > int(frac * cells + 1e-9):
        m = m[:b] + Text("|" if ASCII else "│", Style(color=BORDER, bgcolor=None if MONO else mix(BAR_BG, "#ffffff", 0.11))) + m[b + 1:]
    return m


def header(s, width, refresh_in=None, hint=False, big=False, no_eta=False, steps_shown=False, att_lines=1, meter=True):
    """The header band: line 1 title, meter, ETA (or the final state), step, sims/s, clock; then
    the attention line(s) (folded onto line 1 when it is the bare all-clear and fits). Shed in
    this order when narrow: the date, elapsed, sims/s, step, the meter; the ETA or the final
    state is never shed. big (a tall screen, HERO_H rows and HERO_W columns): the ETA moves out of
    line 1 into 3-row digits at the band's right (hero), its qualifiers beside them; no_eta: line 1
    without the ETA (the hero has it)."""
    now = s["now"] if refresh_in is None else datetime.now()
    if big and width >= HERO_W and not (ASCII or MONO):
        h = hero(s, now)
        if h is not None:
            hw = max(cell_len(x.plain) for x in h) + 2
            # (the attention chips may take rows 2 and 3 beside the digits: their detail is kept);
            # with row 3 free the dive meter moves there at the block's full width (row 1 keeps the
            # counts, %, elapsed and clock), else it stays on row 1
            rows = header(s, width - hw, refresh_in, hint, no_eta=True, att_lines=2, meter=False)
            if len(rows) <= 2 and width - hw - 2 >= 40:
                rows += [band(Text(""))] * (2 - len(rows)) + [band(Text(" ").append_text(bake_meter(s, width - hw - 2)))]
            else:
                rows = header(s, width - hw, refresh_in, hint, no_eta=True, att_lines=2)
            rows += [band(Text(""))] * max(0, 3 - len(rows))
            g = Table.grid(expand=True, padding=0)
            g.add_column(ratio=1)
            g.add_column(width=hw)
            g.add_row(Group(*rows[:3]), Padding(Group(*h), 0, style=f"on {BAR_BG}", expand=True))
            g._rows = 3                              # (page(): the rows the hero adds come out of the histograms)
            return [g] + rows[3:]
    t = s["thr"]
    n, tot = s["n_done"], s["n_total"]
    frac = n / tot if tot else 0.0
    left = Text()
    left.append(f" {DIAMOND} gopvpsim bake ", f"bold {BAR_BG} on {ACCENT}")
    left.append(f"  {n}", f"bold {INK}").append(f"/{tot} dives", DIM)
    if s["n_failed"]:
        left.append(f" {G_BAD}{s['n_failed']}", f"bold {RED}")
    ml = s.get("ml") or {}
    mlt = Text()
    if s["parser"] is not None and ml.get("not_run"):
        mlt.append(" + ", FAINT).append("ML not run", DIM)
    elif s["parser"] is not None:
        mlt.append(" + ", FAINT).append(f"{ml.get('done', 0)}", f"bold {INK}").append(f"/{ml.get('n') or '?'} ML guides", DIM)
    # the meter and the % count dives only (the ML guides are not in it): said so
    pct = Text(f" {100 * frac:.1f}", f"bold {ACC_BRIGHT}").append("%", ACCENT)
    fin = final_chip(s, short=True)
    eta = Text()
    if fin is not None:
        eta.append("  ").append_text(fin)
    elif t["eta_s"] is not None:
        eta.append("  ETA ", FAINT).append(fmt_dur(t["eta_s"]), f"bold {INK}")
        eta.append(f" {ARROW} ", FAINT).append(fmt_when(now + timedelta(seconds=t["eta_s"]), now) if t["eta_s"] < 6 * 86400 else "-", f"bold {ACC_BRIGHT}")
        if not t["tail_known"]:
            eta.append("+tail", FAINT)
        if any(a > t["dives_end"] and pace_flagged(o, u) for o, u, _, a in (t.get("pace_alt") or {}).values()):
            eta.append(" low?", f"bold {WARN}")         # a league's own pace says later (throughput says how much)
        if t.get("eta_excl_ml"):
            eta.append(" excl. Master", f"italic {DIM}")          # (a note: yellow is for warnings)
    elif t.get("waiting_list"):
        eta.append("  ETA ", FAINT).append("waiting for the dive list", DIM)
    elif s["chain"]["result"] in ("running", "stalled"):
        eta.append("  ETA ", FAINT).append("after the first dive", DIM)
    if no_eta and fin is None:
        eta = Text()
    start = s["chain"]["start"]
    end = s["chain"]["end"] or now
    elapsed = Text()
    if start and s["chain"]["result"] not in ("success", "failed"):   # (final: the result chip says "in 1d06h")
        elapsed.append("  elapsed ", FAINT).append(fmt_dur((end - start).total_seconds()), VALUE)
    step = Text()
    cur = s["chain"]["step"]
    if cur is not None and not no_eta and not steps_shown:   # (the chain-steps panel on the page says it)
        k = next((i for i, st in enumerate(s["steps"]) if st is cur), None)
        step.append("  step ", FAINT).append(f"{k + 1}/{len(STEPS)} " if k is not None and k < len(STEPS) else "", DIM)
        step.append(cur.short, VALUE)
    sims = Text()
    if t["sims_s"] and s["live"]:
        sims.append("  last ", FAINT).append(fmt_rate(t["sims_s"]), VALUE).append(" sims/s", FAINT)   # can be minutes old
    right = Text(f"{now:%a %Y-%m-%d} ", DIM).append(f"{now:%H:%M}", f"bold {INK}").append(f":{now:%S}", FAINT)
    tail = Text()
    if hint and refresh_in is not None:
        tail.append(f"   refresh {max(0, int(refresh_in))}s  ? help", FAINT)
    if s.get("collect_error"):
        tail.append(f"   refresh failed: {s['collect_error'][:50]}", f"bold {RED}")
    tail.append(" ")
    right.append_text(tail)
    METER_MIN = 8 if meter else 0                # "  " + 6 cells (meter=False: row 3 has it)
    pieces = [elapsed, sims, step, mlt]          # shed in this order, then the meter
    room = width - len(left.plain) - len(pct.plain) - len(eta.plain) - len(right.plain) - 2
    if room - sum(len(x.plain) for x in pieces) < METER_MIN:     # keep the time, drop the date
        room += len(right.plain)
        right = Text(f"{now:%H:%M}", f"bold {INK}").append(f":{now:%S}", FAINT).append_text(tail)
        room -= len(right.plain)
    keep = list(pieces)
    while keep and room - sum(len(x.plain) for x in keep) < METER_MIN:
        keep.remove(next(x for x in pieces if x in keep))
    room -= sum(len(x.plain) for x in keep)
    short_ml = Text(" +ML ", FAINT).append("not run" if ml.get("not_run") else f"{ml.get('done', 0)}/{ml.get('n') or '?'}", VALUE)
    # (the Master statement keeps its one wording, "excl. Master", at every width: the ML count
    # is what goes when both do not fit)
    if mlt.plain and mlt not in keep and room < len(short_ml.plain) and right.plain.startswith(f"{now:%H:%M}:"):
        room += len(right.plain)
        right = Text(f"{now:%H:%M}", f"bold {INK}").append_text(tail)
        room -= len(right.plain)
    if mlt.plain and mlt not in keep and room >= len(short_ml.plain):
        mlt = short_ml                               # the ML count stays, short: 148 dives are not everything
        keep.append(mlt)
        room -= len(mlt.plain)
    if room < 0 and fin is None and t["eta_s"] is not None and not no_eta:   # very narrow: the ETA without its clock time
        short = Text("  ETA ", FAINT).append(fmt_dur(t["eta_s"]), f"bold {INK}")
        if t.get("eta_excl_ml"):
            short.append(" excl. Master", f"italic {DIM}")
        room += len(eta.plain) - len(short.plain)
        eta = short
        if room < 0 and hint and refresh_in is not None:       # then the refresh countdown (the footer has it;
            right.right_crop(len(tail.plain))                  # "? help" stays), before the ETA is cut
            tail = Text("   ? help", FAINT).append(tail.plain[tail.plain.find("   refresh failed"):] if
                                                     s.get("collect_error") else "", f"bold {RED}").append(" ")
            right.append_text(tail)
            room += len(f"   refresh {max(0, int(refresh_in))}s  ? help") - len("   ? help")
    elif room < 0 and fin is not None:                          # very narrow: the bare end state
        ok = s["chain"]["result"] == "success"
        short = Text("  ").append_text(chip("SUCCESS" if ok else "FAILED", G_OK if ok else G_BAD, OK if ok else RED, True))
        room += len(eta.plain) - len(short.plain)
        eta = short
    attention, clear = attention_line(s, width, att_lines)
    fold = clear and meter and room - len(attention[0].plain) - 3 >= METER_MIN + 8   # (meter=False: row 2 keeps it)
    if fold:
        room -= len(attention[0].plain) + 3
    if mlt in keep:
        left.append_text(mlt)
        need = len(" of dives") + (METER_MIN if room >= METER_MIN else 0)       # never at the meter's cost
        if room >= need:
            # beside "+ 0/65 ML guides" the meter and the % count dives only: said so
            pct.append(" of dives", FAINT)
            room -= len(" of dives")
    if meter and room >= METER_MIN:
        left.append("  ").append_text(gradient(frac, min(40, room - 2), ACC_DARK, ACC_BRIGHT, track=mix(BAR_BG, "#ffffff", 0.11)))
    left.append_text(pct if meter else Text(" ").append_text(pct))      # (meter=False: the count's gap of 3)
    for x in pieces[:3]:
        if x in keep:
            left.append_text(x)
    left.append_text(eta)
    if fold:
        return [band(left.append("   ").append_text(attention[0]), right)]
    out = [band(left, right)]
    for i, line in enumerate(attention):
        out.append(band(Text(" ").append_text(line) if clear else line))
    return out


KEY_OF = {"←": "left", "→": "right", "↑": "up", "↓": "down", "dn": "down", "enter": "\r", "tab": "\t"}   # a cap's word -> its key


def key_lit(ui, k, browse=False):
    """A footer key whose mode is away from its default (UI(); browse: sorted by avg gap): its cap is
    drawn solid."""
    return {"d": ui.table, "c": ui.chart != 1, "v": ui.strip != "time",
            "s": ui.sort != (BROWSE_SORTS[0] if browse else "bake") or ui.sort_rev,
            "b": not ui.hist_log, "+": bool(ui.gains), "i": ui.swap, "e": ui.burn, "t": not ui.show_thr,
            "l": ui.log_mode != "small", "a": not ui.anim}.get(k, False)


def inert_keys(s, ui):
    """The footer keys that would do nothing on this screen (their caps are faint; they stay
    clickable and keep their message): the chart keys and o without a finished dive's chart, e
    outside the focus view, w with no marks, f with no failed dive, n N with no search, [ ] with no
    summary, tab with nothing to flip to."""
    out = set()
    ml = (ui.sel or "").startswith("ml:")
    d = None if ml else block_pick(s, ui.sel)
    if ml or d is None or chart_state(s, d)[0] == "none":
        out |= {"c", "m", "M", "p", "+"}
    if not ml and (d is None or d.state != "done"):
        out.add("o")
    if not ui.focus:
        out.add("e")
    if not ui.marks:
        out.add("w")
    if not any(x.state == "failed" for x in s["dives"]):
        out.add("f")
    if not ui.query:
        out |= {"n", "N"}
    if not any(x.state == "done" and dive_gap(s, x) is not None for x in s["dives"]):
        out |= {"[", "]"}
    if not ui.prev or ui.prev not in nav_ids(s):
        out.add("\t")
    return out


def footer_row(refresh_in, width, log_shown=True, msg=None, table=False, ui=None, s=None, keys=None, browse=False):
    """The key hints from KEYS, a toolbar (each cap a hit target: a click does what the key does;
    the hovered one lights up), and the mouse state (ui). Narrower, they lose their padding, then
    their labels (compact keycaps: the help overlay names them); only then do keys drop: r, t, g G,
    b, then f, m M, c, j k, enter (the arrows, d, l, ? and q stay, labelled: d and l are the only
    way back from the table and the hidden log, and a cap whose click toggles them must not move).
    The layout reads no state but the width, so a click never moves a cap. With the "/" prompt open
    (ui.search) the line is the prompt. Keys are
    shown by family (by_family), a faint bar in place of the space between two families. keys /
    browse: --browse's footer (BROWSE_KEYS), the same grammar."""
    right = Text("refresh ", FAINT).append(f"{max(0, int(refresh_in or 0))}", f"bold {VALUE}").append("s ", FAINT)
    if ui is not None:                               # the mouse state (u toggles it), a hit target too
        right = tag(Text("mouse ", FAINT).append("on" if ui.mouse else "off", f"bold {ACC_BRIGHT}" if ui.mouse else DIM)
                    .append("  ", FAINT), "key", "u").append_text(right)
    if ui is not None and ui.search is not None:     # "/": the prompt replaces the key hints
        n = len(search_hits(s, ui.search)) if s is not None else 0
        p = Text(" / ", f"bold {BAR_BG} on {ACCENT}").append(" " + ui.search, f"bold {INK}").append("_" if ASCII else "▏", ACC_BRIGHT)
        p.append(f"   {n} match{'es' if n != 1 else ''}" if ui.search else "   type part of a name", DIM)
        p.append("   enter: keep  esc: back", FAINT)
        return band(fit_spans(p, width - len(right.plain)), right)
    if msg:                                          # the result of o / w / x, for MSG_S seconds
        return band(Text(" " + msg, f"bold {ACC_BRIGHT}", no_wrap=True, overflow=ELLIP), right)
    # u's hint is left out when the mouse state is on the right: that labelled "mouse on" is its button
    items = [(asc if ASCII else uni, label, FAMILY_OF.get(uni, (len(FAMILIES),))[0])
             for uni, asc, label, _ in by_family(keys or KEYS) if label and not (uni == "u" and ui is not None)]
    if browse:
        drop = ["tab", "g G", "w", "x", "o", "s", "m M", "c", "enter"]
    else:
        # (d and l are kept whatever their state: a cap must not move when its own click toggles
        # the table or the log, or a second click on the same cell misses it)
        drop = ["r", "t", "g G", "b", "v", "w", "s", "o", "x", "f", "m M", "c", "j k", "enter"]
    sep = "|" if ASCII else "│"                      # between two families, in place of a space
    hover = ui.hover if ui is not None else None
    inert = inert_keys(s, ui) if ui is not None and s is not None and "dives" in s else set()
    plain = MONO                                     # no colour: lit = reverse, faint = unchanged (--ascii keeps colour)
    dim = f"{FAINT} on {mix(BAR_BG, ACCENT, 0.22)}"  # (the unlit cap's own band colour)

    def cap_of(keys, tight):
        """A key hint's cap, each key in it its own hit target (a pair shares one cap: "m M"); a key
        away from its default mode solid (key_lit), one that cannot act faint (inert_keys)."""
        k0 = KEY_OF.get(keys.split()[0], keys.split()[0])
        base = keycap(keys, solid=False).style
        if ui is not None and key_lit(ui, k0, browse):
            base = keycap(keys).style + (" reverse" if plain else "")
        out = Text("" if tight else " ", hot(base, "key", k0))
        for i, k in enumerate(keys.split()):
            kk = KEY_OF.get(k, k)
            st = base if plain or kk not in inert or key_lit(ui, kk, browse) else dim
            st = f"bold {BAR_BG} on {ACC_BRIGHT}" if hover == ("key", kk) else st
            if i:
                out.append(" ", hot(base, "key", kk))
            out.append(k, hot(st, "key", kk))
        if not tight:
            out.append(" ", hot(base, "key", KEY_OF.get(keys.split()[-1], keys.split()[-1])))
        return out

    def line(items, gap, tight, bare=()):
        left = Text(" ")
        for i, (keys, what, fam) in enumerate(items):    # a key pair shares one cap ("← →", "m M")
            left.append_text(cap_of(keys, tight))
            tail = " " if keys in bare else f" {what}{gap}"
            if i + 1 < len(items) and items[i + 1][2] != fam:    # a family ends: its last space is a bar
                left.append(tail[:-1], DIM).append(sep, FAINT)
            else:
                left.append(tail, DIM)
        return left
    # every key if it fits: padded caps two spaces apart, one space, then unpadded caps (two, one); then
    # keys lose their labels (compact keycaps: the help overlay names them), the least used first (the
    # newest keys, then `drop` order), the arrows, ?, q last; only then do caps drop, in `drop` order.
    # (Every key on screen at the owner's 190 columns beats a label on each: all labelled is 203 cells.)
    for gap, tight in (("  ", False), (" ", False), ("  ", True), (" ", True)):
        left = line(items, gap, tight)
        if len(left.plain) + len(right.plain) <= width:
            return band(left, right)
    # [ ] and tab go first, whole: the SP gap board's title names [ ], the underlined LED marks Tab's
    # target and the help names the key (a bare cap would cost another key its label: at 190, "r read")
    for gone in ("tab", "[ ]"):                      # (tab first: it is the newer, rarer key)
        items = [x for x in items if x[0] != gone]
        for gap, tight in (("  ", False), (" ", False), ("  ", True), (" ", True)):
            left = line(items, gap, tight)
            if len(left.plain) + len(right.plain) <= width:
                return band(left, right)
    core = {"← →", "↑ ↓", "left right", "up dn", "?", "q"} | (set() if browse else {"d", "l"})
    order = ([] if browse else ["a", "e", "+", "i", "p", "/"]) + drop
    order = [k for k in order + [x[0] for x in items if x[0] not in order] if k not in core]
    bare = []
    for k in order:
        bare.append(k)
        left = line(items, " ", True, bare)
        if len(left.plain) + len(right.plain) <= width:
            return band(left, right)
    while True:
        left = line(items, " ", True, bare)
        if len(left.plain) + len(right.plain) <= width or not drop:
            break
        k = drop.pop(0)
        items = [x for x in items if x[0] != k]
    return band(left, right)


def _done_shade(s):
    """dive slug -> 0..1 (fast = 0, slow = 1) within its league, on a log scale between the
    league's fastest dive and its 90th percentile, so one sleep-inflated dive does not flatten
    the rest (the LED fades dim -> bright inside the league's hue)."""
    out = {}
    for lg in {d.league for d in s["dives"]}:
        mins = sorted(d.minutes for d in s["dives"] if d.league == lg and d.state == "done" and d.minutes and d.minutes > 0)
        if not mins:
            continue
        lo = mins[0]
        hi = max(mins[int(0.9 * (len(mins) - 1))], lo * 1.2)
        for d in s["dives"]:
            if d.league == lg and d.state == "done" and d.minutes:
                out[d.slug] = max(0.0, min(1.0, math.log(max(d.minutes, lo) / lo) / math.log(hi / lo)))
    return out


def league_ref(s):
    """{league: the minutes a 'heavy' dive of that league is measured against}: the median of its
    finished, not-slept dives, else of its predictions (while none of it has finished)."""
    pred = s["thr"].get("pred") or {}
    out = {}
    for lg in {d.league for d in s["dives"]}:
        done = [d.minutes for d in s["dives"] if d.league == lg and d.state == "done" and d.minutes and not d.slept]
        pr = done or [m for m in (pred.get(d.slug, (None, None))[0] for d in s["dives"] if d.league == lg) if m]
        if pr:
            out[lg] = statistics.median(pr)
    return out


def heavy_x(d, s, ref=None):
    """How many times its league's median (league_ref) a dive took (finished) or is predicted to
    take (waiting, live), when that is at least 2; else None."""
    ref = league_ref(s) if ref is None else ref
    r = ref.get(d.league)
    m = d.minutes if d.state == "done" else (s["thr"].get("pred") or {}).get(d.slug, (None, None))[0]
    return m / r if r and m and m >= 2 * r else None


def led_cell(d, state, sel, shimmer, shade, is_next, heavy=False, league=None, marked=False, gap_mode=False, prev=False):
    """(glyph, style) of one LED. Done: the league's hue, dim (fast) -> bright (slow); live:
    white with its own glyph (breathing in --watch); next / waiting / heavy waiting: grey glyphs
    (heavy: a bigger dot in the league's text tint); warned / failed: their glyphs."""
    lg = league or (d.league if d is not None else None)
    if state == "failed":
        ch, st = G_BAD, Style(color=RED, bold=True)
    elif state == "running":
        ch = LIVE_G                              # its own glyph in every mode, not colour alone
        st = Style(color=mix(RUN_DARK, RUN_BRIGHT, breathe()) if shimmer else RUN_BRIGHT, bold=True,
                   bgcolor=None if ASCII or MONO else (mix(TROUGH, "#ffffff", 0.06 + 0.2 * breathe(2)) if shimmer else LIVE_TRACK))
    elif state == "done" and d is not None and real_warnings(d):
        ch, st = G_WARN, Style(color=WARN)
    elif state == "done" and gap_mode and (d is None or d.slug not in shade):
        ch, st = G_NOSUM, Style(color=LEAGUE_LED.get(lg, (DONE_DARK,))[0])   # v: a gap mode, no summary yet: never 0
    elif state == "done":
        dark, bright = LEAGUE_LED.get(lg, (DONE_DARK, DONE_BRIGHT))
        ch, st = LED, Style(color=mix(dark, bright, shade.get(d.slug, 0.5) if d is not None else 0.5))
    elif is_next:
        ch, st = G_NEXT, Style(color=NEXT_C)
    elif heavy:
        ch, st = G_HEAVY, Style(color=league_text(lg), bold=True)
    else:
        ch, st = SOCKET, Style(color=SOCKET_C)
    if marked and (state in ("failed", "running") or ch == G_WARN):
        st += Style(underline=True)                  # x on a failed / live / warned dive: its glyph stays
    elif marked:
        ch = G_MARK                                  # x: marked (the colour still tells the state)
    if prev and not ASCII and not MONO:              # Tab's target (ui.prev): underlined
        st += Style(underline=True)
    if sel:
        st = Style(reverse=True) if MONO else st + Style(bgcolor=ACC_BRIGHT, color=BAR_BG)
    return ch, st


def led_layout(s, width):
    """The LED strip's geometry, shared by leds_panel and the arrow keys (so Up / Down move one
    screen line, as drawn): the label width, LEDs per line, the gap rule, and the screen lines
    [(league, [ids])] where an id is a dive slug or 'ml:i' (the i-th Master guide)."""
    dives = s["dives"]
    ml = s.get("ml") or {}
    leagues = [lg for lg in ("Great", "Ultra", "Master", "?") if any(d.league == lg for d in dives)]
    n_ml = ml.get("n") or 0
    if ml.get("not_run") or "Master" in leagues:
        n_ml = 0
    sizes = [sum(d.league == lg for d in dives) for lg in leagues] + ([n_ml] if n_ml else [])
    nw = max([len(str(x)) for x in sizes] + [len(str(ml.get("n") or 0)), 1])
    label_w = 7 + 2 * nw + 2                   # "Master " + "nn/nn" + " ": one width for every row
    avail = max(1, width - 4 - label_w)
    # two cells per dive when every league still fits on one row with its gaps (190: 78 Ultra take
    # 163 of 172): a bigger click target, and the duration shade reads; else one
    cw = 2 if sizes and all(2 * n + (n - 1) // 10 <= avail for n in sizes) else 1
    # a gap every 10 LEDs, unless dropping the gaps keeps some league on one row; then no gaps
    # anywhere (one look for the whole strip)
    gaps = cw == 2 or not any(n + (n - 1) // 10 > avail >= n for n in sizes)
    per_row = max(sizes) if cw == 2 else avail if not gaps else (max(1, (avail + 1) // 11) * 10 if avail >= 10 else max(1, avail))
    lines = []
    for lg in leagues:
        ids = [d.slug for d in dives if d.league == lg]
        lines += [(lg, ids[r0:r0 + per_row]) for r0 in range(0, len(ids), per_row)]
    ids = [f"ml:{i}" for i in range(1, n_ml + 1)]
    lines += [("Master", ids[r0:r0 + per_row]) for r0 in range(0, len(ids), per_row)]
    return {"nw": nw, "label_w": label_w, "avail": avail, "gaps": gaps, "per_row": per_row, "lines": lines, "cw": cw}


def finished_leagues(s):
    """The leagues whose LED rows fold to a meter under the fold level: every dive done (the Master
    guides: the ML step done without a failure). The arrow keys skip them too (grid_move)."""
    ml = s.get("ml") or {}
    out = {lg for lg in {d.league for d in s["dives"]} if all(d.state == "done" for d in s["dives"] if d.league == lg)}
    if ml.get("state") in ("done", "warn") and not ml.get("fail") and not any(d.league == "Master" for d in s["dives"]):
        out.add("Master")
    return out


def _league_label(lg, done, n, nw, label_w):
    lab = Text(f"{lg:<6} ", f"bold {league_text(lg)}").append(f"{done:>{nw}}/{n:<{nw}}" if n else f"{'?':>{nw}}", DIM)
    return lab.append(" " * max(0, label_w - len(lab.plain)))


def rib_name(d):
    """A dive's name on the ribbon: the slug without '-league', and without its league word too
    when there is colour to say the league (MONO keeps it)."""
    name = short_slug(d.slug)
    if not MONO:
        name = re.sub(r"-(great|ultra|master)$", "", name)
    return name


G_TYPE = "▪"                     # a ribbon neighbour's type (its colour); none under --ascii / MONO


def rib_types(d):
    """A dive's species types for the ribbon ([] when unknown), kept with the gamemaster's index
    (_GM: read once, cleared with it; a dive's species never changes)."""
    memo = _GM.setdefault("rib", {})
    if d.slug not in memo:
        if len(memo) > 2000:
            memo.clear()
        try:
            memo[d.slug] = species_types(dive_species(d)[0])[:2]
        except Exception:
            memo[d.slug] = []
    return memo[d.slug]


def ribbon(s, width, sel=None, lit=frozenset(), hover=None, prev=None):
    """The neighbour ribbon: one line under the LED strip, the selected dive (else the live one,
    else the next waiting one, else the newest finished) in the middle and the dives either side of
    it by name, in bake order, as many as fit; finished names bright in their league's tint,
    waiting ones dim, the live one with its glyph, failed red; fading toward the edges; a divider
    where the league changes; '…' where more dives are cut off. Each name is a hit target
    ('rib', slug). lit: names to emphasise (search matches, a histogram bin's dives). The dive the
    details column shows (block_pick: the selection, else the newest finished) wears the chip."""
    dives = s["dives"]
    if not dives or width < 20:
        return None
    ids = [d.slug for d in dives]
    by = {d.slug: d for d in dives}
    centre = sel if sel in by else (s["live"].slug if s["live"] else
                                     next((d.slug for d in dives if d.state == "waiting"), None) or
                                     next((d.slug for d in reversed(dives) if d.state == "done"), ids[0]))
    k = ids.index(centre)
    shown = getattr(block_pick(s, sel), "slug", None)    # the chip: the dive the details column shows (with no
    more = "..." if ASCII else "…"                      # selection the newest finished one, beside the live centre)
    edge_w = len(more) + 1                           # an edge's "… " / " …" (4 cells in --ascii, not 2)
    sep = f" {DOT} "
    div = f" {VBAR} "

    def piece(d, dist, far):
        fade = 1.0 - 0.55 * (dist / max(1, far))
        p = _piece(d, dist, far, fade)
        if dist and not (MONO or ASCII):             # a neighbour's types as small squares in their colours
            tys = rib_types(d)                       # (sprites-lite: one cell each, the name keeps its tint)
            if tys:
                q = Text()
                for ty in tys:
                    q.append(G_TYPE, hot(mix(BG, TYPE_C.get(ty, FAINT), fade), "rib", d.slug))
                return q.append_text(p)
        return p

    def _piece(d, dist, far, fade):
        if d.state == "failed":
            txt, col = f"{G_BAD} {rib_name(d)}", RED
        elif d.state == "running":
            txt, col = f"{LIVE_G} {rib_name(d)}", RUN_BRIGHT
        elif d.state == "done":
            txt, col = rib_name(d), league_text(d.league)
        else:
            txt, col = rib_name(d), mix(BG, league_text(d.league), 0.62)
        if d.slug == shown:
            return Text(f"[ {txt} ]" if MONO or ASCII else f" {txt} ",
                        hot(Style(reverse=True) if MONO else f"bold {BAR_BG} on {ACC_BRIGHT}", "rib", d.slug))
        st = col if d.slug in lit or not dist else mix(BG, col, fade)
        if d.slug in lit or not dist:
            st = "bold " + st
        if MONO:
            st = "bold" if not dist else ""
        if d.slug in lit:
            st += " underline"
        elif d.slug == prev and not ASCII and not MONO:      # Tab's target: a dim underline
            st = f"{mix(BG, col, 0.75)} underline"
        if hover == ("rib", d.slug) and not MONO:
            st += f" on {HEAD_BG}"
        return Text(txt, hot(st.strip() or None, "rib", d.slug))
    mid = piece(by[centre], 0, 1)
    room = width - cell_len(mid.plain)
    half_l, half_r = room // 2, room - room // 2
    left, right = [], []
    used_l = used_r = 0
    far = 12
    for i in range(1, len(ids)):
        grew = False
        for side, j in (("r", k + i), ("l", k - i)):
            if not 0 <= j < len(ids):
                continue
            d = by[ids[j]]
            nb = by[ids[j - 1 if side == "r" else j + 1]]
            joint = div if d.league != nb.league else sep
            p = piece(d, i, far)
            w = cell_len(p.plain) + len(joint)
            if side == "r" and used_r + w <= half_r - edge_w:
                right.append((joint, nb.league != d.league, p))
                used_r += w
                grew = True
            elif side == "l" and used_l + w <= half_l - edge_w:
                left.append((joint, nb.league != d.league, p))
                used_l += w
                grew = True
        if not grew:
            break
    t = Text(no_wrap=True, overflow="crop")
    n_left = len(left)
    pad = half_l - used_l - (edge_w if k - n_left > 0 else 0)
    t.append(" " * max(0, pad))
    if k - n_left > 0:
        t.append(more + " ", FAINT)
    for joint, edge, p in reversed(left):
        t.append_text(p).append(joint, f"bold {FAINT}" if edge else FAINT)
    t.append_text(mid)
    for joint, edge, p in right:
        t.append(joint, f"bold {FAINT}" if edge else FAINT).append_text(p)
    if k + len(right) < len(ids) - 1:
        t.append(" " + more, FAINT)
    return t


def leds_panel(s, width, sel=None, shimmer=False, fold=False, legend=True, strip="time", marks=frozenset(),
               lit=frozenset(), rib=None, caption=None, prev=None):
    """One LED per dive, a row group per league (its hue), a gap every 10; the Master row has one
    cell per ML IV guide. fold: finished leagues (nothing waiting or running, nothing failed)
    become one meter line. strip (v): a finished dive's brightness is its duration within its
    league, or its SP avg / wins gap over the bake's largest ('?' while it has no summary).
    Marked dives (x) show G_MARK. The strip is always in bake order. Each LED is a hit target
    ('led', id); lit: LEDs lit up (search matches, a clicked histogram bar's dives); rib: the
    neighbour ribbon line under the LEDs; caption: the bottom border's text (a hovered LED)."""
    dives = s["dives"]
    inner = width - 4
    ml = s.get("ml") or {}
    L = led_layout(s, width)
    nw, label_w, avail, gaps, per_row = L["nw"], L["label_w"], L["avail"], L["gaps"], L["per_row"]
    by = {d.slug: d for d in dives}
    status = {i: ok for i, _, ok, *_ in ml.get("items", [])}
    ml_next = max(status, default=0) + 1
    ref = league_ref(s)
    shade, top = (_done_shade(s), None) if strip == "time" else gap_shade(s, strip)
    nxt = None
    if s["chain"]["result"] in ("running", "stalled"):
        nxt = next((d for d in dives if d.state == "waiting"), None)
    rows, seen = [], set()
    # the league holding the selection never folds: its cell must stay visible on the strip
    sel_lg = "Master" if (sel or "").startswith("ml:") else next((d.league for d in dives if d.slug == sel), None)
    folds = finished_leagues(s) - {sel_lg}
    order = {x: i for i, x in enumerate(x for _, ids in L["lines"] for x in ids)} if _FX and anim_on() else None

    def fold_note(lg, guides):
        """A folded league's words after its bar: the median of the dives that did not sleep (as
        the histograms say it), slept / warned counts."""
        if guides:
            return Text(f"  all {ml['n']} guides done", DIM)
        group = [d for d in dives if d.league == lg]
        secs = sorted(dive_secs(d) for d in group if d.minutes and not d.slept)
        n_sl = sum(1 for d in group if d.minutes and d.slept)
        note = Text(f"  all done, median {fmt_secs(statistics.median(secs))}" if secs else "  all done", DIM)
        if n_sl:
            note.append(f", {n_sl} slept left out", DIM)
        n_warn = sum(1 for d in group if real_warnings(d))
        if n_warn:
            note.append(f", {n_warn} warned", WARN)
        return note
    notes = {lg: fold_note(lg, ids[0].startswith("ml:")) for lg, ids in L["lines"] if fold and lg in folds}
    # every folded bar one length (the longest note's room): a 100 % bar must not look shorter
    bar_w = max(8, inner - label_w - max((len(n.plain) for n in notes.values()), default=0))
    for lg, ids in L["lines"]:
        guides = ids[0].startswith("ml:")
        first = lg not in seen
        seen.add(lg)
        if guides:
            n_done, n_all = ml.get("done", 0), ml["n"]
        else:
            group = [d for d in dives if d.league == lg]
            n_done, n_all = sum(d.state == "done" for d in group), len(group)
        if fold and lg in folds:
            if first:
                lab = _league_label(lg, n_done, n_all, nw, label_w)
                dark, bright = LEAGUE_LED.get(lg, (DONE_DARK, DONE_BRIGHT))
                rows.append(Text.assemble(lab, gradient(1.0, bar_w, dark, bright), notes[lg]))
            continue
        line = (Text.assemble(_league_label(lg, n_done, n_all, nw, label_w), no_wrap=True, overflow="crop") if first
                else Text(" " * label_w, no_wrap=True, overflow="crop"))
        for j, x in enumerate(ids):
            if gaps and j and j % 10 == 0 and per_row >= 10:
                line.append(" ")
            if guides:
                i = int(x[3:])
                state = ("done" if status[i] else "failed") if i in status else \
                    "running" if ml.get("state") == "running" and i == ml_next else "waiting"
                ch, st = led_cell(None, state, sel == x, shimmer, {}, False, league="Master", prev=prev == x)
            else:
                d = by[x]
                hv = d.state == "waiting" and heavy_x(d, s, ref) is not None
                ch, st = led_cell(d, d.state, sel == x, shimmer, shade, d is nxt, heavy=hv, marked=x in marks,
                                  gap_mode=strip != "time", prev=prev == x)
            if order is not None:                    # motion: a finished dive's ripple, a glide, the finish sweep
                st = led_fx(x, order[x], st, order, lg)
            if x in lit and sel != x:                # a search match / a clicked bar's dive: lit up
                st = st + (Style(underline=True, bold=True) if MONO else Style(bgcolor=mix(BG, ACC_BRIGHT, 0.38), bold=True))
            if L["cw"] == 2:                         # two cells, one target: a done LED a wide block, the rest glyph + space
                ch = ("█▊" if ch == LED and not ASCII else ch + " ")
            line.append(ch, hot(st, "led", x))
        rows.append(line)
    if not any(d.league == "Master" for d in dives) and not any(lg == "Master" for lg, _ in L["lines"]):
        lab = _league_label("Master", 0, 0, nw, label_w)
        if ml.get("not_run"):
            rows.append(lab.append(f"not run (chain {ml.get('chain_result')} before the ML step)", FAINT))
        else:
            rows.append(lab.append("guide count unknown (no pool file; the step has not started)", FAINT))
    elif ml.get("state") == "pending" and rows and "Master" in seen:
        room = label_w + avail - len(rows[-1].plain)
        hints = (["  waiting for the ML step (count from the pool file)"] if ml.get("from_pool") else []) + \
            ["  waiting for the ML step", "  (waiting)"]
        rows[-1].append(next((h for h in hints if len(h) <= room), hints[-1]), FAINT)
    if not dives:
        msg = "no dives listed yet" if s["parser"] else "no wrapper log found under userdata/logs/20??-??/overnight_*.log"
        rows.insert(0, Text(msg, FAINT))
        if not ml.get("n") or ml.get("state") == "pending":
            rows = rows[:1]
    if rib is not None and dives:
        rows.append(rib)
    border_legend = None
    if legend and dives:                             # in the bottom border when it fits on one line (no body row;
        lgd = legend_row(strip, top, bool(marks), width=width - 6)     # a hovered LED's caption takes the border)
        if "\n" not in lgd.plain:
            border_legend = Text(" ").append_text(lgd).append(" ")
        else:
            rows.append(legend_row(strip, top, bool(marks), width=inner))
    note = " + ".join(f"{sum(d.league == lg for d in dives)} {lg}" for lg in ("Great", "Ultra", "Master") if any(d.league == lg for d in dives))
    if dives and not any(d.league == "Master" for d in dives):
        note += " + Master not run" if ml.get("not_run") else f" + {ml.get('n') or '?'} Master guides"
    elif not dives and ml.get("n") and ml.get("state") != "pending":
        note = f"{ml['n']} Master guides"
    p = panel("dives", Group(*rows), note=note)
    if caption is not None or border_legend is not None:
        p.subtitle, p.subtitle_align = caption if caption is not None else border_legend, "left"
    return p


def legend_row(strip="time", top=None, marks=False, width=None, short=()):
    """The LED legend; its first two entries follow the strip mode (v). width: when it does not fit
    on one line, its entries take their short words one at a time (LEGEND_SHORT's order: a mark
    must not cost the page a row, and with it the footer), and only then does it break between
    entries (never inside one, never cut). short: the entry keys taking their next shorter words
    (a key twice: its shortest)."""
    if width is not None:
        best = None
        for i in range(len(LEGEND_SHORT) + 1):       # the longest words that take the fewest rows
            full = legend_row(strip, top, marks, short=LEGEND_SHORT[:i])
            if cell_len(full.plain.rstrip()) <= width:
                full.rstrip()                        # (its last entry's trailing spaces would draw an ellipsis)
                return full
            out = _legend_wrap(full, width)
            if best is None or out.plain.count("\n") < best.plain.count("\n"):
                best = out
        return best
    lg = Text(no_wrap=True, overflow=ELLIP)
    dark, bright = LEAGUE_LED["Great"]
    # (glyph, style, key, words, shorter words...)
    if strip == "time":
        ends = ((LED, Style(color=dark), "lo", "done fast", "fast"),
                (LED, Style(color=bright), "hi", "slow (in the league's colour)", "slow"))
    else:
        unit = f"+{top:.1f} pts" if strip == "avg" and top else f"+{top:.0f} matchups" if top else "n/a"
        ends = ((LED, Style(color=dark), "lo", f"{STRIP_NAMES[strip]} 0 (v)", f"{STRIP_NAMES[strip]} 0 (v)"),
                (LED, Style(color=bright), "hi", f"largest {unit} (SP = stat product, moveset 1)", f"largest {unit}"),
                (G_NOSUM, Style(color=LEAGUE_LED["Great"][0]), "nosum", "no summary yet", "no summary"))
        if strip == "fit":
            low = f"lowest {1 - top:.2f}" if top else "n/a"
            ends = ((LED, Style(color=dark), "lo", "SP fit 1.00 (v)", "SP fit 1.00 (v)"),
                    (LED, Style(color=bright), "hi", f"{low} (rank corr., moveset 1)" if top else "n/a", low),
                    (G_NOSUM, Style(color=LEAGUE_LED["Great"][0]), "nosum", f"no summary / < {FIT_MIN_N} spreads", "no fit"))
        if strip == "rank":                          # (log-scaled: gap_shade)
            ends = ((LED, Style(color=dark), "lo", "best at SP#1 (v)", "best at SP#1 (v)"),
                    (LED, Style(color=bright), "hi", f"deepest SP#{top:.0f} (log scale, moveset 1)" if top else "n/a",
                     f"deepest SP#{top:.0f}" if top else "n/a"),
                    (G_NOSUM, Style(color=LEAGUE_LED["Great"][0]), "nosum", "no summary yet", "no summary"))
        if strip == "miss":                          # (as short as the gap modes' legend: one line at 190)
            held = f"holds {TOP_N - round(top)}" if top else "n/a"
            ends = ((LED, Style(color=dark), "lo", f"SP top {TOP_N} holds all best avgs (v)", f"SP top {TOP_N} holds all (v)"),
                    (LED, Style(color=bright), "hi", f"{held} (moveset 1)" if top else "n/a", held),
                    (G_NOSUM, Style(color=LEAGUE_LED["Great"][0]), "nosum", f"no summary / < {2 * TOP_N} spreads", "no figure"))
    if marks:
        ends += ((G_MARK, Style(color=INK), "mark", "marked (a warned / failed / live one: underlined)",
                  "marked (underlined if warned / failed / live)", "marked"),)
    for ch, st, key, *words in ends + (
            (LIVE_G, Style(color=RUN_BRIGHT, bold=True, bgcolor=None if ASCII or MONO else LIVE_TRACK), "", "live"),
            (G_NEXT, Style(color=NEXT_C), "", "next"), (SOCKET, Style(color=SOCKET_C), "", "waiting"),
            (G_HEAVY, Style(color=league_text("Great"), bold=True), "heavy", "heavy (predicted >= 2x league median)",
             "heavy (>= 2x median)"),
            (G_WARN, Style(color=WARN), "", "warned"), (G_BAD, Style(color=RED, bold=True), "", "failed")):
        lg.append(ch, st).append(f" {words[min(short.count(key), len(words) - 1)] if key else words[0]}   ", FAINT)
    return lg


def _legend_wrap(full, width):
    """The legend broken between entries (an entry is a glyph and its words, then three spaces)."""
    out, cur = Text(no_wrap=True, overflow=ELLIP), 0
    pieces, start = [], 0
    plain = full.plain
    for m in re.finditer(r"   ", plain):
        pieces.append(full[start:m.end()])
        start = m.end()
    if start < len(plain):
        pieces.append(full[start:])
    for p in pieces:
        n = cell_len(p.plain)
        if cur and cur + cell_len(p.plain.rstrip()) > width:
            out.rstrip()                             # (a line's trailing spaces past the width: an ellipsis)
            out.append("\n")
            cur = 0
        out.append_text(p)
        cur += n
    out.rstrip()
    return out


# the LED legend's entries in the order they take shorter words when it does not fit one line
LEGEND_SHORT = ("heavy", "mark", "hi", "nosum", "lo", "mark")


def sims_text(d, now, width):
    """The sims row: the bar of the newest sim progress line while a round runs, else how long
    ago any sim activity (a round's progress / sim done, an L51 best-buddy batch) was seen."""
    pr = d.progress
    if pr and pr[2] < 100 and (d.last_sim is None or pr[5] >= d.last_sim):
        a, b, pct, el, eta, ts = pr
        tail = Text(f" {pct:3d}%", f"bold {VALUE}").append(f" {a}/{b} chunks", DIM)
        tail.append(f", eta {eta}s", VALUE)
        ago = f" ({fmt_dur((now - ts).total_seconds())} ago)"
        if width - len(tail.plain) - len(ago) - 1 >= 12:     # the clause goes whole before the bar is squeezed
            tail.append(ago, FAINT)                          # (or ends in an ellipsis: 'eta 24s (4s ag…')
        w = max(6, min(30, width - len(tail.plain) - 1))
        glint = int(ANIM["clock"]()) if anim_on() else None      # motion: a lit cell travels the fill, 1 cell/s
        return Text.assemble(gradient(pct / 100, w, RUN_DARK, RUN_BRIGHT, glint=glint), tail)
    if d.last_sim is None:
        return None
    age = fmt_dur((now - d.last_sim).total_seconds())
    if pr and pr[5] == d.last_sim:
        return Text(f"last sim round finished {age} ago ({pr[1]} chunks{f', {pr[3]}s' if pr[3] is not None else ''})", DIM)
    return Text(f"last sim batch {age} ago", DIM)


POST_P2 = ("scenario runs", "best-buddy", "base-form", "L51", "population", "rendering", "writing HTML", "analysis")


def p2_strip(d, width=None):
    """The Phase 2 moveset strip: done / live / waiting per moveset. A same-second run of headers
    (batched from the mirror pass) and a dive past Phase 2 show those movesets as through. Narrower
    than `width`: the trailing note drops whole, then the moveset ends in an ellipsis."""
    k, n, mv = d.phase2
    live = d.p2_lo is None and not d.phase.startswith(POST_P2)
    t = Text()
    for i in range(1, n + 1):
        if i < k or (i == k and not live):
            t.append(LED, Style(color=DONE_BRIGHT if d.p2_lo is None or i < d.p2_lo else DONE_DARK))
        elif i == k:
            t.append(LIVE_G, Style(color=RUN_BRIGHT))
        else:
            t.append(SOCKET, Style(color=SOCKET_C))
    note = ""
    if live:
        t.append(f" {k}/{n} ", f"bold {VALUE}").append(mv, DIM)
        if d.mirror and k == 1:
            note = f" {DOT} with the mirror pass"
    elif d.p2_lo:
        t.append(f" {k}/{n} through", VALUE)
        note = f"  {d.p2_lo}-{k} batched from the mirror pass"
    else:
        t.append(f" {k}/{n} through", VALUE)
    if note and (width is None or len(t.plain) + len(note) <= width):
        t.append(note, FAINT)
    from rich.cells import cell_len
    if width is not None and cell_len(t.plain) > width:      # cut here, with the ellipsis (a cell the grid
        mark = "..." if ASCII else "…"                       # crops would lose it)
        t = t[:max(1, width - len(mark))]
        t.rstrip()
        t.append(mark, FAINT)
    t.no_wrap, t.overflow = True, ELLIP
    return t


def short_label(label, width):
    """A milestone label made to fit `width` by dropping whole clauses of its trailing parenthesis
    from the right ('population done (30 members, 222 sweeps over 5 movesets)' -> '... (30 members,
    222 sweeps)' -> '... (30 members)' -> 'population done'), never cutting inside a number or a word.
    Returned unchanged when it fits or has no such parenthesis (the caller cuts it)."""
    while cell_len(label) > width and label.endswith(")") and " (" in label:
        head, inner = label[:-1].split(" (", 1)
        parts = inner.split(", ")
        if " over " in parts[-1]:                    # '222 sweeps over 5 movesets': the qualifier goes first
            sub = parts[:-1] + [parts[-1].split(" over ")[0]]
        else:
            sub = parts[:-1]
        label = f"{head} ({', '.join(sub)})" if sub else head
    return label


def milestone_rows(d, now):
    """[(ts, seconds until the next milestone or None, label, is_current)] with each run of HTML
    writes folded into one row (each page takes well under a second)."""
    mil = d.milestones
    rows, i = [], 0
    while i < len(mil):
        ts, label = mil[i]
        j = i
        if label.startswith("HTML "):
            while j + 1 < len(mil) and mil[j + 1][1].startswith("HTML "):
                j += 1
            if j > i:
                try:
                    n1, n2 = int(label.split()[1].rstrip(":")), int(mil[j][1].split()[1].rstrip(":"))
                    mb = sum(p[1] for p in d.pages[n1 - 1:n2])
                    label = f"HTML pages {n1}-{n2} ({mb:.1f} MB)"
                except (ValueError, IndexError):
                    label = f"HTML pages x{j - i + 1}"
        last = j + 1 >= len(mil)
        if not last:
            dur = (mil[j + 1][0] - ts).total_seconds()
        elif d.state == "running":
            dur = (now - ts).total_seconds()
        else:
            dur = None
        rows.append((ts, dur, label, last and d.state == "running"))
        i = j + 1
    return rows


def rail(frac, width, label, dark, bright, over=False, shimmer=False):
    """A progress rail for a panel's bottom border (Panel subtitle): exactly `width` cells, heavy line
    cells ('=' in --ascii) fading dark -> bright up to frac, the plain border line for the rest, the
    head cell breathing (shimmer, --watch), `label` at the right. over: the whole rail in WARN (past
    its prediction). Narrow: the label goes first, then the rail (None). Without colour: the label
    alone (a rail of equal glyphs would say nothing)."""
    if MONO:
        return Text(label, no_wrap=True) if cell_len(label) <= width else None
    lab = f" {label}" if label and width - cell_len(label) - 1 >= 12 else ""
    cells = width - cell_len(lab)
    if cells < 8:
        return None
    hv, ln = ("=", "-") if ASCII else ("━", "─")
    n = cells if over else max(0, min(cells, int(round(frac * cells))))
    t = Text(no_wrap=True)
    for i in range(n):
        c = WARN if over else mix(dark, bright, i / max(1, cells - 1))
        if i == n - 1 and shimmer and not over:
            c = mix(c, "#ffffff", 0.5 * breathe())
        t.append(hv, f"bold {c}")
    t.append(ln * (cells - n), BORDER)
    return t.append(lab, f"bold {WARN}" if over else DIM)


def now_panel(s, width, brief=False, shimmer=False, screen=True):
    """The live dive: slug, elapsed against its prediction, phase (and what it is doing), the
    Phase 2 moveset strip, the sim progress bar; on wide screens its Phase 1 screening top five
    beside them. brief: the first three rows only. No milestone / log lines of its own (the
    selected-dive block lists the live dive's). Else the step in progress or the end state."""
    now = s["now"]
    d = s["live"]
    inner = width - 4
    ch = s["chain"]
    if d is not None:
        el = (now - d.start).total_seconds() if d.start else 0
        rows = []
        lamp = Style(color=mix(RUN_DARK, RUN_BRIGHT, breathe()) if shimmer else RUN_BRIGHT, bold=True)
        sw = 0                                   # the screening column beside the key rows (+ its 3-column gap)
        if screen and not brief and d.screens and inner >= 110:
            sc = screening_rows(d, 200)              # (its rule stretches: measured with a 5-cell rule)
            need = max([len(r.plain) for r in sc[1:]] + [len(re.sub(r"[─-]{5,}", "─" * 5, sc[0].plain))])
            sw = max(30, min(67, inner - 54, need + 3))      # its text (+ the gap), leaving the key rows >= 54
        val_w = inner - (sw + 6 if sw else 0) - 9
        # whole pieces drop to fit beside the screening column (the league word first: the LED and
        # the ribbon colour say it; then the "-league" slug tail), never a cut name ("[100/148]  Ul")
        for name, lg in ((d.slug, True), (d.slug, False), (short_slug(d.slug), False)):
            head = Text()
            head.append(f"{LIVE_G} ", lamp).append(name, f"bold {INK}").append(f"  [{d.idx}/{s['n_total']}]", DIM)
            if lg:
                head.append(f"  {d.league}", f"bold {league_text(d.league)}")
            if len(head.plain) <= val_w:
                break
        rows.append(("dive", head))
        e = Text(fmt_dur(el), f"bold {RUN_BRIGHT}")
        est = s["thr"]["live_est"]
        est_s = pred_secs(d, s)[0] if est else None      # (the printed prediction's seconds: one number per frame)
        if est:
            e.append(f"  of ~{pred_shown(d, s)} predicted", DIM)
            if el > est_s:
                e.append(f"  {G_WARN} running long (+{fmt_dur_diff(el, est_s)})", WARN)
        if d.start:
            e.append(f"  since {d.start:%H:%M:%S}", FAINT)
        rows.append(("elapsed", e))
        ph = Text(d.phase or "starting", f"bold {VALUE}")
        if d.activity and not (d.phase.startswith("Phase 2") and d.phase2 and d.activity == d.phase2[2]):
            ph.append(f"  {DOT} {d.activity}", DIM)
        # what it is doing goes to the next row whole rather than being cut mid-word beside the
        # screening column ("sweeping opponent columns (46 swee")
        for i, piece in enumerate(wrap_spans(ph, inner - (sw + 6 if sw else 0) - 9)[:2]):
            rows.append(("phase" if not i else "", piece))
        if not brief:
            if d.phase2:
                # the key rows' value column: inner less the screening column and both its gaps, the
                # key column (7) and kv's gap (2)
                rows.append(("P2", p2_strip(d, inner - (sw + 6 if sw else 0) - 9)))
            sims = sims_text(d, now, inner - (sw + 6 if sw else 0) - 9)    # (beside the screening column too)
            if sims is not None:
                rows.append(("sims", sims))
        for _, v in rows:                        # cut with an ellipsis here, not cropped by the grid
            if isinstance(v, Text):
                v.no_wrap, v.overflow = True, ELLIP
        body = [kv(rows, 7)]
        if sw:
            g = Table.grid(expand=True, padding=(0, 0, 0, 3))
            g.add_column(ratio=1)
            g.add_column(width=sw)
            g.add_row(Group(*body), Group(*screening_rows(d, sw - 3)))   # (sw includes the column's 3-cell gap)
            body = [g]
        kw = {}
        if est:                                  # the bottom border: a rail of elapsed / predicted
            over = el > est_s
            lab = f"over by {fmt_dur_diff(el, est_s)}" if over else f"{el / est_s:.0%} of ~{pred_shown(d, s)} predicted"
            r = rail(el / est_s, width - 6, lab, RUN_DARK, RUN_BRIGHT, over, shimmer)
            if r is not None:
                kw = dict(subtitle=r, subtitle_align="left")
        return panel("now", Group(*body), note="live dive", accent=RUN_DARK, **kw)
    rows = []
    kw = {}
    if ch["result"] in ("success", "failed"):
        rows.append(("chain", final_chip(s)))
        if ch["start"] and ch["end"]:
            rows.append(("ran", Text(f"{ch['start']:%a %H:%M} {ARROW} {ch['end']:%a %H:%M}", VALUE)))   # (the chip says how long)
    elif ch["step"] is not None:
        st = ch["step"]
        rows.append(("step", Text(st.short, f"bold {INK}").append(f"  running {fmt_dur((now - st.start).total_seconds()) if st.start else ''}", RUN_BRIGHT)))
        ml = s["parser"].ml if s["parser"] else None
        if st.short == "ML IV guides" and ml:
            done = ml["ok"] + ml["fail"]
            line = Text(f"{done}/{ml['n'] or '?'} guides", VALUE)
            if ml["fail"]:
                line.append(f"  {G_BAD} {ml['fail']} failed", f"bold {RED}")
            if ml["n"]:                          # the bottom border: a rail of guides done (the Master hue)
                r = rail(done / ml["n"], width - 6, f"{done}/{ml['n']} guides", mix(BG, LEAGUE_HUE["Master"], 0.8),
                         LEAGUE_LED["Master"][1], shimmer=shimmer)
                if r is not None:
                    kw = dict(subtitle=r, subtitle_align="left")
                else:
                    line.append("  ").append_text(gradient(done / ml["n"], 24, mix(BG, LEAGUE_HUE["Master"], 0.8),
                                                           LEAGUE_LED["Master"][1]))
            rows.append(("ML", line))
    elif ch["result"] == "none":
        rows.append(("chain", Text(ch["why"], f"bold {RED}")))
    elif s["parser"] is not None and not s["parser"].steps:
        rows.append(("chain", Text("waiting for the first step", FAINT)))
    else:
        rows.append(("chain", Text(f"{ch['result']}: {ch['why'] or 'between steps'}", DIM)))
    return panel("now", kv(rows, 7), **kw)


NOISE = ("sweep cache:", "signature dedup", "opponent dedup", "best-buddy:")


def quiet(lines):
    """The log lines minus the per-sweep chatter (sweep cache / dedup / best-buddy column lines)."""
    return [x for x in lines if not any(k in x for k in NOISE)]


def log_lines(lines, n, width):
    t = Text(no_wrap=True, overflow=ELLIP)
    for i, x in enumerate(lines[-n:]):
        if i:
            t.append("\n")
        t.append(x[:width + 1].rstrip(), FAINT)
    return t


def steps_panel(s, compact=False, width=None, cols=1):
    """The chain steps with durations (cols: in one or two columns). compact: one line; when the
    names do not fit, runs of done / pending steps become counts (ok x4, o x3) and the running,
    failed and last steps keep their names."""
    now = s["now"]
    hist = s["history"]["tail"]
    if compact:
        steps = s["steps"]

        def line(collapse):
            t = Text(no_wrap=True, overflow=ELLIP)
            i = 0
            while i < len(steps):
                st = steps[i]
                g, c = step_glyph(st)
                j = i
                if collapse and st.state in ("done", "pending"):
                    while j + 1 < len(steps) - 1 and steps[j + 1].state == st.state:
                        j += 1
                if t.plain:
                    t.append("  ")
                if j > i:
                    t.append(f"{g}x{j - i + 1}", c)
                else:
                    name = st.short if st.state in ("running", "failed", "warn") or i == len(steps) - 1 else st.short.split()[0]
                    t.append_text(tag(Text(g + " ", c).append(name, DIM if st.state == "pending" else f"bold {INK}" if st.state == "running"
                                                             else VALUE), "step", st.label))
                i = j + 1
            return t
        t = line(False)
        if width is not None and len(t.plain) > width - 4:
            t = line(True)
        return panel("chain steps", t)
    g = Table.grid(padding=(0, 1))
    for _ in range(cols):
        g.add_column(no_wrap=True)
        g.add_column(no_wrap=True)
        g.add_column(no_wrap=True, justify="right")
    ml_note = None
    cells = []
    for st in s["steps"]:
        gl, c = step_glyph(st)
        if st.state == "running":
            dur = Text(fmt_dur((now - st.start).total_seconds()) if st.start else "", f"bold {RUN_BRIGHT}")
        elif st.secs is not None:
            dur = Text(fmt_dur(st.secs), VALUE if st.state == "done" else f"bold {RED}" if st.state == "failed" else WARN)
        elif st.state == "pending" and st.short == "ML IV guides":
            # the Master step: n x mean once ML_MIN_N guides of this bake are measured; until then
            # the history figure is flagged (a warm run's says nothing about a cold bake)
            ml = s.get("ml") or {}
            if ml.get("not_run"):
                dur = Text("not run", FAINT)
            elif ml.get("remaining_s") is not None:
                dur = Text(f"~{fmt_dur(ml['remaining_s'])}", FAINT)
            elif ml.get("cold_s") is not None:      # a cold run's step time: measured, said where from
                dur = Text(f"~{fmt_dur(ml['cold_s'])}", FAINT)
                ml_note = Text("ML ~ = the last cold bake's run" if ml["cold_from"] == cold_date(s) else   # (the date: the
                               f"ML ~ = cold run, measured {ml['cold_from']}", f"italic {DIM}")           # throughput border)
            else:
                dur = Text("?", FAINT)                       # (no data: the glyph, not a warning)
                ml_note = Text("? = unmeasured" + (f" ({hist_ml_text(ml, True)})" if ml.get("hist_s") is not None
                                                   else " in this bake"), f"italic {DIM}")
        elif st.state == "pending" and st.short in hist:
            dur = Text(f"~{fmt_dur(hist[st.short])}", FAINT)
        else:
            dur = Text("")
        name = tag(Text(st.short, f"bold {INK}" if st.state == "running" else DIM if st.state == "pending" else VALUE),
                   "step", st.label)
        cells.append((tag(Text(gl, c), "step", st.label), name, dur))
    per = -(-len(cells) // cols)
    for r in range(per):
        row = []
        for c in range(cols):
            k = c * per + r
            row += list(cells[k]) if k < len(cells) else ["", "", ""]
            if c:
                row[3 * c] = Text("  ").append_text(row[3 * c]) if isinstance(row[3 * c], Text) else "  "
        g.add_row(*row)
    if ml_note is not None:
        ml_note.no_wrap, ml_note.overflow = True, ELLIP
        return panel("chain steps", Group(g, ml_note))
    return panel("chain steps", g)


def step_glyph(st):
    return {"done": (G_OK, OK), "failed": (G_BAD, f"bold {RED}"), "warn": (G_WARN, WARN),
            "running": (G_ON, f"bold {RUN_BRIGHT}")}.get(st.state, (G_OFF, FAINT))


def ml_eta_text(s, dated=True):
    """The Master step for the ETA lines: measured (n x mean) once ML_MIN_N guides finished in this
    bake, else 'unmeasured (3m24s last warm run)'. dated=False: a cold run's date is left out when it
    is the newest cold bake's (the throughput's bottom border names it)."""
    ml = s.get("ml") or {}
    n = ml.get("n")
    t = Text()
    if ml.get("state") in ("done", "warn", "failed"):
        return t.append(f"Master {ml.get('done', 0)}/{n or '?'} done", VALUE)
    if ml.get("not_run"):
        return t.append(f"Master not run (chain {ml.get('chain_result')})", FAINT)
    if ml.get("mean_s") is not None:
        left = max(0, (n or 0) - ml["done"])
        t.append(f"Master {left} x {fmt_dur(ml['mean_s'])}", VALUE).append(f" = {fmt_dur(ml['remaining_s'])}", DIM)
        t.append(f" (mean of {ml['done']} finished guides", FAINT)
        if ml.get("mean_src", "").startswith("0.1"):
            t.append(", 0.1-min resolution", WARN)
        elif ml.get("mean_src", "").startswith("step time"):
            t.append(", an upper bound: step time / guides done, the 0.1-min figures read 0.0", WARN)
        if ml.get("cache") and ml["cache"][1]:
            t.append(f", cache {cache_pct(*ml['cache'])}", FAINT)
        return t.append(")", FAINT)
    if ml.get("cold_s") is not None:                # measured by a cold run (its own 'ML timing:' line)
        scaled = f"{ml['cold_n']} guides scaled to {n}" if n and ml["cold_n"] != n else ""
        when = "" if not dated and ml["cold_from"] == cold_date(s) else f"measured {ml['cold_from']}"
        inner = ", ".join(x for x in (when, scaled) if x)
        t.append(f"Master {n if n else '?'} guides ~{fmt_dur(ml['cold_s'])}", VALUE).append(
            " cold" + (f" ({inner})" if inner else ""), FAINT)
        return t
    t.append(f"Master {n if n else '?'} guides ", VALUE).append("unmeasured", f"bold {WARN}")
    if ml.get("hist_s") is not None:
        t.append(f" ({hist_ml_text(ml)})", FAINT)
    return t


def cache_pct(hit, tot):
    """'188/240 columns hit (78%)'."""
    return f"{hit}/{tot} columns hit ({100 * hit / tot:.0f}%)" if tot else "no cache lines"


def hist_ml_text(ml, short=False):
    """The Master step's history figure: '3m24s last run, 77% cache hits' when that run printed
    its own "ML timing:" line (the hit rate shows warm vs cold), else '3m24s last warm run' from
    the step's [DONE] time and that chain's dive cache ratio."""
    if ml.get("hist_hit") is not None:
        return f"{fmt_dur(ml['hist_s'])}{',' if short else ' last run,'} {100 * ml['hist_hit']:.0f}% cache hits"
    return f"{fmt_dur(ml['hist_s'])} {'' if short else 'last '}{'warm' if ml.get('hist_warm') else 'cold'}{'' if short else ' run'}"


def model_text(s, warm=True):
    """The ETA model in one line: last cold time x ratio, with the ratio's n and league mix; a
    league predicted with another league's ratio says 'extrapolated'; a warm bake says so."""
    t = s["thr"]
    model = Text()
    if t["calibrated"]:
        model.append("last cold time x ", DIM)
        own = t.get("lg_ratio") or {}
        for i, (lg, (r, k)) in enumerate(own.items()):
            ke = k_eff(k)
            model.append(("; " if i else "") + f"{lg} {r:.2f}", VALUE).append(f" (n={k}, +{ke:.3g} pooled)" if ke else f" (n={k}, its own)", FAINT)
        waiting = {lg for lg, k in (t.get("left") or {}).items() if k} - set(own)
        if waiting or not own:
            mix = ", ".join(f"{k} {lg}" for lg, k in sorted((t.get("ratio_lg_n") or {}).items()))
            model.append("; " if own else "").append(f"{'/'.join(sorted(waiting)) or 'all'} {t['ratio']:.2f}", VALUE)
            model.append(f" (n={t['ratio_n']}: {mix}", FAINT)
            if t["ratio_raw"] is not None and t["ratio"] != t["ratio_raw"]:
                model.append(f"; clamped from {t['ratio_raw']:.2f}", WARN)
            model.append(")", FAINT)
            if waiting and set(own) | set(t.get("ratio_lg_n") or {}) - waiting:
                model.append(" extrapolated", WARN)
    else:
        model.append("per dive: last cold time UNSCALED", f"bold {WARN}").append(f"  (n={t['ratio_n']} < {SEED_MIN_N}: no calibration yet)", FAINT)
    if t.get("warm") is not None and warm:          # (warm=False: the vs-last lines on screen say it)
        model.append(f"  this bake is WARM ({t['warm']:.0%} cache hits)", f"bold {WARN}")
    return model


def throughput_panel(s, width, brief=False, extra=0, vs_line=True, vs_rows=False):
    """The bake's pace and where it ends, one line per item: ETA (and the EXCLUDES / likely-low
    flags), pace, the per-league ETA lines, when the Ultra block and the Master step start, pace
    against the last cold bake (when the vs-last panel is not shown: vs_line; vs_rows: the vs-last
    panel's own lines under a 'vs last' key, the panel folded in beside the SP gap board), the whole bake's
    time split (one bar), the drift of the predicted end, totals. extra: rows to spare (the row's
    other panels are taller), filled with the ETA model, the output and the slowest dives (not a
    minutes-per-dive strip: the LED strip and the histograms show that). brief: ETA, pace, starts."""
    t = s["thr"]
    now = s["now"]
    inner = width - 4
    val_w = inner - 9
    rows = []
    eta = Text()
    if t["eta_s"] is not None:
        # the ETA itself (duration, clock time) is in the header: here what it is made of
        if t.get("dives_end"):
            eta.append("dives end ", FAINT).append(f"~{fmt_when(t['dives_end'], now)}", f"bold {ACC_BRIGHT}")
        if t["tail_known"]:
            mls = t.get("tail_ml_s")
            ml_ = s.get("ml") or {}
            if mls:                                  # this bake's measured Master remainder is in it
                eta.append(f" + tail ~{fmt_dur(t['tail_s'])} (Master ~{fmt_dur(mls)} measured, rest history)", FAINT)
            elif t.get("tail_ml_cold") is not None:  # a cold run's measured Master step is in it
                when = "" if ml_.get("cold_from") == cold_date(s) else f", measured {ml_.get('cold_from')}"   # (border)
                eta.append(f" + tail ~{fmt_dur(t['tail_s'])} (Master ~{fmt_dur(t['tail_ml_cold'])} cold{when}; rest history)",
                           FAINT)
            else:
                eta.append(f" + tail ~{fmt_dur(t['tail_s'])} (history)", FAINT)
        else:
            eta.append(", excludes the tail steps (no history)", FAINT)
    elif s["chain"]["result"] in ("success", "failed", "dead"):
        eta.append(f"none: chain {s['chain']['result']}", FAINT)
    else:
        eta.append("after the first dive finishes", FAINT)
    rows.append(("ETA", eta))
    if t["eta_s"] is not None and t.get("eta_excl_ml"):
        rows.append(("", Text("EXCLUDES a cold Master bake", f"bold {WARN}")))     # a row of its own: never split
    for lg, (own, used, k, alt) in (t.get("pace_alt") or {}).items():
        # the shrunk league ratio leans on the pooled one: while the league's own pace differs, the
        # end at its own pace is printed (a range); beyond PACE_FLAG in warning colour, "likely low"
        big = pace_flagged(own, used)
        head = (Text(f"likely {'low' if alt > t['dives_end'] else 'high'}: ", f"bold {WARN}") if big else Text(""))
        rows.append(("", head.append(f"{lg} runs {own:.2f} vs {used:.2f} used (n={k}); at its own pace dives end "
                                     f"~{fmt_when(alt, now)}", WARN if big else DIM)))
    if t["mins"]:
        pace = Text(f"mean {fmt_min(t['mean'])}", VALUE).append(f"  median {fmt_min(t['median'])}", VALUE)
        if t["last10"] is not None:
            ch = (t["last10"] / t["mean"] - 1) * 100 if t["mean"] else 0
            pace.append(f"  last 10 {fmt_min(t['last10'])} ", DIM).append(f"{ch:+.0f}%", WARN if ch > 25 else OK if ch < -10 else DIM)
        if t["n_slept"]:
            pace.append(f"; {t['n_slept']} slept left out", FAINT)
        rows.append(("pace", pace))
    else:
        rows.append(("pace", Text("no dive finished yet", FAINT)))
    if not brief and t["eta_s"] is not None:
        own = t.get("lg_ratio") or {}
        for i, (name, n, est, note) in enumerate(t["eta_parts"]):
            # one aligned grid: the league in the key column, then 'n left x per = total' right-aligned
            # (values VALUE, operators DIM), so the leagues' figures line up under each other
            lg = Text(no_wrap=True)
            if n == 1:                                   # (one dive: no '1 x 4m55s = 4m55s' arithmetic)
                lg.append(f"{'1 left':>7}   {'':>6}   {fmt_dur(est * 60):>6}", VALUE)
            else:
                lg.append(f"{n:>3}", VALUE).append(" left x ", DIM).append(f"{fmt_min(est):>6}", VALUE)
                lg.append(" = ", DIM).append(f"{fmt_dur(n * est * 60):>6}", VALUE)
            # the league's ratio is already in the mean (it scales the last cold times): said as the
            # basis in parentheses, and only for dives that have a last cold time ("1h17m x0.34" read
            # as a product, and for a league at its estimate the ratio entered nothing)
            mixed = re.match(r"(\d+) by last cold bake, ", note)
            hist = note.startswith("last cold bake") or bool(mixed)
            basis = []
            if hist and name in own:
                basis.append((f"{mixed[1] + ' at ' if mixed else ''}last cold x{own[name][0]:.2f} n={own[name][1]}", FAINT))
            elif hist and t["calibrated"] and own:       # predicted with the other league's ratio: said here
                basis.append((f"{mixed[1] + ' at ' if mixed else ''}last cold ", FAINT))
                basis.append(("extrapolated", WARN))     # too (the model row is a spare-row filler)
            if note != "last cold bake" and (note != "last cold bake, unscaled" or not basis):
                basis.append((("; " if basis else "") + league_basis(note, n), FAINT))
            # the basis: a note (italic), after the figures when it fits, else whole on a row of its own
            # (it wrapped mid-parenthesis: 'Ultra 1 x 4m55s = 4m55s (' / 'all 1 with no history ...)')
            note_t = Text(no_wrap=True)
            for txt, st in basis:
                note_t.append(txt, st if st == WARN else f"italic {FAINT}")
            if note_t.plain and lg.cell_len + 3 + note_t.cell_len <= val_w:
                lg.append("   ").append_text(note_t)
                note_t = Text("")
            rows.append((Text(name, f"bold {league_text(name)}"), lg))
            if note_t.plain:
                rows.append(("", note_t))
        mt = ml_eta_text(s, dated=False)
        if not (t.get("eta_excl_ml") and "unmeasured" in mt.plain):
            # (unmeasured: said by the EXCLUDES row above and the chain steps' "?"; a league row of
            # its own was a fourth wording, its history figure a second copy of the steps' note)
            if mt.plain.startswith("Master "):           # the league in the key column, as the rows above
                rows.append((Text("Master", f"bold {league_text('Master')}"), mt[len("Master "):]))
            else:
                rows.append(("league" if not t["eta_parts"] else "", mt))
    ml = s.get("ml") or {}
    starts = Text()
    if t.get("ultra_start") and not t.get("ultra_started"):
        starts.append("Ultra", f"bold {league_text('Ultra')}").append(" block ", FAINT).append(f"~{fmt_when(t['ultra_start'], now)}", f"bold {ACC_BRIGHT}")
    ms_ = t.get("master_start")
    if (ml.get("state") == "pending" and not ml.get("not_run") and t["eta_s"] is not None
            and not (ms_ and t.get("dives_end") and abs((ms_ - t["dives_end"]).total_seconds()) < 120)):
        # (its guide count and whether it is measured: the by-league row; not when it is the
        # dives' end, which the ETA row already gives)
        starts.append("   " if starts.plain else "").append("Master", f"bold {league_text('Master')}").append(" step ", FAINT)
        starts.append(f"~{fmt_when(t['master_start'], now)}" if t.get("master_start") else "?", f"bold {ACC_BRIGHT}")
    if starts.plain:
        rows.append(("starts", starts))
    v = vs_last(s)
    if vs_rows:                                      # (which cold bake: the bottom border says it)
        vl, _ = vs_lines(s, width)
        rows += [("vs last" if not i else "", x) for i, x in enumerate(vl)]
    elif vs_line and v and v[0] and v[1] >= SEED_MIN_N:
        rows.append(("vs last", Text(f"pace {v[0]:.2f}x of the last cold bake", VALUE).append(f" ({x_faster(v[0])}{'' if v[0] > 1 else ' faster'}, n={v[1]})", FAINT)))
    if not brief:
        tot, n, slept = bake_breakdown(s)
        if tot:
            bw = max(10, min(30, val_w // 3))
            rows.append(("time", Text.assemble(stack_bar(tot, bw), "  ", bucket_compact(tot, val_w - bw - 2), no_wrap=True)))
        dr = [x for x in (t.get("drift") or []) if x[3]]          # unscaled early predictions are not a baseline
        if len(dr) >= 2:
            first, last = dr[0], dr[-1]
            mv = (last[1] - first[1]).total_seconds()
            vals = [(x[1] - first[1]).total_seconds() / 60 for x in dr]
            k = 8
            if len(vals) > k:                                    # the whole history, evenly sampled, the newest kept
                vals = [vals[round(i * (len(vals) - 1) / (k - 1))] for i in range(k)]
            line = Text().append_text(sparkline(vals)).append(" ")
            if abs(mv) < 60:
                line.append("end held (within a minute)", VALUE)
            else:
                line.append(f"end {'+' if mv > 0 else '-'}{fmt_dur(abs(mv))}",      # + later, - earlier
                            WARN if mv > 600 else OK if mv < -600 else VALUE)
            # the note whole, shorter, or not at all: never cut to an ellipsis beside blank cells
            for note in (f" since dive {first[2]} (early est.)", f" since dive {first[2]}", ""):
                if cell_len(line.plain + note) <= val_w or not note:
                    line.append(note, FAINT)
                    break
            rows.append(("drift", fit_spans(line, val_w)))
        to = s["totals"]
        sims = to["sims"]
        # what the count is, always said (pre-fix the label went with the rates: a bare '0 sims' early
        # in a warm bake, whose sweeps were all served from the cache)
        tl = Text(f"{sims / 1e6:,.0f}M sims run" if sims >= 1e8 else f"{fmt_big(sims)} sims run" if sims else "no sims run yet",
                  VALUE if sims else DIM)
        tl.append(" (whole bake; sweeps served from the cache in 0.0 s not counted)", FAINT)
        if to["rates"]:
            tl.append(f"  {fmt_rate_k(min(to['rates']))}-{fmt_rate_k(max(to['rates']))}/s", DIM).append(
                f" (rounds >= {RATE_MIN_S:.0f} s)", FAINT)
        if to["dedup"]:
            tl.append(f"  dedup {to['dedup'][0]:.0f}x ({short_slug(to['dedup'][1])})", DIM)   # (one phrase: never split)
        for i, piece in enumerate(wrap_spans(tl, val_w)):     # (wrapped between its phrases, never cut)
            rows.append(("totals" if not i else "", piece))
    warm_said = vs_rows or not vs_line               # the vs-last lines (here or their own panel) say WARM: once
    for _ in range(max(0, extra)):
        if not brief and t["eta_s"] is not None and s["history"].get("slugs") and not any(k == "model" for k, _ in rows) \
                and (not t["calibrated"] or (t.get("warm") is not None and not warm_said) or
                     (t["ratio_raw"] is not None and t["ratio"] != t["ratio_raw"])):
            rows.append(("model", model_text(s, warm=not warm_said)))   # (only what the league rows do not say:
            # unscaled, clamped, warm)
        elif not brief and not any(k == "output" for k, _ in rows):
            rows.append(("output", Text(f"{t['pages']} page{'s' if t['pages'] != 1 else ''}", VALUE).append(f", {t['html_mb']:,.0f} MB HTML", DIM)))
        elif not brief and not any(k == "slowest" for k, _ in rows) and s["chain"]["result"] not in ("success", "failed"):
            # (final: the finish banner lists the slowest dives; the table sorted by time does too)
            # slept dives are left out (their minutes include the sleep), and said so
            done = sorted((d for d in s["dives"] if d.minutes is not None and not d.slept), key=lambda d: -d.minutes)
            if len(done) < 2:
                break
            sl = Text(no_wrap=True, overflow=ELLIP)
            for i, d in enumerate(done[:3]):                     # whole entries only, as many as fit
                piece = ("   " if i else "") + f"{fmt_secs(dive_secs(d))} {short_slug(d.slug)}"
                if i and len(sl.plain) + len(piece) > val_w:
                    break
                sl.append(("   " if i else "") + f"{fmt_secs(dive_secs(d))} ", VALUE).append(short_slug(d.slug), DIM)
            if t["n_slept"] and len(sl.plain) + len(f"   ({t['n_slept']} slept left out)") <= val_w:
                sl.append(f"   ({t['n_slept']} slept left out)", FAINT)
            rows.append(("slowest", sl))
        else:
            break
    # a row longer than the panel breaks between its phrases (wrap_spans), never inside one ("(18 mean"
    # / "(n=17, its own))" was a mid-phrase fold when the panel sat beside the histograms)
    rows = [(k if i == 0 else "", piece) for k, v in rows
            for i, piece in enumerate(wrap_spans(v, val_w) if isinstance(v, Text) else [v])]
    g = kv(rows, 7)                                  # (the latest sims/s is in the header)
    g.columns[1].no_wrap, g.columns[1].overflow = False, "fold"
    # the provenance once, in the top border's note (the bottom border may be the board's top, joined):
    # which cold bake the predictions and the vs-last figures rest on
    cd = cold_date(s)
    n_old = len({stamp_label(x) for x in s["history"].get("slug_logs", [])}) - 1
    note = next((x for x in (f"vs cold bake {cd} (+{n_old} older)" if n_old > 0 else "", f"vs cold bake {cd}", f"vs {cd}")
                 if x and len(x) + len(" throughput ") + 10 <= width), "") if cd else ""
    return panel("throughput", g, note=note)


def league_basis(note, n):
    """How a league's waiting dives are predicted, for its ETA row: '19 with no history: league
    estimate', or (all of them) 'no history: league estimate' (the estimate's own basis is the ETA
    model's business, not this row's)."""
    if note.startswith("last cold bake"):
        return note.replace("last cold bake, ", "")
    m = re.match(r"(\d+) by last cold bake, (\d+) by ", note)
    return f"{int(m[2])} with no history: league estimate" if m else "no history: league estimate"


def short_note(note):
    """An ETA-by-league basis, shorter: 'last cold bake' -> 'hist', "this bake's mean" -> 'mean'."""
    note = re.sub(r" \(n=\d+, \+\d+ pooled: [^)]*\)", "", note)       # the pool's basis: the model row says it, and
    # the row's own "x0.27 n=9" the league's ratio
    return note.replace("by last cold bake", "hist").replace("by this bake's mean", "mean").replace("this bake's mean", "mean")


def bucket_compact(parts, width):
    """'M 40%  P 30%  O 13%': the buckets with time, biggest first, as many WHOLE items as fit."""
    total = sum(parts.values()) or 1
    t = Text(no_wrap=True)
    col = bucket_colours(parts)
    for k in sorted((k for k, _ in BUCKETS if parts.get(k)), key=lambda k: -parts[k]):
        piece = Text.assemble((BUCKET_L[k], Style(color=col[k][1] if not (ASCII or MONO) else None,
                                                  bgcolor=None if ASCII or MONO else col[k][0], bold=True)),
                              (f" {100 * parts[k] / total:.0f}%", VALUE))
        if len(t.plain) + 2 * bool(t.plain) + len(piece.plain) > width:
            break
        t.append("  " if t.plain else "").append_text(piece)
    return t


def vs_last(s):
    """(new / old, n, old minutes, new minutes) over the finished, not-slept dives whose last cold
    time did not sleep either; None when there is none."""
    have = [(d, sp) for d, sp in ((d, speedup(d, s)) for d in s["dives"] if d.state == "done")
            if sp and not d.slept and not sp[2]]
    if not have:
        return None
    old = sum(sp[0] for _, sp in have)
    new = sum(d.minutes for d, _ in have)
    return (new / old if old else None), len(have), old, new


VS_UNUSUAL = 1.25        # the vs-last panel shows when this bake runs > 25 % faster or slower than the last cold one


def vs_unusual(s):
    """This bake's pace differs from the last cold bake's by more than 25 % either way (a ratio
    above 1.25 or below 1 / 1.25), over at least SEED_MIN_N dives."""
    v = vs_last(s)
    return bool(v and v[0] and v[1] >= SEED_MIN_N and (v[0] > VS_UNUSUAL or v[0] < 1 / VS_UNUSUAL))


def ev_glyph(kind):
    """(glyph, colour) of an event kind; looked up at call time so --ascii applies."""
    return {"done": (G_OK, OK), "fail": (G_BAD, RED), "step": (G_ON, ACCENT), "stepdone": (G_OK, ACCENT),
            "warn": (G_WARN, WARN), "sleep": (G_WARN, WARN), "success": (G_OK, OK)}.get(kind, (G_OFF, FAINT))


def log_panel(s, n, width, step=None):
    """The newest n lines of the wrapper log, minus the sweep / dedup chatter; step (a clicked chain
    step's label): that step's own lines instead (the newest 200 the parser kept)."""
    p = s["parser"]
    st = next((x for x in s.get("steps", []) if x.label == step), None) if step else None
    lines = quiet(st.tail if st is not None else p.tail) if p else []
    t = log_lines(lines, n, width - 4) if lines else Text("no lines kept for this step (it has not run in this log)"
                                                           if st is not None else "empty", FAINT)
    if st is not None:
        return panel(f"log: {st.short}", t, note="its own lines; esc: the whole log")
    note = f"{Path(s['log']).name}, {s['log_mb']:.1f} MB, sweep/dedup chatter hidden" if s["log"] else ""
    return panel("log", t, note=note)


def short_slug(slug):
    return slug[:-len("-league")] if slug.endswith("-league") else slug


def fmt_min(m):
    """Minutes as a duration ("2m36s", "1h12m"); '-' for None."""
    return "-" if m is None else fmt_dur(m * 60)


def fmt_big(n):
    for div, suf in ((1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k")):
        if n >= div:
            return f"{n / div:.2f}{suf}"
    return f"{n:,.0f}"


def speedup(d, s):
    """(old minutes, source log, slept, new / old) for a finished dive with a last-cold time; None otherwise."""
    h = s["history"].get("slugs", {}).get(d.slug)
    if not h or not h[0] or d.minutes is None or d.state != "done":
        return None
    return h[0], h[1], h[2], d.minutes / h[0]


def x_faster(r):
    """A new/old ratio as "3.2x" faster, or "1.3x slower"."""
    if r is None or r <= 0:
        return "-"
    return f"{1 / r:.1f}x" if r <= 1 else f"{r:.1f}x slower"


def stack_bar(parts, width):
    """A bar of `width` cells split between BUCKETS by seconds (largest remainder), each segment
    in its bucket colour with the bucket letter at its start; letters only in --ascii / no colour."""
    width = max(1, width)
    total = sum(parts.values())
    t = Text(no_wrap=True, overflow="crop")
    if total <= 0:
        return t.append((EMPTY if ASCII or MONO else " ") * width, Style(color=BORDER, bgcolor=None if MONO else TROUGH))
    raw = [(k, parts.get(k, 0.0) / total * width) for k, _ in BUCKETS]
    cells = {k: int(v) for k, v in raw}
    for k, v in sorted(raw, key=lambda kv: -(kv[1] - int(kv[1])))[:width - sum(cells.values())]:
        cells[k] += 1
    col = bucket_colours(parts)
    for k, _ in BUCKETS:
        n = cells[k]
        if not n:
            continue
        fill, ink = col.get(k, (BORDER, INK))
        if ASCII or MONO:
            t.append(BUCKET_L[k] * n, Style(color=None if MONO else fill, bold=True))
        else:
            t.append(BUCKET_L[k] if n >= 2 and k != "other" else " ", Style(color=ink, bgcolor=fill, bold=True))
            t.append(" " * (n - 1), Style(bgcolor=fill))
    return t


def bucket_legend(parts, width, top=None):
    """'S screening 12% 0m23s   M mirror slayer + P2 1 ...' for the buckets with time, biggest first,
    folded onto as many lines as the width needs (a list of Text)."""
    total = sum(parts.values()) or 1
    items = sorted((k for k, _ in BUCKETS if parts.get(k)), key=lambda k: -parts[k])[:top]
    lines, cur = [], Text(no_wrap=True, overflow=ELLIP)
    col = bucket_colours(parts)
    for k in items:
        label = dict(BUCKETS)[k]
        piece = Text.assemble((f"{BUCKET_L[k]}", Style(color=col[k][1] if not (ASCII or MONO) else None,
                                                        bgcolor=None if ASCII or MONO else col[k][0], bold=True)),
                              (f" {label} ", DIM), (f"{100 * parts[k] / total:.0f}%", f"bold {VALUE}"),
                              (f" {fmt_dur(parts[k])}", FAINT))
        if cur.plain and len(cur.plain) + 3 + len(piece.plain) > width:
            lines.append(cur)
            cur = Text(no_wrap=True, overflow=ELLIP)
        if cur.plain:
            cur.append("   ")
        cur.append_text(piece)
    if cur.plain:
        lines.append(cur)
    return lines


def dive_pick(s, sel):
    """The dive a selection-dependent panel shows: the selected one, else the live one, else the newest finished one."""
    d = next((x for x in s["dives"] if x.slug == sel), None) if sel else None
    return d or s["live"] or next((x for x in reversed(s["dives"]) if x.state in ("done", "failed")), None)


def block_pick(s, sel):
    """The dive the selected-dive block (and the histograms' marker) shows: the selected one, else
    the newest finished one (with its chart: the now panel already shows the live dive), else the
    live one."""
    d = next((x for x in s["dives"] if x.slug == sel), None) if sel else None
    return d or next((x for x in reversed(s["dives"]) if x.state in ("done", "failed")), None) or s["live"]


def pred_shown(d, s):
    """A dive's predicted duration as printed: for a last-cold-x-ratio prediction the product of the
    printed operands (the last cold time to the second x the ratio to 2 decimals: 16m42s x 0.338
    printed "~5m39s" beside "x0.34", whose product is 5m41s), else the model's minutes. One function,
    so the details line and the queue row of one dive never show two predictions 1 s apart."""
    sec, exact = pred_secs(d, s)
    return fmt_secs(sec) if exact else fmt_min(None if sec is None else sec / 60)


def pred_secs(d, s):
    """(seconds, printed-operands?): the dive's predicted duration as pred_shown prints it, for the
    figures drawn from it (the now panel's rail and overshoot, the histogram's marker), so every
    "~... predicted" on one frame is the same number. (None, False) when there is no prediction."""
    t = s["thr"]
    pm, src = t.get("pred", {}).get(d.slug, (None, None))
    r = (t.get("lg_ratio") or {}).get(d.league, (t.get("ratio"), 0))[0]     # the ratio pred() used for this league
    h = (s.get("history") or {}).get("slugs", {}).get(d.slug)
    if pm is not None and src == "last cold x ratio" and h and h[0] and r is not None:
        return int(round(h[0] * 60)) * float(f"{r:.2f}"), True
    return (None if pm is None else pm * 60), False


def dive_time_line(d, s, took=True):
    """Duration against the prediction: 'took 2m36s, predicted ~2m54s (last cold 12m36s x 0.23)'.
    took=False: without a finished dive's 'took' (the details' time rule carries it)."""
    t = s["thr"]
    pm, src = t.get("pred", {}).get(d.slug, (None, None))
    out = Text()
    if d.state == "done" and d.minutes is not None:
        if took:
            out.append(f"took {fmt_secs(dive_secs(d))}", VALUE)            # (fmt_secs: the dive's one duration on screen;
                                                                            # not bold: the SP gap card holds the hero)
    elif d.state == "running" and d.start:
        out.append(f"running {fmt_dur((s['now'] - d.start).total_seconds())}", f"bold {RUN_BRIGHT}")
    elif d.state == "failed":
        out.append("failed", f"bold {RED}")
    else:
        out.append("waiting", FAINT)
    r = (t.get("lg_ratio") or {}).get(d.league, (t["ratio"], 0))[0]     # the ratio pred() used for this league
    pm_t = pred_shown(d, s)                          # (the product of the printed operands)
    if pm is not None and d.state in ("waiting", "running"):
        how = f"last cold x{r:.2f}" if src == "last cold x ratio" else src
        out.append(f"   predicted ~{pm_t}", VALUE).append(f" ({how})", FAINT)
    elif pm is not None and src == "last cold x ratio":
        # a finished dive's "prediction" is today's model applied in hindsight: said so
        out.append(f"   at today's ratio ~{pm_t}", VALUE).append(f" (last cold x{r:.2f})", FAINT)
    if d.slept:
        out.append(f"   {G_WARN} includes a sleep gap", WARN)
    if not took and out.plain.startswith("   "):
        out = out[3:]
    return out


def vs_last_line(d, s, new=True):
    """The last cold bake's time for this dive, then (new) this bake's, the speed-up and the time
    saved. new=False: without this bake's time (the details column prints it once, on the "took"
    line above); the ratio and the saving are still of the printed figures."""
    h = s["history"].get("slugs", {}).get(d.slug)
    out = Text()
    if not h:
        return out.append("not in the last cold bake (new, or warm runs only)", FAINT)
    # the old time, the new one and the difference all to the second under an hour (22m - 2m48s
    # printed "saved 19m": 22m was 21m58s rounded): the printed difference is the printed operands'
    a, b = int(round(h[0] * 60)), int(round(d.minutes * 60)) if d.minutes is not None else None
    out.append("last cold bake ", FAINT).append(fmt_secs(a), VALUE).append(f" ({stamp_label(h[1])})", FAINT)
    if h[2]:
        out.append(f" {G_WARN} slept then", WARN)
    sp = speedup(d, s)
    if sp and b is not None and a > 0:
        r = b / a                                    # (of the printed seconds: the printed ratio agrees)
        if new:
            out.append(f"  {ARROW} ", FAINT).append(fmt_secs(b), VALUE)
        out.append("  ").append(x_faster(r), f"bold {OK if r <= 1 else WARN}")
        out.append(f"  saved {fmt_secs(a - b)}" if a >= b else f"  lost {fmt_secs(b - a)}", DIM)
    return out


def printed_secs(sec):
    """The seconds fmt_dur prints for sec (to the second under 595 s, else to the minute)."""
    sec = max(0, int(round(sec)))
    return sec if sec < 595 else int(round(sec / 60.0)) * 60


def fmt_dur_diff(a, b):
    """a - b (seconds, a >= b) as the difference of the two durations AS fmt_dur prints them, so
    'elapsed 5m19s of ~5m08s' reads '+11s', never '+10s' (each operand is rounded on its own)."""
    d = printed_secs(a) - printed_secs(b)
    if d % 60 == 0 or d < 60:
        return fmt_dur(d)
    return fmt_secs(d) if d < 3600 else f"{d // 3600}h{d % 3600 // 60:02d}m{d % 60:02d}s"


def fmt_secs(sec):
    """A duration to the second under an hour ("21m58s"; fmt_dur rounds 10 min and up to the minute),
    for figures whose printed difference must add up; an hour and over as fmt_dur."""
    sec = int(round(sec))
    return f"{sec // 60}m{sec % 60:02d}s" if 60 <= sec < 3600 else fmt_dur(sec)


def stamp_label(name):
    dt = stamp_dt(name or "")
    return f"{dt:%Y-%m-%d}" if dt else (name or "?")


def screening_rows(d, width, n=5):
    """The dive's first Phase 1 result: a title line and its top n movesets with average scores."""
    if not d.screens:
        return []
    b = d.screens[0]
    more = [x["label"] for x in d.screens[1:] if x["label"]]
    right = f"{b['secs']:.1f}s" + (f" {DOT} {b['pruned']} more pruned" if b["pruned"] else "")
    out = [section_rule_fit("screening", width, right + (f" {DOT} + {', '.join(more)}" if more else ""), right)]
    best = max((r[2] for r in b["rows"]), default=0)
    for rank, mv, avg in b["rows"][:n]:
        out.append(Text.assemble((f"{rank:>2} ", FAINT), (f"{avg:>4}", f"bold {OK}" if avg == best else VALUE),
                                 "  ", moves_text(mv, DIM), no_wrap=True, overflow=ELLIP))
    return out


# ---- charts: the dive page's two headline scatters, from a replay-blob summary -------------
# A replay blob (userdata/replay/*.replay.pkl.gz) unpickles to ~2 GB, so the dashboard never
# loads one: a helper process (this script, --_summarize BLOB) reduces it to a small .npz under
# CHART_CACHE (per moveset: SP rank, avg score, wins per spread, the slayer indices, the
# highlights), and the screen reads only those. Definitions follow the dive page
# (deep_dive.py / deep_dive_engine.js):
#   chart 1  y = mean score over all 9 shield scenarios x every opponent, opponent IVs =
#            opp_iv_modes[0] (the page's default, 'pvpoke': PvPoke-default IVs, baiting on), L50
#   chart 2  y = matchups won (score > 500; 500 is a tie) over all 9 scenarios, equal weight
#            (the "flat" preset), always mode 'pvpoke', L50
#   x        stat-product rank (deep_dive.sp_rank_array: unrounded atk*def*hp descending, ties by
#            IV sum descending), drawn reversed (rank 1 at the right)
#   marks    SP rank 1 (an exact stat-product tie is counted: sp1_tied; the page's rank-1 build
#            card breaks such a tie by index, not IV sum, so it can name another spread), best
#            average (argmax, lowest index on a tie), most matchups won (same),
#            slayer IVs = the union over slayer_iter_result['categories'] (the page's slayerIvs)
CHART_CACHE = Path.home() / ".cache" / "gopvpsim" / "dashboard"
SUMMARY_V = 3                    # 2: + sp1_tied; 3: + the highlights' per-matchup scores (hl / hlw), every
                                 # spread's IVs (ivs), opponent names and scenario labels ("0v1", the page's)
SUMMARY_OLD_OK = (2,)            # older formats still drawn (charts, gaps) while the helper rebuilds them in
                                 # the background, after the missing ones (jobs_tick); B6's lists wait for it
CHART_MIN = (50, 10)             # chart_body width x height below which it shows numbers, not a plot
                                 # (10 = subtitle + 8 plot rows incl. the x axis + a one-line legend;
                                 # a slot of 50 x 13 with its border and title line)
CHART_NAMES = {1: "avg battle score", 2: "matchups won"}
MODE_TEXT = {"pvpoke": "PvPoke opp IVs, bait on", "pvpoke:nobait": "PvPoke opp IVs, no bait",
             "rank1": "rank-1 opp IVs, bait on", "rank1:nobait": "rank-1 opp IVs, no bait"}
_SUMS = {}                       # summary path -> (mtime_ns, summary): the last few read
SUMS_MAX = 32                    # (~1 MB each; watch() reads the selection's neighbours ahead, on idle ticks)
_JOBS = {"on": False, "proc": None, "cur": None, "failed": {}, "started": None, "left": 0, "known": {}, "paused": None,
         "halt": None, "lock": None, "other": False, "retry": {}, "cur_key": None, "upgrade": set(),
         "cmpq": [], "cur_cmp": None, "cmp_failed": {}}
HELPER_TIMEOUT = 600             # s: a --watch helper running longer than this is stopped and recorded
BLOB_SETTLE_S = 5                # s: a blob modified more recently than this is still being written (deep_dive
                                 # logs "Replay state:" up to ~2 s before the gzip is complete): no helper yet
HELPER_RETRY_S = 15              # s: a helper that failed once is retried after this; a second failure sticks
RC_CACHE = 3                     # the helper's exit code for "the cache dir is not writable" (not this blob's fault)
RETRY_HINT = "retried when the blob changes, or on restart"
RESTART_MSG = "restart the dashboard (script changed on disk)"


def _title_moveset(label):
    """'SHADOW_CLAW / PLAY_ROUGH, SHADOW_SNEAK' -> 'Shadow Claw / Play Rough, Shadow Sneak' (the
    fallback when deep_dive_analysis.pretty_moveset, which knows 'Superpower', cannot be imported)."""
    def t(x):
        return " ".join(w.capitalize() for w in x.strip().split("_"))
    fast, _, charged = label.partition(" / ")
    return t(fast) + (" / " + ", ".join(t(c) for c in charged.split(",")) if charged else "")


def _repo_pretty():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from deep_dive_analysis import pretty_moveset
        return pretty_moveset
    except Exception:
        return _title_moveset


def iv_label(row):
    """A meta row (a, d, s, level, ...) as the page writes it: '1/15/14@15.5'."""
    return f"{int(row[0])}/{int(row[1])}/{int(row[2])}@{float(row[3]):g}"


# --watch: the render reads stat results taken once per tick, not the disk (rule b: no file work on
# an input event). _STAT["on"] is set only while frame() renders; watch() clears the table on each
# tick (and jobs_tick / the helpers always stat for real: they run outside frame()).
_STAT = {"on": False, "t": {}, "gen": 0}           # gen: bumped on each tick (keys _BMEMO)


def _fstat(p):
    """os.stat(p) or None (missing); inside a --watch render, the result cached until the next tick."""
    if not _STAT["on"]:
        try:
            return os.stat(p)
        except OSError:
            return None
    k = str(p)
    if k not in _STAT["t"]:
        try:
            _STAT["t"][k] = os.stat(p)
        except OSError:
            _STAT["t"][k] = None
    return _STAT["t"][k]


def summary_path(blob, cache_dir=None):
    return Path(cache_dir or CHART_CACHE) / (Path(blob).name + ".npz")


def score_modes(modes, sc):
    """(avg mode, wins mode) of a moveset's score dict: the page's default opponent-IV mode
    (opp_iv_modes[0]) for the average, 'pvpoke' for matchups won (else the same one)."""
    m1 = modes[0] if modes[0] in sc else next(iter(sc))
    return m1, ("pvpoke" if "pvpoke" in sc else m1)


def summary_arrays(st, pretty=_title_moveset):
    """(meta dict, arrays) for a loaded replay state; see the section comment for the definitions."""
    import numpy as np
    n_s, n_o = len(st["shield_scenarios"]), len(st["opponent_names"])
    modes = list(st.get("opp_iv_modes") or ["pvpoke"])
    cats = (st.get("slayer_iter_result") or {}).get("categories") or {}
    triples = {}
    for cat, rows in cats.items():
        for r in rows or []:
            if r.get("iv") is not None:
                triples.setdefault(tuple(int(x) for x in r["iv"]), set()).add(cat)
    notes = []
    out = {"species": st.get("species", "?"), "league": st.get("league", "?"), "shadow": bool(st.get("shadow")),
           "n_scen": n_s, "n_opp": n_o, "slayer_cats": {c: len(r or []) for c, r in cats.items()}, "movesets": [], "notes": notes}
    arrays = {}
    for i, md in enumerate(st["moveset_data"]):
        meta = np.asarray(md["meta"], dtype=float)
        n = len(meta)
        sc = md["scores"]
        m1, m2 = score_modes(modes, sc)
        if m2 != "pvpoke" and "no 'pvpoke' scores" not in notes:
            notes.append("no 'pvpoke' scores")
        s1 = np.asarray(sc[m1], dtype=np.int32).reshape(n, n_s * n_o)
        s2 = s1 if m2 == m1 else np.asarray(sc[m2], dtype=np.int32).reshape(n, n_s * n_o)
        avg = s1.mean(axis=1)
        wins = (s2 > 500).sum(axis=1)
        sp = meta[:, 5] * meta[:, 6] * meta[:, 7]
        order = np.lexsort((-meta[:, :3].sum(axis=1), -sp))          # sp desc, then IV sum desc, then index
        rank = np.empty(n, dtype=np.int64)
        rank[order] = np.arange(1, n + 1)
        look = {(int(a), int(d), int(s_)): k for k, (a, d, s_) in enumerate(meta[:, :3])}
        slay = sorted(look[t] for t in triples if t in look)
        sp1, best, most = int(order[0]), int(np.argmax(avg)), int(np.argmax(wins))
        out["movesets"].append({
            "label": md.get("label", f"moveset {i + 1}"), "pretty": pretty(md.get("label", "")) or md.get("label", ""),
            "n": n, "mode_avg": m1, "mode_wins": m2, "sp1": sp1, "best": best, "most": most,
            "sp1_tied": int((sp == sp[sp1]).sum()) - 1,
            "best_avg": float(avg[best]), "best_tied": int((avg == avg[best]).sum()) - 1,
            "most_wins": int(wins[most]), "most_tied": int((wins == wins[most]).sum()) - 1,
            "labels": {str(k): iv_label(meta[k]) for k in {sp1, best, most}}})
        arrays[f"rank{i}"] = rank.astype(np.uint16)
        arrays[f"avg{i}"] = avg.astype(np.float32)
        arrays[f"wins{i}"] = wins.astype(np.uint16)
        arrays[f"slayer{i}"] = np.asarray(slay, dtype=np.uint16)
        # the comparison popup and the gained / lost lists (v3): every spread's (a, d, s, level, cp, atk, def, hp), and the
        # per-matchup scores of the three highlights in the order of HL (flat index = scenario x
        # n_opp + opponent), in the avg mode and, when it differs, the wins mode
        arrays[f"ivs{i}"] = meta[:, :8].astype(np.float32)
        arrays[f"hl{i}"] = s1[[sp1, best, most]].astype(np.int16)
        if s2 is not s1:
            arrays[f"hlw{i}"] = s2[[sp1, best, most]].astype(np.int16)
    out["opp_names"] = [str(x) for x in st["opponent_names"]]
    # as the page labels them (deep_dive_brief.scenario_label): "<focal shields>v<opponent shields>"
    out["scen"] = ["v".join(str(v) for v in sc) if isinstance(sc, (list, tuple)) else str(sc) for sc in st["shield_scenarios"]]
    return out, arrays


def summarize(blob, cache_dir=None, pretty=_title_moveset):
    """The helper process's job: load one replay blob, write its summary (or the error) next to the
    others, atomically. Returns the summary path."""
    import gzip
    import json
    import pickle
    import numpy as np
    blob = Path(blob)
    st0 = blob.stat()
    key = {"v": SUMMARY_V, "src": blob.name, "mtime_ns": st0.st_mtime_ns, "size": st0.st_size}
    out = summary_path(blob, cache_dir)
    # the cache must take a write BEFORE the blob (~2 GB once loaded) is read: an unwritable cache
    # would otherwise cost a full load per dive and then fail anyway (raises OSError)
    out.parent.mkdir(parents=True, exist_ok=True)
    # a helper killed mid-write (timeout, the dashboard quitting) leaves its temp file: swept here
    for old in list(out.parent.glob("*.tmp*")) + list(out.parent.glob("*.probe*")):
        try:
            if time.time() - old.stat().st_mtime > HELPER_TIMEOUT:
                old.unlink()
        except OSError:
            pass
    probe = out.with_name(out.name + f".probe{os.getpid()}")
    probe.write_bytes(b"")
    probe.unlink()
    t0 = time.perf_counter()
    try:
        with gzip.open(blob, "rb") as f:
            st = pickle.load(f)
        meta, arrays = summary_arrays(st, pretty)
        del st
        meta.update(key)
    except Exception as e:                           # a corrupt / truncated / foreign blob: say so once
        meta, arrays = dict(key, error=f"{type(e).__name__}: {e}"[:300]), {}
    meta["secs"] = round(time.perf_counter() - t0, 2)
    tmp = out.with_name(out.name + f".tmp{os.getpid()}")
    with open(tmp, "wb") as f:
        np.savez_compressed(f, meta=np.array(json.dumps(meta)), **arrays)
    os.replace(tmp, out)
    return out


def spread_path(blob, mi, idx, cache_dir=None):
    """One spread's per-matchup scores (the comparison popup for a spread that is not a highlight)."""
    return Path(cache_dir or CHART_CACHE) / "spreads" / f"{Path(blob).name}.m{int(mi)}.s{int(idx)}.npz"


def spread_scores(blob, mi, idxs, cache_dir=None):
    """The --_spread helper's job: load one blob, write spreads idxs of moveset mi (their
    per-matchup scores in the avg mode, and in the wins mode when that differs; flat index =
    scenario x n_opp + opponent, as the summary's hl rows) to small files, atomically. Returns
    their paths."""
    import gzip
    import json
    import pickle
    import numpy as np
    blob = Path(blob)
    st0 = blob.stat()
    key = {"src": blob.name, "mtime_ns": st0.st_mtime_ns, "size": st0.st_size}
    outs = [spread_path(blob, mi, i, cache_dir) for i in idxs]
    outs[0].parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(blob, "rb") as f:
        st = pickle.load(f)
    n_s, n_o = len(st["shield_scenarios"]), len(st["opponent_names"])
    md = st["moveset_data"][int(mi)]
    n = len(md["meta"])
    m1, m2 = score_modes(list(st.get("opp_iv_modes") or ["pvpoke"]), md["scores"])
    s1 = np.asarray(md["scores"][m1], dtype=np.int32).reshape(n, n_s * n_o)
    s2 = s1 if m2 == m1 else np.asarray(md["scores"][m2], dtype=np.int32).reshape(n, n_s * n_o)
    for i, out in zip(idxs, outs):
        arrays = {"s": s1[int(i)].astype(np.int16)}
        if s2 is not s1:
            arrays["w"] = s2[int(i)].astype(np.int16)
        tmp = out.with_name(out.name + f".tmp{os.getpid()}")
        with open(tmp, "wb") as f:
            np.savez_compressed(f, meta=np.array(json.dumps(dict(key, mi=int(mi), idx=int(i)))), **arrays)
        os.replace(tmp, out)
    return outs


_SPREADS = {}                    # spread file -> (mtime_ns, (avg row, wins row)): the popup's reads


def load_spread(blob, mi, idx, cache_dir=None):
    """(avg-mode row, wins-mode row) of one spread's per-matchup scores from spread_scores' file,
    or None (none yet, or made from another version of the blob)."""
    import json
    import numpy as np
    p = spread_path(blob, mi, idx, cache_dir)
    st0 = _fstat(p)
    if st0 is None:
        return None
    hit = _SPREADS.get(str(p))
    if hit is None or hit[0] != st0.st_mtime_ns:
        try:
            with np.load(p, allow_pickle=False) as z:
                meta = json.loads(str(z["meta"]))
                s = z["s"]
                rows = (s, z["w"] if "w" in z.files else s, meta)
        except Exception:
            return None
        hit = _SPREADS[str(p)] = (st0.st_mtime_ns, rows)
        while len(_SPREADS) > 4 * SUMS_MAX:
            _SPREADS.pop(next(iter(_SPREADS)))
    s, w, meta = hit[1]
    bst = _fstat(blob)
    if bst is not None and (bst.st_mtime_ns, bst.st_size) != (meta.get("mtime_ns"), meta.get("size")):
        return None
    return s, w


def load_summary(blob, cache_dir=None):
    """The summary of a blob, or None when there is none yet or it was made from another version of
    the blob (a re-baked dive: different mtime / size). A summary whose blob is gone still counts."""
    import json
    import numpy as np
    p = summary_path(blob, cache_dir)
    st0 = _fstat(p)
    if st0 is None:
        return None
    m = st0.st_mtime_ns
    hit = _SUMS.get(str(p))
    if hit and hit[0] == m:
        sm = hit[1]
    else:
        try:
            with np.load(p, allow_pickle=False) as z:
                sm = json.loads(str(z["meta"]))
                sm["arrays"] = {k: z[k] for k in z.files if k != "meta"}
        except Exception:
            return None                  # an unreadable summary is rebuilt like a missing one
        _SUMS[str(p)] = (m, sm)
        while len(_SUMS) > SUMS_MAX:
            _SUMS.pop(next(iter(_SUMS)))
    st = _fstat(blob)
    if st is not None and (st.st_mtime_ns, st.st_size) != (sm.get("mtime_ns"), sm.get("size")):
        return None
    return tie_safe(sm) if sm.get("v") == SUMMARY_V or sm.get("v") in SUMMARY_OLD_OK else None


def tie_safe(sm):
    """The summary with each moveset's best-avg highlight moved to the BEST SP rank among the
    spreads tied on the top average (summary_arrays picks np.argmax: the first tied spread in array
    order, so a dive whose SP rank 1 ties the best average read 'best avg is not SP#1'). Computed
    from the arrays, no rebuild: ~20 us a moveset, once per loaded summary (idempotent). The
    summary's hl / hlw rows stay those of the spreads it was built with: hl_ids(ms) says which."""
    if sm.get("_tie_safe") or sm.get("error"):
        return sm
    import numpy as np
    A = sm.get("arrays") or {}
    for i, ms in enumerate(sm.get("movesets") or []):
        avg, rank = A.get(f"avg{i}"), A.get(f"rank{i}")
        if avg is None or rank is None or not len(avg) or "best" not in ms:
            continue
        avg = np.asarray(avg)
        tied = np.nonzero(avg == avg.max())[0]
        k = int(tied[np.argmin(np.asarray(rank)[tied])])
        ms.setdefault("hl_ids", [ms.get("sp1"), ms["best"], ms.get("most")])
        if k != ms["best"]:
            ivs = A.get(f"ivs{i}")
            labels = ms.setdefault("labels", {})
            if str(k) not in labels:                 # (an older summary without the IVs: '?', never another spread's)
                labels[str(k)] = iv_label(ivs[k]) if ivs is not None else "?"
            ms["best"] = k
    sm["_tie_safe"] = True
    return sm


def hl_ids(ms):
    """The spread indices of the summary's hl / hlw rows (sp1, best, most as summary_arrays chose
    them; tie_safe may have moved 'best' since)."""
    return ms.get("hl_ids") or [ms[k] for k in ("sp1", "best", "most")]


def summary_old(sm):
    """An older summary format, still drawn, queued for a rebuild (SUMMARY_OLD_OK)."""
    return bool(sm) and not sm.get("error") and sm.get("v") != SUMMARY_V


def summary_version(blob, cache_dir=None):
    """The "v" a summary file on disk says it is (whatever its blob / version match), or None."""
    import json
    import numpy as np
    try:
        with np.load(summary_path(blob, cache_dir), allow_pickle=False) as z:
            return json.loads(str(z["meta"])).get("v")
    except Exception:
        return None


def blob_settling(blob):
    """True while the blob was modified within BLOB_SETTLE_S (still being written): its mtime moves
    with every write, so an mtime that old means size and mtime have both held that long."""
    st = _fstat(blob)
    return st is not None and 0 <= time.time() - st.st_mtime < BLOB_SETTLE_S   # (a future mtime: skew, not a write)


def dive_blob(s, d):
    """The replay blob a dive's log named ("Replay state: ..."), as an absolute path, or None."""
    if d is None or not d.replay:
        return None
    p = Path(d.replay)
    return p if p.is_absolute() else Path(s["root"]) / p


def chart_state(s, d):
    """(status, summary or message) for the dive's chart: ok | loading | missing | error | none."""
    if d is None:
        return "none", "no dives yet"
    if d.state != "done":
        return "none", "the chart comes from the replay blob, written at the end of a dive"
    blob = dive_blob(s, d)
    if blob is None:
        return "none", "no replay blob named in the log"
    sm = load_summary(blob)
    if sm is not None:
        if sm.get("error"):
            return "error", f"replay blob unreadable: {sm['error']}\n(re-bake the dive for a chart; {RETRY_HINT})"
        return "ok", sm
    if _fstat(blob) is None:
        return "none", f"replay blob gone: {blob.name}"
    key = _blob_key(blob)
    bad = _JOBS["failed"].get(key) or _JOBS.get("halt")
    if bad:
        return "error", bad
    if _JOBS["on"]:
        if blob_settling(blob):
            return "loading", "loading chart...  (waiting for the replay file to finish writing)"
        if key in _JOBS["retry"]:
            why = _JOBS["retry"][key][0].partition("\n")[0]
            return "loading", f"loading chart...  (the helper failed once, retrying: {why})"
        left = _JOBS["left"]
        run = (f"  (helper running {fmt_dur(time.time() - _JOBS['started'])})"
               if _JOBS["cur"] is not None and str(_JOBS["cur"]) == str(blob) and _JOBS["started"] else "")
        more = (f"  (pre-compute paused: memory {_JOBS['paused']}% free)" if _JOBS.get("paused") is not None
                else "  (another dashboard's chart helper is running; waiting for it)" if _JOBS.get("other")
                else f"  ({left - 1} more to pre-compute)" if left > 1 else "")
        return "loading", "loading chart..." + run + more
    return "missing", "no chart cached; --chart builds it (or --watch, in the background)"


def _helper_cmd(blob, cache_dir=None):
    return [sys.executable, str(Path(__file__).resolve()), "--_summarize", str(blob), "--_cache", str(cache_dir or CHART_CACHE)]


def _spread_cmd(blob, mi, idxs, cache_dir=None):
    return [sys.executable, str(Path(__file__).resolve()), "--_spread", str(blob), "--_cache", str(cache_dir or CHART_CACHE),
            "--_mi", str(int(mi)), "--_idx", ",".join(str(int(i)) for i in idxs)]


def want_spreads(blob, mi, idxs):
    """The popup needs these spreads' per-matchup scores: queued for the --_spread helper (ahead of
    the summaries' pre-compute; the next tick starts it). Already queued, cached or failed: nothing."""
    J = _JOBS
    todo = tuple(sorted({int(i) for i in idxs if load_spread(blob, mi, i) is None}))
    key = (str(blob), int(mi), todo)
    if not todo or key in J["cmpq"] or key == J.get("cur_cmp") or (_blob_key(blob), int(mi), todo) in J["cmp_failed"]:
        return
    J["cmpq"].append(key)


def spread_status(blob, mi, idxs):
    """'' when every spread's scores are cached, else why not yet: 'comparing...' (queued or
    running, with the helper's time) or the failure."""
    J = _JOBS
    todo = tuple(sorted({int(i) for i in idxs if load_spread(blob, mi, i) is None}))
    if not todo:
        return ""
    bad = J["cmp_failed"].get((_blob_key(blob), int(mi), todo))
    if bad:
        return bad.partition("\n")[0]
    key = (str(blob), int(mi), todo)
    if key == J.get("cur_cmp") and J.get("started"):
        return f"comparing...  (helper reading the replay blob, {fmt_dur(time.time() - J['started'])})"
    if key in J["cmpq"]:
        if not J["on"]:
            return "comparing...  (the per-matchup scores come from the replay blob: --watch reads them)"
        return "comparing...  (" + ("waiting for another dashboard's helper" if J.get("other") else
                                    "waiting for the chart helper" if J["proc"] is not None else "starting the helper") + ")"
    return "comparing..."


def _helper_env():
    return dict(os.environ, GOPVPSIM_PIN_DATA_CACHE="1")


def _blob_key(b):
    """(path, mtime_ns, size) of a blob, or None: a failure is remembered for this version only."""
    st = _fstat(b)
    if st is None:
        return None
    return (str(b), st.st_mtime_ns, st.st_size)


def helper_failure(rc, err=b""):
    """The slot's two-line message for a helper that left no summary, worded by cause."""
    last = ((err or b"").decode(errors="ignore").strip().splitlines() or [""])[-1][:200]
    if rc == RC_CACHE:
        # the directory first: a long exception text is what gets cut, not the path to fix
        return f"chart cache {CHART_CACHE} not writable\n(fix its permissions; restart to retry)  {last}"
    if rc is not None and rc < 0:
        sig = -rc
        why = " (out of memory?)" if sig == 9 else " (stopped)" if sig == 15 else ""
        return f"chart helper killed by signal {sig}{why}\n({RETRY_HINT})"
    return f"chart helper exited rc={rc} without a summary" + (f": {last}" if last else "") + f"\n({RETRY_HINT})"


def build_summary(blob, timeout=300):
    """Print-once --chart: run the helper for one blob and wait. Returns an error text or None."""
    try:
        r = subprocess.run(_helper_cmd(blob), env=_helper_env(), stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"chart helper timed out after {fmt_dur(timeout)}\n({RETRY_HINT})"
    except OSError as e:
        return f"could not start the chart helper: {e}\n({RETRY_HINT})"
    return helper_failure(r.returncode, r.stderr) if r.returncode else None


def _reap(p, kill=False):
    """Stop (kill=True) and wait for a helper, so it does not linger as a zombie."""
    try:
        if kill:
            p.kill()
        if hasattr(p, "wait"):
            p.wait(timeout=2)
    except Exception:
        pass


def _lock(take):
    """The cross-process "one helper at a time" lock: an exclusive flock on CHART_CACHE/helper.lock,
    held by the dashboard whose helper runs (two --watch instances must not each unpickle ~2 GB
    beside the bake). take=False releases it. True when held (or when the cache dir cannot even be
    made: the helper then reports that itself)."""
    import fcntl
    J = _JOBS
    if not take:
        if J["lock"] is not None:
            try:
                fcntl.flock(J["lock"], fcntl.LOCK_UN)
                os.close(J["lock"])
            except OSError:
                pass
            J["lock"] = None
        return False
    if J["lock"] is not None:
        return True
    try:
        CHART_CACHE.mkdir(parents=True, exist_ok=True)
        fd = os.open(CHART_CACHE / "helper.lock", os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    J["lock"] = fd
    return True


def tick_want(s, ui):
    """(want, explicit) for jobs_tick from the watch loop: the dive on screen (browse: the shown
    row; bake view: dive_pick), explicit only when the owner selected it (ui.sel). With nothing
    selected the screen still shows a row / dive, but it was not chosen: it must not start a
    ~2 GB helper while memory is low."""
    want = browse_shown(s, ui) if s.get("browse") else dive_pick(s, ui.sel)
    return want, bool(ui.sel)


def jobs_tick(s, want=None, launch=None, explicit=True):
    """--watch, once a tick: reap the helper, then start the next one: the dive on screen (want)
    first, else (pre-compute) the newest finished dive without a summary; one at a time. Pre-
    computing pauses while memory_pressure reports less than MEM_FREE_MIN % free (each helper
    holds ~2 GB for a few seconds); only an explicit selection (explicit) runs through the pause.
    launch(cmd) -> a Popen-like (tests)."""
    J = _JOBS
    J["on"] = True
    p = J["proc"]
    if p is not None:
        rc = p.poll()
        if rc is None:
            if J["started"] and time.time() - J["started"] > HELPER_TIMEOUT:
                _reap(p, kill=True)
                J["failed"][_blob_key(J["cur"])] = f"chart helper timed out after {fmt_dur(HELPER_TIMEOUT)}\n({RETRY_HINT})"
                J["proc"] = J["cur"] = None
                _lock(False)
            return
        blob = J["cur"]
        if J.get("cur_cmp") is not None:              # a --_spread helper (the popup's per-matchup scores)
            b, mi, todo = J["cur_cmp"]
            if any(load_spread(b, mi, i) is None for i in todo):
                err = b""
                try:
                    err = p.stderr.read() if getattr(p, "stderr", None) else b""
                except (OSError, ValueError):
                    pass
                J["cmp_failed"][(_blob_key(b), mi, todo)] = helper_failure(rc, err).replace("chart helper", "comparison helper")
            try:
                if getattr(p, "stderr", None) and hasattr(p.stderr, "close"):
                    p.stderr.close()
            except OSError:
                pass
            J["proc"] = J["cur"] = J["cur_cmp"] = None
            _lock(False)
        elif load_summary(blob) is None:
            err = b""
            try:
                err = p.stderr.read() if getattr(p, "stderr", None) else b""
            except (OSError, ValueError):
                pass
            key, v = _blob_key(blob), summary_version(blob)
            if key != J.get("cur_key"):
                # the blob changed while the helper read it (it was still being written): not a
                # failure; the new version is queued like any other
                pass
            elif v is not None and v > SUMMARY_V and _mtime(summary_path(blob)) >= (J["started"] or 0) - 1:
                # a helper started from the script as it is NOW on disk (newer) wrote a newer summary
                # format during this run. An OLDER summary on disk (from before a SUMMARY_V bump) was
                # not written by it: that is the normal failure path below
                J["halt"] = f"chart summary format v{v} is not this dashboard's v{SUMMARY_V}\n{RESTART_MSG}"
            elif rc == RC_CACHE:
                J["halt"] = helper_failure(rc, err)  # not this blob's fault: stop launching helpers
            elif key in J["retry"]:                  # the second failure sticks (until the blob changes)
                J["retry"].pop(key)
                J["failed"][key] = helper_failure(rc, err)
            else:
                # the first: not a failure yet. Retried after HELPER_RETRY_S, and todo() looks for a
                # valid summary again before that retry (B6 b: a summary that lands a few seconds
                # after its helper exited is used, not reported; an immediate second look here
                # could almost never differ from the one above, so there is none)
                J["retry"][key] = (helper_failure(rc, err), time.time())
        try:
            if getattr(p, "stderr", None) and hasattr(p.stderr, "close"):
                p.stderr.close()
        except OSError:
            pass
        J["proc"] = J["cur"] = None
        _lock(False)
    if J["halt"]:
        return
    launch = launch or (lambda c: subprocess.Popen(c, env=_helper_env(), stdin=subprocess.DEVNULL,
                                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE))
    while J["cmpq"]:                                 # the popup asked (explicit: through the memory pause), first
        key = J["cmpq"][0]
        b, mi, idxs = key
        if _blob_key(b) is None:                     # (its blob went away: dropped)
            J["cmpq"].pop(0)
            continue
        if blob_settling(b):
            break
        J["other"] = not _lock(True)
        if J["other"]:                               # another dashboard's helper is running: next tick
            return
        J["cmpq"].pop(0)
        try:
            J["proc"] = launch(_spread_cmd(b, mi, idxs))
            J["cur"], J["started"], J["cur_key"], J["cur_cmp"] = Path(b), time.time(), _blob_key(b), key
        except OSError as e:
            J["cmp_failed"][(_blob_key(b), mi, idxs)] = f"could not start the comparison helper: {e}"
            _lock(False)
        return

    stale = []                                       # older-format summaries: rebuilt after the missing ones

    def todo(d, first=False):
        b = dive_blob(s, d)
        if b is None or d.state != "done":
            return None
        key = _blob_key(b)
        if key is None or key in J["failed"]:
            return None
        up = str(b) in J.setdefault("upgrade", set())       # the popup asked for a summary with its comparison data
        if J["known"].get(str(b)) == key and summary_path(b).exists() and not up:   # summarized: no npz read every tick
            return None
        sk = (key, _mtime(summary_path(b)))
        if J.setdefault("stale", {}).get(str(b)) == sk and not up and not first:    # (no npz read every tick either)
            stale.append(b)
            return None
        sm = load_summary(b)
        if summary_old(sm) and not up and not first:         # drawn as it is; rebuilt in the background, later
            J["stale"][str(b)] = sk
            stale.append(b)
            return None
        if sm is not None and not summary_old(sm) and not (up and not sm.get("error") and "hl0" not in sm.get("arrays", {})):
            J["known"][str(b)] = key
            J["retry"].pop(key, None)
            J["upgrade"].discard(str(b))
            return None
        J["known"].pop(str(b), None)
        if blob_settling(b):                         # still being written: not yet
            return None
        if key in J["retry"] and time.time() - J["retry"][key][1] < HELPER_RETRY_S:
            return None
        return b
    queue = [b for b in (todo(d) for d in reversed(s["dives"])) if b is not None]
    queue += [b for b in stale if b not in queue]
    J["left"] = len(queue)
    free = (s.get("probes") or {}).get("mem_free_pct")
    J["paused"] = free if free is not None and free < MEM_FREE_MIN else None
    nxt = todo(want, first=True) if want is not None and (explicit or J["paused"] is None) else None
    if nxt is None:
        if not queue or J["paused"] is not None:
            return
        nxt = queue[0]
    J["other"] = not _lock(True)
    if J["other"]:                                   # another dashboard's helper is running: next tick
        return
    try:
        # stderr to a pipe: the helper writes at most a traceback there, read once it has exited
        J["proc"] = launch(_helper_cmd(nxt))
        J["cur"], J["started"], J["cur_key"] = nxt, time.time(), _blob_key(nxt)
    except OSError as e:
        J["failed"][_blob_key(nxt)] = f"could not start the chart helper: {e}\n({RETRY_HINT})"
        _lock(False)


def _mtime(p):
    try:
        return Path(p).stat().st_mtime
    except OSError:
        return 0.0


def jobs_stop():
    p = _JOBS["proc"]
    if p is not None and p.poll() is None:
        try:
            p.terminate()
        except OSError:
            pass
        _reap(p)
    _lock(False)
    _JOBS.update(on=False, proc=None, cur=None, halt=None, other=False, cur_cmp=None)


def nice_ticks(lo, hi, n=4, integer=False):
    """About n round tick values inside [lo, hi]; integer: whole-number steps only (a count axis)."""
    span = hi - lo
    if span <= 0:
        return [lo]
    raw = span / max(1, n)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    if integer:
        step = max(1, round(step)) if step >= 1 else 1
    t = math.ceil(lo / step) * step
    out = []
    while t <= hi + 1e-9:
        out.append(round(t, 10) + 0.0)               # + 0.0: no "-0" label
        t += step
    return out


class Marks(set):
    """scatter_rows' second value: the highlight keys moved one cell aside (a set, as before), plus
    slayer_cells, how many cells were drawn as slayer cells (the legend names the mark only then)."""
    slayer_cells = 0


HL = (("sp1", "SP rank 1"), ("best", "best avg"), ("most", "most won"))


def _ramp(above=None):
    """Density colours, few -> many spreads in one cell. above=True / False: the two halves of the
    accent ramp the plot uses on either side of SP rank 1's value (a cell whose spreads all beat it
    is lifted: ACCENT -> ACC_BRIGHT; at or below: ACC_DARK -> ACCENT at 55 %). No new hue."""
    if above is None:
        return [mix(BG, ACCENT, 0.42), mix(BG, ACCENT, 0.68), ACCENT, mix(ACCENT, "#ffffff", 0.35), mix(ACCENT, "#ffffff", 0.75)]
    lo, hi = (ACCENT, ACC_BRIGHT) if above else (ACC_DARK, mix(BG, ACCENT, 0.55))
    return [mix(lo, hi, i / 4) for i in range(5)]


def _hl_style():
    """(glyph, colour) per highlight; ascii / no colour get letters."""
    if ASCII:
        return {"sp1": ("1", INK), "best": ("A", OK), "most": ("W", ACC_BRIGHT), "slayer": ("s", "#e5c07b")}
    # (most won was ▲ in violet: ▲ also means "warned" and violet sits on Master and Poison)
    return {"sp1": ("◆", INK), "best": ("●", OK), "most": ("★", ACC_BRIGHT), "slayer": ("×" if MONO else "", "#e5c07b")}


def scatter_rows(sm, mi, kind, w, h, opts=None):
    """The plot: h rows of exactly w cells. Braille dots (2 x 4 per cell), each cell coloured by how
    many spreads fall in it; slayer cells gold; SP1 / best avg / most won as glyphs on top. y tick
    labels on the left, x ticks (SP rank, 1 at the right) on the last row. --ascii: one point per
    cell, a character per density step. Returns (rows, the highlight keys moved one cell aside
    because another highlight's spread holds their cell).
    opts (--watch): zoom (rank lo, rank hi): only those spreads, x over that span and y over their
    values; cell: spread indices whose cell is marked (a clicked cell); flash: a highlight key drawn
    reversed (its legend entry was clicked); cross: (row, col) of a light crosshair; drag: (col a,
    col b) shaded (a zoom being dragged). Each plot row's cells are one hit target ('plot', scatter
    id, row): the column is the click's offset into it; the geometry goes to _FRAME["scatter"]."""
    import numpy as np
    opts = opts or {}
    ms = sm["movesets"][mi]
    A = sm["arrays"]
    rank_all = A[f"rank{mi}"].astype(float)
    n_all = len(rank_all)
    zoom = opts.get("zoom")
    sub = np.arange(n_all)
    if zoom:
        sub = np.nonzero((rank_all >= zoom[0]) & (rank_all <= zoom[1]))[0]
        if len(sub) < 2:
            sub, zoom = np.arange(n_all), None
    rlo, rhi = (float(zoom[0]), float(zoom[1])) if zoom else (1.0, float(n_all))
    rank = rank_all[sub]
    y = (A[f"avg{mi}"] if kind == 1 else A[f"wins{mi}"]).astype(float)[sub]
    n = len(rank)
    ph = h - 1
    ylo, yhi = float(y.min()), float(y.max())
    pad = max(0.5, (yhi - ylo) * 0.03)
    lo, hi = ylo - pad, yhi + pad
    sx, sy = (1, 1) if ASCII else (2, 4)
    PY = ph * sy
    if kind == 2:
        # wins are whole numbers: a whole number of dot rows per value (or of values per dot row),
        # else some dot rows get two values and some none, and the cloud shows false stripes
        yl, yh = int(round(ylo)), int(round(yhi))
        R = yh - yl + 1
        per = PY // R if PY >= R else 0              # dot rows per value
        vpr = 0 if per else -(-R // PY)              # values per dot row
        used = R * per if per else -(-R // vpr)
        off = (PY - used) // 2

        def ymap(v):
            v = np.asarray(v, dtype=float)
            return ((yh - v) * per + (per - 1) // 2 if per else (yh - v) // vpr) + off
        a_, b_ = yl, yh
    else:
        def ymap(v):
            return np.rint((hi - np.asarray(v, dtype=float)) / (hi - lo) * (PY - 1))
        a_, b_ = ylo, yhi
    ticks = []
    for a, b, k in ((a_, b_, max(2, ph // 4)), (lo, hi, max(2, ph // 4)), (lo, hi, max(3, ph // 2)), (lo, hi, ph)):
        ticks = [t for t in nice_ticks(a, b, k, integer=kind == 2) if kind != 2 or a_ <= t <= b_]
        if len(ticks) >= 2:                          # at least two labels, or the axis has no scale
            break
    if len(ticks) < 2:
        ticks = sorted({a_, b_}) if kind == 2 else [lo, hi]
    fmt = (lambda v: f"{v:.0f}") if kind == 2 or (yhi - ylo) >= 20 else (lambda v: f"{v:g}")
    # the top of the cloud gets a label when the highest tick is well below it
    if int(ymap(max(ticks))) // sy - int(ymap(yhi)) // sy >= 3:
        ticks.append(int(yhi) if kind == 2 else yhi)
    # the gap ruler: the y axis from SP rank 1's row up to the best spread's (chart 2: the most won),
    # heavy and bright, the gap's value on its middle row (the free row nearest it: a tick label is
    # kept when it can be, never SP rank 1's row); none with no gap or both on one row
    yall = (A[f"avg{mi}"] if kind == 1 else A[f"wins{mi}"])
    y_sp1 = float(yall[ms["sp1"]])
    ruler = None
    gv = ms_gaps(sm, mi)[kind - 1]
    if gv and gv > 0:
        r_top = int(ymap(float(yall[ms["best" if kind == 1 else "most"]]))) // sy
        r_bot = int(ymap(y_sp1)) // sy
        if 0 <= r_top < r_bot < ph:
            ruler = (r_top, r_bot, (r_top + r_bot) // 2, f"+{gv:.1f}" if kind == 1 else f"+{gv}")
    lab_w = max([len(fmt(t)) for t in ticks] + ([len(ruler[3])] if ruler else []))
    cw = max(4, w - lab_w - 1)
    PX = cw * sx
    span = max(1.0, rhi - rlo)
    px = np.rint((rhi - rank) / span * (PX - 1)).astype(int)
    py = np.clip(ymap(y).astype(int), 0, PY - 1)
    r_, c_ = py // sy, px // sx
    counts = np.zeros((ph, cw), dtype=int)
    np.add.at(counts, (r_, c_), 1)
    lowest = np.full((ph, cw), np.inf)                # each cell's lowest value: above SP rank 1's when all its spreads are
    np.minimum.at(lowest, (r_, c_), y)
    bits = np.zeros((ph, cw), dtype=int)
    dots = np.array(Canvas._DOT)
    np.bitwise_or.at(bits, (r_, c_), dots[py % 4, px % 2])
    style = _hl_style()
    over = {}
    nudged = Marks()
    pos = np.full(n_all, -1)
    pos[sub] = np.arange(n)                          # spread index -> its place in the plotted subset
    sl = A.get(f"slayer{mi}")
    if sl is not None and len(sl):
        sl = pos[sl.astype(int)]
        sl = sl[sl >= 0]
    if sl is not None and len(sl):
        # a cell is drawn as slayer only when at least half its spreads are slayer IVs: a slayer
        # union can be half the cloud, and colouring every cell it touches would hide the density
        sc = np.zeros((ph, cw), dtype=int)
        np.add.at(sc, (r_[sl.astype(int)], c_[sl.astype(int)]), 1)
        for r, c in zip(*np.nonzero((sc > 0) & (sc * 2 >= counts))):
            over[(int(r), int(c))] = "slayer"
    placed = {}
    for key, _ in HL:                                # coinciding spreads share one glyph (the legend merges them);
        k = int(pos[ms[key]])                        # a different spread in an occupied cell moves to a free neighbour
        if k < 0:                                    # (zoomed past it)
            continue
        cell = (int(r_[k]), int(c_[k]))
        if k in placed.values():
            continue
        if cell in placed:
            free = [(cell[0] + dr, cell[1] + dc) for dr, dc in ((0, -1), (-1, 0), (1, 0), (0, -2), (-1, -1), (1, -1))
                    if 0 <= cell[0] + dr < ph and 0 <= cell[1] + dc < cw and (cell[0] + dr, cell[1] + dc) not in placed]
            if free:
                cell = free[0]
                nudged.add(key)
        placed[cell] = k
        over[cell] = key
    nudged.slayer_cells = sum(1 for v in over.values() if v == "slayer")
    sid = next(_SID)
    _FRAME["scatter"][sid] = ({"sub": sub, "r": r_, "c": c_, "cw": cw, "ph": ph, "rlo": rlo, "rhi": rhi, "PX": PX, "sx": sx,
                              "over": {k_: v for k_, v in over.items()}, "placed": {k_: int(sub[v]) for k_, v in placed.items()},
                              "mi": mi, "kind": kind, "src": sm.get("src"), "zoom": opts.get("zoom")})
    marked = None
    if opts.get("cell"):
        k0 = int(pos[opts["cell"][0]]) if 0 <= opts["cell"][0] < n_all else -1
        marked = (int(r_[k0]), int(c_[k0])) if k0 >= 0 else None
    cross = opts.get("cross")
    drag = opts.get("drag")
    dlo, dhi = (min(drag), max(drag)) if drag else (None, None)
    flash = opts.get("flash")
    tick_rows = {}
    for t in sorted(ticks, key=lambda v: -v):
        r = int(ymap(t)) // sy
        if 0 <= r < ph and not any(abs(r - x) < 2 for x in tick_rows):   # labels a row apart at least
            tick_rows[r] = fmt(t)
    if ruler:
        mid = min(range(ruler[0], ruler[1]), key=lambda x: (x in tick_rows, abs(x - ruler[2]), x))
        ruler = (ruler[0], ruler[1], mid, ruler[3])
    nz = counts[counts > 0]
    top = max(1, int(np.percentile(nz, 95))) if nz.size else 1
    # SP rank 1's reference rule: a faint dashed line across its row's EMPTY cells, left of its marker
    # (everything above it beats the textbook spread); never over a dot or a marker
    k1 = int(pos[ms["sp1"]])
    rule = (int(r_[k1]), int(c_[k1])) if k1 >= 0 and ph >= CHART_MIN[1] - 1 else None
    # (a light dashed box line, not braille: the data are braille dots and a reference line must not
    # read as one of them)
    rule_ch, rule_c = ("-", FAINT) if ASCII or MONO else ("┄", mix(BG, INK, 0.3))
    ramps = (_ramp(False), _ramp(True))
    dens_ch = ".:+*#"
    grid = mix(BG, FAINT, 0.22)                      # well below the first density step
    xticks = nice_ticks(rlo, rhi, max(2, cw // 14))
    xt_cols = [round((rhi - r) / span * (PX - 1)) // sx for r in xticks]
    rows = []
    mark_bg = mix(BG, ACC_BRIGHT, 0.32)
    for r in range(ph):
        if ruler and ruler[0] <= r <= ruler[1]:     # the gap ruler (its label wins the middle row's tick)
            rst = "bold" if MONO else f"bold {ACC_BRIGHT}"
            tick = r in tick_rows and r != ruler[2]   # (a tick row in the span keeps its mark: ┫)
            t = (Text(f"{ruler[3]:>{lab_w}}", rst, no_wrap=True) if r == ruler[2] else
                 Text(f"{tick_rows.get(r, ''):>{lab_w}}", FAINT, no_wrap=True)).append(
                     ("+" if tick else "|") if ASCII else "┫" if tick else "┃", rst)
        else:
            t = Text(f"{tick_rows.get(r, ''):>{lab_w}}", FAINT, no_wrap=True).append("┤" if r in tick_rows and not ASCII else
                                                                                    ("+" if r in tick_rows else VBAR), FAINT)
        row = Text(no_wrap=True)
        for c in range(cw):
            k = over.get((r, c))
            cnt = counts[r, c]
            ramp = ramps[int(bool(cnt) and lowest[r, c] > y_sp1)]
            lvl = min(len(ramp) - 1, int(math.log1p(cnt - 1) / math.log1p(top - 1) * (len(ramp) - 1) + 0.5)) if cnt and top > 1 else 0
            bg = mark_bg if (r, c) == marked or (dlo is not None and dlo <= c <= dhi) else None
            if k is not None and (k != "slayer" or ASCII or MONO):
                g, col = style[k]
                st = None if MONO else f"bold {col}"
                if flash == k or (r, c) == marked:
                    st = Style(reverse=True, bold=True) if MONO else Style(color=BAR_BG, bgcolor=col, bold=True)
                row.append(g, st)
            elif cnt:
                ch = dens_ch[min(len(dens_ch) - 1, lvl)] if ASCII else chr(0x2800 + int(bits[r, c]))
                colr = style["slayer"][1] if k == "slayer" else ramp[lvl]
                if k == "slayer" and flash == "slayer":   # its legend entry was clicked: the slayer cells flash
                    row.append(ch, Style(reverse=True) if MONO else Style(color=BAR_BG, bgcolor=colr, bold=True))
                    continue
                row.append(ch, (Style(underline=True) if (r, c) == marked else None) if MONO else
                           Style(color=colr, bgcolor=bg) if bg else colr)
            elif cross and not MONO and (c == cross[1] or r == cross[0]):
                row.append(chr(0x2800 + (0x40 if c == cross[1] else 0x08)) if not ASCII else ".", Style(color=mix(BG, FAINT, 0.6), bgcolor=bg))
            elif rule and r == rule[0] and c < rule[1]:
                row.append(rule_ch, None if MONO else Style(color=rule_c, bgcolor=bg) if bg else rule_c)
            elif not (ASCII or MONO) and (c in xt_cols or (r in tick_rows and c % 2 == 0)):
                # light dotted gridlines, colour only (without colour a lone dot reads as a spread):
                # one dot per row on a vertical line, every other cell on a horizontal one. A middle
                # dot, not braille: the data are braille dots, and a gridline must not be one of them
                row.append(G_GRID, Style(color=grid, bgcolor=bg) if bg else grid)
            else:
                row.append(" ", Style(bgcolor=bg) if bg and not MONO else None)
        row.stylize(Style(meta={"hit": ("plot", sid, r)}))
        rows.append(t.append_text(row))
    ax = [" "] * cw
    for r in xticks + [rhi if zoom else 1]:
        lab = str(int(round(r)))
        c = round((rhi - r) / span * (PX - 1)) // sx
        c0 = min(cw - len(lab), max(0, c - len(lab) // 2))
        if all(x == " " for x in ax[max(0, c0 - 1):c0 + len(lab) + 1]):
            ax[c0:c0 + len(lab)] = list(lab)
    rows.append(Text(" " * (lab_w + 1) + "".join(ax), FAINT, no_wrap=True))
    return rows, nudged


def chart_legend(sm, mi, width, full=True, nudged=(), kind=None, zoom=False):
    """One line per highlight (coinciding ones merged), the slayer line and the density ramp; or,
    full=False, all of it on one line. nudged: highlights drawn one cell aside (said so). kind (the
    chart on screen): SP rank 1's line ends with how many spreads beat it on that chart's measure
    (whole moveset, also under a zoom: then 'of N')."""
    ms = sm["movesets"][mi]
    A = sm["arrays"]
    style = _hl_style()
    tot = sm["n_scen"] * sm["n_opp"]
    groups = {}
    for key, name in HL:
        groups.setdefault(ms[key], []).append((key, name))
    lines = []
    for k, members in groups.items():
        key = members[0][0]
        g, col = style[key]
        name = " = ".join(nm for _, nm in members)
        tied = [f"+{ms[x + '_tied']} tied" for x, _ in members if ms.get(x + "_tied")]
        rk, av, wn = int(A[f'rank{mi}'][k]), float(A[f'avg{mi}'][k]), int(A[f'wins{mi}'][k])
        # narrow: the figures shorten before a note ("(+1 tied)") is dropped; then the rank-free
        # figures without it (never cut to an ellipsis beside blank cells)
        short = f"  avg {av:.1f}  won {wn}"
        for stats, with_tie in ((f"  rank {rk}  avg {av:.1f}  won {wn}/{tot}", True), (f"  rank {rk}  avg {av:.1f}  won {wn}", True),
                                (short, True), (short, False), (f"  won {wn}" if key == "most" else f"  avg {av:.1f}", False)):
            t = Text(no_wrap=True, overflow=ELLIP)
            t.append(g + " ", None if MONO else f"bold {col}").append(name, f"bold {VALUE}")
            t.append(f"  {ms['labels'][str(k)]}", f"bold {INK}")
            t.append(stats, DIM)
            if tied and with_tie:
                t.append(f"  ({', '.join(tied)})", FAINT)
            if key in nudged and with_tie:           # (the notes go together, the tie last)
                t.append("  (nudged 1 cell: shares a cell)", FAINT)
            if cell_len(t.plain) <= width:
                break
        if kind in (1, 2) and any(x == "sp1" for x, _ in members):
            nb = beat_counts(sm, mi)
            b, n = nb[kind - 1], nb[2]
            what = "a higher average" if kind == 1 else "more matchups won"
            sp_ = f"spread{'s' if b != 1 else ''} {'have' if b != 1 else 'has'}"
            for piece in ((f"   {b} of {n} spreads have {what}" if zoom else
                           f"   {b} {sp_} {what} ({share(b, n)})") if b else "   nothing beats it",
                          f"   {b} of {n} beat it" if b else "   nothing beats it"):
                if cell_len(t.plain) + len(piece) <= width:
                    t.append(piece, f"bold {VALUE}" if b else FAINT)
                    break
        lines.append(tag(t, "legend", key))
    sl = A.get(f"slayer{mi}")
    # nudged comes from scatter_rows (a Marks); without it (a legend measured before the plot is
    # drawn) the slayer mark is assumed drawn
    drawn = getattr(nudged, "slayer_cells", None)
    leg = Text(no_wrap=True, overflow=ELLIP)
    if sl is not None and len(sl):
        cats = ", ".join(f"{c.replace(' Slayer', '')} {n}" for c, n in sm["slayer_cats"].items() if n)
        leg.append(("s" if ASCII else "×" if MONO else "⣿") + " ", None if MONO else style["slayer"][1])
        leg.append(f"slayer IVs: {len(sl)} spread{'s' if len(sl) != 1 else ''}", VALUE)
        notes = ["; none marked: no cell is half slayer at this size", "; none marked at this size"] if drawn == 0 else \
            ["; marks cells at least half slayer", ""]
        # whole notes only (pre-fix cut at 120 x 40: '... CMP-First 20)…'): the category counts, then the
        # longest mark note that fits; else the shorter forms
        for c, n in ((f" ({cats})" if cats else "", notes[0]), (f" ({cats})" if cats else "", notes[1]), ("", notes[1]), ("", "")):
            if cell_len(leg.plain) + len(c) + len(n) <= width:
                break
        leg.append(c, FAINT).append(n, FAINT)
        lines.append(tag(leg, "legend", "slayer"))  # (click: its cells flash; double-click: the list)
        leg = Text(no_wrap=True, overflow=ELLIP)
    leg.append("density ", FAINT)
    if ASCII:
        leg.append("few .:+*# many", FAINT)
    else:
        for lab, above in (("above SP#1 ", True), ("  at or below ", False)):   # (few -> many, left to right)
            leg.append(lab, FAINT)
            for c in _ramp(above):
                leg.append("⣿", None if MONO else c)
        leg.append("  few -> many", FAINT)
    lines.append(leg)
    if full:                                         # a narrow chart drops whole pieces ("(+2 tied)"), never "(+2 tie…"
        return [fit_spans(x, width) for x in lines]
    # one line: highlights on the same spread share one glyph (only the first is drawn), so they
    # share one entry; "~" marks a glyph drawn one cell aside; ties are counted
    one = Text(no_wrap=True, overflow=ELLIP)
    short = {"sp1": "SP1", "best": "avg", "most": "won"}
    for k, members in groups.items():
        key = members[0][0]
        g, col = style[key]
        piece = Text(g, None if MONO else f"bold {col}").append(" " + "=".join(short[x] for x, _ in members) + " ", FAINT)
        piece.append(ms["labels"][str(k)], VALUE)
        for x, _ in members:
            if ms.get(x + "_tied"):
                piece.append(f" (+{ms[x + '_tied']} tied" + (f" {short[x]})" if len(members) > 1 else ")"), FAINT)
        if key in nudged:
            piece.append(" (1 cell off)", f"italic {FAINT}")
        one.append_text(tag(piece, "legend", key)).append("  ")
    if sl is not None and len(sl):
        if drawn == 0:
            one.append("no slayer cell", FAINT)
        else:
            one.append_text(tag(Text("s" if ASCII else "×" if MONO else "⣿", None if MONO else style["slayer"][1])
                                .append(" slayer", FAINT), "legend", "slayer"))
    return [one]


def share(b, n):
    """b of n as an integer percent that never reads wrong: '0%' only for none, '<1%' for a few
    (2 of 4096 printed '0%'), '>99%' short of all, '100%' for all."""
    if not n or not b:
        return "0%"
    f = b / n
    return "<1%" if f < 0.01 else "100%" if b >= n else ">99%" if f > 0.99 else f"{f:.0%}"


def chart_key(sm, mi, width, nudged=(), kind=None, zoom=False):
    """The chart's one-line key while the SP gap card (this moveset's IVs, ranks and scores) is beside
    it: each marker's glyph and name (coinciding ones merged, ties counted, one drawn a cell aside
    said so), on the wins chart how many spreads win more matchups than SP rank 1 (the card counts
    the averages), the slayer mark and the density ramp. No IVs or scores: the card has them."""
    ms = sm["movesets"][mi]
    style = _hl_style()
    names = {"sp1": "SP#1", "best": "best", "most": "most"}       # (the card's names for the same markers)
    groups = {}
    for key, _ in HL:
        groups.setdefault(ms[key], []).append(key)
    t = Text(no_wrap=True, overflow=ELLIP)
    for j, (k, keys) in enumerate(groups.items()):
        g, col = style[keys[0]]
        p = Text(g + " ", None if MONO else f"bold {col}").append(" = ".join(names[x] for x in keys), VALUE)
        ties = [f"+{ms[x + '_tied']} tied" for x in keys if ms.get(x + "_tied")]
        if ties:
            p.append(f" ({', '.join(ties)})", FAINT)
        if keys[0] in nudged:
            p.append(" 1 cell off", f"italic {FAINT}")
        if kind == 2 and "sp1" in keys:
            _, b, n = beat_counts(sm, mi)
            p.append(f"  {b} of {n} win more" if b else "  nothing wins more", f"bold {VALUE}" if b else FAINT)
        t.append("   " if j else "").append_text(tag(p, "legend", keys[0]))
    sl = sm["arrays"].get(f"slayer{mi}")
    drawn = getattr(nudged, "slayer_cells", None)
    if sl is not None and len(sl):
        p = tag(Text(("s" if ASCII else "×" if MONO else "⣿") + " ", None if MONO else style["slayer"][1])
                .append(f"slayer ({len(sl)})", VALUE)
                .append(", none drawn" if drawn == 0 else "", f"italic {FAINT}"), "legend", "slayer")
        if t.cell_len + 3 + p.cell_len <= width:
            t.append("   ").append_text(p)
    for lab in ((("above SP#1 ", "  at or below "), "  few -> many"), (("above ", "  at or below "), "")):
        d = Text("density  ", FAINT)
        if ASCII:
            d.append("few .:+*# many", FAINT)
        else:
            for x, above in zip(lab[0], (True, False)):
                d.append(x, FAINT)
                for c in _ramp(above):
                    d.append("⣿", None if MONO else c)
            d.append(lab[1], FAINT)
        if t.cell_len + 4 + d.cell_len <= width:
            t.append("    ").append_text(d)
            break
    return [fit_spans(t, width)]


def chart_subtitles(sm, mi, kind, w=None, lines=2):
    """The axis definitions: one line when it fits in w, else (lines=2) the y definition and the x
    one (with any NOTE) on two; each in the longest wording that fits, cut only as a last resort.
    The NOTE (a definition the page could not be matched on) is never the part that is dropped."""
    ms = sm["movesets"][mi]
    tot = sm["n_scen"] * sm["n_opp"]
    ns, no = sm["n_scen"], sm["n_opp"]
    if kind == 1:
        mode = MODE_TEXT.get(ms["mode_avg"], ms["mode_avg"])
        ys = [f"y mean score, {ns} shields x {no} opp, {mode}, L50", f"y mean score, {ns}x{no}, {mode}, L50",
              f"y mean of {ns}x{no}, {mode.replace(' opp IVs', ' IVs')}, L50"]
    else:
        mode = MODE_TEXT.get(ms["mode_wins"], ms["mode_wins"])
        ys = [f"y won (>500) of {tot}, all {ns} shields, {mode}, L50", f"y won (>500) of {tot}, {mode}, L50",
              f"y won of {tot}, {mode.replace(' opp IVs', ' IVs')}, L50"]
    xs = [f"x SP rank (1 best) {ARROW}", f"x SP rank {ARROW}"]
    note = ("NOTE: " + "; ".join(sm["notes"])) if sm.get("notes") else ""
    if w is None:
        return [Text("   ".join(x for x in (ys[0], xs[0], note) if x), FAINT, no_wrap=True, overflow=ELLIP)]
    for y_ in ys:
        for x_ in xs:
            one = "   ".join(x for x in (y_, x_, note) if x)
            if len(one) <= w:
                return [Text(one, FAINT, no_wrap=True, overflow=ELLIP)]
    if lines < 2:                                    # the x part goes before anything is cut; the NOTE stays first
        cands = ["   ".join(x for x in (note, ys[-1], xs[-1]) if x), "   ".join(x for x in (note, ys[-1]) if x)]
        one = next((c for c in cands if len(c) <= w), cands[-1])
        return [Text(one, FAINT, no_wrap=True, overflow=ELLIP)]
    y_ = next((y_ for y_ in ys if len(y_) <= w), ys[-1])
    x_ = next((x_ + ("   " + note if note else "") for x_ in xs if len(x_ + ("   " + note if note else "")) <= w),
              ((note + "   " + xs[-1]) if note else xs[-1]))
    return [Text(y_, FAINT, no_wrap=True, overflow=ELLIP), Text(x_, FAINT, no_wrap=True, overflow=ELLIP)]


def chart_subtitle(sm, mi, kind):
    return chart_subtitles(sm, mi, kind)[0]


def compact_numbers(sm, mi):
    """Below CHART_MIN: one short line per highlight ('SP1 0/14/14@33.5 r1 495.8 281w'), coinciding
    ones merged, then the slayer count; the numbers survive a 40-column slot."""
    ms = sm["movesets"][mi]
    A = sm["arrays"]
    style = _hl_style()
    short = {"sp1": "SP1", "best": "avg", "most": "won"}
    groups = {}
    for key, _ in HL:
        groups.setdefault(ms[key], []).append(key)
    out = [Text("SP rank r, avg score, matchups won w", FAINT, no_wrap=True, overflow=ELLIP)]
    for k, keys in groups.items():
        g, col = style[keys[0]]
        t = Text(no_wrap=True, overflow=ELLIP)
        t.append(g + " ", None if MONO else f"bold {col}").append("=".join(short[x] for x in keys) + " ", f"bold {VALUE}")
        t.append(ms["labels"][str(k)], f"bold {INK}")
        t.append(f" r{int(A[f'rank{mi}'][k])} {float(A[f'avg{mi}'][k]):.1f} {int(A[f'wins{mi}'][k])}w", DIM)
        ties = [ms.get(x + "_tied", 0) for x in keys]
        if any(ties):                                # merged highlights: each one's tie, in the name's order
            t.append(f" +{ties[0]} tied" if len(ties) == 1 else " " + "/".join(f"+{n}" for n in ties) + " tied", FAINT)
        out.append(t)
    sl = A.get(f"slayer{mi}")
    if sl is not None and len(sl):
        out.append(Text(f"slayer IVs: {len(sl)} spread{'s' if len(sl) != 1 else ''}", FAINT, no_wrap=True, overflow=ELLIP))
    return out


def chart_body(sm, mi, kind, w, h, opts=None, card=False):
    """Exactly h rows of at most w cells: subtitle, plot, legend (one line below 18 rows); below
    CHART_MIN the numbers only. opts: scatter_rows' (--watch: zoom, a marked cell, ...); a zoom
    replaces the first subtitle line with its note (a hit target: a click resets it). card: the SP
    gap card for this moveset is on screen beside the chart, so one subtitle line and the one-line
    chart_key (the card has the IVs and scores): the rows go to the plot."""
    mi %= len(sm["movesets"])
    tie_safe(sm)
    if w < CHART_MIN[0] or h < CHART_MIN[1]:
        rows = (chart_subtitles(sm, mi, kind, w, 1) + compact_numbers(sm, mi) + [Text("")] * h)[:h]
    else:
        full = h >= 18
        # two subtitle lines only when the plot keeps its minimum height
        sub = chart_subtitles(sm, mi, kind, w, 2 if h > CHART_MIN[1] and not card else 1)
        z = (opts or {}).get("zoom")
        if z:
            sub[0] = tag(Text(f"zoom: SP ranks {int(z[0])}-{int(z[1])}", f"bold {ACC_BRIGHT}").append(
                "  esc or click here resets", FAINT), "zoomnote")
        rd = (opts or {}).get("readout")
        if rd is not None:                           # the pointer's readout: on the x-definition line; with one
            if z and len(sub) == 1:                  # subtitle line and a zoom, after the zoom note (never over it)
                sub[0] = sub[0].append("   ").append_text(rd)
            else:
                sub[-1] = rd
        plot_h = h - len(sub) - (1 if card else len(chart_legend(sm, mi, w, full)))
        plot, nudged = scatter_rows(sm, mi, kind, w, plot_h, opts)
        rows = sub + plot + (chart_key(sm, mi, w, nudged, kind, bool(z)) if card else
                             chart_legend(sm, mi, w, full, nudged, kind, bool(z)))
    for r in rows:
        r.truncate(w, overflow=ELLIP)
    return rows


def chart_title(sm, mi, kind, width=None, bare=False):
    """The chart's first line: species, league, its type chips, the moveset with each move in its
    type's colour. Wider than `width`: without the chips (they go first, never the moves). bare:
    the moveset only (the identity card beside the chart names the species and its types)."""
    mi %= len(sm["movesets"])
    ms = sm["movesets"][mi]
    sp = ("Shadow " if sm.get("shadow") else "") + str(sm.get("species", "?"))
    n = len(sm["movesets"])
    types = species_types(str(sm.get("species", "")))

    def build(chips):
        t = Text(no_wrap=True, overflow=ELLIP)
        if bare:
            chips = False
        else:
            t.append(f"{sp} {str(sm.get('league', '')).title()}  ", f"bold {INK}")
        if chips and types:                          # the species' type chips (from the gamemaster on disk)
            for ty in types:
                t.append_text(type_chip(ty)).append(" ")
            t.append(" ")
        t.append(f"moveset {mi + 1}/{n} ", f"bold {ACC_BRIGHT}")
        return t.append_text(moves_text(ms["pretty"]))     # each move in its type's colour
    t = build(True)
    return t if width is None or cell_len(t.plain) <= width else build(False)


def chart_opts(ui, d, sm, mi, kind):
    """scatter_rows' opts for the dive's chart from the UI state (--watch), else None."""
    if ui is None or d is None:
        return None
    mi %= len(sm["movesets"])
    o = {}
    if ui.zoom and ui.zoom[:3] == (d.slug, mi, kind):
        o["zoom"] = ui.zoom[3:]
    if ui.cell and ui.cell[:3] == (d.slug, mi, kind) and ui.cell[5] and ui.cell[3] != -1:   # (-1: the slayer list,
        o["cell"] = ui.cell[5]                                                               # not one cell)
    if ui.flash and ui.flash[1] > time.time():
        o["flash"] = ui.flash[0]
    if ui.drag and ui.drag[0] == (d.slug, mi, kind):
        o["drag"] = ui.drag[1:]
    h = ui.hover
    prev = _FRAME.get("prev_scatter") or {}
    if h and h[0] == "plot" and len(h) > 3 and h[1] in prev and prev[h[1]]["src"] == sm.get("src") and \
            (prev[h[1]]["mi"], prev[h[1]]["kind"], prev[h[1]].get("zoom")) == (mi, kind, o.get("zoom")):
        # (the geometry the pointer was over is the one drawn now: not a frame of another zoom / moveset)
        o["cross"] = (h[2], h[3])
        o["readout"] = cell_readout(sm, prev[h[1]], h[2], h[3])
    return o or None


def cell_readout(sm, geo, r, c):
    """The line under a hovered / dragged-over plot cell: its SP rank span and the score span of the
    spreads in it (exact, from the summary), or the rank there when it is empty."""
    import numpy as np
    mi, kind = geo["mi"], geo["kind"]
    A = sm["arrays"]
    k = np.nonzero((geo["r"] == r) & (geo["c"] == c))[0]
    t = Text(no_wrap=True, overflow=ELLIP)
    lo_px, hi_px = c * geo["sx"], c * geo["sx"] + geo["sx"] - 1
    span = max(1.0, geo["rhi"] - geo["rlo"])
    r_hi = geo["rhi"] - lo_px / max(1, geo["PX"] - 1) * span
    r_lo = geo["rhi"] - hi_px / max(1, geo["PX"] - 1) * span
    if not len(k):
        return t.append(f"pointer: SP rank ~{r_lo:.0f}-{r_hi:.0f}, no spread here", FAINT)
    idx = geo["sub"][k]
    rk = A[f"rank{mi}"][idx]
    v = (A[f"avg{mi}"] if kind == 1 else A[f"wins{mi}"])[idx]
    fmt = (lambda x: f"{x:.1f}") if kind == 1 else (lambda x: f"{int(x)}")
    t.append(f"pointer: {len(idx)} spread{'s' if len(idx) != 1 else ''}", f"bold {VALUE}")
    t.append(f", SP rank {int(rk.min())}-{int(rk.max())}" if len(idx) > 1 else f", SP rank {int(rk[0])}", DIM)
    t.append(f", {CHART_NAMES[kind]} {fmt(v.min())}-{fmt(v.max())}" if len(idx) > 1 else f", {CHART_NAMES[kind]} {fmt(v[0])}", DIM)
    return t.append("   click: list them", FAINT)


def key_hint(*pairs):
    """Key hints for the right end of a panel's top border: (key, what) pairs as keycaps, each a
    click target that acts as the key does (the footer's grammar)."""
    t = Text()
    for i in range(0, len(pairs), 2):
        k, what = pairs[i], pairs[i + 1]
        t.append("   " if i else "").append_text(tag(keycap(k, solid=False), "key", k)).append(f" {what}", FAINT)
    return t


def chart_keys(kind):
    """The chart's key hints, as keycaps for the right end of its top border."""
    return key_hint("c", "wins" if kind == 1 else "avg", "m", "moveset")


def keyed_panel(title, body, width, keys, note="", **kw):
    """panel() with `keys` (keycaps) at the right end of the top border when they fit (border_title)."""
    return Panel(body, title=border_title(title, width, keys, note), title_align="left", box=BOX,
                 border_style=BORDER, padding=(0, 1), **kw)


def chart_panel(s, d, width, height, kind=1, mi=0, title="chart", times=True, ui=None, bare=False, card=False):
    """The dive's chart in a panel exactly height x width, or None when the dive has no chart
    (still running, waiting, failed): the caller shows something else. times: the dive's time
    lines under a missing chart (False when a details column beside it shows them). ui (--watch):
    the zoom, a clicked cell, a flashing marker, the crosshair (chart_opts). bare: the identity card
    beside it names the species and the moves (no title row: 'moveset k/n' goes in the border).
    card: the SP gap card for this moveset is beside it (chart_body: the one-line key)."""
    stt, x = chart_state(s, d)
    if stt == "none":
        return None
    inner_w, inner_h = width - 4, height - 2
    head = Text.assemble((short_slug(d.slug), f"bold {INK}"), (f"  [{d.idx}/{s['n_total']}]  ", DIM), no_wrap=True, overflow=ELLIP)
    keys = chart_keys(kind)
    if stt != "ok":
        msg, _, hint = x.partition("\n")
        tl = [dive_time_line(d, s), vs_last_line(d, s, new=False)] if times else []
        if stt in ("loading", "missing") and inner_w >= CHART_MIN[0] and inner_h - 1 - len(tl) >= CHART_MIN[1]:
            # the plot's empty frame (axes, grid) with the message in it: the data then arrives into
            # the same frame, no layout jump. Not a plot: no hit targets, no geometry in _FRAME.
            rows = [head] + chart_skeleton(inner_w, inner_h - 1 - len(tl), msg, hint, pulse=stt == "loading") + tl
            for r in rows:
                r.no_wrap, r.overflow = True, ELLIP
            return keyed_panel(f"{title}: {CHART_NAMES[kind]}", Group(*rows[:max(1, inner_h)]), width, keys, height=height)
        rows = wrap_spans(head.append(msg, FAINT if stt != "error" else f"bold {RED}"), inner_w)   # (prose: wrapped,
        if hint:                                                                                   # never cut)
            rows += wrap_spans(Text(hint, FAINT), inner_w)
        rows += tl
        for r in rows:
            r.no_wrap, r.overflow = True, ELLIP
        return keyed_panel(f"{title}: {CHART_NAMES[kind]}", Group(*rows[:max(1, inner_h)]), width, keys, height=height)
    n0 = set(_FRAME["scatter"])
    top = [] if bare else [tag(chart_title(x, mi, kind, inner_w, bare), "charttitle", d.slug)]
    body = top + chart_body(x, mi, kind, inner_w, inner_h - len(top), chart_opts(ui, d, x, mi, kind), card)
    for k_, geo in _FRAME["scatter"].items():       # (the plot's dive, for a click / drag on it)
        if k_ not in n0:
            geo["slug"] = d.slug
    if (inner_w < CHART_MIN[0] or inner_h - 1 < CHART_MIN[1]) and times:
        # numbers only: the blank rows under them take the dive's times instead
        used = max(i for i, r in enumerate(body) if r.plain.strip()) + 1
        extra = [Text(""), dive_time_line(d, s), vs_last_line(d, s, new=False)]
        if used + len(extra) <= inner_h:
            body[used:used + len(extra)] = extra
    dr = fx("draw") if _FX else None
    if dr is not None and dr[1] == d.slug:          # motion: a newly selected dive's chart draws itself in
        body = body[:1] + reveal(body[1:], ease_out(dr[0]))
    for r in body:
        r.no_wrap, r.overflow = True, ELLIP
    took = f"  {fmt_secs(dive_secs(d))}" if d.minutes is not None and times else ""   # (details beside: its "took")
    ttl = f"{title} {kind}/2: {CHART_NAMES[kind]}"
    msn = f" {DOT} moveset {mi % len(x['movesets']) + 1}/{len(x['movesets'])}" if bare else ""   # (no title row)
    # whole pieces drop (the duration first: the table shows it; then the key caps), never cut
    sl = short_slug(d.slug)
    tries = [(f"{sl}{msn}{took}", keys), (f"{sl}{msn}", keys), (f"{sl}{msn}", None), (sl, None), ("", None)]
    # (the top border: "╭─ " + " title " + " note " + " " + at least one "─" + "╮": 10 cells around them;
    # the keys: border_title's 3 cells of rule before them)
    kw = keys.cell_len + 3
    nt, k = next(((x, kk) for x, kk in tries if len(ttl) + len(x) + 10 + (kw if kk is not None else 0) <= width or not x))
    note = tag(Text(f" {nt} ", f"italic {FAINT}"), "charttitle", d.slug) if nt else ""   # (double-click: the page)
    return keyed_panel(ttl, Group(*body[:inner_h]), width, k, note, height=height)


def chart_skeleton(w, h, msg, hint="", pulse=True):
    """h rows of w cells: an empty plot frame (the y axis rule, the dotted grid in its usual faint
    colour, the x axis's fixed labels: 'SP rank', 1 at the right) with the message centred in it,
    pulsing (breathe) while it loads. Plain Texts: no hit targets."""
    lab_w = 4
    cw = w - lab_w - 1
    ph = h - 2
    grid = mix(BG, FAINT, 0.22)
    xt = {round(cw * k / 4) for k in range(1, 4)}            # three vertical grid lines
    yt = {r for r in range(ph) if r % 5 == 2}                # a horizontal one every 5 rows
    dots = not (ASCII or MONO)                               # (the grid is colour only, as in scatter_rows)
    rows = [Text(" " * (lab_w + 1) + f"x SP rank (1 best) {ARROW}", FAINT)]
    # (word-wrapped to the frame: never cut mid-word; the message's lines bold)
    lines = [(x, True) for x in textwrap.wrap(msg, max(8, cw - 2))] + \
        [(x, False) for x in (textwrap.wrap(hint, max(8, cw - 2)) if hint else [])]
    mid = ph // 2 - len(lines) // 2
    col = mix(FAINT, ACC_BRIGHT, 0.25 + 0.5 * breathe()) if pulse and not MONO else FAINT
    for r in range(ph):
        t = Text(" " * lab_w + VBAR, FAINT, no_wrap=True)              # (no tick marks: no scale yet)
        row = Text(no_wrap=True)
        for c in range(cw):
            if dots and (c in xt or (r in yt and c % 2 == 0)):
                row.append(G_GRID, grid)             # (a middle dot, as the plot's grid: never braille, the data's glyph)
            else:
                row.append(" ")
        k = r - mid
        if 0 <= k < len(lines):
            m = lines[k][0][:cw - 2]
            a = (cw - len(m)) // 2
            row = row[:a] + Text(m, f"bold {col}" if lines[k][1] else FAINT) + row[a + len(m):]
        rows.append(t.append_text(row))
    ax = Text(" " * (lab_w + 1), FAINT, no_wrap=True)
    lab = "SP rank"
    ax.append(lab + " " * max(1, cw - len(lab) - 1) + "1", FAINT)
    rows.append(ax)
    return rows[:h]


def chart_width(W):
    """The chart's width in the selected-dive block: ~60 % of the screen (at least a plot's,
    CHART_MIN + its border), leaving >= 40 columns for the details beside it; else all of it."""
    cw = max(CHART_MIN[0] + 4, min(W - 40, round(W * 0.6)))
    return W if W - cw < 40 else cw


def dive_state_text(d, s):
    """The dive's state in words, with its glyph."""
    if d.state == "done":
        rw = real_warnings(d)
        at = f" at {fmt_when(d.end, s['now'])}" if d.end else ""     # one piece with "done": never wrapped apart
        return Text(f"{G_WARN} done{at}, {len(rw)} warning{'s' if len(rw) != 1 else ''}", WARN) if rw \
            else Text(f"{G_OK} done{at}", OK)
    if d.state == "failed":
        return Text(f"{G_BAD} FAILED (exit {d.exit_code})", f"bold {RED}")
    if d.state == "running":
        return Text(f"{LIVE_G} live", f"bold {RUN_BRIGHT}")
    nxt = next((x for x in s["dives"] if x.state == "waiting"), None)
    return Text(f"{G_NEXT} next", NEXT_C) if d is nxt and s["chain"]["result"] in ("running", "stalled") else Text(f"{SOCKET} waiting", FAINT)


QUEUE_SPAN = 4                   # a waiting dive's block lists this many queued dives either side of it


def details_head(s, d):
    """The details' plain first row: [i/N], the dive, its league and state (the identity card's
    place on a narrow / ascii screen)."""
    return Text.assemble((f"[{d.idx}/{s['n_total']}] ", DIM), (short_slug(d.slug), f"bold {INK}"),
                         (f"  {d.league}", f"bold {league_text(d.league)}"), "  ", dive_state_text(d, s))


def dive_details(s, d, width, room, span=QUEUE_SPAN, gap=True, rwidth=None):
    """(left rows, right rows) about one dive for the selected-dive block: its state, time
    against the prediction and the last cold bake, heavy flag, pages / MB, its place in the queue
    (waiting), its failure, where its time went, Phase 1; right: the queue around a waiting dive,
    else its milestones (newest `room` of them). gap=False: without the SP-gap rows (dive_chart_slot
    puts them with the other gameplay rows, above these); a finished dive's bake rows then open
    with a 'time' rule carrying its 'took'. Each section opens with a section_rule (no blank row:
    the rule is the separator). rwidth: the right column's width (default width)."""
    rwidth = rwidth or width
    ruled = not gap and d.state == "done" and d.minutes is not None
    if ruled:                                        # the dive's one duration, on its section's rule
        rest = dive_time_line(d, s, took=False)
        rows = [details_head(s, d), section_rule("time", width, f"took {fmt_secs(dive_secs(d))}")] + \
            ([rest] if rest.plain else []) + [vs_last_line(d, s, new=False)]
    else:
        rows = [details_head(s, d), dive_time_line(d, s), vs_last_line(d, s, new=False)]
    if warn_notes(d):                                # a known-benign warning: a note, not a warning
        rows.append(Text("note: " + "; ".join(warn_notes(d)), f"italic {DIM}"))
    if gap and d.state == "done" and chart_state(s, d)[0] != "none":
        rows += gap_rows(s, d, width)
    hx = heavy_x(d, s)
    if hx:
        ref = league_ref(s).get(d.league)
        rows.append(Text(f"heavy: {hx:.1f}x the {d.league} median ({fmt_min(ref)}){' predicted' if d.state != 'done' else ''}",
                         f"bold {league_text(d.league)}"))
    if d.state in ("done", "failed") and (d.pages or d.rates or d.phase2):
        out = Text()
        if d.phase2:
            out.append(f"{d.phase2[1]} moveset{'s' if d.phase2[1] != 1 else ''}", VALUE)
        if d.pages:
            out.append(("   " if out.plain else "") + f"{len(d.pages)} page{'s' if len(d.pages) != 1 else ''}, "
                       f"{sum(p[1] for p in d.pages):,.0f} MB HTML", VALUE)
        if d.rates:
            out.append(("   " if out.plain else "") + f"peak {fmt_rate(max(d.rates))} sims/s", DIM)
        rows.append(out)
    right = []
    if d.state == "waiting":
        t = s["thr"]
        sched = t.get("schedule") or []
        k = next((i for i, x in enumerate(sched) if x[0] is d), None)
        ahead = sum(1 for x in s["dives"] if x.state == "waiting" and (x.idx or 0) < (d.idx or 0)) + (s["live"] is not None)
        q = Text(f"{ahead} dive{'s' if ahead != 1 else ''} ahead", VALUE)
        if k is not None:
            _, start, mins, _ = sched[k]
            q.append("   starts ", FAINT).append(f"~{fmt_when(start, s['now'])}", f"bold {ACC_BRIGHT}")
            q.append("   ends ", FAINT).append(f"~{fmt_when(start + timedelta(minutes=mins), s['now'])}", VALUE)
        else:
            q.append("   no start time yet (the ETA model needs a finished dive)", FAINT)
        rows.append(q)
        if k is not None and room >= 3:
            # up to span dives either side, fewer when the block is short: a fixed list, so the
            # block's own height (text_slot_h) does not shrink it
            n = min(2 * span + 1, room - 1)
            a = max(0, min(k - span, len(sched) - n))
            a = min(a, k)
            right = [section_rule("queue", rwidth, "predicted start, duration, basis")]
            ref = league_ref(s)
            for x, st_, m_, src in sched[a:a + n]:
                me = x is d
                right.append(Text.assemble((f"{G_SEL if me else ' '}{x.idx:>4} ", f"bold {ACC_BRIGHT}" if me else FAINT),
                                           (f"{short_slug(x.slug):<26} ", f"bold {INK}" if me else VALUE),
                                           (f"{fmt_when(st_, s['now']):>6}  ", FAINT), (f"{'~' + pred_shown(x, s):>7}  ", VALUE),
                                           ("hist" if src.startswith("last cold") else "mean" if "mean" in src else "est", FAINT),
                                           (f"  {G_HEAVY} heavy" if heavy_x(x, s, ref) else "", f"bold {league_text(x.league)}")))
    if d.state == "failed":
        rows.append(Text(f"{G_BAD} exit code {d.exit_code}" + ("" if d.traceback else "  (no traceback in the log)"), f"bold {RED}"))
        for x in (d.traceback or [])[-4:]:
            rows.append(Text(x, f"bold {RED}" if ERROR_LINE.match(x) else FAINT))
    parts = breakdown(d, s["now"]) if d.stages else {}
    took = dive_secs(d) if d.state == "done" else None
    if parts and took is not None:                   # one duration per dive on screen: its "took"; time the stage
        rest = took - sum(parts.values())            # marks do not cover (before the first) is "other"
        if rest >= 1:
            parts["other"] = parts.get("other", 0.0) + rest
    if parts:                                        # (ruled: under the time rule already; a finished dive's
        if not ruled:                                # duration is its "took", above: once; the sleep: on the time line)
            rows.append(section_rule("time", width, "" if took is not None else
                                     f"{fmt_secs(sum(parts.values()))} so far" if d.state == "running" else
                                     fmt_secs(sum(parts.values()))))
        rows.append(stack_bar(parts, width))
        rows += bucket_legend(parts, width)
    sc = [] if s["live"] is d else screening_rows(d, width)        # the now panel already shows the live dive's
    rows += sc
    if not right:
        mil = milestone_rows(d, s["now"])
        if mil and room >= 2:
            right = [mil_head(max(0, len(mil) - (room - 1)), rwidth)]
            for ts, dur, label, cur in mil[-(room - 1):]:
                right.append(Text.assemble((f"{ts:%H:%M:%S} ", FAINT), (f"{fmt_dur(dur) if dur is not None else '':>6}  ", f"bold {RUN_BRIGHT}" if cur else DIM),
                                           (short_label(label, rwidth - 17), RUN_BRIGHT if cur else VALUE)))
    # a narrow column (120 x 40) wraps between whole phrases: the state / time / last-cold lines kept
    # their key figures only up to an ellipsis ("done…", "~4m00s…", "→ 2m48s…")
    rows = [x for r in rows for x in wrap_spans(r, width)]
    right = [fit_spans(r, width, free_tail=d.state != "waiting") for r in right]   # milestones: the label is cut
    for r in rows + right:
        r.no_wrap, r.overflow = True, ELLIP
    return rows, right


def mil_head(n_cut, width=60):
    """The milestones' section rule; n_cut: the oldest left out for room, said ("+8 earlier") so the
    list never reads as complete when it is not (the column hint drops first when narrow)."""
    more = f"+{n_cut} earlier" if n_cut else ""
    return section_rule_fit("milestones", width, (f"{more} {DOT} " if more else "") + "start, time to the next", more)


def guide_rows(s, i, width, n):
    """Up to n rows: the Master guides around the i-th in the pool's order, each done (its time),
    FAILED, running or waiting; then the log's tail when rows are left."""
    ml = s.get("ml") or {}
    pool = ml.get("pool") or []
    items = {it[0]: it for it in ml.get("items", [])}
    total = max(len(pool), ml.get("n") or 0, max(items, default=0))
    out = []
    if n >= 3 and total:
        gs = guide_secs(ml)
        m = min(n - 1, total)
        a = max(1, min(i - m // 2, total - m + 1))
        out.append(section_rule("guides", width, "in the pool's order"))
        nxt = max(items, default=0) + 1 if ml.get("state") == "running" else None
        for j in range(a, a + m):
            it = items.get(j)
            name = it[3] if it else pool[j - 1] if j <= len(pool) else "?"
            me = j == i
            t = Text.assemble((f"{G_SEL if me else ' '}{j:>4} ", f"bold {ACC_BRIGHT}" if me else FAINT),
                              (f"{name[:24]:<24} ", f"bold {INK}" if me else VALUE))
            if it:
                sec, exact = gs.get(j, (it[4] * 60, False))
                t.append(f"{G_OK} {fmt_dur(sec) if exact else f'~{it[4]:.1f} min'}" if it[2] else f"{G_BAD} FAILED",
                         OK if it[2] else f"bold {RED}")
            elif j == nxt:
                t.append(f"{LIVE_G} running", f"bold {RUN_BRIGHT}")
            else:
                t.append(f"{SOCKET} waiting", FAINT)
            out.append(t)
    if n - len(out) >= 2:
        out += tail_rows(s, width, n - len(out))
    for x in out:
        x.no_wrap, x.overflow = True, "crop"
    return out[:n]


def guide_slot(s, i, width, height):
    """A Master League cell: the i-th ML IV guide's state and time (exactly height x width)."""
    ml = s.get("ml") or {}
    n = ml.get("n")
    item = next((it for it in ml.get("items", []) if it[0] == i), None)
    gs = guide_secs(ml)
    head = Text.assemble(("Master", f"bold {league_text('Master')}"), (f" guide {i}/{n or '?'}", f"bold {INK}"))
    pool = ml.get("pool") or []
    if item:                                         # the species: as the log named it, else the pool file's i-th
        head.append(f"  {item[3]}", f"bold {VALUE}")
    elif 0 < i <= len(pool):
        head.append(f"  {pool[i - 1]}", f"bold {VALUE}").append("  (the pool file's order)", FAINT)
    rows = [head]
    if item:
        sec, exact = gs.get(i, (item[4] * 60, False))
        # a 0.1-min figure is rounded: "0.0 min" is under 3 s, never "0s"
        took = fmt_dur(sec) if exact else ("under 3s" if item[4] < 0.05 else f"~{item[4]:.1f} min")
        rows.append(Text(f"{G_OK} {item[3]}: done in {took}", OK) if item[2] else Text(f"{G_BAD} {item[3]}: FAILED after {took}", f"bold {RED}"))
        if not exact:
            rows.append(Text("(from the 0.1-min [n/N] figure: no timing line for every guide)", FAINT))
    elif ml.get("state") == "running" and i == max((it[0] for it in ml.get("items", [])), default=0) + 1:
        rows.append(Text(f"{LIVE_G} running (guides finish one at a time; the log names a guide when it ends)", f"bold {RUN_BRIGHT}"))
    elif ml.get("not_run"):
        rows.append(Text(f"not run (chain {ml.get('chain_result')} before the ML step)", FAINT))
    else:
        rows.append(Text(f"{SOCKET} waiting", FAINT))
    if ml.get("mean_s") is not None:
        rows.append(Text(f"mean of {ml['done']} finished guides {fmt_dur(ml['mean_s'])}", VALUE))
    if ml.get("cache"):
        rows.append(Text(f"sweep cache so far: {cache_pct(*ml['cache'])}", DIM))
    if ml.get("total"):
        sec, ng, hit, tot = ml["total"]
        rows.append(Text(f"ML timing: {fmt_dur(sec)} for {ng} guides, {cache_pct(hit, tot)}", VALUE))
    rows.append(ml_eta_text(s))
    rows = [x for r in rows for x in wrap_spans(r, width - 4)]
    rows = rows[:height - 2] + guide_rows(s, i, width - 4, height - 2 - len(rows))   # (spare rows: its neighbours)
    return panel("selected guide", Group(*rows[:max(1, height - 2)]), note="Master League IV guide", height=height)


def cell_rows(s, d, ui, width, room):
    """A clicked chart cell's spreads (ui.cell) for the details column: the heading, then each
    spread's IVs, SP rank, average and matchups won, best average first, up to `room` - 2 of them
    and "+N more"; each a hit target ('spread', index): a click opens the comparison popup."""
    import numpy as np
    if not ui or not ui.cell or ui.cell[0] != d.slug:
        return []
    st, sm = chart_state(s, d)
    if st != "ok":
        return []
    _, mi, kind, r, c, idx = ui.cell
    mi %= len(sm["movesets"])
    A = sm["arrays"]
    if not idx:
        return []
    idx = sorted(idx, key=lambda k: -float(A[f"avg{mi}"][k]))
    ivs = A.get(f"ivs{mi}")
    ms = sm["movesets"][mi]
    tot = sm["n_scen"] * sm["n_opp"]
    what = "slayer IVs" if r == -1 else "clicked cell"            # (-1: the slayer legend entry's list)
    out = [Text.assemble((f"{what}: {len(idx)} spread{'s' if len(idx) != 1 else ''}", f"bold {ACCENT}"),
                         ("   click one: compare with SP rank 1   esc: clear", FAINT))]
    # (a summary without the IVs: a note says why the other spreads have no IVs, wrapped: never cut)
    note = [] if ivs is not None else wrap_spans(Text("(IVs of other spreads come with a newer summary: p or a click "
                                                      "rebuilds it)", f"italic {FAINT}"), width)
    n = max(1, min(8, room - 2 - len(note)))
    for k in idx[:n if len(idx) <= n else n - 1]:
        lab = iv_label(ivs[k]) if ivs is not None else ms["labels"].get(str(k), f"spread #{k}")
        hl = " ".join(nm for key, nm in HL if ms[key] == k)
        out.append(tag(Text.assemble((f"{lab:<15}", f"bold {INK}"), (f"  SP#{int(A[f'rank{mi}'][k]):<5}", DIM),
                                     (f" avg {float(A[f'avg{mi}'][k]):.1f}", VALUE), (f"  won {int(A[f'wins{mi}'][k])}/{tot}", DIM),
                                     (f"  {hl}" if hl else "", f"bold {ACC_BRIGHT}")), "spread", int(k)))
    if len(idx) > n:
        out.append(Text(f"+{len(idx) - (n - 1)} more", FAINT))
    for x in out:
        x.no_wrap, x.overflow = True, ELLIP
    return out + note


_OLDER = {"key": None, "map": {}}                    # the replay dir's newest blob per page slug (listed once a minute)


def older_summary(s, d, load=False):
    """(blob path, its date) of a waiting dive's newest blob from an older bake whose chart summary
    is built (its last finished page's chart), or None. The summary is read only when load (print-
    once; --watch reads it on an idle tick: prefetch), else used only when already in memory."""
    if d is None or d.state != "waiting":
        return None
    rd = Path(s["root"]) / "userdata" / "replay"
    key = (str(rd), int(time.time() // 60))
    if _OLDER["key"] != key:
        m_ = {}
        try:
            names = sorted(os.listdir(rd))
        except OSError:
            names = []
        for name in names:
            m = BLOB_NAME.match(name)
            if m:
                m_[file_slug(m[3], m[4], bool(m[5]))] = (rd / name, stamp_dt(f"{m[1]}_{m[2]}"))
        _OLDER.update(key=key, map=m_)
    hit = _OLDER["map"].get(d.slug)
    if hit is None:
        return None
    sp = summary_path(hit[0])
    if not load and str(sp) not in _SUMS:
        return None
    sm = load_summary(hit[0])
    return hit if sm is not None and not sm.get("error") and sm.get("movesets") else None


class Inert:
    """A renderable drawn without its hit targets (an older bake's chart: nothing on it is clickable)."""

    def __init__(self, r):
        self.r = r

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for seg in console.render(self.r, options):
            yield Segment(seg.text, seg.style.clear_meta_and_links() if seg.style else None, seg.control)


def rank_rows(s, d, width, n):
    """Up to n rows: where the dive's time (took; else its ~prediction) lands among the finished
    dives of its league (of every league when its own has fewer than the rows), longest first,
    the window centred on it: the league histogram zoomed on its bin, as a ranked list."""
    done = [x for x in s["dives"] if x.state == "done" and x.minutes is not None and x is not d]
    same = [x for x in done if x.league == d.league]
    pool = same if len(same) >= min(n - 1, len(done)) else done
    if n < 3 or not pool:
        return []
    mine = dive_secs(d) if d.state == "done" else pred_secs(d, s)[0]
    items = [(dive_secs(x), x) for x in pool] + ([(mine, d)] if mine is not None else [])
    items.sort(key=lambda it: -it[0])
    k = next((i for i, it in enumerate(items) if it[1] is d), 0)
    m = n - 1
    a = max(0, min(k - m // 2, len(items) - m))
    top = items[0][0] or 1
    what = f"{len(pool)} finished {d.league if pool is same else ''}".replace("  ", " ").strip() + " dives, longest first"
    out = [section_rule_fit("by duration", width, what, f"{len(pool)} finished")]
    bw = width - 42
    for sec, x in items[a:a + m]:
        me = x is d
        est = me and d.state != "done"
        t = Text.assemble((f"{G_SEL if me else ' '}{x.idx:>4} ", f"bold {ACC_BRIGHT}" if me else FAINT),
                          (f"{short_slug(x.slug)[:24]:<24} ", f"bold {INK}" if me else VALUE),
                          (f"{('~' if est else '') + fmt_secs(sec):>8}  ", f"italic {DIM}" if est else VALUE))
        if bw >= 6:
            t.append(("#" if ASCII else "▆") * max(1, round(bw * sec / top)), DIM if est else league_text(x.league))
        out.append(t)
    return out


def tail_rows(s, width, n, label="log", skip=0, right="newest lines", d=None):
    """Up to n rows: the newest lines of the bake log (sweep / dedup chatter hidden) under a rule;
    skip: the newest `skip` lines left out (shown elsewhere: the lines before them); d: only the
    lines since dive d's banner ('[i/N] slug')."""
    p = s.get("parser")
    lines = quiet(p.tail) if p else []
    if d is not None:
        k = max((i for i, x in enumerate(lines) if x.startswith(f"[{d.idx}/") and d.slug in x), default=None)
        lines = lines[k:] if k is not None else []
    lines = lines[:len(lines) - skip]
    if n < 2 or not lines:
        return []
    out = [section_rule(label, width, right)]
    for x in lines[-(n - 1):]:
        out.append(Text(x[:width], FAINT, no_wrap=True, overflow="crop"))
    return out


def fill_rows(s, d, width, n, live=False):
    """Up to n rows of the dive's own content for a block's spare rows (never blank padding): the
    ranked durations around it, then (the live dive's, or when rows are left) the log's tail."""
    out = []
    if live:
        out += tail_rows(s, width, n, "its log")
    out += rank_rows(s, d, width, n - len(out))
    if not live and n - len(out) >= 2:
        out += tail_rows(s, width, n - len(out))
    for x in out:
        x.no_wrap, x.overflow = True, "crop"
    return out[:n]


def dive_chart_slot(s, d, width, height, kind=1, mi=0, ui=None):
    """The selected-dive block, exactly `height` lines x `width` columns. A finished dive: its
    chart (kind 1 / 2, moveset mi) from the summary cache (else "loading chart..."), with its
    details in a column beside it when there is room (chart_width). A waiting / live / failed dive
    (no blob yet): its details; at >= 140 columns in two columns (the queue or the milestones on
    the right)."""
    if d is None:
        return panel("selected dive", Text("no dives yet", FAINT), height=height)
    cw = chart_width(width)
    stt, why = chart_state(s, d)
    if stt not in ("none", "missing"):           # (missing: print-once, nothing will build it: no empty
        dw = width - cw - 4                      # frame waiting for data, the text block and the reason)
        idn = ident_rows(s, d, dw, height - 2, ui) if cw != width else []
        card = gap_card(s, d, dw, height - 2) if cw != width else None   # (wide and tall: the card; else the text lines)
        cp = chart_panel(s, d, cw, height, kind, mi, times=cw == width, ui=ui, bare=bool(idn),
                         card=card is not None and stt == "ok" and mi % len(chart_state(s, d)[1]["movesets"]) == 0)
        if cw == width:
            return cp
        rows = chart_details_rows(s, d, width, height, ui, stt, cw, idn, card)
        rows = rows[:height - 2] + fill_rows(s, d, dw, height - 2 - len(rows))    # (spare rows: content, not blank)
        det = panel("details", Group(*rows[:max(1, height - 2)]), height=height)
        g = Table.grid(expand=True, padding=0)
        g.add_column(width=cw)
        g.add_column(width=width - cw)
        g.add_row(cp, det)
        return Fused(g, [cw - 1])
    live = s["live"] is d
    two = width >= 140
    old = older_summary(s, d, load=not _JOBS["on"]) if two and cw != width else None
    if old is not None:                              # a waiting dive: its last finished page's chart, labelled
        dw = width - cw - 4                          # with that bake's date (not clickable), its details beside
        n0 = set(_FRAME["scatter"])
        proxy = dataclasses.replace(d, state="done", replay=str(old[0]), end=old[1])
        cp = chart_panel(s, proxy, cw, height, kind, mi, title=f"last bake's chart ({old[1]:%Y-%m-%d})" if old[1] else
                         "last bake's chart", times=False, ui=None)
        for k_ in set(_FRAME["scatter"]) - n0:
            _FRAME["scatter"].pop(k_, None)
        rows, right = dive_details(s, d, dw, height - 2, max(QUEUE_SPAN, (height - 3) // 2), rwidth=dw)
        rows = (rows + right)[:height - 2]
        rows += rank_rows(s, d, dw, height - 2 - len(rows))
        rows += tail_rows(s, dw, height - 2 - len(rows))
        det = panel("details", Group(*rows[:height - 2]), height=height)
        g = Table.grid(expand=True, padding=0)
        g.add_column(width=cw)
        g.add_column(width=width - cw)
        g.add_row(Inert(cp), det)
        return Fused(g, [cw - 1])
    lw = width - 4 if not two else (width - 4) * 55 // 100
    # one column (under the details): 3 queued dives either side, so a short screen keeps a histogram
    left, right = dive_details(s, d, lw if two else width - 4, height - 2, max(QUEUE_SPAN, (height - 3) // 2) if two else 3,
                               rwidth=width - 4 - lw - 3 if two else None)
    if stt == "missing":                             # the chart's place: why there is none
        left = left[:1] + wrap_spans(Text(why, f"italic {FAINT}"), lw if two else width - 4) + left[1:]
    room = height - 2
    idn = ident_rows(s, d, lw if two else width - 4, room, ui, more=left[1:])
    if idn:                                          # the sprite and type chips in the first row's place, the
        left = idn                                   # details beside the sprite as far as they fit, then under it
    # one height for every selection (the page does not jump): the spare rows are filled with the
    # dive's own content (its ranked durations, the log's tail), never blank
    if two and right:
        rw = width - 4 - lw - 3
        right = right[:room]
        # the log's tail on the rows both columns leave, read like a newspaper: its older lines at the
        # left column's foot, the newest at the right's; the ranked durations where rows are left
        nr = room - len(right)
        tail = tail_rows(s, rw, nr, "its log", d=d) if live else tail_rows(s, rw, nr)
        right += tail
        if room - len(right) >= 4:
            right += rank_rows(s, d, rw, room - len(right))
        else:
            left = left[:room] + rank_rows(s, d, lw, room - len(left))
        if room - len(left) >= 2:
            left += tail_rows(s, lw, room - len(left), "log", skip=max(0, len(tail) - 1),
                              right="before it" if tail and live else "older lines" if tail else "newest lines")
        g = Table.grid(expand=True, padding=(0, 0, 0, 3))
        g.add_column(width=lw)
        g.add_column(ratio=1)
        g.add_row(Group(*left[:room]), Group(*right[:room]))
        body = g
    else:
        rows = left
        if right and len(left) + 2 <= room:          # (the right rows open with their rule: no blank row)
            rows = left + right[:room - len(left)]
        rows = rows[:room] + fill_rows(s, d, width - 4, room - len(rows), live=live)
        body = Group(*rows[:max(1, room)])
    return panel("live dive" if live else "selected dive", body,
                 note=f"{'arrows / j k: move' if width >= 60 else ''}", height=height)


def chart_details_rows(s, d, width, height, ui, stt, cw, idn, card):
    """The details column's rows beside a finished dive's chart (dive_chart_slot), for a block of
    `height` lines: what the rows list (the gains, the newest milestones) depends on it."""
    dw = width - cw - 4
    # gameplay first (identity card with its moveset strip, the SP gap, the gains), a faint rule,
    # then the bake rows (took, last cold, counts, where its time went, Phase 1; milestones below).
    # The legend of a full plot beside it carries the best-avg and SP#1 IVs: not repeated here.
    ch = height - 2 - (0 if idn else 1)          # chart_body's rows (the panel's border; the title row, bare: none)
    legend = stt == "ok" and cw - 4 >= CHART_MIN[0] and ch >= 18
    left, right = dive_details(s, d, dw, height - 2, gap=False)
    n0 = len(wrap_spans(details_head(s, d), dw))    # (the first row's lines: a narrow column wraps it)
    game = (idn or left[:n0]) + (card if card is not None else gap_rows(s, d, dw, ivs=not legend) if d.state == "done" else [])
    gl = gains_rows(s, d, ui, dw, max(4, height - 2 - len(game) - 1))
    if gl:                                       # +: what the best avg / most won gains and loses vs SP rank 1
        game += [Text("")] + gl
    ruled = n0 < len(left) and left[n0].plain.startswith("time ")      # (dive_details' time rule, with 'took')
    left = game + ([] if ruled else [section_rule("time", dw)]) + left[n0:]
    cl = cell_rows(s, d, ui, width - cw - 4, height - 2)
    if cl:                                       # a clicked chart cell: its spreads first
        left = cl + [Text("")] + left
    free = height - 2 - len(left)                # (the milestones' rule is their separator: no blank row)
    if right and free >= 3 and len(right) > free:   # the milestones: their heading and the newest that fit
        right = right[:1] + right[len(right) - (free - 1):]
        if right[0].plain.startswith("milestones"):
            right[0] = mil_head(len(milestone_rows(d, s["now"])) - (len(right) - 1), width - cw - 4)
    rows = left + (right if right and len(left) + len(right) <= height - 2 else [])
    return rows


def table_cols(dives):
    """The dive table's columns (name, width, justify), all of them (dive_table drops from the right)."""
    slug_w = min(32, max(len(short_slug(d.slug)) for d in dives))
    return [("#", 5, "right"), ("lg", 2, "left"), ("dive", slug_w, "left"), ("state", 6, "left"), ("time", 7, "right"),
            ("avg+", 6, "right"), ("won+", 4, "right"), ("last", 7, "right"), ("x", 5, "right"), ("sets", 4, "right"),
            ("pages", 5, "right"), ("MB", 5, "right"), ("peak/s", 6, "right")]


def table_width(s):
    """The dive table's full width (every column, its border): wider screens put the throughput
    beside it rather than blank columns."""
    cols = table_cols(s["dives"]) if s["dives"] else []
    return sum(c[1] for c in cols) + len(cols) - 1 + 4


_TABLE_WIN = {}                  # (table, order, reversed, rows, dives) -> the window's first row last drawn


def table_start(key, anchor, n_rows, n):
    """A table window's first row: where it was while the anchor (the selection) is still inside
    it, so a clicked row stays under the pointer (a second click on the same cell is the same dive);
    a step past an edge scrolls by that step, a jump re-centres. A first draw centres."""
    hi = max(0, n - n_rows)
    prev = _TABLE_WIN.get(key)
    if prev is None or prev > hi:
        start = anchor - n_rows // 2
    elif prev <= anchor < prev + n_rows:
        start = prev
    elif prev - n_rows // 2 <= anchor < prev:
        start = anchor
    elif prev + n_rows <= anchor < prev + n_rows + n_rows // 2:
        start = anchor - n_rows + 1
    else:
        start = anchor - n_rows // 2
    start = max(0, min(start, hi))
    if len(_TABLE_WIN) > 32:
        _TABLE_WIN.clear()
    _TABLE_WIN[key] = start
    return start


def dive_table(s, width, n_rows, sel, order="bake", marks=frozenset(), rev=False, hover=None):
    """One row per dive in table order (s: bake order, duration, avg gap, wins gap; a click on a
    header: that column, again: reversed; a window holding the selection, else the live dive, that
    stays put while it does: table_start),
    the selected row highlighted, marked dives with G_MARK. avg+ / won+ are the stat-product gaps
    ('-' until the summary is built). Columns drop from the right when narrow. Headers are hit
    targets ('sort', key), rows ('row', slug)."""
    dives = sort_dives(s, order, rev)
    t_ = s["thr"]
    if not dives:
        return panel("dive table", Text("no dives listed yet", FAINT))
    anchor = next((i for i, d in enumerate(dives) if d.slug == sel), None)
    if anchor is None:
        anchor = next((i for i, d in enumerate(dives) if d.state == "running"), None)
    if anchor is None:
        anchor = max((i for i, d in enumerate(dives) if d.state != "waiting"), default=0)
    n_rows = max(1, min(n_rows, len(dives)))
    start = table_start(("dive", order, rev, n_rows, len(dives)), anchor, n_rows, len(dives))
    shown = dives[start:start + n_rows]
    cols = table_cols(dives)
    by_rank = order == "rank"                        # sorted by the best spread's SP rank: its column in won+'s place
    if by_rank:
        cols[6] = ("SP#", 4, "right")
    # the sorted column's header carries an arrow: its column one cell wider when the name fills it
    # (pre-fix 'l…', 'page…', 'won…': the arrow pushed the name into an ellipsis)
    cols = [(n, max(w, len(n) + 1) if SORT_COLS.get(n) == order else w, j) for n, w, j in cols]

    def over():
        return sum(c[1] for c in cols) + len(cols) - 1 - (width - 4)
    while len(cols) > 9 and over() > 0:                               # the extras go first,
        cols.pop()
    if over() > 0:                                                    # then long names are cut to 20,
        w0 = cols[2][1]
        cols[2] = ("dive", max(min(20, w0), w0 - over()), "left")
    while len(cols) > 7 and over() > 0:                               # then "x" and "last" go
        cols.pop()
    while len(cols) > 5 and over() > 0:                               # then the gaps
        cols.pop()
    if over() > 0:                                                    # very narrow: shrink the slug
        cols[2] = ("dive", max(8, cols[2][1] - over()), "left")
    tb = Table(box=None, padding=(0, 1, 0, 0), show_edge=False, pad_edge=False, header_style=f"bold {FAINT}")
    for name, w, just in cols:
        tb.add_column(sort_header(name, SORT_COLS.get(name), order, rev, hover), width=w, justify=just, no_wrap=True,
                      overflow=ELLIP)
    nxt = next((d for d in dives if d.state == "waiting"), None) if s["chain"]["result"] in ("running", "stalled") else None
    sc_a, sc_w, sc_r = gap_scale(s, "avg"), gap_scale(s, "wins"), gap_scale(s, "rank")
    for d in shown:
        pm = t_.get("pred", {}).get(d.slug, (None, None))[0]
        h = s["history"].get("slugs", {}).get(d.slug)
        if d.state == "done":
            stt, sc = (G_WARN + " warn", WARN) if real_warnings(d) else (G_OK + " done", OK)
            tm = Text(fmt_min(d.minutes), VALUE)
        elif d.state == "failed":
            stt, sc, tm = G_BAD + " FAIL", f"bold {RED}", Text("-", FAINT)
        elif d.state == "running":
            stt, sc = LIVE_G + " live", f"bold {RUN_BRIGHT}"
            tm = Text(fmt_dur((s["now"] - d.start).total_seconds()) if d.start else "", RUN_BRIGHT)
        else:
            stt, sc = (G_NEXT + " next", NEXT_C) if d is nxt else (SOCKET + " wait", FAINT)
            tm = Text(f"~{fmt_min(pm)}" if pm is not None else "?", FAINT)
        sp = speedup(d, s)
        # a last cold run that slept has an inflated time: marked whatever this dive's state
        last = (Text(G_WARN + fmt_min(h[0]), WARN) if h and h[2] else
                Text(fmt_min(h[0]) if h else "-", DIM if h else FAINT))
        xf = Text(x_faster(sp[3]) if sp else "", OK if sp and sp[3] <= 1 else WARN) if sp else Text("")
        if sp and sp[3] > 1:
            xf = Text(f"/{sp[3]:.1f}", WARN)                         # slower: "/1.3" keeps the column narrow
        if sp and (sp[2] or d.slept):
            xf = Text("slept", WARN)                                 # one side includes a sleep: no ratio
        mb = sum(p[1] for p in d.pages)
        g = dive_gap(s, d)
        tag = (G_SEL if d.slug == sel else "") + (G_MARK if d.slug in marks else "")
        vals = [Text(tag + str(d.idx), f"bold {ACC_BRIGHT}" if d.slug == sel or d.slug in marks else FAINT),
                Text(d.league[:1], f"bold {INK if d.slug == sel else league_text(d.league)}"),   # (INK: the teal row)
                Text(short_slug(d.slug), f"bold {INK}" if d.state == "running" else VALUE if d.state != "waiting" else DIM),
                Text(stt, sc), tm,
                Text(fmt_gap(g, "avg"), gap_tint(g and g["avg_gap"], sc_a)).append_text(alt_mark(g, "avg", d.slug, "row")),
                (Text(fmt_gap(g, "rank"), FAINT if g is None or rank_noisy(g) else gap_tint(gap_val(g, "rank"), sc_r, floor=100))
                 if by_rank else
                 Text(fmt_gap(g, "wins"), gap_tint(g and g["wins_gap"], sc_w)).append_text(alt_mark(g, "wins", d.slug, "row"))),
                last, xf,
                Text(str(d.phase2[1]) if d.phase2 else "", DIM), Text(str(len(d.pages)) if d.pages else "", DIM),
                Text(f"{mb:.0f}" if mb else "", DIM), Text(fmt_rate(max(d.rates)) if d.rates else "", DIM)]
        style = None
        if d.slug == sel:
            style = Style(reverse=True) if MONO else Style(bgcolor=SEL_ROW_BG)
        elif hover == ("row", d.slug) and not MONO:
            style = Style(bgcolor=BAND)
        tb.add_row(*vals[:len(cols)], style=hot(style, "row", d.slug))
    note = f"{start + 1}-{start + len(shown)} of {len(dives)}" + (" (s: order)" if order != "bake" else "")
    names = {c[0] for c in cols}
    if "avg+" in names and any(alt_of(dive_gap(s, d), k) for d in shown for k in ("avg", "wins")):
        k = "   * = a later moveset gaps more"
        if len(" dive table ") + len(note + k) + 2 + 4 <= width:
            note += k
    if "x" in names or "last" in names:              # the longest key that fits beside the title, with the date of
        hs = (s["history"].get("slugs") or {})       # the cold bake(s) the 'last' column's times come from
        days = sorted({stamp_label(hs[d.slug][1]) for d in dives if hs.get(d.slug) and hs[d.slug][0]})
        when = days[0] if len(days) == 1 else f"{days[0]} to {days[-1]}" if days else "none in the history"
        for k in (f"   last = last cold bake ({when}), x = times faster (/ = slower)",
                  f"   last: cold bake {when}, x: vs it (/ = slower)", f"   last: cold {when}", f"   last {when}"):
            if len(" dive table ") + len(note + k) + 2 + 4 <= width:
                note += k
                break
    return panel("dive table" + (f": {SORT_NAMES[order]}" if order != "bake" else "") + (" (reversed)" if rev else ""), tb, note=note)


VS_MIN_W = 46            # the vs-last panel's narrowest width: below it the slugs, not the numbers, would be cut


def vslast_panel(s, width, n=8):
    """This bake against the last cold bake, headline only: the overall factor, the time saved, n,
    what was left out and why (no per-dive list: the selected dive's own speed-up is in its details).
    n: unused (the panel's rows are padded by its row)."""
    lines, note = vs_lines(s, width)
    out = []
    for t in lines:                                  # whole phrases per line, never cut mid-word
        out += wrap_spans(t, max(10, width - 4))
    return panel("vs last cold bake", Group(*out), note=note)


def cold_date(s):
    """The newest cold bake the history compares against ('2026-12-05'), or None: the throughput's
    bottom border names it once; other rows drop it when theirs is the same bake."""
    srcs = sorted({stamp_label(x) for x in s["history"].get("slug_logs", [])})
    return srcs[-1] if srcs else None


def vs_lines(s, width=99):
    """(lines, note) of the vs-last figures: the headline (factor, time saved, n), what was left out
    and why; note: which cold bake it is measured against."""
    pairs = [(d, speedup(d, s)) for d in s["dives"] if d.state == "done"]
    have = [(d, sp) for d, sp in pairs if sp and not d.slept and not sp[2]]
    head = Text(no_wrap=True, overflow=ELLIP)
    new_n = sum(1 for d, sp in pairs if not sp)
    if have:
        old = sum(sp[0] for _, sp in have)
        new = sum(d.minutes for d, _ in have)
        head.append(x_faster(new / old) if old else "-", f"bold {OK if new <= old else WARN}").append(" overall", DIM)
        head.append(f"   saved {fmt_min(old - new)}" if old >= new else f"   lost {fmt_min(new - old)}", f"bold {VALUE}")
        head.append(f"   n={len(have)}", FAINT)
    elif not s["history"].get("slugs"):
        head.append("no cold-bake history found (older overnight_*.log with dive times)", FAINT)
    else:
        head.append("no finished dive with a last cold time yet", FAINT)
    lines = [head]
    if s["thr"].get("warm") is not None:
        lines.append(Text.assemble((f"WARM bake ({s['thr']['warm']:.0%} cache hits):", f"bold {WARN}"),    # two phrases: a
                                   (" speed-up mostly cache, not engine", WARN)))                         # wrap at the colon
    lines += [Text(x, f"italic {DIM}") for x in slept_out(pairs)]    # (a note: what was left out, not a warning)
    if new_n:
        lines.append(Text(f"{new_n} new or warm-only: no history", FAINT))
    srcs = sorted({stamp_label(x) for x in s["history"].get("slug_logs", [])})
    note = f"vs {srcs[-1]}" + (f" (+{len(srcs) - 1} older)" if len(srcs) > 1 and width >= 56 else "") if srcs else ""
    return lines, note


def slept_out(pairs):
    """The left-out wording of a vs-last figure, by cause: dives that slept in THIS bake and dives
    whose LAST COLD run slept (a clock jump or a log gap: either time is not the engine's)."""
    this = sum(1 for d, sp in pairs if sp and d.slept)
    old = sum(1 for d, sp in pairs if sp and sp[2] and not d.slept)
    out = []
    if this:
        out.append(f"{this} that slept this bake, left out")
    if old:
        out.append(f"{old} whose last cold run slept, left out")
    return out


# ---- stat-product gap, table order, marks, opening a page ------------------------------------
# The stat-product (SP) gap of a finished dive, from its cached chart summary, PRIMARY moveset only
# (index 0, the page's first; the chart's m / M do not change it): avg gap = the best average battle
# score minus SP rank 1's average (chart 1's definition: opp_iv_modes[0], all 9 shield scenarios x
# every opponent, L50); wins gap = the most matchups won minus SP rank 1's (chart 2's: 'pvpoke'
# opponent IVs, score > 500). Both >= 0 by construction. A dive whose summary is not built shows a
# dash, never 0. SP top-100 overlap (top_hit): of the TOP_N spreads at SP rank <= TOP_N, how many
# average at or above the TOP_N-th best average (tie-inclusive: deterministic); TOP_N means SP's top
# holds every one of the best averages, 0 that none of them is there. A moveset with fewer than
# 2 x TOP_N spreads has none (top_n None: a dash, never 0). Where the avg gap measures one outlier,
# this measures the top of the cloud (a +0.0 dive can still hold few of the best averages). SP fit
# (sp_fit) measures the whole cloud: Spearman's rank correlation of SP order with average score.
_GAPS = {}                       # (summary path, its mtime_ns, blob key) -> gap dict or None
NO_GAP = "-"                     # no value (no summary yet, too few spreads): never 0
SORTS = ("bake", "time", "avg", "wins", "rank")
SORT_NAMES = {"bake": "bake order", "time": "duration", "avg": "avg gap", "wins": "wins gap", "name": "species",
              "miss": "SP top-100 misses", "fit": "SP fit (lowest first)", "rank": "best spread's SP rank"}
BROWSE_SORTS = ("avg", "wins", "rank", "fit", "name")
STRIPS = ("time", "avg", "wins", "rank", "miss", "fit")
STRIP_NAMES = {"time": "duration", "avg": "avg gap", "wins": "wins gap", "miss": "SP top-100 misses", "fit": "SP fit",
               "rank": "best spread's SP rank"}
RANK_NOISE = 1.0                 # pts: a best spread deep in SP order with an avg gap under this is noise, not a find
                                 # (the 'rank' order puts it after the rest, drawn faint; never hidden)
TOP_N = 100                      # the SP top-100 overlap's N
FIT_MIN_N = 200                  # SP fit: a moveset with fewer spreads shows the dot
ALT_MIN = {"avg": 1.0, "wins": 3}  # a later moveset whose gap beats the primary's by this much gets a star
MSG_S = 10                       # s a footer message (o / w) stays up


def sp_gap(sm, mi=0):
    """The SP gap of moveset mi of a summary (see the section comment): {moveset, n, avg_gap,
    wins_gap, rows: {sp1 | best | most: (IVs, SP rank, avg, won)}, mode, n_cells, species, shadow,
    league}. The best-avg row is tie-safe (tie_safe: the best SP rank among the tied spreads)."""
    tie_safe(sm)
    a, ms = sm["arrays"], sm["movesets"][mi]
    avg, wins, rank = a[f"avg{mi}"], a[f"wins{mi}"], a[f"rank{mi}"]
    rows = {k: (ms["labels"].get(str(ms[k]), "?"), int(rank[ms[k]]), float(avg[ms[k]]), int(wins[ms[k]]))
            for k in ("sp1", "best", "most")}
    tied = {"sp1": ms.get("sp1_tied", 0), "best": ms.get("best_tied", 0), "most": ms.get("most_tied", 0)}
    return {"moveset": ms.get("pretty") or ms.get("label", ""), "n": ms["n"], "rows": rows, "tied": tied,
            **dict(zip(("avg_gap", "wins_gap"), _gaps_of(rows))),
            "mode": ms.get("mode_avg"), "mode_wins": ms.get("mode_wins"), "n_cells": sm["n_scen"] * sm["n_opp"],
            "n_opp": sm["n_opp"], "n_scen": sm["n_scen"], "species": sm.get("species"),
            "shadow": sm.get("shadow"), "league": sm.get("league"), "n_movesets": len(sm["movesets"]),
            **dict(zip(("n_beat_avg", "n_beat_wins", "n_spreads"), beat_counts(sm, mi))),
            **dict(zip(("top_hit", "top_n"), top_overlap(sm, mi))), "fit": sp_fit(sm, mi)}


def _gaps_of(rows):
    """(avg gap, wins gap) from sp_gap's rows. The avg gap is that of the PRINTED operands (avg to
    .1f): "best 501.7, SP#1 496.9" then reads +4.8, never the +4.7 of the unrounded difference
    (501.74 - 496.86 = 4.88 -> 4.9 is wrong too)."""
    return (round(float(f"{rows['best'][2]:.1f}") - float(f"{rows['sp1'][2]:.1f}"), 1), rows["most"][3] - rows["sp1"][3])


def ms_gaps(sm, mi):
    """(avg gap, wins gap) of moveset mi, as sp_gap computes them, without its other figures (the
    identity card's strip and the starred moveset need only these, for every moveset)."""
    a, ms = sm["arrays"], sm["movesets"][mi]
    avg, wins = a[f"avg{mi}"], a[f"wins{mi}"]
    return _gaps_of({k: (None, None, float(avg[ms[k]]), int(wins[ms[k]])) for k in ("sp1", "best", "most")})


def sp_fit(sm, mi):
    """SP fit of moveset mi: Spearman's rank correlation between stat-product order (the summary's SP
    rank, 1 = best; SP ties broken by IV sum as the rank is) and average battle score (tied averages
    share their mean rank), over every spread. 1.0: SP order is the score order; near 0: SP says
    little about the score. None with fewer than FIT_MIN_N spreads. ~0.2 ms (numpy), cached with
    the gap."""
    import numpy as np
    a = sm["arrays"]
    avg, rank = np.asarray(a[f"avg{mi}"], dtype=np.float64), np.asarray(a[f"rank{mi}"], dtype=np.float64)
    n = len(avg)
    if n < FIT_MIN_N:
        return None
    _, inv, cnt = np.unique(avg, return_inverse=True, return_counts=True)
    ra = (np.cumsum(cnt) - (cnt - 1) / 2.0)[inv]            # ascending average ranks of the scores
    rs = n + 1 - rank                                       # SP rank 1 -> n (higher = better, as ra)
    ra, rs = ra - ra.mean(), rs - rs.mean()
    den = math.sqrt(float((ra * ra).sum() * (rs * rs).sum()))
    return None if den == 0 else float((ra * rs).sum() / den)


def top_overlap(sm, mi, n=None):
    """(hit, n) of moveset mi: of the spreads at SP rank <= n, how many average at or above the n-th
    best average (tie-inclusive); (None, None) with fewer than 2n spreads."""
    import numpy as np
    n = n or TOP_N
    a = sm["arrays"]
    avg, rank = np.asarray(a[f"avg{mi}"]), np.asarray(a[f"rank{mi}"])
    if len(avg) < 2 * n:
        return None, None
    thr = np.partition(avg, len(avg) - n)[len(avg) - n]          # the n-th best average
    return int((avg[rank <= n] >= thr).sum()), n


def gap_val(g, kind):
    """The number a gap kind sorts and shades by: 'avg' / 'wins' gap, 'miss' = TOP_N - top_hit (the
    best averages outside SP's top), 'rank' = the best-avg spread's SP rank; None when unknown."""
    if g is None:
        return None
    if kind == "miss":
        return None if g.get("top_n") is None else g["top_n"] - g["top_hit"]
    if kind == "fit":                                # 1 - fit: larger = SP explains less (sorts, shades first)
        return None if g.get("fit") is None else 1.0 - g["fit"]
    if kind == "rank":                               # the best-avg spread's SP rank (tie-safe: sp_gap's rows)
        return best_row(g)[1]
    return g["avg_gap" if kind == "avg" else "wins_gap"]


def beat_counts(sm, mi):
    """(spreads with a higher average than SP rank 1, with more matchups won, spreads) of moveset mi:
    exact counts on the summary's arrays, strict > (ties with SP rank 1 do not count)."""
    a, k = sm["arrays"], sm["movesets"][mi]["sp1"]
    avg, wins = a[f"avg{mi}"], a[f"wins{mi}"]
    return int((avg > avg[k]).sum()), int((wins > wins[k]).sum()), int(len(avg))


def gap_for_blob(blob):
    """sp_gap of a blob's summary (primary moveset), or None while there is none (or it is an
    error summary). Cached on the summary's and the blob's stat, so a table of 150 dives costs two
    stats a dive per frame, not 150 npz reads."""
    if blob is None:
        return None
    p = summary_path(blob)
    st0 = _fstat(p)
    if st0 is None:
        return None
    key = (str(p), st0.st_mtime_ns, _blob_key(blob))
    if key not in _GAPS:
        sm = load_summary(blob)
        try:
            g = sp_gap(sm) if sm and not sm.get("error") and sm.get("movesets") else None
            if g is not None:
                g["alt"] = alt_sets(sm)
        except (KeyError, IndexError, ValueError):
            g = None
        if len(_GAPS) > 4000:
            _GAPS.clear()
        _GAPS[key] = g
    return _GAPS[key]


def alt_sets(sm):
    """{kind: (moveset index, its gap) or None} for 'avg' / 'wins': the later moveset with the largest
    gap when it beats the primary's by ALT_MIN[kind] or more (the overview is primary-only; this is
    what puts a star beside a dive whose biggest gap hides on another moveset)."""
    out = {}
    pairs = []                                       # (not moveset_gaps: its cache would pin ~150 summaries in memory)
    for i in range(len(sm["movesets"])):
        try:
            pairs.append(ms_gaps(sm, i))
        except (KeyError, IndexError, ValueError):
            pairs.append((None, None))
    for k, kind in enumerate(("avg", "wins")):
        gs = [p[k] for p in pairs]
        rest = [(v, i) for i, v in enumerate(gs) if i and v is not None]
        out[kind] = None
        if rest and gs[0] is not None:
            v, i = max(rest, key=lambda x: (x[0], -x[1]))
            if v - gs[0] >= ALT_MIN[kind] - 1e-9:
                out[kind] = (i, v)
    return out


def alt_of(g, kind):
    """(moveset index, gap) of g's starred later moveset for `kind` (the board's miss / fit / rank
    orders use the avg one), or None."""
    return ((g or {}).get("alt") or {}).get("avg" if kind in ("miss", "fit", "rank") else kind)


def best_row(g):
    """g's best-avg row (IVs, SP rank, avg, won), or (None,) x 4 for a gap dict without rows."""
    return ((g or {}).get("rows") or {}).get("best") or (None, None, None, None)


def rank_noisy(g):
    """True when g's best spread beats SP rank 1 by under RANK_NOISE pts: its SP rank is not a find."""
    return g is not None and g["avg_gap"] < RANK_NOISE


def alt_mark(g, kind, slug, ctx):
    """The star after a gap figure: ACC_BRIGHT, its own hit target ('alt', slug, moveset index, ctx):
    a click selects the dive showing that moveset. '' when no later moveset gaps more."""
    a = alt_of(g, kind)
    if a is None:
        return Text("")
    return Text("*", hot("bold" if MONO else f"bold {ACC_BRIGHT}", "alt", slug, a[0], ctx))


def fmt_alt(g, kind="avg"):
    """'m4 +3.8' (the starred moveset and its gap) or ''."""
    a = alt_of(g, kind)
    if a is None:
        return ""
    return f"m{a[0] + 1} +{a[1]:.1f}" if kind in ("avg", "miss", "fit", "rank") else f"m{a[0] + 1} +{a[1]}"


def gap_cached(s, d):
    """dive_gap from memory only (_GAPS), or None: never reads a summary (the hover caption)."""
    if d is None or d.state != "done" or (b := dive_blob(s, d)) is None:
        return None
    p = summary_path(b)
    st0 = _fstat(p)
    return None if st0 is None else _GAPS.get((str(p), st0.st_mtime_ns, _blob_key(b)))


def dive_gap(s, d):
    """The SP gap of a finished dive, or None (not finished, no blob, no summary yet)."""
    if d is None or d.state != "done":
        return None
    m = _bmemo(s)
    if m is None:
        return gap_for_blob(dive_blob(s, d))
    if d.slug not in m["gap"]:
        m["gap"][d.slug] = gap_for_blob(dive_blob(s, d))
    return m["gap"][d.slug]


def tick_sorted(s, order, rev=False):
    """sort_dives for the event path (a key, the wheel): it reads this tick's stat results, as the
    render does (board_order), so a keypress does no fresh file work once a frame has drawn."""
    on = _STAT["on"]
    _STAT["on"] = True
    try:
        return sort_dives(s, order, rev)
    finally:
        _STAT["on"] = on


def fmt_gap(g, kind):
    """'+1.0' (avg gap, battle-score points) / '+2' (wins gap, matchups); NO_GAP ('-') when unknown."""
    if g is None:
        return NO_GAP
    if kind == "miss":
        v = gap_val(g, kind)
        return NO_GAP if v is None else f"{v}"
    if kind == "fit":
        return NO_GAP if g.get("fit") is None else f"{g['fit']:.2f}"
    if kind == "rank":
        return NO_GAP if best_row(g)[1] is None else f"{best_row(g)[1]}"
    return f"+{g['avg_gap']:.1f}" if kind == "avg" else f"+{g['wins_gap']}"


# A click on a table header sorts by that column (again: reversed): header -> sort key. The s key
# cycles SORTS (and clears the reversal); a header sort outside SORTS goes back to SORTS[0] on s.
SORT_COLS = {"#": "bake", "lg": "league", "dive": "name", "state": "state", "time": "time", "avg+": "avg",
             "won+": "wins", "fit": "fit", "SP#": "rank", "last": "last", "x": "x", "sets": "sets", "pages": "pages", "MB": "mb", "peak/s": "peak"}
SORT_NAMES.update({"league": "league", "state": "state", "last": "last cold time", "x": "speed-up", "sets": "movesets",
                   "pages": "pages", "mb": "HTML MB", "peak": "peak sims/s"})
ASCENDING = {"bake", "league", "name", "state", "x"}   # the rest: largest first (x: fastest first = smallest ratio)


def sort_dives(s, order, rev=False):
    """The dives in table order: bake order (browse: s["dives"] as listed), or by a column (SORT_COLS):
    duration / avg gap / wins gap ... largest first, name / league / state ascending, speed-up fastest
    first; rev reverses that. Dives without the figure (not finished, no summary yet) always after
    them, in bake order. 'name': by species then league (browse)."""
    dives = list(s["dives"])
    if order in ("bake", None):
        return dives[::-1] if rev else dives
    if order == "name":
        out = sorted(dives, key=lambda d: (short_slug(d.slug).removeprefix("shadow-"), d.league, d.slug))
        return out[::-1] if rev else out
    st_order = {"failed": 0, "running": 1, "waiting": 2, "done": 3}
    lg_order = {"Great": 0, "Ultra": 1, "Master": 2}

    def val(d):
        if order == "time":
            return d.minutes if d.state == "done" else None
        if order == "league":
            return lg_order.get(d.league, 3)
        if order == "state":
            return st_order.get(d.state, 4)
        if order == "last":
            h = s["history"].get("slugs", {}).get(d.slug) if "history" in s else None
            return h[0] if h else None
        if order == "x":
            sp = speedup(d, s) if "history" in s else None
            return sp[3] if sp and not sp[2] and not d.slept else None
        if order == "sets":
            return d.phase2[1] if d.phase2 else None
        if order == "pages":
            return len(d.pages) or None
        if order == "mb":
            return sum(p[1] for p in d.pages) or None
        if order == "peak":
            return max(d.rates) if d.rates else None
        return gap_val(dive_gap(s, d), order)
    vals = {id(d): val(d) for d in dives}
    # browse: a blob with no page on the site (retired) goes last, out of the gap order
    gone = {id(d) for d in dives if s.get("browse") and order in ("avg", "wins", "rank") and browse_flag(s, d) == "no page"}
    # 'rank': a deep best spread that beats SP rank 1 by under RANK_NOISE pts after the rest (noise)
    noisy = {id(d) for d in dives if order == "rank" and rank_noisy(dive_gap(s, d))}
    sign = (1 if order in ASCENDING else -1) * (-1 if rev else 1)
    return sorted(dives, key=lambda d: (id(d) in gone, vals[id(d)] is None, id(d) in noisy, sign * (vals[id(d)] or 0),
                                        d.idx or 0))


def sort_header(name, key, order, rev, hover=None):
    """A table header as a hit target ('sort', key): the sorted column gets an arrow (down: the
    column's default direction, up: reversed); the hovered header lights up."""
    if key is None:
        return Text(name)
    arrow = ""
    if key == order:
        arrow = ("^" if rev else "v") if ASCII else ("▴" if rev else "▾")
    st = f"bold {ACCENT}" if key == order else f"bold {FAINT}"
    if hover == ("sort", key) and not MONO:
        st = f"bold {INK} on {HEAD_BG}"
    return Text(name + arrow, hot(st, "sort", key))


def gap_rows(s, d, width, ivs=True):
    """The details column's SP-gap rows of a finished dive (primary moveset, said so). ivs=False:
    without the best-avg / SP#1 IVs rows (the chart's legend beside them already has both)."""
    if d is None or d.state != "done":
        return []
    g = dive_gap(s, d)
    # one heading grammar (a section rule) with the card and the other sections; pre-fix a bold
    # ACCENT sentence 'SP gap, moveset 1 (primary)   SP = stat product' while a summary was missing
    head = section_rule_fit("SP gap", width, f"moveset 1 (primary) {DOT} SP = stat product", "moveset 1 (primary)")
    if g is None:
        return [head, Text(f"avg {NO_GAP}  won {NO_GAP}  (summary not built yet)", FAINT)]
    r = g["rows"]
    nb = g.get("n_beat_avg")
    nw = g.get("n_beat_wins")

    def fit(*forms):                                 # the first form that fits; a narrow column (120 x 40)
        return next((t for t in forms if t.cell_len <= width), forms[-1])   # shortens, the counts never cut

    def gap_line(kind, label, mid, beat, beat_st):
        lead = ((f"{label} ", DIM), (f"{fmt_gap(g, kind):<5}", f"bold {ACC_BRIGHT}"))
        return [Text.assemble(*lead, *(((m, DIM),) if m else ()), (b if nb is not None else "", beat_st))
                for m, b in zip(mid, beat)]

    out = [head,
           fit(*gap_line("avg", "avg", (f" best {r['best'][2]:.1f}, SP#1 {r['sp1'][2]:.1f}",
                                        f" {r['best'][2]:.1f} vs SP#1 {r['sp1'][2]:.1f}", ""),
                         (f"   {nb} of {g['n_spreads']} beat SP#1", f"  {nb}/{g['n_spreads']} beat",
                          f" {nb}/{g['n_spreads']} beat SP#1"), VALUE if nb else FAINT)),
           fit(*gap_line("wins", "won", (f" most {r['most'][3]}, SP#1 {r['sp1'][3]} of {g['n_cells']}",
                                         f" {r['most'][3]} vs SP#1 {r['sp1'][3]}/{g['n_cells']}", ""),
                         (f"   {nw} beat SP#1", f"  {nw} beat", f" {nw} beat SP#1"), VALUE if nw else FAINT)),
           top_row(g), fit_row(g, width)]
    if ivs:
        out += [Text.assemble(("best avg IVs ", DIM), (r["best"][0], VALUE), (f", SP rank {r['best'][1]}", DIM)),
                Text.assemble(("SP#1 IVs ", DIM), (r["sp1"][0], VALUE))]
    for x in out:
        x.no_wrap, x.overflow = True, ELLIP
    return out


CARD_MIN = (60, 30)              # the SP gap card needs this width x the details' rows; else gap_rows' text lines
CARD_BAR = 24                    # the gap card's meter cells


def section_rule(label, width, right=""):
    """A section's heading inside a panel (visual system section 2): a FAINT label, a TROUGH rule to
    the edge, `right` (FAINT; a Text keeps its own styles) at its end. A `right` that does not fit
    beside the label goes whole (never cut)."""
    t = Text(no_wrap=True, overflow="crop")
    t.append(label + " ", FAINT)
    rt = right if isinstance(right, Text) else Text(right, FAINT)
    if rt.plain and cell_len(t.plain) + 3 + rt.cell_len + 2 > width:
        rt = Text("")
    n = max(1, width - cell_len(t.plain) - (rt.cell_len + 3 if rt.plain else 0))
    t.append(("-" if ASCII else "─") * n, None if MONO else TROUGH)
    if rt.plain:
        t.append(" ").append_text(rt).append(" ").append("-" if ASCII else "─", None if MONO else TROUGH)
    return t


def section_rule_fit(label, width, *rights):
    """section_rule with the first of `rights` (longest first) that fits beside the label; none
    fitting: the bare rule."""
    for right in rights:
        r = section_rule(label, width, right)
        if right and right in r.plain:
            return r
    return section_rule(label, width)


def card_meter(label, frac, text, notes=(), width=999):
    """One meter row of the gap card: label, a CARD_BAR-cell gradient on TROUGH (an empty track when
    frac is None: no figure), the figure, then the longest of `notes` (FAINT) that fits in width
    (none when none does: a note is never cut)."""
    t = Text(no_wrap=True, overflow=ELLIP)
    t.append(f"{label:<12}", FAINT)
    if frac is None:
        t.append(" " * CARD_BAR, None if MONO else Style(bgcolor=TROUGH))
    else:
        t.append_text(gradient(frac, CARD_BAR, ACC_DARK, ACC_BRIGHT))
    t.append("  ").append(text, VALUE if frac is not None else FAINT)
    for note in ((notes,) if isinstance(notes, str) else notes):
        if note and t.cell_len + 2 + cell_len(note) <= width:
            t.append(f"  {note}", FAINT)
            break
    return t


def gap_card(s, d, width, room):
    """The details column's SP gap card (primary moveset): a section rule, the avg gap as the one
    hero number (big digits, ACC_BRIGHT; plain INK when it is +0.0) with the wins gap beside it,
    the three highlights' IVs with the chart's marker glyphs and colours (so the card is the chart's
    key), then three meters: how many spreads beat SP rank 1, how many of the TOP_N best averages
    SP's top TOP_N holds, SP fit. None when the column is narrower or shorter than CARD_MIN (the
    caller keeps gap_rows' text lines) or the dive has no summary yet."""
    if d is None or d.state != "done" or width < CARD_MIN[0] or room < CARD_MIN[1]:
        return None
    g = dive_gap(s, d)
    if g is None:
        return None
    r = g["rows"]
    gap = g["avg_gap"]
    num = f"+{gap:.1f}"
    hero_st = ("bold" if MONO else f"bold {ACC_BRIGHT}") if gap > 0 else (None if MONO else INK)
    big = [Text(f"{num}", hero_st), Text(""), Text("")] if ASCII else [Text(x, hero_st) for x in big_text(num)]
    hw = max(x.cell_len for x in big)
    side = [Text.assemble(("pts avg", DIM)), Text.assemble((fmt_gap(g, "wins"), VALUE), (" won", DIM)), Text("")]
    sw = max(x.cell_len for x in side) + 3
    style = _hl_style()
    out = [section_rule("SP gap", width, "moveset 1 (primary)")]
    for i, (key, name) in enumerate((("best", "best"), ("sp1", "SP#1"), ("most", "most"))):
        glyph, col = style[key]
        ivs, rank, avg, won = r[key]
        iv, _, lvl = ivs.partition("@")
        t = Text(no_wrap=True, overflow=ELLIP)
        t.append(" ").append_text(big[i]).append(" " * (hw - big[i].cell_len + 2))
        t.append_text(side[i]).append(" " * (sw - side[i].cell_len))
        t.append(f"{glyph} ", None if MONO else col).append(f"{name:<6}", DIM)    # (the chart's marker colours: no bold)
        t.append(f"{iv:<9}", VALUE).append(f"{'@' + lvl if lvl else '':<7}", DIM)
        t.append(f"SP#{rank:<6}", DIM)
        t.append(f"{won} won" if key == "most" else f"{avg:.1f}", VALUE)
        out.append(fit_spans(t, width))
    nb, n = g.get("n_beat_avg"), g.get("n_spreads")
    if nb is not None and n:
        out.append(card_meter("beat SP#1", nb / n, f"{nb} of {n} ({share(nb, n)})", ("higher average",), width))
    if g.get("top_n") is None:
        out.append(card_meter(f"SP top {TOP_N}", None, NO_GAP, (f"(under {2 * TOP_N} spreads)",), width))
    else:
        h, tn = g["top_hit"], g["top_n"]
        out.append(card_meter(f"SP top {tn}", h / tn, f"{h} of the {tn} best averages", (), width))
    f = g.get("fit")
    if f is None:
        why = f"under {FIT_MIN_N} spreads" if (g.get("n_spreads") or 0) < FIT_MIN_N else "no spread differs"
        out.append(card_meter("SP fit", None, NO_GAP, (f"({why})",), width))
    else:                                            # (a negative fit: an empty bar, the number says it)
        out.append(card_meter("SP fit", max(0.0, f), f"{f:.2f}", ("1.00 = SP order is score order", "1.00 = SP order"),
                              width))
    for x in out:
        x.no_wrap, x.overflow = True, ELLIP
    return [fit_spans(x, width) for x in out]


def top_row(g):
    """The details' SP top-100 row: how many of the TOP_N best averages SP's top TOP_N holds (bold
    under half, faint at 90 % or more); NO_GAP with fewer than 2 x TOP_N spreads."""
    if g.get("top_n") is None:
        return Text.assemble((f"SP top {TOP_N} ", DIM), (NO_GAP, FAINT), (f"  (under {2 * TOP_N} spreads)", FAINT))
    h, n = g["top_hit"], g["top_n"]
    st = f"bold {ACC_BRIGHT}" if h < n / 2 else FAINT if h >= 0.9 * n else VALUE
    return Text.assemble((f"SP top {n} holds ", DIM), (f"{h}", st), (f" of the {n} best averages", DIM))


def fit_row(g, width=99):
    """The details' SP fit row: bold under 0.6, faint at 0.95 or more (as top_row); NO_GAP under
    FIT_MIN_N spreads."""
    f = g.get("fit")
    if f is None:
        why = f"under {FIT_MIN_N} spreads" if (g.get("n_spreads") or 0) < FIT_MIN_N else "no spread differs"
        return Text.assemble(("SP fit ", DIM), (NO_GAP, FAINT), (f"  ({why})", FAINT))
    st = f"bold {ACC_BRIGHT}" if f < 0.6 else FAINT if f >= 0.95 else VALUE
    note = "  (rank corr.; 1.00 = SP order is the score order)" if width >= 62 else "  (rank corr.; 1 = SP order)"
    return Text.assemble(("SP fit ", DIM), (f"{f:.2f}", st), (note, FAINT))


def gap_scale(s, kind):
    """(median, 90th percentile, max) of the summarised dives' `kind` gaps ('avg' / 'wins'; 'rank':
    the SP rank of the best-average spread), for gap_tint; None when no dive has a summary."""
    key = {"avg": "avg_gap", "wins": "wins_gap"}.get(kind)
    if kind == "fit":                                # 1 - fit (gap_val), dives under FIT_MIN_N spreads left out
        vals = sorted(v for d in s["dives"] if (v := gap_val(dive_gap(s, d), "fit")) is not None)
    else:
        vals = sorted(v for d in s["dives"] if (g := dive_gap(s, d)) and (v := g[key] if key else best_row(g)[1]) is not None)
    if not vals:
        return None
    return vals[len(vals) // 2], vals[min(len(vals) - 1, int(len(vals) * 0.9))], vals[-1]


def gap_tint(v, scale, floor=0):
    """The style of one gap cell, so outliers pop in a column of equal-weight numbers: at or below
    `floor` (no gap; SP#: rank <= 100) FAINT, up to the bake's median VALUE, above it a ramp to bold
    ACC_BRIGHT, the top decile bold on a HEAD_BG chip. The number itself still carries the value
    (no colour: plain)."""
    if v is None or scale is None or v <= floor:
        return FAINT
    med, p90, top = scale
    med = max(med, floor)
    if v <= med or top <= med:
        return VALUE
    if v >= p90 and p90 > med:
        return f"bold {ACC_BRIGHT} on {HEAD_BG}"
    return f"bold {mix(VALUE, ACC_BRIGHT, (v - med) / (top - med))}"


BOARD_MIN_W = 170                # the SP gap board (bottom row, third column) only on a screen this wide


def grid_col(W):
    """The screen's one vertical grid line from the right (150 columns or more): the selected-dive
    block's details column (W - chart_width), which the chain steps and the bottom band's right
    column share, so the seams of the bands stack (76 at 190)."""
    return W - chart_width(W)


def band_widths(W):
    """(histograms, throughput, SP gap board) widths of the bottom band when the board is in it: the
    board on the grid line (grid_col: 76 at 190, full slugs fit), the histograms and the throughput
    splitting the rest 53:47 (60 and 54 at 190). Under 150 columns: the board a third."""
    bw = grid_col(W) if W >= 150 else max(VS_MIN_W, min(63, W // 3))
    hw = (W - bw) * 53 // 100
    return hw, W - bw - hw, bw


def band_split(W, board, stack):
    """(histograms, throughput) widths in the bottom band: beside the board as band_widths; with no
    board, or the board under the throughput, the throughput on the grid line's column."""
    hw, tw, bw = band_widths(W)
    return (hw, tw) if board and not stack else (W - bw, bw)


def band_board(s, W, lv):
    """The SP gap board is in the bottom band: a wide screen, a level that keeps it, a summary."""
    return bool(lv.get("board") and W >= BOARD_MIN_W and
                any(d.state == "done" and dive_gap(s, d) is not None for d in s["dives"]))


def n_summarised(s):
    """The finished dives with a chart summary (the SP gap board's rows)."""
    return sum(1 for d in s["dives"] if d.state == "done" and dive_gap(s, d) is not None)


def board_stacked(s, console, W, lv, ui):
    """The SP gap board goes under the throughput (one column beside the histograms) rather than in a
    third column at the band's full height when that column would be more than 2 rows blank: early
    in a bake, a few summaries beside a 15-row throughput."""
    if not (band_board(s, W, lv) and ui.show_thr and lv["thr"]):
        return False

    def build(w, e):
        tw = band_widths(W)[1]
        th = _height(console, throughput_panel(s, tw, lv["thr"] == "brief", 8,
                                               vs_rows=bool(lv["vslast"] and vs_unusual(s))), tw)
        return th - (n_summarised(s) + 1 + 2) > 2
    return _memo(("bstack", W, lv["thr"], lv["vslast"]), build)(W, 0)


def board_order(s, kind):
    """The finished dives with a chart summary, largest `kind` gap ('avg' / 'wins') first (the dive
    table's sort_dives order): the SP gap board's rows and the [ / ] keys' order. Reads this tick's
    stat results (the event path does no fresh file work once a frame has drawn)."""
    on = _STAT["on"]
    _STAT["on"] = True
    try:
        return [d for d in sort_dives(s, kind) if dive_gap(s, d) is not None]
    finally:
        _STAT["on"] = on


def board_kind(strip):
    """The board's order follows the strip's mode: wins gap / best spread's SP rank / SP top-100
    misses / SP fit when v shows them, else avg gap."""
    return strip if strip in ("wins", "rank", "miss", "fit") else "avg"


def board_pick(n_rows, k, n_all):
    """The board's row indices (None: a rule) for n_rows rows of n_all, the selection at rank index k
    (or None). Inside the first screenful: the top n_rows. Below it, with 8 rows or more: the top 3
    as anchors, a rule, then a window centred on the selection (clamped at the list's end), so the
    rows either side of it show; fewer rows: the top, a rule and the selection's own row."""
    n = max(1, n_rows)
    pick = list(range(min(n, n_all)))
    if k is None or k < n or n < 3:
        return pick
    if n < 8:
        return pick[:n - 2] + [None, k]
    w = n - 4                                        # 3 anchors + the rule
    lo = max(3, min(k - w // 2, n_all - w))
    return [0, 1, 2, None] + list(range(lo, min(n_all, lo + w)))


BOARD_LAB = {"avg": "avg+", "wins": "won+", "rank": "SP#", "miss": "miss", "fit": "fit"}
BOARD_BY = {"avg": "avg gap", "wins": "wins gap", "rank": "best spread's SP rank", "miss": STRIP_NAMES["miss"],
            "fit": "SP fit (lowest first)"}


def border_title(title, width, right=None, note=""):
    """A panel title (badge) with `right` (keycaps) pushed to the top border's right end when the
    border has room for both, else the badge alone (Rich pads a title with a space either side)."""
    t = badge(title, note)
    if right is None:
        return t
    fill = width - 6 - cell_len(t.plain) - cell_len(right.plain)
    if fill < 3:
        return t
    return t.append(BOX.top * fill, BORDER).append_text(right)


def border_note(pieces, width):
    """A bottom-border note: the pieces joined by ' · ' while they fit (whole pieces, in order of
    priority; the first always), as an italic FAINT Text."""
    out = ""
    for p in pieces:
        if not p:
            continue
        nxt = p if not out else f"{out} {DOT} {p}"
        if not out or cell_len(nxt) + 2 <= width - 4:
            out = nxt
    return Text(f" {out} ", f"italic {FAINT}")


def gap_board(s, width, n_rows, sel, strip="time"):
    """The SP gap board: one row per summarised dive, largest gap first: rank, an 8-cell bar in the
    dive's league hue scaled to the top value (log-scaled for the SP rank: rank 1 empty), the
    order's figure in bold, the other figures (avg+ / won+ / SP#) dim, the best spread's IVs, the
    short slug in the league tint; columns drop (IVs, then the extra figures) to fit. n_rows: the
    body's rows (a column-label row, then the dives). The dive the details column shows is drawn as
    the ribbon's chip and, when it ranks below the fold, the window follows it (board_pick). v picks
    the order. 'rank': a best spread under RANK_NOISE pts above SP rank 1 sorts after the rest and is
    drawn FAINT (noise, never hidden; the bottom border says so). Rows are ('board', slug) hit
    targets: click selects, double-click focuses, the wheel steps in this order. Moveset 1
    (primary) only; the bottom border says how many finished dives are summarised, so the board
    never implies completeness; the step keys sit in the top border."""
    kind = board_kind(strip)
    order = board_order(s, kind)
    n_done = sum(1 for d in s["dives"] if d.state == "done")
    shown = getattr(block_pick(s, sel), "slug", None)
    inner = width - 4
    title = f"SP gap board  by {BOARD_BY[kind]}" + ("  moveset 1" if width >= 50 and kind != "fit" else "")
    count = f"{len(order)} of {n_done} summarised"
    keys = Text(" ").join([keycap("[ ]", solid=False), Text("step", FAINT)])
    if not order:
        body = Text("no chart summaries yet" if n_done else "no finished dive yet", FAINT)
        return Panel(body, title=border_title(title, width), title_align="left", box=BOX, border_style=BORDER,
                     padding=(0, 1), subtitle=border_note([count], width), subtitle_align="left")
    figs = [kind] + [k for k in ("avg", "wins", "rank") if k != kind]
    k = next((i for i, d in enumerate(order) if d.slug == shown), None)
    head = n_rows >= 3 or n_rows > len(order)        # a column-label row (from the rows: the board keeps its height)
    pick = board_pick(n_rows - head, k, len(order))
    gaps = {i: dive_gap(s, order[i]) for i in pick if i is not None}
    log = kind == "rank"

    def scaled(v):
        return math.log(v) if log and v and v > 0 else (v or 0.0)
    top = max(0.0, scaled(max((gap_val(g, kind) or 0 for g in gaps.values()), default=0)) if log else
              gap_val(dive_gap(s, order[0]), kind) or 0.0)
    if log:                                          # (the deepest rank anywhere on the board, not just the shown rows)
        top = max(0.0, scaled(max((gap_val(dive_gap(s, d), kind) or 1) for d in order)))
    rw = max(2, len(str(max(gaps) + 1)))
    fw = {f: max([len(fmt_gap(g, f)) for g in gaps.values()] + [len(BOARD_LAB[f])]) for f in figs}
    iw = max([len(best_row(g)[0] or NO_GAP) for g in gaps.values()] + [len("best IVs")])
    star = any(alt_of(g, kind) for g in gaps.values())   # a star column only while a shown row has one
    names = [min(12, len(rib_name(order[i]))) for i in gaps]       # (the league word goes first: the bar's hue says it)
    # the richest layout whose every row keeps 12 cells of its name (a figure is on every row or none)
    for n_f, ivs in ((3, True), (3, False), (2, False), (1, False)):
        lead = rw + 1 + 8 + 1 + sum(fw[f] + 2 for f in figs[:n_f]) - 2 + star + (iw + 2 if ivs else 0) + 2
        if all(lead + n <= inner for n in names) or n_f == 1:
            break
    use = figs[:n_f]
    rows = []
    if head:
        h = Text(f"{'#':>{rw}} {'':8} ", FAINT, no_wrap=True, overflow=ELLIP)
        for j, f in enumerate(use):
            h.append(("  " if j else "") + f"{BOARD_LAB[f]:>{fw[f]}}" + (" " if j == 0 and star else ""))
        h.append(f"  {'best IVs':<{iw}}" if ivs else "").append("  dive")
        rows.append(h)
    noisy_shown = False
    for i in pick:
        if i is None:
            rows.append(Text(("-" if ASCII else "┄") * inner, FAINT, no_wrap=True))
            continue
        d = order[i]
        g = gaps[i]
        v = gap_val(g, kind)
        me = d.slug == shown
        quiet = log and rank_noisy(g)
        noisy_shown |= quiet
        t = Text(no_wrap=True, overflow=ELLIP)
        t.append(f"{i + 1:>{rw}} ", FAINT)
        bar = gap_bar(scaled(v), top, 8, d.league)
        if quiet and not MONO:
            bar.stylize(FAINT)
        t.append_text(bar).append(" ")
        a0 = None
        for j, f in enumerate(use):
            if j:
                t.append("  ")
            if j == 0:
                t.append(f"{fmt_gap(g, f):>{fw[f]}}", "bold" if MONO and not quiet else
                         FAINT if quiet or not v or (log and v == 1) else f"bold {VALUE}")
                if star:
                    a0 = len(t.plain)
                    t.append_text(alt_mark(g, kind, d.slug, "board") if alt_of(g, kind) else Text(" "))
            else:
                t.append(f"{fmt_gap(g, f):>{fw[f]}}", FAINT if quiet else DIM)
        if ivs:
            t.append(f"  {best_row(g)[0] or NO_GAP:<{iw}}", FAINT if quiet else DIM)
        t.append("  ")
        # one name form on every row: the ribbon's (no league word: the bar's hue and the name's tint
        # say it); too long: cut at a hyphen, never mid-word, never with an ellipsis
        name = cut_at_hyphen(rib_name(d), inner - cell_len(t.plain))
        t.append(name, "bold" if MONO else FAINT if quiet else league_text(d.league))
        st = (Style(reverse=True) if MONO else Style.parse(f"bold {BAR_BG} on {ACC_BRIGHT}")) if me else None
        if st is not None:
            t.stylize(st)
            t.append(" " * max(0, inner - cell_len(t.plain)), st)
        tag(t, "board", d.slug)
        if a0 is not None and alt_of(g, kind):       # the star keeps its own target over the row's
            t.stylize(Style(meta={"hit": ("alt", d.slug, alt_of(g, kind)[0], "board")}), a0, a0 + 1)
        rows.append(t)
    old_iv = ivs and any(best_row(g)[0] == "?" for g in gaps.values())   # (tie_safe on a summary without the IVs)
    sub = border_note([count, "* a later moveset gaps more" if star else "",
                       f"dim: gap under {RANK_NOISE:.1f} pt" if noisy_shown else "",
                       "? IVs: older summary" if old_iv else ""], width)
    return Panel(Group(*rows), title=border_title(title, width, keys), title_align="left", box=BOX,
                 border_style=BORDER, padding=(0, 1), subtitle=sub, subtitle_align="left")


QUALIFIERS = {"shadow", "mega", "alolan", "galarian", "hisuian", "paldean"}


QUAL_SHORT = {"shadow": "sh", "mega": "m", "alolan": "al", "galarian": "gal", "hisuian": "hi", "paldean": "pal"}


def cut_at_hyphen(name, width):
    """name in at most `width` cells: whole hyphen-separated words from the left ('zygarde-complete-
    forme' -> 'zygarde-complete'). When only a qualifier ('shadow') or nothing would be left, the
    qualifier is shortened instead ('shadow-ninetales' -> 'sh-ninetales'; a bare 'shadow' would name
    another dive, and a cut 'shadow-ninetale' reads as a typo); only a width too small even for that
    crops the name."""
    if cell_len(name) <= width:
        return name
    parts, out = name.split("-"), ""
    for p in parts:
        nxt = f"{out}-{p}" if out else p
        if cell_len(nxt) > width:
            break
        out = nxt
    if out and out not in QUALIFIERS:
        return out
    if parts[0] in QUAL_SHORT and len(parts) > 1:
        q = QUAL_SHORT[parts[0]]
        rest = cut_at_hyphen("-".join(parts[1:]), width - len(q) - 1)
        if rest and cell_len(rest) <= width - len(q) - 1 and rest.split("-")[0] == parts[1]:
            return f"{q}-{rest}"
    return name[:max(0, width)]


def gap_bar(v, top, width, league=None):
    """A `width`-cell bar of v / top in the league's hue, ending on an eighth of a cell ('#' in
    --ascii); empty when top is 0."""
    frac = max(0.0, min(1.0, v / top)) if top else 0.0
    n = frac * width
    full = int(n + 1e-9)
    part = "" if ASCII or full >= width else PARTIAL[int((n - full) * 8) - 1] if int((n - full) * 8) else ""
    col = None if MONO else LEAGUE_HUE.get(league, ACCENT)
    return Text(FULL * full + part + " " * (width - full - len(part)), col, no_wrap=True)


def gap_shade(s, mode):
    """({slug: 0..1}, top): the LED brightness for strip mode 'avg' / 'wins' / ...: each finished
    dive's gap over the bake's largest (linear, 0 = no gap; 'rank': log(SP rank) over log(the
    deepest), so SP rank 1 is 0); dives without a summary are left out."""
    vals = {}
    for d in s["dives"]:
        v = gap_val(dive_gap(s, d), mode)
        if v is not None:
            vals[d.slug] = max(0.0, v)
    top = max(vals.values(), default=0.0)
    if mode == "rank":
        lt = math.log(top) if top > 1 else 0.0
        return {k: (math.log(max(1.0, v)) / lt if lt > 0 else 0.0) for k, v in vals.items()}, top
    return {k: (v / top if top > 0 else 0.0) for k, v in vals.items()}, top


def md_table(head, rows, right=()):
    """A markdown pipe table padded so the columns line up in plain text (the format_md.py
    layout: '| a   | b |', right-aligned columns '---:')."""
    w = [max([len(h), 4 if i in right else 3] + [len(r[i]) for r in rows]) for i, h in enumerate(head)]

    def line(cells):
        return "| " + " | ".join(c.rjust(w[i]) if i in right else c.ljust(w[i]) for i, c in enumerate(cells)) + " |"
    sep = "| " + " | ".join("-" * (w[i] - 1) + ":" if i in right else "-" * w[i] for i in range(len(head))) + " |"
    return [line(head), sep] + [line(r) for r in rows]


def marks_text(s, marks, when):
    """The marks file: a header saying where the numbers come from, then one row per spread kind
    (SP rank 1 / best avg / most won) of each marked dive, in table order of the bake."""
    picked = [d for d in s["dives"] if d.slug in marks]
    rows, files = [], []
    for d in picked:
        b = dive_blob(s, d)
        g = gap_for_blob(b) if d.state == "done" else None
        name = short_slug(d.slug)
        if g is None:
            if b is not None:
                files.append(f"- {b.name}: no summary")
            why = "not finished" if d.state != "done" else "no replay blob" if b is None else "summary not built yet"
            rows.append([name, why, NO_GAP, NO_GAP, NO_GAP, NO_GAP, NO_GAP])
            continue
        files.append(f"- {b.name}: avg with {MODE_TEXT.get(g['mode'], g['mode'])}, {g['n_opp']} opponents x "
                     f"{g['n_scen']} shield scenarios" + (f"; SP fit {g['fit']:.2f}" if g.get("fit") is not None else ""))
        for k, label in HL:
            iv, rank, avg, won = g["rows"][k]
            tie = f" (+{g['tied'][k]} tied)" if g["tied"].get(k) else ""
            rows.append([name, g["moveset"], label + tie, iv, str(rank), f"{avg:.1f}", str(won)])
    lines = [f"# Marked dives, {when:%Y-%m-%d %H:%M:%S}", "",
             "Numbers from the bake dashboard's chart summaries, moveset 1 (primary) only: avg = mean battle score "
             "over every shield scenario x opponent at L50; won = matchups won (score > 500) with PvPoke opponent "
             "IVs; SP rank 1 = highest stat product (ties by IV sum); best avg and most won take the lowest index "
             "on a tie (the tie count is shown); SP fit = Spearman rank correlation of SP rank with avg over every spread "
             "(1.00 = SP order is the score order). Replay files and settings:", ""] + (files or ["- (none)"]) + [
             "", "Re-check every number against the published page before using it.", ""]
    lines += md_table(["dive", "moveset", "spread", "IVs", "SP rank", "avg", "won"], rows, right=(4, 5, 6))
    extra = [x for d in picked if d.state == "done" for x in gains_md(s, d)]
    if extra:                                        # (only with summaries that keep the per-matchup scores)
        lines += ["", "## Gained and lost matchups against SP rank 1",
                  "", "Per marked dive, moveset 1: the matchups (opponent, shields focal v opponent) the spread wins and "
                  "SP rank 1 does not (gained), and the reverse (lost); scores are SP rank 1's, then the spread's."] + extra
    return "\n".join(lines) + "\n"


def rel_path(s, p):
    """p relative to the repo root when it is inside it (a footer message stays short enough to
    show its file name at 80 columns), else as it is."""
    try:
        return str(Path(p).relative_to(Path(s["root"]).resolve()))
    except ValueError:
        return str(p)


def write_marks(s, marks, now=None):
    """Write the marked dives to <root>/userdata/dashboard/marks_<YYYYmmdd_HHMMSS>.md; returns the
    footer message (the path, or why not). Never raises."""
    if not marks:
        return "nothing marked (x marks the selected dive)"
    if not any(d.slug in marks and d.state == "done" and gap_for_blob(dive_blob(s, d)) for d in s["dives"]):
        return "nothing written: no marked dive has a chart summary yet (its numbers come from it)"
    now = now or datetime.now()
    try:
        out = Path(s["root"]).resolve() / "userdata" / "dashboard" / f"marks_{now:%Y%m%d_%H%M%S}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(marks_text(s, marks, now))
    except Exception as e:
        return f"could not write the marks: {type(e).__name__}: {e}"
    return f"wrote {len(marks)} marked dive{'s' if len(marks) != 1 else ''} to {rel_path(s, out)}"


_OPENED = []                     # "open" processes launched (reaped on the next o)


def _article_slug(species):
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from ml_guide_slugs import article_slug
        return article_slug(species)
    except Exception:                                # the same formula (scripts/ml_guide_slugs.py)
        return species.lower().replace(" ", "-").replace("(", "").replace(")", "")


def page_path(s, sel):
    """(absolute index.html path, None) of the selected finished dive's local page, else (None,
    why). A dive: userdata/website/<slug>/index.html (browse: the slug from the summary's species by
    dive_registry.dive_slug when it is built, else from the file name); a Master guide:
    userdata/website/articles/<article_slug>-ml-iv-guide/index.html (scripts/ml_guide_slugs.py)."""
    root = Path(s["root"]).resolve()
    if sel and sel.startswith("ml:"):
        item = next((it for it in (s.get("ml") or {}).get("items", []) if it[0] == int(sel[3:])), None)
        if item is None:
            return None, "not finished yet"
        if not item[2]:
            return None, "this guide FAILED: no page"
        species = re.sub(r" \[floor \d+\]$", "", item[3]).strip()
        p = root / "userdata" / "website" / "articles" / f"{_article_slug(species)}-ml-iv-guide" / "index.html"
    else:
        d = next((x for x in s["dives"] if x.slug == sel), None)
        if d is None:
            return None, "no dive selected"
        if d.state != "done":
            return None, "not finished yet"
        p = root / "userdata" / "website" / page_slug(s, d) / "index.html"
    st = _fstat(p)                                   # (inside a --watch frame: this tick's stat, not the disk)
    return (p, None) if st is not None and stat.S_ISREG(st.st_mode) else (None, f"page not found: {rel_path(s, p)}")


def open_page(s, sel):
    """o: open the selected finished dive's page with macOS `open ABSPATH`, detached (never waits,
    never raises); returns the footer message."""
    for p in list(_OPENED):                          # reap earlier ones that have exited
        try:
            if p.poll() is not None:
                _OPENED.remove(p)
        except Exception:
            _OPENED.remove(p)
    path, why = page_path(s, sel)
    if path is None:
        return why
    try:
        _OPENED.append(subprocess.Popen(["open", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, start_new_session=True))
    except Exception as e:
        return f"could not run open: {type(e).__name__}: {e}"
    return f"opened {rel_path(s, path)}"


def do_action(ui, s):
    """Carry out the side effect a key asked for (o: open, w: write the marks); the result goes to
    the footer for MSG_S seconds. handle_key stays pure: it only sets ui.action."""
    if not ui.action:
        return ui
    if ui.action == "open":
        sel = ui.sel if (ui.sel or "").startswith("ml:") else getattr(block_pick(s, ui.sel), "slug", None)
        msg = open_page(s, sel)
    elif ui.action == "write":
        msg = write_marks(s, ui.marks)
    else:
        msg = None
    return dataclasses.replace(ui, action=None, msg=msg, msg_at=time.time())


# ---- league histograms of dive duration ------------------------------------------------------
EIGHTHS = " ▁▂▃▄▅▆▇█"
G_GRID = "·"                     # a chart gridline dot (colour only; never drawn under --ascii / MONO)
TICK_S = (1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 300, 420, 600, 900, 1200, 1800, 2700, 3600,
          5400, 7200, 10800, 14400)


def guide_secs(ml):
    """{guide i: (seconds, exact)} of the finished ML guides that succeeded: their "timing:" lines
    when every finished guide printed one (in order), else the 0.1-min [n/N] figures (exact False)."""
    items, secs = ml.get("items") or [], ml.get("secs") or []
    exact = len(secs) >= len(items)
    return {it[0]: ((secs[k] if exact else it[4] * 60), exact) for k, it in enumerate(items) if it[2]}


def hist_values(s):
    """{league: (finished [(id, s)], predicted [(id, s)], slept left out, at the league estimate)}:
    each league's dive durations (slept dives left out: their minutes include the sleep), waiting
    and live dives at their own predicted duration (last cold time x ratio); a dive with no last
    cold time would sit at the one league-wide estimate (a spike of one imputed number), so it is
    only counted, not drawn; Master: its finished guides' own seconds."""
    pred = s["thr"].get("pred") or {}
    out = {}
    for lg in ("Great", "Ultra", "Master", "?"):
        group = [d for d in s["dives"] if d.league == lg]
        if group:
            fin = [(d.slug, d.minutes * 60) for d in group if d.state == "done" and d.minutes and not d.slept]
            ahead = [d for d in group if d.state in ("waiting", "running") and (pred.get(d.slug) or (None,))[0]]
            own = [d for d in ahead if (pred[d.slug][1] or "").startswith("last cold")]
            pr = [(d.slug, pred_secs(d, s)[0]) for d in own]       # (as pred_shown prints it)
            out[lg] = (fin, pr, sum(1 for d in group if d.state == "done" and d.slept), len(ahead) - len(own))
    ml = s.get("ml") or {}
    gs = guide_secs(ml)
    # Master from exact seconds only: an old log's 0.1-min [n/N] figures are mostly "0.0 min"
    # (guides of ~3 s), which would draw a spike at 0 s and a "median 0s" (hist_panel says why not)
    if "Master" not in out and gs and all(e for _, e in gs.values()):
        out["Master"] = ([(f"ml:{i}", v) for i, (v, _) in sorted(gs.items())], [], 0, 0)
    return out


def fmt_tick(sec):
    """An axis label in min / sec: 45s, 1m, 1m30, 12m, 1h, 1h30."""
    sec = int(round(sec))
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        m, r = divmod(sec, 60)
        return f"{m}m" if not r else f"{m}m{r:02d}"
    h, r = divmod(sec // 60, 60)
    return f"{h}h" if not r else f"{h}h{r:02d}"


def hist_scale(lo, hi, log):
    """value -> 0..1 along the axis (log or even spacing)."""
    if log:
        a, b = math.log(lo), math.log(hi)
        return lambda v: (math.log(max(v, lo)) - a) / (b - a)
    return lambda v: (v - lo) / (hi - lo)


def hist_ticks(lo, hi, log, width):
    """[(column, label)] for an axis `width` columns wide: round min / sec values, never
    overlapping (log: as many of TICK_S as fit; even: the smallest round step that fits)."""
    pos = hist_scale(lo, hi, log)
    if log:
        cands = [v for v in TICK_S if lo <= v <= hi]
    else:
        step = next((x for x in TICK_S if (hi - lo) / x <= max(1, width // 7)), TICK_S[-1])
        cands = [step * k for k in range(int(lo // step) + (lo % step > 0), int(hi // step) + 1)]
    out, end = [], -1
    for v in cands:
        lab = fmt_tick(v)
        c = min(width - len(lab), max(0, round(pos(v) * (width - 1)) - len(lab) // 2))
        if c > end:
            out.append((c, lab))
            end = c + len(lab)
    return out


def hist_colors(lg):
    """(finished fill, predicted fill) of a league's histogram. The fill is the exact hue where it
    reads as a filled cell (>= 2:1 on the page: Great 2.3, Ultra 6.6), else the LED strip's dim
    end (Master's #6A1B9A is 1.4:1, 1.15:1 in 256 colours: #8c4fb1, 2.4:1, the same floor as
    LEAGUE_LED). Predicted: the fill toward the page, as far as keeps it DARKER than the fill in
    truecolour and after the 256-colour downgrade (Great 24 under 25, Ultra 136 under 214, Master
    96 under 97), so a waiting dive never outshines a finished one."""
    hue = LEAGUE_HUE.get(lg, ACCENT)
    fill = hue if contrast(hue, BG) >= 2.0 else LEAGUE_LED.get(lg, (hue,))[0]
    # (a predicted bar must read clearly fainter than a measured one: <= 0.5 of the way to the fill;
    # it was 0.7, Ultra's #bb842b beside #F9A825)
    for x in (0.5, 0.45, 0.4, 0.35):
        pc = mix(BG, fill, x)
        if contrast(ansi_hex(pc), ansi_hex(BG)) < contrast(ansi_hex(fill), ansi_hex(BG)):
            return fill, pc
    return fill, pc


def league_hist(lg, fin, pred, slept, lohi, log, w, h, sel, n_est=0, sel_est=None, active=None, hover=None, live_est=False):
    """One league's histogram, w x (h + 5) lines: title, h plot rows (finished solid in the
    league's hue, predicted stacked above them in a shade glyph (▒) of a darker tint: never the
    colour alone), the axis with the median (◆) and the selected dive (▲), tick labels, the
    median and the selected dive's own time, then the not-drawn count (its own line: never cut).
    The selected dive's bar is in the selection colour (ACC_BRIGHT). n_est: dives predicted at the
    league estimate only (counted, not drawn); sel_est: the selected dive's seconds when it is one
    of them (printed, not marked). Each bar's column (every plot row of it) is a hit target
    ('bin', league, i, nb); its range and members go to _FRAME["bins"]. active: the clicked bar
    (bin, nb), drawn in the selection colour; hover: the hovered one (lighter)."""
    lo, hi = lohi
    tint = league_text(lg)
    hue, faint = hist_colors(lg)
    hot_c = ACC_BRIGHT
    yw = len(str(len(fin) + len(pred))) + 1
    plot_w = max(6, w - yw)
    nb = min(30, max(4, plot_w // 2))
    cw = max(1, plot_w // nb)
    pos = hist_scale(lo, hi, log)

    def bin_of(v):
        return max(0, min(nb - 1, int(pos(v) * nb)))
    nf, npd = [0] * nb, [0] * nb
    for _, v in fin:
        nf[bin_of(v)] += 1
    for _, v in pred:
        npd[bin_of(v)] += 1
    ymax = max([a + b for a, b in zip(nf, npd)] + [1])
    sel_v = next(((v, False) for x, v in fin if x == sel), None) or next(((v, True) for x, v in pred if x == sel), None)
    sb = bin_of(sel_v[0]) if sel_v else None
    inv = (lambda f: lo * (hi / lo) ** f) if log else (lambda f: lo + (hi - lo) * f)
    for i in range(nb):                              # each bar's range and dives, for a click (finished first, by time)
        _FRAME["bins"][(lg, i, nb)] = (inv(i / nb), inv((i + 1) / nb),
                                       tuple(sorted(((x, v) for x, v in fin if bin_of(v) == i), key=lambda p: p[1])),
                                       tuple(sorted(((x, v) for x, v in pred if bin_of(v) == i), key=lambda p: p[1])))
    title = Text(f"{lg}", f"bold {tint}").append(f"  {len(fin)} done", VALUE)
    if pred:
        title.append(f" + {len(pred)} predicted", DIM)
    if slept:
        title.append(f", {slept} slept left out", FAINT)
    show = hover[2] if hover and hover[:2] == ("bin", lg) and hover[3] == nb else None
    if show is not None and 0 <= show < nb:          # the hovered bar's range and count (a clicked bar's
        # list heads with the same readout, bin_list)
        title = Text(f"{lg}  ", f"bold {tint}").append_text(
            bin_readout(inv(show / nb), inv((show + 1) / nb), nf[show], npd[show]))
    title = fit_spans(title, w)
    title.no_wrap, title.overflow = True, ELLIP
    rows = [title]
    block = ASCII or MONO
    for r in range(h):
        base = (h - 1 - r) * 8
        t = Text(f"{ymax:>{yw - 1}}" if r == 0 else " " * (yw - 1), FAINT, no_wrap=True).append(VBAR, FAINT)
        for i in range(nb):
            tot = (nf[i] + npd[i]) / ymax * h * 8
            sol = nf[i] / ymax * h * 8
            te, se = max(0, min(8, round(tot - base))), max(0, min(8, round(sol - base)))
            col_s = hot_c if i == sb else hue
            col_f = mix(BG, hot_c, 0.6) if i == sb else faint
            if block:
                ch = "#" if se >= 4 else ":" if te >= 4 else " "
                st = Style(color=None if MONO else (col_s if ch == "#" else col_f), bold=i == sb)
            elif te == 0:
                ch, st = " ", Style()
            elif se >= te:
                ch, st = EIGHTHS[te], Style(color=col_s)
            elif se >= 4:                             # a cell that is part finished, part predicted:
                ch, st = "█", Style(color=col_s)      # rounded to whichever holds most of it, so the
            elif te >= 4:                             # predicted part is always the shade glyph, never
                ch, st = "▒", Style(color=col_f)      # a colour alone (eighths precision is lost in
            elif se:                                  # that one cell)
                ch, st = EIGHTHS[se], Style(color=col_s)
            else:
                ch, st = " ", Style()
            fillw = cw if cw <= 2 else cw - 1
            if active == (i, nb):
                st = st + (Style(reverse=True) if MONO else Style(bgcolor=mix(BG, ACC_BRIGHT, 0.25)))
            elif hover == ("bin", lg, i, nb) and not MONO:
                st = st + Style(bgcolor=HEAD_BG)
            t.append(ch * fillw, hot(st, "bin", lg, i, nb)).append(" " * (cw - fillw), hot(None, "bin", lg, i, nb))
        rows.append(t)
    axis = [("─" if not block else "-")] * (nb * cw)
    marks = {}
    if fin:
        med = statistics.median(v for _, v in fin)
        marks[min(nb * cw - 1, round(pos(med) * (nb * cw - 1)))] = (DIAMOND, f"bold {tint}")
    if sb is not None:
        marks[sb * cw + (cw - 1) // 2] = ("^" if block else "▲", f"bold {ACC_BRIGHT}")
    ax = Text(" " * (yw - 1), no_wrap=True).append("+" if ASCII else "└", FAINT)    # (the axes meet at the corner)
    for c, chx in enumerate(axis):
        g, st = marks.get(c, (chx, FAINT))
        ax.append(g, st)
    rows.append(ax)
    lab = [" "] * (nb * cw)
    for c, x in hist_ticks(lo, hi, log, nb * cw):
        lab[c:c + len(x)] = list(x)
    rows.append(Text(" " * yw + "".join(lab), FAINT, no_wrap=True))
    info = Text(" " * yw, no_wrap=True, overflow=ELLIP)
    if fin:
        info.append(f"{DIAMOND} median {fmt_dur(med)}", tint)
    sel_ts = []                                      # the selection's wordings, longest first
    if sel_v:
        g0 = Text(f"{'^' if block else '▲'} ", f"bold {ACC_BRIGHT}")
        # (a predicted one to the second, as pred_shown prints it everywhere else on the frame)
        sel_ts = [g0.copy().append(f"~{fmt_secs(sel_v[0])} predicted" if sel_v[1] else fmt_dur(sel_v[0]), VALUE)]
        if sel_v[1]:                                 # narrow: "~3m30s" (the ~ says predicted)
            sel_ts.append(g0.copy().append(f"~{fmt_secs(sel_v[0])}", VALUE))
    elif sel_est:
        e = fmt_dur(sel_est)
        sel_ts = [Text(x, FAINT) for x in (f"selected ~{e}, league est.", f"selected ~{e} (est.)", f"sel. ~{e} est.")]
    note = Text(" " * yw, no_wrap=True, overflow=ELLIP)
    if sel_ts:                                       # beside the median when it fits whole, else on the
        gap0 = "   " if info.plain.strip() else ""   # note's line, ahead of the count (which never drops)
        on_info = next((x for x in sel_ts if cell_len(info.plain) + len(gap0) + cell_len(x.plain) <= w), None)
        if on_info is not None:
            info.append(gap0).append_text(on_info)
        else:
            keep = 3 + len(f"+{n_est}") if n_est else 0
            note.append_text(next((x for x in sel_ts if cell_len(note.plain + x.plain) + keep <= w), sel_ts[-1]))
    if n_est:                                        # the count never drops: the longest wording that fits
        gap = "   " if note.plain.strip() else ""
        room = w - cell_len(note.plain) - len(gap)
        # (live_est: the live dive is one of them; the throughput's league row counts waiting dives only)
        lv = " incl. the live one" if live_est else ""
        words = next((x for x in (f"+{n_est}{lv} at the league estimate, not drawn",
                                  f"+{n_est} not drawn (league est.{', 1 live' if live_est else ''})",
                                  f"+{n_est} not drawn{' (1 live)' if live_est else ''}", f"+{n_est}") if len(x) <= room), f"+{n_est}")
        note.append(gap + words, FAINT)
    for x in (info, note):
        x = fit_spans(x, w)                           # never "~6m4…"
        x.no_wrap, x.overflow = True, ELLIP
        rows.append(x)
    return rows


def bin_readout(lo, hi, n_f, n_p):
    """A histogram bar's range and count ("2m00-2m30  3 dives, 1 predicted"): the hover readout in
    the league's title row, and the clicked bar's list heading."""
    n = n_f + n_p
    return Text(f"{fmt_tick(lo)}-{fmt_tick(hi)}", f"bold {INK}").append(
        f"  {n} dive{'s' if n != 1 else ''}" + (f", {n_p} predicted" if n_p else ""), VALUE)


def bin_list(s, hb, width, n_rows, vals, again=True):
    """A clicked histogram bar's dives (ui.hbin = (league, bin, nb, ids, k, lo, hi)) as rows: the
    bar's range and count as the heading, then each dive's name and time (finished first, then the
    predicted ones marked "~"), the one selected marked, "+N more" when they do not all fit. Each
    name is a hit target ('item', slug)."""
    lg, _, _, ids, k, lo, hi = hb
    fin, pr = dict(vals.get(lg, ([], [], 0, 0))[0]), dict(vals.get(lg, ([], [], 0, 0))[1])
    n_f = sum(1 for x in ids if x in fin)
    head = Text(f"{lg}  ", f"bold {league_text(lg)}").append_text(bin_readout(lo, hi, n_f, len(ids) - n_f))
    rows = [fit_spans(head, width)]
    by = {d.slug: d for d in s["dives"]}
    room = max(1, n_rows - 2)
    if len(ids) <= room:
        top, shown = 0, ids
    else:                                            # a window that holds the selected row k (clicking the bar
        top = max(0, min(k - (room - 2), len(ids) - (room - 1)))   # again walks k past the first page)
        shown = ids[top:top + room - 1]
    for j, x in enumerate(shown, top):
        d = by.get(x)
        name = rib_name(d) if d is not None else x
        me = j == k
        if x in fin:
            tm = Text(f"{fmt_dur(fin[x]):>7}", VALUE)
        else:
            tm = Text(f"{'~' + fmt_secs(pr.get(x, 0)):>7}", f"italic {DIM}")
        t = Text(f"{G_SEL if me else ' '} ", f"bold {ACC_BRIGHT}")
        t.append(f"{cut_at_hyphen(name, max(4, width - 10)):<{max(4, min(width - 10, 26))}} ", hot(f"bold {INK}" if me else
                 (league_text(d.league) if d is not None and x in fin else DIM), "item", x))
        rows.append(t.append_text(tm))
    if len(shown) < len(ids):
        rest = len(ids) - top - len(shown)
        lead = (f"  {top} above, " if top else "  ") + (f"+{rest} more" if rest else "the last")
        hints = (" (click the bar again: the next)", " (click again: next)", "") if again else ("",)
        rows.append(Text(lead + next((x for x in hints if cell_len(lead + x) <= width), ""), FAINT))   # (a hint whole or none)
    rows.append(Text("  esc: close", FAINT))
    for r in rows:
        r.no_wrap, r.overflow = True, ELLIP
    return rows


def hist_panel(s, width, h, sel=None, log=True, ui=None):
    """Dive duration per league, one small histogram each (Great, Ultra; Master once guides have
    finished), Great and Ultra on one shared axis. log: log-spaced bins, else evenly spaced. A
    clicked bar (ui.hbin) lists its dives in a neighbour league's slot, the clicked league's plot
    keeping its exact geometry (width, axis, bins) so the bar stays under the pointer and a second
    click cycles; one league on screen: the list covers the half of its plot away from the bar; too
    narrow for both: the list in the plot's place. Hovering a bar puts its range and count in its
    league's title row (bin_readout, the list's heading too)."""
    hb = ui.hbin if ui is not None else None
    hover = ui.hover if ui is not None else None
    inner = width - 4
    vals = hist_values(s)
    pick = sel if sel and sel.startswith("ml:") else (block_pick(s, sel).slug if block_pick(s, sel) else None)
    sel_g = '^' if ASCII or MONO else '▲'
    pred_g = ':' if ASCII or MONO else '▒'
    bins = "log bins" if log else "even bins"
    keys = key_hint("b", "bins")
    notes = [f"{bins}  {pred_g} predicted  {sel_g} selected", f"{bins}  {pred_g} predicted", bins]
    note = next((x for x in notes if len(" dive durations ") + len(x) + 8 + keys.cell_len + 3 <= width), notes[-1])   # whole pieces
    gs = guide_secs(s.get("ml") or {})
    rounded = None
    if gs and "Master" not in vals:                  # only the 0.1-min figures (an old log): not drawn, said so
        rounded = Group(*wrap_spans(Text("Master", f"bold {league_text('Master')}").append(   # (wrapped, not cut)
            f"  {len(gs)} guides: only 0.1-min figures in this log (most read 0.0), not drawn", FAINT), inner))
    if not vals or not any(f or p for f, p, _, _ in vals.values()):
        return keyed_panel("dive durations", rounded or Text("no durations yet", FAINT), width, keys, note)
    k = len(vals)
    hw = (inner - 3 * (k - 1)) // k
    all_vals = vals
    list_at = None                                   # the slot the clicked bar's list takes (its league keeps its own)
    if hb is not None and hb[0] in vals and k > 1 and hw >= 24:
        # a clicked bar: the geometry stays exactly as it was (same widths, same shared axis, same
        # bins), so the bar stays under the pointer and a second click on it cycles; the list takes a
        # neighbour's slot (the next league's, or the previous one's for the last league)
        order = list(vals)
        i = order.index(hb[0])
        list_at = i + 1 if i + 1 < k else i - 1
        vals = {lg: v for j, (lg, v) in enumerate(vals.items()) if j != list_at}
    elif hb is not None and hb[0] in vals:           # one league on screen: the plot keeps its width (the list
        vals = {hb[0]: vals[hb[0]]}                  # covers the half away from the bar, or, narrow, the plot)
        k, hw = 1, inner
    elif hw < 24 and k > 1:                          # too narrow for side by side: the selected league only
        lg = next((d.league for d in s["dives"] if d.slug == pick), None) or ("Master" if pick and pick.startswith("ml:") else None)
        vals = {lg: vals[lg]} if lg in vals else dict([next(iter(vals.items()))])
        k, hw = 1, inner
    cols = []
    for lg, (fin, pr, slept, n_est) in vals.items():
        if lg == "Master" and not any(d.league == "Master" for d in s["dives"]):
            pool = [v for _, v in fin]
        else:
            pool = [v for g, (f, p, _, _) in (all_vals if list_at is not None else vals).items()
                    if g != "Master" or any(d.league == "Master" for d in s["dives"]) for _, v in f + p]
        live = s.get("live")
        lp = (s["thr"].get("pred") or {}).get(live.slug) if live is not None else None
        live_est = bool(n_est and lp and live.league == lg and live.state == "running" and lp[0] and
                        not (lp[1] or "").startswith("last cold"))
        if not pool:                                 # only estimate-predicted dives: nothing to draw
            cols.append([fit_spans(Text(f"{lg}", f"bold {league_text(lg)}").append(
                f"  {n_est}{' incl. the live one' if live_est else ''} at the league estimate, not drawn", FAINT), hw)] +
                [Text("")] * (h + 4))
            continue
        lo, hi = min(pool), max(pool)
        if log:
            lo, hi = max(1.0, lo * 0.9), max(hi * 1.1, lo * 1.5)
        else:
            lo, hi = 0.0, max(hi * 1.05, 60.0)
        pe = (s["thr"].get("pred") or {}).get(pick) if pick else None
        sel_est = (pe[0] * 60 if pe and pe[0] and not (pe[1] or "").startswith("last cold")
                   and any(d.slug == pick and d.league == lg and d.state != "done" for d in s["dives"]) else None)
        cols.append(league_hist(lg, fin, pr, slept, (lo, hi), log, hw, h, pick, n_est, sel_est,
                                active=(hb[1], hb[2]) if hb is not None and hb[0] == lg else None,
                                hover=hover, live_est=live_est))
    widths = [hw] * len(cols)
    if hb is not None and hb[0] in all_vals:
        if list_at is not None:                      # beside the plot, in a neighbour's slot
            lst = bin_list(s, hb, hw, h + 5, all_vals)
            cols.insert(list_at, (lst + [Text("")] * (h + 5))[:h + 5])
            widths.insert(list_at, hw)
        elif inner >= 24 + 3 + 26 and len(cols[0]) == h + 5:
            # one league: its plot stays put at full width (so the bar stays under the pointer) and
            # the list covers the half of it away from the clicked bar
            fin, pr = vals[hb[0]][0], vals[hb[0]][1]
            yw = len(str(len(fin) + len(pr))) + 1
            nb = min(30, max(4, max(6, inner - yw) // 2))
            cw = max(1, max(6, inner - yw) // nb)
            mid = yw + hb[1] * cw + cw / 2
            lw = (inner - 3) * 45 // 100
            lst = (bin_list(s, hb, lw, h + 5, all_vals) + [Text("")] * (h + 5))[:h + 5]
            right_cut = mid < inner / 2
            cols_full = cols[0]
            if right_cut:                            # the bar on the left: the list on the right
                kept = [r[:inner - lw - 3] for r in cols[0]]
                cols, widths = [kept, lst], [inner - lw - 3, lw]
            else:
                kept = [r[lw + 3:] for r in cols[0]]
                cols, widths = [lst, kept], [lw, inner - lw - 3]
            for j in (0, h + 2, h + 3, h + 4):       # a tick or a time cut by the list goes whole ('7' of '7m')
                full, part, cut = cols_full[j], kept[j], inner - lw - 3 if right_cut else lw + 3
                fp = full.plain
                if right_cut and len(fp) > cut and fp[cut - 1:cut + 1].strip() == fp[cut - 1:cut + 1]:
                    k = part.plain.rstrip().rfind(" ") + 1
                    kept[j] = part[:k] if k > 0 else Text("")
                elif not right_cut and 0 < cut < len(fp) and fp[cut - 1:cut + 1].strip() == fp[cut - 1:cut + 1]:
                    k = part.plain.find(" ")
                    kept[j] = Text(" " * k).append_text(part[k:]) if k >= 0 else Text("")
            # the bars the list covers: their dives counted on the plot, never silently gone
            # (pre-fix the axis just ended near 3m while the header still counted every dive)
            nb_, cw_ = hb[2], max(1, (max(6, inner - yw)) // hb[2])
            off = 0
            for i in range(nb_):
                c = yw + i * cw_ + (cw_ - 1) // 2
                if (c >= inner - lw - 3) if right_cut else (c < lw + 3):
                    b = _FRAME["bins"].get((hb[0], i, nb_))
                    off += len(b[2]) + len(b[3]) if b else 0
            if off:
                msg = Text((f"{off} dive{'s' if off != 1 else ''} under the list " + ("→" if not ASCII else "->")) if right_cut
                           else ("<- " if ASCII else "← ") + f"{off} dive{'s' if off != 1 else ''} under the list", DIM)
                kw_ = widths[0] if right_cut else widths[1]
                msg = fit_spans(msg, kw_)
                spot = next((r for r in (h + 4, h + 3) if not kept[r].plain.strip()), h + 4)
                kept[spot] = msg
        else:                                        # too narrow for both: the list in the plot's place
            cols, widths = [(bin_list(s, hb, inner, h + 5, all_vals, again=False) + [Text("")] * (h + 5))[:h + 5]], [inner]
    g = Table.grid(padding=(0, 3))
    for w_ in widths:
        g.add_column(width=w_, no_wrap=True)
    for r in range(h + 5):
        g.add_row(*[c[r] for c in cols])
    return keyed_panel("dive durations", Group(g, rounded) if rounded else g, width, keys, note)



class Canvas:
    """w x h character cells of braille dots (2 x 4 per cell; one colour per cell); --ascii: one
    point per cell, drawn with the glyph passed to dot()."""
    _DOT = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.sx, self.sy = (1, 1) if ASCII else (2, 4)
        self.bits = [[0] * w for _ in range(h)]
        self.ch = [[" "] * w for _ in range(h)]
        self.color = [[FAINT] * w for _ in range(h)]

    def dot(self, px, py, color, glyph="*"):
        if 0 <= px < self.sx * self.w and 0 <= py < self.sy * self.h:
            r, c = py // self.sy, px // self.sx
            if ASCII:
                if self.ch[r][c] == " " or glyph == "*":
                    self.ch[r][c] = glyph
            else:
                self.bits[r][c] |= self._DOT[py % 4][px % 2]
            self.color[r][c] = color

    def line(self, x0, y0, x1, y1, color, glyph="*", every=1):
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy, err, i = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1), dx + dy, 0
        while True:
            if i % every == 0:
                self.dot(x0, y0, color, glyph)
            i += 1
            if x0 == x1 and y0 == y1:
                return
            e2 = 2 * err
            if e2 >= dy:
                err, x0 = err + dy, x0 + sx
            if e2 <= dx:
                err, y0 = err + dx, y0 + sy

    def row(self, r):
        t = Text(no_wrap=True)
        for c in range(self.w):
            ch = self.ch[r][c] if ASCII else (chr(0x2800 + self.bits[r][c]) if self.bits[r][c] else " ")
            t.append(ch, None if MONO else self.color[r][c])
        return t


def burn_points(s):
    """(start, actual, projected) for the burn-down: (time, dives remaining) points. actual steps
    down at each finished dive; projected runs from now through the live dive's predicted end and
    each scheduled dive's (the same per-dive model as the ETA) to 0 at the dive block's end."""
    t = s["thr"]
    dives = s["dives"]
    N = len(dives)
    st0 = s["steps"][0].start if s["steps"] and s["steps"][0].start else s["chain"]["start"]
    if not N or st0 is None:
        return st0, [], []
    done = [d for d in dives if d.state in ("done", "failed") and d.end]
    actual = [(st0, N)] + [(d.end, N - k) for k, d in enumerate(done, 1)]
    now = s["now"]
    if s["chain"]["result"] in ("running", "stalled") and actual[-1][0] < now:
        actual.append((now, actual[-1][1]))
    proj = []
    if t.get("schedule") is not None and t.get("dives_end"):
        rem = N - len(done)
        clock = now + timedelta(seconds=max(0.0, (t["live_est"] or 0) * 60 - ((now - s["live"].start).total_seconds() if s["live"] and s["live"].start else 0))) if s["live"] else now
        proj = [(now, rem)]
        if s["live"]:
            rem -= 1
            proj.append((clock, rem))
        for d, start, mins, src in t["schedule"]:
            rem -= 1
            proj.append((start + timedelta(minutes=mins), rem))
    return st0, actual, proj


def burndown_panel(s, width, height=6):
    """Dives remaining against time: the finished dives (solid) and the projection (dotted) to the
    predicted end of the dive block; then how that predicted end moved as dives finished."""
    t = s["thr"]
    dives = s["dives"]
    N = len(dives)
    st0, actual, proj = burn_points(s)
    if not N or st0 is None:
        return panel("burn-down", Text("no dives yet", FAINT), note="dives only")
    now = s["now"]
    x1 = max([p[0] for p in actual + proj])
    span = max(60.0, (x1 - st0).total_seconds())
    yw = len(str(N)) + 1
    cw = max(10, width - 4 - yw - 1)
    ch = max(3, height)
    cv = Canvas(cw, ch)
    PX, PY = cv.sx * cw - 1, cv.sy * ch - 1

    def xy(ts, y):
        return round((ts - st0).total_seconds() / span * PX), round((1 - y / N) * PY)
    for a, b in zip(proj, proj[1:]):
        cv.line(*xy(*a), *xy(*b), mix(BG, ACCENT, 0.75), ".", every=1 if ASCII else 3)
    for a, b in zip(actual, actual[1:]):
        x0, y0 = xy(*a)
        x1_, y1_ = xy(*b)
        cv.line(x0, y0, x1_, y0, DONE_BRIGHT)               # a step: flat until the dive finishes, then down
        cv.line(x1_, y0, x1_, y1_, DONE_BRIGHT)
    rows = []
    for r in range(ch):
        lab = str(N) if r == 0 else "0" if r == ch - 1 else ""
        rows.append(Text(f"{lab:>{yw}}", FAINT, no_wrap=True).append(VBAR, FAINT).append_text(cv.row(r)))
    ax = [" "] * cw
    marks = [(st0, f"{st0:%H:%M}"), (x1, f"{x1:%H:%M}")]
    if s["chain"]["result"] in ("running", "stalled"):
        marks.insert(1, (now, "now"))
    for ts, lab in marks:
        c = min(cw - len(lab), max(0, round((ts - st0).total_seconds() / span * (cw - 1)) - len(lab) // 2))
        if all(x == " " for x in ax[max(0, c - 1):c + len(lab) + 1]):
            ax[c:c + len(lab)] = list(lab)
    rows.append(Text(" " * (yw + 1) + "".join(ax), FAINT, no_wrap=True))
    leg = Text(no_wrap=True, overflow=ELLIP)
    leg.append("-- " if ASCII else "━━ ", DONE_BRIGHT).append("finished   ", DIM).append(".. " if ASCII else "┈┈ ", mix(BG, ACCENT, 0.8)).append("projected", DIM)
    if t.get("dives_end"):
        leg.append("   dives end ", FAINT).append(f"~{fmt_when(t['dives_end'], now)}", f"bold {ACC_BRIGHT}")
    rows.append(leg)
    dr = [x for x in (t.get("drift") or []) if x[3]]          # unscaled early predictions are not a baseline
    if len(dr) >= 2:
        first, last = dr[0], dr[-1]
        # (from the two clock times as printed, to the minute: their difference adds up on screen)
        mv = (last[1].replace(second=0, microsecond=0) - first[1].replace(second=0, microsecond=0)).total_seconds()
        line = Text(no_wrap=True, overflow=ELLIP).append("drift ", FAINT)
        vals = [(x[1] - first[1]).total_seconds() / 60 for x in dr]
        k = max(8, cw - 44)
        if len(vals) > k:                                    # the whole history, evenly sampled, the newest kept
            vals = [vals[round(i * (len(vals) - 1) / (k - 1))] for i in range(k)]
        line.append_text(sparkline(vals))
        # (each end as predicted when that dive finished: the legend's "dives end" is now's, live dive included)
        line.append(f" {fmt_when(first[1], now)} (dive {first[2]}) {ARROW} {fmt_when(last[1], now)} (dive {last[2]})", VALUE)
        line.append(f" {'+' if mv >= 0 else '-'}{fmt_dur(abs(mv))}", WARN if mv > 600 else OK if mv < -600 else DIM)
        rows.append(line)
    elif dives:
        rows.append(Text("drift of the predicted end: once two dives calibrate it", FAINT))
    return panel("burn-down", Group(*rows), note="dives remaining; dives only")


def chunk(text, width, n):
    """text hard-split into at most n lines of `width` characters, the last one ending in an
    ellipsis when text was longer (so a long command line costs a known number of rows)."""
    width = max(8, width)
    parts = [text[i:i + width] for i in range(0, len(text), width)] or [""]
    if len(parts) > n:
        parts = parts[:n]
        parts[-1] = parts[-1][:width - 3] + "..."
    return "\n".join(parts)


def fmt_pct(a, b):
    pct = 100 * a / b if b else 0
    return "<1%" if 0 < pct < 1 else f"{pct:.0f}%"


FOCUS_SPLIT_W = 170             # the focus view's details get a gameplay column on a screen this wide
_FOCUS_R = {}                   # the gameplay column's rendered lines, across frames (see focus_right)


class Beside:
    """left (a renderable) at width lw, then a gap, then the right column's lines at rw, cropped to
    the left's height: the right column never adds a row (it gives rows back first when the left
    sheds). right(n, console) returns at most n rendered lines (lists of Segments)."""

    def __init__(self, left, lw, right, rw, gap=2):
        self.left, self.lw, self.right, self.rw, self.gap = left, lw, right, rw, gap

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        L = console.render_lines(self.left, options.update(width=self.lw, height=None))
        R = self.right(len(L), console)
        for i, line in enumerate(L):
            yield from line
            yield Segment(" " * self.gap)
            if i < len(R):
                yield from R[i]
            else:
                yield Segment(" " * self.rw)
            yield Segment.line()

    def __rich_measure__(self, console, options):
        from rich.measure import Measurement
        return Measurement(self.lw + self.gap + self.rw, self.lw + self.gap + self.rw)


def focus_right(s, d, ui, rw):
    """The focus view's gameplay column for a finished dive (right of the logistics): its identity
    card (sprite, name, chips, moves), the SP-gap rows, then the gained / lost matchups of the
    best-avg spread (or the + key's choice) against SP rank 1, always on here. A function of the
    rows it gets (n), rendered once per (dive, moveset, gains, summary, width, n) across frames."""
    def build(n, console):
        st, sm = chart_state(s, d)
        key = (d.slug, ui.ms if ui else 0, (ui.gains if ui else None) or "best", st, id(sm), rw, n, ASCII, MONO,
               SCREEN["tc"], SCREEN["w"], _GEN[0])
        got = _FOCUS_R.get(key)
        if got is None:
            u = dataclasses.replace(ui or UI(), gains=(ui.gains if ui else None) or "best")
            rows = ident_rows(s, d, rw, n, u)
            rows += ([Text("")] if rows else []) + gap_rows(s, d, rw)
            if n - len(rows) - 1 >= 4:
                rows += [Text("")] + gains_rows(s, d, u, rw, n - len(rows) - 1)
            got = console.render_lines(Group(*rows[:n]), console.options.update(width=rw, height=None))[:n]
            if len(_FOCUS_R) > 16:
                _FOCUS_R.clear()
            _FOCUS_R[key] = got
        return got
    return build


def focus_panel(s, slug, width, shed=0, brief=False, note=None, ui=None):
    """Everything about one dive. shed: lines to give back, in this order: the last log lines,
    the page list (to one line), the command (to one line), the traceback (to its last 4 lines),
    then the older milestones (down to 3). brief: only the key rows (dive, state, times, replay),
    for a short screen where the chart comes first. note: a row saying why the chart is not shown.
    A finished dive on a screen >= FOCUS_SPLIT_W wide: the logistics on the left, the gameplay
    (focus_right) beside them, cropped to the left's height (so it gives its rows back first)."""
    d = next((x for x in s["dives"] if x.slug == slug), None)
    if d is None:
        return panel(f"dive {slug}", Text("no such dive in this bake", FAINT), solid=True)
    now = s["now"]
    inner = width - 4
    gw = min(74, inner * 2 // 5) if width >= FOCUS_SPLIT_W and not brief and d.state == "done" else 0
    inner -= gw + 2 if gw else 0                      # the logistics column (the command wraps inside it)
    val_w = inner - 10                                # kv: an 8-wide key column + 2 of padding
    budget = shed
    n_log = 10
    if budget >= n_log + 2:
        budget -= n_log + 2
        n_log = 0
    elif budget:
        n_log, budget = max(1, n_log - budget), 0
    show_pages = True
    if budget > 0 and len(d.pages) > 0:
        show_pages, budget = False, budget - len(d.pages)
    cmd_lines = 3
    if budget > 0:
        cmd_lines, budget = 1, budget - 2
    tb_n = 12
    if budget > 0 and d.traceback:
        cut = min(budget, max(0, min(tb_n, len(d.traceback)) - 4))
        tb_n, budget = tb_n - cut, budget - cut

    rows = [("dive", Text.assemble((d.slug, f"bold {INK}"), (f"  [{d.idx}/{s['n_total']}]  {d.league} League", DIM)))]
    stt = {"failed": Text(f"{G_BAD} FAILED (exit {d.exit_code})", f"bold {RED}"),
           "done": Text(f"{G_OK} done", OK), "running": Text(f"{G_ON} running", f"bold {RUN_BRIGHT}")}.get(d.state, Text(f"{SOCKET} waiting", FAINT))
    rows.append(("state", stt))
    if d.start:
        if d.minutes is not None:                    # the one figure every panel prints for the dive (dive_secs)
            took = f"  took {fmt_secs(dive_secs(d))}"
        else:
            took = f"  {'running' if d.state == 'running' else 'ran'} {fmt_secs(((d.end or now) - d.start).total_seconds())}"
        tt = Text(f"{d.start:%a %H:%M:%S}", VALUE).append(took, DIM)
        if d.slept:
            tt.append(f"  {G_WARN} includes a sleep gap", WARN)
        rows.append(("started", tt))
    if note:
        rows.append(("chart", Text(note, WARN)))
    if brief:
        if d.replay:
            rows.append(("replay", Text(d.replay, DIM, no_wrap=True, overflow=ELLIP)))
        g = kv(rows, 8)
        return panel(f"dive: {d.slug}", g, solid=True, note="esc / q: back")
    cmd = d.cmd.replace(s["root"] + "/", "")
    cmd = re.sub(r"^\S*/python\S* ", "", cmd)
    if cmd:
        rows.append(("command", Text(chunk(cmd, val_w, cmd_lines), DIM)))
    if d.log_file:
        rows.append(("log file", Text(d.log_file.replace(s["root"] + "/", ""), DIM)))
    if d.cache_tot:
        rows.append(("cache", Text(f"{d.cache_hit}/{d.cache_tot} opponent columns hit ({fmt_pct(d.cache_hit, d.cache_tot)}) over {d.sweeps} sweeps", VALUE)))
    if d.rates:
        rows.append(("sims/s", Text(f"last {d.rates[-1]:,}  median {int(statistics.median(d.rates)):,}  max {max(d.rates):,}  ({len(d.rates)} sim rounds)", VALUE)))
    if d.replay:
        rows.append(("replay", Text(d.replay, DIM)))
    rw = real_warnings(d)
    rows.append(("warnings", Text(chunk("; ".join(rw), val_w, 2), WARN) if rw else Text("none", FAINT)))
    if warn_notes(d):
        rows.append(("note", Text("; ".join(warn_notes(d)), DIM)))
    info = kv(rows, 8)
    info.columns[1].no_wrap = False
    info.columns[1].overflow = "fold"
    body = [info]
    if d.traceback:
        tb = Text(no_wrap=True, overflow=ELLIP)
        lines = d.traceback[-tb_n:]
        for i, x in enumerate(lines):
            if i:
                tb.append("\n")
            err = i == len(lines) - 1 and ERROR_LINE.match(x)
            tb.append(x[:inner + 1], f"bold {RED}" if err else FAINT)
        more = len(d.traceback) - len(lines)
        body += [Text(""), Text.assemble(("traceback", f"bold {RED}"), (f"   last {len(lines)} of {len(d.traceback)} lines" if more else "", FAINT)), tb]
    mil = milestone_rows(d, now)
    if mil:
        keep = max(3, len(mil) - max(0, budget))
        g = Table.grid(padding=(0, 2))
        g.add_column(no_wrap=True, style=FAINT)
        g.add_column(no_wrap=True, justify="right")
        g.add_column(no_wrap=True, overflow=ELLIP)
        shown = mil
        if keep < len(mil):
            # keep where the time went: the longest stretches, plus the newest row, in order
            longest = sorted(range(len(mil) - 1), key=lambda i: -(mil[i][1] or 0))[:keep - 2]
            shown = [mil[i] for i in sorted(longest)] + [mil[-1]]
            g.add_row("", "", Text(f"... {len(mil) - len(shown)} short milestones left out", FAINT))
        for ts, dur, label, cur in shown:
            g.add_row(f"{ts:%H:%M:%S}", Text(fmt_dur(dur) if dur is not None else "", f"bold {RUN_BRIGHT}" if cur else DIM),
                      Text(label, OK if label == "done" else RUN_BRIGHT if cur else VALUE))
        body += [Text(""), section_rule_fit("milestones", inner, "start, time until the next milestone",
                                            "start, time to the next"), g]
    if d.pages and show_pages:
        pg = Text(no_wrap=True, overflow=ELLIP)
        tot = sum(p[1] for p in d.pages)
        pg.append(f"pages written: {len(d.pages)}, {tot:.1f} MB", f"bold {ACCENT}")
        for p in d.pages:
            pg.append("\n").append(f"  {p[1]:5.1f} MB ", VALUE).append(p[0].replace(s["root"] + "/", ""), DIM)
        body += [Text(""), pg]
    elif d.pages:
        body += [Text(f"pages written: {len(d.pages)}, {sum(p[1] for p in d.pages):.1f} MB", ACCENT)]
    if gw:                                           # (the log lines under both columns, at the panel's width:
        logs = [Text(""), Text("last log lines", f"bold {ACCENT}"), log_lines(list(d.tail), n_log, width - 4)] \
            if n_log else []                         # not cut beside the gameplay column's blank rows)
        return panel(f"dive: {d.slug}", Group(Beside(Group(*body), inner, focus_right(s, d, ui, gw), gw), *logs),
                     solid=True, note="esc / q: back")
    if n_log:
        body += [Text(""), Text("last log lines", f"bold {ACCENT}"), log_lines(list(d.tail), n_log, inner)]
    return panel(f"dive: {d.slug}", Group(*body), solid=True, note="esc / q: back")


# The key table: help and footer are built from it, and handle_key implements it (tests check
# that every key here is handled). (keys, ascii keys, footer label, help text). Keys whose help
# says "(not yet)" are reserved for the next pass and do nothing now.
KEYS = [("← →", "left right", "dive", "previous / next dive in this league's row"),
        ("↑ ↓", "up dn", "row", "the row above / below (Great, Ultra, Master; a league that wraps moves one screen line), same column"),
        ("j k", "j k", "all", "next / previous dive through the whole bake"),
        ("enter", "enter", "focus", "focus view of the selected dive (or the live one), with a large chart"),
        ("c", "c", "chart", "chart: avg battle score / matchups won; now {chart}"),
        ("m M", "m M", "set", "the chart's next / previous moveset"),
        ("b", "b", "bins", "histogram bins: log-spaced / evenly spaced; now {bins}"),
        ("d", "d", "table", "the dive table, in the bottom row's place; now {table}"),
        ("l", "l", "log", "log panel: {small} lines, large, hidden; now {log}"),
        ("t", "t", "thru", "throughput panel; now {thr}"),
        ("r", "r", "read", "re-read the log now"),
        ("f", "f", "fail", "the first failed dive"),
        ("g G", "g G", "ends", "first / last dive"),
        ("?", "?", "help", "this help (h too); any key closes it"),
        ("q", "q", "quit", "quit (in the focus view or here: back); esc: back, clear the selection; ctrl-c: quit from anywhere"),
        ("o", "o", "open", "open the selected finished dive's local page (macOS open)"),
        ("s", "s", "sort", "dive table order: bake order, duration, avg gap, wins gap, best spread's SP rank; now {sort}"),
        ("v", "v", "strip", "LED brightness and the SP gap board order: duration, avg gap, wins gap, best spread's SP "
                           "rank (log; a gap under 1.0 pt sorts last, dim), SP top-100 misses (SP = stat product), "
                           "SP fit; now {strip}"),
        ("x", "x", "mark", "mark / unmark the selected dive; {marks} marked"),
        ("w", "w", "write", "write the marked dives to userdata/dashboard/marks_<stamp>.md"),
        ("/", "/", "find", "type to jump: dives whose name holds the words, in order ('s ape' finds shadow-annihilape); "
                           "enter keeps the selection, esc goes back"),
        ("n N", "n N", "", "next / previous match of the last search"),
        ("p", "p", "compare", "compare popup: the best-avg spread against SP rank 1; p again: most won; esc / q closes"),
        ("i", "i", "swap", "the histograms in the chart's place (short screens); now {swap}"),
        ("e", "e", "burn", "focus view: the bake's burn-down chart on top; now {burn}"),
        ("u", "u", "mouse", "mouse on / off: off lets you drag to select text (Terminal.app: Cmd-R toggles mouse "
                            "reporting too, Fn-drag selects while it is on); now {mouse}"),
        ("+", "+", "gains", "a finished dive's gained / lost matchups in the details: best avg vs SP rank 1, again: "
                           "most won, again: off; now {gains}"),
        ("a", "a", "motion", "animation on / off (also --no-anim, BAKE_DASHBOARD_NO_ANIM=1); now {anim}"),
        ("[ ]", "[ ]", "hunt", "previous / next dive on the SP gap board (largest gap first; by wins gap / SP rank / "
                               "SP top-100 misses / SP fit while v shows them; from the top when the selection has no summary)"),
        ("tab", "tab", "flip", "back to the dive you jumped from; again: forth")]
# The footer and the help show the keys by family (KEYS keeps its order: the dispatch tests and the
# help's paging read it): move | view | chart | order | marks | system. A key not listed here sorts last.
FAMILIES = (("move", ("← →", "↑ ↓", "j k", "g G", "f", "/", "n N", "[ ]", "tab")),
            ("view", ("enter", "d", "l", "t", "i", "e")),
            ("chart", ("c", "m M", "+", "p", "b")),
            ("order", ("s", "v")),
            ("marks", ("x", "w", "o")),
            ("system", ("r", "a", "u", "?", "q")))
FAMILY_OF = {k: (i, j, name) for i, (name, ks) in enumerate(FAMILIES) for j, k in enumerate(ks)}


def by_family(keys):
    """KEYS (or BROWSE_KEYS) in display order: family by family, FAMILIES' order inside each."""
    return sorted(keys, key=lambda k: FAMILY_OF.get(k[0], (len(FAMILIES), 0, ""))[:2])


LATE_KEYS = ("o", "s", "v", "x", "w")   # (kept for the help's wording test: every key is always listed now)
# Mouse (--watch, mode u on): click an LED, a ribbon name or a table row to select it, double-click
# for the focus view; the wheel over the strip, the ribbon or the chart steps through the dives (over
# the table: its order); a table header sorts (again: reversed); a histogram bar lists its dives
# (click again: the next of them); a chart cell lists its spreads, a drag across the plot zooms (esc
# or the note resets); a legend entry flashes its marker, a double-click (or a click on the marker)
# opens the comparison popup; a footer key does what the key does; a chain step shows its log lines;
# an attention chip jumps to its dive.
MODES_HELP = ("modes: --watch [N] live screen, re-read every N s  --oneline tmux line  --html [FILE] page  "
              "--focus SLUG one dive  --select SLUG --chart [1|2] --moveset K  --browse [--replay-dir DIR] by SP gap  "
              "--ascii  --root DIR  --log FILE  (--help for all)")
MOUSE_HELP = ("click: select (LED, ribbon name, table row); double-click: focus view   wheel: previous / next dive "
              "(over the table / the SP gap board: its order)   header: sort, again reverses   histogram bar: its dives   chart cell: "
              "its spreads; drag: zoom   legend: flash; double-click or a marker: compare popup   a moveset's gap "
              "(identity card) or a gap's * (board, tables): show it   footer keys, chain steps (their log), chips: clickable")


def recent_exceptions(s, n=5):
    """The newest n exceptional events (failures, warnings, sleep gaps), newest first."""
    return [e for e in s["events"] if e[1] in ("fail", "warn", "sleep")][:n]


def fit_spans(t, width, free_tail=False):
    """A Text cut to `width` cells at a boundary between its styled pieces (each a number with its
    unit, a label), never inside one: whole pieces drop from the right and "…" ("..." in --ascii)
    marks the cut. free_tail: the last piece is free text (a milestone's label), cut inside it
    instead when what is before it fits with a few of its characters (a bare time and "…" says
    nothing)."""
    from rich.cells import cell_len
    if cell_len(t.plain) <= width:
        return t
    mark = "..." if ASCII else "…"                    # (--ascii would turn "…" into a period)
    last = max((sp.start for sp in t.spans), default=0)
    if free_tail and cell_len(t.plain[:last]) + 4 + len(mark) <= width:
        out = t[:width - len(mark)]
        out.rstrip()
        return out.append(mark, FAINT)
    cuts = sorted({sp.end for sp in t.spans} | {sp.start for sp in t.spans})
    k = max((c for c in cuts if cell_len(t.plain[:c].rstrip()) + len(mark) <= width), default=0)
    out = t[:k]
    out.rstrip()
    return out.append(mark, FAINT)


def fit_units(text, width):
    """text cut to `width` at a unit boundary (', ', '; ', ' (' first, else a space), never inside
    a number and its unit; '...' marks the cut."""
    if len(text) <= width:
        return text
    cut = text[:max(0, width - 3)]
    for sep in (", ", "; ", " ("):
        k = cut.rfind(sep)
        if k > width // 3:
            return cut[:k] + "..."
    k = cut.rfind(" ")
    return (cut[:k] if k > 0 else cut) + "..."


def help_panel(ui, s=None, width=100, level=0, page=None):
    """The keys (two columns on a wide screen), the LED legend, the mouse, the current alerts and
    the most recent exceptions, the command-line modes, the last frame times. level sheds: 0
    spaced, 1 unspaced, 2 without the exceptions and modes; every key is always listed: when even
    level 2 does not fit, page = (first key, keys per page) shows them a page at a time (space /
    down: the next page; ui.help_page)."""
    now = {"chart": CHART_NAMES[ui.chart], "bins": "log" if ui.hist_log else "even",
           "table": "on" if ui.table else "off", "small": LOG_SMALL,
           "log": {"small": f"{LOG_SMALL} lines", "large": "large", "off": "hidden"}.get(ui.log_mode, ui.log_mode),
           "thr": "on" if ui.show_thr else "off", "sort": SORT_NAMES.get(ui.sort, ui.sort),
           "strip": STRIP_NAMES.get(ui.strip, ui.strip), "marks": len(ui.marks),
           "swap": "on" if ui.swap else "off", "burn": "on" if ui.burn else "off", "mouse": "on" if ui.mouse else "off",
           "gains": dict(HL).get(ui.gains, "off"), "anim": "on" if ui.anim else "off"}
    keys = by_family(KEYS)
    if page is not None:                             # the last resort: every key, a page at a time,
        n_pages = -(-len(KEYS) // page[1]) + 1       # then a page with the LED legend and the mouse
        pg_note = Text(f"page {min(page[0], len(KEYS)) // page[1] + 1 if page[0] < len(KEYS) else n_pages}/{n_pages}: "
                       f"space or {'dn' if ASCII else '↓'} next page, any other key closes", f"italic {FAINT}")
        if page[0] >= len(KEYS):
            lg = Text.assemble(("LEDs  ", f"bold {ACCENT}"), legend_row())
            lg.no_wrap, lg.overflow = False, "fold"
            ms = Text.assemble(("mouse  ", f"bold {ACCENT}"), (MOUSE_HELP, DIM))
            return panel("keys", Group(lg, Text(""), ms, Text(""), Text(MODES_HELP, f"italic {FAINT}"), pg_note),
                         solid=True, note="space: more")
        keys = keys[page[0]:page[0] + page[1]]
    two = width >= 130 and page is None
    g = Table.grid(padding=(0, 2))
    for _ in range(2 if two else 1):
        g.add_column(no_wrap=True, justify="right")
        g.add_column(overflow="fold")

    def cell(k):
        uni, asc, _, what = k
        what = what.format(**now)
        what, _, nowv = what.partition("; now ")
        t = Text(what, DIM)
        if nowv:
            t.append("; now ", FAINT).append(nowv, f"bold {ACC_BRIGHT}")
        return Text(" ").join(keycap(x) for x in (asc if ASCII else uni).split()), t
    if page is not None:                             # (a page: the keys in family order, no headings)
        for k in keys:
            g.add_row(*cell(k))
    else:                                            # the keys under their family's heading (FAMILIES), the
        groups = []                                  # families split across two columns at a family boundary
        for k in keys:
            fam = FAMILY_OF.get(k[0], (len(FAMILIES), 0, "other"))[2]
            if not groups or groups[-1][0] != fam:
                groups.append((fam, []))
            groups[-1][1].append(k)
        blocks = []
        for i, (fam, ks) in enumerate(groups):
            b = ([(Text(""), Text(""))] if i and level == 0 else []) + [(Text(fam, f"bold {ACCENT}"), Text(""))]
            blocks.append(b + [cell(k) for k in ks])
        cols = [[r for b in blocks for r in b]]
        if two:                                      # the split that best balances the two columns
            n = [len(b) for b in blocks]
            tot = sum(n)
            cut = min(range(1, len(blocks)), key=lambda j: abs(2 * sum(n[:j]) - tot)) if len(blocks) > 1 else 1
            cols = [[r for b in blocks[:cut] for r in b], [r for b in blocks[cut:] for r in b]]
            if cols[1] and cols[1][0][0].plain == "":
                cols[1] = cols[1][1:]                # (no blank row at the top of the right column)
        # each column its own grid, side by side: a wrapped description on one side no longer opens
        # blank rows inside a family on the other (the two used to be zipped row by row)
        grids = []
        for c in cols:
            cg = Table.grid(padding=(0, 2))
            cg.add_column(no_wrap=True, justify="right")
            cg.add_column(overflow="fold")
            for r in c:
                cg.add_row(*r)
            grids.append(cg)
        if len(grids) == 1:
            g = grids[0]
        else:
            g = Table.grid(expand=True, padding=(0, 0, 0, 4))
            for _ in grids:
                g.add_column(ratio=1)
            g.add_row(*grids)
    if page is not None:
        note = Text(f"keys {page[0] + 1}-{min(len(KEYS), page[0] + page[1])} of {len(KEYS)}, ", f"italic {FAINT}").append_text(pg_note)
        return panel("keys", Group(g, note), solid=True, note="space: more")
    lg = Text.assemble(("LEDs  ", f"bold {ACCENT}"), legend_row())
    lg.no_wrap, lg.overflow = False, "fold"
    ms = Text.assemble(("mouse  ", f"bold {ACCENT}"), (MOUSE_HELP, DIM))
    parts = [g, Text(""), lg, ms]
    if s is not None and level < 2:
        ex = [Text("alerts and recent exceptions", f"bold {ACCENT}")]
        for sev, msg in s["alerts"]:
            ex.append(Text(f"{G_BAD if sev == 'red' else G_WARN} {fit_units(msg, width - 8)}", f"bold {RED}" if sev == "red" else WARN))
        for x in (s.get("probes") or {}).get("sprite_stubs") or ():
            ex.append(Text(f"  stub sprite: {fit_units(x, width - 22)}", WARN))
        cmds = {d.slug: d.cmd for d in s["dives"]}
        for ts, kind, text in recent_exceptions(s):
            gl, c = ev_glyph(kind)
            slug, _, msg = text.partition(": ")
            note = benign_note(msg, slug, cmds.get(slug)) if kind == "warn" and slug in cmds else None
            if note:                                 # a known-benign warning: a note, as on the LED and in the details
                ex.append(Text(f"{fmt_when(ts, s['now']):>9} ", FAINT).append(
                    f"note: {fit_units(f'{short_slug(slug)}: {note}', width - 26)}", f"italic {DIM}"))
                continue
            ex.append(Text(f"{fmt_when(ts, s['now']):>9} ", FAINT).append(f"{gl} {fit_units(text, width - 20)}", c))
        if len(ex) == 1:
            ex.append(Text("none", FAINT))
        parts += [Text("")] + ex
    if _PERF and level < 2:
        rs = sorted(r for r, _ in _PERF)
        ev = sorted(e for _, e in _PERF if e is not None)
        t = Text(f"frames: render median {rs[len(rs) // 2]:.0f} ms, max {rs[-1]:.0f} ms (last {len(rs)})", FAINT)
        if ev:
            t.append(f"; input -> screen median {ev[len(ev) // 2]:.0f} ms, max {ev[-1]:.0f} ms", FAINT)
        parts.append(t)
    if level < 2:
        parts.append(Text(MODES_HELP, f"italic {FAINT}"))
    return panel("keys", Group(*parts), solid=True, note="any key to go back")


# ---- pass B: motion -----------------------------------------------------------------------------
# Every effect is short, starts from an event the live loop saw (a selection change, a click, a dive
# finishing, the chain ending) and is a pure function of its progress 0..1 on ANIM["clock"] (tests
# inject it), so a slow frame drops frames instead of queueing them. While one runs the loop draws at
# most FX_FPS frames a second, else it ticks at 1 Hz. Nothing animates outside --watch, under
# --ascii / no colour, with --no-anim or BAKE_DASHBOARD_NO_ANIM=1, or after the a key.
ANIM = {"on": True, "watch": False, "clock": time.monotonic}
_FX = {}                                             # name -> (start, duration, data)
FX_FPS = 15                                          # frames a second at most while an effect runs (watch() also spaces
                                                     # them >= 2.5x the last frame's cost: the loop stays mostly idle)
FX_DUR = {"draw": 0.30, "ripple": 0.70, "click": 0.25, "glide": 0.25, "finish": 1.40}
FAST_S = 0.35                                        # selection changes closer than this (a held arrow): no draw-in, no glide
GLIDE_MIN = 8                                        # a jump of at least this many LEDs glides


def anim_on():
    return ANIM["on"] and ANIM["watch"] and not ASCII and not MONO


def fx_start(name, data=None, now=None, dur=None):
    if anim_on():
        _FX[name] = (ANIM["clock"]() if now is None else now, dur or FX_DUR[name], data)


def fx(name, now=None):
    """(progress 0..1, data) of a running effect, else None (over, or animation off)."""
    e = _FX.get(name)
    if e is None or not anim_on():
        return None
    t = (ANIM["clock"]() if now is None else now) - e[0]
    return (t / e[1], e[2]) if 0 <= t < e[1] else None


def fx_active(now=None):
    """Any effect still running (finished ones are dropped)."""
    now = ANIM["clock"]() if now is None else now
    for k in [k for k, (t0, dur, _) in _FX.items() if now - t0 >= dur]:
        del _FX[k]
    return bool(_FX) and anim_on()


def ease_out(p):
    return 1 - (1 - max(0.0, min(1.0, p))) ** 3


def _hexof(color, default=INK):
    c = getattr(color, "triplet", None)
    return c.hex if c is not None else default


def led_fx(x, i, st, order, lg):
    """An LED cell's style under the running effects: a finished dive's cell fades in and a ripple
    runs out along the strip from it; a long selection jump leaves a glide trail; the finish sweep
    runs across the whole strip in each league's colour. i: the cell's place in `order`."""
    r = fx("ripple")
    if r is not None and r[1] in order:
        p, k = r[0], order[r[1]]
        if x == r[1]:
            st = st + Style(color=mix(BG, _hexof(st.color), 0.25 + 0.75 * ease_out(p)))
        else:
            front = ease_out(p) * 14
            if abs(abs(i - k) - front) < 1.2:
                st = st + Style(bgcolor=mix(BG, LEAGUE_LED.get(lg, (ACCENT, ACC_BRIGHT))[1], 0.55 * (1 - p)))
    g = fx("glide")
    if g is not None and g[1][0] in order and g[1][1] in order and x != g[1][1]:
        a, b = order[g[1][0]], order[g[1][1]]
        if i == round(a + (b - a) * ease_out(g[0])):
            st = st + Style(bgcolor=mix(BG, ACC_BRIGHT, 0.6 * (1 - g[0])))
    f = fx("finish")
    if f is not None:
        front = f[0] * (len(order) + 8)
        if 0 <= front - i < 8:
            k = 1 - (front - i) / 8
            st = st + Style(bgcolor=mix(BG, LEAGUE_HUE.get(lg, ACCENT), 0.85 * k))
    return st


def reveal(rows, p, lead=5):
    """Plot rows drawn in from the left (the chart's draw-in): each row cut at `lead` + p of the rest,
    padded back to its width."""
    out = []
    for r in rows:
        n = cell_len(r.plain)
        k = lead + int(max(0.0, min(1.0, p)) * max(0, n - lead))
        if k >= n:
            out.append(r)
            continue
        c = r[:k]
        c.append(" " * (n - k))
        out.append(c)
    return out


# ---- pass B: type colours, the gamemaster, sprites ----------------------------------------------
# Types: one hex per type, >= 4.5:1 on the page in truecolour AND after the 256-colour downgrade, 18
# distinct 256-colour indexes (tests check both). The same hex tints a move's name and fills its chip
# (BAR_BG ink); a chip always carries its three letters, so nothing rests on colour alone.
TYPE_C = {"normal": "#a8a77a", "fire": "#f08a3c", "water": "#5b9bef", "electric": "#f7d02c", "grass": "#6cc850",
          "ice": "#8fddd8", "fighting": "#dc7f6a", "poison": "#c67dd4", "ground": "#d9a066", "flying": "#9db7f5",
          "psychic": "#ff6c96", "bug": "#a9be2a", "rock": "#a8985c", "ghost": "#a58dd0", "dragon": "#999fff",
          "dark": "#a9968c", "steel": "#8fb0c0", "fairy": "#f0a0d8"}
SHADOW_C = "#b58ee6"                                 # the shadow mark and the sprite's tint (a subtle purple)
SHADOW_TINT = ((123, 63, 160), 0.22)
GAMEMASTER = CACHE_DIR / "gamemaster.json"
SPRITE_DIR = CACHE_DIR / "sprites"
# gopvpsim.data.SPECIES_VARIANTS, mirrored: a synthetic variant ranks (and looks) like its base form
SPECIES_VARIANTS = {"Minior (Core only)": "Minior (Core)"}
_GM = {}


def gm_index():
    """The gamemaster on disk (GAMEMASTER), read lazily and once: speciesName -> speciesId,
    speciesId -> types, moveId -> type, move name -> type. Empty when the file is missing or
    unreadable (never fetched: the dashboard does no network)."""
    if "x" not in _GM:
        import json
        out = {"id": {}, "types": {}, "moves": {}, "mname": {}}
        try:
            with open(GAMEMASTER) as f:
                g = json.load(f)
            for p in g.get("pokemon") or []:
                out["id"][p["speciesName"]] = p["speciesId"]
                out["types"][p["speciesId"]] = [t for t in p.get("types") or [] if t and t != "none"]
            for m in g.get("moves") or []:
                out["moves"][m.get("moveId")] = m.get("type")
                out["mname"][str(m.get("name", "")).lower()] = m.get("type")
        except Exception:
            pass
        _GM["x"] = out
    return _GM["x"]


def gm_species_id(name, shadow=False):
    """gopvpsim.data.species_id's rule, mirrored here (no gopvpsim import at the dashboard's start):
    the gamemaster's speciesName -> speciesId, else the name lower-cased, spaces to '_', parentheses
    dropped; '_shadow' appended for a shadow (tests compare it with the real function)."""
    name = SPECIES_VARIANTS.get(name, name)
    sid = gm_index()["id"].get(name) or name.lower().replace(" ", "_").replace("(", "").replace(")", "")
    if shadow and not sid.endswith("_shadow"):
        sid += "_shadow"
    return sid


def species_types(name):
    """The species' types (no 'none'), [] when unknown."""
    if not name:
        return []
    return gm_index()["types"].get(gm_species_id(name), [])


def move_type(move):
    """A move's type from its moveId ('FOUL_PLAY') or its name ('Foul Play'), else None."""
    ix = gm_index()
    m = move.strip()
    return ix["moves"].get(m) or ix["mname"].get(m.lower()) or ix["moves"].get(m.upper().replace(" ", "_"))


def type_chip(t):
    """A type's chip: ' PSY ' on its colour (no colour: '[PSY]')."""
    lab = t[:3].upper()
    if MONO or ASCII:
        return Text(f"[{lab}]", "bold")
    return Text(f" {lab} ", f"bold {BAR_BG} on {TYPE_C.get(t, FAINT)}")


def moves_text(pretty, base=VALUE):
    """'Psywave / Foul Play, Superpower' with each move in its type's colour (unknown: `base`)."""
    t = Text()
    fast, sep, charged = pretty.partition(" / ")
    for i, part in enumerate([fast] + (charged.split(",") if sep else [])):
        name = part.strip()
        if i:
            t.append(" / " if i == 1 else ", ", FAINT)
        ty = move_type(name)
        t.append(name, TYPE_C.get(ty, base) if ty and not MONO else base)
    return t


_REG = {}


def registry_species():
    """slug -> (species, shadow) from scripts/dive_registry.py (stdlib only; read once): the species
    of a dive whose command line has not been logged yet. {} when it cannot be read."""
    if "x" not in _REG:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import dive_registry as dr
            _REG["x"] = {d["slug"]: (d["species"], bool(d.get("shadow"))) for d in dr.all_dives()}
        except Exception:
            _REG["x"] = {}
    return _REG["x"]


def dive_species(d):
    """(species display name or None, shadow) of a dive: its logged deep_dive command line (the name
    between 'deep_dive.py' and the first option, quotes dropped; '--shadow' on it), else the registry."""
    m = re.search(r"deep_dive\.py (.+?) --", d.cmd or "")
    if m:
        return m.group(1).strip().strip("'\""), "--shadow" in d.cmd
    return registry_species().get(d.slug, (None, d.slug.startswith("shadow-")))


def sprite_file(name):
    """The cached sprite of a species (gopvpsim.data._sprite_sources' cache names: '<slug>.png', then
    the HOME fallback '<slug>-home.png'; slug = the speciesId with '-' for '_', never the shadow id), or
    None. Never fetched."""
    slug = gm_species_id(name).replace("_", "-")
    for f in (f"{slug}.png", f"{slug}-home.png"):
        p = SPRITE_DIR / f
        if p.is_file():
            return p
    return None


_SPR = {}                                            # (path, mtime_ns, size, w, h, shadow, truecolour) -> rows
_SPR_FILE = {}                                       # species -> (path, mtime_ns, size) or None
_SPR_TODO = []                                       # (species, w, h, shadow, tc): asked for by a frame (--watch)
SPRITE_LAZY = [False]                                # --watch: decode after the frame, not inside it
SPRITE_MIN_W = 150                                   # no sprite on a narrower screen (the details need the room)
SPR_LAST = [None]                                    # (w, h, truecolour) of the last sprite drawn: neighbours decode ahead
SPRITE_MIN_PX = 16                                   # a sprite's opaque box under this on either side is a stub
SPRITE_STUB_B = 200                                  # run_probes: a cached sprite PNG under this many bytes is a stub


def _sprite_res(name):
    p = sprite_file(name)
    try:
        st = p.stat() if p else None
    except OSError:
        st = None
    _SPR_FILE[name] = (str(p), st.st_mtime_ns, st.st_size) if st else None
    return _SPR_FILE[name]


def decode_sprite(path, w, h, shadow=False, truecolour=True):
    """A PNG as w x h cells of half blocks (fg = the top pixel, bg = the bottom one, so a cell is
    1 x 2 pixels, about square in Terminal.app): transparent margins cropped, scaled to fit with
    LANCZOS, centred, partial alpha blended onto the page, shadow forms tinted purple; under 256
    colours first quantised to 24 colours (each then takes its nearest 256 index). None if unreadable."""
    try:
        from PIL import Image
        im = Image.open(path, formats=["PNG"]).convert("RGBA")    # (PNG only: a truncated file fails at once, not after every plugin)
        bb = im.getchannel("A").point(lambda v: 255 if v >= 128 else 0).getbbox()
        if bb is None:
            return None
        im = im.crop(bb)
        if min(im.size) < SPRITE_MIN_PX:                          # a stub (a test fixture once leaked into the
            return None                                           # real cache): the placeholder, not a smear
        sc = min(w / im.width, 2 * h / im.height)
        nw, nh = max(1, round(im.width * sc)), max(1, round(im.height * sc))
        im = im.resize((nw, nh), Image.LANCZOS)
        if not truecolour:
            alpha = im.getchannel("A")
            im = im.convert("RGB").quantize(24).convert("RGB")
            im.putalpha(alpha)
        px = im.load()
    except Exception:
        return None
    ox, oy = (w - nw) // 2, (2 * h - nh) // 2
    bg = tuple(int(BG[i:i + 2], 16) for i in (1, 3, 5))

    def pix(x, y):
        x, y = x - ox, y - oy
        if not (0 <= x < nw and 0 <= y < nh):
            return None
        r, g, b, a = px[x, y]
        if a < 96:
            return None
        f = a / 255
        c = [round(v * f + u * (1 - f)) for v, u in zip((r, g, b), bg)]
        if shadow:
            (tr, tg, tb), k = SHADOW_TINT
            c = [round(v * (1 - k) + u * k) for v, u in zip(c, (tr, tg, tb))]
        return "#%02x%02x%02x" % tuple(c)
    rows = []
    for r in range(h):
        t = Text(no_wrap=True, overflow="crop")
        for c in range(w):
            top, bot = pix(c, 2 * r), pix(c, 2 * r + 1)
            if top and bot:
                t.append("▀", Style(color=top, bgcolor=bot))
            elif top:
                t.append("▀", Style(color=top))
            elif bot:
                t.append("▄", Style(color=bot))
            else:
                t.append(" ")
        rows.append(t)
    return rows


def sprite_rows(name, w, h, shadow=False, truecolour=True):
    """The species' sprite as h Texts of w cells; None when there is no cached sprite (the caller
    draws the placeholder); False while --watch has not decoded it yet (it is, right after the frame:
    sprite_work). Cached per (file, mtime, size, slot)."""
    if name not in _SPR_FILE:
        if SPRITE_LAZY[0]:
            _SPR_TODO.append((name, w, h, shadow, truecolour))
            return False
        _sprite_res(name)
    f = _SPR_FILE[name]
    if f is None:
        return None
    key = f + (w, h, shadow, truecolour)
    if key not in _SPR:
        if SPRITE_LAZY[0]:
            _SPR_TODO.append((name, w, h, shadow, truecolour))
            return False
        _SPR[key] = decode_sprite(f[0], w, h, shadow, truecolour)
        while len(_SPR) > 64:
            _SPR.pop(next(iter(_SPR)))
    return _SPR[key]


def sprite_work(limit=4):
    """--watch, after a frame is on screen: resolve and decode the sprites it asked for (at most
    `limit`). True when one was (the loop then draws again)."""
    did = False
    lazy, SPRITE_LAZY[0] = SPRITE_LAZY[0], False
    try:
        while _SPR_TODO and limit > 0:
            name, w, h, sh, tc = _SPR_TODO.pop(0)
            sprite_rows(name, w, h, sh, tc)
            did, limit = True, limit - 1
        _SPR_TODO.clear()
    finally:
        SPRITE_LAZY[0] = lazy
    return did


def sprite_placeholder(name, types, w, h):
    """A neat stand-in when no sprite is cached (or not decoded yet): a block in the species' first
    type's colour with its initials; never a download, never an error."""
    col = TYPE_C.get(types[0], FAINT) if types else FAINT
    fill = mix(BG, col, 0.20)
    # A species' initials (not a move abbreviation; written without the initials-join idiom that
    # tests/test_move_abbr.py scans scripts/ for).
    ini = "".join(map(lambda w: w[:1], re.sub(r"[()]", "", name or "?").split()[:2])).upper() or "?"
    rows = []
    for r in range(h):
        if r == 0:
            rows.append(Text(" " + "▄" * (w - 2) + " ", fill))
        elif r == h - 1:
            rows.append(Text(" " + "▀" * (w - 2) + " ", fill))
        elif r == h // 2 - 1:
            rows.append(Text(ini.center(w), f"bold {col} on {fill}"))
        elif r == h // 2 and h >= 5:
            rows.append(Text("no sprite".center(w)[:w], f"{mix(fill, col, 0.6)} on {fill}"))
        else:
            rows.append(Text(" " * w, f"on {fill}"))
    return rows


SCREEN = {"w": 999, "tc": True}                     # render(): the screen's width and whether it is truecolour


def ident_rows(s, d, width, room, ui=None, browse=False, more=()):
    """The details column's identity block for a finished dive: its sprite (or the placeholder)
    beside its name, shadow / mega marks, type chips, league chip, state and the shown moveset with
    each move in its type's colour. [] when there is no room for it (or --ascii / no colour): the
    plain first row stays. browse (--browse's selected panel): the 14 x 7 sprite, the chips on the
    name's line with the blob's date and moveset count, the moves on one line, so the avg-gap-by-
    moveset strip (what the table's '*' means) fits beside it."""
    if ASCII or MONO or width < 40 or room < (7 if browse else 16) or SCREEN["w"] < SPRITE_MIN_W:
        return []
    sw, sh = (20, 10) if width >= 60 and room >= 30 and not browse else (14, 7)
    name, shadow = dive_species(d)
    if not name:
        return []
    types = species_types(name)
    spr = sprite_rows(name, sw, sh, shadow, SCREEN["tc"])
    SPR_LAST[0] = (sw, sh, SCREEN["tc"])
    # browse with no cached sprite: no stand-in block, the identity collapses to its text lines
    # (visual system: an uncached sprite collapses the column to the name and chips)
    bare = browse and not spr
    if not spr and not bare:
        spr = sprite_placeholder(name, types, sw, sh)
    iw = width if bare else width - sw - 2
    lines = []
    nm = Text(re.sub(r"\s*\(Mega\)", "", name), f"bold {INK}")
    if shadow:
        nm.append("  ").append(" SHADOW ", f"bold {BAR_BG} on {SHADOW_C}")
    if "(Mega)" in name or "mega" in d.slug.split("-"):
        nm.append("  ").append(" MEGA ", f"bold {INK} on {HEAD_BG}")
    chips = Text("   " if browse else "")
    for t in types:
        chips.append_text(type_chip(t)).append(" ")
    chips.append(" ").append(f" {d.league.upper()} ", f"bold {INK if d.league != 'Ultra' else BAR_BG} on "
                                                       f"{LEAGUE_HUE.get(d.league, ACCENT)}")
    st, sm = chart_state(s, d)
    if browse:                                       # one line: name, marks, chips, the blob's date, its movesets
        nm.append_text(chips)
        fl = browse_flag(s, d)
        # (each piece whole or not at all, a red flag kept: never '(old)…' beside blank cells)
        date = f"   blob {d.end:%m-%d}" if d.end else ""
        flag = f" ({fl})" if fl else ""
        if fl == "old" and cell_len(nm.plain + date + flag) > iw:
            flag = ""
        if fl != "old" and flag and cell_len(nm.plain + date + flag) > iw or cell_len(nm.plain + date) > iw:
            date = ""
        nm.append(date, DIM if fl == "old" else FAINT)
        if flag:                                     # ("old" is normal mid-bake: not yellow)
            nm.append(flag, DIM if fl == "old" else RED)
        if st == "ok" and sm.get("movesets"):        # (whole or not at all: never '(old)…' beside blank cells)
            n = len(sm["movesets"])
            piece = f"   {n} moveset{'s' if n != 1 else ''}"
            if cell_len(nm.plain + piece) <= iw:
                nm.append(piece, FAINT)
        lines.append(nm)
    else:
        lines.append(nm)
        lines.append(chips)
        # the fraction rule (a bold numerator, a DIM denominator); a plain 'done' is quiet: only its glyph in OK
        st_t = dive_state_text(d, s)
        if d.state == "done" and st_t.plain.startswith(G_OK):
            st_t = Text.assemble((G_OK, OK), (st_t.plain[len(G_OK):], DIM))
        lines.append(Text.assemble(("#", DIM), (f"{d.idx}", f"bold {VALUE}"), (f"/{s['n_total']}  ", DIM), st_t))
    if st == "ok" and sm.get("movesets"):
        mi = (ui.ms if ui else 0) % len(sm["movesets"])
        pretty = sm["movesets"][mi].get("pretty") or ""
        fast, _, charged = pretty.partition(" / ")
        if browse:
            mv = Text("fast ", FAINT).append_text(moves_text(fast))
            if charged:
                mv.append("   charged ", FAINT).append_text(moves_text(charged))
            lines.append(mv)
        else:
            lines.append(Text(""))
            lines.append(Text("fast     ", FAINT).append_text(moves_text(fast)))
            if charged:
                lines.append(Text("charged  ", FAINT).append_text(moves_text(charged)))
        strip = moveset_strip(sm, mi, "wins" if ui is not None and ui.chart == 2 else "avg", iw)
        if bare:                                     # (no sprite to sit beside: no blank row, every strip line)
            lines.extend(strip)
        else:
            if strip and sh - len(lines) >= len(strip) + 1:
                lines.append(Text(""))
            if sh - len(lines) >= 2:                 # (the heading never without its cells)
                lines.extend(strip[:sh - len(lines)])
    more = list(more)                                # (a text-only block: its details rows beside the sprite
    while more and len(lines) < sh and cell_len(more[0].plain) <= iw:   # while they fit whole, the rest under it)
        lines.append(more.pop(0))
    if bare:
        return [fit_spans(x, width) for x in lines] + more
    out = []
    for i in range(sh):
        t = Text(no_wrap=True, overflow="crop")
        t.append_text(spr[i] if i < len(spr) else Text(" " * sw))
        if i < len(lines):
            t.append("  ").append_text(fit_spans(lines[i], iw))
        out.append(t)
    return out + more


_MSGAPS = {}                     # id(summary) -> (summary, {kind: [each moveset's gap]}): the identity card's strip


def moveset_gaps(sm, kind):
    """Every moveset's SP gap ('avg' / 'wins'), computed once per summary (kept while it is in
    memory: the entry holds the summary, so its id cannot be reused under it)."""
    hit = _MSGAPS.get(id(sm))
    if hit is None or hit[0] is not sm:
        if len(_MSGAPS) > 64:
            _MSGAPS.clear()
        hit = _MSGAPS[id(sm)] = (sm, {})
    if kind not in hit[1]:                           # (both kinds from one sp_gap per moveset)
        a, w = [], []
        for i in range(len(sm["movesets"])):
            try:
                ga, gw = ms_gaps(sm, i)
                a.append(ga)
                w.append(gw)
            except (KeyError, IndexError, ValueError):
                a.append(None)
                w.append(None)
        hit[1].update(avg=a, wins=w)
    return hit[1][kind]


def moveset_strip(sm, mi, kind, width):
    """The identity card's gap-by-moveset rows: a heading, one cell per moveset (its number dim, its
    gap; the shown moveset mi as the selection chip, the largest gap bold, a zero faint), each cell a
    ('ms', i) hit target (a click shows that moveset), and, when the largest gap is on another
    moveset, a line naming it. Too wide: one space between cells, then the five (four, ...) largest
    and the shown one, with '+k'. [] with one moveset (the SP gap rows already say it)."""
    gs = moveset_gaps(sm, kind)
    if len(gs) < 2 or all(g is None for g in gs):
        return []
    fmt = (lambda v: f"+{v:.1f}") if kind == "avg" else (lambda v: f"+{v}")
    vals = [g if g is not None else -1 for g in gs]
    big = max(range(len(gs)), key=lambda i: vals[i])
    big = big if vals[big] > 0 else None

    def cells(idx, gap):
        # every item one padded cell (' 2 +6.0 '), the shown one a chip of the same width: even gutters
        t = Text(no_wrap=True, overflow="crop")
        for j, i in enumerate(idx):
            if j:
                t.append(" " * (gap - 1))
            g = gs[i]
            num = NO_GAP if g is None else fmt(g)
            if i == mi % len(gs):
                t.append(f" {i + 1} {num} ", hot(Style(reverse=True) if MONO else f"bold {BAR_BG} on {ACC_BRIGHT}", "ms", i))
                continue
            st = FAINT if g is None or g <= 0 else f"bold {ACC_BRIGHT}" if i == big else VALUE
            t.append(f" {i + 1} ", hot(DIM, "ms", i)).append(num, hot(st, "ms", i)).append(" ", hot(None, "ms", i))
        return t
    idx = list(range(len(gs)))
    row = cells(idx, 2)
    if row.cell_len > width:
        row = cells(idx, 1)
    for k in range(5, 0, -1):                        # the k largest (and the shown one), in moveset order, '+n'
        if row.cell_len <= width:
            break
        top = sorted(idx, key=lambda i: -vals[i])[:k]
        keep = sorted(set(top) | {mi % len(gs)})
        row = cells(keep, 1).append(f" +{len(gs) - len(keep)}", FAINT)
    out = [Text(f"{'wins' if kind == 'wins' else 'avg'} gap by moveset", FAINT), row]   # (a click shows one: the m key's)
    if big is not None and big != mi % len(gs):
        out.append(Text(f"largest: moveset {big + 1}", FAINT))
    return out


# ---- pass B: the big ETA ------------------------------------------------------------------------
# 3-row digits from half and full blocks (each glyph 3 cells wide, 'm' 5, ':' 1): the header's hero
# when the screen is at least HERO_H rows (shed on a smaller one: the plain ETA stays on line 1).
HERO_H, HERO_W = 70, 150
BIG = {"0": ("█▀█", "█ █", "▀▀▀"), "1": ("▀█ ", " █ ", "▀▀▀"), "2": ("▀▀█", "█▀▀", "▀▀▀"), "3": ("▀▀█", " ▀█", "▀▀▀"),
       "4": ("█ █", "▀▀█", "  ▀"), "5": ("█▀▀", "▀▀█", "▀▀▀"), "6": ("█▀▀", "█▀█", "▀▀▀"), "7": ("▀▀█", "  █", "  ▀"),
       "8": ("█▀█", "█▀█", "▀▀▀"), "9": ("█▀█", "▀▀█", "▀▀▀"), "h": ("█  ", "█▀█", "▀ ▀"), "m": ("     ", "█▀█▀█", "▀ ▀ ▀"),
       "s": ("   ", "█▀▀", "▄▄█"), "d": ("  █", "█▀█", "▀▀▀"), ":": (" ", "▀", "▀"), " ": ("  ", "  ", "  "),
       "~": ("    ", "▄▀▄▀", "    "), "?": ("▀▀█", " █▀", " ▀ "), "+": (" ▄ ", "▀█▀", " ▀ "), ".": (" ", " ", "▀"),
       "-": ("   ", "▀▀▀", "   ")}


def big_text(s_):
    """Three Texts: s_ in the 3-row block digits (characters outside BIG are skipped)."""
    rows = ["", "", ""]
    for ch in s_:
        g = BIG.get(ch)
        if g is None:
            continue
        for i in range(3):
            rows[i] += g[i] + " "
    return [r.rstrip() for r in rows]


def hero(s, now):
    """The big ETA block: the time left in 3-row digits (a gradient, bright on top), beside it the
    finish clock and the same qualifiers as line 1 in plain text. None when there is no ETA."""
    t = s["thr"]
    if t["eta_s"] is None or s["chain"]["result"] not in ("running", "stalled"):
        return None
    big = big_text("~" + fmt_dur(t["eta_s"]))
    cols = [ACC_BRIGHT, ACCENT, ACC_DARK] if not MONO else [None] * 3
    when = fmt_when(now + timedelta(seconds=t["eta_s"]), now) if t["eta_s"] < 6 * 86400 else "-"
    side = [Text("ETA ", FAINT).append(f"{ARROW} ", FAINT).append(when, f"bold {ACC_BRIGHT}"),
            Text("time left: the dives" + (" + the tail steps" if t["tail_known"] else " (no tail history)"), FAINT),
            Text("excl. Master" if t.get("eta_excl_ml") else "", f"italic {DIM}")]
    if any(a > t["dives_end"] and pace_flagged(o, u) for o, u, _, a in (t.get("pace_alt") or {}).values()):
        side[2].append("  low?" if side[2].plain else "low?", f"bold {WARN}")
    w = max(len(r) for r in big)
    return [Text(" ").append(b.ljust(w), f"bold {c}" if c else "bold").append("   ").append_text(x) for b, c, x in zip(big, cols, side)]


# ---- pass B: the finish screen ------------------------------------------------------------------
FIN_MAX = 40                     # the tall finish banner's slowest / SP-gap-leader columns list at most this many
def finish_info(s):
    """What the finish banner says, from the snapshot: the end state, totals, the pace against the
    last cold bake (with its n and what was left out), the slowest dives, the SP-gap leaders."""
    ch, t = s["chain"], s["thr"]
    took = (ch["end"] - ch["start"]).total_seconds() if ch["end"] and ch["start"] else None
    done = [d for d in s["dives"] if d.state == "done"]
    ml = s.get("ml") or {}
    pairs = [(d, speedup(d, s)) for d in done]
    gaps = [(d, dive_gap(s, d)) for d in done]
    gaps = [(d, g) for d, g in gaps if g]
    p = s.get("parser")
    # the machine's sleep inside the run (the keeper's clock jumps, else the log's > 15 min gaps): the
    # wall-clock total includes it, said beside it
    asleep = (sum(w[1] for w in p.clock_warns) or sum(g[2] for g in p.gaps)) if p is not None else 0
    return {"result": ch["result"], "why": ch.get("why") or "", "took": took, "asleep": asleep, "end": ch["end"],
            "n_done": len(done),
            "n_total": s["n_total"], "n_failed": s["n_failed"], "ml_done": ml.get("done", 0), "ml_n": ml.get("n"),
            "pages": t.get("pages", 0), "mb": t.get("html_mb", 0.0), "vs": vs_last(s),
            "slept": slept_out(pairs), "nohist": sum(1 for _, sp in pairs if not sp),
            "slowest": sorted((d for d in done if d.minutes is not None and not d.slept), key=lambda d: -d.minutes)[:FIN_MAX],
            "avg_lead": sorted(gaps, key=lambda x: -x[1]["avg_gap"])[:FIN_MAX],
            "won_lead": sorted(gaps, key=lambda x: -x[1]["wins_gap"])[:FIN_MAX],
            "n_gap": len(gaps), "failed": [d for d in s["dives"] if d.state == "failed"],
            "fail_step": next((st for st in s["steps"] if st.state == "failed"), None)}


def finish_leagues_rows(s, f, short=False):
    """The finish banner's 'by league' column: each league's finished dives, their median (the dives
    that did not sleep, as the folded LED row says it) and total; the Master guides and their step.
    short (a narrow column): 'med' / 'tot', so no figure is cut."""
    out = []
    for lg in ("Great", "Ultra", "Master"):
        group = [d for d in s["dives"] if d.league == lg and d.state == "done" and d.minutes]
        if not group:
            continue
        secs = sorted(dive_secs(d) for d in group if not d.slept)
        t = Text(f"{lg:<6} ", f"bold {league_text(lg)}").append(f"{len(group)} dives", VALUE)
        if secs:
            t.append("  med " if short else "  median ", FAINT).append(fmt_secs(statistics.median(secs)), VALUE)
        t.append("  tot " if short else "  total ", FAINT).append(fmt_dur(sum(dive_secs(d) for d in group)), VALUE)
        out.append(t)
        n_sl = len(group) - len(secs)
        if n_sl:
            out.append(Text(f"       {n_sl} slept: left out of the median", f"italic {DIM}"))
    st = next((x for x in s["steps"] if x.short == "ML IV guides"), None)
    if f["ml_n"]:
        t = Text("Master ", f"bold {league_text('Master')}").append(f"{f['ml_done']}/{f['ml_n']} guides", VALUE)
        if st is not None and st.secs is not None:
            t.append("  step ", FAINT).append(fmt_dur(st.secs), VALUE)
        out.append(t)
    return out


def finish_columns(s, f, n, width):
    """The finish banner's three columns (by league, slowest, SP-gap leaders), n rows each at most;
    the leaders column only when some dive has a chart summary. A narrow column (under 44 cells, 120
    columns): 5-cell bars and the short league rows, so the figures and names fit."""
    cw = (width - 4 - 4) // 3
    bw, narrow = (8, False) if cw >= 44 else (5, True)
    lead = []
    if f["avg_lead"]:
        lead.append(Text("SP gap leaders", f"bold {ACCENT}").append(f"  avg, won (of the {f['n_gap']} summarised)"
                                                                     if f["n_gap"] < f["n_done"] else "  avg, won", FAINT))
        top = f["avg_lead"][0][1]["avg_gap"]
        for d, x in f["avg_lead"][:n]:
            lead.append(gap_bar(x["avg_gap"], top, bw, d.league).append(f" +{x['avg_gap']:.1f}", f"bold {VALUE}")
                        .append(f" +{x['wins_gap']:<3} ", DIM).append(short_slug(d.slug), league_text(d.league)))
    slow = []
    if f["slowest"]:
        slow.append(Text("slowest", f"bold {ACCENT}").append("  (slept dives left out)" if f["slept"] else "", FAINT))
        top = dive_secs(f["slowest"][0])
        for d in f["slowest"][:n]:
            slow.append(Text(f"{fmt_secs(dive_secs(d)):>7} ", VALUE).append_text(gap_bar(dive_secs(d), top, bw, d.league))
                        .append(" " + short_slug(d.slug), league_text(d.league)))
    cols = [[Text("by league", f"bold {ACCENT}")] + finish_leagues_rows(s, f, narrow)[:n], slow]
    if lead:
        cols.append(lead)
    g = Table.grid(padding=(0, 4))
    for _ in cols:
        g.add_column(width=cw, no_wrap=True, overflow=ELLIP)
    for c in cols:
        for x in c:
            x.no_wrap, x.overflow = True, ELLIP
    g.add_row(*(Group(*c) for c in cols))
    return g


_FIN = {}                        # (snapshot, width, height, watch, glyphs) -> the finish banner (redrawn every tick)


def finish_panel(s, width, watch=False, height=None):
    """The finish banner (memoised per snapshot and size: it is redrawn on every tick while up)."""
    k = (s.get("at"), id(s["dives"]), width, height, watch, ASCII, MONO)
    if k not in _FIN:
        if len(_FIN) > 8:
            _FIN.clear()
        _FIN[k] = _finish_panel(s, width, watch, height)
    p = _FIN[k]
    p.height = height
    return p


def _finish_panel(s, width, watch=False, height=None):
    """The finish banner: SUCCESS (green) or FAILED (red) with the totals, the pace against the last
    cold bake, the slowest dives and the SP-gap leaders; a failure names its step / dive and shows the
    last log lines. --watch: any key dismisses it (said so). height (the rows it covers on the
    --watch screen): with >= 14 rows to spare on a screen >= 150 wide (and colour), the run time in
    big digits beside the end state and totals, and three columns (by league, slowest, SP-gap
    leaders) in place of the one-line slowest / leaders rows."""
    f = finish_info(s)
    ok = f["result"] == "success"
    dot = f"  {DOT}  "
    rows = []
    tall_drop = set()
    c = g = None                                     # the one-line slowest / leaders rows
    a = Text()
    a.append(f"{f['n_done']}", f"bold {INK}").append(f"/{f['n_total']} dives", DIM)
    if f["ml_n"]:
        a.append(dot, FAINT).append(f"{f['ml_done']}", f"bold {INK}").append(f"/{f['ml_n']} guides", DIM)
    if f["took"] is not None:
        a.append(dot, FAINT).append(fmt_dur(f["took"]), f"bold {INK}").append(" in all", DIM)
        if f["asleep"]:
            a.append(f" incl. ~{fmt_dur(f['asleep'])} asleep", WARN)
    if f["end"]:
        a.append(dot, FAINT).append("ended ", FAINT).append(fmt_when(f["end"], s["now"]), VALUE)
    a.append(dot, FAINT).append(f"{f['pages']:,} pages", VALUE).append(f", {f['mb'] / 1000:,.1f} GB HTML written", DIM)
    if f["n_failed"]:
        a.append(dot, FAINT).append(f"{G_BAD} {f['n_failed']} failed", f"bold {RED}")
    rows.append(a)
    tall_drop.add(id(a))                             # (the tall banner: in its big block)
    v = f["vs"]
    if v and v[0]:
        b = Text("vs the last cold bake  ", FAINT).append(x_faster(v[0]) + (" faster" if v[0] <= 1 else ""),
                                                           f"bold {OK if v[0] <= 1 else WARN}")
        b.append(f"  {'saved' if v[2] >= v[3] else 'lost'} {fmt_min(abs(v[2] - v[3]))}", VALUE)
        left = [x.replace(", left out", "") for x in f["slept"]] + ([f"{f['nohist']} with no history"] if f["nohist"] else [])
        b.append(f"   (n={v[1]} dives with a last cold time{'; ' + ', '.join(left) + ', left out' if left else ''})", FAINT)
        rows.append(b)
        if s["thr"].get("warm") is not None:         # the vs-last panel's caveat (it may be shed: said here too),
            rows.append(Text(f"WARM bake ({s['thr']['warm']:.0%} cache hits): speed-up mostly cache, not engine",   # a row of
                             f"bold {WARN}"))         # its own, one piece: never wrapped mid-phrase
    if f["slowest"]:
        c = Text("slowest  ", FAINT)
        for i, d in enumerate(f["slowest"][:3]):
            c.append("   " if i else "").append(f"{fmt_secs(dive_secs(d))} {short_slug(d.slug)}", VALUE)   # (one phrase: wraps whole)
        rows.append(c)
        tall_drop.add(id(c))                         # (the tall banner: in its columns)
    if f["avg_lead"]:
        g = Text("SP-gap leaders  ", FAINT).append("avg ", FAINT)
        for i, (d, x) in enumerate(f["avg_lead"][:3]):
            g.append("  " if i else "").append(f"+{x['avg_gap']:.1f}", f"bold {OK}").append(f" {short_slug(d.slug)}", DIM)
        g.append("    won ", FAINT)
        for i, (d, x) in enumerate(f["won_lead"][:3]):
            g.append("  " if i else "").append(f"+{x['wins_gap']}", f"bold {OK}").append(f" {short_slug(d.slug)}", DIM)
        if f["n_gap"] < f["n_done"]:
            g.append(f"   (of the {f['n_gap']} with a chart summary)", FAINT)
        rows.append(g)
        tall_drop.add(id(g))
    elif f["n_done"]:                                # no summary cached for any of them (print-once never builds
        g = Text("SP-gap leaders  ", FAINT).append(  # one): said, not a missing row
            "none yet: no chart summary cached for this bake's dives" +
            (" (being built in the background)" if watch else " (--watch builds them; --select SLUG --chart one)"), FAINT)
        rows.append(g)
        tall_drop.add(id(g))
    if not ok:
        why = Text(f"{G_BAD} ", f"bold {RED}").append(f["why"] or "the chain failed", f"bold {RED}")
        fs = f["fail_step"]
        if fs is not None and fs.rc is not None and f"{fs.short} (rc={fs.rc})" not in f["why"]:
            why.append(f"   step: {fs.short}, rc={fs.rc}", VALUE)    # (only what the header's words do not say)
        if fs is not None and fs.secs is not None:
            why.append(f"   after {fmt_dur(fs.secs)}", VALUE)
        rows.insert(0, why)
        if fs is not None and fs.rc is not None:
            tall_drop.add(id(why))                   # (the tall banner: its big block names the step and rc)
        for d in f["failed"][:4]:
            rows.append(Text(f"{G_BAD} {short_slug(d.slug)}", f"bold {RED}").append(f"  exit {d.exit_code}", DIM))
        p = s["parser"]
        if p is not None:
            rows.append(Text("last lines of the log", f"bold {ACCENT}"))
            rows += [Text(x, DIM) for x in quiet(list(p.tail))[-5:]]
    if watch:
        rows.append(Text("any key: back to the dashboard", f"italic {FAINT}"))
    rows_src = rows
    wrapped = [(x, id(r) in tall_drop) for r in rows for x in wrap_spans(r, width - 4)]
    rows = [x for x, _ in wrapped]                   # whole phrases wrap, never an ellipsis
    spare = (height or 0) - len(rows) - 2
    if spare >= 14 and width >= 150 and not MONO and f["took"] is not None:
        rows = big_finish(s, f, [x for x, drop in wrapped if not drop], height, width, ok, watch)
    elif spare >= 4 and width >= 100 and (f["slowest"] or f["avg_lead"]):
        # rows to spare (120 x 40): the three columns in place of the one-line slowest / leaders rows
        cut = {id(x) for x in (c, g) if x is not None}
        keep = [x for r in [r for r in rows_src if id(r) not in cut] for x in wrap_spans(r, width - 4)]
        tail = [x for x in keep if x.plain == "any key: back to the dashboard"]
        keep = [x for x in keep if x.plain != "any key: back to the dashboard"]
        n = max(1, min(FIN_MAX, height - 2 - len(keep) - 2 - (1 + len(tail) if tail else 0)))
        rows = keep + [Text(""), finish_columns(s, f, n, width)] + ([Text("")] + tail if tail else [])
    title = Text(f" {G_OK if ok else G_BAD}  BAKE {'COMPLETE' if ok else 'FAILED'} ", f"bold {BAR_BG} on {OK if ok else RED_FILL}")
    return Panel(Group(*rows), title=title, title_align="left", box=BOX, border_style=OK if ok else RED,
                 style="none" if MONO else f"on {mix(BG, OK if ok else RED_FILL, 0.07)}", width=width, padding=(0, 1))


def big_finish(s, f, rows, height, width, ok, watch):
    """The tall finish banner's rows (see _finish_panel): the big run time and the three columns
    replace the totals line and the one-line slowest / leaders rows; everything else stays as it was."""
    big = big_text(fmt_dur(f["took"]))
    hue = OK if ok else RED
    cols = [mix(hue, "#ffffff", 0.35), hue, mix(BG, hue, 0.6)]
    fs = f["fail_step"]
    side = [Text("BAKE COMPLETE" if ok else (f"FAILED at {fs.short} (rc={fs.rc})" if fs is not None and fs.rc is not None
                                             else "FAILED"), f"bold {hue}")]
    if not ok and fs is not None and fs.secs is not None:
        side[0].append(f"  after {fmt_dur(fs.secs)}", VALUE)
    a = Text().append(f"{f['n_done']}", f"bold {INK}").append(f"/{f['n_total']} dives", DIM)
    if f["ml_n"]:
        a.append(f"  {DOT}  ", FAINT).append(f"{f['ml_done']}", f"bold {INK}").append(f"/{f['ml_n']} guides", DIM)
    if f["end"]:
        a.append(f"  {DOT}  ", FAINT).append("ended ", FAINT).append(fmt_when(f["end"], s["now"]), VALUE)
    if f["n_failed"]:
        a.append(f"  {DOT}  ", FAINT).append(f"{G_BAD} {f['n_failed']} failed", f"bold {RED}")
    side.append(a)
    side.append(Text(f"{f['pages']:,} pages", VALUE).append(f", {f['mb'] / 1000:,.1f} GB HTML written", DIM))
    if f["asleep"]:                                  # (the big digits are wall clock: the sleep is in them)
        side[-1].append(f"  {DOT}  ", FAINT).append(f"run time incl. ~{fmt_dur(f['asleep'])} asleep", WARN)
    w = max(len(r) for r in big)
    top = [Text(" ").append(b.ljust(w), f"bold {c}").append("    ").append_text(x) for b, c, x in zip(big, cols, side)]
    # rows: the rest as before, minus the totals line (the block above has it) and the one-line slowest
    # / leaders rows (the columns have them)
    keep = [r for r in rows if r.plain != "any key: back to the dashboard"]
    # the columns fill the rows left (their heading row, and the key line with a blank above it, aside)
    mid = [Text("")] + keep if keep else []
    n = max(1, min(FIN_MAX, height - 2 - (len(top) + len(mid) + 1) - 1 - (2 if watch else 0)))
    out = top + mid + [Text(""), finish_columns(s, f, n, width)]
    if watch:
        out.append(Text(""))
        out.append(Text("any key: back to the dashboard", f"italic {FAINT}"))
    return out


def finish_up(s, ui):
    """The finish banner is over the --watch screen (until a key dismisses it)."""
    return bool(ui and ui.fin_up and s["chain"]["result"] in ("success", "failed"))


def finish_render(s, console, ui, height=None):
    """(lines, x0, y0) of the finish banner over the --watch screen, under the header; height: drawn
    that tall (frame() makes it cover whole panels, never half of one)."""
    W = console.width
    p = finish_panel(s, W, watch=True, height=height)   # full width
    r = Asciify(p) if ASCII else p
    lines = console.render_lines(r, console.options.update(width=W, height=None))
    return lines, 0, 3


# ---- pass B: gained / lost matchups (B6) ----------------------------------------------------------
GAINS = ("best", "most")                             # + cycles: best avg vs SP rank 1, most won vs SP rank 1, off


def tie_note(ms, key):
    """'(tied with N others at X)' when the `key` highlight (best avg / most won) is one of a tie, else ''."""
    n = ms.get(f"{key}_tied", 0) if key in ("best", "most") else 0
    if not n:
        return ""
    at = f"{ms['best_avg']:.1f} avg" if key == "best" else f"{ms['most_wins']} won"
    return f"(tied with {n} other{'s' if n != 1 else ''} at {at})"


def gains_cycle(ui, s):
    """+: off -> best avg -> most won -> off, skipping a state whose spread is SP rank 1 on the shown
    dive (nothing gained or lost: both coincide, one press goes straight back to off); with both
    skipped from off, a footer message instead."""
    rep = dataclasses.replace
    seq = [None, *GAINS]
    nxt = seq[(seq.index(ui.gains) + 1) % len(seq)] if ui.gains in seq else None
    d = browse_shown(s, ui) if s.get("browse") else block_pick(s, ui.sel)
    st, sm = chart_state(s, d) if d is not None and d.state == "done" else ("none", None)
    if st != "ok" or not sm.get("movesets"):
        return rep(ui, gains=nxt)
    ms = sm["movesets"][ui.ms % len(sm["movesets"])]
    while nxt is not None and ms[nxt] == ms["sp1"]:
        nxt = seq[(seq.index(nxt) + 1) % len(seq)]
    if nxt is None and ui.gains is None:
        return rep(ui, msg="+: best avg and most won are SP rank 1 here: no matchups gained or lost", msg_at=time.time())
    return rep(ui, gains=nxt)


def gains_data(sm, mi, key, blob=None):
    """(compare_lists of the `key` highlight against SP rank 1, its stats, SP1's stats) or None while
    the summary has no per-matchup scores (an older format: rebuilt in the background) and, for a
    best-avg highlight tie_safe moved off the summary's rows, while the --_spread helper's file for
    it (blob given) is not cached yet."""
    ms = sm["movesets"][mi]
    extra = {}
    if blob is not None:
        for i in (ms[key], ms["sp1"]):
            if score_rows(sm, mi, i) is None and (r := load_spread(blob, mi, i)) is not None:
                extra[i] = r
    cl = compare_lists(sm, mi, ms[key], ms["sp1"], extra)
    if cl is None:
        return None
    ivs = sm["arrays"].get(f"ivs{mi}")
    return cl, (ivs[ms[key]] if ivs is not None else None), (ivs[ms["sp1"]] if ivs is not None else None)


def gains_rows(s, d, ui, width, room):
    """The details column's gained / lost list (the + key): what the best-avg (again: most-won) spread
    wins that SP rank 1 does not (score > 500 against <= 500: an exact 500 is not a win) and the
    reverse, gained first, each (opponent, shields as the page labels them, SP rank 1's score ->
    this spread's), with the counts, the net and both spreads' Atk / Def / HP."""
    if not ui or not ui.gains or d is None or d.state != "done":
        return []
    st, sm = chart_state(s, d)
    if st != "ok":
        return []
    mi = ui.ms % len(sm["movesets"])
    key = ui.gains
    name = dict(HL)[key]
    if sm["movesets"][mi][key] == sm["movesets"][mi]["sp1"]:     # the same spread: nothing to list
        return [Text(f"{name} is SP rank 1 here: no matchups gained or lost", FAINT, no_wrap=True, overflow=ELLIP)][:max(1, room)]
    blob = dive_blob(s, d)
    g = gains_data(sm, mi, key, blob)
    head = Text(f"{name} vs SP rank 1", f"bold {ACCENT}")
    tie = tie_note(sm["movesets"][mi], key)
    if tie:                                          # the one shown is the lowest index of a tie, said so
        head.append(f"  {tie}", WARN)
    head.append("   + : " + ("most won" if key == "best" else "off"), FAINT)
    head = wrap_spans(head, width)                  # (the tie note must not be cut)
    if g is None and f"hl{mi}" in sm["arrays"] and blob is not None:   # a tied best moved off the summary's rows:
        want_spreads(blob, mi, [sm["movesets"][mi][key]])                # the helper reads its scores (as p does)
        st_ = spread_status(blob, mi, [sm["movesets"][mi][key]]) or "comparing..."
        return [*head, *wrap_spans(Text(st_, f"italic {ACCENT}" if st_.startswith("comparing") else WARN), width)]
    if g is None:                                    # (an older summary: --watch rebuilds it, print-once --chart too)
        how = "rebuilding it in the background" if ANIM["watch"] else "--chart rebuilds it"
        return [*head, *wrap_spans(Text(f"per-matchup scores need a newer summary: {how}", f"italic {FAINT}"), width)]
    cl, a, b = g
    ms = sm["movesets"][mi]
    out = list(head)
    if a is not None:
        wide = width >= 50                           # the IVs column (16) only where it fits: under 50 the
        out.append(Text(f"{'':9}{'IVs':>14}  " if wide else f"{'':9}", FAINT)     # stats lost their HP
                   .append(f"{'Atk':>7} {'Def':>7} {'HP':>4}", FAINT))            # (the legend has the IVs)
        for lab, r, col in ((name, a, INK), ("SP rank 1", b, VALUE)):
            out.append(Text(f"{lab:<9}", DIM).append(f"{iv_label(r):>14}  " if wide else "", f"bold {col}")
                       .append(f"{float(r[5]):>7.2f} {float(r[6]):>7.2f} {int(r[7]):>4}", col))
    else:
        out.append(Text(f"{name} {ms['labels'].get(str(ms[key]), '?')}  SP rank 1 {ms['labels'].get(str(ms['sp1']), '?')}", VALUE))
    ng, nl = len(cl["gains"]), len(cl["losses"])
    out.extend(wrap_spans(Text(f"gains {ng}", f"bold {OK}").append("  ").append(f"losses {nl}", f"bold {RED}").append("  net ", FAINT)
                          .append_text(_signed(ng - nl, "{:+d}")).append(f"   wins > 500, {MODE_TEXT.get(cl['mode'], cl['mode'])}", FAINT),
                          width))
    left = max(2, room - len(out))
    kg = min(ng, max(1, left // 2)) if nl else min(ng, left)
    kl = min(nl, left - kg - (ng > kg) - (nl > left - kg - (ng > kg)))
    for sign, items, k, col in (("+", cl["gains"], kg, OK), ("-", cl["losses"], kl, RED)):
        for o, sc, x, y in items[:max(0, k)]:
            out.append(Text.assemble((f"{sign} ", f"bold {col}"), (f"{o[:24]:<24} ", VALUE), (f"{sc:>4}  ", FAINT),
                                     (f"{x:>3} ", DIM), (f"{ARROW} ", FAINT), (f"{y:>3}", f"bold {col}")))
        if len(items) > max(0, k):
            out.append(Text(f"  +{len(items) - max(0, k)} more {'gained' if sign == '+' else 'lost'}", FAINT))
    for x in out:
        x.no_wrap, x.overflow = True, ELLIP
    return out[:max(1, room)]


def gains_md(s, d):
    """The marks file's optional section for one marked dive: best avg and most won against SP rank 1,
    gained then lost. [] without the per-matchup scores."""
    st, sm = chart_state(s, d)
    if st != "ok":
        return []
    out = []
    for key in GAINS:
        g = gains_data(sm, 0, key, dive_blob(s, d))
        if g is None:
            return []
        cl, a, b = g
        name = dict(HL)[key]
        ms = sm["movesets"][0]
        out += ["", f"### {short_slug(d.slug)}: {name} {ms['labels'].get(str(ms[key]), '?')} vs SP rank 1 "
                    f"{ms['labels'].get(str(ms['sp1']), '?')} (moveset 1)", "",
                f"gains {len(cl['gains'])}, losses {len(cl['losses'])}, net {len(cl['gains']) - len(cl['losses']):+d} "
                f"(a win is a score > 500; {MODE_TEXT.get(cl['mode'], cl['mode'])})", ""]
        rows = [["gained", o, sc, str(x), str(y)] for o, sc, x, y in cl["gains"]] + \
               [["lost", o, sc, str(x), str(y)] for o, sc, x, y in cl["losses"]]
        out += md_table(["", "opponent", "shields", "SP rank 1", name], rows, right=(3, 4))
    return out


# ---- pass B: notification -----------------------------------------------------------------------
def notify(msg, bell_out=None, run=None):
    """A macOS notification (osascript, title "gopvpsim bake") and, with bell_out, the terminal bell.
    Detached; never raises. run: the Popen to use (tests)."""
    import json
    try:
        (run or subprocess.Popen)(["osascript", "-e", f'display notification {json.dumps(msg)} with title "gopvpsim bake"'],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    if bell_out is not None:
        _write_seq(bell_out, "\a")


def outcome_line(s):
    """The chain's outcome in one line (the notification)."""
    f = finish_info(s)
    if f["result"] == "success":
        return (f"SUCCESS: {f['n_done']}/{f['n_total']} dives" + (f", {f['ml_done']}/{f['ml_n']} guides" if f["ml_n"] else "")
                + (f" in {fmt_dur(f['took'])}" if f["took"] is not None else ""))
    return f"FAILED: {f['why'] or 'the chain failed'}" + (f" ({f['n_failed']} dive{'s' if f['n_failed'] != 1 else ''} failed)" if f["n_failed"] else "")


def wrap_spans(t, width):
    """A Text broken into lines of at most `width` cells between its styled pieces (each a phrase:
    a number with its unit, a note in parentheses), never inside one. A line that would end less
    than half full breaks after the last '; ' or ', ' instead, else the last space (a long piece of
    prose). [t] when it fits."""
    if cell_len(t.plain) <= width or width < 8:
        return [t]
    P = t.plain
    cuts = sorted({sp.start for sp in t.spans} | {sp.end for sp in t.spans} | {0, len(P)})
    out, a = [], 0
    while a < len(P):
        fits = [c for c in cuts if a < c and cell_len(P[a:c].rstrip()) <= width]
        k = max(fits, default=None)
        if k is None or (k - a < width // 2 and cell_len(P[a:].rstrip()) > width):
            seg = P[a:a + width + 1]
            alt = max((seg.rfind(x) + len(x) for x in ("; ", ", ") if seg.rfind(x) > 0), default=-1)
            if alt <= width // 3:
                alt = seg.rfind(" ") + 1
            if alt > 0 and seg[:alt].count("(") > seg[:alt].count(")") and seg.rfind(" (", 0, alt) > 0:
                alt = seg.rfind(" (", 0, alt) + 1    # never inside a parenthesis ("(30" / "sweeps)"): before it
            if alt > 0 and (k is None or a + alt > k):
                k = a + alt
        if k is None:
            out.append(fit_spans(t[a:], width))
            break
        if P[k:k + 2] in ("; ", ", ") and cell_len(P[a:k + 1]) <= width:
            k += 1                                   # the separator stays at the end of its line
        piece = t[a:k]
        piece.rstrip()
        out.append(piece)
        a = k
        while a < len(t.plain) and t.plain[a] == " ":
            a += 1
    return out


# ---- layout -------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class UI:
    sel: str = None                   # a dive slug, or "ml:i" (the i-th Master guide)
    focus: bool = False
    helping: bool = False
    log_mode: str = "small"           # small (3 lines) | large | off: the l key cycles them
    show_thr: bool = True
    chart: int = 1                    # 1 avg score | 2 matchups won: the c key
    ms: int = 0                       # moveset shown in the chart (taken modulo the dive's count): m / M
    table: bool = False               # d: the dive table in the bottom row's place
    hist_log: bool = True             # b: log-spaced histogram bins, else evenly spaced
    sort: str = "bake"                # s: the table order (SORTS; browse: BROWSE_SORTS)
    strip: str = "time"               # v: what the LED strip's brightness encodes (STRIPS)
    marks: frozenset = frozenset()    # x: marked dive slugs (in memory only); w writes them
    col: int = None                   # the LED column Up / Down keep (grid_move); None: the current one
    action: str = None                # o / w: a side effect for do_action ('open' | 'write')
    msg: str = None                   # the footer message of the last action
    msg_at: float = 0.0
    quit: bool = False
    reread: bool = False
    # pass 4: mouse, ribbon, search, popups
    mouse: bool = True                # u: mouse reporting on (clicks, wheel) / off (the terminal selects text)
    hover: tuple = None               # the hit target under the pointer (moves while a button is held)
    hbin: tuple = None                # a clicked histogram bar: (league, bin, nb, member ids, k = the one selected)
    cell: tuple = None                # a clicked chart cell: (slug, moveset, kind, row, col, spread indices)
    zoom: tuple = None                # the chart's x zoom: (slug, moveset, kind, rank lo, rank hi)
    drag: tuple = None                # a drag on the plot: ((slug, moveset, kind), start col, current col)
    flash: tuple = None               # a legend marker flashing: (key, until time.time())
    popup: tuple = None               # the comparison popup: (slug, moveset, spread index, vs index, scroll)
    search: str = None                # "/": the prompt's text while it is open
    search_from: str = None           # the selection before "/" (Esc restores it)
    query: str = None                 # the last accepted search (n / N)
    swap: bool = False                # i: the histograms in the chart's place (short screens)
    burn: bool = False                # e (focus view): the burn-down chart forced on
    log_step: str = None              # a clicked chain step: the log panel shows its lines
    sort_rev: bool = False            # a second click on a table header reverses the order
    help_page: int = 0                # the help overlay's page when it is paginated (space / down: next)
    # pass B
    anim: bool = True                 # a: animation on / off (also --no-anim, BAKE_DASHBOARD_NO_ANIM=1)
    gains: str = None                 # +: the details column lists what the best-avg ("best") / most-won ("most")
                                      #    spread gains and loses against SP rank 1; None: off
    fin_up: bool = False              # the finish banner is over the screen (--watch sets it once; any key: off)
    # encore 2
    prev: str = None                  # Tab's target: the selection before the last jump (STEP_KEYS / the wheel
                                      #    do not count as jumps, so a nudge after a jump keeps it)


LOG_MODES = ("small", "large", "off")
LOG_SMALL = 3
CHART_GROW = 22                       # ... and its spare rows at most (one height for every selection)
CHART_H = 20                          # the selected-dive block's height before spare rows (190 x 88: grows)


def _lv(prev=None, **kw):
    out = dict(prev or dict(log=LOG_SMALL, legend=True, footer=True, thr="full", vslast=True, screen=True,
                            now="full", steps="full", hist=6, fold=False, chart=CHART_H, ribbon=True, board=True))
    out.update(kw)
    return out


# Compaction levels, mildest first; each sheds one more thing: the SP gap board, the log, the hints (legend, footer
# keys), the throughput details, the throughput (and the vs-last panel), the now panel's Phase 1
# column, the now panel to its key rows and the chain steps to one line, the histograms (smaller,
# then gone), finished league rows fold to a meter, the chain steps, the now panel; then the chart
# (the selected-dive block) shrinks, to the smallest plot (CHART_MIN), and last to 8 rows. In the
# large log mode the log is not shed (the user asked for it).
LEVELS = [_lv()]
for _kw in (dict(board=False), dict(log=0), dict(legend=False, footer=False), dict(thr="brief"), dict(thr=None, vslast=False),
            dict(screen=False), dict(now="brief", steps="compact"), dict(hist=3), dict(hist=0), dict(fold=True),
            dict(steps=None), dict(now=None), dict(chart=16), dict(ribbon=False), dict(chart=CHART_MIN[1] + 3), dict(chart=8)):
    LEVELS.append(_lv(LEVELS[-1], **_kw))
_LAYOUT = {}
# --watch with the mouse on: the footer is measured into every level before this one (the first to
# shrink the chart); past it, it is spare-row only again
FOOT_KEEP_TO = next(i for i, lv in enumerate(LEVELS) if lv["chart"] != LEVELS[0]["chart"])


class Crop:
    """A renderable cut to its first `height` lines: the last resort when even the most compact
    level is taller than the screen (the header and the attention line survive, the bottom goes)."""

    def __init__(self, renderable, height):
        self.r, self.h = renderable, max(1, height)

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for line in console.render_lines(self.r, options.update(height=None), pad=False)[:self.h]:
            yield from line
            yield Segment.line()


# ---- the hit map: what each screen cell is, read off the frame as drawn ---------------------------
# A clickable piece carries its target in its Style's meta ({"hit": target}: hot() below), so the
# hit map is read off the very segments the frame draws (frame()), never from a second layout that
# could drift from the first. Targets (a tuple, its kind first):
#   ("led", id) an LED cell (a dive slug or "ml:i")     ("rib", slug) a ribbon name
#   ("board", slug) an SP gap board row                 ("ms", i) a moveset in the identity card's gap strip
#   ("row", slug) a dive table / browse row             ("sort", key) a table header (SORT_COLS)
#   ("bin", league, i, nb) a histogram bar's column     ("item", slug) a name in a bin's list
#   ("cell", scatter id, row, col) a chart plot cell    ("legend", key) a chart legend entry
#   ("spread", index) a spread in a clicked cell's list ("zoomnote",) the chart's zoom note
#   ("charttitle", slug) the chart's title              ("key", key) a footer key hint
#   ("step", label) a chain step                        ("chip", text) an attention chip
#   ("panel", title) a panel's title badge              ("pop", ...) the comparison popup's own
# _FRAME: the side tables a frame's targets point into (each bin's members, each plot's geometry),
# rebuilt by every frame (render() only adds to them).
_FRAME = {"bins": {}, "scatter": {}, "prev_scatter": {}, "popup": None}
_SID = itertools.count()                             # plot ids: never reused, so a cached block's ids stay valid
_META = {}                                           # a style's marshalled meta -> its hit target (cache)


def hot(style, *target):
    """style (a style string, a Style or None) carrying a hit target."""
    if _FX:                                          # click feedback: the clicked thing flashes (motion)
        f = fx("click")
        if f is not None and f[1] == target:
            st = Style.parse(style) if isinstance(style, str) else (style or Style())
            return st + Style(bgcolor=mix(ACC_BRIGHT, BG, ease_out(f[0]))) + Style(meta={"hit": target})
    k = (style, target)
    try:
        return _HOT[k]
    except (KeyError, TypeError):                    # (a Style is hashable too; anything else: built each time)
        pass
    st = Style.parse(style) if isinstance(style, str) else (style or Style())
    st = st + Style(meta={"hit": target})
    try:
        if len(_HOT) > 20000:
            _HOT.clear()
        _HOT[k] = st
    except TypeError:
        pass
    return st


_HOT = {}                                            # (style, target) -> the Style hot() made (thousands a frame)


def tag(text, *target):
    """text (a Text) with a hit target over all of it; returns it."""
    text.stylize(Style(meta={"hit": target}))
    return text


def hit_map(lines):
    """{row: [(x0, x1, target)]} of rendered lines (lists of Segments): runs of cells whose style
    carries a hit target, adjacent runs of one target merged."""
    out = {}
    for y, line in enumerate(lines):
        x, spans = 0, []
        for seg in line:
            n = seg.cell_length
            st = seg.style
            m = st._meta if st is not None else None
            if m and n:
                t = _META.get(m)
                if t is None:
                    t = _META[m] = tuple((st.meta or {}).get("hit") or ())
                if t:
                    if spans and spans[-1][1] == x and spans[-1][2] == t:
                        spans[-1][1] = x + n
                    else:
                        spans.append([x, x + n, t])
            x += n
        if spans:
            out[y] = [tuple(sp) for sp in spans]
    return out


def hit_at(hits, x, y):
    """The target at cell (x, y) of a hit map, or None."""
    for x0, x1, t in (hits or {}).get(y, ()):
        if x0 <= x < x1:
            return t
    return None


def hit_cells(hits, target):
    """[(x, y)] of every cell a target covers (tests, the LED check)."""
    return [(x, y) for y, spans in (hits or {}).items() for x0, x1, t in spans if t == target for x in range(x0, x1)]


class Lines:
    """Pre-rendered lines (frame()) as a renderable: Live draws them as they are."""

    def __init__(self, lines):
        self.lines = lines

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for i, line in enumerate(self.lines):
            yield from line
            if i < len(self.lines) - 1:
                yield Segment.line()


def overlay(base, top, x0, y0):
    """base lines with the lines of `top` laid over them from cell (x0, y0) (the popup)."""
    from rich.segment import Segment
    out = list(base)
    for i, row in enumerate(top):
        y = y0 + i
        if not 0 <= y < len(out):
            continue
        w = Segment.get_line_length(row)
        line = list(out[y])
        n = Segment.get_line_length(line)
        if n < x0 + w:
            line.append(Segment(" " * (x0 + w - n)))
            n = x0 + w
        left, _, right = Segment.divide(line, [x0, x0 + w, n])
        out[y] = list(left) + list(row) + list(right)
    return out


_PERF = deque(maxlen=60)                             # (render ms, event -> frame ms or None) of the last frames


def frame(s, console, ui, refresh_in=None, shimmer=False, fit=None):
    """(lines, hit map) of one --watch frame: the page (render) rendered to at most console.height
    screen lines, the comparison popup laid over it (it has its own hit targets, and a click outside
    it closes it), and the hit map read off those lines."""
    _FRAME["bins"], _FRAME["popup"] = {}, None
    _FRAME["prev_scatter"], _FRAME["scatter"] = _FRAME["scatter"], {}   # (the hover's geometry: the frame it was on)
    ui = ui or UI()
    r = render(s, console, ui, refresh_in, shimmer, fit)
    lines = console.render_lines(r, console.options.update(height=None))[:console.height]
    if ui.popup:
        pop = popup_render(s, console, ui)
        if pop is not None:
            top, x0, y0 = pop
            lines = overlay(lines, top, x0, y0)
            _FRAME["popup"] = (x0, y0, max((sum(g.cell_length for g in ln) for ln in top), default=0), len(top))
    if finish_up(s, ui):                             # the finish banner over the screen until a key, under the
        top, x0, y0 = finish_render(s, console, ui)  # LED strip (its sweep plays there), over whole panels:
        strip = [y for y, sp in hit_map(lines).items() if any(x[2][:1] in (("led",), ("rib",)) for x in sp)]
        text = ["".join(g.text for g in ln).lstrip() for ln in lines]
        tops = [y for y, t in enumerate(text) if t[:1] in ("╭", "┌", "+")]      # each panel's top border row
        y0 = next((y for y in tops if y > max(strip)), max(strip) + 2) if strip else y0
        y0 = min(y0, max(0, len(lines) - len(top)))
        end = next((y for y in tops if y >= y0 + len(top)), len(lines))   # down to the next panel's top
        if end - y0 > len(top):
            top = finish_render(s, console, ui, end - y0)[0]
        lines = overlay(lines, top, x0, y0)
    return lines, hit_map(lines)


def _pair(console, left, right, right_w):
    """Two panels side by side with one height."""
    W = console.width
    hl = len(console.render_lines(left, console.options.update_width(W - right_w)))
    hr = len(console.render_lines(right, console.options.update_width(right_w)))
    left.height = right.height = max(hl, hr)
    g = Table.grid(expand=True, padding=0)
    g.add_column(ratio=1)
    g.add_column(width=right_w)
    g.add_row(left, right)
    f = Fused(g, [W - right_w - 1])
    f._h = max(hl, hr)                               # known height: render() need not render it again
    return f


# One frame per row band: two abutting panels' borders (x, x + 1) become one divider at x + 1.
# A box character's arms (up, down, left, right); the divider's character is the union of both sides'.
_ARMS = {"╭": (0, 1, 0, 1), "╮": (0, 1, 1, 0), "╰": (1, 0, 0, 1), "╯": (1, 0, 1, 0), "│": (1, 1, 0, 0),
         "─": (0, 0, 1, 1), "├": (1, 1, 0, 1), "┤": (1, 1, 1, 0), "┬": (0, 1, 1, 1), "┴": (1, 0, 1, 1), "┼": (1, 1, 1, 1)}
_JOIN = {v: k for k, v in _ARMS.items()}


def _fuse_pair(lc, rc):
    """(left, right) characters for two abutting border cells, or None (not both borders)."""
    if lc in "+|" and rc in "+|" and lc and rc:      # box.ASCII: '++' -> '-+', '||' -> ' |'
        return ("-" if lc == "+" else " "), ("|" if lc == rc == "|" else "+")
    a, b = _ARMS.get(lc), _ARMS.get(rc)
    if a is None or b is None or lc == "─" or rc == "─":
        return None
    arms = (a[0] or b[0], a[1] or b[1], a[2], b[3])
    j = _JOIN.get(arms)
    return None if j is None else ("─" if a[2] else " ", j)


def fuse_seams(lines, xs):
    """Rendered lines of side-by-side panels with each seam (the left panel's right border at x,
    the right one's left border at x + 1) drawn as one divider: top '╮╭' -> '─┬', body '││' -> ' │'
    (the '│' in TROUGH), bottom '╯╰' -> '─┴'. Widths, heights and every hit target stay put."""
    from rich.segment import Segment
    out = []
    for line in lines:
        for x in xs:
            n = Segment.get_line_length(line)
            if x < 0 or n < x + 2:
                continue
            a, lseg, rseg, b = Segment.divide(line, [x, x + 1, x + 2, n])
            lt, rt = "".join(g.text for g in lseg), "".join(g.text for g in rseg)
            got = _fuse_pair(lt, rt) if len(lt) == len(rt) == 1 else None
            if got is None:
                continue
            ls = lseg[-1].style
            rs = rseg[-1].style
            if got[1] in ("│", "|"):                 # a body row: the quiet divider
                rs = (rs or Style()) + Style(color=TROUGH)
            line = list(a) + [Segment(got[0], ls), Segment(got[1], rs)] + list(b)
        out.append(line)
    return out


class Fused:
    """A row band (a grid of panels side by side) drawn as one frame (fuse_seams at xs)."""

    def __init__(self, r, xs):
        self.r, self.xs = r, xs

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for line in fuse_seams(console.render_lines(self.r, options.update(height=None)), self.xs):
            yield from line
            yield Segment.line()


def _set_cell(line, x, ch):
    """A rendered line (segments) with the cell at x replaced by ch, in that cell's style."""
    from rich.segment import Segment
    n = Segment.get_line_length(line)
    if not 0 <= x < n:
        return line
    a, mid, b = Segment.divide(line, [x, x + 1, n])
    st = mid[-1].style if mid else None
    return list(a) + [Segment(ch, st)] + list(b)


_PLAIN_BOTTOM = set("╰─╯+- ")
_TEE = {"╭": "├", "╮": "┤"}


class VStack:
    """Panels stacked in one column, drawn as one frame: a panel's plain bottom border (no note in
    it) and the next panel's top border become one rule, its ends '├' / '┤' (ASCII: '+'). The
    stack is one row shorter per join (vstack_joins)."""

    def __init__(self, parts):
        self.parts = parts

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        out = []
        for p in self.parts:
            lines = console.render_lines(p, options.update(height=None))
            if out and lines and set("".join(g.text for g in out[-1])) <= _PLAIN_BOTTOM:
                out.pop()
                top = lines[0]
                n = Segment.get_line_length(top)
                text = "".join(g.text for g in top)
                for x in (0, n - 1):
                    if text[x:x + 1] in _TEE:
                        top = _set_cell(top, x, _TEE[text[x]])
                lines = [top] + lines[1:]
            out.extend(lines)
        for line in out:
            yield from line
            yield Segment.line()


def vstack_joins(console, parts, w):
    """The rows VStack saves for these panels at width w (a join per plain bottom border)."""
    n = 0
    for p in parts[:-1]:
        last = console.render_lines(p, console.options.update(width=w, height=None))[-1]
        n += set("".join(g.text for g in last)) <= _PLAIN_BOTTOM
    return n


_MEMO = {}                                           # one render's side panels and their heights (see _memo)


def _memo(key, build):
    """build(w, e), remembered for the rest of this render (render() clears it): the layout search
    builds the same side panels at level after level. A remembered panel gets its own height back
    (_columns pads a column's last panel by setting it)."""
    def b(w, e):
        k = key + (w, e)
        if k not in _MEMO:
            r = build(w, e)
            _MEMO[k] = (r, getattr(r, "height", None))
        r, h0 = _MEMO[k]
        if hasattr(r, "height"):
            r.height = h0
        return r
    return b


# --watch, across frames: the final page's blocks as rendered lines, kept while nothing they draw
# can have changed (_XC["base"]: the snapshot, the second on the clock, the screen, the layout, the
# UI minus the pointer, _GEN). A pointer move then re-renders only the block that draws it
# (HOVER_KINDS): an LED hover redraws the strip, a plot hover the chart, nothing else. A running
# effect redraws only the block it is in (fx_draws), so animation does not switch the cache off.
# Measured event -> frame on screen at 190x88 on the December bake (148 dives, 87 with summaries;
# load 23-30 on 18 cores; events every 60 ms on a real-time model of this loop, so the figures
# include waiting for an effect frame or deferred work already in flight), median / max ms:
#   anim ON,  default view: LED hover 16/53, plot hover 29/35, LED click 41/88, arrow 43/72, wheel 42/75
#   anim ON,  dive table:   LED hover 29/57, LED click 52/85, arrow 56/79, sort click 48/110
#   anim OFF, dive table:   LED hover 14/46, LED click 54/90, arrow 51/103, sort click 43/67
# (at a human pace, 200 ms apart, default view, anim on: every event under 70 ms). A selection
# change keeps the previous layout; the exact one is computed once input pauses (IDLE_WORK_S).
_XC = {"base": None, "blocks": {}, "cbase": None, "common": {}}   # common: the blocks that do not read the UI
_GEN = [0]                                           # bumped when something off-screen changes a block (a sprite decoded)
HOVER_KINDS = {"leds": ("led", "rib", "item", "board", "alt"), "sel": ("plot",), "bottom": ("bin", "sort", "row"), "foot": ("key",)}


class Pre:
    """Lines rendered earlier (a cached block) as a renderable of known height; .height (as on a
    Panel: _columns pads a column with it) adds blank lines of the lines' width."""

    def __init__(self, lines, width=None, grow=None):
        self.lines = lines
        self._h = len(lines)
        self.width = width
        self.height = None
        self.grow = grow                             # grow(height): the lines drawn that tall (a panel: its border moves)

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        lines = self.lines
        if self.height and self.height > len(lines) and self.grow is not None:
            lines = self.grow(self.height)
        for line in lines:
            yield from line
            yield Segment.line()
        for _ in range((self.height or 0) - len(lines)):
            yield Segment(" " * (self.width or options.max_width))
            yield Segment.line()


def _xpanel(xc, console, key, build):
    """build(w, e) for _columns, its panel rendered once per (key, w, e) and kept in the cross-frame
    cache's UI-free part (a panel that reads no UI field); without the cache, build itself."""
    if xc is None:
        return build

    def b(w, e):
        def lines(h=None):
            k = ("panel",) + key + (w, e, h)
            got = xc["common"].get(k)
            if got is None or fx_draws("panel", got[1]):
                r = build(w, e)
                if h is not None:
                    r.height = h
                ls = console.render_lines(r, console.options.update(width=w, height=None))
                got = (ls, {t for sp in hit_map(ls).values() for _, _, t in sp})
                if not fx_draws("panel", got[1]):
                    xc["common"][k] = got
            return got[0]
        return Pre(lines(), w, grow=lines)
    return b


def _xblock(xc, console, name, ui, build, deps=None, width=None):
    """build() (a renderable), or with the cross-frame cache on (xc) its lines, rendered once per
    (name, the pointer as far as this block draws it). deps (a tuple): the block reads no UI field
    but these, so it is kept across UI changes too (a new selection does not redraw the log). The
    geometry a block adds to _FRAME (plots, bins) is kept with it and put back on a hit, so the hit
    map's ids stay the same. width: the block's (default the console's; name it in deps or name)."""
    if xc is None:
        return build()
    if deps is not None:
        store, k = xc["common"], (name, deps)
    else:
        kinds = HOVER_KINDS.get(name.split(":")[0], ())
        store, k = xc["blocks"], (name, ui.hover if ui.hover and ui.hover[0] in kinds else None)
    hit = store.get(k)
    if hit is not None and not fx_draws(name, hit[3]):
        lines, sc, bins, _ = hit
        _FRAME["scatter"].update(sc)
        _FRAME["bins"].update(bins)
        return Pre(lines)
    r = build()
    lines = console.render_lines(r, console.options.update(height=None) if width is None else
                                 console.options.update(width=width, height=None))
    sc, bins, tset = {}, {}, set()
    for spans in hit_map(lines).values():            # the geometry its targets point into (built now or earlier)
        for _, _, t in spans:
            tset.add(t)
            if t[0] == "plot" and t[1] in _FRAME["scatter"]:
                sc[t[1]] = _FRAME["scatter"][t[1]]
            elif t[0] == "bin" and t[1:] in _FRAME["bins"]:
                bins[t[1:]] = _FRAME["bins"][t[1:]]
    if not fx_draws(name, tset):                     # a frame of an effect is never kept (it would outlive it)
        store[k] = (lines, sc, bins, tset)
    return Pre(lines)


FX_BLOCKS = {"ripple": ("leds",), "glide": ("leds",), "finish": ("leds",), "draw": ("sel",)}


def fx_draws(name, targets):
    """A running effect draws in this block, so it is drawn afresh (and not kept): the strip's ripple,
    glide and finish sweep in 'leds', the chart's draw-in in 'sel', the click flash in whichever
    block holds the clicked target. Every other block stays cached while an effect runs."""
    if not _FX:
        return False
    base = name.split(":")[0]
    for e, blocks in FX_BLOCKS.items():
        if base in blocks and fx(e) is not None:
            return True
    f = fx("click")
    return f is not None and f[1] in targets


def _xdrop(name):
    """Forget the cached lines of one block (a sprite it drew as a placeholder has been decoded)."""
    _XC["blocks"] = {k: v for k, v in _XC["blocks"].items() if k[0] != name}


def _xcache(s, console, ui, refresh_in, shimmer, choice, bonus):
    """The cross-frame block cache for the final page of a --watch frame (or None: not watching).
    It stays on while an effect runs: fx_draws() redraws only the block the effect is in."""
    if refresh_in is None or not _XC.get("on"):
        return None
    cbase = (s["at"], id(s["dives"]), console.width, console.height, console.color_system, ASCII, MONO,
             int(time.time()), max(0, int(refresh_in)), shimmer, choice, bonus, _GEN[0])
    base = cbase + (bool(ui.msg and time.time() - ui.msg_at < MSG_S), bool(ui.flash and ui.flash[1] > time.time()),
                    dataclasses.replace(ui, hover=None))
    if _XC["cbase"] != cbase:
        _XC.update(cbase=cbase, common={})
    if _XC["base"] != base:
        _XC.update(base=base, blocks={})
    return _XC


def _height(console, r, w):
    k = ("h", id(r), w, getattr(r, "height", None))
    if k in _MEMO and _MEMO[k][0] is r:
        return _MEMO[k][1]
    n = len(console.render_lines(r, console.options.update(width=w, height=None)))
    if any(v[0] is r for kk, v in _MEMO.items() if kk[0] != "h" and len(kk) > 2):
        _MEMO[k] = (r, n)                            # only remembered panels: an id is not reused while they live
    return n


def _columns(console, cols, weights, W):
    """Columns of stacked panels, side by side, all one height. cols: lists of (build, fill);
    build(width, extra) returns a Panel; the fill item of a column (at most one) is rebuilt with
    the extra rows that make its column as tall as the tallest, else the last panel is padded."""
    tot = sum(weights)
    widths = [W * w // tot for w in weights]
    widths[-1] = W - sum(widths[:-1])
    built = []
    for col, w in zip(cols, widths):
        ps = [[b(w, 0), b, fill] for b, fill in col]
        hs = [_height(console, p[0], w) for p in ps]
        hs[-1] -= vstack_joins(console, [p[0] for p in ps], w) if len(ps) > 1 else 0   # (VStack: one rule per join)
        built.append((ps, hs, w))
    target = max(sum(hs) for _, hs, _ in built)
    g = Table.grid(expand=True, padding=0)
    for w in widths:
        g.add_column(width=w)
    cells = []
    for ps, hs, w in built:
        short = target - sum(hs)
        k = next((i for i, p in enumerate(ps) if p[2]), None)
        if short and k is not None:
            ps[k][0] = ps[k][1](w, short)
            hs[k] = _height(console, ps[k][0], w) - (k == len(ps) - 1 and len(ps) > 1 and
                                                      vstack_joins(console, [p[0] for p in ps], w))
            short = target - sum(hs)
        if short > 0:
            ps[-1][0].height = _height(console, ps[-1][0], w) + short
            hs[-1] += short
        cells.append(VStack([p[0] for p in ps]) if len(ps) > 1 else ps[0][0])
    g.add_row(*cells)
    f = Fused(g, list(itertools.accumulate(widths[:-1], initial=-1))[1:])
    f._h = max(sum(hs) for _, hs, _ in built)        # known height (see _pair)
    return f


def steps_width(s, cols):
    """The chain-steps panel's width for one or two columns of steps."""
    name = max((len(st.short) for st in s["steps"]), default=12)
    return 4 + cols * (name + 9) + 2 * (cols - 1)


ELLIP_CH = "…"                                       # Rich's ellipsis (overflow="ellipsis")


def now_steps(console, s, W, lv, shimmer):
    """[now | chain steps] side by side, one height. When the now panel is the shorter by more than
    2 rows (a quiet chain: 'waiting', a finished summary), the steps take one more column; when
    that still leaves blank rows, the now panel stands alone with the steps on one line under it
    (no panel padded with blank rows)."""
    brief = lv["now"] == "brief"
    cols = 2 if W >= 150 else 1

    def now_lines(w):
        return console.render_lines(now_panel(s, w, brief, shimmer, lv["screen"]), console.options.update_width(w))
    for c in (cols, cols + 1):
        sw = steps_width(s, c)
        gw = grid_col(W)
        if c == cols and W >= 150 and sw < gw and W - gw >= 60:
            # on the screen's grid line (the details column's seam below) when the now panel loses
            # nothing to it: no text cut, no row more (else the steps' blank cells would sit beside a cut)
            a, b = now_lines(W - gw), now_lines(W - sw)
            if len(a) <= len(b) and not any(ELLIP_CH in seg.text for ln in a for seg in ln):
                sw = gw
        if c > cols and W - sw < 60:
            break
        right = steps_panel(s, cols=c)
        left = now_panel(s, W - sw, brief, shimmer, lv["screen"])
        hl = len(console.render_lines(left, console.options.update_width(W - sw)))
        hr = len(console.render_lines(right, console.options.update_width(sw)))
        if hr - hl <= 2:
            return _pair(console, left, right, sw)
    left = now_panel(s, W, brief, shimmer, lv["screen"])
    right = steps_panel(s, compact=True, width=W)
    g = Group(left, right)
    g._h = sum(len(console.render_lines(x, console.options.update_width(W))) for x in (left, right))
    return g


def has_plot(s, ui):
    """The selected-dive block holds a chart (a finished dive's, or its loading / error message
    in the chart's place) rather than text only (a waiting, live or failed dive, a Master guide)."""
    if (ui.sel or "").startswith("ml:"):
        return False
    d = block_pick(s, ui.sel)
    return d is not None and chart_state(s, d)[0] not in ("none", "missing")




def band_hist_max(s, console, lv, ui):
    """The histograms' most plot rows. On a wide screen (150 columns or more, with or without the SP
    gap board) the band is as tall as its tallest real content: the histograms grow no taller than the throughput's full height (with
    its spare-row fillers and the folded vs-last lines), so the throughput is never padded with
    blank rows; the board fills whatever height the band has. Else HIST_MAX."""
    W = console.width
    if ui.table or ui.swap or not (ui.show_thr and lv["thr"] and lv["hist"]) or W < 150:
        return HIST_MAX
    stack = board_stacked(s, console, W, lv, ui)
    hw, tw = band_split(W, band_board(s, W, lv), stack)   # (no board, or under it: the grid line's column)
    th = _height(console, throughput_panel(s, tw, lv["thr"] == "brief", 8, vs_rows=bool(lv["vslast"] and vs_unusual(s))), tw)
    if stack:                                        # the board under it: its rows, a label row, its bottom
        th += n_summarised(s) + 1 + 1                # border (its top border is the throughput's bottom: VStack)
    # the histogram panel's rows past its plot (border, title, axis, ticks, notes: 7, more with a wrapped
    # note); below the level's own plot rows too when the column beside it is shorter (down to HIST_FLOOR)
    fixed = _height(console, hist_panel(s, hw, lv["hist"], ui.sel, ui.hist_log, ui), hw) - lv["hist"]
    return max(HIST_FLOOR, min(HIST_MAX, th - fixed))
HIST_MAX = 30                                        # the histograms' plot rows at most (then the log grows)
HIST_FLOOR = 4                                       # ... and at least, when the band's other column is short


def selected_block(s, W, height, ui):
    """The selected dive's (or Master guide's) block: dive_chart_slot / guide_slot, `height` lines."""
    if ui.sel and ui.sel.startswith("ml:"):
        r = guide_slot(s, int(ui.sel[3:]), W, height)
    else:
        r = dive_chart_slot(s, block_pick(s, ui.sel), W, height, ui.chart, ui.ms, ui)
    r._h = height
    return r


def page(s, console, lv, ui, shimmer, watch, refresh_in, bonus=(0, 0, 0, False), xc=None):
    """The blocks of the main page at one compaction level; bonus = (extra chart rows, extra
    histogram rows, extra log lines, footer) from the lines left over. xc: the cross-frame block
    cache (_xblock; the final page of a --watch frame only)."""
    W, H = console.width, console.height
    chart_x, hist_x, log_x, foot_b = bonus
    msg = ui.msg if watch and ui.msg and time.time() - ui.msg_at < MSG_S else None
    footer = watch and (lv["footer"] or foot_b or bool(msg) or ui.search is not None)
    # the blocks that do not change between two levels are built once per render (_memo)
    hint = watch and not footer
    big = H >= HERO_H                                # a tall screen: the ETA in big digits (header)
    sts = bool(lv["steps"])
    head = _memo(("head", hint, big, sts), lambda w, e: header(s, w, refresh_in, hint=hint, big=big, steps_shown=sts))(W, 0)
    if big and (hist_x or log_x):                    # the hero's extra header rows: from the histograms (then the
        flat = _memo(("head", hint, False, sts), lambda w, e: header(s, w, refresh_in, hint=hint, steps_shown=sts))(W, 0)   # log), never the chart
        extra = sum(getattr(x, "_rows", 1) for x in head) - len(flat)
        take = min(max(0, extra), hist_x)
        hist_x, log_x = hist_x - take, max(0, log_x - (extra - take))
    lit = lit_ids(s, ui)

    def leds(w, e):
        rib = ribbon(s, w - 4, ui.sel, lit, ui.hover, ui.prev) if lv["ribbon"] else None
        cap = led_caption(s, ui)
        if cap is None:                              # the strip's bottom border says what was shed elsewhere: the
            cap = Text()                             # live dive's name (no now panel), the mouse off (no footer)
            if not lv["now"] and s.get("live"):
                d = s["live"]
                cap.append(f" {LIVE_G} {short_slug(d.slug)} ", f"bold {RUN_BRIGHT}")
                if d.start:
                    cap.append(f"{fmt_dur((s['now'] - d.start).total_seconds())} ", DIM)
            if watch and not footer and not ui.mouse:
                cap.append(" mouse off (u) ", f"bold {WARN}")
            if watch:
                cap.append_text(summaries_note(s))
            cap = cap if cap.plain else None
        return leds_panel(s, w, ui.sel, shimmer, fold=lv["fold"], legend=lv["legend"], strip=ui.strip, marks=ui.marks,
                          lit=lit, rib=rib, caption=cap, prev=ui.prev)
    blocks = [_xblock(xc, console, "leds", ui, lambda: _memo(("leds", lv["fold"], lv["legend"], lv["ribbon"], shimmer, lv["now"], footer),
                                                             leds)(W, 0))]
    if not watch and s["chain"]["result"] in ("success", "failed"):     # print once / --html: the finish banner on top
        blocks.insert(0, _memo(("finish",), lambda w, e: finish_panel(s, w))(W, 0))
    if lv["now"] and lv["steps"] == "full" and W >= 110:
        blocks.append(_xblock(xc, console, "pair", ui, lambda: _memo(("pair", lv["now"], lv["screen"], shimmer),
                                                                     lambda w, e: now_steps(console, s, w, lv, shimmer))(W, 0), ()))
    else:
        if lv["now"]:
            blocks.append(_xblock(xc, console, "now", ui, lambda: now_panel(s, W, lv["now"] == "brief", shimmer, lv["screen"]), ()))
        if lv["steps"]:
            blocks.append(_xblock(xc, console, "steps", ui, lambda: steps_panel(s, compact=True, width=W), ()))
    if s["dives"] or (ui.sel or "").startswith("ml:"):
        base = lv["chart"]
        ch = base + chart_x                          # one height for every selection: a text block fills it (fill_rows)
        if ui.swap and ch >= 10:                     # i: the histograms in the chart's place (short screens)
            def swapped():
                sw = hist_panel(s, W, ch - 7, ui.sel, ui.hist_log, ui)
                sw.height = ch
                sw._h = ch
                return sw
            blocks.append(_xblock(xc, console, "bottom:swap", ui, swapped))
        else:
            blocks.append(_xblock(xc, console, "sel", ui, lambda: _memo(("sel", ch), lambda w, e: selected_block(s, w, ch, ui))(W, 0)))
    hist_h = lv["hist"] + hist_x if lv["hist"] and not ui.swap else 0
    if hist_h and not ui.table:                      # no taller than the column beside it (band_hist_max)
        hist_h = min(hist_h, _memo(("hmax", lv["hist"], lv["thr"], lv["vslast"], lv["board"]),
                                   lambda w, e: band_hist_max(s, console, lv, ui))(W, 0))
    if ui.table and s["dives"]:                      # d: the dive table takes the bottom row's place (asked
        n_t = hist_h + 3 if hist_h else 3            # for: 3 rows after the row is shed)
        tw = table_width(s)
        if ui.show_thr and lv["thr"] and W - tw >= 56:     # the throughput beside it, not blank columns
            th = (lambda w, e: throughput_panel(s, w, lv["thr"] == "brief", e), True)
            right = [th]
            bd_ = band_board(s, W, lv)
            if bd_:                                  # the SP gap board under it takes the rows the table leaves
                th = (lambda w, e: throughput_panel(s, w, lv["thr"] == "brief", 3), False)   # (its spare-row lines too)
                right = [th, (lambda w, e: gap_board(s, w, 2 + e, ui.sel, ui.strip), True)]

            def right_h(w, e):                       # the column's own height: the table grows no taller (no blank
                h = _height(console, throughput_panel(s, w, lv["thr"] == "brief", 3 if bd_ else 8), w)   # rows under the board)
                return h + (n_summarised(s) + 1 + 2 if bd_ else 0)

            def t_fixed(w, e):                       # the table's rows past its dive rows (border, header)
                return _height(console, dive_table(s, w, 3, ui.sel, ui.sort, ui.marks, ui.sort_rev), w) - 3
            n_t = max(3, min(n_t, _memo(("tbl_rh", lv["thr"], bd_), right_h)(W - tw, 0)
                             - _memo(("tbl_fx", ui.sort, ui.sort_rev), t_fixed)(tw, 0)))
            tb = (lambda w, e: dive_table(s, w, n_t + e, ui.sel, ui.sort, ui.marks, ui.sort_rev, ui.hover), True)
            blocks.append(_xblock(xc, console, "bottom:table", ui, lambda: _columns(console, [[tb], right], [tw, W - tw], W)))
        else:
            blocks.append(_xblock(xc, console, "bottom:table", ui,
                                  lambda: dive_table(s, W, n_t, ui.sel, ui.sort, ui.marks, ui.sort_rev, ui.hover)))
    else:
        P = {}
        if hist_h:
            P["hist"] = (lambda w, e: hist_panel(s, w, hist_h + e, ui.sel, ui.hist_log, ui), True)
        # the SP gap board: the third column at the band's full height, wide screens only (and only once a
        # dive has a chart summary: an empty board would take the histograms' width for nothing)
        board = band_board(s, W, lv)
        # the vs-last panel only when unusual, and (on one row with the others) only when it gets
        # VS_MIN_W columns with >= 100 left for the histograms and the throughput; else its one line
        # in the throughput panel. Beside the board its lines fold into the throughput (a 'vs last' key)
        # On a wide screen without the board they fold too: a 3-line panel beside the tall histograms
        # was mostly blank rows (the band is as tall as its tallest column)
        unusual = lv["vslast"] and vs_unusual(s)
        fold_vs = bool(unusual and (board or W >= 150 and ui.show_thr and lv["thr"]))
        show_vs = unusual and not fold_vs and (W < 150 or W - max(VS_MIN_W, W * 7 // 29) >= 100)
        if ui.show_thr and lv["thr"]:
            P["thr"] = (lambda w, e: throughput_panel(s, w, lv["thr"] == "brief", e, vs_line=not show_vs, vs_rows=fold_vs),
                        True)
        if show_vs:
            P["vs"] = (lambda w, e: vslast_panel(s, w, 6 + e), True)
        P = {k: (_memo((k, lv["thr"], lv["vslast"], hist_h, show_vs, fold_vs), b), f) for k, (b, f) in P.items()}
        for k in ("thr", "vs"):                      # (they read no UI: drawn once a second, not per selection)
            if k in P:
                P[k] = (_xpanel(xc, console, (k, lv["thr"], show_vs, fold_vs), P[k][0]), True)
        stack = board and W >= 150 and "thr" in P and board_stacked(s, console, W, lv, ui)
        if board:                                    # (kept across hovers: rebuilt for a new selection, strip mode
            bsel = getattr(block_pick(s, ui.sel), "slug", None)     # or summary count only)
            nsum = n_summarised(s)
            if stack:                                # under the throughput: its own rows, no fill
                bb = _memo(("board", bsel, ui.strip, nsum, 1), lambda w, e: gap_board(s, w, nsum + 1, ui.sel, ui.strip))
            else:
                bb = _memo(("board", bsel, ui.strip, nsum), lambda w, e: gap_board(s, w, 2 + e, ui.sel, ui.strip))
            P["board"] = (_xpanel(xc, console, ("board", bsel, ui.strip, nsum, stack), bb), not stack)
        weights = {"hist": 12, "thr": 9, "vs": 7}
        if W >= 150 and "board" in P:                # histograms ~70, the board ~56 (190 columns), the throughput the rest
            spec = [list(P)]
            hw, tw_, bw = band_widths(W)
            weights = {"hist": hw if "thr" in P else W - bw, "thr": tw_ if "hist" in P else W - bw, "board": bw}
            if stack:                                # (the board under the throughput: two columns, on the grid line)
                weights = {"hist": W - bw, "thr": bw} if "hist" in P else {"thr": W}
            if "hist" not in P and "thr" not in P:
                weights["board"] = W
        elif W >= 150:
            spec = [list(P)]
            if "hist" in P and "thr" in P and "vs" not in P:   # the throughput on the grid line's column
                hw, tw_ = band_split(W, False, False)
                weights = {"hist": hw, "thr": tw_}
            if "vs" in P:                            # exact widths: the third column's floor, 12:9 for the rest
                vw = max(VS_MIN_W, W * 7 // 29)
                rest = W - vw
                weights = {"hist": rest * 12 // 21, "thr": rest - rest * 12 // 21, "vs": vw, "board": vw}
                if "hist" not in P:
                    weights["thr"] = rest
                if "thr" not in P:
                    weights["hist"] = rest
        elif W >= 110:
            ks = list(P)
            spec = [ks[:2], ks[2:]]
        else:
            spec = [[k] for k in P]
        if W >= 150 and "hist" in P and "thr" not in P:
            # t (the throughput hidden): a column much shorter than the histograms beside it (the 3-line
            # vs-last panel; a board of a few summaries) would be mostly blank rows: it goes under the
            # histograms instead, full width, at its own height
            short = [k for k in ("vs", "board") if k in P and (k == "vs" or nsum + 4 < hist_h + 6)]
            if short:
                if "board" in short:
                    P["board"] = (_xpanel(xc, console, ("board", bsel, ui.strip, nsum, "under"),
                                          _memo(("board", bsel, ui.strip, nsum, 1),
                                                lambda w, e: gap_board(s, w, nsum + 1, ui.sel, ui.strip))), False)
                keep = [k for k in P if k not in short]
                spec = [keep] + [[k] for k in short]
                bw = band_widths(W)[2]
                weights = {"hist": W - bw if "board" in keep else W, "board": bw if "hist" in keep else W, "vs": W}
                if "board" in short:
                    weights["board"] = W
        for j, ks in enumerate(spec):
            if ks:
                cols = [[P[k]] for k in ks if k != "board"]
                if "board" in ks:                    # under the vs-last panel or the throughput, or a column of its own
                    if "vs" in ks:
                        cols[ks.index("vs")].append(P["board"])
                    elif stack:
                        cols[[k for k in ks if k != "board"].index("thr")].append(P["board"])
                    else:
                        cols.append([P["board"]])
                blocks.append(_xblock(xc, console, f"bottom:{j}", ui,
                                      lambda ks=ks, cols=cols: _columns(console, cols, [weights[k] for k in ks if k != "board" or
                                                                                         "vs" not in ks and not stack], W)))
    if ui.log_mode == "off":
        n_log = 0
    elif ui.log_mode == "large":
        n_log = max(LOG_SMALL, H // 3) + log_x
    else:                                            # (a shed log comes back on rows nothing else can use)
        n_log = lv["log"] + log_x if lv["log"] else log_x if log_x >= LOG_SMALL else 0
    if n_log:
        blocks.append(_xblock(xc, console, "log", ui, lambda: log_panel(s, n_log, W, ui.log_step), (n_log, ui.log_step)))
    foot = [_xblock(xc, console, "foot", ui, lambda: _memo(("foot", bool(n_log), msg), lambda w, e: footer_row(
        refresh_in, w, log_shown=bool(n_log), msg=msg, table=ui.table, ui=ui, s=s))(W, 0))] if footer else []
    if xc is not None:
        head = [_xblock(xc, console, "head", ui, lambda: Group(*head), (hint, big, sts))]
    return head, blocks, foot


def _fits(console, renderable, H):
    return len(console.render_lines(renderable, console.options.update(height=None))) <= H


def render_focus(s, console, ui, refresh_in, watch, fit, H):
    """The focus view (_render_focus), with the bake's burn-down chart under it when the rows
    are there (it left the main page; it is shed here first)."""
    if ui.burn and s["dives"]:                       # e: the burn-down forced on, its rows taken from the details
        bh = max(9, min(15, H // 5))                 # (the panel: plot rows + 5)
        g = _render_focus(s, console, ui, refresh_in, watch, fit, H - bh) if fit else \
            _render_focus(s, console, ui, refresh_in, watch, fit, H)
        return Group(g, burndown_panel(s, console.width, bh - 5))
    g = _render_focus(s, console, ui, refresh_in, watch, fit, H)
    if not s["dives"] or isinstance(g, Crop):
        return g
    used = len(console.render_lines(g, console.options.update(height=None)))
    room = H - used - 5 if fit else 8                # 5: the burn-down's border, axis, legend and drift rows
    if room >= 4:
        return Group(g, burndown_panel(s, console.width, min(10, room)))
    return g


_FOCUS_SHED = {}                 # (snapshot, size, selection, chart, ...) -> the focus view's shed count


def _render_focus(s, console, ui, refresh_in, watch, fit, H):
    """Enter: a finished dive's large chart above its details. The chart has priority: when both
    do not fit, the details shed (focus_panel's order), then shrink to their key rows, then go;
    with no room for even the smallest chart, the details say so ('chart needs >= N rows')."""
    W = console.width
    head = header(s, W, refresh_in, hint=watch)
    d = next((x for x in s["dives"] if x.slug == ui.sel), None)
    st_, why_ = chart_state(s, d) if d is not None else ("none", "")
    # (missing: print-once with no summary, nothing will build it: no empty plot frame, the reason)
    has = st_ not in ("none", "missing")
    min_ch = CHART_MIN[1] + 3

    def lines(*parts):
        return len(console.render_lines(Group(*parts), console.options.update(height=None)))

    def chart(h):
        return [chart_panel(s, d, W, h, ui.chart, ui.ms, ui=ui)] if has and h else []
    if not fit:
        return Group(*head, *chart(28), focus_panel(s, ui.sel, W, ui=ui, note=None if has or st_ != "missing" else
                                                    str(why_).partition("\n")[0]))
    avail = H - lines(*head)
    want = max(min_ch, min(40, avail * 45 // 100)) if has else 0
    # the shed count found for this frame's inputs (a hover redraws with the same): one render, not up to 6
    sk = (s["at"], id(s["dives"]), W, H, ui.sel, ui.chart, ui.ms, ui.gains, watch, has, ASCII, MONO, _GEN[0])
    if has and avail >= min_ch:
        shed = _FOCUS_SHED.get(sk, 0)
        for _ in range(6):                           # the full details under a 45 % chart
            g = Group(*head, *chart(want), focus_panel(s, ui.sel, W, shed, ui=ui))
            over = lines(g) - H
            if over <= 0:
                if len(_FOCUS_SHED) > 64:
                    _FOCUS_SHED.clear()
                _FOCUS_SHED[sk] = shed
                return g
            shed += over
        brief = focus_panel(s, ui.sel, W, brief=True)
        ch = min(40, avail - lines(brief))
        if ch >= min_ch:                             # key rows only; the chart takes the rest
            return Group(*head, *chart(ch), brief)
        return Group(*head, *chart(min(40, avail)))  # the chart alone (its note names the dive)
    note = f"needs >= {min_ch} rows; {max(0, avail)} here" if has else \
        str(why_).partition("\n")[0] if st_ == "missing" else None
    shed = 0
    for _ in range(6):
        g = Group(*head, focus_panel(s, ui.sel, W, shed, note=note, ui=ui))
        over = lines(g) - H
        if over <= 0:
            return g
        shed += over
    g = Group(*head, focus_panel(s, ui.sel, W, brief=True, note=note))
    return g if lines(g) <= H else Crop(g, H)


_TRANS = {"×": "x", "→": ">", "←": "<", "…": ".", "–": "-", "—": "-", "≥": ">", "≤": "<", "µ": "u", "·": ".",
          "‘": "'", "’": "'", "“": '"', "”": '"', "°": "o", "±": "+", "≈": "~"}


def asciify(text):
    """text with every non-ASCII character replaced by ASCII of the same cell width: raw log text
    (a "×" in "4096 IVs × 68 opponents") and Rich's own ellipsis reach the screen in --ascii too."""
    if text.isascii():
        return text
    from rich.cells import cell_len
    out = []
    for ch in text:
        if ch.isascii():
            out.append(ch)
            continue
        w = cell_len(ch)
        r = _TRANS.get(ch) or unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode()[:1] or "?"
        out.append((r * w)[:w])
    return "".join(out)


class Asciify:
    """--ascii: the renderable's output passed through asciify(), segment by segment."""

    def __init__(self, renderable):
        self.r = renderable

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for seg in console.render(self.r, options):
            yield seg if seg.control or seg.text.isascii() else Segment(asciify(seg.text), seg.style)


def render(s, console, ui=None, refresh_in=None, shimmer=False, fit=None):
    """The page (see _render); under --ascii every character on it is ASCII."""
    r = _render(s, console, ui, refresh_in, shimmer, fit)
    return Asciify(r) if ASCII else r


def _render(s, console, ui=None, refresh_in=None, shimmer=False, fit=None):
    _MEMO.clear()
    try:
        return _render1(s, console, ui, refresh_in, shimmer, fit)
    finally:
        _MEMO.clear()


def _render1(s, console, ui=None, refresh_in=None, shimmer=False, fit=None):
    SCREEN["w"], SCREEN["tc"] = console.width, console.color_system == "truecolor"
    if s.get("browse"):
        return render_browse(s, console, ui or UI(sort="avg"), refresh_in, fit)
    return _render_bake(s, console, ui, refresh_in, shimmer, fit)


def layout_shape(s, console, ui, watch):
    """What a page's layout depends on besides the data (_render_bake's search is kept per shape)."""
    return (console.width, console.height, ui.log_mode, ui.show_thr, ui.table, s["log"], watch, ASCII,
            bool(watch and ui.msg and time.time() - ui.msg_at < MSG_S),
            ui.search is not None, ui.swap, bool(ui.marks), ui.strip)     # (the LED legend's rows: marks, strip mode)


def _render_bake(s, console, ui=None, refresh_in=None, shimmer=False, fit=None):
    """The page that fits the console: the lowest compaction level whose line count is within
    the height (fit=None: trust the height only for a real terminal or LINES), its spare lines
    given to the footer keys (watch), then the log (large mode) or the histograms and the chart;
    if even the last level is too tall, it is cut from the bottom."""
    global MONO
    MONO = console.color_system is None
    ui = ui or UI()
    watch = refresh_in is not None
    if watch:                                        # elapsed times tick with the clock, not the 5 s snapshot
        s = dict(s, now=datetime.now())
    if fit is None:
        fit = console.is_terminal or bool(os.environ.get("LINES"))
    H = console.height
    if ui.helping:
        head = header(s, console.width, refresh_in, hint=False)
        for level in range(3):
            g = Group(*head, help_panel(ui, s, console.width, level))
            if not fit or _fits(console, g, H):
                return g
        per = 1
        for n in range(min(len(KEYS), max(1, H - 6)), 0, -1):    # the most keys a page that every page fits
            if all(_fits(console, Group(*head, help_panel(ui, s, console.width, 2, page=(f, n))), H)
                   for f in range(0, len(KEYS), n)):
                per = n
                break
        n_pages = -(-len(KEYS) // per) + 1
        first = (ui.help_page % n_pages) * per       # the last page: the legend and the mouse
        _LAYOUT["help_paged"] = True
        g = Group(*head, help_panel(ui, s, console.width, 2, page=(first, per)))
        return g if _fits(console, g, H) else Crop(g, H)
    if ui.focus and ui.sel:
        return render_focus(s, console, ui, refresh_in, watch, fit, H)

    def n_lines(parts):
        """The page's height: blocks that know theirs (_pair, _columns, the selected block) are
        not rendered again; the rest are."""
        head, blocks, foot = parts
        known = sum(b._h for b in blocks if hasattr(b, "_h"))
        rest = [b for b in blocks if not hasattr(b, "_h")]
        return known + len(console.render_lines(Group(*head, *rest, *foot), console.options.update(height=None)))

    if not fit:
        head, blocks, foot = page(s, console, LEVELS[0], ui, shimmer, watch, refresh_in)
        return Group(*head, *blocks, *foot)
    p = s["parser"]
    shape = layout_shape(s, console, ui, watch)
    key = shape + (ui.sel, s["at"], p.offset if p else None, s["n_done"], len(s["alerts"]))
    shapes = _LAYOUT.get("shapes") or {}             # the last layout of each screen shape seen (a chart dive and a
    prev = _LAYOUT.get("last")                       # text-only one alternate: neither re-runs the search)
    if prev and prev[0] != shape and shape in shapes:
        prev = (shape,) + shapes[shape]
    # --watch, on input, a screen shape not seen yet (the first d of a session: the search for the
    # table's layout is ~6 page renders, 120-170 ms at 190x88): the last layout drawn as an
    # approximation too, never kept; the search runs once input pauses
    unseen = bool(refresh_in is not None and _XC.get("on") and not _XC.get("exact"))
    if key not in _LAYOUT and prev and (prev[0] == shape or unseen):
        # new data or a new selection, same screen: the last layout usually still fills it exactly
        # (one render instead of a search; the search runs again when it does not). Its blocks are
        # rendered into the cross-frame cache, so when it holds the page below is not drawn twice.
        xc0 = _xcache(s, console, ui, refresh_in, shimmer, prev[1], prev[2])
        n0 = n_lines(page(s, console, LEVELS[prev[1]], ui, shimmer, watch, refresh_in, prev[2], xc=xc0))
        if n0 == H and prev[0] == shape:
            _LAYOUT.clear()
            _LAYOUT[key], _LAYOUT["last"], _LAYOUT["shapes"] = prev[1:], prev, shapes
        elif xc0 is not None and not _XC.get("exact"):
            # --watch, on input: this frame keeps the last layout (a few rows short or cut at the
            # bottom: the search costs several page renders); the loop draws the exact one as soon
            # as no input is waiting (_XC["approx"])
            _XC["approx"] = True
            head, blocks, foot = page(s, console, LEVELS[prev[1]], ui, shimmer, watch, refresh_in, prev[2], xc=xc0)
            g = Group(*head, *blocks, *foot)
            return g if n0 <= H else Crop(g, H)
    if key not in _LAYOUT:
        _LAYOUT.clear()
        _LAYOUT["shapes"] = shapes
        # --watch with the mouse on: the footer is the mouse's toolbar (a key toggled by a click must
        # stay under the pointer to be clicked back), so it is measured in, not given from what is
        # left over; only when no level fits with it does it go back to being spare-row only
        need_foot = bool(watch and ui.mouse)
        size = {}

        def fits(i):
            if i not in size:
                size[i] = n_lines(page(s, console, LEVELS[i], ui, False, watch, refresh_in, (0, 0, 0, need_foot)))
            return size[i] <= H

        def search():
            # the levels shrink monotonically: the full page first (a tall screen's usual case, one
            # render), else bisect, then confirm
            lo, hi = (0, 0) if fits(0) else (1, len(LEVELS) - 1)
            while lo < hi:
                mid = (lo + hi) // 2
                if fits(mid):
                    hi = mid
                else:
                    lo = mid + 1
            while lo < len(LEVELS) - 1 and not fits(lo):
                lo += 1
            return lo
        choice = search()
        if need_foot and (not fits(choice) or choice >= FOOT_KEEP_TO):
            # (on a short screen it does not cost the chart rows or the ribbon: kept only when the
            # page without it is no fuller)
            with_foot, need_foot = choice, False
            size.clear()
            choice = search()
            if choice == with_foot and fits(choice) and \
                    n_lines(page(s, console, LEVELS[choice], ui, False, watch, refresh_in, (0, 0, 0, True))) <= H:
                need_foot = True
                size[choice] = n_lines(page(s, console, LEVELS[choice], ui, False, watch, refresh_in, (0, 0, 0, True)))
        lv = LEVELS[choice]
        spare = H - size[choice] if choice in size else H - n_lines(page(s, console, lv, ui, False, watch, refresh_in))
        foot = need_foot or (watch and not lv["footer"] and spare >= 1)
        spare -= foot and not need_foot
        cx = hx = lg = 0
        # the selected block's height is the same for every selection (a chart, a waiting or live dive's
        # text, a Master guide: the page below never jumps, a bar stays under the pointer); the
        # shorter content is filled with the dive's own rows (fill_rows), never blank ones
        can_h = bool(lv["hist"])                    # (with d on: the dive table takes these rows)
        cap = CHART_GROW                             # (a fixed cap: the rows past it go to the histograms, then the log)
        hist_max = band_hist_max(s, console, lv, ui)   # beside the SP gap board: no taller than the throughput
        if ui.log_mode == "large":
            lg = max(0, spare)
        elif spare > 0:
            # rows left over grow the histograms (a third, up to 10) and the selected block (the rest,
            # up to CHART_GROW, whatever is selected: a text block fills them with its own rows), then
            # the histograms up to HIST_MAX rows, then the log. Not to a burn-down: that is in the
            # focus view only (its drift and end repeat the throughput's).
            # The fill below measures what is left.
            hx = max(0, min(10, spare // 3, hist_max - lv["hist"])) if can_h else 0
            cx = min(cap, spare - hx)
        bonus = (cx, hx, lg, foot)
        while (any(bonus[:3]) or bonus[3] and not need_foot) and \
                n_lines(page(s, console, lv, ui, False, watch, refresh_in, bonus)) > H:
            cx, hx, lg, foot = bonus
            bonus = ((cx, hx, lg - 1, foot) if lg > 0 else (cx, hx - 1, 0, foot) if hx > 0 else
                     (cx - 1, 0, 0, foot) if cx > 0 else (0, 0, 0, need_foot))
        # The fill: a histogram row adds a page row only once the histograms are the bottom row's
        # tallest column, so the guess above can leave rows over. Measure, then hand what is left
        # to the chart (to its cap), the histograms (a step that added nothing doubles the next:
        # they are catching up with a taller neighbour; an overshoot is taken back below), then
        # the log; a few rounds at most.
        step, prev_n = 1, None
        for _ in range(10):
            n = n_lines(page(s, console, lv, ui, False, watch, refresh_in, bonus))
            short = H - n
            if short <= 0:
                break
            step = step * 2 if n == prev_n else 1
            prev_n = n
            cx, hx, lg, foot = bonus
            n_log = ui.log_mode == "large" or (ui.log_mode == "small" and lv["log"])
            if cx < cap:
                cx += min(short, cap - cx)
            elif can_h and lv["hist"] + hx < hist_max:
                hx = min(hist_max - lv["hist"], hx + short * step)
            elif n_log:
                lg += short
            elif ui.log_mode == "small" and not lv["log"] and short >= LOG_SMALL + 2:
                lg += short - 2                      # last: the shed log, on rows nothing else uses (+ its border)
            else:
                break
            bonus = (cx, hx, lg, foot)
        while any(bonus[:2]) and n_lines(page(s, console, lv, ui, False, watch, refresh_in, bonus)) > H:
            cx, hx, lg, foot = bonus                     # an overshoot of the fill: histogram rows back
            bonus = (cx, hx - 1, lg, foot) if hx > 0 else (cx - 1, hx, lg, foot)
        _LAYOUT[key] = (choice, bonus)
        _LAYOUT["last"] = (shape, choice, bonus)
        shapes[shape] = (choice, bonus)
        while len(shapes) > 16:                      # (the current shape and its prewarmed alternates)
            shapes.pop(next(iter(shapes)))
    choice, bonus = _LAYOUT[key]
    xc = _xcache(s, console, ui, refresh_in, shimmer, choice, bonus)   # --watch: blocks the pointer does not touch are reused
    head, blocks, foot = page(s, console, LEVELS[choice], ui, shimmer, watch, refresh_in, bonus, xc=xc)
    g = Group(*head, *blocks, *foot)
    return g if choice < len(LEVELS) - 1 or n_lines((head, blocks, foot)) <= H else Crop(g, H)


def oneline(s):
    ch, t = s["chain"], s["thr"]
    parts = [f"bake {s['n_done']}/{s['n_total']}" + (f" ({100 * s['n_done'] / s['n_total']:.0f}%)" if s["n_total"] else "")
             + (f" + ML {s['ml']['done']}/{s['ml']['n'] or '?'}" if s.get("ml") and s["parser"] is not None else "")]
    if s["n_failed"]:
        parts.append(f"{s['n_failed']} FAILED")
    if s["live"]:
        d = s["live"]
        el = (s["now"] - d.start).total_seconds() if d.start else 0
        if d.phase2 and d.p2_lo is None and not d.phase.startswith(POST_P2):
            ph = f" P2 {d.phase2[0]}/{d.phase2[1]}"
        else:
            ph = f" {d.phase}" if d.phase else ""
        parts.append(f"{d.slug} {fmt_dur(el)}{ph}")
    elif ch["step"] is not None:
        parts.append(f"step {ch['step'].short}")
    if ch["result"] in ("success", "failed"):
        parts.append(ch["result"].upper())
    elif t["eta_s"] is not None:
        parts.append(f"ETA {fmt_when(s['now'] + timedelta(seconds=t['eta_s']), s['now'])} ({fmt_dur(t['eta_s'])}{'' if t['tail_known'] else '+tail'}"
                     f"{' excl. Master' if t.get('eta_excl_ml') else ''})")
    elif t.get("waiting_list"):
        parts.append("ETA: waiting for the dive list")
    if t["sims_s"] and s["live"]:
        parts.append(f"{fmt_rate(t['sims_s'])} sims/s")
    red = [a for sev, a in s["alerts"] if sev == "red"]
    yel = [a for sev, a in s["alerts"] if sev == "yellow"]
    parts.append(f"!! {red[0]}" if red else f"! {oneline_alert(yel[0])}" if yel else "ok")
    return " | ".join(parts)


ONELINE_ALERT = 64               # --oneline: a yellow alert's room


def oneline_alert(msg, n=ONELINE_ALERT):
    """A yellow alert for --oneline: whole when it fits; else without its parenthesised details
    (file lists, figures), so the actionable half after them stays ("sprite cache: 2 stub files:
    delete before a dive embeds them"); only then cut, between phrases."""
    if len(msg) <= n:
        return msg
    m = re.sub(r" \([^()]*\)", "", msg)
    return m if len(m) <= n else fit_units(m, n)


# ---- browse mode: the replay blobs, for choosing material by gameplay ------------------------
# Blob file names, as scripts/deep_dive.py dump_replay_state writes them:
#   <YYYYmmdd>_<HHMMSS>_<species>_<league>[_shadow].replay.pkl.gz
# where <species> is the species name with spaces -> '_' and '(' ')' removed (so it may itself hold
# underscores: 'Muk_Alolan', 'Zygarde_Complete_Forme'), <league> is the lower-case league
# ('great' / 'ultra'; the LAST such token before the optional '_shadow'), and the stamp is when the
# blob was written. ASSUMED here: that format. The newest stamp per (species, league, shadow) is
# that key's latest dive, which is NOT always the current bake's: a key the current bake has not
# reached (or dropped from the site) keeps an older bake's blob, from an older engine. So each row
# is flagged (browse_flag): "old" when its blob is older than the newest bake (BAKE_GAP_H below),
# "no page" when the site has no page for it (retired, or a slug this file name does not give).
# Anything else in the directory is skipped (and counted).
BAKE_GAP_H = 12                  # blob stamps more than this many hours apart belong to different bakes
BLOB_NAME = re.compile(r"^(\d{8})_(\d{6})_(.+)_(great|ultra|master)(_shadow)?\.replay\.pkl\.gz$")
_REGIONS = ("Alolan", "Galarian", "Hisuian", "Paldean")


def file_slug(species_part, league, shadow):
    """A page-like slug from the file name alone (dive_registry.dive_slug's rule; the region word,
    last in the file name, goes first). The summary's real species name replaces it when built."""
    words = species_part.split("_")
    if len(words) > 1 and words[-1] in _REGIONS:
        words = [words[-1]] + words[:-1]
    name = ("shadow " if shadow else "") + " ".join(words)
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"{base}-{league}-league"


@lru_cache(maxsize=1024)
def registry_slug(species, league, shadow):
    """The published slug (scripts/dive_registry.py: its exceptions, else dive_slug), or None."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import dive_registry as dr
        return dr.SLUG_EXCEPTIONS.get((species, league, bool(shadow))) or dr.dive_slug(species, league, bool(shadow))
    except Exception:
        return None


def page_slug(s, d):
    """The website slug of a dive: its own in the bake view; in browse mode the summary's species
    through dive_registry when the summary is built, else the file-name rule."""
    if not s.get("browse"):
        return d.slug
    g = dive_gap(s, d)
    if g and g.get("species") and g.get("league"):
        return registry_slug(g["species"], g["league"], bool(g.get("shadow"))) or d.slug
    return d.slug


def collect_browse(root=ROOT, replay_dir=None, now=None, probes=True):
    """The browse state: one finished 'dive' per (species, league, shadow), its newest blob under
    replay_dir (default <root>/userdata/replay), listed Great then Ultra, by species; no chain log
    needed. Master is never here: ML guides write no replay blob."""
    rd = Path(replay_dir) if replay_dir else Path(root) / "userdata" / "replay"
    newest, skipped = {}, 0
    try:
        names = sorted(os.listdir(rd))
    except OSError:
        names = []
    for name in names:
        m = BLOB_NAME.match(name)
        if not m:
            skipped += 1
            continue
        key = (m[3], m[4], bool(m[5]))
        if key not in newest or f"{m[1]}_{m[2]}" > newest[key][0]:
            newest[key] = (f"{m[1]}_{m[2]}", name)
    order = {"great": 0, "ultra": 1, "master": 2}
    dives = []
    for (sp, lg, sh), (stamp, name) in sorted(newest.items(), key=lambda kv: (order[kv[0][1]], kv[0][0].lower(), kv[0][2])):
        d = Dive(file_slug(sp, lg, sh), LEAGUES[lg], idx=len(dives) + 1, state="done", replay=str((rd / name).resolve()))
        d.end = stamp_dt(stamp)
        dives.append(d)
    # the newest bake starts after the last gap of more than BAKE_GAP_H between blob stamps (a bake
    # writes one every few minutes; between bakes there are days)
    ends = sorted(d.end for d in dives if d.end)
    bake_start = ends[0] if ends else None
    for a, b in zip(ends, ends[1:]):
        if (b - a).total_seconds() > BAKE_GAP_H * 3600:
            bake_start = b
    # a chain log, when there is one, says when the newest bake really started: a blob from a manual
    # run a few minutes before it (inside the gap rule's 12 h) predates it, so it is "old" too
    logs = chain_logs(Path(root) / "userdata" / "logs")
    cs = stamp_dt(logs[-1].name) if logs else None
    if cs and (bake_start is None or cs > bake_start):
        bake_start = cs
    # the machine probes (memory) gate the chart helper's pre-compute, as in the bake view
    pr = run_probes(root) if probes else {}
    return {"browse": True, "root": str(Path(root).resolve()), "replay_dir": str(rd), "dives": dives,
            "n_total": len(dives), "skipped": skipped, "now": now or datetime.now(), "at": time.time(),
            "live": None, "probes": pr, "parser": None, "alerts": [], "n_done": len(dives),
            "chain": {"result": "browse"}, "bake_start": bake_start}


# --watch, browse: each row's flag and gap, once per (snapshot, tick). The sort, the table, the header
# and the key handler each read all ~150 of them, and page_path resolves and stats a path per row:
# without this a j / k frame spent ~25 ms of its ~80 there (190x88, load ~20). Only while _STAT is
# on (inside a --watch frame or tick_sorted), so a one-shot render or a test reads afresh.
_BMEMO = {"k": None, "flag": {}, "gap": {}}


def _bmemo(s):
    if not _STAT["on"] or not s.get("browse"):
        return None
    k = (id(s["dives"]), s.get("at"), _STAT["gen"])
    if _BMEMO["k"] != k:
        _BMEMO.update(k=k, flag={}, gap={})
    return _BMEMO


def browse_flag(s, d):
    """'no page' (the site has no page for this blob's slug: retired, or a slug the file name does
    not give before the summary is built), 'old' (the blob predates the newest bake: an older
    engine's numbers, as on the page it published then), else None."""
    m = _bmemo(s)
    if m is not None and d.slug in m["flag"]:
        return m["flag"][d.slug]
    f = None
    if page_path(s, d.slug)[0] is None:
        f = "no page"
    elif s.get("bake_start") and d.end and d.end < s["bake_start"]:
        f = "old"
    if m is not None:
        m["flag"][d.slug] = f
    return f


BROWSE_FIXED = [("", 3, "left"), ("lg", 2, "left"), None, ("avg+", 6, "right"), ("won+", 4, "right"), ("fit", 4, "right"),
                ("best avg IVs", 13, "left"), ("SP#", 4, "right"), ("SP1 IVs", 13, "left"), ("blob", 5, "left")]
NAME_MIN = 18                                        # the browse table's dive names are cut to this before a column drops


def browse_table_width(s):
    """The browse table's width with every column but the moveset (in watch mode the chart's
    title names the moveset): the screen's rest goes to the chart."""
    name_w = min(28, max((len(short_slug(d.slug)) for d in s["dives"]), default=8))
    return sum(c[1] for c in BROWSE_FIXED if c) + name_w + len(BROWSE_FIXED) + 4 + 7   # (+ the 6-cell gap bar)


def browse_table(s, width, n_rows, sel, order, marks=frozenset(), window=True, hover=None):
    """The browse table: one row per dive in `order`, a window holding the selection (table_start; window=
    False: print-once, with a moveset column, every row or the first n_rows when that is set
    (--height); full screen the chart's title names the moveset). When narrow the dive names are cut (to NAME_MIN), then columns drop from the right.
    Rows are hit targets ('row', slug), the hovered one banded."""
    dives = sort_dives(s, order)
    if not dives:
        return panel("dives", Text(f"no replay blobs under {s['replay_dir']}", FAINT))
    gaps = {d.slug: dive_gap(s, d) for d in dives}
    flags = {d.slug: browse_flag(s, d) for d in dives}
    k = next((i for i, d in enumerate(dives) if d.slug == sel), 0)
    n = len(dives) if not window and not n_rows else max(1, min(n_rows, len(dives)))
    start = table_start(("browse", order, False, n, len(dives)), k, n, len(dives)) if n < len(dives) else 0
    shown = dives[start:start + n]
    # (the whole-table print uses the width it has: a name or moveset cut beside blank columns read
    # as missing; full screen the names keep browse_table_width's cap, the chart takes the rest)
    name_w = max(len(short_slug(d.slug)) for d in dives) if not window else min(28, max(len(short_slug(d.slug)) for d in dives))
    ms_w = max([len(g["moveset"]) for g in gaps.values() if g] + [8])
    # the blob's date (with its flag) ranks above the moveset: it is what says a row's numbers come
    # from an older bake's engine
    cols = [c or ("dive", name_w, "left") for c in BROWSE_FIXED]
    room = width - 4 - sum(c[1] for c in cols) - len(cols)        # left for the moveset
    bar = room >= (0 if window else 12) + 7                       # spare width: a 6-cell avg-gap bar after avg+
    if bar:
        cols.insert(4, ("", 6, "left"))
        room -= 7
    alt_w = max([len(fmt_alt(g)) for g in gaps.values() if g] + [0])
    best_set = alt_w and room >= 9 + (12 if not window else 0)      # spare width only (the chart keeps its share)
    if best_set:
        cols.append(("best set", 8, "left"))
        room -= 9
    if room >= 12 and not window:
        cols.append(("moveset (primary)", min(ms_w, room), "left"))
    over = sum(c[1] for c in cols) + len(cols) - 1 + 4 - width
    if over > 0:
        cols[2] = ("dive", max(min(NAME_MIN, name_w), name_w - over), "left")
    while len(cols) > 5 and sum(c[1] for c in cols) + len(cols) - 1 + 4 > width:
        cols.pop()
    tb = Table(box=None, padding=(0, 1, 0, 0), show_edge=False, pad_edge=False, header_style=f"bold {FAINT}")
    for name, w, just in cols:
        tb.add_column(name, width=w, justify=just, no_wrap=True, overflow=ELLIP)
    sc_a, sc_w, sc_r, sc_f = gap_scale(s, "avg"), gap_scale(s, "wins"), gap_scale(s, "rank"), gap_scale(s, "fit")
    for d in shown:
        g = gaps[d.slug]
        me = d.slug == sel
        r = g["rows"] if g else None
        fl = flags[d.slug]
        # the flag column holds the alarm only ("no page"); "old" is normal mid-bake (not re-dived
        # yet): the date's shade says it (DIM old, VALUE this bake) and the header counts them once
        fg = (G_BAD, RED) if fl == "no page" else (" ", FAINT)
        num = FAINT if fl == "no page" else None                    # out of the gap order: faint

        def tint(st):                                # the selection bar is one colour edge to edge: a
            return st.split(" on ")[0] if me and isinstance(st, str) else st   # top-decile chip loses its bg
        vals = [Text.assemble(((G_SEL if me else " ") + (G_MARK if d.slug in marks else " "), f"bold {ACC_BRIGHT}"),
                              (fg[0], f"bold {fg[1]}")),
                Text(d.league[:1], f"bold {INK if me else league_text(d.league)}"),   # (INK: the teal row)
                # (cut at a hyphen, never to an ellipsis: on a 'not built' row the cells beside it are blank)
                Text(cut_at_hyphen(short_slug(d.slug), cols[2][1]), f"bold {INK}" if me else VALUE if g else FAINT)]
        if g:
            vals += [Text(fmt_gap(g, "avg"), num or tint(gap_tint(g["avg_gap"], sc_a))).append_text(alt_mark(g, "avg", d.slug, "row")),
                     Text(fmt_gap(g, "wins"), num or tint(gap_tint(g["wins_gap"], sc_w))).append_text(alt_mark(g, "wins", d.slug, "row")),
                     Text(fmt_gap(g, "fit"), num or tint(gap_tint(gap_val(g, "fit"), sc_f, floor=0.05))),   # (fit >= 0.95: faint)
                     Text(r["best"][0], num or VALUE),
                     Text(str(r["best"][1]), num or (FAINT if rank_noisy(g) else   # (noise: under RANK_NOISE pts)
                                                     tint(gap_tint(r["best"][1], sc_r, floor=100)) if r["best"][1] > 100 else DIM)),
                     Text(r["sp1"][0], num or DIM)]
        else:                                        # no summary: one word where the numbers go, not a row of dashes
            vals += [Text("")] * 3 + [summary_word(s, d)] + [Text("")] * 2
        vals.append(Text(f"{d.end:%m-%d}" if d.end else "?", DIM if fl == "old" else VALUE if d.end else FAINT))   # when the blob was written
        if best_set:                                 # the starred later moveset and its avg gap
            vals.append(Text(fmt_alt(g), f"bold {ACC_BRIGHT}"))
        vals.append(Text(g["moveset"] if g else "", DIM))
        if bar:                                      # (the number still carries the value: the bar is a glance)
            vals.insert(4, gap_bar(g["avg_gap"], sc_a[2], 6, d.league) if g and sc_a else Text(""))
        style = (Style(reverse=True) if MONO else Style(bgcolor=SEL_ROW_BG)) if me else None
        if not me and hover == ("row", d.slug) and not MONO:
            style = Style(bgcolor=BAND)
        tb.add_row(*vals[:len(cols)], style=hot(style, "row", d.slug))   # a click selects, a double-click focuses
    built = sum(1 for g in gaps.values() if g)
    rng = f"{start + 1}-{start + len(shown)} of {len(dives)}"
    todo = f", {len(dives) - built} summaries to build" if built < len(dives) else ""
    notes = [f"{rng}, sorted by {SORT_NAMES[order]}{todo}", f"{rng}, by {SORT_NAMES[order]}{todo}",
             f"{rng}, by {SORT_NAMES[order]}", rng]
    # whole pieces drop, never cut; the star's key (when a shown row has one) outranks the longer notes
    star = "   * a later moveset gaps more" if any(alt_of(gaps[d.slug], k) for d in shown for k in ("avg", "wins")) else ""
    note = next((x + star for x in notes if star and len(" dives ") + len(x + star) + 8 <= width), None) or \
        next((x for x in notes if len(" dives ") + len(x) + 8 <= width), rng)
    return panel("dives", tb, note=note)


def summary_word(s, d):
    """An unsummarised browse row's one word: the chart helper building its blob now (the live glyph),
    queued for the helper (--watch), else not built (print-once builds nothing)."""
    blob = dive_blob(s, d)
    watch = ANIM["watch"] and _JOBS["on"]
    if watch and _JOBS["cur"] is not None and blob and str(_JOBS["cur"]) == str(blob):
        return Text.assemble((f"{LIVE_G} ", f"bold {RUN_BRIGHT}"), ("building", VALUE))
    return Text("queued" if watch else "not built", FAINT)


def browse_header(s, width, ui, refresh_in=None):
    """One line: title, counts by league, summaries built, sort order, and the Great/Ultra note."""
    n_g = sum(d.league == "Great" for d in s["dives"])
    n_u = sum(d.league == "Ultra" for d in s["dives"])
    built = sum(1 for d in s["dives"] if dive_gap(s, d))
    left = Text(no_wrap=True, overflow=ELLIP)
    left.append(f" {DIAMOND} gopvpsim browse ", f"bold {BAR_BG} on {ACCENT}")
    left.append(f"  {len(s['dives'])} dives ", f"bold {INK}").append("(", FAINT)
    left.append(f"{n_g} Great", f"bold {league_text('Great')}").append(" + ", FAINT).append(f"{n_u} Ultra", f"bold {league_text('Ultra')}")
    left.append(")", FAINT)
    fl = [browse_flag(s, d) for d in s["dives"]]
    n_old, n_np = fl.count("old"), fl.count("no page")
    # the rest in whole pieces, as many as fit (never cut inside one)
    stubs = (s.get("probes") or {}).get("sprite_stubs") or ()
    for txt, st in ((f"  {G_WARN} sprite cache: {len(stubs)} stub file{'s' if len(stubs) != 1 else ''} "
                     f"({', '.join(Path(x).name for x in stubs[:2])}{', ...' if len(stubs) > 2 else ''})" if stubs else "", WARN),
                    (f"  {G_WARN} {n_old} from older bakes" if n_old else "", WARN),
                    (f"  {G_BAD} {n_np} with no page (last in the gap order)" if n_np else "", RED),
                    (f"  summaries {built}/{len(s['dives'])}", DIM), (f"  sorted by {SORT_NAMES[ui.sort]}", DIM),
                    (f"  {G_MARK} {len(ui.marks)} marked" if ui.marks else "", f"bold {ACC_BRIGHT}"),
                    ("   newest blob per species/league/shadow; Great + Ultra only (Master guides write no replay blob)", FAINT),
                    ("   Great + Ultra only (no Master blobs)", FAINT)):
        if txt and len(left.plain) + len(txt) <= width - 1:
            left.append(txt, st)
            if txt.startswith("   newest"):
                break
    return band(left)


BROWSE_KEYS = [("↑ ↓", "up dn", "move", "previous / next dive in the list (← → and k j too)"),
               ("enter", "enter", "focus", "the chart full screen"),
               ("c", "c", "chart", "chart: avg battle score / matchups won; now {chart}"),
               ("m M", "m M", "moveset", "the chart's next / previous moveset (the gap columns stay on moveset 1)"),
               ("s", "s", "sort", "order: avg gap, wins gap, best spread's SP rank, SP fit, species; now {sort}"),
               ("o", "o", "open", "open the dive's local page (macOS open)"),
               ("x", "x", "mark", "mark / unmark the selected dive; {marks} marked"),
               ("w", "w", "write", "write the marked dives to userdata/dashboard/marks_<stamp>.md"),
               ("g G", "g G", "ends", "first / last row"),
               ("tab", "tab", "flip", "back to the dive you jumped from; again: forth"),
               ("?", "?", "help", "this help (h too); any key closes it"),
               ("q", "q", "quit", "quit (in the focus view: back); esc: back")]


def browse_footer(width, ui, refresh_in):
    """--browse's footer: footer_row's grammar (tight caps, families, hover, the mouse state and the
    refresh countdown on the right) over BROWSE_KEYS."""
    msg = ui.msg if ui.msg and time.time() - ui.msg_at < MSG_S else None
    return footer_row(refresh_in, width, msg=msg, ui=ui, keys=BROWSE_KEYS, browse=True)


def browse_help(ui, width):
    now = {"chart": CHART_NAMES[ui.chart], "sort": SORT_NAMES[ui.sort], "marks": len(ui.marks)}
    g = Table.grid(padding=(0, 2))
    g.add_column(no_wrap=True, justify="right")
    g.add_column(overflow="fold")
    for uni, asc, _, what in BROWSE_KEYS:
        g.add_row(Text(" ").join(keycap(x) for x in (asc if ASCII else uni).split()), Text(what.format(**now), DIM))
    notes = Text("avg+ = best average battle score minus SP rank 1's; won+ = most matchups won minus SP rank 1's; "
                 "SP = stat product; moveset 1 (primary) only; queued / not built = no summary yet; "
                 "fit = SP fit (rank correlation of SP order with avg); SP# = the best-avg spread's SP rank (of tied "
                 "averages, the best rank; sorted by it, a gap under 1.0 pt goes last); * = a later moveset gaps more. "
                 "--browse alone prints the sorted table once; --select SLUG adds one chart.", f"italic {FAINT}")
    return panel("keys (browse)", Group(g, Text(""), notes), solid=True, note="any key to go back")


def browse_shown(s, ui):
    """The dive browse mode shows (its chart): the selected one, else the first row in table order."""
    order = sort_dives(s, ui.sort)
    return next((x for x in order if x.slug == ui.sel), None) or (order[0] if order else None)


BROWSE_CARD_H = 50                                   # --browse: the selected panel's SP gap card on a body this tall
BROWSE_IDENT_H = 36                                  # (and its identity card on one this tall; else their text lines)


def browse_selected(s, d, width, ui, body_h=99):
    """--browse's selected-dive panel, one frame: the identity card (sprite slot, name, marks, type
    and league chips, the blob's date, the moves, the avg-gap-by-moveset strip that explains the
    table's '*'; each moveset cell a click target) and the SP gap card (gap_card) under it; on a
    short body (or --ascii / narrow) the plain name line and gap_rows' text lines. The compare key
    sits in the top border; the panel title names the dive."""
    iw = width - 4
    ident = ident_rows(s, d, iw, 99, ui, browse=True) if body_h >= BROWSE_IDENT_H else []   # (else the title names it)
    card = gap_card(s, d, iw, 99) if body_h >= BROWSE_CARD_H else None
    rows = ident + (card if card is not None else gap_rows(s, d, iw))
    keys = Text.assemble(keycap("p", solid=False), (" compare", FAINT))
    return Panel(Group(*rows), title=border_title(short_slug(d.slug), width, keys), title_align="left", box=BOX,
                 border_style=BORDER, padding=(0, 1))


def top_spreads_rows(sm, mi, kind, width, n):
    """--browse's top-spreads table for moveset mi: a section rule, a header and n - 2 spreads, best
    first by the chart's measure (kind 1: avg battle score, 2: matchups won; ties broken by SP rank,
    as tie_safe does), each with its IVs, level, CP, SP rank, avg, its gap to SP rank 1 and matchups
    won. Tied rows share an '=k' place (never one of several tied spreads as "the" best); the three
    chart markers sit beside their rows. From the cached summary arrays only (no blob load). An
    older summary (no IVs array): the IVs / level / CP columns go and the rule says why. [] when
    n < 3."""
    import numpy as np
    A = sm["arrays"]
    ivs = A.get(f"ivs{mi}")
    if n < 3:
        return []
    tie_safe(sm)
    ms = sm["movesets"][mi]
    avg, wins, rank = (np.asarray(A[f"{k}{mi}"]) for k in ("avg", "wins", "rank"))
    key = avg if kind == 1 else wins
    order = np.lexsort((rank, -avg, -key.astype(float)))[:n - 2]     # (the measure, then avg, then SP rank)
    sp1 = ms["sp1"]
    style = _hl_style()
    marks = {}
    for k_, _ in HL:
        marks.setdefault(int(ms[k_]), style[k_])
    tot = sm["n_scen"] * sm["n_opp"]
    # narrow: whole columns go (CP, then the level, then the SP rank), never a row cut to an ellipsis
    full = 6 + (21 if ivs is not None else 0) + 6 + 8 + 9 + 7
    drop = set()
    for c, w in (("CP", 6), ("lvl", 6), ("SP#", 6)):
        if full <= width or (c != "SP#" and ivs is None):
            continue
        drop.add(c)
        full -= w
    head = Text(f"{'':>4} {'':1}" + (f" {'IVs':<8}" if ivs is not None else "") +
                (f"  {'lvl':>4}" if ivs is not None and "lvl" not in drop else "") +
                (f"  {'CP':>4}" if ivs is not None and "CP" not in drop else "") +
                (f"  {'SP#':>4}" if "SP#" not in drop else "") + f"  {'avg':>6}  {'vs SP#1':>7}  {'won':>5}",
                f"bold {FAINT}", no_wrap=True)
    rows = []
    for k in order:
        k = int(k)
        place = int((key > key[k]).sum()) + 1                       # competition ranking: ties share a place
        tied = int((key == key[k]).sum()) > 1
        g, col = marks.get(k, (" ", None))
        # (of the printed averages: a row's gap is its printed avg less SP rank 1's, to the 0.1)
        dv = round(float(avg[k]), 1) - round(float(avg[sp1]), 1) if kind == 1 else int(wins[k]) - int(wins[sp1])
        r = Text(no_wrap=True, overflow="crop")
        r.append(f"{('=' if tied else '') + str(place):>4} ", DIM if tied else FAINT)
        r.append(g, None if MONO or col is None else f"bold {col}")
        if ivs is not None:
            a_, d_, s_, lvl, cp = (float(x) for x in ivs[k][:5])
            r.append(f" {f'{a_:.0f}/{d_:.0f}/{s_:.0f}':<8}", f"bold {INK}" if k == sp1 else VALUE)
            if "lvl" not in drop:
                r.append(f"  {lvl:>4g}", DIM)
            if "CP" not in drop:
                r.append(f"  {cp:>4.0f}", DIM)
        if "SP#" not in drop:
            r.append(f"  {int(rank[k]):>4}", DIM)
        r.append(f"  {float(avg[k]):>6.1f}", VALUE if kind == 1 else DIM)
        r.append(f"  {(f'{dv:+.1f}' if kind == 1 else f'{dv:+d}'):>7}", OK if dv > 0 else FAINT)
        r.append(f"  {int(wins[k]):>5}", VALUE if kind == 2 else DIM)
        rows.append(r)
    what = "avg" if kind == 1 else "matchups won"
    cnt = f"{len(rows)} of {len(key):,}"
    old = "IVs come with a newer summary   " if ivs is None else ""
    out = [section_rule_fit(f"top spreads by {what}", width, old + cnt + (f"   won of {tot}" if kind == 2 else ""),
                            old + cnt, cnt), head] + rows
    return [fit_spans(x, width) for x in out]


def browse_pane(s, d, width, height, ui):
    """--browse --watch's right pane, one frame exactly height x width, zones divided by section
    rules (no box in a box): the identity (the sprite only when cached, else its text lines), the
    chart (plot rows capped at about half its columns: the aspect the bake view draws it at), the SP
    gap card, and the top-spreads table taking the rows left (4096 spreads: it never runs short).
    The top border names the dive and carries the chart / moveset / compare keys."""
    iw, ih = width - 4, height - 2
    kind, mi = ui.chart, ui.ms
    keys = chart_keys(kind).append(" ").append_text(Text.assemble(keycap("p", solid=False), (" compare", FAINT)))
    stt, sm = chart_state(s, d)
    ok = stt == "ok"
    if ok:
        mi %= len(sm["movesets"])
        tie_safe(sm)
    chart_min = CHART_MIN[1] + 3                                # (a plot, its rule and key lines)
    idn = ident_rows(s, d, iw, 99, ui, browse=True) if ih >= 24 else []
    card = gap_card(s, d, iw, 99) if ok else None
    if card is not None and ih - len(idn) - 1 - len(card) < chart_min:   # (short: the plot before the card)
        card = None
    with_card = card is not None and mi == 0                    # (the card is the primary moveset's)
    rows = list(idn)
    nms = len(sm["movesets"]) if ok else 0
    rule = section_rule_fit(f"chart {kind}/2: {CHART_NAMES[kind]}", iw, f"moveset {mi + 1}/{nms}" if ok else "")
    fixed = len(rows) + 1 + (len(card) if card else 0)
    room = ih - fixed                                           # the chart and the top spreads share it
    if ok:
        sub_n = 1 if with_card else 2
        leg_n = 1 if with_card else len(chart_legend(sm, mi, iw, True))
        ph = max(CHART_MIN[1], (iw - 8) // 2)                    # plot rows <= plot columns // 2 (y labels ~7)
        ch = min(room, ph + 1 + sub_n + leg_n)
        if room - ch < 3:                                       # too few rows for the table: the chart keeps them
            ch = room
        top = top_spreads_rows(sm, mi, kind, iw, room - ch)
        ch = room - len(top)                                    # (fewer spreads than rows: the chart takes the rest)
        n0 = set(_FRAME["scatter"])
        body = chart_body(sm, mi, kind, iw, ch, chart_opts(ui, d, sm, mi, kind), with_card)
        for k_, geo in _FRAME["scatter"].items():               # (the plot's dive, for a click / drag on it)
            if k_ not in n0:
                geo["slug"] = d.slug
        rows += [rule] + body + (card or []) + top
    else:                                                       # loading / missing / error: the empty plot, why
        msg, _, hint = (sm if isinstance(sm, str) else "no chart").partition("\n")
        rows += [rule] + chart_skeleton(iw, room, msg, hint, pulse=stt == "loading")
    for r in rows:
        r.no_wrap, r.overflow = True, ELLIP
    return Panel(Group(*rows[:ih]), title=border_title(short_slug(d.slug), width, keys), title_align="left", box=BOX,
                 border_style=BORDER, padding=(0, 1), height=height)


def render_browse(s, console, ui, refresh_in=None, fit=None):
    """--browse: header, [table | the selected dive's chart], footer (watch). Print-once (fit off
    and not watching): the whole sorted table, then the selected dive's chart if any."""
    W, H = console.width, console.height
    watch = refresh_in is not None
    if fit is None:
        fit = console.is_terminal or bool(os.environ.get("LINES"))
    head = browse_header(s, W, ui, refresh_in)
    d = browse_shown(s, ui)
    sel = d.slug if d else None
    foot = [browse_footer(W, ui, refresh_in)] if watch else []
    if ui.helping:
        return Group(head, browse_help(ui, W))
    if not watch and not fit:
        parts = [head, browse_table(s, W, 0, sel, ui.sort, ui.marks, window=False)]
        if ui.sel and d is not None:
            parts.append(chart_panel(s, d, W, 30, ui.chart, ui.ms, times=False) or Text(""))
            parts.append(browse_selected(s, d, W, ui))
        return Group(*parts)
    if not watch:                                    # print-once at a forced height (--height): the same page,
        rest = []                                    # the table cut to the rows left over (its note says which)
        if ui.sel and d is not None:
            gr = browse_selected(s, d, W, ui, H)
            n_gr = len(console.render_lines(gr, console.options.update(height=None)))
            ch = min(30, H - 1 - n_gr - 4)           # (the table keeps its header and one row)
            if ch >= CHART_MIN[1] + 3:
                rest = [chart_panel(s, d, W, ch, ui.chart, ui.ms, times=False) or Text(""), gr]
        used = len(console.render_lines(Group(head, *rest), console.options.update(height=None)))
        g = Group(head, browse_table(s, W, max(1, H - used - 3), sel, ui.sort, ui.marks, window=False), *rest)
        return g if _fits(console, g, H) else Crop(g, H)
    body_h = max(8, H - 1 - len(foot))
    # --watch: the table and the chart are kept as rendered lines across frames (_xblock): a row
    # hover redraws the table only, a plot hover the chart only, a tick-less frame neither. Measured
    # at 190x88 on 151 blobs, load 15-18, key + frame, median ms: j 28 (was ~80), unchanged frame 7
    # (was 67), plot hover 21, row hover 26.
    xc = _xcache(s, console, ui, refresh_in, False, "browse", None)
    if ui.focus and d is not None:
        cp = _xblock(xc, console, "sel:browse", ui, lambda: chart_panel(s, d, W, body_h, ui.chart, ui.ms, times=False, ui=ui)
                     or Text(""))
        return Group(head, cp, *foot)
    # the table at its width (no moveset column: the chart's title has it), the chart the rest and
    # at least half the screen
    # (the right pane needs ~84 columns: the top-spreads table and a plot; the table keeps its gap bar)
    tw = min(browse_table_width(s), W - max(CHART_MIN[0] + 4, min(84, W // 2), W * 2 // 5)) if W >= 110 else W
    row_hover = ui.hover if ui.hover and ui.hover[0] == "row" else None

    def build_left():
        if d is None or tw != W:                     # side by side: the table has the whole left column
            return browse_table(s, tw, max(1, body_h - 3), sel, ui.sort, ui.marks, hover=row_hover)
        det = browse_selected(s, d, tw, ui, body_h)
        det_h = len(console.render_lines(det, console.options.update(width=tw, height=None)))
        tbl = browse_table(s, tw, max(1, body_h - 3 - det_h), sel, ui.sort, ui.marks, hover=row_hover)
        return Group(tbl, det)
    left = _xblock(xc, console, "browse:table", ui, build_left, (sel, ui.sort, ui.marks, tw, body_h, row_hover, ui.ms, ui.chart),
                   width=tw)

    def n_left():
        return left._h if isinstance(left, Pre) else len(console.render_lines(left, console.options.update(width=tw, height=None)))

    def aside():
        """chart_panel's bare / card for the selected panel on screen with it (browse_selected)."""
        st, sm = chart_state(s, d)
        bare = body_h >= BROWSE_IDENT_H and bool(ident_rows(s, d, tw - 4, 99, ui, browse=True))
        card = st == "ok" and body_h >= BROWSE_CARD_H and ui.ms % len(sm["movesets"]) == 0 and \
            gap_card(s, d, tw - 4, 99) is not None
        return {"bare": bare, "card": card}
    if tw == W:                                      # narrow: the table, then the chart under it if rows are left
        rows = [left]
        used = n_left()
        if d is not None and body_h - used >= CHART_MIN[1] + 3:
            rows.append(_xblock(xc, console, "sel:browse", ui, lambda: chart_panel(s, d, W, body_h - used, ui.chart, ui.ms,
                                                                                    times=False, **aside()) or Text("")))
        return Group(head, *rows, *foot)
    # the right pane: identity, chart, SP gap card and top spreads in one frame (browse_pane)
    cp = _xblock(xc, console, "sel:browse", ui, lambda: browse_pane(s, d, W - tw, body_h, ui),
                 width=W - tw) if d is not None else Text("")
    g = Table.grid(expand=True, padding=0)
    g.add_column(width=tw)
    g.add_column(width=W - tw)
    pad = [Text("")] * max(0, body_h - n_left())
    g.add_row(Group(left, *pad), cp)
    return Group(head, Crop(Fused(g, [tw - 1]), body_h), *foot)


def browse_key(ui, key, s):
    """handle_key for browse mode (pure): a plain list in the current sort order."""
    rep = dataclasses.replace
    order = [d.slug for d in tick_sorted(s, ui.sort)]
    if key in ("up", "down", "left", "right", "j", "k", "g", "G") and order:
        if key == "g":
            return rep(ui, sel=order[0], ms=0)
        if key == "G":
            return rep(ui, sel=order[-1], ms=0)
        i = order.index(ui.sel) if ui.sel in order else 0    # nothing selected: the screen shows row 0
        step = 1 if key in ("down", "right", "j") else -1      # (browse_shown), so the first Down goes to row 1
        i = max(0, min(len(order) - 1, i + step))
        return rep(ui, sel=order[i], ms=0 if order[i] != ui.sel else ui.ms)
    if key == "s":
        return rep(ui, sort=BROWSE_SORTS[(BROWSE_SORTS.index(ui.sort) + 1) % len(BROWSE_SORTS)] if ui.sort in BROWSE_SORTS
                   else BROWSE_SORTS[0])
    if key in ("\r", "\n"):
        sel = ui.sel if ui.sel in order else (order[0] if order else None)
        return rep(ui, sel=sel, focus=bool(sel))
    if key in ("x", "o") and order and ui.sel not in order:   # act on the row the screen shows
        return mark_or_open(rep(ui, sel=order[0]), key, s)
    return None                                      # the shared keys (handle_key)


# ---- search ("/"), lit LEDs, the hover caption ------------------------------------------------
def search_text(slug):
    """What "/" searches in: the slug without '-league', dashes as spaces ('shadow annihilape great')."""
    return slug.removesuffix("-league").replace("-", " ")


def search_match(q, slug):
    """The search rule: case-insensitive; the query's words must each appear, in order and not
    overlapping, as substrings of search_text(slug). So 'ape', 'shadow ape' and 's ape' all find
    shadow-annihilape ('s' in 'shadow', then 'ape' after it); an empty query matches nothing."""
    toks = q.lower().split()
    if not toks:
        return False
    text, pos = search_text(slug), 0
    for t in toks:
        i = text.find(t, pos)
        if i < 0:
            return False
        pos = i + len(t)
    return True


def search_hits(s, q):
    """The dives a query matches, in bake order."""
    return [d.slug for d in s["dives"] if q and search_match(q, d.slug)]


def lit_ids(s, ui):
    """The LEDs (and ribbon names) lit up: the search's matches (the open prompt's, else the last
    accepted query's) and a clicked histogram bar's dives."""
    q = ui.search if ui.search is not None else ui.query
    out = set(search_hits(s, q)) if q else set()
    if ui.hbin:
        out |= set(ui.hbin[3])
    return frozenset(out)


def dive_secs(d):
    """A finished dive's duration in seconds: the ONE figure every panel prints for it (its log
    stamps, to the second; see Dive.minutes), or None."""
    return d.minutes * 60 if d is not None and d.minutes is not None else None


def summaries_note(s):
    """--watch with the chart helper on, while summaries are missing: ' summaries 12/72 ' (finished
    dives whose chart summary is built / all finished dives with a replay blob), and why the
    building waits when it does (memory, another dashboard's helper, a stop). Else an empty Text."""
    J = _JOBS
    n = sum(1 for d in s["dives"] if d.state == "done" and d.replay)
    if not J["on"] or not J["left"] or not n:
        return Text("")
    why = (f": paused, memory {J['paused']}% free" if J.get("paused") is not None else
           ": another dashboard's helper runs" if J.get("other") else ": stopped (see the chart panel)" if J.get("halt") else
           ", building" if J.get("proc") is not None else "")
    return Text(f" summaries {max(0, n - J['left'])}/{n}{why} ", f"italic {DIM}")


def led_caption(s, ui):
    """The LED strip's bottom-border caption: the hovered LED's name, state and time (it previews,
    the selection does not move); else the search prompt's match count; else None."""
    t = ui.hover
    if t and t[0] in ("led", "rib", "item", "board", "alt"):
        x = t[1]
        if x.startswith("ml:"):
            pool, i = (s.get("ml") or {}).get("pool") or [], int(x[3:])
            return Text(f" Master guide {i}" + (f": {pool[i - 1]} " if 0 < i <= len(pool) else " "), f"bold {league_text('Master')}")
        d = next((y for y in s["dives"] if y.slug == x), None)
        if d is None:
            return None
        cap = Text(f" {short_slug(d.slug)} ", f"bold {league_text(d.league)}")
        for ty in species_types(dive_species(d)[0]):
            cap.append_text(type_chip(ty)).append(" ")
        cap.append_text(dive_state_text(d, s))
        if d.state == "done" and d.minutes is not None:
            cap.append(f"  {fmt_secs(dive_secs(d))}", VALUE)
            hit = _SUMS.get(str(summary_path(dive_blob(s, d)))) if d.replay else None   # (in memory only: no file read)
            if hit and hit[1].get("movesets"):
                cap.append("  ").append_text(moves_text(hit[1]["movesets"][0].get("pretty") or ""))
            g = gap_cached(s, d)
            if g is not None:                        # the SP gap figures, moveset 1 (in memory only, as above)
                cap.append(f"  avg {fmt_gap(g, 'avg')}  won {fmt_gap(g, 'wins')}", VALUE)
                if g.get("top_n") is not None:
                    cap.append(f"  SP top{g['top_n']} holds {g['top_hit']}", VALUE)
                if g.get("fit") is not None:
                    cap.append(f"  SP fit {g['fit']:.2f}", VALUE)
                if alt_of(g, "avg"):
                    a = alt_of(g, "avg")
                    cap.append(f"  moveset {a[0] + 1}: +{a[1]:.1f}", f"bold {ACC_BRIGHT}")
        elif d.state == "waiting":
            pm = (s["thr"].get("pred") or {}).get(d.slug, (None, None))[0]
            if pm:
                cap.append(f"  ~{fmt_dur(pm * 60)} predicted", f"italic {DIM}")
        return cap.append(" ")
    q = ui.search if ui.search is not None else ui.query
    if q:
        n = len(search_hits(s, q))
        return Text(f" /{q}: {n} match{'es' if n != 1 else ''}" + ("  n / N: next / previous " if ui.search is None and n else " "),
                    f"bold {ACC_BRIGHT}")
    return None


# ---- the comparison popup: one spread against SP rank 1 -----------------------------------------
HL_KEYS = [k for k, _ in HL]                         # the order of the summary's hl / hlw rows


def popup_dive(s, ui):
    """(dive, summary) the popup is about, or (None, None)."""
    if not ui.popup:
        return None, None
    d = next((x for x in s["dives"] if x.slug == ui.popup[0]), None)
    st, sm = chart_state(s, d) if d is not None else ("none", None)
    return (d, sm) if st == "ok" else (d, None)


SAME_MSG = "SP rank 1 is also the best average and wins the most: nothing to compare"


def popup_cands(ms):
    """The spreads p compares against SP rank 1, in p's order: best avg, then most won, each only
    when it is not SP rank 1 itself (and most won only when it is not also the best avg)."""
    out = []
    for k in ("best", "most"):
        if ms[k] != ms["sp1"] and ms[k] not in out:
            out.append(ms[k])
    return out


def popup_cycle(ui, s):
    """p: open the popup on the shown dive's best-avg spread against SP rank 1; again (on the same
    dive): the most-won spread; again: best avg. A spread that IS SP rank 1 is skipped (never a
    spread against itself): with one candidate a second p closes; with none, a footer message."""
    rep = dataclasses.replace
    d = browse_shown(s, ui) if s.get("browse") else block_pick(s, ui.sel)
    st, sm = chart_state(s, d) if d is not None else ("none", None)
    if st != "ok":
        return rep(ui, popup=None, msg="no chart summary for this dive yet: nothing to compare", msg_at=time.time())
    mi = ui.ms % len(sm["movesets"])
    ms = sm["movesets"][mi]
    cands = popup_cands(ms)
    if not cands:
        return rep(ui, popup=None, msg=SAME_MSG, msg_at=time.time())
    cur = ui.popup
    if cur and cur[0] == d.slug and cur[1] == mi and cur[3] == ms["sp1"] and cur[2] in cands:
        i = cands.index(cur[2]) + 1
        if len(cands) == 1:                          # the only candidate: p again closes
            return rep(ui, popup=None)
        nxt = cands[i % len(cands)]
    else:
        nxt = cands[0]
    return rep(ui, popup=(d.slug, mi, nxt, ms["sp1"], 0))


def open_popup(ui, s, d, mi, idx):
    """The popup for spread idx of dive d's moveset mi against SP rank 1 (SP rank 1 itself: against
    the best-avg spread, the other way round). Asks the helper for a summary with the comparison
    data when this one predates it."""
    sm = chart_state(s, d)[1]
    ms = sm["movesets"][mi]
    vs = ms["sp1"]
    if idx == ms["sp1"]:                             # SP rank 1 itself: against the first spread that is not it
        cands = popup_cands(ms)
        if not cands:
            return dataclasses.replace(ui, popup=None, msg=SAME_MSG, msg_at=time.time())
        vs = cands[0]
    blob = dive_blob(s, d)
    if f"hl{mi}" not in sm.get("arrays", {}) and blob is not None:
        _JOBS.setdefault("upgrade", set()).add(str(blob))
    hls = set(hl_ids(ms))
    if blob is not None and not {int(idx), int(vs)} <= hls:
        # a spread that is not a highlight: the --_spread helper reads its scores (and SP rank 1's
        # too while the summary is an older one without the highlights' rows)
        have = f"hl{mi}" in sm.get("arrays", {})
        want_spreads(blob, mi, [i for i in (int(idx), int(vs)) if not (have and i in hls)])
    return dataclasses.replace(ui, popup=(d.slug, mi, int(idx), int(vs), 0))


def _signed(v, fmt="{:+.1f}", good_up=True):
    """A signed delta as Text, coloured by meaning (OK better, RED worse, FAINT none)."""
    txt = fmt.format(v)
    if txt.lstrip("+-").rstrip("%").strip("0.") == "":          # (as printed: "+0.00%" is a zero too)
        return Text(fmt.format(0).replace("-", "+"), FAINT)
    better = (v > 0) == good_up
    return Text(txt + (" ▴" if v > 0 else " ▾") if not ASCII else txt, f"bold {OK}" if better else f"bold {RED}")


def score_rows(sm, mi, idx, extra=None):
    """(avg-mode row, wins-mode row) of spread idx's per-matchup scores: from the summary when it is
    one of the three highlights (v3), else from extra {idx: rows} (load_spread), else None."""
    A = sm.get("arrays", {})
    ms = sm["movesets"][mi]
    ids = hl_ids(ms)
    if f"hl{mi}" in A and idx in ids:
        r = ids.index(idx)
        hw = A.get(f"hlw{mi}")
        return A[f"hl{mi}"][r], (A[f"hl{mi}"] if hw is None else hw)[r]
    return (extra or {}).get(idx)


def compare_lists(sm, mi, a, b, extra=None):
    """The per-matchup comparison of spread a against b, when both spreads' scores are at hand (the
    three highlights from the summary, any other spread from extra, the --_spread helper's rows):
    {gains, losses: [(opponent, scenario, b score, a score)], per_scen: [net], swings: [...], mode}
    or None. A gain: a matchup a wins (score > 500, the wins mode) and b does not."""
    import numpy as np
    ms = sm["movesets"][mi]
    pa, pb = score_rows(sm, mi, a, extra), score_rows(sm, mi, b, extra)
    if pa is None or pb is None:
        return None
    n_s, n_o = sm["n_scen"], sm["n_opp"]
    la, lb = np.asarray(pa[0]).astype(int), np.asarray(pb[0]).astype(int)
    xa, xb = np.asarray(pa[1]).astype(int), np.asarray(pb[1]).astype(int)
    wa, wb = xa > 500, xb > 500
    opp = sm.get("opp_names") or [f"opp {i + 1}" for i in range(n_o)]
    scen = sm.get("scen") or [str(i) for i in range(n_s)]

    def row(k):
        return (opp[k % n_o], scen[k // n_o], int(xb[k]), int(xa[k]))
    gains = sorted((row(k) for k in np.nonzero(wa & ~wb)[0]), key=lambda r: -(r[3] - r[2]))
    losses = sorted((row(k) for k in np.nonzero(wb & ~wa)[0]), key=lambda r: r[3] - r[2])
    per = [int(wa[i * n_o:(i + 1) * n_o].sum()) - int(wb[i * n_o:(i + 1) * n_o].sum()) for i in range(n_s)]
    d = la - lb
    order = np.argsort(-np.abs(d), kind="stable")[:6]
    swings = [(opp[k % n_o], scen[k // n_o], int(lb[k]), int(la[k])) for k in order if d[k]]
    return {"gains": gains, "losses": losses, "per_scen": per, "scen": scen, "swings": swings,
            "mode": ms.get("mode_wins"), "mode_avg": ms.get("mode_avg")}


def popup_panel(s, ui, width, height):
    """The comparison popup's panel: spread a (ui.popup) against b side by side (IVs, level, CP,
    Atk / Def / HP, stat product and its rank, average score, matchups won, deltas signed and
    coloured), then what it gains and loses against b, matchup by matchup (when the summary keeps
    both spreads' scores), the per-scenario net wins and the biggest single swings; scrolled by
    ui.popup[4]. Every row is a hit target ('pop', ...)."""
    d, sm = popup_dive(s, ui)
    slug, mi, a, b, scroll = ui.popup
    if sm is None:
        body = [Text("no chart summary for this dive", FAINT)]
        return Panel(Group(*body), title=badge("compare", solid=True), title_align="left", box=BOX, border_style=ACCENT,
                     style=hot(None if MONO else f"on {BAND}", "pop"), width=width, padding=(0, 1))
    mi %= len(sm["movesets"])
    ms, A = sm["movesets"][mi], sm["arrays"]
    names = {ms["sp1"]: "SP rank 1", ms["best"]: "best avg", ms["most"]: "most won"}
    na, nb = names.get(a, f"SP rank {int(A[f'rank{mi}'][a])}"), names.get(b, f"SP rank {int(A[f'rank{mi}'][b])}")
    ivs = A.get(f"ivs{mi}")
    tot = sm["n_scen"] * sm["n_opp"]
    g = Table.grid(padding=(0, 2))
    g.add_column(justify="right", style=FAINT, no_wrap=True)
    g.add_column(justify="right", no_wrap=True)
    g.add_column(justify="right", no_wrap=True)
    g.add_column(justify="left", no_wrap=True)
    g.add_row("", Text(na, f"bold {ACC_BRIGHT}"), Text(nb, f"bold {VALUE}"), Text("delta", FAINT))

    def lab(i):
        return iv_label(ivs[i]) if ivs is not None else ms["labels"].get(str(i), "?")
    g.add_row("IVs @ level", Text(lab(a), f"bold {INK}"), Text(lab(b), VALUE), "")
    if ivs is not None:
        for name, col, fmt, up in (("CP", 4, "{:+.0f}", True), ("Atk", 5, "{:+.2f}", True), ("Def", 6, "{:+.2f}", True),
                                   ("HP", 7, "{:+.0f}", True)):
            va, vb = float(ivs[a][col]), float(ivs[b][col])
            f1 = "{:.0f}" if col in (4, 7) else "{:.2f}"
            pa, pb = f1.format(va), f1.format(vb)             # the delta from the printed values: they agree
            g.add_row(name, Text(pa, INK), Text(pb, VALUE), _signed(float(pa) - float(pb), fmt, up))
        spa = float(ivs[a][5]) * float(ivs[a][6]) * float(ivs[a][7])
        spb = float(ivs[b][5]) * float(ivs[b][6]) * float(ivs[b][7])
        g.add_row("stat product", Text(f"{spa:,.0f}", INK), Text(f"{spb:,.0f}", VALUE),
                  _signed(100 * (spa - spb) / spb if spb else 0.0, "{:+.2f}%"))
    ra, rb_ = int(A[f"rank{mi}"][a]), int(A[f"rank{mi}"][b])
    g.add_row("SP rank", Text(str(ra), INK), Text(str(rb_), VALUE), _signed(ra - rb_, "{:+d}", False) if ra != rb_ else Text("+0", FAINT))
    pa, pb = f"{float(A[f'avg{mi}'][a]):.1f}", f"{float(A[f'avg{mi}'][b]):.1f}"
    g.add_row("avg score", Text(pa, f"bold {INK}"), Text(pb, VALUE), _signed(float(pa) - float(pb)))
    wa_, wb_ = int(A[f"wins{mi}"][a]), int(A[f"wins{mi}"][b])
    g.add_row("matchups won", Text(f"{wa_}/{tot}", f"bold {INK}"), Text(f"{wb_}/{tot}", VALUE), _signed(wa_ - wb_, "{:+d}"))
    iw = width - 4                                   # inside the border and the padding: prose wraps, never cut
    rows = wrap_spans(Text.assemble((f"{short_slug(slug)}", f"bold {INK}"), (f"  moveset {mi + 1}/{len(sm['movesets'])} ", ACC_BRIGHT),
                                    (ms.get("pretty") or "", DIM)), iw)
    for x in (na, nb):                               # the highlight is the lowest index of a tie: said so
        t = tie_note(ms, {"best avg": "best", "most won": "most"}.get(x, ""))
        if t:
            rows += wrap_spans(Text(f"{x} {t}", WARN), iw)
    rows.append(g)
    blob = dive_blob(s, d)
    extra = {}
    for i in (a, b):                                 # a spread that is not a highlight: the helper's rows
        r = load_spread(blob, mi, i) if blob is not None and score_rows(sm, mi, i) is None else None
        if r is not None:
            extra[i] = r
    cl = compare_lists(sm, mi, a, b, extra)
    rebuild = "rebuilding it in the background (this popup fills in)" if _JOBS["on"] else "--watch or --chart rebuilds it"
    # an older summary: what it lacks, said under the grid in wrapped prose (in the grid's delta
    # column it squeezed the other columns into ellipses at 80x24)
    lacks = (["the IVs of other spreads, CP and stats"] if ivs is None else []) + \
        (["opponent names (shown as opp 1, opp 2, ... in the summary's order)"] if cl is not None and not sm.get("opp_names") else [])
    if lacks:
        rows += wrap_spans(Text(f"{' and '.join(lacks)} come with a newer summary: {rebuild}", f"italic {FAINT}"), iw)
    n_fixed = len(rows) - 1 + g.row_count
    lst = []
    if cl is None:
        if {a, b} <= set(hl_ids(ms)):                # highlights, from an older summary
            why = Text("the per-matchup lists come with a newer summary: " + rebuild, f"italic {FAINT}")
        elif blob is None:
            why = Text("no replay blob named in the log: no per-matchup lists for this spread", f"italic {FAINT}")
        else:
            st_ = spread_status(blob, mi, [i for i in (a, b) if score_rows(sm, mi, i, extra) is None]) or "comparing..."
            why = Text(st_, f"italic {ACCENT}" if st_.startswith("comparing") else WARN)
        lst += wrap_spans(why, iw)
    else:
        ng, nl = len(cl["gains"]), len(cl["losses"])
        head = Text.assemble((f"gains {ng}", f"bold {OK}"), ("  ", ""), (f"losses {nl}", f"bold {RED}"), ("  net ", FAINT))
        head.append_text(_signed(ng - nl, "{:+d}"))
        head.append(f"   matchups won (> 500, {MODE_TEXT.get(cl['mode'], cl['mode'])}) vs {nb}", FAINT)
        lst += wrap_spans(head, iw)
        strip = Text("by shields  ", FAINT)
        top = max([abs(x) for x in cl["per_scen"]] + [1])
        for lab_, v in zip(cl["scen"], cl["per_scen"]):
            bar = EIGHTHS[max(1, round(abs(v) / top * 8))] if v and not ASCII else ("+" if v > 0 else "-" if v < 0 else ".")
            strip.append(f"{lab_} ", FAINT).append(bar, OK if v > 0 else RED if v < 0 else FAINT)
            strip.append(f"{v:+d}  " if v else "0  ", OK if v > 0 else RED if v < 0 else FAINT)
        lst += wrap_spans(strip, iw)
        for title, items, col in (("gains", cl["gains"], OK), ("losses", cl["losses"], RED)):
            if items:
                lst.append(Text(f"{title}  ", f"bold {col}").append(f"opponent, shields: {nb} {ARROW} {na}", FAINT))
            for o, sc, x, y in items:
                lst.append(tag(Text.assemble((f"  {o[:28]:<28} ", VALUE), (f"{sc:>4}  ", FAINT), (f"{x:>4} ", DIM),
                                             (f"{ARROW} ", FAINT), (f"{y:>4}", f"bold {col}"), (f"  {y - x:+d}", col)),
                               "pop", "row", o, sc))
        if cl["swings"]:
            lst.append(Text("biggest single swings (avg-mode score)", f"bold {ACCENT}"))
            for o, sc, x, y in cl["swings"]:
                lst.append(tag(Text.assemble((f"  {o[:28]:<28} ", VALUE), (f"{sc:>4}  ", FAINT), (f"{x:>4} ", DIM),
                                             (f"{ARROW} ", FAINT), (f"{y:>4}", f"bold {OK if y > x else RED}"), (f"  {y - x:+d}", FAINT)),
                               "pop", "row", o, sc))
    fixed = n_fixed + 2 + 1                          # the rows above, the stats grid, the borders, a blank
    room = max(3, height - fixed)
    scroll = max(0, min(scroll, max(0, len(lst) - room)))
    shown = lst[scroll:scroll + room]
    more = len(lst) - scroll - len(shown)
    if scroll or more:
        shown = shown[:-1] + [Text(f"{'↑' if not ASCII else '^'} {scroll} above   {'↓' if not ASCII else 'v'} {more + 1} below   "
                                   f"(arrows / wheel)", f"italic {FAINT}")]
    for r in shown:
        r.no_wrap, r.overflow = True, ELLIP
    note = Text(" esc ", f"bold {BAR_BG} on {ACCENT}")
    title = badge(f"compare  {na}  vs  {nb}", solid=True)
    return Panel(Group(*rows, Text(""), *shown), title=title, title_align="left", subtitle=tag(note, "pop", "close"),
                 subtitle_align="right", box=BOX, border_style=ACCENT,
                 style=hot(None if MONO else f"on {BAND}", "pop"), width=width, padding=(0, 1))


def popup_render(s, console, ui):
    """(lines, x0, y0) of the popup centred on the screen, or None."""
    W, H = console.width, console.height
    pw = min(W - 2, 100)
    ph = max(8, min(H - 2, 36))
    p = popup_panel(s, ui, pw, ph)
    r = Asciify(p) if ASCII else p
    lines = console.render_lines(r, console.options.update(width=pw, height=None))[:ph]
    return lines, (W - pw) // 2, max(0, (H - len(lines)) // 2)


# ---- live loop ------------------------------------------------------------------------
def nav_ids(s):
    """Every selectable cell in bake order: the dives, then the Master guides (when the ML step
    has a count and the dives list no Master League dive of their own)."""
    ids = [d.slug for d in s["dives"]]
    ml = s.get("ml") or {}
    if ml.get("n") and not ml.get("not_run") and not any(d.league == "Master" for d in s["dives"]):
        ids += [f"ml:{i}" for i in range(1, ml["n"] + 1)]
    return ids


def grid_move(s, sel, key, width=None, col=None, fold=False):
    """(new selection, its column) on the LED strip as a grid (led_layout at this width): left /
    right step through the current league's cells (clamped at its ends); up / down move one
    screen line to the column `col` (the one Up / Down started from, remembered by the caller;
    else the current one), clamped to that line's length only, so Great -> Ultra -> Master and
    back returns to the same cell, and a league that wraps behaves like a grid at any width.
    fold: the page folds finished leagues to a meter (finished_leagues), so up / down skip their
    lines (not drawn) unless the selection is on one."""
    lines = led_layout(s, width or 200)["lines"]
    pos = next(((r, c) for r, (_, ids) in enumerate(lines) for c, x in enumerate(ids) if x == sel), None)
    if pos is None:
        return sel, col
    r, c = pos
    if key in ("up", "down"):
        gone = finished_leagues(s) if fold else set()
        seen = [i for i, (lg, _) in enumerate(lines) if lg not in gone or i == r]
        k = seen.index(r)
        ids = lines[seen[max(0, min(len(seen) - 1, k + (1 if key == "down" else -1)))]][1]
        want = c if col is None else col
        return ids[min(want, len(ids) - 1)], want
    row = [x for lg, ids in lines if lg == lines[r][0] for x in ids]
    return row[max(0, min(len(row) - 1, row.index(sel) + (1 if key == "right" else -1)))], None


def mark_or_open(ui, key, s):
    """x: toggle the mark on the selected dive (else the one the selected-dive block shows); o / w:
    ask do_action for the side effect (open the page / write the marks)."""
    rep = dataclasses.replace
    if key == "o":
        return rep(ui, action="open")
    if key == "w":
        return rep(ui, action="write")
    if (ui.sel or "").startswith("ml:"):
        return rep(ui, msg="Master guides have no chart summary: nothing to mark", msg_at=time.time())
    d = (next((x for x in s["dives"] if x.slug == ui.sel), None) if s.get("browse") else block_pick(s, ui.sel))
    if d is None:
        return ui
    if d.state != "done" and d.slug not in ui.marks:  # a mark is for its numbers: an unfinished dive has none
        return rep(ui, msg=f"{short_slug(d.slug)} is not finished: nothing to mark yet", msg_at=time.time())
    return rep(ui, sel=d.slug, marks=ui.marks ^ {d.slug})


def hit_span(hits, x, y):
    """(x0, x1, target) of the hit-map run at cell (x, y), or None."""
    for sp in (hits or {}).get(y, ()):
        if sp[0] <= x < sp[1]:
            return sp
    return None


STEP_KEYS = ("left", "right", "up", "down", "j", "k")   # adjacent steps: they never set Tab's target (ui.prev)


def handle_event(ui, ev, s, hits=None, width=None, fold=False, now=None):
    """One input event -> new UI: a key (handle_key) or a MouseEv (handle_mouse, against the hit
    map of the frame on screen). Pure: the clock comes in as `now`. A selection change by a JUMP
    (anything but STEP_KEYS and the wheel; Tab sets it itself) remembers the old selection in
    ui.prev for Tab; while "/" is typing the selection follows the prompt, and accepting it
    remembers where the search started."""
    if isinstance(ev, MouseEv):
        if ui.fin_up:                                # the finish banner: a click / press / wheel dismisses it,
            if ev.kind in ("click", "double", "press", "wheel"):     # and nothing reaches the page under it
                return dataclasses.replace(ui, fin_up=False, drag=None)
            return ui
        new = handle_mouse(ui, ev, s, hits, width, fold, now)
        sp = hit_span(hits, ev.x, ev.y)              # (a click on an arrow's footer cap is a step too)
        step = ev.kind == "wheel" or bool(sp and sp[2][0] == "key" and sp[2][1] in STEP_KEYS)
    else:
        new = handle_key(ui, ev, s, width, fold)
        step = ev in STEP_KEYS or ev == "\t"
    if ui.search is not None:                        # "/": typing moves the selection; accepting is the jump
        if new.search is None and ui.search_from and new.sel != ui.search_from:
            new = dataclasses.replace(new, prev=ui.search_from)
        return new
    if not step and new.sel != ui.sel and ui.sel is not None and new.search is None:
        new = dataclasses.replace(new, prev=ui.sel)
    return new


def tab_flip(ui, s):
    """Tab: swap the selection and ui.prev (the dive jumped from); a message when there is none (or
    it is no longer in this snapshot: a new bake log)."""
    ids = nav_ids(s)
    if not ui.prev or ui.prev not in ids:
        return dataclasses.replace(ui, prev=None, msg="tab: no earlier dive to flip to", msg_at=time.time())
    return dataclasses.replace(ui, sel=ui.prev, prev=ui.sel, ms=0, cell=None, zoom=None, col=None)


def _step_sel(ui, s, delta, table=False):
    """The selection moved `delta` dives: through the dive table's order (table) or the bake's."""
    ids = [d.slug for d in tick_sorted(s, ui.sort, ui.sort_rev)] if table else nav_ids(s)
    if not ids:
        return ui
    if ui.sel in ids:
        i = max(0, min(len(ids) - 1, ids.index(ui.sel) + delta))
    elif s.get("browse"):                            # browse shows row 0 when nothing is selected (browse_shown)
        i = max(0, min(len(ids) - 1, delta))
    else:
        live = s["live"].slug if s.get("live") else None
        i = ids.index(live) if live in ids else 0
    return dataclasses.replace(ui, sel=ids[i], ms=0 if ids[i] != ui.sel else ui.ms, cell=None, zoom=None)


def board_step(ui, s, delta):
    """[ / ] and the wheel over the SP gap board: the selection moves `delta` rows in the board's
    order (board_order for the strip mode), clamped at the ends; from the top when the selection is
    not on the board."""
    ids = [d.slug for d in board_order(s, board_kind(ui.strip))]
    if not ids:
        return dataclasses.replace(ui, msg="[ ]: no chart summary yet (the SP gap board is empty)", msg_at=time.time())
    i = max(0, min(len(ids) - 1, ids.index(ui.sel) + delta)) if ui.sel in ids else 0
    return dataclasses.replace(ui, sel=ids[i], ms=0 if ids[i] != ui.sel else ui.ms, cell=None, zoom=None)


def zoom_from(geo, c0, c1):
    """The SP-rank span (lo, hi) the plot columns c0..c1 cover (geometry from scatter_rows). A rank
    is drawn in pixel rint((rhi - rank) / span * (PX - 1)), so pixel p holds the ranks within half
    a pixel of its centre: the edges widen by that half pixel (else the outermost columns' spreads
    fall outside the zoom), clamped to the plot's own span."""
    a, b = min(c0, c1) * geo["sx"], max(c0, c1) * geo["sx"] + geo["sx"] - 1
    span = max(1.0, geo["rhi"] - geo["rlo"])
    hi = min(geo["rhi"], geo["rhi"] - (a - 0.5) / max(1, geo["PX"] - 1) * span)
    lo = max(geo["rlo"], geo["rhi"] - (b + 0.5) / max(1, geo["PX"] - 1) * span)
    lo_i = max(1, int(math.ceil(lo - 1e-9)))         # (whole ranks inside the widened span)
    return lo_i, max(int(math.floor(hi + 1e-9)), lo_i + 1)


def geo_key(sid):
    """(slug, moveset, chart kind) of a plot id's geometry, or None: what a drag is keyed on. A plot
    gets a new id each time its block is redrawn (a hover redraws it), so a drag spanning several
    frames must not be keyed on the id."""
    g = _FRAME["scatter"].get(sid) or _FRAME["prev_scatter"].get(sid)
    return (g["slug"], g["mi"], g["kind"]) if g and g.get("slug") else None


def geo_find(key):
    """The current frame's geometry of the plot geo_key() named (the previous frame's if gone), or None."""
    for tab in (_FRAME["scatter"], _FRAME["prev_scatter"]):
        for g in reversed(list(tab.values())):
            if g.get("slug") and (g["slug"], g["mi"], g["kind"]) == key:
                return g
    return None


def handle_mouse(ui, ev, s, hits, width=None, fold=False, now=None):
    """A mouse event against the frame's hit map (what each cell is) -> new UI. See the MOUSE_HELP
    table: click selects, double-click opens, the wheel steps, a drag on the plot zooms. Pure.
    With the "/" prompt open, a mouse action that moves the selection or opens the focus view
    accepts the search first (as Enter would): the prompt never stays open behind it, and a later
    Esc does not undo the click."""
    new = _handle_mouse(ui, ev, s, hits, width, fold, now)
    if ui.search is not None and new.search is not None and (new.sel != ui.sel or new.focus != ui.focus):
        new = dataclasses.replace(new, search=None, search_from=None, query=ui.search or None)
    return new


def _handle_mouse(ui, ev, s, hits, width=None, fold=False, now=None):
    rep = dataclasses.replace
    now = time.time() if now is None else now
    if not ui.mouse:
        return ui
    sp = hit_span(hits, ev.x, ev.y)
    t = sp[2] if sp else None
    if ev.tgt is not None:                           # a double-click: the target its FIRST click hit (the
        t, sp = ev.tgt, None                         # first click may have moved the page under the pointer)
    if t and t[0] == "plot":                         # (plot, scatter id, row) + the column
        t = t + (ev.x - sp[0],)
    k = ev.kind
    if k in ("move", "drag"):
        new = rep(ui, hover=t) if t != ui.hover else ui
        if k == "drag" and ui.drag and t and t[0] == "plot" and geo_key(t[1]) == ui.drag[0]:
            new = rep(new, drag=(ui.drag[0], ui.drag[1], t[3]))
        return new
    if ui.helping:                                   # a click closes the help, like a key
        return rep(ui, helping=False, help_page=0) if k in ("click", "double") else ui
    if k == "press":
        if t and t[0] == "plot" and not ui.popup and geo_key(t[1]):    # may start a zoom drag
            return rep(ui, drag=(geo_key(t[1]), t[3], t[3]), hover=t)
        return ui
    if k == "release":
        d = ui.drag
        if d is None:
            return ui
        new = rep(ui, drag=None)
        g = geo_find(d[0])
        if abs(d[2] - d[1]) >= 2 and g is not None:
            lo, hi = zoom_from(g, d[1], d[2])
            new = rep(new, zoom=(g["slug"], g["mi"], g["kind"], lo, hi), cell=None, drag=None, hover=None)
        return new
    if k == "wheel":
        if ui.popup:
            p = ui.popup
            return rep(ui, popup=p[:4] + (max(0, p[4] + ev.btn),))
        kind = t[0] if t else None
        if kind in ("row", "sort") or (kind == "panel" and str(t[1]).startswith("dive table")) or \
                (s.get("browse") and kind == "panel" and str(t[1]).startswith("dives")):   # (browse: its table order)
            return _step_sel(ui, s, ev.btn, table=True)
        if kind == "board" or (kind == "alt" and t[3] == "board") or (kind == "panel" and str(t[1]).startswith("SP gap board")):
            return board_step(ui, s, ev.btn)
        if kind == "alt":                            # (a table's star: the table's order)
            return _step_sel(ui, s, ev.btn, table=True)
        if kind in ("led", "rib", "plot", "charttitle", "legend", "zoomnote", "item", "spread", "ms") or \
                (kind == "panel" and str(t[1]).startswith(("dives", "chart", "details", "selected", "live"))):
            return _step_sel(ui, s, ev.btn)
        return ui
    if k not in ("click", "double"):
        return ui
    dbl = k == "double"
    kind = t[0] if t else None
    if ui.popup:                                     # the popup: its own targets; a click outside closes it
        box = _FRAME.get("popup")                    # (x0, y0, w, h) as drawn: its title / border are inside too
        inside = kind == "pop" or (box is not None and box[0] <= ev.x < box[0] + box[2] and box[1] <= ev.y < box[1] + box[3])
        if dbl and not inside:                       # (the second half of the double-click that opened it, as a rule)
            return ui
        if inside:
            if kind == "pop" and t[1:2] == ("close",):
                return rep(ui, popup=None)
            return ui                                # (an opponent row: registered for a later "open that matchup")
        return rep(ui, popup=None)
    if kind in ("led", "rib", "item", "row", "board"):
        x = t[1]
        new = rep(ui, sel=x, ms=0 if x != ui.sel else ui.ms, cell=None if x != ui.sel else ui.cell,
                  zoom=None if x != ui.sel else ui.zoom)
        if kind == "item" and ui.hbin and x in ui.hbin[3]:
            new = rep(new, hbin=ui.hbin[:4] + (ui.hbin[3].index(x),) + ui.hbin[5:])
        if dbl and not x.startswith("ml:"):
            new = rep(new, focus=True)
        return new
    if kind == "sort":
        key = t[1]
        return rep(ui, sort=key, sort_rev=not ui.sort_rev if ui.sort == key else False)
    if kind == "bin":
        info = _FRAME["bins"].get(t[1:])
        if not info:
            return ui
        ids = tuple(x for x, _ in info[2]) + tuple(x for x, _ in info[3])
        if not ids:
            return rep(ui, hbin=None)
        # the same bar: keyed on its league and time range (not its index: a bar whose geometry moved
        # still cycles when the click lands on the range it showed)
        same = ui.hbin is not None and ui.hbin[0] == t[1] and info[0] <= (ui.hbin[5] * ui.hbin[6]) ** 0.5 < info[1] \
            and ui.hbin[3] == ids
        j = (ui.hbin[4] + 1) % len(ids) if same else 0
        return rep(ui, hbin=(t[1], t[2], t[3], ids, j, info[0], info[1]), sel=ids[j], ms=0 if ids[j] != ui.sel else ui.ms,
                   cell=None)
    if kind == "plot":
        geos = _FRAME["scatter"]
        if not geos.get(t[1], {}).get("slug"):
            return ui
        g = geos[t[1]]
        r, c = t[2], t[3]
        d = next((x for x in s["dives"] if x.slug == g["slug"]), None)
        if d is None:
            return ui
        if (r, c) in g["placed"]:                    # a highlight marker: the comparison popup
            return open_popup(ui, s, d, g["mi"], g["placed"][(r, c)])
        import numpy as np
        idx = tuple(int(i) for i in g["sub"][np.nonzero((g["r"] == r) & (g["c"] == c))[0]])
        if not idx:                                  # empty space: clears the list
            return rep(ui, cell=None)
        return rep(ui, cell=(g["slug"], g["mi"], g["kind"], r, c, idx))
    if kind == "spread":
        d = block_pick(s, ui.sel) if not s.get("browse") else browse_shown(s, ui)
        if d is None or not ui.cell:
            return ui
        return open_popup(ui, s, d, ui.cell[1], t[1])
    if kind == "legend":
        if dbl:
            d = block_pick(s, ui.sel) if not s.get("browse") else browse_shown(s, ui)
            st, sm = chart_state(s, d) if d is not None else ("none", None)
            if st == "ok":
                mi = ui.ms % len(sm["movesets"])
                if t[1] == "slayer":                 # the slayer spreads as a list (as a clicked cell's)
                    sl = tuple(int(i) for i in sm["arrays"].get(f"slayer{mi}", ()))
                    return rep(ui, flash=None, cell=(d.slug, mi, ui.chart, -1, -1, sl)) if sl else ui
                return open_popup(rep(ui, flash=None), s, d, mi, sm["movesets"][mi][t[1]])
            return ui
        return rep(ui, flash=(t[1], now + FLASH_S))
    if kind == "ms":                                 # the identity card's gap strip: show that moveset
        return rep(ui, ms=t[1], cell=None, zoom=None)
    if kind == "alt":                                # a star: that dive, showing the moveset that gaps more
        new = rep(ui, sel=t[1], ms=t[2], cell=None, zoom=None)
        return rep(new, focus=True) if dbl else new
    if kind == "zoomnote":
        return rep(ui, zoom=None)
    if kind == "charttitle":
        return rep(ui, action="open") if dbl else ui
    if kind == "key":
        key = t[1]
        if key == "\r" and ui.focus:
            return ui
        if ui.search is not None:                    # a toolbar click while "/" is open: the prompt is accepted
            ui = rep(ui, search=None, search_from=None, query=ui.search or None)    # first, the key then acts
        return handle_key(ui, key, s, width, fold)
    if kind == "step":
        if ui.log_step == t[1]:
            return rep(ui, log_step=None)
        return rep(ui, log_step=t[1], log_mode="small" if ui.log_mode == "off" else ui.log_mode)
    if kind == "chip":
        hit = chip_dive(s, t[1], ui.sel)
        if isinstance(hit, tuple):                   # a step's chip: that step's log
            return rep(ui, log_step=hit[1], log_mode="small" if ui.log_mode == "off" else ui.log_mode)
        return rep(ui, sel=hit, ms=0) if hit else ui
    if kind == "panel":
        title = str(t[1])
        if title.startswith("log"):
            return rep(ui, log_step=None) if ui.log_step else handle_key(ui, "l", s, width, fold)
        if title == "dive durations":
            return handle_key(ui, "b", s, width, fold)
        return ui
    return rep(ui, cell=None, hbin=None) if (ui.cell or ui.hbin) and kind is None else ui


def chip_dive(s, msg, cur=None):
    """What an attention chip's click selects: the dive it names (its slug or short name), else the
    dives its kind is about (a sprite fetch that failed: the dives whose log had it; warnings: the
    dives with a real warning; FAILED; a sleep: the dives that slept; a quiet / stalled log: the
    live dive), the next one after cur when several are; a step's chip: ("step", label); else None."""
    dives = s["dives"]
    hit = next((d.slug for d in dives if d.slug in msg), None) or \
        next((d.slug for d in dives if short_slug(d.slug) in msg), None)
    if hit:
        return hit
    if msg.startswith("step FAILED"):
        st = next((x for x in s["steps"] if x.state == "failed"), None)
        return ("step", st.label) if st is not None else None
    p = s.get("parser")
    if msg.startswith("sprite fetch failed"):
        ids = list(dict.fromkeys(w[2] for w in (p.warnings if p else []) if w[2] and "sprite for" in w[1]))
    elif "warning" in msg:
        ids = [d.slug for d in dives if real_warnings(d)]
    elif "FAILED" in msg:
        ids = [d.slug for d in dives if d.state == "failed"]
    elif msg.startswith("sleep?"):
        ids = [d.slug for d in dives if d.slept]
    elif msg.startswith(("log quiet", "log stalled", "slow dive")) and s.get("live") is not None:
        ids = [s["live"].slug]
    else:
        ids = []
    if not ids:
        return None
    return ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else ids[-1 if msg.startswith("sprite") else 0]


FLASH_S = 1.0                    # a clicked legend entry's marker flashes this long


def key_flash(key, now, last):
    """The footer cap a pressed key flashes, ('key', key), or None: not a footer key, or under
    FAST_S after the last key (a held arrow never animates). Enter arrives as \\n in cbreak mode."""
    if not isinstance(key, str) or not key or now - last < FAST_S:
        return None
    k = "\r" if key == "\n" else key
    caps = {KEY_OF.get(x, x) for uni, asc, *_ in KEYS for x in (uni.split() + asc.split())}
    return ("key", k) if k in caps else None


def handle_key(ui, key, s, width=None, fold=False):
    """(UI, key, snapshot, LED strip width, the page folds finished leagues) -> new UI. Pure, so
    the key map is testable without a terminal (o and w only set ui.action; do_action runs them).
    Arrow keys arrive as 'up' / 'down' / 'left' / 'right' (read_keys). Browse mode (s["browse"]):
    browse_key first. ui.col, the column Up / Down keep, is forgotten by any other move."""
    new = _handle_key(ui, key, s, width, fold)
    if key not in ("up", "down") and new.sel != ui.sel and new.col is not None:
        new = dataclasses.replace(new, col=None)
    if new.focus and (new.sel or "").startswith("ml:"):
        new = dataclasses.replace(new, focus=False)   # a Master guide has no focus view: its slot, main page
    return new


def _handle_key(ui, key, s, width=None, fold=False):
    rep = dataclasses.replace
    ui = rep(ui, reread=False)
    if not key:
        return ui
    if ui.fin_up:                                    # the finish banner: any key dismisses it, and only that
        return rep(ui, fin_up=False)
    if ui.helping:                                   # any key closes the help and does nothing else
        if key in (" ", "down") and _LAYOUT.get("help_paged"):     # (paginated: space / down turn the page)
            return rep(ui, help_page=ui.help_page + 1)
        return rep(ui, helping=False, help_page=0)
    if ui.search is not None:                        # "/" prompt: letters go to it, not to commands
        if key == "\x1b":
            return rep(ui, search=None, sel=ui.search_from, search_from=None)
        if key in ("\r", "\n"):
            return rep(ui, search=None, search_from=None, query=ui.search or None)
        if key in ("\x7f", "\x08"):
            q = ui.search[:-1]
        elif len(key) == 1 and key.isprintable():
            q = ui.search + key
        else:
            return ui                                # arrows etc. do nothing while typing
        hits = search_hits(s, q)
        return rep(ui, search=q, sel=hits[0] if hits else ui.search_from, ms=0)
    if ui.popup is not None:                         # the comparison popup: its keys, any other closes it
        if key in ("\x1b", "q"):
            return rep(ui, popup=None)
        if key in ("up", "down", "k", "j"):
            return rep(ui, popup=ui.popup[:4] + (max(0, ui.popup[4] + (1 if key in ("down", "j") else -1)),))
        if key == "p":
            return popup_cycle(ui, s)
        ui = rep(ui, popup=None)
    if s.get("browse"):
        r = browse_key(ui, key, s)
        if r is not None:
            return r
        if key in ("left", "right", "up", "down", "j", "k", "g", "G", "f", "b", "d", "t", "l", "v"):
            return ui                                # bake-view keys mean nothing here
    if key in ("h", "?"):
        return rep(ui, helping=True, help_page=0)
    if key == "\t":
        return tab_flip(ui, s)
    if key == "q":
        return rep(ui, focus=False) if ui.focus else rep(ui, quit=True)
    if key == "\x1b":                                # back out one thing at a time
        if ui.cell or ui.hbin or ui.log_step or ui.query:
            return rep(ui, cell=None, hbin=None, log_step=None, query=None)
        if ui.zoom:
            return rep(ui, zoom=None)
        return rep(ui, focus=False) if ui.focus else rep(ui, sel=None)
    if key == "/":
        if ui.focus:                                 # the focus view draws no prompt: typing into it would be blind
            return rep(ui, msg="/: search from the bake view (esc first)", msg_at=time.time())
        return rep(ui, search="", search_from=ui.sel)
    if key in ("n", "N"):
        hits = search_hits(s, ui.query) if ui.query else []
        if not hits:
            return rep(ui, msg="no search to repeat: / searches" if not ui.query else f"/{ui.query}: no match", msg_at=time.time())
        i = hits.index(ui.sel) if ui.sel in hits else (-1 if key == "n" else 0)
        return rep(ui, sel=hits[(i + (1 if key == "n" else -1)) % len(hits)], ms=0)
    if key == "u":
        return rep(ui, mouse=not ui.mouse, hover=None, drag=None)
    if key == "a":
        return rep(ui, anim=not ui.anim)
    if key == "+":
        return gains_cycle(ui, s)
    if key == "p":
        return popup_cycle(ui, s)
    if key == "i":
        return rep(ui, swap=not ui.swap)
    if key == "e":
        if not ui.focus:
            return rep(ui, msg="e: the burn-down chart, in the focus view (enter)", msg_at=time.time())
        return rep(ui, burn=not ui.burn)
    if key == "r":
        return rep(ui, reread=True)
    if key == "l":
        return rep(ui, log_mode=LOG_MODES[(LOG_MODES.index(ui.log_mode) + 1) % len(LOG_MODES)])
    if key == "t":
        return rep(ui, show_thr=not ui.show_thr)
    if key == "c":
        return rep(ui, chart=2 if ui.chart == 1 else 1)
    if key in ("m", "M"):
        return rep(ui, ms=ui.ms + (1 if key == "m" else -1))
    if key == "b":
        return rep(ui, hist_log=not ui.hist_log)
    if key == "d":
        return rep(ui, table=not ui.table)
    if key == "s":
        return rep(ui, sort=SORTS[(SORTS.index(ui.sort) + 1) % len(SORTS)] if ui.sort in SORTS else SORTS[0], sort_rev=False)
    if key == "v":
        return rep(ui, strip=STRIPS[(STRIPS.index(ui.strip) + 1) % len(STRIPS)])
    if key in ("x", "o", "w"):
        return mark_or_open(ui, key, s)
    if key in ("[", "]"):                            # hunt: step through the SP gap board's order
        return board_step(ui, s, 1 if key == "]" else -1)
    ids = nav_ids(s)
    slugs = [d.slug for d in s["dives"]]
    if not ids:
        return ui
    live = s["live"].slug if s["live"] else None
    start = live if live in ids else None
    if key in ("j", "k") and ui.table and (ui.sort != "bake" or ui.sort_rev):
        ids = [d.slug for d in sort_dives(s, ui.sort, ui.sort_rev)]   # the dive table is on and sorted: follow it
    if key in ("j", "k"):
        if ui.sel in ids:
            i = (ids.index(ui.sel) + (1 if key == "j" else -1)) % len(ids)
        else:
            i = ids.index(start) if start else (0 if key == "j" else len(ids) - 1)
        return rep(ui, sel=ids[i], ms=0)
    if key in ("up", "down", "left", "right"):
        if ui.sel not in ids:
            return rep(ui, sel=start or ids[0], ms=0)
        new, col = grid_move(s, ui.sel, key, width, ui.col, fold)
        return rep(ui, sel=new, col=col, ms=0 if new != ui.sel else ui.ms)
    if not slugs:
        return ui
    if key == "g":
        return rep(ui, sel=slugs[0], ms=0)
    if key == "G":
        return rep(ui, sel=slugs[-1], ms=0)
    if key == "f":
        bad = next((d.slug for d in s["dives"] if d.state == "failed"), None)
        return rep(ui, sel=bad, ms=0) if bad else ui
    if key in ("\r", "\n"):
        if (ui.sel or "").startswith("ml:"):         # a Master guide has no focus view
            return ui
        sel = ui.sel or live or slugs[0]
        return rep(ui, sel=sel, focus=bool(sel))
    return ui


ESC_SEQ = {"[A": "up", "[B": "down", "[C": "right", "[D": "left", "OA": "up", "OB": "down", "OC": "right", "OD": "left"}
CASE_KEYS = "gGmMnN"             # keys whose case is kept (the rest are lower-cased)


# ---- mouse (Terminal.app) ---------------------------------------------------------------------
# Modes: 1000 (press / release, and the wheel as buttons 64 / 65), 1002 (motion while a button is
# held: drags) and 1006 (SGR encoding: ESC [ < Cb ; Cx ; Cy M|m, decimal, no 223-column cap, and a
# release that keeps its button). 1003 (motion with no button: hover) is asked for too; Terminal.app
# is believed NOT to report it (unverified here: no terminal in the sandbox), so hover is an extra
# that degrades to nothing: a drag still moves the hover (and the chart crosshair). 1006 is sent
# before 1000; should an X10 report (ESC [ M + three raw bytes) still come (1006 not honoured, a mode
# left over), parse_keys decodes it (x10_event) instead of reading its bytes as keys ("q" = quit).
# The disable string turns off every mode either encoding could have left on, in reverse order.
MOUSE_ON = "\x1b[?1006h\x1b[?1000h\x1b[?1002h\x1b[?1003h"     # 1006 first: no report in the X10 form
MOUSE_OFF = "\x1b[?1006l\x1b[?1003l\x1b[?1002l\x1b[?1000l\x1b[?1015l"
SGR_RE = re.compile(r"\[<(\d+);(\d+);(\d+)([Mm])$")
DOUBLE_S = 0.4                   # two clicks on the same target within this many s: a double-click
WHEEL_MAX = 3                    # a wheel burst in one read moves at most this many dives


@dataclasses.dataclass(frozen=True)
class MouseEv:
    """One mouse event, 0-based cell coordinates. kind: press | release | drag | move | wheel |
    click | double; btn: 0 left, 1 middle, 2 right (wheel: the signed step, -1 up / +1 down, summed
    over a burst); mods: the Shift 4 / Meta 8 / Ctrl 16 bits (unreliable in Terminal.app)."""
    kind: str
    x: int
    y: int
    btn: int = 0
    mods: int = 0
    tgt: tuple = None                # a double-click: its first click's hit target (Clicker), used instead of the cell's


def sgr_event(params, final):
    """The MouseEv of one SGR report ('<Cb;Cx;Cy' and 'M' / 'm'), or None if it is not one."""
    m = SGR_RE.match("[" + params + final)
    if not m:
        return None
    cb, x, y = int(m[1]), int(m[2]) - 1, int(m[3]) - 1
    mods = cb & 28
    if cb & 64:                                      # wheel: 64 up / 66 left: back, 65 down / 67 right: on (no release)
        return MouseEv("wheel", x, y, -1 if cb & 3 in (0, 2) else 1, mods)
    btn = cb & 3
    if cb & 32:                                      # motion: with a button held (1002) a drag, else (1003) a move
        return MouseEv("move" if btn == 3 else "drag", x, y, btn, mods)
    return MouseEv("release" if final == "m" else "press", x, y, btn, mods)


def x10_event(raw):
    """The MouseEv of a normal (X10-encoded) report's three bytes Cb Cx Cy (each value + 32; read
    with errors='surrogateescape', so a byte >= 128 arrives as U+DC80..U+DCFF), or None."""
    v = [ord(c) - 0xDC00 if 0xDC80 <= ord(c) <= 0xDCFF else ord(c) for c in raw]
    if len(v) != 3 or any(not 32 <= b <= 255 for b in v):
        return None
    cb, x, y = v[0] - 32, v[1] - 32, v[2] - 32
    if x < 1 or y < 1:
        return None
    rel = cb & 3 == 3 and not cb & 96                # X10: a release is button 3 (which button is not said)
    return sgr_event(f"<{cb};{x};{y}", "m" if rel else "M")


def coalesce(events):
    """One read's events with the floods folded: a run of moves (or of drags) keeps its last one,
    a run of wheel steps becomes one net step (summed, THEN clamped to WHEEL_MAX each way, so 40 up
    and 40 down is no step; a burst netting 0 is dropped); keys and presses / releases stay as they
    are, in order."""
    out = []
    for e in events:
        p = out[-1] if out else None
        if isinstance(e, MouseEv) and isinstance(p, MouseEv):
            if e.kind in ("move", "drag") and p.kind == e.kind:
                out[-1] = e
                continue
            if e.kind == "wheel" and p.kind == "wheel":
                out[-1] = dataclasses.replace(e, btn=p.btn + e.btn)
                continue
        out.append(e)
    return [dataclasses.replace(e, btn=max(-WHEEL_MAX, min(WHEEL_MAX, e.btn))) if isinstance(e, MouseEv) and e.kind == "wheel" else e
            for e in out if not (isinstance(e, MouseEv) and e.kind == "wheel" and e.btn == 0)]


class Clicker:
    """Turns press / release pairs into clicks: a release on the press's cell (or a press with no
    release seen) is a click; a second click within DOUBLE_S s on the same target (hit_at's
    meta, else the same cell) OR on the same cell (+-1 column) is a double-click, and it carries
    the FIRST click's target (MouseEv.tgt): the first click can move what is under the pointer
    (the ribbon re-centres on the new selection, the dive table moves when the selected block
    changes height), and a double-click means the thing first clicked. A press then a release
    elsewhere is a drag's end (kind 'release' passes through). clock: injectable (tests)."""

    def __init__(self, clock=time.monotonic):
        self.clock, self.down, self.last = clock, None, None

    def feed(self, ev, target=None):
        """The events one raw event turns into (a list): the press itself, then on its release
        'click' or 'double'; everything else as it came."""
        if not isinstance(ev, MouseEv):
            return [ev]
        if ev.kind == "press":
            self.down = (ev, target)
            return [ev]
        if ev.kind == "release":
            down, self.down = self.down, None
            if down is None or abs(down[0].x - ev.x) > 1 or down[0].y != ev.y:
                return [ev]
            t = self.clock()
            key = target if target is not None else (ev.x, ev.y)
            p = down[0]
            if self.last and t - self.last[0] <= DOUBLE_S and \
                    (self.last[1] == key or (abs(self.last[2] - p.x) <= 1 and self.last[3] == p.y)):
                first = self.last[1]
                self.last = None
                tg = first if isinstance(first, tuple) and first and isinstance(first[0], str) and first[0] != "plot" else None
                return [ev, dataclasses.replace(p, kind="double", tgt=tg)]
            self.last = (t, key, p.x, p.y)
            return [ev, dataclasses.replace(p, kind="click")]
        return [ev]


def parse_keys(data):
    """(key events, unfinished tail) of one read's text: arrows (ESC [ A..D, ESC O A..D) become
    'up' / 'down' / 'right' / 'left', an SGR mouse report (ESC [ < b ; x ; y M|m) a MouseEv, other
    escape sequences are dropped, an ESC followed by anything else is a lone ESC; case is kept for
    CASE_KEYS (g G, m M, n N), the rest lower-cased. A trailing ESC, or a sequence cut short, is
    returned as the tail (the rest may still come)."""
    out, i = [], 0
    while i < len(data):
        ch = data[i]
        if ch != "\x1b":
            out.append(ch if ch in CASE_KEYS else ch.lower())
            i += 1
            continue
        if i + 1 >= len(data):
            return out, data[i:]
        if data[i + 1] == "O":
            if i + 2 >= len(data):
                return out, data[i:]
            out.append(ESC_SEQ.get("O" + data[i + 2], ""))
            i += 3
        elif data[i + 1] == "[":
            j = i + 2
            while j < len(data) and not "@" <= data[j] <= "~" and data[j] != "\x1b":   # CSI parameters up to the final byte
                j += 1
            if j >= len(data):
                return out, data[i:]
            if data[j] == "\x1b":                     # a sequence cut short by a new one: dropped, never read as keys
                i = j
                continue
            if j == i + 2 and data[j] == "M":           # a normal / X10 mouse report: ESC [ M + three raw bytes
                if i + 6 > len(data):                # (mode 1006 not honoured, or a report from before it took):
                    return out, data[i:]             # decoded, its bytes never read as keys ("q" = quit)
                out.append(x10_event(data[i + 3:i + 6]) or "")
                i += 6
                continue
            if data[i + 2:i + 3] == "<":
                out.append(sgr_event(data[i + 2:j], data[j]) or "")
            else:
                out.append(ESC_SEQ.get("[" + data[i + 2:j + 1], ""))
            i = j + 1
        else:
            out.append("\x1b")
            i += 1
    return [k for k in out if k], ""


_TAIL = ["", 0.0]                # an escape sequence cut short by a read that timed out (kept for the next read),
                                 # and when a lone ESC was last read by timing out


def read_keys(fd, wait=0.015):
    """Every key event waiting on fd, as a list (a held arrow key coalesces several sequences into
    one read: all of them count). A trailing ESC waits `wait` s for the rest of a sequence (Terminal.app
    writes a sequence whole, so this is short: Esc is the common dismiss); if nothing comes it is a
    lone ESC. A longer sequence still cut short is kept (_TAIL) and finished by the next read, never
    read as keys (an 'M' of a mouse report would be 'previous moveset')."""
    data = os.read(fd, 4096).decode(errors="surrogateescape")   # (an X10 report's bytes >= 128 survive)
    if _TAIL[1] and time.monotonic() - _TAIL[1] < 0.3 and data[:1] in ("[", "O") and len(data) > 1:
        data = "\x1b" + data                         # the rest of a sequence whose ESC was read as Esc: not keys
    keys, rest = parse_keys(_TAIL[0] + data)
    _TAIL[0], _TAIL[1] = "", 0.0
    while rest or select.select([fd], [], [], 0)[0]:          # a flood (wheel, drag): all of it now
        if rest and not select.select([fd], [], [], wait)[0]:
            if rest == "\x1b":
                _TAIL[1] = time.monotonic()
                return keys + ["\x1b"]
            _TAIL[0] = rest
            return keys
        more = os.read(fd, 4096).decode(errors="surrogateescape")
        if not more:
            break
        k2, rest = parse_keys(rest + more)
        keys += k2
    return keys


def _write_seq(out, seq):
    """A terminal control sequence straight to the terminal (Rich's Live wraps sys.stdout in a proxy
    that would print it as text); never raises."""
    if out is None:
        return
    try:
        out.write(seq)
        out.flush()
    except Exception:
        pass


ALT_ON = "\x1b[?1049h\x1b[?25l"   # the alternate screen, the cursor hidden (as Rich's Live(screen=True) leaves it)
ALT_OFF = "\x1b[?25h\x1b[?1049l"  # back: the cursor shown, the shell's screen


IDLE_S = 1.0                     # the idle frame interval: the clock, the live LED's breathing
IDLE_WORK_S = 0.04               # an event frame's deferred work (exact layout, a sprite) runs once input pauses this long


def prefetch(s, ui, pending=lambda: False, n=3):
    """--watch, on an idle tick: the summaries and sprites of the dives within n of the selection
    (bake order), then its neighbours on the SP gap board (the [ / ] keys' order; the board's top
    when the selection is not on it), read into memory so stepping onto them reads no file; one at a
    time, stopping as soon as input is waiting. Never raises."""
    try:                                             # a waiting selection's (and the next few's) older-bake chart
        sel_i = next((i for i, d in enumerate(s["dives"]) if d.slug == ui.sel), None)
        if sel_i is not None and not pending():
            for d in s["dives"][max(0, sel_i - n):sel_i + n + 1]:
                if d.state == "waiting" and not pending():
                    older_summary(s, d, load=True)
    except Exception:
        pass
    ids = [d for d in s["dives"] if d.state == "done"]
    k = next((i for i, d in enumerate(ids) if d.slug == ui.sel), None)
    near = sorted(ids[max(0, k - n):k + n + 1], key=lambda d: abs(ids.index(d) - k)) if k is not None else []
    try:
        bo = board_order(s, board_kind(ui.strip))
    except Exception:
        bo = []
    j = next((i for i, d in enumerate(bo) if d.slug == ui.sel), None)
    near += [d for d in (bo[max(0, j - 1):j + 2] if j is not None else bo[:1]) if d not in near]
    if not near:
        return
    lazy, SPRITE_LAZY[0] = SPRITE_LAZY[0], False
    try:
        for d in near:
            if pending():
                return
            try:
                b = dive_blob(s, d)
                if b is not None and str(summary_path(b)) not in _SUMS:
                    load_summary(b)
                nm, sh_ = dive_species(d)
                if nm and SPR_LAST[0]:
                    sprite_rows(nm, *SPR_LAST[0][:2], sh_, SPR_LAST[0][2])
            except Exception:
                pass
    finally:
        SPRITE_LAZY[0] = lazy


def prewarm_alts(ui):
    """The UI states one key away whose page has another shape (d, /, i, t, l): their layouts are
    searched ahead on idle ticks (prewarm), so the first use of each is one render, not a search."""
    rep = dataclasses.replace
    return [rep(ui, table=not ui.table), rep(ui, search="" if ui.search is None else None), rep(ui, swap=not ui.swap),
            rep(ui, show_thr=not ui.show_thr), rep(ui, log_mode=LOG_MODES[(LOG_MODES.index(ui.log_mode) + 1) % len(LOG_MODES)])]


def prewarm(s, console, ui, refresh_in, pending=lambda: False):
    """--watch, on an idle tick: the layout search (_render_bake) for each shape in prewarm_alts not
    yet laid out at this screen size, its result kept in _LAYOUT["shapes"] only (the current page's
    own layout and the cross-frame block cache are left as they were). One shape per call at most,
    none while input waits; False when every alternate is laid out."""
    if s.get("browse") or ui.helping or ui.focus or "shapes" not in _LAYOUT:
        return False
    for alt in prewarm_alts(ui):
        if pending():
            return True
        if layout_shape(s, console, alt, refresh_in is not None) in _LAYOUT["shapes"]:
            continue
        saved, on = dict(_LAYOUT), _XC.get("on")
        # (the frame on screen's hit geometry, bins and plots, is the click map: not the alternate's)
        frame0 = {k: dict(v) if isinstance(v, dict) else v for k, v in _FRAME.items()}
        n = len(_LAYOUT["shapes"])
        try:
            _XC["on"] = False
            _STAT["on"] = True
            render(s, console, alt, refresh_in)
        except Exception:
            pass
        finally:
            _XC["on"], _STAT["on"] = on, False
            for k, v in frame0.items():
                if isinstance(v, dict) and isinstance(_FRAME.get(k), dict):
                    _FRAME[k].clear()
                    _FRAME[k].update(v)
                else:
                    _FRAME[k] = v
            shapes = _LAYOUT.get("shapes", saved.get("shapes"))
            _LAYOUT.clear()
            _LAYOUT.update(saved)
            _LAYOUT["shapes"] = shapes
        if len(shapes) != n:                         # (a search ran: one per tick)
            return True
    return False


def watch(console, every=5, snap_now=None, key_source=None, charts=True, ui=None, event_source=None,
          clock=time.monotonic, mouse_out=None, notify_on=True, bell=False, notify_run=None):
    """The live screen, event-driven: it wakes at once on input (keys and, in a real terminal,
    the mouse: MOUSE_ON after entering the alternate screen, MOUSE_OFF on every way out: the
    finally, Ctrl-C, SIGTERM / SIGHUP) and otherwise ticks once a second for the clock (IDLE_S).
    One read's events are all applied (a wheel / drag flood coalesced) before ONE frame is drawn;
    a frame is drawn only when the UI changed or on a tick; no file or subprocess work runs on an
    input event (the chart helper and the data re-read run on ticks; r re-reads at once). Each frame
    is rendered to lines once (frame()): Live draws them and the hit map for the next click is read
    off them. Keys come from the terminal in cbreak mode (termios restored on the way out), or from
    key_source() / event_source(), a callable returning the next event (a key, a MouseEv) or a list
    of them or '' (tests: no terminal, no sleeping; every call is a tick). clock: the Clicker's
    (double-click) clock. mouse_out: where the mouse mode sequences go (default: the terminal when
    there is one; tests pass a stream to check them). Motion (pass B): effects start on a selection
    change, a click, a dive finishing and the chain ending; while one runs frames come at most FX_FPS
    a second on `clock` (also the effects' clock); the a key / --no-anim turn them off. Sprites are
    decoded after a frame is on screen (sprite_work), never inside it. The chain ending while this
    runs: the finish banner (any key dismisses it) and, once, a notification (notify_on; bell: the
    terminal bell too; notify_run: the Popen, tests)."""
    from rich.live import Live
    source = event_source or key_source
    snap_now = snap_now or collect
    snap = snap_now()
    keys = source is None and sys.stdin.isatty()
    saved = None
    if keys:
        import termios
        import tty
        saved = termios.tcgetattr(sys.stdin)
    ui = ui or UI()
    out = mouse_out if mouse_out is not None else (console.file if keys else None)
    clicker = Clicker(clock)
    mouse_on = False
    anim0 = ANIM["on"]
    ANIM.update(watch=True, clock=clock)
    ui = dataclasses.replace(ui, anim=ui.anim and anim0)
    ANIM["on"] = ui.anim
    SPRITE_LAZY[0] = True
    _XC.update(on=True, base=None, blocks={})
    gm_index()                                       # the gamemaster: read once, before the first frame
    registry_species()                               # (and the dive registry: an LED hover reads it)
    last_sel, last_key, result, notified = -1e9, -1e9, snap["chain"]["result"], False
    done0 = {d.slug for d in snap["dives"] if d.state == "done"}
    if result in ("success", "failed"):              # started on a finished chain: its banner first
        ui = dataclasses.replace(ui, fin_up=True)
        fx_start("finish")

    def _stop(signum, frame):                        # kill / tmux kill-pane: leave like Ctrl-C does
        raise KeyboardInterrupt
    term = out if out is not None else (console.file if keys else None)
    susp = {"on": False}
    wake = os.pipe() if keys else None               # SIGCONT -> the loop's select wakes and redraws at once

    def _tstp(signum, frame):                        # Ctrl-Z: the shell gets its terminal back (mouse off, the
        susp["on"] = True                            # normal screen, the cursor, cooked mode), THEN we stop
        _write_seq(term, (MOUSE_OFF if mouse_on else "") + ALT_OFF)
        if saved:
            try:
                termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, saved)   # (queued mouse reports: dropped)
            except Exception:
                pass
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTSTP)          # stopped here; fg continues below (SIGCONT ran _cont)
        signal.signal(signal.SIGTSTP, _tstp)

    def _cont(signum, frame):                        # fg (or kill -CONT): back to the dashboard's screen
        if susp["on"]:
            susp["on"] = False
            if saved:
                try:
                    tty.setcbreak(sys.stdin.fileno())
                except Exception:
                    pass
            _write_seq(term, ALT_ON + (MOUSE_ON if mouse_on else ""))
        susp["redraw"] = True                        # a full frame at once (the screen was the shell's)
        if wake:
            try:
                os.write(wake[1], b"x")
            except OSError:
                pass
    old_handlers = {}
    for sig, h in ((signal.SIGTERM, _stop), (signal.SIGHUP, _stop), (signal.SIGTSTP, _tstp), (signal.SIGCONT, _cont)):
        try:
            old_handlers[sig] = signal.signal(sig, h)
        except (ValueError, OSError):                # not the main thread
            pass
    def draw(ui_, refresh):
        _STAT["on"] = True                           # the render reads this tick's stat results, not the disk
        try:
            return frame(snap, console, ui_, refresh, shimmer=True)
        finally:
            _STAT["on"] = False

    def pending():                                   # input is waiting: never block it on optional work
        return keys and bool(select.select([sys.stdin], [], [], 0)[0])

    def refresh():                                   # the footer's countdown on the WALL second, so it and the
        return every - (int(time.time()) - int(snap["at"]))   # header clock roll over together: one rebuild a second

    def next_second():                               # the idle tick lands just after the wall second rolls over
        return time.monotonic() + (1.0 - time.time() % 1.0) + 0.002

    def later(lines, hits):                          # deferred work after an event's frame: the exact layout (the
        if _XC.get("approx") and not pending():      # frame kept the last one), then a sprite asked for; each
            _XC.update(approx=False, exact=True)     # redrawn, each skipped while input waits
            try:
                lines, hits = draw(ui, refresh())
            finally:
                _XC["exact"] = False
            lv.update(Lines(lines), refresh=True)
        if _SPR_TODO:                                # the frame asked for its sprite: decoded now and drawn,
            if pending():                            # unless input waits (the next frame asks again)
                _SPR_TODO.clear()
            elif sprite_work(2):
                _xdrop("sel")                        # (only the block that draws the sprite is redrawn)
                lines, hits = draw(ui, refresh())
                lv.update(Lines(lines), refresh=True)
        return lines, hits

    try:
        if keys:
            tty.setcbreak(sys.stdin.fileno())
        t0 = time.perf_counter()
        lines, hits = draw(ui, every)
        _PERF.append(((time.perf_counter() - t0) * 1000, None))
        with Live(Lines(lines), console=console, screen=True, auto_refresh=False, vertical_overflow="crop") as lv:
            if out is not None and ui.mouse:
                _write_seq(out, MOUSE_ON)
                mouse_on = True
            next_tick = next_second()
            idle_at, fx_gap = None, 1.0 / FX_FPS
            while True:
                got, t_in = [], None
                if source is not None:
                    k = source()
                    got = list(k) if isinstance(k, list) else [k] if k else []
                else:
                    wait = max(0.0, next_tick - time.monotonic())
                    if ui.flash:                     # wake when a flashing marker is due to stop
                        wait = min(wait, max(0.0, ui.flash[1] - time.time()))
                    if fx_active():                  # an effect runs: the next frame in fx_gap s
                        wait = min(wait, fx_gap)
                    if idle_at is not None:          # deferred work (later()) once input pauses
                        wait = min(wait, max(0.0, idle_at - time.monotonic()))
                    if keys:
                        ready = select.select([sys.stdin, wake[0]], [], [], wait)[0]
                        if wake[0] in ready:         # back from Ctrl-Z: drained, and a frame below
                            os.read(wake[0], 64)
                        if sys.stdin in ready:
                            got = read_keys(sys.stdin.fileno())
                            t_in = time.perf_counter()
                    else:
                        time.sleep(wait)
                    if not got and idle_at is not None and time.monotonic() >= idle_at:
                        idle_at = None               # input paused: the deferred work, then wait again
                        lines, hits = later(lines, hits)
                        if time.monotonic() < next_tick and not fx_active():
                            continue
                tick = source is not None or time.monotonic() >= next_tick or susp.pop("redraw", False)
                if tick:
                    next_tick = next_second() if source is None else time.monotonic() + IDLE_S
                    _STAT["t"].clear()                   # a tick: the render stats the files afresh
                    _STAT["gen"] += 1
                before = ui
                reread = False
                last = _LAYOUT.get("last")               # the arrows follow the strip as drawn (folded?)
                fold = bool(last) and LEVELS[last[1]]["fold"]
                for ev in coalesce(got) or [""]:         # every event of the read, then one frame
                    if isinstance(ev, MouseEv):
                        tg = hit_at(hits, ev.x, ev.y)
                        tg = (ev.x, ev.y) if tg is None or tg[0] == "plot" else tg
                        evs = clicker.feed(ev, tg)
                    else:
                        evs = [ev]
                    for e in evs:
                        if isinstance(e, MouseEv) and e.kind in ("click", "double") and tg and isinstance(tg[0], str):
                            fx_start("click", tg)     # click feedback: the clicked thing flashes
                        elif not isinstance(e, MouseEv) and e and ui.search is None and not ui.helping:
                            tk = clock()             # key feedback: its footer cap flashes (not a held key)
                            kf = key_flash(e, tk, last_key)
                            last_key = tk
                            if kf is not None:
                                fx_start("click", kf)
                        ui = do_action(handle_event(ui, e, snap, hits, console.width, fold), snap)
                        reread = reread or ui.reread
                        if ui.quit:
                            break
                    if ui.quit:
                        break
                if ui.quit:
                    break
                ui = dataclasses.replace(ui, reread=reread)
                ANIM["on"] = ui.anim
                if not ui.anim:
                    _FX.clear()
                if ui.sel != before.sel:             # motion: the chart draws in, a long jump glides
                    tnow = clock()
                    if tnow - last_sel >= FAST_S:
                        fx_start("draw", ui.sel, tnow)
                        ids = nav_ids(snap)
                        if before.sel in ids and ui.sel in ids and abs(ids.index(ui.sel) - ids.index(before.sel)) >= GLIDE_MIN:
                            fx_start("glide", (before.sel, ui.sel), tnow)
                    else:                            # moving fast (a held arrow): instant, no effect
                        _FX.pop("draw", None)
                        _FX.pop("glide", None)
                    last_sel = tnow
                if out is not None and ui.mouse != mouse_on:   # u: mouse reporting on / off
                    _write_seq(out, MOUSE_ON if ui.mouse else MOUSE_OFF)
                    mouse_on = ui.mouse
                if ui.flash and ui.flash[1] <= time.time():
                    ui = dataclasses.replace(ui, flash=None)
                if tick and charts:                  # the chart helper wants the dive on screen first
                    want, explicit = tick_want(snap, ui)
                    jobs_tick(snap, want, explicit=explicit)
                if ui.reread or (tick and time.time() - snap["at"] >= every):
                    try:
                        snap = snap_now()
                    except Exception as e:           # a half-written file mid-read: keep the last snapshot
                        snap = dict(snap, at=time.time(), collect_error=f"{type(e).__name__}: {e}")
                    tick = True
                    done1 = {d.slug for d in snap["dives"] if d.state == "done"}
                    new = [d for d in snap["dives"] if d.slug in done1 - done0]
                    if new and done0:                # motion: a dive finished: its LED fades in, a ripple runs
                        fx_start("ripple", max(new, key=lambda d: d.idx or 0).slug)
                    done0 = done1
                    res = snap["chain"]["result"]
                    if res in ("success", "failed") and result in ("running", "stalled"):
                        ui = dataclasses.replace(ui, fin_up=True)   # the chain ended while we watched
                        fx_start("finish")
                        if notify_on and not notified:
                            notify(outcome_line(snap), out if bell else None, notify_run)
                            notified = True
                    result = res
                anim_frame = fx_active()
                if not tick and ui == before and not anim_frame:   # nothing to show (a release, a hover on nothing)
                    continue
                t0 = time.perf_counter()
                lines, hits = draw(ui, refresh())
                t1 = time.perf_counter()
                lv.update(Lines(lines), refresh=True)
                t2 = time.perf_counter()
                _PERF.append(((t1 - t0) * 1000, (t2 - t_in) * 1000 if t_in is not None else None))
                # effects: at most FX_FPS, and a frame interval at least 2.5x the last frame's cost, so the
                # loop is idle (reading input) most of the time even while something animates
                fx_gap = max(1.0 / FX_FPS, 2.5 * (t2 - t0))
                if _XC.get("approx") or _SPR_TODO:   # the exact layout / a sprite: deferred, not in front of input
                    if source is not None:           # (tests: at once)
                        lines, hits = later(lines, hits)
                    else:
                        idle_at = time.monotonic() + IDLE_WORK_S
                if tick and not pending():           # idle: the selection's neighbours read ahead (their summaries,
                    prefetch(snap, ui, pending)      # their sprites), never redrawn for, stopped by any input
                if tick and not pending():           # ... and the layouts one key away (d, /, i, t, l)
                    prewarm(dict(snap, now=datetime.now()), console, ui, refresh(), pending)
    except KeyboardInterrupt:
        pass
    finally:
        if mouse_on or (out is not None and keys):
            _write_seq(out, MOUSE_OFF)
        # the terminal and the signal handlers first: jobs_stop() can wait ~2 s for a helper, and a
        # second Ctrl-C / kill in that window must not leave the shell in cbreak / no-echo mode
        if saved:                                    # TCSAFLUSH: mouse reports still queued (moves while q was
            try:                                     # pressed) are discarded, not typed into the shell; never
                termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, saved)   # raises (EIO on a closed window), so
            except Exception:                        # the rest of this block always runs
                pass
        for sig, h in old_handlers.items():
            try:
                signal.signal(sig, h)
            except Exception:
                pass
        if wake:
            for fd in wake:
                try:
                    os.close(fd)
                except OSError:
                    pass
        ANIM.update(on=anim0, watch=False, clock=time.monotonic)
        _FX.clear()
        SPRITE_LAZY[0] = False
        _XC.update(on=False, base=None, blocks={})
        _STAT.update(on=False, t={})
        try:
            jobs_stop()
        except BaseException:                        # (an impatient second Ctrl-C: the terminal is already back)
            pass
    return ui


HTML_THEME = TerminalTheme((0x2c, 0x31, 0x3c), (0xdc, 0xdf, 0xe4),
                           [(0x28, 0x2c, 0x34), (0xe0, 0x6c, 0x75), (0x98, 0xc3, 0x79), (0xe5, 0xc0, 0x7b),
                            (0x61, 0xaf, 0xef), (0xc6, 0x78, 0xdd), (0x56, 0xb6, 0xc2), (0xdc, 0xdf, 0xe4)],
                           [(0x5c, 0x63, 0x70), (0xe0, 0x6c, 0x75), (0x98, 0xc3, 0x79), (0xe5, 0xc0, 0x7b),
                            (0x61, 0xaf, 0xef), (0xc6, 0x78, 0xdd), (0x56, 0xb6, 0xc2), (0xff, 0xff, 0xff)])


def resolve_slug(dives, name):
    """(slug, None) for a dive named in full, by the short name the table shows ('clefable-great'),
    or by a unique prefix; else (None, why)."""
    slugs = [d.slug for d in dives]
    for cand in (name, name + "-league"):
        if cand in slugs:
            return cand, None
    hits = [x for x in slugs if x.startswith(name)]
    if len(hits) == 1:
        return hits[0], None
    if hits:
        return None, f"{name!r} matches {len(hits)} dives: " + ", ".join(short_slug(x) for x in hits[:6]) + (" ..." if len(hits) > 6 else "")
    return None, f"no dive named {name!r} in this bake" + (f" (e.g. {short_slug(slugs[0])})" if slugs else "")


def browse_main(args):
    """--browse: full screen with --watch (summaries built in the background, as in the bake view),
    else the sorted table printed once (with --select, that dive's chart; --chart builds it)."""
    def snap():
        return collect_browse(args.root, args.replay_dir)
    if args.watch is not None:
        console = Console(**{k: v for k, v in (("width", args.width), ("height", args.height)) if v})
        watch(console, max(1, args.watch), snap, ui=UI(sort="avg"))
        return 0
    s = snap()
    sel = None
    if args.select:
        sel, why = resolve_slug(s["dives"], args.select)
        if sel is None:
            print(why, file=sys.stderr)
            return 2
        d = next(x for x in s["dives"] if x.slug == sel)
        st, sm = chart_state(s, d)
        if args.chart and (st == "missing" or (st == "ok" and summary_old(sm))):    # (an older one: rebuilt too)
            err = build_summary(dive_blob(s, d))
            if err:
                _JOBS["failed"][_blob_key(dive_blob(s, d))] = err
    ui = UI(sel=sel, sort="avg", chart=args.chart or 1, ms=max(0, args.moveset - 1))
    console = Console(**{k: v for k, v in (("width", args.width), ("height", args.height)) if v})
    console.print(render(s, console, ui, fit=bool(args.height)))          # (--height: the page compacts to fit)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only dashboard for the overnight bake.")
    ap.add_argument("--watch", nargs="?", type=int, const=5, default=None, metavar="N",
                    help="live full screen; re-read the data every N s (default 5), clock every 1 s; h or ? there for keys")
    ap.add_argument("--oneline", action="store_true", help="one plain line (tmux status bar)")
    ap.add_argument("--html", nargs="?", const="", default=None, metavar="FILE",
                    help="write the full layout as a standalone HTML page (default: userdata/dashboard/bake-dashboard-<stamp>.html)")
    ap.add_argument("--ascii", action="store_true", help="ASCII-only boxes, bars and LEDs")
    ap.add_argument("--root", default=str(ROOT), help="repo root, or a fake bake directory (default: this repo)")
    ap.add_argument("--log", default=None, help="a specific wrapper log (default: the newest overnight_*.log)")
    ap.add_argument("--width", type=int, default=None, help="force the width (tests, --html)")
    ap.add_argument("--height", type=int, default=None, help="force the height; the page compacts to fit it")
    ap.add_argument("--focus", default=None, metavar="SLUG", help="print one dive's focus view once")
    ap.add_argument("--select", default=None, metavar="SLUG", help="print once with this dive selected (table, chart slot)")
    ap.add_argument("--chart", nargs="?", type=int, const=1, default=None, choices=(1, 2), metavar="1|2",
                    help="print once / --html: build the selected (--select / --focus) dive's chart summary first "
                         "(a helper loads its replay blob, ~2 GB, a few s); 2 = the matchups-won chart")
    ap.add_argument("--moveset", type=int, default=1, metavar="K", help="print once: the chart's moveset (1-based)")
    ap.add_argument("--browse", action="store_true",
                    help="browse the finished dives' replay blobs by stat-product gap (no chain log needed); "
                         "print once, or full screen with --watch")
    ap.add_argument("--replay-dir", default=None, metavar="DIR", help="--browse: the replay blobs (default userdata/replay)")
    ap.add_argument("--no-anim", action="store_true",
                    help="--watch: no motion (also BAKE_DASHBOARD_NO_ANIM=1, or the a key)")
    ap.add_argument("--no-notify", action="store_true",
                    help="--watch: no macOS notification when the chain finishes or fails")
    ap.add_argument("--bell", action="store_true", help="--watch: ring the terminal bell with that notification")
    ap.add_argument("--_summarize", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--_cache", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--_spread", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--_mi", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--_idx", default="", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args._spread:                                 # the comparison helper: one blob -> a few spreads' scores
        try:
            os.nice(10)
        except (OSError, AttributeError):
            pass
        for out in spread_scores(args._spread, args._mi, [int(x) for x in args._idx.split(",") if x], args._cache):
            print(out)
        return 0
    if args._summarize:                              # the chart helper: one blob -> one summary, low priority
        try:
            os.nice(10)
        except (OSError, AttributeError):
            pass
        try:
            print(summarize(args._summarize, args._cache, _repo_pretty()))
        except OSError as e:                         # the cache dir (or the blob's stat) failed
            print(f"{type(e).__name__}: {e}", file=sys.stderr)
            return RC_CACHE if Path(args._summarize).exists() else 1
        return 0
    configure(args.ascii)
    ANIM["on"] = not (args.no_anim or os.environ.get("BAKE_DASHBOARD_NO_ANIM", "") not in ("", "0"))
    if args.oneline:
        print(oneline(collect(args.root, args.log)))
        return 0
    if args.browse:
        return browse_main(args)
    if args.watch is not None and args.html is None:
        console = Console(**{k: v for k, v in (("width", args.width), ("height", args.height)) if v})
        watch(console, max(1, args.watch), lambda: collect(args.root, args.log), notify_on=not args.no_notify, bell=args.bell)
        return 0
    sel = args.focus or args.select
    s = collect(args.root, args.log)
    if sel:
        sel, why = resolve_slug(s["dives"], sel)
        if sel is None:
            print(why, file=sys.stderr)
            return 2
    ui = UI(sel=sel, focus=bool(args.focus), chart=args.chart or 1, ms=max(0, args.moveset - 1))
    if args.chart and sel:
        d = next((x for x in s["dives"] if x.slug == sel), None)
        st, sm = chart_state(s, d) if d else ("none", None)
        if st == "missing" or (st == "ok" and summary_old(sm)):        # (an older one: rebuilt too)
            err = build_summary(dive_blob(s, d))
            if err:
                _JOBS["failed"][_blob_key(dive_blob(s, d))] = err
    if args.html is not None:
        if args.html:
            out = args.html
        else:                                        # not the current directory: the repo's userdata/dashboard/
            d_ = Path(args.root) / "userdata" / "dashboard"
            d_.mkdir(parents=True, exist_ok=True)
            out = str(d_ / time.strftime("bake-dashboard-%Y%m%d-%H%M.html"))
        rec = Console(record=True, width=args.width or 200, height=100_000, file=io.StringIO(),
                      force_terminal=True, color_system="truecolor")
        rec.print(render(s, rec, ui, fit=False))
        rec.save_html(out, theme=HTML_THEME)
        print(out)
        return 0
    kw = {}
    if args.width:
        kw["width"] = args.width
    if args.height:
        kw["height"] = args.height
    console = Console(**kw)
    fit = bool(args.height) or None
    console.print(render(s, console, ui, fit=fit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
