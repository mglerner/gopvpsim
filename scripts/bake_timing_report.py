#!/usr/bin/env python
"""How much of a bake runs parallel vs on a single core vs asleep.

Written 2026-09-10 to re-derive the serial-dive numbers (then the TODO
"dives run serially", renamed in a97b07a; the plan and measurements now live
in docs/parallelize_dive_plan.md) from a COMPLETE chain log. The first pass at those numbers used a single cut point
per dive -- everything after the last "Running <moveset>..." line counted as
serial tail -- which OVERSTATES the serial share, because the mirror-slayer
rounds emit heavy parallel sim work ("Round 2: ... sims to run", "sim
progress: N/100 chunks") *after* that cut.

This classifies each inter-timestamp INTERVAL by the marker on the line that
opened it, so interleaved parallel and serial work is attributed correctly.
A line with no marker keeps the previous line's kind.

Ground truth for the two buckets, measured on the 2026-09-10 bake:
  * parallel -- 20-proc tree, summed 1626% CPU (~16.3 of 18 cores), 0% idle
  * serial   -- parent at 99-100% CPU, no workers alive
    (deep_dive_analysis.py and deep_dive_narrative.py contain no Pool /
    multiprocessing at all, so every phase they own is single-core)

2026-09-25 corrections (the 2026-09-20 bake read 21.9 h parallel / 15.5 h
serial here; per-dive attribution put it at 16.8 h parallel / 18.6 h serial
/ 1.8 h asleep):
  * Only the openers of a worker pool are parallel: "signature dedup" and the
    "progress:" lines of the sweep, "Round N: ... need sim" and "sim
    progress" of the slayer, and screening. The intervals opened by
    "N sims in", "sweep cache: h/n", "Running <moveset>...", "sim done in",
    "Replay state", "Split mode" and "Writing HTML" are parent-side
    single-core work (sweep setup, signature grouping, replay dump, page
    preamble) and used to inherit "parallel" from the line before.
  * A 'sleep' bucket. Slept time comes from `pmset -g log` (the default on
    macOS; --pmset-log reads a saved dump when the live log has rolled past
    the bake), subtracted from each interval it overlaps. Without a pmset
    log that covers the whole bake, any non-parallel interval longer than
    SLEEP_GAP_S is filed as sleep by heuristic: the longest awake serial
    interval on 2026-09-20 was ~80 s. The heuristic is a LOWER BOUND -- it
    misses sleep inside shorter intervals and inside pool phases -- and
    finds 1.38 h of that bake's 1.82 h.
  * The per-dive millisecond logs named by the chain log's "Log file:" lines
    are preferred when every one of them is still on disk; they carry full
    dates, so midnight and multi-day bakes need no guessing. The chain log
    (second-resolution [HH:MM:SS] stamps) is the fallback, and --chain-only
    forces it.

2026-12-06 corrections (the 2026-12-05 cold bake read 67% serial here; the
single-process stages were 10.9%):
  * Only the chain log's dive step is read. The ship gates print test
    failures into the chain log afterwards, and those can quote "Log file:"
    lines and [HH:MM:SS] stamps: a fake path made every per-dive log look
    missing, and its stamp charged 13.5 h to the last dive.
  * Per-dive logs are classified by STAGE BRACKETS when they have the
    layout the auto-optimize merges introduced (Phase-2 sweeps running in
    the background beside the mirror slayer). There the pool is busy from
    "Mirror slayer iteration" to "N rounds in", through the reference /
    base-census / L51 sweeps and the L51 cohort, and for the mirror
    population after its logged selection time, whatever lines are logged in
    between; the opening-line markers filed most of that as serial. The
    brackets follow scripts/deep_dive.py, deep_dive_lib/sweep.py
    (background_sweeps) and deep_dive_lib/mirror_population.py. A log
    without the anchors (older bakes, --no-mirror-population) keeps the
    marker classifier, and the source line says how many took each path.
    KNOWN LIMITS: the chain-log fallback is still marker-based, so it
    overstates serial on such bakes; "serial" includes the parent's
    selection while rank columns sweep beside it and page writes that some
    dives run on the pool; pool-busy is not pool-saturated (no CPU sampling).

Usage:
    scripts/bake_timing_report.py [CHAIN_LOG]      # default: newest
        [--chain-only] [--pmset-log FILE | --no-pmset]
"""
import argparse
import datetime
import re
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

PARALLEL = re.compile(
    r'sim progress|progress: \d+/\d+ chunks|Round \d+: \d+ opponents \(|'
    r'Screening \d+|signature dedup|Screened in')
SERIAL = re.compile(
    r'Generating analysis|Rendering results|Analysis sections complete|'
    r'narrative|mirror-synth|Auto-derived|Synthesized|Rendering .* section|'
    r'[\d,]+ sims in |sweep cache:|Running .*\.\.\.|sim done in|'
    r'Replay state|Split mode|Writing HTML')
