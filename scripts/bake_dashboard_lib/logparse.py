"""Reading the bake: the wrapper-log parser (LogParser), the status file, older chain logs."""
import dataclasses
import os
import re
import statistics
from collections import deque
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

from . import config, textfmt


CHAIN_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$")
TAG_RE = re.compile(r"^\[(STEP|DONE|FAIL|FATAL|WARN)\] (.*)$")
DONE_TAIL = re.compile(r"^(.*) \((\d+)s\)$")
FAIL_TAIL = re.compile(r"^(.*) \(rc=(-?\d+), (\d+)s\)$")
CHAIN_BANNER = re.compile(r"^=== overnight chain (start|SUCCESS)(?: \((.*)\))? ===$")
CLOCK_RE = re.compile(r"wall clock jumped (\d+)s between (\d+)s keeper ticks \(~(\d+)s unaccounted\)")
FOUND_RE = re.compile(r"^Found (\d+) dive\(s\) to run:$")
# a dive slug: '<species>-<league>-league', or a limited-cup dive's '<species>-<cup>-cup'
# (gopvpsim.data.cup_slug_suffix); a cup dive is its own "Cup" group on every per-league view
SLUG = r"[a-z0-9-]+-(?:(?:great|ultra|master)-league|[a-z0-9]+-cup)"
SLUG_ITEM = re.compile(rf"^  - ({SLUG})$")
DIVE_BANNER = re.compile(rf"^\[(\d+)/(\d+)\] ({SLUG})$")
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
# The Meta Explorer step (overnight_redive.sh: meta_export.py --all --verify, then
# build_meta_report_page.py). meta_export.py logs "<asctime> <message>" (a ",mmm" after the seconds,
# so CHAIN_RE does not take them); read only while that step runs.
META_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d{3} (.*)$")
META_TOTAL = re.compile(r"^exporting (\d+) blob\(s\)")                         # since this change; older logs lack it
META_BLOB = re.compile(r"^(\S+): (\d+) files, (\d+) B, ([\d.]+) s \((\S+)\)$")  # one blob exported
META_PART = re.compile(r"^(\S+) m(\d+) (\S+): core \d+ B, scores \d+ B, [\d.]+ s(, verified)?$")   # one moveset of it
META_FAIL = re.compile(r"^(\S+): (\w+(?:Error|Exception)): ")                    # one blob skipped
META_WROTE = re.compile(r"^wrote (\S+)")                                         # the page build's last line
SCREENED = re.compile(r"^Screened in ([\d.]+)s\. Top movesets:$")
SCREEN_ROW = re.compile(r"^(\d+)\. (.+?)\s+avg=(-?\d+)$")
SCREEN_PRUNED = re.compile(r"^\.\.\. \((\d+) more pruned\)$")
UNION = re.compile(r"^Union with (\w+) form: screening its (\d+) candidate")
P2_TOTAL = re.compile(r"^([\d,]+) sims in ([\d.]+)s \(([\d,]+) sims/s\)$")
DEDUP = re.compile(r"signature dedup: (?:\d+ profiles x (\d+) opponents)?.*\(([\d.]+)x\)$")
# history scan (bytes): dive banners / durations, sweep-cache and dedup lines (warm vs cold), sleeps
H_DIVE = re.compile(rb"(?m)^\[\d+/\d+\] (" + SLUG.encode() + rb")$|^  Done in (\d+(?:\.\d+)?) min$|wall clock jumped"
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


def short_step(label):
    for prefix, short in config.STEPS:
        if label.startswith(prefix):
            return short
    return label


def league_of(slug):
    m = re.search(r"-(great|ultra|master)-league$", slug)
    if m:
        return config.LEAGUES[m[1]]
    return "Cup" if slug.endswith("-cup") else "?"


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
        # the Meta Explorer step: n (the export's own count, when it logs one), blobs done / failed,
        # the last finished (datetime, slug, seconds), the blob in progress, --verify seen, the page written
        # items: each finished blob in order, True exported / False failed (the dives panel's Meta row)
        self.meta = {"n": None, "done": 0, "failed": 0, "last": None, "cur": None, "verified": False, "wrote": None, "items": []}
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
        if self.last_ts is not None and (ts - self.last_ts).total_seconds() > config.GAP_S:
            self.gaps.append((self.last_ts, ts, (ts - self.last_ts).total_seconds()))
            if self.cur and self.cur.state == "running" and not self.cur.slept:
                self.cur.slept, self._gap_slept = True, self.cur
            self.events.append((ts, "sleep", f"log gap {textfmt.fmt_dur((ts - self.last_ts).total_seconds())} "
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
            if self._in_meta():
                m = META_LINE.match(line)
                if m:
                    self._meta(self._full(m[1]), m[2])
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
        if line.startswith("wrote ") and self._in_meta():
            m = META_WROTE.match(line)
            if m:
                self.meta["wrote"] = m[1]
            return
        m = ML_COUNT.match(line)
        if m:
            self.ml["n"] = int(m[1])

    def _in_meta(self):
        return bool(self.steps) and self.steps[-1].short == "Meta Explorer" and self.steps[-1].state == "running"

    def _meta(self, ts, text):
        """One timestamped meta_export.py line of the running Meta Explorer step."""
        me = self.meta
        m = META_BLOB.match(text)
        if m:
            me["done"] += 1
            me["items"].append(True)
            me["last"], me["cur"] = (ts, m[1], float(m[4])), None
            return
        m = META_PART.match(text)
        if m:
            me["cur"] = m[1]
            me["verified"] = me["verified"] or bool(m[4])
            return
        m = META_FAIL.match(text)
        if m:
            me["failed"] += 1
            me["items"].append(False)
            me["last"], me["cur"] = (ts, m[1], None), None
            return
        m = META_TOTAL.match(text)
        if m:
            me["n"] = int(m[1])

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
                                        + (f" ({textfmt.fmt_dur(st.secs)})" if st.secs is not None else "")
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
                    self.events.append((ts, "sleep", f"wall clock jumped {textfmt.fmt_dur(int(cm[1]))} (sleep?)"))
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
                cur.minutes = (st_s / 60 if st_s is not None and abs(st_s - cur.logged_min * 60) <= config.STAMP_SLACK_S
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
        if out["ml_cold"] is None and mt_ and mt_[3] and mt_[2] / mt_[3] <= config.WARM_RATIO:   # a measured Master step
            out["ml_cold"] = tuple(mt_) + (path.name,)
        if not out["tail_src"] and h["success"] and h["tail"]:
            out["tail"], out["tail_src"] = h["tail"], path.name
            out["tail_warm"] = h["ratio"] is not None and h["ratio"] > config.WARM_RATIO
        # the league ratio comes from a COLD chain (a warm re-render's Ultra/Great ratio differs)
        if (not out["league_src"] and all(len(h["mins"].get(lg, [])) >= 10 for lg in ("Great", "Ultra"))
                and (h["ratio"] is None or h["ratio"] <= config.WARM_RATIO)):
            out["league_med"] = {lg: statistics.median(v) for lg, v in h["mins"].items() if v}
            out["league_src"] = path.name
    for path, h in scans:                                # oldest first: the newest cold chain wins
        m = STAMP_RE.search(path.name)
        if cut and m and m[0] >= cut:
            continue
        if h["ratio"] is not None and h["ratio"] > config.WARM_RATIO or not h["slugs"]:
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
    f = config.CHART_CACHE / "history" / (path.name + ".json")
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
            if cur and gap > config.GAP_S:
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
                use = st_s / 60 if st_s is not None and abs(st_s - logged * 60) <= config.STAMP_SLACK_S else logged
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


def stamp_label(name):
    dt = stamp_dt(name or "")
    return f"{dt:%Y-%m-%d}" if dt else (name or "?")
