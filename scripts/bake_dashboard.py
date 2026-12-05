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

Keys (--watch): q quit (or back out of a view), r re-read now, j/k or the arrow
keys select a dive, g/G first/last dive, f the first failed dive, Enter opens
the focus view of the selected dive (or of the live one), Esc back / clear the
selection, l toggles the live-log tail panel, t the throughput panel, h or ?
the help overlay. Ctrl-C quits from anywhere and restores the terminal.

Panels:
  header band   title, dives done / total with a meter and percent, ETA (a
                duration and a clock time), elapsed, current sims/s, current
                chain step, a live clock; then the attention line (a green
                all-clear, else red / yellow chips; when they do not fit on
                one line the yellow ones lose their detail, then each red chip
                gets a line). When the chain has ended it shows SUCCESS or
                FAILED instead of the ETA (never shed, even at 60 columns).
  dives         one LED per dive, one row group per league (Great / Ultra),
                a gap every 10 (dropped when that keeps a league on one row):
                waiting sockets, the next dive, the live dive (a half-disc,
                amber, it breathes in --watch), done (olive, shaded by how
                long the dive took: fast = dim, slow = bright), done with
                warnings (lemon triangle), failed (red cross). Glyphs differ
                too, so nothing rests on colour alone.
  now           the live dive: slug, i/N, elapsed against its estimate, the
                current stage (Phase 1, mirror rounds, scenario runs, the L51
                best-buddy pass, the population sweep, HTML), a Phase 2
                moveset strip, a bar from the last "sim progress" line with
                its eta (or how long ago any sim activity was seen), sims/s,
                and its latest milestones (its log lines when the log panel is
                off). In a mirror-slayer dive Phase 2 [1/N] carries the whole
                mirror pass and [2..N/N] print in the same second (their
                columns come from it): those show as one "batched" step, not
                as progress. In the tail steps: the step, ML guide progress;
                at the end the final state.
  chain steps   the dives step and each tail step with durations as they
                finish (history durations, faint, for the ones still to run).
  throughput    strip chart of minutes per dive, mean / median / slowest,
                pace over the last 10 dives vs overall, the ETA per league
                from THIS bake's pace (Ultra falls back to the Great pace
                times the Ultra/Great ratio of the last full chain until an
                Ultra dive finishes), tail steps from history, pages and
                HTML written, disk free, data-cache age.
  events        dive finished / failed, step started / done / failed,
                warnings, sleep gaps; newest first.
  log           the tail of the wrapper log minus the per-sweep chatter
                (sweep cache / dedup lines; l toggles it).
  focus view    one dive: state, start and duration, the command (cropped),
                cache hits, sims/s, replay, warnings, its traceback if it
                failed, the milestone timeline with the time each stage took
                (HTML writes folded into one row), pages written, log lines.

Short or narrow screens compact in this order: hints (legend, footer keys),
then the log tail (8 -> 4 -> 0 lines) ahead of the events (8 -> 6 -> 5 -> 3
-> 0), then the throughput details, then finished league rows fold to a
one-line meter, then the chain steps become one line, the now panel its key
rows, and the throughput panel and the chain steps go. Lines left over go to
the footer keys (--watch), then older events, then more log. If even the last
level is too tall the page is cut from the bottom (the header always stays).

