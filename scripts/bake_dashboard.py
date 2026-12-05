#!/usr/bin/env python
"""Read-only Rich dashboard for the overnight bake (scripts/overnight_redive.sh).

    scripts/bake_dashboard.py                 # print the full layout once
    scripts/bake_dashboard.py --watch [N]     # live full screen; data re-read every N s (default 5),
                                              #   clock and the live pulse every 1 s
    scripts/bake_dashboard.py --oneline       # one plain line (tmux status bar, quick check)
    scripts/bake_dashboard.py --html [FILE]   # the full layout as a standalone HTML page
    scripts/bake_dashboard.py --ascii         # ASCII-only boxes, bars and LEDs
    scripts/bake_dashboard.py --root DIR      # another repo root / a fake bake directory (tests)
    scripts/bake_dashboard.py --log FILE      # a specific wrapper log (default: the newest one)
    scripts/bake_dashboard.py --width W --height H   # force the size (tests, --html)
    scripts/bake_dashboard.py --focus SLUG    # print one dive's focus view once
    scripts/bake_dashboard.py --select SLUG   # print once with that dive selected (table, chart slot)
        ... --chart [2] [--moveset K]         #   and build its chart summary first if it is not cached

Keys (--watch): q quit (or back out of a view), r re-read now, j/k or the arrow
keys select a dive (the LED strip marker and the dive table move together),
g/G first/last dive, f the first failed dive, Enter opens the focus view of the
selected dive (or of the live one) with a large chart, Esc back / clear the
selection, c switches the chart (avg battle score / matchups won), m / M the
chart's next / previous moveset, l cycles the log panel 6 lines -> large ->
hidden, t the throughput panel, h or ? the help overlay. Ctrl-C quits from
anywhere and restores the terminal.

Panels (a tall wide terminal, top to bottom):
  header band   title, dives done / total + ML guides done / total, a meter
                and percent, ETA (a duration and a clock time; "excl. Master"
                while the Master step is unmeasured), elapsed, current sims/s,
                current chain step, a live clock; then the attention line (a
                green all-clear, else red / yellow chips; when they do not fit
                on one line the yellow ones lose their detail, then each red
                chip gets a line). When the chain has ended it shows SUCCESS or
                FAILED instead of the ETA (never shed, even at 60 columns).
  dives (LEDs)  one LED per dive, one row group per league (Great / Ultra),
                a gap every 10 (dropped when that keeps a league on one row):
                waiting sockets, the next dive, the live dive (a half-disc,
                amber, it breathes in --watch), done (olive, shaded by how
                long the dive took: fast = dim, slow = bright), done with
                warnings (lemon triangle), failed (red cross). Glyphs differ
                too, so nothing rests on colour alone. A third row, Master,
                has one cell per ML IV guide of the chain's ML step (waiting
                until it runs; the count comes from the step's own line, else
                from opponent_pools/master_top60.txt read as run_iv_guides.py
                reads it, else "Master ?").
  now           the live dive: slug, i/N, elapsed against its prediction, the
                current stage, a Phase 2 moveset strip, a bar from the last
                "sim progress" line with its eta (or how long ago any sim
                activity was seen), sims/s, its latest milestones (its log
                lines when the log panel is off), and on wide screens its
                Phase 1 screening result (top movesets, average scores). In a
                mirror-slayer dive Phase 2 [1/N] carries the whole mirror pass
                and [2..N/N] print in the same second: those show as one
                "batched" step. In the tail steps: the step, ML guide progress.
  chain steps   the dives step and each tail step with durations as they
                finish (history durations, faint, for the ones still to run).
  dives block   left: the dive table, one row per dive (state, duration or
                prediction, last cold-bake time, x faster, movesets, pages, HTML
                MB, peak sims/s), scrolled to keep the selection (else the live
                dive) in view, the selected row highlighted. Right: the chart
                slot. A finished dive: one of its page's two headline scatters
                against stat-product rank (1 = best, at the right), avg battle
                score or matchups won, one braille dot per IV spread, a cell's
                colour = how many spreads it holds, glyphs for SP rank 1, the
                best average, the most matchups won, slayer IVs in gold (cells
                at least half slayer), a legend naming each IV ("charts" below);
                too small for a plot (under 50 x 10), the numbers only. A
                waiting dive: its predicted duration, start and end, dives
                ahead, heavy flag, last cold time; live / failed: its time
                against the prediction, where its time went, Phase 1,
                milestones, the failure.
  throughput    strip chart of minutes per dive, mean / median, pace over the
                last 10 dives, the ETA and its model (n dives behind the
                ratio), the ETA by league (Great / Ultra / Master), output.
  up next       the next dives with a predicted duration and start time each,
                heavy ones flagged, when the Ultra block and the Master step
                start.
  vs last cold  this bake against the last COLD bake: x faster overall, time
                saved so far, and per finished dive (new dives say so).
  burn-down     dives remaining against time, finished (solid) and projected
                (dotted), and the drift of the predicted end of the dive block
                as dives finished (recomputed from the log).
  where the     stacked bars of where the time went (screening, Phase 2 +
  time goes     mirror, scenario sweeps, L51 pass, population, HTML, other),
                for the whole bake and the selected dive, from log timestamps.
  totals        sims with a measured time, sims/s strip chart, best dedup
                ratio, sweep-cache columns hit.
  machine       load average, the bake's resident memory (needs ps: "unknown"
                in the sandbox), memory free, power / battery, lid, disk, data
                cache age.
  events        dive finished / failed, step started / done / failed,
                warnings, sleep gaps; newest first.
  log           6 lines of the wrapper log minus the per-sweep chatter
                (sweep cache / dedup lines); l: large, hidden.
  focus view    one dive: a large chart (finished dives; it has priority: on a
                short screen the details shrink to their key rows), state, start and
                duration, the command (cropped), cache hits, sims/s, replay,
                warnings, its traceback if it failed, the milestone timeline with the time each stage took
                (HTML writes folded into one row), pages written, log lines.

ETA model (one for every panel): each waiting dive's prediction is its time in
the last COLD bake (older chain logs, warm re-renders skipped) x this bake's
ratio sum(actual) / sum(old) over the finished, not-slept dives that have an
old time (unscaled, and said so, until 2 can calibrate it; a league with 2
calibrated dives of its own uses its own ratio, the others are labelled
"extrapolated"); a dive with no old time, or whose old run slept (a clock jump
or a log gap over 15 min), takes this bake's league mean (or the other league's
mean x the ratio of league medians in the newest COLD chain). ETA = the live
dive's remainder + the waiting dives + the tail steps from the last SUCCESS
chain; the Master step counts only once 3 guides have finished in this bake (n
left x the mean of the finished guides' own times, from their "timing:" lines),
until then the ETA says it EXCLUDES it. A bake whose own sweep-cache hit ratio
is over 50 % is flagged WARM (its speed-up is mostly cache, not engine).

Short or narrow screens compact in this order (LEVELS): the log first, then the
hints (legend, footer keys), the burn-down, machine, totals, up next, vs last,
where the time goes, then the events and the dive table shrink, the Phase 1
column and the chart slot go, the throughput details, finished league rows
fold to a one-line meter, the chain steps become one line, the now panel its
key rows, the dive table, the throughput panel and the chain steps go. Lines
left over go to the footer keys (--watch), then the dive table (or the log in
its large mode), then older events. If even the last level is too tall the
page is cut from the bottom (the header always stays).

Charts: a replay blob unpickles to ~2 GB, so the dashboard never loads one. A helper
process (this script with a hidden --_summarize flag, os.nice 10) reduces one blob to a
~100 KB .npz in ~/.cache/gopvpsim/dashboard/ (keyed by the blob's name; a summary made
from another mtime / size of the blob is stale), one helper at a time (across dashboards:
an flock on helper.lock in that dir; temp files of a killed helper are swept). --watch runs it for
the selected dive first, else pre-computes the finished dives newest first (paused while
memory_pressure reports under 15 % free); until a summary exists the slot says "loading
chart...". Print-once / --html show what is cached; --chart builds the selected dive's.
A helper that fails is remembered for that version of the blob (retried when it changes);
an unwritable cache stops the helpers (checked before a blob is loaded); an unreadable
summary is rebuilt.
The definitions (opponent IV mode, the win rule, the SP rank tiebreak) are the page's:
see the comment above CHART_CACHE. Not drawn: the page's builds / regions overlay,
anchor IVs, spec-card spreads, the L51 toggle, opponent filter and hover.

Data sources (read-only; the only files written are the --html page and the cache dir
above: chart summaries, plus history/<log>.json, each old chain log's scan keyed on its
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
inside a running dive (a line every few seconds) quiet for 3 min is a yellow
chip and 5 min is stalled (red); between dives and in the tail steps stalled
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
import math
import os
import re
import select
import shutil
import signal
import statistics
import subprocess
import sys
import time
import unicodedata
from collections import deque
from datetime import date, datetime, time as dtime, timedelta
from functools import lru_cache
from pathlib import Path

from rich import box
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
# So yellow at ~3x and red at ~5x the worst current-engine gap (57-58 s). No Ultra League dive of the
# current engine was in the sample: recheck once the Ultra block has run. Between dives and in the
# tail steps STALL_S still applies (the ship gates' verify_tests prints nothing for ~5 min).
DIVE_QUIET_S = 180     # yellow: a running dive's log quiet this long
DIVE_STALL_S = 300     # red: stalled
SEED_MIN_N = 2         # finished dives with a last-cold-bake time before the speed ratio is applied
SEED_CLAMP = (0.05, 3.0)   # the ratio's clamp (scripts/overnight_eta.py seed_scale uses the same)
WARM_RATIO = 0.5       # a chain log whose sweep-cache hit ratio is above this is warm (overnight_eta.py)
ML_MIN_N = 3           # ML guides finished in this bake before the Master step is extrapolated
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
ML_TIMING = re.compile(r"^    timing: (.+) ([\d.]+)s, sweep cache")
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
BUCKETS = [("screen", "screening"), ("p2", "Phase 2 + mirror"), ("scen", "scenario sweeps"),
           ("l51", "L51 pass"), ("pop", "population"), ("html", "HTML"), ("other", "other")]
BUCKET_C = {"screen": "#c678dd", "p2": "#56b6c2", "scen": "#98c379", "l51": "#d19a66",
            "pop": "#61afef", "html": "#e5a5c5", "other": "#7f8796"}
BUCKET_L = {"screen": "S", "p2": "P", "scen": "C", "l51": "L", "pop": "O", "html": "H", "other": "-"}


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
    minutes: float = None             # from "Done in X min"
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
    p2_lo: int = None                 # first k of a run of same-second Phase 2 headers (batched)
    mirror: bool = False              # a mirror-slayer dive (Phase 2 [1/N] carries the mirror pass)
    last_sim: datetime = None         # newest line of any sim activity (progress, sim done, L51 batch)
    tail: deque = dataclasses.field(default_factory=lambda: deque(maxlen=40))
    traceback: list = None            # the lines of a Python traceback seen while the dive ran
    stages: list = dataclasses.field(default_factory=list)       # (datetime, bucket key): where the time goes
    screens: list = dataclasses.field(default_factory=list)      # Phase 1 blocks: {secs, rows [(rank, moveset, avg)], pruned, label}
    sims: int = 0                     # sims reported WITH a measured time (mirror rounds, sweeps >= 1 s, L51/base batches)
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
        self.ml = {"n": None, "ok": 0, "fail": 0, "done": None, "items": [], "secs": []}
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
        d.start, d.end, d.minutes = None, None, None
        self.cur = d
        if self.found_n is None:
            self.found_n = n

    def _indented(self, line):
        cur = self.cur
        if line.startswith("    timing: "):
            m = ML_TIMING.match(line)
            if m:
                self.ml["secs"].append(float(m[2]))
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
                cur.state, cur.minutes, cur.end = "done", float(m[1]), cur.last_ts or self.last_ts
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
                secs = float(m[2])                   # served from the cache and carry absurd rates: skipped
                if secs >= 1.0:
                    d.sims += int(m[1].replace(",", ""))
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
            if m:
                d.rates.append(int(m[2].replace(",", "")))
                d.sims += int(float(m[1]) * d.rates[-1])
                d.round_done, d.last_sim = True, ts
            return
        if " sims in " in body and body[:1] in "Lb":
            m = L51_BATCH.match(body)
            if m:                                    # a best-buddy / base-form batch: one per (moveset, scenario)
                secs = float(m[3])
                if secs > 0 and m[2] != "0":         # "base 0 sims in 1.0s": served from the cache, no rate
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
            self._stage(d, ts, "p2")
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
                d.round_done, d.progress = False, None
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
NO_HISTORY = {"tail": {}, "tail_src": None, "tail_warm": None, "league_med": {}, "league_src": None,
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
           "slugs": {}, "slug_logs": []}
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


HISTORY_V = 1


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
        elif m[1]:
            cur, slept = m[1].decode(), False
        elif m[2]:
            if cur:
                mins.setdefault(league_of(cur), []).append(float(m[2]))
                slugs[cur] = (float(m[2]), slept)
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
    return {"mins": mins, "tail": tail, "success": b"=== overnight chain SUCCESS" in data[-4096:],
            "slugs": slugs, "ratio": hits / total if total else None}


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
              "chain_proc": None, "load": None, "cores": None, "batt_pct": None, "workers_mb": None}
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


def league_est(clean, leagues, med):
    """({league: minutes}, {league: note}): this bake's mean per league over `clean` (finished,
    not slept) dives; a league with none takes the busiest league's mean times the history ratio
    of medians (or 1x, said so)."""
    by = {}
    for d in clean:
        by.setdefault(d.league, []).append(d.minutes)
    mean = {lg: _mean(v) for lg, v in by.items()}
    est, note = {}, {}
    for lg in leagues:
        if lg in mean:
            est[lg], note[lg] = mean[lg], "this bake's mean"
        elif mean:
            src = max(mean, key=lambda k: len(by[k]))
            if lg in med and src in med and med[src]:
                r = med[lg] / med[src]
                est[lg], note[lg] = mean[src] * r, f"{src} x{r:.2f} by history"
            else:
                est[lg], note[lg] = mean[src], f"assumed = {src} pace"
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
    # A league with SEED_MIN_N calibrated dives of its own uses its own ratio; the others take the
    # pooled one (extrapolated from the other league(s), which the screen says).
    by = {}
    for a, o, lg in pairs:
        by.setdefault(lg, []).append((a, o))
    lg_ratio = {lg: (clamp(sum(a for a, _ in v) / sum(o for _, o in v)), len(v)) for lg, v in by.items()
                if len(v) >= SEED_MIN_N}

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
    t["tail_known"], t["tail_s"], t["eta_excl_ml"] = False, None, False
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
    ml = p.ml if p else {"n": None, "ok": 0, "fail": 0, "done": None, "items": [], "secs": []}
    st = next((x for x in s["steps"] if x.short == "ML IV guides"), None)
    out = {"n": ml["n"] or (len(pool) if pool else None), "from_pool": not ml["n"] and bool(pool),
           "pool": pool or [], "ok": ml["ok"], "fail": ml["fail"], "items": ml["items"],
           "state": st.state if st else "pending", "mean_s": None, "remaining_s": None,
           "hist_s": (hist.get("tail") or {}).get("ML IV guides"), "hist_warm": hist.get("tail_warm")}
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
    if st and st.state in ("done", "warn", "failed"):
        out["remaining_s"] = 0.0
    elif out["mean_s"] is not None and out["n"]:
        left = max(0, out["n"] - done)
        # the running guide has been going since the last one finished (approximated by the step's
        # elapsed time minus the finished guides' durations; that also counts the preflight, so it
        # can only make the running guide look further along): its share is the mean minus that
        cur = max(0.0, (now_dt - st.start).total_seconds() - sum(durs[:done])) if left else 0.0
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
    if p:
        warns = [w for w in p.warnings if "sprite for" not in w[1]]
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
                          f"(~{fmt_min(t['live_est'])}, {src})")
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
RUN_DARK, RUN_BRIGHT = "#d19a66", "#ffd580"


def configure(ascii_=False):
    """Pick the glyph set (--ascii)."""
    global ASCII, BOX, FULL, EMPTY, DIAMOND, LED, SOCKET, LIVE_G, SPARK, PARTIAL, VBAR, DOT, ARROW
    global G_OK, G_BAD, G_WARN, G_ON, G_OFF, G_NEXT, G_SEL, ELLIP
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
LIVE_TRACK = mix(TROUGH, RUN_DARK, 0.35)
DONE_DARK, DONE_BRIGHT = mix(BG, OK, 0.66), mix(OK, "#ffffff", 0.40)   # dark end >= 3.5:1 on BG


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


def gradient(frac, width, dark, bright, track=TROUGH):
    """A meter on a solid track whose filled cells fade dark -> bright, ending on an eighth of a cell."""
    frac = max(0.0, min(1.0, frac))
    width = max(0, width)
    n = int(round(frac * width)) if ASCII else int(frac * width + 1e-9)
    eighths = 0 if ASCII or n >= width else int((frac * width - n) * 8)
    t = Text()
    for i in range(n):
        t.append(FULL, Style(color=mix(dark, bright, i / max(1, width - 1)), bgcolor=None if MONO else track))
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
    t.append(f" {title} ", f"bold {BAR_BG} on {accent}" if solid else f"bold {mix(accent, '#ffffff', 0.15)} on {mix(BG, accent, 0.20)}")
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


def attention_line(s, width=None):
    """([Text, ...], is_bare_all_clear). One line when it fits; else yellow chips lose their
    detail; else each red chip gets a line of its own and the yellows share one cropped line.
    Never folds inside a chip."""
    items = s["alerts"]
    if not items:
        age = s["log_age"]
        ago = f", log written {fmt_dur(age)} ago" if age is not None and s["chain"]["result"] == "running" else ""
        return [Text.assemble(chip(f"all clear{ago}", G_OK, OK), no_wrap=True, overflow=ELLIP)], True

    def one(its, tight):
        t = Text(no_wrap=True, overflow=ELLIP)
        for i, (sev, msg) in enumerate(its):
            t.append(" " if i or not tight else "")
            t.append_text(chip(msg, G_BAD, RED, True, tight) if sev == "red" else chip(msg, G_WARN, WARN, True, tight))
        return t

    shortened = [(sev, msg if sev == "red" else _short_alert(msg)) for sev, msg in items]
    for its, tight in ((items, False), (items, True), (shortened, True)):
        t = one(its, tight)
        if width is None or len(t.plain) <= width:
            return [t], False
    lines = [one([x], True) for x in shortened if x[0] == "red"]
    yel = [x for x in shortened if x[0] == "yellow"]
    if yel:
        lines.append(one(yel, True))
    return lines, False


def header(s, width, refresh_in=None, hint=False):
    """The header band: line 1 title, meter, ETA (or the final state), step, sims/s, clock; then
    the attention line(s) (folded onto line 1 when it is the bare all-clear and fits). Shed in
    this order when narrow: the date, elapsed, sims/s, step, the meter; the ETA or the final
    state is never shed."""
    now = s["now"] if refresh_in is None else datetime.now()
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
        if t.get("eta_excl_ml"):
            eta.append(" excl. Master", WARN)
    elif t.get("waiting_list"):
        eta.append("  ETA ", FAINT).append("waiting for the dive list", DIM)
    elif s["chain"]["result"] in ("running", "stalled"):
        eta.append("  ETA ", FAINT).append("after the first dive", DIM)
    start = s["chain"]["start"]
    end = s["chain"]["end"] or now
    elapsed = Text()
    if start:
        elapsed.append("  elapsed ", FAINT).append(fmt_dur((end - start).total_seconds()), VALUE)
    step = Text()
    cur = s["chain"]["step"]
    if cur is not None:
        k = next((i for i, st in enumerate(s["steps"]) if st is cur), None)
        step.append("  step ", FAINT).append(f"{k + 1}/{len(STEPS)} " if k is not None and k < len(STEPS) else "", DIM)
        step.append(cur.short, VALUE)
    sims = Text()
    if t["sims_s"] and s["live"]:
        sims.append("  ", FAINT).append(fmt_rate(t["sims_s"]), VALUE).append(" sims/s", FAINT)
    right = Text(f"{now:%a %Y-%m-%d} ", DIM).append(f"{now:%H:%M}", f"bold {INK}").append(f":{now:%S}", FAINT)
    tail = Text()
    if hint and refresh_in is not None:
        tail.append(f"   refresh {max(0, int(refresh_in))}s  ? help", FAINT)
    if s.get("collect_error"):
        tail.append(f"   refresh failed: {s['collect_error'][:50]}", f"bold {RED}")
    tail.append(" ")
    right.append_text(tail)
    METER_MIN = 8                                # "  " + 6 cells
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
    if mlt.plain and mlt not in keep and room < len(short_ml.plain) and eta.plain.endswith(" excl. Master"):
        eta.right_crop(len(" excl. Master"))         # narrow: make room for the ML count first
        eta.append(" excl.ML", WARN)
        room += len(" excl. Master") - len(" excl.ML")
    if mlt.plain and mlt not in keep and room < len(short_ml.plain) and right.plain.startswith(f"{now:%H:%M}:"):
        room += len(right.plain)
        right = Text(f"{now:%H:%M}", f"bold {INK}").append_text(tail)
        room -= len(right.plain)
    if mlt.plain and mlt not in keep and room < len(short_ml.plain) and eta.plain.endswith(" excl.ML"):
        eta.right_crop(len(" excl.ML"))
        eta.append("+ML?", WARN)
        room += len(" excl.ML") - len("+ML?")
    if mlt.plain and mlt not in keep and room >= len(short_ml.plain):
        mlt = short_ml                               # the ML count stays, short: 148 dives are not everything
        keep.append(mlt)
        room -= len(mlt.plain)
    if room < 0 and fin is None and t["eta_s"] is not None:      # very narrow: the ETA without its clock time
        short = Text("  ETA ", FAINT).append(fmt_dur(t["eta_s"]), f"bold {INK}")
        if t.get("eta_excl_ml"):
            short.append("+ML?", WARN)
        room += len(eta.plain) - len(short.plain)
        eta = short
    elif room < 0 and fin is not None:                          # very narrow: the bare end state
        ok = s["chain"]["result"] == "success"
        short = Text("  ").append_text(chip("SUCCESS" if ok else "FAILED", G_OK if ok else G_BAD, OK if ok else RED, True))
        room += len(eta.plain) - len(short.plain)
        eta = short
    attention, clear = attention_line(s, width)
    fold = clear and room - len(attention[0].plain) - 3 >= METER_MIN + 8
    if fold:
        room -= len(attention[0].plain) + 3
    if mlt in keep:
        left.append_text(mlt)
        need = len(" of dives") + (METER_MIN if room >= METER_MIN else 0)       # never at the meter's cost
        if room >= need:
            # beside "+ 0/65 ML guides" the meter and the % count dives only: said so
            pct.append(" of dives", FAINT)
            room -= len(" of dives")
    if room >= METER_MIN:
        left.append("  ").append_text(gradient(frac, min(40, room - 2), ACC_DARK, ACC_BRIGHT, track=mix(BAR_BG, "#ffffff", 0.11)))
    left.append_text(pct)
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


def footer_row(refresh_in, width, log_shown=True):
    """The key hints; when narrow they drop r, t, then l, f, m M, c, enter (j k, ? and q stay).
    With the log panel not on screen, l (the only way back to it) outlasts f and m M."""
    right = Text("refresh in ", FAINT).append(f"{max(0, int(refresh_in or 0))}", f"bold {VALUE}").append(" s ", FAINT)
    items = [("j k " + ("up dn" if ASCII else "↑ ↓"), "select"), ("enter", "focus"), ("c", "chart"), ("m M", "moveset"), ("f", "first failed"), ("l", "log"), ("t", "throughput"),
             ("r", "re-read"), ("?", "help"), ("q", "quit")]
    drop = ["r", "t", "l", "f", "m M", "c", "enter"] if log_shown else ["r", "t", "f", "m M", "l", "c", "enter"]
    while True:
        left = Text(" ")
        for keys, what in items:
            for k in keys.split():
                left.append_text(keycap(k, solid=False)).append(" ")
            left.append(f"{what}   ", DIM)
        if len(left.plain) + len(right.plain) <= width or not drop:
            break
        k = drop.pop(0)
        items = [x for x in items if x[0] != k]
    return band(left, right)


def _done_shade(s):
    """dive slug -> 0..1 (fast = 0, slow = 1) on a log scale between the fastest dive and the
    90th percentile, so one sleep-inflated dive does not flatten the rest."""
    mins = sorted(m for m in s["thr"]["mins"] if m and m > 0)
    if not mins:
        return {}
    lo = mins[0]
    hi = max(mins[int(0.9 * (len(mins) - 1))], lo * 1.2)
    out = {}
    for d in s["dives"]:
        if d.state == "done" and d.minutes:
            out[d.slug] = max(0.0, min(1.0, math.log(max(d.minutes, lo) / lo) / math.log(hi / lo)))
    return out


def led_cell(d, state, sel, shimmer, shade, is_next):
    if state == "failed":
        ch, st = G_BAD, Style(color=RED, bold=True)
    elif state == "running":
        ch = LIVE_G                              # its own glyph in every mode, not colour alone
        st = Style(color=mix(RUN_DARK, RUN_BRIGHT, breathe()) if shimmer else RUN_BRIGHT,
                   bgcolor=None if ASCII or MONO else (mix(TROUGH, RUN_DARK, 0.25 + 0.5 * breathe(2)) if shimmer else LIVE_TRACK))
    elif state == "done" and d.warnings:
        ch, st = G_WARN, Style(color=WARN)
    elif state == "done":
        ch, st = LED, Style(color=mix(DONE_DARK, DONE_BRIGHT, shade.get(d.slug, 0.5)))
    elif is_next:
        ch, st = G_NEXT, Style(color=VIOLET)
    else:
        ch, st = SOCKET, Style(color=SOCKET_C)
    if sel:
        st = Style(reverse=True) if MONO else st + Style(bgcolor=ACC_BRIGHT, color=BAR_BG)
    return ch, st


def leds_panel(s, width, sel=None, shimmer=False, fold=False, legend=True):
    """One LED per dive, a row group per league, a gap every 10; fold: finished leagues
    (nothing waiting or running, nothing failed) become one meter line."""
    dives = s["dives"]
    inner = width - 4
    if not dives:
        msg = "no dives listed yet" if s["parser"] else "no wrapper log found under userdata/logs/20??-??/overnight_*.log"
        ml = s.get("ml") or {}
        if ml.get("n") and ml.get("state") != "pending":           # a chain (or --log) with the ML step only
            nw = len(str(ml["n"]))
            rows = master_rows(s, 7 + 2 * nw + 2, nw, inner - (7 + 2 * nw + 2), True, fold, shimmer)
            return panel("dives", Group(Text(msg, FAINT), *rows), note=f"{ml['n']} Master guides")
        return panel("dives", Text(msg, FAINT))
    shade = _done_shade(s)
    live = s["live"]
    nxt = None
    if s["chain"]["result"] in ("running", "stalled"):
        nxt = next((d for d in dives if d.state == "waiting"), None)
    rows = []
    ml = s.get("ml") or {}
    nw = max([len(str(sum(d.league == lg for d in dives))) for lg in {d.league for d in dives}] + [len(str(ml.get("n") or 0))])
    label_w = 7 + 2 * nw + 2                   # "Master " + "nn/nn" + " ": one width for every row
    avail = inner - label_w
    # a gap every 10 LEDs, unless dropping the gaps keeps some league on one row; then no gaps
    # anywhere (one look for the whole strip)
    sizes = [sum(d.league == lg for d in dives) for lg in {d.league for d in dives}]
    gaps = not any(n + (n - 1) // 10 > avail >= n for n in sizes)
    for lg in ("Great", "Ultra", "Master", "?"):
        group = [d for d in dives if d.league == lg]
        if not group:
            continue
        n_done = sum(d.state == "done" for d in group)
        lab = Text(f"{lg:<6} ", f"bold {ACCENT}").append(f"{n_done:>{nw}}/{len(group):<{nw}}", DIM)
        lab.append(" " * (label_w - len(lab.plain)))
        finished = all(d.state in ("done", "failed") for d in group) and not any(d.state == "failed" for d in group)
        if fold and finished:
            mins = [d.minutes for d in group if d.minutes]
            note = Text(f"  all done, mean {(_mean(mins) or 0):.1f} min", DIM)
            n_warn = sum(1 for d in group if d.warnings)
            if n_warn:
                note.append(f", {n_warn} warned", WARN)
            mw = max(8, inner - label_w - len(note.plain))
            rows.append(Text.assemble(lab, gradient(1.0, mw, DONE_DARK, DONE_BRIGHT), note))
            continue
        per_row = avail if not gaps else (max(1, (avail + 1) // 11) * 10 if avail >= 10 else max(1, avail))
        for r0 in range(0, len(group), per_row):
            line = Text.assemble(lab, no_wrap=True, overflow="crop") if r0 == 0 else Text(" " * label_w, no_wrap=True, overflow="crop")
            for j, d in enumerate(group[r0:r0 + per_row]):
                if gaps and j and j % 10 == 0 and per_row >= 10:
                    line.append(" ")
                ch, st = led_cell(d, d.state, sel == d.slug, shimmer, shade, d is nxt)
                line.append(ch, st)
            rows.append(line)
    if not any(d.league == "Master" for d in dives):
        rows += master_rows(s, label_w, nw, avail, gaps, fold, shimmer)
    if legend:
        rows.append(legend_row())
    if sel:
        d = next((x for x in dives if x.slug == sel), None)
        if d:
            rows.append(Text.assemble((f"{G_SEL} ", f"bold {ACC_BRIGHT}"), dive_summary(d, s)))
    note = " + ".join(f"{sum(d.league == lg for d in dives)} {lg}" for lg in ("Great", "Ultra", "Master") if any(d.league == lg for d in dives))
    if not any(d.league == "Master" for d in dives):
        note += " + Master not run" if ml.get("not_run") else f" + {ml.get('n') or '?'} Master guides"
    return panel("dives", Group(*rows), note=note)


def master_rows(s, label_w, nw, avail, gaps, fold, shimmer):
    """The Master League row: one cell per ML IV guide of the chain's ML step (waiting until the
    step runs; the count from the step's own line, else the pool file run_iv_guides.py reads).
    Not selectable: the guides are not dives."""
    ml = s.get("ml") or {}
    n = ml.get("n")
    if ml.get("not_run"):
        lab = Text(f"{'Master':<6} ", f"bold {ACCENT}").append(" " * max(0, label_w - 7))
        return [lab.append(f"not run (chain {ml.get('chain_result')} before the ML step)", FAINT)]
    if not n:
        lab = Text(f"{'Master':<6} ", f"bold {ACCENT}").append(f"{'?':>{nw}}", DIM)
        return [lab.append("   guide count unknown (no pool file; the step has not started)", FAINT)]
    lab = Text(f"{'Master':<6} ", f"bold {ACCENT}").append(f"{ml['done']:>{nw}}/{n:<{nw}}", DIM)
    lab.append(" " * (label_w - len(lab.plain)))
    status = {i: ok for i, _, ok, *_ in ml.get("items", [])}
    running = ml.get("state") == "running"
    if fold and ml.get("state") in ("done", "warn") and not ml["fail"]:
        note = Text(f"  all {n} guides done", DIM)
        return [Text.assemble(lab, gradient(1.0, max(8, avail - len(note.plain)), DONE_DARK, DONE_BRIGHT), note)]
    per_row = avail if not gaps else (max(1, (avail + 1) // 11) * 10 if avail >= 10 else max(1, avail))
    out = []
    nxt = max(status, default=0) + 1
    for r0 in range(0, n, per_row):
        line = Text.assemble(lab, no_wrap=True, overflow="crop") if r0 == 0 else Text(" " * label_w, no_wrap=True, overflow="crop")
        for j, i in enumerate(range(r0 + 1, min(n, r0 + per_row) + 1)):
            if gaps and j and j % 10 == 0 and per_row >= 10:
                line.append(" ")
            if i in status:
                ch, st = (LED, Style(color=mix(DONE_DARK, DONE_BRIGHT, 0.5))) if status[i] else (G_BAD, Style(color=RED, bold=True))
            elif running and i == nxt:
                ch, st = led_cell(None, "running", False, shimmer, {}, False)
            else:
                ch, st = SOCKET, Style(color=SOCKET_C)
            line.append(ch, st)
        out.append(line)
    if ml.get("state") == "pending" and out:
        room = label_w + avail - len(out[-1].plain)
        hints = (["  waiting for the ML step (count from the pool file)"] if ml.get("from_pool") else []) + \
            ["  waiting for the ML step", "  (waiting)"]
        out[-1].append(next((h for h in hints if len(h) <= room), hints[-1]), FAINT)
    return out


def legend_row():
    lg = Text(no_wrap=True, overflow=ELLIP)
    for ch, st, what in ((LED, Style(color=DONE_DARK), "done fast"), (LED, Style(color=DONE_BRIGHT), "slow"),
                         (LIVE_G, Style(color=RUN_BRIGHT, bgcolor=None if ASCII or MONO else LIVE_TRACK), "live"),
                         (G_NEXT, Style(color=VIOLET), "next"), (SOCKET, Style(color=SOCKET_C), "waiting"),
                         (G_WARN, Style(color=WARN), "warned"), (G_BAD, Style(color=RED, bold=True), "failed")):
        lg.append(ch, st).append(f" {what}   ", FAINT)
    return lg


def dive_summary(d, s):
    t = Text()
    t.append(f"[{d.idx}/{s['n_total']}] ", DIM).append(d.slug, f"bold {INK}")
    if d.state == "done":
        t.append(f"  done in {d.minutes:.1f} min", OK)
        if d.end:
            t.append(f" at {fmt_when(d.end, s['now'])}", DIM)
    elif d.state == "failed":
        t.append(f"  {G_BAD} FAILED (exit {d.exit_code})", f"bold {RED}")
    elif d.state == "running":
        t.append(f"  running {fmt_dur((s['now'] - d.start).total_seconds()) if d.start else ''}", RUN_BRIGHT)
    else:
        t.append("  waiting", FAINT)
    if d.warnings:
        t.append(f"  {G_WARN} {len(d.warnings)} warning{'s' if len(d.warnings) != 1 else ''}", WARN)
    t.append("   enter: details", FAINT)
    return t


def sims_text(d, now, width):
    """The sims row: the bar of the newest sim progress line while a round runs, else how long
    ago any sim activity (a round's progress / sim done, an L51 best-buddy batch) was seen."""
    pr = d.progress
    if pr and pr[2] < 100 and (d.last_sim is None or pr[5] >= d.last_sim):
        a, b, pct, el, eta, ts = pr
        tail = Text(f" {pct:3d}%", f"bold {VALUE}").append(f" {a}/{b} chunks", DIM)
        tail.append(f", eta {eta}s", VALUE).append(f" ({fmt_dur((now - ts).total_seconds())} ago)", FAINT)
        w = max(6, min(30, width - len(tail.plain) - 1))
        return Text.assemble(gradient(pct / 100, w, RUN_DARK, RUN_BRIGHT), tail)
    if d.last_sim is None:
        return None
    age = fmt_dur((now - d.last_sim).total_seconds())
    if pr and pr[5] == d.last_sim:
        return Text(f"last sim round finished {age} ago ({pr[1]} chunks{f', {pr[3]}s' if pr[3] is not None else ''})", DIM)
    return Text(f"last sim batch {age} ago", DIM)


POST_P2 = ("scenario runs", "best-buddy", "base-form", "L51", "population", "rendering", "writing HTML", "analysis")


def p2_strip(d):
    """The Phase 2 moveset strip: done / live / waiting per moveset. A same-second run of headers
    (batched from the mirror pass) and a dive past Phase 2 show those movesets as through."""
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
    if live:
        t.append(f" {k}/{n} ", f"bold {VALUE}").append(mv, DIM)
        if d.mirror and k == 1:
            t.append(f" {DOT} with the mirror pass", FAINT)
    elif d.p2_lo:
        t.append(f" {k}/{n} through", VALUE).append(f"  {d.p2_lo}-{k} batched from the mirror pass", FAINT)
    else:
        t.append(f" {k}/{n} through", VALUE)
    return t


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


def now_panel(s, width, brief=False, shimmer=False, n_lines=3, recent="log", screen=True):
    """The live dive (or the step in progress, or the final state). recent: what the last
    n_lines rows show, the dive's log lines ("log") or its latest milestones ("miles", when the
    log panel is on screen and would repeat the lines)."""
    now = s["now"]
    d = s["live"]
    inner = width - 4
    ch = s["chain"]
    if d is not None:
        el = (now - d.start).total_seconds() if d.start else 0
        rows = []
        head = Text()
        lamp = Style(color=mix(RUN_DARK, RUN_BRIGHT, breathe()) if shimmer else RUN_BRIGHT, bold=True)
        head.append(f"{G_ON} ", lamp).append(d.slug, f"bold {INK}").append(f"  [{d.idx}/{s['n_total']}]", DIM)
        head.append(f"  {d.league}", ACCENT)
        rows.append(("dive", head))
        e = Text(fmt_dur(el), f"bold {RUN_BRIGHT}")
        est = s["thr"]["live_est"]
        if est:
            e.append(f"  of ~{est:.1f} min est.", DIM)
            if s["thr"]["overshoot"]:
                e.append(f"  {G_WARN} running long (+{el / 60 - est:.1f} min)", WARN)
        if d.start:
            e.append(f"  since {d.start:%H:%M:%S}", FAINT)
        rows.append(("elapsed", e))
        rows.append(("phase", Text(d.phase or "starting", f"bold {VALUE}")))
        if d.phase2:
            rows.append(("P2", p2_strip(d)))
        if d.activity and not (d.phase.startswith("Phase 2") and d.phase2 and d.activity == d.phase2[2]):
            rows.append(("now", Text(d.activity, DIM)))
        sims = sims_text(d, now, inner - 9)
        if sims is not None:
            rows.append(("sims", sims))
        stat = Text()
        if d.rates:
            stat.append(f"{d.rates[-1]:,}", VALUE).append(" sims/s", FAINT)
        if d.cache_tot:
            stat.append(("   " if stat.plain else "") + f"cache {d.cache_hit}/{d.cache_tot} columns hit", DIM)
        if d.pages:
            stat.append(("   " if stat.plain else "") + f"{len(d.pages)} page{'s' if len(d.pages) != 1 else ''} written", DIM)
        if stat.plain and not brief:
            rows.append(("rate", stat))
        body = [kv(rows, 7)]
        if not brief and n_lines:
            if recent == "miles":
                g = Table.grid(padding=(0, 2))
                g.add_column(no_wrap=True, style=FAINT)
                g.add_column(no_wrap=True, justify="right")
                g.add_column(no_wrap=True, overflow=ELLIP)
                for ts, dur, label, cur in milestone_rows(d, now)[-n_lines:]:
                    g.add_row(f"{ts:%H:%M:%S}", Text(fmt_dur(dur) if dur is not None else "", f"bold {RUN_BRIGHT}" if cur else DIM),
                              Text(label, RUN_BRIGHT if cur else VALUE))
                body.append(g)
            else:
                body.append(log_lines([x for x in d.tail if x.startswith("[")], n_lines, inner))
        if screen and d.screens and inner >= 130:
            sw = min(64, inner // 2 - 4)
            g = Table.grid(expand=True, padding=(0, 0, 0, 3))
            g.add_column(ratio=1)
            g.add_column(width=sw)
            g.add_row(Group(*body), Group(*screening_rows(d, sw)))
            body = [g]
        return panel("now", Group(*body), note="live dive", accent=RUN_DARK)
    rows = []
    if ch["result"] in ("success", "failed"):
        rows.append(("chain", final_chip(s)))
        if ch["start"] and ch["end"]:
            rows.append(("ran", Text(f"{ch['start']:%a %H:%M} {ARROW} {ch['end']:%a %H:%M}  ({fmt_dur((ch['end'] - ch['start']).total_seconds())})", VALUE)))
    elif ch["step"] is not None:
        st = ch["step"]
        rows.append(("step", Text(st.short, f"bold {INK}").append(f"  running {fmt_dur((now - st.start).total_seconds()) if st.start else ''}", RUN_BRIGHT)))
        ml = s["parser"].ml if s["parser"] else None
        if st.short == "ML IV guides" and ml:
            done = ml["ok"] + ml["fail"]
            line = Text(f"{done}/{ml['n'] or '?'} guides", VALUE)
            if ml["fail"]:
                line.append(f"  {G_BAD} {ml['fail']} failed", f"bold {RED}")
            if ml["n"]:
                line.append("  ").append_text(gradient(done / ml["n"], 24, RUN_DARK, RUN_BRIGHT))
            rows.append(("ML", line))
    elif ch["result"] == "none":
        rows.append(("chain", Text(ch["why"], f"bold {RED}")))
    elif s["parser"] is not None and not s["parser"].steps:
        rows.append(("chain", Text("waiting for the first step", FAINT)))
    else:
        rows.append(("chain", Text(f"{ch['result']}: {ch['why'] or 'between steps'}", DIM)))
    body = [kv(rows, 7)] if rows else []
    if not brief and s["parser"] and n_lines:
        body.append(log_lines(quiet(s["parser"].tail), n_lines, inner))
    return panel("now", Group(*body))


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


def steps_panel(s, compact=False, width=None):
    """The chain steps with durations. compact: one line; when the names do not fit, runs of
    done / pending steps become counts (ok x4, o x3) and the running, failed and last steps keep
    their names."""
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
                    t.append(g + " ", c).append(name, DIM if st.state == "pending" else f"bold {INK}" if st.state == "running" else VALUE)
                i = j + 1
            return t
        t = line(False)
        if width is not None and len(t.plain) > width - 4:
            t = line(True)
        return panel("chain steps", t)
    g = Table.grid(padding=(0, 1))
    g.add_column(no_wrap=True)
    g.add_column(no_wrap=True)
    g.add_column(no_wrap=True, justify="right")
    ml_note = None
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
            else:
                dur = Text("?", f"bold {WARN}")
                ml_note = Text("? = unmeasured" + (f" ({fmt_dur(hist[st.short])} {'warm' if ml.get('hist_warm') else 'cold'})"
                                                   if st.short in hist else " in this bake"), WARN)
        elif st.state == "pending" and st.short in hist:
            dur = Text(f"~{fmt_dur(hist[st.short])}", FAINT)
        else:
            dur = Text("")
        name = Text(st.short, f"bold {INK}" if st.state == "running" else DIM if st.state == "pending" else VALUE)
        g.add_row(Text(gl, c), name, dur)
    if ml_note is not None:
        ml_note.no_wrap, ml_note.overflow = True, ELLIP
        return panel("chain steps", Group(g, ml_note))
    return panel("chain steps", g)


def step_glyph(st):
    return {"done": (G_OK, OK), "failed": (G_BAD, f"bold {RED}"), "warn": (G_WARN, WARN),
            "running": (G_ON, f"bold {RUN_BRIGHT}")}.get(st.state, (G_OFF, FAINT))


def ml_eta_text(s):
    """The Master step for the ETA lines: measured (n x mean) once ML_MIN_N guides finished in this
    bake, else 'unmeasured (3m24s last warm run)'."""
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
        return t.append(")", FAINT)
    t.append(f"Master {n if n else '?'} guides ", VALUE).append("unmeasured", f"bold {WARN}")
    if ml.get("hist_s") is not None:
        t.append(f" ({fmt_dur(ml['hist_s'])} last {'warm' if ml.get('hist_warm') else 'cold'} run)", FAINT)
    return t


def model_text(s):
    """The ETA model in one line: last cold time x ratio, with the ratio's n and league mix; a
    league predicted with another league's ratio says 'extrapolated'; a warm bake says so."""
    t = s["thr"]
    model = Text()
    if t["calibrated"]:
        model.append("last cold time x ", DIM)
        own = t.get("lg_ratio") or {}
        for i, (lg, (r, k)) in enumerate(own.items()):
            model.append(("; " if i else "") + f"{lg} {r:.2f}", VALUE).append(f" (n={k})", FAINT)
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
    if t.get("warm") is not None:
        model.append(f"  this bake is WARM ({t['warm']:.0%} cache hits)", f"bold {WARN}")
    return model


def throughput_panel(s, width, brief=False):
    t = s["thr"]
    now = s["now"]
    inner = width - 4
    rows = []
    if t["mins"] and not brief:
        mins = t["mins"]
        w = max(8, inner - 12)
        shown = mins[-w:]
        hi = sorted(mins)[int(0.95 * (len(mins) - 1))] if len(mins) > 3 else max(mins)
        sp = sparkline(shown, lo=0, hi=max(hi, 0.1))
        if len(shown) < len(mins):
            sp.append(f" last {len(shown)}", FAINT)
        rows.append(("min/dive", sp))
    if t["mins"]:
        line = Text()
        line.append(f"mean {t['mean']:.1f} min", VALUE).append(f"  median {t['median']:.1f}", VALUE)
        if t["slowest"] and brief:
            line.append(f"  slowest {t['slowest'][1]:.1f} min ", VALUE).append(f"({short_slug(t['slowest'][0])})", DIM)
        rows.append(("per dive", line))
        if t["last10"] is not None and not brief:
            ch = (t["last10"] / t["mean"] - 1) * 100 if t["mean"] else 0
            l10 = Text(f"{t['last10']:.1f} min/dive", VALUE).append(f" vs {t['mean']:.1f} overall ", DIM)
            l10.append(f"({ch:+.0f}%)", WARN if ch > 25 else OK if ch < -10 else DIM)
            if t["n_slept"]:
                l10.append(f"  {t['n_slept']} slept dive{'s' if t['n_slept'] != 1 else ''} left out of the pace", FAINT)
            rows.append(("last 10", l10))
    else:
        rows.append(("per dive", Text("no dive finished yet", FAINT)))
    eta = Text()
    if t["eta_s"] is not None:
        eta.append(fmt_dur(t["eta_s"]), f"bold {INK}").append(f" {ARROW} ", FAINT).append(fmt_when(now + timedelta(seconds=t["eta_s"]), now), f"bold {ACC_BRIGHT}")
        if t["tail_known"]:
            eta.append(f"  incl. tail ~{fmt_dur(t['tail_s'])} (history)", FAINT)
        else:
            eta.append("  excludes the tail steps (no history)", FAINT)
        if t.get("eta_excl_ml"):
            eta.append("  EXCLUDES a cold Master bake", f"bold {WARN}")
    elif s["chain"]["result"] in ("success", "failed", "dead"):
        eta.append(f"none: chain {s['chain']['result']}", FAINT)
    else:
        eta.append("after the first dive finishes", FAINT)
    rows.append(("ETA", eta))
    if t["eta_s"] is not None and s["history"].get("slugs"):
        rows.append(("model", model_text(s)))
    if (t["eta_parts"] or s.get("ml")) and not brief and t["eta_s"] is not None:
        for i, (name, n, est, note) in enumerate(t["eta_parts"]):
            lg = Text(f"{name} {n} x {est:.1f} min", VALUE).append(f" = {fmt_dur(n * est * 60)}", DIM)
            if note != "last cold bake":
                lg.append(f" ({note})", FAINT)
            rows.append(("by league" if not i else "", lg))
        rows.append(("by league" if not t["eta_parts"] else "", ml_eta_text(s)))
    if not brief:
        rows.append(("output", Text(f"{t['pages']} pages", VALUE).append(f", {t['html_mb']:,.0f} MB HTML", DIM)))
        # slept dives are left out here too (their minutes include the sleep), and said so
        done = sorted((d for d in s["dives"] if d.minutes is not None and not d.slept), key=lambda d: -d.minutes)
        if len(done) > 1:
            sl = Text(no_wrap=True, overflow=ELLIP)
            for i, d in enumerate(done[:3]):
                sl.append(("   " if i else "") + f"{d.minutes:.1f} min ", VALUE).append(short_slug(d.slug), DIM)
            if t["n_slept"]:
                sl.append(f"   ({t['n_slept']} slept left out)", FAINT)
            rows.append(("slowest", sl))
    note = f"{fmt_rate(t['sims_s'])} sims/s now" if t["sims_s"] and s["live"] else ""
    g = kv(rows, 9)
    g.columns[1].no_wrap, g.columns[1].overflow = False, "fold"
    return panel("throughput", g, note=note)


def ev_glyph(kind):
    """(glyph, colour) of an event kind; looked up at call time so --ascii applies."""
    return {"done": (G_OK, OK), "fail": (G_BAD, RED), "step": (G_ON, ACCENT), "stepdone": (G_OK, ACCENT),
            "warn": (G_WARN, WARN), "sleep": (G_WARN, WARN), "success": (G_OK, OK)}.get(kind, (G_OFF, FAINT))


def events_panel(s, n, width):
    ev = s["events"][:n]
    t = Text(no_wrap=True, overflow=ELLIP)
    if not ev:
        t.append("nothing yet", FAINT)
    for i, (ts, kind, text) in enumerate(ev):
        if i:
            t.append("\n")
        g, c = ev_glyph(kind)
        t.append(f"{fmt_when(ts, s['now']):>9} ", FAINT).append(g + " ", f"bold {c}" if kind == "fail" else c)
        t.append(text[:width], f"bold {RED}" if kind == "fail" else VALUE)
    more = len(s["events"]) - len(ev)
    return panel("events", t, note=f"newest first{f', {more} older' if more > 0 else ''}")


def log_panel(s, n, width):
    p = s["parser"]
    lines = quiet(p.tail) if p else []
    t = log_lines(lines, n, width - 4) if lines else Text("empty", FAINT)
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
    for k, _ in BUCKETS:
        n = cells[k]
        if not n:
            continue
        if ASCII or MONO:
            t.append(BUCKET_L[k] * n, Style(color=None if MONO else BUCKET_C[k], bold=True))
        else:
            t.append(BUCKET_L[k] if n >= 2 and k != "other" else " ", Style(color=BAR_BG, bgcolor=BUCKET_C[k], bold=True))
            t.append(" " * (n - 1), Style(bgcolor=BUCKET_C[k]))
    return t


def bucket_legend(parts, width, top=None):
    """'S screening 12% 0m23s   P Phase 2 + mirror ...' for the buckets with time, biggest first,
    folded onto as many lines as the width needs (a list of Text)."""
    total = sum(parts.values()) or 1
    items = sorted((k for k, _ in BUCKETS if parts.get(k)), key=lambda k: -parts[k])[:top]
    lines, cur = [], Text(no_wrap=True, overflow=ELLIP)
    for k in items:
        label = dict(BUCKETS)[k]
        piece = Text.assemble((f"{BUCKET_L[k]}", Style(color=BAR_BG if not (ASCII or MONO) else None, bgcolor=None if ASCII or MONO else BUCKET_C[k], bold=True)),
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


def dive_time_line(d, s):
    """Duration against the prediction: 'took 2m36s, predicted ~2m54s (last cold 12m36s x 0.23)'."""
    t = s["thr"]
    pm, src = t.get("pred", {}).get(d.slug, (None, None))
    out = Text()
    if d.state == "done" and d.minutes is not None:
        out.append(f"took {fmt_min(d.minutes)}", f"bold {INK}")
    elif d.state == "running" and d.start:
        out.append(f"running {fmt_dur((s['now'] - d.start).total_seconds())}", f"bold {RUN_BRIGHT}")
    elif d.state == "failed":
        out.append("failed", f"bold {RED}")
    else:
        out.append("waiting", FAINT)
    if pm is not None:
        how = f"last cold x{t['ratio']:.2f}" if src == "last cold x ratio" else src
        out.append(f"   predicted ~{fmt_min(pm)}", VALUE).append(f" ({how})", FAINT)
    if d.slept:
        out.append(f"   {G_WARN} includes a sleep gap", WARN)
    return out


def vs_last_line(d, s):
    h = s["history"].get("slugs", {}).get(d.slug)
    out = Text()
    if not h:
        return out.append("not in the last cold bake (new, or warm runs only)", FAINT)
    out.append("last cold bake ", FAINT).append(fmt_min(h[0]), VALUE).append(f" ({stamp_label(h[1])})", FAINT)
    if h[2]:
        out.append(f" {G_WARN} slept then", WARN)
    sp = speedup(d, s)
    if sp:
        r = sp[3]
        out.append(f"  {ARROW} ", FAINT).append(fmt_min(d.minutes), VALUE).append("  ")
        out.append(x_faster(r), f"bold {OK if r <= 1 else WARN}")
        out.append(f"  saved {fmt_min(h[0] - d.minutes)}" if r <= 1 else f"  lost {fmt_min(d.minutes - h[0])}", DIM)
    return out


def stamp_label(name):
    dt = stamp_dt(name or "")
    return f"{dt:%Y-%m-%d}" if dt else (name or "?")


def screening_rows(d, width, n=5):
    """The dive's first Phase 1 result: a title line and its top n movesets with average scores."""
    if not d.screens:
        return []
    b = d.screens[0]
    head = Text.assemble(("Phase 1 screening", f"bold {ACCENT}"), (f"  {b['secs']:.1f}s", VALUE),
                         (f", {b['pruned']} more pruned" if b["pruned"] else "", FAINT), no_wrap=True, overflow=ELLIP)
    more = [x["label"] for x in d.screens[1:] if x["label"]]
    if more:
        head.append(f"  (+ {', '.join(more)})", FAINT)
    out = [head]
    best = max((r[2] for r in b["rows"]), default=0)
    for rank, mv, avg in b["rows"][:n]:
        out.append(Text.assemble((f"{rank:>2} ", FAINT), (f"{avg:>4}", f"bold {OK}" if avg == best else VALUE),
                                 ("  " + mv, DIM), no_wrap=True, overflow=ELLIP))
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
SUMMARY_V = 2                    # 2: + sp1_tied
CHART_MIN = (50, 10)             # chart_body width x height below which it shows numbers, not a plot
                                 # (10 = subtitle + 8 plot rows incl. the x axis + a one-line legend;
                                 # a slot of 50 x 13 with its border and title line)
CHART_NAMES = {1: "avg battle score", 2: "matchups won"}
MODE_TEXT = {"pvpoke": "PvPoke opp IVs, bait on", "pvpoke:nobait": "PvPoke opp IVs, no bait",
             "rank1": "rank-1 opp IVs, bait on", "rank1:nobait": "rank-1 opp IVs, no bait"}
_SUMS = {}                       # summary path -> (mtime_ns, summary): the last few read
_JOBS = {"on": False, "proc": None, "cur": None, "failed": {}, "started": None, "left": 0, "known": {}, "paused": None,
         "halt": None, "lock": None, "other": False}
HELPER_TIMEOUT = 600             # s: a --watch helper running longer than this is stopped and recorded
RC_CACHE = 3                     # the helper's exit code for "the cache dir is not writable" (not this blob's fault)
RETRY_HINT = "retried when the blob changes, or on restart"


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


def summary_path(blob, cache_dir=None):
    return Path(cache_dir or CHART_CACHE) / (Path(blob).name + ".npz")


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
        m1 = modes[0] if modes[0] in sc else next(iter(sc))
        m2 = "pvpoke" if "pvpoke" in sc else m1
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


def load_summary(blob, cache_dir=None):
    """The summary of a blob, or None when there is none yet or it was made from another version of
    the blob (a re-baked dive: different mtime / size). A summary whose blob is gone still counts."""
    import json
    import numpy as np
    p = summary_path(blob, cache_dir)
    try:
        m = p.stat().st_mtime_ns
    except OSError:
        return None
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
        while len(_SUMS) > 8:
            _SUMS.pop(next(iter(_SUMS)))
    try:
        st = Path(blob).stat()
        if (st.st_mtime_ns, st.st_size) != (sm.get("mtime_ns"), sm.get("size")):
            return None
    except OSError:
        pass
    return sm if sm.get("v") == SUMMARY_V else None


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
    if not blob.exists():
        return "none", f"replay blob gone: {blob.name}"
    bad = _JOBS["failed"].get(_blob_key(blob)) or _JOBS.get("halt")
    if bad:
        return "error", bad
    if _JOBS["on"]:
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


def _helper_env():
    return dict(os.environ, GOPVPSIM_PIN_DATA_CACHE="1")


def _blob_key(b):
    """(path, mtime_ns, size) of a blob, or None: a failure is remembered for this version only."""
    try:
        st = Path(b).stat()
    except OSError:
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


def jobs_tick(s, want=None, launch=None):
    """--watch, once a tick: reap the helper, then start the next one: the selected dive's blob
    first, else (pre-compute) the newest finished dive without a summary; one at a time. Pre-
    computing pauses while memory_pressure reports less than MEM_FREE_MIN % free (each helper
    holds ~2 GB for a few seconds). launch(cmd) -> a Popen-like (tests)."""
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
        if load_summary(blob) is None:
            err = b""
            try:
                err = p.stderr.read() if getattr(p, "stderr", None) else b""
            except (OSError, ValueError):
                pass
            msg = helper_failure(rc, err)
            if rc == RC_CACHE:
                J["halt"] = msg                      # not this blob's fault: stop launching helpers
            else:
                J["failed"][_blob_key(blob)] = msg
        try:
            if getattr(p, "stderr", None) and hasattr(p.stderr, "close"):
                p.stderr.close()
        except OSError:
            pass
        J["proc"] = J["cur"] = None
        _lock(False)
    if J["halt"]:
        return

    def todo(d):
        b = dive_blob(s, d)
        if b is None or d.state != "done":
            return None
        key = _blob_key(b)
        if key is None or key in J["failed"]:
            return None
        if J["known"].get(str(b)) == key and summary_path(b).exists():   # summarized: no npz read every tick
            return None
        if load_summary(b) is not None:
            J["known"][str(b)] = key
            return None
        J["known"].pop(str(b), None)
        return b
    queue = [b for b in (todo(d) for d in reversed(s["dives"])) if b is not None]
    J["left"] = len(queue)
    free = (s.get("probes") or {}).get("mem_free_pct")
    J["paused"] = free if free is not None and free < MEM_FREE_MIN else None
    nxt = todo(want) if want is not None else None
    if nxt is None:
        if not queue or J["paused"] is not None:
            return
        nxt = queue[0]
    J["other"] = not _lock(True)
    if J["other"]:                                   # another dashboard's helper is running: next tick
        return
    try:
        # stderr to a pipe: the helper writes at most a traceback there, read once it has exited
        J["proc"] = (launch or (lambda c: subprocess.Popen(c, env=_helper_env(), stdin=subprocess.DEVNULL,
                                                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)))(_helper_cmd(nxt))
        J["cur"], J["started"] = nxt, time.time()
    except OSError as e:
        J["failed"][_blob_key(nxt)] = f"could not start the chart helper: {e}\n({RETRY_HINT})"
        _lock(False)


def jobs_stop():
    p = _JOBS["proc"]
    if p is not None and p.poll() is None:
        try:
            p.terminate()
        except OSError:
            pass
        _reap(p)
    _lock(False)
    _JOBS.update(on=False, proc=None, cur=None, halt=None, other=False)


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


def _ramp():
    """Density colours, few -> many spreads in one cell."""
    return [mix(BG, ACCENT, 0.42), mix(BG, ACCENT, 0.68), ACCENT, mix(ACCENT, "#ffffff", 0.35), mix(ACCENT, "#ffffff", 0.75)]


def _hl_style():
    """(glyph, colour) per highlight; ascii / no colour get letters."""
    if ASCII:
        return {"sp1": ("1", INK), "best": ("A", OK), "most": ("W", VIOLET), "slayer": ("s", "#e5c07b")}
    return {"sp1": ("◆", INK), "best": ("●", OK), "most": ("▲", VIOLET), "slayer": ("×" if MONO else "", "#e5c07b")}


def scatter_rows(sm, mi, kind, w, h):
    """The plot: h rows of exactly w cells. Braille dots (2 x 4 per cell), each cell coloured by how
    many spreads fall in it; slayer cells gold; SP1 / best avg / most won as glyphs on top. y tick
    labels on the left, x ticks (SP rank, 1 at the right) on the last row. --ascii: one point per
    cell, a character per density step. Returns (rows, the highlight keys moved one cell aside
    because another highlight's spread holds their cell)."""
    import numpy as np
    ms = sm["movesets"][mi]
    A = sm["arrays"]
    rank = A[f"rank{mi}"].astype(float)
    y = A[f"avg{mi}"].astype(float) if kind == 1 else A[f"wins{mi}"].astype(float)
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
    lab_w = max(len(fmt(t)) for t in ticks)
    cw = max(4, w - lab_w - 1)
    PX = cw * sx
    px = np.rint((n - rank) / max(1, n - 1) * (PX - 1)).astype(int)
    py = np.clip(ymap(y).astype(int), 0, PY - 1)
    r_, c_ = py // sy, px // sx
    counts = np.zeros((ph, cw), dtype=int)
    np.add.at(counts, (r_, c_), 1)
    bits = np.zeros((ph, cw), dtype=int)
    dots = np.array(Canvas._DOT)
    np.bitwise_or.at(bits, (r_, c_), dots[py % 4, px % 2])
    style = _hl_style()
    over = {}
    nudged = Marks()
    sl = A.get(f"slayer{mi}")
    if sl is not None and len(sl):
        # a cell is drawn as slayer only when at least half its spreads are slayer IVs: a slayer
        # union can be half the cloud, and colouring every cell it touches would hide the density
        sc = np.zeros((ph, cw), dtype=int)
        np.add.at(sc, (r_[sl.astype(int)], c_[sl.astype(int)]), 1)
        for r, c in zip(*np.nonzero((sc > 0) & (sc * 2 >= counts))):
            over[(int(r), int(c))] = "slayer"
    placed = {}
    for key, _ in HL:                                # coinciding spreads share one glyph (the legend merges them);
        k = ms[key]                                  # a different spread in an occupied cell moves to a free neighbour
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
    tick_rows = {}
    for t in sorted(ticks, key=lambda v: -v):
        r = int(ymap(t)) // sy
        if 0 <= r < ph and not any(abs(r - x) < 2 for x in tick_rows):   # labels a row apart at least
            tick_rows[r] = fmt(t)
    nz = counts[counts > 0]
    top = max(1, int(np.percentile(nz, 95))) if nz.size else 1
    ramp = _ramp()
    dens_ch = ".:+*#"
    grid = mix(BG, FAINT, 0.22)                      # well below the first density step
    xt_cols = [round((n - r) / max(1, n - 1) * (PX - 1)) // sx for r in nice_ticks(1, n, max(2, cw // 14))]
    rows = []
    for r in range(ph):
        t = Text(f"{tick_rows.get(r, ''):>{lab_w}}", FAINT, no_wrap=True).append("┤" if r in tick_rows and not ASCII else
                                                                                ("+" if r in tick_rows else VBAR), FAINT)
        for c in range(cw):
            k = over.get((r, c))
            cnt = counts[r, c]
            lvl = min(len(ramp) - 1, int(math.log1p(cnt - 1) / math.log1p(top - 1) * (len(ramp) - 1) + 0.5)) if cnt and top > 1 else 0
            if k is not None and (k != "slayer" or ASCII or MONO):
                g, col = style[k]
                t.append(g, None if MONO else f"bold {col}")
            elif cnt:
                ch = dens_ch[min(len(dens_ch) - 1, lvl)] if ASCII else chr(0x2800 + int(bits[r, c]))
                t.append(ch, None if MONO else (style["slayer"][1] if k == "slayer" else ramp[lvl]))
            elif not (ASCII or MONO) and (c in xt_cols or (r in tick_rows and c % 2 == 0)):
                # light dotted gridlines, colour only (without colour a lone dot reads as a spread):
                # one dot per row on a vertical line, every other cell on a horizontal one
                t.append(chr(0x2800 + (0x40 if c in xt_cols else 0x08)), grid)
            else:
                t.append(" ")
        rows.append(t)
    ax = [" "] * cw
    for r in nice_ticks(1, n, max(2, cw // 14)) + [1]:
        lab = str(int(r))
        c = round((n - r) / max(1, n - 1) * (PX - 1)) // sx
        c0 = min(cw - len(lab), max(0, c - len(lab) // 2))
        if all(x == " " for x in ax[max(0, c0 - 1):c0 + len(lab) + 1]):
            ax[c0:c0 + len(lab)] = list(lab)
    rows.append(Text(" " * (lab_w + 1) + "".join(ax), FAINT, no_wrap=True))
    return rows, nudged


def chart_legend(sm, mi, width, full=True, nudged=()):
    """One line per highlight (coinciding ones merged), the slayer line and the density ramp; or,
    full=False, all of it on one line. nudged: highlights drawn one cell aside (said so)."""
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
        t = Text(no_wrap=True, overflow=ELLIP)
        t.append(g + " ", None if MONO else f"bold {col}").append(name, f"bold {VALUE}")
        t.append(f"  {ms['labels'][str(k)]}", f"bold {INK}")
        t.append(f"  rank {int(A[f'rank{mi}'][k])}  avg {float(A[f'avg{mi}'][k]):.1f}  won {int(A[f'wins{mi}'][k])}/{tot}", DIM)
        if tied:
            t.append(f"  ({', '.join(tied)})", FAINT)
        if key in nudged:
            t.append("  (nudged 1 cell: shares a cell)", FAINT)
        lines.append(t)
    sl = A.get(f"slayer{mi}")
    # nudged comes from scatter_rows (a Marks); without it (a legend measured before the plot is
    # drawn) the slayer mark is assumed drawn
    drawn = getattr(nudged, "slayer_cells", None)
    leg = Text(no_wrap=True, overflow=ELLIP)
    if sl is not None and len(sl):
        cats = ", ".join(f"{c.replace(' Slayer', '')} {n}" for c, n in sm["slayer_cats"].items() if n)
        leg.append(("s" if ASCII else "×" if MONO else "⣿") + " ", None if MONO else style["slayer"][1])
        leg.append(f"slayer IVs: {len(sl)} spreads", VALUE).append(f" ({cats})" if cats else "", FAINT)
        leg.append("; none marked: no cell is half slayer at this size" if drawn == 0 else
                   "; marks cells at least half slayer", FAINT)
        lines.append(leg)
        leg = Text(no_wrap=True, overflow=ELLIP)
    leg.append("density ", FAINT)
    if ASCII:
        leg.append("few .:+*# many", FAINT)
    else:
        leg.append("few ", FAINT)
        for c in _ramp():
            leg.append("⣿", None if MONO else c)
        leg.append(" many", FAINT)
    lines.append(leg)
    if full:
        return lines
    # one line: highlights on the same spread share one glyph (only the first is drawn), so they
    # share one entry; "~" marks a glyph drawn one cell aside; ties are counted
    one = Text(no_wrap=True, overflow=ELLIP)
    short = {"sp1": "SP1", "best": "avg", "most": "won"}
    for k, members in groups.items():
        key = members[0][0]
        g, col = style[key]
        one.append(g, None if MONO else f"bold {col}").append(" " + "=".join(short[x] for x, _ in members) + " ", FAINT)
        one.append(ms["labels"][str(k)], VALUE)
        for x, _ in members:
            if ms.get(x + "_tied"):
                one.append(f" (+{ms[x + '_tied']} tied" + (f" {short[x]})" if len(members) > 1 else ")"), FAINT)
        if key in nudged:
            one.append(" (1 cell off)", WARN)
        one.append("  ")
    if sl is not None and len(sl):
        if drawn == 0:
            one.append("no slayer cell", FAINT)
        else:
            one.append(("s" if ASCII else "×" if MONO else "⣿"), None if MONO else style["slayer"][1]).append(" slayer", FAINT)
    return [one]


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
        n_t = max((ms.get(x + "_tied", 0) for x in keys), default=0)
        if n_t:
            t.append(f" +{n_t} tied", FAINT)
        out.append(t)
    sl = A.get(f"slayer{mi}")
    if sl is not None and len(sl):
        out.append(Text(f"slayer IVs: {len(sl)} spreads", FAINT, no_wrap=True, overflow=ELLIP))
    return out


def chart_body(sm, mi, kind, w, h):
    """Exactly h rows of at most w cells: subtitle, plot, legend (one line below 18 rows); below
    CHART_MIN the numbers only."""
    mi %= len(sm["movesets"])
    if w < CHART_MIN[0] or h < CHART_MIN[1]:
        rows = (chart_subtitles(sm, mi, kind, w, 1) + compact_numbers(sm, mi) + [Text("")] * h)[:h]
    else:
        full = h >= 18
        # two subtitle lines only when the plot keeps its minimum height
        sub = chart_subtitles(sm, mi, kind, w, 2 if h > CHART_MIN[1] else 1)
        plot_h = h - len(sub) - len(chart_legend(sm, mi, w, full))
        plot, nudged = scatter_rows(sm, mi, kind, w, plot_h)
        rows = sub + plot + chart_legend(sm, mi, w, full, nudged)
    for r in rows:
        r.truncate(w, overflow=ELLIP)
    return rows


def chart_title(sm, mi, kind):
    mi %= len(sm["movesets"])
    ms = sm["movesets"][mi]
    sp = ("Shadow " if sm.get("shadow") else "") + str(sm.get("species", "?"))
    n = len(sm["movesets"])
    return Text.assemble((f"{sp} {str(sm.get('league', '')).title()}  ", f"bold {INK}"),
                         (f"moveset {mi + 1}/{n} ", f"bold {ACC_BRIGHT}"), (ms["pretty"], VALUE),
                         no_wrap=True, overflow=ELLIP)


def chart_panel(s, d, width, height, kind=1, mi=0, title="chart"):
    """The dive's chart in a panel exactly height x width, or None when the dive has no chart
    (still running, waiting, failed): the caller shows something else."""
    stt, x = chart_state(s, d)
    if stt == "none":
        return None
    inner_w, inner_h = width - 4, height - 2
    head = Text.assemble((short_slug(d.slug), f"bold {INK}"), (f"  [{d.idx}/{s['n_total']}]  ", DIM), no_wrap=True, overflow=ELLIP)
    note = f"c: {'wins' if kind == 1 else 'avg'}  m: moveset"
    if stt != "ok":
        msg, _, hint = x.partition("\n")
        rows = [head.append(msg, FAINT if stt != "error" else f"bold {RED}")]
        if hint:
            rows.append(Text(hint, FAINT))
        rows += [dive_time_line(d, s), vs_last_line(d, s)]
        for r in rows:
            r.no_wrap, r.overflow = True, ELLIP
        return panel(f"{title}: {CHART_NAMES[kind]}", Group(*rows[:max(1, inner_h)]), note=note, height=height)
    body = [chart_title(x, mi, kind)] + chart_body(x, mi, kind, inner_w, inner_h - 1)
    if inner_w < CHART_MIN[0] or inner_h - 1 < CHART_MIN[1]:
        # numbers only: the blank rows under them take the dive's times instead
        used = max(i for i, r in enumerate(body) if r.plain.strip()) + 1
        extra = [Text(""), dive_time_line(d, s), vs_last_line(d, s)]
        if used + len(extra) <= inner_h:
            body[used:used + len(extra)] = extra
    for r in body:
        r.no_wrap, r.overflow = True, ELLIP
    took = f"  {fmt_min(d.minutes)}" if d.minutes is not None else ""
    ttl = f"{title} {kind}/2: {CHART_NAMES[kind]}"
    # whole pieces drop (the duration first: the table shows it; then the key hints), never cut
    notes = [f"{short_slug(d.slug)}{took}   {note}", f"{short_slug(d.slug)}   {note}", short_slug(d.slug), ""]
    nt = next(x for x in notes if len(ttl) + len(x) + 4 + 4 <= width or not x)
    return panel(ttl, Group(*body[:inner_h]), note=nt, height=height)


def dive_chart_slot(s, d, width, height, kind=1, mi=0):
    """The right-hand half of the dives block, exactly `height` lines x `width` columns (border
    included). A finished dive: its chart (kind 1 / 2, moveset mi) from the summary cache, else
    "loading chart..." with its times. A waiting / live / failed dive (no blob yet): its time
    against the prediction and the last cold bake, where its time went, its Phase 1 result and
    milestones; a failed one its exit code and traceback tail."""
    inner = width - 4
    if d is None:
        return panel("selected dive", Text("no dives yet", FAINT), height=height)
    cp = chart_panel(s, d, width, height, kind, mi)
    if cp is not None:
        return cp
    rows = [Text.assemble((d.slug, f"bold {INK}"), (f"  [{d.idx}/{s['n_total']}]", DIM), no_wrap=True, overflow=ELLIP),
            dive_time_line(d, s), vs_last_line(d, s)]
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
            ref = heavy_ref(t)
            if ref and mins >= 2 * ref:
                q.append(f"   heavy: {mins / ref:.1f}x the median dive", f"bold {RUN_BRIGHT}")
        else:
            q.append("   no start time yet (the ETA model needs a finished dive)", FAINT)
        rows += [Text(""), q]
        if k is not None and height - 2 - len(rows) >= 6:
            # its place in the queue: the predicted dives around it (the up-next panel shows only the
            # next few), so a later dive's slot is not blank
            span = max(1, min(6, (height - 2 - len(rows) - 3) // 2))
            rows += [Text(""), Text.assemble(("in the queue", f"bold {ACCENT}"), ("   predicted start, duration, basis", FAINT))]
            for x, st_, m_, src in sched[max(0, k - span):k + span + 1]:
                me = x is d
                rows.append(Text.assemble((f"{G_SEL if me else ' '}{x.idx:>4} ", f"bold {ACC_BRIGHT}" if me else FAINT),
                                          (f"{short_slug(x.slug):<26} ", f"bold {INK}" if me else VALUE),
                                          (f"{fmt_when(st_, s['now']):>6}  ", FAINT), (f"{'~' + fmt_min(m_):>7}  ", VALUE),
                                          ("hist" if src.startswith("last cold") else "mean" if "mean" in src else "est", FAINT)))
    if d.state == "failed":
        rows.append(Text(f"{G_BAD} exit code {d.exit_code}" + ("" if d.traceback else "  (no traceback in the log)"), f"bold {RED}"))
        for x in (d.traceback or [])[-4:]:
            rows.append(Text(x, f"bold {RED}" if ERROR_LINE.match(x) else FAINT))
    parts = breakdown(d, s["now"]) if d.stages else {}
    if parts:
        rows += [Text(""), Text("where its time went", f"bold {ACCENT}"), stack_bar(parts, inner)]
        rows += bucket_legend(parts, inner)
    live = s["live"] is d
    sc = [] if live else screening_rows(d, inner)        # the now panel already shows the live dive's
    if sc:
        rows += [Text("")] + sc
    mil = milestone_rows(d, s["now"])
    room = height - 2 - len(rows) - 2
    if mil and room >= 2:
        rows += [Text(""), Text.assemble(("milestones", f"bold {ACCENT}"), ("   start, time to the next", FAINT))]
        for ts, dur, label, cur in mil[-room:]:
            rows.append(Text.assemble((f"{ts:%H:%M:%S} ", FAINT), (f"{fmt_dur(dur) if dur is not None else '':>6}  ", f"bold {RUN_BRIGHT}" if cur else DIM),
                                      (label, RUN_BRIGHT if cur else VALUE)))
    for r in rows:
        r.no_wrap, r.overflow = True, ELLIP
    rows = rows[:max(1, height - 2)]
    return panel("selected dive" if d.slug != (s["live"].slug if s["live"] else None) else "live dive", Group(*rows),
                 note="j k / arrows to move", height=height)


def dive_table(s, width, n_rows, sel):
    """One row per dive (the window around the selection, else the live dive), the selected row
    highlighted. Columns drop from the right when narrow."""
    dives = s["dives"]
    t_ = s["thr"]
    if not dives:
        return panel("dive table", Text("no dives listed yet", FAINT))
    anchor = next((i for i, d in enumerate(dives) if d.slug == sel), None)
    if anchor is None:
        anchor = next((i for i, d in enumerate(dives) if d.state == "running"), None)
    if anchor is None:
        anchor = max((i for i, d in enumerate(dives) if d.state != "waiting"), default=0)
    n_rows = max(1, min(n_rows, len(dives)))
    start = max(0, min(anchor - n_rows // 2, len(dives) - n_rows))
    shown = dives[start:start + n_rows]
    slug_w = min(32, max(len(short_slug(d.slug)) for d in dives))
    cols = [("#", 4, "right"), ("dive", slug_w, "left"), ("state", 6, "left"), ("time", 7, "right"),
            ("last", 7, "right"), ("x", 5, "right"), ("sets", 4, "right"), ("pages", 5, "right"),
            ("MB", 5, "right"), ("peak/s", 6, "right")]
    def over():
        return sum(c[1] for c in cols) + len(cols) - 1 - (width - 4)
    while len(cols) > 6 and over() > 0:                               # the extras go first,
        cols.pop()
    if over() > 0:                                                    # then long names are cut to 20,
        cols[1] = ("dive", max(min(20, slug_w), slug_w - over()), "left")
    while len(cols) > 4 and over() > 0:                               # then "x" and "last" go
        cols.pop()
    if over() > 0:                                                    # very narrow: shrink the slug
        cols[1] = ("dive", max(8, cols[1][1] - over()), "left")
    tb = Table(box=None, padding=(0, 1, 0, 0), show_edge=False, pad_edge=False, header_style=f"bold {FAINT}")
    for name, w, just in cols:
        tb.add_column(name, width=w, justify=just, no_wrap=True, overflow=ELLIP)
    nxt = next((d for d in dives if d.state == "waiting"), None) if s["chain"]["result"] in ("running", "stalled") else None
    for d in shown:
        pm = t_.get("pred", {}).get(d.slug, (None, None))[0]
        h = s["history"].get("slugs", {}).get(d.slug)
        if d.state == "done":
            stt, sc = (G_WARN + " warn", WARN) if d.warnings else (G_OK + " done", OK)
            tm = Text(fmt_min(d.minutes), VALUE)
        elif d.state == "failed":
            stt, sc, tm = G_BAD + " FAIL", f"bold {RED}", Text("-", FAINT)
        elif d.state == "running":
            stt, sc = LIVE_G + " live", f"bold {RUN_BRIGHT}"
            tm = Text(fmt_dur((s["now"] - d.start).total_seconds()) if d.start else "", RUN_BRIGHT)
        else:
            stt, sc = (G_NEXT + " next", VIOLET) if d is nxt else (SOCKET + " wait", FAINT)
            tm = Text(f"~{fmt_min(pm)}" if pm is not None else "?", FAINT)
        sp = speedup(d, s)
        # a last cold run that slept has an inflated time: marked whatever this dive's state
        last = (Text(G_WARN + fmt_min(h[0]), WARN) if h and h[2] else
                Text(fmt_min(h[0]) if h else "new", DIM if h else FAINT))
        xf = Text(x_faster(sp[3]) if sp else "", OK if sp and sp[3] <= 1 else WARN) if sp else Text("")
        if sp and sp[3] > 1:
            xf = Text(f"/{sp[3]:.1f}", WARN)                         # slower: "/1.3" keeps the column narrow
        if sp and (sp[2] or d.slept):
            xf = Text("slept", WARN)                                 # one side includes a sleep: no ratio
        mb = sum(p[1] for p in d.pages)
        vals = [Text((G_SEL if d.slug == sel else "") + str(d.idx), f"bold {ACC_BRIGHT}" if d.slug == sel else FAINT),
                Text(short_slug(d.slug), f"bold {INK}" if d.state == "running" else VALUE if d.state != "waiting" else DIM),
                Text(stt, sc), tm, last, xf,
                Text(str(d.phase2[1]) if d.phase2 else "", DIM), Text(str(len(d.pages)) if d.pages else "", DIM),
                Text(f"{mb:.0f}" if mb else "", DIM), Text(fmt_rate(max(d.rates)) if d.rates else "", DIM)]
        style = None
        if d.slug == sel:
            style = Style(reverse=True) if MONO else Style(bgcolor=mix(BG, ACCENT, 0.35))
        tb.add_row(*vals[:len(cols)], style=style)
    note = f"{start + 1}-{start + len(shown)} of {len(dives)}"
    names = {c[0] for c in cols}
    if "x" in names:                                 # the longest key that fits beside the title
        for k in ("   last = last cold bake, x = times faster (/ = slower)", "   x: vs last cold bake (/ = slower)",
                  "   x: vs last cold"):
            if len(" dive table ") + len(note + k) + 2 + 4 <= width:
                note += k
                break
    return panel("dive table", tb, note=note)


def dives_block(console, s, W, n_rows, sel, slot=True, view=(1, 0)):
    """The dives block: the table on the left, the chart slot (dive_chart_slot) on the right
    when there is room for both, else the table alone. view = (chart kind, moveset index)."""
    slug_w = min(32, max((len(short_slug(d.slug)) for d in s["dives"]), default=10))
    table_w = min(W, 4 + sum((4, slug_w, 6, 7, 7, 5, 4, 5, 5, 6)) + 9)
    core_w = 4 + sum((4, min(slug_w, 20), 6, 7, 7, 5)) + 5    # #, dive (cut to 20), state, time, last, x
    if W - table_w < CHART_MIN[0] + 4 and W - core_w >= 44:
        # narrow: the table drops its right-hand columns (sets, pages, MB, peak/s), then cuts long
        # dive names, so the slot gets room for a plot (CHART_MIN), or at least 44 columns
        table_w = max(core_w, min(table_w, W - (CHART_MIN[0] + 4)))
    if not slot or W - table_w < 44:
        return dive_table(s, W, n_rows, sel)
    left = dive_table(s, table_w, n_rows, sel)
    h = len(console.render_lines(left, console.options.update_width(table_w)))
    right = dive_chart_slot(s, dive_pick(s, sel), W - table_w, h, *view)
    g = Table.grid(expand=True, padding=0)
    g.add_column(width=table_w)
    g.add_column(ratio=1)
    g.add_row(left, right)
    g._h = h                                         # known height (see _pair): the slot is exactly h
    return g


def heavy_ref(t):
    """The minutes a 'heavy' dive is measured against (heavy = at least twice this): the median of
    the finished dives, else of the predictions."""
    sched = t.get("schedule") or []
    return (statistics.median(t["mins"]) if t["mins"] else
            statistics.median([m for _, _, m, _ in sched]) if sched else None)


def upnext_panel(s, width, n=9):
    t = s["thr"]
    inner = width - 4
    sched = t.get("schedule") or []
    rows = Table.grid(padding=(0, 1))
    for col in (dict(justify="right", style=FAINT), dict(overflow=ELLIP), dict(justify="right"), dict(justify="right", style=FAINT), dict()):
        rows.add_column(no_wrap=True, **col)
    ref = heavy_ref(t)
    shown = 0
    prev_lg = s["live"].league if s["live"] else None
    for d, start, mins, src in sched:
        if shown >= n:
            break
        if prev_lg and d.league != prev_lg:
            rows.add_row("", Text(f"{d.league} block starts", f"bold {ACCENT}"), Text(f"~{fmt_when(start, s['now'])}", f"bold {ACC_BRIGHT}"), "", "")
        prev_lg = d.league
        heavy = ref is not None and mins >= 2 * ref
        tag = "hist" if src.startswith("last cold") else "mean" if "mean" in src else "est"
        rows.add_row(str(d.idx), Text(short_slug(d.slug), VALUE), Text(f"~{fmt_min(mins)}", f"bold {INK}" if heavy else VALUE),
                     Text(fmt_when(start, s["now"]), FAINT), Text("heavy" if heavy else tag, f"bold {RUN_BRIGHT}" if heavy else FAINT))
        shown += 1
    if not shown:
        msg = ("nothing waiting" if s["dives"] else "no dives listed yet") if t.get("eta_s") is not None or not sched else ""
        body = [Text(msg or "no prediction yet", FAINT)]
    else:
        body = [rows]
    ml = s.get("ml") or {}
    if t.get("ultra_start") and not t.get("ultra_started") and shown and all(d.league != "Ultra" for d, *_ in sched[:shown]):
        body.append(Text.assemble(("Ultra block starts ", FAINT), (f"~{fmt_when(t['ultra_start'], s['now'])}", f"bold {ACC_BRIGHT}"),
                                  no_wrap=True, overflow=ELLIP))
    if ml.get("state") == "pending" and not ml.get("not_run"):
        body.append(Text.assemble(("Master starts ", FAINT),
                                  (f"~{fmt_when(t['master_start'], s['now'])}" if t.get("master_start") else "?", f"bold {ACC_BRIGHT}"),
                                  (f"  {ml['n'] if ml.get('n') else '?'} guides" + ("" if ml.get("mean_s") is not None else " (unmeasured)"), FAINT),
                                  no_wrap=True, overflow=ELLIP))
    cal = (f"x{t['ratio']:.2f} of last cold, n={t['ratio_n']}" + (" WARM" if t.get("warm") is not None else "") if t.get("calibrated")
           else f"unscaled: n={t.get('ratio_n', 0)} < {SEED_MIN_N}") if s["history"].get("slugs") else "no cold history"
    return panel("up next", Group(*body), note=cal)


def vslast_panel(s, width, n=8):
    """This bake against the last cold bake: overall and per finished dive, newest first."""
    pairs = [(d, speedup(d, s)) for d in s["dives"] if d.state == "done"]
    have = [(d, sp) for d, sp in pairs if sp and not d.slept and not sp[2]]
    head = Text(no_wrap=True, overflow=ELLIP)
    if have:
        old = sum(sp[0] for _, sp in have)
        new = sum(d.minutes for d, _ in have)
        head.append(x_faster(new / old) if old else "-", f"bold {OK if new <= old else WARN}").append(" overall", DIM)
        head.append(f"   saved {fmt_min(old - new)}" if old >= new else f"   lost {fmt_min(new - old)}", f"bold {VALUE}")
        head.append(f" so far   n={len(have)}", FAINT)
    elif not s["history"].get("slugs"):
        head.append("no cold-bake history found (older overnight_*.log with dive times)", FAINT)
    else:
        head.append("no finished dive with a last cold time yet", FAINT)
    new_n = sum(1 for d, sp in pairs if not sp)
    slept = sum(1 for d, sp in pairs if sp and (d.slept or sp[2]))
    sub = Text(no_wrap=True, overflow=ELLIP)
    if new_n:
        sub.append(f"{new_n} new (no last time)", FAINT)
    if slept:
        sub.append(("   " if sub.plain else "") + f"{slept} slept, left out", WARN)
    g = Table.grid(padding=(0, 1))
    for col in (dict(overflow=ELLIP), dict(justify="right", style=DIM), dict(justify="right"), dict(justify="right")):
        g.add_column(no_wrap=True, **col)
    for d, sp in [x for x in reversed(pairs)][:n]:
        if sp:
            g.add_row(Text(short_slug(d.slug), VALUE), fmt_min(sp[0]), Text(fmt_min(d.minutes), VALUE),
                      Text("slept", WARN) if sp[2] or d.slept else Text(x_faster(sp[3]), f"bold {OK}" if sp[3] <= 1 else f"bold {WARN}"))
        else:
            g.add_row(Text(short_slug(d.slug), VALUE), Text("new", FAINT), Text(fmt_min(d.minutes), VALUE), Text("", FAINT))
    srcs = sorted({stamp_label(x) for x in s["history"].get("slug_logs", [])})
    note = f"vs {srcs[-1]}" + (f" (+{len(srcs) - 1} older)" if len(srcs) > 1 else "") if srcs else ""
    warm = []
    if s["thr"].get("warm") is not None:
        warm = [Text(f"WARM bake ({s['thr']['warm']:.0%} cache hits): speed-up mostly cache, not engine",
                     f"bold {WARN}", no_wrap=True, overflow=ELLIP)]
    return panel("vs last cold bake", Group(head, *warm, *([sub] if sub.plain else []), g), note=note)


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
        mv = (last[1] - first[1]).total_seconds()
        line = Text(no_wrap=True, overflow=ELLIP).append("drift ", FAINT)
        vals = [(x[1] - first[1]).total_seconds() / 60 for x in dr]
        k = max(8, cw - 44)
        if len(vals) > k:                                    # the whole history, evenly sampled, the newest kept
            vals = [vals[round(i * (len(vals) - 1) / (k - 1))] for i in range(k)]
        line.append_text(sparkline(vals))
        line.append(f" {fmt_when(first[1], now)} (dive {first[2]}) {ARROW} {fmt_when(last[1], now)}", VALUE)
        line.append(f" {'+' if mv >= 0 else '-'}{fmt_dur(abs(mv))}", WARN if mv > 600 else OK if mv < -600 else DIM)
        rows.append(line)
    elif dives:
        rows.append(Text("drift of the predicted end: once two dives calibrate it", FAINT))
    return panel("burn-down", Group(*rows), note="dives remaining; dives only")


def where_panel(s, width, sel=None):
    """Where the time goes: the whole bake so far and the selected (else live) dive, one stacked bar each."""
    inner = width - 4
    tot, n, slept = bake_breakdown(s)
    rows = []
    if not tot:
        return panel("where the time goes", Text("no dive has started yet", FAINT))
    lab_w = 6
    rows.append(Text.assemble((f"{'bake':<{lab_w}}", f"bold {ACCENT}"), stack_bar(tot, inner - lab_w), no_wrap=True))
    rows += bucket_legend(tot, inner)
    d = dive_pick(s, sel)
    if d is not None and d.stages:
        parts = breakdown(d, s["now"])
        rows.append(Text.assemble((f"{'dive':<{lab_w}}", f"bold {ACCENT}"), stack_bar(parts, inner - lab_w), no_wrap=True))
        rows.append(Text.assemble((short_slug(d.slug), DIM), (f"  {fmt_dur(sum(parts.values()))}", VALUE),
                                  (f"  {G_WARN} slept" if d.slept else "", WARN), no_wrap=True, overflow=ELLIP))
    note = f"{n} dive{'s' if n != 1 else ''}" + (f", {slept} slept" if slept else "")
    return panel("where the time goes", Group(*rows), note=note)


def totals_panel(s, width):
    to = s["totals"]
    inner = width - 4
    rows = [("sims", Text(fmt_big(to["sims"]), f"bold {INK}").append("  with a measured time", FAINT))]
    rates = to["rates"]
    if rates:
        w = max(8, inner - 12 - 12)
        shown = rates[-w:]
        hi = sorted(rates)[int(0.95 * (len(rates) - 1))]
        rows.append(("sims/s", sparkline(shown, lo=0, hi=max(hi, 1), cap=RUN_BRIGHT).append(
            f" {fmt_rate(min(shown))}-{fmt_rate(max(shown))}", FAINT)))
    if to["dedup"]:
        rows.append(("dedup", Text(f"best {to['dedup'][0]:.2f}x", VALUE).append(f"  {short_slug(to['dedup'][1])}", DIM)))
    h, n = to["cache"]
    if n:
        rows.append(("cache", Text(f"{h:,}/{n:,} columns hit ({fmt_pct(h, n)})", VALUE)))
    return panel("totals", kv(rows, 6), note="measured lines only")


def machine_panel(s, width):
    pr = s["probes"]
    rows = []
    load, cores = pr.get("load"), pr.get("cores")
    if load:
        lt = Text(" ".join(f"{x:.1f}" for x in load), VALUE)
        if cores:
            lt.append(f"  on {cores} cores  ", FAINT).append_text(gradient(min(1.0, load[0] / cores), 10, ACC_DARK, ACC_BRIGHT))
        rows.append(("load", lt))
    else:
        rows.append(("load", Text("unknown", FAINT)))
    wm = pr.get("workers_mb")
    rows.append(("workers", Text(f"{wm / 1024:.1f} GB resident", VALUE) if wm is not None else Text("unknown (ps not permitted)", FAINT)))
    mem = Text(f"{pr['mem_free_pct']}% free", VALUE if pr["mem_free_pct"] >= MEM_FREE_MIN else WARN) if pr.get("mem_free_pct") is not None else Text("unknown", FAINT)
    rows.append(("memory", mem))
    ac, pct = pr.get("ac"), pr.get("batt_pct")
    pw = Text("AC power", OK) if ac else Text(f"BATTERY{f' {pct}%' if pct is not None else ''}", f"bold {RED}") if ac is False else Text("unknown", FAINT)
    if ac and pct is not None:
        pw.append(f", battery {pct}%", FAINT)
    lid = pr.get("lid_closed")
    pw.append("   lid ", FAINT).append("CLOSED" if lid else "open" if lid is False else "unknown", f"bold {RED}" if lid else VALUE if lid is False else FAINT)
    rows.append(("power", pw))
    disk = Text()
    if pr.get("disk_free_gb") is not None:
        disk.append(f"{pr['disk_free_gb']:,.0f} GB free", VALUE if pr["disk_free_gb"] >= DISK_MIN_GB else f"bold {RED}")
    if pr.get("cache_age_h") is not None:
        disk.append(("   " if disk.plain else "") + f"data cache {pr['cache_age_h']:.1f} h old", DIM if pr["cache_age_h"] <= CACHE_WARN_H else WARN)
    if disk.plain:
        rows.append(("disk", disk))
    return panel("machine", kv(rows, 7))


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


def focus_panel(s, slug, width, shed=0, brief=False, note=None):
    """Everything about one dive. shed: lines to give back, in this order: the last log lines,
    the page list (to one line), the command (to one line), the traceback (to its last 4 lines),
    then the older milestones (down to 3). brief: only the key rows (dive, state, times, replay),
    for a short screen where the chart comes first. note: a row saying why the chart is not shown."""
    d = next((x for x in s["dives"] if x.slug == slug), None)
    if d is None:
        return panel(f"dive {slug}", Text("no such dive in this bake", FAINT), solid=True)
    now = s["now"]
    inner = width - 4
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
        if d.minutes is not None:
            took = f"  took {d.minutes:.1f} min"
        else:
            took = f"  {'running' if d.state == 'running' else 'ran'} {((d.end or now) - d.start).total_seconds() / 60:.1f} min"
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
    rows.append(("warnings", Text(chunk("; ".join(d.warnings), val_w, 2), WARN) if d.warnings else Text("none", FAINT)))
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
        body += [Text(""), Text.assemble(("milestones", f"bold {ACCENT}"), ("   start, time until the next milestone", FAINT)), g]
    if d.pages and show_pages:
        pg = Text(no_wrap=True, overflow=ELLIP)
        tot = sum(p[1] for p in d.pages)
        pg.append(f"pages written: {len(d.pages)}, {tot:.1f} MB", f"bold {ACCENT}")
        for p in d.pages:
            pg.append("\n").append(f"  {p[1]:5.1f} MB ", VALUE).append(p[0].replace(s["root"] + "/", ""), DIM)
        body += [Text(""), pg]
    elif d.pages:
        body += [Text(f"pages written: {len(d.pages)}, {sum(p[1] for p in d.pages):.1f} MB", ACCENT)]
    if n_log:
        body += [Text(""), Text("last log lines", f"bold {ACCENT}"), log_lines(list(d.tail), n_log, inner)]
    return panel(f"dive: {d.slug}", Group(*body), solid=True, note="esc / q: back")


def help_panel(ui, spaced=True):
    keys = [("h ?", "this help; any key closes it"),
            ("q", "quit (in the focus view or here: back)"),
            ("r", "re-read the log now"),
            ("j k " + ("up dn" if ASCII else "↑ ↓"), "select the next / previous dive (LED strip and table)"),
            ("g G", "first / last dive"),
            ("f", "the first failed dive"),
            ("enter", "focus view of the selected dive (or the live one), with a large chart"),
            ("c", f"chart: avg battle score / matchups won; now {CHART_NAMES[ui.chart]}"),
            ("m M", "the chart's next / previous moveset"),
            ("esc", "back; clear the selection"),
            ("l", f"log panel: {LOG_SMALL} lines, large, hidden; now "
                  + {"small": f"{LOG_SMALL} lines", "large": "large", "off": "hidden"}.get(ui.log_mode, ui.log_mode)),
            ("t", f"throughput panel; now {'on' if ui.show_thr else 'off'}"),
            ("ctrl-c", "quit from anywhere")]
    g = Table.grid(padding=(0, 3))
    g.add_column(no_wrap=True, justify="right")
    g.add_column()
    for i, (k, what) in enumerate(keys):
        what, _, nowv = what.partition("; now ")
        t = Text(what, DIM)
        if nowv:
            t.append("; now ", FAINT).append(nowv, f"bold {ACC_BRIGHT}")
        if i and spaced:
            g.add_row("", "")
        g.add_row(Text(" ").join(keycap(x) for x in k.split()), t)
    lg = Text.assemble(("LEDs  ", f"bold {ACCENT}"), legend_row(), ("(under the strip on taller screens)", f"italic {FAINT}"))
    lg.no_wrap, lg.overflow = False, "fold"
    cli = Text("modes: --watch [N] live screen, re-read every N s  --oneline tmux line  --html [FILE] page  "
               "--focus SLUG one dive  --select SLUG --chart [1|2] --moveset K  --ascii  --root DIR  --log FILE  "
               "(--help for all)", f"italic {FAINT}")
    gap = [Text("")] if spaced else []
    return panel("keys", Group(*gap, g, *gap, lg, cli), solid=True, note="any key to go back")


# ---- layout -------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class UI:
    sel: str = None
    focus: bool = False
    helping: bool = False
    log_mode: str = "small"           # small (6 lines) | large | off: the l key cycles them
    show_thr: bool = True
    chart: int = 1                    # 1 avg score | 2 matchups won: the c key
    ms: int = 0                       # moveset shown in the chart (taken modulo the dive's count): m / M
    quit: bool = False
    reread: bool = False


LOG_MODES = ("small", "large", "off")
LOG_SMALL = 6


def _lv(prev=None, **kw):
    out = dict(prev or dict(log=LOG_SMALL, legend=True, footer=True, burn=True, machine=True, totals=True,
                            upnext=True, vslast=True, where=True, events=8, table=10, slot=True, screen=True,
                            thr_full=True, fold=False, steps="full", now_brief=False, thr=True))
    out.update(kw)
    return out


# Compaction levels, mildest first; each sheds one more thing. The log goes first, then the hints
# (legend, footer keys), then the side panels one by one (burn-down, machine, totals, up next,
# vs last, where the time goes), then the events list and the dive table shrink, the throughput
# details go, finished league rows fold to a meter, the chain steps go to one line, the now panel
# to its key rows, the table, the throughput panel, the chain steps. In the large log mode the log
# is not shed (the user asked for it).
LEVELS = [_lv()]
for _kw in (dict(log=0), dict(legend=False, footer=False), dict(burn=False), dict(machine=False), dict(totals=False),
            dict(upnext=False), dict(vslast=False), dict(where=False), dict(events=5, table=8), dict(events=3, screen=False),
            dict(thr_full=False, table=6), dict(events=0), dict(fold=True), dict(steps="compact"), dict(table=4),
            dict(now_brief=True), dict(table=0), dict(thr=False), dict(steps=None)):
    LEVELS.append(_lv(LEVELS[-1], **_kw))
_LAYOUT = {}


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
    g._h = max(hl, hr)                               # known height: render() need not render it again
    return g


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
            hs[k] = _height(console, ps[k][0], w)
            short = target - sum(hs)
        if short > 0:
            ps[-1][0].height = hs[-1] + short
            hs[-1] += short
        cells.append(Group(*(p[0] for p in ps)))
    g.add_row(*cells)
    g._h = max(sum(hs) for _, hs, _ in built)        # known height (see _pair)
    return g


def page(s, console, lv, ui, shimmer, watch, refresh_in, bonus=(0, 0, 0, False)):
    """The blocks of the main page at one compaction level; bonus = (extra table rows, extra
    events, extra log lines, footer) from the lines left over."""
    W, H = console.width, console.height
    footer = watch and (lv["footer"] or bonus[3])
    # the blocks that do not change between two levels are built once per render (_memo)
    hint = watch and not footer
    head = _memo(("head", hint), lambda w, e: header(s, w, refresh_in, hint=hint))(W, 0)
    blocks = [_memo(("leds", lv["fold"], lv["legend"], shimmer),
                    lambda w, e: leds_panel(s, w, ui.sel, shimmer, fold=lv["fold"], legend=lv["legend"]))(W, 0)]
    steps_w = 34
    wide = W >= 110
    if ui.log_mode == "off":
        n_log = 0
    elif ui.log_mode == "large":
        n_log = max(LOG_SMALL, H // 3) + bonus[2]
    else:
        n_log = lv["log"] + bonus[2] if lv["log"] else 0
    n_now = 0 if lv["now_brief"] else (3 if wide or not n_log else 2)
    recent = "miles" if n_log else "log"
    if lv["steps"] == "full" and wide:
        nw = W - steps_w
        blocks.append(_memo(("pair", lv["now_brief"], n_now, recent, lv["screen"], shimmer),
                            lambda w, e: _pair(console, now_panel(s, nw, lv["now_brief"], shimmer, n_now, recent, lv["screen"]),
                                               steps_panel(s), steps_w))(W, 0))
    else:
        blocks.append(now_panel(s, W, lv["now_brief"], shimmer, n_now, recent, lv["screen"]))
        if lv["steps"]:
            blocks.append(steps_panel(s, compact=True, width=W))
    if (lv["table"] or bonus[0]) and s["dives"]:     # spare rows may bring a shed table back (the selection surface)
        blocks.append(_memo(("dives", lv["table"] + bonus[0], lv["slot"]),
                            lambda w, e: dives_block(console, s, w, e, ui.sel, slot=lv["slot"], view=(ui.chart, ui.ms)))(W, lv["table"] + bonus[0]))
    n_ev = lv["events"] + bonus[1]                   # bonus events may bring back a shed panel
    P = {}
    if ui.show_thr and lv["thr"]:
        P["thr"] = (lambda w, e: throughput_panel(s, w, not lv["thr_full"]), False)
    if lv["machine"]:
        P["machine"] = (lambda w, e: machine_panel(s, w), False)
    if lv["upnext"]:
        P["upnext"] = (lambda w, e: upnext_panel(s, w, 9 + e), True)
    if lv["vslast"]:
        P["vslast"] = (lambda w, e: vslast_panel(s, w, 6 + e), True)
    if lv["burn"]:
        P["burn"] = (lambda w, e: burndown_panel(s, w, 6 + min(e, 8)), True)
    if lv["where"]:
        P["where"] = (lambda w, e: where_panel(s, w, ui.sel), False)
    if lv["totals"]:
        P["totals"] = (lambda w, e: totals_panel(s, w), False)
    if n_ev:
        P["events"] = (lambda w, e: events_panel(s, n_ev + e, w - 17), True)
    P = {k: (_memo((k, lv["thr_full"] if k == "thr" else n_ev if k == "events" else None), b), f) for k, (b, f) in P.items()}
    if W >= 170:
        spec = [([["thr", "machine"], ["upnext"], ["vslast"]], [4, 3, 4]),
                ([["burn"], ["where", "totals"], ["events"]], [4, 3, 4])]
    elif W >= 110:                                   # two per row, in order, whatever survived
        order = [k for k in ("thr", "upnext", "vslast", "events", "burn", "where", "totals", "machine") if k in P]
        spec = [([[k] for k in order[i:i + 2]], [1] * len(order[i:i + 2])) for i in range(0, len(order), 2)]
    else:
        spec = [([[k]], [1]) for k in ("thr", "upnext", "vslast", "burn", "where", "totals", "machine", "events")]
    for cols, weights in spec:
        keep = [([P[k] for k in col if k in P], wt) for col, wt in zip(cols, weights)]
        keep = [(c, wt) for c, wt in keep if c]
        if keep:
            blocks.append(_columns(console, [c for c, _ in keep], [wt for _, wt in keep], W))
    if n_log:
        blocks.append(log_panel(s, n_log, W))
    foot = [footer_row(refresh_in, W, log_shown=bool(n_log))] if footer else []
    return head, blocks, foot


def _fits(console, renderable, H):
    return len(console.render_lines(renderable, console.options.update(height=None))) <= H


def render_focus(s, console, ui, refresh_in, watch, fit, H):
    """Enter: a finished dive's large chart above its details. The chart has priority: when both
    do not fit, the details shed (focus_panel's order), then shrink to their key rows, then go;
    with no room for even the smallest chart, the details say so ('chart needs >= N rows')."""
    W = console.width
    head = header(s, W, refresh_in, hint=watch)
    d = next((x for x in s["dives"] if x.slug == ui.sel), None)
    has = d is not None and chart_state(s, d)[0] != "none"
    min_ch = CHART_MIN[1] + 3

    def lines(*parts):
        return len(console.render_lines(Group(*parts), console.options.update(height=None)))

    def chart(h):
        return [chart_panel(s, d, W, h, ui.chart, ui.ms)] if has and h else []
    if not fit:
        return Group(*head, *chart(28), focus_panel(s, ui.sel, W))
    avail = H - lines(*head)
    want = max(min_ch, min(40, avail * 45 // 100)) if has else 0
    if has and avail >= min_ch:
        shed = 0
        for _ in range(6):                           # the full details under a 45 % chart
            g = Group(*head, *chart(want), focus_panel(s, ui.sel, W, shed))
            over = lines(g) - H
            if over <= 0:
                return g
            shed += over
        brief = focus_panel(s, ui.sel, W, brief=True)
        ch = min(40, avail - lines(brief))
        if ch >= min_ch:                             # key rows only; the chart takes the rest
            return Group(*head, *chart(ch), brief)
        return Group(*head, *chart(min(40, avail)))  # the chart alone (its note names the dive)
    note = f"needs >= {min_ch} rows; {max(0, avail)} here" if has else None
    shed = 0
    for _ in range(6):
        g = Group(*head, focus_panel(s, ui.sel, W, shed, note=note))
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
    """The page that fits the console: the lowest compaction level whose line count is within
    the height (fit=None: trust the height only for a real terminal or LINES), its spare lines
    given to the footer keys (watch), then the log (large mode) or the dive table, then older
    events; if even the last level is too tall, it is cut from the bottom."""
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
        for spaced in (True, False):
            g = Group(*head, help_panel(ui, spaced))
            if not fit or _fits(console, g, H):
                return g
        return Crop(g, H)
    if ui.focus and ui.sel:
        return render_focus(s, console, ui, refresh_in, watch, fit, H)

    def n_lines(parts):
        """The page's height: blocks that know theirs (_pair, _columns, dives_block) are not
        rendered again; the rest are."""
        head, blocks, foot = parts
        known = sum(b._h for b in blocks if hasattr(b, "_h"))
        rest = [b for b in blocks if not hasattr(b, "_h")]
        return known + len(console.render_lines(Group(*head, *rest, *foot), console.options.update(height=None)))

    if not fit:
        head, blocks, foot = page(s, console, LEVELS[0], ui, shimmer, watch, refresh_in)
        return Group(*head, *blocks, *foot)
    p = s["parser"]
    shape = (console.width, H, ui.log_mode, ui.show_thr, s["log"], watch, ASCII)
    key = shape + (ui.sel, s["at"], p.offset if p else None, s["n_done"], len(s["alerts"]))
    prev = _LAYOUT.get("last")
    if key not in _LAYOUT and prev and prev[0] == shape:
        # new data or a new selection, same screen: the last layout usually still fills it exactly
        # (one render instead of a search; the search runs again when it does not)
        if n_lines(page(s, console, LEVELS[prev[1]], ui, False, watch, refresh_in, prev[2])) == H:
            _LAYOUT.clear()
            _LAYOUT[key], _LAYOUT["last"] = prev[1:], prev
    if key not in _LAYOUT:
        _LAYOUT.clear()
        size = {}

        def fits(i):
            if i not in size:
                size[i] = n_lines(page(s, console, LEVELS[i], ui, False, watch, refresh_in))
            return size[i] <= H
        # the levels shrink monotonically: the full page first (a tall screen's usual case, one
        # render), else bisect, then confirm
        lo, hi = (0, 0) if fits(0) else (1, len(LEVELS) - 1)
        while lo < hi:
            mid = (lo + hi) // 2
            if fits(mid):
                hi = mid
            else:
                lo = mid + 1
        choice = lo
        while choice < len(LEVELS) - 1 and not fits(choice):
            choice += 1
        lv = LEVELS[choice]
        spare = H - size[choice] if choice in size else H - n_lines(page(s, console, lv, ui, False, watch, refresh_in))
        foot = watch and not lv["footer"] and spare >= 1
        spare -= foot
        tb = ev = lg = 0
        if ui.log_mode == "large":
            lg = max(0, spare)
        else:
            if lv["table"] and s["dives"]:
                tb = max(0, min(spare, len(s["dives"]) - lv["table"]))
            elif s["dives"] and spare >= 5:
                # the table was shed, but there is room for its header and border plus 2 rows: it
                # comes back before the events do (it is where the selection is seen)
                tb = min(spare - 3, len(s["dives"]))
            rest = spare - tb - (3 if tb and not lv["table"] else 0)
            if lv["events"]:
                ev = max(0, min(rest, len(s["events"]) - lv["events"]))
            elif rest >= 3 and s["events"]:               # room for a small events panel again (2 border rows)
                ev = min(rest - 2, len(s["events"]))
        bonus = (tb, ev, lg, foot)
        while any(bonus) and n_lines(page(s, console, lv, ui, False, watch, refresh_in, bonus)) > H:
            tb, ev, lg, foot = bonus
            bonus = ((tb, ev, lg - 1, foot) if lg > 0 else (tb, ev - 1, 0, foot) if ev > 0
                     else (tb - 1, 0, 0, foot) if tb > 0 else (0, 0, 0, False))
        _LAYOUT[key] = (choice, bonus)
        _LAYOUT["last"] = (shape, choice, bonus)
    choice, bonus = _LAYOUT[key]
    head, blocks, foot = page(s, console, LEVELS[choice], ui, shimmer, watch, refresh_in, bonus)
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
    parts.append(f"!! {red[0]}" if red else f"! {yel[0][:40]}" if yel else "ok")
    return " | ".join(parts)


# ---- live loop ------------------------------------------------------------------------
def handle_key(ui, key, s):
    """(UI, key, snapshot) -> new UI. Pure, so the key map is testable without a terminal."""
    rep = dataclasses.replace
    ui = rep(ui, reread=False)
    if not key:
        return ui
    if ui.helping:                                   # any key closes the help and does nothing else
        return rep(ui, helping=False)
    slugs = [d.slug for d in s["dives"]]
    if key in ("h", "?"):
        return rep(ui, helping=True)
    if key == "q":
        return rep(ui, focus=False) if ui.focus else rep(ui, quit=True)
    if key == "\x1b":
        return rep(ui, focus=False) if ui.focus else rep(ui, sel=None)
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
    if not slugs:
        return ui
    live = s["live"].slug if s["live"] else None
    if key in ("j", "k"):
        if ui.sel in slugs:
            i = (slugs.index(ui.sel) + (1 if key == "j" else -1)) % len(slugs)
        else:
            i = slugs.index(live) if live in slugs else (0 if key == "j" else len(slugs) - 1)
        return rep(ui, sel=slugs[i], ms=0)
    if key == "g":
        return rep(ui, sel=slugs[0], ms=0)
    if key == "G":
        return rep(ui, sel=slugs[-1], ms=0)
    if key == "f":
        bad = next((d.slug for d in s["dives"] if d.state == "failed"), None)
        return rep(ui, sel=bad, ms=0) if bad else ui
    if key in ("\r", "\n"):
        sel = ui.sel or live or (slugs[0] if slugs else None)
        return rep(ui, sel=sel, focus=bool(sel))
    return ui


def read_key(fd):
    """One keypress. Arrow keys arrive as ESC [ A/B/C/D in one read: up/left -> k, down/right -> j;
    other escape sequences are ignored; a lone ESC stays ESC. Case is kept for g / G and m / M."""
    data = os.read(fd, 16).decode(errors="ignore")
    if data.startswith("\x1b") and len(data) > 1:
        return {"\x1b[A": "k", "\x1b[B": "j", "\x1b[C": "j", "\x1b[D": "k", "\x1bOA": "k", "\x1bOB": "j"}.get(data, "")
    if data[:1] in ("g", "G", "m", "M"):
        return data[:1]
    return data[:1].lower()


def watch(console, every=5, snap_now=None, key_source=None, charts=True):
    """The live screen. Keys come from the terminal in cbreak mode (Ctrl-C still raises
    KeyboardInterrupt; termios is restored on the way out), or from key_source(), a callable
    returning the next key or '' (tests: no terminal, no sleeping). The clock and the pulse
    redraw every second; the data is re-read every `every` s or on r. charts: run the chart
    helper (jobs_tick) for the selected dive, else pre-compute the finished ones, newest first."""
    from rich.live import Live
    snap_now = snap_now or collect
    snap = snap_now()
    keys = key_source is None and sys.stdin.isatty()
    saved = None
    if keys:
        import termios
        import tty
        saved = termios.tcgetattr(sys.stdin)
    ui = UI()

    def _stop(signum, frame):                        # kill / tmux kill-pane: leave like Ctrl-C does
        raise KeyboardInterrupt
    old_handlers = {}
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            old_handlers[sig] = signal.signal(sig, _stop)
        except (ValueError, OSError):                # not the main thread
            pass
    try:
        if keys:
            tty.setcbreak(sys.stdin.fileno())
        with Live(render(snap, console, ui, every, shimmer=True), console=console, screen=True,
                  auto_refresh=False, vertical_overflow="crop") as lv:
            while True:
                key = ""
                if key_source is not None:
                    key = key_source()
                elif keys and select.select([sys.stdin], [], [], 1)[0]:
                    key = read_key(sys.stdin.fileno())
                elif not keys:
                    time.sleep(1)
                ui = handle_key(ui, key, snap)
                if ui.quit:
                    break
                if charts:
                    jobs_tick(snap, dive_pick(snap, ui.sel))
                if ui.reread or time.time() - snap["at"] >= every:
                    try:
                        snap = snap_now()
                    except Exception as e:           # a half-written file mid-read: keep the last snapshot
                        snap = dict(snap, at=time.time(), collect_error=f"{type(e).__name__}: {e}")
                lv.update(render(snap, console, ui, every - (time.time() - snap["at"]), shimmer=True), refresh=True)
    except KeyboardInterrupt:
        pass
    finally:
        jobs_stop()
        if saved:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, saved)
        for sig, h in old_handlers.items():
            signal.signal(sig, h)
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


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only dashboard for the overnight bake.")
    ap.add_argument("--watch", nargs="?", type=int, const=5, default=None, metavar="N",
                    help="live full screen; re-read the data every N s (default 5), clock every 1 s; h or ? there for keys")
    ap.add_argument("--oneline", action="store_true", help="one plain line (tmux status bar)")
    ap.add_argument("--html", nargs="?", const="", default=None, metavar="FILE",
                    help="write the full layout as a standalone HTML page (default: bake-dashboard-<stamp>.html)")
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
    ap.add_argument("--_summarize", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--_cache", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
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
    if args.oneline:
        print(oneline(collect(args.root, args.log)))
        return 0
    if args.watch is not None and args.html is None:
        console = Console(**{k: v for k, v in (("width", args.width), ("height", args.height)) if v})
        watch(console, max(1, args.watch), lambda: collect(args.root, args.log))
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
        st = chart_state(s, d)[0] if d else "none"
        if st == "missing":
            err = build_summary(dive_blob(s, d))
            if err:
                _JOBS["failed"][_blob_key(dive_blob(s, d))] = err
    if args.html is not None:
        out = args.html or time.strftime("bake-dashboard-%Y%m%d-%H%M.html")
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