DIVE = re.compile(r'CLI: python scripts/deep_dive\.py (\S+(?: \([^)]*\))?)')
STAMP = re.compile(r'\[(\d\d):(\d\d):(\d\d)\]')
DIVE_STAMP = re.compile(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3})\]')
LOG_FILE = re.compile(r'Log file: (\S+\.log)')
CHAIN_NAME = re.compile(r'overnight_(\d{8})_\d{6}')

DIVE_STEP = re.compile(r'\[STEP\] Running website dives')
DIVE_STEP_END = re.compile(r'\[(?:DONE|FAIL)\] Running website dives')

# Heuristic sleep cut, used only when no pmset data is available.
SLEEP_GAP_S = 600


def _kind(line):
    if PARALLEL.search(line):
        return 'parallel'
    if SERIAL.search(line):
        return 'serial'
    return None


class _Buckets:
    """Interval accumulator shared by the chain-log and per-dive paths."""

    def __init__(self, sleeps):
        self.sleeps = sleeps
        self.out = defaultdict(lambda: defaultdict(float))
        self.seen_keys = {}

    def key(self, line):
        d = DIVE.search(line)
        if not d:
            return None
        # Key on species + LEAGUE, not species alone. Keying on the name
        # collapsed a species' GL and UL dives into one summed row (81
        # rows for 135 dives on the 2026-09-10 bake). The totals stayed
        # correct -- every interval was still counted once -- but the
        # per-dive breakdown silently merged two different dives.
        lg = re.search(r'--league (\w+)', line)
        # And on --shadow (2026-09-27): a shadow and a non-shadow dive of
        # one species+league are different dives, not a '#2' re-run.
        # Anchored so '--union-with-form shadow' does not match.
        sh = re.search(r'(?:^|\s)--shadow(?=\s|$)', line)
        tag = ' '.join(t for t in (lg and lg.group(1)[:2], sh and 'sh') if t)
        cur = f'{d.group(1)} [{tag}]' if tag else d.group(1)
        # Same species+league can legitimately appear twice (a re-run, or
        # the split-moveset passes), so disambiguate rather than merge.
        if cur in self.seen_keys:
            self.seen_keys[cur] += 1
            cur = f'{cur}#{self.seen_keys[cur]}'
        else:
            self.seen_keys[cur] = 1
        return cur

    def add(self, dive, kind, t0, t1):
        dt = t1 - t0
        if dt <= 0:
            return
        if self.sleeps is None:
            if kind != 'parallel' and dt > SLEEP_GAP_S:
                self.out[dive]['sleep'] += dt
            else:
                self.out[dive][kind] += dt
            return
        from pmset_sleep import overlap_seconds
        slept = min(dt, overlap_seconds(self.sleeps, t0, t1))
        self.out[dive]['sleep'] += slept
        self.out[dive][kind] += dt - slept


def _walk(rows, acc, cur=None):
    """rows: (epoch_seconds, line). Each interval goes to its opener's kind."""
    prev_t, prev_kind = None, None
    for t, line in rows:
        if prev_t is not None and cur:
            acc.add(cur, prev_kind, prev_t, t)
        k = acc.key(line)
        if k:
            cur = k
        kind = _kind(line)
        if kind:
            prev_kind = kind
        prev_t = t
    return cur


def _dive_step_lines(path):
    """Lines of the chain log's dive step; every line when no step is marked.

    Later steps (the ship gates above all) can print text that looks like
    dive output, so nothing after the dive step's end is read.
    """
    lines = Path(path).read_text(errors='replace').splitlines()
    start = next((i for i, l in enumerate(lines) if DIVE_STEP.search(l)), None)
    if start is None:
        return lines
    end = next((i for i in range(start, len(lines))
                if DIVE_STEP_END.search(lines[i])), len(lines))
    return lines[start:end]


def _find(rows, pat, a=0, b=None, last=False):
    rx = re.compile(pat)
    hit = None
    for i in range(a, len(rows) if b is None else b):
        if rx.search(rows[i][1]):
            if not last:
                return i
            hit = i
    return hit