Data sources (all read-only; the only file ever written is the --html page):
  userdata/logs/overnight_status.txt            the chain's one-line status
  userdata/logs/20??-??/overnight_*.log         the tee'd wrapper log (newest by
                                                filename stamp), parsed
                                                incrementally (cached by offset)
  older overnight_*.log                         history: tail-step durations of
                                                the last SUCCESS chain and the
                                                Ultra/Great duration ratio
  ~/Documents/gopvpsim_cache/*.json             data-cache age (oldest mtime)
  pmset -g batt, ioreg (lid), memory_pressure,  machine probes, rate-limited,
  shutil.disk_usage, pgrep (often blocked by    each failure = "unknown", never
  the sandbox: then liveness comes from the     "dead"
  log's last-write age alone)

Liveness: the chain is judged by the wrapper log's last-write age (stalled
after 10 min of silence, presumed NOT RUNNING after 30 min), not by ps; a log
mtime in the future is flagged as clock skew and judged by its newest
timestamp instead. The status file's FAIL / FATAL is believed only for the
newest log and only if it falls inside that chain (start .. last line + 6 h);
otherwise it is shown as a yellow chip. No log at all is a red chip, never an
all-clear.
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
STALL_S = 600          # log silent this long: stalled (red)
DEAD_S = 1800          # this long and unfinished: presumed not running (red)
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
ML_DONE = re.compile(r"^Done in ([\d.]+) min: (\d+) ok, (\d+) failed\.$")
GATE = re.compile(r"^===== (\S+): rc=(-?\d+), (\d+) s =====$")
GATE_FAIL = re.compile(r"^SHIP GATE FAILED: (\S+) \(rc=(-?\d+)\)$")
STATUS_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (?:\[(STEP|FAIL|FATAL|WARN)\] )?(.*)$")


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
        self.ml = {"n": None, "ok": 0, "fail": 0, "done": None, "items": []}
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
        d.last_ts = ts
        if "sweep cache:" in body:
            m = CACHE_RE.search(body)
            if m:
                d.cache_hit += int(m[1])
                d.cache_tot += int(m[2])
                d.sweeps += 1
                d.activity = f"sweeping opponent columns ({d.sweeps} sweeps)"
                if d.round_done and d.phase.startswith("mirror round"):
                    d.phase = "after " + d.phase
            return
        if "signature dedup" in body or "opponent dedup" in body or body.startswith("best-buddy:"):
            return
        d.tail.append(raw[:400])
        if body.startswith("Log file:"):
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
                d.round_done, d.last_sim = True, ts
            return
        if " sims in " in body and body[:1] in "Lb":
            m = L51_BATCH.match(body)
            if m:                                    # a best-buddy / base-form batch: one per (moveset, scenario)
                secs = float(m[3])
                if secs > 0:
                    d.rates.append(int(int(m[2].replace(",", "")) / secs))
                d.last_sim = ts
                d.activity = f"{m[1]} batch: {m[4]}, {m[2]} sims in {m[3]}s"
            return
        if body.startswith("Base-form census pass"):
            self._mile(d, ts, "base-form census pass")
            d.phase, d.activity = "base-form census", ""
            return
        if body.startswith("Split pages:"):
            m = SPLIT_POOL.match(body)
            if m and d.phase != "population sweep":
                self._mile(d, ts, f"population sweep (+ {m[1]} pages rendering beside it)")
                d.phase, d.activity = "population sweep", f"{m[1]} split pages rendering"
            return
        if body.startswith("Split mode:"):
            m = SPLIT_MODE.match(body)
            if m:
                self._mile(d, ts, f"split pages: {m[1]} HTML files")
                d.phase, d.activity = "writing HTML", ""
            return
        if body.startswith("Generating analysis sections"):
            d.phase, d.activity = "analysis sections", ""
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
            d.phase = "Phase 1 screening"
            return
        if body.startswith("Phase 2 ["):
            m = PHASE2.match(body)
            if m:
                k, n = int(m[1]), int(m[2])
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
            d.phase, d.activity, d.mirror = "mirror slayer", "", True
            return
        if body.startswith("Mirror slayer re-convergence"):
            self._mile(d, ts, "mirror re-convergence at L51 (best-buddy cohort)")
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
            d.phase, d.activity = "population sweep", ""
            return
        if body.startswith("Best-buddy pass"):
            self._mile(d, ts, "best-buddy pass at L51")
            d.phase, d.activity = "best-buddy pass (L51)", ""
            return
        if body.startswith("Running ") and body.endswith("..."):
            m = SCEN_RUN.match(body)
            if m:
                if d.phase != "scenario runs":
                    self._mile(d, ts, "scenario runs (each moveset x IV choice x bait)")
                d.phase, d.activity = "scenario runs", f"{m[1]} ({m[2]})"
            return
        if body.startswith("Mirror population:"):
            m = POPULATION.match(body)
            what = f" ({m[1]} members" + (f", {m[2]} sweeps over {m[3]} movesets)" if m[2] else ")") if m else ""
            self._mile(d, ts, f"population done{what}")
            d.phase, d.activity = "rendering", ""
            return
        if body.startswith("Replay state:"):
            m = REPLAY.match(body)
            d.replay = m[1] if m else body
            self._mile(d, ts, "replay state saved")
            return
        if body.startswith("Writing HTML"):
            m = WRITING.match(body)
            if m:
                d.pages.append((m[2], float(m[1]), ts, False))
                self._mile(d, ts, f"HTML {len(d.pages)}: {Path(m[2]).name} ({m[1]} MB)")
                d.phase, d.activity = "writing HTML", f"page {len(d.pages)}: {Path(m[2]).name}"
            return
        if body.startswith("CLI:"):
            if not d.cmd:
                d.cmd = body[4:].strip()
            return
        if body == "Done.":
            self._mile(d, ts, "done")
            return

    @staticmethod
    def _mile(d, ts, label):
        d.milestones.append((ts, label))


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


def history(logs, exclude=None):
    """From older chain logs (newest first): tail-step durations of the newest SUCCESS chain
    and per-league median dive minutes of the newest chain with >= 10 dives done in both
    Great and Ultra. Cached per file (path, size, mtime): old logs do not change."""
    out = {"tail": {}, "tail_src": None, "league_med": {}, "league_src": None}
    for path in reversed(logs):
        if exclude and path.resolve() == Path(exclude).resolve():
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        if st.st_size > 128 * 2**20:
            continue
        key = (str(path), st.st_size, st.st_mtime)
        h = _HISTORY.get(key)
        if h is None:
            h = _HISTORY[key] = _scan_history(path)
        if not out["tail_src"] and h["success"] and h["tail"]:
            out["tail"], out["tail_src"] = h["tail"], path.name
        if not out["league_src"] and all(len(h["mins"].get(lg, [])) >= 10 for lg in ("Great", "Ultra")):
            out["league_med"] = {lg: statistics.median(v) for lg, v in h["mins"].items() if v}
            out["league_src"] = path.name
        if out["tail_src"] and out["league_src"]:
            break
    return out


def _scan_history(path):
    data = path.read_bytes()
    mins, slug = {}, None
    for m in re.finditer(rb"(?m)^(?:\[\d+/\d+\] ([a-z0-9-]+-(great|ultra|master)-league)|  Done in (\d+(?:\.\d+)?) min)$", data):
        if m[1]:
            slug = LEAGUES[m[2].decode()]
        elif slug:
            mins.setdefault(slug, []).append(float(m[3]))
            slug = None
    tail = {}
    for m in re.finditer(rb"(?m)^\S+ \S+ \[DONE\] (.*) \((\d+)s\)$", data):
        short = short_step(m[1].decode(errors="replace"))
        if short != "dives":
            tail[short] = int(m[2])
    return {"mins": mins, "tail": tail, "success": b"=== overnight chain SUCCESS" in data[-4096:]}


# ---- machine probes ---------------------------------------------------------------
_PROBES = [0.0, None]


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
    out = {"ac": None, "lid_closed": None, "mem_free_pct": None, "disk_free_gb": None,
           "cache_age_h": None, "chain_proc": None}
    rc, txt = _sh(["pmset", "-g", "batt"])
    if rc == 0:
        out["ac"] = True if "AC Power" in txt else False if "Battery Power" in txt else None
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
        pr = {"ac": None, "lid_closed": None, "mem_free_pct": None, "disk_free_gb": None,
              "cache_age_h": None, "chain_proc": None, **probes}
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
    hist = history(all_logs, exclude=log) if use_history and all_logs else {"tail": {}, "tail_src": None, "league_med": {}, "league_src": None}
    s["history"] = hist
    s["thr"] = throughput(s, dives, hist, now_dt)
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
        if age is None:
            out["result"] = "running"
        elif age > DEAD_S and alive is not True:
            out.update(result="dead", why=f"log silent {fmt_dur(age)}", end=p.last_ts)
        elif age > STALL_S:
            out.update(result="stalled", why=f"log silent {fmt_dur(age)}")
        else:
            out["result"] = "running"
    return out


def _mean(v):
    return sum(v) / len(v) if v else None


def throughput(s, dives, hist, now_dt):
    done = [d for d in dives if d.state == "done" and d.minutes is not None]
    clean = [d for d in done if not d.slept] or done
    t = {"mins": [d.minutes for d in done], "leagues": [d.league for d in done]}
    t["mean"] = _mean(t["mins"])
    t["median"] = statistics.median(t["mins"]) if done else None
    slow = max(done, key=lambda d: d.minutes) if done else None
    t["slowest"] = (slow.slug, slow.minutes) if slow else None
    t["last10"] = _mean(t["mins"][-10:]) if len(done) > 10 else None
    t["n_slept"] = len(done) - len(clean) if clean is not done else 0
    by = {}
    for d in clean:
        by.setdefault(d.league, []).append(d.minutes)
    t["league_mean"] = {lg: _mean(v) for lg, v in by.items()}
    t["league_n"] = {lg: len(v) for lg, v in by.items()}
    live = s["live"]
    rates = (live.rates if live and live.rates else
             next((d.rates for d in reversed(dives) if d.rates), []))
    t["sims_s"] = rates[-1] if rates else None
    t["pages"] = sum(len(d.pages) for d in dives)
    t["html_mb"] = sum(pg[1] for d in dives for pg in d.pages)
    # ETA by league: this bake's mean per league; a league with nothing done yet takes another
    # league's mean times the history ratio of medians (or 1x, said so).
    est, note = {}, {}
    leagues = sorted({d.league for d in dives})
    med = hist.get("league_med") or {}
    for lg in leagues:
        if lg in t["league_mean"]:
            est[lg], note[lg] = t["league_mean"][lg], "this bake"
        elif t["league_mean"]:
            src = max(t["league_mean"], key=lambda k: t["league_n"][k])
            if lg in med and src in med and med[src]:
                r = med[lg] / med[src]
                est[lg], note[lg] = t["league_mean"][src] * r, f"{src} x{r:.2f} by history"
            else:
                est[lg], note[lg] = t["league_mean"][src], f"assumed = {src} pace"
    t["est"], t["est_note"] = est, note
    left = {lg: sum(1 for d in dives if d.league == lg and d.state == "waiting") for lg in leagues}
    t["left"] = left
    chain = s["chain"]
    t["eta_s"], t["eta_parts"], t["overshoot"], t["live_est"] = None, [], False, None
    tail_hist = hist.get("tail") or {}
    dives_step = s["steps"][0] if s["steps"] else None
    listed = (bool(dives) or (s["parser"] is not None and s["parser"].found_n is not None)
              or (dives_step is not None and dives_step.state in ("done", "warn")))
    t["waiting_list"] = chain["result"] in ("running", "stalled") and not listed
    if chain["result"] in ("running", "stalled") and listed and (est or not dives or s["n_done"] == s["n_total"]):
        secs, parts = 0.0, []
        if live and live.league in est:
            el = (now_dt - live.start).total_seconds() / 60 if live.start else 0
            t["live_est"] = est[live.league]
            t["overshoot"] = el > est[live.league]
            secs += max(est[live.league] - el, 0) * 60
        missing = [lg for lg in leagues if left[lg] and lg not in est]
        for lg in leagues:
            if left[lg] and lg in est:
                secs += left[lg] * est[lg] * 60
                parts.append((lg, left[lg], est[lg], note[lg]))
        if missing:
            secs = None
        tail = [st for st in s["steps"][1:] if st.state in ("pending", "running")]
        t["tail_known"] = bool(tail_hist) and all(st.short in tail_hist for st in tail)
        t["tail_s"] = None
        if t["tail_known"]:
            ts = 0.0
            for st in tail:
                h = tail_hist[st.short]
                ts += max(h - (now_dt - st.start).total_seconds(), 0) if st.state == "running" and st.start else h
            t["tail_s"] = ts
            if secs is not None:
                secs += ts
        t["eta_s"], t["eta_parts"] = secs, parts
    else:
        t["tail_known"], t["tail_s"] = False, None
    return t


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
            yellow.append(f"slow dive: {live.slug} {el:.0f} min, {el / t['live_est']:.1f}x the {live.league} mean")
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
    pieces = [elapsed, sims, step]               # shed in this order, then the meter
    room = width - len(left.plain) - len(pct.plain) - len(eta.plain) - len(right.plain) - 2
    if room - sum(len(x.plain) for x in pieces) < METER_MIN:     # keep the time, drop the date
        room += len(right.plain)
        right = Text(f"{now:%H:%M}", f"bold {INK}").append(f":{now:%S}", FAINT).append_text(tail)
        room -= len(right.plain)
    keep = list(pieces)
    while keep and room - sum(len(x.plain) for x in keep) < METER_MIN:
        keep.remove(next(x for x in pieces if x in keep))
    room -= sum(len(x.plain) for x in keep)
    if room < 0 and fin is None and t["eta_s"] is not None:      # very narrow: the ETA without its clock time
        short = Text("  ETA ", FAINT).append(fmt_dur(t["eta_s"]), f"bold {INK}")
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
    if room >= METER_MIN:
        left.append("  ").append_text(gradient(frac, min(40, room - 2), ACC_DARK, ACC_BRIGHT, track=mix(BAR_BG, "#ffffff", 0.11)))
    left.append_text(pct)
    for x in pieces:
        if x in keep:
            left.append_text(x)
    left.append_text(eta)
    if fold:
        return [band(left.append("   ").append_text(attention[0]), right)]
    out = [band(left, right)]
    for i, line in enumerate(attention):
        out.append(band(Text(" ").append_text(line) if clear else line))
    return out


def footer_row(refresh_in, width):
    right = Text("refresh in ", FAINT).append(f"{max(0, int(refresh_in or 0))}", f"bold {VALUE}").append(" s ", FAINT)
    items = [("j k", "select"), ("enter", "focus"), ("f", "first failed"), ("l", "log"), ("t", "throughput"),
             ("r", "re-read"), ("?", "help"), ("q", "quit")]
    while True:
        left = Text(" ")
        for keys, what in items:
            for k in keys.split():
                left.append_text(keycap(k, solid=False)).append(" ")
            left.append(f"{what}   ", DIM)
        if len(left.plain) + len(right.plain) <= width or len(items) <= 2:
            break
        items.pop(-3)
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
        return panel("dives", Text(msg, FAINT))
    shade = _done_shade(s)
    live = s["live"]
    nxt = None
    if s["chain"]["result"] in ("running", "stalled"):
        nxt = next((d for d in dives if d.state == "waiting"), None)
    rows = []
    nw = max(len(str(sum(d.league == lg for d in dives))) for lg in {d.league for d in dives})
    label_w = 6 + 2 * nw + 2                   # "Great " + "nn/nn" + " ": one width for every league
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
        lab = Text(f"{lg:<5} ", f"bold {ACCENT}").append(f"{n_done:>{nw}}/{len(group):<{nw}}", DIM)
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
    if legend:
        rows.append(legend_row())
    if sel:
        d = next((x for x in dives if x.slug == sel), None)
        if d:
            rows.append(Text.assemble((f"{G_SEL} ", f"bold {ACC_BRIGHT}"), dive_summary(d, s)))
    note = " + ".join(f"{sum(d.league == lg for d in dives)} {lg}" for lg in ("Great", "Ultra", "Master") if any(d.league == lg for d in dives))
    return panel("dives", Group(*rows), note=note)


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


def now_panel(s, width, brief=False, shimmer=False, n_lines=3, recent="log"):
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
    for st in s["steps"]:
        gl, c = step_glyph(st)
        if st.state == "running":
            dur = Text(fmt_dur((now - st.start).total_seconds()) if st.start else "", f"bold {RUN_BRIGHT}")
        elif st.secs is not None:
            dur = Text(fmt_dur(st.secs), VALUE if st.state == "done" else f"bold {RED}" if st.state == "failed" else WARN)
        elif st.state == "pending" and st.short in hist:
            dur = Text(f"~{fmt_dur(hist[st.short])}", FAINT)
        else:
            dur = Text("")
        name = Text(st.short, f"bold {INK}" if st.state == "running" else DIM if st.state == "pending" else VALUE)
        g.add_row(Text(gl, c), name, dur)
    return panel("chain steps", g)


def step_glyph(st):
    return {"done": (G_OK, OK), "failed": (G_BAD, f"bold {RED}"), "warn": (G_WARN, WARN),
            "running": (G_ON, f"bold {RUN_BRIGHT}")}.get(st.state, (G_OFF, FAINT))


def throughput_panel(s, width, brief=False, extra=0):
    """extra: rows to fill (beside a taller events panel): the sims/s strip chart, the slowest
    dives, per-league progress."""
    t = s["thr"]
    now = s["now"]
    pr = s["probes"]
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
        if t["slowest"]:
            line.append(f"  slowest {t['slowest'][1]:.1f} ", VALUE).append(f"({t['slowest'][0]})", DIM)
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
    elif s["chain"]["result"] in ("success", "failed", "dead"):
        eta.append(f"none: chain {s['chain']['result']}", FAINT)
    else:
        eta.append("after the first dive finishes", FAINT)
    rows.append(("ETA", eta))
    if t["eta_parts"] and not brief:
        lg = Text()
        for i, (name, n, est, note) in enumerate(t["eta_parts"]):
            lg.append(("   " if i else "") + f"{name} {n} x {est:.1f} min", VALUE).append(f" = {fmt_dur(n * est * 60)}", DIM)
            if note != "this bake":
                lg.append(f" ({note})", FAINT)
        rows.append(("by league", lg))
    if not brief:
        out = Text(f"{t['pages']} pages", VALUE).append(f", {t['html_mb']:,.0f} MB HTML", DIM)
        if pr.get("disk_free_gb") is not None:
            out.append(f"   disk {pr['disk_free_gb']:,.0f} GB free", DIM if pr["disk_free_gb"] >= DISK_MIN_GB else f"bold {RED}")
        if pr.get("cache_age_h") is not None:
            out.append(f"   data cache {pr['cache_age_h']:.1f} h old", DIM if pr["cache_age_h"] <= CACHE_WARN_H else WARN)
        rows.append(("output", out))
    more = []
    rates = [r for d in s["dives"] for r in d.rates]
    if rates:
        w = max(8, inner - 12 - 12)
        shown = rates[-w:]
        hi = sorted(rates)[int(0.95 * (len(rates) - 1))]
        more.append(("sims/s", sparkline(shown, lo=0, hi=max(hi, 1), cap=RUN_BRIGHT).append(
            f" {fmt_rate(min(shown))}-{fmt_rate(max(shown))}", FAINT)))
    done = sorted((d for d in s["dives"] if d.minutes is not None), key=lambda d: -d.minutes)
    if len(done) > 1:
        sl = Text()
        for i, d in enumerate(done[:3]):
            sl.append(("   " if i else "") + f"{d.minutes:.1f} ", VALUE).append(d.slug.replace("-league", ""), DIM)
        more.append(("slowest", sl))
    lgs = Text()
    for lg in ("Great", "Ultra", "Master"):
        grp = [d for d in s["dives"] if d.league == lg]
        if grp:
            n = sum(d.state == "done" for d in grp)
            lgs.append(("   " if lgs.plain else "") + f"{lg} {n}/{len(grp)} ", VALUE).append_text(
                gradient(n / len(grp), 10, DONE_DARK, DONE_BRIGHT))
    if lgs.plain:
        more.append(("leagues", lgs))
    rows += more[:max(0, extra)]
    note = f"{fmt_rate(t['sims_s'])} sims/s now" if t["sims_s"] and s["live"] else ""
    return panel("throughput", kv(rows, 9), note=note)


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


def focus_panel(s, slug, width, shed=0):
    """Everything about one dive. shed: lines to give back, in this order: the last log lines,
    the page list (to one line), the command (to one line), the traceback (to its last 4 lines),
    then the older milestones (down to 3)."""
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
            ("j k", "select the next / previous dive (arrow keys too)"),
            ("g G", "first / last dive"),
            ("f", "the first failed dive"),
            ("enter", "focus view of the selected dive (or the live one)"),
            ("esc", "back; clear the selection"),
            ("l", f"live-log tail panel; now {'on' if ui.show_log else 'off'}"),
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
               "--focus SLUG one dive  --ascii  --root DIR  --log FILE  (--help for all)", f"italic {FAINT}")
    gap = [Text("")] if spaced else []
    return panel("keys", Group(*gap, g, *gap, lg, cli), solid=True, note="any key to go back")


# ---- layout -------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class UI:
    sel: str = None
    focus: bool = False
    helping: bool = False
    show_log: bool = True
    show_thr: bool = True
    quit: bool = False
    reread: bool = False


def _lv(prev=None, **kw):
    out = dict(prev or dict(legend=True, footer=True, events=8, log=8, thr_full=True, fold=False,
                            steps="full", now_brief=False, thr=True))
    out.update(kw)
    return out


# Compaction levels, mildest first. Each sheds one more thing: the hints (legend, footer keys),
# then the log tail (8 -> 4 -> 0 lines) ahead of the events list (8 -> 6 -> 5 -> 3 -> 0), then
# the throughput details, then finished league rows fold to a meter, then the chain steps go to
# one line, the now panel to its key rows, the throughput panel, the chain steps.
LEVELS = [_lv()]
for _kw in (dict(legend=False, footer=False), dict(events=6, log=4), dict(events=5, log=0), dict(events=3),
            dict(thr_full=False), dict(events=0), dict(fold=True), dict(steps="compact"), dict(now_brief=True),
            dict(thr=False), dict(steps=None)):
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
    return g


def page(s, console, lv, ui, shimmer, watch, refresh_in, bonus=(0, 0, False)):
    """The blocks of the main page at one compaction level; bonus = (extra events, extra log
    lines, footer) from the lines left over."""
    W = console.width
    footer = watch and (lv["footer"] or bonus[2])
    head = header(s, W, refresh_in, hint=watch and not footer)
    blocks = [leds_panel(s, W, ui.sel, shimmer, fold=lv["fold"], legend=lv["legend"])]
    steps_w = 34
    wide = W >= 110
    n_log = (lv["log"] + bonus[1]) if ui.show_log and lv["log"] else 0
    n_now = 0 if lv["now_brief"] else (3 if wide or not n_log else 2)
    recent = "miles" if n_log else "log"
    if lv["steps"] == "full" and wide:
        nw = W - steps_w
        blocks.append(_pair(console, now_panel(s, nw, lv["now_brief"], shimmer, n_now, recent), steps_panel(s), steps_w))
    else:
        blocks.append(now_panel(s, W, lv["now_brief"], shimmer, n_now, recent))
        if lv["steps"]:
            blocks.append(steps_panel(s, compact=True, width=W))
    n_ev = lv["events"] + bonus[0]                   # bonus events may bring back a shed panel
    if ui.show_thr and lv["thr"]:
        if W >= 150 and n_ev:
            longest = max((len(e[2]) for e in s["events"][:n_ev]), default=20)
            ev_w = max(48, min(W // 2, longest + 17))
            ev_rows = min(n_ev, len(s["events"])) or 1
            thr = throughput_panel(s, W - ev_w, not lv["thr_full"])
            spare = ev_rows + 2 - len(console.render_lines(thr, console.options.update_width(W - ev_w)))
            if spare > 0 and lv["thr_full"]:
                thr = throughput_panel(s, W - ev_w, False, extra=spare)
            blocks.append(_pair(console, thr, events_panel(s, n_ev, ev_w - 17), ev_w))
        else:
            blocks.append(throughput_panel(s, W, not lv["thr_full"]))
            if n_ev:
                blocks.append(events_panel(s, n_ev, W - 17))
    elif n_ev:
        blocks.append(events_panel(s, n_ev, W - 17))
    if n_log:
        blocks.append(log_panel(s, n_log, W))
    foot = [footer_row(refresh_in, W)] if footer else []
    return head, blocks, foot


def _fits(console, renderable, H):
    return len(console.render_lines(renderable, console.options.update(height=None))) <= H


def render(s, console, ui=None, refresh_in=None, shimmer=False, fit=None):
    """The page that fits the console: the lowest compaction level whose line count is within
    the height (fit=None: trust the height only for a real terminal or LINES), its spare lines
    given to the footer keys (watch), then older events, then more log; if even the last level
    is too tall, it is cut from the bottom."""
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
        head = header(s, console.width, refresh_in, hint=watch)
        shed = 0
        for _ in range(6):
            g = Group(*head, focus_panel(s, ui.sel, console.width, shed))
            over = len(console.render_lines(g, console.options.update(height=None))) - H if fit else 0
            if over <= 0:
                return g
            shed += over
        return Crop(g, H)

    def n_lines(parts):
        head, blocks, foot = parts
        return len(console.render_lines(Group(*head, *blocks, *foot), console.options.update(height=None)))

    if not fit:
        head, blocks, foot = page(s, console, LEVELS[0], ui, shimmer, watch, refresh_in)
        return Group(*head, *blocks, *foot)
    p = s["parser"]
    key = (console.width, H, ui.sel, ui.show_log, ui.show_thr, s["at"], s["log"], p.offset if p else None,
           s["n_done"], len(s["alerts"]), watch, ASCII)
    if key not in _LAYOUT:
        _LAYOUT.clear()
        choice = len(LEVELS) - 1
        for i, lv in enumerate(LEVELS):
            if n_lines(page(s, console, lv, ui, False, watch, refresh_in)) <= H:
                choice = i
                break
        lv = LEVELS[choice]
        spare = H - n_lines(page(s, console, lv, ui, False, watch, refresh_in))
        foot = watch and not lv["footer"] and spare >= 1
        spare -= foot
        if lv["events"]:
            ev = min(spare, max(0, len(s["events"]) - lv["events"]))
        else:                                        # room for a small events panel again (2 border rows)
            ev = min(spare - 2, len(s["events"])) if spare >= 3 and s["events"] else 0
        n_quiet = len(quiet(p.tail)) if p else 0
        lg = min(spare - ev, max(0, n_quiet - lv["log"])) if lv["log"] and ui.show_log else 0
        bonus = (ev, max(0, lg), foot)
        while (bonus[0] or bonus[1] or bonus[2]) and n_lines(page(s, console, lv, ui, False, watch, refresh_in, bonus)) > H:
            ev, lg, foot = bonus
            bonus = (ev, lg - 1, foot) if lg > 0 else (ev - 1, 0, foot) if ev > 0 else (0, 0, False)
        _LAYOUT[key] = (choice, bonus)
    choice, bonus = _LAYOUT[key]
    head, blocks, foot = page(s, console, LEVELS[choice], ui, shimmer, watch, refresh_in, bonus)
    g = Group(*head, *blocks, *foot)
    return g if choice < len(LEVELS) - 1 or n_lines((head, blocks, foot)) <= H else Crop(g, H)


def oneline(s):
    ch, t = s["chain"], s["thr"]
    parts = [f"bake {s['n_done']}/{s['n_total']}" + (f" ({100 * s['n_done'] / s['n_total']:.0f}%)" if s["n_total"] else "")]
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
        parts.append(f"ETA {fmt_when(s['now'] + timedelta(seconds=t['eta_s']), s['now'])} ({fmt_dur(t['eta_s'])}{'' if t['tail_known'] else '+tail'})")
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
        return rep(ui, show_log=not ui.show_log)
    if key == "t":
        return rep(ui, show_thr=not ui.show_thr)
    if not slugs:
        return ui
    live = s["live"].slug if s["live"] else None
    if key in ("j", "k"):
        if ui.sel in slugs:
            i = (slugs.index(ui.sel) + (1 if key == "j" else -1)) % len(slugs)
        else:
            i = slugs.index(live) if live in slugs else (0 if key == "j" else len(slugs) - 1)
        return rep(ui, sel=slugs[i])
    if key == "g":
        return rep(ui, sel=slugs[0])
    if key == "G":
        return rep(ui, sel=slugs[-1])
    if key == "f":
        bad = next((d.slug for d in s["dives"] if d.state == "failed"), None)
        return rep(ui, sel=bad) if bad else ui
    if key in ("\r", "\n"):
        sel = ui.sel or live or (slugs[0] if slugs else None)
        return rep(ui, sel=sel, focus=bool(sel))
    return ui


def read_key(fd):
    """One keypress. Arrow keys arrive as ESC [ A/B/C/D in one read: up/left -> k, down/right -> j;
    other escape sequences are ignored; a lone ESC stays ESC. Case is kept (g vs G)."""
    data = os.read(fd, 16).decode(errors="ignore")
    if data.startswith("\x1b") and len(data) > 1:
        return {"\x1b[A": "k", "\x1b[B": "j", "\x1b[C": "j", "\x1b[D": "k", "\x1bOA": "k", "\x1bOB": "j"}.get(data, "")
    if data[:1] in ("g", "G"):
        return data[:1]
    return data[:1].lower()


def watch(console, every=5, snap_now=None, key_source=None):
    """The live screen. Keys come from the terminal in cbreak mode (Ctrl-C still raises
    KeyboardInterrupt; termios is restored on the way out), or from key_source(), a callable
    returning the next key or '' (tests: no terminal, no sleeping). The clock and the pulse
    redraw every second; the data is re-read every `every` s or on r."""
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
                if ui.reread or time.time() - snap["at"] >= every:
                    try:
                        snap = snap_now()
                    except Exception as e:           # a half-written file mid-read: keep the last snapshot
                        snap = dict(snap, at=time.time(), collect_error=f"{type(e).__name__}: {e}")
                lv.update(render(snap, console, ui, every - (time.time() - snap["at"]), shimmer=True), refresh=True)
    except KeyboardInterrupt:
        pass
    finally:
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
    args = ap.parse_args(argv)
    configure(args.ascii)
    if args.oneline:
        print(oneline(collect(args.root, args.log)))
        return 0
    if args.html is not None:
        out = args.html or time.strftime("bake-dashboard-%Y%m%d-%H%M.html")
        rec = Console(record=True, width=args.width or 200, height=100_000, file=io.StringIO(),
                      force_terminal=True, color_system="truecolor")
        rec.print(render(collect(args.root, args.log), rec, fit=False))
        rec.save_html(out, theme=HTML_THEME)
        print(out)
        return 0
    kw = {}
    if args.width:
        kw["width"] = args.width
    if args.height:
        kw["height"] = args.height
    console = Console(**kw)
    if args.watch is not None:
        watch(console, max(1, args.watch), lambda: collect(args.root, args.log))
        return 0
    s = collect(args.root, args.log)
    fit = bool(args.height) or None
    ui = UI(sel=args.focus, focus=bool(args.focus))
    console.print(render(s, console, ui, fit=fit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