def _stage_intervals(rows):
    """[(t0, t1, kind)] covering one per-dive log, or None.

    None means the log lacks the anchors of the background-sweep layout and
    the caller should fall back to opening-line markers.
    """
    if not rows:
        return None
    t = lambda i: rows[i][0]  # noqa: E731
    i_slay = _find(rows, r'Mirror slayer iteration')
    i_ph2 = _find(rows, r'Phase 2 \[1/')
    if i_slay is None or i_ph2 is None or i_ph2 > i_slay:
        return None
    # Old layout: the Phase-2 sweeps finished ("N sims in") before the slayer.
    if _find(rows, r'[\d,]+ sims in ', i_ph2, i_slay) is not None:
        return None
    i_rounds = _find(rows, r'^\s*\d+ rounds in [\d.]+s', i_slay)
    i_pop = _find(rows, r'Mirror population: \d+ members')
    if i_rounds is None or i_pop is None or i_pop < i_rounds:
        return None
    pm = re.search(r' in ([\d.]+)s \(selection ([\d.]+)s\)', rows[i_pop][1])
    if not pm:
        return None
    pop_el, pop_sel = float(pm.group(1)), float(pm.group(2))

    par = []                                   # pool-busy spans, in order
    i_scr0 = _find(rows, r'Phase 1: Screening', 0, i_slay)
    i_scr1 = _find(rows, r'Screened in|Union with .* moveset\(s\) added',
                   0, i_slay, last=True)
    if i_scr0 is not None and i_scr1 is not None:
        par.append((t(i_scr0), t(i_scr1)))
    par.append((t(i_slay), t(i_rounds)))
    for start, end in ((r'Reference sweep:', r'^\s*[\d,]+ sims in [\d.]+s'),
                       (r'Base-form census pass', r'^\s*base [\d,]+ sims in'),
                       (r'Best-buddy pass: focal', r'^\s*L\d+ [\d,]+ sims in'),
                       (r're-convergence at L', r'L\d+ cohort in')):
        a = _find(rows, start, i_rounds, i_pop)
        b = a is not None and _find(rows, end, a, i_pop, last=True)
        if b:
            par.append((t(a), t(b)))
    par.sort()
    # The population line is logged when it ENDS; its own clock dates the
    # start, and the first `selection` seconds are the parent alone.
    pop0 = max(t(i_pop) - pop_el, par[-1][1])
    par.append((min(pop0 + pop_sel, t(i_pop)), t(i_pop)))

    i_done = _find(rows, r'^Done\.$', last=True)
    out, cur = [], rows[0][0]
    for a, b in par:
        a = max(a, cur)
        if b <= a:
            continue
        out.append((cur, a, 'serial'))
        out.append((a, b, 'parallel'))
        cur = b
    out.append((cur, t(i_done) if i_done is not None else rows[-1][0],
                'serial'))
    return out


def _chain_rows(path):
    """[HH:MM:SS] lines of a chain log as absolute epoch seconds.

    The stamps carry no date, so the date starts at the chain log's filename
    stamp (else 1970-01-01, which is fine for everything but pmset overlap)
    and rolls forward whenever the clock reads earlier than the line before.
    """
    m = CHAIN_NAME.search(Path(path).name)
    day = (datetime.datetime.strptime(m.group(1), '%Y%m%d') if m
           else datetime.datetime(1970, 1, 1))
    prev = None
    for line in _dive_step_lines(path):
        s = STAMP.search(line)
        if not s:
            continue
        h, mi, se = (int(x) for x in s.groups())
        secs = h * 3600 + mi * 60 + se
        if prev is not None and secs < prev:
            day += datetime.timedelta(days=1)
        prev = secs
        yield (day + datetime.timedelta(seconds=secs)).timestamp(), line


def _dive_rows(path):
    for line in Path(path).read_text(errors='replace').splitlines():
        s = DIVE_STAMP.match(line)
        if s:
            t = datetime.datetime.strptime(s.group(1), '%Y-%m-%d %H:%M:%S.%f')
            yield t.timestamp(), line


def classify(path, sleeps=None):
    """Chain log -> {dive: {'parallel'|'serial'|'sleep'|None: seconds}}.

    ``sleeps`` is a list of pmset sleep windows (pmset_sleep); None means
    use the SLEEP_GAP_S heuristic instead.
    """
    acc = _Buckets(sleeps)
    _walk(_chain_rows(path), acc)
    return acc.out


def classify_dive_logs(paths, sleeps=None, stats=None):
    """Per-dive millisecond logs -> the same shape as classify().

    ``stats``, when given, receives how many logs were classified by stage
    brackets ('staged') and how many by opening-line markers ('markers').
    """
    acc = _Buckets(sleeps)
    n = {'staged': 0, 'markers': 0}
    for p in paths:
        rows = [(ts, line.split(': ', 1)[-1]) for ts, line in _dive_rows(p)]
        ivs = _stage_intervals(rows)
        if ivs is None:
            n['markers'] += 1
            _walk(_dive_rows(p), acc)
            continue
        n['staged'] += 1
        cur = next((k for k in (acc.key(line) for _, line in _dive_rows(p))
                    if k), None)
        if cur:
            for t0, t1, kind in ivs:
                acc.add(cur, kind, t0, t1)
    if stats is not None:
        stats.update(n)
    return acc.out


def dive_logs(chain_log):
    """-> (existing, missing) per-dive log paths the chain log names."""
    seen = []
    for line in _dive_step_lines(chain_log):
        m = LOG_FILE.search(line)
        if m and m.group(1) not in seen:
            seen.append(m.group(1))
    paths = [Path(p) for p in seen]
    return ([p for p in paths if p.exists()],
            [p for p in paths if not p.exists()])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('chain_log', nargs='?', type=Path)
    ap.add_argument('--chain-only', action='store_true',
                    help='classify the chain log even when per-dive logs '
                         'are available')
    src = ap.add_mutually_exclusive_group()
    src.add_argument('--pmset-log', type=Path,
                     help='saved `pmset -g log` dump to read sleep from')
    src.add_argument('--no-pmset', action='store_true',
                     help=f'heuristic sleep only (non-parallel gaps > '
                          f'{SLEEP_GAP_S}s)')
    args = ap.parse_args(argv)
    log = args.chain_log or max(
        (REPO / 'userdata/logs').glob('*/overnight_*.log'),
        key=lambda p: p.stat().st_mtime)

    sleeps = None
    sleep_src = (f'heuristic lower bound (non-parallel gaps > {SLEEP_GAP_S}s; '
                 f'misses shorter sleeps and sleep inside pool phases)')
    if not args.no_pmset:
        from pmset_sleep import parse_sleep_windows, read_pmset_log
        text = (args.pmset_log.read_text(errors='replace') if args.pmset_log
                else read_pmset_log())
        windows, first = parse_sleep_windows(text) if text else ([], None)
        start = _first_stamp(log)
        if first is None:
            sleep_src += ' -- no usable pmset log'
        elif start is not None and start < first:
            # A rolled-over log cannot vouch for the bake's early hours, and
            # reporting its partial sleep as the total would understate it.
            sleep_src += (f' -- the pmset log starts '
                          f'{datetime.datetime.fromtimestamp(first):%Y-%m-%d %H:%M}'
                          f', after this bake did')
        else:
            sleeps = windows
            sleep_src = f'pmset ({args.pmset_log or "pmset -g log"})'

    have, missing = ([], []) if args.chain_only else dive_logs(log)
    if have and not missing:
        stats = {}
        data = classify_dive_logs(have, sleeps, stats)
        source = (f'{len(have)} per-dive logs ({stats["staged"]} by stage '
                  f'brackets, {stats["markers"]} by line markers)')
    else:
        data = classify(log, sleeps)
        source = 'chain log (second-resolution stamps)'
        if missing:
            source += f'; {len(missing)} of {len(have) + len(missing)} per-dive logs missing'
    assert data, f'parsed 0 dives from {log} -- markers may have drifted'

    print(f'{log}\n  source: {source}\n  sleep:  {sleep_src}\n')
    print(f"{'dive':<34}{'parallel':>10}{'serial':>9}{'sleep':>8}"
          f"{'other':>8}{'serial%':>9}")
    tot = defaultdict(float)
    for dive, b in data.items():
        p, s, z, o = b['parallel'], b['serial'], b['sleep'], b[None]
        known = p + s
        for k, v in (('parallel', p), ('serial', s), ('sleep', z),
                     ('other', o)):
            tot[k] += v
        pct = f'{100 * s / known:.0f}%' if known else '--'
        print(f'{dive[:33]:<34}{p:>9.0f}s{s:>8.0f}s{z:>7.0f}s{o:>7.0f}s'
              f'{pct:>9}')

    known = tot['parallel'] + tot['serial']
    print(f'\n  {len(data)} dive(s); '
          f"parallel {tot['parallel'] / 3600:.2f}h, "
          f"serial {tot['serial'] / 3600:.2f}h, "
          f"sleep {tot['sleep'] / 3600:.2f}h, "
          f"unclassified {tot['other'] / 3600:.2f}h")
    if known:
        print(f"  SERIAL SHARE: {100 * tot['serial'] / known:.0f}% "
              f'of classified awake time')
    if have and not missing and stats['staged']:
        # Flagged where the number appears: a bracket says the pool stage was
        # open, not that 18 cores were busy.
        print("  NOTE: 'parallel' = inside a pool stage. On a warm bake those "
              'stages are mostly\n        the parent serving the sweep cache '
              '(one core), so serial is understated.')
    # Unclassified is reported, never hidden: a large bucket means the markers
    # drifted and the headline share is not trustworthy.
    everything = known + tot['other']
    share = tot['other'] / everything if everything else 0
    if share > 0.25:
        print(f'  WARNING: {100 * share:.0f}% unclassified -- markers likely '
              f'stale, treat the share above as unreliable')


def _first_stamp(chain_log):
    """Epoch of the chain's first dated line, or None."""
    for t, _line in _chain_rows(chain_log):
        return t
    return None


if __name__ == '__main__':
    main()
